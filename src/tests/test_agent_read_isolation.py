"""通用AI文件工具的读取隔离反例，全部使用临时合成数据，不读取真实会话。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_agent_read_isolation.py
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from agent import agent_tools as tools


class ReadIsolationTests(unittest.TestCase):
    """验证直接读取、搜索、枚举及检查器转发共用公开工程文件边界。"""

    def setUp(self):
        """为每项测试创建仓库与外部文件，替换工具根目录定位。"""
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name) / 'repo'
        self.root.mkdir()
        self.token = 'synthetic-private-sentinel'
        self.public = self._put('src/normal.py', 'def public_function():\n    return 42\n')
        self._put('README.md', 'public engineering guide\n')
        self._put('.gitignore', '.public-studio/\n')
        self.private = [
            '.public-studio/sessions/other-project.jsonl',
            '.public-studio/attachments/image.txt',
            '.public-studio/undo/previous.py',
            '.git/config',
            '.codex/auth.json',
            '.env', '.env.production',
            'config/secrets.json', 'config/credentials.json',
            'keys/private.pem', 'project-protocol.public',
            'src/sessions/old.jsonl',
        ]
        for name in self.private:
            self._put(name, self.token)
        self.outside = Path(self.folder.name) / 'outside'
        self.outside.mkdir()
        (self.outside / 'external.py').write_text(self.token, encoding='utf-8')
        for root_patch in (
                patch.object(tools, '_repo_root', return_value=self.root),
                patch.object(tools, '_project_root', return_value=self.root)):
            root_patch.start()
            self.addCleanup(root_patch.stop)

    def _put(self, name, content):
        """创建合成文件并返回路径，仅用于当前临时目录。"""
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')
        return path

    def test_public_files_and_line_ranges_remain_usable(self):
        """公开文档、点段和绝对路径兼容；搜索仍能发现正常源码。"""
        for name in ('README.md', '.gitignore', './src/../src/normal.py', str(self.public)):
            with self.subTest(name=name):
                self.assertTrue(tools.tool_read_file(name)['success'])
        result = tools.tool_read_file('src/normal.py', 2, 2)
        self.assertEqual(result['content'], '    return 42')
        result = tools.tool_search_code('public_function', '**/*.py')
        self.assertTrue(result['success'])
        self.assertEqual(len(result['matches']), 1)

    def test_private_files_are_denied_in_all_path_forms(self):
        """私有文件的直接、点段、绝对及Windows大小写路径均拒绝且无正文。"""
        for name in self.private:
            forms = [name, './' + name, str(self.root / name)]
            if os.name == 'nt':
                forms.append(name.upper())
            for form in forms:
                with self.subTest(path=form):
                    result = tools.tool_read_file(form)
                    self.assertFalse(result['success'])
                    self.assertNotIn(self.token, json.dumps(result))

    def test_search_cannot_read_private_or_outside_files(self):
        """递归及显式glob不得绕过数据分类或仓库边界。"""
        for glob in ('**/*', '.public-studio/**/*', '.git/*', '../outside/*.py', str(self.outside / '*.py')):
            with self.subTest(glob=glob):
                result = tools.tool_search_code(self.token, glob)
                self.assertNotIn(self.token, json.dumps(result))
                self.assertEqual(result.get('matches', []), [])

    def test_search_globs_keep_depth_case_and_do_not_duplicate(self):
        """根目录、零层/多层双星、非递归层级和重复模式保留可预测的搜索范围。"""
        self._put('top.py', 'marker_public\n')
        self._put('src/one.py', 'marker_public\n')
        self._put('src/a/two.py', 'marker_public\n')
        self._put('src/a/b/three.py', 'marker_public\n')
        for glob, count in (('*.py', 1), ('src/*.py', 1), ('src/**/*.py', 3), ('**/*.py,**/*.py', 4)):
            with self.subTest(glob=glob):
                result = tools.tool_search_code('marker_public', glob)
                self.assertTrue(result['success'])
                self.assertEqual(result['total'], count)
        if os.name == 'nt':
            self.assertEqual(tools.tool_search_code('marker_public', 'SRC/**/*.PY')['total'], 3)

    def test_search_reports_incomplete_on_io_error_or_size_limit(self):
        """扫描失败或匹配文件过大时明确报告结果不完整，不能作未发现证据。"""
        self._put('src/large.py', 'x' * (501 * 1024))
        result = tools.tool_search_code('not_present', '**/*.py')
        self.assertTrue(result['incomplete'])
        self.assertEqual(result['skipped_files'], 1)
        with patch('agent.file_access.os.walk', side_effect=OSError('synthetic scan failure')):
            result = tools.tool_search_code('not_present')
        self.assertFalse(result['success'])
        self.assertTrue(result['incomplete'])

    def test_directory_listing_omits_private_names_and_children(self):
        """目录树既不枚举私有入口，也不返回其中的文件名和元数据。"""
        result = tools.tool_list_directory()
        self.assertTrue(result['success'])
        serialized = json.dumps(result)
        for name in ('.public-studio', '.git"', '.codex', '.env', 'secrets.json', 'credentials.json', 'private.pem', 'project-protocol.public'):
            self.assertNotIn(name, serialized)
        self.assertTrue(any(item['name'] == 'src' for item in result['items']))
        self.assertFalse(tools.tool_list_directory('.public-studio')['success'])

    def test_file_checkers_cannot_forward_private_paths(self):
        """检查器文件参数也不能作为读取私有正文的旁路，不启动子进程。"""
        self._put('tooling/cli/check_code.py', '# synthetic checker\n')
        with patch.object(tools.subprocess, 'run') as runner:
            result = tools.tool_run_public_check('check_code', ['.public-studio/undo/previous.py'])
        self.assertFalse(result['success'])
        runner.assert_not_called()

    def test_task_record_link_cannot_read_external_json(self):
        """即使按固定任务名读取，也不能沿目录联接跳出仓库。"""
        tasks = self.root / 'metadata/06_任务与交付'
        tasks.parent.mkdir(parents=True)
        (self.outside / 'TASK-FAKE.json').write_text(json.dumps({'目标': self.token}), encoding='utf-8')
        self._junction(self.outside, tasks)
        result = tools.tool_read_task_record('TASK-FAKE')
        self.assertFalse(result['success'])
        self.assertNotIn(self.token, json.dumps(result))

    def _junction(self, source, destination):
        """使用本地可用的目录链接能力；不具备时明确跳过该项。"""
        try:
            if os.name == 'nt':
                import _winapi
                _winapi.CreateJunction(str(source), str(destination))
            else:
                destination.symlink_to(source, target_is_directory=True)
        except OSError as exc:
            self.skipTest('当前账户不能创建目录链接：' + str(exc))
        self.addCleanup(destination.rmdir if os.name == 'nt' else destination.unlink)

    def test_directory_aliases_do_not_expose_private_or_external_data(self):
        """仓库内私有目录别名和外部目录别名均不供读取、搜索或枚举。"""
        for source, name in ((self.root / '.public-studio/undo', 'private-alias'), (self.outside, 'external-alias')):
            alias = self.root / name
            self._junction(source, alias)
            file_name = 'previous.py' if name == 'private-alias' else 'external.py'
            self.assertFalse(tools.tool_read_file(name + '/' + file_name)['success'])
            self.assertFalse(tools.tool_list_directory(name)['success'])
        result = tools.tool_search_code(self.token, '**/*.py')
        self.assertNotIn(self.token, json.dumps(result))
        names = json.dumps(tools.tool_list_directory())
        self.assertNotIn('private-alias', names)
        self.assertNotIn('external-alias', names)

    def test_hardlinked_file_alias_does_not_expose_private_data(self):
        """硬链接会失去原路径信息，默认拒绝多链接文件，保留原件。"""
        alias = self.root / 'src/ordinary.py'
        try:
            os.link(self.root / '.public-studio/undo/previous.py', alias)
        except OSError as exc:
            self.skipTest('当前文件系统不能创建硬链接：' + str(exc))
        self.assertFalse(tools.tool_read_file('src/ordinary.py')['success'])
        self.assertNotIn(self.token, json.dumps(tools.tool_search_code(self.token, '**/*.py')))


if __name__ == '__main__':
    unittest.main()
