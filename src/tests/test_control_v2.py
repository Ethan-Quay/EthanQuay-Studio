
# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_control_v2.py
import json, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from control_channel import ControlChannel, ReplayStopped, _write, read_control_state, send_control_command

class ControlV2Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name)/'control.json'
        _write(self.path, dict(protocol=2,request_id='initial',command='run',playback_speed=0,condition=None))
        self.channel=ControlChannel(self.path)
        self.channel.initialize()
    def tearDown(self): self.tmp.cleanup()
    def command(self, command=None, **options):
        send_control_command(self.path,command,**options)
        self.channel._consume()
        return read_control_state(self.path)
    def test_single_writer_ack_and_pending(self):
        before=self.path.read_bytes()
        self.channel.before_step();self.channel.after_step(1,20,{})
        self.assertEqual(self.path.read_bytes(),before)
        send_control_command(self.path,'pause')
        self.assertTrue(read_control_state(self.path)['pending'])
        self.channel._consume()
        self.assertFalse(read_control_state(self.path)['pending'])
        self.assertEqual(read_control_state(self.path)['state'],'paused')
    def test_continue_does_not_rehit_same_sustained_condition(self):
        condition={'key':'x','op':'>','value':5}
        self.command('run',condition=condition)
        self.channel.before_step();self.assertTrue(self.channel.after_step(1,20,{'x':9}))
        self.command('continue')
        self.channel.before_step();self.assertFalse(self.channel.after_step(2,40,{'x':9}))
        self.channel.before_step();self.channel.after_step(3,60,{'x':0})
        self.channel.before_step();self.assertTrue(self.channel.after_step(4,80,{'x':9}))
    def test_transient_or_partial_command_read_preserves_ack_mode_and_condition(self):
        condition={'key':'x','op':'>','value':5}
        self.command('run',condition=condition)
        ack=self.channel._ack
        for invalid in ({},{'protocol':2},{'protocol':2,'request_id':''},{'protocol':1,'request_id':'wrong'}):
            with self.subTest(snapshot=invalid),patch('control_channel._read',return_value=invalid):
                self.channel._consume()
            self.assertEqual(self.channel._ack,ack)
            self.assertEqual(self.channel._mode,'run')
            self.assertEqual(self.channel._condition['key'],'x')
        self.channel.before_step();self.assertTrue(self.channel.after_step(1,20,{'x':9}))
    def test_transient_read_during_single_step_cannot_drop_breakpoint(self):
        self.command('run',condition={'key':'x','op':'>','value':5})
        self.channel.before_step();self.assertTrue(self.channel.after_step(1,20,{'x':9}))
        self.command('step');self.channel.before_step()
        with patch('control_channel._read',return_value={}):
            self.assertTrue(self.channel.after_step(2,40,{'x':9}))
        self.command('continue');self.channel.before_step()
        self.assertFalse(self.channel.after_step(3,60,{'x':9}))
        self.assertEqual(read_control_state(self.path)['state'],'running')
    def test_continue_preserves_latch_after_manual_pause_and_step(self):
        self.command('run',condition={'key':'x','op':'>','value':5})
        self.channel.before_step();self.assertTrue(self.channel.after_step(1,20,{'x':9}))
        self.command('continue');self.channel.before_step()
        self.assertFalse(self.channel.after_step(2,40,{'x':9}))
        self.command('pause');self.command('step');self.channel.before_step()
        self.assertFalse(self.channel.after_step(3,60,{'x':9}))
        self.assertEqual(read_control_state(self.path)['state'],'paused')
        self.command('continue');self.channel.before_step()
        self.assertFalse(self.channel.after_step(4,80,{'x':9}))
        self.channel.before_step();self.channel.after_step(5,100,{'x':0})
        self.channel.before_step();self.assertTrue(self.channel.after_step(6,120,{'x':9}))
    def test_new_condition_rearms_after_previous_hit(self):
        self.command('run',condition={'key':'x','op':'>','value':5})
        self.channel.before_step();self.channel.after_step(1,20,{'x':9})
        self.command('continue');self.channel.before_step()
        self.assertFalse(self.channel.after_step(2,40,{'x':9}))
        self.command(condition={'key':'x','op':'>','value':8})
        self.channel.before_step();self.assertTrue(self.channel.after_step(3,60,{'x':9}))
    def test_sender_retries_read_without_downgrading_protocol(self):
        data=json.loads(self.path.read_text(encoding='utf-8'))
        old_request_id=data['request_id']
        with patch('control_channel._read',side_effect=[{},data]),patch('control_channel.time.sleep'):
            send_control_command(self.path,'pause')
        result=json.loads(self.path.read_text(encoding='utf-8'))
        self.assertEqual(result['protocol'],2)
        self.assertEqual(result['command'],'pause')
        self.assertNotEqual(result['request_id'],old_request_id)
    def test_unreadable_sender_never_overwrites_command(self):
        before=self.path.read_bytes()
        with patch('control_channel._read',return_value={}),patch('control_channel.time.sleep'):
            with self.assertRaisesRegex(RuntimeError,'未覆盖现有命令'):
                send_control_command(self.path,'continue')
        self.assertEqual(self.path.read_bytes(),before)
    def test_unreadable_existing_command_never_selects_legacy_protocol(self):
        with patch('control_channel._read',return_value={}):
            with self.assertRaisesRegex(RuntimeError,'拒绝误用旧协议'):
                ControlChannel(self.path)
    def test_status_survives_transient_command_read_failure(self):
        status=json.loads(self.path.with_suffix('.status.json').read_text(encoding='utf-8'))
        with patch('control_channel._read',side_effect=[{},status]):
            result=read_control_state(self.path)
        self.assertEqual(result['protocol'],2)
        self.assertEqual(result['state'],status['state'])
        self.assertTrue(result['command_unavailable'])
    def test_step_one_frame_and_configure_keeps_paused(self):
        self.command('pause')
        self.command(playback_speed=0)
        self.assertEqual(read_control_state(self.path)['state'],'paused')
        self.command('step')
        self.channel.before_step();self.channel.after_step(1,20,{})
        self.assertEqual(read_control_state(self.path)['state'],'paused')
        self.command('run');self.channel.before_step();self.channel.after_step(2,40,{})
        self.assertEqual(read_control_state(self.path)['last_seq'],2)
    def test_run_all_and_stop(self):
        self.command('run_all',condition={'key':'x','op':'>','value':0})
        self.channel.before_step();self.assertFalse(self.channel.after_step(1,20,{'x':1}))
        self.command('stop')
        with self.assertRaises(ReplayStopped):self.channel.before_step()
    def test_finish_does_not_touch_command(self):
        before=self.path.read_bytes();self.channel.finish()
        self.assertEqual(self.path.read_bytes(),before)
        self.assertEqual(read_control_state(self.path)['state'],'completed')

    def test_entrypoint_failure_is_published_not_left_running(self):
        from replay_v2 import main
        with patch('replay_v2.run',side_effect=RuntimeError('diagnostic failure')):
            with self.assertRaisesRegex(RuntimeError,'diagnostic failure'):
                main(['--asc','missing.asc','--output',str(Path(self.tmp.name)/'unused'),'--control',str(self.path)])
        state=read_control_state(self.path)
        self.assertEqual(state['state'],'failed')
        self.assertIn('diagnostic failure',state['error'])

    def test_entrypoint_stop_is_published_as_incomplete(self):
        from replay_v2 import main
        with patch('replay_v2.run',side_effect=ReplayStopped('user stop')):
            result=main(['--asc','missing.asc','--output',str(Path(self.tmp.name)/'unused'),'--control',str(self.path)])
        self.assertEqual(result,2)
        self.assertEqual(read_control_state(self.path)['state'],'stopped')
