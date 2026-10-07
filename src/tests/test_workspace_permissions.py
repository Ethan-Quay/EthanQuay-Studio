"""隔离验证随机任务、会话授权、外部读取及真实Tk操作，不调用在线模型。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_workspace_permissions.py
import hashlib
import json
import os
from pathlib import Path
import queue
import subprocess
import threading
from types import SimpleNamespace
import unittest
import time
from unittest.mock import patch

import agent_tools as tools
import write_scope as scopes
import workspace_tasks as tasks
import workspace_permissions as permissions
import tests.test_agent_write_scope as scope_fixtures
import tests.test_agent_workspace as gui_fixtures
from ai_workspace_page import _AgentRun
from workspace_dialogs import ORCHESTRATION_GUIDES, PermissionDialog


class PermissionTests(unittest.TestCase):
    """使用临时工程验证实际读写及批准的生命周期。"""

    def setUp(self):
        """复用已有隔离夹具并补全宿主创建任务所需模板。"""
        fixture = scope_fixtures.WriteScopeTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.f = fixture
        self.state = permissions.SessionPermissions(fixture.root, 'session-one')
        self.run = SimpleNamespace(stop=threading.Event(), closed=threading.Event())
        self.answer = {'mode': 'write_project', 'paths': ['notes/example.txt', 'notes/new.txt'],
                       'reason': '修复已定位的问题', 'verification': '本机离线单测具备',
                       'critical': False, 'review_available': False}
        fixture.put('metadata/templates/任务与审核.json', json.dumps({
            '记录版本': 2, '协议版本': '1.0.0', '关键变更': False, '允许修改': [],
            '接口影响': [], '原值与新值及单位': [], '验证': [], '风险': [],
            '人工审核': {'状态': '待人工审核'}, '能力缺口': []}))
        fixture.put('docs/07_环境与接手/能力与依赖清单.json', json.dumps({'清单': [
            {'编号': 'SKILL-PUBLIC', '等级': '必需'}, {'编号': 'MCP-FILES', '等级': '必需'},
            {'编号': 'MCP-BUILD', '等级': '按任务必需'}, {'编号': 'MCP-REVIEW', '等级': '按任务必需'}]}))
        report = json.loads(fixture.startup.read_text(encoding='utf-8'))
        self.startup = patch.object(tasks, '_startup_report', return_value=report)
        self.startup.start()
        self.addCleanup(self.startup.stop)

    def approve(self):
        """模拟主线程窗口返回的真实批准数据。"""
        permissions.apply_approved_permissions(self.state, self.f.task_id, 'offline',
                                              self.run, self.answer, self.state.generation)

    def test_random_task_unique_and_readonly(self):
        """随机任务排他创建并保留待审核、调查与非空依赖。"""
        ids = [tasks.create_task(self.f.root, '调查偶发故障') for _ in range(2)]
        self.assertNotEqual(*ids)
        data = json.loads(tasks.task_path(self.f.root, ids[0]).read_text(encoding='utf-8'))
        self.assertEqual(data['实施状态'], '调查')
        self.assertFalse(data['正式代码接入'])
        self.assertEqual(data['人工审核']['状态'], '待人工审核')
        self.assertEqual(len(data['依赖检查']), 2)
        self.assertTrue(tasks.task_path(self.f.root, ids[0]).is_relative_to(self.f.root / '.public-studio' / 'tasks'))
        self.assertTrue((self.f.root / data['差异文件']).is_file())
        self.assertFalse((self.f.public / 'metadata/06_任务与交付' / (ids[0] + '.json')).exists())
        self.assertFalse((self.f.public / 'metadata/03_质量与测试/证据' / ids[0]).exists())
        with scopes.task_write_scope(self.f.root, ids[0], self.state):
            self.assertFalse(self.f.prepare('notes/example.txt', 'denied')['success'])

    def test_random_task_and_evidence_stay_under_git_ignored_state(self):
        """新建临时任务及启动/差异证据只落本机忽略目录，编号和记录契约完整。"""
        task_id = tasks.create_task(self.f.root, '临时调查，不进入git')
        record_path = tasks.task_path(self.f.root, task_id)
        record = json.loads(record_path.read_text(encoding='utf-8'))
        self.assertTrue(record_path.is_relative_to(self.f.root / '.public-studio/tasks'))
        self.assertEqual(record_path.name, 'task.json')
        self.assertEqual(record['编号'], task_id)
        self.assertTrue(record['启动报告'].startswith('.public-studio/tasks/' + task_id + '/evidence/'))
        self.assertTrue(record['差异文件'].startswith('.public-studio/tasks/' + task_id + '/evidence/'))
        self.assertTrue((self.f.root / record['启动报告']).is_file())
        self.assertTrue((self.f.root / record['差异文件']).is_file())
        self.assertFalse((self.f.public / 'metadata/06_任务与交付' / (task_id + '.json')).exists())
        from task_storage import task_artifact_path
        self.assertEqual(task_artifact_path(self.f.root, task_id, record['差异文件']).read_bytes(),
                         (self.f.root / record['差异文件']).read_bytes())

    def test_migrate_legacy_random_tasks_and_all_evidence_refs(self):
        """旧仓库任务与多批证据按原编号迁移，指纹保持，旧Git路径清空。"""
        import hashlib
        import task_storage
        task_id = tasks.create_task(self.f.root, '迁移历史临时任务')
        source = tasks.task_path(self.f.root, task_id)
        old_record = json.loads(source.read_text(encoding='utf-8'))
        # 模拟旧版创建位置，将新建fixture整体回放到仓库中的历史路径。
        legacy_task = self.f.public / 'metadata/06_任务与交付' / (task_id + '.json')
        legacy_task.parent.mkdir(parents=True, exist_ok=True)
        source.parent.mkdir(parents=True, exist_ok=True)
        legacy_start = self.f.root / old_record['启动报告']
        legacy_diff = self.f.root / old_record['差异文件']
        legacy_dir = self.f.public / 'metadata/03_质量与测试/证据' / task_id
        legacy_dir.mkdir(parents=True)
        (legacy_dir / 'startup.json').write_bytes(legacy_start.read_bytes())
        (legacy_dir / 'files.json').write_bytes(legacy_diff.read_bytes())
        old_record['启动报告'] = 'metadata/03_质量与测试/证据/' + task_id + '/startup.json'
        old_record['差异文件'] = 'metadata/03_质量与测试/证据/' + task_id + '/files.json'
        legacy_task.write_text(json.dumps(old_record, ensure_ascii=False), encoding='utf-8')
        source.unlink()
        import shutil
        shutil.rmtree(source.parent)
        result = task_storage.migrate_legacy_adhoc_tasks(self.f.root)
        self.assertEqual(result['migrated'], [task_id])
        migrated = tasks.task_path(self.f.root, task_id)
        record = json.loads(migrated.read_text(encoding='utf-8'))
        self.assertEqual(record['编号'], task_id)
        self.assertFalse(legacy_task.exists())
        self.assertFalse(legacy_dir.exists())
        for key in ('启动报告', '差异文件'):
            path = task_storage.task_artifact_path(self.f.root, task_id, record[key])
            self.assertTrue(path.is_file())
        self.assertEqual(hashlib.sha256(task_storage.task_artifact_path(self.f.root, task_id, record['差异文件']).read_bytes()).hexdigest(),
                         hashlib.sha256((migrated.parent / 'evidence' / task_id / 'files.json').read_bytes()).hexdigest())
        self.assertEqual(task_storage.migrate_legacy_adhoc_tasks(self.f.root)['count'], 0)

    def test_approve_write_across_turns_and_revoke(self):
        """批准生效后跨轮修改已有文件和新文件，撤销后拒绝。"""
        with scopes.task_write_scope(self.f.root, self.f.task_id, self.state):
            self.approve()
            self.assertTrue(self.f.prepare('notes/example.txt', 'round-one')['success'])
            self.assertTrue(tools.do_write_file('notes/example.txt', 'round-one')['success'])
        with scopes.task_write_scope(self.f.root, self.f.task_id, self.state):
            self.assertTrue(self.f.prepare('notes/example.txt', 'round-two')['success'])
            self.assertTrue(tools.do_write_file('notes/example.txt', 'round-two')['success'])
            self.assertTrue(tools.tool_write_file('notes/new.txt', 'created')['success'])
            self.assertTrue(tools.do_write_file('notes/new.txt', 'created')['success'])
        with scopes.task_write_scope(self.f.root, self.f.task_id, self.state):
            self.assertTrue(self.f.prepare('notes/new.txt', 'updated')['success'])
            self.assertTrue(tools.do_write_file('notes/new.txt', 'updated')['success'])
        self.assertEqual(self.f.target.read_text(), 'round-two')
        self.state.revoke()
        with scopes.task_write_scope(self.f.root, self.f.task_id, self.state):
            self.assertFalse(self.f.prepare('notes/example.txt', 'denied')['success'])

    def test_session_grant_does_not_cross_session_or_restart(self):
        """任务文件含会话标记时另一会话与无授权请求均拒绝。"""
        self.approve()
        other = permissions.SessionPermissions(self.f.root, 'session-two')
        for state in (other, None):
            with scopes.task_write_scope(self.f.root, self.f.task_id, state):
                self.assertFalse(self.f.prepare('notes/example.txt', 'denied')['success'])

    def test_changed_task_invalidates_grant(self):
        """授权后任务记录变化使写权限失效。"""
        self.approve()
        data = json.loads(self.f.task_path.read_text(encoding='utf-8'))
        data['目标'] = '工程师更新目标'
        self.f.task_path.write_text(json.dumps(data), encoding='utf-8')
        with scopes.task_write_scope(self.f.root, self.f.task_id, self.state):
            self.assertFalse(self.f.prepare('notes/example.txt', 'denied')['success'])

    def test_critical_and_missing_conditions_preserved(self):
        """申请不能降低关键标记或抹去已登记的验证缺口。"""
        self.f.task['关键变更'] = True
        self.f.save_task()
        with self.assertRaisesRegex(ValueError, '独立审查'):
            self.approve()
        self.answer['review_available'] = True
        self.approve()
        self.assertTrue(json.loads(self.f.task_path.read_text(encoding='utf-8'))['关键变更'])
        self.f.task['必要验证条件'][0]['状态'] = '缺失'
        self.f.save_task()
        with self.assertRaisesRegex(ValueError, '验证条件'):
            self.approve()

    def test_revocation_or_stop_during_preparation_does_not_activate(self):
        """长准备期间撤销或停止均阻断迟到批准。"""
        for event in ('revoke', 'stop', 'close'):
            with self.subTest(event=event):
                self.run.stop.clear()
                self.run.closed.clear()
                generation = self.state.generation
                def finish(*args, **kwargs):
                    """模拟准备期间到达取消信号。"""
                    if event == 'revoke':
                        self.state.revoke()
                    else:
                        getattr(self.run, 'closed' if event == 'close' else 'stop').set()
                    return 'a' * 64
                with patch.object(permissions, 'prepare_implementation', side_effect=finish):
                    with self.assertRaisesRegex(ValueError, '失效'):
                        permissions.apply_approved_permissions(self.state, self.f.task_id, 'offline',
                                                              self.run, self.answer, generation)
                self.assertFalse(self.state.task_id)

    def test_stopped_upgrade_preserves_previous_task_and_grant(self):
        """真实准备阶段停止升级时保留磁盘任务和旧授权。"""
        self.approve()
        previous = self.f.task_path.read_bytes()
        digest = self.state.task_digest
        def stopped_report(*args, **kwargs):
            """在真实准备流程完成探测时触发停止。"""
            self.run.stop.set()
            return json.loads(self.f.startup.read_text(encoding='utf-8'))
        with patch.object(tasks, '_startup_report', side_effect=stopped_report):
            with self.assertRaisesRegex(ValueError, '失效'):
                self.approve()
        self.assertEqual(self.f.task_path.read_bytes(), previous)
        self.assertEqual(self.state.task_digest, digest)
        self.run.stop.clear()
        with scopes.task_write_scope(self.f.root, self.f.task_id, self.state):
            self.assertTrue(self.f.prepare('notes/example.txt', 'still-approved')['success'])

    def test_external_read_approve_change_reapprove_revoke(self):
        """外部正文经批准读取，文件变化重新申请，撤销后拒绝。"""
        outside = self.f.root.parent / (self.f.root.name + '-external.txt')
        outside.write_text('第一行\n第二行', encoding='utf-8')
        self.addCleanup(outside.unlink, missing_ok=True)
        answer = dict(self.answer, mode='read_external', paths=[str(outside)])
        def approve(proposal):
            """模拟工程师批准统一窗口。"""
            return answer
        self.run.request_permissions = unittest.mock.Mock(side_effect=approve)
        registry = permissions.bind_permission_tools(self.state, '', 'offline', self.run)
        result = registry['read_file'](str(outside), 2, 2)
        self.assertEqual(result['content'], '第二行')
        registry['read_file'](str(outside))
        self.assertEqual(self.run.request_permissions.call_count, 1)
        outside.write_text('changed and expanded', encoding='utf-8')
        self.assertTrue(registry['read_file'](str(outside))['success'])
        self.assertEqual(self.run.request_permissions.call_count, 2)
        self.state.revoke()
        with self.assertRaises(ValueError):
            self.state.read_external(str(outside))
        other = permissions.SessionPermissions(self.f.root, 'other')
        with self.assertRaises(ValueError):
            other.read_external(str(outside))

    def test_external_denial_does_not_repeat_popup(self):
        """拒绝后同轮重复读取只返回拒绝。"""
        outside = self.f.root.parent / (self.f.root.name + '-denied.txt')
        outside.write_text('private', encoding='utf-8')
        self.addCleanup(outside.unlink, missing_ok=True)
        self.run.request_permissions = unittest.mock.Mock(return_value=None)
        registry = permissions.bind_permission_tools(self.state, '', 'offline', self.run)
        self.assertFalse(registry['read_file'](str(outside))['success'])
        self.assertFalse(registry['read_file'](str(outside))['success'])
        self.run.request_permissions.assert_called_once()

    def test_external_hardlink_and_directory_rejected(self):
        """外部目录、多硬链接与工程内文件不作为外部文件授权。"""
        outside = self.f.root.parent / (self.f.root.name + '-link.txt')
        os.link(self.f.target, outside)
        self.addCleanup(outside.unlink, missing_ok=True)
        for value in (str(outside), str(self.f.root.parent), str(self.f.target)):
            with self.subTest(path=value), self.assertRaises((ValueError, OSError)):
                permissions._external_file(self.f.root, value)

    def test_startup_timeout_is_actionable(self):
        """接手检查超时转换为界面可显示错误。"""
        self.startup.stop()
        self.f.put('tooling/cli/startup.py', '# fixture')
        with patch.object(tasks.subprocess, 'run', side_effect=subprocess.TimeoutExpired('startup', 60)):
            with self.assertRaisesRegex(ValueError, '接手检查执行失败'):
                tasks.create_task(self.f.root, '调查问题')


class PermissionGuiTests(unittest.TestCase):
    """真实Tk页面入口及统一弹窗交互回归。"""

    def setUp(self):
        """创建独立窗口和会话目录。"""
        self.f = gui_fixtures.WorkspaceGuiTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.page = self.f.page

    def _finish_creation(self):
        """泵送真实Tk事件，等待后台创建结果。"""
        deadline = time.monotonic() + 5
        while self.page._permission_busy is not None and time.monotonic() < deadline:
            self.f.root.update()
            time.sleep(0.01)
        self.assertIsNone(self.page._permission_busy)

    def test_random_task_creates_independent_persisted_session(self):
        """点击入口后关联新任务并保留原会话。"""
        old = self.page._store.new_session(task_id='TASK-OLD')
        old.save()
        self.page._session = old
        with patch('ai_workspace_page.simpledialog.askstring', return_value='调查随机问题'), \
             patch('ai_workspace_page.create_task', return_value='TASK-NEW'):
            self.page._new_random_task()
            self._finish_creation()
        self.assertEqual(self.page._session.task_id, 'TASK-NEW')
        self.assertNotEqual(self.page._session.session_id, old.session_id)
        self.assertTrue(self.page._session.path.is_file())
        self.assertIn('调查随机问题', self.page._input_text.get('1.0', 'end'))
        self.assertEqual(self.f.errors, [])

    def test_random_task_creation_keeps_gui_responsive(self):
        """创建任务等待探测时主线程仍处理界面事件。"""
        release = threading.Event()
        entered = threading.Event()
        responsive = []
        def create(*args, **kwargs):
            """用事件控制后台创建过程。"""
            entered.set()
            release.wait(3)
            return 'TASK-BACKGROUND'
        with patch('ai_workspace_page.simpledialog.askstring', return_value='后台调查'), \
             patch('ai_workspace_page.create_task', side_effect=create):
            try:
                self.page._new_random_task()
                self.assertTrue(entered.wait(1))
                self.page.after(0, lambda: responsive.append(True))
                self.f.root.update()
                self.assertEqual(responsive, [True])
                self.assertIsNotNone(self.page._permission_busy)
            finally:
                release.set()
                self._finish_creation()

    def test_random_task_failure_preserves_draft(self):
        """创建失败保留输入，并显示可恢复错误。"""
        self.page._input_text.insert('1.0', '原草稿')
        with patch('ai_workspace_page.simpledialog.askstring', return_value='调查问题'), \
             patch.object(self.page, '_discard_draft', return_value=True), \
             patch('ai_workspace_page.create_task', side_effect=ValueError('fixture failure')), \
             patch('ai_workspace_page.messagebox.showerror') as error:
            self.page._new_random_task()
            self._finish_creation()
        self.assertEqual(self.page._input_text.get('1.0', 'end-1c'), '原草稿')
        error.assert_called_once()

    def test_random_task_success_preserves_draft_added_while_waiting(self):
        """后台创建成功时保留等待期间新增的工程师草稿。"""
        release = threading.Event()
        entered = threading.Event()
        def create(*args, **kwargs):
            """阻塞后台任务创建，模拟工程师继续编辑输入区。"""
            entered.set()
            release.wait(3)
            return 'TASK-WAITING-DRAFT'
        with patch('ai_workspace_page.simpledialog.askstring', return_value='调查问题'), \
             patch('ai_workspace_page.create_task', side_effect=create):
            self.page._new_random_task()
            self.assertTrue(entered.wait(1))
            self.page._input_text.insert('end-1c', '等待期间新增线索')
            release.set()
            self._finish_creation()
        self.assertIn('等待期间新增线索', self.page._input_text.get('1.0', 'end-1c'))
        self.assertEqual(self.page._session.task_id, 'TASK-WAITING-DRAFT')
        self.assertEqual(self.f.errors, [])

    def test_orchestration_insertion_preserves_draft_and_opens_guide(self):
        """两类编排指令可填入且保留工程师原草稿。"""
        self.page._input_text.insert('1.0', '总目标')
        self.page._show_orchestration_guide()
        self.f.root.update()
        self.assertTrue(self.page._orchestration_window.winfo_exists())
        for _, _, command in ORCHESTRATION_GUIDES[:2]:
            self.page._insert_orchestration_command(command)
        text = self.page._input_text.get('1.0', 'end-1c')
        self.assertTrue(text.startswith('总目标'))
        self.assertIn('系统性任务编排', text)
        self.assertIn('request_permissions', text)
        self.assertEqual(self.f.errors, [])

    def test_shared_dialog_approves_external_mode(self):
        """真实模态窗口显示后批准，并返回文件与用途。"""
        def approve():
            """驱动真实窗口按钮回调。"""
            for window in self.page.winfo_children():
                if isinstance(window, PermissionDialog):
                    window.paths.insert('1.0', 'PUBLIC_ROOT/reference.txt')
                    window.reason.insert('1.0', '核对参考资料')
                    window.ok()
                    return
            self.page.after(20, approve)
        self.page.after(20, approve)
        dialog = PermissionDialog(self.page, {'task_id': ''})
        self.assertEqual(dialog.result['mode'], 'read_external')
        self.assertEqual(dialog.result['paths'], ['PUBLIC_ROOT/reference.txt'])
        self.assertEqual(self.f.errors, [])

    def test_stopped_request_never_opens_dialog(self):
        """已停止后台申请唤醒等待方且不出现窗口。"""
        run = _AgentRun(queue.Queue(), threading.Event())
        run.stop.set()
        question = {'done': threading.Event(), 'deadline': float('inf'), 'proposal': {}, 'answer': None}
        with patch('ai_workspace_page.PermissionDialog') as dialog:
            self.page._confirm_worker_permissions(run, question)
        dialog.assert_not_called()
        self.assertTrue(question['done'].is_set())


if __name__ == '__main__':
    unittest.main()
