# -*- coding: utf-8 -*-
"""ASC contract regression: synthetic format cases, not vehicle correctness."""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_asc_io.py
from pathlib import Path
import tempfile
import unittest
from asc_io import iter_frames, inspect_asc, format_frame, MAX_TIME_S

class AscTests(unittest.TestCase):
    def parse(self, text):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'input.asc';path.write_bytes(text.encode('ascii'))
            return list(iter_frames(path))

    def test_private_preserves_channel_direction_and_raw_line(self):
        line=format_frame(0.001,0x6F3,bytes(range(64)),channel=2,direction='Tx')
        frame=self.parse(line)[0]
        self.assertEqual((frame.channel,frame.direction,frame.ident,frame.payload),(2,'Tx',0x6F3,bytes(range(64))))
        self.assertEqual(frame.original,line.encode('ascii'))

    def test_standard_hex_dlc_metadata_and_events(self):
        payload=' '.join(f'{value:02X}' for value in range(64))
        text='date Mon Oct 12 14:30:24.299 2026\nbase hex timestamps absolute\ninternal events logged\nBegin Triggerblock Thu Jan 01 08:00:00.0 1970\n0.000000 Start of measurement\n'
        text+=f'0.000000 CANFD 2 Rx 6F3 0 0 f 64 {payload} 0 0 1000 0 0 0 0 0\nEnd TriggerBlock\n'
        frames=self.parse(text)
        self.assertEqual(len(frames),1);self.assertEqual(frames[0].payload,bytes(range(64)));self.assertEqual(frames[0].channel,2)

    def test_decimal_export_preserves_header_base(self):
        frame=self.parse('base dec timestamps absolute\n'+format_frame(.1,0x6F3,bytes(range(64)),channel=2,base=10))[0]
        self.assertEqual((frame.ident,frame.payload),(0x6F3,bytes(range(64))))

    def test_actual_python_can_writer(self):
        import can
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'standard.asc'
            with can.ASCWriter(str(path)) as writer:
                writer.on_message_received(can.Message(timestamp=10,arbitration_id=0x6F3,is_extended_id=False,is_fd=True,data=bytes(range(64)),channel=1))
                writer.on_message_received(can.Message(timestamp=10.02,arbitration_id=0x304,is_extended_id=False,data=bytes(range(8)),channel=1))
            frames=list(iter_frames(path))
            self.assertEqual([f.channel for f in frames],[2,2]);self.assertEqual([f.payload for f in frames],[bytes(range(64)),bytes(range(8))])
            self.assertAlmostEqual(frames[1].timestamp,0.02)

    def test_symbolic_standard_name_and_extended_id(self):
        frame=self.parse('0 CANFD 1 Rx 1234567x Symbol_Name 0 0 1 1 7F\n')[0]
        self.assertEqual(frame.ident,0x1234567);self.assertTrue(frame.extended)

    def test_classic_and_decimal(self):
        frames=self.parse('base dec timestamps absolute\n0.2 1 772 Rx d 2 0 255\n')
        self.assertEqual((frames[0].ident,frames[0].payload),(772,b'\x00\xff'))

    def test_invalid_time_never_silently_skipped(self):
        for timestamp in ['-0.1','NaN','inf','Infinity','9'*400+'.0',str(MAX_TIME_S+1),'bad']:
            with self.subTest(timestamp=timestamp),self.assertRaisesRegex(ValueError,'时间戳'):
                self.parse(timestamp+' CANFD 1 301 Rx 1 0 d 0 0\n')

    def test_timing_range_and_equal_times(self):
        frames=self.parse(format_frame(0,0x304,b'')+format_frame(0,0x304,b''))
        self.assertEqual(len(frames),2)
        with self.assertRaisesRegex(ValueError,'倒退'):self.parse(format_frame(1,0x304,b'')+format_frame(.9,0x304,b''))

    def test_reject_bad_dlc_payload_metadata_and_id(self):
        for line in ['0 CANFD 1 301 Rx 1 0 d 15 2 01 02', '0 CANFD 1 301 Rx 1 0 d 1 1 100', '0 CANFD 1 301 Rx 1 0 d 1 1 00 00', '0 CANFD 1 Rx 301 0 0 1 1 00 00', '0 CANFD 0 301 Rx 1 0 d 0 0', '0 CANFD 1 FFFFFFFF Rx 1 0 d 0 0', '0 CANFD 1 ErrorFrame']:
            with self.subTest(line=line),self.assertRaises(ValueError):self.parse(line+'\n')

    def test_relative_or_multiple_blocks_are_not_guessed(self):
        with self.assertRaisesRegex(ValueError,'relative'):self.parse('base hex timestamps relative\n0 CANFD 1 301 Rx 1 0 d 0 0\n')
        with self.assertRaisesRegex(ValueError,'多触发块'):self.parse('Begin Triggerblock A\n'+format_frame(0,0x304,b'')+'End TriggerBlock\nBegin Triggerblock B\n')

    def test_inspection_missing_input_and_explicit_bus(self):
        lengths={0x6F3:64,0x6F4:64}
        def inspect(text,channel=None):
            with tempfile.TemporaryDirectory() as folder:
                path=Path(folder)/'input.asc';path.write_text(text,encoding='ascii')
                return inspect_asc(path,input_lengths=lengths,raw_ids={0x6F4},vehicle_ids={0x6F3},channel=channel)
        with self.assertRaisesRegex(ValueError,'只有旧输出'):inspect(format_frame(0,0x300,bytes(64)))
        with self.assertRaisesRegex(ValueError,'没有原始回波'):inspect(format_frame(0,0x6F3,bytes(64)))
        with self.assertRaisesRegex(ValueError,'缺少车身'):inspect(format_frame(0,0x6F4,bytes(64)))
        text=''.join(format_frame(10,ident,bytes(64),channel=channel) for channel in [1,2] for ident in [0x6F3,0x6F4])
        with self.assertRaisesRegex(ValueError,'多个通道'):inspect(text)
        checked=inspect(text,channel=2);self.assertEqual(checked.channel,2);self.assertEqual(checked.first_timestamp,10);self.assertEqual(checked.frame_count,2)
        with self.assertRaisesRegex(ValueError,'协议长度'):inspect(format_frame(0,0x6F3,bytes(8))+format_frame(0,0x6F4,bytes(64)))

if __name__=='__main__':unittest.main()
