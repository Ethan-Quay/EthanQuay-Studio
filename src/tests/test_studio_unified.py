"""Qt一体化任务、配置导入与AI恢复回归；AI协作草稿，责任工程师待确认。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_studio_unified.py
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

APPLICATION = Path(__file__).resolve().parents[1]
for sub in ('core', 'agent', 'analysis', 'replay', 'capture', 'build', 'tools_pages', 'a2l'):
    sys.path.insert(0, str(APPLICATION / sub))
sys.path.insert(0, str(APPLICATION))

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from qt_ui.ai_panel import AiAssistantPanel, ModelSettingsDialog
from qt_ui.agent_worker import AgentWorker
from qt_ui.main_window import StudioMainWindow
from qt_ui.workers import active_workers
from studio_jobs import StudioJobs


class QtUnifiedTests(unittest.TestCase):
    """覆盖已知闪退入口、后台操作响应、任务隔离和保存故障。"""

    @classmethod
    def setUpClass(cls):
        """共用离屏Qt事件循环，避免重复创建运行时。"""
        cls.app = QApplication.instance() or QApplication([])

    def pump(self, predicate, timeout=5):
        """持续处理Qt事件并等待条件，超时返回失败。"""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return True
            time.sleep(.005)
        return False

    def test_corrupt_cc_switch_is_classified_without_mutation(self):
        """损坏数据库返回可操作错误，原文件内容保持可核对。"""
        import relay_client
        with tempfile.TemporaryDirectory() as folder:
            database = Path(folder) / 'cc-switch.db'
            original = b'invalid sqlite file'
            database.write_bytes(original)
            with patch.object(relay_client, '_CC_SWITCH_DB', database):
                with self.assertRaisesRegex(relay_client.RelayConfigError, '数据库损坏'):
                    relay_client.import_from_cc_switch()
            self.assertEqual(database.read_bytes(), original)

    def test_cc_switch_uses_readonly_database(self):
        """正常提供方只读导入，保持模型、协议与凭据映射。"""
        import relay_client
        with tempfile.TemporaryDirectory() as folder:
            database = Path(folder) / 'cc-switch.db'
            conn = sqlite3.connect(database)
            conn.execute('CREATE TABLE providers (id TEXT, name TEXT, app_type TEXT, is_current INTEGER, settings_config TEXT)')
            config = {'config': 'base_url="http://127.0.0.1/v1"\nmodel="fixture"\nwire_api="responses"',
                      'auth': {'OPENAI_API_KEY': 'fixture-key'}}
            conn.execute('INSERT INTO providers VALUES (?, ?, ?, ?, ?)', ('id', 'fixture', 'codex', 1, json.dumps(config)))
            conn.commit()
            conn.close()
            connect = sqlite3.connect
            with patch.object(relay_client, '_CC_SWITCH_DB', database), \
                    patch.object(relay_client, '_get_active_codex_provider_id', return_value=''), \
                    patch.object(relay_client.sqlite3, 'connect', wraps=connect) as opening:
                result = relay_client.import_from_cc_switch()
            self.assertTrue(opening.call_args.kwargs['uri'])
            self.assertIn('mode=ro', opening.call_args.args[0])
            self.assertEqual(result['model'], 'fixture')
            self.assertEqual(result['protocol'], 'responses')

    def test_slow_import_keeps_event_loop_responsive(self):
        """慢导入在后台执行，用户修改表单后旧结果失效。"""
        release = threading.Event()
        entered = threading.Event()
        def slow_import():
            """等待测试释放，模拟被占用磁盘上的配置读取。"""
            entered.set()
            release.wait(3)
            return {'base_url': 'http://old.example', 'api_key': 'old-key'}
        dialog = ModelSettingsDialog(current={'api_key': 'manual-key'})
        try:
            with patch('relay_client.import_from_cc_switch', slow_import):
                dialog._import_cc_switch()
                self.assertTrue(entered.wait(1))
                seen = []
                QTimer.singleShot(0, lambda: seen.append(True))
                self.assertTrue(self.pump(lambda: seen))
                dialog.url_edit.setText('http://current.example')
                release.set()
                self.assertTrue(self.pump(lambda: dialog._task is None))
                self.assertEqual(dialog.url_edit.text(), 'http://current.example')
                self.assertEqual(dialog.key_edit.text(), 'manual-key')
        finally:
            release.set()
            self.pump(lambda: dialog._task is None)
            dialog.reject()

    def test_settings_import_error_preserves_manual_fields(self):
        """导入失败保留手工配置，错误信息隐藏当前密钥。"""
        dialog = ModelSettingsDialog(current={'base_url': 'http://manual.example', 'api_key': 'secret-key'})
        try:
            with patch('relay_client.import_from_cc_switch', side_effect=ValueError('failure secret-key')):
                dialog._import_cc_switch()
                self.assertTrue(self.pump(lambda: dialog._task is None))
            self.assertEqual(dialog.url_edit.text(), 'http://manual.example')
            self.assertNotIn('secret-key', dialog.feedback.text())
        finally:
            dialog.reject()

    def test_enter_reentry_does_not_replace_worker(self):
        """连续发送保持单个工作线程，第二条输入留在编辑框。"""
        release = threading.Event()
        class Client:
            """可取消且延迟完成的模型执行替身。"""
            def run_agent_loop(self, **kwargs):
                """等待释放后返回真实协议终态。"""
                release.wait(3)
                kwargs['messages'].append({'role': 'assistant', 'content': 'done'})
                return {'status': 'completed'}
            def cancel_stream(self):
                """唤醒测试中的阻塞请求。"""
                release.set()
        with patch.object(AiAssistantPanel, '_init_store', return_value=None):
            panel = AiAssistantPanel()
        try:
            panel._client = Client()
            panel._input.setPlainText('first')
            panel.send_current_input()
            worker = panel._worker
            panel._input.setPlainText('second')
            panel.send_current_input()
            self.assertIs(panel._worker, worker)
            self.assertEqual(panel._input.toPlainText(), 'second')
            release.set()
            self.assertTrue(self.pump(lambda: panel._worker is None))
        finally:
            release.set()
            panel.shutdown()
            self.pump(lambda: panel._worker is None)
            panel.close()

    def test_agent_persists_tool_history_and_exposes_job_schema(self):
        """工具调用前后消息和终态逐条保存，模型可发现统一任务工具。"""
        saved = []
        session = SimpleNamespace(task_id='', handoff=None, input_budget=24000,
                                  append_message=lambda **message: saved.append(copy.deepcopy(message)))
        class Client:
            """检查工具定义并模拟一次工具执行。"""
            def run_agent_loop(inner, **kwargs):
                """返回带工具结果的完整消息历史。"""
                names = [row['function']['name'] for row in kwargs['tools']]
                self.assertIn('studio_job', names)
                kwargs['messages'].append({'role': 'assistant', 'content': None,
                    'tool_calls': [{'id': 'call', 'type': 'function', 'function': {'name': 'read_file', 'arguments': '{}'}}]})
                kwargs['messages'].append({'role': 'tool', 'tool_call_id': 'call', 'content': '{"success":true}'})
                kwargs['messages'].append({'role': 'assistant', 'content': 'verified'})
                return {'status': 'completed'}
        worker = AgentWorker(Client(), [{'role': 'system', 'content': 'fixture'}, {'role': 'user', 'content': 'inspect'}],
                             'fixture', session=session)
        worker.run()
        self.assertEqual([row['role'] for row in saved], ['user', 'assistant', 'tool', 'assistant'])
        self.assertEqual(worker._messages[-1]['content'], 'verified')

    def test_failed_persistence_retains_pending_tool_message(self):
        """部分落盘失败保留完整执行历史和待保存消息，避免重放工具。"""
        saved = []
        def persist(**message):
            """在工具结果落盘时模拟存储失败。"""
            if len(saved) == 2:
                raise OSError('disk unavailable')
            saved.append(message)
        session = SimpleNamespace(task_id='', handoff=None, input_budget=24000, append_message=persist)
        class Client:
            """先保存调用声明，再触发工具结果保存失败。"""
            def run_agent_loop(self, **kwargs):
                """执行失败由工作线程保留待保存消息。"""
                kwargs['messages'].append({'role': 'assistant', 'content': None, 'tool_calls': []})
                kwargs['messages'].append({'role': 'tool', 'tool_call_id': 'one', 'content': 'result'})
        worker = AgentWorker(Client(), [{'role': 'system', 'content': ''}, {'role': 'user', 'content': 'inspect'}],
                             'fixture', session=session)
        worker.run()
        self.assertEqual(worker._messages[-1]['role'], 'tool')
        self.assertEqual(worker.pending_messages[0]['content'], 'result')
        self.assertIn('disk unavailable', worker.persistence_error)

    def test_bridge_cancelled_queued_operation_never_runs(self):
        """后台请求停止后，即使稍后处理Qt事件也不能执行排队动作。"""
        from qt_ui.studio_bridge import QtStudioBridge
        window = StudioMainWindow(auto_diagnose=False)
        stop = threading.Event()
        called = []
        output = []
        thread = threading.Thread(target=lambda: output.append(window._qt_bridge.call(lambda: called.append(True), stop)))
        try:
            thread.start()
            stop.set()
            thread.join(1)
            self.app.processEvents()
            self.assertEqual(called, [])
            self.assertFalse(output[0]['success'])
        finally:
            thread.join(2)
            window.close()
            self.pump(lambda: window._close_ready)

    def test_native_sdw_job_returns_result_and_cleanup_evidence(self):
        """真实Windows子进程执行既有SDW计算并核验终态和进程回收。"""
        jobs = StudioJobs()
        with tempfile.TemporaryDirectory() as folder:
            settings = {'repo': str(APPLICATION.parents[2]), 'output': folder, 'timeout': 20}
            result = jobs.start('sdw', settings, {'ax': 0, 'ay': 0, 'bx': 3, 'by': 4, 'unit': 'mm'})
            self.assertTrue(result['success'])
            self.assertTrue(self.pump(lambda: not jobs.busy(), 25))
            status = jobs.status(result['job_id'])
            self.assertEqual(status['state'], 'completed', status)
            self.assertEqual(status['result']['distance'], 5)
            self.assertTrue(status['cleanup_succeeded'])
            self.assertTrue((Path(status['directory']) / 'qt-status.json').is_file())

    def test_job_isolation_and_invalid_operation(self):
        """任务归属与操作白名单在后台服务内验证。"""
        jobs = StudioJobs()
        self.assertFalse(jobs.start('arbitrary_command', {})['success'])
        jobs._jobs['fixture'] = {'repo': str(APPLICATION), 'state': 'completed'}
        self.assertFalse(jobs.status('fixture', expected_repo=str(APPLICATION.parent))['success'])
        self.assertFalse(jobs.cancel('fixture', expected_repo=str(APPLICATION.parent))['success'])

    def test_jobs_share_debug_mutual_exclusion(self):
        """统一服务在全部入口检查活动调试，源码调试同时检查工程作业。"""
        window = StudioMainWindow(auto_diagnose=False)
        try:
            with patch.object(window._debug_page, '_is_running', return_value=True):
                result = window._jobs.start('sync', window._settings)
                self.assertFalse(result['success'])
                registry = window._qt_bridge.registry(threading.Event())
                result = registry['studio_job']('start', 'sync')
                self.assertFalse(result['success'])
            with patch.object(window._jobs, 'busy', return_value=True), \
                    patch.object(window._debug_page, '_pick_asc_file') as picker:
                window._debug_page._job_busy = window._jobs.busy
                window._debug_page._start_debug_session()
                picker.assert_not_called()
        finally:
            window.close()
            self.pump(lambda: window._close_ready)

    def test_cleanup_tasks_keep_failure_visible_during_close(self):
        """关闭请求不会取消资源清理任务，也不会抑制清理失败。"""
        from qt_ui.workers import TaskWorker
        release = threading.Event()
        def cleanup():
            """模拟回收失败，验证取消请求之后仍返回真实故障。"""
            release.wait(2)
            raise RuntimeError('cleanup failed')
        worker = TaskWorker(cleanup, cancellable=False)
        errors = []
        worker.failed.connect(errors.append)
        worker.start()
        worker.request_stop()
        self.assertFalse(worker.stopped.is_set())
        release.set()
        self.assertTrue(self.pump(lambda: errors))
        self.assertIn('cleanup failed', errors[0])
        self.assertTrue(worker.wait(2000))
        self.app.processEvents()

    def test_pending_history_blocks_session_replacement(self):
        """保存失败期间切换或新建会话被阻止，待恢复消息保持原会话归属。"""
        with patch.object(AiAssistantPanel, '_init_store', return_value=None):
            panel = AiAssistantPanel()
        try:
            session = SimpleNamespace(session_id='original')
            panel._session = session
            panel._pending_save = [{'role': 'tool', 'content': 'pending'}]
            panel.start_new_session()
            panel._load_session('another')
            self.assertIs(panel._session, session)
        finally:
            panel.shutdown()
            panel.close()

    def test_slow_diagnose_closes_asynchronously(self):
        """慢工程诊断退出期间Qt仍处理定时器，完成后才销毁窗口。"""
        release = threading.Event()
        entered = threading.Event()
        def slow_diagnose(repo):
            """等待释放后模拟诊断失败，验证关闭过程中忽略旧结果。"""
            entered.set()
            release.wait(3)
            raise ValueError('fixture')
        window = StudioMainWindow(auto_diagnose=False)
        try:
            with patch('qt_ui.main_window.diagnose', slow_diagnose):
                window.refresh_diagnosis()
                self.assertTrue(entered.wait(1))
                started = time.monotonic()
                window.close()
                self.assertLess(time.monotonic() - started, .1)
                seen = []
                QTimer.singleShot(0, lambda: seen.append(True))
                self.assertTrue(self.pump(lambda: seen))
                self.assertFalse(window._close_ready)
                release.set()
                self.assertTrue(self.pump(lambda: window._close_ready))
        finally:
            release.set()
            window.close()
            self.pump(lambda: window._close_ready)

    def test_loopback_model_executes_real_read_tool(self):
        """本机HTTP服务验证真实流式协议到工程读取工具再返回模型的完整链。"""
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from relay_client import RelayClient
        requests = []
        class Handler(BaseHTTPRequestHandler):
            """只绑定回环地址的模型协议替身，不连接外部服务。"""
            def log_message(self, *args):
                """测试服务不输出请求头和凭据。"""
                return
            def do_POST(self):
                """首轮请求读取源码，收到工具结果后返回完成文本。"""
                request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                requests.append(request)
                if any(row.get('role') == 'tool' for row in request['messages']):
                    delta = {'content': '源码读取完成'}
                    reason = 'stop'
                else:
                    delta = {'tool_calls': [{'index': 0, 'id': 'read-one', 'type': 'function',
                        'function': {'name': 'read_file', 'arguments': json.dumps({
                            'path': 'src/tools_pages/sdw_calculator.py',
                            'start_line': 1, 'end_line': 45})}}]}
                    reason = 'tool_calls'
                body = ('data: ' + json.dumps({'choices': [{'delta': delta, 'finish_reason': None}]}) +
                        '\n\ndata: ' + json.dumps({'choices': [{'delta': {}, 'finish_reason': reason}]}) +
                        '\n\ndata: [DONE]\n\n').encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with patch('agent_tools._project_root', return_value=APPLICATION.parents[2]):
                client = RelayClient(f'http://127.0.0.1:{server.server_port}/v1', 'fixture-key')
                worker = AgentWorker(client, [{'role': 'system', 'content': 'fixture'},
                    {'role': 'user', 'content': 'read source'}], 'fixture')
                completed = []
                worker.completed.connect(completed.append)
                worker.start()
                self.assertTrue(self.pump(lambda: completed, 10))
                self.assertTrue(worker.wait(2000))
            self.assertEqual(len(requests), 2)
            tool = next(row for row in requests[-1]['messages'] if row.get('role') == 'tool')
            result = json.loads(tool['content'])
            self.assertTrue(result['success'], result)
            self.assertIn('calculate_sdw', result['content'])
            self.assertIn('源码读取完成', completed[0])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(2)

    def test_agent_repairs_scoped_file_and_verifies_on_disk(self):
        """通过真实工具循环在临时授权文件落盘修正，并执行六个边界断言。"""
        import hashlib
        import subprocess
        from types import SimpleNamespace
        from relay_client import RelayClient
        from tests.test_agent_write_scope import WriteScopeTests
        fixture = WriteScopeTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        broken = 'def clamp(x, low, high):\n    return min(low, max(x, high))\n'
        fixed = 'def clamp(x, low, high):\n    return min(high, max(x, low))\n'
        path = fixture.put('tools/example.py', broken)
        fixture.put('evidence/changes.json', json.dumps({'路径基准': 'repository', '文件': [
            {'路径': 'tools/example.py', 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}]}))
        verify = [sys.executable, '-I', '-B', '-c',
                  "import runpy,sys; f=runpy.run_path(sys.argv[1])['clamp']; "
                  "assert [f(x,0,10) for x in [-1,0,3,8,10,12]] == [0,0,3,8,10,10]", str(path)]
        self.assertNotEqual(subprocess.run(verify, capture_output=True).returncode, 0)
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        results = []
        class Model(BaseHTTPRequestHandler):
            """回环模型按顺序调用读取、写入工具，记录实际工具结果。"""
            def log_message(self, *args):
                """保持验收输出中没有请求头。"""
                return
            def do_POST(self):
                """逐轮返回符合流式协议的调用，不依赖外部源码传输。"""
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                history = [m for m in body['messages'] if m.get('role') == 'tool']
                index = len(history)
                if index < 2:
                    name = ('read_file', 'write_file')[index]
                    arguments = {'path': 'tools/example.py'}
                    if index:
                        arguments['content'] = fixed
                    delta = {'tool_calls': [{'index': 0, 'id': 'call'+str(index), 'type': 'function',
                        'function': {'name': name, 'arguments': json.dumps(arguments)}}]}
                    reason = 'tool_calls'
                else:
                    results.extend(history)
                    delta, reason = {'content': '修改完成'}, 'stop'
                data = ('data: ' + json.dumps({'choices': [{'delta': delta, 'finish_reason': None}]}) +
                        '\n\ndata: ' + json.dumps({'choices': [{'delta': {}, 'finish_reason': reason}]}) +
                        '\n\ndata: [DONE]\n\n').encode()
                self.send_response(200)
                self.send_header('Content-Type','text/event-stream')
                self.send_header('Content-Length',str(len(data)))
                self.end_headers()
                self.wfile.write(data)
        server = ThreadingHTTPServer(('127.0.0.1', 0), Model)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        session = SimpleNamespace(task_id=fixture.task_id, input_budget=32000, handoff=None,
                                  append_message=lambda **message: None)
        client = RelayClient(f'http://127.0.0.1:{server.server_port}/v1', 'fixture')
        worker = AgentWorker(client, [{'role':'user','content':'修复临时测试函数'}], 'fixture', session=session)
        try:
            with patch('project_context.workspace', return_value=fixture.root):
                worker.start()
                self.assertTrue(self.pump(lambda: worker.isFinished(), 12))
            self.assertEqual(path.read_text(encoding='utf-8'), fixed, str(results)[-1200:])
            self.assertEqual(subprocess.run(verify, capture_output=True).returncode, 0)
        finally:
            worker.request_stop()
            worker.wait(2000)
            server.shutdown()
            server.server_close()
            thread.join(2)

    def test_qt_recording_reuses_channel_safe_timeline(self):
        """Qt回放使用真实ASC与DBC，切总线后数值保持各通道真实含义。"""
        from tests.test_board_embedded import write_fixture, DBC
        from qt_ui.capture_panel import CapturePanel
        with tempfile.TemporaryDirectory() as folder:
            path = write_fixture(Path(folder) / 'recording.asc', multi=True)
            panel = CapturePanel({'repo': str(APPLICATION.parents[2]), 'dbc': str(DBC)})
            try:
                panel.load_recording(path)
                self.assertTrue(self.pump(lambda: panel._recording is not None))
                panel._show_time(.15)
                self.assertEqual(panel._latest[0x300]['decoded']['PDC_FML_Dis'], 60)
                panel._channels.setCurrentIndex(1)
                panel._show_time(.15)
                self.assertEqual(panel._latest[0x300]['decoded']['PDC_FML_Dis'], 42)
                panel._next_frame()
                self.assertEqual(panel._cursor, .2)
            finally:
                panel.reject()
                self.pump(lambda: not panel.busy())

    def test_qt_capture_reuses_readonly_udp_worker_and_closes(self):
        """本机ECU模拟器验证Qt只读采集、录制文件和协作退出。"""
        from tests.test_board_embedded import LoopbackEcu, write_a2l, DBC
        from qt_ui.capture_panel import CapturePanel
        with tempfile.TemporaryDirectory() as folder, LoopbackEcu() as ecu:
            root = Path(folder)
            a2l = write_a2l(root / 'fixture.a2l')
            settings = {'repo': str(APPLICATION.parents[2]), 'board_a2l': str(a2l), 'board_dbc': str(DBC),
                        'board_capture_dir': str(root / 'capture'), 'board_network': {
                            'local_ip': '127.0.0.1', 'local_port': 0,
                            'remote_ip': '127.0.0.1', 'remote_port': ecu.port}}
            panel = CapturePanel(settings)
            try:
                with patch('capture_binding.validate_capture', return_value=None):
                    panel.start_capture()
                    self.assertTrue(self.pump(lambda: panel._record.isEnabled()), panel._status.text())
                panel._record.setChecked(True)
                self.assertTrue(self.pump(lambda: panel._worker is not None and panel._worker.writer is not None), panel._status.text())
                self.assertTrue(self.pump(lambda: bool(panel._latest)))
                worker = panel._worker
                directory = worker.writer.session_dir
                panel.reject()
                self.assertTrue(self.pump(lambda: not panel.busy()))
                self.assertFalse(worker.is_alive())
                self.assertTrue((directory / 'capture_manifest.json').is_file())
                self.assertTrue(set(ecu.commands).issubset({0xFF, 0xF4}))
            finally:
                panel.reject()
                self.pump(lambda: not panel.busy())

    def test_file_attachment_is_parsed_and_persisted_before_request(self):
        """Qt附件复用原有有界文本解析与指纹保存，模型收到实际正文。"""
        from session_store import Session
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / 'fixture.txt'
            path.write_text('synthetic requirements and expected output', encoding='utf-8')
            with patch('session_store._sessions_dir', return_value=root):
                session = Session('00000000-0000-0000-0000-000000000001')
                session.save()
                class Client:
                    """读取展开后的附件内容并返回一次完成消息。"""
                    def run_agent_loop(inner, **kwargs):
                        """检查消息中包含正文并确保存储中只保存附件引用。"""
                        content = kwargs['messages'][-1]['content']
                        self.assertIsInstance(content, list)
                        self.assertIn('synthetic requirements', str(content))
                        kwargs['messages'].append({'role': 'assistant', 'content': 'read'})
                        return {'status': 'responded'}
                worker = AgentWorker(Client(), [{'role': 'system', 'content': 'fixture'},
                    {'role': 'user', 'content': 'inspect attachment'}], 'fixture', session=session, attachments=[path])
                failures = []
                worker.failed.connect(failures.append)
                worker.run()
                self.assertEqual(failures, [])
                self.assertEqual(session.messages[0]['attachments'][0]['name'], 'fixture.txt')
                self.assertEqual(session.messages[-1]['content'], 'read')

    def test_repeated_catalog_refresh_preserves_original_snapshot(self):
        """同工程在途刷新保留第一次原始断点快照，后台加载持续可取消。"""
        from qt_ui.debug_cockpit import DebugCockpitPage
        release = threading.Event()
        def load(repo):
            """模拟尚未完成的构建快照读取。"""
            release.wait(2)
            raise ValueError('fixture')
        page = DebugCockpitPage(APPLICATION)
        try:
            page._settings = {'repo': 'fixture-repo'}
            page._catalog = {'repo': 'fixture-repo'}
            page._breakpoints = [{'kind': 'function', 'function': 'tick'}]
            with patch('source_debugger.load_source_catalog', load):
                page.reload_catalog()
                page.reload_catalog()
                self.assertEqual(page._catalog_restore[1], [{'kind': 'function', 'function': 'tick'}])
                release.set()
                self.assertTrue(self.pump(lambda: page._catalog_task is None))
        finally:
            release.set()
            page.shutdown()
            page.close()


if __name__ == '__main__':
    unittest.main()
