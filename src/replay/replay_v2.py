# -*- coding: utf-8 -*-
"""真实301/当前DECE/PDC/SDW及8类Excel契约的离线回灌。作者：阙华庭（Ethan Quay）。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: replay/replay_v2.py
from __future__ import annotations
import sys as _sys
from pathlib import Path as _Path
_APP = _Path(__file__).resolve().parent.parent  # subdir/ → application/
for _sub in ('core', 'agent', 'replay', 'capture', 'analysis', 'a2l', 'tools_pages', 'build'):
    _d = _APP / _sub
    if str(_d) not in _sys.path and _d.is_dir():
        _sys.path.insert(0, str(_d))
if str(_APP) not in _sys.path:
    _sys.path.append(str(_APP))
del _sys, _Path, _APP, _sub, _d
import argparse
import collections
import ctypes as C
import hashlib
import json
import math
from pathlib import Path
import re
import sys
import time
import struct
from contextlib import ExitStack
from output_options import normalize,OPTIONS
from output_naming import asc_names
from asc_io import iter_frames,inspect_asc,PARSER_CONTRACT
from replay_inputs import CONTRACT_VERSION,snapshot_values,source_policy,raw_values
from wave_inputs import WaveInputs,inspect_wave_frames,CONTRACT as WAVE_CONTRACT
import os
from sim_runtime import bounded,verification_mode,snapshot_path,host_file
from sim_dependencies import dbc_library
cantools=dbc_library()
import replay as old
from excel_report_v2 import ExcelReport,SCHEMAS,SENSORS,write_table,write_output_domains
from pdc_output_contract import SDW_FINAL,pdc_minimum,CONTRACT as OUTPUT_CONTRACT
from trace_store import TraceWriter,TraceReader,ObservedValues
from native_symbols import load_catalog,NativeSampler,NativeValues
from diagnostic_catalog import variable_definitions,collect as collect_trace,raw_values as trace_raw_values
from control_channel import ControlChannel,ReplayStopped,parse_condition
from sim_runtime import home
ROOT=home()
INPUT_IDS={0x301,0x304,0x401,0x402,0x6F3,*old.RAW_MAP}
LENGTHS={0x301:48,0x304:8,0x6F3:64,**{x:64 for x in old.RAW_MAP}}
VEHICLE_HEADERS=['虚拟时间_ms','车身源挡位（301原码/6F3公共枚举）','公共挡位','车身源车速_kmh','公共车速_0.01kmh','PDC车速_0.01kmh','车身源转角_deg','公共转角_deg','车身源横摆_deg_s','公共横摆_deg_s','车速QF','301年龄_ms','PDC状态','controlled','车身来源','有效性边界']

def sha(path):
    """输入文件路径；分块SHA256，不读取模型状态；缺失文件直接异常。"""
    digest=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1048576),b''):digest.update(block)
    return digest.hexdigest()

def frames(path,channel=None):
    """统一流式ASC解析；保留四元组兼容接口，可显式过滤通道。"""
    for frame in iter_frames(path):
        if channel is None or frame.channel==channel:
            yield frame.timestamp,frame.ident,frame.payload,frame.original

def default_dbc():
    """返回随仓库的参考协议并验证来源；生产分析必须由调用方明确选择DBC。"""
    expected='A3C7AA9E94D5024FE1D955083A5E1E835A34EEB78C701A13A4343AEE57BB28DC'
    candidate=ROOT/'assets/PUBLIC_TARGET_Log.dbc'
    if candidate.is_file() and sha(candidate).upper()==expected:return candidate
    raise FileNotFoundError('随仓库的参考DBC不存在或指纹变化；请明确选择日志匹配协议。')
class HostV2:
    """只加载来源哈希对应的当前DLL，不导入旧DLL；每个Log独立进程/冷启动。"""
    def __init__(self,profile,printf_path=None):
        """输入strict/controlled；核验源码、夹具、构建器和DLL哈希，变化立即拒绝。"""
        self.path=ROOT/'build/v2/PUBLIC_TARGET_HostSim_v2.dll';self.manifest=json.loads((self.path.parent/'manifest.json').read_text(encoding='utf-8'))
        if self.manifest.get('replay_input_contract')!=CONTRACT_VERSION:raise ValueError('回灌输入契约版本不匹配，请同步构建新版宿主DLL')
        if self.manifest.get('odo_coordinate_unit')!='mm':raise ValueError('ODO单位契约不匹配：需要mm，请同步正式源码并重新构建DLL')
        if self.manifest.get('build_exit_code')!=0 or sha(self.path)!=self.manifest['dll_sha256']:raise ValueError('DLL build/hash mismatch')
        self.verification=verification_mode()
        if getattr(sys,'frozen',False):
            # 冻结EXE不直接读取受保护C/H；交给随包正常Python做同一份只读完整性校验，失败仍拒绝回灌。
            from snapshot_verify import verify_snapshot
            self.source_verification=verify_snapshot(ROOT,self.manifest,self.verification)
        else:
            snapshot=snapshot_path(self.manifest)
            for row in self.manifest['files']:
                compiled=bounded(snapshot,row['relative'])
                if sha(compiled)!=row['compile_sha256']:raise ValueError('编译快照变化: '+str(compiled))
                if self.verification=='live':
                    source=Path(row['source'])
                    selected=os.environ.get('PUBLIC_SIM_REPO')
                    if selected:
                        source=Path(selected)/source.relative_to(Path(self.manifest['repo']))
                    if not source.exists() or sha(source)!=row['input_sha256']:raise ValueError('正式源码变化/不可用，请先同步构建: '+str(source))
            for row in self.manifest['host_files']:
                path=host_file(row)
                if sha(path)!=row['sha256']:raise ValueError('宿主夹具变化，请重新构建: '+str(path))
            if sha(ROOT/'build/build_v2.py')!=self.manifest['build_script_sha256']:raise ValueError('builder changed')
            from snapshot_verify import verify_raw_sensor_coverage
            verify_raw_sensor_coverage(self.manifest,self.verification,os.environ.get('PUBLIC_SIM_REPO'))
        self.native_catalog=load_catalog(self.path.parent)
        self.diagnostic_reads=collections.Counter()
        self.dll=C.CDLL(str(self.path))
        self.printf_path=None
        if self.manifest.get('printf_capture'):
            self.dll.HostV2_SetPrintfLog.argtypes=[C.c_wchar_p];self.dll.HostV2_SetPrintfLog.restype=C.c_int
            self.dll.HostV2_ClosePrintfLog.argtypes=[];self.dll.HostV2_ClosePrintfLog.restype=C.c_int
            self.dll.HostV2_SetPrintfTime.argtypes=[C.c_uint32];self.dll.HostV2_SetPrintfTime.restype=C.c_int
            if printf_path is not None:self.start_printf(printf_path)
        signatures={
          'HostV2_Init':[C.c_int],
          'HostV2_SetCan':[C.c_uint32,C.POINTER(C.c_uint8),C.c_int,C.c_uint32],
          'HostV2_SetOdo':[C.POINTER(C.c_float),C.c_int],
          'HostV2_SetVehicleSnapshot':[C.POINTER(C.c_double),C.c_int,C.c_uint32],
          'HostV2_SetRaw':[C.c_int,C.c_int,C.POINTER(C.c_uint32),C.c_int,C.c_uint32],
          'HostV2_Tick':[C.c_uint32,C.POINTER(C.c_uint8),C.c_int],
          'HostV2_ReadVehicle':[C.POINTER(C.c_double),C.c_int],
          'HostV2_ReadSchema':[C.c_int,C.c_int,C.c_int,C.POINTER(C.c_double),C.c_int],
          'HostV2_ReadTracking':[C.c_int,C.c_int,C.POINTER(C.c_double),C.c_int]}
        for name,args in signatures.items():fn=getattr(self.dll,name);fn.argtypes=args;fn.restype=C.c_int
        if self.manifest.get('wave_input',{}).get('contract')==WAVE_CONTRACT:
            self.dll.HostV2_SetWaveMode.argtypes=[C.c_int,C.c_uint32];self.dll.HostV2_SetWaveMode.restype=C.c_int
            self.dll.HostV2_ReadWaveMode.argtypes=[C.POINTER(C.c_int),C.c_int];self.dll.HostV2_ReadWaveMode.restype=C.c_int
        try:self.check(self.dll.HostV2_Init(int(profile=='controlled')))
        except BaseException:
            self.close_printf();raise
    def start_printf(self,path):
        if not self.manifest.get('printf_capture'):
            raise RuntimeError('当前DLL不支持printf窗口，请先同步正式源码并构建')
        self.printf_path=Path(path).resolve()
        self.check(self.dll.HostV2_SetPrintfLog(str(self.printf_path)))

    def close_printf(self):
        if self.printf_path is not None:
            self.check(self.dll.HostV2_ClosePrintfLog());self.printf_path=None

    def printf_time(self,time_ms):
        if self.manifest.get('printf_capture'):self.check(self.dll.HostV2_SetPrintfTime(int(time_ms)))

    @staticmethod
    def check(result):
        """输入C状态码；0正常，其余异常，禁止将失败缓冲区当有效数据。"""
        if result:raise RuntimeError(f'HostV2 error: {result}')
    def tracking(self,g,c):
        """输入合法组/通道；返回22列真实诊断，不用Follow枚举代替布尔，不写算法状态。"""
        self.diagnostic_reads['tracking']+=1
        values=(C.c_double*22)();self.check(self.dll.HostV2_ReadTracking(g,c,values,22));return list(values)
    def can(self,ident,payload,time_ms):
        """输入301/304原始字节和毫秒；长度由C接口二次核验，不经Python物理换算。"""
        self.printf_time(time_ms)
        self.check(self.dll.HostV2_SetCan(ident,(C.c_uint8*len(payload)).from_buffer_copy(payload),len(payload),time_ms))
    def odo(self,decoded):
        """仅注入6F3记录ODO，X/Y保留mm、航向rad；不验证底层ODO生产者。"""
        values=[decoded['Car_Odo_X'],decoded['Car_Odo_Y'],decoded['Car_Odo_YawAngle']]
        self.check(self.dll.HostV2_SetOdo((C.c_float*3)(*values),3))
    def vehicle_snapshot(self,decoded,time_ms):
        """仅受控6F3来源；经公开输入接口恢复记录值，真实301优先由DLL二次保证。"""
        values=snapshot_values(decoded)
        self.check(self.dll.HostV2_SetVehicleSnapshot((C.c_double*11)(*values),11,time_ms))
    def wave_mode(self,mode,time_ms):
        if self.manifest.get('wave_input',{}).get('contract')!=WAVE_CONTRACT:
            raise RuntimeError('当前DLL没有模式回灌接口，请先同步正式源码并构建')
        if type(mode) is not int or mode not in range(4):raise ValueError('阈值模式必须为整数0..3，不可使用实际工作枚举代替')
        self.printf_time(time_ms)
        self.check(self.dll.HostV2_SetWaveMode(mode,int(time_ms)))

    def read_wave_mode(self):
        if self.manifest.get('wave_input',{}).get('contract')!=WAVE_CONTRACT:return None
        values=(C.c_int*2)();self.check(self.dll.HostV2_ReadWaveMode(values,2));return list(values)

    def raw(self,g,c,values,time_ms):
        """输入42个已录字段/明确缺失项的RawSns契约，4回波上限由C验证。"""
        if len(values)!=42:raise ValueError('raw width')
        self.printf_time(time_ms)
        self.check(self.dll.HostV2_SetRaw(g,c,(C.c_uint32*42)(*values),42,time_ms))
    def tick(self,time_ms,vehicle=True):
        """单调20ms虚拟调度；返回三池/14车身诊断，不使用PC墙钟驱动算法。"""
        self.printf_time(time_ms)
        buf=(C.c_uint8*201)();self.check(self.dll.HostV2_Tick(time_ms,buf,201));values=None
        if vehicle:
            self.diagnostic_reads['vehicle']+=1
            v=(C.c_double*14)();self.check(self.dll.HostV2_ReadVehicle(v,14));values=list(v)
        return [bytes(buf[i:i+67]) for i in [0,67,134]],values
    def schema(self,category,g,c,size):
        """只读当前公开结构；非有限列返回None，错误码不转为0。"""
        self.diagnostic_reads['schema_'+str(category)]+=1
        values=(C.c_double*size)();self.check(self.dll.HostV2_ReadSchema(category,g,c,values,size))
        return [x if math.isfinite(x) else None for x in values]

def raw_excel(t,decoded,vehicle):
    """输出原37列表头对应的已录输入；缺少同期快照用None，不取未来帧补齐。"""
    values=[t,decoded['Master_Meas_Type'],vehicle['Car_Spd']/100 if vehicle else None,decoded['Master_Rtm'],decoded['NoiseSum'],vehicle['Car_Odo_X'] if vehicle else None,vehicle['Car_Odo_Y'] if vehicle else None,None,decoded['NFD_Cal_Dis']]
    for cnt,dis,peak in [('MasterEchoCnt','Master_Distance','Master_EchoHigh'),('LeftEchoCnt','LeftListen_Distance','LeftListen_EchoHigh'),('RightEchoCnt','RightListen_Distance','RightListen_EchoHigh')]:
        values.append(decoded[cnt])
        if cnt=='RightEchoCnt':values.append(None)  # 原表NotData为分隔占位，不是实际数据
        for i in range(4):values.extend([decoded[f'{dis}_{i}'],decoded[f'{peak}_{i}']])
    if len(values)!=37:raise AssertionError('raw schema')
    return values

def input_digest(frames_iter):
    """对输入帧的原时间/ID/长度/Payload流式摘要，不把文本换行格式当信号内容。"""
    digest=hashlib.sha256();count=0
    for timestamp,ident,payload,_ in frames_iter:
        if ident in INPUT_IDS:digest.update(struct.pack('<dIH',timestamp,ident,len(payload)));digest.update(payload);count+=1
    return digest.hexdigest(),count

def input_context_digest(frames_iter):
    """补充通道、方向和扩展帧标志，防止同字节的跨总线输入被当作等价。"""
    digest=hashlib.sha256();count=0
    for frame in frames_iter:
        if frame.ident in INPUT_IDS:
            digest.update(struct.pack('<dIHH??',frame.timestamp,frame.ident,len(frame.payload),frame.channel,frame.direction=='Tx',frame.extended))
            digest.update(frame.payload);count+=1
    return digest.hexdigest(),count

def run(args):
    """复用导出与交互控制，执行当前工程DLL和401/6F3公开输入，记录真实覆盖缺口。"""
    start=time.monotonic();selected=set(normalize(getattr(args,'outputs',None)))
    if getattr(args,'control',None) or getattr(args,'break_when',None):selected.add('trace')
    args._output_created=False;args._output_identity=None
    from engineering_paths import check_export_path
    from project_context import workspace
    out=check_export_path(args.output,workspace())
    if out.exists():raise FileExistsError('结果目录已存在，禁止覆盖: '+str(out))
    checked=inspect_asc(args.asc,input_lengths=LENGTHS,raw_ids=set(old.RAW_MAP),vehicle_ids={0x6F3},channel=getattr(args,'channel',None))
    args.dbc=Path(args.dbc) if getattr(args,'dbc',None) is not None else default_dbc()
    if not args.dbc.is_file():raise FileNotFoundError('DBC文件不存在，请选择正确路径: '+str(args.dbc))
    if sha(args.dbc) != sha(default_dbc()):
        raise ValueError('当前DLL回放要求已核对的PUBLIC_TARGET输入协议；其他DBC须先核对字段布局')
    database=cantools.database.load_file(str(args.dbc),strict=False)
    from current_runtime import current_host_class, CurrentWaveInputs
    if not checked.counts.get(0x401):
        raise ValueError('当前工程回放需要已录0x401控制/有效性输入，不能用旧默认正常状态补齐')
    wave_preflight={'source':'current_6F3_independent_RTE_fields','vehicle_frames':checked.counts.get(0x6F3,0)}
    require_wave=bool(getattr(args,'require_wave_mode',False))
    wave=CurrentWaveInputs(require=require_wave,preflight=wave_preflight)
    print('WAVE_MODE_SOURCE', 'current_recorded_RTE',wave_preflight,flush=True)
    out.mkdir(parents=True,exist_ok=False);args._output_created=True
    info=out.stat();args._output_identity=(info.st_dev,info.st_ino)
    host=current_host_class()(args.profile,printf_path=out/'算法printf.log')
    if host.manifest.get('printf_capture'):print('ALGORITHM_PRINTF_LOG',out/'算法printf.log',flush=True)
    control=ControlChannel(getattr(args,'control',None))
    control.initialize(condition=parse_condition(getattr(args,'break_when',None)), playback_speed=getattr(args,'playback_speed',None))
    info=out.stat();args._output_identity=(info.st_dev,info.st_ino)
    actual_counts=checked.counts
    vehicle_source='recorded_current_401_6F3'
    validity_boundary='6F3已录快照；有效位缺失，controlled受控假设' if vehicle_source=='recorded_6F3_controlled' else '真实301已录有效位' if vehicle_source=='recorded_301' else '车身有效输入缺失，不伪造正常'
    validity_boundary='401已录状态和有效位；6F3公共快照；未录前轮/原始扩展/同步字段保留覆盖缺口'
    from pdc_kpi import Collector,load_config
    kpi=Collector() if 'kpi' in selected else None
    if kpi is not None:load_config(args.kpi_config)
    names=asc_names(args.asc,getattr(args,'source_scene',None))
    meta={'源码核验模式':host.verification,'源码HEAD':host.manifest['head'],'DLL_SHA256':sha(host.path),'原Log':str(args.asc),'原Log文件名':Path(args.asc).name,'场景':getattr(args,'source_scene',None) or Path(args.asc).parent.name,'ASC文件映射':{key:name for key,name in names.items() if key in selected},'原Log_SHA256':sha(args.asc),'DBC':str(args.dbc),'DBC_SHA256':sha(args.dbc),'运行模式':args.profile,'回灌输入契约':CONTRACT_VERSION,'车身输入来源':vehicle_source,'车身有效性边界':validity_boundary,'真实301帧数':actual_counts.get(0x301,0),'6F3车身字段单位':'Car_Spd为公共0.1km/h、轮速0.01km/h、转角deg、横摆deg/s','诊断占位策略':'controlled按已录聚合work解释error5；strict及其它错误保持故障，原错误值不改','强制R':'关闭（宏0）','调度':'当前车身→DECE→PDC每20ms；输出选择不改变算法调用','ODO':'6F3记录快照；车辆RTE/宿主/RawSns/PDC/SDW坐标均mm；不运行底层ODO','缺失原始字段':'宽度/置信度/上升沿；不取旧输出倒灌','回波时间':'记录到达毫秒，不验收发波同步/运动补偿','上游辅助来源':'NFD/遮挡/ODO来自旧6F3记录，未验证其生产算法','工具SHA256':{name:sha(ROOT/name) for name in ['build/build_v2.py','replay/replay_v2.py','analysis/asc_io.py','analysis/excel_report_v2.py','legacy_excel_schema.json','tools_pages/output_options.py','tools_pages/output_naming.py','core/sim_dependencies.py','replay/replay_inputs.py','analysis/trace_store.py','analysis/diagnostic_catalog.py','core/control_channel.py','build/native_symbols.py','build/native_pe.py','build/native_catalog_builder.py','analysis/pdc_output_contract.py']},'生成时间':time.strftime('%Y-%m-%d %H:%M:%S'),'所选输出':[key for key in OPTIONS if key in selected],'性能结论':'未验收；未选择导出不表示字段已覆盖','诊断记录契约':'hostsim-diagnostic-history-v1' if 'trace' in selected else None}
    meta.update({'回灌输入契约':host.manifest['contract'], '6F3车身字段单位':'当前源码公共及PDC车速0.01km/h；轮速0.01km/h；转角deg、横摆deg/s',
                 '调度':'DECE每10ms；PDC/SDW→PointCloud→PSL每20ms；诊断/ODO使用已录输入边界',
                 '调度边界':'当前PDC/DECE/SDW/PointCloud/PSL应用算法回放；硬件驱动/原始诊断/完整MCU调度不在本运行范围',
                 '前轮方向来源':'strict保留未录缺口；未根据后轮伪造前轮',
                 'NFD距离':'2047保留11bit截断/无效歧义，输入采用项目无效值65535',
                 '诊断占位策略':'保留记录错误字段；不将旧正常状态常量作为有效性依据'})
    meta['发波模式输入契约']=host.manifest['contract'];meta['发波模式预检']=wave_preflight;meta['发波模式边界']='当前四种已录RTE分别恢复并读回；无独立生产代次；不使用旧V1标记作当前字段有效性依据'
    legacy_keys=(selected&set(SCHEMAS))-{'pointcloud'};report=ExcelReport(out,meta,selected=legacy_keys) if legacy_keys else None
    meta['PDC_SDW输出口径']=OUTPUT_CONTRACT;meta['侧边最终距离来源']='FLS/FRS/RLS/RRS属于SDW；报文PDC_前缀不代表PDC来源；原始报文保留'
    meta['ASC解析契约']=PARSER_CONTRACT;meta['输入通道']=checked.channel;meta['日志首帧时间_s']=checked.first_timestamp
    meta['调度原点说明']='绝对20ms栅格从首帧前一格开始，预调度小于20ms；不从0填充长空白历史'
    vehicle=None;tick=math.floor(checked.first_timestamp*100)*10;counts=collections.Counter();states=collections.Counter();pdc_rows=[];plot_rows=[];vehicle_rows=[];legacy_rows=[];native_coords=[];tracking_rows=[];tracking_stats={};pool_prev={};diagnostic_conflicts=collections.Counter();samples=skipped=retained=source_frames=snapshot_frames=0;last=0.0;raw_state={};trace_previous={};trace_definitions=variable_definitions() if 'trace' in selected else []
    pointcloud_rows=[]
    expected=hashlib.sha256();expected_context=hashlib.sha256();algorithm=hashlib.sha256();ranges={key:[None,None] for key in old.FINAL+old.ALG+old.SDW+list(SDW_FINAL)};valid={'final':0,'algorithm':0,'sdw':0};dece_book=None;dece_sheets={}
    if 'dece_packets' in selected:
        from openpyxl import Workbook
        from excel_report_v2 import metadata_sheet,style_sheet
        dece_book=Workbook();metadata_sheet(dece_book,meta)
    with ExitStack() as stack:
        stack.callback(host.close_printf)
        streams={}
        trace_writer=None
        native_sampler=NativeSampler(host.dll,host.native_catalog) if selected&{'trace','pointcloud'} else None
        trace_definitions_by_key={item.key:item for item in trace_definitions}
        if 'trace' in selected:
            trace_writer=stack.enter_context(TraceWriter(out/'交互诊断记录.sqlite3',trace_definitions,{'source':meta,'evidence_policy':'实际HostV2接口+当帧安全原生快照；缺失值不伪造；候选原因必须标heuristic'},native_catalog=host.native_catalog))
        if selected&{'asc_input','asc_new'}:
            header=b''
            with Path(args.asc).open('rb') as source:
                for line in source:
                    if line.lstrip()[:1].isdigit():break
                    header+=line
            if not header:header=b'base hex timestamps absolute\n// version 7.0.0\n'
            for key,name in names.items():
                if key in selected:stream=stack.enter_context((out/name).open('wb'));stream.write(header);streams[key]=stream
        def step(ms):
            """始终执行/校验三模块；只读取被选诊断，并记录与导出无关的完整输出摘要。"""
            nonlocal samples,trace_previous
            if not host.ready(ms):
                return
            control.before_step()
            wave.before_tick(ms,host)
            pools,v=host.tick(ms,vehicle=('vehicle' in selected or trace_writer is not None));samples+=1
            wave_values=wave.after_tick(ms,host)
            if v is not None:vehicle_rows.append([*v,vehicle_source,validity_boundary])
            algorithm.update(struct.pack('<I',ms));algorithm.update(b''.join(pools))
            pdc_decoded=None
            for ident,pool in zip([0x300,0x200,0x201],pools):
                if len(pool)!=67 or pool[1:3]!=bytes([ident&255,ident>>8]) or pool[0]&15!=1:raise AssertionError(('pool contract',ident))
                counter=pool[0]>>4
                if ident in pool_prev and (counter-pool_prev[ident])%15 not in ((1,) if ident==0x300 else (1,2)):
                    raise AssertionError(('current scheduling counter',ident,pool_prev[ident],counter))
                pool_prev[ident]=counter;message=database.get_message_by_frame_id(ident);decoded=message.decode(pool[3:],decode_choices=False)
                if message.encode(decoded,strict=False)!=pool[3:]:raise AssertionError(('DBC roundtrip',ident))
                if 'asc_new' in streams:streams['asc_new'].write(old.format_frame(ms/1000,ident,pool[3:],channel=checked.channel,base=checked.base).encode('ascii'))
                if ident==0x300:
                    pdc_decoded=decoded
                    states[str(decoded['PDC_SysWorkSts'])]+=1
                    if kpi is not None:kpi.feed(ms/1000,decoded)
                    if 'pdc' in selected:pdc_rows.append({'TimeStamp':ms/1000,**decoded})
                    if 'plot' in selected:plot_rows.append({'time_s':ms/1000,'PDC_FrontMin_Dis':pdc_minimum(decoded,'前'),'PDC_RearMin_Dis':pdc_minimum(decoded,'后')})
                    for kind,keys,limit in [('final',old.FINAL,511),('algorithm',old.ALG,251),('sdw',old.SDW,251)]:valid[kind]+=any(0<=decoded[key]<limit for key in keys)
                    for key in ranges:
                        value=decoded[key];bounds=ranges[key];bounds[0]=value if bounds[0] is None else min(bounds[0],value);bounds[1]=value if bounds[1] is None else max(bounds[1],value)
                elif dece_book is not None:
                    if ident not in dece_sheets:sheet=dece_book.create_sheet('前向200' if ident==0x200 else '后向201');sheet.append(['时间_s','来源','质量说明']+list(decoded));dece_sheets[ident]=sheet
                    dece_sheets[ident].append([ms/1000,'当前仿真输出','原始扩展字段缺失，非完整性能验收']+list(decoded.values()))
            native_snapshot=native_sampler.capture() if native_sampler is not None else None
            if 'pointcloud' in selected:
                native_values=NativeValues(host.native_catalog,native_snapshot)
                for obj in range(1,17):
                    prefix=f'global.GstrUssObjMapInfo.grp{(obj+1)//2}_obj{obj}.'
                    fields=['id','confidence','det_age','det_cntr','height_typ','length_typ','coor1_x','coor1_y','coor2_x','coor2_y']
                    pointcloud_rows.append([ms,obj,*[native_values[prefix+name] for name in fields]])
            if trace_writer is not None:
                snapshot=collect_trace({},time_ms=ms,vehicle=v,odo=vehicle,pdc=pdc_decoded,host=host,raw_state=raw_state)
                snapshot.update(wave_values)
                trace_writer.append(samples-1,ms,snapshot,native_snapshot=native_snapshot)
                definitions_by_key=trace_definitions_by_key
                for key,current in snapshot.items():
                    previous=trace_previous.get(key)
                    if previous is not None and current is not None and previous != current:
                        definition=definitions_by_key.get(key)
                        if definition is not None and definition.kind=='flag':
                            trace_writer.event(samples-1,ms,'flag_changed',variable=key,previous=previous,current=current,evidence='observed')
                        if definition is not None and definition.kind=='enum':
                            trace_writer.event(samples-1,ms,'enum_changed',variable=key,previous=previous,current=current,evidence='observed')
                        if definition is not None and definition.kind=='number' and ('distance' in key or 'Dis' in key) and isinstance(previous,(int,float)) and isinstance(current,(int,float)) and abs(current-previous)>50:
                            trace_writer.event(samples-1,ms,'distance_jump',variable=key,previous=previous,current=current,evidence='heuristic',note='仅标记突变，不推断根因')
                trace_previous=snapshot
                snapshot=ObservedValues(snapshot,NativeValues(host.native_catalog,native_snapshot))
            control.after_step(samples-1,ms, snapshot if trace_writer is not None else {'time_ms':ms, **(pdc_decoded or {})})
            if 'sdw' in selected:
                for g in range(2):report.append('sdw',['Left','Right'][g],host.schema(3,g,0,11),'当前仿真输出','端探头2列未映射',ms/1000,samples)
            if 'tracking' in selected:
                for g in range(2):
                    for c in range(6):
                        values=host.tracking(g,c);sensor=SENSORS[g*6+c];tracking_rows.append([values[0],sensor,*values[1:]])
                        state=tracking_stats.setdefault(sensor,{'samples':0,'moving':0,'blind':0,'follow':0,'force':0})
                        state['samples']+=1;state['moving']+=values[1] in (1,2);state['blind']+=values[6]==1
                        state['follow']+=bool(values[8] or values[14]);state['force']+=bool(values[11] or values[17])
            needed=selected&{'siggroup','follow','coordinates','dece','native_coordinates'}
            if needed:
                for g in range(2):
                    for c in range(6):
                        if 'native_coordinates' in selected:native_coords.append(host.schema(6,g,c,8))
                        for category,key in [(1,'siggroup'),(2,'follow'),(4,'coordinates'),(5,'dece')]:
                            if key in selected:report.append(key,SENSORS[g*6+c]+'_Data',host.schema(category,g,c,len(SCHEMAS[key])),'当前仿真输出','按真实公开来源，缺失列不填造',ms/1000,samples)
        for frame in iter_frames(args.asc):
            if frame.channel!=checked.channel:continue
            t,ident,payload,line=frame.timestamp,frame.ident,frame.payload,frame.original
            source_frames+=1;last=t
            while tick/1000<t:
                if tick%20==0:step(tick)
                elif host.ready(tick):host.tick(tick,vehicle=False)
                tick+=10
            if ident in INPUT_IDS:
                if ident in (0x401,0x402):
                    if len(payload) not in ((16,64) if ident==0x401 else (64,)):raise ValueError(('state length',ident,len(payload)))
                elif len(payload)!=LENGTHS[ident]:raise ValueError(('input length',ident,len(payload)))
                expected.update(struct.pack('<dIH',t,ident,len(payload)));expected.update(payload);retained+=1;counts[ident]+=1
                expected_context.update(struct.pack('<dIHH??',t,ident,len(payload),frame.channel,frame.direction=='Tx',frame.extended));expected_context.update(payload)
                for stream in streams.values():stream.write(line if line.endswith(b'\n') else line+b'\n')
                if ident in (0x301,0x304):
                    raise ValueError('当前公共快照模式不接受混入旧301/304注入；请使用独立匹配输入契约')
                elif ident==0x401:
                    host.state_snapshot(database.get_message_by_frame_id(ident).decode(payload,decode_choices=False),int(t*1000))
                elif ident==0x402:
                    host.diagnostic_snapshot(database.get_message_by_frame_id(ident).decode(payload,decode_choices=False),int(t*1000))
                elif ident==0x6F3:
                    wave.vehicle(payload,int(t*1000))
                    vehicle=database.get_message_by_frame_id(ident).decode(payload,decode_choices=False);host.odo(vehicle)
                    host.vehicle_snapshot(vehicle,int(t*1000));snapshot_frames+=1
                else:
                    g,c,sensor=old.RAW_MAP[ident];d=database.get_message_by_frame_id(ident).decode(payload,decode_choices=False)
                    if 'raw' in selected:
                        values=raw_excel(t,d,vehicle)
                        if vehicle:values[7]=vehicle[f'{sensor}_NFD_Flag']
                        report.append('raw',sensor+'_Data',values,'原始录制输入','快照/扩展字段缺失不补造；原始数据保真',t,int(d['Update_Cnt']))
                    if vehicle is None:skipped+=1
                    else:
                        if trace_writer is not None:raw_state.update(trace_raw_values(sensor,d))
                        values,conflict=raw_values(d,vehicle,sensor,'strict')
                        if conflict:diagnostic_conflicts[sensor]+=1
                        wave.raw(payload,int(t*1000),sensor)
                        host.raw(g,c,values,int(t*1000))
            elif ident in (0x200,0x201,0x300) and 'legacy' in selected:legacy_rows.append([t,f'0x{ident:X}',len(payload),payload.hex(' ').upper(),'旧录制参考','未回灌；旧8字节300不按新64字节解码'])
        if sum(counts.get(ident,0) for ident in old.RAW_MAP)==skipped:
            raise ValueError('没有实际注入原始回波：全部原始回波早于6F3快照，不能报告完成')
        while tick/1000<=last:
            if tick%20==0:step(tick)
            elif host.ready(tick):host.tick(tick,vehicle=False)
            tick+=10
    keyframes=[]
    if 'trace' in selected:
        with TraceReader(out/'交互诊断记录.sqlite3') as reader:
            keyframes=reader.events(limit=10000)
        (out/'关键帧.json').write_text(json.dumps({'contract':'hostsim-keyframes-v1','source_trace':str(out/'交互诊断记录.sqlite3'),'count':len(keyframes),'frames':keyframes},ensure_ascii=False,indent=2),encoding='utf-8')
    export_checks={}
    for key,name in names.items():
        if key in selected:
            digest,n=input_digest(frames(out/name));context,context_n=input_context_digest(iter_frames(out/name));export_checks[name]=(digest==expected.hexdigest() and n==retained and context==expected_context.hexdigest() and context_n==retained)
            if not export_checks[name]:raise AssertionError(('input fidelity',name))
    if sha(args.asc)!=meta['原Log_SHA256']:raise AssertionError('原Log在运行期间变化')
    meta['发波模式覆盖']=wave.summary()
    (out/'发波模式核验.json').write_text(json.dumps(wave.summary(),ensure_ascii=False,indent=2),encoding='utf-8')
    print('WAVE_MODE_COVERAGE',json.dumps(wave.summary(),ensure_ascii=False),flush=True)
    compute_finished=time.monotonic();excel=report.finish() if report is not None else {}
    if 'pointcloud' in selected:
        write_table(out/'当前点云输出.xlsx','PointCloud真实输出',
                    ['虚拟时间_ms','对象槽位','id','confidence','det_age','det_cntr','height_typ','length_typ',
                     'coor1_x_原始值','coor1_y_原始值','coor2_x_原始值','coor2_y_原始值'],pointcloud_rows,
                    {**meta,'点云来源':'当前实际GstrUssObjMapInfo；16个公开输出对象；原始坐标编码/无效值保持，未当作标注真值'})
    if 'native_coordinates' in selected:write_table(out/'当前系统最近点坐标.xlsx','系统最近点',['虚拟时间_s','组','通道','原生系统距离','原生车辆X','原生车辆Y','原生ODO_X','原生ODO_Y'],native_coords,meta)
    if 'vehicle' in selected:write_table(out/'车身接口.xlsx','车身输入接口',VEHICLE_HEADERS,vehicle_rows,meta)
    if 'pdc' in selected:
        write_output_domains(out/'PDC最终及分区.xlsx',pdc_rows,meta)
    if 'legacy' in selected:write_table(out/'旧输出参考.xlsx','未回灌旧输出',['原始时间_s','ID','长度','原始字节','数据来源','说明'],legacy_rows,meta)
    if dece_book is not None:
        for sheet in dece_sheets.values():style_sheet(sheet)
        dece_book.save(out/'DECE发送结果.xlsx')
    if 'tracking' in selected:write_table(out/'PDC跟踪状态.xlsx','实际跟踪状态',['时间_s', '探头', '运动方向枚举', '有符号移动量_mm', 'Follow数量', '系统距离_mm', '系统连续有效计数', '盲区跟踪布尔', '盲区失效计数', 'Follow0_有效布尔', 'Follow0_连续有效计数', 'Follow0_连续无效计数', '强跟踪0_布尔', '强跟踪0_计数', 'Follow0_距离_mm', 'Follow1_有效布尔', 'Follow1_连续有效计数', 'Follow1_连续无效计数', '强跟踪1_布尔', '强跟踪1_计数', 'Follow1_距离_mm', '测量开始ODO_X_mm', '测量开始ODO_Y_mm'],tracking_rows,meta)
    if 'plot' in selected:old.write_chart(out,plot_rows,pdc_only=True)
    kpi_result=None
    if kpi is not None:
        from pdc_kpi import finish_case
        kpi_result=finish_case(kpi,args.kpi_config,args.asc,out,args.profile,args.kpi_system,args.kpi_road,args.kpi_obstacle,args.kpi_coverage,{'input_sha256':meta['原Log_SHA256'],'head':meta['源码HEAD'],'dll_sha256':meta['DLL_SHA256'],'vehicle_source':vehicle_source,'validity_boundary':validity_boundary,'wave_input':wave.summary()})
    emitted=sorted(p.name for p in out.iterdir() if p.is_file())
    control.finish('completed', last_time_ms=int(last*1000), samples=samples)
    summary={'output_distance_contract':OUTPUT_CONTRACT,'sdw_final_distance_ranges':{k:ranges[k] for k in SDW_FINAL},'status':'completed_with_coverage_gaps','scope':'输出选择不改变算法执行；未选文件不等于原功能已覆盖','input':str(args.asc),'input_sha256':meta['原Log_SHA256'],'asc_files':{key:name for key,name in names.items() if key in selected},'head':host.manifest['head'],'dll_sha256':meta['DLL_SHA256'],'source_count':len(host.manifest['sources']),'profile':args.profile,'duration_s':last-checked.first_timestamp,'start_timestamp_s':checked.first_timestamp,'end_timestamp_s':last,'input_channel':checked.channel,'source_channels':checked.channels,'parser_contract':PARSER_CONTRACT,'source_frames':source_frames,'retained_input_frames':retained,'counts':{hex(k):v for k,v in counts.items()},'ticks':samples,'states':dict(states),'raw_frames_not_injected_before_vehicle_snapshot':skipped,'algorithm_output_sha256':algorithm.hexdigest(),'selected_outputs':meta['所选输出'],'emitted_files':emitted+['summary.json'],'diagnostic_trace':str(out/'交互诊断记录.sqlite3') if 'trace' in selected else None,'control_file':str(args.control) if getattr(args,'control',None) else None,'diagnostic_variable_count':len(trace_definitions)+len(host.native_catalog.entries) if 'trace' in selected else 0,'global_variable_coverage':host.manifest.get('global_variables'),'keyframes_count':len(keyframes),'diagnostic_reads':dict(host.diagnostic_reads),'tracking_stats':tracking_stats,'input_coverage':{'vehicle_source':vehicle_source,'validity_boundary':validity_boundary,'recorded_301_frames':actual_counts.get(0x301,0),'snapshot_injected_frames':snapshot_frames,'raw_error5_work0_conflicts':dict(diagnostic_conflicts),'raw_error5_original_preserved':True},'asc_export_checks':export_checks,'checks':{'input_channel_direction_exact':all(export_checks.values()) if export_checks else None,'input_bytes_and_time_exact':all(export_checks.values()) if export_checks else None,'original_file_unchanged':True,'legacy_outputs_not_injected':True,'real_301_current_getter_and_vehicle_c':bool(actual_counts.get(0x301,0)),'dece_current_source_executed':True,'three_pool_contract_and_dbc_roundtrip':True,'selected_excel_readback':all(x.get('cell_values_verified',False) for x in excel.values()) if excel else None,'original_eight_features_complete':False},'excel':excel,'final_distance_valid_samples':valid['final'],'algorithm_valid_samples':valid['algorithm'],'sdw_valid_samples':valid['sdw'],'distance_ranges':ranges,'compute_and_selected_collection_s':round(compute_finished-start,3),'export_writeback_s':round(time.monotonic()-compute_finished,3),'elapsed_wall_s':round(time.monotonic()-start,3),'metadata':meta,'algorithm_printf_log':str(out/'算法printf.log') if host.manifest.get('printf_capture') else None}
    summary['kpi']=kpi_result
    summary['wave_input']=wave.summary()
    summary['checks']['actual_wave_mode_input_complete']=wave.summary()['input_mode_coverage_complete']
    summary['checks']['vehicle_mode_fidelity_accepted']=False
    summary['current_pointcloud_export_rows']=len(pointcloud_rows)
    summary['current_host_status']=host.status()
    summary['current_input_contract']=host.manifest['contract']
    summary['input_coverage']['skipped_10ms_ticks_before_ready_or_after_expiry']=host.skipped_ticks
    summary['checks']['real_301_current_getter_and_vehicle_c']=False
    summary['checks']['current_401_6F3_public_inputs']=True
    summary['checks']['full_mcu_schedule_executed']=False
    summary['metadata']['工具SHA256'].update({name:sha(ROOT/name) for name in ['capture/current_build.py','capture/current_runtime.py']})
    (out/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({key:summary[key] for key in ['status','selected_outputs','ticks','states','algorithm_output_sha256','elapsed_wall_s','input_coverage']},ensure_ascii=False,indent=2));print('RESULT',out);return 0

def create_parser():
    """参数构造不访问默认DBC；--help及显式DBC不依赖机器历史路径。"""
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--asc',type=Path,required=True)
    parser.add_argument('--dbc',type=Path,default=None)
    parser.add_argument('--channel',type=int,default=None,help='算法输入通道；多通道必须显式选择，不混合总线')
    parser.add_argument('--profile',choices=['controlled','strict'],default='strict')
    parser.add_argument('--control',type=Path,default=None,help='GUI回放控制JSON；只在20ms调度边界暂停/单步')
    parser.add_argument('--break-when',default=None,help='条件停止表达式，例如 algorithm.USS_FML1_Dis > 200')
    parser.add_argument('--playback-speed',type=float,default=0.0,help='interactive replay speed; 0 means unlimited')
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--require-wave-mode',action='store_true',help='验收门禁：缺失/过期模式或模式3待确认时停止；默认仍可诊断旧Log但明确不可验收')
    parser.add_argument('--source-scene',default=None,help='批次传入的真实场景目录名，仅用于命名与来源')
    parser.add_argument('--outputs',default=None,help='逗号分隔输出键；空字符串仅摘要，缺省全部')
    from pdc_kpi import add_arguments
    add_arguments(parser)
    return parser

def record_failure(args,error):
    """只向本次排他创建且仍归属本次运行的目录写失败凭据。"""
    if not getattr(args,'_output_created',False):return
    from engineering_paths import check_export_path
    from project_context import workspace
    out=check_export_path(args.output,workspace())
    try:
        info=out.stat()
        if (info.st_dev,info.st_ino)!=getattr(args,'_output_identity',None):return
        with (out/'failure.json').open('x',encoding='utf-8') as stream:
            json.dump({'status':'failed','error':repr(error)},stream,ensure_ascii=False,indent=2)
    except OSError as failure:
        print('失败凭据未写入（保留现有产物）: '+str(failure),file=sys.stderr)

def main(argv=None):
    """单Log入口；已有目录完全只读，部分产物不当作成功。"""
    args=create_parser().parse_args(argv)
    try:return run(args)
    except ReplayStopped as error:
        ControlChannel(getattr(args,'control',None)).finish('stopped', error=str(error))
        print('REPLAY_STOPPED',str(error),flush=True)
        return 2
    except Exception as error:
        record_failure(args,error)
        try:ControlChannel(getattr(args,'control',None)).finish('failed',error=str(error))
        except (OSError,ValueError):pass
        raise
if __name__=='__main__':raise SystemExit(main())
