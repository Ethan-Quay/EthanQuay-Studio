"""集中定义 Ethan QuayQuay Studio 的目录职责与唯一实时台账路径，供入口和测试复用。"""

# 项目维护与来源识别由Ethan Quay（Ethan Quay）登记。
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# 文件位置 tools/lib/paths.py
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[2]
MANAGEMENT = Path('metadata/project')
LEDGERS = {
    '项目状态.json': MANAGEMENT / '01_项目定义/项目状态.json',
    '计划数据.json': MANAGEMENT / '02_计划与进度/计划数据.json',
    '测试数据.json': MANAGEMENT / '03_质量与测试/测试数据.json',
    '问题数据.json': MANAGEMENT / '04_问题与风险/问题数据.json',
    '评审索引.json': MANAGEMENT / '05_评审与决策/评审索引.json',
}
TASKS = MANAGEMENT / '06_任务与交付'
SOURCE = Path('metadata/context/源码证据.json')
MEMORY = Path('self_learning/data/经验记录.json')
FIRMWARE = 'firmware'
GOVERNANCE = 'governance'
SCOPES = (FIRMWARE, GOVERNANCE)
LOCAL_ONLY = ('.public-studio', 'src/sessions')
# macOS Finder 生成的系统元数据，不属于项目资料，也不扩大为任意隐藏文件豁免。
QHT_SYSTEM_FILES = frozenset({'.DS_Store'})


def linked(path):
    """识别符号链接及Windows重解析点；缺失路径不能被当成链接。"""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return path.is_symlink() or bool(getattr(info, 'st_file_attributes', 0) & 0x400)


def governance_path(root, path):
    """真源文件及祖先必须在当前独立根，禁止通过链接读取别处的数据。"""
    for part in path.relative_to(root).parts:
        root = root / part
        if linked(root):
            return False
    return True


def standalone_errors(root):
    """核实治理根是独立Git工作树，本地运行态未跟踪且命中忽略规则。"""
    if not (root / '.git').exists():
        return ['治理范围需要独立Git根，不能继承父级工程']
    try:
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith('GIT_')}
        options = dict(cwd=root, env=env, capture_output=True, timeout=30)
        top = subprocess.run(['git', 'rev-parse', '--show-toplevel'], **options)
        if top.returncode or Path(top.stdout.decode('utf8').rstrip('\r\n')).resolve() != root.resolve():
            return ['治理范围的Git根与Ethan QuayQuay Studio目录不一致']
        details = subprocess.run(['git', 'ls-files', '-z', '--', *LOCAL_ONLY], **options)
        if details.returncode or details.stdout:
            return ['本地运行态已被跟踪，或无法核对Git索引']
        paths = {path: (path + '/public-gate.probe').encode('utf8') for path in LOCAL_ONLY}
        probe = subprocess.run(['git', 'check-ignore', '-z', '--stdin'],
                               input=b'\0'.join(paths.values()) + b'\0', **options)
        if probe.returncode not in (0, 1):
            return ['无法核对本地运行态忽略规则']
        ignored = set(probe.stdout.split(b'\0'))
        return [f'本地运行态未被忽略: {path}' for path, query in paths.items() if query not in ignored]
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        return [f'无法核对独立Git范围: {exc}']


def layout_errors(root, *, standalone=False):
    """输入治理根目录，返回未归类项和重复台账；Studio仅分类隔离快照，不授予运行准入。"""
    errors = []
    layouts = [
        (root, {'README.md', 'PUBLIC_PROTOCOL.md'}, {'docs', 'self_learning', 'tools', 'skills'}),
        (root / 'docs', set(), {'01_使用指南', '02_研发规范', '03_Agent提示词', '04_工程上下文', '05_项目管理', '06_模板', '07_环境与接手'}),
        (root / MANAGEMENT, set(), {'01_项目定义', '02_计划与进度', '03_质量与测试', '04_问题与风险', '05_评审与决策', '06_任务与交付', '99_历史归档'}),
        (root / 'tools', set(), {'cli', 'lib', 'tests', 'studio'}),
        (root / 'self_learning', {'README.md'}, {'data'}),
    ]
    if standalone:
        layouts[0][1].update(('.git', '.gitignore'))
        layouts[0][2].update(('.git', '.public-studio'))
    studio = root / 'tools/studio'
    if studio.is_dir():
        layouts.append((studio, {'README.md', 'studio.py', '启动Studio.cmd', '启动Studio_Qt.cmd',
                                 'requirements.txt'}, {'application'}))
    for folder, files, dirs in layouts:
        if not folder.is_dir():
            errors.append(f'缺少目录: {folder}')
            continue
        for entry in folder.iterdir():
            if entry.name == '__pycache__' or (entry.name in QHT_SYSTEM_FILES and not linked(entry) and entry.is_file()):
                continue
            allowed = dirs if entry.is_dir() else files
            if entry.name not in allowed:
                errors.append(f'文件或目录未归类: {entry.relative_to(root)}')
            elif standalone and linked(entry):
                errors.append(f'独立治理入口不可为链接: {entry.relative_to(root)}')
    # 一次遍历，排除Git对象、独立本地运行态及已豁免的证据、归档目录。
    for folder, dirs, files in os.walk(root):
        base = Path(folder)
        if standalone and base == root:
            dirs[:] = [name for name in dirs if name not in ('.git', '.public-studio')]
        if standalone and base == root / 'src' and 'sessions' in dirs:
            dirs.remove('sessions')
        dirs[:] = [name for name in dirs if name not in ('证据', '99_历史归档')
                   and not (standalone and linked(base / name))]
        for name in sorted(set(files + dirs) & LEDGERS.keys()):
            path = base / name
            if path != root / LEDGERS[name]:
                errors.append(f'实时台账位置错误或重复: {path.relative_to(root)}')
    return errors
