"""上下文预算的保真、隔离、恢复、超额停止和真实界面验证。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_context_budget.py
import copy
import json
import unittest
from unittest.mock import Mock, patch

from context_budget import ContextAssembler, ContextLimitError, DEFAULT_INPUT_BUDGET, EVIDENCE_SCHEMA
from relay_client import RelayClient
from tests.test_agent_continuation import reply, tool_events
from tests import test_agent_workspace as fixtures
from tests.test_agent_relay_failures import connection_for


class ContextTests(unittest.TestCase):
    """用含关键纠正和长工具结果的对话检验预算行为。"""

    def history(self):
        """构造完整配对工具记录，保留目标、纠正及约束文字。"""
        return [{'role': 'system', 'content': '必须按A-B-C-D-E，禁止F-G-H。'},
                {'role': 'user', 'content': 'F3/F4指FLM/FRM，优先比较安装高度。'},
                {'role': 'assistant', 'content': '先核对高度和来源。', 'tool_calls': [
                    {'id': 'one', 'function': {'name': 'read_file', 'arguments': '{"path":"public.txt"}'}}]},
                {'role': 'tool', 'tool_call_id': 'one', 'content': json.dumps(
                    {'success': False, 'error': '还缺少实车证据', 'content': 'data' * 15000, 'tail': 'source-end'})},
                {'role': 'user', 'content': '继续按原路线，不能省掉D。'}]

    def test_constraints_pairing_and_original_bytes_preserved(self):
        """仅工具正文压缩，其余要求与调用配对逐字保留，原列表不修改。"""
        history = self.history()
        original = copy.deepcopy(history)
        assembler = ContextAssembler(4096)
        result = assembler.assemble(history, [EVIDENCE_SCHEMA])
        self.assertEqual(history, original)
        for index in (0, 1, 2, 4):
            self.assertEqual(result[index], history[index])
        self.assertEqual(result[3]['tool_call_id'], 'one')
        summary = json.loads(result[3]['content'])
        self.assertEqual(summary['state']['success'], False)
        self.assertEqual(summary['state']['error'], '还缺少实车证据')
        text, offset = '', 0
        while True:
            page = assembler.read(summary['reference'], offset, 4000)
            text += page['content']
            if page['next_offset'] is None:
                break
            offset = page['next_offset']
        self.assertEqual(text, original[3]['content'])
        self.assertTrue(assembler.report['within_budget'])

    def test_reference_isolation_and_page_validation(self):
        """其他请求实例不能读到本会话证据；错误分页返回明确失败。"""
        assembler = ContextAssembler(4096)
        result = assembler.assemble(self.history())
        reference = json.loads(result[3]['content'])['reference']
        self.assertFalse(ContextAssembler().read(reference)['success'])
        for offset, limit in ((-1, 1), (True, 20), (0, 5000), (0, False)):
            self.assertFalse(assembler.read(reference, offset, limit)['success'])

    def test_core_constraints_over_budget_stop_without_truncation(self):
        """关键要求即使过长也不被删减，预算失败前不发网络请求。"""
        history = [{'role': 'user', 'content': '关键约束' * 5000}]
        assembler = ContextAssembler(4096)
        with self.assertRaises(ContextLimitError):
            assembler.assemble(history)
        client = RelayClient('https://offline.example.test/v1', 'fixture')
        with patch.object(client, 'stream_chat') as request:
            outcome = client.run_agent_loop(history, context_assembler=assembler)
        request.assert_not_called()
        self.assertEqual(outcome['reason'], 'context_budget')
        self.assertEqual(outcome['status'], 'paused')
        self.assertEqual(history[0]['content'], '关键约束' * 5000)
        self.assertFalse(history[-1]['agent_run']['context']['within_budget'])

    def test_repeated_images_keep_first_and_explicit_reference(self):
        """相同图片只发送一次，重复位置保留明确指纹说明。"""
        image = {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,AAAA'}}
        history = [{'role': 'user', 'content': [image]}, {'role': 'user', 'content': [image]}]
        assembler = ContextAssembler(12000)
        result = assembler.assemble(history)
        self.assertEqual(result[0]['content'][0], image)
        self.assertIn('完全相同', result[1]['content'][0]['text'])
        self.assertEqual(assembler.report['image_count'], 1)
        self.assertEqual(assembler.report['duplicate_images_replaced'], 1)

    def test_each_loop_round_rechecks_new_tool_results(self):
        """本轮新增的大工具结果会在下一请求压缩且保存原始证据。"""
        client = RelayClient('https://offline.example.test/v1', 'fixture')
        assembler = ContextAssembler(4096)
        history = [{'role': 'user', 'content': '调用工具后回复'}]
        events = []
        with patch.object(client, 'stream_chat', side_effect=[tool_events(name='probe'), reply()]) as request:
            result = client.run_agent_loop(history, tool_registry={'probe': Mock(return_value={
                'success': True, 'content': 'x' * 60000})}, context_assembler=assembler, on_event=events.append)
        sent = request.call_args_list[-1].args[0]
        self.assertTrue(json.loads(next(m['content'] for m in sent if m['role'] == 'tool'))['context_compacted'])
        self.assertIn('x' * 60000, next(m['content'] for m in history if m['role'] == 'tool'))
        self.assertEqual(result['status'], 'responded')
        self.assertEqual(len([e for e in events if e['type'] == 'context_usage']), 2)

    def test_reference_survives_restart_with_identical_history(self):
        """相同会话历史重载后仍能生成相同证据引用，不能混入其他会话。"""
        first = ContextAssembler(4096)
        reference = json.loads(first.assemble(self.history())[3]['content'])['reference']
        second = ContextAssembler(4096)
        second.assemble(json.loads(json.dumps(self.history())))
        self.assertTrue(second.read(reference)['success'])


class FreshProjectContextTests(unittest.TestCase):
    """真实项目规则增长后，默认会话仍可发送业务请求和图片，不依赖精简夹具。"""

    def test_complete_project_context_and_image_fit_fresh_session(self):
        """完整必读、页面契约和工具定义均进入首轮；显式较低预算仍拒绝发送。"""
        from pathlib import Path
        from ai_workspace_page import _build_system_prompt
        from agent_tools import TOOL_SCHEMAS
        from context_router import prompt_context, route_context
        root = Path(__file__).resolve().parents[4]
        package = route_context('Studio 03变量/时间轴只读检查', root,
                                include_content=True, previous_routes=('studio_rules',))
        system = _build_system_prompt(routing=package)
        self.assertIn(prompt_context(package), system)
        messages = [{'role': 'system', 'content': system}, {'role': 'user', 'content': [
            {'type': 'text', 'text': '请读取03页当前记录，并解释图片中的状态。'},
            {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,fixture'}}]}]
        tools = [*TOOL_SCHEMAS, EVIDENCE_SCHEMA]
        assembler = ContextAssembler()
        self.assertEqual(assembler.assemble(messages, tools), messages)
        self.assertTrue(assembler.report['within_budget'])
        self.assertEqual(assembler.report['image_count'], 1)
        self.assertLess(assembler.report['estimated_input_tokens'], DEFAULT_INPUT_BUDGET * .8)
        with self.assertRaises(ContextLimitError):
            ContextAssembler(4096).assemble(messages, tools)


class UsageTests(unittest.TestCase):
    """核验服务端计量解析及多轮累计，计量缺失必须可见。"""

    def test_usage_parsed_from_both_protocols(self):
        """两种字段约定均从服务端事件读取，不使用本地估算冒充。"""
        cases = [('responses', [{'type': 'response.output_text.delta', 'delta': 'OK'},
                  {'type': 'response.completed', 'response': {'status': 'completed', 'usage': {
                      'input_tokens': 17, 'output_tokens': 3}}}]),
                 ('chat/completions', [{'choices': [{'delta': {'content': 'OK'}, 'finish_reason': 'stop'}]},
                  {'choices': [], 'usage': {'prompt_tokens': 17, 'completion_tokens': 3}}])]
        for protocol, events in cases:
            with self.subTest(protocol=protocol):
                client = RelayClient('https://offline.example.test/v1', 'fixture', protocol)
                with patch.object(client, '_new_connection', return_value=connection_for(events)):
                    result = client.run_agent_loop([])
                self.assertEqual(result['usage']['known_input_tokens'], 17)
                self.assertEqual(result['usage']['known_output_tokens'], 3)
                self.assertTrue(result['usage']['usage_complete'])
                self.assertIsNone(result['usage']['cost'])

    def test_usage_duplicate_event_does_not_double_count_and_missing_is_unknown(self):
        """一轮重复计量事件只取最后值；下一轮未提供时显示不完整。"""
        client = RelayClient('https://offline.example.test/v1', 'fixture')
        first = list(tool_events())
        usage = {'type': 'usage', 'input_tokens': 10, 'output_tokens': 5}
        first[-1:-1] = [usage, usage]
        with patch.object(client, 'stream_chat', side_effect=[iter(first), reply()]):
            result = client.run_agent_loop([], tool_registry={'probe': Mock(return_value={'success': True})})
        self.assertEqual(result['usage']['requests'], 2)
        self.assertEqual(result['usage']['usage_reports'], 1)
        self.assertEqual(result['usage']['known_input_tokens'], 10)
        self.assertFalse(result['usage']['usage_complete'])

    def test_summary_request_counted_and_budget_stop_sends_none(self):
        """额外总结也计请求；上下文拒绝发生在联网之前。"""
        client = RelayClient('https://offline.example.test/v1', 'fixture')
        with patch.object(client, 'stream_chat', side_effect=[tool_events(), reply('尚未完成')]):
            result = client.run_agent_loop([], max_rounds=1, tool_registry={'probe': Mock(return_value={'success': True})})
        self.assertEqual(result['usage']['requests'], 2)
        history = [{'role': 'system', 'content': '规则' * 30000}]
        with patch.object(client, 'stream_chat') as request:
            result = client.run_agent_loop(history, context_assembler=ContextAssembler(4096))
        request.assert_not_called()
        self.assertEqual(result['usage']['requests'], 0)


class ContextGuiTests(unittest.TestCase):
    """通过现有真实Tk夹具验证预算设置的持久化和错误恢复。"""
    setUp = fixtures.WorkspaceGuiTests.setUp

    def test_context_settings_persist_and_invalid_budget_preserves(self):
        """预算保存到本机会话；非法数值保持原预算及对话框。"""
        import tkinter as tk
        page = self.page
        dialog = page._open_context_settings()
        entry = next(w for w in dialog.winfo_children() if w.winfo_class() == 'TEntry')
        button = next(w for w in dialog.winfo_children() if w.winfo_class() == 'TButton')
        entry.delete(0, 'end'); entry.insert(0, '100')
        with patch('ai_workspace_page.messagebox.showerror') as error:
            button.invoke()
        error.assert_called_once()
        self.assertEqual(page._session.input_budget, DEFAULT_INPUT_BUDGET)
        entry.delete(0, 'end'); entry.insert(0, '12000'); button.invoke()
        restored = page._store.load_session(page._session.session_id)
        self.assertEqual(restored.input_budget, 12000)
        self.assertFalse(dialog.winfo_exists())
        self.assertEqual(self.errors, [])

    def test_checkpoint_survives_restart_and_does_not_grant_permissions(self):
        """重载仍获得相同执行检查点，任务变更后旧检查点不能继承。"""
        from ai_workspace_page import _build_system_prompt
        session = self.page._store.new_session()
        session.task_plan = 'A-B-C-D-E；禁止F-G-H'
        session.append_message('user', '先核对安装高度', request={'task_id': ''})
        session.append_message('assistant', None, tool_calls=[{
            'id': 'one', 'function': {'name': 'read_file', 'arguments': '{"path":"public.txt"}'}}])
        session.append_message('tool', '{"success":true,"content":"height"}', tool_call_id='one')
        session.append_message('assistant', '尚未验证D', agent_run={'status': 'paused', 'reason': 'budget'})
        checkpoint = session.checkpoint()
        self.assertFalse(checkpoint['execution_permission'])
        self.assertEqual(checkpoint['status'], 'paused')
        self.assertEqual(checkpoint['tools'][0]['tool'], 'read_file')
        restored = self.page._store.load_session(session.session_id)
        self.assertEqual(restored.checkpoint(), checkpoint)
        with patch('ai_workspace_page.get_repo_map', side_effect=ValueError('no map')):
            prompt = _build_system_prompt('', restored.task_plan, restored.checkpoint())
        self.assertIn('A-B-C-D-E；禁止F-G-H', prompt)
        self.assertIn(checkpoint['request_sha256'], prompt)
        restored.task_id = 'TASK-OTHER'
        self.assertEqual(restored.checkpoint()['status'], 'task_binding_changed')
        self.assertEqual(restored.checkpoint()['tools'], [])

    def test_budget_pause_persisted_and_ui_can_continue(self):
        """真实页面发送过长要求时不联网，终态和预算报告落盘并允许调整后继续。"""
        import time
        page = self.page
        page._client = RelayClient('https://offline.example.test/v1', 'fixture')
        page._session = page._store.new_session()
        page._session.input_budget = 4096
        page._input_text.insert('1.0', '重要要求\n' * 3000)
        with patch.object(page._client, 'stream_chat') as network, \
             patch('ai_workspace_page._build_system_prompt', return_value='rules'):
            page._on_send()
            deadline = time.monotonic() + 10
            while page._streaming and time.monotonic() < deadline:
                self.root.update()
                time.sleep(.01)
        network.assert_not_called()
        self.assertFalse(page._streaming)
        self.assertEqual(str(page._continue_btn['state']), 'normal')
        restored = page._store.load_session(page._session.session_id)
        outcome = restored.messages[-1]['agent_run']
        self.assertEqual(outcome['reason'], 'context_budget')
        self.assertFalse(outcome['context']['within_budget'])
        self.assertIn('上下文预算与详情', restored.messages[-1]['content'])

    def test_budget_save_failure_restores_original(self):
        """磁盘保存失败保留原预算和设置窗口，避免内存与磁盘不一致。"""
        page = self.page
        dialog = page._open_context_settings()
        entry = next(w for w in dialog.winfo_children() if w.winfo_class() == 'TEntry')
        button = next(w for w in dialog.winfo_children() if w.winfo_class() == 'TButton')
        entry.delete(0, 'end')
        entry.insert(0, '12000')
        with patch.object(page._session, 'save', side_effect=OSError('disk unavailable')), \
             patch('ai_workspace_page.messagebox.showerror') as error:
            button.invoke()
        error.assert_called_once()
        self.assertEqual(page._session.input_budget, DEFAULT_INPUT_BUDGET)
        self.assertTrue(dialog.winfo_exists())

    def test_malformed_checkpoint_blocks_send_and_preserves_draft(self):
        """损坏的函数对象明确阻止联网，输入草稿仍可编辑。"""
        page = self.page
        page._client = RelayClient('https://offline.example.test/v1', 'fixture')
        session = page._store.new_session()
        page._session = session
        session.append_message('user', 'old', request={'task_id': ''})
        session.append_message('assistant', None, tool_calls=[{'id': 'broken', 'function': None}])
        session.append_message('tool', '{}', tool_call_id='broken')
        page._input_text.insert('1.0', 'keep draft')
        with patch.object(page._client, 'stream_chat') as network:
            page._on_send()
        network.assert_not_called()
        self.assertIn('keep draft', page._input_text.get('1.0', 'end'))
        self.assertIn('工具函数结构无效', page._chat_text.get('1.0', 'end'))

    def test_gui_worker_evidence_read_and_metrics_survive_reload(self):
        """真实页面注册证据读取工具并完整落盘，重载后保留原文、计量和显示状态。"""
        import time
        page = self.page
        page._client = RelayClient('https://offline.example.test/v1', 'fixture')
        page._session = page._store.new_session()
        fixture = {'success': True, 'content': 'data' * 50000, 'tail': 'verified-tail'}
        raw = json.dumps(fixture, ensure_ascii=False)
        calls = []

        def stream(messages, **kwargs):
            """模型先读取长工具结果，再用本次上下文引用获取末尾证据。"""
            calls.append(messages)
            if len(calls) == 1:
                yield from tool_events(name='read_file', path='fixture.txt')
            elif len(calls) == 2:
                summary = json.loads(messages[-1]['content'])
                self.assertTrue(summary['context_compacted'])
                args = {'reference': summary['reference'], 'offset': len(raw) - 150, 'limit': 150}
                yield {'type': 'tool_start', 'index': 0, 'id': 'read-tail', 'name': 'read_tool_evidence'}
                yield {'type': 'tool_args', 'index': 0, 'args': json.dumps(args)}
                yield {'type': 'tool_end', 'index': 0}
                yield {'type': 'usage', 'input_tokens': 120, 'output_tokens': 12}
                yield {'type': 'done'}
            else:
                self.assertIn('verified-tail', messages[-1]['content'])
                yield {'type': 'usage', 'input_tokens': 150, 'output_tokens': 15}
                yield from reply('已按原始证据核对末尾')

        page._input_text.insert('1.0', '核对原始证据')
        with patch.object(page._client, 'stream_chat', side_effect=stream), \
             patch('workspace_permissions.tool_read_file', return_value=fixture), \
             patch.dict('ai_workspace_page.TOOL_REGISTRY', {'read_file': lambda **kwargs: fixture}), \
             patch('ai_workspace_page._build_system_prompt', return_value='rules'):
            page._on_send()
            deadline = time.monotonic() + 10
            while page._streaming and time.monotonic() < deadline:
                self.root.update()
                time.sleep(.01)
        self.assertFalse(page._streaming)
        self.assertEqual(len(calls), 3)
        restored = page._store.load_session(page._session.session_id)
        self.assertEqual(restored.messages[2]['content'], raw)
        self.assertEqual(restored.checkpoint()['tool_count'], 2)
        usage = restored.messages[-1]['agent_run']['usage']
        self.assertEqual(usage['requests'], 3)
        self.assertEqual(usage['known_input_tokens'], 270)
        self.assertFalse(usage['usage_complete'])
        page._session = restored
        page._restore_run_state()
        self.assertIn('压缩1条', page._context_status.cget('text'))
        self.assertIn('未完整提供', page._context_status.cget('text'))
        self.assertEqual(self.errors, [])


if __name__ == '__main__':
    unittest.main()
