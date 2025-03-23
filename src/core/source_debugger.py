"""Studio源码断点和全局watchpoint的构建绑定、GDB/MI运行时控制。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: core/source_debugger.py

from collections import deque
import ctypes
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import signal
import shutil
import subprocess
import sys
import threading
import time
import uuid

from process_tree import ensure_process_job


class SourceDebugError(RuntimeError):
    """源码断点配置或本机GDB/MI调试过程不可继续时返回明确原因。"""


class GdbCommandError(SourceDebugError):
    """GDB已明确拒绝单条命令，调试会话仍可接收后续命令。"""


# 阙华庭（Quehuating）维护核对点，关联实现 _terminate_gdb_process。
def _terminate_gdb_process(process, timeout=5):
    """在GDB/MI关闭异常时通过已绑定进程句柄终止GDB并等待回收。"""
    if process.poll() is not None:
        process.wait(timeout=timeout)
        return
    if os.name == 'nt':
        try:
            process.kill()
        except OSError as error:
            if process.poll() is None:
                raise SourceDebugError('无法通过已绑定进程句柄终止GDB：' + str(error)) from error
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired as error:
            raise SourceDebugError('GDB进程在限定时间内未退出') from error
        if process.poll() is None:
            raise SourceDebugError('GDB进程的退出状态尚未确认')
        return
    else:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=timeout)
            return
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
    try:
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired as error:
        raise SourceDebugError('GDB与inferior进程树在强制终止后仍未退出') from error
    if process.poll() is None:
        raise SourceDebugError('GDB与inferior进程树的退出状态尚未确认')


# 阙华庭（Quehuating）维护核对点，关联实现 _windows_kernel32。
def _windows_kernel32():
    """返回具有可复用API签名的Windows kernel32入口。"""
    from ctypes import wintypes

    public_kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    public_kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    public_kernel32.OpenProcess.restype = wintypes.HANDLE
    public_kernel32.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
    public_kernel32.TerminateProcess.restype = wintypes.BOOL
    public_kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    public_kernel32.WaitForSingleObject.restype = wintypes.DWORD
    public_kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    public_kernel32.CloseHandle.restype = wintypes.BOOL
    return public_kernel32


# 来源比对定位到 _open_inferior_process，项目维护署名为阙华庭（Quehuating）。
def _open_inferior_process(pid):
    """MI报告inferior启动时立即绑定PID对应的进程对象句柄。"""
    public_record = {'pid': int(pid), 'handle': None}
    if os.name != 'nt':
        return public_record
    kernel32 = _windows_kernel32()
    access = 0x0001 | 0x1000 | 0x00100000
    handle = kernel32.OpenProcess(access, False, int(pid))
    if not handle:
        public_error = ctypes.get_last_error()
        if public_error == 87:
            return None
        raise SourceDebugError(f'无法绑定inferior进程{pid}句柄：Windows错误{public_error}')
    public_record['handle'] = handle
    return public_record


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _close_inferior_process_handle。
def _close_inferior_process_handle(record):
    """释放绑定到指定inferior进程对象的Windows句柄。"""
    handle = record.get('handle')
    if handle is not None and os.name == 'nt':
        if not _windows_kernel32().CloseHandle(handle):
            raise SourceDebugError('无法关闭inferior进程句柄：' + str(ctypes.get_last_error()))
        record['handle'] = None


# 来源比对定位到 _terminate_inferior_process，项目维护署名为阙华庭（Quehuating）。
def _terminate_inferior_process(record, timeout=5):
    """通过已绑定的进程对象句柄终止inferior，绝不按可复用裸PID误杀进程。"""
    pid = record['pid']
    handle = record.get('handle')
    if os.name == 'nt':
        if handle is None:
            raise SourceDebugError(f'inferior进程{pid}没有可验证的进程句柄，拒绝按裸PID终止')
        kernel32 = _windows_kernel32()
        wait_result = kernel32.WaitForSingleObject(handle, 0)
        if wait_result == 0:
            return
        if wait_result != 0x102:
            raise SourceDebugError(f'等待inferior进程{pid}句柄失败：Windows错误{ctypes.get_last_error()}')
        timeout_milliseconds = int(timeout * 1000)
        if not kernel32.TerminateProcess(handle, 0xC000013A):
            terminate_error = ctypes.get_last_error()
            wait_result = kernel32.WaitForSingleObject(handle, timeout_milliseconds)
            if wait_result == 0:
                return
            if wait_result == 0x102:
                raise SourceDebugError(f'无法终止绑定的inferior进程{pid}：Windows错误{terminate_error}')
            raise SourceDebugError(f'等待绑定的inferior进程{pid}退出失败：Windows错误{ctypes.get_last_error()}')
        wait_result = kernel32.WaitForSingleObject(handle, timeout_milliseconds)
        if wait_result != 0:
            raise SourceDebugError(f'绑定的inferior进程{pid}未在限定时间内退出')
        return

    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.05)
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        return
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return
    raise SourceDebugError(f'inferior进程{pid}在SIGKILL后仍运行')


# 来源比对定位到 file_sha256，项目维护署名为阙华庭（Quehuating）。
def file_sha256(path):
    """计算文件SHA-256，用于断点与实际编译快照绑定。"""
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 load_source_catalog。
def load_source_catalog(repo, expected_build=None):
    """读取活动宿主清单、编译快照及全局符号目录，并核对实际指纹。"""
    from current_runtime import active_build

    dll_path, manifest = active_build(repo, verify_sources=True, expected_build=expected_build)
    snapshot = Path(manifest['snapshot']).resolve(strict=True)
    files = {}
    for row in manifest.get('files', []):
        relative = Path(row['source'])
        if relative.suffix.lower() not in ('.c', '.h'):
            continue
        source_path = (snapshot / relative).resolve(strict=True)
        if not source_path.is_relative_to(snapshot):
            raise SourceDebugError('构建快照中的源码路径越界：' + str(relative))
        actual_sha = file_sha256(source_path)
        if actual_sha != row.get('compile_sha256'):
            raise SourceDebugError('编译快照源码指纹变化，请重新构建：' + str(relative))
        files[relative.as_posix()] = {
            'relative': relative.as_posix(),
            'path': str(source_path),
            'sha256': actual_sha,
            'line_count': len(source_path.read_bytes().splitlines()),
        }

    symbol_info = manifest.get('global_variables') or {}
    symbol_path = Path(manifest['output']) / symbol_info.get('file', '')
    if not symbol_path.is_file() or file_sha256(symbol_path) != symbol_info.get('sha256'):
        raise SourceDebugError('当前构建的全局变量目录缺失或指纹变化')
    symbols = json.loads(symbol_path.read_text(encoding='utf-8'))
    if symbols.get('dll_sha256') != manifest.get('dll_sha256'):
        raise SourceDebugError('全局变量目录不属于当前DLL')
    globals_by_name = {}
    for item in symbols.get('roots', []):
        if item.get('scope') == 'global' and isinstance(item.get('name'), str):
            globals_by_name[item['name']] = item

    return {
        'repo': str(Path(repo).resolve()),
        'build_dir': str(Path(manifest['output']).resolve()),
        'manifest_path': str((Path(manifest['output']) / 'manifest.json').resolve()),
        'manifest_sha256': file_sha256(Path(manifest['output']) / 'manifest.json'),
        'snapshot': str(snapshot),
        'source_digest': manifest['source_digest'],
        'dll_path': str(Path(dll_path).resolve()),
        'dll_sha256': manifest['dll_sha256'],
        'global_variables_sha256': symbol_info['sha256'],
        'compiler_path': manifest['compiler']['path'],
        'files': files,
        'globals': globals_by_name,
    }


# 来源比对定位到 _global_root，项目维护署名为阙华庭（Quehuating）。
def _global_root(expression):
    """从受限的C全局成员表达式中取得最左侧符号名。"""
    match = re.fullmatch(r'[A-Za-z_]\w*(?:(?:\.|->)[A-Za-z_]\w*|\[\d+\])*', expression)
    if not match:
        raise SourceDebugError('全局watchpoint仅支持变量、成员和常量下标表达式')
    return re.match(r'[A-Za-z_]\w*', expression).group(0)


# 来源比对定位到 validate_function_name，项目维护署名为阙华庭（Quehuating）。
def validate_function_name(name):
    """校验并返回ASCII C函数名，拒绝表达式、参数及MI命令片段。"""
    if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]*', name):
        raise SourceDebugError('函数断点仅支持ASCII C函数名，请填写函数名，不含括号或参数')
    return name


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 validate_source_debug_settings。
def validate_source_debug_settings(settings, catalog):
    """核对manifest绑定、行断点、C函数名与全局监视表达式，返回去重配置。"""
    if not isinstance(settings, dict):
        raise SourceDebugError('源码调试配置格式错误')
    for key in ('repo', 'manifest_sha256', 'source_digest', 'dll_sha256', 'global_variables_sha256'):
        if not catalog.get(key) or settings.get(key) != catalog[key]:
            raise SourceDebugError('源码调试配置已过期：' + key + ' 与当前活动构建不一致')

    breakpoints = []
    seen_lines = set()
    seen_functions = set()
    raw_breakpoints = settings.get('breakpoints', [])
    raw_watchpoints = settings.get('watchpoints', [])
    if not isinstance(raw_breakpoints, list) or not isinstance(raw_watchpoints, list):
        raise SourceDebugError('断点和watchpoint配置必须为列表')
    for item in raw_breakpoints:
        if not isinstance(item, dict):
            raise SourceDebugError('断点配置项格式错误')
        kind = item.get('kind', 'line')
        if kind == 'function':
            name = validate_function_name(item.get('function'))
            if name not in seen_functions:
                seen_functions.add(name)
                breakpoints.append({'kind': 'function', 'function': name})
            continue
        if kind != 'line':
            raise SourceDebugError('不支持的断点类型：' + str(kind))
        relative = str(item.get('source', ''))
        source = catalog['files'].get(relative)
        line = item.get('line')
        if source is None or type(line) is not int or line < 1 or line > source['line_count']:
            raise SourceDebugError('源码断点文件或行号不属于当前编译快照：' + relative)
        if item.get('sha256') != source['sha256']:
            raise SourceDebugError('源码断点文件指纹已变化，请在当前快照重新设置：' + relative)
        identity = (relative.casefold(), line)
        if identity in seen_lines:
            continue
        seen_lines.add(identity)
        breakpoints.append({'source': relative, 'line': line, 'sha256': source['sha256']})

    watchpoints = []
    seen_expressions = set()
    for item in raw_watchpoints:
        if not isinstance(item, dict):
            raise SourceDebugError('watchpoint配置项格式错误')
        expression = str(item.get('expression', '')).strip()
        root = _global_root(expression)
        if root not in catalog['globals']:
            raise SourceDebugError('watchpoint根符号不在当前DLL全局目录中：' + root)
        if expression not in seen_expressions:
            seen_expressions.add(expression)
            watchpoints.append({'expression': expression})

    if not breakpoints and not watchpoints:
        raise SourceDebugError('请至少设置一个源码断点或全局watchpoint')

    return {
        'repo': catalog['repo'],
        'manifest_sha256': catalog['manifest_sha256'],
        'source_digest': catalog['source_digest'],
        'dll_sha256': catalog['dll_sha256'],
        'global_variables_sha256': catalog['global_variables_sha256'],
        'breakpoints': breakpoints,
        'watchpoints': watchpoints,
    }


# 来源比对定位到 parse_mi_fields，项目维护署名为阙华庭（Quehuating）。
def parse_mi_fields(text):
    """解析GDB/MI顶层字段及嵌套tuple，为停止位置和变量值提供结构化数据。"""
    fields = {}
    for part in _split_mi_values(text):
        if '=' not in part:
            continue
        name, raw = part.split('=', 1)
        fields[name] = _parse_mi_value(raw)
    return fields


# 来源比对定位到 _split_mi_values，项目维护署名为阙华庭（Quehuating）。
def _split_mi_values(text):
    """按MI语法的引号和括号层级拆分逗号分隔字段。"""
    values = []
    start = 0
    depth = 0
    quoted = False
    escaped = False
    for index, character in enumerate(text):
        if quoted:
            if escaped:
                escaped = False
            elif character == '\\':
                escaped = True
            elif character == '"':
                quoted = False
            continue
        if character == '"':
            quoted = True
        elif character in '{[':
            depth += 1
        elif character in '}]':
            depth -= 1
        elif character == ',' and depth == 0:
            values.append(text[start:index])
            start = index + 1
    if start < len(text):
        values.append(text[start:])
    return values


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _parse_mi_value。
def _parse_mi_value(raw):
    """将MI字符串、tuple和原子值转换为Python值。"""
    if raw.startswith('{') and raw.endswith('}'):
        return parse_mi_fields(raw[1:-1])
    if raw.startswith('[') and raw.endswith(']'):
        return [parse_mi_fields(item) if re.match(r'[A-Za-z_][A-Za-z0-9_-]*=', item) else
                _parse_mi_value(item) for item in _split_mi_values(raw[1:-1])]
    if raw.startswith('"') and raw.endswith('"'):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return raw[1:-1]
    return raw


# 阙华庭（Quehuating）维护核对点，关联实现 parse_mi_record。
def parse_mi_record(line):
    """解析一条GDB/MI异步或通知记录，不解释命令回执。"""
    if not line or line[0] not in '*+=':
        return None
    marker = line[0]
    payload = line[1:]
    record_type, separator, remainder = payload.partition(',')
    return {'marker': marker, 'type': record_type,
            'fields': parse_mi_fields(remainder) if separator else {}}


# 阙华庭（Quehuating）维护核对点，关联实现 _mi_quote。
def _mi_quote(value):
    """按GDB/MI C字符串规则引用路径和参数。"""
    return json.dumps(str(value), ensure_ascii=False)


# 阙华庭（Quehuating）维护核对点，关联实现 _atomic_json。
def _atomic_json(path, data, *, status_update=False):
    """发布完整JSON，文件短时占用时按5/10/15ms重试，失败抛错并清理自有临时文件。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f'.{target.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp')
    try:
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        attempts = 12 if status_update else 4
        for attempt in range(attempts):
            try:
                os.replace(temporary, target)
                return
            except OSError as error:
                retryable = isinstance(error, PermissionError) or getattr(error, 'winerror', None) in (32, 33)
                if not retryable or attempt + 1 == attempts:
                    raise
                time.sleep(min(0.1, 0.005 * 2 ** attempt) if status_update else 0.005 * (attempt + 1))
    finally:
        temporary.unlink(missing_ok=True)


class GdbMiSession:
    """运行GDB/MI子进程并将命令回执与异步停止事件分开排队。"""

    # 阙华庭（Quehuating）维护核对点，关联实现 __init__。
    def __init__(self, executable, cwd, environment):
        """先为worker建立退出回收Job，再启动隐藏GDB并建立输出队列。"""
        try:
            ensure_process_job()
        except OSError as error:
            raise SourceDebugError('调试进程树保护建立失败：' + str(error)) from error
        self.process = subprocess.Popen(
            [str(executable), '--quiet', '--nx', '--interpreter=mi2'],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            cwd=str(cwd),
            env=environment,
            text=True,
            encoding='utf-8',
            errors='replace',
            bufsize=1,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            start_new_session=os.name != 'nt',
        )
        self._lines = queue.Queue()
        self._pending = deque()
        self._token = 0
        self._inferior_groups = {}
        self._inferior_lock = threading.Lock()
        self._reader_error = None
        self._reader = threading.Thread(target=self._read_output, daemon=True)
        self._reader.start()

    # 来源比对定位到 _read_output，项目维护署名为阙华庭（Quehuating）。
    def _read_output(self):
        """投递调试器输出并把inferior跟踪异常传回命令调用方。"""
        try:
            for line in self.process.stdout:
                line = line.rstrip('\r\n')
                record = parse_mi_record(line)
                if record and record['marker'] == '=':
                    fields = record['fields']
                    group_id = fields.get('id')
                    if record['type'] == 'thread-group-started' and str(fields.get('pid', '')).isdigit():
                        process = _open_inferior_process(fields['pid'])
                        if process is not None:
                            with self._inferior_lock:
                                self._inferior_groups[group_id] = process
                    elif record['type'] == 'thread-group-exited':
                        with self._inferior_lock:
                            process = self._inferior_groups.get(group_id)
                            if process is not None:
                                # Windows的MI退出通知可能先于进程对象真正终止；确认句柄后再释放，
                                # 避免会话已关闭但可执行文件仍被退出中的inferior映射占用。
                                if os.name == 'nt' and _windows_kernel32().WaitForSingleObject(process['handle'], 5000) != 0:
                                    raise SourceDebugError('GDB报告inferior退出，但Windows进程退出尚未确认')
                                _close_inferior_process_handle(process)
                                self._inferior_groups.pop(group_id, None)
                self._lines.put(line)
        except Exception as error:
            self._reader_error = SourceDebugError('GDB/MI inferior生命周期跟踪失败：' + str(error))
        finally:
            self._lines.put(None)

    # 来源比对定位到 command，项目维护署名为阙华庭（Quehuating）。
    def command(self, command, timeout=20):
        """发送带token的MI命令并返回对应回执，保留期间到达的异步事件。"""
        self._token += 1
        token = str(self._token)
        self.process.stdin.write(token + command + '\n')
        self.process.stdin.flush()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                line = self._lines.get(timeout=min(0.2, max(0.01, deadline - time.monotonic())))
            except queue.Empty:
                continue
            if line is None:
                reader_error = getattr(self, '_reader_error', None)
                if reader_error is not None:
                    raise SourceDebugError(str(reader_error)) from reader_error
                raise SourceDebugError('GDB/MI在命令完成前退出：' + command)
            if line.startswith(token + '^'):
                if '^error' in line:
                    fields = parse_mi_fields(line.partition(',')[2])
                    message = fields.get('msg', line)
                    raise GdbCommandError('GDB/MI命令失败：' + str(message))
                return line
            if line and line[0] in '*+=':
                self._pending.append(line)
            elif line.startswith(('~', '&')):
                self._pending.append(line)
        raise SourceDebugError('GDB/MI命令超时：' + command)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 next_event。
    def next_event(self, timeout=0.1):
        """读取下一条异步事件或调试器输出；无事件时返回None。"""
        if self._pending:
            return self._pending.popleft()
        try:
            line = self._lines.get(timeout=timeout)
        except queue.Empty:
            return None
        if line is None:
            reader_error = getattr(self, '_reader_error', None)
            if reader_error is not None:
                raise SourceDebugError(str(reader_error)) from reader_error
            return None
        if line.startswith(('^', '(gdb)')):
            return None
        return line

    # 阙华庭（Quehuating）维护核对点，关联实现 _terminate_remaining_inferiors。
    def _terminate_remaining_inferiors(self):
        """回收仍活动的inferior；失败时保留句柄以便再次清理。"""
        reader = getattr(self, '_reader', None)
        if reader is not None:
            reader.join(timeout=5)
            if reader.is_alive():
                raise SourceDebugError('GDB/MI输出线程未退出，无法确认inferior登记已结束')
        errors = []
        reader_error = getattr(self, '_reader_error', None)
        if reader_error is not None:
            errors.append(str(reader_error))
        with self._inferior_lock:
            records = tuple(self._inferior_groups.items())
            for group_id, record in records:
                try:
                    _terminate_inferior_process(record)
                except SourceDebugError as error:
                    errors.append(str(error))
                    continue
                try:
                    _close_inferior_process_handle(record)
                except SourceDebugError as error:
                    errors.append(str(error))
                    continue
                self._inferior_groups.pop(group_id, None)
        if errors:
            raise SourceDebugError('inferior进程回收未全部确认：' + '；'.join(errors))

    # 来源比对定位到 close，项目维护署名为阙华庭（Quehuating）。
    def close(self):
        """先中止仍运行的inferior，再退出GDB并回收子进程树。"""
        close_error = None
        try:
            if self.process.poll() is None:
                try:
                    self.command('-exec-abort', timeout=3)
                except SourceDebugError:
                    pass
                self.command('-gdb-exit', timeout=3)
            self.process.wait(timeout=3)
        except (OSError, SourceDebugError, subprocess.TimeoutExpired) as error:
            try:
                _terminate_gdb_process(self.process)
            except SourceDebugError as cleanup_error:
                close_error = SourceDebugError(
                    'GDB关闭失败，且未能确认inferior进程树已回收：' + str(cleanup_error)
                )
                close_error.__cause__ = error
        self._terminate_remaining_inferiors()
        for stream in (self.process.stdin, self.process.stdout):
            if stream is not None:
                stream.close()
        if close_error is not None:
            raise close_error


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _mi_response_fields。
def _mi_response_fields(response, key):
    """从MI命令回执中取得指定tuple字段。"""
    fields = parse_mi_fields(response.partition(',')[2])
    value = fields.get(key)
    return value if isinstance(value, dict) else {}


# 来源比对定位到 _debugger_python，项目维护署名为阙华庭（Quehuating）。
def _debugger_python():
    """返回GDB可稳定调试的解释器及Studio实际第三方包搜索路径。"""
    if getattr(sys, 'frozen', False):
        return Path(sys.executable), []

    executable = Path(getattr(sys, '_base_executable', sys.executable))
    package_directories = []
    for entry in sys.path:
        if not entry:
            continue
        candidate = Path(entry)
        package_marker = candidate.as_posix().casefold()
        if ('site-packages' in package_marker or 'dist-packages' in package_marker) and candidate.is_dir():
            package_directories.append(str(candidate.resolve()))
    return executable, list(dict.fromkeys(package_directories))


# 阙华庭（Quehuating）维护核对点，关联实现 _gdb_path。
def _gdb_path(catalog):
    """优先使用当前host编译器同目录GDB，再查找PATH中的GDB。"""
    compiler = Path(catalog['compiler_path'])
    candidates = [compiler.with_name('gdb.exe'), compiler.with_name('gdb')]
    located = shutil.which('gdb')
    if located:
        candidates.append(Path(located))
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    raise SourceDebugError('当前GCC工具链旁未找到GDB，请安装并配置同工具链GDB后重试')


# 阙华庭（Quehuating）维护核对点，关联实现 _install_one_user_breakpoint。
def _install_one_user_breakpoint(session, item, catalog):
    """安装单个已校验断点；解析失败时立即删除GDB对象并保留状态一致。"""
    if item.get('kind') == 'function':
        location = item['function']
    else:
        source = catalog['files'][item['source']]['path']
        location = Path(source).as_posix() + ':' + str(item['line'])
    response = session.command('-break-insert ' + _mi_quote(location))
    breakpoint = _mi_response_fields(response, 'bkpt')
    number = breakpoint.get('number')
    records = breakpoint.get('locations', [breakpoint])
    if not number:
        raise SourceDebugError('GDB未返回断点编号：' + location)
    try:
        if breakpoint.get('pending') or not isinstance(records, list) or not records:
            raise SourceDebugError('GDB未解析到当前快照的可执行源码断点：' + location)
        resolved = [_resolved_breakpoint_location(record, catalog) for record in records]
    except SourceDebugError as error:
        try:
            session.command('-break-delete ' + str(number))
        except SourceDebugError as cleanup_error:
            raise SourceDebugError(
                '断点位置解析失败且GDB回滚未确认（断点' + str(number) + '）：' + str(cleanup_error)
            ) from error
        raise
    requested_line = None if item.get('kind') == 'function' else item['line']
    for resolved_location in resolved:
        offset = resolved_location['line'] - requested_line if requested_line is not None else None
        resolved_location.update({
            'requested_line': requested_line, 'resolved_line': resolved_location['line'],
            'line_offset': offset, 'relocated': offset is not None and offset != 0,
        })
    item['locations'] = resolved
    item['debugger_ids'] = [str(number)]
    print('SOURCE_DEBUG_BREAKPOINT', json.dumps({
        'requested': location, 'locations': item['locations'], 'response': response,
    }, ensure_ascii=False), flush=True)
    return str(number)


# 阙华庭（Quehuating）维护核对点，关联实现 _install_user_breakpoints。
def _install_user_breakpoints(session, settings, catalog):
    """DLL装载后安装行/函数断点并验证真实源码位置，记录可导航的解析结果。"""
    breakpoint_ids = []
    watchpoint_ids = []
    for item in settings['breakpoints']:
        breakpoint_ids.append(_install_one_user_breakpoint(session, item, catalog))
    for item in settings['watchpoints']:
        response = session.command('-break-watch ' + item['expression'])
        number = _mi_response_fields(response, 'wpt').get('number')
        if not number:
            raise SourceDebugError('GDB未能为全局符号创建watchpoint：' + item['expression'])
        watchpoint_ids.append(str(number))
    return breakpoint_ids, watchpoint_ids


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _resolved_breakpoint_location。
def _resolved_breakpoint_location(record, catalog):
    """将GDB断点回执映射到当前编译快照，拒绝pending、无行号和外部源码。"""
    if not isinstance(record, dict) or record.get('pending'):
        raise SourceDebugError('GDB断点尚未解析到当前编译快照')
    address = str(record.get('addr', ''))
    source = record.get('fullname') or record.get('file')
    try:
        line = int(record.get('line', ''))
    except (TypeError, ValueError) as error:
        raise SourceDebugError('GDB断点缺少可执行源码行号') from error
    if not re.fullmatch(r'0x[0-9a-fA-F]+', address) or not isinstance(source, str) or not source:
        raise SourceDebugError('GDB断点尚未解析到可执行源码位置')
    source_path = Path(source)
    for relative, meta in catalog['files'].items():
        matches = source_path.resolve() == Path(meta['path']).resolve()
        if not source_path.is_absolute():
            matches = matches or source_path.as_posix() == relative
        if matches and 1 <= line <= meta['line_count']:
            return {'source': relative, 'line': line, 'function': record.get('func'), 'address': address}
    raise SourceDebugError('GDB断点位置不属于当前编译快照：' + source)


# 阙华庭（Quehuating）维护核对点，关联实现 _read_command。
def _read_command(path, last_sequence):
    """读取GUI原子命令文件，仅消费递增序号的新命令及其参数。"""
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return last_sequence, None
    if not isinstance(data, dict):
        return last_sequence, None
    sequence = data.get('sequence')
    if type(sequence) is not int or sequence <= last_sequence:
        return last_sequence, None
    return sequence, data


# 阙华庭（Quehuating）维护核对点，关联实现 read_source_debug_status。
def read_source_debug_status(job_directory):
    """读取任务目录中的源码调试状态，返回尚未启动时的None。"""
    status_path = Path(job_directory).resolve() / 'source-debugger-status.json'
    for attempt in range(4):
        try:
            status = json.loads(status_path.read_text(encoding='utf-8'))
            break
        except FileNotFoundError:
            return None
        except PermissionError as error:
            if attempt == 3:
                raise SourceDebugError('源码调试状态文件无法读取：' + str(error)) from error
            time.sleep(0.01 * (attempt + 1))
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            raise SourceDebugError('源码调试状态文件无法读取：' + str(error)) from error
    if not isinstance(status, dict):
        raise SourceDebugError('源码调试状态文件必须是JSON对象')
    return status


# 来源比对定位到 send_source_debug_command，项目维护署名为阙华庭（Quehuating）。
def send_source_debug_command(job_directory, command, replay_command=None, options=None, breakpoint=None):
    """原子发送调试或运行期断点命令，并防止覆盖尚未确认的请求。"""
    allowed_commands = {
        'continue', 'step', 'next', 'finish', 'pause', 'stop', 'replay_control',
        'insert_breakpoint', 'delete_breakpoint',
    }
    if command not in allowed_commands:
        raise SourceDebugError('不支持的源码调试命令：' + str(command))

    request = {'command': command}
    if command == 'replay_control':
        allowed_replay_commands = {
            None, 'pause', 'run', 'continue', 'continue_ignore', 'run_all', 'step', 'configure',
        }
        options = {} if options is None else options
        if replay_command not in allowed_replay_commands or not isinstance(options, dict):
            raise SourceDebugError('03时间轴控制命令格式无效')
        if set(options) - {'condition', 'playback_speed'}:
            raise SourceDebugError('03时间轴控制参数包含不支持的字段')
        request.update({'replay_command': replay_command, 'options': options})
    elif command in ('insert_breakpoint', 'delete_breakpoint'):
        if replay_command is not None or options is not None or not isinstance(breakpoint, dict):
            raise SourceDebugError('动态断点命令必须携带断点对象且不能携带时间轴参数')
        request['breakpoint'] = breakpoint
    elif replay_command is not None or options is not None or breakpoint is not None:
        raise SourceDebugError('普通源码调试命令不能携带时间轴或断点参数')

    job_directory = Path(job_directory).resolve()
    command_path = job_directory / 'source-debugger-control.json'
    status = read_source_debug_status(job_directory) or {}
    try:
        existing = json.loads(command_path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        existing = {}
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise SourceDebugError('源码调试命令文件无法读取：' + str(error)) from error
    if not isinstance(existing, dict):
        raise SourceDebugError('源码调试命令文件必须是JSON对象')

    existing_sequence = existing.get('sequence', 0)
    acknowledged_sequence = status.get('last_command_sequence', 0)
    if type(existing_sequence) is not int or type(acknowledged_sequence) is not int:
        raise SourceDebugError('源码调试命令序号无效')
    if existing_sequence > acknowledged_sequence:
        raise SourceDebugError('上一条源码调试命令尚未被运行时确认')

    sequence = max(existing_sequence, acknowledged_sequence) + 1
    request['sequence'] = sequence
    _atomic_json(command_path, request)
    return sequence

# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _job_path。
def _job_path(job_directory, configured_path, label):
    """确认GUI控制文件位于本次任务目录内，阻止配置路径越界。"""
    path = Path(configured_path).resolve()
    if not path.is_relative_to(Path(job_directory).resolve()):
        raise SourceDebugError(label + '必须位于本次任务目录内')
    return path


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _frame_location。
def _frame_location(fields):
    """抽取GDB停止帧的函数名、源码路径和行号。"""
    frame = fields.get('frame')
    if not isinstance(frame, dict):
        return None
    try:
        line = int(frame['line'])
    except (KeyError, TypeError, ValueError):
        line = None
    return {'function': frame.get('func'), 'source': frame.get('fullname') or frame.get('file'),
            'line': line, 'address': frame.get('addr')}


# 来源比对定位到 _read_stopped_context，项目维护署名为阙华庭（Quehuating）。
def _read_stopped_context(debugger, thread_id):
    """读取停驻线程的调用栈、第0帧变量与宿主当前仿真时间戳；MI明确拒绝作为查询错误返回，通信失败上抛。"""
    context = {'call_stack': [], 'locals': [], 'locals_frame_id': 0, 'inspection_errors': [], 'time_ms': None}
    thread_option = ' --thread ' + str(thread_id) if str(thread_id).isdigit() else ''
    queries = (
        ('call_stack', '-stack-list-frames' + thread_option, 'stack'),
        ('locals', '-stack-list-variables' + thread_option + ' --frame 0 --simple-values', 'variables'),
    )
    for target, command, response_key in queries:
        try:
            response = debugger.command(command, timeout=3)
            records = parse_mi_fields(response.partition(',')[2]).get(response_key)
            if not isinstance(records, list):
                raise GdbCommandError('GDB未返回有效的' + response_key + '列表')
            if target == 'call_stack':
                context[target] = [_call_stack_frame(record) for record in records]
            else:
                context[target] = [_local_variable(record) for record in records]
        except GdbCommandError as error:
            context['inspection_errors'].append({
                'command': command, 'code': 'inspection_unavailable', 'message': str(error),
            })

    # 读取当前宿主C算法维护的单调时间戳 now_ms
    try:
        val_resp = debugger.command('-data-evaluate-expression now_ms', timeout=1)
        val_str = parse_mi_fields(val_resp.partition(',')[2]).get('value', '').split()[0]
        if val_str.isdigit():
            context['time_ms'] = int(val_str)
    except Exception:
        pass

    return context


# 来源比对定位到 _call_stack_frame，项目维护署名为阙华庭（Quehuating）。
def _call_stack_frame(record):
    """将MI栈列表元素转换为可导航帧；未知源码和行号保留空值，畸形帧明确拒绝。"""
    frame = record.get('frame', record) if isinstance(record, dict) else None
    if not isinstance(frame, dict) or not str(frame.get('level', '')).isdigit():
        raise GdbCommandError('GDB调用栈帧缺少有效level')
    location = _frame_location({'frame': frame})
    return {
        'frame_id': int(frame['level']), 'function': location['function'],
        'file': location['source'], 'line': location['line'], 'address': location['address'],
    }


# 阙华庭（Quehuating）维护核对点，关联实现 _local_variable。
def _local_variable(record):
    """保留GDB变量类型、入参标志和原始值文本；复合类型及优化值明确标注可用性。"""
    if not isinstance(record, dict) or not isinstance(record.get('name'), str):
        raise GdbCommandError('GDB局部变量缺少有效name')
    value = record.get('value')
    value_status = 'available'
    if value is None:
        value_status = 'not_expanded'
    elif value == '<optimized out>':
        value_status = 'optimized_out'
    elif value == '<unavailable>':
        value_status = 'unavailable'
    return {
        'name': record['name'], 'type': record.get('type'), 'value': value,
        'is_argument': record.get('arg') == '1', 'value_status': value_status,
    }


# 来源比对定位到 _select_interrupted_thread，项目维护署名为阙华庭（Quehuating）。
def _select_interrupted_thread(debugger, fields, previous_thread):
    """Windows中断辅助线程停驻后选择原执行线程，返回其线程号与真实栈顶位置。"""
    response = debugger.command('-thread-info')
    threads = parse_mi_fields(response.partition(',')[2]).get('threads', [])
    candidates = [item for item in threads if isinstance(item, dict) and
                  item.get('state') == 'stopped' and str(item.get('id', '')).isdigit()]
    selected = next((item for item in candidates if item['id'] == previous_thread), None)
    if selected is None:
        selected = next((item for item in candidates if item['id'] != fields.get('thread-id')), None)
    if selected is None:
        return fields.get('thread-id'), _frame_location(fields)
    response = debugger.command('-thread-select ' + selected['id'])
    return selected['id'], _frame_location(parse_mi_fields(response.partition(',')[2]))


# 阙华庭（Quehuating）维护核对点，关联实现 _resume_source。
def _resume_source(debugger, command, thread_id=None):
    """在停驻目标执行源码级恢复；finish先检查调用深度，拒绝根帧并保留会话。"""
    if command == 'finish':
        response = debugger.command('-stack-info-depth 2')
        depth = parse_mi_fields(response.partition(',')[2]).get('depth')
        if depth == '1':
            raise GdbCommandError('当前为最外层栈帧，无法单步跳出；可继续或单步执行')
        if depth != '2':
            raise GdbCommandError('无法确认调用栈边界，暂不能单步跳出；可继续或单步执行')
    operation = {'continue': '-exec-continue', 'step': '-exec-step',
                 'next': '-exec-next', 'finish': '-exec-finish'}[command]
    if thread_id is not None and command != 'continue':
        operation += ' --thread ' + thread_id
    return debugger.command(operation)


# 来源比对定位到 _normalize_dynamic_breakpoint，项目维护署名为阙华庭（Quehuating）。
def _normalize_dynamic_breakpoint(item, catalog):
    """将运行期插入请求绑定并规范化到当前manifest源码或受限C函数名。"""
    if not isinstance(item, dict):
        raise SourceDebugError('动态断点必须是JSON对象')
    kind = item.get('kind', 'line')
    allowed = {'kind', 'function'} if kind == 'function' else {'kind', 'source', 'line', 'sha256'}
    if set(item) - allowed:
        raise SourceDebugError('动态断点包含不支持的字段')
    settings = {
        'repo': catalog['repo'],
        'manifest_sha256': catalog['manifest_sha256'],
        'source_digest': catalog['source_digest'],
        'dll_sha256': catalog['dll_sha256'],
        'global_variables_sha256': catalog['global_variables_sha256'],
        'breakpoints': [item],
        'watchpoints': [],
    }
    normalized = validate_source_debug_settings(settings, catalog)['breakpoints']
    if len(normalized) != 1:
        raise SourceDebugError('动态断点请求未能规范化为唯一断点')
    return normalized[0]


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _breakpoint_identity。
def _breakpoint_identity(item):
    """生成断点的稳定运行期身份，函数名区分大小写，源码路径不区分大小写。"""
    if item.get('kind', 'line') == 'function':
        return 'function', item['function']
    return 'line', str(item['source']).replace('\\', '/').casefold(), item['line']


# 来源比对定位到 _find_dynamic_breakpoint，项目维护署名为阙华庭（Quehuating）。
def _find_dynamic_breakpoint(item, settings):
    """在当前调试快照的活动断点中查找唯一匹配项。"""
    identity = _breakpoint_identity(item)
    return next((current for current in settings['breakpoints']
                 if _breakpoint_identity(current) == identity), None)


# 来源比对定位到 _dynamic_breakpoint_identity，项目维护署名为阙华庭（Quehuating）。
def _dynamic_breakpoint_identity(item):
    """校验运行期删除选择器，删除按当前活动快照的符号或源码行定位。"""
    if not isinstance(item, dict):
        raise SourceDebugError('动态断点选择器必须是JSON对象')
    kind = item.get('kind', 'line')
    if kind == 'function':
        if set(item) - {'kind', 'function'}:
            raise SourceDebugError('函数断点选择器包含不支持的字段')
        return {'kind': 'function', 'function': validate_function_name(item.get('function'))}
    if kind != 'line' or set(item) - {'kind', 'source', 'line', 'sha256'}:
        raise SourceDebugError('源码断点选择器格式无效')
    source = item.get('source')
    line = item.get('line')
    if not isinstance(source, str) or type(line) is not int or line < 1:
        raise SourceDebugError('源码断点选择器缺少源码路径或有效行号')
    selector = {'source': source.replace('\\', '/'), 'line': line}
    if 'sha256' in item:
        selector['sha256'] = item['sha256']
    return selector


# 阙华庭（Quehuating）维护核对点，关联实现 run_source_debugger。
def run_source_debugger(spec, job_directory):
    """用GDB/MI启动同一Studio回灌worker，消费源码调试控制并写暂停位置。"""
    from control_channel import read_control_state, send_control_command

    job_directory = Path(job_directory).resolve()
    source_settings = spec.get('source_debug') or {}
    status_path = job_directory / 'source-debugger-status.json'
    status_error = None
    try:
        status_path = _job_path(job_directory, source_settings.get('status_path', ''), '源码调试状态文件')
    except Exception as error:
        status_error = error
    debugger = None
    settings = None
    active_breakpoints = []
    active_watchpoints = []
    last_sequence = 0
    inferior_stopped = False
    replay_paused = False
    replay_control_path = spec.get('control')
    latest_stop_state = None
    latest_location = None
    latest_reason = None
    bootstrap_ready = False
    stop_requested = False
    result_code = 1
    timeout_seconds = max(1, int(spec.get('timeout', 900)))
    active_elapsed = 0.0
    previous_time = time.monotonic()
    last_command = None
    replay_status_identity = None
    execution_thread = None
    interrupt_pending = False
    interrupt_deadline = None
    command_error = None
    stopped_context = {}

    # 来源比对定位到 publish，项目维护署名为阙华庭（Quehuating）。
    def publish(state, **details):
        """合并活动构建指纹和停止上下文后原子更新GUI状态。"""
        payload = {
            'state': state,
            'manifest_sha256': (settings or source_settings).get('manifest_sha256'),
            'source_digest': (settings or source_settings).get('source_digest'),
            'dll_sha256': (settings or source_settings).get('dll_sha256'),
            'location': None,
            'error': None,
            'updated_at': time.time(),
            'last_command_sequence': last_sequence,
            'last_command': last_command,
            'command_error': command_error,
            'inferior_stopped': inferior_stopped,
            'interrupt_pending': interrupt_pending,
            'thread_id': execution_thread,
            'breakpoints': (settings or {}).get('breakpoints', []),
            'call_stack': [], 'locals': [], 'locals_frame_id': None, 'inspection_errors': [],
        }
        if inferior_stopped and state in ('paused', 'breakpoint_hit', 'watchpoint_hit'):
            payload.update(stopped_context)
        payload.update(details)
        _atomic_json(status_path, payload, status_update=True)

    try:
        publish('starting', message='正在核对活动构建并准备GDB/MI')
        if status_error:
            raise status_error
        command_path = _job_path(job_directory, source_settings.get('command_path', ''), '源码调试命令文件')
        catalog = load_source_catalog(spec['repo'])
        settings = validate_source_debug_settings(source_settings, catalog)

        inferior_directory = job_directory / 'source_debug_inferior'
        inferior_directory.mkdir(parents=True, exist_ok=True)
        inferior_spec = dict(spec)
        inferior_spec.pop('source_debug', None)
        inferior_spec['operation'] = 'source_debuggee'
        target_python, python_paths = _debugger_python()
        inferior_spec['debugger_python_paths'] = python_paths
        inferior_spec['expected_build'] = {
            'repo': catalog['repo'],
            'manifest_path': catalog['manifest_path'],
            'manifest_sha256': catalog['manifest_sha256'],
            'dll_path': catalog['dll_path'],
            'dll_sha256': catalog['dll_sha256'],
            'source_digest': catalog['source_digest'],
        }
        inferior_job = inferior_directory / 'job.json'
        _atomic_json(inferior_job, inferior_spec)

        bootstrap_entry = Path(__file__).resolve().with_name('source_debugger_bootstrap.py')
        target_arguments = (['--job', str(inferior_job)] if getattr(sys, 'frozen', False) else
                            [str(bootstrap_entry), '--job', str(inferior_job)])
        gdb = _gdb_path(catalog)
        environment = os.environ.copy()
        environment.pop('PYTHONHOME', None)
        environment.pop('PYTHONPATH', None)
        debugger = GdbMiSession(gdb, Path(spec['home']), environment)
        debugger.command('-gdb-set mi-async on')
        debugger.command('-gdb-set pagination off')
        debugger.command('-gdb-set confirm off')
        debugger.command('-interpreter-exec console ' + _mi_quote('unset environment PYTHONHOME'))
        debugger.command('-interpreter-exec console ' + _mi_quote('unset environment PYTHONPATH'))
        debugger.command('-gdb-set breakpoint pending on')
        debugger.command('-environment-cd ' + _mi_quote(spec['home']))
        debugger.command('-file-exec-and-symbols ' + _mi_quote(target_python))
        debugger.command('-exec-arguments ' + ' '.join(_mi_quote(argument) for argument in target_arguments))
        bootstrap = debugger.command('-break-insert -f -t HostV2_Init')
        bootstrap_id = _mi_response_fields(bootstrap, 'bkpt').get('number')
        if not bootstrap_id:
            raise SourceDebugError('GDB无法设置宿主DLL加载后的初始化断点')
        print('SOURCE_DEBUG_BOOTSTRAP', json.dumps({
            'python': str(target_python),
            'python_paths': python_paths,
            'arguments': target_arguments,
            'breakpoint': bootstrap,
        }, ensure_ascii=False), flush=True)
        debugger.command('-exec-run')
        publish('running', message='等待宿主DLL初始化并装入调试符号')

        while True:
            now = time.monotonic()
            if not inferior_stopped and not replay_paused:
                active_elapsed += now - previous_time
            previous_time = now
            if interrupt_pending and now >= interrupt_deadline:
                raise SourceDebugError('GDB已接收暂停请求但5秒内未确认目标停驻，正在回收调试会话')
            if active_elapsed >= timeout_seconds:
                raise SourceDebugError(f'源码调试运行超时（活动运行{timeout_seconds}秒）')

            event = debugger.next_event(timeout=0.05)
            if event and event.startswith(('~', '&')):
                print('GDB_MI', event, flush=True)
            parsed = parse_mi_record(event)
            if parsed and parsed['marker'] == '*' and parsed['type'] == 'stopped':
                fields = parsed['fields']
                reason = fields.get('reason')
                location = _frame_location(fields)
                inferior_stopped = True
                if interrupt_pending and reason == 'signal-received' and fields.get('signal-name') == 'SIGTRAP' and os.name == 'nt':
                    try:
                        execution_thread, location = _select_interrupted_thread(debugger, fields, execution_thread)
                    except GdbCommandError as error:
                        command_error = {'command': 'pause', 'sequence': last_sequence,
                                         'code': 'thread_selection_failed', 'message': str(error)}
                else:
                    execution_thread = fields.get('thread-id', execution_thread)
                interrupt_pending = False
                interrupt_deadline = None

                if not bootstrap_ready:
                    if reason in ('exited-normally', 'exited'):
                        raise SourceDebugError(
                            '回灌进程在HostV2_Init前退出：' + str(fields.get('exit-code', reason)))
                    if reason == 'breakpoint-hit' and location and location.get('function') == 'HostV2_Init':
                        active_breakpoints, active_watchpoints = _install_user_breakpoints(debugger, settings, catalog)
                        bootstrap_ready = True
                        debugger.command('-exec-continue')
                        inferior_stopped = False
                        publish('running', message='源码断点与watchpoint已就绪，回灌继续运行')
                    elif (reason in ('end-stepping-range', 'function-finished') or
                          reason == 'signal-received' and fields.get('signal-name') in ('SIGINT', 'SIGTRAP')):
                        stopped_context = _read_stopped_context(debugger, execution_thread)
                        latest_stop_state, latest_location, latest_reason = 'paused', location, reason
                        publish('paused', location=location, reason=reason,
                                message='回灌启动阶段已暂停，继续或单步后将完成宿主初始化并安装源码断点')
                    else:
                        raise SourceDebugError('回灌未能在HostV2_Init处停住，无法安全安装项目断点')
                elif reason in ('exited-normally', 'exited'):
                    inferior_stopped = False
                    exit_code = fields.get('exit-code', '0')
                    result_code = int(str(exit_code).strip('"')) if str(exit_code).strip('"').isdigit() else 1
                    debugger.close()
                    debugger = None
                    if stop_requested and result_code == 2:
                        result_code = 2
                        publish('stopped', location=location, exit_code=result_code)
                    elif result_code == 0:
                        publish('completed', location=location, exit_code=result_code)
                    else:
                        publish('failed', location=location, exit_code=result_code,
                                error='回灌worker以非零状态退出')
                    break
                elif reason == 'signal-received' and fields.get('signal-name') not in ('SIGINT', 'SIGTRAP'):
                    publish('failed', location=location, error='调试目标收到信号：' + str(fields.get('signal-name')))
                    break
                else:
                    if stop_requested:
                        for number in active_breakpoints + active_watchpoints:
                            try:
                                debugger.command('-break-disable ' + number)
                            except SourceDebugError:
                                pass
                        debugger.command('-exec-continue')
                        inferior_stopped = False
                        latest_stop_state = None
                        latest_location = None
                        latest_reason = None
                        publish('stopping', message='断点命中后继续运行到下一帧边界并停止')
                        continue
                    detail = {}
                    if 'wpt' in fields:
                        watchpoint = fields.get('wpt')
                        changed = fields.get('value')
                        detail['watchpoint'] = watchpoint
                        detail['value_change'] = changed
                    if reason == 'watchpoint-trigger':
                        state = 'watchpoint_hit'
                    elif reason == 'breakpoint-hit':
                        state = 'breakpoint_hit'
                    elif reason in ('end-stepping-range', 'function-finished', 'signal-received'):
                        state = 'paused'
                    else:
                        state = 'paused'
                    stopped_context = _read_stopped_context(debugger, execution_thread)
                    latest_stop_state = state
                    latest_location = location
                    latest_reason = reason
                    publish(state, location=location, reason=reason, **detail)

            if debugger.process.poll() is not None and not event:
                raise SourceDebugError('GDB/MI进程提前退出，查看worker.log获取最后事件')

            last_sequence, request = _read_command(command_path, last_sequence)
            requested = request.get('command') if isinstance(request, dict) else None
            if requested is not None:
                if requested not in ('continue', 'step', 'next', 'finish', 'pause', 'stop', 'replay_control',
                                    'insert_breakpoint', 'delete_breakpoint'):
                    raise SourceDebugError('不支持的源码调试命令：' + str(requested))
                last_command = requested
                command_error = None
            if requested == 'replay_control':
                if not replay_control_path:
                    raise SourceDebugError('当前回灌任务没有控制通道，无法转发03时间轴命令')
                replay_command = request.get('replay_command')
                options = request.get('options') or {}
                allowed_commands = {
                    None, 'pause', 'run', 'continue', 'continue_ignore',
                    'run_all', 'step', 'configure',
                }
                if replay_command not in allowed_commands or not isinstance(options, dict):
                    raise SourceDebugError('03时间轴控制命令格式无效')
                if set(options) - {'condition', 'playback_speed'}:
                    raise SourceDebugError('03时间轴控制参数包含不支持的字段')
                if interrupt_pending and replay_command in ('run', 'continue', 'continue_ignore', 'run_all', 'step'):
                    command_error = {'command': requested, 'sequence': last_sequence,
                                     'code': 'interrupt_pending', 'message': '暂停请求尚未确认，请等待源码目标停驻'}
                    publish('pausing', message=command_error['message'])
                else:
                    send_control_command(replay_control_path, replay_command, **options)
                    if replay_command in ('run', 'continue', 'continue_ignore', 'run_all', 'step'):
                        replay_paused = False
                        if inferior_stopped:
                            debugger.command('-exec-continue')
                            inferior_stopped = False
                            latest_stop_state = None
                            latest_location = None
                            latest_reason = None
                        publish('stepping' if replay_command == 'step' else 'running',
                                message='03时间轴命令已转发，回灌继续运行')
                    elif replay_command == 'pause':
                        publish('pausing', message='03时间轴已请求在下一帧边界暂停')
                    else:
                        publish('pausing' if interrupt_pending else (latest_stop_state or
                                ('replay_paused' if replay_paused else 'running')),
                                location=latest_location, reason=latest_reason, message='03时间轴配置已更新')
            elif requested in ('insert_breakpoint', 'delete_breakpoint'):
                allowed_state = latest_stop_state in ('paused', 'breakpoint_hit', 'watchpoint_hit')
                if not inferior_stopped or not allowed_state:
                    command_error = {
                        'command': requested,
                        'sequence': last_sequence,
                        'code': 'target_not_stopped',
                        'message': '运行期断点只能在paused、breakpoint_hit或watchpoint_hit源码停驻状态下修改',
                    }
                    publish(latest_stop_state or ('replay_paused' if replay_paused else 'running'),
                            location=latest_location, reason=latest_reason,
                            message=command_error['message'])
                elif requested == 'insert_breakpoint':
                    try:
                        item = _normalize_dynamic_breakpoint(request.get('breakpoint'), catalog)
                        if _find_dynamic_breakpoint(item, settings) is not None:
                            raise SourceDebugError('当前调试会话已存在该源码断点')
                        inserted_settings = {'breakpoints': [item], 'watchpoints': []}
                        inserted_ids, _ = _install_user_breakpoints(debugger, inserted_settings, catalog)
                        settings['breakpoints'].extend(inserted_settings['breakpoints'])
                        active_breakpoints.extend(inserted_ids)
                    except SourceDebugError as error:
                        command_error = {
                            'command': requested, 'sequence': last_sequence,
                            'code': 'breakpoint_insert_rejected', 'message': str(error),
                        }
                        publish(latest_stop_state, location=latest_location,
                                reason=latest_reason, message=command_error['message'])
                    else:
                        publish(latest_stop_state, location=latest_location, reason=latest_reason,
                                message='运行期断点已插入并由GDB确认')
                else:
                    try:
                        selector = _dynamic_breakpoint_identity(request.get('breakpoint'))
                        current = _find_dynamic_breakpoint(selector, settings)
                        if current is None:
                            raise SourceDebugError('当前调试会话不存在所选源码断点')
                        if ('sha256' in selector and selector['sha256'] != current.get('sha256')):
                            raise SourceDebugError('断点源码指纹与当前活动快照不一致')
                        numbers = current.get('debugger_ids')
                        if not isinstance(numbers, list) or not numbers or any(
                                not isinstance(number, str) or not number.isdigit() for number in numbers):
                            raise SourceDebugError('当前源码断点缺少有效GDB编号，拒绝删除')
                        debugger.command('-break-delete ' + ' '.join(numbers))
                    except SourceDebugError as error:
                        command_error = {
                            'command': requested, 'sequence': last_sequence,
                            'code': 'breakpoint_delete_rejected', 'message': str(error),
                        }
                        publish(latest_stop_state, location=latest_location,
                                reason=latest_reason, message=command_error['message'])
                    else:
                        settings['breakpoints'].remove(current)
                        active_breakpoints[:] = [number for number in active_breakpoints
                                                 if number not in numbers]
                        publish(latest_stop_state, location=latest_location, reason=latest_reason,
                                message='运行期断点已删除并由GDB确认')
            elif requested == 'pause' and not inferior_stopped:
                if not interrupt_pending:
                    # 源码暂停直接打断C执行，时间轴pause保留为独立的帧边界操作。
                    # 不写时间轴pause，避免恢复源码单步后又被旧帧暂停请求阻塞。
                    try:
                        debugger.command('-exec-interrupt --all', timeout=3)
                    except GdbCommandError as error:
                        command_error = {'command': requested, 'sequence': last_sequence,
                                         'code': 'interrupt_rejected', 'message': str(error)}
                        publish('replay_paused' if replay_paused else 'running',
                                message='GDB未接受暂停请求，可重试或停止调试')
                    else:
                        interrupt_pending = True
                        interrupt_deadline = time.monotonic() + 5
                        publish('pausing', message='GDB已接收中断请求，等待目标真实停驻')
                else:
                    publish('pausing', message='暂停请求已在处理中，等待目标真实停驻')
            elif requested == 'pause':
                publish(latest_stop_state or 'paused', location=latest_location,
                        reason=latest_reason, message='源码目标已暂停，无需再次中断')
            elif requested in ('continue', 'step', 'next', 'finish'):
                if interrupt_pending:
                    command_error = {'command': requested, 'sequence': last_sequence,
                                     'code': 'interrupt_pending', 'message': '暂停请求尚未确认，请等待源码目标停驻'}
                    publish('pausing', message=command_error['message'])
                elif requested == 'finish' and not inferior_stopped:
                    command_error = {'command': requested, 'sequence': last_sequence,
                                     'code': 'target_not_stopped', 'message': '请先暂停源码目标，再执行单步跳出'}
                    publish('replay_paused' if replay_paused else 'running',
                            message=command_error['message'])
                elif not inferior_stopped and replay_control_path:
                    replay_command = 'step' if requested in ('step', 'next') else 'continue'
                    send_control_command(replay_control_path, replay_command)
                    replay_paused = False
                    publish('stepping' if requested in ('step', 'next') else 'running',
                            message='回灌单步一帧' if requested in ('step', 'next') else '回灌继续运行')
                elif not inferior_stopped:
                    publish('running', message='源码调试命令已忽略，目标尚未暂停')
                else:
                    try:
                        _resume_source(debugger, requested, execution_thread)
                    except GdbCommandError as error:
                        command_error = {'command': requested, 'sequence': last_sequence,
                                         'code': 'finish_unavailable' if requested == 'finish' else 'resume_rejected',
                                         'message': ('当前栈帧无法单步跳出，可继续或单步执行。' if requested == 'finish' else
                                                     'GDB未接受恢复命令，目标保持停驻。') + str(error)}
                        publish(latest_stop_state or 'paused', location=latest_location,
                                reason=latest_reason, message=command_error['message'])
                    else:
                        inferior_stopped = False
                        replay_paused = False
                        latest_stop_state = None
                        latest_location = None
                        latest_reason = None
                        publish('running' if requested == 'continue' else 'stepping',
                                message='回灌继续运行' if requested == 'continue' else '源码单步执行中')
            elif requested == 'stop':
                replay_control = spec.get('control')
                if replay_control:
                    try:
                        send_control_command(replay_control, 'stop')
                    except (OSError, ValueError, RuntimeError) as error:
                        raise SourceDebugError(
                            '无法写入回灌停止命令，调试器将执行有界退出：' + str(error)) from error
                stop_requested = True
                for number in active_breakpoints + active_watchpoints:
                    try:
                        debugger.command('-break-disable ' + number)
                    except SourceDebugError:
                        pass
                if inferior_stopped:
                    debugger.command('-exec-continue')
                    inferior_stopped = False
                    replay_paused = False
                publish('stopping', message='已请求回灌在下一个帧边界安全停止')

            if not inferior_stopped and replay_control_path and not stop_requested and not interrupt_pending:
                replay = read_control_state(replay_control_path)
                replay_state = replay.get('state')
                if replay_state in ('paused', 'condition_hit', 'stepping'):
                    replay_paused = replay_state != 'stepping'
                    identity = (replay_state, replay.get('last_seq'), replay.get('last_time_ms'))
                    if identity != replay_status_identity:
                        replay_status_identity = identity
                        publish('replay_paused' if replay_paused else 'stepping',
                                location=None,
                                replay_state=replay_state,
                                frame=replay.get('last_seq'),
                                time_ms=replay.get('last_time_ms'),
                                message='回灌在帧边界暂停' if replay_paused else '回灌正在执行单帧')
                else:
                    replay_paused = False
                    replay_status_identity = None

        return result_code
    except Exception as error:
        try:
            publish('failed', error=str(error), message='源码调试启动或运行失败')
        except (OSError, ValueError, TypeError):
            pass
        raise
    finally:
        if debugger is not None:
            debugger.close()
