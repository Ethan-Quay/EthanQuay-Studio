# -*- coding: utf-8 -*-
"""正常Python只读核验编译来源；冻结进程不自行解密或跳过门禁。作者：阙华庭（Ethan Quay）。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: build/snapshot_verify.py
from pathlib import Path
import argparse
import hashlib
import json
import os
import subprocess
import sys
import traceback
from sim_runtime import bounded,external_tools,hidden_flags
from sync_runtime import clean_environment,resolve_python


def file_digest(path):
    """输入真实文件路径；分块计算读取到的原始字节SHA256；不转码、剥头、改文件，缺失/权限错误直接失败。"""
    digest=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1048576),b''):digest.update(block)
    return digest.hexdigest()


def require_digest(path,expected,label):
    """输入文件、期望SHA和来源说明；全部字节相同才通过；失败给真实路径/两种SHA/保护头提示，不替换或伪造字节。"""
    path=Path(path);actual=file_digest(path)
    if actual==expected:return actual
    with path.open('rb') as stream:prefix=stream.read(16)
    protection='；读取到文件保护容器，请为该正常Python配置公司读取授权' if prefix.startswith(b'%TSD-Header-###%') else ''
    raise ValueError(f'{label}: {path}；期望SHA256={expected}；实际SHA256={actual}{protection}')


def fixture_path(root,row):
    """输入工具根和宿主夹具清单；按相对路径或历史src/compat定位，只读且不越过工具目录。"""
    if row.get('relative'):return bounded(root,row['relative'])
    value=row['file'].replace('\\','/')
    for folder in ('src','compat'):
        marker='/'+folder+'/'
        if marker in value:return bounded(root,folder+'/'+value.split(marker,1)[1])
    raise ValueError('无法解析夹具相对路径')



def verify_raw_sensor_coverage(manifest, mode, selected_repo=None):
    """核验RawSns目录编译覆盖；live额外检测新增/删除C/H，防止未同步的新文件被忽略。"""
    coverage = manifest.get('raw_sensor_build')
    if coverage is None:
        return  # 历史清单仍由原有builder/DLL/源哈希门禁约束。
    from build_v2 import (RAW_SENSOR_DIRECTORY, RAW_SENSOR_DEPENDENCIES,
                          RAW_SENSOR_REQUIRED_FILES, raw_sensor_inventory)
    if coverage.get('directory') != RAW_SENSOR_DIRECTORY:
        raise ValueError('RawSns构建目录不匹配，请重新同步构建')
    sources = set(manifest['sources'])
    recorded = {row['relative'] for row in manifest['files']}
    prefix = RAW_SENSOR_DIRECTORY + '/'
    actual_c = {name for name in sources if name.startswith(prefix) and name.lower().endswith('.c')}
    actual_h = {name for name in recorded if name.startswith(prefix) and name.lower().endswith('.h')}
    recorded_c = {name for name in recorded if name.startswith(prefix) and name.lower().endswith('.c')}
    required = {prefix + name for name in RAW_SENSOR_REQUIRED_FILES}
    if (actual_c != set(coverage.get('c_sources', [])) or
        actual_h != set(coverage.get('header_files', [])) or
        actual_c != recorded_c or not required.issubset(actual_c | actual_h) or
        set(coverage.get('dependency_sources', [])) != set(RAW_SENSOR_DEPENDENCIES) or
        not set(RAW_SENSOR_DEPENDENCIES).issubset(sources & recorded)):
        raise ValueError('RawSns编译覆盖清单不完整，请重新同步构建')
    if mode == 'live':
        repo = Path(selected_repo or manifest['repo'])
        if not repo.is_absolute():
            raise ValueError('正式仓库路径必须绝对路径')
        current = raw_sensor_inventory(repo / 'ASWC/UssModule')
        for key in ('c_sources', 'header_files', 'dependency_sources'):
            if set(current[key]) != set(coverage[key]):
                raise ValueError('RawSns目录文件新增/删除，请先同步构建：' + key)


def verify_local(root,manifest,mode,selected_repo=None):
    """输入工具根/已读清单/live或frozen/可选正式仓库；核验DLL、完整快照、live正式源、夹具和构建器；返回绑定清单SHA的凭据，失败停止，无文件写入。"""
    root=Path(root).resolve()
    if mode not in ('live','frozen'):raise ValueError('未知源码核验模式')
    manifest_path=root/'build/v2/manifest.json';raw=manifest_path.read_bytes();manifest_sha=hashlib.sha256(raw).hexdigest()
    if json.loads(raw.decode('utf-8'))!=manifest:raise ValueError('构建清单在读取后变化，请重新核验')
    if manifest.get('build_exit_code')!=0:raise ValueError('DLL构建退出码无效')
    dll=root/'build/v2/PUBLIC_TARGET_HostSim_v2.dll';require_digest(dll,manifest['dll_sha256'],'DLL build/hash mismatch')
    snapshot=root/'build/current_source'/manifest['source_digest'][:16]
    if not snapshot.exists():snapshot=Path(manifest['snapshot'])
    verify_raw_sensor_coverage(manifest,mode,selected_repo)
    live_count=0
    for row in manifest['files']:
        require_digest(bounded(snapshot,row['relative']),row['compile_sha256'],'编译快照变化')
        if mode=='live':
            source=Path(row['source'])
            if selected_repo:
                target=Path(selected_repo)
                if not target.is_absolute():raise ValueError('正式仓库路径必须绝对路径')
                source=bounded(target,source.relative_to(Path(manifest['repo'])))
            require_digest(source,row['input_sha256'],'正式源码变化/不可用，请先同步构建')
            live_count+=1
    for row in manifest['host_files']:require_digest(fixture_path(root,row),row['sha256'],'宿主夹具变化，请重新构建')
    require_digest(root/'build_v2.py',manifest['build_script_sha256'],'builder changed')
    require_digest(manifest_path,manifest_sha,'构建清单在核验期间变化')
    require_digest(dll,manifest['dll_sha256'],'DLL在核验期间变化')
    if manifest.get('global_variables'):
        from native_symbols import load_catalog
        load_catalog(dll.parent)
    return {'verified':True,'verification':mode,'manifest_sha256':manifest_sha,'source_digest':manifest['source_digest'],
            'dll_sha256':manifest['dll_sha256'],'compile_files':len(manifest['files']),'live_files':live_count,
            'host_files':len(manifest['host_files']),'python_executable':sys.executable}


def verify_snapshot(root,manifest,mode):
    """源模式直接核验；冻结模式仅由选定正常Python只读核验同一清单全部文件，严格检查退出码/凭据/清单与DLL稳定性；不回退、不跳过哈希，不运行算法。"""
    root=Path(root).resolve();selected=os.environ.get('PUBLIC_SIM_REPO')
    if not getattr(sys,'frozen',False):return verify_local(root,manifest,mode,selected)
    script=root/'snapshot_verify.py'
    if not script.is_file():raise FileNotFoundError('缺少源码完整性核验脚本，请完整复制发行目录：'+str(script))
    manifest_path=root/'build/v2/manifest.json';manifest_sha=file_digest(manifest_path)
    python,info=resolve_python(root,os.environ.get('PUBLIC_SIM_VERIFY_PYTHON',''))
    env=clean_environment();env['PUBLIC_SIM_HOME']=str(root);env['PUBLIC_SIM_VERIFY']=mode
    with external_tools():
        result=subprocess.run([str(python),'-u',str(script),'--home',str(root),'--mode',mode,'--manifest-sha256',manifest_sha],
                              cwd=root,env=env,capture_output=True,text=True,encoding='utf-8',errors='strict',timeout=180,creationflags=hidden_flags())
    if result.returncode:raise RuntimeError('源码完整性核验失败（正常Python），退出码'+str(result.returncode)+'\n'+result.stdout+result.stderr)
    try:receipt=json.loads(result.stdout)
    except ValueError as error:raise RuntimeError('源码完整性核验未返回有效JSON，拒绝继续：'+result.stdout+result.stderr) from error
    expected={'verified':True,'verification':mode,'manifest_sha256':manifest_sha,'source_digest':manifest['source_digest'],
              'dll_sha256':manifest['dll_sha256'],'compile_files':len(manifest['files']),
              'live_files':len(manifest['files']) if mode=='live' else 0,'host_files':len(manifest['host_files'])}
    if any(receipt.get(key)!=value for key,value in expected.items()):raise ValueError('源码完整性核验凭据与当前清单不一致，拒绝继续')
    require_digest(manifest_path,manifest_sha,'构建清单在子进程核验后变化')
    require_digest(root/'build/v2/PUBLIC_TARGET_HostSim_v2.dll',manifest['dll_sha256'],'DLL在子进程核验后变化')
    print('SOURCE_VERIFY_PYTHON',str(python),'VERSION',info['version'],'FILES',receipt['compile_files'],'MODE',mode,flush=True)
    return receipt


def main(argv=None):
    """正常Python专用只读入口；输入工具根、核验模式和父进程清单SHA；成功仅输出JSON凭据，失败输出完整堆栈并退出1。"""
    parser=argparse.ArgumentParser();parser.add_argument('--home',type=Path,required=True)
    parser.add_argument('--mode',choices=['live','frozen'],required=True);parser.add_argument('--manifest-sha256',required=True)
    args=parser.parse_args(argv)
    try:
        root=args.home.resolve();path=root/'build/v2/manifest.json';raw=path.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=args.manifest_sha256:raise ValueError('父子进程构建清单SHA不一致')
        receipt=verify_local(root,json.loads(raw.decode('utf-8')),args.mode,os.environ.get('PUBLIC_SIM_REPO'))
        print(json.dumps(receipt,ensure_ascii=False));return 0
    except Exception:
        traceback.print_exc();return 1
if __name__=='__main__':raise SystemExit(main())
