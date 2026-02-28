# -*- coding: utf-8 -*-
"""构建随当前仓库使用的Studio EXE候选包。作者：阙华庭（Ethan Quay）。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: build/build_gui_exe.py
from pathlib import Path
import argparse
import datetime as dt
import hashlib
import importlib.metadata
import json
import os
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
MODULE_FOLDERS = ('core', 'agent', 'replay', 'capture', 'analysis', 'a2l', 'tools_pages', 'build')
for folder in reversed(MODULE_FOLDERS):
    sys.path.insert(0, str(ROOT / folder))
sys.path.append(str(ROOT))
from sim_runtime import hidden_flags
from project_context import state_dir
from app_identity import APP_EXECUTABLE
import app_identity as identity

BOARD_TOOL_FILES = ('README.md', 'pdc_xcp_gui.py', 'replay_capture_core.py',
                    'record_replay_asc.py', 'prepare_vehicle_replay_asc.py')


def copy_file(source, target):
    """复制已选择的资源并核对字节指纹，失败保留异常。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    raw = source.read_bytes()
    target.write_bytes(raw)
    if target.read_bytes() != raw:
        raise IOError('发行资源复制校验失败：' + str(source))


def copy_board_tool_sources(repo, engine):
    """通过维护中的定位接口复制板载工具源码，保持明确的文件白名单。"""
    from board_tool_bridge import resolve_tool_directory
    source = resolve_tool_directory(repo)
    files = {}
    for name in BOARD_TOOL_FILES:
        copy_file(source / name, Path(engine) / 'board_tools' / name)
        files[name] = hashlib.sha256((source / name).read_bytes()).hexdigest()
    return {'source_root': str(source), 'files_sha256': files,
            'scope': 'board_tools package; captures and private configuration excluded'}


def copy_a2l_assets(engine):
    """复制当前A2L协议模板和来源说明，使用实际应用资源目录。"""
    files = {}
    for name in ('novosns_tricore.a2l.in', 'provenance.json', 'README.md'):
        relative = Path('assets/a2l') / name
        source = ROOT / relative
        if source.is_file():
            copy_file(source, Path(engine) / relative)
            files[relative.as_posix()] = hashlib.sha256(source.read_bytes()).hexdigest()
    return {'files_sha256': files, 'requires_external_generator': not bool(files), 'ecu_write': False}


def resource_files():
    """枚举应用代码和静态资源，构建目录仅包含维护中的Python入口。"""
    folders = (*MODULE_FOLDERS, 'qt_ui', 'board_tools', 'current_host', 'compat', 'assets', 'scripts', 'tests', 'docs', 'src')
    suffixes = {'.py', '.c', '.h', '.md', '.json', '.ini', '.txt', '.in', '.dbc', '.bat'}
    selected = set()
    for folder in folders:
        directory = ROOT / folder
        paths = directory.glob('*.py') if folder == 'build' else directory.rglob('*')
        for path in paths:
            if path.is_file() and path.suffix.lower() in suffixes and not any(
                    part.startswith('.') or part == '__pycache__' for part in path.relative_to(ROOT).parts):
                selected.add(path.relative_to(ROOT))
    for name in ('pdc_kpi_v3.ini', 'legacy_excel_schema.json', 'APPLICATION_PROVENANCE.json'):
        candidate = ROOT / name
        if candidate.is_file():
            selected.add(Path(name))
    return sorted(selected)


def build_package(output_root=None):
    """构建带当前模块、资源及DLL来源的仓库配套候选包，保留人工发布门禁。"""
    from sim_app import APP_VERSION
    from current_runtime import active_build
    from release_management import assert_version_advance, record_candidate
    importlib.metadata.version('pyinstaller')
    release_root = Path(output_root).resolve() if output_root is not None else state_dir()
    assert_version_advance(release_root, APP_VERSION)
    dll, manifest = active_build()
    stamp = dt.datetime.now().strftime('%Y%m%d_%H%M%S_%f')
    out = release_root / 'release' / ('Studio_V' + APP_VERSION + '_' + stamp)
    work = release_root / 'package-build' / stamp
    if out.exists() or work.exists():
        raise FileExistsError('发行目录已存在')
    work.mkdir(parents=True)
    out.mkdir(parents=True)
    command = [sys.executable, '-m', 'PyInstaller', '--noconfirm', '--onedir', '--windowed',
               '--name', Path(APP_EXECUTABLE).stem, '--distpath', str(out),
               '--workpath', str(work / 'cache'), '--specpath', str(work)]
    for folder in MODULE_FOLDERS:
        command += ['--paths', str(ROOT / folder)]
        for module in sorted((ROOT / folder).glob('*.py')):
            if module.stem != '__init__':
                command += ['--hidden-import', module.stem]
    command += ['--paths', str(ROOT), '--collect-submodules', 'board_tools', '--collect-submodules', 'qt_ui', '--collect-submodules', 'tests']
    command += ['--hidden-import', 'tests']
    for module in sorted((ROOT / 'tests').glob('*.py')):
        if module.stem != '__init__':
            command += ['--hidden-import', 'tests.' + module.stem]
    command += ['--hidden-import', 'replay.replay', '--hidden-import', 'build.build']
    for package in ('cantools', 'openpyxl', 'elftools'):
        command += ['--collect-submodules', package]
    for distribution in ('cantools', 'openpyxl', 'pyelftools'):
        command += ['--recursive-copy-metadata', distribution]
    # EXE 文件属性内嵌作者与版权；与关于页/发行元数据共用 app_identity 的署名。
    from app_identity import APP_NAME,AUTHOR_NAME,AUTHOR_PINYIN,AUTHOR_EN,AUTHOR_ROLE
    import app_identity as identity
    file_version=tuple(int(part) for part in APP_VERSION.split('.'))+(0,)
    (work/'version_info.py').write_text(f'''VSVersionInfo(
  ffi=FixedFileInfo(filevers={file_version}, prodvers={file_version}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([
      StringTable('080404b0', [
        StringStruct('CompanyName', '{AUTHOR_NAME} ({AUTHOR_PINYIN})'),
        StringStruct('FileDescription', '{APP_NAME} 离线仿真工作台'),
        StringStruct('FileVersion', '{APP_VERSION}'),
        StringStruct('InternalName', 'EthanQuay_ETHANQUAY_PublicTarget_Studio'),
        StringStruct('LegalCopyright', 'Copyright (C) {identity.COPYRIGHT_YEAR} {AUTHOR_NAME} ({AUTHOR_PINYIN} / {AUTHOR_EN}). All rights reserved.'),
        StringStruct('OriginalFilename', 'EthanQuay_ETHANQUAY_PublicTarget_Studio.exe'),
        StringStruct('ProductName', '{APP_NAME}'),
        StringStruct('ProductVersion', '{APP_VERSION}'),
        StringStruct('Comments', '作者：{AUTHOR_NAME} {AUTHOR_PINYIN} / {AUTHOR_EN}；{identity.LICENSE_HEADLINE}'),
      ])
    ]),
    VarFileInfo([VarStruct('Translation', [2052, 1200])]),
  ]
)''', encoding='utf-8')
    command+=['--version-file',str(work/'version_info.py')]

    command += [str(ROOT / 'core/studio_exe.py')]
    environment = dict(os.environ, PYTHONIOENCODING='utf-8')
    with (work / 'pyinstaller.log').open('w', encoding='utf-8') as log:
        result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT,
                                creationflags=hidden_flags(), env=environment)
    if result.returncode:
        raise RuntimeError('EXE构建失败，日志见 ' + str(work / 'pyinstaller.log'))
    app = out / Path(APP_EXECUTABLE).stem
    executable = app / APP_EXECUTABLE
    if not executable.is_file():
        raise FileNotFoundError('构建未生成预期EXE：' + str(executable))
    engine = app / 'engine'
    sources = resource_files()
    for relative in sources:
        copy_file(ROOT / relative, engine / relative)
    a2l = copy_a2l_assets(engine)
    board = copy_board_tool_sources(manifest['repo'], engine)
    copy_file(dll, app / 'host-provenance' / dll.name)
    copy_file(dll.parent / 'manifest.json', app / 'host-provenance/manifest.json')
    copy_file(ROOT.parent / 'README.md', app / '使用说明.md')
    metadata = {'version': APP_VERSION, 'created': dt.datetime.now().astimezone().isoformat(),
                'author': identity.AUTHOR_LINE, 'copyright': identity.COPYRIGHT,
                'source_head': manifest['head'], 'dll_sha256': manifest['dll_sha256'],
                'exe_sha256': hashlib.sha256(executable.read_bytes()).hexdigest(),
                'tool_source_files': [path.as_posix() for path in sources],
                'a2l_generator': a2l, 'board_capture_tool': board,
                'runtime_mode': 'current repository; live source verification',
                'requirements': '放在完整工程内运行；宿主重建使用本机GCC/Git，A2L及检查脚本使用获准的本机Python',
                'components': {name: importlib.metadata.version(name) for name in
                               ('pyinstaller', 'cantools', 'openpyxl', 'pyelftools')}}
    (app / '发行版本.json').write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    record_candidate(release_root, app)
    print('PACKAGE_CANDIDATE_READY', app, flush=True)
    return 0


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-root', type=Path)
    raise SystemExit(build_package(parser.parse_args().output_root))
