# -*- coding: utf-8 -*-

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_control_channel.py
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from control_channel import ControlChannel,ReplayStopped,condition_matches,parse_condition

class ControlTests(unittest.TestCase):
    def test_parse_and_match(self):
        condition=parse_condition('algorithm.USS_FML1_Dis > 200')
        self.assertEqual(condition['key'],'algorithm.USS_FML1_Dis')
        self.assertTrue(condition_matches(condition,{'algorithm.USS_FML1_Dis':251}))
        self.assertFalse(condition_matches(condition,{'algorithm.USS_FML1_Dis':199}))

    def test_step_waits_then_releases_one_boundary(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'control.json'; channel=ControlChannel(path); channel.initialize()
            path.write_text(json.dumps({'protocol':1,'command':'step','state':'paused','condition':None}),encoding='utf-8')
            channel.before_step(); channel.after_step(4,80,{'x':1})
            data=json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(data['command'],'pause');self.assertEqual(data['state'],'paused');self.assertEqual(data['last_time_ms'],80)

    def test_pause_then_continue(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'control.json'; channel=ControlChannel(path); channel.initialize()
            path.write_text(json.dumps({'protocol':1,'command':'pause','state':'paused'}),encoding='utf-8')
            done=[]
            thread=threading.Thread(target=lambda:(channel.before_step(),done.append(True)))
            thread.start();time.sleep(0.12);self.assertFalse(done)
            path.write_text(json.dumps({'protocol':1,'command':'run','state':'paused'}),encoding='utf-8');thread.join(1)
            self.assertEqual(done,[True])

    def test_ignore_condition_stays_active_until_false(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'control.json';channel=ControlChannel(path)
            channel.initialize(condition={'key':'x','op':'>','value':10})
            path.write_text(json.dumps({'protocol':1,'command':'continue_ignore','state':'condition_hit','condition':{'key':'x','op':'>','value':10}}),encoding='utf-8')
            channel.before_step();self.assertFalse(channel.after_step(1,20,{'x':20}))
            channel.before_step();self.assertFalse(channel.after_step(2,40,{'x':21}))
            data=json.loads(path.read_text(encoding='utf-8'));self.assertEqual(data['command'],'continue_ignore');self.assertEqual(data['last_seq'],2)
            channel.before_step();self.assertFalse(channel.after_step(3,60,{'x':5}))
            data=json.loads(path.read_text(encoding='utf-8'));self.assertEqual(data['command'],'run')
            channel.before_step();self.assertTrue(channel.after_step(4,80,{'x':30}))

    def test_condition_hit_is_stable_until_user_resumes(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'control.json';channel=ControlChannel(path)
            channel.initialize(condition={'key':'x','op':'>','value':10})
            channel.before_step();self.assertTrue(channel.after_step(4,80,{'x':20}))
            done=[]
            thread=threading.Thread(target=lambda:(channel.before_step(),done.append(True)),daemon=True)
            thread.start()
            try:
                time.sleep(0.18)
                self.assertEqual(channel.data()['state'],'condition_hit')
                self.assertEqual(channel.data()['condition_hit']['seq'],4)
                self.assertFalse(done)
            finally:
                data=channel.data();data['command']='continue_ignore'
                path.write_text(json.dumps(data),encoding='utf-8');thread.join(2)
            self.assertEqual(done,[True])
            self.assertFalse(channel.after_step(5,100,{'x':21}))
            self.assertEqual(channel.data()['last_seq'],5)

    def test_stop_raises(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'control.json';channel=ControlChannel(path);path.write_text(json.dumps({'command':'stop'}),encoding='utf-8')
            with self.assertRaises(ReplayStopped):channel.before_step()
            self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['state'],'stopped')

    def test_concurrent_updates_do_not_fail_on_windows_replace(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'control.json'
            channel=ControlChannel(path)
            channel.initialize()
            errors=[]
            def update(worker):
                try:
                    for index in range(30):
                        channel._update(worker=worker, index=index)
                except Exception as error:
                    errors.append(error)
            threads=[threading.Thread(target=update,args=(worker,)) for worker in range(4)]
            for thread in threads: thread.start()
            for thread in threads: thread.join()
            self.assertEqual(errors,[])
            self.assertIsInstance(json.loads(path.read_text(encoding='utf-8')),dict)
            self.assertEqual(list(path.parent.glob('*.tmp')),[])

if __name__=='__main__':unittest.main(verbosity=2)
