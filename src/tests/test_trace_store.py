# -*- coding: utf-8 -*-

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_trace_store.py
from pathlib import Path
import json
import math
import sqlite3
import tempfile
import unittest
import zlib
from trace_store import Variable,TraceWriter,TraceReader,MAX_SAMPLE_BYTES

VARIABLES=[Variable('USS.FML1','算法距离','cm','number','当前0x300.USS_FML1_Dis'),Variable('Follow.force','强跟踪标志','','flag','当前结构只读字段'),Variable('StableDis','旧StableDis','mm','number','无当前等价字段',False)]

class TraceTests(unittest.TestCase):
    def test_live_read_flags_missing_and_completed_provenance(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'trace.sqlite3'
            with TraceWriter(path,VARIABLES,{'input_sha256':'test-only'},commit_every=2) as writer:
                writer.append(1,0,{'USS.FML1':100,'Follow.force':False})
                writer.append(2,20,{'USS.FML1':float('nan'),'Follow.force':True})
                with TraceReader(path) as reader:
                    self.assertEqual(reader.metadata()['status'],'running')
                    self.assertEqual(reader.bounds()['frames'],2)
                    self.assertIsNone(reader.at(-1));self.assertEqual(reader.at(19)['time_ms'],0)
                    self.assertIs(reader.at(0)['values']['Follow.force'],False)
                    self.assertIsNone(reader.at(20)['values']['USS.FML1']);self.assertIsNone(reader.at(20)['values']['StableDis'])
            with TraceReader(path) as reader:
                self.assertEqual(reader.metadata()['status'],'completed');self.assertEqual(reader.metadata()['frames'],2)
                self.assertEqual(reader.metadata()['provenance']['input_sha256'],'test-only')
                with self.assertRaises(sqlite3.OperationalError):reader.connection.execute('DELETE FROM samples')

    def test_existing_file_never_touched(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'trace.sqlite3';path.write_bytes(b'original')
            with self.assertRaises(FileExistsError):TraceWriter(path,VARIABLES,{})
            self.assertEqual(path.read_bytes(),b'original')

    def test_reject_unknown_unmapped_nonmonotonic_or_struct_values(self):
        with tempfile.TemporaryDirectory() as folder,TraceWriter(Path(folder)/'trace.sqlite3',VARIABLES,{}) as writer:
            writer.append(10,200,{'USS.FML1':80})
            for seq,time,values in [(11,220,{'unknown':0}),(11,220,{'StableDis':0}),(10,220,{}),(11,200,{}),(11,220,{'USS.FML1':[1]})]:
                with self.subTest(seq=seq,time=time,values=values),self.assertRaises(ValueError):writer.append(seq,time,values)

    def test_schema_duplicate_and_missing_origin(self):
        with tempfile.TemporaryDirectory() as folder:
            for variables in [VARIABLES+[VARIABLES[0]],[Variable('test','test','mm','number','')],[]]:
                with self.subTest(variables=variables),self.assertRaises(ValueError):TraceWriter(Path(folder)/'trace.sqlite3',variables,{})
            self.assertFalse((Path(folder)/'trace.sqlite3').exists())

    def test_events_separate_observation_guess_and_execution(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'trace.sqlite3'
            with TraceWriter(path,VARIABLES,{}) as writer:
                writer.append(0,0,{})
                writer.event(0,0,'flag_changed',variable='Follow.force',previous=False,current=True)
                writer.event(0,0,'odo_stalled',evidence='heuristic',note='仅候选原因')
                with self.assertRaises(ValueError):writer.event(0,0,'branch',evidence='executed')
                writer.event(0,0,'branch',evidence='executed',source_ref='synthetic_fixture.c:10',note='合成测试，不是生产执行证据')
            with TraceReader(path) as reader:
                self.assertEqual([event['evidence'] for event in reader.events()],['observed','heuristic','executed'])

    def test_exception_marks_failed_not_completed(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'trace.sqlite3'
            with self.assertRaises(RuntimeError),TraceWriter(path,VARIABLES,{}) as writer:
                writer.append(0,0,{});raise RuntimeError('synthetic failure')
            with TraceReader(path) as reader:self.assertEqual(reader.metadata()['status'],'failed')

    def test_large_history_and_bounded_curves_without_full_table_in_memory(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'trace.sqlite3'
            with TraceWriter(path,VARIABLES,{},commit_every=500) as writer:
                for seq in range(10000):writer.append(seq,seq*20,{'USS.FML1':seq,'Follow.force':seq%2==0})
            with TraceReader(path) as reader:
                curve=reader.curve(['USS.FML1'],0,200000,max_points=200)
                self.assertLessEqual(len(curve),200);self.assertEqual(curve[0],(0,[0]));self.assertEqual(curve[-1],(199980,[9999]))
                self.assertEqual(reader.at(130005)['seq'],6500)

    def test_copied_database_with_unicode_path_is_portable(self):
        import shutil
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'trace.sqlite3'
            with TraceWriter(path,VARIABLES,{}) as writer:writer.append(0,0,{'USS.FML1':10})
            target=Path(folder)/'中文 空格目录';target.mkdir();moved=target/'记录.sqlite3';shutil.copyfile(path,moved)
            with TraceReader(moved) as reader:self.assertEqual(reader.at(0)['values']['USS.FML1'],10)

    def test_corrupt_frame_and_compression_bomb_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'trace.sqlite3'
            with TraceWriter(path,VARIABLES,{}) as writer:writer.append(0,0,{})
            db=sqlite3.connect(path)
            try:db.execute('UPDATE samples SET data=?',(zlib.compress(b' '* (MAX_SAMPLE_BYTES+10)),));db.commit()
            finally:db.close()
            with TraceReader(path) as reader:
                with self.assertRaisesRegex(ValueError,'解压'):reader.at(0)

if __name__=='__main__':unittest.main()
