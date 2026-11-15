# -*- coding: utf-8 -*-
"""CLI/preflight/ownership tests. No algorithm fixtures or silent mode fallback."""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_replay_validation.py
import argparse
from pathlib import Path
import json
import tempfile
import unittest
from unittest import mock
import replay_v2 as replay
from asc_io import format_frame

class ReplayValidationTests(unittest.TestCase):
    def arguments(self,asc,output,dbc=None):
        return argparse.Namespace(asc=asc,output=output,dbc=dbc,profile='controlled',outputs='',channel=None)

    def test_argument_help_and_explicit_dbc_never_resolve_default(self):
        with mock.patch.object(replay,'default_dbc',side_effect=AssertionError('default must stay lazy')) as default:
            parser=replay.create_parser()
            self.assertIn('--channel',parser.format_help())
            args=parser.parse_args(['--asc','input.asc','--output','new','--dbc','explicit.dbc'])
            self.assertEqual(args.dbc,Path('explicit.dbc'));default.assert_not_called()
            with mock.patch.object(replay,'run',return_value=0):
                self.assertEqual(replay.main(['--asc','input.asc','--output','new','--dbc','explicit.dbc']),0)
            default.assert_not_called()

    def test_existing_output_is_rejected_before_input_dbc_or_dll_read(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);out=root/'existing';out.mkdir();failure=out/'failure.json';failure.write_text('original',encoding='utf-8')
            args=self.arguments(root/'missing.asc',out)
            with mock.patch.object(replay,'HostV2',side_effect=AssertionError('DLL must not load')),mock.patch.object(replay,'default_dbc',side_effect=AssertionError('DBC must not resolve')):
                with self.assertRaisesRegex(FileExistsError,'禁止覆盖'):replay.run(args)
            replay.record_failure(args,ValueError('test'))
            self.assertEqual(failure.read_text(encoding='utf-8'),'original');self.assertEqual([p.name for p in out.iterdir()],['failure.json'])

    def test_main_failure_cannot_write_existing_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            out=Path(folder)/'existing';out.mkdir();sentinel=out/'old.txt';sentinel.write_bytes(b'original')
            with self.assertRaises(FileExistsError):replay.main(['--asc','missing','--output',str(out)])
            self.assertEqual(sentinel.read_bytes(),b'original');self.assertFalse((out/'failure.json').exists())

    def test_no_input_or_invalid_time_never_loads_dll_or_creates_result(self):
        for text in [format_frame(10,0x300,bytes(64)),format_frame(0,0x6F3,bytes(64)),'NaN CANFD 1 6F3 Rx 1 0 d 15 64 '+' '.join(['00']*64)+'\n']:
            with self.subTest(text=text[:40]),tempfile.TemporaryDirectory() as folder:
                root=Path(folder);asc=root/'input.asc';asc.write_text(text,encoding='ascii');out=root/'result';args=self.arguments(asc,out)
                with mock.patch.object(replay,'HostV2',side_effect=AssertionError('DLL must not load')):
                    with self.assertRaises(ValueError):replay.run(args)
                self.assertFalse(out.exists());self.assertFalse(args._output_created)

    def test_missing_explicit_dbc_has_actionable_error_no_default_fallback(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);asc=root/'input.asc';asc.write_text(format_frame(0,0x6F3,bytes(64))+format_frame(0,0x6F4,bytes(64)),encoding='ascii');args=self.arguments(asc,root/'result',root/'missing.dbc')
            with mock.patch.object(replay,'default_dbc',side_effect=AssertionError('no fallback')),mock.patch.object(replay,'HostV2',side_effect=AssertionError('DLL must not load')):
                with self.assertRaisesRegex(FileNotFoundError,'DBC文件不存在'):replay.run(args)
            self.assertFalse(args.output.exists())

    def test_failure_receipt_only_for_owned_new_folder_and_no_replacement(self):
        with tempfile.TemporaryDirectory() as folder:
            out=Path(folder)/'new';out.mkdir();info=out.stat();args=self.arguments(Path('input'),out);args._output_created=True;args._output_identity=(info.st_dev,info.st_ino)
            replay.record_failure(args,ValueError('original failure'))
            saved=(out/'failure.json').read_bytes();self.assertEqual(json.loads(saved)['status'],'failed')
            replay.record_failure(args,ValueError('different failure'));self.assertEqual((out/'failure.json').read_bytes(),saved)
            args._output_identity=(-1,-1);(out/'failure.json').unlink();replay.record_failure(args,ValueError('not owner'));self.assertFalse((out/'failure.json').exists())

    def test_truncated_frame_errors_are_value_errors(self):
        from asc_io import iter_frames
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'input.asc'
            for text in ['0 CANFD 1','0 CANFD 1 Rx','0 CANFD 1 Rx 301','0 CANFD 1 301','0 1 301','0 1']:
                with self.subTest(text=text):
                    path.write_text(text+'\n',encoding='ascii')
                    with self.assertRaises(ValueError):list(iter_frames(path))

if __name__=='__main__':unittest.main()
