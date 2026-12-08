# -*- coding: utf-8 -*-
"""Studio PySide6 (Qt6) 产品级外壳单元测试；AI协作草稿，责任工程师待确认。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_qt_shell.py
from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

APPLICATION = Path(__file__).resolve().parents[1]
for sub in ('core', 'agent', 'replay', 'capture', 'analysis', 'a2l', 'tools_pages', 'build'):
    subdir = APPLICATION / sub
    if subdir.is_dir() and str(subdir) not in sys.path:
        sys.path.insert(0, str(subdir))
if str(APPLICATION) not in sys.path:
    sys.path.append(str(APPLICATION))

HAS_PYSIDE6 = importlib.util.find_spec('PySide6') is not None


@unittest.skipUnless(HAS_PYSIDE6, '当前解释器未安装 PySide6，跳过 Qt6 外壳测试')
class QtStudioShellTests(unittest.TestCase):
    """验证 PySide6 主外壳的主题系统、2D 探头视图、导航切换、双向联动与命令面板。"""

    @classmethod
    def setUpClass(cls) -> None:
        """初始化单例 QApplication，确保全部用例复用同一 Qt 运行时。"""
        from PySide6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])

    def test_theme_tokens_and_svg_icons(self) -> None:
        """验证浅色/深色主题 QSS 生成、未知主题报错及矢量 SVG 图标非空。"""
        from qt_ui.theme import build_stylesheet, get_palette, svg_icon
        light = get_palette('light')
        dark = get_palette('dark')
        self.assertEqual(light.window_bg, '#F4F6F9')
        self.assertEqual(dark.window_bg, '#0B101B')
        self.assertIn('#2563EB', build_stylesheet('light'))
        self.assertIn('#3B82F6', build_stylesheet('dark'))
        icon = svg_icon('sparkles', light.accent, 18)
        self.assertFalse(icon.isNull())
        with self.assertRaises(ValueError):
            get_palette('unknown-theme')

    def test_vehicle_sensor_canvas_topology(self) -> None:
        """验证 12 路超声波探头定义完整且画布支持渲染与主题切换。"""
        from qt_ui.vehicle_canvas import SENSORS_12, VehicleSensorCanvas
        self.assertEqual(len(SENSORS_12), 12)
        codes = {spec.code for spec in SENSORS_12}
        self.assertEqual(codes, {'FLS', 'FL', 'FML', 'FMR', 'FR', 'FRS', 'RLS', 'RL', 'RML', 'RMR', 'RR', 'RRS'})
        canvas = VehicleSensorCanvas(theme_mode='light')
        canvas.resize(420, 280)
        canvas.set_vehicle_context('EXAMPLE_MODEL_A（参考拓扑）', '静态拓扑示意')
        pixmap = canvas.grab()
        self.assertGreater(pixmap.width(), 0)
        canvas.set_theme('dark')
        canvas.close()

    def test_main_window_shell_navigation_and_linkage(self) -> None:
        """验证主外壳默认浅色主题、图标轨切换、工程台折叠/最大化与 AI 双向联动。"""
        from qt_ui.main_window import StudioMainWindow
        win = StudioMainWindow(theme_mode='light', auto_diagnose=False)
        try:
            self.assertEqual(win.current_theme(), 'light')
            win.toggle_theme()
            self.assertEqual(win.current_theme(), 'dark')
            win.toggle_theme()
            self.assertEqual(win.current_theme(), 'light')

            win.select_rail('debug')
            self.assertIs(win._main_stack.currentWidget(), win._debug_page)
            win.select_rail('sim')
            self.assertEqual(win._bench_panel.current_tab_key(), 'replay')
            win.select_rail('calib')
            self.assertEqual(win._bench_panel.current_tab_key(), 'calibration')
            win.select_rail('gov')
            self.assertIs(win._main_stack.currentWidget(), win._gov_page)
            win.select_rail('settings')
            self.assertIs(win._main_stack.currentWidget(), win._settings_page)
            win.select_rail('ai')
            self.assertIs(win._main_stack.currentWidget(), win._bench_panel)

            win.toggle_bench_maximize()
            self.assertFalse(win._ai_panel.isHidden())
            self.assertGreaterEqual(win._splitter.sizes()[0], 300)
            win.toggle_bench_maximize()
            self.assertFalse(win._ai_panel.isHidden())

            win._collapse_bench()
            self.assertTrue(win._main_stack.isHidden())
            win._ai_panel.bench_tab_requested.emit('waveform')
            self.assertIs(win._main_stack.currentWidget(), win._debug_page)
            self.assertFalse(win._main_stack.isHidden())

            win._bench_panel.ask_ai_requested.emit('定位 FLS 通道回波异常')
            self.assertIn('FLS', win._ai_panel._input.toPlainText())
        finally:
            import time
            win.close()
            deadline = time.monotonic() + 10
            while not win._close_ready and time.monotonic() < deadline:
                self._app.processEvents()
                time.sleep(.005)
            self.assertTrue(win._close_ready, '窗口需在释放后台线程后退出')

    def test_command_palette_filtering_and_execution(self) -> None:
        """验证 Ctrl+K 命令面板的关键词过滤与选中执行回调。"""
        from qt_ui.dialogs import CommandItem, CommandPaletteDialog
        triggered = []
        items = [
            CommandItem('切换主题', '浅色与深色切换', 'theme dark', lambda: triggered.append('theme')),
            CommandItem('打开回灌', '进入离线 ASC 队列', 'replay asc', lambda: triggered.append('replay')),
        ]
        dlg = CommandPaletteDialog(items)
        try:
            dlg._filter('replay')
            self.assertEqual(dlg._list.count(), 1)
            dlg._execute_selected()
            self.assertEqual(triggered, ['replay'])
        finally:
            dlg.close()

    def test_code_viewer_breakpoints_and_waveform_canvas(self) -> None:
        """验证 C 源码行号点击断点切换、锁定机制与示波器多通道绘制及游标信号。"""
        from qt_ui.code_viewer import SourceCodeViewer
        from qt_ui.waveform_widget import CHANNEL_COLORS, WaveformCanvas

        viewer = SourceCodeViewer(theme_mode='light')
        toggled = []
        viewer.breakpoint_toggled.connect(toggled.append)
        viewer.load_source('Pdc_Manage.c', '/* test */\nuint16_t a = 10U;\na = a + 1U;\n', breakpoints={2}, active_line=3)
        viewer.request_toggle_breakpoint(3)
        self.assertEqual(toggled, [3])
        viewer.set_breakpoints_locked(True)
        viewer.request_toggle_breakpoint(2)
        self.assertEqual(toggled, [3])
        viewer.set_theme('dark')
        viewer.close()

        wave = WaveformCanvas(theme_mode='light')
        wave.resize(520, 220)
        moved = []
        wave.cursor_moved.connect(moved.append)
        wave.set_series([
            {'key': 'pdc.dist', 'label': 'dist', 'color': CHANNEL_COLORS[0], 'points': [(0, 120), (100, 80), (200, 40)]},
            {'key': 'pdc.thres', 'label': 'thres', 'color': CHANNEL_COLORS[1], 'points': [(0, 50), (100, float('nan')), (200, 50)]},
            {'key': 'global.Struct', 'label': 'Struct', 'color': CHANNEL_COLORS[2], 'points': [(0, '结构体 · 67 字节'), (100, '结构体 · 67 字节')]},
        ], full_range=(0, 200), reset_view=True)
        wave.set_breakpoint_anchor_ms(100)
        wave.set_cursor_ms(100, emit=True)
        self.assertEqual(moved, [100])
        wave.set_normalize(True)
        pm = wave.grab()
        self.assertGreater(pm.width(), 0)
        # 极小尺寸下安全绘制不崩溃
        wave.resize(12, 12)
        wave.grab()
        wave.set_theme('dark')
        wave.close()

    def test_debug_cockpit_watch_and_breakpoint_workflow(self) -> None:
        """验证调试工作台源码加载、断点增删、同色监视绑定与 AI 现场上下文汇总。"""
        import tempfile
        from qt_ui.debug_cockpit import DebugCockpitPage

        page = DebugCockpitPage(APPLICATION, theme_mode='light')
        prompts = []
        page.ask_ai_requested.connect(prompts.append)
        try:
            with tempfile.TemporaryDirectory() as folder:
                src = Path(folder) / 'demo.c'
                src.write_text('int g_val = 0;\nvoid step(void) { g_val += 1; }\n', encoding='utf-8')
                page._workspace_files = {
                    'demo.c': {'relative': 'demo.c', 'path': str(src), 'sha256': 'abc', 'line_count': 2}
                }
                page._catalog = {'files': page._workspace_files}
                page._open_source_file('demo.c')
                page._toggle_breakpoint_on_line(2)
                self.assertEqual(len(page._breakpoints), 1)
                self.assertEqual(page._bp_list.count(), 1)

                page.add_watch_variable('g_val', plot=True)
                self.assertEqual(page._watch_keys, ['g_val'])
                self.assertEqual(page._curve_keys, ['g_val'])
                self.assertIsNotNone(page._channel_color('g_val'))

                # 空输入点击搜索框立即弹出常用观测变量提示
                page._show_var_suggestions()
                self.assertFalse(page._var_suggest_list.isHidden())
                self.assertGreater(page._var_suggest_list.count(), 0)

                # 并入原生展开全局符号后按关键词检索并选中加入监视
                page._catalog = {'dll_sha256': 'sha-demo', 'globals': {'CarConFig': {}}}
                page._on_native_symbols_ready('sha-demo', ['global.CarConFig.isValid', 'global.PdcState.dist'])
                page._var_search.setText('CarConFig')
                page._update_var_suggestions()
                self.assertGreaterEqual(page._var_suggest_list.count(), 1)
                page._commit_var_search()
                self.assertTrue(any('CarConFig' in k for k in page._watch_keys))
                self.assertTrue(page._var_suggest_list.isHidden())
                self.assertFalse(page._suggest_timer.isActive())

                # 回归：即使已存在时间游标且变量不在当前 Trace 中，也必须立即显示在监视表
                page._cursor_ms = 200
                page.add_watch_variable('missing_from_trace_var', plot=True)
                self.assertIn('missing_from_trace_var', page._watch_keys)
                self.assertEqual(page._watch_tree.topLevelItemCount(), len(page._watch_keys))

                page._ask_ai_debug_context()
                self.assertEqual(len(prompts), 1)
                self.assertIn('g_val', prompts[0])
        finally:
            page.shutdown()
            page.close()

    def test_function_breakpoint_controls_and_backend_source_navigation(self) -> None:
        """Qt按钮增删函数断点并兼容行断点，后端source命中字段驱动源码跳转。"""
        import tempfile
        from qt_ui.debug_cockpit import DebugCockpitPage
        page = DebugCockpitPage(APPLICATION)
        try:
            with tempfile.TemporaryDirectory() as folder:
                src = Path(folder) / 'demo.c'
                src.write_text('int value;\nvoid tick(void) {\n value++;\n}\n', encoding='utf-8')
                page._workspace_files = {'demo.c': {'path': str(src), 'sha256': 'abc', 'line_count': 4}}
                page._catalog = {'files': page._workspace_files}
                page._open_source_file('demo.c')
                page._function_input.setText('tick')
                page._function_add_btn.click()
                page._function_input.setText('tick')
                page._function_add_btn.click()
                page._toggle_breakpoint_on_line(3)
                self.assertEqual(len(page._breakpoints), 2)
                self.assertEqual(page._bp_list.count(), 2)
                page._apply_debug_status({
                    'state': 'breakpoint_hit',
                    'location': {'source': str(src), 'line': 3, 'function': 'tick'},
                    'breakpoints': [{'kind': 'function', 'function': 'tick',
                                     'locations': [{'source': 'demo.c', 'line': 3}]}],
                })
                self.assertEqual(page._stop_location['source'], 'demo.c')
                self.assertEqual(page._code_viewer._active_line, 3)
                self.assertIn('demo.c:3', page._loc_lbl.text())
                function_row = next(i for i in range(page._bp_list.count())
                                    if 'tick()' in page._bp_list.item(i).text())
                item = page._bp_list.item(function_row)
                with patch.object(page, '_open_source_file') as open_source:
                    page._on_bp_activated(item)
                    open_source.assert_called_once_with('demo.c', focus_line=3)
                page._bp_list.setCurrentRow(function_row)
                page._bp_del_btn.click()
                self.assertEqual(len(page._breakpoints), 1)
                with patch('qt_ui.debug_cockpit.QMessageBox.warning') as warning:
                    page._function_input.setText('tick()')
                    page._function_add_btn.click()
                    warning.assert_called_once()
                self.assertEqual(len(page._breakpoints), 1)
        finally:
            page.shutdown()
            page.close()

    def test_debug_settings_are_deferred_until_active_session_exits(self) -> None:
        """活动会话保持工程绑定，退出后应用最后收到的配置并刷新快照。"""
        from unittest.mock import Mock
        from qt_ui.debug_cockpit import DebugCockpitPage
        page = DebugCockpitPage(APPLICATION)
        try:
            process = Mock()
            process.poll.return_value = None
            page._process = process
            page._settings = {'repo': 'old-repo'}
            page.apply_settings({'repo': 'next-repo'})
            self.assertEqual(page._settings['repo'], 'old-repo')
            self.assertEqual(page._pending_settings['repo'], 'next-repo')
            process.poll.return_value = 2
            process.returncode = 2
            with patch('qt_ui.debug_cockpit.terminate_owned_process_tree', return_value=True) as cleanup, \
                    patch.object(page, 'reload_catalog') as reload_catalog:
                page._poll_runtime()
                for worker in list(page._cleanup_tasks):
                    worker.wait(2000)
                cleanup.assert_called_once_with(process)
                reload_catalog.assert_called_once()
            self.assertEqual(page._settings['repo'], 'next-repo')
            self.assertIsNone(page._pending_settings)
            self.assertIsNone(page._process)
        finally:
            page.shutdown()
            page.close()

    def test_failed_catalog_reload_clears_breakpoint_binding(self) -> None:
        """刷新快照失败即清除旧函数断点和watchpoint，避免下一构建隐式继承。"""
        from qt_ui.debug_cockpit import DebugCockpitPage
        page = DebugCockpitPage(APPLICATION)
        try:
            page._settings = {'repo': 'missing-repo'}
            page._catalog = {'repo': 'old-repo'}
            page._breakpoints = [{'kind': 'function', 'function': 'tick'}]
            page._watchpoints = [{'expression': 'old_global'}]
            page._function_locations = {'tick': [{'source': 'old.c', 'line': 1}]}
            with patch('source_debugger.load_source_catalog', side_effect=ValueError('stale build')):
                page.reload_catalog()
            self.assertIsNone(page._catalog)
            self.assertEqual(page._breakpoints, [])
            self.assertEqual(page._watchpoints, [])
            self.assertEqual(page._function_locations, {})
            self.assertIsNone(page._current_source)
        finally:
            page.shutdown()
            page.close()

    def test_finish_and_pause_interrupt_transport_controls(self) -> None:
        """验证单步跳出按钮、Shift+F11绑定、pausing中断状态及command_error友好展示。"""
        import json
        import tempfile
        from qt_ui.debug_cockpit import DebugCockpitPage
        page = DebugCockpitPage(APPLICATION)
        try:
            page.set_theme('light')
            self.assertFalse(page._finish_btn.icon().isNull())
            self.assertIn('Shift+F11', page._finish_btn.toolTip())

            with tempfile.TemporaryDirectory() as folder:
                cmd_path = Path(folder) / 'sd-cmd.json'
                page._control_path = cmd_path
                page._debug_state = 'running'
                with patch.object(page, '_is_running', return_value=True):
                    # 1. 运行中且目标在 C 运算：pause 可用，step/next/finish 禁用
                    page._apply_debug_status({'state': 'running', 'inferior_stopped': False})
                    self.assertTrue(page._pause_btn.isEnabled())
                    self.assertFalse(page._finish_btn.isEnabled())
                    self.assertFalse(page._step_btn.isEnabled())

                    # 2. 下发 pause：进入 pausing / interrupt_pending，状态胶囊提示中断中，pause 防重禁用
                    page._apply_debug_status({'state': 'pausing', 'interrupt_pending': True})
                    self.assertIn('中断目标', page._state_pill.text())
                    self.assertFalse(page._pause_btn.isEnabled())
                    self.assertFalse(page._finish_btn.isEnabled())

                    # 3. 收到真实停止：inferior_stopped 为 True，finish 与单步启用
                    page._apply_debug_status({
                        'state': 'paused',
                        'inferior_stopped': True,
                        'interrupt_pending': False,
                        'thread_id': '1',
                        'location': {'file': 'calc.c', 'line': 12, 'function': 'compute'},
                    })
                    self.assertTrue(page._finish_btn.isEnabled())
                    self.assertTrue(page._step_btn.isEnabled())
                    self.assertFalse(page._pause_btn.isEnabled())
                    self.assertIn('compute', page._loc_lbl.text())
                    self.assertIn('线程 1', page._loc_lbl.text())

                    # 4. 点击 finish 按钮下发命令
                    page._finish_btn.click()
                    cmd_data = json.loads(cmd_path.read_text(encoding='utf-8'))
                    self.assertEqual(cmd_data.get('command'), 'finish')

                    # 5. 根帧拒绝时显示友好 command_error
                    page._apply_debug_status({
                        'state': 'paused',
                        'inferior_stopped': True,
                        'command_error': {
                            'command': 'finish',
                            'code': 'finish_unavailable',
                            'message': '当前为最外层栈帧，无法单步跳出；可继续或单步执行',
                        },
                    })
                    self.assertIn('最外层栈帧', page._loc_lbl.text())
                    self.assertEqual(page._command_error['code'], 'finish_unavailable')
        finally:
            page.shutdown()
            page.close()

    def test_dynamic_breakpoint_mutation_in_stopped_state(self) -> None:
        """停驻状态支持动态增删行/函数断点下发IPC，高速运行中则弹窗拦截。"""
        import json
        import tempfile
        from qt_ui.debug_cockpit import DebugCockpitPage
        page = DebugCockpitPage(APPLICATION)
        try:
            with tempfile.TemporaryDirectory() as folder:
                cmd_path = Path(folder) / 'sd-cmd.json'
                page._control_path = cmd_path
                src = Path(folder) / 'logic.c'
                src.write_text('int g = 0;\nvoid run(void) {\n g++;\n}\n', encoding='utf-8')
                page._workspace_files = {'logic.c': {'path': str(src), 'sha256': 'sha-logic', 'line_count': 4}}
                page._catalog = {'files': page._workspace_files}
                page._open_source_file('logic.c')

                with patch.object(page, '_is_running', return_value=True):
                    # 1. 停驻在 breakpoint_hit: inferior_stopped=True，可下发 insert_breakpoint
                    page._apply_debug_status({'state': 'breakpoint_hit', 'inferior_stopped': True, 'breakpoints': []})
                    self.assertFalse(page._code_viewer._locked)
                    self.assertTrue(page._function_add_btn.isEnabled())

                    page._toggle_breakpoint_on_line(3)
                    cmd1 = json.loads(cmd_path.read_text(encoding='utf-8'))
                    self.assertEqual(cmd1['command'], 'insert_breakpoint')
                    self.assertEqual(cmd1['breakpoint']['kind'], 'line')
                    self.assertEqual(cmd1['breakpoint']['line'], 3)
                    self.assertEqual(cmd1['breakpoint']['sha256'], 'sha-logic')

                    # 模拟后端回显该断点
                    page._apply_debug_status({
                        'state': 'breakpoint_hit',
                        'inferior_stopped': True,
                        'breakpoints': [{'kind': 'line', 'source': 'logic.c', 'line': 3, 'sha256': 'sha-logic'}],
                    })
                    self.assertIn(3, page._code_viewer._breakpoints)

                    # 2. 再次点击第 3 行，下发 delete_breakpoint
                    page._toggle_breakpoint_on_line(3)
                    cmd2 = json.loads(cmd_path.read_text(encoding='utf-8'))
                    self.assertEqual(cmd2['command'], 'delete_breakpoint')
                    self.assertEqual(cmd2['breakpoint']['line'], 3)

                    # 3. 动态添加函数断点
                    page._function_input.setText('run')
                    page._function_add_btn.click()
                    cmd3 = json.loads(cmd_path.read_text(encoding='utf-8'))
                    self.assertEqual(cmd3['command'], 'insert_breakpoint')
                    self.assertEqual(cmd3['breakpoint']['kind'], 'function')
                    self.assertEqual(cmd3['breakpoint']['function'], 'run')
        finally:
            page.shutdown()
            page.close()

    def test_call_stack_and_locals_inspection(self) -> None:
        """调用栈双击导航源码，局部变量表区分入参与变量，断点重定位呈现偏移标识。"""
        import tempfile
        from qt_ui.debug_cockpit import DebugCockpitPage
        page = DebugCockpitPage(APPLICATION)
        try:
            with tempfile.TemporaryDirectory() as folder:
                src = Path(folder) / 'calc.c'
                src.write_text('int compute(int limit) {\n int sum = 0;\n return sum;\n}\n', encoding='utf-8')
                page._workspace_files = {'calc.c': {'path': str(src), 'sha256': 'sha-calc', 'line_count': 4}}
                page._catalog = {'files': page._workspace_files}
                page._open_source_file('calc.c')

                # 模拟 GDB 停驻返回调用栈、局部变量与第2行重定位至第3行
                page._apply_debug_status({
                    'state': 'breakpoint_hit',
                    'inferior_stopped': True,
                    'thread_id': '1',
                    'call_stack': [
                        {'frame_id': 0, 'function': 'compute', 'file': str(src), 'line': 2},
                        {'frame_id': 1, 'function': 'main', 'file': 'main.c', 'line': 10},
                    ],
                    'locals_frame_id': 0,
                    'locals': [
                        {'name': 'limit', 'type': 'int', 'value': '100', 'is_argument': True},
                        {'name': 'sum', 'type': 'int', 'value': '0', 'is_argument': False},
                        {'name': 'buf', 'type': 'struct Buffer', 'value': None, 'is_argument': False},
                    ],
                    'breakpoints': [
                        {
                            'kind': 'line',
                            'source': 'calc.c',
                            'line': 2,
                            'locations': [{
                                'source': 'calc.c',
                                'line': 3,
                                'resolved_line': 3,
                                'line_offset': 1,
                                'relocated': True,
                            }],
                        },
                    ],
                })

                # 1. 验证调用栈树构建
                self.assertEqual(page._stack_tree.topLevelItemCount(), 2)
                top_frame = page._stack_tree.topLevelItem(0)
                self.assertEqual(top_frame.text(1), 'compute')
                self.assertIn('calc.c:2', top_frame.text(2))

                # 2. 验证局部变量表构建及入参区分
                self.assertEqual(page._locals_tree.topLevelItemCount(), 3)
                arg_item = page._locals_tree.topLevelItem(0)
                self.assertIn('limit', arg_item.text(0))
                self.assertIn('📦', arg_item.text(0))
                self.assertEqual(arg_item.text(2), '100')

                var_item = page._locals_tree.topLevelItem(1)
                self.assertIn('sum', var_item.text(0))
                self.assertIn('🔹', var_item.text(0))

                struct_item = page._locals_tree.topLevelItem(2)
                self.assertIn('复合类型', struct_item.text(2))

                # 3. 验证断点重定位呈现
                self.assertEqual(page._bp_list.count(), 1)
                bp_item = page._bp_list.item(0)
                self.assertIn('calc.c:2 ↷ 第3行 (+1)', bp_item.text())

                # 4. 双击调用栈第 0 帧触发源码高亮定位
                with patch.object(page, '_open_source_file') as open_source:
                    page._on_stack_frame_activated(top_frame, 0)
                    open_source.assert_called_once_with('calc.c', focus_line=2)

                # 5. 目标恢复运行 (running)，调用栈与局部变量表自动清空
                page._apply_debug_status({'state': 'running', 'inferior_stopped': False})
                self.assertEqual(page._stack_tree.topLevelItemCount(), 0)
                self.assertEqual(page._locals_tree.topLevelItemCount(), 0)
        finally:
            page.shutdown()
            page.close()


    def test_trace_queries_keep_ui_responsive_and_reject_stale_results(self) -> None:
        """耗时Trace加载和曲线采样在后台执行，旧游标结果不覆盖最新选择。"""
        import threading
        import time
        from PySide6.QtCore import QTimer
        from qt_ui.debug_cockpit import DebugCockpitPage

        opening = threading.Event()
        release_open = threading.Event()
        reading_curve = threading.Event()
        release_curve = threading.Event()
        thread_ids = []

        class SlowTraceReader:
            """用可控等待模拟大记录，记录连接及所有查询线程。"""

            def __init__(self, path):
                """记录后台创建线程并等待测试释放加载。"""
                thread_ids.append(threading.get_ident())
                opening.set()
                if not release_open.wait(5):
                    raise RuntimeError('等待测试释放加载超时')
                self.keys = ('speed',)
                self.key_indexes = {'speed': 0}
                self.native_catalog = None

            def bounds(self):
                """返回固定帧范围并记录调用线程。"""
                thread_ids.append(threading.get_ident())
                return {'frames': 2, 'first_ms': 10, 'last_ms': 20}

            def at(self, time_ms, *, keys=None):
                """返回与游标时间对应的模拟变量值。"""
                thread_ids.append(threading.get_ident())
                return {'values': {'speed': time_ms}}

            def curve(self, keys, first_ms, last_ms, *, max_points):
                """等待测试释放后返回两个曲线点。"""
                thread_ids.append(threading.get_ident())
                reading_curve.set()
                if not release_curve.wait(5):
                    raise RuntimeError('等待测试释放曲线超时')
                return [(10, [1]), (20, [2])]

            def close(self):
                """记录关闭连接所在的线程。"""
                thread_ids.append(threading.get_ident())

        def pump_until(predicate, timeout=5):
            """在限定时间内处理Qt事件并等待可观察条件。"""
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                self._app.processEvents()
                if predicate():
                    return True
                time.sleep(0.005)
            return False

        page = DebugCockpitPage(APPLICATION)
        ui_thread = threading.get_ident()
        try:
            with patch('trace_store.TraceReader', SlowTraceReader):
                page.load_trace_file(Path('fixture.sqlite3'))
                self.assertTrue(opening.wait(2))
                pulse = []
                QTimer.singleShot(0, lambda: pulse.append('responsive'))
                self.assertTrue(pump_until(lambda: pulse))
                self.assertIsNone(page._trace_reader)
                release_open.set()
                self.assertTrue(pump_until(reading_curve.is_set))
                pulse.clear()
                QTimer.singleShot(0, lambda: pulse.append('responsive'))
                self.assertTrue(pump_until(lambda: pulse))
                page._refresh_values_at(10)
                page._refresh_values_at(20)
                release_curve.set()
                self.assertTrue(pump_until(lambda: page._last_values.get('speed') == 20))
                self.assertTrue(pump_until(lambda: page._legend_label.text() == '1 路曲线'))
                self.assertTrue(all(ident != ui_thread for ident in thread_ids))
        finally:
            release_open.set()
            release_curve.set()
            page.shutdown()
            page.close()
        self.assertTrue(all(ident != ui_thread for ident in thread_ids))

    def test_status_poll_thread_runs_and_main_timer_does_not_duplicate_read(self) -> None:
        """状态轮询线程持续运行，主线程定时器不重复读取同一状态文件。"""
        import json
        import tempfile
        import time
        from qt_ui.debug_cockpit import DebugCockpitPage, _StatusPollWorker

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'status.json'
            path.write_text(json.dumps({'state': 'paused', 'updated_at': 1}), encoding='utf-8')
            worker = _StatusPollWorker(path, None)
            seen = []
            worker.status_ready.connect(seen.append)
            worker.start()
            try:
                deadline = time.monotonic() + 3
                while not seen and time.monotonic() < deadline:
                    self._app.processEvents()
                    time.sleep(0.01)
                self.assertEqual(seen[0]['state'], 'paused')
                time.sleep(0.15)
                self.assertTrue(worker.isRunning())
                page = DebugCockpitPage(APPLICATION)
                try:
                    page._status_path = path
                    page._status_worker = worker
                    with patch('pathlib.Path.read_text', side_effect=AssertionError('主线程重复读取状态')):
                        page._poll_runtime()
                finally:
                    page._status_worker = None
                    page.shutdown()
                    page.close()
            finally:
                worker.request_stop()
                self.assertTrue(worker.wait(3000))


    def test_status_signal_from_old_session_is_ignored(self) -> None:
        """切换会话后忽略旧轮询线程的状态，当前线程的状态仍可更新界面。"""
        from qt_ui.debug_cockpit import DebugCockpitPage, _StatusPollWorker

        page = DebugCockpitPage(APPLICATION)
        old_worker = _StatusPollWorker(None, None)
        current_worker = _StatusPollWorker(None, None)
        try:
            old_worker.status_ready.connect(page._apply_worker_status)
            current_worker.status_ready.connect(page._apply_worker_status)
            page._status_worker = current_worker
            with patch.object(page, '_apply_debug_status') as apply_status:
                old_worker.status_ready.emit({'state': 'paused'})
                current_worker.status_ready.emit({'state': 'running'})
                apply_status.assert_called_once_with({'state': 'running'})
                page._status_worker = None
                current_worker.status_ready.emit({'state': 'paused'})
                apply_status.assert_called_once()
        finally:
            page._status_worker = None
            page.shutdown()
            page.close()

    def test_live_curve_can_render_while_newer_refresh_is_pending(self) -> None:
        """实时帧持续到来时，同一窗口已完成的曲线仍可显示，切换窗口后旧结果失效。"""
        from types import SimpleNamespace
        from unittest.mock import Mock
        from qt_ui.debug_cockpit import DebugCockpitPage

        page = DebugCockpitPage(APPLICATION)
        worker = Mock()
        try:
            page._trace_reader = SimpleNamespace(key_indexes={'speed': 0})
            page._trace_worker = worker
            page._trace_bounds = {'frames': 2, 'first_ms': 10, 'last_ms': 20}
            page._curve_keys = ['speed']
            page._refresh_waveform(reset_view=True)
            old_sequence = page._trace_curve_sequence
            page._refresh_waveform(reset_view=True)
            page._on_trace_curve(page._trace_generation, old_sequence, (['speed'], 10, 20, [(10, [1]), (20, [2])]))
            self.assertEqual(page._legend_label.text(), '1 路曲线')
            self.assertEqual(page._trace_rendered_curve_sequence, old_sequence)
            page._curve_keys = ['other']
            page._refresh_waveform()
            page._on_trace_curve(page._trace_generation, old_sequence + 1, (['speed'], 10, 20, [(10, [3])]))
            self.assertEqual(page._legend_label.text(), '未勾选曲线通道')
            self.assertEqual(page._trace_rendered_curve_sequence, old_sequence)
        finally:
            page._trace_worker = None
            page.shutdown()
            page.close()

    def test_trace_switch_ignores_old_worker_results_and_coalesces_bounds(self) -> None:
        """切换记录丢弃旧线程结果，连续帧边界合并到一次最新游标刷新。"""
        from types import SimpleNamespace
        from unittest.mock import Mock
        from qt_ui.debug_cockpit import DebugCockpitPage

        page = DebugCockpitPage(APPLICATION)
        worker = Mock()
        try:
            page._trace_worker = worker
            old_generation = page._trace_generation
            page._close_trace_reader()
            worker.request_stop.assert_called_once()
            page._on_trace_opened(old_generation, SimpleNamespace(keys=['old']),
                                  {'frames': 1, 'first_ms': 1, 'last_ms': 1})
            self.assertIsNone(page._trace_reader)
            current = page._trace_generation
            page._on_trace_bounds(current, {'frames': 1, 'first_ms': 1, 'last_ms': 10})
            page._on_trace_bounds(current, {'frames': 2, 'first_ms': 1, 'last_ms': 20})
            self.assertTrue(page._trace_refresh_timer.isActive())
            with patch.object(page, '_refresh_values_at') as values, \
                    patch.object(page, '_refresh_waveform') as waveform:
                page._trace_refresh_timer.stop()
                page._refresh_live_trace()
            values.assert_called_once_with(20)
            waveform.assert_called_once_with(reset_view=False)
            self.assertEqual(page._cursor_ms, 20)
        finally:
            page._retired_trace_workers.clear()
            page.shutdown()
            page.close()


    def test_public_curve_background_and_manual_range_preserve_values(self):
        """分轨底色不继承通道画刷，固定纵轴保留真实读数和标志量阶梯。"""
        from qt_ui.waveform_widget import WaveformCanvas
        from qt_ui.theme import get_palette
        public_wave = WaveformCanvas()
        public_points = [(0, 65535), (100, 650), (200, 900)]
        try:
            public_wave.resize(800, 400)
            public_wave.set_series([
                {'key': 'mode', 'color': '#2563EB', 'points': [(0, 0), (200, 1)], 'kind': 'flag'},
                {'key': 'distance', 'color': '#D97706', 'points': public_points}],
                full_range=(0, 200), reset_view=True)
            for public_theme in ('light', 'dark'):
                public_wave.set_theme(public_theme)
                public_image = public_wave.grab().toImage()
                public_ratio = public_wave.devicePixelRatioF()
                public_lane = public_wave._lane_plot_rects[1][1]
                public_color = public_image.pixelColor(int(25 * public_ratio), int(public_lane.center().y() * public_ratio))
                public_palette = get_palette(public_theme)
                self.assertEqual(public_color.name(), (public_palette.code_bg if public_theme == 'light' else public_palette.surface_alt).lower())
            public_wave.public_set_y_range('distance', 0, 2000)
            self.assertEqual(public_wave._track_y_axis(public_wave._series[1], (0, 200))[:2], (0, 2000))
            self.assertEqual(public_wave._value_at(public_wave._series[1]['points'], 0), 65535)
            self.assertEqual(public_points, [(0, 65535), (100, 650), (200, 900)])
            public_wave.public_set_y_range('mode', -1, 2)
            self.assertTrue(public_wave._track_y_axis(public_wave._series[0], (0, 200))[3])
            for public_low, public_high in ((1, 1), (2, 1), (float('nan'), 1), (0, float('inf'))):
                with self.assertRaises(ValueError):
                    public_wave.public_set_y_range('distance', public_low, public_high)
            public_wave.public_set_y_range('distance')
            self.assertGreaterEqual(public_wave._track_y_axis(public_wave._series[1], (0, 200))[1], 65535)
        finally:
            public_wave.close()

    def test_public_curve_zoom_refines_samples_and_restores_overview(self):
        """深度放大细化真实采样，缩小立即恢复全程概览，粗采样不会永久替代细节。"""
        from types import SimpleNamespace
        from unittest.mock import Mock
        from qt_ui.debug_cockpit import DebugCockpitPage
        public_page = DebugCockpitPage(APPLICATION)
        public_worker = Mock()
        try:
            public_page._trace_reader = SimpleNamespace(key_indexes={'distance': 0})
            public_page._trace_worker = public_worker
            public_page._trace_bounds = {'frames': 12000, 'first_ms': 0, 'last_ms': 11990}
            public_page._curve_keys = ['distance']
            public_page._refresh_waveform(reset_view=True)
            public_rows = [(public_time, [100]) for public_time in range(0, 12000, 10)]
            public_page._on_trace_curve(public_page._trace_generation, public_page._trace_curve_sequence,
                                     (['distance'], 0, 11990, public_rows))
            public_worker.reset_mock()
            public_page._waveform._view_range = (5000, 5100)
            public_page._refresh_waveform()
            self.assertEqual(public_worker.request.call_count, 1)
            self.assertEqual(public_worker.request.call_args.args[-2:], (4950, 5150))
            public_detail = [(public_time, [777 if public_time == 5055 else 100]) for public_time in range(4950, 5151)]
            public_page._on_trace_curve(public_page._trace_generation, public_page._trace_curve_sequence,
                                     (['distance'], 4950, 5150, public_detail))
            self.assertIn((5055, 777), public_page._waveform._series[0]['points'])
            public_page._waveform._view_range = (0, 11990)
            public_page._on_waveform_window_changed(0, 11990)
            self.assertEqual(public_page._waveform._series[0]['points'][-1][0], 11990)
            public_page._public_curve_refresh_timer.stop()
            public_worker.reset_mock()
            public_page._public_flush_curve_window()
            public_worker.request.assert_not_called()
        finally:
            public_page._trace_worker = None
            public_page.shutdown()
            public_page.close()

    def test_public_curve_cache_refreshes_on_live_frame_change(self):
        """即使时间窗未变化，新录制帧也会使曲线缓存失效。"""
        from types import SimpleNamespace
        from unittest.mock import Mock
        from qt_ui.debug_cockpit import DebugCockpitPage
        public_page = DebugCockpitPage(APPLICATION)
        public_worker = Mock()
        try:
            public_page._trace_reader = SimpleNamespace(key_indexes={'speed': 0})
            public_page._trace_worker = public_worker
            public_page._trace_bounds = {'frames': 2, 'first_ms': 0, 'last_ms': 100}
            public_page._curve_keys = ['speed']
            public_page._refresh_waveform(reset_view=True)
            public_page._on_trace_curve(public_page._trace_generation, public_page._trace_curve_sequence,
                                     (['speed'], 0, 100, [(0, [1]), (100, [2])]))
            public_worker.reset_mock()
            public_page._refresh_waveform()
            public_worker.request.assert_not_called()
            public_page._trace_bounds = {'frames': 3, 'first_ms': 0, 'last_ms': 100}
            public_page._refresh_waveform()
            public_worker.request.assert_called_once()
        finally:
            public_page._trace_worker = None
            public_page.shutdown()
            public_page.close()

    def test_public_independent_track_zoom_requests_its_own_detail_window(self):
        """单轨放大时按该轨时间窗查询，其他轨道维持完整范围。"""
        from types import SimpleNamespace
        from unittest.mock import Mock
        from qt_ui.debug_cockpit import DebugCockpitPage
        public_page = DebugCockpitPage(APPLICATION)
        public_worker = Mock()
        try:
            public_page._trace_reader = SimpleNamespace(key_indexes={'a': 0, 'b': 1})
            public_page._trace_worker = public_worker
            public_page._trace_bounds = {'frames': 12000, 'first_ms': 0, 'last_ms': 11990}
            public_page._curve_keys = ['a', 'b']
            public_page._refresh_waveform(reset_view=True)
            public_rows = [(public_time, [1, 2]) for public_time in range(0, 12000, 10)]
            public_page._on_trace_curve(public_page._trace_generation, public_page._trace_curve_sequence,
                                     (['a', 'b'], 0, 11990, public_rows))
            public_page._waveform.set_sync_x(False)
            public_page._waveform._track_ranges = {'a': (5000, 5050), 'b': (0, 11990)}
            public_page._refresh_waveform()
            public_windows = public_worker.request.call_args.args[-1]
            self.assertEqual(public_windows, {'a': (4975, 5075), 'b': (0, 11990)})
            public_result = {'a': [(5000, 1), (5025, 999), (5050, 1)], 'b': [(0, 2), (11990, 2)]}
            public_page._on_trace_curve(public_page._trace_generation, public_page._trace_curve_sequence,
                                     (['a', 'b'], 0, 11990, public_result, public_windows))
            self.assertIn((5025, 999), public_page._waveform._series[0]['points'])
            self.assertEqual(public_page._waveform._series[1]['points'][-1], (11990, 2))
        finally:
            public_page._trace_worker = None
            public_page.shutdown()
            public_page.close()

    def test_public_wheel_refresh_requests_are_coalesced_and_cancelled_on_close(self):
        """连续滚轮只提交最后时间窗的查询，关闭记录取消延迟刷新。"""
        from PySide6.QtTest import QTest
        from qt_ui.debug_cockpit import DebugCockpitPage
        public_page = DebugCockpitPage(APPLICATION)
        try:
            with patch.object(public_page, '_refresh_waveform') as public_refresh:
                for public_index in range(20):
                    public_page._on_waveform_window_changed(public_index, public_index + 50)
                public_refresh.assert_not_called()
                QTest.qWait(100)
                public_refresh.assert_called_once_with(reset_view=False)
                public_page._on_waveform_window_changed(0, 200)
                public_page._close_trace_reader()
                QTest.qWait(100)
                self.assertEqual(public_refresh.call_count, 1)
        finally:
            public_page.shutdown()
            public_page.close()

    def test_public_embedded_tools_escape_navigation_and_project_binding(self):
        """工具嵌入同一工作区，Esc后可用、隐藏停止轮询、切工程清除旧输入。"""
        import time
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from qt_ui.main_window import StudioMainWindow
        public_window = StudioMainWindow(auto_diagnose=False)
        public_window._debug_page.apply_settings = lambda public_settings: None
        public_window.show()
        try:
            for public_operation, public_key in (('a2l', 'engineering'), ('zone', 'zone')):
                public_window.open_tool(public_operation)
                self._app.processEvents()
                public_page, public_dialog = public_window._public_embedded_tools[public_key]
                self.assertFalse(public_dialog.isWindow())
                self.assertTrue(public_dialog.isVisible())
                QTest.keyClick(public_dialog, Qt.Key.Key_Escape)
                public_window.open_tool(public_operation)
                self._app.processEvents()
                self.assertTrue(public_dialog.isVisible())
                self.assertTrue(public_dialog._timer.isActive())
                public_window.select_rail('ai')
                self._app.processEvents()
                self.assertFalse(public_dialog._timer.isActive())
            public_window.select_rail('debug')
            public_window._route_context_to_ai('trace context')
            self.assertIs(public_window._main_stack.currentWidget(), public_window._debug_page)
            self.assertTrue(public_window._ai_panel.isVisible())
            with patch.object(public_window, 'refresh_diagnosis'):
                public_window._on_settings_saved({**public_window._settings, 'repo': str(APPLICATION)})
            self.assertEqual(public_window._public_embedded_tools, {})
            public_window.open_tool('a2l')
            self.assertEqual(public_window._public_embedded_tools['engineering'][1]._settings['repo'], str(APPLICATION))
        finally:
            public_window.close()
            public_deadline = time.monotonic() + 10
            while not public_window._close_ready and time.monotonic() < public_deadline:
                self._app.processEvents()
                time.sleep(.005)
            self.assertTrue(public_window._close_ready)


if __name__ == '__main__':
    unittest.main()
