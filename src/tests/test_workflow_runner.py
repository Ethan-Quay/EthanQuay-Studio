"""受限流程真实持久化、取消恢复和权限边界验证；不调用外部模型或硬件。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_workflow_runner.py
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import workflow_runner as wf


class WorkflowRunnerTests(unittest.TestCase):
    """针对步骤结果与本地恢复验证用户能观察到的行为。"""

    def setUp(self):
        """创建隔离本地目录，不使用或改写用户会话。"""
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.store = wf.WorkflowStore(Path(self.folder.name) / 'workflows')

    def test_real_results_survive_reload_and_report(self):
        """固定读取步骤按序执行，全部结果可重载且报告含原始状态。"""
        record = self.store.create('studio_inspection', ['03', '10'], project_id='p1', task_id='TASK-X')
        calls = []
        def inspect(**arguments):
            """模拟只读接口可观察数据，记录真实调用顺序。"""
            calls.append(arguments['page'])
            return {'success': True, 'page': arguments['page'], 'samples': [None, 12.5]}
        registry = {'studio_capabilities': lambda: {'success': True, 'pages': ['03','10']}, 'studio_inspect': inspect}
        wf.run_workflow(self.store, record['id'], registry)
        loaded = self.store.load(record['id'])
        self.assertEqual(loaded['status'], 'passed')
        self.assertEqual(calls, ['03', '10'])
        self.assertEqual(loaded['steps'][1]['result']['samples'], [None, 12.5])
        report = wf.report_markdown(loaded)
        self.assertIn('TASK-X', report)
        self.assertIn('\n## 03', report)
        self.assertIn('null', report)
        wf.run_workflow(self.store, record['id'], registry)
        self.assertEqual(calls, ['03', '10'])

    def test_new_vehicle_preflight_routes_bound_task_before_project_gate(self):
        """新车型一键预检按关键词路由并绑定当前任务，再执行项目静态门禁。"""
        record = self.store.create('new_vehicle_preflight', project_id='p1', task_id='TASK-VEHICLE-X')
        calls = []
        def route_task_context(**arguments):
            """记录预检路由参数并模拟目录可读取。"""
            calls.append(('route', arguments))
            return {'success': True, 'complete': True, 'skill_candidates': [
                {'path':'skills/new-platform-init/SKILL.md','status':'stale','execution_permission':False}]}
        def check_project(**arguments):
            """返回项目检查器成功结果。"""
            calls.append(('project', arguments))
            return {'success':True,'passed':True}
        done = wf.run_workflow(self.store, record['id'],
                               {'route_task_context':route_task_context,'run_public_check':check_project})
        self.assertEqual(done['status'], 'waiting_approval')
        self.assertIn('stale', done['error'])
        self.assertFalse(calls[0][1]['include_content'])
        self.assertEqual([row[0] for row in calls],['route','project'])
        self.assertEqual(calls[0][1]['task_id'],'TASK-VEHICLE-X')
        self.assertIn('新车型初始化',calls[0][1]['task'])
        self.assertFalse(calls[0][1].get('execution_permission',False))
        self.assertEqual(done['plan']['kind'],'new_vehicle_preflight')

    def test_incomplete_new_vehicle_route_does_not_run_project_check(self):
        """缺少必路缺料时终止项目检查。"""
        record = self.store.create('new_vehicle_preflight', task_id='TASK-VEHICLE-X')
        result = wf.run_workflow(self.store, record['id'], {
            'route_task_context': lambda **_: {'success': True, 'complete': False, 'gaps': ['missing']}})
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['steps'][1]['status'], 'pending')

    def test_new_vehicle_preflight_is_catalogued_as_read_only_agent_workflow(self):
        """目录暴露可由显式初始化请求一键启动的只读预检步骤。"""
        row=next(item for item in wf.catalog() if item['kind']=='new_vehicle_preflight')
        self.assertFalse(row['manual_only'])
        self.assertTrue(row['read_only'])
        plan=wf.definition('new_vehicle_preflight')
        self.assertEqual([step['tool'] for step in plan['steps']],['route_task_context','run_public_check'])

    def test_failed_and_accepted_are_not_completed(self):
        """命令成功但检查失败、异步受理、非字典返回均不得冒充完成。"""
        cases = [{'success': True, 'passed': False, 'output': 'broken reference'},
                 {'success': True, 'accepted': True}, {'success': False, 'error': 'missing'}, None]
        for result in cases:
            with self.subTest(result=result):
                record = self.store.create('project_check')
                loaded = wf.run_workflow(self.store, record['id'], {'run_public_check': lambda **kw: result})
                self.assertEqual(loaded['status'], 'failed')
                self.assertNotEqual(loaded['steps'][0]['status'], 'passed')
                self.assertTrue(loaded['error'])

    def test_cancel_and_explicit_resume_skip_finished_steps(self):
        """停止后后续步骤不运行，恢复仅调用未完成只读步骤。"""
        record = self.store.create('studio_inspection', ['03'])
        stop = threading.Event()
        calls = []
        def caps():
            """第一步完成同时模拟用户点击停止。"""
            calls.append('caps')
            stop.set()
            return {'success': True}
        registry = {'studio_capabilities': caps, 'studio_inspect': lambda **kw: calls.append('page') or {'success':True}}
        paused = wf.run_workflow(self.store, record['id'], registry, stop)
        self.assertEqual(paused['status'], 'cancelled')
        self.assertEqual(calls, ['caps'])
        finished = wf.run_workflow(self.store, record['id'], registry)
        self.assertEqual(finished['status'], 'passed')
        self.assertEqual(calls, ['caps', 'page'])
        self.assertEqual(finished['steps'][0]['attempts'], 1)

    def test_definition_tampering_and_result_changes_rejected(self):
        """历史不能添加write_file、任意shell或伪造已有结果来恢复执行。"""
        record = self.store.create('project_check')
        changed = json.loads(json.dumps(record))
        changed['plan']['steps'][0]['tool'] = 'write_file'
        with self.assertRaisesRegex(ValueError, '定义已变化'):
            self.store.save(changed)
        wf.run_workflow(self.store, record['id'], {'run_public_check': lambda **kw: {'success':True,'passed':True}})
        loaded = self.store.load(record['id'])
        loaded['steps'][0]['result']['passed'] = False
        with self.assertRaisesRegex(ValueError, '指纹不一致'):
            self.store.save(loaded)
        with self.assertRaises(ValueError):
            self.store.create('new-platform-init')
        for pages in [['00'], ['03','03'], [3], [], '../03']:
            with self.assertRaises(ValueError):
                self.store.create('studio_inspection', pages)
        with self.assertRaises(ValueError):
            self.store.load('../escape')

    def test_record_failure_prevents_call_and_preserves_file(self):
        """开始状态保存失败时，工具不调用；原记录字节保持不变。"""
        record = self.store.create('project_check')
        target = self.store._path(record['id'])
        before = target.read_bytes()
        called = []
        with patch.object(wf.os, 'replace', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                wf.run_workflow(self.store, record['id'], {'run_public_check':lambda **kw:called.append(1)})
        self.assertFalse(called)
        self.assertEqual(target.read_bytes(), before)
        self.assertFalse(list(self.store.directory.glob('*.tmp')))

    def test_real_process_crash_is_interrupted_and_lock_released(self):
        """真实子进程退出留下running；重开不自动执行，显式恢复可继续只读步骤。"""
        record = self.store.create('project_check')
        source = ("import os,sys;sys.path.insert(0,sys.argv[1]);import workflow_runner as w;"
                  "s=w.WorkflowStore(sys.argv[2]);w.run_workflow(s,sys.argv[3],"
                  "{'run_public_check':lambda **kw:os._exit(23)})")
        proc = subprocess.run([sys.executable,'-X','utf8','-B','-c',source,str(Path(wf.__file__).parent),
                               str(self.store.directory),record['id']],capture_output=True,timeout=15)
        self.assertEqual(proc.returncode,23,proc.stderr.decode('utf-8',errors='replace'))
        calls=[]
        service=wf.WorkflowService(self.store,lambda stop:{'run_public_check':lambda **kw:calls.append(1) or {'success':True}})
        self.assertEqual(service.status(record['id'])['status'],'interrupted')
        self.assertFalse(calls)
        done=wf.run_workflow(self.store,record['id'],service.registry_factory(None))
        self.assertEqual(done['status'],'passed')
        self.assertEqual(done['steps'][0]['attempts'],2)

    def test_concurrent_reads_do_not_interrupt_atomic_results(self):
        """UI持续读本地状态时，后台结果替换不因Windows文件共享竞争丢失。"""
        record=self.store.create('studio_inspection')
        service=wf.WorkflowService(self.store,lambda stop:{'studio_capabilities':lambda:{'success':True},
            'studio_inspect':lambda **kw:{'success':True,'page':kw['page']}})
        for attempt in range(3):
            if attempt:
                record=self.store.create('studio_inspection')
            service.launch(run_id=record['id'])
            deadline=time.monotonic()+5
            while service._active and time.monotonic()<deadline:
                service.status(record['id'])
                self.store.list_runs()
            self.assertFalse(service._active)
            self.assertEqual(self.store.load(record['id'])['status'],'passed',service._errors)

    def test_result_save_failure_prevents_next_step(self):
        """工具已返回但证据不能保存时，后续步骤不得继续；旧磁盘状态可供显式恢复。"""
        record=self.store.create('studio_inspection',['03'])
        original=self.store.save
        calls=[]
        def save(value):
            """仅在第一步结果返回后模拟磁盘故障。"""
            if value['steps'][0]['status']=='passed':
                raise OSError('result disk full')
            return original(value)
        registry={'studio_capabilities':lambda:calls.append('caps') or {'success':True},
                  'studio_inspect':lambda **kw:calls.append('page') or {'success':True}}
        with patch.object(self.store,'save',side_effect=save):
            with self.assertRaisesRegex(OSError,'result disk full'):
                wf.run_workflow(self.store,record['id'],registry)
        self.assertEqual(calls,['caps'])
        self.assertEqual(self.store.load(record['id'])['steps'][0]['status'],'running')
        done=wf.run_workflow(self.store,record['id'],registry)
        self.assertEqual(done['status'],'passed')
        self.assertEqual(calls,['caps','caps','page'])

    def test_check_task_argument_uses_public_relative_contract(self):
        """实际检查器拒绝绝对record路径；适配器必须传PUBLIC相对路径。"""
        import agent_tools
        from unittest.mock import Mock
        with patch.object(agent_tools.subprocess,'run',return_value=Mock(returncode=0,stdout=b'{}',stderr=b'')) as run:
            agent_tools.tool_run_public_check('check_task',['docs/TASK-TEST.json'])
            command=run.call_args.args[0]
        self.assertEqual(command[command.index('--record')+1],'docs/TASK-TEST.json')

    def test_same_run_cannot_execute_twice(self):
        """跨线程持有同一OS文件锁时，另一个执行者明确拒绝而不调用工具。"""
        record=self.store.create('project_check')
        with self.store.lock(record['id']):
            with self.assertRaises(wf.WorkflowBusy):
                wf.run_workflow(self.store,record['id'],{'run_public_check':lambda **kw:self.fail('must not run')})

    def test_competing_service_preserves_live_and_completed_truth(self):
        """另一窗口持有流程时不可误报中断；其完成后旧窗口能读报告且不重跑。"""
        entered = threading.Event()
        release = threading.Event()
        calls = []
        def check(**kwargs):
            """控制第一窗口执行时机，复现第二窗口同时恢复同一流程。"""
            calls.append('check')
            entered.set()
            if not release.wait(5):
                raise TimeoutError('fixture did not release')
            return {'success': True, 'passed': True}
        first = wf.WorkflowService(self.store, lambda stop: {'run_public_check': check})
        second = wf.WorkflowService(self.store, lambda stop: {'run_public_check': check})
        try:
            started = first.tool('start', kind='project_check', project_id='p1')
            run_id = started['id']
            self.assertTrue(entered.wait(3))
            self.assertTrue(second.tool('resume', run_id=run_id, project_id='p1')['accepted'])
            deadline = time.monotonic() + 3
            while second._active and time.monotonic() < deadline:
                threading.Event().wait(.01)
            self.assertIsNone(second._active)
            self.assertEqual(second.status(run_id)['status'], 'running')
            self.assertNotIn(run_id, second._errors)
            release.set()
            deadline = time.monotonic() + 3
            while first._active and time.monotonic() < deadline:
                threading.Event().wait(.01)
            self.assertIsNone(first._active)
            second._errors[run_id] = 'old local error'
            self.assertEqual(second.status(run_id)['status'], 'passed')
            self.assertNotIn(run_id, second._errors)
            second._errors[run_id] = 'old local error'
            resumed = second.tool('resume', run_id=run_id, project_id='p1')
            self.assertEqual(resumed['status'], 'passed')
            self.assertFalse(resumed['accepted'])
            self.assertNotIn(run_id, second._errors)
            self.assertIn('passed', second.tool('report', run_id=run_id, project_id='p1')['markdown'])
            self.assertEqual(calls, ['check'])
        finally:
            release.set()
            first.close()
            second.close()

    def test_different_runs_competing_report_busy_and_can_resume(self):
        """全局资源忙须落盘原因和终态，不能受理后永久pending；释放后可显式恢复。"""
        entered = threading.Event()
        release = threading.Event()
        calls = []
        def first_check(**kwargs):
            """持有共享执行资源直至测试允许释放。"""
            entered.set()
            if not release.wait(5):
                raise TimeoutError('fixture did not release')
            return {'success': True, 'passed': True}
        first = wf.WorkflowService(self.store, lambda stop: {'run_public_check': first_check})
        second = wf.WorkflowService(self.store, lambda stop: {
            'run_public_check': lambda **kw: calls.append('second') or {'success': True, 'passed': True}})
        try:
            first.tool('start', kind='project_check')
            self.assertTrue(entered.wait(3))
            started = second.tool('start', kind='project_check')
            run_id = started['id']
            deadline = time.monotonic() + 3
            while second._active and time.monotonic() < deadline:
                threading.Event().wait(.01)
            self.assertIsNone(second._active)
            state = second.tool('status', run_id=run_id)
            self.assertEqual(state['status'], 'failed')
            self.assertIn('资源', state['error'])
            self.assertEqual(state['steps'][0]['attempts'], 0)
            self.assertEqual(calls, [])
            self.assertEqual(second.tool('list')['runs'][0]['status'], 'failed')
            self.assertIn('恢复', second.tool('report', run_id=run_id)['markdown'])
            release.set()
            deadline = time.monotonic() + 3
            while first._active and time.monotonic() < deadline:
                threading.Event().wait(.01)
            self.assertIsNone(first._active)
            self.assertTrue(second.tool('resume', run_id=run_id)['accepted'])
            deadline = time.monotonic() + 3
            while second._active and time.monotonic() < deadline:
                threading.Event().wait(.01)
            self.assertEqual(second.status(run_id)['status'], 'passed')
            self.assertEqual(calls, ['second'])
        finally:
            release.set()
            first.close()
            second.close()

    def test_service_reports_failure_scope_and_closed_state(self):
        """模型接口绑定项目，受理后可查失败报告；关闭后不再启动。"""
        service=wf.WorkflowService(self.store,lambda stop:{'run_public_check':lambda **kw:{'success':True,'passed':False,'output':'reference missing'}})
        result=service.tool('start',kind='project_check',project_id='p1')
        self.assertTrue(result['accepted'])
        deadline=time.monotonic()+5
        while service._active and time.monotonic()<deadline:
            threading.Event().wait(.01)
        status=service.tool('status',run_id=result['id'],project_id='p1')
        self.assertEqual(status['status'],'failed')
        report=service.tool('report',run_id=result['id'],project_id='p1')
        self.assertIn('reference missing',report['markdown'])
        for action in ['status','report','resume','cancel']:
            self.assertFalse(service.tool(action,run_id=result['id'],project_id='')['success'])
        self.assertFalse(service.tool('list',project_id='')['runs'])
        service.close()
        self.assertFalse(service.tool('start',kind='project_check')['success'])

    def test_corrupt_history_visible_and_not_overwritten(self):
        """损坏历史按条显示，不擦除原文件，也不阻止其它良好记录查询。"""
        good=self.store.create('project_check')
        target=self.store._path('f'*32)
        target.write_text('{"schema":1,"schema":1}',encoding='utf-8')
        before=target.read_bytes()
        rows=self.store.list_runs()
        self.assertEqual(len(rows),2)
        self.assertTrue(any(row['status']=='corrupt' for row in rows))
        self.assertEqual(target.read_bytes(),before)
        self.assertEqual(self.store.load(good['id'])['status'],'pending')


if __name__ == '__main__':
    unittest.main(verbosity=2)
