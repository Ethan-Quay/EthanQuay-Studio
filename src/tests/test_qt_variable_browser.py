"""Qt完整变量目录、成员展开及历史指针取值回归；AI协作草稿，责任工程师待确认。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_qt_variable_browser.py
from __future__ import annotations

from pathlib import Path
import os
import struct
import tempfile
import time
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from . import test_qt_shell
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication
from native_symbols import NativeCatalog, NativeSnapshot, CONTRACT
from trace_store import Variable, TraceWriter
from qt_ui.debug_cockpit import DebugCockpitPage, _SymbolExpandWorker
from qt_ui.variable_browser import VariableDirectory, VariableBrowser
from qt_ui.workers import active_workers

APPLICATION = test_qt_shell.APPLICATION


def fixture_catalog():
    """建立含结构、带下标数组、正常/空/不可读指针的合成原生目录。"""
    types = {
        'int': {'kind': 'base', 'name': 'int32_t', 'size': 4, 'encoding': 5},
        'flags': {'kind': 'array', 'name': 'flags[2]', 'type': 'int', 'count': 2, 'size': 8},
        'state': {'kind': 'struct', 'name': 'PdcState', 'size': 12, 'members': [
            {'name': 'distance_mm', 'type': 'int', 'offset': 0},
            {'name': 'flags', 'type': 'flags', 'offset': 4}]},
        'array': {'kind': 'array', 'name': 'int[260]', 'type': 'int', 'count': 260, 'lower': 5, 'size': 1040},
        'pointer': {'kind': 'pointer', 'name': 'PdcState*', 'type': 'state', 'size': 8},
    }
    roots = []
    for key, kind, rva in (('global.GsaPDC_System', 'state', 0), ('global.values', 'array', 0x100),
                           ('global.ptr', 'pointer', 0x20), ('global.null_ptr', 'pointer', 0x28),
                           ('global.bad_ptr', 'pointer', 0x30), ('static.fixture_c.hidden', 'int', 0x40)):
        roots.append({'key': key, 'type': kind, 'rva': rva, 'scope': 'static' if key.startswith('static.') else 'global',
                      'source': 'fixture/PDC_Detect.c', 'line': 7, 'note': '合成测试变量'})
    return NativeCatalog({'contract': CONTRACT, 'address_size': 8, 'types': types, 'roots': roots,
                          'dll_sha256': 'fixture'})


def snapshot(distance):
    """仅提供本帧已采集的安全内存块，错误指针地址没有对应块。"""
    data = bytearray(1600)
    struct.pack_into('<iii', data, 0, distance, 3, 4)
    struct.pack_into('<QQQ', data, 0x20, 0x2000, 0, 0xDEAD)
    for index in range(260):
        struct.pack_into('<i', data, 0x100 + index * 4, index * 2)
    return NativeSnapshot(0x1000, [(0x1000, bytes(data)), (0x2000, struct.pack('<iii', distance + 10, 8, 9))])


class QtVariableBrowserTests(unittest.TestCase):
    """全部通过真实Qt事件和TraceReader工作线程验证，使用合成历史记录。"""

    @classmethod
    def setUpClass(cls):
        """复用同一Qt事件循环，防止多实例运行时冲突。"""
        cls.app = QApplication.instance() or QApplication([])

    def pump(self, condition, timeout=8):
        """持续处理事件并在条件满足后返回，保留明确的超时失败。"""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if condition():
                return True
            time.sleep(.005)
        return False

    def tearDown(self):
        """测试结束后排空后台短任务，避免Qt线程析构时仍在运行。"""
        self.assertTrue(self.pump(lambda: not active_workers(), 8))

    def test_directory_keeps_pointer_and_array_members(self):
        """目录完整保留指针.deref、静态变量与数组实际下界。"""
        catalog = fixture_catalog()
        directory = VariableDirectory(catalogs=(catalog,))
        self.assertIn('global.ptr.deref.distance_mm', directory.items)
        self.assertIn('global.values[264]', directory.items)
        self.assertNotIn('global.values[0]', directory.items)
        self.assertEqual(directory.parents['global.ptr.deref'], 'global.ptr')
        self.assertEqual(directory.parents['global.values[264]'], 'global.values')
        result = directory.search('values', offset=200, limit=200)
        self.assertEqual(result['total'], 261)
        self.assertIn('global.values[264]', result['keys'])
        self.assertEqual(len(directory.search('hidden', scope='static.')['keys']), 1)

    def test_existing_chinese_labels_and_source_are_searchable(self):
        """已有中文说明和来源文件参与检索，目录无需读取源码补文案。"""
        variable = Variable('vehicle.speed', '车辆速度', 'km/h', 'number', 'fixture/speed.c')
        directory = VariableDirectory((variable,))
        self.assertEqual(directory.search('车辆速度')['keys'], ['vehicle.speed'])
        self.assertEqual(directory.search('speed.c')['keys'], ['vehicle.speed'])
        self.assertIn('km/h', directory.tooltip('vehicle.speed'))

    def test_browser_paginates_large_array_and_selects_last_member(self):
        """第一页之外的成员可以搜索、选择并加入监视。"""
        directory = VariableDirectory(catalogs=(fixture_catalog(),))
        browser = VariableBrowser(directory)
        received = []
        browser.watch_requested.connect(lambda key, plot: received.append((key, plot)))
        try:
            self.assertTrue(self.pump(lambda: browser._query_worker is None))
            browser._query.setText('global.values')
            self.assertTrue(self.pump(lambda: browser._query_worker is None and browser._tree.topLevelItemCount() == 200))
            self.assertTrue(browser._next.isEnabled())
            browser._change_page(1)
            self.assertTrue(self.pump(lambda: browser._query_worker is None and browser._tree.topLevelItemCount() == 61))
            last = browser._tree.topLevelItem(60)
            browser._activated(last, 0)
            self.assertEqual(received, [('global.values[264]', True)])
            browser._query.setText('global.ptr.deref.distance')
            self.assertTrue(self.pump(lambda: browser._query_worker is None and browser._tree.topLevelItemCount() == 1))
            self.assertEqual(browser._tree.topLevelItem(0).data(0, Qt.ItemDataRole.UserRole),
                             'global.ptr.deref.distance_mm')
        finally:
            browser.reject()
            browser.deleteLater()

    def test_small_directory_search_uses_chinese_and_source(self):
        """小工程快捷搜索和完整浏览使用相同的中文、来源索引。"""
        page = DebugCockpitPage(APPLICATION)
        try:
            directory = VariableDirectory((Variable('vehicle.speed', '车辆速度', 'km/h', 'number', 'fixture/speed.c'),))
            page._apply_variable_directory(directory)
            page._var_search.setText('车辆速度')
            page._update_var_suggestions()
            self.assertEqual(page._var_suggest_list.count(), 1)
            page._commit_var_search()
            self.assertIn('vehicle.speed', page._watch_keys)
        finally:
            page.shutdown()
            page.close()

    def test_watch_tree_reads_members_and_safe_pointer_status_from_history(self):
        """监视树逐层展开并按游标刷新真实成员，NULL与未采集地址保留原因。"""
        catalog = fixture_catalog()
        page = DebugCockpitPage(APPLICATION)
        try:
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / 'fixture.sqlite3'
                with TraceWriter(path, [Variable('time_ms', '时间', 'ms', 'number', 'fixture')],
                                 {'fixture': True}, native_catalog=catalog) as writer:
                    writer.append(1, 0, {'time_ms': 0}, native_snapshot=snapshot(11))
                    writer.append(2, 100, {'time_ms': 100}, native_snapshot=snapshot(22))
                try:
                    page.load_trace_file(path, silent=True)
                    self.assertTrue(self.pump(lambda: page._trace_reader is not None and page._variable_directory is not None))
                    page._watch_keys.clear()
                    page._curve_keys.clear()
                    for key in ('global.GsaPDC_System', 'global.ptr', 'global.null_ptr', 'global.bad_ptr'):
                        page.add_watch_variable(key, plot=False)
                        page._watch_tree.topLevelItem(page._watch_keys.index(key)).setExpanded(True)
                    self.assertTrue(self.pump(lambda: 'global.bad_ptr.deref' in page._watch_items))
                    self.assertIn('global.GsaPDC_System.distance_mm', page._watch_items)
                    for key in ('global.ptr.deref', 'global.null_ptr.deref', 'global.bad_ptr.deref'):
                        self.assertIn(key, page._watch_items)
                    page._watch_items['global.ptr.deref'][0].setExpanded(True)
                    self.assertTrue(self.pump(lambda: 'global.ptr.deref.distance_mm' in page._watch_items))
                    page._cursor_ms = 0
                    page._refresh_values_at(0)
                    self.assertTrue(self.pump(lambda: page._last_values.get('global.ptr.deref.distance_mm') == 21))
                    self.assertEqual(page._watch_items['global.GsaPDC_System.distance_mm'][0].text(1), '11')
                    self.assertIn('0x0000000000002000', page._watch_items['global.ptr'][0].text(1))
                    self.assertIn('NULL', page._watch_items['global.null_ptr.deref'][0].text(1))
                    self.assertIn('不可读', page._watch_items['global.bad_ptr.deref'][0].text(1))
                    self.assertNotIn('global.GsaPDC_System', page._curve_keys)
                    page._cursor_ms = 100
                    page._refresh_values_at(100)
                    self.assertTrue(self.pump(lambda: page._last_values.get('global.ptr.deref.distance_mm') == 32))
                    self.assertTrue(page._watch_items['global.ptr'][0].isExpanded())
                    page._watch_items['global.ptr.deref.distance_mm'][0].setCheckState(2, Qt.CheckState.Checked)
                    self.assertIn('global.ptr.deref.distance_mm', page._curve_keys)
                    page._watch_items['global.ptr'][0].setExpanded(False)
                    self.assertTrue(self.pump(lambda: 'global.ptr.deref.distance_mm' not in page._watch_items))
                    self.assertIn('global.ptr.deref.distance_mm', page._curve_keys)
                    page._cursor_ms = -1
                    page._refresh_values_at(-1)
                    self.assertTrue(self.pump(lambda: page._watch_items['global.ptr'][0].text(1) == '该时刻无采样'))
                    self.assertIsNone(page._last_values.get('global.ptr'))
                finally:
                    page.shutdown()
        finally:
            page.shutdown()
            page.close()

    def test_background_search_keeps_heartbeat_and_latest_query(self):
        """十二万级目录检索保持Qt心跳，新输入丢弃旧查询。"""
        variables = tuple(Variable(f'global.array[{index}].distance', '', '', 'number', 'fixture')
                          for index in range(128000))
        directory = VariableDirectory(variables)
        browser = VariableBrowser(directory)
        beats = []
        timer = QTimer()
        timer.setInterval(10)
        timer.timeout.connect(lambda: beats.append(time.monotonic()))
        timer.start()
        try:
            browser._query.setText('does-not-exist')
            browser._reload()
            browser._query.setText('array[127999]')
            self.assertTrue(self.pump(lambda: browser._query_worker is None and browser._tree.topLevelItemCount() == 1))
            self.assertIn('[127999]', browser._tree.topLevelItem(0).text(0))
            self.assertGreater(len(beats), 1)
        finally:
            timer.stop()
            browser.reject()
            browser.deleteLater()



    def test_changed_build_directory_is_rejected(self):
        """后台读到另一DLL目录时发布明确失败，旧构建标签不能承接新目录。"""
        from unittest.mock import patch
        catalog = fixture_catalog()
        worker = _SymbolExpandWorker('fixture', 'different-dll')
        loaded, errors = [], []
        worker.symbols_ready.connect(lambda *args: loaded.append(args))
        worker.failed.connect(errors.append)
        with patch('native_symbols.load_catalog', return_value=catalog):
            worker.run()
        self.assertEqual(loaded, [])
        self.assertTrue(errors)
        self.assertIn('切换构建', errors[0])

    def test_bulk_add_rebuilds_tree_once(self):
        """两百项批量选择只更新一次监视树，避免逐条重建全部节点。"""
        from unittest.mock import patch
        page = DebugCockpitPage(APPLICATION)
        try:
            variables = tuple(Variable(f'global.test{index}', '合成变量', '', 'number', 'fixture')
                              for index in range(200))
            page._apply_variable_directory(VariableDirectory(variables))
            with patch.object(page, '_rebuild_watch_table', wraps=page._rebuild_watch_table) as rebuild:
                page.add_watch_variables([(variable.key, False) for variable in variables])
                self.assertEqual(rebuild.call_count, 1)
            self.assertEqual(len(page._watch_keys), 200)
            self.assertEqual(page._watch_tree.topLevelItemCount(), 200)
        finally:
            page.shutdown()
            page.close()

    def test_editing_query_cancels_pending_enter_commit(self):
        """搜索A时回车后改输B，任何迟到查询都不能自动添加A或B。"""
        page = DebugCockpitPage(APPLICATION)
        try:
            variables = tuple(Variable(f'global.value[{index}]', '合成变量', '', 'number', 'fixture')
                              for index in range(5000))
            page._apply_variable_directory(VariableDirectory(variables))
            page._var_search.setText('value[4998]')
            page._commit_var_search()
            self.assertTrue(page._pending_search_commit)
            page._var_search.setText('value[4999]')
            self.assertFalse(page._pending_search_commit)
            self.assertTrue(self.pump(lambda: page._search_worker is None and page._var_suggest_list.count() == 1))
            self.assertEqual(page._watch_keys, [])
        finally:
            page.shutdown()
            page.close()

    def test_dense_history_recovers_values_after_missing_sample(self):
        """旧格式纯标量记录从无采样位置回到有效帧时恢复数值显示。"""
        page = DebugCockpitPage(APPLICATION)
        try:
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / 'dense.sqlite3'
                with TraceWriter(path, [Variable('vehicle.speed', '车辆速度', 'km/h', 'number', 'fixture')],
                                 {'fixture': True}) as writer:
                    writer.append(1, 100, {'vehicle.speed': 99})
                try:
                    page.load_trace_file(path, silent=True)
                    self.assertTrue(self.pump(lambda: page._trace_reader is not None and
                                              page._variable_directory is not None))
                    page._watch_keys = ['vehicle.speed']
                    page._refresh_values_at(99)
                    self.assertTrue(self.pump(lambda: page._watch_items['vehicle.speed'][0].text(1) == '该时刻无采样'))
                    page._refresh_values_at(100)
                    self.assertTrue(self.pump(lambda: page._watch_items['vehicle.speed'][0].text(1) == '99'))
                    self.assertEqual(page._last_values['vehicle.speed'], 99)
                finally:
                    page.shutdown()
        finally:
            page.shutdown()
            page.close()

    def test_failed_trace_switch_clears_previous_values_and_curves(self):
        """切换到损坏记录立即清空旧帧、指针地址与曲线，失败后保持空状态。"""
        page = DebugCockpitPage(APPLICATION)
        try:
            with tempfile.TemporaryDirectory() as folder:
                valid = Path(folder) / 'valid.sqlite3'
                broken = Path(folder) / 'broken.sqlite3'
                broken.write_bytes(b'invalid sqlite fixture')
                with TraceWriter(valid, [Variable('vehicle.speed', '车辆速度', 'km/h', 'number', 'fixture')],
                                 {'fixture': True}) as writer:
                    writer.append(1, 100, {'vehicle.speed': 99})
                try:
                    page.load_trace_file(valid, silent=True)
                    self.assertTrue(self.pump(lambda: page._trace_reader is not None and
                                              page._variable_directory is not None))
                    page.add_watch_variable('vehicle.speed')
                    page._refresh_values_at(100)
                    self.assertTrue(self.pump(lambda: page._last_values.get('vehicle.speed') == 99))
                    page.load_trace_file(broken, silent=True)
                    self.assertIsNone(page._trace_reader)
                    self.assertEqual(page._last_values, {})
                    self.assertEqual(page._value_details, {})
                    self.assertIsNone(page._cursor_ms)
                    self.assertEqual(page._watch_items['vehicle.speed'][0].text(1), '—')
                    self.assertTrue(self.pump(lambda: page._trace_worker is None and
                                              '不可用' in page._trace_info_lbl.text()))
                    self.assertEqual(page._last_values, {})
                    self.assertIsNone(page._variable_directory)
                    self.assertEqual(page._legend_label.text(), '')
                finally:
                    page.shutdown()
        finally:
            page.shutdown()
            page.close()

    def test_container_summaries_preserve_member_name_column(self):
        """容器长摘要保持列宽可调，成员名称拥有独立可见空间。"""
        from PySide6.QtWidgets import QHeaderView
        page = DebugCockpitPage(APPLICATION)
        try:
            page.resize(1200, 800)
            page._apply_variable_directory(VariableDirectory(catalogs=(fixture_catalog(),)))
            page.add_watch_variable('global.GsaPDC_System', plot=False)
            page._last_values['global.GsaPDC_System'] = '结构体 · 128 字节；选择成员查看值'
            page._rebuild_watch_table()
            page.show()
            self.app.processEvents()
            self.assertEqual(page._watch_tree.header().sectionResizeMode(0),
                             QHeaderView.ResizeMode.Interactive)
            self.assertEqual(page._watch_tree.header().sectionResizeMode(1),
                             QHeaderView.ResizeMode.Interactive)
            self.assertGreaterEqual(page._watch_tree.columnWidth(0), 200)
            self.assertLessEqual(page._watch_tree.columnWidth(1), 160)
        finally:
            page.shutdown()
            page.close()
