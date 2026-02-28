"""从当前仓库构建PDC/SDW宿主DLL；只转换编码，不修改算法。作者：阙华庭（Ethan Quay）。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: build/build.py
from pathlib import Path
import argparse, subprocess, hashlib, json, time, re
ROOT=Path(__file__).resolve().parent.parent  # build/ → application/
from project_context import workspace
DEFAULT_REPO=workspace()
EXTRA_SOURCES=['ASWC/CAN_SigManage/Platform_CAN_SigManage/Platform_CAN_SigManage.c','ASWC/NetXcp_Debug_Manage/CAN_IL.c','Modules/uss/interface/USS_Interface_Sensor.c']
def sha(data):
    """构建输入字节哈希；不是TSD容器文件的密文哈希。"""
    return hashlib.sha256(data).hexdigest()
class SourceReadError(RuntimeError):
    """源码读取失败：保留文件路径/原因；不尝试解密、忽略坏字节或继续使用旧DLL。"""

def text_bytes(data,source=None):
    """输入原始源码字节/来源；仅UTF-8或GB18030转UTF-8；保护容器/坏数据明确失败，不更改权限或源码。"""
    label=str(source) if source is not None else '来源未提供'
    if data.startswith(b'%TSD-Header-###%'):
        raise SourceReadError('SOURCE_PROTECTION_HEADER：'+label+'；当前读取进程得到文件保护容器，不能按字符编码处理。请使用获准读取该源码的本机Python，或由文件保护管理员授权；不会尝试解密。')
    try:return data.decode('utf-8-sig').encode('utf-8'),'utf-8'
    except UnicodeDecodeError:
        try:return data.decode('gb18030').encode('utf-8'),'gb18030'
        except UnicodeDecodeError as error:
            raise SourceReadError(f'SOURCE_ENCODING_ERROR：{label}；UTF-8/GB18030均失败，字节位置{error.start}；未忽略或替换坏字节。') from error

def read_source(path):
    """输入源码路径；通过系统正常文件读取返回原始字节、UTF-8字节、原编码；不写源文件、不处理保护容器。"""
    path=Path(path);data=path.read_bytes();normalized,encoding=text_bytes(data,path)
    return data,normalized,encoding

def module_sources(source):
    """从正式Makefile读取PDC/SDW构建清单，变更即时跟随；缺块/重复直接失败。"""
    make=read_source(source/'CddPUBLIC_TARGET_Makefile.mak')[1].decode('utf-8')
    make=re.sub(r'\\\r?\n',' ',make)
    files=[]
    for block in ['PDC_MODULE_FILES','SDW_MODULE_FILES']:
        m=re.search(r'^'+block+r'\s*:=([^\n]+)',make,re.M)
        if not m:raise ValueError('正式构建清单缺少'+block)
        files += re.findall(r'\$\(CC_FILE_ROOT\)/ASWC/UssModule/([^\s\\]+\.c)',m[1])
    files+=EXTRA_SOURCES
    if not files or len(files)!=len(set(files)):raise ValueError('清单为空或重复')
    return files
def build():
    """源码/头文件按内容寻址快照，逐对象哈希增量编译；结果包括来源、宏及DLL哈希。"""
    p=argparse.ArgumentParser();p.add_argument('--repo',type=Path,default=DEFAULT_REPO);p.add_argument('--real-gear',action='store_true');a=p.parse_args()
    source=a.repo/'ASWC/UssModule';sources=module_sources(source);items=[]
    for file in sorted(set(source.rglob('*.h')) | {source/x for x in sources}):
        data,normalized,encoding=read_source(file);rel=str(file.relative_to(source))
        entry={'source':str(file),'relative':rel,'input_sha256':sha(data),'compile_sha256':sha(normalized),'encoding':encoding,'encoding_only':True};items.append((entry,normalized))
    can=a.repo/'Asr/Cdd/CddCprCps/CddCom_Config'
    for name in ['Com_Type.h','Com_Signal_Can0.h','Com_Interface_Can0.h']:
        path=can/name;data,normalized,encoding=read_source(path)
        entry={'source':str(path),'relative':'platform_can/'+name,'input_sha256':sha(data),'compile_sha256':sha(normalized),'encoding':encoding,'encoding_only':True};items.append((entry,normalized))
    key=sha(json.dumps([(e['relative'],e['compile_sha256']) for e,_ in items]).encode())
    snap=ROOT/'build/current_source'/key[:16];snap.mkdir(parents=True,exist_ok=True)
    for entry,data in items:
        out=snap/entry['relative'];out.parent.mkdir(parents=True,exist_ok=True)
        if not out.exists() or out.read_bytes()!=data:out.write_bytes(data)
    inc=[ROOT/'compat',ROOT/'src',snap/'platform_can',snap,snap/'Modules',snap/'Modules'/'uss'/'mp']+sorted(set((snap/e['relative']).parent for e,_ in items if e['relative'].endswith('.h')))
    from sync_runtime import resolve_toolchain
    gcc=str(resolve_toolchain()[0]);variant='realgear' if a.real_gear else 'demo';outdir=ROOT/'build'/variant;outdir.mkdir(parents=True,exist_ok=True)
    common=[gcc,'-std=gnu11','-O0','-g','-ffunction-sections','-fdata-sections','-finput-charset=UTF-8','-Wno-unknown-pragmas','-Wno-error=incompatible-pointer-types','-DSYS_USE_SDW=1','-DPDC_HOST_SIM=1','-DPDC_DEMO_FORCE_R_GEAR_ENABLE='+('0' if a.real_gear else '1')]
    for x in inc:common+=['-I',str(x)]
    host_files=[{'file':str(x),'sha256':sha(x.read_bytes())} for d in ['src','compat'] for x in sorted((ROOT/d).rglob('*')) if x.is_file()]
    manifest={'created':time.strftime('%Y-%m-%d %H:%M:%S'),'odo_coordinate_unit':'mm','repo':str(a.repo),'head':subprocess.check_output(['git','rev-parse','HEAD'],cwd=a.repo,text=True).strip(),'variant':variant,'compiler':subprocess.check_output([gcc,'--version'],text=True).splitlines()[0],'sources':sources,'files':[e for e,_ in items],'snapshot':str(snap),'source_digest':key,'host_files':host_files,'build_script_sha256':sha(Path(__file__).read_bytes()),'flags':common[1:],'hardware_simulated':True,'mcu_build':False,'unimplemented':['NSUC/PVDF producer','ODO algorithm','CAN 0x301 decoder','XCP/TcpIp','DECE'],'known_compile_warnings':['现有PDC管理层CanApaSta_enum_t*传到uint8*接口，保留警告未修改源码','旧DSI3头#pragma pack 2/0在GCC忽略；不运行旧DSI3实现'],'git_status':subprocess.check_output(['git','status','--short'],cwd=a.repo,text=True,encoding='utf-8',errors='replace')}
    (outdir/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8');objects=[];logs=[]
    for n,file in enumerate([snap/x for x in sources]+[ROOT/'compat/uss_diag_report_stub.c',ROOT/'src/host_api.c']):
        obj=outdir/(str(n)+'_'+file.stem+'.o');cmd=common+['-c',str(file),'-o',str(obj)];sig=sha((key+json.dumps(cmd)).encode()+file.read_bytes()+json.dumps(host_files).encode());stamp=obj.with_suffix('.signature')
        if obj.exists() and stamp.exists() and stamp.read_text()==sig:print(file.name,'UNCHANGED',flush=True);objects.append(obj);continue
        result=subprocess.run(cmd,capture_output=True,text=True,encoding='utf-8',errors='replace');logs.append('$ '+subprocess.list2cmdline(cmd)+'\n'+result.stdout+result.stderr);print(file.name,'OK' if result.returncode==0 else 'FAILED',flush=True)
        if result.returncode:(outdir/'build.log').write_text('\n'.join(logs),encoding='utf-8');print(result.stderr);return result.returncode
        stamp.write_text(sig);objects.append(obj)
    cmd=[gcc,'-shared',*[str(x) for x in objects],'-Wl,--gc-sections','-Wl,--exclude-all-symbols','-Wl,-Map,'+str(outdir/'PUBLIC_TARGET_PDC_HostSim.map'),'-o',str(outdir/'PUBLIC_TARGET_PDC_HostSim.dll'),'-lm']
    result=subprocess.run(cmd,capture_output=True,text=True,encoding='utf-8',errors='replace');logs.append(result.stdout+result.stderr);(outdir/'build.log').write_text('\n'.join(logs),encoding='utf-8');print(result.stderr)
    manifest['build_exit_code']=result.returncode
    if result.returncode==0:manifest['dll_sha256']=sha((outdir/'PUBLIC_TARGET_PDC_HostSim.dll').read_bytes())
    (outdir/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8');return result.returncode
if __name__=='__main__':raise SystemExit(build())
