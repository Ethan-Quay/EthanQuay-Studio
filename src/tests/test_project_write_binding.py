"""导入工程的真实Git、任务范围与文件写入隔离回归；AI协作草稿，责任工程师待确认。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_project_write_binding.py
from pathlib import Path
from types import SimpleNamespace
import hashlib
import json
import os
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from . import test_studio_unified
from project_context import project_request
from workspace_permissions import SessionPermissions, bind_permission_tools
from workspace_tasks import create_task, task_path
from write_scope import task_write_scope, _READINGS

APPLICATION = test_studio_unified.APPLICATION


class ProjectWriteBindingTests(unittest.TestCase):
    """独立临时仓库验证宿主批准后的真实读取、备份与原子写入。"""

    def setUp(self):
        """创建治理与两个目标Git工程，全部输入限于本机测试临时目录。"""
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        parent = Path(self.temporary.name)
        self.governance = parent / 'product'
        self.project = parent / 'project-a'
        self.other = parent / 'project-b'
        for root in (self.governance, self.project, self.other):
            root.mkdir()
            self.git(root, 'init', '-q')
            (root / 'example.py').write_text('value = 1\n', encoding='utf-8')
            self.git(root, 'add', 'example.py')
            self.git(root, '-c', 'user.name=Test fixture', '-c', 'user.email=fixture@example.invalid',
                     'commit', '-q', '-m', 'isolated fixture')
        source = APPLICATION.parents[2]
        for relative in (*_READINGS, 'metadata/templates/任务与审核.json', 'docs/07_环境与接手/能力与依赖清单.json'):
            target = self.governance / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((source / relative).read_bytes())
        self.task = create_task(self.governance, '合成隔离工程变量修复', 'fixture', project_root=self.project)
        self.state = SessionPermissions(self.governance, 'fixture-session', project_root=self.project)
        self.run = SimpleNamespace(stop=threading.Event(), closed=threading.Event(),
                                   request_permissions=self.approve)
        self.addCleanup(self.state.revoke)

    def git(self, root, *arguments):
        """执行真实Git命令，测试作者仅写入本次独立临时仓库。"""
        return subprocess.check_output(['git', *arguments], cwd=root, stderr=subprocess.STDOUT)

    def approve(self, proposal):
        """测试模拟工程师只批准传入的具体文件及已具备验证条件。"""
        return dict(proposal, verification='本机合成数据测试', critical=False, review_available=True)

    def authorize(self, tools, paths=None):
        """执行真实权限激活，不替换接手报告或最终写入校验。"""
        result = tools['request_permissions']('write_project', paths or ['example.py'],
                                              '修复合成输入', '本机合成测试')
        self.assertTrue(result['success'], result)

    def test_read_write_backup_and_other_project_isolation(self):
        """同名文件仅在批准工程中改变，备份位于目标工程。"""
        with project_request(self.project), task_write_scope(self.governance, self.task, self.state) as scope:
            tools = bind_permission_tools(self.state, self.task, 'fixture', self.run)
            self.authorize(tools)
            self.assertTrue(tools['read_file']('example.py')['success'])
            self.assertTrue(tools['write_file']('example.py', 'value = 2\n')['success'])
            result = scope.commit('example.py', 'value = 2\n')
            self.assertTrue(result['backed_up'])
        self.assertEqual((self.project / 'example.py').read_text(), 'value = 2\n')
        self.assertEqual((self.other / 'example.py').read_text(), 'value = 1\n')
        undo = self.project / '.public-studio/undo'
        self.assertEqual(len(list(undo.glob('*.bin'))), 1)
        self.assertFalse((self.governance / '.public-studio/undo').exists())

    def test_head_change_revokes_write(self):
        """授权后的目标工程提交变化使原写入请求失败。"""
        with project_request(self.project), task_write_scope(self.governance, self.task, self.state):
            tools = bind_permission_tools(self.state, self.task, 'fixture', self.run)
            self.authorize(tools)
            tools['read_file']('example.py')
            self.git(self.project, '-c', 'user.name=Test fixture', '-c', 'user.email=fixture@example.invalid',
                     'commit', '-q', '--allow-empty', '-m', 'changed fixture head')
            self.assertFalse(tools['write_file']('example.py', 'value = 2\n')['success'])

    def test_task_cannot_be_reused_in_other_project(self):
        """另一个工程的会话不能取得原工程任务批准。"""
        state = SessionPermissions(self.governance, 'other', project_root=self.other)
        with project_request(self.other), task_write_scope(self.governance, self.task, state):
            tools = bind_permission_tools(state, self.task, 'fixture', self.run)
            result = tools['request_permissions']('write_project', ['example.py'], 'test', 'fixture')
            self.assertFalse(result['success'], result)

    def test_revocation_and_concurrent_file_change(self):
        """文件变化或会话撤权后拒绝提交，保持工程师最新内容。"""
        with project_request(self.project), task_write_scope(self.governance, self.task, self.state) as scope:
            tools = bind_permission_tools(self.state, self.task, 'fixture', self.run)
            self.authorize(tools)
            tools['read_file']('example.py')
            self.assertTrue(tools['write_file']('example.py', 'value = 2\n')['success'])
            (self.project / 'example.py').write_text('human = 3\n')
            with self.assertRaises(ValueError):
                scope.commit('example.py', 'value = 2\n')
            self.state.revoke()
            self.assertFalse(tools['write_file']('example.py', 'value = 2\n')['success'])
        self.assertEqual((self.project / 'example.py').read_text(), 'human = 3\n')

    def test_rule_change_and_path_escape_are_rejected(self):
        """规范版本变化和跨工程绝对路径均不能借原批准写入。"""
        with project_request(self.project), task_write_scope(self.governance, self.task, self.state):
            tools = bind_permission_tools(self.state, self.task, 'fixture', self.run)
            self.authorize(tools)
            self.assertFalse(tools['write_file'](str(self.other / 'example.py'), 'bad')['success'])
            path = self.governance / _READINGS[0]
            path.write_text('changed rule\n', encoding='utf-8')
            self.assertFalse(tools['write_file']('example.py', 'value = 2\n')['success'])

    def test_new_file_requires_exact_grant(self):
        """新文件需在任务清单中单独批准，并保留新建撤销元数据。"""
        with project_request(self.project), task_write_scope(self.governance, self.task, self.state) as scope:
            tools = bind_permission_tools(self.state, self.task, 'fixture', self.run)
            self.authorize(tools, ['new.py'])
            self.assertTrue(tools['write_file']('new.py', 'value = 9\n')['success'])
            result = scope.commit('new.py', 'value = 9\n')
            self.assertFalse(result['backed_up'])
        self.assertEqual((self.project / 'new.py').read_text(), 'value = 9\n')



    def test_delete_approval_head_change_and_restore(self):
        """删除批准后HEAD变化时拒删，重新批准可删除并从原备份恢复。"""
        from workspace_permissions import apply_approved_permissions, permission_proposal
        with project_request(self.project), task_write_scope(self.governance, self.task, self.state):
            tools = bind_permission_tools(self.state, self.task, 'fixture', self.run)
            proposal = permission_proposal(self.state, self.task, mode='delete_project',
                                          paths=['example.py'], reason='临时样本清理')
            answer = dict(proposal, delete_confirmed=True)
            apply_approved_permissions(self.state, self.task, 'fixture', self.run, answer, self.state.generation)
            self.git(self.project, '-c', 'user.name=Test fixture', '-c', 'user.email=fixture@example.invalid',
                     'commit', '-q', '--allow-empty', '-m', 'changed after delete approval')
            result = tools['delete_file']('example.py', '清理样本')
            self.assertFalse(result['success'], result)
            self.assertTrue((self.project / 'example.py').exists())
            self.run.request_permissions = lambda proposal: dict(self.approve(proposal), delete_confirmed=True)
            result = tools['delete_file']('example.py', '清理临时样本')
            self.assertTrue(result['success'], result)
            self.assertFalse((self.project / 'example.py').exists())
            from write_scope import preview_backup, restore_backup
            token = result['backup_id']
            expected = preview_backup(self.project, token)
            restore_backup(self.project, token, expected)
            self.assertEqual((self.project / 'example.py').read_text(), 'value = 1\n')

    def test_project_context_is_thread_local(self):
        """并行线程各读自己的同名文件，结束后上下文恢复。"""
        from agent_tools import tool_read_file
        results = {}
        def worker(root, key):
            """仅在当前线程绑定工程，不影响其他线程。"""
            with project_request(root):
                results[key] = tool_read_file('example.py')['content']
        (self.other / 'example.py').write_text('other = 9\n', encoding='utf-8')
        workers = [threading.Thread(target=worker, args=(self.project, 'a')),
                   threading.Thread(target=worker, args=(self.other, 'b'))]
        for thread in workers:
            thread.start()
        for thread in workers:
            thread.join(3)
        self.assertEqual({key: value.strip() for key, value in results.items()}, {'a': 'value = 1', 'b': 'other = 9'})
