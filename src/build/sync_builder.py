# -*- coding: utf-8 -*-
"""短路径私有缓存构建宿主，成功后发布到工具目录；正式仓库只读。作者：阙华庭（Ethan Quay）。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: build/sync_builder.py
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
from pathlib import Path
import sys
# 私有Python的._pth可能指向另一发行包；构建必须以本次脚本目录为唯一工具源码优先项。
sys.path.insert(0,str(Path(__file__).resolve().parent))
import argparse
import hashlib
import json
import tempfile
from sim_runtime import home,bounded
from build import read_source


def cache_directory(tool_home,repo,temp_root=None):
    """输入工具/正式仓库和可选临时根；输出按工具路径隔离的稳定短缓存，允许增量复用；拒绝缓存落入正式仓库或越出临时根，不改系统路径。"""
    root=Path(temp_root or tempfile.gettempdir()).resolve();repo=Path(repo).resolve()
    key=hashlib.sha256(str(Path(tool_home).resolve()).casefold().encode('utf-8')).hexdigest()[:12]
    cache=(root/('nvs_'+key)).resolve()
    if not cache.is_relative_to(root) or cache.is_relative_to(repo):raise ValueError('编译缓存不得越界或位于正式仓库内')
    return cache


def copy_file(source,target):
    """输入已选源/目标；完整按字节复制，C/H先校验保护头与文本但不重写其编码；已相同则不写。禁止解密，调用方负责路径归属。"""
    source=Path(source);target=Path(target)
    data=read_source(source)[0] if source.suffix.lower() in ['.c','.h'] else source.read_bytes()
    if not target.is_file() or target.read_bytes()!=data:
        target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(data)


def build_short(tool_home,repo):
    """输入正式仓库和工具路径；在用户短缓存中执行同一build_v2增量构建，成功校验DLL/快照后写回工具；失败保留原产物并返回非0，不写正式仓库。"""
    tool=Path(tool_home).resolve();repo=Path(repo).resolve()
    if tool.is_relative_to(repo):raise ValueError('工具目录不得位于正式仓库内')
    cache=cache_directory(tool,repo);cache.mkdir(parents=True,exist_ok=True)
    for folder in ['src','compat']:
        for source in sorted((tool/folder).rglob('*')):
            if source.is_file() and '__pycache__' not in source.parts:copy_file(source,bounded(cache,source.relative_to(tool)))
    copy_file(tool/'build_v2.py',cache/'build_v2.py')
    print('SYNC_COMPILER_CACHE',str(cache),flush=True)
    import build_v2
    if Path(build_v2.__file__).resolve() != (tool/'build_v2.py').resolve():
        raise ValueError('构建器来源不匹配：禁止使用另一发行包的build_v2.py')
    print('SYNC_BUILDER_SOURCE',str(Path(build_v2.__file__).resolve()),flush=True)
    previous=build_v2.ROOT
    try:
        build_v2.ROOT=cache
        result=build_v2.build_v2(repo)
    finally:build_v2.ROOT=previous
    if result:return result
    output=cache/'build/v2';manifest=json.loads((output/'manifest.json').read_text(encoding='utf-8'))
    dll=output/'PUBLIC_TARGET_HostSim_v2.dll'
    if manifest.get('build_exit_code')!=0 or hashlib.sha256(dll.read_bytes()).hexdigest()!=manifest['dll_sha256']:raise ValueError('短缓存DLL构建/哈希不匹配')
    from native_symbols import load_catalog,CATALOG_FILE
    load_catalog(output)
    snapshot=Path(manifest['snapshot']).resolve()
    if not snapshot.is_relative_to(cache):raise ValueError('缓存快照越界')
    target_snapshot=tool/'build/current_source'/manifest['source_digest'][:16]
    for row in manifest['files']:
        source=bounded(snapshot,row['relative'])
        if hashlib.sha256(source.read_bytes()).hexdigest()!=row['compile_sha256']:raise ValueError('缓存编译快照变化：'+str(source))
    for row in manifest['files']:copy_file(bounded(snapshot,row['relative']),bounded(target_snapshot,row['relative']))
    target=tool/'build/v2';target.mkdir(parents=True,exist_ok=True)
    for name in ['PUBLIC_TARGET_HostSim_v2.dll','PUBLIC_TARGET_HostSim_v2.map','build.log',CATALOG_FILE]:copy_file(output/name,target/name)
    manifest['snapshot']=str(target_snapshot);manifest['compiler_work_directory']=str(cache);manifest['sync_tool_directory']=str(tool)
    temporary=target/'manifest.tmp';temporary.write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8');temporary.replace(target/'manifest.json')
    print('SYNC_CACHE_PUBLISHED',str(target),'FILES',len(manifest['files']),flush=True)
    return 0


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--repo',type=Path,required=True)
    raise SystemExit(build_short(home(),parser.parse_args().repo))
