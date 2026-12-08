"""手动规则与页面巡检的离线闭环；临时目录、真实Tk，不调用模型或硬件。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_manual_inspection.py
import hashlib
import json
from datetime import datetime, timedelta
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import tkinter as tk

import inspection_report as reports
import workflow_runner as wf
from workflow_window import WorkflowWindow
from tests.gui_support import TkTestCase


class ManualInspectionTests(TkTestCase):
    """验证手动准入、失败收集、停止恢复、重复启动、分组与原子日报。"""

    def setUp(self):
        """隔离本机流程目录及可观察工具调用。"""
        super().setUp()
        self.temp = tempfile.TemporaryDirectory(prefix='manual-inspection-')
        self.addCleanup(self.temp.cleanup)
        self.store = wf.WorkflowStore(Path(self.temp.name) / 'workflows')
        self.calls = []

    def registry(self, failures=()):
        """固定只读接口记录实际调用次序，可指定真实失败步骤。"""
        def invoke(key):
            """保留成功与失败，模拟原始工具输出中的敏感正文。"""
            self.calls.append(key)
            return {'success': key not in failures, 'error': 'RAW-PRIVATE-BODY' if key in failures else ''}
        return {'run_public_check': lambda **kw: invoke('project'),
                'studio_capabilities': lambda: invoke('capabilities'),
                'studio_inspect': lambda page, **kw: invoke('page_' + page)}

    def execute(self, failures=(), project='p1'):
        """同步执行固定巡检用于精确验证结果及落盘状态。"""
        record = self.store.create('manual_inspection', project_id=project)
        return wf.run_workflow(self.store, record['id'], self.registry(failures))

    def wait(self, service):
        """有限等待后台退出，不根据受理状态伪判定完成。"""
        end = time.monotonic() + 4
        while service._active and time.monotonic() < end:
            time.sleep(.01)
        self.assertIsNone(service._active)

    def test_full_plan_and_no_model_start_or_resume(self):
        """完整16步只读定义；模型不能新建或恢复手动巡检，也不产生新文件。"""
        service = wf.WorkflowService(self.store, lambda stop: self.registry())
        self.addCleanup(service.close)
        self.assertEqual(len(wf.definition('manual_inspection')['steps']), 16)
        denied = service.tool('start', kind='manual_inspection', project_id='p1')
        self.assertFalse(denied['success'])
        self.assertEqual(list(self.store.directory.glob('*.json')), [])
        record = self.store.create('manual_inspection', project_id='p1')
        before = self.store._path(record['id']).read_bytes()
        self.assertFalse(service.tool('resume', run_id=record['id'], project_id='p1')['success'])
        self.assertEqual(before, self.store._path(record['id']).read_bytes())
        result = service.launch(run_id=record['id'], project_id='p1', user_initiated=True)
        self.assertTrue(result['accepted'])
        self.wait(service)
        self.assertEqual(service.status(record['id'])['status'], 'passed')
        self.assertEqual(len(self.calls), 16)

    def test_failure_collects_remaining_checks_and_resume_retries_only_failures(self):
        """首步失败仍检查后续页面；恢复不重放成功步骤，最终必须真实全通过。"""
        record = self.execute(('project', 'page_03'))
        self.assertEqual(record['status'], 'failed')
        self.assertEqual(self.calls, ['project', 'capabilities'] + [f'page_{i:02d}' for i in range(1, 15)])
        self.calls.clear()
        final = wf.run_workflow(self.store, record['id'], self.registry())
        self.assertEqual(final['status'], 'passed')
        self.assertEqual(self.calls, ['project', 'page_03'])
        self.assertEqual([s['id'] for s in final['steps'] if s['attempts'] == 2], ['project', 'page_03'])

    def test_cancel_blocks_later_steps_and_click_resume_is_required(self):
        """停止后不执行新步骤，重建服务读取历史不启动，显式恢复才继续。"""
        stop = threading.Event()
        record = self.store.create('manual_inspection', project_id='p1')
        registry = self.registry()
        def project(**kw):
            """首步返回前模拟工程师停止。"""
            stop.set()
            return {'success': True}
        registry['run_public_check'] = project
        result = wf.run_workflow(self.store, record['id'], registry, stop)
        self.assertEqual(result['status'], 'cancelled')
        self.assertEqual(self.calls, [])
        service = wf.WorkflowService(self.store, lambda flag: self.registry())
        self.addCleanup(service.close)
        self.assertEqual(service.status(record['id'])['status'], 'cancelled')
        self.assertEqual(self.calls, [])
        service.launch(run_id=record['id'], project_id='p1', user_initiated=True)
        self.wait(service)
        self.assertEqual(self.calls, ['capabilities'] + [f'page_{i:02d}' for i in range(1, 15)])

    def test_repeated_click_does_not_create_second_running_record(self):
        """在制流程持锁时重复点击被拒绝，停止后没有迟到页面读取。"""
        entered, release = threading.Event(), threading.Event()
        def project(**kw):
            """阻塞只读首步以模拟用户重复点击与停止。"""
            entered.set()
            release.wait(4)
            return {'success': True}
        registry = self.registry()
        registry['run_public_check'] = project
        service = wf.WorkflowService(self.store, lambda stop: registry)
        self.addCleanup(service.close)
        try:
            result = service.launch('manual_inspection', user_initiated=True)
            self.assertTrue(entered.wait(3))
            with self.assertRaises(wf.WorkflowBusy):
                service.launch('manual_inspection', user_initiated=True)
            self.assertEqual(len(list(self.store.directory.glob('*.json'))), 1)
            service.cancel(result['id'])
        finally:
            release.set()
            self.wait(service)
        self.assertEqual(service.status(result['id'])['status'], 'cancelled')
        self.assertEqual(self.calls, [])

    def test_failed_early_check_keeps_run_active_until_remaining_checks_return(self):
        """早先失败不能提前发布终态，后续仍运行时停止按钮及资源锁保持有效。"""
        entered, release = threading.Event(), threading.Event()
        registry = self.registry(('project',))
        def capabilities():
            """在失败步骤后阻塞能力读取，暴露中间状态。"""
            entered.set()
            release.wait(4)
            return {'success': True}
        registry['studio_capabilities'] = capabilities
        service = wf.WorkflowService(self.store, lambda stop: registry)
        self.addCleanup(service.close)
        try:
            result = service.launch('manual_inspection', user_initiated=True)
            self.assertTrue(entered.wait(3))
            self.assertEqual(service.status(result['id'])['status'], 'running')
            service.cancel(result['id'])
        finally:
            release.set()
            self.wait(service)
        self.assertEqual(service.status(result['id'])['status'], 'cancelled')
        self.assertEqual(self.calls, ['project'])

    def test_daily_deduplicates_and_excludes_other_projects_and_raw_output(self):
        """同源失败合并证据，不带出其它项目、工具正文或任意执行授权。"""
        self.execute(('project',))
        self.execute(('project',))
        self.execute(('page_10',), project='other')
        report = reports.summarize(self.store.list_runs(), 'p1')
        self.assertEqual(len(report['runs']), 2)
        self.assertEqual(len(report['findings']), 1)
        self.assertEqual(report['findings'][0]['occurrences'], 2)
        self.assertEqual(report['lamp'], 'red')
        self.assertEqual(report['blink'], 'slow')
        self.assertFalse(report['business_verified'])
        self.assertEqual(report['model_calls'], 0)
        self.assertNotIn('RAW-PRIVATE-BODY', reports.markdown_report(report))
        self.execute()
        report = reports.summarize(self.store.list_runs(), 'p1')
        self.assertEqual(report['lamp'], 'green')
        self.assertFalse(report['findings'][0]['observed_in_latest'])

    def test_unknown_and_damaged_history_cannot_be_green(self):
        """未开始、缺日期、损坏及取消均不能冒充绿色通过。"""
        self.assertEqual(reports.summarize([], 'p1')['status'], 'not_started')
        record = self.execute()
        record['updated_at'] = 'unknown'
        report = reports.summarize([record], 'p1')
        self.assertEqual(report['lamp'], 'yellow')
        report = reports.summarize([dict(id='broken', status='corrupt', error='DO-NOT-EXPOSE')], 'p1')
        self.assertEqual((report['lamp'], report['blink']), ('red', 'fast'))
        self.assertNotIn('DO-NOT-EXPOSE', json.dumps(report))

    def test_old_partial_inspection_is_viewable_but_never_green_or_resumable(self):
        """旧局部报告保留；不能用旧记录或倒序页面冒充完全覆盖。"""
        for invalid in (['03'], [f'{i:02d}' for i in range(14, 0, -1)]):
            with self.subTest(pages=invalid), self.assertRaisesRegex(ValueError, '按顺序覆盖'):
                self.store.create('manual_inspection', invalid, project_id='p1')
        old = wf._build_plan('manual_inspection', ['03'])
        with patch.object(wf, 'definition', return_value=old):
            record = self.store.create('manual_inspection', project_id='p1')
        result = {'success': True}
        for step in record['steps']:
            step.update(status='passed', attempts=1, result=result, result_sha256=wf._digest(result))
        record['status'] = 'passed'
        self.store.save(record)
        parsed = self.store.load(record['id'])
        self.assertIn('仅供查看', wf.report_markdown(parsed))
        daily = reports.summarize(self.store.list_runs('p1'), 'p1')
        self.assertEqual((daily['status'], daily['lamp']), ('partial', 'yellow'))
        self.assertFalse(daily['runs'][0]['full_coverage'])
        service = wf.WorkflowService(self.store, lambda stop: self.registry())
        self.addCleanup(service.close)
        with self.assertRaisesRegex(ValueError, '旧巡检'):
            service.launch(run_id=record['id'], project_id='p1', user_initiated=True)
        self.assertFalse(self.calls)

    def test_stop_after_start_is_saved_never_invokes_tool(self):
        """开始落盘与工具调用间正好点击停止，恢复时仍能看到第一次原结果。"""
        original = self.execute(('project',))
        self.calls.clear()
        stop = threading.Event()
        before = original['steps'][0]
        save = self.store.save

        def save_and_cancel(record):
            """在重试开始步骤落盘后注入停止。"""
            save(record)
            if record['steps'][0]['status'] == 'running':
                stop.set()

        with patch.object(self.store, 'save', side_effect=save_and_cancel):
            stopped = wf.run_workflow(self.store, original['id'], self.registry(), stop)
        self.assertEqual(stopped['status'], 'cancelled')
        self.assertEqual(self.store.load(original['id'])['steps'][0], before)
        self.assertEqual(self.calls, [])

    def test_stop_while_failure_is_saved_retains_cancelled_terminal_state(self):
        """失败落盘期间停止后，终态仍为取消且失败证据留在本地。"""
        record = self.store.create('manual_inspection', project_id='p1')
        stop = threading.Event()
        save = self.store.save

        def save_and_cancel(current):
            """在失败证据第一次写入磁盘时触发停止。"""
            save(current)
            if current['steps'][0]['status'] == 'failed':
                stop.set()

        with patch.object(self.store, 'save', side_effect=save_and_cancel):
            result = wf.run_workflow(self.store, record['id'], self.registry(('project',)), stop)
        self.assertEqual(result['status'], 'cancelled')
        loaded = self.store.load(record['id'])
        self.assertEqual(loaded['status'], 'cancelled')
        self.assertEqual(loaded['steps'][0]['result']['error'], 'RAW-PRIVATE-BODY')
        self.assertEqual(self.calls, ['project'])

    def test_retry_archives_original_failure_and_daily_uses_failure_date(self):
        """同一流程成功后历史还可核验；跨日补跑不把旧失败算到当天。"""
        now = datetime.now().astimezone()
        earlier = now - timedelta(days=1)
        with patch.object(wf, '_now', return_value=earlier.isoformat()):
            old = self.execute(('page_03',))
        before = next(step for step in old['steps'] if step['id'] == 'page_03')
        with patch.object(wf, '_now', return_value=now.isoformat()):
            wf.run_workflow(self.store, old['id'], self.registry())
        parsed = self.store.load(old['id'])
        self.assertEqual(parsed['status'], 'passed')
        self.assertIn('RAW-PRIVATE-BODY', wf.report_markdown(parsed))
        historical = reports.summarize([parsed], 'p1', earlier.date().isoformat())
        self.assertEqual(historical['findings'][0]['evidence'][0]['result_sha256'], before['result_sha256'])
        self.assertEqual(historical['findings'][0]['evidence'][0]['attempt'], 1)
        self.assertNotIn('RAW-PRIVATE-BODY', reports.markdown_report(historical))
        self.assertEqual(reports.summarize([parsed], 'p1', now.date().isoformat())['findings'], [])
        today = self.execute(('page_03',))
        wf.run_workflow(self.store, today['id'], self.registry())
        daily = reports.summarize(self.store.list_runs('p1'), 'p1')
        self.assertEqual(daily['lamp'], 'green')
        self.assertEqual(daily['findings'][0]['occurrences'], 1)
        self.assertFalse(daily['findings'][0]['observed_in_latest'])

    def test_project_view_does_not_return_unattributed_record_id_or_body(self):
        """项目筛选不能把另一项目损坏记录的编号和报错交给当前视图。"""
        foreign = self.store.create('project_check', project_id='p2')
        path = self.store._path(foreign['id'])
        payload = json.loads(path.read_text(encoding='utf-8'))
        payload['plan']['inputs']['FOREIGN-SECRET'] = True
        path.write_text(json.dumps(payload), encoding='utf-8')
        current = self.store.list_runs(project_id='p1')
        self.assertEqual(current, [{'status': 'corrupt'}])
        report = reports.summarize(current, 'p1')
        self.assertEqual(report['gaps']['unreadable_records'], 1)
        for sensitive in (foreign['id'], 'FOREIGN-SECRET'):
            self.assertNotIn(sensitive, reports.markdown_report(report))

    def test_export_is_local_atomic_and_keeps_previous_report_after_failure(self):
        """本地JSON/Markdown同源发布；发布失败保留旧报告，无半成品目录。"""
        self.execute()
        report = reports.summarize(self.store.list_runs(), 'p1')
        target = reports.export_report(self.store.directory, report)
        before = {p.name: p.read_bytes() for p in target.iterdir()}
        self.assertEqual(json.loads(before['report.json'])['runs'], report['runs'])
        with patch('inspection_report.os.rename', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                reports.export_report(self.store.directory, report)
        self.assertEqual(before, {p.name: p.read_bytes() for p in target.iterdir()})
        self.assertEqual(list(target.parent.iterdir()), [target])

    def test_export_rejects_bad_date_and_report_does_not_clear_unfinished_findings(self):
        """非法日期不得影响输出路径，后续未检查不冒充问题消失。"""
        self.execute(('project',))
        record = self.store.create('manual_inspection', project_id='p1')
        report = reports.summarize(self.store.list_runs(), 'p1')
        self.assertIn('未完成检查', report['findings'][0]['observation'])
        self.assertEqual(report['lamp'], 'yellow')
        report['date'] = '../../escape'
        with self.assertRaises(ValueError):
            reports.export_report(self.store.directory, report)
        self.assertFalse((self.store.directory / 'reports').exists())

    def test_gui_requires_click_and_supports_daily_and_animation_off(self):
        """真实Tk入口初始不执行；点击后16步完成，灯色、日报、关闭动画可用。"""
        root = tk.Tk()
        root.withdraw()
        errors = []
        root.report_callback_exception = lambda *args: errors.append(str(args))
        service = wf.WorkflowService(self.store, lambda stop: self.registry())
        window = WorkflowWindow(root, service, project_id='p1')
        try:
            self.assertEqual(self.calls, [])
            window._start_inspection()
            self.wait(service)
            window._refresh(schedule=False)
            self.assertEqual(len(self.calls), 16)
            self.assertEqual(window._inspection_report['lamp'], 'green')
            window._show_daily()
            self.assertIn('本地巡检日报', window.detail.get('1.0', 'end'))
            window._toggle_animation()
            self.assertFalse(window._animation)
            self.assertEqual(str(window.inspection_lamp.cget('foreground')), '#16a34a')
            window._export_daily()
            self.assertTrue(list((self.store.directory / 'reports').glob('*/report.json')))
        finally:
            service.close()
            self.wait(service)
            window.destroy()
            root.destroy()
        self.assertEqual(errors, [])
