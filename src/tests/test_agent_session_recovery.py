"""会话保存与关闭恢复离线验收；使用临时目录和真实Tk，不调用模型。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_agent_session_recovery.py
import threading
import time
import unittest
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock, patch

import relay_client
import session_store
from tests import test_agent_workspace as fixtures


class RecoveryTests(unittest.TestCase):
    """核验原文件保护、过期覆盖和不完整历史的安全边界。"""

    def setUp(self):
        """创建独立本地会话夹具。"""
        fixtures.SessionTests.setUp(self)

    def test_atomic_append_failure_retains_original(self):
        """替换失败时文件和内存不变，恢复磁盘后可再次追加。"""
        session = self.store.new_session()
        session.append_message('user', 'old')
        before = session.path.read_bytes()
        with patch('session_store.os.replace', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                session.append_message('assistant', 'new')
        self.assertEqual(session.path.read_bytes(), before)
        self.assertEqual(len(session.messages), 1)
        session.append_message('assistant', 'new')
        self.assertEqual(len(self.store.load_session(session.session_id).messages), 2)

    def test_stale_instance_cannot_overwrite_newer_history(self):
        """旧实例保存不得覆盖另一实例已落盘的新消息。"""
        session = self.store.new_session()
        session.append_message('user', 'old')
        stale = self.store.load_session(session.session_id)
        session.append_message('assistant', 'new')
        with self.assertRaisesRegex(ValueError, '更新|变化|冲突'):
            stale.save()
        self.assertEqual(self.store.load_session(session.session_id).messages[-1]['content'], 'new')

    def test_bad_row_visible_and_original_protected(self):
        """可查看好行，但坏行不得被静默清除或重新发送。"""
        session = self.store.new_session()
        session.append_message('user', 'old')
        with session.path.open('a', encoding='utf-8') as stream:
            stream.write('{bad\n')
        before = session.path.read_bytes()
        restored = self.store.load_session(session.session_id)
        self.assertTrue(restored.history_warnings)
        with self.assertRaises(ValueError):
            restored.to_openai_messages()
        with self.assertRaises(ValueError):
            restored.save()
        self.assertEqual(session.path.read_bytes(), before)

    def test_incomplete_or_duplicate_tool_graph_rejected(self):
        """未配对调用、孤立结果、重复结果不能再次发给模型。"""
        call = {'role': 'assistant', 'content': None, 'tool_calls': [{'id': 'one', 'function': {'name': 'probe', 'arguments': '{}'}}]}
        result = {'role': 'tool', 'content': '{}', 'tool_call_id': 'one'}
        for messages in ([call], [result], [call, result, result], [call, {'role': 'user', 'content': 'continue'}, result]):
            session = self.store.new_session()
            session.messages = list(messages)
            with self.assertRaises(ValueError):
                session.to_openai_messages()
        session.messages = [call, result, {'role': 'assistant', 'content': 'done'}]
        self.assertEqual(len(session.to_openai_messages()), 3)

    def test_abrupt_process_exit_keeps_call_evidence_and_blocks_replay(self):
        """真实子进程在副作用后突然退出，重开仅保留待核查调用，不能自动重放。"""
        script = '\n'.join([
            'import os, sys',
            'from pathlib import Path',
            'import tests, session_store',
            'from ai_workspace_page import _SavedMessages',
            'session_store.state_dir = lambda: Path(sys.argv[1])',
            'session_store.home = lambda: Path(sys.argv[1]) / "app"',
            'session = session_store.Session("crash-fixture")',
            'session.append_message("user", "once")',
            'messages = _SavedMessages([], lambda message: session.append_message(**message))',
            'messages.append({"role":"assistant", "content":None, "tool_calls":[{"id":"one", "function":{"name":"probe", "arguments":"{}"}}]})',
            '(Path(sys.argv[1]) / "side-effect.txt").write_text("done", encoding="utf-8")',
            'os._exit(17)',
        ])
        result = subprocess.run([sys.executable, '-X', 'utf8', '-B', '-c', script, str(self.folder / 'state')], cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 17, result.stderr)
        self.assertTrue((self.folder / 'state/side-effect.txt').is_file())
        restored = self.store.load_session('crash-fixture')
        self.assertEqual([m['role'] for m in restored.messages], ['user', 'assistant'])
        with self.assertRaisesRegex(ValueError, '待核查|未完成'):
            restored.to_openai_messages()


class RecoveryGuiTests(unittest.TestCase):
    """核验首次保存、关页、损坏历史及真实界面恢复。"""

    def setUp(self):
        """复用隔离窗口，不继承已有测试方法。"""
        fixtures.WorkspaceGuiTests.setUp(self)

    def pump(self):
        """主线程消费请求结果，超时明确失败。"""
        deadline = time.monotonic() + 5
        while self.page._streaming and time.monotonic() < deadline:
            self.root.update()
            time.sleep(.01)
        self.root.update()
        self.assertFalse(self.page._streaming)

    def test_first_save_failure_keeps_draft_and_retry_saves_once(self):
        """首次保存失败不清草稿；重试合并标题且不再二次保存。"""
        page = self.page
        page._client = Mock()
        page._input_text.insert('1.0', 'first')
        with patch('ai_workspace_page._build_system_prompt', return_value='offline'), patch.object(session_store.Session, 'save', side_effect=OSError('disk full')):
            page._on_send()
        self.assertFalse(page._streaming)
        self.assertEqual(page._input_text.get('1.0', 'end').strip(), 'first')
        page._client.run_agent_loop.assert_not_called()
        calls, original = [], session_store.Session.save

        def save(session):
            """计数不改变实际保存行为。"""
            calls.append(session.title)
            original(session)

        with patch('ai_workspace_page._build_system_prompt', return_value='offline'), patch.object(session_store.Session, 'save', save), patch('ai_workspace_page.threading.Thread'):
            page._on_send()
        self.assertEqual(calls, ['first'])

    def test_tool_saved_before_close_and_terminal_saved_after_close(self):
        """第二轮等待前已落盘工具结果，关页后的停止终态独立于UI保存。"""
        page = self.page
        client = relay_client.RelayClient('https://offline.example.test/v1', 'fixture-only')
        page._client = client
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()
        calls = []

        def stream(*args, **kwargs):
            """离线第一轮请求工具，下一轮等待关页。"""
            calls.append(1)
            if len(calls) == 1:
                yield {'type': 'tool_start', 'index': 0, 'id': 'one', 'name': 'probe'}
                yield {'type': 'tool_args', 'index': 0, 'args': '{}'}
                yield {'type': 'tool_end', 'index': 0}
                yield {'type': 'done'}
            else:
                entered.set()
                assert release.wait(4)
                yield {'type': 'content', 'text': 'late'}
                yield {'type': 'done'}

        tool, original = Mock(return_value={'success': True, 'content': 'evidence'}), page._stream_worker

        def worker(*args, **kwargs):
            """明确等待后台线程结束，避免测试目录提前被清理。"""
            try:
                original(*args, **kwargs)
            finally:
                finished.set()

        page._input_text.insert('1.0', 'once')
        with patch.object(client, 'stream_chat', side_effect=stream), patch.object(page, '_stream_worker', side_effect=worker), patch('ai_workspace_page.TOOL_REGISTRY', {'probe': tool}), patch('ai_workspace_page._build_system_prompt', return_value='offline'):
            try:
                page._on_send()
                self.assertTrue(entered.wait(4))
                sid = page._session.session_id
                self.assertEqual([m['role'] for m in page._store.load_session(sid).messages], ['user', 'assistant', 'tool'])
                page.destroy()
            finally:
                release.set()
                self.assertTrue(finished.wait(4))
                page._worker_thread.join(4)
                self.assertFalse(page._worker_thread.is_alive())
        restored = page._store.load_session(sid)
        self.assertEqual(sum(m['role'] == 'tool' for m in restored.messages), 1)
        self.assertEqual(restored.messages[-1]['agent_run']['status'], 'stopped')
        self.assertEqual(len(restored.to_openai_messages()), 4)
        tool.assert_called_once()
        from ai_workspace_page import AiWorkspacePage
        self.page = page = AiWorkspacePage(self.root)
        page._session_listbox.selection_set(0)
        page._on_session_select()
        self.assertIn('未完成', page._run_status.cget('text'))
        self.assertEqual(str(page._continue_btn.cget('state')), 'normal')
        page._client = client
        with patch.object(client, 'stream_chat', return_value=iter([{'type': 'content', 'text': 'resumed from evidence'}, {'type': 'done'}])), patch('ai_workspace_page._build_system_prompt', return_value='offline'):
            page._continue_btn.invoke()
            self.pump()
        tool.assert_called_once()
        saved = page._store.load_session(sid)
        self.assertEqual(sum(m['role'] == 'tool' for m in saved.messages), 1)
        self.assertEqual(saved.messages[-1]['agent_run']['status'], 'responded')

    def test_closed_page_is_released_on_main_thread_before_worker_returns(self):
        """网络仍等待时主线程能回收已关闭页面；后台只持有普通数据并保存停止终态。"""
        import gc
        import weakref
        from ai_workspace_page import AiWorkspacePage
        page, root = self.page, self.root
        client = relay_client.RelayClient('https://offline.example.test/v1', 'fixture-only')
        page._client = client
        entered, release = threading.Event(), threading.Event()
        def stream(*args, **kwargs):
            """模拟网络等待，只保留事件，不在生成器中捕获Tk对象。"""
            entered.set()
            if not release.wait(5):
                raise RuntimeError('fixture wait expired')
            yield {'type': 'done'}
        page._input_text.insert('1.0', 'close while pending')
        with patch.object(client, 'stream_chat', side_effect=stream), patch('ai_workspace_page._build_system_prompt', return_value='offline'):
            try:
                page._on_send()
                self.assertTrue(entered.wait(4))
                thread, store, sid = page._worker_thread, page._store, page._session.session_id
                reference = weakref.ref(page)
                page._post_ui(page._show_run_progress, {'round': 1})
                page.destroy()
                self.page = None
                del page
                gc.collect()
                self.assertIsNone(reference(), '后台运行上下文仍持有已经关闭的Tk页面')
            finally:
                release.set()
                thread.join(4)
                self.assertFalse(thread.is_alive())
        self.assertEqual(store.load_session(sid).messages[-1]['agent_run']['status'], 'stopped')
        self.page = AiWorkspacePage(root)

    def test_pending_settings_and_image_requests_do_not_retain_closed_page(self):
        """三类慢请求未结束时可回收已关闭页面，返回后不产生任何Tk回调。"""
        import contextlib
        import gc
        import io
        import tkinter.ttk as ttk
        import weakref
        from ai_workspace_page import AiWorkspacePage

        original_thread = threading.Thread
        for operation in ('models', 'connection', 'image'):
            with self.subTest(operation=operation):
                entered, release = threading.Event(), threading.Event()
                threads = []

                def slow(*_args, **_kwargs):
                    """模拟仍在等网络；不捕获页面、根窗口或控件。"""
                    entered.set()
                    release.wait(5)
                    if operation == 'models':
                        return ['late-model']
                    if operation == 'connection':
                        return iter([{'type': 'done'}])
                    return io.BytesIO(b'closed-page-image')

                def record_thread(*args, **kwargs):
                    """记录真实线程以确保夹具退出前全部结束。"""
                    thread = original_thread(*args, **kwargs)
                    threads.append(thread)
                    return thread

                page = self.page
                with contextlib.ExitStack() as stack:
                    stack.enter_context(patch('ai_workspace_page.threading.Thread', side_effect=record_thread))
                    if operation == 'models':
                        stack.enter_context(patch('ai_workspace_page.RelayClient.list_models', side_effect=slow))
                    elif operation == 'connection':
                        stack.enter_context(patch('ai_workspace_page.RelayClient.stream_chat', side_effect=slow))
                    else:
                        stack.enter_context(patch('urllib.request.urlopen', side_effect=slow))
                    try:
                        if operation == 'image':
                            frame = ttk.Frame(page)
                            button = ttk.Button(frame)
                            page._load_remote_image(frame, 'https://offline.example.test/image.png', button)
                            del frame, button
                        else:
                            page._open_model_settings()
                            page._config_url_var.set('https://offline.example.test/v1')
                            page._config_key_var.set('fixture-only')
                            page._config_model_var.set('offline-model')
                            if operation == 'models':
                                page._config_fetch_button.invoke()
                            else:
                                page._config_test_button.invoke()
                        self.assertTrue(entered.wait(4))
                        events = page._ui_events
                        reference = weakref.ref(page)
                        page.destroy()
                        self.page = None
                        del page
                        gc.collect()
                        self.assertIsNone(reference(), '慢请求持有已关闭的Tk页面')
                    finally:
                        release.set()
                        for thread in threads:
                            thread.join(4)
                            self.assertFalse(thread.is_alive())
                    self.assertTrue(events.empty(), '关页后的迟到请求仍投递了界面回调')
                self.page = AiWorkspacePage(self.root)
        self.assertEqual(self.errors, [])

    def test_bad_history_blocks_send_and_keeps_draft(self):
        """损坏历史保持可读但不追加新用户消息、不调用模型。"""
        page = self.page
        session = page._store.new_session()
        session.append_message('user', 'old')
        with session.path.open('a', encoding='utf-8') as stream:
            stream.write('{bad\n')
        before = session.path.read_bytes()
        page._session = page._store.load_session(session.session_id)
        page._client = Mock()
        page._input_text.insert('1.0', 'draft')
        with patch('ai_workspace_page._build_system_prompt', return_value='offline'):
            page._on_send()
        self.assertEqual(page._input_text.get('1.0', 'end').strip(), 'draft')
        self.assertEqual(session.path.read_bytes(), before)
        page._client.run_agent_loop.assert_not_called()

    def test_failed_tool_result_save_can_retry_without_reexecuting_tool(self):
        """工具结果保存失败即停，界面只重试保存且不切换会话或重新执行工具。"""
        page = self.page
        client = relay_client.RelayClient('https://offline.example.test/v1', 'fixture-only')
        page._client = client
        original = session_store.Session.append_message

        def append(session, role, content, **extra):
            """模拟结果已生成但磁盘不可写，不影响此前调用证据。"""
            if role == 'tool':
                raise OSError('disk full after tool')
            return original(session, role, content, **extra)

        events = [
            {'type': 'tool_start', 'index': 0, 'id': 'one', 'name': 'probe'},
            {'type': 'tool_args', 'index': 0, 'args': '{}'},
            {'type': 'tool_end', 'index': 0}, {'type': 'done'},
        ]
        tool = Mock(return_value={'success': True, 'value': 42})
        page._input_text.insert('1.0', 'once')
        with patch.object(client, 'stream_chat', return_value=iter(events)) as stream, patch.object(session_store.Session, 'append_message', append), patch('ai_workspace_page.TOOL_REGISTRY', {'probe': tool}), patch('ai_workspace_page._build_system_prompt', return_value='offline'):
            page._on_send()
            self.pump()
        stream.assert_called_once()
        tool.assert_called_once()
        sid = page._session.session_id
        saved = page._store.load_session(sid)
        self.assertEqual([m['role'] for m in saved.messages], ['user', 'assistant'])
        with self.assertRaises(ValueError):
            saved.to_openai_messages()
        self.assertEqual(page._send_btn.cget('text'), '重试保存')
        with patch('ai_workspace_page.simpledialog.askstring') as ask:
            page._new_session()
        ask.assert_not_called()
        page._input_text.insert('1.0', 'unsent draft')
        with patch.object(client, 'run_agent_loop') as network:
            page._send_btn.invoke()
        network.assert_not_called()
        self.assertIsNone(page._pending_save)
        self.assertEqual(page._input_text.get('1.0', 'end').strip(), 'unsent draft')
        saved = page._store.load_session(sid)
        self.assertEqual([m['role'] for m in saved.messages], ['user', 'assistant', 'tool'])
        self.assertEqual(page._send_btn.cget('text'), '发送')
        self.assertEqual(self.errors, [])

    def test_call_save_failure_prevents_tool_execution(self):
        """工具调用证据不能保存时，工具本体不执行，也不继续请求模型。"""
        page = self.page
        client = relay_client.RelayClient('https://offline.example.test/v1', 'fixture-only')
        page._client = client
        original = session_store.Session.append_message

        def append(session, role, content, **extra):
            """仅在工具调用写入之前模拟磁盘故障。"""
            if extra.get('tool_calls'):
                raise OSError('call not saved')
            return original(session, role, content, **extra)

        events = [
            {'type': 'tool_start', 'index': 0, 'id': 'one', 'name': 'probe'},
            {'type': 'tool_args', 'index': 0, 'args': '{}'},
            {'type': 'tool_end', 'index': 0}, {'type': 'done'},
        ]
        tool = Mock()
        page._input_text.insert('1.0', 'once')
        with patch.object(client, 'stream_chat', return_value=iter(events)) as stream, patch.object(session_store.Session, 'append_message', append), patch('ai_workspace_page.TOOL_REGISTRY', {'probe': tool}), patch('ai_workspace_page._build_system_prompt', return_value='offline'):
            page._on_send()
            self.pump()
        tool.assert_not_called()
        stream.assert_called_once()
        self.assertEqual(page._send_btn.cget('text'), '重试保存')
        self.assertEqual(len(page._session.messages), 1)
