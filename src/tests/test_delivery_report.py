"""交付报告使用真实本地会话记录；验证脱敏、日期、未完成状态与本地导出。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_delivery_report.py
import json
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
import tkinter as tk
from tkinter import ttk
from unittest.mock import patch

import session_store
from delivery_report import daily_report, export_report, markdown_report, session_report


class DeliveryReportTests(unittest.TestCase):
    """以隔离会话目录验证会话交付报告与项目日报。"""

    def setUp(self):
        """建立仅供本测试读写的本地会话存储。"""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.state = root / 'state'
        self.stack = patch.object(session_store, 'state_dir', lambda: self.state)
        self.stack.start()
        self.addCleanup(self.stack.stop)
        self.stack_home = patch.object(session_store, 'home', lambda: root / 'legacy')
        self.stack_home.start()
        self.addCleanup(self.stack_home.stop)
        self.store = session_store.SessionStore()
        self.projects = {name: self.store.create_project(name)['id'] for name in ('vehicle-a', 'vehicle-b')}

    def _completed(self, project='vehicle-a', when='2026-11-20T12:30:00'):
        """构造带工具结果、服务端用量及真实终态的脱敏测试会话。"""
        session = self.store.new_session(task_id='TASK-TEST-REPORT', project_id=self.projects[project])
        session.append_message('user', 'private customer request', created_at=when,
                              context_manifest={'sha256': 'route-sha', 'route_ids': ['state']})
        call = {'id': 'call-1', 'type': 'function',
                'function': {'name': 'read_file', 'arguments': '{"path":"private.txt"}'}}
        session.append_message('assistant', None, tool_calls=[call], created_at=when)
        session.append_message('tool', '{"success":true,"content":"private tool output"}',
                               tool_call_id='call-1', created_at=when)
        session.append_message('assistant', '结论：结果需要工程师核验。', created_at=when,
            agent_run={'status': 'responded', 'reason': 'model_response', 'rounds': 2,
                       'max_rounds': 8, 'usage': {'requests': 2, 'usage_complete': True,
                       'known_input_tokens': 100, 'known_output_tokens': 20}})
        return session

    def test_session_report_keeps_outcome_evidence_without_private_tool_payloads(self):
        """报告展示回复、状态和结果指纹，不复制用户/工具原文、参数或附件。"""
        session = self._completed()
        report = session_report(session)
        encoded = json.dumps(report, ensure_ascii=False)
        rendered = markdown_report(report)
        self.assertEqual(report['status'], 'responded')
        self.assertFalse(report['business_verified'])
        self.assertEqual(report['runs'][0]['tools'][0]['outcome'], 'returned')
        self.assertEqual(report['runs'][0]['terminal_reason'], 'model_response')
        self.assertIn('结果需要工程师核验', rendered)
        self.assertIn('用量完整', rendered)
        for secret in ('private customer request', 'private tool output', 'private.txt'):
            self.assertNotIn(secret, encoded)
            self.assertNotIn(secret, rendered)

    def test_incomplete_tool_history_is_reported_invalid_and_not_replayed(self):
        """存在未配对工具调用时报告醒目标为历史不完整，不当作可继续成功。"""
        session = self.store.new_session(project_id=self.projects['vehicle-a'])
        session.append_message('user', 'inspect')
        session.append_message('assistant', None, tool_calls=[{'id': 'pending-1', 'function': {
            'name': 'read_file', 'arguments': '{}'}}])
        report = session_report(session)
        self.assertEqual(report['status'], 'invalid')
        self.assertFalse(report['execution_permission'])
        self.assertEqual(len(report['runs'][0]['pending_calls']), 1)
        self.assertIn('历史不完整', report['status_label'])

    def test_daily_report_filters_project_and_excludes_undated_legacy_runs(self):
        """日报按持久消息日期过滤项目，历史无时间戳时明确列缺口。"""
        self._completed(project='vehicle-a')
        self._completed(project='vehicle-b')
        old = self.store.new_session(project_id=self.projects['vehicle-a'])
        old.messages = [{'role': 'user', 'content': 'legacy'},
                        {'role': 'assistant', 'content': 'old answer',
                         'agent_run': {'status': 'responded', 'reason': 'model_response'}}]
        old.save()
        other = self._completed(project='vehicle-b')
        with patch('delivery_report.Session.load', wraps=session_store.Session.load) as load:
            report = daily_report(self.projects['vehicle-a'], '2026-11-20')
        loaded_paths = {Path(call.args[0]) for call in load.call_args_list}
        self.assertNotIn(other.path, loaded_paths)
        self.assertEqual(report['run_counts'], {'responded': 1})
        self.assertEqual(len(report['sessions']), 1)
        self.assertEqual(report['undated_runs'], 1)
        self.assertEqual(report['sessions'][0]['project_id'], self.projects['vehicle-a'])

    def test_export_is_explicit_and_stays_under_ignored_local_sessions(self):
        """导出生成完整JSON/Markdown于会话目录，不改历史原文件，也不外发。"""
        session = self._completed()
        before = session.path.read_bytes()
        report = session_report(session)
        self.assertFalse((session.path.parent / 'reports').exists())
        folder = export_report(report)
        self.assertEqual(folder.parent, session.path.parent / 'reports')
        exported = json.loads((folder / 'report.json').read_text(encoding='utf-8'))
        self.assertEqual(exported['snapshot_sha256'], report['snapshot_sha256'])
        self.assertEqual(exported['snapshot_sha256'], hashlib.sha256(before).hexdigest())
        self.assertTrue(exported['snapshot_persisted'])
        self.assertIn('结论：结果需要工程师核验。', (folder / 'report.md').read_text(encoding='utf-8'))
        self.assertEqual(session.path.read_bytes(), before)
        self.assertEqual(list(folder.iterdir()), [folder / 'report.json', folder / 'report.md'])

    def test_new_persisted_messages_get_utc_timestamps(self):
        """会话新消息自动写入UTC时间，为后续项目日报提供可核验日期。"""
        session = self.store.new_session(project_id=self.projects['vehicle-a'])
        message = session.append_message('user', 'dated')
        self.assertRegex(message['created_at'], r'^\d{4}-\d{2}-\d{2}T.*\+00:00$')
        restored = self.store.load_session(session.session_id)
        self.assertEqual(restored.messages[0]['created_at'], message['created_at'])


    def test_report_uses_saved_snapshot_and_does_not_export_unsaved_reply(self):
        """保存失败后的内存回复不能出现在交付证据或改变已保存记录指纹。"""
        session = self._completed()
        original = session_report(session)
        session.messages.append({'role': 'assistant', 'content': 'UNSAVED-REPLY',
                                 'agent_run': {'status': 'failed'}})
        session.task_id = 'TASK-UNSAVED'
        report = session_report(session)
        self.assertEqual(report, original)
        self.assertNotIn('UNSAVED-REPLY', markdown_report(report))

    def test_broken_tool_structures_remain_visible_without_crashing_report(self):
        """坏调用列表、标识和孤立结果仍可导出待核查报告，原始文件保持不变。"""
        malformed = [{'role': 'assistant', 'content': '', 'tool_calls': None},
                     {'role': 'assistant', 'content': '', 'tool_calls': [{'id': [], 'function': {}}]},
                     {'role': 'tool', 'content': '{}', 'tool_call_id': []}]
        for message in malformed:
            with self.subTest(message=message):
                session = self.store.new_session(project_id=self.projects['vehicle-a'])
                session.append_message('user', 'inspect')
                session.messages.append(message)
                session.save()
                before = session.path.read_bytes()
                report = session_report(session)
                self.assertEqual(report['status'], 'invalid')
                self.assertIn('历史', markdown_report(report))
                self.assertEqual(before, session.path.read_bytes())

    def test_reused_call_id_in_new_request_cannot_hide_old_pending_call(self):
        """跨请求重复标识不能用新结果消除上一请求未完成的调用。"""
        session = self.store.new_session(project_id=self.projects['vehicle-a'])
        call = {'id': 'same-id', 'function': {'name': 'inspect', 'arguments': '{}'}}
        session.append_message('user', 'first')
        session.append_message('assistant', None, tool_calls=[call])
        session.append_message('user', 'second')
        session.append_message('assistant', None, tool_calls=[call])
        session.append_message('tool', '{"success":true}', tool_call_id='same-id')
        report = session_report(session)
        self.assertEqual(report['status'], 'invalid')
        self.assertEqual(len(report['runs'][0]['pending_calls']), 1)
        self.assertEqual(len(report['runs'][1]['tools']), 1)

    def test_failed_tool_is_counted_consistently_in_session_and_daily_report(self):
        """模型回复后仍有失败工具时，会话与日报使用相同失败统计并保留模型终态。"""
        session = self._completed()
        session.messages[2]['content'] = '{"success":false}'
        session.save()
        report = session_report(session)
        daily = daily_report(self.projects['vehicle-a'], '2026-11-20')
        self.assertEqual(report['status'], 'failed')
        self.assertEqual(report['runs'][0]['model_status'], 'responded')
        self.assertEqual(daily['run_counts'], {'failed': 1})
        self.assertEqual(daily['sessions'][0]['status'], 'failed')

    def test_daily_includes_activity_after_request_start_even_without_terminal(self):
        """隔日仍在执行的请求按当日已记录的工具活动纳入日报。"""
        session = self.store.new_session(project_id=self.projects['vehicle-a'])
        session.append_message('user', 'start', created_at='2026-11-19T10:00:00')
        session.append_message('assistant', None, created_at='2026-11-20T10:00:00',
            tool_calls=[{'id': 'ongoing', 'function': {'name': 'inspect', 'arguments': '{}'}}])
        daily = daily_report(self.projects['vehicle-a'], '2026-11-20')
        self.assertEqual(len(daily['sessions']), 1)
        self.assertEqual(daily['sessions'][0]['status'], 'invalid')
        self.assertEqual(daily['run_counts'], {'invalid': 1})

    def test_export_failure_cleans_staging_and_keeps_existing_report(self):
        """导出发布失败不留下半目录，也不影响之前成功导出的本地报告。"""
        report = session_report(self._completed())
        existing = export_report(report)
        original = (existing / 'report.json').read_bytes()
        with patch('delivery_report.os.rename', side_effect=PermissionError('fixture denied')):
            with self.assertRaises(PermissionError):
                export_report(report)
        self.assertEqual((existing / 'report.json').read_bytes(), original)
        self.assertEqual(list(existing.parent.iterdir()), [existing])


    def test_task_reassociation_does_not_relabel_previous_request_evidence(self):
        """会话改关联任务后，旧请求保留当时的任务绑定，不能冒充新任务执行证据。"""
        session = self.store.new_session(task_id='TASK-FIRST')
        session.append_message('user', 'first', request={'task_id': 'TASK-FIRST'})
        session.append_message('assistant', 'first answer', agent_run={'status': 'responded'})
        session.task_id = 'TASK-SECOND'
        session.save()
        report = session_report(session)
        self.assertEqual(report['task_id'], 'TASK-SECOND')
        self.assertEqual(report['runs'][0]['task_id'], 'TASK-FIRST')
        text = markdown_report(report)
        self.assertIn('当前会话关联任务：TASK-SECOND', text)
        self.assertIn('请求任务绑定：TASK-FIRST', text)


class DeliveryReportGuiTests(unittest.TestCase):
    """真实Tk验证00页报告入口可打开并展示本地交付信息。"""

    def setUp(self):
        """创建隔离本机会话目录和隐藏的真实Studio工作区页面。"""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.state = root / 'state'
        self.stack = patch.object(session_store, 'state_dir', lambda: self.state)
        self.stack.start()
        self.addCleanup(self.stack.stop)
        self.stack_home = patch.object(session_store, 'home', lambda: root / 'legacy')
        self.stack_home.start()
        self.addCleanup(self.stack_home.stop)
        self.env = patch.dict(os.environ, {'EQ_RELAY_BASE_URL': '', 'EQ_RELAY_API_KEY': ''})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.update_idletasks()
        self.addCleanup(self.root.destroy)
        from ai_workspace_page import AiWorkspacePage
        self.page = AiWorkspacePage(self.root)
        self.addCleanup(self.page.destroy)

    def test_toolbar_opens_current_session_and_project_report(self):
        """工具栏入口展示会话最终回复和项目日报，未显式导出时不创建报告文件。"""
        project_id = self.page._store.create_project('vehicle-a')['id']
        session = self.page._store.new_session(task_id='TASK-UI-REPORT', project_id=project_id)
        session.append_message('user', 'inspect', created_at='2026-11-20T01:00:00+00:00')
        session.append_message('assistant', '本地结果待核验。', created_at='2026-11-20T01:00:05+00:00',
                               agent_run={'status': 'responded', 'reason': 'model_response'})
        self.page._session = session
        nested_buttons = []
        def visit(widget):
            """递归收集Tk测试窗中的控件以确认真实工具栏入口存在。"""
            for child in widget.winfo_children():
                if isinstance(child, ttk.Button) and child.cget('text') == '交付报告':
                    nested_buttons.append(child)
                visit(child)
        visit(self.page)
        self.assertTrue(nested_buttons)
        dialog = self.page._open_delivery_report('session')
        self.assertIsNotNone(dialog)
        self.root.update_idletasks()
        texts = []
        def collect_text(widget):
            """读取报告窗内真实Text控件的渲染内容。"""
            for child in widget.winfo_children():
                if isinstance(child, tk.Text):
                    texts.append(child.get('1.0', 'end'))
                collect_text(child)
        collect_text(dialog)
        self.assertTrue(any('本地结果待核验' in value for value in texts))
        dialog.destroy()
        daily = self.page._open_delivery_report('daily')
        self.assertIsNotNone(daily)
        self.assertFalse((session.path.parent / 'reports').exists())
        daily.destroy()


    def test_daily_scope_follows_project_filter_instead_of_previous_session(self):
        """切换项目筛选后，日报不能沿用之前会话的项目或串入其他项目。"""
        first = self.page._store.create_project('first-project')['id']
        second = self.page._store.create_project('second-project')['id']
        self.page._session = self.page._store.new_session(project_id=first)
        self.page._project_id = second
        with patch('delivery_report.daily_report', wraps=daily_report) as daily:
            dialog = self.page._open_delivery_report('daily')
        self.assertIsNotNone(dialog)
        daily.assert_called_once_with(second)
        dialog.destroy()

    def test_report_preview_and_source_toggle_preserve_markdown_for_copy(self):
        """报告默认渲染Markdown，并能切回可复制原文；不请求远端图片或链接。"""
        session = self.page._store.new_session()
        session.append_message('user', 'inspect')
        session.append_message('assistant', '**结果**需要核验。', agent_run={'status': 'responded'})
        self.page._session = session
        dialog = self.page._open_delivery_report('session')
        text = next(child for child in dialog.winfo_children() if isinstance(child, tk.Text))
        controls = next(child for child in dialog.winfo_children() if isinstance(child, ttk.Frame))
        selector = next(child for child in controls.winfo_children() if isinstance(child, ttk.Combobox))
        self.assertNotIn('**结果**', text.get('1.0', 'end'))
        self.assertTrue(text.tag_ranges('md_bold'))
        selector.set('Markdown原文')
        selector.event_generate('<<ComboboxSelected>>')
        self.root.update()
        self.assertIn('**结果**', text.get('1.0', 'end'))
        dialog.destroy()


if __name__ == '__main__':
    unittest.main(verbosity=2)
