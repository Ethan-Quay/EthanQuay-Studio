# -*- coding: utf-8 -*-
"""输出选择、GUI持久化与不采集测试。作者：阙华庭（Ethan Quay）。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_output_selection.py
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
ROOT=Path(__file__).resolve().parents[1];sys.path.append(str(ROOT))
from output_options import normalize,PRESETS,DEFAULT,OPTIONS
from excel_report_v2 import ExcelReport,SCHEMAS

class OutputTests(unittest.TestCase):
    def test_preset_and_validation(self):
        self.assertEqual(set(normalize(DEFAULT)),{'asc_new','pdc','batch_overview'})
        self.assertEqual(normalize([]),[]);self.assertEqual(normalize(''),[]);self.assertEqual(len(normalize(None)),len(OPTIONS))
        with self.assertRaises(ValueError):normalize(['typo'])
    def test_unselected_excel_not_created(self):
        with tempfile.TemporaryDirectory() as folder:
            report=ExcelReport(folder,{'测试':'选择导出，不是实车性能'},selected=['raw'])
            self.assertEqual(set(report.books),{'raw'})
            data=list(range(37));data[28]=None;report.append('raw','FLS_Data',data,'原始录制输入','合成测试')
            with self.assertRaises(ValueError):report.append('follow','FLS_Data',[None]*48,'当前仿真输出','未启用')
            result=report.finish();self.assertEqual(set(result),{'raw'});self.assertEqual(len(list(Path(folder).glob('*.xlsx'))),1)
    def test_empty_export_no_books(self):
        with tempfile.TemporaryDirectory() as folder:
            report=ExcelReport(folder,{},selected=[]);self.assertEqual(report.finish(),{});self.assertFalse(list(Path(folder).iterdir()))
    def test_dependency_utf8_failure_returns_error(self):
        from sim_app import engine_dispatch
        from unittest.mock import patch
        import io
        import contextlib
        error=UnicodeDecodeError('utf-8',b'12345678901234567'+bytes([0x86]),17,18,'invalid start byte')
        output=io.StringIO()
        with patch('sim_app.runpy.run_module',side_effect=error),contextlib.redirect_stdout(output),contextlib.redirect_stderr(output):
            self.assertEqual(engine_dispatch('replay',[]),1)
        self.assertIn('ENGINE_IMPORT_OR_EXECUTION_FAILED',output.getvalue());self.assertIn('BAD_UTF8_PREFIX',output.getvalue())
    def test_check_failure_returns_error_without_unhandled_window(self):
        from sim_app import engine_dispatch
        from unittest.mock import patch
        import io, contextlib
        output=io.StringIO()
        with patch('current_runtime.active_build',side_effect=ValueError('source changed; synchronize first')),contextlib.redirect_stdout(output),contextlib.redirect_stderr(output):
            self.assertEqual(engine_dispatch('check',[]),1)
        self.assertIn('ENGINE_IMPORT_OR_EXECUTION_FAILED check',output.getvalue())
        self.assertIn('source changed; synchronize first',output.getvalue())
    def test_check_success_still_reports_source(self):
        from sim_app import engine_dispatch
        from unittest.mock import patch, Mock
        import io, contextlib
        output=io.StringIO();model=Mock(manifest={'head':'test-head','sources':['one.c']})
        with patch('current_runtime.active_build',return_value=(Path('current.dll'),model.manifest)),contextlib.redirect_stdout(output):
            self.assertEqual(engine_dispatch('check',[]),0)
        self.assertIn('SOURCE_CHECK_OK test-head 1',output.getvalue())
    def test_sync_failure_returns_error_without_unhandled_window(self):
        from sim_app import engine_dispatch
        from unittest.mock import patch
        import io, contextlib
        output=io.StringIO()
        with patch('current_build.build',side_effect=RuntimeError('toolchain unavailable')),contextlib.redirect_stdout(output),contextlib.redirect_stderr(output):
            self.assertEqual(engine_dispatch('sync',['--repo','missing-source']),1)
        self.assertIn('ENGINE_IMPORT_OR_EXECUTION_FAILED sync',output.getvalue())
    def test_unknown_engine_operation_returns_error(self):
        from sim_app import engine_dispatch
        import io, contextlib
        output=io.StringIO()
        with contextlib.redirect_stdout(output),contextlib.redirect_stderr(output):
            self.assertEqual(engine_dispatch('not-an-operation',[]),1)
        self.assertIn('ENGINE_IMPORT_OR_EXECUTION_FAILED',output.getvalue())
    def test_offline_dependency_discovery_restored(self):
        from sim_dependencies import dbc_library
        from importlib import metadata
        from unittest.mock import patch
        import sys
        original=metadata.entry_points;sentinel=object()
        def imported(name):
            self.assertEqual(name,'cantools');self.assertEqual(len(metadata.entry_points()),0);return sentinel
        with patch.dict(sys.modules):
            sys.modules.pop('cantools',None)
            with patch('sim_dependencies.importlib.import_module',side_effect=imported):self.assertIs(dbc_library(),sentinel)
        self.assertIs(metadata.entry_points,original)
    def test_offline_import_failure_not_ignored(self):
        from sim_dependencies import dbc_library
        from importlib import metadata
        from unittest.mock import patch
        import sys
        original=metadata.entry_points
        with patch.dict(sys.modules):
            sys.modules.pop('cantools',None)
            with patch('sim_dependencies.importlib.import_module',side_effect=UnicodeError('synthetic')):
                with self.assertRaises(UnicodeError):dbc_library()
        self.assertIs(metadata.entry_points,original)
    def test_gui_persists_selection(self):
        """配置保存在隔离状态目录，重新打开GUI后保持输出选择，不触碰真实用户配置。"""
        from sim_app import Workbench
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as folder:
            with patch('sim_app.state_dir',return_value=Path(folder)), patch('project_context.state_dir',return_value=Path(folder)):
                app=Workbench(smoke=True)
                try:
                    app._set_outputs(['asc_new'],'仅ASC回放');app._save()
                finally:app.destroy()
                data=json.loads((Path(folder)/'gui_settings.json').read_text(encoding='utf-8'))
                self.assertEqual(data['outputs'],['asc_new'])
                app=Workbench(smoke=True)
                try:self.assertEqual(app._outputs(),['asc_new'])
                finally:app.destroy()

if __name__=='__main__':unittest.main(verbosity=2)
