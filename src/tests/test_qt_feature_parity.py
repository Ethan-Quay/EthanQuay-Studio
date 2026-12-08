"""新Qt回灌、输出与采集完整性回归，维护署名为阙华庭（Quehuating）。"""

# 本次新增用例为AI协作草稿，责任工程师待确认。
# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_qt_feature_parity.py
from pathlib import Path
import sys
import os
import sqlite3
import json
import threading
import tempfile
import time
from queue import SimpleQueue
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
if __package__:
    from . import test_qt_shell
else:
    import test_qt_shell
from PySide6.QtWidgets import QApplication
from qt_ui.main_window import StudioMainWindow
from qt_ui.capture_panel import CapturePanel
from qt_ui.dialogs import OutputOptionsDialog
from qt_ui.workers import active_workers
from output_options import OPTIONS
from studio_jobs import StudioJobs

PUBLIC_APPLICATION = test_qt_shell.APPLICATION


class publicFeatureParityTests(unittest.TestCase):
    """从新Qt实际控件和共用后端检查已确认的移植阻断。"""

    @classmethod
    def setUpClass(cls):
        """共用Qt事件循环。"""
        cls.public_app = QApplication.instance() or QApplication([])

    def setUp(self):
        """隔离导出目录与配置保存，测试只使用合成输入。"""
        self.public_temp = tempfile.TemporaryDirectory()
        self.public_root = Path(self.public_temp.name)
        self.public_save_patch = patch('qt_ui.main_window.write_json')
        self.public_save_patch.start()
        self.addCleanup(self.public_save_patch.stop)
        self.addCleanup(self.public_temp.cleanup)
        self.public_callback_errors = []
        public_original_hook = sys.excepthook
        self.addCleanup(setattr, sys, 'excepthook', public_original_hook)
        sys.excepthook = lambda public_kind, public_value, public_trace: self.public_callback_errors.append(str(public_value))
        self.public_window = None
        self.public_capture = None

    def public_pump(self, public_condition, public_timeout=8):
        """处理真实Qt事件直到后台完成或超时。"""
        public_deadline = time.monotonic() + public_timeout
        while time.monotonic() < public_deadline:
            self.public_app.processEvents()
            if public_condition():
                return True
            time.sleep(.005)
        return False

    def tearDown(self):
        """结束Qt后台工作后清理测试目录。"""
        if self.public_capture is not None:
            self.public_capture.reject()
            self.assertTrue(self.public_pump(lambda: not self.public_capture.busy()))
            self.public_capture.deleteLater()
        if self.public_window is not None:
            self.public_window.close()
            self.assertTrue(self.public_pump(lambda: self.public_window._close_ready))
            self.public_window.deleteLater()
        self.assertTrue(self.public_pump(lambda: not active_workers()))
        self.public_app.processEvents()
        self.assertEqual(self.public_callback_errors, [], 'Qt回调出现未捕获异常')

    def public_make_window(self):
        """构造当前Qt主窗口。"""
        self.public_window = StudioMainWindow(auto_diagnose=False)
        return self.public_window

    def public_make_capture(self):
        """构造采集面板，保持网络连接由各测试明确替身。"""
        self.public_capture = CapturePanel({'repo': str(PUBLIC_APPLICATION.parents[2])})
        return self.public_capture

    def test_newlog_actual_start_button_uses_valid_output_keys(self):
        """新Qt第二模式按钮使用asc_new并保留原快速查看预设。"""
        public_window = self.public_make_window()
        public_panel = public_window._bench_panel
        public_panel._mode_combo.setCurrentIndex(1)
        with patch.object(public_window._jobs, 'start', return_value={
                'success': True, 'job_id': 'public-test', 'state': 'queued', 'operation': 'run'}) as public_start:
            public_panel._public_start_job.click()
        self.assertTrue(public_start.called)
        public_operation, public_settings, public_arguments = public_start.call_args.args
        self.assertEqual(public_operation, 'run')
        self.assertIn('asc_new', public_arguments['outputs'])
        self.assertTrue(set(public_arguments['outputs']) <= set(OPTIONS))
        self.assertFalse(public_panel._public_start_job.isEnabled())
        self.assertTrue(public_panel._public_cancel_job.isEnabled())

    def test_output_dialog_exposes_all_original_definitions_and_presets(self):
        """完整导出和摘要预设对应原引擎全部20个合法输出。"""
        public_dialog = OutputOptionsDialog(['trace'], required=('trace',))
        try:
            self.assertEqual(set(public_dialog._checks), set(OPTIONS))
            public_dialog._preset.setCurrentText('完整导出')
            self.assertEqual(set(public_dialog.selected_outputs()), set(OPTIONS))
            public_dialog._preset.setCurrentText('仅运行摘要')
            self.assertEqual(public_dialog.selected_outputs(), ['trace'])
            self.assertEqual(len(OPTIONS), 20)
        finally:
            public_dialog.reject()

    def test_live_job_progress_log_and_cancel_are_visible(self):
        """新Qt展示真实任务进度与日志，并可从当前按钮取消相同任务。"""
        public_window = self.public_make_window()
        public_panel = public_window._bench_panel
        public_panel.set_job_status({'job_id': 'public-live', 'operation': 'run', 'state': 'running',
                                  'elapsed_seconds': 12.5, 'log_tail': 'CASE 1 / 2 sample.asc',
                                  'progress': {'case': 1, 'total': 2, 'source': 'sample.asc'}})
        self.assertIn('12.5', public_panel._job_status.text())
        self.assertIn('sample.asc', public_panel._public_job_detail.text())
        self.assertIn('CASE', public_panel._public_replay_log.toPlainText())
        with patch.object(public_window._jobs, 'cancel', return_value={'success': True}) as public_cancel:
            public_panel._public_cancel_job.click()
        self.assertEqual(public_cancel.call_args.args, ('public-live',))

    def test_completed_trace_opens_once_and_new_job_clears_previous_results(self):
        """成功任务提供记录入口，切换任务立即清除旧任务的结果绑定。"""
        public_window = self.public_make_window()
        public_window._bench_panel.select_tab('replay')
        public_window._public_auto_trace_job_id = 'public-completed'
        public_trace = self.public_root / 'trace.sqlite3'
        public_trace.write_bytes(b'synthetic')
        public_result = {'success': True, 'job_id': 'public-completed', 'operation': 'run',
                      'state': 'completed', 'output': str(self.public_root), 'trace_files': [str(public_trace)]}
        with patch.object(public_window._jobs, 'status', return_value=public_result), \
                patch.object(public_window._jobs, 'busy', return_value=False), \
                patch.object(public_window, 'refresh_diagnosis'), \
                patch.object(public_window, '_open_debug_cockpit') as public_open:
            public_window._update_engine_job()
            public_window._update_engine_job()
            public_open.assert_called_once_with(str(public_trace))
        public_panel = public_window._bench_panel
        self.assertTrue(public_panel._public_view_job_trace.isEnabled())
        public_panel.set_job_status({'job_id': 'public-next', 'state': 'queued', 'operation': 'run'})
        self.assertEqual(public_panel._maintainer_job_output, '')
        self.assertFalse(public_panel._public_view_job_trace.isEnabled())
        self.assertFalse(public_panel._public_open_job_folder.isEnabled())

    def test_jobs_parse_progress_and_publish_only_nonempty_traces(self):
        """后台解析真实CASE格式并排除空记录，所有SQLite连接及时释放。"""
        public_jobs = StudioJobs()
        public_output = self.public_root / 'output'
        public_output.mkdir()
        public_trace = public_output / 'record.sqlite3'
        with sqlite3.connect(public_trace) as public_connection:
            public_connection.execute('CREATE TABLE samples(seq INTEGER)')
            public_connection.execute('INSERT INTO samples VALUES (1)')
        public_connection.close()
        public_empty = public_output / 'empty.sqlite3'
        with sqlite3.connect(public_empty) as public_connection:
            public_connection.execute('CREATE TABLE samples(seq INTEGER)')
        public_connection.close()
        (self.public_root / 'worker.log').write_text('CASE 1 / 2 PUBLIC_ROOT/data/sample.asc RESULT PUBLIC_ROOT/out/first\n', encoding='utf-8')
        public_jobs._jobs['public-job'] = {'job_id': 'public-job', 'repo': str(PUBLIC_APPLICATION.parents[2]),
                                    'output': str(public_output), 'state': 'running'}
        public_jobs._read_progress('public-job', self.public_root)
        public_jobs._read_outputs('public-job')
        public_status = public_jobs.status('public-job')
        self.assertEqual(public_status['progress']['case'], 1)
        self.assertEqual(public_status['progress']['total'], 2)
        self.assertEqual(public_status['trace_files'], [str(public_trace)])
        public_trace.unlink()
        public_empty.unlink()

    def test_capture_full_raw_flag_reaches_binding_validation(self):
        """完整32项勾选必须传给真实采集绑定校验入口。"""
        public_panel = self.public_make_capture()
        for public_key, public_value in {'a2l': 'fixture.a2l', 'dbc': 'fixture.dbc',
                                   'output': str(self.public_root / 'recorded'), 'local_ip': '127.0.0.1',
                                   'remote_ip': '127.0.0.2', 'local_port': '8888', 'remote_port': '8888'}.items():
            public_panel._fields[public_key].setText(public_value)
        public_panel._full_raw.setChecked(True)
        public_received = []
        public_panel._capture_prepared = public_received.append
        with patch('capture_binding.validate_capture', return_value={'full_raw_capture': True}) as public_validate, \
                patch('engineering_paths.check_export_path', side_effect=lambda public_path, public_repo: public_path):
            public_panel.start_capture()
            self.assertTrue(self.public_pump(lambda: public_panel._setup_task is None and bool(public_received)))
        self.assertTrue(public_validate.call_args.kwargs['full'])
        self.assertTrue(public_received[0].full_raw)

    def test_capture_groups_real_names_and_reuses_nodes_with_age_status(self):
        """真实DECE和原始字段按帧号归类，历史旧值显示超期且更新复用节点。"""
        public_panel = self.public_make_capture()
        public_panel._latest = {0x200: {'decoded': {'FML_RxObj1_Dis': 42}, 'error': None},
                            0x6F4: {'decoded': {'Master_Distance_0': 1234}, 'error': None,
                                    'age_s': .5, 'read_count': 3}}
        public_panel._tabs.setCurrentIndex(1)
        public_panel._render_current()
        self.assertEqual(public_panel._trees['dece'].topLevelItemCount(), 1)
        public_panel._tabs.setCurrentIndex(2)
        public_panel._render_current()
        public_item = public_panel._trees['raw'].topLevelItem(0)
        self.assertEqual(public_item.text(1), '1234')
        self.assertIn('超期', public_item.text(2))
        public_panel._latest[0x6F4]['decoded']['Master_Distance_0'] = 99
        public_panel._render_current()
        self.assertIs(public_panel._trees['raw'].topLevelItem(0), public_item)
        self.assertEqual(public_item.text(1), '99')

    def test_capture_quality_and_output_error_keep_real_terminal_reason(self):
        """采集质量字段进入显示状态，写出失败及结束原因能被用户看到。"""
        public_panel = self.public_make_capture()
        public_panel._events = SimpleQueue()
        public_panel._events.put(('snapshot', {
            'snapshot': SimpleNamespace(location=SimpleNamespace(spec=SimpleNamespace(frame_id=0x300))),
            'decoded': {'PDC_FML_Dis': 200},
            'decision': SimpleNamespace(should_record=True, reason='new frame'),
            'latency_ms': 1.5, 'sample_gap_ms': 20, 'read_counts': {0x300: 12}, 'record_counts': {0x300: 5}}))
        public_panel._poll()
        self.assertEqual(public_panel._latest[0x300]['latency_ms'], 1.5)
        self.assertIn('录制计数5', public_panel._trees['pdc'].topLevelItem(0).text(2))
        public_panel._record.blockSignals(True)
        public_panel._record.setChecked(True)
        public_panel._record.setText('停止录制')
        public_panel._record.blockSignals(False)
        public_panel._events.put(('output_error', 'disk full'))
        public_panel._events.put(('stopped', None))
        public_panel._poll()
        self.assertIn('disk full', public_panel._status.text())
        self.assertFalse(public_panel._record.isChecked())
        self.assertEqual(public_panel._record.text(), '开始录制')


    def test_qt_probe_tool_runs_real_job_and_exports_distance_data(self):
        '从Qt工程工具执行真实探头提取并检查数值与输出文件。'
        from qt_ui.engineering_tools import EngineeringToolsDialog
        from probe_distances import PROBE_DISPLAY_ORDER
        public_dbc = self.public_root / 'probe.dbc'
        public_signals = ''.join(
            f' SG_ PDC_{public_sensor}_Dis : {public_index*16}|16@1+ (1,0) [0|65535] "cm" ECU\n'
            for public_index, public_sensor in enumerate(PROBE_DISPLAY_ORDER))
        public_dbc.write_text('VERSION ""\nNS_ :\nBS_:\nBU_: ECU\nBO_ 768 PDC_App_Sig: 24 ECU\n' + public_signals, encoding='utf-8')
        public_asc = self.public_root / 'probe.asc'
        public_asc.write_text('date Sat Oct 10 11:34:48:324 2026\n0.000 CANFD 1 300 Rx d 12 24 ' +
                           ' '.join(['3C 00'] * 12) + '\n', encoding='utf-8')
        public_jobs = StudioJobs()
        public_settings = {'repo': str(PUBLIC_APPLICATION.parents[2]), 'output': str(self.public_root / 'results'), 'timeout': 30}
        public_dialog = EngineeringToolsDialog(public_jobs, public_settings)
        try:
            public_dialog._tool.setCurrentIndex(public_dialog._tool.findData('probe_distances'))
            public_dialog._fields['probe_distances']['dbc'].setText(str(public_dbc))
            public_dialog._fields['probe_distances']['source'].setText(str(public_asc))
            public_dialog._run.click()
            self.assertTrue(self.public_pump(lambda: not public_jobs.busy(), 35))
            public_status = public_jobs.status(public_dialog._job_id)
            self.assertEqual(public_status.get('state'), 'completed', public_status)
            public_file = public_status['result']['files'][0]
            self.assertEqual(public_file['samples'], 1)
            self.assertIn('60', Path(public_file['wide_csv']).read_text(encoding='utf-8-sig'))
            self.assertTrue(Path(public_file['chart']).is_file())
            public_dialog._refresh()
            self.assertTrue(public_dialog._public_open_output.isEnabled())
        finally:
            public_dialog.close()
            public_jobs.close()

    def test_uss_job_exports_complete_csv_and_a2l_options_reach_worker(self):
        'USS完整CSV保留原始行，A2L筛选和32项模式经Qt提交。'
        from qt_ui.engineering_tools import EngineeringToolsDialog
        public_line = '[2026-12-02 15:20:00] [info][pdc]:[LH-USS]:D:0933 ' + '511' * 18 + ' P:6 A:005 2 007'
        public_source = self.public_root / 'uss.log'
        public_source.write_text(public_line + '\n', encoding='utf-8')
        public_jobs = StudioJobs()
        public_settings = {'repo': str(PUBLIC_APPLICATION.parents[2]), 'output': str(self.public_root / 'results'), 'timeout': 30}
        public_dialog = EngineeringToolsDialog(public_jobs, public_settings)
        try:
            public_dialog._tool.setCurrentIndex(public_dialog._tool.findData('parse_log'))
            public_dialog._fields['parse_log']['path'].setText(str(public_source))
            public_dialog._run.click()
            self.assertTrue(self.public_pump(lambda: not public_jobs.busy(), 35))
            public_status = public_jobs.status(public_dialog._job_id)
            self.assertEqual(public_status.get('state'), 'completed', public_status)
            self.assertEqual(public_status['result']['records'], 1)
            self.assertIn(public_line, Path(public_status['result']['csv']).read_text(encoding='utf-8-sig'))
            public_dialog._refresh()
            self.assertTrue(public_dialog._public_view_uss.isEnabled())
            public_dialog._public_view_uss.click()
            from qt_ui.uss_records import UssRecordsDialog
            public_view = public_dialog.findChild(UssRecordsDialog)
            self.assertIsNotNone(public_view)
            self.assertTrue(self.public_pump(lambda: public_view._public_table.rowCount() == 1))
            public_view._public_query.setText('no matching frame')
            self.assertTrue(self.public_pump(lambda: public_view._public_table.rowCount() == 0))
            public_view.close()
            public_dialog._tool.setCurrentIndex(public_dialog._tool.findData('a2l'))
            public_dialog._fields['a2l']['pattern'].setText('^MyPool')
            public_dialog._public_current_capture.setChecked(True)
            with patch.object(public_jobs, 'start', return_value={'success': True, 'job_id': 'public-test'}) as public_start:
                public_dialog._run.setEnabled(True)
                public_dialog._run.click()
            self.assertEqual(public_start.call_args.args[2]['pattern'], '^MyPool')
            self.assertIs(public_start.call_args.args[2]['current_capture'], True)
        finally:
            public_dialog.close()
            public_jobs.close()

    def test_kpi_options_apply_to_one_job_and_do_not_reuse_coverage(self):
        'KPI控件传递实际参数，人工覆盖确认仅绑定一个已接受任务。'
        from qt_ui.dialogs import KpiOptionsDialog
        public_window = self.public_make_window()
        public_bench = public_window._bench_panel
        public_dialog = KpiOptionsDialog({'kpi_config': 'rules.ini'}, public_bench)
        public_dialog._public_system.setCurrentText('前')
        public_dialog._public_road.setCurrentText('水泥路')
        public_dialog._public_source.setCurrentText('已有仿真ASC')
        public_dialog._public_obstacle.setText('柱子')
        public_dialog._public_coverage.setChecked(True)
        public_bench._mode_combo.setCurrentIndex(2)
        public_bench._public_kpi_settings = public_dialog.values()
        with patch.object(public_window._jobs, 'start', return_value={'success': True, 'job_id': 'public-kpi'}) as public_start:
            public_window.start_engine_job()
        public_sent = public_start.call_args.args[1]
        self.assertEqual((public_sent['kpi_system'], public_sent['kpi_road'], public_sent['kpi_source']),
                         ('前', '水泥路', '已有仿真ASC'))
        self.assertEqual(public_sent['kpi_obstacle'], '柱子')
        self.assertIs(public_sent['kpi_coverage'], True)
        self.assertIs(public_bench._public_kpi_settings['kpi_coverage'], False)
        public_dialog.close()


    def test_historical_trace_playback_and_next_event_use_recorded_times(self):
        '从新Qt按钮播放真实SQLite记录并跳到真实采样和事件。'
        from trace_store import TraceWriter, Variable
        public_file = self.public_root / 'trace.sqlite3'
        with TraceWriter(public_file, [Variable('vehicle.speed', '速度', 'km/h', 'number', 'fixture')], {}) as public_writer:
            public_writer.append(0, 0, {'vehicle.speed': 10})
            public_writer.append(1, 100, {'vehicle.speed': 20})
            public_writer.append(2, 250, {'vehicle.speed': 30})
            public_writer.event(2, 250, 'warning', variable='vehicle.speed')
        public_page = self.public_make_window()._debug_page
        public_page.load_trace_file(public_file, silent=True)
        self.assertTrue(self.public_pump(lambda: public_page._trace_reader is not None))
        public_page._public_set_trace_cursor(0)
        public_page._public_step_sample.click()
        self.assertTrue(self.public_pump(lambda: public_page._cursor_ms == 100))
        public_page._public_next_event.click()
        self.assertTrue(self.public_pump(lambda: public_page._cursor_ms == 250))
        public_page._public_speed.setCurrentText('4×')
        public_page._public_play.click()
        self.assertTrue(self.public_pump(lambda: not public_page._public_playback_timer.isActive()))
        self.assertEqual(public_page._cursor_ms, 250)


    def test_qt_trace_diff_job_exports_real_comparison(self):
        'Qt差分入口通过真实后台作业比较两份SQLite并导出报告。'
        from qt_ui.engineering_tools import EngineeringToolsDialog
        from trace_store import TraceWriter, Variable
        public_files = [self.public_root / 'baseline.sqlite3', self.public_root / 'candidate.sqlite3']
        for public_file, public_value in zip(public_files, (10, 20)):
            with TraceWriter(public_file, [Variable('vehicle.speed', '速度', 'km/h', 'number', 'fixture')], {}) as public_writer:
                public_writer.append(0, 0, {'vehicle.speed': public_value})
        public_jobs = StudioJobs()
        public_settings = {'repo': str(PUBLIC_APPLICATION.parents[2]), 'output': str(self.public_root / 'results'), 'timeout': 30}
        public_dialog = EngineeringToolsDialog(public_jobs, public_settings)
        try:
            public_dialog._tool.setCurrentIndex(public_dialog._tool.findData('trace_diff'))
            public_dialog._fields['trace_diff']['baseline'].setText(str(public_files[0]))
            public_dialog._fields['trace_diff']['candidate'].setText(str(public_files[1]))
            public_dialog._run.click()
            self.assertTrue(self.public_pump(lambda: not public_jobs.busy(), 35))
            public_status = public_jobs.status(public_dialog._job_id)
            self.assertEqual(public_status.get('state'), 'completed', public_status)
            self.assertEqual(public_status['result']['different_cell_count'], 1)
            self.assertTrue((Path(public_status['output']) / 'diff_summary.xlsx').is_file())
        finally:
            public_dialog.close()
            public_jobs.close()


    def test_qt_kpi_results_show_summary_filter_and_detail_reason(self):
        '新Qt读取实际任务摘要并按旧引擎口径显示汇总与明细。'
        import json
        from qt_ui.kpi_results import KpiResultsDialog
        public_row = {'障碍物': '柱子', '系统': '前', '路面': '水泥路', 'KPI要求': '120cm',
                   '最终报警输出范围': '100cm', '结论': '数据不足', '输出方位': '无',
                   '原因': '缺少记录', '原Log完整路径': 'case.asc', '数据来源': '实车录制'}
        public_output = self.public_root / 'kpi'
        public_output.mkdir()
        (public_output / 'batch_kpi_summary.json').write_text(
            json.dumps({'analysis_mode': 'direct_log', 'results': [{'rows': [public_row]}]}, ensure_ascii=False),
            encoding='utf-8')
        public_window = self.public_make_window()
        public_panel = public_window._bench_panel
        public_panel.set_job_status({'job_id': 'public-kpi-result', 'state': 'completed', 'output': str(public_output)})
        self.assertTrue(public_panel._public_view_kpi.isEnabled())
        public_panel._public_view_kpi.click()
        public_dialog = public_panel.findChild(KpiResultsDialog)
        self.assertIsNotNone(public_dialog)
        self.assertTrue(self.public_pump(lambda: public_dialog._public_table.rowCount() == 1))
        self.assertEqual(public_dialog._public_table.item(0, 4).text(), '数据不足')
        public_dialog._public_view.setCurrentText('逐日志明细')
        public_dialog._public_table.selectRow(0)
        self.assertIn('缺少记录', public_dialog._public_reason.text())
        public_dialog._public_filter.setCurrentText('符合KPI')
        self.assertEqual(public_dialog._public_table.rowCount(), 0)
        public_dialog.close()


    def test_ai_reads_stopped_context_and_adds_only_catalogued_watch(self):
        'AI读取当前调用栈及局部变量，并且只能监视已加载目录变量。'
        public_window = self.public_make_window()
        public_page = public_window._debug_page
        public_page._apply_debug_status({'state': 'paused', 'inferior_stopped': True,
            'call_stack': [{'frame_id': 0, 'function': 'HostV2_Tick', 'file': 'test.c', 'line': 10}],
            'locals': [{'name': 'speed', 'value': '7'}]})
        public_state = public_window._qt_bridge._inspect('03', 'summary')['state']
        self.assertEqual(public_state['call_stack'][0]['function'], 'HostV2_Tick')
        self.assertEqual(public_state['locals'][0]['value'], '7')
        self.assertFalse(public_window._qt_bridge._operate('03', 'add_watch', {'key': 'missing'})['success'])
        from qt_ui.variable_browser import VariableDirectory
        from trace_store import Variable
        public_page._variable_directory = VariableDirectory((Variable('global.speed', '速度', '', 'number', 'fixture'),))
        self.assertTrue(public_window._qt_bridge._operate('03', 'add_watch', {'key': 'global.speed'})['success'])
        self.assertIn('global.speed', public_page._watch_keys)
        public_page._apply_debug_status({'state': 'running', 'inferior_stopped': False})
        self.assertEqual(public_window._qt_bridge._inspect('03', 'summary')['state']['locals'], [])


    def public_zone_fixture(self, public_heights=True):
        """构造独立车型字典。按开关提供毫米高度，不写磁盘，不读取实际车辆数据。"""
        import zone_editor as public_zone
        public_probes = public_zone.default_probe_specs()
        if public_heights:
            for public_probe in public_probes:
                public_probe.height_std, public_probe.height_low, public_probe.height_high = 500, 450, 550
        public_project = public_zone.build_vehicle_project(brand='TEST', model='TEST_A', source_excel='',
            **public_zone.DEFAULT_VEHICLE, probes=public_probes,
            groups=public_zone.parse_groups_from_c_text(public_zone.DEFAULT_INLINE_C_TEXT))
        return public_zone._project_to_dict(public_project)

    def public_zone_job(self, public_data):
        """用临时车型启动真实后台作业，等线程退出后对比磁盘状态并返回终态和目标路径。"""
        public_path = self.public_root / 'input.json'
        public_path.write_text(json.dumps(public_data), encoding='utf-8')
        public_jobs = StudioJobs()
        with patch('studio_jobs.state_dir', return_value=self.public_root / 'state'):
            public_reply = public_jobs.start('zone', {'repo': str(PUBLIC_APPLICATION.parents[2]),
                'output': str(self.public_root / 'output')}, {'path': str(public_path)})
            self.assertTrue(public_reply['success'], public_reply)
            self.public_pump(lambda: not public_jobs.busy())
            public_status = public_jobs.status(public_reply['job_id'])
        public_dir = Path(public_status['directory'])
        public_target = Path(public_status['output'])
        self.assertEqual(json.loads((public_dir / 'qt-status.json').read_bytes())['state'], public_status['state'])
        self.assertEqual(list(public_target.parent.glob('.zone-*')), [])
        self.assertEqual((public_dir / 'result.json').exists(), public_status['state'] == 'completed')
        return public_status, public_target

    def test_zone_invalid_input_never_publishes(self):
        """分别破坏车型、探头和分区数量，真实子进程须非零退出且最终目录缺席。"""
        for public_case in ('duplicate', 'empty-model', 'empty-front', 'long-front'):
            with self.subTest(case=public_case):
                public_data = self.public_zone_fixture()
                if public_case == 'duplicate':
                    public_data['probes'][0]['name'] = public_data['probes'][1]['name']
                elif public_case == 'empty-model':
                    public_data['meta']['model'] = ' '
                elif public_case == 'empty-front':
                    public_data['groups']['FRONT'] = []
                else:
                    public_data['groups']['FRONT'].append([1, 2, 3, 4])
                public_status, public_target = self.public_zone_job(public_data)
                self.assertEqual(public_status['state'], 'failed', public_status)
                self.assertNotEqual(public_status['exit_code'], 0)
                self.assertFalse(public_target.exists())

    def test_zone_publishes_only_complete_drafts(self):
        """有无高度两种输入都按文件实测草稿，缺高度只允许省略完整参数 C。"""
        for public_heights in (True, False):
            with self.subTest(heights=public_heights):
                public_status, public_target = self.public_zone_job(self.public_zone_fixture(public_heights))
                self.assertEqual(public_status['state'], 'completed', public_status)
                self.assertTrue(public_status['result']['draft'])
                self.assertEqual(bool(public_status['result']['export_errors']), not public_heights)
                public_files = {'vehicle.json', 'preview.svg', 'area_lines.c', 'vehicle.xlsx'}
                if public_heights:
                    public_files.add('parameters.c')
                self.assertEqual({public_file.name for public_file in public_target.iterdir()}, public_files)
                for public_name in public_files:
                    self.assertGreater((public_target / public_name).stat().st_size, 0)

    def test_zone_excel_strict_identity_and_legacy_fallback(self):
        """从真实导出的汇总表构造缺标识及重名行，验证严格读取拒绝且普通读取保留旧文件名回退。"""
        import copy
        import zone_editor as public_zone
        public_status, public_target = self.public_zone_job(self.public_zone_fixture())
        self.assertEqual(public_status['state'], 'completed')
        public_path = public_target / 'vehicle.xlsx'
        public_load = public_zone.load_vehicle_project_from_excel
        self.assertEqual(public_load(public_path, public_require_identity=True).meta.model, 'TEST_A')
        public_rows = public_zone._xlsx_sheet_rows(public_path)
        public_meta = next(public_index for public_index, public_row in enumerate(public_rows) if public_row[:2] == ['车厂', '车型'])
        public_header = next(public_index for public_index, public_row in enumerate(public_rows) if '探头位置' in public_row)
        public_col = public_rows[public_header].index('探头位置')
        for public_case in ('blank', 'duplicate', 'missing'):
            with self.subTest(case=public_case):
                public_copy = copy.deepcopy(public_rows)
                if public_case == 'blank':
                    public_copy[public_meta + 1][1] = ''
                elif public_case == 'duplicate':
                    public_copy[public_header + 1][public_col] = public_copy[public_header + 2][public_col]
                else:
                    del public_copy[public_header + 1]
                with patch.object(public_zone, '_xlsx_sheet_rows', return_value=public_copy):
                    with self.assertRaisesRegex(ValueError, '车型标识为空|探头重复或缺失'):
                        public_load(public_path, public_require_identity=True)
                    if public_case == 'blank':
                        self.assertEqual(public_load(public_path).meta.model, public_path.stem)

    def test_zone_publish_collision_preserves_existing_target(self):
        """在发布前创建同名目录，保留原有文件并验证失败状态不引用暂存结果。"""
        import studio_jobs as public_jobs
        public_publish = public_jobs._public_publish_zone

        def public_create_target(public_stage, public_target, public_result):
            """模拟另一作业先占据输出位置，只在测试目录内写入标志。"""
            public_target.mkdir()
            (public_target / 'existing').write_bytes(b'original')
            public_publish(public_stage, public_target, public_result)

        with patch.object(public_jobs, '_public_publish_zone', public_create_target):
            public_status, public_target = self.public_zone_job(self.public_zone_fixture())
        self.assertEqual(public_status['state'], 'failed')
        self.assertEqual(list(public_target.iterdir()), [public_target / 'existing'])
        self.assertEqual((public_target / 'existing').read_bytes(), b'original')

    def test_zone_status_failure_withdraws_publication(self):
        """模拟首次状态写入失败，检查已发布目录撤回且重试只写失败状态。"""
        import studio_jobs as public_jobs
        public_write = public_jobs._atomic_json

        def public_fail_completed(public_path, public_data):
            """只阻止成功回执写入，其他文件仍由真实原子写入流程处理。"""
            if public_path.name == 'qt-status.json' and public_data.get('state') == 'completed':
                raise OSError('模拟状态写入失败')
            public_write(public_path, public_data)

        with patch.object(public_jobs, '_atomic_json', public_fail_completed):
            public_status, public_target = self.public_zone_job(self.public_zone_fixture())
        self.assertEqual(public_status['state'], 'failed')
        self.assertIn('模拟状态写入失败', public_status['error'])
        self.assertFalse(public_target.exists())

    def test_zone_cancel_and_cleanup_failure_discard_staging(self):
        """模拟回收失败和在发布前取消，检查两种终态均不泄露已生成的草稿。"""
        for public_cancel in (True, False):
            with self.subTest(cancel=public_cancel):
                public_jobs = StudioJobs()
                public_stage = tempfile.TemporaryDirectory(dir=self.public_root)
                public_target = self.public_root / 'export'
                public_stop = threading.Event()
                if public_cancel:
                    public_stop.set()
                public_jobs._jobs['test'] = {'state': 'finishing' if public_cancel else 'failed',
                    'cleanup_succeeded': public_cancel, 'result': {'c_source': None}}
                (Path(public_stage.name) / 'partial').write_bytes(b'draft')
                (self.public_root / 'result.json').write_bytes(b'{}')
                public_jobs._public_finish_zone('test', self.public_root, public_stage, public_target, public_stop)
                self.assertEqual(public_jobs.status()['state'], 'cancelled' if public_cancel else 'failed')
                self.assertFalse(Path(public_stage.name).exists())
                self.assertFalse(public_target.exists())
                self.assertFalse((self.public_root / 'result.json').exists())

    def public_make_zone(self, public_heights=True):
        """用合成输入隔离真实后台导入，返回面板和原路径。临时目录在用例结束后释放。"""
        from qt_ui.zone_panel import ZonePanel
        public_source = self.public_root / 'original.json'
        public_source.write_text(json.dumps(self.public_zone_fixture(public_heights)), encoding='utf-8')
        public_patch = patch('studio_jobs.state_dir', return_value=self.public_root / 'state')
        public_patch.start()
        self.addCleanup(public_patch.stop)
        public_jobs = StudioJobs()
        public_panel = ZonePanel(public_jobs, {'repo': str(PUBLIC_APPLICATION.parents[2]),
            'output': str(self.public_root / 'results'), 'timeout': 30})
        self.addCleanup(public_jobs.close)
        self.addCleanup(public_panel.close)
        public_panel.show()
        public_panel._timer.stop()
        public_panel.load_project(public_source)
        self.public_finish_zone(public_panel)
        self.assertEqual(public_panel._path, str(public_source), public_panel._status.text())
        return public_panel, public_source

    def public_finish_zone(self, public_panel):
        """等待单个作业和异步 SVG 回调完成，最长 35 秒，返回状态快照。"""
        self.assertTrue(self.public_pump(lambda: not public_panel._jobs.busy(), 35))
        public_panel._poll()
        self.assertTrue(self.public_pump(lambda: public_panel._loading is None))
        return public_panel._jobs.status(public_panel._job_id)

    def test_zone_path_without_loaded_content_is_refused(self):
        """单有路径不代表导入成功，不能据此发起导出。"""
        from qt_ui.zone_panel import ZonePanel
        public_jobs = SimpleNamespace(start=unittest.mock.Mock())
        public_panel = ZonePanel(public_jobs, {'repo': str(self.public_root)})
        public_panel._path = str(self.public_root / 'vehicle.json')
        public_panel._generate()
        public_jobs.start.assert_not_called()
        public_panel.close()

    def test_zone_dimensions_are_sent_with_existing_probe_edits(self):
        """真实导入后尺寸和探头编辑一起发送，单位 mm，界面保留手工输入。"""
        public_panel, _ = self.public_make_zone()
        for public_key, public_value in {'vehicle_length': '4800', 'vehicle_width': '1900', 'wheelbase': '2800',
                                    'front_overhang': '1000', 'rear_overhang': '1000'}.items():
            public_panel._public_dimension_edits[public_key].setText(public_value)
        public_panel._table.item(0, 1).setText('3012')
        public_panel._generate()
        public_result = self.public_finish_zone(public_panel)['result']['project']
        self.assertEqual(public_result['vehicle']['wheelbase'], 2800)
        self.assertEqual(public_result['vehicle']['vehicle_width'], 1900)
        self.assertEqual(public_result['probes'][0]['x'], 3012)

    def test_zone_edited_after_submit_and_aba(self):
        """使用真实 worker 验证提交后编辑、改回原值都丢弃旧结果，不能回填过期预览。"""
        public_panel, _ = self.public_make_zone()
        for public_restore in (True, False):
            public_panel._generate()
            public_edit = public_panel._public_dimension_edits['vehicle_width']
            public_original = public_edit.text()
            public_edit.setText('1990')
            if public_restore:
                public_edit.setText(public_original)
            else:
                public_panel._table.item(0, 1).setText('3574')
                public_panel._public_groups_table.item(0, 1).setText('343')
            public_expected = public_panel._public_snapshot()
            self.assertEqual(self.public_finish_zone(public_panel)['state'], 'completed')
            self.assertEqual(public_panel._public_snapshot(), public_expected)
            self.assertIn('过期', public_panel._status.text())
            self.assertFalse(public_panel._public_views.isTabEnabled(1))

    def test_zone_replaced_path_and_c_roundtrip(self):
        """原路径换车型后，手工草稿仍属于原快照。解析线段 C、完整 C、Excel 和 JSON 实测核对。"""
        import json
        import zone_editor as public_zone
        public_panel, public_path = self.public_make_zone()
        public_path.write_text(public_path.read_text().replace('TEST_A', 'TEST_B'))
        public_panel._public_manual_groups.setChecked(False)
        public_panel._public_groups_table.item(0, 1).setText('3456.25')
        self.assertTrue(public_panel._public_manual_groups.isChecked())
        public_panel._generate()
        public_state = self.public_finish_zone(public_panel)
        public_result = public_state['result']
        self.assertEqual(public_result['source_sha256'], public_panel._public_source_sha)
        self.assertEqual(json.loads((Path(public_state['output']) / 'vehicle.json').read_bytes())['meta']['model'], 'TEST_A')
        for public_key in ('line_source', 'c_source'):
            public_text = Path(public_result[public_key]).read_text()
            self.assertEqual(public_zone.parse_groups_from_c_text(public_text)['FRONT'][0][0], 3456.25)
        public_excel = public_zone.load_vehicle_project_from_excel(Path(public_result['excel']))
        self.assertEqual(public_excel.meta.model, 'TEST_A')
        self.assertEqual(public_excel.groups['FRONT'][0][0], 3456.25)
        self.assertTrue(public_panel._public_open.isEnabled())
        self.assertTrue(public_panel._public_views.isTabEnabled(1))

    def test_zone_switch_cancel_conflict_failure_and_save(self):
        """切换时取消、保存冲突、导入失败均保留修改。另存成功后只发布新车型。"""
        import json
        from PySide6.QtWidgets import QMessageBox, QFileDialog
        public_panel, public_path = self.public_make_zone()
        public_buttons = QMessageBox.StandardButton
        public_new = self.public_root / 'B.json'
        public_new.write_text(public_path.read_text().replace('TEST_A', 'TEST_B'))
        public_panel._public_groups_table.item(0, 1).setText('343')
        public_initial = public_panel._public_snapshot()
        public_job = public_panel._job_id
        for public_choice, public_name in ((public_buttons.Cancel, ''), (public_buttons.Save, ''), (public_buttons.Save, str(public_path))):
            with patch.object(QMessageBox, 'question', return_value=public_choice), \
                    patch.object(QFileDialog, 'getSaveFileName', return_value=(public_name, '')):
                public_panel.load_project(public_new)
            self.assertEqual(public_panel._job_id, public_job)
            self.assertEqual(public_panel._public_snapshot(), public_initial)
            self.assertTrue(public_panel._public_dirty)
        with patch.object(QMessageBox, 'question', return_value=public_buttons.Discard):
            public_panel.load_project(self.public_root / 'missing.json')
        self.assertEqual(self.public_finish_zone(public_panel)['state'], 'failed')
        self.assertEqual(public_panel._path, str(public_path))
        self.assertEqual(public_panel._public_snapshot(), public_initial)
        public_target = self.public_root / 'saved.json'
        with patch.object(QMessageBox, 'question', return_value=public_buttons.Save), \
                patch.object(QFileDialog, 'getSaveFileName', return_value=(str(public_target), '')):
            public_panel.load_project(public_new)
        self.assertEqual(self.public_finish_zone(public_panel)['state'], 'completed')
        self.assertEqual(public_panel._public_project['meta']['model'], 'TEST_B')
        self.assertEqual(json.loads(public_target.read_bytes())['groups']['FRONT'][0][0], 343)
        self.assertFalse(public_panel._public_undo)

    def test_zone_incomplete_rows_missing_height_and_duplicates(self):
        """未填行不启动，缺高度只生成线段 C，重复探头不得冒用别的通道。"""
        public_panel, _ = self.public_make_zone(False)
        self.assertIn('完整 C 未生成', public_panel._status.text())
        public_job = public_panel._job_id
        public_panel._public_add_line()
        public_panel._generate()
        self.assertEqual(public_panel._job_id, public_job)
        self.assertIn('补全', public_panel._status.text())
        public_panel._public_history(False)
        public_panel._table.item(0, 0).setText('FL')
        public_panel._generate()
        public_state = self.public_finish_zone(public_panel)
        self.assertEqual(public_state['state'], 'failed')
        self.assertFalse(Path(public_state['output']).exists())
        self.assertIn('探头', public_panel._status.text())

    def test_zone_drag_mirror_center_undo_and_translate(self):
        """Qt 实际鼠标拖动端点、线身和中线，校验定长、对称及一手势一次撤销。"""
        import math
        from PySide6.QtCore import Qt, QPoint, QPointF
        from PySide6.QtTest import QTest
        public_panel, _ = self.public_make_zone()
        public_canvas = public_panel._public_canvas
        public_panel._public_mirror.setChecked(True)
        public_old = public_canvas._public_lines.copy()
        for public_row, public_part in ((0, 0), (0, 1), (0, 2), (2, 2)):
            public_map, _ = public_canvas._public_mapping()
            public_coords = public_old[public_row][1]
            public_a, public_b = QPointF(*public_map(*public_coords[:2])), QPointF(*public_map(*public_coords[2:]))
            public_start = (public_a, public_b, (public_a + public_b) * .5)[public_part].toPoint()
            QTest.mousePress(public_canvas, Qt.MouseButton.LeftButton, pos=public_start)
            for public_step in range(1, 10):
                QTest.mouseMove(public_canvas, public_start + QPoint(public_step * 2, public_step))
            QTest.mouseRelease(public_canvas, Qt.MouseButton.LeftButton, pos=public_start + QPoint(20, 10))
            public_after = public_canvas._public_lines.copy()
            self.assertNotEqual(public_old[public_row], public_after[public_row])
            public_x, public_y, public_u, public_v = public_after[public_row][1]
            if public_part != 2:
                self.assertAlmostEqual(math.hypot(public_x - public_u, public_y - public_v), 1500)
            else:
                self.assertAlmostEqual(public_x-public_u, public_coords[0]-public_coords[2])
                self.assertAlmostEqual(public_y-public_v, public_coords[1]-public_coords[3])
            if public_row == 0:
                self.assertEqual(public_after[4][1], (public_x, -public_y, public_u, -public_v))
            else:
                self.assertEqual([public_i for public_i in public_old if public_old[public_i] != public_after[public_i]], [2])
            self.assertEqual(len(public_panel._public_undo), 1)
            public_panel._public_back.click()
            self.assertEqual(public_canvas._public_lines, public_old)
            public_panel._public_forward.click()
            self.assertEqual(public_canvas._public_lines, public_after)
            public_panel._public_back.click()

    def test_printf_panel_reads_and_finds_real_companion_log(self):
        '新Qt算法日志后台增量读取真实文件并支持搜索。'
        from qt_ui.printf_panel import PrintfPanel
        public_log = self.public_root / '算法printf.log'
        public_log.write_text('first line\nPDC marker 123\n', encoding='utf-8')
        public_panel = PrintfPanel(public_log)
        try:
            self.assertTrue(self.public_pump(lambda: 'PDC marker 123' in public_panel._public_output.toPlainText()))
            public_panel._public_search.setText('marker')
            public_panel._public_find()
            self.assertEqual(public_panel._public_output.textCursor().selectedText(), 'marker')
            with public_log.open('a', encoding='utf-8') as public_stream:
                public_stream.write('new line\n')
            self.assertTrue(self.public_pump(lambda: 'new line' in public_panel._public_output.toPlainText()))
        finally:
            public_panel.close()


    def test_zone_manual_lines_survive_real_background_generation(self):
        '手动区域线段经过真实后台草稿生成并保持前后区坐标。'
        import json
        import zone_editor as public_zone
        from qt_ui.zone_panel import ZonePanel
        from PySide6.QtWidgets import QTableWidgetItem
        public_config = public_zone.default_render_config()
        public_project = public_zone.build_vehicle_project(
            brand='TEST', model='PUBLIC', source_excel='', vehicle_length=public_config.vehicle_length,
            vehicle_width=public_config.vehicle_width, wheelbase=public_config.wheelbase,
            front_overhang=public_config.front_overhang, rear_overhang=public_config.rear_overhang,
            probes=public_zone.default_probe_specs(), groups=public_zone.parse_groups_from_c_text(public_zone.DEFAULT_INLINE_C_TEXT))
        public_source = self.public_root / 'vehicle.json'
        public_source.write_text(json.dumps(public_zone._project_to_dict(public_project), ensure_ascii=False), encoding='utf-8')
        public_jobs = StudioJobs()
        public_settings = {'repo': str(PUBLIC_APPLICATION.parents[2]), 'output': str(self.public_root / 'results'), 'timeout': 30}
        public_panel = ZonePanel(public_jobs, public_settings)
        try:
            public_panel.load_project(public_source)
            self.assertTrue(self.public_pump(lambda: not public_jobs.busy(), 35))
            public_panel._poll()
            public_panel._public_manual_groups.setChecked(True)
            public_panel._public_groups_table.setRowCount(2)
            for public_row, public_values in enumerate((('FRONT', 10, 20, 30, 40), ('REAR', 50, 60, 70, 80))):
                for public_column, public_value in enumerate(public_values):
                    public_panel._public_groups_table.setItem(public_row, public_column, QTableWidgetItem(str(public_value)))
            public_panel._generate()
            self.assertTrue(self.public_pump(lambda: not public_jobs.busy(), 35))
            public_status = public_jobs.status(public_panel._job_id)
            self.assertEqual(public_status.get('state'), 'completed', public_status)
            self.assertEqual(public_status['result']['project']['groups']['FRONT'], [[10.0, 20.0, 30.0, 40.0]])
            self.assertEqual(public_status['result']['project']['groups']['REAR'], [[50.0, 60.0, 70.0, 80.0]])
        finally:
            public_panel.close()
            public_jobs.close()


    def test_finished_capture_can_be_added_to_qt_replay_queue(self):
        '录制关闭后的真实ASC路径通过Qt信号进入当前回灌队列。'
        public_window = self.public_make_window()
        public_capture = self.public_make_capture()
        public_capture.public_replay_requested.connect(public_window._public_add_capture_to_replay)
        public_directory = self.public_root / 'capture'
        public_directory.mkdir()
        public_asc = public_directory / 'Log.asc'
        public_asc.write_text('date Sat Oct 10 11:34:48:324 2026\n', encoding='utf-8')
        public_capture._events = SimpleQueue()
        public_capture._events.put(('recording', (False, public_directory, {'asc_file': public_asc.name})))
        public_capture._poll()
        self.assertTrue(public_capture._public_add_replay.isEnabled())
        public_capture._public_add_replay.click()
        self.assertIn(public_asc, public_window._bench_panel._asc_files)



if __name__ == '__main__':
    unittest.main()
