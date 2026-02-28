"""One active GUI release, monotonically versioned; published history is immutable."""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: build/release_management.py
from __future__ import annotations
from pathlib import Path
import hashlib,json,re,uuid,os,stat
from app_identity import APP_EXECUTABLE

INDEX_CONTRACT='novosns-latest-release-v1'

def version_tuple(value):
    if not isinstance(value,str) or not re.fullmatch(r'(0|[1-9][0-9]*)[.](0|[1-9][0-9]*)[.](0|[1-9][0-9]*)',value):
        raise ValueError('版本号必须为不带前导零的 major.minor.patch')
    result=tuple(map(int,value.split('.')))
    if any(part>65535 for part in result):raise ValueError('版本号超出Windows文件版本范围')
    return result

def digest(path):
    with Path(path).open('rb')as stream:
        h=hashlib.sha256()
        for block in iter(lambda:stream.read(1024*1024),b''):h.update(block)
    return h.hexdigest()

def _read_index(root,name='latest_package.json'):
    path=Path(root)/'release'/name
    if not path.is_file():return None
    data=json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(data,dict):raise ValueError('发行索引格式错误')
    return data

def assert_version_advance(root,version):
    current=_read_index(root);new=version_tuple(version)
    if current is None:return
    previous=current.get('version')
    if previous is None:
        package=Path(current.get('directory',''))
        previous=json.loads((package/'发行版本.json').read_text(encoding='utf-8-sig'))['version']
    if new<=version_tuple(previous):raise ValueError('更新必须递增版本号；当前 '+previous+'，准备发布 '+version)

def _package(root,package):
    """在解析链接前检查发行目录边界，兼容Python3.10并校验实际EXE哈希。"""
    release=Path(root).resolve()/'release'
    lexical=Path(os.path.abspath(package))
    if not lexical.is_relative_to(release) or lexical==release:
        raise ValueError('发行目录必须位于当前工具release内')
    cursor=lexical
    while cursor!=release.parent:
        if cursor.exists() or cursor.is_symlink():
            flags=getattr(cursor.lstat(),'st_file_attributes',0)
            if cursor.is_symlink() or flags & getattr(stat,'FILE_ATTRIBUTE_REPARSE_POINT',0x400):
                raise ValueError('发行目录不接受符号链接或联接')
        cursor=cursor.parent
    package=lexical.resolve()
    exe=package/APP_EXECUTABLE
    if not exe.is_file():raise FileNotFoundError(exe)
    meta=json.loads((package/'发行版本.json').read_text(encoding='utf-8-sig'))
    version_tuple(meta.get('version'))
    actual=digest(exe)
    if meta.get('exe_sha256')!=actual:raise ValueError('EXE与发行元数据哈希不一致')
    return release,package,exe,meta,actual

def _atomic(path,data):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    try:
        temp.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
        temp.replace(path)
    finally:
        try:temp.unlink()
        except FileNotFoundError:pass

def _index(root,package,*,verified,acceptance=None):
    release,package,exe,meta,actual=_package(root,package)
    data={'contract':INDEX_CONTRACT,'version':meta['version'],'directory':str(package),'exe':str(exe),
          'relative_directory':package.relative_to(release).as_posix(),'exe_sha256':actual,
          'source_files':len(meta.get('tool_source_files',[])),'verified':verified}
    if acceptance is not None:
        data['acceptance']=str(acceptance)
        data['relative_acceptance']=Path(acceptance).resolve().relative_to(package).as_posix()
    return data

def record_candidate(root,package):
    data=_index(root,package,verified=False)
    assert_version_advance(root,data['version'])
    _atomic(Path(root)/'release/candidate_package.json',data)
    return data

def publish_latest(root,package,acceptance):
    root=Path(root).resolve();package=Path(os.path.abspath(package));acceptance=Path(acceptance).resolve()
    if not acceptance.is_relative_to(package):raise ValueError('验收记录必须随发行目录保存')
    receipt=json.loads(acceptance.read_text(encoding='utf-8-sig'))
    if receipt.get('passed')is not True:raise ValueError('验收未通过，不能切换最新版')
    data=_index(root,package,verified=True,acceptance=acceptance)
    if receipt.get('version')!=data['version']:raise ValueError('验收记录版本与软件不一致')
    if receipt.get('exe_sha256')!=data['exe_sha256']:raise ValueError('验收记录不是当前EXE')
    assert_version_advance(root,data['version'])
    _atomic(root/'release/latest_package.json',data)
    candidate=_read_index(root,'candidate_package.json')
    if candidate and candidate.get('exe_sha256')==data['exe_sha256']:(root/'release/candidate_package.json').unlink()
    return data

def resolve_latest(root):
    root=Path(root).resolve();data=_read_index(root)
    if not data or data.get('verified')is not True:raise ValueError('没有已验收的最新发行版')
    relative=data.get('relative_directory')
    package=root/'release'/relative if relative else Path(data.get('directory',''))
    release,package,exe,meta,actual=_package(root,package)
    if data.get('version')!=meta['version']or data.get('exe_sha256')!=actual:raise ValueError('最新索引与发行包不一致')
    return exe
