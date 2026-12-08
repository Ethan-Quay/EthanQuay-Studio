"""隔离验证声明式Skill的执行、失效停止和历史恢复，不改变生产审批。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_skill_execution.py
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest

import skill_execution as execution
import workflow_runner as wf


class SkillExecutionTests(unittest.TestCase):
    """以临时任务和准入记录验证工具调用的完整闭环。"""

    def setUp(self):
        """建立独立技能包、任务和状态目录；所有批准仅为测试夹具。"""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name)
        self.public = self.repo / 'Public Studio'
        self.rows = []
        self.manifest = {
            'schema': 1, 'skill_id': 'public-example', 'version': '1.0', 'title': '只读测试流程',
            'inputs': {'page': {'type': 'string', 'label': '页面', 'required': True, 'enum': ['01', '03']}},
            'dependencies': [], 'steps': [
                {'id': 'inspect', 'label': '读取页面', 'tool': 'studio_inspect',
                 'arguments': {'page': {'input': 'page'}, 'detail': 'summary'},
                 'expect': [{'path': ['success'], 'equals': True}, {'path': ['data', 0, 'ready'], 'equals': True}]},
                {'id': 'capabilities', 'label': '读取能力', 'tool': 'studio_capabilities',
                 'arguments': {}, 'expect': [{'path': ['success'], 'equals': True}]},
            ],
        }
        self._install('public-example', self.manifest)
        self._task('TASK-EXAMPLE')
        self.store = wf.WorkflowStore(self.repo / 'state', public_root=self.public)
        self.calls = []

    def _task(self, task_id):
        """写入真实格式的最小任务身份，不伪造生产人工审核。"""
        path = self.public / 'metadata/06_任务与交付' / (task_id + '.json')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({'编号': task_id, '设计审核': {}}, ensure_ascii=False), encoding='utf-8')

    def _catalog(self):
        """保存仅位于临时目录的测试准入清单。"""
        path = self.public / 'docs/07_环境与接手/能力与依赖清单.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({'版本': '1.0.0', '清单': self.rows}, ensure_ascii=False), encoding='utf-8')

    def _install(self, skill_id, manifest=None):
        """写入测试技能及对应指纹，依赖技能允许只提供正文。"""
        folder = self.public / 'skills' / skill_id
        folder.mkdir(parents=True, exist_ok=True)
        body = folder / 'SKILL.md'
        body.write_text(f'---\nname: {skill_id}\ndescription: 测试专用\nversion: 1.0\n---\n隔离测试正文\n', encoding='utf-8')
        row = {'编号': 'SKILL-' + skill_id.upper(), '类型': 'Skill', '来源': f'skills/{skill_id}/SKILL.md',
               '版本': '1.0', '执行准入': {'状态': '通过', '批准人': 'fixture', '批准依据': 'offline fixture',
               '批准SHA256': hashlib.sha256(body.read_bytes()).hexdigest(),
               '允许工具': ['studio_inspect', 'studio_capabilities']}}
        if manifest is not None:
            raw = json.dumps(manifest, ensure_ascii=False).encode('utf-8')
            (folder / 'execution.json').write_bytes(raw)
            row['执行准入']['批准执行SHA256'] = hashlib.sha256(raw).hexdigest()
        self.rows[:] = [r for r in self.rows if r['来源'] != row['来源']]
        self.rows.append(row)
        self._catalog()
        return row

    def _create(self, **kwargs):
        """用固定会话和任务建立流程，调用者可覆盖缺失输入等场景。"""
        values = dict(skill_id='public-example', skill_inputs={'page': '03'}, project_id='project-A',
                      session_id='session-A', task_id='TASK-EXAMPLE')
        values.update(kwargs)
        return self.store.create('skill', **values)

    def _registry(self):
        """记录真实调用次数并返回具有业务验证路径的原始数据。"""
        def inspect(**arguments):
            """只读夹具保留传入的已解析参数。"""
            self.calls.append(('inspect', arguments))
            return {'success': True, 'data': [{'ready': True}], 'raw': [None, 12.5]}
        def capabilities(**arguments):
            """独立步骤用于验证停止和跳过已完成调用。"""
            self.calls.append(('capabilities', arguments))
            return {'success': True}
        return {'studio_inspect': inspect, 'studio_capabilities': capabilities}

    def _await_service(self, service):
        """等待本地后台完成；超时保留服务错误便于诊断。"""
        deadline = time.monotonic() + 5
        while service._active and time.monotonic() < deadline:
            threading.Event().wait(.005)
        self.assertIsNone(service._active, service._errors)
        self.assertFalse(service._errors)

    def test_typed_defaults_survive_save_reload_and_execute(self):
        """默认值保留JSON类型，计划重建一致且真实工具结果可查看。"""
        self.manifest['inputs']['page']['default'] = '03'
        for name, kind, default in [('count', 'integer', 4), ('ratio', 'number', .5), ('enabled', 'boolean', False)]:
            self.manifest['inputs'][name] = {'type': kind, 'label': name, 'required': False, 'default': default}
        self._install('public-example', self.manifest)
        record = self._create(skill_inputs={})
        self.assertEqual(record['plan'], execution.rebuild_plan(record['plan']))
        result = wf.run_workflow(self.store, record['id'], self._registry())
        loaded = wf.WorkflowStore(self.store.directory, public_root=self.public).load(record['id'])
        self.assertEqual(loaded, result)
        self.assertEqual(result['status'], 'passed')
        self.assertEqual(result['plan']['inputs']['skill_inputs'], {'page': '03', 'count': 4, 'ratio': .5, 'enabled': False})
        self.assertEqual(self.calls[0][1], {'page': '03', 'detail': 'summary'})
        self.assertEqual(result['steps'][0]['result']['raw'], [None, 12.5])
        self.assertTrue(result['steps'][0]['result_validation']['passed'])

    def test_unsafe_manifest_and_wrong_types_rejected(self):
        """命令、未知字段、重复步骤、非有限值和类型混淆不能进入计划。"""
        mutations = [
            lambda m: m.update(command='arbitrary shell'),
            lambda m: m.update(schema=True),
            lambda m: m['steps'][0].update(tool='write_file'),
            lambda m: m['steps'][0]['arguments'].update(detail='full'),
            lambda m: m['steps'][0].update(arguments={'page': {'input': 'unknown'}, 'detail': 'summary'}),
            lambda m: m['steps'].append(copy.deepcopy(m['steps'][0])),
            lambda m: m['steps'][0].update(expect=[]),
            lambda m: m['inputs'].update(count={'type': 'integer', 'label': '数量', 'required': False, 'default': True}),
            lambda m: m['inputs']['page'].update(enum=['03', '03']),
            lambda m: m.update(dependencies=[{'skill_id': 'public-example', 'version': '1.0', 'sha256': 'a' * 64}]),
        ]
        for i, mutate in enumerate(mutations):
            with self.subTest(case=i):
                manifest = copy.deepcopy(self.manifest)
                mutate(manifest)
                with self.assertRaises(ValueError):
                    execution.parse_manifest(json.dumps(manifest))
        for text in ['{"schema":1,"schema":1}', 'NaN', 'Infinity', '[' * 2000 + ']' * 2000, 'x' * 64001]:
            with self.subTest(text=text[:30]), self.assertRaises(ValueError):
                execution.parse_manifest(text)
        for inputs in [{'page': 3}, {'page': True}, {'page': '14'}, {'page': '03', 'shell': 'anything'}]:
            with self.subTest(inputs=inputs), self.assertRaises(ValueError):
                self._create(skill_inputs=inputs)

    def test_waiting_input_then_explicit_resume(self):
        """缺输入和任务时调用为零，补齐后仅显式恢复才能运行。"""
        record = self._create(skill_inputs={}, task_id='')
        pending = wf.run_workflow(self.store, record['id'], self._registry())
        self.assertEqual(pending['status'], 'waiting_input')
        self.assertFalse(self.calls)
        pending = self.store.prepare_skill(record['id'], skill_inputs={'page': '03'})
        self.assertEqual(pending['status'], 'waiting_input')
        self.assertFalse(self.calls)
        self.store.prepare_skill(record['id'], task_id='TASK-EXAMPLE')
        self.assertFalse(self.calls)
        result = wf.run_workflow(self.store, record['id'], self._registry())
        self.assertEqual(result['status'], 'passed')
        self.assertEqual(len(self.calls), 2)

    def test_waiting_approval_then_current_admission_allows_resume(self):
        """待审批只保存等待；恢复必须读取当前准入，历史快照不能自行批准。"""
        record = self._create()
        self.rows[0]['执行准入']['状态'] = '待审核'
        self._catalog()
        result = wf.run_workflow(self.store, record['id'], self._registry())
        self.assertEqual(result['status'], 'waiting_approval')
        self.assertFalse(self.calls)
        self.rows[0]['执行准入']['状态'] = '通过'
        self._catalog()
        self.assertEqual(wf.run_workflow(self.store, record['id'], self._registry())['status'], 'passed')

    def test_failed_expectation_keeps_raw_result_and_stops_dependents(self):
        """success不代表业务判据通过；失败保留原结果且不调用后续步骤。"""
        record = self._create()
        original = {'success': True, 'data': [{'ready': False}], 'message': '原始返回'}
        registry = self._registry()
        registry['studio_inspect'] = lambda **kw: original
        failed = wf.run_workflow(self.store, record['id'], registry)
        self.assertEqual(failed['status'], 'failed')
        self.assertEqual(failed['steps'][0]['result'], original)
        self.assertFalse(failed['steps'][0]['result_validation']['passed'])
        self.assertFalse(self.calls)
        passed = wf.run_workflow(self.store, record['id'], self._registry())
        self.assertEqual(passed['status'], 'passed')
        self.assertEqual(passed['steps'][0]['attempts'], 2)
        self.assertEqual(len(passed['steps'][0]['prior_failures']), 1)
        self.assertIn('结果不符合期望', wf.report_markdown(passed))

    def test_cancellation_resume_skips_successful_steps(self):
        """第一步完成时停止，显式恢复保留证据且不重复已完成步骤。"""
        record = self._create()
        stop = threading.Event()
        registry = self._registry()
        original = registry['studio_inspect']
        def first(**arguments):
            """模拟第一步返回前点击停止。"""
            result = original(**arguments)
            stop.set()
            return result
        registry['studio_inspect'] = first
        paused = wf.run_workflow(self.store, record['id'], registry, stop)
        self.assertEqual(paused['status'], 'cancelled')
        self.assertEqual(len(self.calls), 1)
        finished = wf.run_workflow(self.store, record['id'], self._registry())
        self.assertEqual(finished['status'], 'passed')
        self.assertEqual(len(self.calls), 2)
        self.assertEqual([step['attempts'] for step in finished['steps']], [1, 1])

    def test_current_content_dependency_and_admission_rechecked_between_steps(self):
        """正文、执行清单、依赖或许可失效后，下一步不得再调用。"""
        for target in ('body', 'manifest', 'dependency', 'admission'):
            with self.subTest(target=target):
                self.rows.clear()
                dep = self._install('public-dependency')
                self.manifest['dependencies'] = [{'skill_id': 'public-dependency', 'version': '1.0',
                                                   'sha256': dep['执行准入']['批准SHA256']}]
                self._install('public-example', self.manifest)
                record = self._create()
                registry = self._registry()
                original = registry['studio_inspect']
                def first(**arguments):
                    """当前调用完成后改变下个调用所需的许可或内容。"""
                    result = original(**arguments)
                    if target == 'admission':
                        self.rows[-1]['执行准入']['状态'] = '撤销'
                        self._catalog()
                    else:
                        name = 'public-dependency' if target == 'dependency' else 'public-example'
                        filename = 'execution.json' if target == 'manifest' else 'SKILL.md'
                        path = self.public / 'skills' / name / filename
                        path.write_bytes(path.read_bytes() + b'\n')
                    return result
                registry['studio_inspect'] = first
                before = len(self.calls)
                paused = wf.run_workflow(self.store, record['id'], registry)
                self.assertEqual(paused['status'], 'waiting_approval')
                self.assertEqual(len(self.calls), before + 1)
                self.assertEqual([step['attempts'] for step in paused['steps']], [1, 0])
                self.assertEqual(self.store.load(record['id'])['steps'][0]['status'], 'passed')

    def test_revocation_during_registry_lookup_prevents_invocation(self):
        """查找工具期间许可失效也要在真正调用前停止。"""
        record = self._create()
        owner = self
        class Registry(dict):
            """模拟注册表适配阶段触发外部准入撤销。"""
            def get(self, name, default=None):
                """撤销后返回真实可调用对象，证明拦截来自门禁。"""
                owner.rows[0]['执行准入']['状态'] = '撤销'
                owner._catalog()
                return super().get(name, default)
        result = wf.run_workflow(self.store, record['id'], Registry(self._registry()))
        self.assertEqual(result['status'], 'waiting_approval')
        self.assertFalse(self.calls)
        self.assertEqual(result['steps'][0]['attempts'], 0)

    def test_omitted_resume_binding_preserves_original_task_and_session(self):
        """工具恢复不传绑定时沿用原任务；显式跨任务改写仍被拒绝。"""
        record = self._create()
        wf.run_workflow(self.store, record['id'], {'studio_inspect': lambda **kw: {'success': False}})
        self._task('TASK-OTHER')
        service = wf.WorkflowService(self.store, lambda stop: self._registry())
        self.addCleanup(service.close)
        rejected = service.tool('resume', run_id=record['id'], project_id='project-A', task_id='TASK-OTHER')
        self.assertFalse(rejected['success'])
        with self.assertRaisesRegex(ValueError, '不能修改Skill输入'):
            self.store.prepare_skill(record['id'], skill_inputs={'page': '01'})
        result = service.tool('resume', run_id=record['id'], project_id='project-A')
        self.assertTrue(result['accepted'], result)
        self._await_service(service)
        loaded = self.store.load(record['id'])
        self.assertEqual((loaded['session_id'], loaded['task_id']), ('session-A', 'TASK-EXAMPLE'))
        self.assertEqual(loaded['status'], 'passed')

    def test_missing_or_mismatched_task_never_invokes_tools(self):
        """不存在、错编号或缺审核结构的任务均保持待输入。"""
        for task in (None, {'编号': 'TASK-OTHER', '设计审核': {}}, {'编号': 'TASK-MISSING'}):
            with self.subTest(task=task):
                path = self.public / 'metadata/06_任务与交付/TASK-MISSING.json'
                if task is not None:
                    path.write_text(json.dumps(task), encoding='utf-8')
                record = self._create(task_id='TASK-MISSING')
                result = wf.run_workflow(self.store, record['id'], self._registry())
                self.assertEqual(result['status'], 'waiting_input')
                self.assertFalse(self.calls)

    def test_result_validation_distinguishes_boolean_number_and_missing_path(self):
        """业务布尔不能被数值1替代；路径缺失明确失败且不会抛异常。"""
        spec = self.manifest['steps'][0]
        for result in ({'success': 1, 'data': [{'ready': True}]}, {'success': True, 'data': []}, None):
            with self.subTest(result=result):
                self.assertFalse(execution.validate_result(spec, result)['passed'])


if __name__ == '__main__':
    unittest.main()
