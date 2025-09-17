"""从当前工程源码构建Studio宿主DLL；产物与源码快照仅写本机状态目录。

AI协作草稿，责任工程师待确认。原固件不改；两处GCC语法修复仅作用于
绑定指纹的宿主副本。实际算法及标定来自当前工程，硬件生产者不进入回放。
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: capture/current_build.py
from concurrent.futures import ThreadPoolExecutor
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import time

from project_context import firmware_project_path, project_root, workspace, state_dir, write_json


CONTRACT = 'public-current-recorded-input-v1'


def sha(path):
    """计算普通读取视图指纹，绑定当前源码或产物字节。"""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def safe_project_path(path, allowed_root):
    """解析宿主构建输入并拒绝越出当前固件工程的链接路径。"""
    root = Path(allowed_root).resolve(strict=True)
    resolved = Path(path).expanduser().resolve(strict=True)
    if not resolved.is_relative_to(root):
        raise ValueError('宿主构建输入路径越出当前固件工程：' + str(path))
    return resolved


def source_patch(path, text):
    """仅在宿主源码副本适配已识别的PDC/Noise布局，未知或不一致形态停止。"""
    changes = []
    if path.name == 'PDC_DisFollow_Prg.c':
        start = text.index('static void PDC_MaintainSingleDisFollow(')
        end = text.index('\n}', start)
        function = text[start:end]
        signature_end = function.find('\n{')
        if signature_end < 0 or 'VehicleTypeType LenuVEH_Type' not in function[:signature_end]:
            raise ValueError('PDC车型输入参数布局未知')
        local_count = function.count('    VehicleTypeType LenuVEH_Type;')
        read_count = function.count('    ReadCAN_AppSignal_VEH_Type(&LenuVEH_Type);')
        if local_count == 1 and read_count == 1:
            function = function.replace('    VehicleTypeType LenuVEH_Type;\n', '', 1)
            text = text[:start] + function + text[end:]
            changes.append('宿主副本删除与形参重复的局部声明，保留原公开车型读取')
        elif local_count != 0 or read_count != 0:
            raise ValueError('PDC车型输入实现与已识别布局不一致')
    if path.name == 'NoiseDet_Process.c':
        old = 'LpstrGstrSnsRawData = &GstrSnsRawData;'
        if text.count(old) == 1:
            text = text.replace(old, 'LpstrGstrSnsRawData = &GstrSnsRawData[0][0];')
            changes.append('二维数组取首元素地址，类型匹配且不改正式源码')
        else:
            current_pointer_table = (
                'GpstrNoiseDet_SnsRawData[LeGroup][LenSnsCh] != NULL_PTR' in text
                and 'GpstrNoiseDet_SnsRawData[LeGroup][LenSnsCh]->u16Dis0' in text
            )
            if not current_pointer_table:
                raise ValueError('Noise宿主数据接口布局未知，拒绝应用旧指针补丁')
    return text, changes


def response(path, arguments):
    """保存GCC响应文件，支持中文和空格路径，不经过shell展开。"""
    path.write_text('\n'.join('"' + str(a).replace('\\', '/').replace('"', '\\"') + '"'
                              for a in arguments), encoding='utf-8')


def build(repo=None):
    """编译当前源清单、链接和变量目录；任何失败拒绝发布成功manifest。"""
    if repo is not None:
        candidate=Path(repo).expanduser().resolve(strict=True)
        repo=project_root(candidate)
    else:
        repo=workspace()
    repo = Path(repo).resolve(strict=True)
    firmware_candidate = firmware_project_path(repo)
    if firmware_candidate is None:
        raise ValueError('当前宿主构建仅适配包含PUBLIC_TARGET或EthanQuay_EXAMPLE_MODEL及其USS_BASE、EthanQuay_Driver_Lib的工程')
    firmware = safe_project_path(firmware_candidate, repo)
    from sim_runtime import home
    app = home()
    requested_gcc=os.environ.get('PUBLIC_SIM_GCC','').strip()
    gcc = str(Path(requested_gcc).resolve()) if requested_gcc else shutil.which('gcc')
    if not gcc:
        raise FileNotFoundError('请在工程配置中指定可用的GCC；未自动安装')
    compiler_identity={'path':str(Path(gcc).resolve()), 'sha256':sha(gcc), 'version':subprocess.check_output([gcc,'--version']).decode('utf-8',errors='replace')}
    base = safe_project_path(firmware / 'USS_BASE', firmware)
    aswc = safe_project_path(base / 'ASWC', firmware)
    driver_library = safe_project_path(firmware / 'EthanQuay_Driver_Lib', firmware)
    sources = sorted(p for p in aswc.rglob('*.c')
                     if any(part in ('Algorithm', 'System_Config', 'CAN_SigManage',
                                     'DE_CE_Manage', 'Pdc_Manage', 'ODO_Manage', 'PSL_Manage',
                                     'PointCloud_Manage', 'SnsAPPDiag_Manage') for part in p.parts)
                     or p.name in ('CAN_IL.c', 'SnsRawData_Prg.c', 'SnsRawData_cfg.c'))
    headers = sorted(set(base.rglob('*.h')) | set(driver_library.glob('*.h')))
    entries, payloads = [], {}
    for path in sorted(set(sources + headers)):
        source_path = safe_project_path(path, firmware)
        raw = source_path.read_bytes()
        try:
            text = raw.decode('utf-8-sig')
            encoding = 'utf-8-sig'
        except UnicodeDecodeError:
            text = raw.decode('gb18030')
            encoding = 'gb18030'
        text = text.replace('\r\n', '\n')
        text, changes = source_patch(path, text)
        data = text.encode('utf-8')
        relative = path.relative_to(repo).as_posix()
        entries.append({'source': relative, 'input_sha256': hashlib.sha256(raw).hexdigest(),
                        'compile_sha256': hashlib.sha256(data).hexdigest(), 'host_changes': changes, 'source_encoding': encoding})
        payloads[relative] = data
    host_paths = [app / 'current_host/current_api.c', app / 'current_host/host_platform.h',
                  app / 'compat/host_printf.c', app / 'compat/host_printf.h', app / 'capture/current_build.py']
    host_files = {p.relative_to(app).as_posix(): sha(p) for p in host_paths}
    source_digest = hashlib.sha256(json.dumps([entries, host_files, compiler_identity], sort_keys=True).encode()).hexdigest()
    output = state_dir(repo) / 'current-host/builds' / source_digest[:16]
    local=state_dir(repo)
    if local.resolve()!=local.absolute() or not output.resolve().is_relative_to(local.resolve()):
        raise ValueError('宿主状态目录不能通过目录联接离开本机状态边界')
    output.mkdir(parents=True, exist_ok=True)
    snap = output / 'source'
    for relative, data in payloads.items():
        path = snap / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists() or path.read_bytes() != data:
            path.write_bytes(data)
    includes = sorted({snap / p.relative_to(repo).parent for p in headers})
    flags = ['-std=gnu11', '-O0', '-g', '-ffunction-sections', '-fdata-sections',
             '-Wno-unknown-pragmas', '-fno-asynchronous-unwind-tables', '-fno-unwind-tables', '-include', str(app / 'current_host/host_platform.h')]
    for path in includes:
        flags.extend(['-I', str(path)])
    compile_paths = [snap / p.relative_to(repo) for p in sources] + [app / 'current_host/current_api.c', app / 'compat/host_printf.c']

    def compile_one(item):
        """独立编译单元，签名匹配才复用；返回完整命令及实际退出码。"""
        index, path = item
        obj = output / f'{index}_{path.stem}.o'
        args = [*flags, '-c', str(path), '-o', str(obj)]
        signature = hashlib.sha256(json.dumps(compiler_identity,sort_keys=True).encode() + json.dumps(host_files,sort_keys=True).encode() + (path.relative_to(snap).as_posix() if path.is_relative_to(snap) else str(path)).encode() + json.dumps([arg.replace(str(snap), '<snapshot>') for arg in flags]).encode() + json.dumps([str(p.relative_to(snap)) for p in includes]).encode() + path.read_bytes() + json.dumps([e['compile_sha256'] for e in entries if e['source'].endswith('.h')]).encode() + Path(app / 'current_host/host_platform.h').read_bytes()).hexdigest()
        cache = state_dir(repo) / 'current-host/object-cache'
        cache.mkdir(parents=True, exist_ok=True)
        cached = cache / (signature + '.o')
        if cached.is_file() and cached.with_suffix('.source').is_file() and path.name != 'current_api.c':
            shutil.copyfile(cached, obj)
            return {'source': str(path), 'compiled_source': cached.with_suffix('.source').read_text(), 'object': str(obj), 'exit_code': 0, 'cached': True}
        stamp = obj.with_suffix('.signature')
        if obj.is_file() and stamp.is_file() and stamp.read_text() == signature:
            return {'source': str(path), 'object': str(obj), 'exit_code': 0, 'cached': True}
        rsp = output / f'{index}.rsp'
        response(rsp, args)
        run = subprocess.run([gcc, '@' + str(rsp)], capture_output=True, timeout=90)
        record = {'source': str(path), 'object': str(obj), 'exit_code': run.returncode,
                  'stderr': run.stderr.decode('utf-8', errors='replace')}
        if run.returncode == 0:
            stamp.write_text(signature)
            if path.name != 'current_api.c':
                shutil.copyfile(obj, cached)
                cached.with_suffix('.source').write_text(str(path))
        return record

    print('CURRENT_BUILD', len(sources), 'current sources', flush=True)
    with ThreadPoolExecutor(max_workers=4) as pool:
        compiles = list(pool.map(compile_one, enumerate(compile_paths)))
    report = {'contract': CONTRACT, 'repo': str(repo), 'head': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=repo).decode().strip(),
              'source_digest': source_digest, 'files': entries, 'host_files': host_files,
              'sources': [p.relative_to(repo).as_posix() for p in sources],
              'compiler': compiler_identity,
              'compiles': compiles, 'build_exit_code': 1, 'created': time.time(),
              'scope': '当前应用算法+已录公共输入边界；硬件原始生产者不执行',
              'snapshot': str(snap), 'output': str(output)}
    failed = [r for r in compiles if r['exit_code']]
    if failed:
        write_json(output / 'manifest.json', report)
        for row in failed:
            print(row['source'], row.get('stderr', ''), flush=True)
        return 1
    dll = output / 'PUBLIC_TARGET_HostSim_v2.dll'
    link_args = ['-shared', '-Wl,--gc-sections', '-Wl,--exclude-all-symbols',
                 *[r['object'] for r in compiles], '-o', str(dll), '-lm']
    response(output / 'link.rsp', link_args)
    linked = subprocess.run([gcc, '@' + str(output / 'link.rsp')], capture_output=True, timeout=90)
    report['link'] = {'exit_code': linked.returncode, 'stderr': linked.stderr.decode('utf-8', errors='replace')}
    if linked.returncode:
        print(report['link']['stderr'], flush=True)
        write_json(output / 'manifest.json', report)
        return 1
    for entry in entries:
        if sha(repo / entry['source']) != entry['input_sha256']:
            raise ValueError('构建期间源码变化：' + entry['source'])
    for name, expected in host_files.items():
        if sha(app / name) != expected:
            raise ValueError('构建期间宿主文件变化：' + name)
    report['dll_sha256'] = sha(dll)
    from native_catalog_builder import generate_catalog
    from native_symbols import CATALOG_FILE, NativeCatalog
    units = {row.get('compiled_source', str(path)): (path.relative_to(snap).as_posix() if path.is_relative_to(snap)
                        else 'host/' + path.relative_to(app).as_posix()) for row, path in zip(compiles, compile_paths)}
    catalog = generate_catalog(dll, units, output / CATALOG_FILE)
    expanded = NativeCatalog(catalog)
    report['global_variables'] = {'file': CATALOG_FILE, 'sha256': sha(output / CATALOG_FILE),
                                  'dll_sha256': report['dll_sha256'], 'coverage': catalog['coverage'],
                                  'expanded_variable_count': len(expanded.entries)}
    report['printf_capture'] = {'version': 1}
    print('CURRENT_VARIABLES', len(expanded.entries), flush=True)
    report['build_exit_code'] = 0
    write_json(output / 'manifest.json', report)
    write_json(state_dir(repo) / 'current-host/active.json', {'output': str(output), 'manifest_sha256': sha(output / 'manifest.json')})
    print('CURRENT_DLL_OK', dll, flush=True)
    return 0


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', type=Path)
    raise SystemExit(build(parser.parse_args().repo))
