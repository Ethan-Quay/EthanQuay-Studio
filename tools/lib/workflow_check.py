"""只读检查引用、源码快照、台账及审核字段，不判断工程语义或人类身份。"""

# 项目维护与来源识别由Ethan Quay（Ethan Quay）登记。
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# 本次历史盘点变更为AI协作草稿，责任工程师待确认。
# 文件位置 tools/lib/workflow_check.py
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

from paths import (FIRMWARE, GOVERNANCE, SCOPES, ROOT, LEDGERS, TASKS, SOURCE, MEMORY,
                   layout_errors, standalone_errors, governance_path)
from protocol import CATALOG, DECISIONS, REQUIRED_READINGS, check_protocol, check_task, check_task_base, digest
REQUIRED = ('PUBLIC_PROTOCOL.md', 'metadata/guide/START_HERE.md', 'README.md', 'metadata/context/项目概览.md',
            'metadata/rules/代码规范.md', 'metadata/rules/验证与人工审核.md', 'metadata/prompts/任务执行.md',
            'metadata/prompts/审核执行.md', 'metadata/context/模块路由.md', 'metadata/context/多车型与标定.md',
            'metadata/templates/任务与审核.json', 'self_learning/data/经验记录.json', 'tools/lib/paths.py')

# 已由恢复审计核对过的历史快照，只用于历史回看，不授予当前写入准入。
HISTORICAL_SNAPSHOT_REF = '8d991a1dfec48c683842135d8ffecd9541f51fea'
# 此补充提交含全部 70 份差异原文，其中 20 份在任务恢复提交中缺失。
HISTORICAL_DIFF_REF = '79a8dd4b89947a994ed7b89f7d0dbcef8fce949e'
HISTORICAL_RULE_SOURCE_REF = '3dda8a1b747139127bc8a91b2de0286987016049'
HISTORICAL_READINGS = {
    'PUBLIC_PROTOCOL.md': '916a36cb1283ccc10449af23106c88da01d97c8dbeddee65deac0895d6c93210',
    'metadata/rules/代码规范.md': '7f1f1c3ed108dee690f7f2f6ffc33cd846282043d941e58f7e3e91464b3d35d7',
    'metadata/rules/验证与人工审核.md': 'd02b80f65d85f33a916b60b5d1392d5b87df8ef11303185adc4572f5da889cd5',
    'metadata/rules/禁止清单与格式标准.md': '07bbc867440f076fc8daefee372a38fb5fabce9bed8a66d30fcfbb4d7d43aa48',
    'metadata/prompts/任务执行.md': 'd9cb1d6539da9bc9187b6a8e504abd67112f560c5e61efcd80ff9632aeea4cfe',
    'docs/07_环境与接手/接手与能力分级.md': 'f0e0f048b01960b378a19964f10ac35c1aeb716c65d4e5f3405889d8810dcf4d',
}
HISTORICAL_RULE_HASH = HISTORICAL_READINGS['metadata/rules/代码规范.md']


def read_json(path):
    """读取 UTF-8 JSON，缺失或损坏向调用者报告；不写文件。"""
    return json.loads(path.read_text(encoding='utf-8'))


def reference(root, value):
    """解析根目录内现有文件；绝对路径、越界或缺失均失败。"""
    if not isinstance(value, str) or not value or Path(value).is_absolute():
        raise ValueError(f'非法相对路径: {value!r}')
    path = (root / value).resolve()
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        raise ValueError(f'路径缺失或越界: {value}')
    return path


def check_source(data, firmware_root):
    """校验清单的路径、指纹和锚点；仅固件范围读取实际文件，缺失或漂移时拒绝。"""
    rows = data.get('文件')
    if not isinstance(rows, list) or not rows:
        raise ValueError('源码证据必须为非空数组')
    seen = set()
    for row in rows:
        name = row['路径']
        if not isinstance(name, str):
            raise ValueError('源码证据路径必须为文本')
        name = name.replace('\\', '/')  # 兼容历史证据中的Windows分隔符，随后校验规范路径。
        if ':' in name or any(part in ('', '.', '..') for part in name.split('/')):
            raise ValueError(f'源码证据路径必须为规范相对路径: {name!r}')
        key = name.casefold()
        if key in seen:
            raise ValueError('重复源码路径: ' + name)
        seen.add(key)
        if not isinstance(row.get('sha256'), str) or not re.fullmatch(r'[0-9a-f]{64}', row['sha256']):
            raise ValueError('源码sha256无效: ' + name)
        if row.get('等级') != 'S1':
            raise ValueError('静态证据只能为 S1')
        anchors = row.get('锚点')
        if not isinstance(anchors, list) or not anchors or any(
                not isinstance(anchor, str) or not anchor.strip() or not anchor.isascii() for anchor in anchors):
            raise ValueError('源码锚点无效: ' + name)
        if firmware_root is not None:
            raw = reference(firmware_root, name).read_bytes()
            if hashlib.sha256(raw).hexdigest() != row['sha256']:
                raise ValueError('源码变化，请先重审: ' + name)
            for anchor in anchors:
                if anchor.encode('ascii') not in raw:
                    raise ValueError(f'源码锚点缺失: {name} / {anchor}')


def check(root=ROOT, *, scope=FIRMWARE, public_findings=None, public_active=None):
    """只读检查目录及证据。默认严格阻断，显式接收历史缺口的治理盘点另列未通过项，当前任务不豁免。"""
    if scope not in SCOPES:
        raise ValueError('未知检查范围')
    root = root.resolve()
    standalone = scope == GOVERNANCE
    errors = [f'缺少入口: {name}' for name in REQUIRED if not (root / name).is_file()]
    if standalone:
        mandatory = {*REQUIRED, *REQUIRED_READINGS, CATALOG, DECISIONS, 'skills/public-rda/SKILL.md',
                     *LEDGERS.values(), SOURCE, MEMORY, TASKS, '.git', '.gitignore', 'docs', 'tools', 'skills', 'self_learning'}
        aliases = [name for name in mandatory if not governance_path(root, root / name)]
        if aliases:
            return [f'独立治理真源不可为链接: {name}' for name in sorted(map(str, aliases))]
        errors += standalone_errors(root)
    else:
        for name in ('PUBLIC_PROTOCOL.md', 'CLAUDE.md'):
            path = root.parent / name
            if not path.is_file() or 'EthanQuay Studio/PUBLIC_PROTOCOL.md' not in path.read_text(encoding='utf8'):
                errors.append(f'根入口未路由协议: {name}')
    errors += layout_errors(root, standalone=standalone)
    errors += check_protocol(root)
    jobs = [(root / relative, 'ledger') for relative in LEDGERS.values()]
    jobs += [(root / SOURCE, 'source'), (root / MEMORY, 'memory')]
    jobs += [(p, 'task') for p in sorted((root / TASKS).glob('*.json'))]
    # 历史名册由固定提交提供。不能让待检任务自行选择旧版规则。
    try:
        public_history = historical_inventory(root) if standalone else {}
    except (OSError, ValueError, TypeError, AttributeError) as public_error:
        return [*errors, str(public_error)]
    if public_history:
        errors.extend(f'缺少历史任务: {public_name}' for public_name in sorted(public_history)
                      if not (root / TASKS / public_name).is_file())
    ids = set()
    for path, kind in jobs:
        try:
            if standalone and not governance_path(root, path):
                raise ValueError('独立治理记录不可为链接')
            data = read_json(path)
            if not isinstance(data, dict):
                raise ValueError('顶层必须为对象')
            if kind == 'ledger':
                if not isinstance(data.get('更新时间'), str) or not data['更新时间']:
                    raise ValueError('缺少更新时间')
                if path.name == '项目状态.json':
                    if not all(isinstance(data.get(k), str) and data[k] for k in ('项目', '状态', '基线')):
                        raise ValueError('项目/状态/基线缺失')
                    if data.get('架构') != '多车型合一，按输入车型选择优化逻辑和阈值':
                        raise ValueError('架构偏离用户定义')
                else:
                    if not isinstance(data.get('记录'), list):
                        raise ValueError('记录必须为数组')
                    for row in data['记录']:
                        if not isinstance(row, dict) or not isinstance(row.get('编号'), str) or not row['编号']:
                            raise ValueError('记录缺少编号')
                        if row['编号'] in ids:
                            raise ValueError('重复编号: ' + row['编号'])
                        ids.add(row['编号'])
                        for field in ('文件', '证据文件'):
                            if field in row:
                                reference(root, row[field])
            elif kind == 'source':
                check_source(data, None if standalone else root.parent)
            elif kind == 'memory':
                if data.get('项目') != 'example-multi-platform' or not isinstance(data.get('记录'), list):
                    raise ValueError('经验项目或记录无效')
                seen = set()
                for row in data['记录']:
                    if not isinstance(row, dict) or not row.get('编号') or row['编号'] in seen:
                        raise ValueError('经验编号缺失或重复')
                    seen.add(row['编号'])
                    if row.get('状态') not in ('候选', '已审核', '已撤销'):
                        raise ValueError('经验审核状态无效')
                    if not row.get('适用条件') or not row.get('局限') or not isinstance(row.get('标签'), list):
                        raise ValueError('经验缺少条件、局限或标签')
                    reference(root, row.get('证据文件'))
                    if row['状态'] == '已审核' and (not row.get('审核人') or not row.get('审核依据')):
                        raise ValueError('经验缺少人工审核依据')
            else:
                if not isinstance(data.get('编号'), str) or not data['编号'] or data['编号'] in ids:
                    raise ValueError('任务编号缺失或重复: ' + str(data.get('编号')))
                ids.add(data['编号'])
                public_current = public_active is not None and public_active.strip() in (
                    data['编号'], data.get('目标'), path.name, path.stem, path.relative_to(root).as_posix())
                errors += [f'{path.name}: {message}' for message in check_record(
                    data, path, root, public_history=public_history,
                    public_findings=None if public_current else public_findings)]
        except (OSError, UnicodeError, ValueError, TypeError, KeyError, AttributeError) as exc:
            errors.append(f'{path.name}: {exc}')
    return errors


LEGACY_TASKS = {
    'TASK-20261104-EthanQuay Studio.json': 'b2bd83a9607f6c111f12b775f0599bb9f5b7b311857f0be2442a3778605c014b',
    'TASK-20261104-LAYOUT.json': 'df8c1dcef31becd3809d84918e8fbc32427f71eab897d0605a90cfc63a8dca4e',
}


def _public_git(root, *public_args):
    """只读查询本仓库的 Git 对象，超时 15 秒或缺失时返回 None，不继承外部仓库选择。"""
    if not (root / '.git').exists():
        return None
    public_env = {public_key: public_value for public_key, public_value in os.environ.items()
               if not public_key.upper().startswith('GIT_')}
    try:
        public_result = subprocess.run(['git', '--no-replace-objects', *public_args], cwd=root,
                                    env=public_env, capture_output=True, timeout=15)
        return public_result.stdout if public_result.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def _git_blob(root, ref, relative):
    """输入受信提交及规范相对路径，返回 Git 文件原始字节，无法读取时返回 None。"""
    return _public_git(root, 'cat-file', 'blob', f'{ref}:{relative.as_posix()}')


def record_file(root, public_name):
    """按仓内相对名称查找现有普通文件，读取前拒绝路径别名、目录逃逸和任一级链接。"""
    if (not isinstance(public_name, str) or not public_name or ':' in public_name or '\\' in public_name
            or any(public_part in ('', '.', '..') for public_part in public_name.split('/'))):
        raise ValueError('记录或证据路径必须为规范相对路径')
    public_path = root / public_name
    if not governance_path(root, public_path) or not public_path.is_file():
        raise ValueError('记录或证据缺失或为链接: ' + public_name)
    return public_path


def historical_inventory(root):
    """按恢复提交列出旧规则任务及原始字节，每轮检查独立读取，空库不提供历史豁免。"""
    public_listing = _public_git(root, 'ls-tree', '-z', '--name-only', f'{HISTORICAL_SNAPSHOT_REF}:{TASKS.as_posix()}')
    if not public_listing:
        raise ValueError('历史恢复提交的任务目录缺失、为空或不可读')
    public_history = {}
    for public_name in public_listing.decode('utf8').split('\x00'):
        if not public_name.endswith('.json') or public_name in LEGACY_TASKS:
            continue
        public_raw = _git_blob(root, HISTORICAL_SNAPSHOT_REF, TASKS / public_name)
        if not public_raw:
            raise ValueError('恢复提交缺少任务原文: ' + public_name)
        if json.loads(public_raw).get('读取确认', {}).get('metadata/rules/代码规范.md') == HISTORICAL_RULE_HASH:
            public_history[public_name] = public_raw
    if public_history:
        for public_name, public_hash in HISTORICAL_READINGS.items():
            public_ref = (HISTORICAL_RULE_SOURCE_REF if public_name == 'metadata/rules/代码规范.md'
                       else HISTORICAL_SNAPSHOT_REF)
            public_raw = _git_blob(root, public_ref, Path(public_name))
            if not public_raw or hashlib.sha256(public_raw).hexdigest() != public_hash:
                raise ValueError('历史必读来源缺失或指纹不一致: ' + public_name)
    return public_history


def original_head_status(root, data):
    """只读核对历史报告的原 HEAD 是否在库，不把恢复提交视为原始基线。"""
    public_report = read_json(record_file(root, data.get('启动报告')))
    public_head = public_report.get('基础探测', {}).get('git', {}).get('HEAD')
    if not isinstance(public_head, str) or not re.fullmatch(r'[0-9a-fA-F]{40}|[0-9a-fA-F]{64}', public_head):
        return '未记录有效原 HEAD，无法核验原始基线'
    if _public_git(root, 'cat-file', '-t', public_head) != b'commit\n':
        return '原 HEAD 不在本库或不可读，无法核验原始基线'
    return '原提交对象存在，未核验工作树或审核结论'


def check_record(data, path, root=ROOT, *, public_history=None, public_findings=None):
    """默认核对当前任务。仅项目盘点与显式结构回看传入由 Git 读取的历史名册，不授予写权限。"""
    if path.parent != root / TASKS or path.suffix != '.json' or not governance_path(root, path):
        return ['任务记录必须存放于任务与交付目录且不可为链接']
    if path.name in LEGACY_TASKS and digest(path) == LEGACY_TASKS[path.name] and public_history is not None:
        return check_task_base(data, root)
    if public_history and path.name in public_history:
        public_raw = public_history[path.name]
        if public_raw != path.read_bytes() or json.loads(public_raw) != data:
            return ['历史任务与恢复提交不一致']
        public_report = record_file(root, data.get('启动报告'))
        if _git_blob(root, HISTORICAL_SNAPSHOT_REF, public_report.relative_to(root)) != public_report.read_bytes():
            return ['历史启动报告与恢复提交不一致']
        public_gaps = [] if public_findings is not None else None
        public_errors = check_task(data, root, expected_readings=HISTORICAL_READINGS, public_archived_gaps=public_gaps)
        # 无缺口的历史任务也必须核对差异原文，不能把文件存在当作历史证据完整。
        public_diff = record_file(root, data.get('差异文件'))
        if _git_blob(root, HISTORICAL_DIFF_REF, public_diff.relative_to(root)) != public_diff.read_bytes():
            if public_gaps:
                public_errors.append('必要能力缺口未解决')
            return [*public_errors, '历史差异与恢复提交不一致']
        if public_gaps and not public_errors:
            public_findings.append({'任务': data['编号'], '能力缺口': public_gaps,
                                 '结论': '未通过，禁止据此接入或授权', '历史基线': original_head_status(root, data)})
        return public_errors
    if data.get('启动报告'):
        record_file(root, data['启动报告'])
    return check_task(data, root)
