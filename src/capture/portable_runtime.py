# -*- coding: utf-8 -*-
"""发行包私有CPython运行时安装；仅打包阶段执行，不修改系统Python。作者：阙华庭（Ethan Quay）。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: capture/portable_runtime.py
from pathlib import Path
import hashlib
import importlib.metadata
import json
import zipfile

VERSION='3.13.13'
ARCHIVE='python-3.13.13-embed-amd64.zip'
SHA256='8766a8775746235e23cf5aee5027ab1060bb981d93110577adcf3508aa0cbd55'
SOURCE='https://www.python.org/ftp/python/3.13.13/python-3.13.13-embed-amd64.zip'


def install(archive,app):
    """输入官方运行时压缩包和新发行目录；校验官方SHA及ZIP路径后复制私有runtime并配置仅本包导入路径；失败停止打包，不访问网络，不解密文件。"""
    archive=Path(archive);app=Path(app).resolve()
    if not archive.is_file():raise FileNotFoundError('请先从Python官网取得并校验运行时：'+str(archive))
    if hashlib.sha256(archive.read_bytes()).hexdigest()!=SHA256:raise ValueError('私有Python运行时SHA256不符合官方固定版本')
    root=app/'runtime/python';root.mkdir(parents=True,exist_ok=False)
    with zipfile.ZipFile(archive) as bundle:
        for item in bundle.infolist():
            relative=Path(item.filename)
            if relative.is_absolute() or '..' in relative.parts or not (root/relative).resolve().is_relative_to(root):raise ValueError('运行时ZIP路径越界')
            if item.is_dir():continue
            target=root/relative;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(bundle.read(item))
    # 私有解释器用于同步/校验；构建依赖随 engine 分发，不借用系统 site-packages。
    (root/'python313._pth').write_text('python313.zip\n.\n../../engine\n',encoding='utf-8')
    if not (root/'python.exe').is_file() or not (root/'LICENSE.txt').is_file():raise ValueError('官方运行时文件或许可证缺失')
    return {'version':VERSION,'architecture':'Windows x64','archive_sha256':SHA256,'source':SOURCE,'license':'runtime/python/LICENSE.txt','path_config':'python313._pth: stdlib + runtime + relative engine; no site'}


BUILD_DEPENDENCY = ('pyelftools', '0.32', 'elftools')


def install_build_dependencies(engine):
    """Bundle the pinned pure-Python DWARF parser for fully offline sync builds.

    Only packaging reads the developer environment. The installed interpreter uses
    engine via its relative ._pth and never pip, network or system site-packages.
    Validate all inputs before creating dependency output directories.
    """
    name, version, package = BUILD_DEPENDENCY
    distribution = importlib.metadata.distribution(name)
    if distribution.version != version:
        raise ValueError(f'便携构建依赖必须为 {name}=={version}，当前为 {distribution.version}')
    engine = Path(engine).resolve()
    package_root = Path(distribution.locate_file(package)).resolve()
    selected = []
    metadata = []
    for item in distribution.files or ():
        relative = Path(str(item))
        if relative.is_absolute() or '..' in relative.parts:
            continue
        if relative.parts and relative.parts[0] == package and '__pycache__' not in relative.parts:
            source = Path(distribution.locate_file(item)).resolve()
            if not source.is_relative_to(package_root):
                raise ValueError('便携构建依赖路径越界')
            selected.append((relative, source))
        elif len(relative.parts) == 2 and relative.parts[0] == f'{name}-{version}.dist-info' and relative.name in ('LICENSE', 'METADATA', 'WHEEL', 'top_level.txt'):
            metadata.append((relative, Path(distribution.locate_file(item)).resolve()))
    names = {p.as_posix() for p, _ in selected}
    required = (f'{package}/__init__.py', f'{package}/dwarf/dwarfinfo.py')
    if not all(path in names for path in required):
        raise ValueError('pyelftools 构建依赖不完整')
    license_path = f'{name}-{version}.dist-info/LICENSE'
    if license_path not in {p.as_posix() for p, _ in metadata}:
        raise ValueError('pyelftools 许可证缺失，停止打包')
    files = selected + metadata
    payloads = [(relative, source.read_bytes()) for relative, source in files]
    if any((engine / relative).exists() for relative, _ in payloads) or (engine/'build_dependencies.json').exists():
        raise FileExistsError('便携构建依赖输出已存在，不覆盖已有发行内容')
    engine.mkdir(parents=True, exist_ok=True)
    hashes = {}
    for relative, data in payloads:
        target = engine / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        hashes[relative.as_posix()] = hashlib.sha256(data).hexdigest()
    result = {'name': name, 'version': version, 'license': license_path,
              'import_path': package, 'file_count': len(hashes), 'files_sha256': hashes,
              'runtime_scope': 'bundled engine only; no pip/network/system site-packages'}
    (engine/'build_dependencies.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    return result
