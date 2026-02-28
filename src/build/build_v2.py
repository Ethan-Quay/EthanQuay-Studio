# -*- coding: utf-8 -*-

"""从当前正式清单构建V2宿主，不修改MCU业务源码。作者：阙华庭（Ethan Quay）。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: build/build_v2.py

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

import hashlib

import json

from pathlib import Path

import re

import subprocess

import time
import os
from sim_runtime import hidden_flags
from sync_runtime import compiler_version,resolve_toolchain,compiler_response_text,clean_environment

import build as legacy

from sim_runtime import home
ROOT=home()


RAW_SENSOR_DIRECTORY = 'ASWC/Ult_Device_Manage/SnsRawDataHandle'
RAW_SENSOR_DEPENDENCIES = ('Modules/algo/adapt/adapt_rawsns.c',)
RAW_SENSOR_REQUIRED_FILES = (
    'SnsRawData_Prg.c', 'SnsRawData_cfg.c', 'SnsRawData_Int.h',
    'SnsRawData_cfg.h', 'SnsRawData_Type.h',
)


def raw_sensor_inventory(source):
    """只读发现RawSns目录全部C/H（含子目录）；必要文件/真实适配器缺失或路径越界即停止，不写正式仓库。"""
    source = Path(source).resolve()
    directory = source / RAW_SENSOR_DIRECTORY
    missing = [str(directory / name) for name in RAW_SENSOR_REQUIRED_FILES
               if not (directory / name).is_file()]
    missing += [str(source / name) for name in RAW_SENSOR_DEPENDENCIES
                if not (source / name).is_file()]
    if missing:
        raise FileNotFoundError('RawSns构建必要文件缺失：' + '；'.join(missing))
    files = []
    for path in directory.rglob('*'):
        if not path.is_file() or path.suffix.lower() not in ('.c', '.h'):
            continue
        if not path.resolve().is_relative_to(directory.resolve()):
            raise ValueError('RawSns构建路径越界：' + str(path))
        files.append(path.relative_to(source).as_posix())
    files.sort(key=lambda value: (value.casefold(), value))
    return {
        'directory': RAW_SENSOR_DIRECTORY,
        'c_sources': [value for value in files if value.lower().endswith('.c')],
        'header_files': [value for value in files if value.lower().endswith('.h')],
        'dependency_sources': list(RAW_SENSOR_DEPENDENCIES),
    }


def collect_sources(source):
    """保留正式PDC/SDW/DECE清单，并编译RawSns目录全部C及真实适配器；稳定排序、去重。"""
    source = Path(source)
    sources = legacy.module_sources(source)
    make = legacy.read_source(source / 'CddPUBLIC_TARGET_Makefile.mak')[1].decode('utf-8').replace('\r', '')
    make = re.sub(r'\\\n', ' ', make)
    match = re.search(r'^DECE_MODULE_FILES\s*:=([^\n]+)', make, re.M)
    if not match:
        raise ValueError('正式清单缺少DECE')
    sources += re.findall(r'\$\(CC_FILE_ROOT\)/ASWC/UssModule/([^\s\\]+\.c)', match[1])
    sources += ['Modules/uss/interface/USS_Interface.c',
                'Modules/uss/interface/USS_Interface_vehicle.c',
                'Modules/uss/interface/USS_Interface_Sensor.c']
    inventory = raw_sensor_inventory(source)
    sources += inventory['c_sources'] + inventory['dependency_sources']
    return list(dict.fromkeys(sources)), inventory


def build_v2(repo):

    """输入仓库路径；输出来源绑定DLL/manifest。失败返回非0，不触发MCU构建。"""

    repo=Path(repo).resolve()
    gcc_path,git_path,_=resolve_toolchain()
    source=repo/'ASWC/UssModule'

    sources,raw_sensor_build=collect_sources(source)
    raw_sensor_build.update({
        'input_boundary': 'recorded_rawsns_snapshot_after_pvdf_adapter',
        'replay_entry_points': ['Ult_Device_PowerOn_Init', 'RawSnsReadSnsRawdata', 'ReadRawSnsUpdateFlagCnt'],
        'pvdf_adapter_compiled': True,
        'pvdf_replayed_from_asc': False,
        'ucl_provider': 'host_unavailable_external_valid_false',
        'note': 'ASC 0x6F4-0x6FF已是RawSns快照；缺少完整上游PVDF/UCL，编译覆盖不等于这些生产分支已执行。',
    })
    print('RAWSNS_BUILD_COVERAGE',len(raw_sensor_build['c_sources']),'C',
          len(raw_sensor_build['header_files']),'H',flush=True)
    print('RAWSNS_REPLAY_BOUNDARY recorded_rawsns; PVDF/UCL producer not replayed',flush=True)

    items=[]

    for path in sorted(set(source.rglob('*.h'))|{source/x for x in sources}):

        data,normalized,encoding=legacy.read_source(path)

        items.append(({'source':str(path),'relative':path.relative_to(source).as_posix(),'input_sha256':legacy.sha(data),'compile_sha256':legacy.sha(normalized),'encoding':encoding,'encoding_only':True},normalized))

    can=repo/'Asr/Cdd/CddCprCps/CddCom_Config'

    for name in ['Com_Type.h','Com_Signal_Can0.h','Com_Interface_Can0.h']:

        path=can/name;data,normalized,encoding=legacy.read_source(path)

        items.append(({'source':str(path),'relative':'platform_can/'+name,'input_sha256':legacy.sha(data),'compile_sha256':legacy.sha(normalized),'encoding':encoding,'encoding_only':True},normalized))

    digest=legacy.sha(json.dumps([(x['relative'],x['compile_sha256']) for x,_ in items]).encode())

    snap=ROOT/'build/current_source'/digest[:16]

    for entry,data in items:

        path=snap/entry['relative'];path.parent.mkdir(parents=True,exist_ok=True)

        if not path.exists() or path.read_bytes()!=data:path.write_bytes(data)

    includes=[ROOT/'compat',ROOT/'src',snap/'platform_can',snap,snap/'Modules',snap/'Modules'/'uss'/'mp']+sorted({(snap/x['relative']).parent for x,_ in items if x['relative'].endswith('.h')})

    gcc=str(gcc_path)

    output=ROOT/'build/v2';output.mkdir(parents=True,exist_ok=True)

    flags=['-x','c','-std=gnu11','-O0','-g','-ffunction-sections','-fdata-sections','-finput-charset=UTF-8','-Wno-unknown-pragmas','-Wno-error=incompatible-pointer-types','-DSYS_USE_SDW=1','-DPDC_HOST_SIM=1','-DPDC_DEMO_FORCE_R_GEAR_ENABLE=0','-DUSS_INTERFACE_PDC_DEMO_VMM_FALLBACK_ENABLE=0']

    for path in includes:flags+=['-I',str(path)]
    flags+=['-include',str(ROOT/'compat/host_printf.h')]


    hostfiles=[{'file':str(x),'relative':x.relative_to(ROOT).as_posix(),'sha256':legacy.sha(x.read_bytes())} for x in sorted((ROOT/'compat').rglob('*')) if x.is_file()]

    hostfiles.append({'file':str(ROOT/'src/host_api_v2.c'),'relative':'src/host_api_v2.c','sha256':legacy.sha((ROOT/'src/host_api_v2.c').read_bytes())})

    manifest={'created':time.strftime('%Y-%m-%d %H:%M:%S'),'schema':2,'replay_input_contract':'vehicle-snapshot-aggregate-status-v1','odo_coordinate_unit':'mm','repo':str(repo),'head':subprocess.check_output([str(git_path),'rev-parse','HEAD'],cwd=repo,creationflags=hidden_flags(),text=True).strip(),'git_status':subprocess.check_output([str(git_path),'status','--short'],cwd=repo,creationflags=hidden_flags(),text=True,encoding='utf-8',errors='replace'),'source_scope':'当前工作区，包括未提交源码；不commit/push','variant':'v2_realgear','raw_sensor_build':raw_sensor_build,'sources':sources,'files':[x for x,_ in items],'snapshot':str(snap),'source_digest':digest,'host_files':hostfiles,'flags':flags,'compiler':compiler_version(gcc),'build_script_sha256':legacy.sha((ROOT/'build_v2.py').read_bytes()),'wave_input':{'contract':'novosns-recorded-wave-v1','source':'6F3 protocol marker + per-RawSns bound mode','unknown_is_valid':False,'actual_operating_enum_is_separate':True},'printf_capture':{'version':1,'method':'host-only forced-include stdio wrappers','file':'算法printf.log','unbuffered':True,'timestamp_unit':'ms','repository_rewritten':False},'hardware_simulated':True,'mcu_build':False,'unimplemented':['NSUC/PVDF producer (ASC input is post-adapter RawSns)','UCL producer (explicit invalid host boundary)','ODO producer','AUTOSAR CAN/COM receive scheduling','XCP/TcpIp','physical performance'],'known_compile_warnings':['沿用V1已记录的APA enum*与uint8*不一致警告，未修改MCU接口；此项不能作为接口验证通过','旧DSI3头pragma在GCC忽略，不运行该驱动'],'missing_raw_fields':['width','confidence','rising_edge_time'],'scope':'真实0x301字节/当前getter/当前车身C接口；当前DECE/PDC/SDW，缺字段边界保留'}

    objects=[];logs=[]

    for index,path in enumerate([snap/x for x in sources]+[ROOT/'compat/uss_diag_report_stub.c',ROOT/'compat/rawsns_ucl_unavailable.c',ROOT/'compat/host_printf.c',ROOT/'src/host_api_v2.c']):

        obj=output/f'{index}_{path.stem}.o';extra=['-DHOSTSIM_PRINTF_IMPLEMENTATION=1'] if path.name=='host_printf.c' else [];cmd=[gcc,*flags,*extra,'-c',str(path),'-o',str(obj)]

        sig=legacy.sha((digest+json.dumps(cmd)+json.dumps([x for x in hostfiles if not x['file'].endswith('host_api_v2.c')])).encode()+path.read_bytes());stamp=obj.with_suffix('.signature')

        if obj.exists() and stamp.exists() and stamp.read_text()==sig:objects.append(obj);print(path.name,'UNCHANGED',flush=True);continue

        rsp=output/(str(index)+'_'+path.stem+'.compile.rsp');rsp.write_text(compiler_response_text(cmd[1:],ROOT),encoding='utf-8')
        result=subprocess.run([gcc,'@'+rsp.relative_to(ROOT).as_posix()],cwd=ROOT,env=clean_environment((gcc_path.parent,git_path.parent)),creationflags=hidden_flags(),capture_output=True,text=True,encoding='utf-8',errors='replace');logs.append(subprocess.list2cmdline(cmd)+'\n'+result.stdout+result.stderr)

        print(path.name,'OK' if result.returncode==0 else 'FAILED',flush=True)

        if result.returncode:

            (output/'build.log').write_text('\n'.join(logs),encoding='utf-8');print(result.stderr);return result.returncode

        stamp.write_text(sig);objects.append(obj)

    cmd=[gcc,'-shared',*[str(x) for x in objects],'-Wl,--no-gc-sections','-Wl,--exclude-all-symbols','-Wl,-Map,'+str(output/'PUBLIC_TARGET_HostSim_v2.map'),'-o',str(output/'PUBLIC_TARGET_HostSim_v2.dll'),'-lm']

    rsp=output/'link.rsp';rsp.write_text(compiler_response_text(cmd[1:],ROOT),encoding='utf-8')
    result=subprocess.run([gcc,'@'+rsp.relative_to(ROOT).as_posix()],cwd=ROOT,env=clean_environment((gcc_path.parent,git_path.parent)),creationflags=hidden_flags(),capture_output=True,text=True,encoding='utf-8',errors='replace');logs.append(result.stdout+result.stderr);print(result.stderr)

    (output/'build.log').write_text('\n'.join(logs),encoding='utf-8');manifest['build_exit_code']=result.returncode

    if result.returncode==0:
        manifest['dll_sha256']=legacy.sha((output/'PUBLIC_TARGET_HostSim_v2.dll').read_bytes())
        from native_catalog_builder import generate_catalog
        from native_symbols import CATALOG_FILE,NativeCatalog
        units={str(snap/name):name for name in sources}
        for name in ['compat/uss_diag_report_stub.c','compat/rawsns_ucl_unavailable.c','compat/host_printf.c','src/host_api_v2.c']:
            units[str(ROOT/name)]='host/'+name
        try:
            catalog=generate_catalog(output/'PUBLIC_TARGET_HostSim_v2.dll',units,output/CATALOG_FILE)
            expanded=NativeCatalog(catalog)
            manifest['global_variables']={'contract':catalog['contract'],'file':CATALOG_FILE,
                'sha256':legacy.sha((output/CATALOG_FILE).read_bytes()),'dll_sha256':manifest['dll_sha256'],
                'coverage':catalog['coverage'],'expanded_variable_count':len(expanded.entries),
                'linked_units':len(catalog['compilation_units']),'link_gc_disabled':True,
                'automatic_locals':'use printf; no fabricated stack values'}
            print('GLOBAL_VARIABLES',len(catalog['roots']),'ROOTS',len(expanded.entries),'VARIABLES',
                  catalog['coverage']['unreadable_roots'],'UNREADABLE',flush=True)
        except Exception as error:
            manifest['build_exit_code']=1
            manifest['global_variable_error']=str(error)
            result.returncode=1
            print('GLOBAL_VARIABLE_CATALOG_FAILED',str(error),flush=True)

    (output/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')

    return result.returncode

if __name__=='__main__':

    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--repo',type=Path,required=True)

    raise SystemExit(build_v2(parser.parse_args().repo))
