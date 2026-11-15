# -*- coding: utf-8 -*-
"""短构建缓存隔离及失败不发布测试；仅外部工具。作者：阙华庭（Ethan Quay）。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_short_sync.py
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from sync_builder import cache_directory,build_short

class ShortSyncTests(unittest.TestCase):
    """验证目录隔离、稳定增量路径和失败时原DLL保持；真实编译另由实际EXE回归覆盖。"""
    def test_cache_is_stable_and_different_tools_are_isolated(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);a=cache_directory(root/'中文tool',root/'repo',root/'tmp');self.assertEqual(a,cache_directory(root/'中文tool',root/'repo',root/'tmp'));self.assertNotEqual(a,cache_directory(root/'other',root/'repo',root/'tmp'));self.assertTrue(a.is_relative_to(root/'tmp'))
    def test_cache_cannot_be_in_repository(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t)
            with self.assertRaisesRegex(ValueError,'正式仓库'):cache_directory(root/'tool',root/'repo',root/'repo/tmp')
    def test_failed_build_keeps_original_dll(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);tool=root/'tool';tool.mkdir();(tool/'build_v2.py').write_text('# fixture',encoding='utf-8');dll=tool/'build/v2/PUBLIC_TARGET_HostSim_v2.dll';dll.parent.mkdir(parents=True);dll.write_bytes(b'previous verified artifact')
            with patch('sync_builder.cache_directory',return_value=root/'cache'),patch('build_v2.build_v2',return_value=7),patch('build_v2.__file__',str(tool/'build_v2.py')):
                self.assertEqual(build_short(tool,root/'repo'),7);self.assertEqual(dll.read_bytes(),b'previous verified artifact');self.assertFalse((dll.parent/'manifest.json').exists())

class BuilderOriginTests(unittest.TestCase):
    def test_other_package_builder_is_rejected_before_compile_and_publish(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);tool=root/'tool';tool.mkdir();(tool/'build_v2.py').write_text('# selected builder',encoding='utf-8')
            dll=tool/'build/v2/PUBLIC_TARGET_HostSim_v2.dll';dll.parent.mkdir(parents=True);dll.write_bytes(b'previous')
            with patch('sync_builder.cache_directory',return_value=root/'cache'),patch('build_v2.__file__',str(root/'old_package/build_v2.py')),patch('build_v2.build_v2')as compile_:
                with self.assertRaisesRegex(ValueError,'构建器来源'):build_short(tool,root/'repo')
                compile_.assert_not_called()
            self.assertEqual(dll.read_bytes(),b'previous')

if __name__=='__main__':unittest.main(verbosity=2)
