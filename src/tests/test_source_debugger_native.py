"""用Windows现有GCC/GDB和隔离DLL验证真实暂停、恢复、跳出与资源回收。AI协作草稿，责任工程师待确认。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_source_debugger_native.py

import ctypes
import hashlib
import sys
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from process_tree import spawn_owned_process_tree, terminate_owned_process_tree

from source_debugger import (
    GdbCommandError, GdbMiSession, _resume_source, parse_mi_fields,
    _atomic_json, _open_inferior_process, _terminate_inferior_process,
    _close_inferior_process_handle, _windows_kernel32,
    read_source_debug_status, run_source_debugger, send_source_debug_command,
)


@unittest.skipUnless(os.name == 'nt' and shutil.which('gcc') and shutil.which('gdb'),
                     '需要Windows现有GCC/GDB，未安装或下载依赖')
class NativeSourceDebuggerTests(unittest.TestCase):
    """通过生产管理器驱动隔离DLL计算，以真实MI事件判定暂停和恢复。"""

    @staticmethod
    def _cleanup_temporary(directory):
        """在确认调试进程退出后对Windows映像文件短暂占用重试，永久失败仍上报。"""
        for attempt in range(5):
            try:
                directory.cleanup()
                return
            except (PermissionError, NotADirectoryError):
                if attempt == 4:
                    raise
                time.sleep(0.05 * (attempt + 1))

    def test_native_dll_pause_resume_finish_and_root_boundary(self):
        """高速C计算期间连续暂停、step、next、continue、finish，并核验根帧拒绝及进程退出。"""
        temporary_directory = tempfile.TemporaryDirectory(prefix='public-native-controls-')
        self.addCleanup(self._cleanup_temporary, temporary_directory)
        temporary = temporary_directory.name
        self._verify_native_controls(Path(temporary))

    def _verify_native_controls(self, root):
        """在指定自有临时目录运行真实管理器和根帧恢复验证。"""
        source = root / 'controls.c'
        source.write_text(
            '#include <windows.h>\n'
            'volatile unsigned long counter; volatile int keep_running = 1;\n'
            '__declspec(dllexport) void HostV2_Init(void) { counter = 0; }\n'
            '__declspec(dllexport) void work(unsigned long limit) {\n'
            '    ULONGLONG started = GetTickCount64();\n'
            '    do {\n'
            '        for (unsigned long i = 0; i < limit; i++) {\n'
            '            counter++;\n'
            '        }\n'
            '    } while (keep_running);\n'
            '}\n', encoding='utf-8')
        driver = root / 'driver.c'
        driver.write_text(
            '#include <windows.h>\n'
            'int main(void) {\n'
            '    HMODULE dll = LoadLibraryA("controls.dll");\n'
            '    if (!dll) return 10;\n'
            '    void (*init)(void) = (void (*)(void))GetProcAddress(dll, "HostV2_Init");\n'
            '    void (*work)(unsigned long) = (void (*)(unsigned long))GetProcAddress(dll, "work");\n'
            '    if (!init || !work) return 11;\n'
            '    init();\n'
            '    work(1000000);\n'
            '    FreeLibrary(dll);\n'
            '    return 0;\n'
            '}\n', encoding='utf-8')
        compiler, gdb = shutil.which('gcc'), shutil.which('gdb')
        dll, executable = root / 'controls.dll', root / 'driver.exe'
        for arguments in ([compiler, '-g', '-O0', '-shared', str(source), '-o', str(dll)],
                          [compiler, '-g', '-O0', str(driver), '-o', str(executable)]):
            subprocess.run(arguments, check=True, capture_output=True, text=True, timeout=30)
        source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
        catalog = {
            'repo': str(root), 'manifest_path': str(root / 'manifest.json'),
            'manifest_sha256': 'isolated-native-fixture', 'source_digest': source_hash,
            'dll_path': str(dll), 'dll_sha256': hashlib.sha256(dll.read_bytes()).hexdigest(),
            'global_variables_sha256': 'isolated-native-fixture', 'compiler_path': compiler,
            'files': {'controls.c': {'path': str(source), 'sha256': source_hash,
                                     'line_count': len(source.read_text().splitlines())}},
            'globals': {},
        }
        job = root / 'job'
        job.mkdir()
        settings = {key: catalog[key] for key in (
            'repo', 'manifest_sha256', 'source_digest', 'dll_sha256', 'global_variables_sha256')}
        settings.update({'breakpoints': [{'kind': 'function', 'function': 'work'}],
                         'watchpoints': [], 'command_path': str(job / 'source-debugger-control.json'),
                         'status_path': str(job / 'source-debugger-status.json')})
        spec = {'repo': str(root), 'home': str(root), 'timeout': 30,
                'control': str(job / 'control.json'), 'source_debug': settings}
        sessions, results, failures, observed = [], [], [], []

        def create_session(*arguments):
            """记录真实GDB会话以核对管理器返回后的线程、句柄与进程状态。"""
            session = GdbMiSession(*arguments)
            sessions.append(session)
            return session

        def run():
            """从生产入口执行调试管理器，并将线程异常传回测试主线程。"""
            try:
                results.append(run_source_debugger(spec, job))
            except Exception as error:
                failures.append(error)

        def wait_for(state, sequence=0, timeout=15):
            """以状态、命令确认号和实际停驻标志等待MI管理器完成一次操作。"""
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                if failures:
                    raise failures[0]
                status = read_source_debug_status(job) or {}
                if status.get('state') == 'failed':
                    self.fail(repr(status))
                expected_states = set(state) if isinstance(state, (tuple, list, set)) else {state}
                if status.get('state') in expected_states and status.get('last_command_sequence', 0) >= sequence:
                    observed.append(status)
                    return status
                time.sleep(0.01)
            self.fail('等待状态超时 ' + str(state) + ': ' + repr(read_source_debug_status(job)))

        with patch('source_debugger.load_source_catalog', return_value=catalog), \
                patch('source_debugger._debugger_python', return_value=(executable, [])), \
                patch('source_debugger.GdbMiSession', side_effect=create_session):
            thread = threading.Thread(target=run)
            thread.start()
            try:
                initial_hit = wait_for('breakpoint_hit')
                dynamic_line = {'source': 'controls.c', 'line': 8, 'sha256': source_hash}
                sequence = send_source_debug_command(
                    job, 'insert_breakpoint', breakpoint=dynamic_line)
                inserted = wait_for('breakpoint_hit', sequence)
                inserted_line = next(item for item in inserted['breakpoints']
                                     if item.get('source') == 'controls.c' and item.get('line') == 8)
                self.assertEqual(inserted_line['debugger_ids'], ['3'])
                self.assertEqual(inserted_line['locations'][0]['line'], 8)
                self.assertEqual(initial_hit['last_command_sequence'], 0)

                sequence = send_source_debug_command(job, 'continue')
                wait_for(('running', 'breakpoint_hit'), sequence)
                dynamic_hit = wait_for('breakpoint_hit', sequence, timeout=10)
                self.assertEqual(dynamic_hit['location']['function'], 'work')
                self.assertEqual(dynamic_hit['location']['line'], 8)

                self.assertEqual(dynamic_hit['inspection_errors'], [])
                self.assertEqual(dynamic_hit['locals_frame_id'], 0)
                self.assertEqual(dynamic_hit['call_stack'][0]['function'], 'work')
                self.assertTrue(any(frame['function'] == 'main' for frame in dynamic_hit['call_stack']))
                self.assertEqual(dynamic_hit['call_stack'][0]['line'], 8)
                variables = {variable['name']: variable for variable in dynamic_hit['locals']}
                self.assertEqual(variables['limit']['value'], '1000000')
                self.assertTrue(variables['limit']['is_argument'])
                self.assertEqual(variables['i']['value'], '0')
                self.assertEqual(variables['started']['value_status'], 'available')

                sequence = send_source_debug_command(
                    job, 'delete_breakpoint', breakpoint=dynamic_line)
                deleted = wait_for('breakpoint_hit', sequence)
                self.assertFalse(any(item.get('source') == 'controls.c' and item.get('line') == 8
                                     for item in deleted['breakpoints']))
                self.assertTrue(any(item.get('kind') == 'function' and item.get('function') == 'work'
                                    for item in deleted['breakpoints']))

                relocated_line = {'source': 'controls.c', 'line': 6, 'sha256': source_hash}
                sequence = send_source_debug_command(job, 'insert_breakpoint', breakpoint=relocated_line)
                relocated = wait_for('breakpoint_hit', sequence)
                resolved = next(item for item in relocated['breakpoints']
                                if item.get('line') == 6)['locations'][0]
                self.assertEqual(resolved['requested_line'], 6)
                self.assertGreater(resolved['resolved_line'], 6)
                self.assertEqual(resolved['line_offset'], resolved['resolved_line'] - 6)
                self.assertTrue(resolved['relocated'])
                sequence = send_source_debug_command(job, 'delete_breakpoint', breakpoint=relocated_line)
                wait_for('breakpoint_hit', sequence)

                for command in ('step', 'next'):
                    sequence = send_source_debug_command(job, command)
                    status = wait_for('paused', sequence)
                    self.assertIsNone(status['command_error'])
                sequence = send_source_debug_command(job, 'continue')
                wait_for('running', sequence)
                sequence = send_source_debug_command(job, 'pause')
                wait_for('paused', sequence)
                sessions[0].command('-data-evaluate-expression \"keep_running=0\"')
                sequence = send_source_debug_command(job, 'finish')
                finished = wait_for('paused', sequence)
                self.assertIsNone(finished['command_error'])
                self.assertEqual(finished.get('reason'), 'function-finished')
                self.assertEqual(finished['location']['function'], 'main')
                sequence = send_source_debug_command(job, 'continue')
                completed = wait_for('completed', sequence)
                self.assertEqual(completed['call_stack'], [])
                self.assertEqual(completed['locals'], [])
                self.assertIsNone(completed['locals_frame_id'])
                thread.join(timeout=10)
                self.assertFalse(thread.is_alive())
                self.assertEqual(results, [0])
                self.assertEqual(failures, [])
                self.assertFalse(sessions[0]._reader.is_alive())
                self.assertIsNotNone(sessions[0].process.poll())
                self.assertEqual(sessions[0]._inferior_groups, {})
            finally:
                if thread.is_alive() and sessions:
                    # 仅异常测试清理，由生产会话关闭逻辑按绑定句柄回收。
                    sessions[0].close()
                    thread.join(timeout=10)
        print('NATIVE_MANAGER_STATES ' + json.dumps(observed, ensure_ascii=False))
        session = GdbMiSession(gdb, root, os.environ.copy())
        try:
            session.command('-gdb-set mi-async on')
            session.command('-gdb-set confirm off')
            session.command('-file-exec-and-symbols ' + json.dumps(executable.as_posix()))
            session.command('-break-insert main')
            session.command('-exec-run')
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                event = session.next_event()
                if event and event.startswith('*stopped'):
                    break
            else:
                self.fail('根帧验证未能在main停驻')
            response = session.command('-stack-info-depth')
            depth = int(parse_mi_fields(response.partition(',')[2])['depth'])
            session.command('-stack-select-frame ' + str(depth - 1))
            with self.assertRaises(GdbCommandError) as rejection:
                _resume_source(session, 'finish')
            print('NATIVE_ROOT_FINISH_REJECTED ' + str(rejection.exception))
            session.command('-stack-select-frame 0')
            response = _resume_source(session, 'next')
            self.assertIn('^running', response)
        finally:
            session.close()
        self.assertFalse(session._reader.is_alive())
        self.assertEqual(session._inferior_groups, {})
        self.assertIsNotNone(session.process.poll())



    def test_native_worker_force_exit_reaps_gdb_inferior_and_grandchild(self):
        """真实worker被强杀后，其Job同时回收GDB、Python inferior及孙进程。"""
        temporary = tempfile.TemporaryDirectory(prefix='public-native-job-')
        self.addCleanup(self._cleanup_temporary, temporary)
        root = Path(temporary.name)
        core = Path(__file__).resolve().parents[1] / 'core'
        inferior_source = root / 'inferior.c'
        inferior_script = root / 'inferior.exe'
        inferior_source.write_text(
            '#include <windows.h>\n#include <stdio.h>\n'
            'int main(int argc, char **argv) {\n'
            '    if (argc != 3) return 10;\n'
            '    STARTUPINFOA si = {0}; PROCESS_INFORMATION pi = {0};\n'
            '    si.cb = sizeof(si); char command[32768];\n'
            '    snprintf(command, sizeof(command), "\\\"%s\\\" -c \\\"import time; time.sleep(60)\\\"", argv[1]);\n'
            '    if (!CreateProcessA(NULL, command, NULL, NULL, FALSE, CREATE_NO_WINDOW, NULL, NULL, &si, &pi)) return 11;\n'
            '    FILE *out = fopen(argv[2], "w"); if (!out) return 12;\n'
            '    fprintf(out, "{\\\"inferior\\\":%lu,\\\"child\\\":%lu}", GetCurrentProcessId(), pi.dwProcessId);\n'
            '    fclose(out); CloseHandle(pi.hThread); CloseHandle(pi.hProcess);\n'
            '    Sleep(60000); return 0;\n}\n', encoding='utf-8')
        subprocess.run([shutil.which('gcc'), '-g', '-O0', str(inferior_source), '-o', str(inferior_script)],
                       check=True, capture_output=True, text=True, timeout=30)
        owner_script = root / 'owner.py'
        owner_script.write_text(
            'import ctypes, json, os, sys\n'
            'from pathlib import Path\n'
            f'sys.path.insert(0, {str(core)!r})\n'
            'from source_debugger import GdbMiSession\n'
            'from process_tree import ensure_process_job\n'
            'session = GdbMiSession(sys.argv[1], Path(sys.argv[2]).parent, os.environ.copy())\n'
            'try:\n'
            '    session.command("-gdb-set mi-async on")\n'
            '    session.command("-gdb-set confirm off")\n'
            '    session.command("-file-exec-and-symbols " + json.dumps(sys.argv[2].replace(chr(92), "/")))\n'
            '    session.command("-exec-arguments " + json.dumps(sys._base_executable) + " " + json.dumps(sys.argv[3]))\n'
            '    session.command("-exec-run")\n'
            '    kernel = ctypes.WinDLL("kernel32", use_last_error=True)\n'
            '    kernel.GmaintainerdleInformation.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32))\n'
            '    flags = ctypes.c_uint32()\n'
            '    if not kernel.GmaintainerdleInformation(ensure_process_job(), ctypes.byref(flags)):\n'
            '        raise ctypes.WinError(ctypes.get_last_error())\n'
            '    Path(sys.argv[4]).write_text(json.dumps({"gdb": session.process.pid, "handle_flags": flags.value}))\n'
            '    while True:\n'
            '        session.next_event(timeout=0.1)\n'
            'finally:\n'
            '    session.close()\n', encoding='utf-8')
        for managed in (False, True):
            with self.subTest(managed_outer_job=managed):
                inferior_status = root / f'inferior-{managed}.json'
                owner_status = root / f'owner-{managed}.json'
                arguments = [sys._base_executable, '-X', 'utf8', '-B', str(owner_script),
                             shutil.which('gdb'), str(inferior_script), str(inferior_status), str(owner_status)]
                if managed:
                    owner = spawn_owned_process_tree(arguments, os.environ.copy(), str(root),
                                                     creationflags=subprocess.CREATE_NO_WINDOW)
                else:
                    owner = subprocess.Popen(arguments, creationflags=subprocess.CREATE_NO_WINDOW)
                handles = []
                try:
                    deadline = time.monotonic() + 20
                    while time.monotonic() < deadline:
                        self.assertIsNone(owner.poll(), '调试worker在进程树就绪前退出')
                        try:
                            descendants = json.loads(inferior_status.read_text())
                            details = json.loads(owner_status.read_text())
                            break
                        except (OSError, ValueError):
                            time.sleep(0.01)
                    else:
                        self.fail('等待真实GDB与inferior进程树就绪超时')
                    self.assertEqual(details['handle_flags'] & 1, 0)
                    pids = [details['gdb'], descendants['inferior'], descendants['child']]
                    for pid in pids:
                        record = _open_inferior_process(pid)
                        self.assertIsNotNone(record)
                        handles.append(record)
                    owner.kill()
                    owner.wait(timeout=10)
                    for record in handles:
                        self.assertEqual(_windows_kernel32().WaitForSingleObject(record['handle'], 10000), 0,
                                         'worker强杀后仍有后代活动 ' + repr(record))
                    if managed:
                        self.assertTrue(terminate_owned_process_tree(owner))
                        self.assertIsNone(owner._public_job_handle)
                    print('NATIVE_JOB_FORCE_EXIT ' + json.dumps({
                        'managed_outer_job': managed, 'owner': owner.pid, 'descendants': pids,
                        'all_descendant_handles_signaled': True, 'job_handle_inheritable': False}))
                finally:
                    if owner.poll() is None:
                        owner.kill()
                        owner.wait(timeout=10)
                    for record in handles:
                        try:
                            _terminate_inferior_process(record)
                        finally:
                            _close_inferior_process_handle(record)
                    if managed and getattr(owner, '_public_job_handle', None) is not None:
                        self.assertTrue(terminate_owned_process_tree(owner))

    def test_native_outer_job_cleans_descendant_after_leader_exit(self):
        """经典入口leader已退出时，仍通过保留的Job回收活动后代。"""
        temporary = tempfile.TemporaryDirectory(prefix='public-native-leader-')
        self.addCleanup(self._cleanup_temporary, temporary)
        root = Path(temporary.name)
        status = root / 'child.json'
        script = root / 'leader.py'
        script.write_text(
            'import json, subprocess, sys\nfrom pathlib import Path\n'
            'child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], '
            'creationflags=subprocess.CREATE_NO_WINDOW)\n'
            'Path(sys.argv[1]).write_text(json.dumps({"child": child.pid}))\n', encoding='utf-8')
        owner = spawn_owned_process_tree([sys._base_executable, str(script), str(status)],
                                         os.environ.copy(), str(root),
                                         creationflags=subprocess.CREATE_NO_WINDOW)
        record = None
        try:
            owner.wait(timeout=10)
            self.assertEqual(owner.returncode, 0)
            pid = json.loads(status.read_text())['child']
            record = _open_inferior_process(pid)
            self.assertIsNotNone(record)
            self.assertEqual(_windows_kernel32().WaitForSingleObject(record['handle'], 0), 258)
            self.assertTrue(terminate_owned_process_tree(owner))
            self.assertEqual(_windows_kernel32().WaitForSingleObject(record['handle'], 5000), 0)
            self.assertIsNone(owner._public_job_handle)
            print('NATIVE_JOB_LEADER_EXIT descendant_handle_signaled=True')
        finally:
            if getattr(owner, '_public_job_handle', None) is not None:
                self.assertTrue(terminate_owned_process_tree(owner))
            if record is not None:
                try:
                    _terminate_inferior_process(record)
                finally:
                    _close_inferior_process_handle(record)

    def test_native_atomic_json_recovers_from_real_sharing_violation(self):
        """真实Windows不共享删除句柄短时占用时重试成功，持续占用则保留旧JSON。"""
        temporary = tempfile.TemporaryDirectory(prefix='public-native-json-')
        self.addCleanup(self._cleanup_temporary, temporary)
        target = Path(temporary.name) / 'control.json'
        target.write_text('{"sequence": 7}\n', encoding='utf-8')
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.CreateFileW.argtypes = (ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32,
                                       ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p)
        kernel.CreateFileW.restype = ctypes.c_void_p
        kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
        kernel.CloseHandle.restype = ctypes.c_int
        replace = os.replace
        for release in (True, False):
            with self.subTest(release_after_first_conflict=release):
                handle = kernel.CreateFileW(str(target), 0x80000000, 3, None, 3, 0, None)
                self.assertNotEqual(handle, ctypes.c_void_p(-1).value)
                self.assertTrue(handle)
                errors = []

                def observed_replace(source, destination):
                    """记录真实Windows共享拒绝码，并按场景释放测试持有的占用句柄。"""
                    nonlocal handle
                    try:
                        return replace(source, destination)
                    except OSError as error:
                        errors.append(error.winerror)
                        if release and handle is not None:
                            self.assertTrue(kernel.CloseHandle(handle))
                            handle = None
                        raise

                try:
                    with patch('source_debugger.os.replace', side_effect=observed_replace):
                        if release:
                            _atomic_json(target, {'sequence': 8, 'command': 'pause'})
                        else:
                            with self.assertRaises(PermissionError):
                                _atomic_json(target, {'sequence': 9, 'command': 'continue'})
                    self.assertTrue(errors)
                    self.assertTrue(set(errors).issubset({5, 32, 33}), errors)
                    self.assertEqual(json.loads(target.read_text())['sequence'], 8)
                    self.assertEqual(list(target.parent.glob('*.tmp')), [])
                    print('NATIVE_JSON_SHARING ' + json.dumps({
                        'released': release, 'winerrors': errors, 'sequence': 8, 'temporary_files': 0}))
                finally:
                    if handle is not None:
                        self.assertTrue(kernel.CloseHandle(handle))


if __name__ == '__main__':
    unittest.main()
