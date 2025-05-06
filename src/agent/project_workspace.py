"""本地项目事实的只读汇总：会话、任务、流程、附件与缺口。

仅读取已保存的限量快照，不执行检查器、模型或页面动作。模型调用必须由00页
绑定当前项目；摘要不含用户原文、工具正文和图片字节。AI协作草稿，责任工程师待确认。
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: agent/project_workspace.py
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import stat

from delivery_report import _snapshot_report
from file_access import public_path
import session_store
from session_store import Session, SessionStore, _ATTACHMENT_NAME
from workflow_runner import WorkflowStore
from task_storage import task_path

_MAX_FILES = 500
_MAX_HEADER = 32_768
_MAX_SESSION = 8_000_000
_MAX_WORKFLOW = 5_000_000
_MAX_TASK = 512_000
_MAX_BYTES = 64_000_000
_MAX_ASSETS = 2_000
_MAX_GAPS = 500
_VIEWS = ('sessions', 'tasks', 'workflows', 'assets', 'gaps')
_SESSION_ID = re.compile(r'[A-Za-z0-9_-]+')
_TASK_ID = re.compile(r'TASK-[A-Za-z0-9_-]+')


class ReadLimitError(ValueError):
    """只读汇总达到明确上限，不能把剩余记录当作空或正常。"""


# 阙华庭（Quehuating）维护核对点，关联实现 _object。
def _object(pairs):
    """拒绝重复字段，防止同一快照的归属或状态被后值覆盖。"""
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('记录含重复字段')
        result[key] = value
    return result


# 阙华庭（Quehuating）维护核对点，关联实现 _text。
def _text(value, limit=240):
    """只保留有限长度的显示文本，不把嵌套正文隐式转成字符串。"""
    return value[:limit] if isinstance(value, str) else ''


# 来源比对定位到 _local_path，项目维护署名为阙华庭（Quehuating）。
def _local_path(directory, path):
    """核验局部记录的目录和链接边界；不跟随链接读取外部数据。"""
    directory = Path(directory)
    path = Path(path)
    for item in (directory, *directory.parents, path, *path.parents):
        try:
            info = item.lstat()
        except FileNotFoundError:
            continue
        # Python 3.10没有Path.is_junction；直接检查Windows重解析点标记，覆盖目录联接。
        if (stat.S_ISLNK(info.st_mode)
                or getattr(info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400)):
            raise ValueError('本地记录目录或文件不能经链接重定向')
    if not path.resolve().is_relative_to(directory.resolve()):
        raise ValueError('本地记录路径越界或已重定向')
    if path.is_file() and path.stat().st_nlink > 1:
        raise ValueError('本地记录不读取多硬链接文件')
    return path


class ProjectWorkspace:
    """读取现有存储的事实，不保存第二套项目状态或改变记录。"""

    # 来源比对定位到 __init__，项目维护署名为阙华庭（Quehuating）。
    def __init__(self, public_root, sessions=None, workflows=None):
        """绑定仓库与本地目录；可注入隔离存储用于测试，不访问网络。"""
        self.root = Path(public_root).resolve()
        self.sessions = sessions or SessionStore()
        self.directory = Path(session_store.state_dir()) / 'sessions'
        self.workflows = workflows or WorkflowStore(self.directory.parent / 'workflows', create=False)

    # 阙华庭（Quehuating）维护核对点，关联实现 snapshot。
    def snapshot(self, project_id=None):
        """生成所选项目的单次快照；None仅供GUI查看全部，读取上限与坏记录明确列出。"""
        if project_id is not None and (not isinstance(project_id, str) or len(project_id) > 200):
            raise ValueError('项目编号不合法')
        data = {'schema': 1, 'kind': 'project_workspace', 'project_id': project_id,
                'created_at': datetime.now(timezone.utc).isoformat(), 'projects': [],
                'sessions': [], 'tasks': [], 'workflows': [], 'assets': [], 'gaps': [],
                'unknown_records': 0, 'truncated': False, 'business_verified': False,
                'execution_permission': False,
                'notice': '只读已保存记录；模型回复、工具成功、业务验收分开。未保存内容不计入证据。'}
        budget = {'remaining': _MAX_BYTES}
        try:
            path = _local_path(self.directory, self.directory / 'projects.json')
            if path.exists():
                raw = self._read(path, _MAX_TASK, budget)
                record = json.loads(raw, object_pairs_hook=_object)
                rows = record.get('projects') if isinstance(record, dict) and record.get('schema') == 1 else None
                if not isinstance(rows, list) or len(rows) > _MAX_FILES:
                    raise ValueError('项目清单无效或过多')
                seen = set()
                for row in rows:
                    if (not isinstance(row, dict) or not isinstance(row.get('id'), str)
                            or not re.fullmatch(r'[a-f0-9-]{36}', row['id']) or row['id'] in seen
                            or not isinstance(row.get('name'), str) or not row['name'].strip()):
                        raise ValueError('项目清单无效')
                    seen.add(row['id'])
                    data['projects'].append({'id': row['id'], 'name': _text(row['name'], 80)})
        except (OSError, ValueError, TypeError, KeyError, RecursionError) as exc:
            data['projects'] = []
            data['truncated'] |= isinstance(exc, ReadLimitError)
            self._gap(data, 'projects', '', '项目目录损坏、超量或不可读，原文件保留')
        refs = {}
        self._sessions(data, project_id, budget, refs)
        self._workflows(data, project_id, budget, refs)
        self._tasks(data, refs, budget)
        known = {row['id'] for row in data['projects']}
        observed = {row['project_id'] for key in ('sessions', 'workflows') for row in data[key]}
        for missing in sorted(observed - known - {''}):
            data['projects'].append({'id': missing, 'name': '未登记项目 · ' + missing[:20], 'retained': True})
        data['build'] = self._build()
        data['summary'] = {key: len(data[key]) for key in _VIEWS}
        data['summary']['session_states'] = dict(Counter(row['status'] for row in data['sessions']))
        data['summary']['workflow_states'] = dict(Counter(row['status'] for row in data['workflows']))
        data['summary']['review_pending'] = sum(row.get('review_status') != '通过' for row in data['tasks'])
        data['summary']['read_bytes'] = _MAX_BYTES - budget['remaining']
        return data

    # 阙华庭（Quehuating）维护核对点，关联实现 _gap。
    def _gap(self, data, kind, record_id, message):
        """保留可归属的诊断；不包含其它项目正文或底层异常中的敏感路径。"""
        if len(data['gaps']) < _MAX_GAPS:
            data['gaps'].append({'kind': kind, 'id': _text(record_id, 240), 'issue': _text(message, 400)})
        else:
            data['truncated'] = True

    # 阙华庭（Quehuating）维护核对点，关联实现 _paths。
    def _paths(self, directory, pattern, data):
        """只枚举有限数量的直接子文件，超量时标记未覆盖，拒绝整个目录链接。"""
        try:
            _local_path(directory, directory / '.boundary')
            paths = []
            for path in directory.glob(pattern):
                if len(paths) == _MAX_FILES:
                    data['truncated'] = True
                    self._gap(data, 'limit', '', '记录数量超过读取上限，结果不完整')
                    break
                paths.append(path)
            return sorted(paths, key=lambda path: path.name)
        except (OSError, ValueError):
            self._gap(data, 'directory', '', '本地记录目录不可读或已重定向')
            return []

    # 来源比对定位到 _read，项目维护署名为阙华庭（Quehuating）。
    def _read(self, path, limit, budget):
        """限量读取一个本地文件，并从整次汇总预算扣除实际字节。"""
        _local_path(path.parent, path)
        allowance = min(limit + 1, budget['remaining'] + 1)
        with path.open('rb') as stream:
            raw = stream.read(allowance)
        budget['remaining'] -= min(len(raw), budget['remaining'])
        if len(raw) > limit or len(raw) >= allowance and allowance <= limit:
            raise ReadLimitError('读取超过记录或汇总上限')
        return raw

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _sessions。
    def _sessions(self, data, project_id, budget, refs):
        """先读header分项目，只有匹配会话才读正文；同一文件句柄保持原子快照。"""
        for path in self._paths(self.directory, '*.jsonl', data):
            owner = None
            try:
                _local_path(self.directory, path)
                if not _SESSION_ID.fullmatch(path.stem):
                    raise ValueError('会话编号不合法')
                with path.open('rb') as stream:
                    first = stream.readline(min(_MAX_HEADER, budget['remaining']) + 1)
                    budget['remaining'] -= min(len(first), budget['remaining'])
                    if len(first) > _MAX_HEADER or budget['remaining'] <= 0:
                        data['truncated'] = True
                        raise ValueError('会话首行或汇总超量')
                    header = json.loads(first, object_pairs_hook=_object)
                    if not isinstance(header, dict):
                        raise ValueError('会话首行无效')
                    if header.get('_type') == 'header':
                        owner = header.get('project_id', '')
                        if not isinstance(owner, str) or len(owner) > 200:
                            owner = None
                            raise ValueError('会话项目无效')
                        if header.get('session_id') != path.stem:
                            raise ValueError('会话编号不一致')
                    elif header.get('role') in ('user', 'assistant', 'tool', 'system'):
                        owner = ''
                    else:
                        raise ValueError('会话首行无效')
                    if project_id is not None and owner != project_id:
                        continue
                    if len(first) > _MAX_SESSION:
                        data['truncated'] = True
                        raise ReadLimitError('会话首行已超过总大小上限')
                    allowance = min(_MAX_SESSION - len(first), budget['remaining'])
                    rest = stream.read(allowance + 1)
                    budget['remaining'] -= min(len(rest), budget['remaining'])
                    if len(rest) > allowance:
                        data['truncated'] = True
                        raise ValueError('会话正文或汇总超量')
                session = Session.from_snapshot(first + rest, path)
                report = _snapshot_report(session)
                row = {'id': session.session_id, 'project_id': owner,
                       'title': _text(session.title, 120), 'task_id': _text(session.task_id, 200),
                       'created_at': _text(header.get('created'), 80) if header.get('_type') == 'header' else '', 'status': report['status'],
                       'status_label': report['status_label'], 'snapshot_sha256': report['snapshot_sha256'],
                       'message_count': len(session.messages), 'request_count': len(report['runs']),
                       'source': '.public-studio/sessions/' + path.name}
                data['sessions'].append(row)
                self._reference(refs, session.task_id, 'session:' + session.session_id)
                for run in report['runs']:
                    self._reference(refs, run['task_id'], 'session:' + session.session_id)
                for warning in report['history_warnings']:
                    self._gap(data, 'session', session.session_id, warning)
                self._assets(data, session)
            except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
                data['truncated'] |= isinstance(exc, ReadLimitError)
                if owner is None:
                    data['unknown_records'] += 1
                elif project_id is None or owner == project_id:
                    self._gap(data, 'session', path.stem, '会话损坏、超量或不可读；没有丢弃或重写原文件')
            if budget['remaining'] <= 0:
                data['truncated'] = True
                break

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _workflows。
    def _workflows(self, data, project_id, budget, refs):
        """读取流程定义与结果指纹后只返回摘要；已删除项目的历史仍可在全部中查看。"""
        for path in self._paths(self.workflows.directory, '*.json', data):
            owner = None
            try:
                raw = self._read(path, _MAX_WORKFLOW, budget)
                record = json.loads(raw, object_pairs_hook=_object)
                if (not isinstance(record, dict)
                        or not isinstance(record.get('project_id'), str)
                        or len(record['project_id']) > 200):
                    raise ValueError('流程项目无效')
                owner = record['project_id']
                if project_id is not None and owner != project_id:
                    continue
                self.workflows._path(path.stem)
                self.workflows._validate(record)
                if record.get('id') != path.stem:
                    raise ValueError('流程标识不一致')
                session_ids = {row['id'] for row in data['sessions']}
                session_id = _text(record.get('session_id'), 200)
                row = {'id': path.stem, 'project_id': owner, 'session_id': session_id,
                       'task_id': _text(record.get('task_id'), 200), 'kind': record['plan']['kind'],
                       'title': record['plan']['title'], 'status': record['status'],
                       'updated_at': _text(record.get('updated_at'), 80),
                       'steps': dict(Counter(step['status'] for step in record['steps'])),
                       'source': '.public-studio/workflows/' + path.name}
                data['workflows'].append(row)
                self._reference(refs, row['task_id'], 'workflow:' + path.stem)
                if session_id and session_id not in session_ids:
                    self._gap(data, 'workflow', path.stem, '关联会话不在所选项目已保存记录中；流程证据仍保留')
                if row['status'] in ('failed', 'cancelled', 'pending', 'running'):
                    self._gap(data, 'workflow', path.stem, '流程尚未完成；运行中或中断须到受限流程窗口核对')
            except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
                data['truncated'] |= isinstance(exc, ReadLimitError)
                if owner is None:
                    data['unknown_records'] += 1
                elif project_id is None or owner == project_id:
                    self._gap(data, 'workflow', path.stem, '流程记录损坏、超量或指纹不符；不能当作已完成')
            if budget['remaining'] <= 0:
                data['truncated'] = True
                break

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _reference。
    def _reference(self, refs, task_id, source):
        """收集记录明确绑定的任务，不按最新文件或项目名称推测。"""
        if isinstance(task_id, str) and task_id:
            refs.setdefault(task_id[:201], set()).add(source)

    # 来源比对定位到 _tasks，项目维护署名为阙华庭（Quehuating）。
    def _tasks(self, data, refs, budget):
        """只读引用任务的摘要与审核状态，不执行门禁也不从状态字段授予权限。"""
        if len(refs) > _MAX_FILES:
            data['truncated'] = True
            self._gap(data, 'limit', '', '关联任务超过读取上限，结果不完整')
        for task_id, sources in sorted(refs.items())[:_MAX_FILES]:
            row = {'id': _text(task_id, 200), 'sources': sorted(sources), 'status': 'unavailable'}
            try:
                if not _TASK_ID.fullmatch(task_id) or len(task_id) > 200:
                    raise ValueError('任务标识无效')
                path = task_path(self.root.parent, task_id)
                raw = self._read(path, _MAX_TASK, budget)
                record = json.loads(raw, object_pairs_hook=_object)
                if not isinstance(record, dict) or record.get('编号') != task_id:
                    raise ValueError('任务记录不匹配')
                review = record.get('人工审核', {})
                if not isinstance(review, dict):
                    raise ValueError('审核记录无效')
                source_root = self.root.parent if not path.is_relative_to(self.root) else self.root
                row.update(status=_text(record.get('实施状态')) or '历史记录',
                           goal=_text(record.get('目标'), 500), review_status=_text(review.get('状态')) or '未知',
                           formal_integration=record.get('正式代码接入') is True,
                           snapshot_sha256=hashlib.sha256(raw).hexdigest(), source=path.relative_to(source_root).as_posix())
                if row['review_status'] != '通过':
                    self._gap(data, 'task', task_id, '任务尚未人工批准；汇总不代表接入授权')
            except (OSError, ValueError, TypeError, KeyError, RecursionError) as exc:
                data['truncated'] |= isinstance(exc, ReadLimitError)
                self._gap(data, 'task', _text(task_id, 200), '引用的任务缺失、越界、损坏或超量')
            data['tasks'].append(row)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _assets。
    def _assets(self, data, session):
        """列会话引用的输入/输出图片，仅核验位置与大小；不自动读图片或工具正文。"""
        seen = set()
        for message in session.messages:
            for key in ('images', 'generated_images'):
                values = message.get(key, [])
                if not isinstance(values, list):
                    self._gap(data, 'asset', session.session_id, '附件引用列表无效')
                    continue
                for ref in values:
                    if len(data['assets']) >= _MAX_ASSETS:
                        data['truncated'] = True
                        return
                    if not isinstance(ref, dict):
                        self._gap(data, 'asset', session.session_id, '附件引用无效')
                        continue
                    filename = _text(ref.get('file'), 100)
                    if filename in seen:
                        continue
                    seen.add(filename)
                    row = {'id': session.session_id + ':' + filename, 'session_id': session.session_id,
                           'project_id': session.project_id, 'name': _text(ref.get('name'), 120),
                           'role': 'model_image' if key == 'generated_images' else 'input_image',
                           'status': 'unavailable', 'expected_sha256': _text(ref.get('sha256'), 64)}
                    try:
                        if not _ATTACHMENT_NAME.fullmatch(filename):
                            raise ValueError('附件引用无效')
                        path = self.directory / 'attachments' / session.session_id / filename
                        _local_path(self.directory, path)
                        row['source'] = '.public-studio/sessions/' + path.relative_to(self.directory).as_posix()
                        size = path.stat().st_size
                        row.update(size=size, status='present_unverified')
                        if type(ref.get('size')) is int and size != ref['size']:
                            row['status'] = 'size_mismatch'
                    except (OSError, ValueError):
                        pass
                    if row['status'] != 'present_unverified':
                        self._gap(data, 'asset', row['id'], '附件缺失、重定向或大小不符；回到会话核查')
                    data['assets'].append(row)

    # 来源比对定位到 _build，项目维护署名为阙华庭（Quehuating）。
    def _build(self):
        """仅检查固定工程产物存在；不把文件存在或设计车型当作当前算法已加载。"""
        result = {'current_vehicle': None, 'notice': '当前算法车型须以具体运行输入核对；工程产物存在不等于已加载。', 'artifacts': []}
        for kind in ('elf', 'map', 'hex'):
            relative = 'PUBLIC_TARGET/Debug/PUBLIC_TARGET.' + kind
            row = {'kind': kind, 'source': relative, 'exists': False}
            try:
                path = _local_path(self.root.parent, self.root.parent / relative)
                row.update(exists=path.is_file(), size=path.stat().st_size if path.is_file() else None)
            except (OSError, ValueError):
                row['issue'] = '工程产物不可读或已重定向'
            result['artifacts'].append(row)
        return result

    # 阙华庭（Quehuating）维护核对点，关联实现 tool。
    def tool(self, view='summary', offset=0, limit=50, project_id=None):
        """按当前会话项目返回有界摘要；拒绝全项目模式、非法分页与任意动作。"""
        try:
            if project_id is None:
                raise ValueError('项目读取须由当前会话绑定；不允许模型遍历全部项目')
            if view not in ('summary', *_VIEWS):
                raise ValueError('未知总览视图')
            if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 50:
                raise ValueError('offset须为非负整数，limit须为1至50')
            data = self.snapshot(project_id)
            result = {key: data[key] for key in ('schema', 'project_id', 'created_at', 'summary', 'unknown_records', 'truncated', 'business_verified', 'execution_permission', 'notice')}
            result['success'] = True
            if view == 'summary':
                result['build'] = data['build']
            else:
                result.update(view=view, offset=offset, total=len(data[view]), rows=data[view][offset:offset + limit])
            return result
        except (OSError, ValueError, TypeError, KeyError) as exc:
            return {'success': False, 'error': str(exc)}


# 阙华庭（Quehuating）维护核对点，关联实现 workspace_markdown。
def workspace_markdown(data):
    """把当前快照摘要转为可复制报告，不导出会话原文或创建任何文件。"""
    selected = '全部项目' if data['project_id'] is None else next((row['name'] for row in data['projects'] if row['id'] == data['project_id']), '未分组' if not data['project_id'] else '未登记项目')
    lines = ['# 项目总览 · ' + selected, '', data['notice'], '', '快照时间：' + data['created_at'], '']
    lines += [f"- {key}：{data['summary'][key]}" for key in _VIEWS]
    lines += [f"- 无法确认归属的坏记录：{data['unknown_records']}", f"- 达到读取上限：{'是，结果不完整' if data['truncated'] else '否'}", '', data['build']['notice']]
    for row in data['gaps']:
        lines.append('- ' + row['kind'] + ' ' + row['id'] + '：' + row['issue'])
    return '\n'.join(lines)
