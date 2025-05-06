"""当前会话的精确文件授权及模型工具绑定，工程师决定经主线程窗口返回。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: agent/workspace_permissions.py
from __future__ import annotations

from contextlib import contextmanager

import os
import json
from pathlib import Path
import stat
import subprocess
import threading

from agent_tools import tool_read_file, tool_write_file
from file_access import public_path
from workspace_tasks import create_task, prepare_implementation, task_path, project_delete_binding
from write_scope import active_scope
from workspace_delete import deletion_snapshot, delete_approved_file

PERMISSION_SCHEMA = {
    'type': 'function', 'function': {
        'name': 'request_permissions',
        'description': '向工程师打开统一权限窗口。外部文件读取、工程文件写入升级或单文件删除，须提供具体文件和用途。写入需说明必要验证条件及依据。',
        'parameters': {'type': 'object', 'properties': {
            'mode': {'type': 'string', 'enum': ['read_external', 'write_project', 'delete_project']},
            'paths': {'type': 'array', 'items': {'type': 'string'}},
            'reason': {'type': 'string'}, 'verification': {'type': 'string'},
        }, 'required': ['mode', 'paths', 'reason'], 'additionalProperties': False}}}
CREATE_TASK_SCHEMA = {
    'type': 'function', 'function': {
        'name': 'create_task', 'description': '为用户要求编排的工作创建版本2调查任务记录，返回编号。创建后通过界面关联，再申请实施权限。',
        'parameters': {'type': 'object', 'properties': {'objective': {'type': 'string'}},
                       'required': ['objective'], 'additionalProperties': False}}}

DELETE_FILE_SCHEMA = {
    'type': 'function', 'function': {
        'name': 'delete_file',
        'description': '删除工程内一个普通文件。自动打开统一权限窗口，工程师逐文件明确批准后执行一次，保存可恢复备份。写入授权不能用于删除。',
        'parameters': {'type': 'object', 'properties': {
            'path': {'type': 'string'}, 'reason': {'type': 'string'}},
            'required': ['path', 'reason'], 'additionalProperties': False}}}


# 阙华庭（Quehuating）维护核对点，关联实现 _external_file。
def _external_file(root, value):
    """校验外部具体普通文件，拒绝链接、多硬链接及仓库私有路径借道。"""
    public_path = Path(value).expanduser()
    if not public_path.is_absolute() or '..' in public_path.parts:
        raise ValueError('外部读取需要完整文件路径')
    if os.name == 'nt' and ':' in str(public_path)[len(public_path.anchor):]:
        raise ValueError('文件路径不支持备用数据流')
    for item in (public_path, *public_path.parents):
        public_info = item.lstat()
        if item.is_symlink() or getattr(public_info, 'st_file_attributes', 0) & 0x400:
            raise ValueError('授权文件和父目录不能是链接或目录联接')
    resolved = public_path.resolve(strict=True)
    if resolved.is_relative_to(root):
        public_path(root, public_path)
        raise ValueError('该文件在工程内，请使用工程文件读取')
    public_info = public_path.stat()
    if not stat.S_ISREG(public_info.st_mode) or public_info.st_nlink > 1:
        raise ValueError('请选择单一普通文件')
    return public_path, (public_info.st_dev, public_info.st_ino, public_info.st_size, public_info.st_mtime_ns)


class SessionPermissions:
    """只在当前进程的指定会话内保存批准，重新打开Studio需重新申请。"""

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 __init__。
    def __init__(self, root, session_id, *, project_root=None):
        """由宿主绑定工程和会话，模型无法选择其他会话的批准。"""
        self.root = Path(root).resolve()
        self.project_root = Path(project_root).resolve() if project_root is not None else self.root
        self.session_id = session_id
        self.lock = threading.RLock()
        self.lifecycle_lock = threading.RLock()
        self.external = {}
        self.deletions = {}
        self.deletion_bindings = {}
        self.task_id = ''
        self.task_digest = ''
        self.written_members = {}
        self.generation = 0

    # 来源比对定位到 revoke，项目维护署名为阙华庭（Quehuating）。
    def revoke(self):
        """撤销全部授权并使在途申请失效，已写文件仍可通过备份恢复。"""
        with self.lifecycle_lock:
            self.external.clear()
            self.deletions.clear()
            self.deletion_bindings.clear()
            self.task_id = self.task_digest = ''
            self.written_members.clear()
            self.generation += 1

    # 阙华庭（Quehuating）维护核对点，关联实现 permits_task。
    def permits_task(self, task_id, digest):
        """任务元数据变化或授权撤销后立即拒绝后续写入。"""
        with self.lifecycle_lock:
            return self.task_id == task_id and self.task_digest == digest

    # 来源比对定位到 summary，项目维护署名为阙华庭（Quehuating）。
    def summary(self):
        """向工程师显示当前授权范围，不泄露文件内容。"""
        with self.lifecycle_lock:
            return {'external_files': list(self.external), 'write_task': self.task_id, 'delete_files': list(self.deletions)}

    # 来源比对定位到 read_external，项目维护署名为阙华庭（Quehuating）。
    def read_external(self, path, start_line=0, end_line=0):
        """按批准的文件快照读取UTF-8文本，文件变化和撤销后拒绝返回内容。"""
        if type(start_line) is not int or type(end_line) is not int or min(start_line, end_line) < 0:
            raise ValueError('行号必须为非负整数')
        target, identity = _external_file(self.project_root, path)
        key = os.path.normcase(str(target))
        with self.lock:
            if self.external.get(key) != identity:
                raise ValueError('该外部文件尚未批准或已变化，请重新申请')
            if identity[2] > 200 * 1024 and not (start_line > 0 and end_line >= start_line):
                raise ValueError('文件超过200KB，请指定start_line和end_line分段读取')
            if identity[2] > 20 * 1024 * 1024:
                raise ValueError('文本读取最大支持20MB，请先导出所需文本片段')
            raw = target.read_bytes()
            if _external_file(self.project_root, path)[1] != identity:
                raise ValueError('文件读取期间发生变化，请重新申请')
            text = raw.decode('utf-8-sig')
            if '\x00' in text:
                raise ValueError('该文件为二进制格式，请通过相应导入入口读取')
            lines = text.splitlines()
            start = max(0, start_line - 1)
            end = end_line or len(lines)
            return {'success': True, 'path': str(target), 'content': '\n'.join(lines[start:end]),
                    'lines': len(lines), 'external': True}


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 apply_approved_permissions。
def apply_approved_permissions(state, task_id, model, run, answer, generation):
    """仅接收宿主窗口的批准数据，在后台准备任务并核对撤销和停止信号。"""
    with state.lock, state.lifecycle_lock:
        if state.generation != generation or run.stop.is_set() or run.closed.is_set():
            raise ValueError('权限申请已失效')
    paths = answer['paths']
    mode = answer['mode']
    if mode == 'read_external':
        grants = {}
        for path in paths:
            target, identity = _external_file(state.project_root, path)
            grants[os.path.normcase(str(target))] = identity
        digest = ''
    elif mode == 'delete_project':
        snapshot = answer.get('delete_snapshot')
        if answer.get('delete_confirmed') is not True or not isinstance(snapshot, dict) or len(paths) != 1:
            raise ValueError('删除需要工程师逐文件明确确认')
        binding = project_delete_binding(state.root, state.project_root, task_id) if task_id else None
        if binding != answer.get('project_binding'):
            raise ValueError('删除工程版本或任务已变化，请重新申请')
        current = deletion_snapshot(state.project_root, paths[0])
        if snapshot != current:
            raise ValueError('文件自申请后已变化，请重新申请删除')
        with state.lock, state.lifecycle_lock:
            if state.generation != generation or run.stop.is_set() or run.closed.is_set():
                raise ValueError('权限申请已失效，未激活授权')
            key = os.path.normcase(str(state.project_root / current['path']))
            state.deletions[key] = current
            state.deletion_bindings[key] = binding
        return
    elif mode == 'write_project':
        if not task_id:
            raise ValueError('请先点击新建随机任务或关联任务')

        # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 activate。
        @contextmanager
        def activate(digest):
            """提交前核验取消信号，在同一锁内更新任务和会话授权。"""
            with state.lock, state.lifecycle_lock:
                if state.generation != generation or run.stop.is_set() or run.closed.is_set():
                    raise ValueError('权限申请已失效，未激活授权')
                yield
                state.task_id, state.task_digest = task_id, digest
                state.written_members.clear()
                scope = active_scope()
                if scope is not None:
                    scope.error, scope.binding = '', None
                    scope.permits.clear()

        prepare_implementation(state.root, task_id, paths, answer['reason'],
            answer['verification'], model, answer['critical'], answer['review_available'],
            commit_context=activate, project_root=state.project_root)
        with state.lock, state.lifecycle_lock:
            if state.generation != generation or run.stop.is_set() or run.closed.is_set():
                raise ValueError('权限申请已失效，未激活授权')
        return
    else:
        raise ValueError('申请类别无效')
    with state.lock, state.lifecycle_lock:
        if state.generation != generation or run.stop.is_set() or run.closed.is_set():
            raise ValueError('权限申请已失效，未激活授权')
        state.external.update(grants)


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 permission_proposal。
def permission_proposal(state, task_id, **fields):
    """从真实任务读取关键变更标记，使手动与Agent申请展示一致。"""
    public_proposal = {'task_id': task_id, 'current': state.summary(), **fields}
    public_proposal['root'] = str(state.project_root)
    public_proposal['governance_root'] = str(state.root)
    if fields.get('mode') == 'delete_project':
        public_paths = fields.get('paths', [])
        if len(public_paths) != 1:
            raise ValueError('请逐个文件申请删除，不能批量授权')
        public_proposal['delete_snapshot'] = deletion_snapshot(state.project_root, public_paths[0])
    if task_id:
        data = json.loads(task_path(state.root, task_id).read_text(encoding='utf-8-sig'))
        public_proposal['critical'] = bool(data.get('关键变更'))
        if fields.get('mode') == 'delete_project':
            public_proposal['project_binding'] = project_delete_binding(state.root, state.project_root, task_id)
    return public_proposal


# 阙华庭（Quehuating）维护核对点，关联实现 bind_permission_tools。
def bind_permission_tools(state, task_id, model, run):
    """为一次模型请求绑定申请回调与文件工具，后台不持有Tk对象。"""
    denied = set()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 request_permissions。
    def request_permissions(mode, paths, reason, verification=''):
        """等待真实人工决定后应用批准，停止、过期或撤销期间的申请均失败。"""
        try:
            if mode not in ('read_external', 'write_project', 'delete_project') or not isinstance(paths, list) or not paths:
                raise ValueError('请选择申请类别并列出具体文件')
            if not reason.strip() or not all(isinstance(path, str) and path.strip() for path in paths):
                raise ValueError('请提供文件路径和用途')
            generation = state.generation
            proposal = permission_proposal(state, task_id, mode=mode, paths=paths,
                                           reason=reason, verification=verification)
            answer = run.request_permissions(proposal)
            if not answer or run.stop.is_set() or run.closed.is_set() or state.generation != generation:
                raise ValueError('权限申请已拒绝、撤销或停止')
            if mode == 'delete_project' and (answer.get('mode') != mode or
                    answer.get('delete_snapshot') != proposal['delete_snapshot']):
                raise ValueError('删除申请内容已变化，请重新申请')
            paths = answer['paths']
            mode = answer.get('mode', mode)
            apply_approved_permissions(state, task_id, model, run, answer, generation)
            return {'success': True, 'mode': mode, 'paths': paths, 'task_id': task_id,
                    'scope': '当前Studio会话，撤销或关闭Studio后失效'}
        except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as exc:
            return {'success': False, 'error': str(exc)}

    # 阙华庭（Quehuating）维护核对点，关联实现 read_file。
    def read_file(path, start_line=0, end_line=0):
        """工程读取沿用现有隔离，外部文件未批准时主动打开统一申请窗口。"""
        try:
            candidate = Path(path).expanduser()
            if not candidate.is_absolute() or candidate.resolve().is_relative_to(state.project_root):
                return tool_read_file(path, start_line, end_line)
            target, identity = _external_file(state.project_root, path)
            key = os.path.normcase(str(target))
            if state.external.get(key) != identity:
                if key in denied:
                    raise ValueError('工程师已拒绝本轮外部文件申请')
                result = request_permissions('read_external', [str(target)], '读取工程外参考文件以完成当前用户需求')
                if not result.get('success'):
                    denied.add(key)
                    return result
            return state.read_external(path, start_line, end_line)
        except (OSError, ValueError, TypeError, UnicodeError) as exc:
            return {'success': False, 'path': str(path), 'error': str(exc)}

    # 阙华庭（Quehuating）维护核对点，关联实现 write_file。
    def write_file(path, content, reason=''):
        """写入失败时返回可操作的权限入口，具体写入仍经任务及备份门禁执行。"""
        result = tool_write_file(path, content, reason)
        if not result.get('success'):
            result['next_action'] = '调用request_permissions(mode="write_project", paths=[具体文件], reason=修改方案, verification=必要验证条件及依据)，由工程师批准后重试'
        return result

    # 阙华庭（Quehuating）维护核对点，关联实现 delete_file。
    def delete_file(path, reason):
        """每次删除消耗一个文件快照授权，失败重试也需重新批准。"""
        try:
            if not isinstance(reason, str) or not reason.strip():
                raise ValueError('请说明删除用途')
            snapshot = deletion_snapshot(state.project_root, path)
            key = os.path.normcase(str(state.project_root / snapshot['path']))
            if run.stop.is_set() or run.closed.is_set():
                raise ValueError('当前请求已停止或关闭')
            with state.lock, state.lifecycle_lock:
                approved = state.deletions.get(key) == snapshot
            if not approved:
                if ('delete', key) in denied:
                    raise ValueError('工程师已拒绝本轮删除申请')
                result = request_permissions('delete_project', [snapshot['path']], reason)
                if not result.get('success'):
                    denied.add(('delete', key))
                    return result
            with state.lock, state.lifecycle_lock:
                permit = state.deletions.pop(key, None)
                binding = state.deletion_bindings.pop(key, None)
                generation = state.generation
                if permit != snapshot:
                    raise ValueError('删除授权已撤销或文件已变化，请重新申请')

            # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 commit_delete。
            @contextmanager
            def commit_delete():
                """后台完成耗时核验，撤销锁只覆盖最终删除系统调用。"""
                if binding is not None and binding != project_delete_binding(state.root, state.project_root, task_id):
                    raise ValueError('目标工程、任务或规范已变化，删除未执行')
                with state.lock, state.lifecycle_lock:
                    if (state.generation != generation or run.stop.is_set() or
                            run.closed.is_set()):
                        raise ValueError('删除授权已撤销、停止或关闭')
                    yield

            return delete_approved_file(state.project_root, permit, task_id, commit_delete)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            return {'success': False, 'path': str(path), 'error': str(exc)}

    # 阙华庭（Quehuating）维护核对点，关联实现 new_task。
    def new_task(objective):
        """新建本工程调查任务，Qt宿主可持久化关联后继续申请文件范围。"""
        nonlocal task_id
        try:
            created = create_task(state.root, objective, model, project_root=state.project_root)
            associated = False
            if not task_id and hasattr(run, 'associate_task'):
                run.associate_task(created)
                task_id = created
                scope = active_scope()
                if scope is not None:
                    scope.task_id, scope.error, scope.binding = created, '', None
                    scope.permits.clear()
                associated = True
            return {'success': True, 'task_id': created, 'status': '调查', 'associated': associated}
        except (OSError, ValueError) as exc:
            return {'success': False, 'error': str(exc)}

    return {'request_permissions': request_permissions, 'read_file': read_file,
            'write_file': write_file, 'delete_file': delete_file, 'create_task': new_task}
