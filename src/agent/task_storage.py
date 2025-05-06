"""Studio任务记录本地化存储；正式任务位于Studio产品仓库文档目录。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: agent/task_storage.py
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat

from file_access import public_path

_TASK_ID = re.compile(r'TASK-[A-Za-z0-9_-]+')
_ADHOC_ID = re.compile(r'TASK-[0-9]{8}-ADHOC-[A-F0-9]{12}')
_TASK_RELATIVE = Path('metadata/06_任务与交付')
_EVIDENCE_RELATIVE = Path('metadata/03_质量与测试/证据')
_LOCAL_TASKS = Path('.public-studio/tasks')
_MAX_TASK_BYTES = 1_000_000
_EVIDENCE_PREFIX = 'metadata/03_质量与测试/证据/'


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 is_adhoc_task。
def is_adhoc_task(task_id):
    """仅识别Studio以随机UUID创建的本机临时任务编号。"""
    return isinstance(task_id, str) and _ADHOC_ID.fullmatch(task_id) is not None


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _checked_local。
def _checked_local(root, path):
    """检查本机任务路径位于忽略目录内，且路径链不含链接或重解析点。"""
    root = Path(root).resolve()
    state = root / '.public-studio'
    path = Path(path)
    if not path.is_absolute():
        path = root / path
    absolute = Path(os.path.abspath(path))
    if not absolute.is_relative_to(state) or absolute.resolve() != absolute:
        raise ValueError('本机临时任务路径越界或被重定向')
    current = state
    for part in absolute.relative_to(state).parts:
        current = current / part
        try:
            info = current.lstat()
        except FileNotFoundError:
            continue
        if (stat.S_ISLNK(info.st_mode)
                or getattr(info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400)):
            raise ValueError('本机临时任务路径不能通过链接或目录联接访问')
    return absolute


# 来源比对定位到 task_path，项目维护署名为阙华庭（Quehuating）。
def task_path(root, task_id, allow_legacy=True):
    """返回任务编号对应的受限路径；随机任务优先读Git忽略的本机目录。"""
    if not isinstance(task_id, str) or not _TASK_ID.fullmatch(task_id):
        raise ValueError('任务编号无效')
    root = Path(root).resolve()
    if is_adhoc_task(task_id):
        local = _checked_local(root, _LOCAL_TASKS / task_id / 'task.json')
        if local.is_file() or not allow_legacy:
            return local
        legacy = root / _TASK_RELATIVE / (task_id + '.json')
        if not legacy.is_file():
            legacy = root / 'Public Studio' / _TASK_RELATIVE / (task_id + '.json')
        if legacy.is_file():
            return public_path(root, legacy)
        return local
    direct = root / _TASK_RELATIVE / (task_id + '.json')
    legacy = root / 'Public Studio' / _TASK_RELATIVE / (task_id + '.json')
    return public_path(root, direct if direct.exists() or not legacy.exists() else legacy)


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 task_source。
def task_source(root, task_id):
    """返回适合任务索引展示的仓库相对路径，不改变物理存储位置。"""
    return task_path(root, task_id).relative_to(Path(root).resolve()).as_posix()


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 task_evidence_dir。
def task_evidence_dir(root, task_id, suffix=''):
    """返回任务对应的证据目录；临时任务证据永远留在本机忽略目录。"""
    if not isinstance(suffix, str) or (suffix and not re.fullmatch(r'-[A-Za-z0-9_-]{1,64}', suffix)):
        raise ValueError('任务证据后缀无效')
    root = Path(root).resolve()
    if is_adhoc_task(task_id):
        relative = _LOCAL_TASKS / task_id / 'evidence'
        if suffix:
            relative /= suffix[1:]
        return _checked_local(root, relative)
    direct = root / _EVIDENCE_RELATIVE / (task_id + suffix)
    legacy = root / 'Public Studio' / _EVIDENCE_RELATIVE / (task_id + suffix)
    return public_path(root, direct if direct.parent.exists() or not legacy.parent.exists() else legacy)


# 来源比对定位到 task_artifact_reference，项目维护署名为阙华庭（Quehuating）。
def task_artifact_reference(root, task_id, path):
    """将任务证据路径编码为相对引用；本机临时任务引用保持在.gitignore范围内。"""
    root = Path(root).resolve()
    path = Path(path).resolve()
    if is_adhoc_task(task_id):
        local = _checked_local(root, path)
        return local.relative_to(root).as_posix()
    return path.relative_to(root).as_posix()


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 task_artifact_path。
def task_artifact_path(root, task_id, reference):
    """解析任务记录中的指定证据，只允许本任务本机目录或兼容旧证据目录。"""
    if not isinstance(reference, str) or not reference or Path(reference).is_absolute() or '..' in Path(reference).parts:
        raise ValueError('任务证据引用无效')
    root = Path(root).resolve()
    if is_adhoc_task(task_id):
        prefix = (_LOCAL_TASKS / task_id).as_posix() + '/'
        normalized = reference.replace('\\', '/')
        if normalized.startswith(prefix):
            return _checked_local(root, root / Path(normalized))
        # 兼容尚未迁移的旧Studio随机任务证据，限制在匹配编号的证据子目录。
        public_prefix = _EVIDENCE_RELATIVE.as_posix() + '/'
        legacy_prefix = 'Public Studio/' + public_prefix
        if normalized.startswith(public_prefix) or normalized.startswith(legacy_prefix):
            prefix = legacy_prefix if normalized.startswith(legacy_prefix) else public_prefix
            suffix = normalized[len(prefix):]
            folder = suffix.split('/', 1)[0]
            if folder == task_id or folder.startswith(task_id + '-'):
                return public_path(root, root / Path(normalized))
        raise ValueError('临时任务证据引用不属于当前任务')
    return public_path(root, root / Path(reference))


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 read_task_record。
def read_task_record(root, task_id):
    """按任务编号读取有限大小的记录及其受限物理路径。"""
    path = task_path(root, task_id)
    if not path.is_file():
        raise FileNotFoundError('任务记录不存在：' + task_id)
    if is_adhoc_task(task_id):
        path = _checked_local(root, path)
        if path.stat().st_nlink > 1:
            raise ValueError('本机任务记录不能使用多硬链接文件')
    with path.open('rb') as stream:
        raw = stream.read(_MAX_TASK_BYTES + 1)
    if len(raw) > _MAX_TASK_BYTES:
        raise ValueError('任务记录超过1MB读取限制')
    return path, raw



# 阙华庭（Quehuating）维护核对点，关联实现 migrate_legacy_adhoc_tasks。
def migrate_legacy_adhoc_tasks(root):
    """将仓库内旧Studio随机任务及其证据原子搬入Git忽略目录并更新引用。"""
    root = Path(root).resolve()
    public = root / 'Public Studio' if (root / 'Public Studio' / _TASK_RELATIVE).is_dir() else root
    tasks = public / _TASK_RELATIVE
    evidence = public / _EVIDENCE_RELATIVE
    if not tasks.is_dir():
        return {'migrated': [], 'count': 0}
    moved = []
    for source_task in sorted(tasks.glob('TASK-*-ADHOC-*.json')):
        task_id = source_task.stem
        if not is_adhoc_task(task_id):
            continue
        if source_task.is_symlink() or source_task.stat().st_nlink > 1:
            raise ValueError('拒绝迁移链接或多硬链接临时任务：' + task_id)
        raw = source_task.read_bytes()
        if len(raw) > _MAX_TASK_BYTES:
            raise ValueError('临时任务记录超过1MB：' + task_id)
        try:
            record = json.loads(raw.decode('utf-8-sig'))
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise ValueError('临时任务记录损坏，未迁移：' + task_id) from exc
        if not isinstance(record, dict) or record.get('编号') != task_id or record.get('Studio随机任务') is not True:
            continue
        destination = _checked_local(root, _LOCAL_TASKS / task_id)
        if destination.exists():
            raise ValueError('本机已存在同编号任务，拒绝覆盖或合并：' + task_id)
        legacy_folders = []
        if evidence.is_dir():
            for folder in sorted(evidence.iterdir()):
                if folder.name == task_id or folder.name.startswith(task_id + '-'):
                    if folder.is_symlink() or not folder.is_dir():
                        raise ValueError('旧任务证据目录无效，未迁移：' + task_id)
                    legacy_folders.append(folder)
        references = {}
        for folder in legacy_folders:
            _checked_local(root, _LOCAL_TASKS / task_id / 'evidence' / folder.name)
            for item in [folder, *folder.rglob('*')]:
                if item.is_symlink() or (item.exists() and getattr(item.lstat(), 'st_file_attributes', 0)
                                          & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400)):
                    raise ValueError('旧任务证据包含链接，拒绝迁移：' + str(item))
                if item.is_file() and item.stat().st_nlink > 1:
                    raise ValueError('旧任务证据包含多硬链接，拒绝迁移：' + str(item))
        # 阙华庭（Quehuating）维护核对点，关联实现 rewrite。
        def rewrite(value):
            """仅重写指向当前任务自有证据目录的仓库相对引用。"""
            if isinstance(value, dict):
                return {key: rewrite(item) for key, item in value.items()}
            if isinstance(value, list):
                return [rewrite(item) for item in value]
            if not isinstance(value, str):
                return value
            normalized = value.replace('\\', '/')
            if not normalized.startswith(_EVIDENCE_PREFIX):
                return value
            suffix = normalized[len(_EVIDENCE_PREFIX):]
            folder_name, separator, rest = suffix.partition('/')
            if not separator or not (folder_name == task_id or folder_name.startswith(task_id + '-')):
                return value
            source = evidence / folder_name / Path(rest)
            if not source.is_file():
                raise ValueError('临时任务证据引用缺失，未迁移：' + value)
            target = _LOCAL_TASKS / task_id / 'evidence' / folder_name / Path(rest)
            _checked_local(root, target)
            references[source] = target
            return target.as_posix()
        migrated_record = rewrite(record)
        # 目录作为一个事务复制；任务JSON最后落盘，保证编号查找不会指向不完整副本。
        temporary = _checked_local(root, _LOCAL_TASKS / (task_id + '.migration-' + os.urandom(8).hex()))
        try:
            temporary.mkdir(parents=True, exist_ok=False)
            for folder in legacy_folders:
                target = temporary / 'evidence' / folder.name
                shutil.copytree(folder, target)
                for original in [folder, *folder.rglob('*')]:
                    if original.is_file():
                        copied = target / original.relative_to(folder)
                        if hashlib.sha256(original.read_bytes()).digest() != hashlib.sha256(copied.read_bytes()).digest():
                            raise OSError('临时任务证据复制校验失败：' + str(original))
            for reference, target in references.items():
                references[reference] = temporary / target.relative_to(_LOCAL_TASKS / task_id)
            final_record = temporary / 'task.json'
            with final_record.open('w', encoding='utf-8', newline='\n') as stream:
                stream.write(json.dumps(migrated_record, ensure_ascii=False, indent=2) + '\n')
            # 以同盘目录重命名原子发布本机副本。
            destination.parent.mkdir(parents=True, exist_ok=True)
            temporary.rename(destination)
            for reference, target in references.items():
                published = destination / target.relative_to(temporary)
                if hashlib.sha256(reference.read_bytes()).digest() != hashlib.sha256(published.read_bytes()).digest():
                    raise OSError('发布后任务证据指纹不匹配：' + str(reference))
            if hashlib.sha256(json.dumps(migrated_record, ensure_ascii=False, indent=2).encode('utf-8') + b'\n').digest() != hashlib.sha256((destination / 'task.json').read_bytes()).digest():
                raise OSError('发布后临时任务JSON指纹不匹配：' + task_id)
            # 只有全部目标内容及任务JSON读回验证通过后才移除旧跟踪源。
            source_task.unlink()
            for folder in legacy_folders:
                shutil.rmtree(folder)
            moved.append(task_id)
        except Exception:
            if temporary.exists():
                shutil.rmtree(temporary, ignore_errors=True)
            # 已发布但删除旧源前失败时保留两份，不丢数据；下一轮报告冲突供人工处理。
            raise
    return {'migrated': moved, 'count': len(moved)}
