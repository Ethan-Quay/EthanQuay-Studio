"""当前Novosns PDC/SDW的实车ASC离线回灌。作者：阙华庭（Ethan Quay）。
不调用旧DLL；输入原始字节保真，受控缺失值与真实录制字段分离记录。
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: replay/replay.py
from __future__ import annotations
import argparse, collections, csv, ctypes as C, hashlib, json, math, re, sys
from pathlib import Path
from asc_io import iter_frames as parse_asc_frames, format_frame as format_asc_frame
from sim_dependencies import dbc_library
cantools=dbc_library()
import build as host_build
ROOT=Path(__file__).resolve().parent.parent  # replay/ → application/
DEFAULT_ASC=ROOT/'inputs/select-log.asc'
DEFAULT_DBC=ROOT/'assets/PUBLIC_TARGET_Log.dbc'
RAW_MAP={0x6f4:(0,0,'FLS'),0x6f5:(0,1,'FL'),0x6f6:(0,2,'FML'),0x6f7:(0,3,'FMR'),0x6f8:(0,4,'FR'),0x6f9:(0,5,'FRS'),0x6fa:(1,5,'RRS'),0x6fb:(1,4,'RR'),0x6fc:(1,3,'RMR'),0x6fd:(1,2,'RML'),0x6fe:(1,1,'RL'),0x6ff:(1,0,'RLS')}
INPUT_IDS={0x6f3,*RAW_MAP}
LINE=re.compile(r'^\s*(\d+(?:\.\d+)?)\s+CANFD\s+\d+\s+([\da-fA-F]+)\s+(?:Rx|Tx)\s+\d+\s+\d+\s+d\s+(\d+)\s+(\d+)\s+(.*)$')
from pdc_output_contract import PDC_FINAL,SDW_FINAL,PDC_ALGORITHM,SDW_ALGORITHM
FINAL=list(PDC_FINAL)
ALG=list(PDC_ALGORITHM)
SDW=list(SDW_ALGORITHM)
META=['management_gear','public_gear','state_internal','front_min_internal','rear_min_internal','force_r_macro']
ASSUMPTIONS={
'calibration':'当前PUBLIC_SENSOR PDC标定+当前SDW EXAMPLE_MODEL_A回退；不采用日志旧车型EXAMPLE_MODEL_F标定',
'VMM':'日志没有主域VMM：controlled用当前Demo NORM=0/DRVG=13；strict用未知6/14',
'validity':'0x6F3不含车速QF/E2E：controlled假设有效在线；strict无效/丢失',
'PAS':'PAS_SysStatus是旧平台PDC功能状态，不是PAS故障状态；controlled正常0，strict未知2',
'other_domain':'AVM/场景/静音/坦克转向未录制：controlled分别standby2/default0/none0/inactive0；strict未知',
'raw_missing':'DBC不含回波宽度/置信度/上升沿时间：保持初始化0，仅按已录制字段验证，不证明完整物理语义',
'odo':'用0x6F3记录ODO X/Y(mm)、航向rad作为公开输入，不运行或验证底层ODO算法',
'front_wheel':'前轮脉冲/方向未录制，脉冲0只作未知占位，方向INVALID；后轮脉冲/方向取日志',
'speed':'按当前车辆接口：记录0.01km/h量化到公共0.1km/h，再乘10给管理层；不偷偷替换现有单位契约',
'hardware':'替换RawSns公开生产输入和时钟，未编译NSUC/MCAL/TcpIp/XCP/DECE；ASC不是板端网络实测',
}
def sha(path):
    """文件哈希用于绑定日志、DBC和本次新DLL；路径错误直接失败。"""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest().upper()
def read_asc(path):
    """使用统一严格ASC解析器；保留旧帮助函数返回契约，不提供第二套解析逻辑。"""
    return [(frame.timestamp,frame.ident,frame.payload) for frame in parse_asc_frames(path)]
def format_frame(t,ident,payload,channel=1,direction='Rx',base=16):
    """按显式通道/base生成私有ASC；默认保持既有零起点Log导出格式。"""
    return format_asc_frame(t,ident,payload,channel=channel,direction=direction,base=base)
class Host:
    """ctypes宿主接口；数据结构均为固定宽度数组，入参及返回码严格检查。"""
    def __init__(self,variant):
        self.path=ROOT/'build'/variant/'PUBLIC_TARGET_PDC_HostSim.dll'
        self.dll=C.CDLL(str(self.path));self.manifest=json.loads((self.path.parent/'manifest.json').read_text(encoding='utf-8'))
        if self.manifest.get('odo_coordinate_unit')!='mm':raise ValueError('ODO单位契约不匹配：需要mm，请重新构建宿主DLL')
        if sha(self.path)!=self.manifest['dll_sha256'].upper():raise ValueError('DLL与来源清单哈希不符')
        if self.manifest['sources']!=host_build.module_sources(Path(self.manifest['repo'])/'ASWC/UssModule'):raise ValueError('正式构建清单已变化，请重新构建宿主DLL')
        for entry in self.manifest['files']:
            if sha(entry['source'])!=entry['input_sha256'].upper():raise ValueError('当前源码已变化，请重新构建宿主DLL: '+entry['source'])
            if sha(Path(self.manifest['snapshot'])/entry['relative'])!=entry['compile_sha256'].upper():raise ValueError('编译快照被修改: '+entry['relative'])
        for entry in self.manifest['host_files']:
            if sha(entry['file'])!=entry['sha256'].upper():raise ValueError('宿主适配文件已变化，请重新构建DLL: '+entry['file'])
        self.dll.Host_Init.restype=C.c_int
        self.dll.Host_SetVehicle.argtypes=[C.POINTER(C.c_int32),C.c_int,C.POINTER(C.c_float)]
        self.dll.Host_SetRaw.argtypes=[C.c_int,C.c_int,C.POINTER(C.c_uint32),C.c_int,C.c_uint32]
        self.dll.Host_Tick.argtypes=[C.c_uint32,C.POINTER(C.c_uint8),C.c_int,C.POINTER(C.c_int32),C.c_int]
        self.check(self.dll.Host_Init())
    @staticmethod
    def check(code):
        """拒绝宿主接口错误，不把失败返回码解释为正常数据。"""
        if code:raise RuntimeError(f'Host API failed: {code}')
    def vehicle(self,v,odo):
        """注入22项公开输入及ODO米/rad快照；缺失输入由配置明确限定。"""
        if len(v)!=22 or len(odo)!=3:raise ValueError('vehicle contract')
        self.check(self.dll.Host_SetVehicle((C.c_int32*22)(*v),22,(C.c_float*3)(*odo)))
    def raw(self,g,c,v,t):
        """注入42项原始字段，通道采用canonical左右序，不读取私有算法缓存。"""
        if len(v)!=42:raise ValueError('raw contract')
        self.check(self.dll.Host_SetRaw(g,c,(C.c_uint32*42)(*v),42,round(t*1000)))
    def tick(self,t):
        """调用当前20ms任务；返回67字节真实发送池及管理层只读诊断。"""
        b=(C.c_uint8*67)();i=(C.c_int32*6)();self.check(self.dll.Host_Tick(round(t*1000),b,67,i,6));return bytes(b),dict(zip(META,i))
def vehicle_values(decoded,profile):
    """只从0x6F3取真实档位/车速/角度/后轮脉冲，主域缺失值按明确profile处理。"""
    controlled=profile=='controlled';gear=int(decoded['Car_Gear']);public=int(decoded['Car_Spd'])//10
    v=[gear,public,public*10,int(decoded['Car_Steering_Angle']),int(decoded['Car_RL_Wheel_Dir']),int(decoded['Car_RR_Wheel_Dir']),0 if controlled else 2,int(decoded['Car_APA_Status']),1 if controlled else 0,0 if controlled else 1,0 if controlled else 1,0 if controlled else 6,13 if controlled else 14,2 if controlled else 0,0 if controlled else 10,0,0,0 if controlled else 1,0 if controlled else 1,0,int(decoded['Car_RL_Wheel_Pulse']),int(decoded['Car_RR_Wheel_Pulse'])]
    odo=[decoded['Car_Odo_X'],decoded['Car_Odo_Y'],float(decoded['Car_Odo_YawAngle'])]
    return v,odo
def raw_values(decoded,vehicle,sensor):
    """保留RawSns有效位/计数/三类距离和幅值；覆盖/NFD来自同期0x6F3，不推测丢失字段。"""
    names=['Master_Meas_Type','SnsWorkSts','UpdateFlg','Master_Rtm','MasterEchoCnt','LeftEchoCnt','RightEchoCnt','Update_Cnt']
    v=[int(decoded[x]) for x in names]
    for prefix in ['Master_Distance','Master_EchoHigh','LeftListen_Distance','LeftListen_EchoHigh','RightListen_Distance','RightListen_EchoHigh']:
        v += [int(decoded[f'{prefix}_{i}']) for i in range(4)]
    if not vehicle:raise ValueError('原始帧出现于车身快照之前，NFD/覆盖/ODO未知，拒绝注入')
    covered=bool(vehicle[f'{sensor}_Covered_Flag']);work=int(decoded['SnsWorkSts']);error=int(decoded['SnsErrorType'])
    status=2 if covered or work==2 else 1 if work!=0 or error else 0
    v += [int(decoded['NFD1_Echo1']),0,0,int(decoded['NFD2_Result']),int(decoded['NoiseSum']),int(decoded['RingFrequency']),error,int(vehicle[f'{sensor}_NFD_Flag']),int(decoded['NFD_Cal_Dis']),status]
    return v

def replay(args):
    """以确定性20ms调度回灌源ASC；只在最终完整验收条件满足后写passed，保留局限。"""
    frames=read_asc(args.asc);db=cantools.database.load_file(str(args.dbc),strict=False);pdc=db.get_message_by_frame_id(0x300)
    if pdc.length!=64:raise ValueError('DBC 0x300不是64字节')
    host=Host(args.variant);out=args.output or ROOT/'results'/f'{args.variant}_{args.profile}';out.mkdir(parents=True,exist_ok=True)
    vehicle={};count=collections.Counter();samples=[];rows=[];pool_count=[];raw_counts=collections.Counter();input_frames=[];trace=[]
    host.vehicle([-1,0,0,0,3,3,2,0,0,1,1,6,14,0,10,0,0,1,1,0,0,0],[0,0,0])
    selected=[x for x in frames if x[1] in INPUT_IDS];idx=0;last=frames[-1][0];steps=math.ceil(last/0.020)
    for step in range(steps+1):
        t=step*.020
        while idx<len(selected) and selected[idx][0]<=t+1e-9:
            ft,ident,data=selected[idx];idx+=1;count[ident]+=1;input_frames.append((ft,ident,data));decoded=db.get_message_by_frame_id(ident).decode(data,decode_choices=False)
            if ident==0x6f3:
                vehicle=decoded;v,odo=vehicle_values(decoded,args.profile);host.vehicle(v,odo)
            else:
                g,c,sensor=RAW_MAP[ident];host.raw(g,c,raw_values(decoded,vehicle,sensor),ft);raw_counts[sensor]+=1
        pool,info=host.tick(t)
        if pool[1:3]!=b'\x00\x03' or (pool[0]&0x0f)!=1:raise ValueError(f'{t}:67字节pool ID/更新标志不符 {pool[:3].hex()}')
        decoded=pdc.decode(pool[3:],decode_choices=False)
        # DBC完整往返检测同时覆盖Intel/Motorola和9位最终距离；不重新编码输入原始数据。
        if pdc.encode(decoded,strict=False)!=pool[3:]:raise ValueError(f'{t}:0x300 DBC位域与Payload不匹配')
        if decoded['PDC_SysWorkSts']!=info['state_internal'] or decoded['PDC_FrontMin_Dis']!=info['front_min_internal'] or decoded['PDC_RearMin_Dis']!=info['rear_min_internal']:raise ValueError(f'{t}:管理层输出与DBC解码不符')
        cnt=pool[0]>>4
        if pool_count and cnt!=(pool_count[-1]%15)+1:raise ValueError('更新计数不连续')
        pool_count.append(cnt);row={'time_s':round(t,6),'input_vehicle_seen':bool(vehicle),**info,**decoded};rows.append(row);samples.append((t,0x300,pool[3:]));trace.append(pool.hex())
    combined=sorted(input_frames+samples,key=lambda x:x[0]);asc=out/'replay_result.asc'
    with asc.open('w',encoding='ascii') as f:
        f.write('date Wed Oct 07 2026\nbase hex  timestamps absolute\ninternal events logged\n// current-source offline host simulation; not MCU capture\n')
        for t,i,b in combined:f.write(format_frame(t,i,b))
    reproduced=[x for x in read_asc(asc) if x[1] in INPUT_IDS]
    if reproduced!=selected:raise ValueError('回灌输出中的原始13类输入字节/时间不保真')
    with (out/'pdc_output.csv').open('w',newline='',encoding='utf-8-sig') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    (out/'pool_trace.txt').write_text('\n'.join(trace)+'\n',encoding='ascii')
    states=collections.Counter(str(r['PDC_SysWorkSts']) for r in rows)
    final_valid=sum(any(0<int(r[k])<511 for k in FINAL) for r in rows)
    algorithm_valid=sum(any(0<int(r[k])<251 for k in ALG) for r in rows)
    side_valid=sum(any(0<int(r[k])<251 for k in SDW) for r in rows)
    summary={'status':'passed','scope':'当前源码宿主PDC/SDW+0x300离线合同，不等于板端或物理验收','variant':args.variant,'profile':args.profile,'input':str(args.asc),'input_sha256':sha(args.asc),'dbc':str(args.dbc),'dbc_sha256':sha(args.dbc),'dll':str(host.path),'dll_sha256':sha(host.path),'source_head':host.manifest['head'],'source_count':len(host.manifest['sources']),'source_file_hashes':str(host.path.parent/'manifest.json'),'duration_s':last,'all_source_frames':len(frames),'retained_source_frames':len(selected),'input_id_counts':{f'0x{k:X}':v for k,v in sorted(count.items())},'samples_20ms':len(rows),'states':dict(states),'final_distance_valid_samples':final_valid,'algorithm_distance_valid_samples':algorithm_valid,'sdw_distance_valid_samples':side_valid,'distance_ranges':{k:[min(r[k] for r in rows),max(r[k] for r in rows)] for k in FINAL+ALG+SDW},'checks':{'original_input_byte_exact':True,'pool_67byte_id_update_counter':True,'dbc_roundtrip_all_samples':True,'final_min_matches_internal':True,'no_old_dll':True},'assumptions':ASSUMPTIONS,'outputs':{'csv':str(out/'pdc_output.csv'),'asc':str(asc),'pool_trace':str(out/'pool_trace.txt')}}
    if args.profile=='controlled' and (not final_valid or not algorithm_valid):summary['status']='failed';summary['failure']='有输入但最终/算法距离没有有效样本'
    (out/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8');write_chart(out,rows)
    print(json.dumps({k:summary[k] for k in ['status','variant','profile','source_head','samples_20ms','states','final_distance_valid_samples','algorithm_distance_valid_samples','sdw_distance_valid_samples']},ensure_ascii=False,indent=2));print('Results:',out)
    return 0 if summary['status']=='passed' else 1

def write_chart(out,rows,pdc_only=False):
    """输出免依赖SVG距离曲线；有效距离cm，无目标511跳过，不平滑或造点。"""
    w,h=1100,460;parts=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}"><rect width="100%" height="100%" fill="white"/>', '<text x="45" y="28" font-size="20">Current EthanQuay/ETHANQUAY/PublicTarget PDC host replay (cm)</text>']
    for distance in [0,50,100,150,200,250]:
        y=390-distance*1.25;parts.append(f'<path d="M55 {y}H1070" stroke="#ddd"/><text x="10" y="{y}">{distance}</text>')
    for key,color,ytext in [('PDC_FrontMin_Dis','#2563eb',420),('PDC_RearMin_Dis','#dc2626',440)]:
        segment=[]
        for r in rows:
            d=r[key]
            if isinstance(d,(int,float)) and 0<d<=250:segment.append(f'{55+1015*r["time_s"]/rows[-1]["time_s"]:.2f},{390-d*1.25:.2f}')
            elif segment:parts.append(f'<polyline fill="none" stroke="{color}" points="{" ".join(segment)}"/>');segment=[]
        if segment:parts.append(f'<polyline fill="none" stroke="{color}" points="{" ".join(segment)}"/>')
        label = ('PDC four-channel minimum ' + ('front' if 'Front' in key else 'rear')) if pdc_only else key + ' (mixed PDC/SDW wire)'
        parts.append(f'<text x="60" y="{ytext}" fill="{color}">{label} (511 excluded)</text>')
    parts.append('</svg>');(out/'distance_plot.svg').write_text(''.join(parts),encoding='utf-8')
def main():
    """命令行冷启动入口，默认回灌用户指定实车日志，每次新进程加载新DLL。"""
    p=argparse.ArgumentParser();p.add_argument('--asc',type=Path,required=True);p.add_argument('--dbc',type=Path,required=True);p.add_argument('--variant',choices=['demo','realgear'],default='demo');p.add_argument('--profile',choices=['controlled','strict'],default='controlled');p.add_argument('--output',type=Path);return replay(p.parse_args())
if __name__=='__main__':raise SystemExit(main())
