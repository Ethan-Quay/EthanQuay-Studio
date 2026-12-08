# -*- coding: utf-8 -*-
"""合成命名/追溯/去重测试，不代替原Log算法验证。作者：阙华庭（Ethan Quay）。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_output_naming.py
import argparse
import csv
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from output_naming import safe_label,common_input_root,describe_source,case_directory,asc_names
from batch_replay_v2 import batch


class NamingTests(unittest.TestCase):
    def test_name_keeps_scene_and_source(self):
        source=Path('10cm路沿')/'Log_20260403_084607.asc'
        self.assertEqual(asc_names(source)['asc_new'],'10cm路沿__Log_20260403_084607_NewLog.asc')
        self.assertEqual(asc_names(source)['asc_input'],'10cm路沿__Log_20260403_084607_InputOnly.asc')

    def test_gui_multiselect_context(self):
        root=Path(tempfile.gettempdir())/'场景根'
        sources=[root/'pvc'/'同名.asc',root/'地锁'/'右拨入'/'同名.asc']
        common=common_input_root(sources)
        self.assertEqual(common,root.resolve())
        identities=[describe_source(p,common) for p in sources]
        self.assertEqual([x['scene'] for x in identities],['pvc','地锁__右拨入'])
        self.assertNotEqual(asc_names(sources[0],identities[0]['scene']),asc_names(sources[1],identities[1]['scene']))

    def test_single_scene_and_external_source(self):
        source=Path(tempfile.gettempdir())/'pvc'/'样本.ASC'
        self.assertEqual(describe_source(source,common_input_root([source]))['scene'],'pvc')
        identity=describe_source(source,Path(tempfile.gettempdir())/'无关目录')
        self.assertEqual(identity['scene'],'pvc');self.assertTrue(Path(identity['input_relative']).is_absolute())

    def test_safe_reserved_long_collision(self):
        self.assertNotEqual(safe_label('CON'),'CON')
        for value in ['a:b','a/b','..','=formula','汉'*200]:
            result=safe_label(value,40)
            self.assertLessEqual(len(result),40)
            self.assertFalse(any(x in result for x in '<>:"/\\|?*'))
            self.assertFalse(result.endswith(('.', ' ')))
        self.assertNotEqual(safe_label('a:b'),safe_label('a/b'))
        self.assertNotEqual(safe_label('汉'*200+'a'),safe_label('汉'*200+'b'))
        with self.assertRaises(ValueError):safe_label('x',5)

    def test_case_sequence_and_contract(self):
        identity={'scene':'汉'*200,'source_stem':'样本'*100}
        a=case_directory(1,identity,'strict');b=case_directory(2,identity,'strict')
        self.assertLessEqual(len(a),112);self.assertNotEqual(a,b)
        with self.assertRaises(ValueError):case_directory(0,identity,'strict')
        with self.assertRaises(ValueError):case_directory(1,identity,'unknown')

    def _batch_case(self, outputs, fail=False, timeout=False):
        """合成三个输入（一个重复），伪子进程仅验证命名/索引，不伪造算法验收。"""
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);sources=[]
            for scene,content in [('pvc',b'one'),('地锁',b'two'),('重复录制',b'one')]:
                p=root/'input'/scene/'同名.asc';p.parent.mkdir(parents=True);p.write_bytes(content);sources.append(p)
            original=[p.read_bytes() for p in sources];out=root/'output'
            calls=[]
            def child(cmd,**kwargs):
                calls.append(cmd)
                if timeout:raise subprocess.TimeoutExpired(cmd,1)
                result=Path(cmd[cmd.index('--output')+1]);result.mkdir()
                if fail:return subprocess.CompletedProcess(cmd,1,'','synthetic failure')
                src=Path(cmd[cmd.index('--asc')+1]);scene=cmd[cmd.index('--source-scene')+1]
                selected=cmd[cmd.index('--outputs')+1].split(',');files={k:v for k,v in asc_names(src,scene).items() if k in selected}
                for name in files.values():(result/name).write_text('synthetic ASC naming fixture',encoding='ascii')
                (result/'summary.json').write_text(json.dumps({'status':'completed_with_coverage_gaps','asc_files':files,'ticks':1,'retained_input_frames':1,'checks':{'original_eight_features_complete':False}}),encoding='utf-8')
                return subprocess.CompletedProcess(cmd,0,'fixture naming only','')
            args=argparse.Namespace(files=sources,input_root=None,representative=False,limit=None,output=out,profile='controlled',dbc=None,timeout=1,outputs=outputs)
            with patch('batch_replay_v2.subprocess.run',side_effect=child):code=batch(args)
            summary=json.loads((out/'batch_summary.json').read_text(encoding='utf-8'))
            self.assertEqual(summary['selected'],3);self.assertEqual(summary['unique'],2);self.assertEqual(summary['duplicates'],1)
            self.assertEqual(len(summary['results']),3);self.assertEqual(len(calls),2)
            records=summary['results'];self.assertEqual(records[2]['status'],'duplicate');self.assertEqual(records[2]['duplicate_of'],str(sources[0]))
            self.assertEqual(records[2]['newlog'],records[0]['newlog']);self.assertEqual(records[2]['output'],records[0]['output'])
            with (out/'NewLog来源索引.csv').open(encoding='utf-8-sig',newline='') as stream:rows=list(csv.DictReader(stream))
            self.assertEqual(len(rows),3);self.assertEqual(rows[2]['原Log完整路径'],str(sources[2]));self.assertEqual(rows[2]['重复来源（复用）'],str(sources[0]))
            self.assertEqual([p.read_bytes() for p in sources],original)
            if fail or timeout:
                self.assertEqual(code,1);self.assertEqual(summary['failed'],2);self.assertTrue(all(x['newlog'] is None for x in records))
            else:
                self.assertEqual(code,0);self.assertIn('pvc__同名',Path(records[0]['output']).name)
                if 'asc_new' in outputs:
                    self.assertTrue(Path(records[0]['newlog']).is_file());self.assertIn('pvc__同名_NewLog.asc',records[0]['newlog'])
                    self.assertNotEqual(Path(records[0]['newlog']).name,Path(records[1]['newlog']).name)
                else:self.assertTrue(all(x['newlog'] is None for x in records))
            if 'batch_overview' in outputs:
                from openpyxl import load_workbook
                book=load_workbook(out/'批次总览.xlsx',read_only=True,data_only=True)
                sheet=book['案例结果'];self.assertEqual(sheet.max_row,4);self.assertEqual(sheet.cell(1,8).value,'NewLog文件')
                self.assertEqual(sheet.cell(4,8).value,records[0]['newlog']);book.close()

    def test_batch_names_duplicates_and_index(self):self._batch_case(['asc_new','asc_input','batch_overview'])
    def test_summary_only_index_no_false_asc(self):self._batch_case([])
    def test_failed_duplicate_keeps_failure(self):self._batch_case(['asc_new'],fail=True)
    def test_timeout_no_false_link(self):self._batch_case(['asc_new'],timeout=True)

if __name__=='__main__':unittest.main(verbosity=2)
