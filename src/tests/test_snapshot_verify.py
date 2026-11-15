# -*- coding: utf-8 -*-
"""冻结EXE源码完整性校验测试；只读哈希门禁，不解密保护文件。作者：阙华庭（Ethan Quay）。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_snapshot_verify.py
from pathlib import Path
import hashlib
import tempfile
import unittest
from snapshot_verify import file_digest,require_digest

class SnapshotVerifyTests(unittest.TestCase):
    def test_raw_digest_matches_original_bytes(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"中文.h";data=b"%TSD-Header-###%\xbf\xa0\x87";path.write_bytes(data)
            self.assertEqual(file_digest(path),hashlib.sha256(data).hexdigest())

    def test_protection_mismatch_explains_actual_path_and_header(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"bad.h";path.write_bytes(b"%TSD-Header-###%\x00")
            with self.assertRaisesRegex(ValueError,"读取到文件保护容器"):
                require_digest(path,"0"*64,"编译快照变化")

    def test_exact_digest_passes_without_rewriting(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"source.c";data=b"int value;\r\n";path.write_bytes(data);expected=hashlib.sha256(data).hexdigest()
            self.assertEqual(require_digest(path,expected,"编译快照变化"),expected)
            self.assertEqual(path.read_bytes(),data)

if __name__=="__main__":unittest.main()
