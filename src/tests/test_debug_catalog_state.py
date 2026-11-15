"""Current-build and historical catalogues share selectors, never value sources."""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_debug_catalog_state.py
import copy
import hashlib
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from native_symbols import NativeCatalog, NativeSnapshot
from trace_store import TraceWriter, Variable
from tests.test_debug_explorer import synthetic_catalog


class CatalogStateTests(unittest.TestCase):
    def setUp(self):
        """隔离用户设置，历史记录仍只读取其自身合成变量。"""
        from tests.gui_support import isolated_studio
        context=isolated_studio();context.__enter__()
        self.addCleanup(context.__exit__,None,None,None)
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        self.env = patch.dict(os.environ, {'PUBLIC_SIM_HOME': str(self.root),
                                         'PUBLIC_SIM_DATA_HOME': str(self.root/'engineering')})
        self.env.start()
        from sim_app import Workbench
        self.app = Workbench(smoke=True)
        self.catalog = synthetic_catalog()
        self.trace = self.root/'history.sqlite3'
        self.write_trace(self.trace, self.catalog)
        self.digest = hashlib.sha256(self.trace.read_bytes()).hexdigest()

    def tearDown(self):
        self.app.destroy()
        self.env.stop()
        self.assertEqual(hashlib.sha256(self.trace.read_bytes()).hexdigest(), self.digest)
        self.folder.cleanup()

    def write_trace(self, path, catalog):
        with TraceWriter(path, [Variable('time_ms', '时间', 'ms', 'number', 'test')], {},
                         native_catalog=catalog) as writer:
            for seq in range(3):
                snapshot = NativeSnapshot(0, [(16, struct.pack('<5I', *(seq+i for i in range(5))))])
                writer.append(seq, seq*20, {'time_ms': seq*20}, native_snapshot=snapshot)

    def revision(self):
        data = copy.deepcopy(self.catalog.data)
        data['roots'].append({'key': 'global.current_only', 'name': 'current_only', 'scope': 'global',
                              'type': 't_array', 'rva': 100, 'source': 'revision.c', 'line': 1, 'note': ''})
        return NativeCatalog(data)

    def install_build(self, catalog):
        """安装隔离测试构建及对应清单；只用于夹具，不替代真实DLL指纹校验。"""
        import diagnostic_catalog
        definitions = [*diagnostic_catalog.variable_definitions(), *catalog.variables]
        with patch('diagnostic_catalog.full_variable_definitions', return_value=definitions), \
             patch('native_symbols.load_catalog', return_value=catalog), \
             patch('current_runtime.active_build', return_value=(self.root/'synthetic.dll', {})):
            self.app._debug_sync_variables()

    def test_record_is_searchable_without_current_dll_and_drives_curves_and_breakpoint(self):
        app = self.app
        self.assertTrue(app._attach_debug_trace(self.trace))
        self.assertIn('global.g_array[2]', app.debug_definitions)
        self.assertEqual(app._key_from_display('global.g_array[2]'), 'global.g_array[2]')
        self.assertEqual(app._debug_add_keys(['global.g_array[2]']), 1)
        app._studio_cursor(20)
        self.assertEqual(app.debug_tree.item('global.g_array[2]', 'values')[1], '3')
        app.debug_primary.set('global.g_array[2]')
        app._debug_update_curves()
        self.assertIn('global.g_array[2]', app.debug_curve_keys)
        app.debug_condition_key.set('global.g_array[2]')
        app.debug_condition_op.set('>=');app.debug_condition_value.set('3')
        self.assertEqual(app._current_condition()['key'], 'global.g_array[2]')
        app._history_command('run');app.history_last_wall = 100.
        with patch('studio_ui.time.monotonic', return_value=100.05):app._history_tick()
        self.assertEqual(app.debug_control_state, 'condition_hit')

    def test_sync_keeps_current_only_members_and_marks_history_not_collected(self):
        app = self.app;current = self.revision()
        self.install_build(current)
        app._attach_debug_trace(self.trace)
        app._debug_add_keys(['global.current_only[1]'])
        self.install_build(current)
        self.assertIn('global.current_only[1]', app.debug_definitions)
        self.assertIn('global.current_only[1]', app.debug_watch_keys)
        app._studio_cursor(20)
        self.assertIn('未采集', str(app.debug_tree.item('global.current_only[1]', 'values')))
        self.assertEqual(app._debug_child_keys('global.current_only'),
                         ['global.current_only[0]', 'global.current_only[1]', 'global.current_only[2]'])
        self.assertIn('同步完成', app.debug_status.get())
        # Remove from build: old history stays, truly absent current-only keys disappear.
        self.install_build(self.catalog)
        self.assertNotIn('global.current_only', app.debug_definitions)
        self.assertIn('global.g_struct.a', app.debug_definitions)

    def test_switch_records_replaces_history_schema_and_drops_old_tree_members(self):
        app = self.app
        app._attach_debug_trace(self.trace)
        app._debug_add_keys(['global.g_array'])
        self.assertTrue(app.debug_tree.exists('global.g_array'))
        second_data = copy.deepcopy(self.catalog.data)
        second_data['roots'] = [root for root in second_data['roots'] if root['key'] != 'global.g_array']
        second = self.root/'second.sqlite3';self.write_trace(second, NativeCatalog(second_data))
        app._attach_debug_trace(second)
        self.assertNotIn('global.g_array', app.debug_definitions)
        self.assertFalse(app.debug_tree.exists('global.g_array'))
        self.assertIn('global.g_struct.b', app.debug_definitions)
        # Returning to first trace recreates its member tree without stale node state.
        app._attach_debug_trace(self.trace);app._debug_add_keys(['global.g_array'])
        self.assertEqual(len(app.debug_tree.get_children('global.g_array')), 3)

    def test_build_only_curve_is_named_but_never_filled_with_current_values(self):
        app = self.app;self.install_build(self.revision());app._attach_debug_trace(self.trace)
        app.debug_primary.set('global.current_only[1]');app._debug_update_curves()
        app._studio_cursor(20)
        self.assertIn('global.current_only[1]', app.debug_curve_keys)
        self.assertIn('未采集', str(app.debug_tree.item('global.current_only[1]', 'values')))
        self.assertFalse(any(point['key'] == 'global.current_only[1]' for point in app.debug_curve_points))
        labels=[app.debug_canvas.itemcget(i, 'text') for i in app.debug_canvas.find_all()
                if app.debug_canvas.type(i) == 'text']
        self.assertTrue(any('current_only' in label and '未采集' in label for label in labels))

    def test_changed_record_layout_rebuilds_existing_member_tree(self):
        app = self.app;app._attach_debug_trace(self.trace);app._debug_add_keys(['global.g_struct'])
        data = copy.deepcopy(self.catalog.data)
        data['types']['t_struct']['members'][1]['name'] = 'renamed'
        second=self.root/'layout.sqlite3';self.write_trace(second, NativeCatalog(data))
        app._attach_debug_trace(second)
        self.assertIn('global.g_struct.renamed', app.debug_definitions)
        self.assertNotIn('global.g_struct.b', app.debug_definitions)
        kids=app.debug_tree.get_children('global.g_struct')
        self.assertEqual([app.debug_tree.item(i,'text') for i in kids], ['a','renamed'])

    def test_open_explorer_is_invalidated_when_record_changes(self):
        app = self.app;app._attach_debug_trace(self.trace);app._debug_open_explorer()
        previous = app._debug_explorer
        second = self.root/'next.sqlite3';self.write_trace(second, self.revision())
        app._attach_debug_trace(second)
        self.assertFalse(previous.winfo_exists())
        app._debug_open_explorer()
        self.assertIn('global.current_only', app._debug_explorer.catalog.entries)


if __name__ == '__main__':unittest.main()
