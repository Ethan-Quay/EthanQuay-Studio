"""工程内单文件删除与一次性快照，使用Windows句柄锁定并保留可恢复备份。

AI协作草稿，责任工程师待确认。依赖现有公开路径边界和写入恢复格式。
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: agent/workspace_delete.py
from contextlib import ExitStack, contextmanager
import hashlib
import json
import os
from pathlib import Path
import stat
import uuid

from write_scope import WriteScope


# 阙华庭（Quehuating）维护核对点，关联实现 delete_target。
def delete_target(root, value):
    """限定为工程内普通单链接文件，沿用执行门禁及私有文件保护。"""
    if not isinstance(value, str) or not value.strip() or '..' in Path(value).parts:
        raise ValueError('删除需要具体文件路径，不能包含上级目录')
    target, relative = WriteScope(root, '')._target(value)
    info = target.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError('仅支持删除工程内单个普通文件，链接和目录需人工处理')
    return target, relative


# 来源比对定位到 _identity，项目维护署名为阙华庭（Quehuating）。
def _identity(info, content, created_ns=None):
    """把文件身份、时间和原始内容一起绑定，防止同名重建继承授权。"""
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns,
            info.st_ctime_ns if created_ns is None else created_ns, hashlib.sha256(content).hexdigest()]


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 deletion_snapshot。
def deletion_snapshot(root, value):
    """申请时读取普通文件快照，读取前后变化立即拒绝且不返回文件正文。"""
    target, relative = delete_target(root, value)
    before = target.stat()
    with target.open('rb') as stream:
        opened = os.fstat(stream.fileno())
        content = stream.read()
        after = os.fstat(stream.fileno())
    delete_target(root, value)
    identity = _identity(before, content)
    if identity != _identity(opened, content, before.st_ctime_ns) or identity != _identity(after, content, before.st_ctime_ns) or identity != _identity(target.stat(), content):
        raise ValueError('文件在申请期间发生变化，请重新申请')
    return {'path': relative.as_posix(), 'identity': identity}


# 来源比对定位到 _windows_handle，项目维护署名为阙华庭（Quehuating）。
@contextmanager
def _windows_handle(path, directory=False, delete_access=True):
    """打开不共享删除的句柄，文件同时拒绝共享写入，退出时可靠关闭。"""
    import ctypes
    from ctypes import wintypes
    api = ctypes.WinDLL('kernel32', use_last_error=True)
    api.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                               ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    api.CreateFileW.restype = wintypes.HANDLE
    api.CloseHandle.argtypes = [wintypes.HANDLE]
    api.CloseHandle.restype = wintypes.BOOL
    api.GetFileInformationByHandleEx.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    api.GetFileInformationByHandleEx.restype = wintypes.BOOL
    access = 1 if directory else 0x80000000 | (0x10000 if delete_access else 0)  # 目录读取访问配合共享模式保护，文件读取加DELETE
    share = 3 if directory else 1
    flags = 0x00200000 | (0x02000000 if directory else 0)  # 打开链接本体及目录
    handle = api.CreateFileW(str(path), access, share, None, 3, flags, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        attributes = (wintypes.DWORD * 2)()
        if not api.GetFileInformationByHandleEx(handle, 9, ctypes.byref(attributes), ctypes.sizeof(attributes)):
            raise ctypes.WinError(ctypes.get_last_error())
        if attributes[0] & 0x400:
            raise ValueError('删除路径不能包含链接或目录联接')
        yield handle, api
    finally:
        if not api.CloseHandle(handle):
            raise ctypes.WinError(ctypes.get_last_error())


# 阙华庭（Quehuating）维护核对点，关联实现 _backup。
def _backup(root, relative, content, task_id, mode, stack):
    """删除前排他保存原始字节与恢复元数据，失败阻断删除并保留已有证据。"""
    undo = Path(root) / '.public-studio/undo'
    for item in (undo.parent, undo):
        if item.is_symlink() or (item.exists() and getattr(item.lstat(), 'st_file_attributes', 0) & 0x400):
            raise ValueError('撤销备份目录不能是链接')
    undo.mkdir(parents=True, exist_ok=True)
    token = uuid.uuid4().hex
    # 持续保护目录与已落盘的备份，直到删除提交完成。
    for directory in (Path(root), undo.parent, undo):
        stack.enter_context(_windows_handle(directory, directory=True))
    backup = undo / (token + '.bin')
    metadata_path = undo / (token + '.json')
    with backup.open('xb') as stream:
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())
    metadata = {'task_id': task_id, 'project_root': str(Path(root).resolve()), 'path': relative.as_posix(),
                'before_sha256': hashlib.sha256(content).hexdigest(), 'after_sha256': None,
                'backup': token + '.bin', 'existed_before': True,
                'restore_action': 'create', 'mode': stat.S_IMODE(mode)}
    with metadata_path.open('x', encoding='utf-8') as stream:
        json.dump(metadata, stream, ensure_ascii=False)
        stream.flush()
        os.fsync(stream.fileno())
    for path in (backup, metadata_path):
        stack.enter_context(_windows_handle(path, delete_access=False))
    if backup.read_bytes() != content or json.loads(metadata_path.read_text(encoding='utf-8')) != metadata:
        raise ValueError('备份在保护前发生变化，删除已取消')
    return token


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 delete_approved_file。
def delete_approved_file(root, snapshot, task_id, commit_context):
    """Windows锁定父目录和文件，复核批准快照、备份并原子提交删除。"""
    if os.name != 'nt':
        raise ValueError('当前安全删除实现需要Windows，请在Windows Studio中执行')
    import ctypes
    from ctypes import wintypes
    import msvcrt
    target, relative = delete_target(root, snapshot['path'])
    with ExitStack() as stack:
        for parent in reversed(target.parents):
            stack.enter_context(_windows_handle(parent, directory=True))
        handle, api = stack.enter_context(_windows_handle(target))
        # 复制句柄交给Python读取，原句柄仍由上下文独立持有。
        api.GetCurrentProcess.restype = wintypes.HANDLE
        api.DuplicateHandle.argtypes = [wintypes.HANDLE, wintypes.HANDLE, wintypes.HANDLE,
                                       ctypes.POINTER(wintypes.HANDLE), wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        api.DuplicateHandle.restype = wintypes.BOOL
        duplicate = wintypes.HANDLE()
        process = api.GetCurrentProcess()
        if not api.DuplicateHandle(process, handle, process, ctypes.byref(duplicate), 0, False, 2):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            descriptor = msvcrt.open_osfhandle(duplicate.value, os.O_RDONLY | os.O_BINARY)
        except BaseException:
            api.CloseHandle(duplicate)
            raise
        with os.fdopen(descriptor, 'rb') as stream:
            info = os.fstat(stream.fileno())
            content = stream.read()
        delete_target(root, snapshot['path'])
        current = target.stat()
        # Windows的stat/fstat可能使用不同时间来源，创建时间统一取已锁定路径。
        if (info.st_nlink != 1 or _identity(current, content) != snapshot['identity'] or
                _identity(info, content, current.st_ctime_ns) != snapshot['identity']):
            raise ValueError('文件自申请后已变化，请重新申请删除')
        token = _backup(root, relative, content, task_id, info.st_mode, stack)
        api.SetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        api.SetFileInformationByHandle.restype = wintypes.BOOL
        disposition = wintypes.DWORD(3)  # DELETE | POSIX_SEMANTICS，关闭本句柄后移除文件名
        with commit_context():
            if not api.SetFileInformationByHandle(handle, 21, ctypes.byref(disposition), ctypes.sizeof(disposition)):
                raise ctypes.WinError(ctypes.get_last_error())
    return {'success': True, 'path': relative.as_posix(), 'deleted': True,
            'backed_up': True, 'backup_id': token, 'task_id': task_id}
