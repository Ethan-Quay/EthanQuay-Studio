"""本地项目总览真实存储测试：项目隔离、指纹、坏记录、限量与历史保留。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_project_workspace.py
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import session_store
from session_store import Session
from project_workspace import ProjectWorkspace, workspace_markdown
import project_workspace as pw
from workflow_runner import WorkflowStore, run_workflow


class ProjectWorkspaceTests(unittest.TestCase):
    """每例使用独立仓库与本地会话，不访问工程资料、模型或硬件。"""

    def setUp(self):
        """建立两项目和固定只读流程目录，测试产物不写用户状态。"""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name)
        self.state = self.repo / '.public-studio'
        self.root = self.repo / 'Public Studio'
        self.tasks = self.root / 'metadata/06_任务与交付'
        self.tasks.mkdir(parents=True)
        self.patches = [patch.object(session_store, 'state_dir', lambda: self.state),
                        patch.object(session_store, 'home', lambda: self.repo / 'legacy')]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)
        self.store = session_store.SessionStore()
        self.a = self.store.create_project('车型甲')['id']
        self.b = self.store.create_project('车型乙')['id']
        self.flows = WorkflowStore(self.state / 'workflows')
        self.reader = ProjectWorkspace(self.root, self.store, self.flows)

    def _session(self, project=None, task='TASK-TEST-WORKSPACE'):
        """保存含真实工具配对与终态的会话，正文用不可泄露标记。"""
        session = self.store.new_session(project_id=self.a if project is None else project, task_id=task)
        session.append_message('user', 'private-user-body', request={'task_id': task})
        session.append_message('assistant', None, tool_calls=[{'id': 'c1', 'type': 'function', 'function': {'name': 'fixture_read', 'arguments': '{}'}}])
        session.append_message('tool', '{"success":true,"content":"private-tool-body"}', tool_call_id='c1')
        session.append_message('assistant', 'private-model-body', agent_run={'status': 'responded'})
        return session

    def _task(self, task='TASK-TEST-WORKSPACE', review='待人工审核'):
        """创建与会话明确关联的最小任务事实，不伪造人工批准。"""
        path = self.tasks / (task + '.json')
        path.write_text(json.dumps({'编号': task, '目标': '仅供测试的任务', '实施状态': '可审核',
                                   '正式代码接入': False, '人工审核': {'状态': review}}, ensure_ascii=False), encoding='utf-8')
        return path

    def test_local_adhoc_task_remains_indexed_by_existing_session_reference(self):
        """随机任务迁入Git忽略目录后，项目总览仍按会话任务编号找到原记录。"""
        task_id = 'TASK-20261125-ADHOC-012345ABCDEF'
        directory = self.repo / '.public-studio/tasks' / task_id
        directory.mkdir(parents=True)
        record = {'编号': task_id, '目标': '本机临时调查', '实施状态': '调查',
                  '正式代码接入': False, '人工审核': {'状态': '待人工审核'}}
        task_file = directory / 'task.json'
        task_file.write_text(json.dumps(record, ensure_ascii=False), encoding='utf-8')
        self._session(task=task_id)
        result = self.reader.snapshot(self.a)
        indexed = next(row for row in result['tasks'] if row['id'] == task_id)
        self.assertEqual(indexed['goal'], '本机临时调查')
        self.assertEqual(indexed['review_status'], '待人工审核')
        self.assertEqual(indexed['source'], f'.public-studio/tasks/{task_id}/task.json')
        self.assertFalse(indexed['formal_integration'])
        self.assertFalse((self.tasks / (task_id + '.json')).exists())

    def test_project_snapshot_is_read_only_and_omits_all_message_bodies(self):
        """同项目来源齐全且不复制正文，读取前后本地会话/任务/流程字节完全不变。"""
        session = self._session()
        other = self._session(self.b, 'TASK-OTHER')
        task = self._task()
        run = self.flows.create('project_check', project_id=self.a, session_id=session.session_id, task_id=session.task_id)
        run_workflow(self.flows, run['id'], {'run_public_check': lambda **kw: {'success': True, 'passed': True}})
        paths = [session.path, other.path, task, self.state / 'workflows' / (run['id'] + '.json')]
        before = {path: path.read_bytes() for path in paths}
        result = self.reader.snapshot(self.a)
        self.assertEqual([row['id'] for row in result['sessions']], [session.session_id])
        self.assertEqual(result['tasks'][0]['review_status'], '待人工审核')
        self.assertEqual(result['workflows'][0]['status'], 'passed')
        self.assertFalse(result['business_verified'])
        self.assertFalse(result['execution_permission'])
        self.assertIsNone(result['build']['current_vehicle'])
        encoded = json.dumps(result, ensure_ascii=False)
        for secret in ['private-user-body', 'private-tool-body', 'private-model-body', 'TASK-OTHER', other.session_id]:
            self.assertNotIn(secret, encoded)
        self.assertEqual(before, {path: path.read_bytes() for path in paths})
        self.assertIn('不代表', result['build']['notice'].replace('不等于', '不代表'))

    def test_other_project_bodies_are_not_parsed_and_live_disk_is_not_reread(self):
        """header过滤后只解析当前项目的单一快照，不再加载其它项目正文或重读文件。"""
        one = self._session()
        self._session(self.b)
        original = Session.from_snapshot
        parsed = []
        def snapshot(raw, path):
            """记录被解析文件，单次raw解析与Session.load兼容。"""
            parsed.append(path.stem)
            return original(raw, path)
        with patch.object(Session, 'from_snapshot', side_effect=snapshot), patch.object(Session, 'load', side_effect=AssertionError('must not reread')):
            result = self.reader.snapshot(self.a)
        self.assertEqual(parsed, [one.session_id])
        self.assertEqual(result['summary']['sessions'], 1)

    def test_corrupt_owned_unknown_and_other_project_are_distinguished(self):
        """同项目坏正文有缺口、未知首行仅计数、其它项目坏正文不泄露也不混入。"""
        one = self._session()
        one.path.write_bytes(one.path.read_bytes() + b'broken-json\n')
        other = self._session(self.b)
        other.path.write_bytes(other.path.read_bytes() + b'other-secret-broken\n')
        unknown = self.state / 'sessions' / 'unknown.jsonl'
        unknown.write_text('not-a-json-header', encoding='utf-8')
        result = self.reader.snapshot(self.a)
        self.assertEqual(result['unknown_records'], 1)
        self.assertEqual(result['sessions'][0]['status'], 'invalid')
        self.assertTrue(any(row['kind'] == 'session' for row in result['gaps']))
        self.assertNotIn('other-secret-broken', json.dumps(result))
        self.assertNotIn(other.session_id, json.dumps(result))

    def test_task_missing_outside_reference_and_pending_review_are_explicit(self):
        """缺失或路径攻击任务不被最新任务补齐，审核待定不会变成通过。"""
        self._session(task='../../private-task')
        self._session(task='TASK-MISSING')
        self._session(task='TASK-PENDING')
        self._task('TASK-PENDING')
        result = self.reader.snapshot(self.a)
        self.assertEqual(len(result['tasks']), 3)
        self.assertEqual(sum(row['status'] == 'unavailable' for row in result['tasks']), 2)
        self.assertEqual(result['summary']['review_pending'], 3)
        self.assertTrue(all(not row.get('formal_integration') for row in result['tasks']))

    def test_input_and_model_images_show_missing_size_and_unverified_states(self):
        """图片引用按会话归属，大小检查和缺失可见，存在时不虚构内容哈希已核验。"""
        session = self._session()
        good = session.store_image(b'good-image', '输入.png', 'image/png')
        absent = session.store_image(b'absent-image', '输出.png', 'image/png')
        wrong = session.store_image(b'wrong-image', '改动.png', 'image/png')
        session.image_path(absent).unlink()
        session.image_path(wrong).write_bytes(b'different-size')
        session.append_message('user', '', images=[good, wrong])
        session.append_message('assistant', '图片', generated_images=[absent])
        result = self.reader.snapshot(self.a)
        self.assertEqual({row['status'] for row in result['assets']}, {'present_unverified', 'unavailable', 'size_mismatch'})
        self.assertTrue(any(row['role'] == 'model_image' for row in result['assets']))
        self.assertEqual(len([row for row in result['gaps'] if row['kind'] == 'asset']), 2)

    def test_deleted_project_and_session_keep_visible_workflow_history(self):
        """空项目可删除但流程不级联删除，总览全部仍显示未登记项目与会话缺口。"""
        session = self._session()
        run = self.flows.create('project_check', project_id=self.a, session_id=session.session_id)
        self.store.delete_session(session.session_id)
        self.store.delete_project(self.a)
        all_data = self.reader.snapshot()
        self.assertEqual(all_data['workflows'][0]['id'], run['id'])
        self.assertTrue(next(row for row in all_data['projects'] if row['id'] == self.a)['retained'])
        self.assertTrue(any(row['kind'] == 'workflow' and '关联会话' in row['issue'] for row in all_data['gaps']))
        self.assertEqual(self.reader.snapshot(self.a)['workflows'][0]['id'], run['id'])

    def test_tampered_workflow_is_not_reported_as_success(self):
        """流程定义或结果指纹损坏必须出具缺口，不能沿用passed标签。"""
        run = self.flows.create('project_check', project_id=self.a)
        path = self.state / 'workflows' / (run['id'] + '.json')
        record = json.loads(path.read_bytes())
        record['status'] = 'passed'
        record['plan_sha256'] = 'invalid'
        path.write_text(json.dumps(record), encoding='utf-8')
        result = self.reader.snapshot(self.a)
        self.assertEqual(result['workflows'], [])
        self.assertTrue(any(row['kind'] == 'workflow' for row in result['gaps']))

    def test_invalid_workflow_owner_is_reported_before_project_filter(self):
        """项目归属损坏须在所选项目显示未知记录，不泄露内容或修改原文件。"""
        run = self.flows.create('project_check', project_id=self.a)
        path = self.state / 'workflows' / (run['id'] + '.json')
        original = json.loads(path.read_bytes())
        for owner in ('x' * 201, None, 42, ['private-other-project']):
            with self.subTest(owner_type=type(owner).__name__):
                record = dict(original, project_id=owner)
                path.write_text(json.dumps(record), encoding='utf-8')
                before = path.read_bytes()
                for project in (self.a, self.b, None):
                    result = self.reader.snapshot(project)
                    self.assertEqual(result['workflows'], [])
                    self.assertEqual(result['unknown_records'], 1)
                    self.assertNotIn('private-other-project', json.dumps(result))
                self.assertEqual(path.read_bytes(), before)

    def test_limits_are_visible_and_overlarge_body_not_loaded(self):
        """数量和字节达到上限时结果标不完整，超量会话不进入解析器。"""
        self._session()
        self._session()
        with patch.object(pw, '_MAX_FILES', 1):
            result = self.reader.snapshot(self.a)
        self.assertTrue(result['truncated'])
        with patch.object(pw, '_MAX_SESSION', 250), patch.object(Session, 'from_snapshot', side_effect=AssertionError('oversize parsed')):
            result = self.reader.snapshot(self.a)
        self.assertTrue(result['truncated'])
        self.assertEqual(result['sessions'], [])

    def test_duplicate_header_fields_are_not_used_to_change_ownership(self):
        """重复JSON项目字段不以后值覆盖，记录保留但归属不可判定。"""
        path = self.state / 'sessions' / 'dupe.jsonl'
        path.write_text('{"_type":"header","session_id":"dupe","project_id":"' + self.b + '","project_id":"' + self.a + '"}\n', encoding='utf-8')
        result = self.reader.snapshot(self.a)
        self.assertEqual(result['sessions'], [])
        self.assertEqual(result['unknown_records'], 1)
        self.assertTrue(path.exists())

    def test_legacy_ungrouped_history_has_unknown_creation_date(self):
        """旧版无header历史可在未分组阅读，不把读取时间伪装为历史创建时间。"""
        path = self.state / 'sessions' / 'legacy.jsonl'
        path.write_text('{"role":"user","content":"legacy body"}\n', encoding='utf-8')
        row = self.reader.snapshot('')['sessions'][0]
        self.assertEqual(row['id'], 'legacy')
        self.assertEqual(row['created_at'], '')
        self.assertEqual(self.reader.snapshot(self.a)['sessions'], [])

    def test_local_hardlink_and_attachment_directory_link_are_rejected(self):
        """本地文件别名不能用来读取其它项目或外部资料；硬链接反例实际执行。"""
        session = self._session()
        target = self.state / 'sessions' / 'linked.jsonl'
        os.link(session.path, target)
        result = self.reader.snapshot(self.a)
        self.assertEqual(result['sessions'], [])
        self.assertEqual(result['unknown_records'], 2)
        target.unlink()
        ref = session.store_image(b'fixture-image', 'image.png', 'image/png')
        session.append_message('user', '', images=[ref])
        directory = session.attachments_dir
        moved = directory.with_name(directory.name + '-source')
        directory.rename(moved)
        if os.name == 'nt':
            import subprocess
            command = ['powershell', '-NoProfile', '-Command', 'New-Item', '-ItemType', 'Junction', '-Path', str(directory), '-Target', str(moved)]
            process = subprocess.run(command, capture_output=True)
            self.assertEqual(process.returncode, 0, process.stderr)
            self.addCleanup(lambda: directory.rmdir() if directory.exists() else None)
        else:
            directory.symlink_to(moved, target_is_directory=True)
        result = self.reader.snapshot(self.a)
        self.assertEqual(result['assets'][0]['status'], 'unavailable')

    def test_failed_workflow_output_is_not_returned_to_overview_or_model(self):
        """失败工具的output/raw正文仍留本地流程记录，摘要与模型接口均不得复述。"""
        session = self._session()
        for key in ('output', 'raw', 'error'):
            run = self.flows.create('project_check', project_id=self.a, session_id=session.session_id)
            marker = 'private-failed-tool-' + key
            run_workflow(self.flows, run['id'], {'run_public_check': lambda **kw: {'success': False, key: marker}})
            stored = self.flows.load(run['id'])
            self.assertEqual(stored['status'], 'failed')
            self.assertIn(marker, json.dumps(stored))
            for result in (self.reader.snapshot(self.a), self.reader.tool('workflows', project_id=self.a)):
                self.assertNotIn(marker, json.dumps(result))
        self.assertEqual(len(self.reader.tool('workflows', project_id=self.a)['rows']), 3)

    def test_tool_requires_bound_project_and_paginates_without_payloads(self):
        """读取接口无全局遍历参数，分页严格校验且不包含工具或模型正文。"""
        sessions = [self._session(), self._session()]
        self._session(self.b)
        self.assertFalse(self.reader.tool()['success'])
        first = self.reader.tool('sessions', limit=1, project_id=self.a)
        second = self.reader.tool('sessions', offset=1, limit=1, project_id=self.a)
        self.assertEqual(first['total'], 2)
        self.assertNotEqual(first['rows'][0]['id'], second['rows'][0]['id'])
        self.assertFalse(self.reader.tool('sessions', limit=True, project_id=self.a)['success'])
        self.assertFalse(self.reader.tool('sessions', limit=51, project_id=self.a)['success'])
        self.assertFalse(self.reader.tool('write', project_id=self.a)['success'])
        text = workspace_markdown(self.reader.snapshot(self.a))
        self.assertNotIn('private-user-body', text)
        self.assertIn('未保存', text)

    def test_snapshot_does_not_create_state_or_migrate_legacy(self):
        """空目录读取和单快照解析不创建状态、不迁移旧会话，也不建流程目录。"""
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            state = repo / '.public-studio'
            legacy = repo / 'legacy' / 'sessions'
            legacy.mkdir(parents=True)
            path = legacy / 'old.jsonl'
            raw = b'{"role":"user","content":"legacy-body"}\n'
            path.write_bytes(raw)
            with patch.object(session_store, 'state_dir', lambda: state), \
                 patch.object(session_store, 'home', lambda: legacy.parent):
                reader = ProjectWorkspace(repo / 'Public Studio')
                result = reader.snapshot('')
                self.assertEqual(result['sessions'], [])
                session = Session.from_snapshot(raw, path)
                self.assertEqual(session.session_id, 'old')
                self.assertFalse(state.exists())
                self.assertEqual(path.read_bytes(), raw)

    def test_snapshot_parser_uses_original_bytes_even_after_file_changes(self):
        """快照解析不重新读磁盘，避免归属校验后被新文件替换而串项目。"""
        session = self._session()
        original = session.path.read_bytes()
        session.project_id = self.b
        session.save()
        loaded = Session.from_snapshot(original, session.path)
        self.assertEqual(loaded.project_id, self.a)
        self.assertEqual(loaded._revision, hashlib.sha256(original).hexdigest())
        self.assertEqual(Session.load(session.path).project_id, self.b)


if __name__ == '__main__':
    unittest.main(verbosity=2)
