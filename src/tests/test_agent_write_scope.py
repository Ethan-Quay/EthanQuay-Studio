"""用合成任务和临时工程验证写入权限、确认、并发变化与故障恢复，不调用模型。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_agent_write_scope.py
import hashlib
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import agent_tools as tools
import write_scope as scopes


class WriteScopeTests(unittest.TestCase):
    """每项测试独立建立任务，任务JSON由测试提供，不改真实任务或固件。"""

    def setUp(self):
        """准备公开目标、启动指纹与任务准入条件；用固定Git指纹避免外部进程依赖。"""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.head = 'a' * 40
        self.public = self.root
        self.task_id = 'TASK-SCOPE-TEST'
        self.target = self.put('notes/example.txt', 'old\n')
        self.original = self.target.read_bytes()
        bindings = {}
        for name in scopes._READINGS:
            path = self.put('' + name, 'synthetic rules\n')
            bindings[name] = hashlib.sha256(path.read_bytes()).hexdigest()
        self.startup = self.put('evidence/startup.json', json.dumps({
            '任务': self.task_id, '结构错误': [], '必读文件sha256': bindings,
            '协议版本': '1.0.0', 'Agent': 'fixture', '模型': 'fixture',
            '基础探测': {'git': {'通过': True, 'HEAD': self.head}, '临时读写': {'通过': True}, 'Python解析': {'通过': True}}
        }))
        self.put('evidence/changes.json', json.dumps({'路径基准': 'repository', '文件': [
            {'路径': 'notes/example.txt', 'sha256': hashlib.sha256(self.original).hexdigest()},
            {'路径': 'tools/example.py', '新建': True,
             'sha256': hashlib.sha256(b'x').hexdigest()},
            {'路径': 'notes/my files/new.txt', '新建': True,
             'sha256': hashlib.sha256(b'content').hexdigest()}]}))
        self.put('docs/07_环境与接手/能力与依赖清单.json', json.dumps({'清单': [
            {'编号': 'MCP-BUILD', '等级': '按任务必需'}]}))
        self.task_path = self.public / 'metadata/06_任务与交付' / (self.task_id + '.json')
        self.task = {'编号': self.task_id, '记录版本': 2, '协议版本': '1.0.0', '目标': 'synthetic task', '基线': self.head,
                     '实施状态': '实施', '正式代码接入': True, '关键变更': False, '能力缺口': [],
                     '读取确认': bindings, '允许修改': ['notes/', 'PUBLIC_TARGET/', 'tools/example.py'],
                     '必要验证条件': [{'名称': 'offline fixtures', '状态': '具备', '依据': 'synthetic'}],
                     '启动报告': 'evidence/startup.json', '差异文件': 'evidence/changes.json',
                     '依赖检查': [{'编号': 'MCP-BUILD', '本任务必需': True, '可用': True}],
                     '人工审核': {'状态': '待人工审核'}}
        self.save_task()
        for p in (patch.object(tools, '_repo_root', return_value=self.root),
                  patch.object(tools, '_project_root', return_value=self.root),
                  patch.object(scopes.WriteScope, '_head', return_value=self.head)):
            p.start()
            self.addCleanup(p.stop)

    def put(self, name, content):
        """仅在临时工程中创建合成资料。"""
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')
        return path

    def prepare(self, path, content):
        """模拟模型先完整读取已有文件，再提交写入检查。"""
        tools.tool_read_file(path)
        return tools.tool_write_file(path, content)

    def save_task(self):
        """模拟工程师更新任务；保持实际写入授权与被测实现分离。"""
        self.task_path.parent.mkdir(parents=True, exist_ok=True)
        self.task_path.write_text(json.dumps(self.task, ensure_ascii=False), encoding='utf-8')

    def test_unbound_and_direct_commit_cannot_write(self):
        """未绑定、伪造confirmed和绕过prepare均不能写入或生成备份。"""
        self.assertFalse(self.prepare('notes/example.txt', 'new')['success'])
        self.assertFalse(tools.do_write_file('notes/example.txt', 'new', confirmed=True)['success'])
        with scopes.task_write_scope(self.root, self.task_id):
            self.assertFalse(tools.do_write_file('notes/example.txt', 'new')['success'])
        self.assertEqual(self.target.read_text(), 'old\n')
        self.assertFalse((self.root / '.public-studio').exists())

    def test_full_read_required_and_changes_since_read_refused(self):
        """部分读取不可整文件覆盖，分段齐全可写，读取后外部变化须重新读取。"""
        self.target.write_text('line1\nline2\nline3\n', encoding='utf-8')
        self.put('evidence/changes.json', json.dumps({'路径基准': 'repository', '文件': [
            {'路径': 'notes/example.txt', 'sha256': hashlib.sha256(self.target.read_bytes()).hexdigest()}]}))
        with scopes.task_write_scope(self.root, self.task_id):
            self.assertFalse(tools.tool_write_file('notes/example.txt', 'x')['success'])
            self.assertTrue(tools.tool_read_file('notes/example.txt', 1, 1)['success'])
            self.assertFalse(tools.tool_write_file('notes/example.txt', 'x')['success'])
            self.assertTrue(tools.tool_read_file('notes/example.txt', 2, 3)['success'])
            self.assertTrue(tools.tool_write_file('notes/example.txt', 'x')['success'])
            self.target.write_text('human edit', encoding='utf-8')
            self.assertFalse(tools.do_write_file('notes/example.txt', 'x', confirmed=True)['success'])
        self.assertEqual(self.target.read_text(), 'human edit')

    def test_scoped_write_and_unique_backups(self):
        """同一文件多次写入保留独立原版本；许可一次消费且报告真实备份状态。"""
        with scopes.task_write_scope(self.root, self.task_id):
            for text in ('one\n', 'two\n'):
                self.assertTrue(self.prepare('notes/example.txt', text)['success'])
                result = tools.do_write_file('notes/example.txt', text)
                self.assertTrue(result['success'])
                self.assertTrue(result['backed_up'])
            self.assertFalse(tools.do_write_file('notes/example.txt', 'two\n')['success'])
        backups = list((self.root / '.public-studio/undo').glob('*.bin'))
        self.assertEqual({path.read_bytes() for path in backups}, {self.original, scopes._write_bytes('one\n', self.original)})
        self.assertEqual(self.target.read_text(), 'two\n')

    def test_restore_versions_checks_conflicts_and_backup_integrity(self):
        """逐版恢复并拒绝人工修改和损坏备份。"""
        with scopes.task_write_scope(self.root, self.task_id):
            tokens = []
            for text in ('one\n', 'two\n'):
                self.assertTrue(self.prepare('notes/example.txt', text)['success'])
                tokens.append(tools.do_write_file('notes/example.txt', text)['backup_id'])
        with self.assertRaisesRegex(ValueError, '当前文件'):
            scopes.preview_backup(self.root, tokens[0])
        latest = scopes.preview_backup(self.root, tokens[1])
        self.assertIn('one', latest['diff'])
        scopes.restore_backup(self.root, tokens[1], latest)
        first = scopes.preview_backup(self.root, tokens[0])
        self.target.write_text('human edit', encoding='utf-8')
        with self.assertRaises(ValueError):
            scopes.restore_backup(self.root, tokens[0], first)
        self.assertEqual(self.target.read_text(), 'human edit')
        self.target.write_bytes(scopes._write_bytes('one\n', self.original))
        backup = self.root / '.public-studio/undo' / (tokens[0] + '.bin')
        backup.write_bytes(b'tampered')
        with self.assertRaisesRegex(ValueError, '备份内容'):
            scopes.preview_backup(self.root, tokens[0])
        self.assertEqual(self.target.read_text(), 'one\n')

    def test_encoding_and_line_endings_are_preserved(self):
        """写入保留UTF-8 BOM及CRLF；混合换行不会被自动改写。"""
        self.target.write_bytes(b'\xef\xbb\xbfold\r\nline\r\n')
        self.put('evidence/changes.json', json.dumps({'路径基准': 'repository', '文件': [
            {'路径': 'notes/example.txt', 'sha256': hashlib.sha256(self.target.read_bytes()).hexdigest()}]}))
        with scopes.task_write_scope(self.root, self.task_id):
            self.assertTrue(self.prepare('notes/example.txt', 'new\nline\n')['success'])
            self.assertTrue(tools.do_write_file('notes/example.txt', 'new\nline\n')['success'])
        self.assertEqual(self.target.read_bytes(), b'\xef\xbb\xbfnew\r\nline\r\n')
        with self.assertRaisesRegex(ValueError, '混合换行'):
            scopes._write_bytes('new\n', b'one\r\ntwo\n')

    def test_new_file_public_relative_scope_and_scope_denial(self):
        """PUBLIC相对路径、目录边界和新文件支持一致，叙述文字不形成通配授权。"""
        with scopes.task_write_scope(self.root, self.task_id):
            self.assertFalse(self.prepare('notes-other/new.txt', 'x')['success'])
            self.assertFalse(self.prepare('../outside.txt', 'x')['success'])
            self.assertTrue(self.prepare('tools/example.py', 'x')['success'])
            result = tools.do_write_file('tools/example.py', 'x')
            self.assertTrue(result['success'])
            self.assertFalse(result['backed_up'])

    def test_allowed_path_with_spaces(self):
        """允许范围中的空格不影响路径授权。"""
        self.task['允许修改'].append('notes/my files/')
        self.save_task()
        with scopes.task_write_scope(self.root, self.task_id):
            self.assertTrue(self.prepare('notes/my files/new.txt', 'content')['success'])
            self.assertTrue(tools.do_write_file('notes/my files/new.txt', 'content')['success'])

    def test_new_file_restore_deletes_only_the_created_version(self):
        """新建文件会保存删除型撤销记录；人工改动后不删除。"""
        with scopes.task_write_scope(self.root, self.task_id):
            self.assertTrue(self.prepare('tools/example.py', 'x')['success'])
            result = tools.do_write_file('tools/example.py', 'x')
        token = result['backup_id']
        preview = scopes.preview_backup(self.root, token)
        self.assertEqual(preview['restore_action'], 'delete')
        scopes.restore_backup(self.root, token, preview)
        self.assertFalse((self.root / 'tools/example.py').exists())

    def test_undeclared_new_file_is_rejected(self):
        """任务允许范围很宽时，未列入差异清单的新文件仍不可写。"""
        self.task['允许修改'] = ['**']
        self.save_task()
        with scopes.task_write_scope(self.root, self.task_id):
            result = self.prepare('notes/undeclared.txt', 'x')
        self.assertFalse(result['success'])
        self.assertIn('差异清单', result['error'])

    def test_public_relative_manifest_uses_validated_member_paths(self):
        """默认清单路径相对Public Studio，写入目标与校验结果一致。"""
        target = self.put('tools/existing.py', 'original')
        self.put('evidence/changes.json', json.dumps({'文件': [
            {'路径': 'tools/existing.py', 'sha256': hashlib.sha256(target.read_bytes()).hexdigest()}]}))
        self.task['允许修改'] = ['tools/']
        self.save_task()
        with scopes.task_write_scope(self.root, self.task_id):
            self.assertTrue(self.prepare('tools/existing.py', 'updated')['success'])
            self.assertTrue(tools.do_write_file('tools/existing.py', 'updated')['success'])
        self.assertEqual(target.read_text(encoding='utf-8'), 'updated')

    def test_declared_new_file_must_be_absent_and_written_version_is_verified(self):
        """已有文件不可借用新建条目；新建后外部修改会关闭后续写入。"""
        path = 'tools/example.py'
        target = self.put(path, 'x')
        with scopes.task_write_scope(self.root, self.task_id):
            self.assertFalse(self.prepare(path, 'new')['success'])
        target.unlink()
        with scopes.task_write_scope(self.root, self.task_id):
            self.assertTrue(self.prepare(path, 'x')['success'])
            self.assertTrue(tools.do_write_file(path, 'x')['success'])
            target.write_text('external edit', encoding='utf-8')
            self.assertFalse(self.prepare('notes/example.txt', 'new')['success'])
        self.assertEqual(target.read_text(encoding='utf-8'), 'external edit')

    def test_malformed_task_is_read_only(self):
        """损坏的任务记录不可开启写入。"""
        self.task['人工审核'] = []
        self.save_task()
        with scopes.task_write_scope(self.root, self.task_id):
            self.assertFalse(self.prepare('notes/example.txt', 'content')['success'])
        self.assertEqual(self.target.read_bytes(), self.original)

    def test_missing_required_dependency_denies_write(self):
        """必要依赖不可用时只允许调查。"""
        self.task['依赖检查'][0]['可用'] = False
        self.save_task()
        with scopes.task_write_scope(self.root, self.task_id):
            self.assertFalse(self.prepare('notes/example.txt', 'content')['success'])
        self.assertEqual(self.target.read_bytes(), self.original)

    def test_previously_approved_task_cannot_silently_change(self):
        """已有人工审核结论不能被后续文件修改静默复用。"""
        self.task['人工审核']['状态'] = '通过'
        self.save_task()
        with scopes.task_write_scope(self.root, self.task_id):
            self.assertFalse(self.prepare('notes/example.txt', 'content')['success'])
        self.assertEqual(self.target.read_bytes(), self.original)

    def test_catalog_change_invalidates_existing_permit(self):
        """依赖清单变化使既有许可失效。"""
        with scopes.task_write_scope(self.root, self.task_id):
            self.assertTrue(self.prepare('notes/example.txt', 'new')['success'])
            catalog = self.public / 'docs/07_环境与接手/能力与依赖清单.json'
            catalog.write_text(catalog.read_text(encoding='utf-8') + '\n', encoding='utf-8')
            self.assertFalse(tools.do_write_file('notes/example.txt', 'new')['success'])
        self.assertEqual(self.target.read_bytes(), self.original)

    def test_firmware_paths_and_large_deletion_require_confirmation(self):
        """点段/大小写/绝对固件路径同为高风险；100行删成1行仍需确认。"""
        firmware = self.put('PUBLIC_TARGET/safety.c', 'old\n')
        rows = json.loads((self.public / 'evidence/changes.json').read_text(encoding='utf-8'))
        rows['文件'].append({'路径': 'PUBLIC_TARGET/safety.c',
                             'sha256': hashlib.sha256(firmware.read_bytes()).hexdigest()})
        self.put('evidence/changes.json', json.dumps(rows))
        forms = ['./PUBLIC_TARGET/safety.c', 'notes/../PUBLIC_TARGET/safety.c', str(firmware), 'EthanQuay_EXAMPLE_VARIANT/safety.c']
        with scopes.task_write_scope(self.root, self.task_id):
            for form in forms:
                with self.subTest(path=form):
                    result = self.prepare(form, 'new\n')
                    self.assertTrue(result['success'])
                    self.assertEqual(result['risk_level'], 'high')
                    self.assertFalse(tools.do_write_file(form, 'new\n')['success'])
            self.assertTrue(self.prepare(str(firmware), 'new\n')['success'])
            self.assertTrue(tools.do_write_file(str(firmware), 'new\n', confirmed=True)['success'])
        self.target.write_text('old\n' * 100, encoding='utf-8')
        self.put('evidence/changes.json', json.dumps({'路径基准': 'repository', '文件': [
            {'路径': 'notes/example.txt', 'sha256': hashlib.sha256(self.target.read_bytes()).hexdigest()}]}))
        with scopes.task_write_scope(self.root, self.task_id):
            result = self.prepare('notes/example.txt', 'one\n')
            self.assertEqual(result['risk_level'], 'mid')

    def test_file_changed_during_confirmation_is_preserved(self):
        """确认窗口期间外部编辑不能被旧快照覆盖，失败也不留下误导备份。"""
        with scopes.task_write_scope(self.root, self.task_id):
            self.assertTrue(self.prepare('notes/example.txt', 'new')['success'])
            self.target.write_text('engineer edit', encoding='utf-8')
            self.assertFalse(tools.do_write_file('notes/example.txt', 'new', confirmed=True)['success'])
        self.assertEqual(self.target.read_text(), 'engineer edit')
        self.assertFalse((self.root / '.public-studio').exists())

    def test_task_changed_or_revoked_after_prepare_is_denied(self):
        """本轮中任务范围/批准变化使许可失效，不继承旧确认。"""
        with scopes.task_write_scope(self.root, self.task_id):
            self.assertTrue(self.prepare('notes/example.txt', 'new')['success'])
            self.task['人工审核']['状态'] = '已撤销'
            self.save_task()
            self.assertFalse(tools.do_write_file('notes/example.txt', 'new', confirmed=True)['success'])
        self.assertEqual(self.target.read_text(), 'old\n')

    def test_missing_conditions_stale_rules_and_wrong_head_are_denied(self):
        """不完整准入、必读过期和Git基线变化分别关闭写能力。"""
        for mutate in ('missing_conditions', 'stale_rules', 'head'):
            with self.subTest(case=mutate):
                self.task['必要验证条件'][0]['状态'] = '缺失' if mutate == 'missing_conditions' else '具备'
                self.task['读取确认']['PUBLIC_PROTOCOL.md'] = 'bad' if mutate == 'stale_rules' else hashlib.sha256((self.public / 'PUBLIC_PROTOCOL.md').read_bytes()).hexdigest()
                self.save_task()
                with patch.object(scopes.WriteScope, '_head', return_value=('b' * 40 if mutate == 'head' else self.head)), scopes.task_write_scope(self.root, self.task_id):
                    self.assertFalse(self.prepare('notes/example.txt', 'new')['success'])

    def test_private_paths_and_self_authorization_are_denied(self):
        """广范围任务仍不能覆盖私有数据、自身门禁或权限依据。"""
        self.task['允许修改'] = ['**']
        self.save_task()
        with scopes.task_write_scope(self.root, self.task_id):
            for name in ('.public-studio/sessions/x.jsonl', '.git/config', 'PUBLIC_PROTOCOL.md',
                         'src/agent/agent_tools.py', str(self.task_path)):
                with self.subTest(path=name):
                    self.assertFalse(self.prepare(name, 'x')['success'])

    def test_replace_failure_keeps_original_and_backup(self):
        """落盘替换失败保留原件、可追溯备份并清除临时文件，错误返回给工具。"""
        with scopes.task_write_scope(self.root, self.task_id):
            self.prepare('notes/example.txt', 'new')
            with patch.object(scopes.os, 'replace', side_effect=OSError('synthetic disk failure')):
                result = tools.do_write_file('notes/example.txt', 'new')
        self.assertFalse(result['success'])
        self.assertIn('synthetic disk failure', result['error'])
        self.assertEqual(self.target.read_text(), 'old\n')
        self.assertEqual(list(self.target.parent.glob('*.tmp')), [])
        self.assertEqual(len(list((self.root / '.public-studio/undo').glob('*.bin'))), 1)

    def test_request_thread_does_not_share_write_authority(self):
        """任务许可只在宿主绑定线程内生效，不泄漏到另一个请求线程。"""
        results = []
        with scopes.task_write_scope(self.root, self.task_id):
            thread = threading.Thread(target=lambda: results.append(self.prepare('notes/example.txt', 'x')))
            thread.start()
            thread.join(5)
            self.assertFalse(results[0]['success'])
            self.assertTrue(self.prepare('notes/example.txt', 'x')['success'])
        self.assertFalse(tools.do_write_file('notes/example.txt', 'x')['success'])

    def test_default_task_never_uses_unrelated_mtime(self):
        """读取默认任务仅由宿主绑定，不因另一份记录更新而切换。"""
        self.put('metadata/06_任务与交付/TASK-UNRELATED.json', '{"编号":"TASK-UNRELATED"}')
        self.assertFalse(tools.tool_read_task_record()['success'])
        with scopes.task_write_scope(self.root, self.task_id):
            self.assertEqual(tools.tool_read_task_record()['task_id'], self.task_id)

    def test_task_reader_rejects_malformed_review_and_mismatched_id(self):
        """界面选择损坏或不匹配的任务时返回错误，不抛出回调异常。"""
        self.task['设计审核'] = []
        self.save_task()
        self.assertFalse(tools.tool_read_task_record(self.task_id)['success'])
        self.task['设计审核'] = {}
        self.task['编号'] = 'TASK-OTHER'
        self.save_task()
        self.assertFalse(tools.tool_read_task_record(self.task_id)['success'])


if __name__ == '__main__':
    unittest.main()
