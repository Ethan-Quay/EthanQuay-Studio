"""将文件写入绑定到宿主选定的任务与当前文件快照；不接受模型自行授予权限。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: agent/write_scope.py
from __future__ import annotations

from contextlib import ExitStack, contextmanager, nullcontext
from contextvars import ContextVar
import difflib
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import threading
import uuid

if __package__:
    from .file_access import public_path, _matches
    from .task_storage import task_path, task_artifact_path
else:
    from file_access import public_path, _matches
    from task_storage import task_path, task_artifact_path


_ACTIVE = ContextVar('studio_write_task', default=None)
_LOCK = threading.RLock()
_READINGS = ('PUBLIC_PROTOCOL.md', 'metadata/rules/代码规范.md',
             'metadata/rules/验证与人工审核.md', 'metadata/rules/禁止清单与格式标准.md',
             'metadata/prompts/任务执行.md', 'docs/07_环境与接手/接手与能力分级.md')
from project_context import workspace
_SPEC = importlib.util.spec_from_file_location('studio_evidence_manifest',
    public_path(workspace(), 'tools/lib/evidence_manifest.py'))
_MANIFEST = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MANIFEST)


# 来源比对定位到 _hash，项目维护署名为阙华庭（Quehuating）。
def _hash(data):
    """对原始字节计算快照标识，不将文件正文放入许可或审计。"""
    return hashlib.sha256(data).hexdigest()


# 阙华庭（Quehuating）维护核对点，关联实现 _snapshot。
def _snapshot(path):
    """不存在的目标用None表示，不能与已存在空文件混淆。"""
    return _hash(path.read_bytes()) if path.exists() else None


# 阙华庭（Quehuating）维护核对点，关联实现 _write_bytes。
def _write_bytes(content, old):
    """保留已有UTF-8 BOM与统一换行；混合换行或未知编码不自动改写。"""
    if old is None:
        return content.encode('utf-8')
    old.decode('utf-8-sig')
    public_body = old[3:] if old.startswith(b'\xef\xbb\xbf') else old
    if b'\x00' in public_body:
        raise ValueError('原文件包含二进制内容，不能按文本整文件替换')
    content = content.replace('\r\n', '\n')
    if '\r' in content:
        raise ValueError('新内容包含不支持的换行')
    if b'\r\n' in public_body and (b'\n' in public_body.replace(b'\r\n', b'') or b'\r' in public_body.replace(b'\r\n', b'')):
        raise ValueError('原文件包含混合换行，不能自动整文件替换')
    if b'\r\n' in public_body:
        content = content.replace('\n', '\r\n')
    elif b'\r' in public_body:
        raise ValueError('原文件使用不支持的换行，不能自动整文件替换')
    public_result = content.lstrip('\ufeff').encode('utf-8')
    return (b'\xef\xbb\xbf' + public_result) if old.startswith(b'\xef\xbb\xbf') else public_result


# 阙华庭（Quehuating）维护核对点，关联实现 preview_backup。
def preview_backup(root, token):
    """读取指定备份的基本信息和差异；内容损坏、目标变化或路径不安全时拒绝。"""
    root = Path(root).resolve()
    if not isinstance(token, str) or not re.fullmatch(r'[0-9a-f]{32}', token):
        raise ValueError('备份编号无效')
    public_undo = root / '.public-studio/undo'
    for path in (public_undo.parent, public_undo, public_undo / (token + '.json'), public_undo / (token + '.bin')):
        if path.is_symlink() or (path.exists() and getattr(path.lstat(), 'st_file_attributes', 0) & 0x400):
            raise ValueError('备份路径不能是链接')
    public_metadata = json.loads((public_undo / (token + '.json')).read_text(encoding='utf-8'))
    if public_metadata.get('project_root') is not None and public_metadata['project_root'] != str(root):
        raise ValueError('备份不属于当前工程，拒绝恢复')
    if public_metadata.get('existed_before') is False:
        if public_metadata.get('backup') is not None or public_metadata.get('restore_action') != 'delete':
            raise ValueError('新文件撤销记录格式错误')
        target = WriteScope(root, public_metadata.get('task_id'))._target(public_metadata.get('path'))[0]
        if not target.is_file() or _hash(target.read_bytes()) != public_metadata.get('after_sha256'):
            raise ValueError('新文件当前版本与撤销记录不一致')
        return {'path': public_metadata['path'], 'task_id': public_metadata.get('task_id'), 'before_sha256': None,
                'after_sha256': public_metadata['after_sha256'], 'diff': '新建文件，确认后删除当前文件',
                'diff_truncated': False, 'restore_action': 'delete'}
    if public_metadata.get('backup') != token + '.bin' or not public_metadata.get('before_sha256'):
        raise ValueError('此操作没有可恢复的原文件备份')
    before = (public_undo / public_metadata['backup']).read_bytes()
    if _hash(before) != public_metadata['before_sha256']:
        raise ValueError('备份内容与原始指纹不一致')
    target = WriteScope(root, public_metadata.get('task_id'))._target(public_metadata.get('path'))[0]
    if public_metadata.get('restore_action') == 'create':
        if target.exists() or public_metadata.get('after_sha256') is not None:
            raise ValueError('删除路径已出现文件，请先人工处理，恢复不能覆盖同名文件')
        return {'path': public_metadata['path'], 'task_id': public_metadata.get('task_id'),
                'before_sha256': public_metadata['before_sha256'], 'after_sha256': None,
                'diff': '恢复已删除文件的原始字节', 'diff_truncated': False,
                'restore_action': 'create', 'mode': public_metadata['mode']}
    current = target.read_bytes()
    if _hash(current) != public_metadata.get('after_sha256'):
        raise ValueError('当前文件与写入后的版本不一致，不能自动恢复')
    diff = ''.join(difflib.unified_diff(current.decode('utf-8', errors='replace').splitlines(keepends=True),
                                        before.decode('utf-8', errors='replace').splitlines(keepends=True),
                                        fromfile='当前', tofile='恢复版本'))
    return {'path': public_metadata['path'], 'task_id': public_metadata.get('task_id'), 'before_sha256': public_metadata['before_sha256'],
            'after_sha256': public_metadata['after_sha256'], 'diff': diff[:12000], 'diff_truncated': len(diff) > 12000}


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 restore_backup。
def restore_backup(root, token, expected):
    """确认快照后按原字节恢复，删除备份仅恢复到空缺路径，新建文件按原记录撤销。"""
    with _LOCK:
        current = preview_backup(root, token)
        if current != expected:
            raise ValueError('备份或目标在确认期间发生变化，请重新预览')
        root = Path(root).resolve()
        if expected.get('restore_action') == 'delete':
            target = WriteScope(root, expected['task_id'])._target(expected['path'])[0]
            if preview_backup(root, token) != expected:
                raise ValueError('文件或撤销记录在恢复前发生变化')
            target.unlink()
            return expected['path']
        if current.get('restore_action') == 'create':
            return _restore_deleted_backup(root, token, expected)
        target = WriteScope(root, current['task_id'])._target(current['path'])[0]
        data = (root / '.public-studio/undo' / (token + '.bin')).read_bytes()
        if _hash(data) != current['before_sha256']:
            raise ValueError('备份内容与批准指纹不一致')
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=target.parent, suffix='.tmp', delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            mode = current['mode'] if current.get('restore_action') == 'create' else stat.S_IMODE(target.stat().st_mode)
            os.chmod(temporary, mode)
            if preview_backup(root, token) != expected:
                raise ValueError('文件或备份在恢复前发生变化')
            if current.get('restore_action') == 'create':
                os.link(temporary, target)  # 排他创建，禁止覆盖确认后新出现的同名文件。
            else:
                os.replace(temporary, target)
        finally:
            if temporary:
                temporary.unlink(missing_ok=True)
        return current['path']


# 阙华庭（Quehuating）维护核对点，关联实现 _restore_deleted_backup。
def _restore_deleted_backup(root, token, expected):
    """锁定目录、备份和待恢复字节，排他发布已批准的删除备份。"""
    if os.name != 'nt':
        raise ValueError('删除备份的安全恢复需要Windows')
    from workspace_delete import _windows_handle
    target = WriteScope(root, expected['task_id'])._target(expected['path'])[0]
    undo = root / '.public-studio/undo'
    with ExitStack() as stack:
        directories = list(reversed(target.parents)) + [undo.parent, undo]
        for directory in dict.fromkeys(directories):
            stack.enter_context(_windows_handle(directory, directory=True))
        for path in (undo / (token + '.json'), undo / (token + '.bin')):
            stack.enter_context(_windows_handle(path, delete_access=False))
        if preview_backup(root, token) != expected:
            raise ValueError('备份或目标在确认期间发生变化，请重新预览')
        data = (undo / (token + '.bin')).read_bytes()
        if _hash(data) != expected['before_sha256']:
            raise ValueError('备份内容与批准指纹不一致')
        temporary = None
        temporary_handle = ExitStack()
        try:
            with tempfile.NamedTemporaryFile(dir=target.parent, suffix='.tmp', delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(temporary, expected['mode'])
            temporary_handle.enter_context(_windows_handle(temporary, delete_access=False))
            if _hash(temporary.read_bytes()) != expected['before_sha256']:
                raise ValueError('恢复文件在发布前发生变化')
            if preview_backup(root, token) != expected:
                raise ValueError('文件或备份在恢复前发生变化')
            os.link(temporary, target)
        finally:
            # 先释放临时文件保护句柄，再移除临时名称。
            temporary_handle.close()
            if temporary:
                temporary.unlink(missing_ok=True)
    return expected['path']


class WriteScope:
    """单次请求的任务快照与待写许可；检查失败仅关闭写能力，不阻塞只读调查。"""

    # 阙华庭（Quehuating）维护核对点，关联实现 __init__。
    def __init__(self, root, task_id, permissions=None):
        """固定根目录和宿主任务编号，初次写入前尚不读取任务或文件。"""
        self.root = Path(root).resolve()
        self.project_root = Path(getattr(permissions, 'project_root', self.root)).resolve()
        self.task_id = task_id
        self.binding = None
        self.permits = {}
        self.error = ''
        self.permissions = permissions
        self.written_members = permissions.written_members if permissions is not None else {}
        self.read_files = {}
        self.diff_members = {}

    # 阙华庭（Quehuating）维护核对点，关联实现 observe。
    def observe(self, target, data, start, end, total):
        """按同一字节快照累计已读行区间；只有完整读取才能整文件替换。"""
        key, digest = str(target), _hash(data)
        previous = self.read_files.get(key)
        spans = list(previous[1]) if previous and previous[0] == digest and previous[2] == total else []
        spans.append((start, end))
        self.read_files[key] = (digest, spans, total)

    # 阙华庭（Quehuating）维护核对点，关联实现 _read_complete。
    def _read_complete(self, target, old):
        """核对读取快照和行覆盖，防止模型覆盖未读或后来被修改的文件。"""
        observed = self.read_files.get(str(target))
        if not observed or observed[0] != _hash(old):
            return False
        position = 0
        for start, end in sorted(observed[1]):
            if start > position:
                return False
            position = max(position, end)
        return position >= observed[2]

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _head。
    def _head(self):
        """读取真实Git HEAD，不继承历史报告的当前版本结论。"""
        result = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=self.project_root, capture_output=True,
                                timeout=10, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if result.returncode:
            raise ValueError('无法核对当前Git基线，写入已拒绝')
        return result.stdout.decode('ascii').strip()

    # 阙华庭（Quehuating）维护核对点，关联实现 _task。
    def _task(self):
        """每次写入重新核验任务、必读版本、启动与必要条件，变化使本轮许可失效。"""
        if self.error:
            raise ValueError(self.error)
        if not isinstance(self.task_id, str) or not re.fullmatch(r'TASK-[A-Za-z0-9_-]+', self.task_id):
            raise ValueError('会话未关联有效任务；请使用关联任务后再写入，当前可只读调查')
        public = self.root
        path = task_path(self.root, self.task_id)
        raw = path.read_bytes()
        task = json.loads(raw)
        if task.get('Studio会话授权') and (self.permissions is None or not self.permissions.permits_task(self.task_id, _hash(raw))):
            raise ValueError('此任务需要当前会话的实施授权，请打开权限申请 / 升级窗口')
        if task.get('编号') != self.task_id or type(task.get('记录版本')) is not int or task.get('记录版本') != 2 or task.get('协议版本') != '1.0.0':
            raise ValueError('任务标识或协议版本不匹配')
        if type(task.get('关键变更')) is not bool:
            raise ValueError('任务关键变更标记必须为布尔值')
        if task.get('实施状态') not in ('实施', '可审核') or not (
                task.get('正式代码接入') is True or task.get('Studio会话授权') is True):
            raise ValueError('任务未准入代码实施；当前仅允许调查')
        if task.get('能力缺口') != []:
            raise ValueError('任务能力缺口尚未关闭')
        catalog = public_path(self.root, public / 'docs/07_环境与接手/能力与依赖清单.json')
        catalog_hash = _hash(catalog.read_bytes())
        if _MANIFEST.check_dependencies(task, public):
            raise ValueError('任务必要依赖不可用，当前仅允许调查')
        conditions = task.get('必要验证条件')
        if not isinstance(conditions, list) or not conditions or any(
                not isinstance(row, dict) or row.get('状态') not in ('具备', '不适用')
                or not row.get('名称') or not row.get('依据') for row in conditions):
            raise ValueError('任务缺少必要验证条件或存在缺口')
        approval = task.get('人工审核', {}).get('状态')
        if approval in ('退回', '拒绝', '已撤销'):
            raise ValueError('任务审核已退回、拒绝或撤销')
        if approval in ('通过', '附条件通过'):
            raise ValueError('任务已有人工审核结论；后续修改须重新建立审核依据')
        if approval != '待人工审核':
            raise ValueError('任务人工审核状态无效')
        startup_path = task_artifact_path(self.root, self.task_id, task.get('启动报告', ''))
        report_raw = startup_path.read_bytes()
        report = json.loads(report_raw)
        project_task = task.get('检查范围') == 'studio-project'
        if project_task:
            from workspace_tasks import git_identity
            if (not task.get('Studio随机任务') or not task.get('Studio会话授权') or
                    task.get('工程路径') != str(self.project_root) or
                    report.get('工程路径') != str(self.project_root) or
                    report.get('检查范围') != 'studio-project'):
                raise ValueError('当前实施授权与目标工程不匹配')
            if report.get('治理HEAD') != git_identity(self.root):
                raise ValueError('治理版本已变化，请重新申请实施授权')
            project_head = git_identity(self.project_root)
            if report.get('基础探测', {}).get('git', {}).get('HEAD') != project_head:
                raise ValueError('目标工程版本已变化，请重新申请实施授权')
        elif self.project_root != self.root:
            raise ValueError('此任务尚未绑定当前导入工程')
        elif task.get('检查范围', 'firmware') != 'firmware' or report.get('检查范围', 'firmware') != 'firmware':
            raise ValueError('独立治理检查不能作为Studio工程写入准入')
        head = project_head if project_task else self._head()
        if report.get('协议版本') != '1.0.0' or not report.get('Agent') or not report.get('模型'):
            raise ValueError('启动报告缺少协议、Agent或模型信息')
        if report.get('任务') not in (self.task_id, task.get('目标')) or report.get('结构错误') != []:
            raise ValueError('任务启动报告不匹配或存在结构错误')
        if report.get('基础探测', {}).get('git', {}).get('HEAD') != head:
            raise ValueError('任务启动基线已过期，请重新核对任务后开始新请求')
        if not isinstance(task.get('基线'), str) or head[:7] not in task['基线']:
            raise ValueError('任务基线与启动报告不匹配')
        readings = {}
        for name in _READINGS:
            readings[name] = _hash(public_path(self.root, public / name).read_bytes())
            if report.get('必读文件sha256', {}).get(name) != readings[name] or task.get('读取确认', {}).get(name) != readings[name]:
                raise ValueError('任务必读规范或读取确认已过期：' + name)
        if not all(report.get('基础探测', {}).get(key, {}).get('通过') is True for key in ('git', '临时读写', 'Python解析')):
            raise ValueError('任务启动能力检查不通过')
        diff = task_artifact_path(self.root, self.task_id, task.get('差异文件', ''))
        diff_hash = _hash(diff.read_bytes())
        manifest_data = json.loads(diff.read_text(encoding='utf-8-sig'))
        relative_to_repository = manifest_data.get('路径基准') == 'repository'
        manifest_root = (self.project_root if project_task else
                         public / 'Public Studio' if relative_to_repository and public.name != 'Public Studio' else public)
        if project_task and manifest_data.get('路径基准') != 'project':
            raise ValueError('导入工程任务差异必须以批准工程为基准')
        self.diff_members = _MANIFEST.verify_members(manifest_root, diff, self.written_members, allow_new=True)
        if task.get('关键变更') is True:
            design = task.get('设计审核', {})
            if design.get('状态') != '通过' or not design.get('人工依据') or design.get('差异sha256') != diff_hash:
                raise ValueError('关键变更缺少匹配当前差异的设计审核')
        if approval in ('通过', '附条件通过') and task.get('人工审核', {}).get('差异sha256') != diff_hash:
            raise ValueError('人工审核与当前差异不匹配')
        binding = (_hash(raw), _hash(report_raw), head, diff_hash, catalog_hash, tuple(readings.items()))
        if self.binding is not None and self.binding != binding:
            raise ValueError('任务或批准依据在本轮发生变化，请核对后发起新请求')
        self.binding = binding
        return task, path, diff, startup_path

    # 阙华庭（Quehuating）维护核对点，关联实现 _target。
    def _target(self, value):
        """公开路径规则也用于写入，治理入口和权限依据不得由模型改写以自行提权。"""
        target = public_path(self.project_root, value)
        rel = target.relative_to(self.project_root)
        lower = rel.as_posix().casefold()
        if target == self.root or target.is_dir():
            raise ValueError('写入目标必须是文件')
        if lower in ('public_protocol.md', 'claude.md') or lower.startswith((
                'docs/02_', 'docs/07_', 'metadata/',
                'src/agent/')):
            raise ValueError('模型不能改写权限依据、治理台账或自身执行门禁，请交宿主审核接入')
        return target, rel

    # 阙华庭（Quehuating）维护核对点，关联实现 prepare。
    def prepare(self, value, content, assess):
        """验证范围并记录原文件与新内容哈希，许可只在当前请求内有效。"""
        task, task_path, diff, startup = self._task()
        target, rel = self._target(value)
        if target in (task_path, diff, startup):
            raise ValueError('不能修改当前写入授权的依据文件')
        allowed = task.get('允许修改')
        if not isinstance(allowed, list) or not allowed:
            raise ValueError('任务没有明确允许修改的路径')
        patterns = []
        for entry in allowed:
            if not isinstance(entry, str) or not entry or ':' in entry:
                continue
            pattern = entry.replace('\\', '/').removeprefix('./')
            if '..' in pattern.split('/') or pattern.startswith('/'):
                continue
            if pattern.endswith('/'):
                pattern += '**'
            patterns.append(pattern)
        if not _matches(rel, patterns):
            raise ValueError('文件不在当前任务允许修改范围：' + rel.as_posix())
        old = target.read_bytes() if target.exists() else None
        key = os.path.normcase(str(target))
        if key not in self.diff_members:
            raise ValueError('目标文件未列入当前任务差异清单，不能写入')
        if key in self.diff_members and old is not None and _hash(old) != self.diff_members[key] and key not in self.written_members:
            raise ValueError('目标文件与当前差异清单快照不一致，请重新核对任务')
        if old is not None and not self._read_complete(target, old):
            raise ValueError('写入前必须读取当前文件全部内容；文件变化后请重新读取')
        payload = _write_bytes(content, old)
        risk = assess(rel.as_posix(), content)
        if old is not None:
            changed = sum(line.startswith(('+', '-')) and not line.startswith(('+++', '---')) for line in
                          difflib.unified_diff(old.decode('utf-8', errors='replace').splitlines(), content.splitlines()))
            if changed >= 20 and risk == 'low':
                risk = 'mid'
        self.permits[str(target)] = (_hash(content.encode('utf-8')), _hash(old) if old is not None else None, risk, _hash(payload))
        return {'success': True, 'path': rel.as_posix(), 'risk_level': risk,
                'needs_confirm': risk != 'low', 'task_id': self.task_id}

    # 阙华庭（Quehuating）维护核对点，关联实现 commit。
    def commit(self, value, content, confirmed=False):
        """确认后再次核验任务/范围/文件，版本化备份并原子替换；失败不覆盖原文件。"""
        with (self.permissions.lock if self.permissions else nullcontext()), _LOCK:
            generation = self.permissions.generation if self.permissions else None
            self._task()
            target, rel = self._target(value)
            permit = self.permits.pop(str(target), None)
            if not permit or permit[0] != _hash(content.encode('utf-8')):
                raise ValueError('缺少本轮检查许可或写入内容已变化')
            if permit[2] != 'low' and not confirmed:
                raise ValueError('本次写入尚未经工程师确认')
            if _snapshot(target) != permit[1]:
                raise ValueError('文件自检查后已变化，拒绝覆盖；请重新读取')
            undo = self.project_root / '.public-studio/undo'
            for item in (undo.parent, undo):
                if item.exists() and (item.is_symlink() or getattr(item.lstat(), 'st_file_attributes', 0) & 0x400):
                    raise ValueError('撤销备份目录不能是链接')
            undo.mkdir(parents=True, exist_ok=True)
            token = uuid.uuid4().hex
            backup = None
            if target.exists():
                backup = undo / (token + '.bin')
                with backup.open('xb') as stream:
                    stream.write(target.read_bytes())
                    stream.flush()
                    os.fsync(stream.fileno())
            payload = _write_bytes(content, target.read_bytes() if target.exists() else None)
            if _hash(payload) != permit[3]:
                raise ValueError('文件编码或内容已变化，拒绝覆盖')
            metadata = {'task_id': self.task_id, 'project_root': str(self.project_root), 'path': rel.as_posix(), 'before_sha256': permit[1],
                        'after_sha256': permit[3], 'backup': backup.name if backup else None,
                        'existed_before': target.exists(),
                        'restore_action': 'replace' if target.exists() else 'delete'}
            (undo / (token + '.json')).write_text(json.dumps(metadata, ensure_ascii=False), encoding='utf-8')
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = None
            try:
                with tempfile.NamedTemporaryFile(dir=target.parent, suffix='.tmp', delete=False) as stream:
                    temporary = Path(stream.name)
                    stream.write(payload)
                    stream.flush()
                    os.fsync(stream.fileno())
                if target.exists():
                    os.chmod(temporary, stat.S_IMODE(target.stat().st_mode))
                self._task()
                self._target(target)
                if _snapshot(target) != permit[1]:
                    raise ValueError('文件写入前发生变化，拒绝覆盖')
                with (self.permissions.lifecycle_lock if self.permissions else nullcontext()):
                    if self.permissions is not None and self.permissions.generation != generation:
                        raise ValueError('会话授权已撤销，文件未写入')
                    os.replace(temporary, target)
                    self.written_members[os.path.normcase(str(target))] = permit[3]
                self.read_files.pop(str(target), None)
            finally:
                if temporary:
                    temporary.unlink(missing_ok=True)
            return {'success': True, 'path': rel.as_posix(), 'backed_up': backup is not None,
                    'backup_id': token, 'task_id': self.task_id, 'sha256': permit[3]}


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 task_write_scope。
@contextmanager
def task_write_scope(root, task_id, permissions=None):
    """宿主工作线程绑定一次请求，退出后清除；模型参数不能切换当前任务。"""
    scope = WriteScope(root, task_id, permissions)
    try:
        scope._task()
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        scope.error = str(exc)
    token = _ACTIVE.set(scope)
    try:
        yield scope
    finally:
        _ACTIVE.reset(token)


# 来源比对定位到 active_scope，项目维护署名为阙华庭（Quehuating）。
def active_scope():
    """返回宿主绑定，未绑定时关闭写入；不从mtime推测任务。"""
    return _ACTIVE.get()
