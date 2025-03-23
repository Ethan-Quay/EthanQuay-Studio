"""Studio仓库定位、依赖诊断与本机状态；AI协作草稿，责任工程师待确认。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: core/project_context.py
from __future__ import annotations

import importlib
import importlib.metadata
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import sys
import tempfile
from contextlib import contextmanager
from contextvars import ContextVar


_REQUEST_PROJECT = ContextVar('studio_request_project', default=None)


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 project_request。
@contextmanager
def project_request(root):
    """固定本次后台请求的工程根，退出请求后恢复调用者上下文。"""
    public_token = _REQUEST_PROJECT.set(Path(root).resolve())
    try:
        yield
    finally:
        _REQUEST_PROJECT.reset(public_token)


FIRMWARE_PROJECT_NAMES = ('PUBLIC_TARGET', 'EthanQuay_EXAMPLE_MODEL')


DEPENDENCIES = {'cantools': ('cantools', '44.2.0'),
                'openpyxl': ('openpyxl', '3.1.5'),
                'elftools': ('pyelftools', '0.32')}


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 workspace。
def workspace(start=None):
    """定位本产品根目录，或验证调用方显式提供的固件工程根目录。"""
    if start is None:
        public_origin = Path(__file__).resolve()
        for public_candidate in (public_origin, *public_origin.parents):
            if ((public_candidate / "PUBLIC_PROTOCOL.md").is_file()
                    and (public_candidate / "start.py").is_file()):
                return public_candidate
        raise FileNotFoundError("找不到包含PUBLIC_PROTOCOL.md和start.py的Studio产品目录。")

    public_origin = Path(start).expanduser().resolve()
    if public_origin.is_file():
        public_origin = public_origin.parent
    for public_candidate in (public_origin, *public_origin.parents):
        product_root = ((public_candidate / "PUBLIC_PROTOCOL.md").is_file()
                        and (public_candidate / "start.py").is_file())
        firmware_root = bool(_firmware_project_paths(public_candidate))
        if product_root or firmware_root:
            return public_candidate
    raise FileNotFoundError("所选目录既不是Studio产品目录，也不包含PUBLIC_TARGET/USS_BASE或EthanQuay_EXAMPLE_MODEL/USS_BASE。")


# 阙华庭（Quehuating）维护核对点，关联实现 project_root。
def project_root(start=None):
    """定位通用项目仓库，不代表该项目已有回放或宿主构建适配器。"""
    if start is None:
        return workspace()

    origin = Path(start).expanduser().resolve(strict=True)
    if origin.is_file():
        origin = origin.parent
    if not origin.is_dir():
        raise ValueError("所选项目路径不是目录。")

    for candidate in (origin, *origin.parents):
        product_root = ((candidate / "PUBLIC_PROTOCOL.md").is_file()
                        and (candidate / "start.py").is_file())
        firmware_root = bool(_firmware_project_paths(candidate))
        if product_root or firmware_root or (candidate / ".git").exists():
            return candidate
    return origin


# 阙华庭（Quehuating）维护核对点，关联实现 _firmware_project_paths。
def _firmware_project_paths(root):
    """返回已明确支持的固件项目目录，要求源码和驱动库同时存在。"""
    root = Path(root).resolve()
    return [root / name for name in FIRMWARE_PROJECT_NAMES
            if (root / name / 'USS_BASE').is_dir()]


# 阙华庭（Quehuating）维护核对点，关联实现 firmware_project_path。
def firmware_project_path(repo):
    """定位当前Studio已适配的单一固件项目，多个匹配时停止构建。"""
    root = project_root(repo)
    if root.name in FIRMWARE_PROJECT_NAMES and (root / 'USS_BASE').is_dir():
        return root if (root / 'EthanQuay_Driver_Lib').is_dir() else None
    projects = _firmware_project_paths(root)
    if len(projects) > 1:
        raise ValueError('工程内存在多个已支持固件目录，无法自动确定构建目标')
    if projects and not (projects[0] / 'EthanQuay_Driver_Lib').is_dir():
        return None
    return projects[0] if projects else None


# 阙华庭（Quehuating）维护核对点，关联实现 current_project_root。
def current_project_root():
    """读取已通过Studio导入登记的项目；普通固件路径仍保持产品工作区隔离。"""
    fixed = _REQUEST_PROJECT.get()
    if fixed is not None:
        return fixed
    product = workspace()
    settings = state_dir(product) / 'gui_settings.json'
    if not settings.is_file():
        return product
    try:
        saved = json.loads(settings.read_text(encoding='utf-8-sig'))
        selected = saved.get('repo') if isinstance(saved, dict) else None
        if not selected:
            return product
        selected = project_root(selected)
        identity = hashlib.sha256(str(selected).encode('utf-8')).hexdigest()[:16]
        manifest = state_dir(product) / 'projects' / (identity + '.json')
        imported = json.loads(manifest.read_text(encoding='utf-8'))
        if imported.get('schema') == 1 and Path(imported.get('root', '')).resolve() == selected:
            return selected
        return product
    except (OSError, ValueError, TypeError, AttributeError):
        return product

# 来源比对定位到 state_dir，项目维护署名为阙华庭（Quehuating）。
def state_dir(repo=None):
    """返回本仓库被Git忽略的本机状态目录；不创建目录，不继承其他机器绝对路径。"""
    return (Path(repo).resolve() if repo is not None else workspace()) / '.public-studio'


# 阙华庭（Quehuating）维护核对点，关联实现 default_sync_python。
def default_sync_python(repo_root, current_python, *, frozen=False):
    """输入产品根目录和当前解释器；返回优先使用的同步Python，不安装依赖或改写环境。"""
    if frozen:
        return ''
    configured = os.environ.get('PUBLIC_STUDIO_PYTHON', '').strip()
    if configured and Path(configured).is_file():
        return str(Path(configured).resolve())
    executable = 'python.exe' if os.name == 'nt' else 'python'
    private_python = state_dir(repo_root) / 'venv' / ('Scripts' if os.name == 'nt' else 'bin') / executable
    if private_python.is_file():
        return str(private_python.resolve())
    return current_python


# 来源比对定位到 bounded，项目维护署名为阙华庭（Quehuating）。
def bounded(root, relative):
    """解析项目相对路径，拒绝绝对路径与越界；不写入文件。"""
    root = Path(root).resolve()
    relative = Path(relative)
    target = (root / relative).resolve()
    if relative.is_absolute() or not target.is_relative_to(root):
        raise ValueError('Studio路径越界：' + str(relative))
    return target


# 来源比对定位到 build_inputs，项目维护署名为阙华庭（Quehuating）。
def build_inputs(repo):
    """返回当前工程Debug产物的真实相对位置；文件缺失留给诊断，不伪造产物。"""
    root = project_root(repo)
    firmware = firmware_project_path(root)
    if firmware is None:
        firmware = root / 'PUBLIC_TARGET'
    base = firmware / 'Debug/PUBLIC_TARGET'
    return {'elf': base.with_suffix('.elf'), 'map': base.with_suffix('.map'),
            'hex': firmware / 'Debug' / (firmware.name + '.hex')}


# 来源比对定位到 defaults，项目维护署名为阙华庭（Quehuating）。
def defaults(tool_home):
    """生成当前机器初始设置；源码从仓库定位，工具从PATH获取，不选择旧示例DBC。"""
    repo = workspace()
    local = state_dir(repo)
    return {'repo': str(repo), 'gcc': shutil.which('gcc.exe') or shutil.which('gcc') or '',
            'git': shutil.which('git.exe') or shutil.which('git') or '',
            'output': str(local / 'results'), 'log_root': '', 'dbc': '',
            'verification': 'live', 'profile': 'strict',
            'sync_python': default_sync_python(repo, sys.executable, frozen=getattr(sys, 'frozen', False)),
            'kpi_config': str(Path(tool_home) / 'pdc_kpi_v3.ini'),
            'board_capture_dir': str(local / 'capture'),
            'board_replay_dir': str(local / 'board_replay')}


# 来源比对定位到 normalize_settings，项目维护署名为阙华庭（Quehuating）。
def normalize_settings(saved, tool_home):
    """完整校验配置类型与相对路径后返回新副本，不修改传入配置或Tk状态。"""
    if not isinstance(saved, dict):
        raise ValueError('Studio配置必须是JSON对象')
    current = defaults(tool_home)
    saved = dict(saved)
    warnings = []
    strings = ('repo', 'gcc', 'git', 'sync_python', 'output', 'log_root', 'dbc',
               'kpi_config', 'board_a2l', 'board_dbc', 'board_capture_dir',
               'board_replay_dir', 'profile', 'verification', 'run_mode',
               'debug_condition', 'debug_condition_key', 'debug_condition_op',
               'debug_condition_value', 'debug_speed', 'kpi_system', 'kpi_road',
               'kpi_obstacle', 'kpi_source')
    for key in strings:
        if key in saved and not isinstance(saved[key], str):
            raise ValueError(key + '必须是字符串')
    for key in ('require_wave_mode', 'kpi_coverage'):
        if key in saved and not isinstance(saved[key], bool):
            raise ValueError(key + '必须是布尔值')
    if 'timeout' in saved:
        value = saved['timeout']
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ValueError('timeout必须是正整数秒数')
    for key in ('outputs', 'debug_curves'):
        if key in saved and (not isinstance(saved[key], list)
                or any(not isinstance(item, str) for item in saved[key])):
            raise ValueError(key + '必须是字符串数组')
    network = saved.get('board_network', {})
    if not isinstance(network, dict):
        raise ValueError('board_network必须是JSON对象')
    for key in ('local_ip', 'remote_ip', 'local_port', 'remote_port'):
        if key not in network:
            continue
        value = network[key]
        if not isinstance(value, (str, int)) or isinstance(value, bool):
            raise ValueError('网络参数类型不合法：' + key)
        if key.endswith('port') and (not str(value).isdigit() or not 0 <= int(value) <= 65535):
            raise ValueError('网络端口必须在0到65535之间：' + key)
    if saved.get('run_mode', 'debug') not in ('debug', 'batch', 'kpi_direct'):
        raise ValueError('不支持的run_mode')
    selected_repo = saved.get('repo')
    if selected_repo:
        try:
            saved['repo'] = str(project_root(selected_repo))
        except (FileNotFoundError, OSError, ValueError):
            warnings.append('原工程目录不再是有效的Studio或固件工程根目录，请重新选择：' + selected_repo)
            saved['repo'] = current['repo']
    old_repo = Path(saved.get('repo') or current['repo'])
    moved = old_repo.resolve() != Path(current['repo']).resolve()
    for key in ('output', 'log_root', 'dbc', 'kpi_config', 'board_a2l', 'board_dbc',
                'board_capture_dir', 'board_replay_dir'):
        value = saved.get(key)
        if not value:
            continue
        candidate = Path(value)
        if not candidate.is_absolute():
            if key in ('output', 'board_capture_dir', 'board_replay_dir'):
                base = state_dir(current['repo']) / 'results'
                saved[key] = str(bounded(base, candidate))
            else:
                saved[key] = str(bounded(current['repo'], candidate))
            candidate = Path(saved[key])
        if candidate.is_absolute() and candidate.is_relative_to(old_repo):
            saved[key] = str(bounded(current['repo'], candidate.relative_to(old_repo)))
        elif not candidate.exists() and (moved or key not in ('output', 'board_capture_dir', 'board_replay_dir')):
            warnings.append(key + '原路径已不存在，请重新选择：' + str(value))
            saved[key] = current.get(key, '')
    if not saved.get('sync_python'):
        saved['sync_python'] = current['sync_python']
    for key in ('gcc', 'git', 'sync_python'):
        if saved.get(key) and not Path(saved[key]).is_file():
            warnings.append(key + '原工具路径已不存在，重新检测本机环境')
            saved.pop(key)
    current.update(saved)
    return current, warnings


# 来源比对定位到 load_settings，项目维护署名为阙华庭（Quehuating）。
def load_settings(tool_home):
    """损坏配置保留原文件并返回当前仓库默认值与警告，保证仍可进入界面重新配置。"""
    current = defaults(tool_home)
    path = state_dir(current['repo']) / 'gui_settings.json'
    if not path.exists():
        return current, []
    try:
        saved = json.loads(path.read_text(encoding='utf-8-sig'))
        return normalize_settings(saved, tool_home)
    except (OSError, ValueError, TypeError) as error:
        return current, ['本机配置未采用，请重新配置；原文件保留：' + str(path) + '；' + str(error)]


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 host_blockers。
def host_blockers(repo):
    """所选固件工程具备源码时再核对宿主，不阻止产品界面独立启动。"""
    repo = project_root(repo)
    try:
        firmware = firmware_project_path(repo)
    except ValueError as error:
        return [str(error)]
    if firmware is None:
        return ['回放与仿真宿主当前仅适配PUBLIC_TARGET和EthanQuay_EXAMPLE_MODEL工程布局；通用项目已载入，但尚无对应宿主适配器']
    try:
        from current_runtime import active_build
        active_build(repo)
    except (OSError, ValueError, KeyError, ImportError) as error:
        return ['当前工程宿主需要构建或更新：' + str(error)]
    return []


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 require_current_host。
def require_current_host(repo):
    """离线回放只有当前DLL和源码一致才放行；不使用旧DLL或静默冻结回退。"""
    issues = host_blockers(repo)
    if issues:
        raise RuntimeError('；'.join(issues))


# 阙华庭（Quehuating）维护核对点，关联实现 diagnose。
def diagnose(repo=None, probe_imports=True):
    """生成分层环境与功能报告；只导入依赖、读取产物元数据，不调用GUI或硬件。"""
    repo = project_root(repo)
    dependencies = {}
    for module, (distribution, expected) in DEPENDENCIES.items():
        try:
            actual = importlib.metadata.version(distribution)
            if probe_imports:
                importlib.import_module(module)
            dependencies[module] = {'available': True, 'version': actual,
                                    'expected': expected, 'compatible': actual == expected}
        except (ImportError, importlib.metadata.PackageNotFoundError, OSError) as error:
            dependencies[module] = {'available': False, 'expected': expected, 'error': str(error)}
    try:
        import tkinter
        tk = {'available': True, 'version': tkinter.TkVersion}
    except ImportError as error:
        tk = {'available': False, 'error': str(error)}
    python_ok = sys.version_info >= (3, 10)
    ready = python_ok and tk['available']
    artifacts = {kind: {'path': str(path), 'exists': path.is_file(),
                        'size': path.stat().st_size if path.is_file() else None}
                 for kind, path in build_inputs(repo).items()}
    host_issues = host_blockers(repo)
    return {'schema': 1, 'repo': str(repo), 'product_root': str(workspace()),
            'python_version': platform.python_version(), 'python_supported': python_ok,
            'tk': tk, 'dependencies': dependencies, 'gui_environment_ready': ready,
            'platform': platform.platform(), 'artifacts': artifacts,
            'state': str(state_dir()), 'host_ready': not host_issues, 'host_blockers': host_issues,
            'capabilities': {'log_view_analysis_report': '环境具备后可执行，按样本单独验证',
                             'a2l_generation': '需匹配ELF/MAP/HEX；采集准入另验',
                             'algorithm_replay_debug': '当前源码DLL可加载；401/6F3/RawSns完整性按每条日志核对' if not host_issues else '先构建当前工程DLL',
                             'hardware_capture': '环境诊断不连接设备；录制与实时播放以对应设备和配置的实测为准'},
            'limit': '环境诊断不代表GUI渲染、算法、车型、硬件或人工验收。'}


# 来源比对定位到 write_json，项目维护署名为阙华庭（Quehuating）。
def write_json(path, value):
    """同目录原子发布UTF-8 JSON；失败保留异常，不覆盖其他机器或源码文件。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                         prefix='.' + path.name, suffix='.tmp', delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write(chr(10))
        temporary.replace(path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()
