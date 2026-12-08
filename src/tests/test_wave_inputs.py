
# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_wave_inputs.py
import unittest
from wave_inputs import decode_vehicle,decode_raw,WaveInputs,display_status,inspect_wave_frames
from types import SimpleNamespace


def vehicle(mode=0,actual=4,valid=True):
    b=bytearray(64);b[55]=mode<<6;b[18]=(actual&4)<<5
    b[63]=0x10|(4 if valid else 0)|(actual&3)
    return bytes(b)


def raw(mode=0,meas=0,valid=True):
    b=bytearray(64);b[0]=(meas<<3)|(0x80 if valid else 0);b[63]=mode
    return bytes(b)


class FakeHost:
    def __init__(self):self.mode=0;self.calls=[]
    def wave_mode(self,mode,ms):self.mode=mode;self.calls.append((mode,ms))
    def read_wave_mode(self):return [self.mode,self.mode]


class WaveInputTests(unittest.TestCase):
    def test_legacy_zero_is_missing_not_low(self):
        self.assertIsNone(decode_vehicle(bytes(64)))
    def test_legacy_nonzero_without_marker_is_missing(self):
        b=bytearray(64);b[55]=0xC0;b[63]=3
        self.assertIsNone(decode_vehicle(b))
    def test_all_valid_profiles_decode_without_enum_cast(self):
        for mode,actual in [(0,4),(1,5),(0,6),(2,2),(3,3),(0,1),(2,1)]:
            with self.subTest(mode=mode,actual=actual):
                result=decode_vehicle(vehicle(mode,actual))
                self.assertTrue(result['valid']);self.assertEqual(result['mode'],mode)
                self.assertEqual(result['actual_operating_mode'],actual)
    def test_profile_and_threshold_conflict_is_invalid(self):
        self.assertFalse(decode_vehicle(vehicle(1,2))['valid'])
    def test_default_and_unsupported_profile_not_confirmed(self):
        for actual in (0,7):self.assertFalse(decode_vehicle(vehicle(0,actual))['valid'])
    def test_invalid_marker_does_not_trust_zero_mode(self):
        self.assertFalse(decode_vehicle(vehicle(0,4,False))['valid'])
    def test_wrong_lengths_rejected(self):
        for f in (decode_raw,decode_vehicle):
            with self.assertRaises(ValueError):f(bytes(63))
    def test_raw_shape_and_threshold_are_distinct(self):
        self.assertTrue(decode_raw(raw(2,1))['valid'])
        self.assertFalse(decode_raw(raw(2,0))['valid'])
        self.assertFalse(decode_raw(raw(0,2))['valid'])
    def test_no_future_fill_and_timeout_boundary(self):
        w=WaveInputs();w.vehicle(vehicle(),100)
        self.assertFalse(w.at(99)['valid']);self.assertTrue(w.at(300)['valid'])
        self.assertFalse(w.at(301)['valid'])
    def test_legacy_frame_revokes_prior_evidence(self):
        w=WaveInputs();w.vehicle(vehicle(),0);w.vehicle(bytes(64),20)
        self.assertFalse(w.at(20)['valid'])
    def test_missing_does_not_write_a_default_mode(self):
        w=WaveInputs();h=FakeHost();w.before_tick(0,h);v=w.after_tick(0,h)
        self.assertEqual(h.calls,[]);self.assertIsNone(v['wave.recorded_mode'])
        self.assertEqual(v['wave.rte_mode'],0);self.assertEqual(v['wave.valid'],0)
    def test_switches_recorded_values_and_counts(self):
        w=WaveInputs(preflight={'protocol_frames':2});h=FakeHost()
        for ms,mode in [(0,0),(20,1)]:
            w.vehicle(vehicle(mode),ms);w.raw(raw(mode),ms,'FML')
            w.before_tick(ms,h);v=w.after_tick(ms,h)
        self.assertEqual(h.calls,[(0,0),(1,20)]);self.assertEqual(v['wave.mode_changes'],1)
        self.assertTrue(w.summary()['input_mode_coverage_complete'])
        self.assertFalse(w.summary()['vehicle_fidelity_accepted'])
    def test_raw_mismatch_is_not_hidden(self):
        w=WaveInputs();w.vehicle(vehicle(1),0);w.raw(raw(0),0,'FML')
        self.assertEqual(w.counters['raw_mode_mismatches'],1)
        self.assertFalse(w.summary()['input_mode_coverage_complete'])
    def test_required_raw_mismatch_rejected(self):
        w=WaveInputs(require=True);w.vehicle(vehicle(1),0)
        with self.assertRaisesRegex(ValueError,'同代次'):w.raw(raw(),0,'FML')
    def test_required_unmarked_raw_rejected(self):
        w=WaveInputs(require=True);w.vehicle(vehicle(),0)
        with self.assertRaises(ValueError):w.raw(raw(valid=False),0,'FML')
    def test_required_missing_active_mode_rejected(self):
        w=WaveInputs(require=True);w.counters['raw_frames']=1
        with self.assertRaisesRegex(ValueError,'不可验收'):w.before_tick(0,FakeHost())
    def test_required_allows_preinput_warmup_but_never_marks_it_valid(self):
        w=WaveInputs(require=True);h=FakeHost();w.before_tick(0,h)
        self.assertEqual(w.after_tick(0,h)['wave.valid'],0)
    def test_required_mode3_not_silently_remapped(self):
        w=WaveInputs(require=True);w.vehicle(vehicle(3,3),0)
        with self.assertRaisesRegex(ValueError,'模式3'):w.before_tick(0,FakeHost())
    def test_diagnostic_mode3_is_recorded_and_flagged(self):
        w=WaveInputs();w.vehicle(vehicle(3,3),0);h=FakeHost();w.before_tick(0,h)
        v=w.after_tick(0,h);self.assertEqual(h.mode,3)
        self.assertEqual(v['wave.selection_review_required'],1)
        self.assertTrue(w.summary()['mode3_table_review_required'])
    def test_writer_or_consumer_divergence_is_error(self):
        class BadHost(FakeHost):
            def read_wave_mode(self):return [self.mode,1-self.mode]
        w=WaveInputs();h=BadHost();w.vehicle(vehicle(),0);w.before_tick(0,h)
        with self.assertRaisesRegex(RuntimeError,'不一致'):w.after_tick(0,h)
    def test_legacy_dll_cannot_be_mislabeled_valid(self):
        w=WaveInputs();h=FakeHost();h.read_wave_mode=lambda:None
        w.before_tick(0,h);self.assertEqual(w.after_tick(0,h)['wave.valid'],0)
    def test_selected_row_drives_status_not_current_dll(self):
        self.assertIn('没有模式来源',display_status({})[0])
        self.assertFalse(display_status({'wave.valid':0,'wave.rte_mode':0})[1])
        label,ok=display_status({'wave.valid':1,'wave.recorded_mode':1,'wave.actual_operating_mode':4})
        self.assertTrue(ok);self.assertIn('高定频',label);self.assertIn('STD低速',label)
    def test_mode3_and_mismatch_render_warning(self):
        self.assertFalse(display_status({'wave.valid':1,'wave.selection_review_required':1})[1])
        self.assertFalse(display_status({'wave.valid':1,'wave.raw_mode_mismatches':1})[1])
        self.assertFalse(display_status({'wave.valid':1,'wave.unconfirmed_raw_frames':1})[1])
    def test_preflight_uses_selected_channel_only(self):
        frames=[SimpleNamespace(channel=c,ident=0x6F3,payload=p)for c,p in [(1,bytes(64)),(2,vehicle())]]
        self.assertEqual(inspect_wave_frames(frames,1),{'vehicle_frames':1})
        self.assertEqual(inspect_wave_frames(frames,2)['valid_frames'],1)


if __name__=='__main__':unittest.main()
