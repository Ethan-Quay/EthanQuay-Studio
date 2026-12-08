"""受限流程真实Tk入口与软件页面读取闭环；不请求模型或硬件。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_workflow_window.py
from pathlib import Path
import hashlib
import json
import threading
import time
import tkinter as tk
import unittest
from unittest.mock import patch

from ai_workspace_page import AiWorkspacePage
from tests.gui_support import TkTestCase, isolated_studio
import workflow_runner as wf


class WorkflowWindowTests(TkTestCase):
    """验证手动启动、持久化、报告与重开恢复。"""

    def _pump(self, root, condition, timeout=6):
        """驱动真实Tk主循环至条件成立，超时保留失败便于定位。"""
        deadline=time.monotonic()+timeout
        while not condition() and time.monotonic()<deadline:
            root.update()
            threading.Event().wait(.01)
        root.update()
        self.assertTrue(condition())

    def test_real_dialog_start_report_reopen_and_scope(self):
        """从00真实按钮打开窗口，项目绑定、结果展示、重开不会重新执行。"""
        with isolated_studio() as state:
            root=tk.Tk();root.withdraw()
            self.addCleanup(root.destroy)
            page=AiWorkspacePage(root)
            self.addCleanup(page.destroy)
            project=page._store.create_project('工程A')
            session=page._store.new_session(project_id=project['id'])
            page._session=session
            self.assertIsNone(page._project_id)  # 默认全部项目，执行仍属于当前会话项目。
            calls=[]
            service=page._get_workflow_service()
            service.registry_factory=lambda stop:{'studio_capabilities':lambda:{'success':True},
                'studio_inspect':lambda **kw:calls.append(kw['page']) or {'success':True,'page':kw['page'],'state':'not_loaded'}}
            dialog=page._show_workflow_window()
            self.assertIsNotNone(dialog)
            self.assertEqual(dialog.project_id,project['id'])
            dialog.start_button.invoke()
            self._pump(root,lambda:not service._active)
            dialog._refresh(schedule=False)
            self.assertEqual(len(calls),14, service._errors)
            self.assertEqual(calls,[f'{i:02d}' for i in range(1,15)])
            shown=dialog.detail.get('1.0','end')
            self.assertIn('passed',shown)
            self.assertIn('not_loaded',shown)
            rows=service.store.list_runs(project['id'])
            self.assertEqual(len(rows),1)
            self.assertEqual(rows[0]['status'],'passed',service._errors)
            self.assertEqual(rows[0]['session_id'],session.session_id)
            report=service.tool('report',run_id=rows[0]['id'],project_id=session.project_id)
            self.assertTrue(report['success'],report)
            self.assertIn('passed',report['markdown'])
            self.assertEqual(service.store.directory,Path(state)/'workflows')
            dialog.destroy()
            reopened=page._show_workflow_window()
            self.assertEqual(reopened.listing.size(),1)
            self.assertEqual(len(calls),14, service._errors)
            self.assertEqual(str(reopened.resume_button['state']),'disabled')
            reopened.destroy()

    def test_switch_project_rebinds_window_without_cancelling_old_run(self):
        """切换会话后查看新项目历史，后台旧项目仍可落盘完整证据。"""
        with isolated_studio():
            root = tk.Tk()
            root.withdraw()
            self.addCleanup(root.destroy)
            page = AiWorkspacePage(root)
            self.addCleanup(page.destroy)
            projects = [page._store.create_project(name) for name in ('项目甲', '项目乙')]
            sessions = [page._store.new_session(project_id=project['id']) for project in projects]
            service = page._get_workflow_service()
            entered, release = threading.Event(), threading.Event()

            def capabilities():
                """在旧项目工具执行中留出切换窗口的时机。"""
                entered.set()
                return {'success': release.wait(4)}

            service.registry_factory = lambda stop: {'studio_capabilities': capabilities,
                'studio_inspect': lambda **kwargs: {'success': True}}
            page._session = sessions[0]
            first = page._show_workflow_window()
            first.start_button.invoke()
            try:
                self.assertTrue(entered.wait(3))
                page._session = sessions[1]
                second = page._show_workflow_window()
                self.assertFalse(first.winfo_exists())
                self.assertIs(second.service, service)
                self.assertEqual((second.project_id, second.session_id), (projects[1]['id'], sessions[1].session_id))
                self.assertEqual(second.listing.size(), 0)
            finally:
                release.set()
                self._pump(root, lambda: not service._active)
            self.assertEqual(service.store.list_runs(projects[0]['id'])[0]['status'], 'passed')
            self.assertEqual(service.store.list_runs(projects[1]['id']), [])

    def test_all_fourteen_real_studio_pages_run_through_workflow(self):
        """真实Workbench桥接逐页落盘，报告包含实际页面状态而非伪造工具结果。"""
        from sim_app import Workbench
        with isolated_studio():
            app=Workbench(smoke=True)
            self.addCleanup(app.destroy)
            service=app.ai_workspace._get_workflow_service()
            result=service.tool('start',kind='studio_inspection')
            self.assertTrue(result['accepted'],result)
            self._pump(app,lambda:not service._active,timeout=20)
            record=service.store.load(result['id'])
            self.assertEqual(record['status'],'passed',service._errors)
            self.assertEqual(len(record['steps']),15)
            page10=next(step for step in record['steps'] if step['id']=='page_10')
            self.assertEqual(len(page10['result']['state']['probes']),12)
            page13=next(step for step in record['steps'] if step['id']=='page_13')
            self.assertEqual(page13['result']['state']['coordinates']['ax'],app.sdw_calculator.coordinates['ax'].get())

    def test_close_workspace_requests_stop_and_keeps_history(self):
        """关页停止后续步骤；正在执行的只读结果仍持久化供重开查看。"""
        with isolated_studio() as state:
            root=tk.Tk();root.withdraw()
            self.addCleanup(root.destroy)
            page=AiWorkspacePage(root)
            service=page._get_workflow_service()
            entered=threading.Event();release=threading.Event()
            def capabilities():
                """等待主线程关页后返回已读状态，验证后台保存不依赖Tk存活。"""
                entered.set();release.wait(5)
                return {'success':True}
            service.registry_factory=lambda stop:{'studio_capabilities':capabilities,
                'studio_inspect':lambda **kw:self.fail('closed workspace must not continue')}
            result=service.tool('start',kind='studio_inspection',pages=['03'])
            self._pump(root,entered.is_set)
            page.destroy();release.set()
            self._pump(root,lambda:not service._active)
            record=service.store.load(result['id'])
            self.assertEqual(record['status'],'cancelled')
            self.assertEqual(record['steps'][0]['status'],'passed')
            self.assertEqual(record['steps'][1]['status'],'pending')


    def _skill_window_fixture(self, state, history_session='session-old', history_task='TASK-OLD'):
        """建立两个只读Skill和真实窗口，批准记录仅存在于隔离测试目录。"""
        from workflow_window import WorkflowWindow
        public = Path(state) / 'repo' / 'Public Studio'
        rows = []
        for suffix in ('alpha', 'beta'):
            skill_id = 'public-' + suffix
            folder = public / 'skills' / skill_id
            folder.mkdir(parents=True)
            body = ('---\nname: ' + skill_id + '\ndescription: 测试\nversion: 1.0\n---\n仅测试\n').encode('utf-8')
            (folder / 'SKILL.md').write_bytes(body)
            manifest = {'schema': 1, 'skill_id': skill_id, 'version': '1.0', 'title': '测试' + suffix,
                        'inputs': {'page': {'type': 'string', 'label': '页面', 'required': True, 'enum': ['01', '03']},
                                   'limit': {'type': 'integer', 'label': '上限', 'required': False, 'default': 1, 'minimum': 1}},
                        'dependencies': [], 'steps': [
                            {'id': 'inspect', 'label': '读取页面', 'tool': 'studio_inspect',
                             'arguments': {'page': {'input': 'page'}, 'detail': 'summary'},
                             'expect': [{'path': ['success'], 'equals': True}]}]}
            raw = json.dumps(manifest, ensure_ascii=False).encode('utf-8')
            (folder / 'execution.json').write_bytes(raw)
            rows.append({'编号': 'SKILL-' + suffix.upper(), '类型': 'Skill',
                         '来源': 'skills/' + skill_id + '/SKILL.md', '版本': '1.0',
                         '执行准入': {'状态': '通过', '批准人': 'fixture', '批准依据': 'offline fixture',
                                      '批准SHA256': hashlib.sha256(body).hexdigest(),
                                      '批准执行SHA256': hashlib.sha256(raw).hexdigest(),
                                      '允许工具': ['studio_inspect']}})
        admission = public / 'docs/07_环境与接手/能力与依赖清单.json'
        admission.parent.mkdir(parents=True)
        admission.write_text(json.dumps({'版本': '1.0.0', '清单': rows}, ensure_ascii=False), encoding='utf-8')
        for task in ('TASK-OLD', 'TASK-NEW'):
            path = public / 'metadata/06_任务与交付' / (task + '.json')
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({'编号': task, '设计审核': {}}, ensure_ascii=False), encoding='utf-8')
        store = wf.WorkflowStore(Path(state) / 'workflows', public_root=public)
        calls = []
        service = wf.WorkflowService(store, lambda stop: {
            'studio_inspect': lambda **kw: calls.append(kw) or {'success': True},
            'studio_capabilities': lambda **kw: {'success': True}})
        old = store.create('skill', project_id='project-A', session_id=history_session,
                           task_id=history_task, skill_id='public-beta', skill_inputs={'page': '01'})
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        self.addCleanup(service.close)
        dialog = WorkflowWindow(root, service, 'project-A', 'session-new', 'TASK-NEW')
        self.addCleanup(dialog.destroy)
        return root, service, dialog, old, calls

    def test_skill_history_selection_controls_new_start(self):
        """选择B历史后启动创建B；打开和选择历史不执行任何工具。"""
        with isolated_studio() as state:
            root, service, dialog, old, calls = self._skill_window_fixture(state)
            dialog.select_skill('public-alpha')
            self.assertEqual(dialog._catalog[dialog.kind.current()]['skill_id'], 'public-alpha')
            dialog.listing.selection_set(dialog._ids.index(old['id']))
            dialog._select()
            self.assertEqual(dialog._catalog[dialog.kind.current()]['skill_id'], 'public-beta')
            self.assertEqual(calls, [])
            dialog._input_vars['page'].set('03')
            dialog.start_button.invoke()
            self._pump(root, lambda: not service._active)
            new = service.store.load(dialog._selected)
            self.assertNotEqual(new['id'], old['id'])
            self.assertEqual(new['plan']['inputs']['skill_id'], 'public-beta')
            self.assertEqual(new['task_id'], 'TASK-NEW')
            self.assertEqual(new['status'], 'passed', service._errors)
            self.assertEqual(calls, [{'page': '03', 'detail': 'summary'}])

    def test_polling_keeps_unsent_inputs_and_builtin_selection_clears_skill(self):
        """定时刷新保留未提交值，切换内置流程后不再携带Skill表单。"""
        with isolated_studio() as state:
            root, service, dialog, old, calls = self._skill_window_fixture(state)
            dialog._input_vars['page'].set('03')
            dialog._input_vars['limit'].set('7')
            for _ in range(3):
                dialog._refresh(schedule=False)
                dialog._select()
            self.assertEqual(dialog._collect_inputs(), {'page': '03', 'limit': 7})
            dialog.kind.current(next(i for i, row in enumerate(dialog._catalog) if row['kind'] == 'studio_inspection'))
            dialog._choose_kind()
            dialog._refresh(schedule=False)
            self.assertEqual(dialog._input_vars, {})
            self.assertEqual(dialog._selected, '')
            self.assertEqual(dialog._form_run_id, '')
            self.assertEqual(calls, [])

    def test_skill_input_and_postlaunch_errors_are_visible(self):
        """输入解析与启动后的读取错误均显示提示，不遗失为Tk回调异常。"""
        with isolated_studio() as state:
            root, service, dialog, old, calls = self._skill_window_fixture(state)
            dialog._input_vars['limit'].set('bad')
            with patch('workflow_window.messagebox.showerror') as shown:
                dialog.start_button.invoke()
                self.assertIn('输入类型或范围', shown.call_args.args[1])
            self.assertEqual(calls, [])
            dialog._input_vars['limit'].set('1')
            with patch.object(dialog, '_launch_from_click', return_value={'success': True, 'id': old['id']}), \
                 patch.object(dialog, '_prepare_record_inputs', side_effect=OSError('fixture input read failure')), \
                 patch('workflow_window.messagebox.showerror') as shown:
                dialog.start_button.invoke()
                self.assertIn('fixture input read failure', shown.call_args.args[1])
            self.assertEqual(calls, [])

    def test_gui_resume_retains_historical_session_and_task(self):
        """另一会话打开同项目历史，恢复沿用原会话和任务并补齐待输入项。"""
        with isolated_studio() as state:
            root, service, dialog, old, calls = self._skill_window_fixture(state)
            dialog._resume()
            self._pump(root, lambda: not service._active)
            record = service.store.load(old['id'])
            self.assertEqual(record['status'], 'passed', service._errors)
            self.assertEqual((record['session_id'], record['task_id']), ('session-old', 'TASK-OLD'))
            self.assertIn('TASK-OLD', dialog.input_frame['text'])
            self.assertEqual(len(calls), 1)

    def test_removed_skill_history_stays_readonly(self):
        """历史Skill从当前目录撤下仍可查看，但不能用历史快照启动新任务。"""
        with isolated_studio() as state:
            root, service, dialog, old, calls = self._skill_window_fixture(state)
            dialog._catalog[:] = [row for row in dialog._catalog if row.get('skill_id') != 'public-beta']
            dialog.kind.configure(values=[row['title'] for row in dialog._catalog])
            dialog._prepare_record_inputs()
            self.assertIn('仅历史', dialog.kind.get())
            self.assertEqual(str(dialog.start_button['state']), 'disabled')
            self.assertEqual(dialog._input_vars['page'].get(), '01')
            self.assertEqual(calls, [])



if __name__ == '__main__':
    unittest.main(verbosity=2)
