"""Windows受管进程树与worker生命周期Job，供经典及Qt入口共用。

输入自有子进程命令、环境和工作目录，输出Popen及可确认的回收结果。
仅依赖标准库，Job句柄由创建者持有且不可继承。
AI协作草稿，责任工程师待确认。
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: core/process_tree.py

import ctypes as C
import os
import subprocess
import threading
import time


_process_job_handle = None
_process_job_lock = threading.Lock()


class _JobBasicLimitInformation(C.Structure):
    """Windows Job Object的基本限制布局。"""

    _fields_ = [
        ('PerProcessUserTimeLimit', C.c_int64),
        ('PerJobUserTimeLimit', C.c_int64),
        ('LimitFlags', C.c_uint32),
        ('MinimumWorkingSetSize', C.c_size_t),
        ('MaximumWorkingSetSize', C.c_size_t),
        ('ActiveProcessLimit', C.c_uint32),
        ('Affinity', C.c_size_t),
        ('PriorityClass', C.c_uint32),
        ('SchedulingClass', C.c_uint32),
    ]


class _JobIoCounters(C.Structure):
    """Windows Job Object的累计I/O计数器布局。"""

    _fields_ = [(name, C.c_uint64) for name in (
        'ReadOperationCount', 'WriteOperationCount', 'OtherOperationCount',
        'ReadTransferCount', 'WriteTransferCount', 'OtherTransferCount',
    )]


class _JobExtendedLimitInformation(C.Structure):
    """启用关闭即终止成员进程的Job Object扩展限制布局。"""

    _fields_ = [
        ('BasicLimitInformation', _JobBasicLimitInformation),
        ('IoInfo', _JobIoCounters),
        ('ProcessMemoryLimit', C.c_size_t),
        ('JobMemoryLimit', C.c_size_t),
        ('PeakProcessMemoryUsed', C.c_size_t),
        ('PeakJobMemoryUsed', C.c_size_t),
    ]


class _JobAccountingInformation(C.Structure):
    """读取Job Object当前活动进程数的统计布局。"""

    _fields_ = [
        ('TotalUserTime', C.c_int64),
        ('TotalKernelTime', C.c_int64),
        ('ThisPeriodTotalUserTime', C.c_int64),
        ('ThisPeriodTotalKernelTime', C.c_int64),
        ('TotalPageFaultCount', C.c_uint32),
        ('TotalProcesses', C.c_uint32),
        ('ActiveProcesses', C.c_uint32),
        ('TotalTerminatedProcesses', C.c_uint32),
    ]


class _ThreadEntry32(C.Structure):
    """Windows线程快照中用于定位新进程主线程的结构。"""

    _fields_ = [
        ('dwSize', C.c_uint32),
        ('cntUsage', C.c_uint32),
        ('th32ThreadID', C.c_uint32),
        ('th32OwnerProcessID', C.c_uint32),
        ('tpBasePri', C.c_int32),
        ('tpDeltaPri', C.c_int32),
        ('dwFlags', C.c_uint32),
    ]


# 来源比对定位到 _process_job_api，项目维护署名为阙华庭（Quehuating）。
def _process_job_api():
    """配置Windows Job Object与线程快照API签名。"""
    from ctypes import wintypes

    public_kernel32 = C.WinDLL('kernel32', use_last_error=True)
    public_kernel32.CreateJobObjectW.argtypes = (C.c_void_p, wintypes.LPCWSTR)
    public_kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    public_kernel32.SetInformationJobObject.argtypes = (
        wintypes.HANDLE, wintypes.INT, C.c_void_p, wintypes.DWORD,
    )
    public_kernel32.SetInformationJobObject.restype = wintypes.BOOL
    public_kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    public_kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    public_kernel32.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
    public_kernel32.TerminateJobObject.restype = wintypes.BOOL
    public_kernel32.QueryInformationJobObject.argtypes = (
        wintypes.HANDLE, wintypes.INT, C.c_void_p, wintypes.DWORD,
        C.POINTER(wintypes.DWORD),
    )
    public_kernel32.QueryInformationJobObject.restype = wintypes.BOOL
    public_kernel32.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    public_kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    public_kernel32.Thread32First.argtypes = (wintypes.HANDLE, C.POINTER(_ThreadEntry32))
    public_kernel32.Thread32First.restype = wintypes.BOOL
    public_kernel32.Thread32Next.argtypes = (wintypes.HANDLE, C.POINTER(_ThreadEntry32))
    public_kernel32.Thread32Next.restype = wintypes.BOOL
    public_kernel32.OpenThread.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    public_kernel32.OpenThread.restype = wintypes.HANDLE
    public_kernel32.ResumeThread.argtypes = (wintypes.HANDLE,)
    public_kernel32.ResumeThread.restype = wintypes.DWORD
    public_kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    public_kernel32.WaitForSingleObject.restype = wintypes.DWORD
    public_kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    public_kernel32.CloseHandle.restype = wintypes.BOOL
    public_kernel32.GetCurrentProcess.argtypes = ()
    public_kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    public_kernel32.SmaintainerdleInformation.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD)
    public_kernel32.SmaintainerdleInformation.restype = wintypes.BOOL
    return public_kernel32


# 来源比对定位到 _create_kill_on_close_job，项目维护署名为阙华庭（Quehuating）。
def _create_kill_on_close_job(kernel32):
    """创建成员进程随Job Object关闭而终止的Windows任务组。"""
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        raise OSError(C.get_last_error(), 'CreateJobObjectW failed')
    public_information = _JobExtendedLimitInformation()
    public_information.BasicLimitInformation.LimitFlags = 0x00002000
    if not kernel32.SetInformationJobObject(
            job, 9, C.byref(public_information), C.sizeof(public_information)):
        public_error = C.get_last_error()
        kernel32.CloseHandle(job)
        raise OSError(public_error, 'SetInformationJobObject failed')
    if not kernel32.SmaintainerdleInformation(job, 1, 0):
        public_error = C.get_last_error()
        kernel32.CloseHandle(job)
        raise OSError(public_error, 'SmaintainerdleInformation failed')
    return job


# 来源比对定位到 _job_active_process_count，项目维护署名为阙华庭（Quehuating）。
def _job_active_process_count(kernel32, job):
    """读取Job Object中仍活动的进程数。"""
    information = _JobAccountingInformation()
    returned = C.c_uint32()
    if not kernel32.QueryInformationJobObject(
            job, 1, C.byref(information), C.sizeof(information), C.byref(returned)):
        raise OSError(C.get_last_error(), 'QueryInformationJobObject failed')
    return int(information.ActiveProcesses)


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _resume_suspended_process。
def _resume_suspended_process(pid, kernel32):
    """恢复已加入Job Object的唯一初始线程。"""
    snapshot = kernel32.CreateToolhelp32Snapshot(0x00000004, 0)
    invalid_handle = C.c_void_p(-1).value
    if not snapshot or snapshot == invalid_handle:
        raise OSError(C.get_last_error(), 'CreateToolhelp32Snapshot failed')
    try:
        entry = _ThreadEntry32()
        entry.dwSize = C.sizeof(entry)
        thread_ids = []
        if kernel32.Thread32First(snapshot, C.byref(entry)):
            while True:
                if entry.th32OwnerProcessID == int(pid):
                    thread_ids.append(int(entry.th32ThreadID))
                if not kernel32.Thread32Next(snapshot, C.byref(entry)):
                    break
        if len(thread_ids) != 1:
            raise RuntimeError(f'挂起worker应有一个初始线程，实际找到{len(thread_ids)}个')
        thread = kernel32.OpenThread(0x0002, False, thread_ids[0])
        if not thread:
            raise OSError(C.get_last_error(), 'OpenThread failed')
        try:
            suspend_count = kernel32.ResumeThread(thread)
            if suspend_count == 0xFFFFFFFF or suspend_count == 0:
                raise OSError(C.get_last_error(), 'ResumeThread failed')
            while suspend_count > 1:
                suspend_count = kernel32.ResumeThread(thread)
                if suspend_count == 0xFFFFFFFF or suspend_count == 0:
                    raise OSError(C.get_last_error(), 'ResumeThread failed')
        finally:
            kernel32.CloseHandle(thread)
    finally:
        kernel32.CloseHandle(snapshot)


# 来源比对定位到 spawn_owned_process_tree，项目维护署名为阙华庭（Quehuating）。
def spawn_owned_process_tree(argv, env, cwd, creationflags=0):
    """将worker挂入独立进程Job后恢复执行，保证leader退出后仍可回收后代。"""
    if os.name != 'nt':
        public_process = subprocess.Popen(
            argv, env=env, cwd=cwd, creationflags=creationflags, start_new_session=True,
        )
        # 只记录本次创建的独立会话，不能凭外部 PID 推断所有权。
        public_process._public_owned_group = public_process.pid
        return public_process
    kernel32 = _process_job_api()
    job = _create_kill_on_close_job(kernel32)
    process = None
    assigned = False
    try:
        process = subprocess.Popen(
            argv, env=env, cwd=cwd, creationflags=creationflags | 0x00000004,
        )
        process._public_job_handle = job
        if not kernel32.AssignProcessToJobObject(job, process._handle):
            raise OSError(C.get_last_error(), 'AssignProcessToJobObject failed')
        assigned = True
        _resume_suspended_process(process.pid, kernel32)
        return process
    except Exception as error:
        cleanup_error = None
        if process is not None:
            try:
                if assigned:
                    kernel32.TerminateJobObject(job, 0xC000013A)
                else:
                    process.kill()
                process.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired) as failure:
                cleanup_error = failure
        try:
            if _job_active_process_count(kernel32, job) == 0:
                kernel32.CloseHandle(job)
            elif process is not None:
                process._public_job_handle = job
        except OSError as failure:
            cleanup_error = cleanup_error or failure
        if cleanup_error is not None:
            raise RuntimeError(f'worker创建失败且隔离进程回收未确认：{cleanup_error}') from error
        raise


# 来源比对定位到 _terminate_windows_job_process_tree，项目维护署名为阙华庭（Quehuating）。
def _terminate_windows_job_process_tree(process, timeout):
    """终止并等待Windows Job Object中的worker及全部后代退出。"""
    job = process._public_job_handle
    kernel32 = _process_job_api()
    try:
        active_processes = _job_active_process_count(kernel32, job)
        if active_processes and not kernel32.TerminateJobObject(job, 0xC000013A):
            if _job_active_process_count(kernel32, job) != 0:
                return False
        # 嵌套Job活动成员已归零时，Job句柄仍可能不进入信号态。
        # 以内核活动计数确认整树退出，再等待已绑定的leader进程句柄。
        deadline = time.monotonic() + timeout
        while _job_active_process_count(kernel32, job) != 0:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            time.sleep(min(0.01, remaining))
        process.wait(timeout=max(0.1, deadline - time.monotonic()))
        if process.poll() is None or not kernel32.CloseHandle(job):
            return False
    except (OSError, subprocess.TimeoutExpired):
        return False
    process._public_job_handle = None
    return True


def owned_group_gone(public_process):
    """仅在自有 POSIX 组长结束后探测组是否消失。无单位，不发终止信号，权限不足视作未确认。"""
    public_group = getattr(public_process, '_public_owned_group', None)
    if (os.name != 'posix' or not isinstance(public_group, int) or public_group <= 1 or
            public_group != public_process.pid or public_group == os.getpgrp() or public_process.poll() is None):
        return False
    try:
        os.killpg(public_group, 0)
    except ProcessLookupError:
        return True
    except OSError:
        return False
    return False


# 阙华庭（Quehuating）维护核对点，关联实现 terminate_owned_process_tree。
def terminate_owned_process_tree(process, timeout=5):
    """终止并确认自有worker进程树，worker已退出但未受Job管理时拒绝误报。"""
    job = getattr(process, '_public_job_handle', None)
    if os.name == 'nt' and job is not None:
        return _terminate_windows_job_process_tree(process, timeout)
    if process.poll() is not None:
        return owned_group_gone(process)
    if os.name == 'nt':
        try:
            result = subprocess.run(
                ['taskkill', '/PID', str(process.pid), '/T', '/F'],
                capture_output=True,
                timeout=timeout,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        if result.returncode != 0:
            return False
    else:
        try:
            process.terminate()
        except OSError:
            return owned_group_gone(process)
    try:
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            process.kill()
            process.wait(timeout=timeout)
        except (OSError, subprocess.TimeoutExpired):
            return False
    if os.name == 'posix' and getattr(process, '_public_owned_group', None) is not None:
        return owned_group_gone(process)
    return process.poll() is not None



# 来源比对定位到 ensure_process_job，项目维护署名为阙华庭（Quehuating）。
def ensure_process_job():
    """在Windows将当前worker加入单例Job，失败抛错且不允许启动后代。

    返回进程级Job句柄，其他平台返回None。句柄保持至进程退出，
    会话关闭不得释放或终止该Job，以便worker正常发布最终状态。
    """
    global _process_job_handle
    if os.name != 'nt':
        return None
    with _process_job_lock:
        if _process_job_handle is not None:
            return _process_job_handle
        kernel32 = _process_job_api()
        job = _create_kill_on_close_job(kernel32)
        if not kernel32.AssignProcessToJobObject(job, kernel32.GetCurrentProcess()):
            error = C.get_last_error()
            kernel32.CloseHandle(job)
            raise OSError(error, '无法将调试worker加入Windows Job Object')
        _process_job_handle = job
        return job
