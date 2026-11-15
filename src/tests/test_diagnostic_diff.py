# -*- coding: utf-8 -*-

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_diagnostic_diff.py
import json
import os
import tempfile
import unittest
from unittest.mock import patch
import importlib.util
from pathlib import Path
from trace_store import Variable,TraceWriter,TraceReader
from diagnostic_diff import compare_traces, _publish_staged_directory

@unittest.skipUnless(importlib.util.find_spec('openpyxl'),'openpyxl is required for Excel diff export')
class DiffTests(unittest.TestCase):
    def _make(self, folder, name, second):
        path=Path(folder)/name
        variables=[Variable('time_ms','时间','ms','number','test'),Variable('x','距离','mm','number','test'),Variable('flag','标志','','flag','test')]
        with TraceWriter(path,variables,{'source':{'原Log_SHA256':'input-'+name,'DLL_SHA256':'dll-'+name}}) as writer:
            writer.append(0,0,{'time_ms':0,'x':100,'flag':0})
            writer.append(1,20,{'time_ms':20,'x':200 if second else 100,'flag':1 if second else 0})
        return path
    def test_compare_writes_json_and_excel(self):
        with tempfile.TemporaryDirectory() as folder:
            baseline=self._make(folder,'base.sqlite3',False);candidate=self._make(folder,'cand.sqlite3',True);out=Path(folder)/'diff'
            summary=compare_traces(baseline,candidate,out)
            self.assertEqual(summary['alignment']['matched_frames'],2);self.assertEqual(summary['different_variable_count'],2);self.assertEqual(summary['different_cell_count'],2)
            self.assertTrue((out/'diff_summary.json').is_file());self.assertTrue((out/'diff_summary.xlsx').is_file())
            self.assertEqual(summary['input_sha256']['baseline'],'input-base.sqlite3')
    def test_existing_output_protected(self):
        with tempfile.TemporaryDirectory() as folder:
            base=self._make(folder,'base.sqlite3',False);cand=self._make(folder,'cand.sqlite3',False);out=Path(folder)/'diff';out.mkdir()
            with self.assertRaises(FileExistsError):compare_traces(base,cand,out)

    def test_publish_retries_transient_permission_error(self):
        """瞬时拒绝只重试目录重命名，成功后完整结果可读且无暂存残留。"""
        with tempfile.TemporaryDirectory() as folder:
            stage=Path(folder)/'stage';stage.mkdir();(stage/'ready').write_text('complete',encoding='utf-8')
            output=Path(folder)/'output';real_rename=os.rename;calls=[]
            def rename_once(source,destination):
                """第一次模拟Windows占用，第二次执行真实原子目录发布。"""
                calls.append((source,destination))
                if len(calls)==1:raise PermissionError(5,'access denied',str(source))
                return real_rename(source,destination)
            with patch('diagnostic_diff.os.rename',side_effect=rename_once),patch('diagnostic_diff.time.sleep'):
                _publish_staged_directory(stage,output)
            self.assertEqual(len(calls),2)
            self.assertFalse(stage.exists())
            self.assertEqual((output/'ready').read_text(encoding='utf-8'),'complete')

    def test_publish_rejects_concurrent_destination_without_overwrite(self):
        """在重命名期间创建竞争目标，拒绝覆盖且保留双方原始内容。"""
        with tempfile.TemporaryDirectory() as folder:
            stage=Path(folder)/'stage';stage.mkdir();(stage/'ready').write_text('complete',encoding='utf-8')
            output=Path(folder)/'output'
            def concurrent_rename(source,destination):
                """模拟检查后被另一作业占用目标路径，Windows报告拒绝访问。"""
                output.mkdir();(output/'owner').write_text('other task',encoding='utf-8')
                raise PermissionError(5,'access denied',str(source))
            with patch('diagnostic_diff.os.rename',side_effect=concurrent_rename):
                with self.assertRaises(FileExistsError):_publish_staged_directory(stage,output)
            self.assertTrue((stage/'ready').is_file())
            self.assertEqual((output/'owner').read_text(encoding='utf-8'),'other task')

    def test_failed_publish_removes_staging_and_never_leaves_output(self):
        """永久发布失败向上传播，清理暂存且不暴露任何半成品结果目录。"""
        with tempfile.TemporaryDirectory() as folder:
            baseline=self._make(folder,'base.sqlite3',False);candidate=self._make(folder,'cand.sqlite3',True)
            output=Path(folder)/'diff'
            with patch('diagnostic_diff.os.rename',side_effect=PermissionError(5,'access denied')),patch('diagnostic_diff.time.sleep'):
                with self.assertRaises(PermissionError):compare_traces(baseline,candidate,output)
            self.assertFalse(output.exists())
            self.assertEqual(list(Path(folder).glob('.public-diff-*')),[])

if __name__=='__main__':unittest.main(verbosity=2)
