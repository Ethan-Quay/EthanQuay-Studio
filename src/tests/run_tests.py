"""新进程冷启动的宿主回归测试；禁止复用算法静态历史。作者：阙华庭（Ethan Quay）。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/run_tests.py
from __future__ import annotations
import argparse, ctypes as C, json, subprocess, sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.append(str(ROOT))
import replay
import build

def raw_empty(status=0,counter=1):
    """受控无目标夹具：三类距离0xFFFF、回波计数0、更新真实声明，故障由status显式指定。"""
    values=[0,status,1,0,0,0,0,counter]
    for _ in range(3):values.extend([65535]*4);values.extend([0]*4)
    values.extend([0,0,0,0,0,0,0,0,65535,status]);return values

def controlled_vehicle():
    """与README一致的受控Demo输入；公共D挡不伪装成实车R挡。"""
    return [3,0,0,0,0,0,0,0,1,0,0,0,13,2,0,0,0,0,0,0,123,456]

def scenario(name,variant):
    """每个场景独立进程载入DLL，验证当前任务输出而不是修改算法状态。"""
    db=replay.cantools.database.load_file(str(replay.DEFAULT_DBC),strict=False);msg=db.get_message_by_frame_id(0x300);h=replay.Host(variant)
    if name=='invalid_arguments':
        assert h.dll.Host_Init()==-1
        assert h.dll.Host_SetVehicle(None,22,None)==-1
        assert h.dll.Host_SetRaw(2,0,(C.c_uint32*42)(),42,0)==-1
        assert h.dll.Host_Tick(0,None,67,None,6)==-1
        h.tick(.2)
        b=(C.c_uint8*67)();i=(C.c_int32*6)();assert h.dll.Host_Tick(100,b,67,i,6)==-3
        print(json.dumps({'case':name,'passed':True}));return
    if name=='no_input':h.vehicle([-1,0,0,0,3,3,2,0,0,1,1,6,14,0,10,0,0,1,1,0,0,0],[0,0,0])
    else:
        h.vehicle(controlled_vehicle(),[0,0,0])
        for g in range(2):
            for c in range(6):h.raw(g,c,raw_empty(),0)
    results=[];infos=[];pools=[]
    for step in range(101):
        if name=='sensor_fault' and step==5:h.raw(0,1,raw_empty(status=1,counter=2),step*.02)
        if name=='vehicle_loss' and step==5:
            v=controlled_vehicle();v[8]=0;v[9]=v[10]=1;h.vehicle(v,[0,0,0])
        pool,info=h.tick(step*.02);results.append(msg.decode(pool[3:],decode_choices=False));infos.append(info);pools.append(pool)
    last=results[-1];info=infos[-1]
    assert all(last[k]==511 for k in replay.FINAL), {k:last[k] for k in replay.FINAL}
    if name=='no_input':assert all(last[k]==255 for k in replay.ALG) and all(last[k]==251 for k in replay.SDW), {k:last[k] for k in replay.ALG+replay.SDW}
    if name=='no_echo':assert all(last[k]==251 for k in replay.ALG+replay.SDW), {k:last[k] for k in replay.ALG+replay.SDW}
    if name=='gear_isolation':
        assert info['public_gear']==3
        assert info['management_gear']==(1 if variant=='demo' else 3)
        assert info['force_r_macro']==(1 if variant=='demo' else 0)
    elif name=='sensor_fault':assert last['PDC_FL_Sts']==1 and last['PDC_SysFaultSts']==1,last
    elif name=='vehicle_loss':assert last['PDC_SysWorkSts'] not in [2,3,4,9],last['PDC_SysWorkSts']
    elif name=='no_echo':assert last['PDC_SysWorkSts']==2,last['PDC_SysWorkSts']
    assert all(x[1:3]==b'\x00\x03' and x[0]&15==1 for x in pools)
    assert all((b[0]>>4)==(a[0]>>4)%15+1 for a,b in zip(pools,pools[1:]))
    print(json.dumps({'case':name,'variant':variant,'passed':True,'state':last['PDC_SysWorkSts'],'public_gear':info['public_gear'],'management_gear':info['management_gear'],'algorithm_invalid_seen':sorted({r['USS_FL1_Dis'] for r in results})}))

def verify_sources(variant):
    """核验当前源文件、实际编译UTF8快照、DLL和宿主夹具哈希，不以文件名认定版本。"""
    p=ROOT/'build'/variant/'manifest.json';m=json.loads(p.read_text(encoding='utf-8'))
    assert m['build_exit_code']==0;assert len(m['sources'])==20
    assert m['sources']==build.module_sources(Path(m['repo'])/'ASWC/UssModule')
    for entry in m['files']:
        source=Path(entry['source']).read_bytes();normalized,_=build.text_bytes(source)
        assert build.sha(source)==entry['input_sha256'],entry['source']
        assert build.sha(normalized)==entry['compile_sha256'],entry['source']
        assert (Path(m['snapshot'])/entry['relative']).read_bytes()==normalized,entry['relative']
    for entry in m['host_files']:assert build.sha(Path(entry['file']).read_bytes())==entry['sha256'],entry['file']
    assert build.sha((p.parent/'PUBLIC_TARGET_PDC_HostSim.dll').read_bytes())==m['dll_sha256']
    assert build.sha((ROOT/'build.py').read_bytes())==m['build_script_sha256']
    return {'case':'source_fidelity_'+variant,'passed':True,'source_count':20,'source_and_header_count':len(m['files']),'head':m['head'],'dll_sha256':m['dll_sha256']}

def main():
    """逐场景子进程执行并聚合证据；失败不生成伪通过结论。"""
    p=argparse.ArgumentParser();p.add_argument('--scenario');p.add_argument('--variant',default='demo');p.add_argument('--skip-replay',action='store_true');a=p.parse_args()
    if a.scenario:scenario(a.scenario,a.variant);return 0
    results=[verify_sources('demo'),verify_sources('realgear')]
    cases=[('invalid_arguments','demo'),('no_input','demo'),('no_echo','demo'),('gear_isolation','demo'),('gear_isolation','realgear'),('sensor_fault','demo'),('vehicle_loss','demo')]
    for name,variant in cases:
        cmd=[sys.executable,__file__,'--scenario',name,'--variant',variant];r=subprocess.run(cmd,capture_output=True,text=True,encoding='utf-8');print(r.stdout,flush=True)
        if r.returncode:print(r.stderr);return r.returncode
        results.append(json.loads(r.stdout.strip()))
    if not a.skip_replay:
        for variant,profile in [('demo','controlled'),('realgear','controlled'),('demo','strict')]:
            r=subprocess.run([sys.executable,str(ROOT/'replay.py'),'--variant',variant,'--profile',profile]);
            if r.returncode:return r.returncode
            path=ROOT/'results'/f'{variant}_{profile}'/'summary.json';results.append({'case':variant+'_'+profile+'_full_asc','passed':True,'summary':str(path)})
    out=ROOT/('results/validation_unit_only.json' if a.skip_replay else 'results/validation.json');out.write_text(json.dumps({'passed':True,'tests':results,'scope':'离线宿主合同，非MCU/车型物理验收'},ensure_ascii=False,indent=2),encoding='utf-8');print('ALL PASSED:',len(results),'->',out);return 0
if __name__=='__main__':raise SystemExit(main())
