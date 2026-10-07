"""AI循环续跑与富文本输出离线闭环测试；AI协作草稿，责任工程师待确认。

不调用真实模型，不读取真实会话或剪贴板；网络、工具及图像均为隔离夹具。
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_agent_continuation.py
import base64
import json
from pathlib import Path
import threading
import time
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

import relay_client
import session_store
import markdown_view
import tests.test_agent_workspace as fixtures


def tool_events(index=0, path=None, name='probe'):
    """构造一次已完成的离线工具调用流，显式提供终止事件。"""
    return iter([
        {'type': 'tool_start', 'index': 0, 'id': 'call-' + str(index), 'name': name},
        {'type': 'tool_args', 'index': 0, 'args': json.dumps({'path': path or str(index)})},
        {'type': 'tool_end', 'index': 0}, {'type': 'done'},
    ])


def reply(text='已给出结论'):
    """构造纯文本完成事件，不建立网络连接。"""
    return iter([{'type': 'content', 'text': text}, {'type': 'done'}])


class LoopTests(unittest.TestCase):
    """验证预算、停止、无进展、异常和总结；不能把任一暂停误记为完成。"""

    def setUp(self):
        """显式指定虚构端点和凭据，禁止继承真实用户配置。"""
        self.client = relay_client.RelayClient('https://offline.example.test/v1', 'fixture-test')

    def test_more_than_ten_rounds_reaches_reply(self):
        """有持续进展的任务跨越10轮后仍继续到模型回复，保留全部工具结果。"""
        messages, events = [{'role': 'user', 'content': '查问题'}], []
        steps = [tool_events(i) for i in range(12)] + [reply()]
        tool = Mock(return_value={'success': True, 'content': 'evidence'})
        with patch.object(self.client, 'stream_chat', side_effect=steps):
            result = self.client.run_agent_loop(messages, tool_registry={'probe': tool}, on_event=events.append)
        self.assertEqual(result['status'], 'responded')
        self.assertEqual(result['rounds'], 13)
        self.assertEqual(tool.call_count, 12)
        self.assertEqual(sum(m['role'] == 'tool' for m in messages), 12)
        self.assertEqual(messages[-1]['agent_run']['status'], 'responded')

    def test_budget_uses_one_toolless_summary_and_retains_unfinished_state(self):
        """预算耗尽补一次无工具总结，根因未找到必须保留，终态仍为暂停。"""
        messages = [{'role': 'user', 'content': '定位根因'}]
        with patch.object(self.client, 'stream_chat', side_effect=[
                tool_events(1), tool_events(2), reply('已读文件，但尚未找到根因，下一步检查输入链。')]) as stream:
            result = self.client.run_agent_loop(messages, max_rounds=2,
                                                tool_registry={'probe': Mock(return_value={'success': True})})
        self.assertEqual(result['status'], 'paused')
        self.assertEqual(result['reason'], 'budget')
        self.assertEqual(stream.call_count, 3)
        self.assertIsNone(stream.call_args.kwargs['tools'])
        self.assertIn('尚未找到根因', messages[-1]['content'])
        self.assertIn('尚未完成', messages[-1]['content'])
        self.assertIn('继续任务', messages[-1]['content'])

    def test_summary_failure_uses_local_evidence_without_retry(self):
        """总结网络失败不重试、不丢证据，仍保存可恢复的未完成报告。"""
        messages = []
        with patch.object(self.client, 'stream_chat', side_effect=[
                tool_events(), RuntimeError('offline network down')]) as stream:
            outcome = self.client.run_agent_loop(messages, max_rounds=1,
                                                 tool_registry={'probe': Mock(return_value={'success': False, 'error': 'missing'})})
        self.assertEqual(stream.call_count, 2)
        self.assertEqual(outcome['status'], 'paused')
        self.assertIn('missing', messages[-1]['content'])
        self.assertEqual(messages[-1]['agent_run']['reason'], 'budget')

    def test_repeated_same_calls_and_results_pause(self):
        """连续三轮调用和结果都相同才暂停，避免无限重复读取同一份证据。"""
        with patch.object(self.client, 'stream_chat', side_effect=[
                tool_events(1, 'same'), tool_events(2, 'same'), tool_events(3, 'same'), reply('应换调查路径。')]):
            result = self.client.run_agent_loop([], tool_registry={'probe': Mock(return_value={'success': True})})
        self.assertEqual(result['reason'], 'no_progress')
        self.assertEqual(result['rounds'], 3)

    def test_same_call_with_changed_result_keeps_progressing(self):
        """相同读取参数但结果持续变化不能误判为无进展。"""
        tool = Mock(side_effect=[{'success': True, 'version': i} for i in range(4)])
        with patch.object(self.client, 'stream_chat', side_effect=[
                *[tool_events(i, 'same') for i in range(4)], reply()]):
            result = self.client.run_agent_loop([], tool_registry={'probe': tool})
        self.assertEqual(result['status'], 'responded')
        self.assertEqual(tool.call_count, 4)

    def test_running_job_poll_does_not_trigger_repeat_guard(self):
        """运行中作业可跨多轮轮询并保持总预算。"""
        def poll_events(index):
            """构造离线Studio状态读取请求。"""
            return iter([{'type': 'tool_start', 'index': 0, 'id': str(index), 'name': 'studio_inspect'},
                         {'type': 'tool_args', 'index': 0, 'args': '{"page":"11"}'},
                         {'type': 'tool_end', 'index': 0}, {'type': 'done'}])
        tool = Mock(side_effect=[{'success': True, 'state': {'running': True}}] * 4 +
                                [{'success': True, 'state': {'running': False}}])
        with patch.object(self.client, 'stream_chat', side_effect=[*[poll_events(i) for i in range(5)], reply()]), \
             patch('relay_client.time.sleep') as wait:
            result = self.client.run_agent_loop([], tool_registry={'studio_inspect': tool}, max_rounds=10)
        self.assertEqual(result['status'], 'responded')
        self.assertEqual(tool.call_count, 5)
        self.assertEqual(wait.call_count, 4)

    def test_running_job_log_page_does_not_trigger_repeat_guard(self):
        """02页实际作业运行中连续轮询时继续等待。"""
        def poll(index):
            """构造02页状态检查调用。"""
            return iter([{'type': 'tool_start', 'index': 0, 'id': str(index), 'name': 'studio_inspect'},
                         {'type': 'tool_args', 'index': 0, 'args': '{"page":"02"}'},
                         {'type': 'tool_end', 'index': 0}, {'type': 'done'}])
        tool = Mock(side_effect=[{'success': True, 'state': {}, 'job_status': {'state': 'running'}}] * 4 +
                                [{'success': True, 'state': {}, 'job_status': {'state': 'done'}}])
        with patch.object(self.client, 'stream_chat', side_effect=[*[poll(i) for i in range(5)], reply()]), \
             patch('relay_client.time.sleep'):
            result = self.client.run_agent_loop([], tool_registry={'studio_inspect': tool}, max_rounds=10)
        self.assertEqual(result['status'], 'responded')
        self.assertEqual(tool.call_count, 5)

    def test_log_poll_waits_for_status_file_but_not_dead_process(self):
        """进程启动期间等待状态文件；进程退出后不因陈旧状态继续等待。"""
        def poll(index):
            """构造日志页检查请求。"""
            return iter([{'type': 'tool_start', 'index': 0, 'id': str(index), 'name': 'studio_inspect'},
                         {'type': 'tool_args', 'index': 0, 'args': '{"page":"02"}'},
                         {'type': 'tool_end', 'index': 0}, {'type': 'done'}])
        live = {'success': True, 'state': {'process_running': True}, 'job_status': None}
        dead = {'success': True, 'state': {'process_running': False}, 'job_status': {'state': 'running'}}
        tool = Mock(side_effect=[live] * 4 + [dead] * 3)
        with patch.object(self.client, 'stream_chat', side_effect=[*[poll(i) for i in range(7)], reply()]), \
             patch('relay_client.time.sleep') as wait:
            result = self.client.run_agent_loop([], tool_registry={'studio_inspect': tool}, max_rounds=10)
        self.assertEqual(result['reason'], 'no_progress')
        self.assertEqual(tool.call_count, 7)
        self.assertEqual(wait.call_count, 4)

    def test_running_comparison_result_does_not_trigger_repeat_guard(self):
        """03页差分结果接口仍在运行时不会被误判为重复停滞。"""
        def poll(index):
            """构造差分结果轮询。"""
            return iter([{'type': 'tool_start', 'index': 0, 'id': str(index), 'name': 'studio_operate'},
                         {'type': 'tool_args', 'index': 0, 'args': '{"page":"03","operation":"compare_result"}'},
                         {'type': 'tool_end', 'index': 0}, {'type': 'done'}])
        tool = Mock(side_effect=[{'success': True, 'comparison': {'status': 'running'}}] * 4 +
                                [{'success': True, 'comparison': {'status': 'completed'}}])
        with patch.object(self.client, 'stream_chat', side_effect=[*[poll(i) for i in range(5)], reply()]), \
             patch('relay_client.time.sleep'):
            result = self.client.run_agent_loop([], tool_registry={'studio_operate': tool}, max_rounds=10)
        self.assertEqual(result['status'], 'responded')
        self.assertEqual(tool.call_count, 5)

    def test_stop_prevents_all_requests_and_reports_unfinished(self):
        """已停止时不发新请求或总结请求，保存停止状态。"""
        stopped = threading.Event()
        stopped.set()
        messages = []
        with patch.object(self.client, 'stream_chat') as stream:
            outcome = self.client.run_agent_loop(messages, stop_flag=stopped)
        stream.assert_not_called()
        self.assertEqual(outcome['status'], 'stopped')
        self.assertIn('尚未完成', messages[-1]['content'])

    def test_request_failure_retains_prior_tool_evidence(self):
        """后续模型失败保留已执行工具及错误报告，不把任务视为完成。"""
        messages = []
        with patch.object(self.client, 'stream_chat', side_effect=[
                tool_events(), RuntimeError('connection reset')]):
            outcome = self.client.run_agent_loop(messages, tool_registry={'probe': Mock(return_value={'success': True})})
        self.assertEqual(outcome['status'], 'failed')
        self.assertEqual(sum(m['role'] == 'tool' for m in messages), 1)
        self.assertIn('connection reset', messages[-1]['content'])

    def test_empty_response_is_not_success(self):
        """只有done而没有文字或工具不能视为完成。"""
        messages = []
        with patch.object(self.client, 'stream_chat', return_value=iter([{'type': 'done'}])):
            outcome = self.client.run_agent_loop(messages)
        self.assertEqual(outcome['reason'], 'empty')
        self.assertEqual(outcome['status'], 'paused')

    def test_silent_stream_termination_is_failure(self):
        """流没有done时即使有文本也保存失败状态。"""
        with patch.object(self.client, 'stream_chat', return_value=iter([{'type': 'content', 'text': '半截'}])):
            outcome = self.client.run_agent_loop([])
        self.assertEqual(outcome['status'], 'failed')

    def test_invalid_write_result_is_recorded_without_losing_loop(self):
        """写入工具返回非法对象时保留失败证据并让模型解释，不丢失本轮结果。"""
        messages = []
        with patch.object(self.client, 'stream_chat', side_effect=[tool_events(name='write_file'), reply('写入未执行')]):
            outcome = self.client.run_agent_loop(messages, tool_registry={'write_file': Mock(return_value=None)})
        self.assertEqual(outcome['status'], 'responded')
        result = json.loads(next(m['content'] for m in messages if m['role'] == 'tool'))
        self.assertFalse(result['success'])
        self.assertIn('结构化', result['error'])

    def test_stop_during_write_check_prevents_disk_write(self):
        """低风险检查返回时用户已停止，不得继续执行实际文件写入。"""
        stopped = threading.Event()
        def checked(**kwargs):
            """模拟检查过程中发生停止，返回原本允许写入的结果。"""
            stopped.set()
            return {'success': True}
        with patch.object(self.client, 'stream_chat', side_effect=[tool_events(name='write_file')]), \
                patch('agent_tools.do_write_file') as write:
            outcome = self.client.run_agent_loop([], stop_flag=stopped, tool_registry={'write_file': checked})
        write.assert_not_called()
        self.assertEqual(outcome['status'], 'stopped')

    def test_write_exception_is_saved_as_tool_failure(self):
        """实际写入抛出异常时仍保存工具失败结果，后续模型可解释原因。"""
        messages = []
        with patch.object(self.client, 'stream_chat', side_effect=[tool_events(name='write_file'), reply('磁盘失败，尚未修复')]), \
                patch('agent_tools.do_write_file', side_effect=OSError('disk full')):
            self.client.run_agent_loop(messages, tool_registry={'write_file': Mock(return_value={'success': True})})
        result = json.loads(next(m['content'] for m in messages if m['role'] == 'tool'))
        self.assertFalse(result['success'])
        self.assertIn('disk full', result['error'])

    def test_budget_validation(self):
        """非法预算不触发网络请求。"""
        for value in (0, -1, 101, True, '30'):
            with patch.object(self.client, 'stream_chat') as stream, self.assertRaises(ValueError):
                self.client.run_agent_loop([], max_rounds=value)
            stream.assert_not_called()


class RichWorkspaceTests(unittest.TestCase):
    """真实Tk与隔离会话，验证继续按钮、Markdown、图片和图表生命周期。"""

    def setUp(self):
        """复用已隔离的UI夹具，不继承或重复执行旧测试方法。"""
        fixtures.WorkspaceGuiTests.setUp(self)

    def pump(self):
        """等待当前离线后台请求完成，超时明确失败。"""
        deadline = time.monotonic() + 5
        while self.page._streaming and time.monotonic() < deadline:
            self.root.update()
            time.sleep(.01)
        self.root.update()
        self.assertFalse(self.page._streaming)

    def test_pause_restart_continue_uses_existing_evidence(self):
        """预算暂停写入本地，页面重建后继续按钮恢复，续跑不重复执行旧工具。"""
        page = self.page
        client = relay_client.RelayClient('https://offline.example.test/v1', 'fixture-test')
        page._client = client
        page._round_budget.set('1')
        page._input_text.insert('1.0', '调查')
        tool = Mock(return_value={'success': True, 'content': '已有证据'})
        with patch.object(client, 'stream_chat', side_effect=[tool_events(), reply('根因未确定')]), \
                patch('ai_workspace_page.TOOL_REGISTRY', {'probe': tool}), \
                patch('ai_workspace_page._build_system_prompt', return_value='offline'):
            page._on_send()
            self.pump()
        session_id = page._session.session_id
        self.assertEqual(str(page._continue_btn.cget('state')), 'normal')
        self.assertIn('未完成', page._run_status.cget('text'))
        self.assertEqual(page._store.load_session(session_id).messages[-1]['agent_run']['status'], 'paused')
        page.destroy()
        from ai_workspace_page import AiWorkspacePage
        self.page = page = AiWorkspacePage(self.root)
        page._session_listbox.selection_set(0)
        page._on_session_select()
        self.assertEqual(str(page._continue_btn.cget('state')), 'normal')
        page._client = client
        with patch.object(client, 'stream_chat', return_value=reply('继续核对后的报告')), \
                patch('ai_workspace_page.TOOL_REGISTRY', {'probe': tool}), \
                patch('ai_workspace_page._build_system_prompt', return_value='offline'):
            page._continue_btn.invoke()
            self.pump()
        self.assertEqual(tool.call_count, 1)
        saved = page._store.load_session(session_id)
        self.assertEqual(sum(m['role'] == 'tool' for m in saved.messages), 1)
        self.assertEqual(saved.messages[-1]['agent_run']['status'], 'responded')
        self.assertIn('模型已回复', page._run_status.cget('text'))
        self.assertEqual(self.errors, [])

    def test_continue_does_not_overwrite_draft(self):
        """继续操作遇到草稿时保留原输入，不偷偷替换成续跑提示。"""
        page = self.page
        page._session = page._store.new_session()
        page._input_text.insert('1.0', '我的新约束')
        with patch.object(page, '_try_init_client') as init:
            page._on_continue()
        init.assert_not_called()
        self.assertIn('我的新约束', page._input_text.get('1.0', 'end'))

    def _click_tool_detail(self, occurrence=0):
        """通过真实鼠标事件打开结果链接，验证文字命中及Tk标签绑定。"""
        page = self.page
        page._first_config_prompted = True
        page.pack(fill='both', expand=True)
        self.root.geometry('1000x600')
        self.root.deiconify()
        self.root.update()
        index = page._chat_text.tag_ranges('tool-detail-link')[occurrence * 2]
        page._chat_text.see(index)
        self.root.update()
        box = page._chat_text.bbox(index)
        self.assertIsNotNone(box)
        x, y, width, height = box
        page._chat_text.event_generate('<Motion>', x=x + 2, y=y + height // 2)
        page._chat_text.event_generate('<Button-1>', x=x + 2, y=y + height // 2)
        self.root.update()
        dialog = page._tool_result_window
        self.assertIsNotNone(dialog)
        self.assertTrue(dialog.winfo_exists())
        detail = next(child for child in dialog.winfo_children() if isinstance(child, tk.Text))
        return dialog, detail

    def test_tool_result_detail_shows_success_failure_and_copies_snapshot(self):
        """成功/失败均可点击查看完整只读结果；缺失值不伪造，复制不接触真实剪贴板。"""
        page = self.page
        result = {'success': True, 'sample': {'vehicle.speed': {'value': None, 'status': 'missing'}},
                  'page': '03', 'time_ms': 40, 'note': '保留完整结果'}
        expected = json.dumps(result, ensure_ascii=False, indent=2)
        page._append_tool_result({'name': 'studio_operate', 'result': result})
        result['note'] = '后续对象变更不能改写已显示结果'
        dialog, detail = self._click_tool_detail()
        self.assertEqual(detail.get('1.0', 'end-1c'), expected)
        self.assertEqual(str(detail.cget('state')), 'disabled')
        detail.insert('1.0', '改写')
        self.assertEqual(detail.get('1.0', 'end-1c'), expected)
        buttons = next(child for child in dialog.winfo_children() if child.winfo_class() == 'TFrame')
        copy_button = next(child for child in buttons.winfo_children() if child.cget('text') == '复制结果')
        with patch.object(dialog, 'clipboard_clear') as clear, patch.object(dialog, 'clipboard_append') as copy:
            copy_button.invoke()
        clear.assert_called_once_with()
        copy.assert_called_once_with(expected)
        with patch.object(dialog, 'clipboard_clear', side_effect=tk.TclError('clipboard busy')), \
                patch('ai_workspace_page.messagebox.showerror') as error:
            copy_button.invoke()
        error.assert_called_once_with('复制失败', 'clipboard busy', parent=dialog)
        failure = {'success': False, 'error': '不支持该操作', 'supported_actions': ['seek', 'sample']}
        page._append_tool_result({'name': 'studio_operate', 'result': failure})
        replacement, detail = self._click_tool_detail(1)
        self.assertFalse(dialog.winfo_exists())
        self.assertEqual(json.loads(detail.get('1.0', 'end-1c')), failure)
        self.assertIn('不支持该操作', page._chat_text.get('1.0', 'end'))
        self.assertIn('studio_operate', replacement.title())
        self.assertEqual(self.errors, [])

    def test_tool_result_detail_survives_local_reload_and_session_switch_clears_it(self):
        """本地历史重载恢复详情；切换会话销毁旧窗口/索引，重复查看不累积聊天回调。"""
        page = self.page
        session = page._store.new_session()
        result = {'success': True, 'state': {'page': '01', 'status': 'idle'}, 'items': list(range(30))}
        session.messages = [
            {'role': 'user', 'content': '检查回灌状态'},
            {'role': 'assistant', 'content': '', 'tool_calls': [
                {'id': 'detail-one', 'type': 'function',
                 'function': {'name': 'studio_inspect', 'arguments': '{"page":"01"}'}}]},
            {'role': 'tool', 'tool_call_id': 'detail-one', 'content': json.dumps(result, ensure_ascii=False)},
            {'role': 'assistant', 'content': '当前空闲'},
        ]
        session.validate_history()
        session.save()
        saved_bytes = session.path.read_bytes()
        page._session = page._store.load_session(session.session_id)
        page._replay_history()
        original_callbacks = tuple(page._chat_text._tclCommands)
        dialog, detail = self._click_tool_detail()
        self.assertEqual(json.loads(detail.get('1.0', 'end-1c')), result)
        for _ in range(3):
            page._refresh_chat_view()
            self.assertFalse(dialog.winfo_exists())
            dialog, detail = self._click_tool_detail()
            self.assertEqual(json.loads(detail.get('1.0', 'end-1c')), result)
        self.assertEqual(tuple(page._chat_text._tclCommands), original_callbacks)
        other = page._store.new_session()
        other.append_message('user', '另一个会话')
        page._refresh_session_list()
        index = next(i for i, item in enumerate(page._session_items) if item.session_id == other.session_id)
        page._session_listbox.selection_clear(0, 'end')
        page._session_listbox.selection_set(index)
        page._on_session_select()
        self.assertEqual(page._session.session_id, other.session_id)
        self.assertFalse(dialog.winfo_exists())
        self.assertIsNone(page._tool_result_window)
        self.assertEqual(page._tool_result_details, {})
        self.assertFalse(page._chat_text.tag_ranges('tool-detail-link'))
        self.assertFalse(any(tag.startswith('tool-detail-item-') for tag in page._chat_text.tag_names()))
        self.assertEqual(session.path.read_bytes(), saved_bytes)
        self.assertEqual(self.errors, [])

    def test_markdown_preview_source_and_copy(self):
        """标题、粗体、表格、代码与链接可读；原文模式和复制保留Markdown。"""
        page = self.page
        session = page._store.new_session()
        text = '# 结论\n**证据充分**\n\n| 项 | 值 |\n|---|---|\n| 距离 | 517 |\n\n```python\nx = 1\n```\n[文档](https://example.test)\n'
        session.append_message('assistant', text)
        page._session = session
        page._replay_history()
        shown = page._chat_text.get('1.0', 'end')
        self.assertIn('结论', shown)
        self.assertNotIn('**证据充分**', shown)
        self.assertIn('距离\t517', shown)
        self.assertTrue(page._chat_text.tag_ranges('md_h1'))
        self.assertTrue(page._chat_text.tag_ranges('md_bold'))
        self.assertTrue(page._chat_text.tag_ranges('md_code'))
        page._view_mode.set('Markdown原文')
        page._refresh_chat_view()
        self.assertIn('**证据充分**', page._chat_text.get('1.0', 'end'))
        with patch.object(page, 'clipboard_clear'), patch.object(page, 'clipboard_append') as copy:
            page._copy_last_reply()
        copy.assert_called_once_with(text)

    def test_output_png_saved_as_attachment_and_preview_survives_reload(self):
        """模型data图片存为本地引用，JSONL不含base64，重载后可真正创建图片控件。"""
        page = self.page
        session = page._store.new_session()
        encoded = base64.b64encode(fixtures._tiny_png()).decode()
        messages = [{'role': 'assistant', 'content': '![结果图](data:image/png;base64,' + encoded + ')'}]
        page._store_generated_images(session, messages)
        session.messages.extend(messages)
        session.save()
        self.assertNotIn('base64,', session.path.read_text(encoding='utf-8'))
        self.assertIn('attachment:', session.messages[0]['content'])
        page._session = page._store.load_session(session.session_id)
        page._replay_history()
        self.assertIsNotNone(page._last_model_image.image)
        self.assertEqual(self.errors, [])

    def test_remote_image_is_not_fetched_until_user_click(self):
        """历史重放不自动访问远端图片地址。"""
        with patch('urllib.request.urlopen') as network:
            self.page._append_chat('assistant', '![远端图](https://example.test/image.png)')
        network.assert_not_called()
        self.assertEqual(self.page._rich_widgets[0].winfo_children()[-1].cget('text'), '加载图片')

    def test_local_image_escape_is_rejected(self):
        """模型给出的仓库外路径不能被预览器读取。"""
        with self.assertRaises(ValueError):
            self.page._local_model_image(str(Path(self.temp.name) / 'outside.png'))

    def test_mermaid_flowchart_renders_nodes_and_arrows(self):
        """常见流程图离线绘制为Canvas；边与节点确实存在，不只显示源码。"""
        self.page._append_chat('assistant', '```mermaid\nflowchart TD\nA[安装参数] --> B{是否齐全}\nB -->|是| C[生成草稿]\n```')
        canvas = self.page._last_diagram
        self.assertEqual(sum(canvas.type(item) == 'line' for item in canvas.find_all()), 2)
        self.assertIn('安装参数', [canvas.itemcget(i, 'text') for i in canvas.find_all() if canvas.type(i) == 'text'])

    def test_unsupported_mermaid_preserves_source(self):
        """不支持的图表类型明确展示源码，不能误画一个无关流程图。"""
        self.page._append_chat('assistant', '```mermaid\nsequenceDiagram\nA->>B: test\n```')
        self.assertIn('sequenceDiagram', self.page._chat_text.get('1.0', 'end'))
        self.assertIn('当前离线预览支持', self.page._chat_text.get('1.0', 'end'))

    def test_image_save_error_preserves_other_tool_messages(self):
        """图片附件写入失败仍保留工具与助手说明，不因一张图丢失整轮结果。"""
        page = self.page
        session = page._store.new_session()
        encoded = base64.b64encode(fixtures._tiny_png()).decode()
        messages = [{'role': 'tool', 'tool_call_id': 'one', 'content': '{"success":true}'},
                    {'role': 'assistant', 'content': '![图](data:image/png;base64,' + encoded + ')'}]
        with patch.object(session, 'store_image', side_effect=OSError('disk full')):
            page._store_generated_images(session, messages)
        self.assertEqual(messages[0]['content'], '{"success":true}')
        self.assertIn('图片保存失败', messages[1]['content'])


class OutputProtocolTests(unittest.TestCase):
    """只使用内存SSE响应验证图片内容格式，不调用真实服务。"""

    def test_responses_image_result_becomes_markdown(self):
        """Responses图片输出项被保留为可持久化/显示的Markdown图片。"""
        client = relay_client.RelayClient('https://offline.example.test/v1', 'fixture-test',
                                          relay_client.PROTOCOL_RESPONSES)
        encoded = base64.b64encode(fixtures._tiny_png()).decode()
        data = [{'type': 'response.output_item.done',
                 'item': {'type': 'image_generation_call', 'result': encoded, 'output_format': 'png'}},
                {'type': 'response.completed', 'response': {'status': 'completed'}}]
        connection = fixtures.RelayTests.response(self, [('data: ' + json.dumps(e) + '\n').encode() for e in data])
        with patch('relay_client.http.client.HTTPSConnection', return_value=connection):
            events = list(client.stream_chat([]))
        self.assertIn('data:image/png;base64,', events[0]['text'])
        self.assertEqual(events[-1]['type'], 'done')

    def test_chat_image_delta_becomes_markdown(self):
        """兼容中转站的Chat images增量格式，同时保留文字。"""
        client = relay_client.RelayClient('https://offline.example.test/v1', 'fixture-test')
        data = {'choices': [{'delta': {'content': '结果',
                'images': [{'image_url': {'url': 'https://example.test/image.png'}}]},
                             'finish_reason': 'stop'}]}
        connection = fixtures.RelayTests.response(self, [('data: ' + json.dumps(data) + '\n').encode(), b''])
        with patch('relay_client.http.client.HTTPSConnection', return_value=connection):
            events = list(client.stream_chat([]))
        self.assertTrue(any('![模型图片](https://example.test/image.png)' in e.get('text', '') for e in events))


if __name__ == '__main__':
    unittest.main()
