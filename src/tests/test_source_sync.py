# -*- coding: utf-8 -*-
"""源码同步编码/解释器/失败传播测试；仅外部工具。作者：阙华庭（Ethan Quay）。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_source_sync.py
from pathlib import Path
import io
import os
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from build import text_bytes,read_source,SourceReadError
from sync_runtime import clean_environment,resolve_python,run_sync,compiler_version


class SourceSyncTests(unittest.TestCase):
    """明确保护容器与字符编码的边界；不使用真实加密文件，不模拟正式算法成功。"""
    def test_utf8_no_line_reformatting(self):
        data='// 中文\r\nint x;\n'.encode('utf-8');self.assertEqual(text_bytes(data),(data,'utf-8'))
    def test_utf8_bom(self):
        self.assertEqual(text_bytes(b'\xef\xbb\xbfint x;'),(b'int x;','utf-8'))
    def test_gb18030_preserves_text(self):
        data='// 中文\r\n'.encode('gb18030');self.assertEqual(text_bytes(data),('// 中文\r\n'.encode('utf-8'),'gb18030'))
    def test_protection_header_is_not_decoded(self):
        with self.assertRaisesRegex(SourceReadError,'SOURCE_PROTECTION_HEADER.*sample.h'):
            text_bytes(b'%TSD-Header-###%'+bytes([191,241]),Path('sample.h'))
    def test_bad_bytes_report_source(self):
        with self.assertRaisesRegex(SourceReadError,'SOURCE_ENCODING_ERROR.*broken.c'):
            text_bytes(b'\xff\xff',Path('broken.c'))
    def test_read_source_does_not_write(self):
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/'sample.h';original=b'int value;\r\n';path.write_bytes(original)
            self.assertEqual(read_source(path),(original,original,'utf-8'));self.assertEqual(path.read_bytes(),original)
    def test_child_environment_removes_bundle_python(self):
        with patch.dict(os.environ,{'PYTHONHOME':'bundle','PYTHONPATH':'bundle','PUBLIC_SIM_GCC':'gcc'}):
            env=clean_environment();self.assertNotIn('PYTHONHOME',env);self.assertNotIn('PYTHONPATH',env);self.assertEqual(env['PUBLIC_SIM_GCC'],'gcc')
    def test_selected_toolchain_paths_only_change_child_environment(self):
        with patch.dict(os.environ,{'PATH':'system-path','PYTHONHOME':'bundle','PUBLIC_SIM_GCC':'selected-gcc'}):
            before=dict(os.environ)
            env=clean_environment((Path('selected gcc/bin'),Path('selected git/cmd')))
            self.assertEqual(env['PATH'],os.pathsep.join(['selected gcc/bin','selected git/cmd','system-path']).replace('/',os.sep))
            self.assertEqual(dict(os.environ),before)
            self.assertEqual(env['PUBLIC_SIM_GCC'],'selected-gcc');self.assertNotIn('PYTHONHOME',env)
    def test_selected_toolchain_paths_deduplicate(self):
        with patch.dict(os.environ,{'PATH':'system-path'}):
            env=clean_environment((Path('gcc/bin'),Path('gcc/bin')))
            self.assertEqual(env['PATH'],str(Path('gcc/bin'))+os.pathsep+'system-path')
    @unittest.skipUnless(os.name == 'posix', '仅检查 POSIX 虚拟环境')
    def test_posix_python_keeps_environment(self):
        """显式解释器应通过实际版本查询，保留虚拟环境入口。非可执行文件和错误名称不回退。"""
        import sys
        from sync_runtime import probe_python
        public_path = Path(sys.executable)
        public_python, public_info = probe_python(public_path)
        self.assertEqual(public_python, public_path)
        self.assertEqual(public_info['version'], list(sys.version_info[:3]))
        with tempfile.TemporaryDirectory() as public_tmp:
            public_bad = Path(public_tmp) / 'python'
            public_bad.touch()
            public_other = public_bad.with_name('other')
            public_other.symlink_to(public_path)
            for public_candidate in (public_bad, public_other, Path('python')):
                with self.assertRaises(ValueError):
                    resolve_python(public_tmp, str(public_candidate))

    def test_explicit_python_error_is_not_fallback(self):
        with patch('sync_runtime.probe_python',side_effect=ValueError('specified')) as probe:
            with self.assertRaisesRegex(ValueError,'specified'):resolve_python(Path.cwd(),'explicit-python')
            probe.assert_called_once_with('explicit-python')
    def test_no_python_reports_action(self):
        with patch('sync_runtime.Path.is_file',return_value=False):
            with self.assertRaisesRegex(RuntimeError,'工具链与配置'):resolve_python(Path.cwd())
    def test_sync_exit_failure_and_paths_are_forwarded(self):
        with tempfile.TemporaryDirectory() as temporary:
            tool=Path(temporary)/'tool with spaces';repo=Path(temporary)/'正式仓库';tool.mkdir();repo.mkdir();(tool/'sync_builder.py').write_text('# test',encoding='utf-8');log=io.StringIO()
            python=Path('PUBLIC_ROOT/Python/python.exe')
            with patch('sync_runtime.resolve_toolchain',return_value=(Path('gcc.exe'),Path('git.exe'),'x86_64-w64-mingw32')),patch('sync_runtime.resolve_python',return_value=(python,{'version':[3,10,0],'bits':64})),patch('sync_runtime.subprocess.run',return_value=subprocess.CompletedProcess([],7)) as runner:
                self.assertEqual(run_sync(tool,repo,'',log),7)
                self.assertEqual(runner.call_args.args[0],[str(python),'-u',str(tool.resolve()/'sync_builder.py'),'--repo',str(repo.resolve())]);self.assertNotIn('shell',runner.call_args.kwargs)
                self.assertIn('SYNC_BUILD_EXIT_CODE 7',log.getvalue())
    def test_sync_cannot_write_formal_tree(self):
        with tempfile.TemporaryDirectory() as temporary:
            repo=Path(temporary)
            with self.assertRaisesRegex(ValueError,'不得位于'):run_sync(repo/'nested',repo,'',io.StringIO())

    def test_compiler_empty_banner_uses_real_dump_version(self):
        with patch('sync_runtime.subprocess.run',side_effect=[subprocess.CompletedProcess([],0,'',''),subprocess.CompletedProcess([],0,'13.2.0\n','')]) as runner:
            self.assertEqual(compiler_version('gcc.exe'),'13.2.0');self.assertEqual(runner.call_args.args[0],['gcc.exe','-dumpfullversion','-dumpversion'])
    def test_compiler_all_empty_fails_explicitly(self):
        with patch('sync_runtime.subprocess.run',return_value=subprocess.CompletedProcess([],0,'','')):
            with self.assertRaisesRegex(RuntimeError,'版本信息为空'):compiler_version('gcc.exe')
    def test_compiler_nonzero_fails_without_guessing(self):
        with patch('sync_runtime.subprocess.run',return_value=subprocess.CompletedProcess([],5,'','blocked')):
            with self.assertRaisesRegex(RuntimeError,'退出码5'):compiler_version('gcc.exe')

if __name__=='__main__':unittest.main(verbosity=2)
