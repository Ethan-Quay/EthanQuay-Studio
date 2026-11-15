# -*- coding: utf-8 -*-
"""全局变量结构浏览与可拖动分割：不依赖任何DLL/正式源码，只使用合成目录。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_debug_explorer.py
import os
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from debug_explorer import VariableExplorer, parent_key


def synthetic_catalog():
    from native_symbols import catalog_from_json
    import json
    data = {
        'contract': 'hostsim-native-globals-v1',
        'dll_sha256': '0' * 64,
        'address_size': 8,
        'byte_order': 'little',
        'scope': 'synthetic',
        'compilation_units': ['synthetic.c'],
        'types': {
            'void': {'kind': 'void', 'name': 'void', 'size': 0},
            't_u32': {'kind': 'base', 'name': 'unsigned int', 'size': 4, 'encoding': 7},
            't_array': {'kind': 'array', 'name': 'arr', 'type': 't_u32', 'count': 3, 'lower': 0, 'size': 12},
            't_struct': {'kind': 'struct', 'name': 'box', 'size': 8, 'members': [
                {'name': 'a', 'type': 't_u32', 'offset': 0},
                {'name': 'b', 'type': 't_u32', 'offset': 4}]},
        },
        'roots': [
            {'key': 'global.g_array', 'name': 'g_array', 'scope': 'global', 'type': 't_array',
             'rva': 16, 'source': 'synthetic.c', 'line': 3, 'note': ''},
            {'key': 'global.g_struct', 'name': 'g_struct', 'scope': 'global', 'type': 't_struct',
             'rva': 32, 'source': 'synthetic.c', 'line': 4, 'note': ''},
        ],
        'regions': [],
        'coverage': {'root_count': 2, 'addressed_roots': 2, 'unreadable_roots': 0, 'diagnostics': []},
    }
    return catalog_from_json(json.dumps(data))


class DebugExplorerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        """隔离用户设置并加载真实应用资源；类结束时还原补丁。"""
        from tests.gui_support import isolated_studio
        context=isolated_studio();context.__enter__()
        cls.addClassCleanup(context.__exit__,None,None,None)
        folder = tempfile.TemporaryDirectory()
        cls.folder = folder
        cls.environment = patch.dict(os.environ, {
            'PUBLIC_SIM_HOME': folder.name,
            'PUBLIC_SIM_DATA_HOME': str(Path(folder.name) / 'engineering'),
        })
        cls.environment.start()
        try:
            from sim_app import Workbench
            cls.app = Workbench(smoke=True)
            cls.app.update_idletasks()
        except Exception:
            cls.environment.stop()
            folder.cleanup()
            raise

    @classmethod
    def tearDownClass(cls):
        cls.app.destroy()
        cls.environment.stop()
        cls.folder.cleanup()

    def explorer(self, added=None):
        catalog = synthetic_catalog()
        definitions = {item.key: item for item in catalog.variables}
        self.app.debug_definitions = definitions
        self.app._debug_native_catalog = lambda: catalog
        window = VariableExplorer(self.app, catalog=catalog, definitions=definitions,
                                  label_provider=lambda key: key,
                                  on_add=(added.extend if added is not None else None))
        window.update_idletasks()
        self.addCleanup(window.close)
        return window

    def test_parent_key_resolves_members_and_indices(self):
        catalog = synthetic_catalog()
        entries = catalog.entries
        self.assertEqual(parent_key('global.g_array[0]', entries), 'global.g_array')
        self.assertEqual(parent_key('global.g_array', entries), '')
        self.assertEqual(parent_key('global.g_struct.a', entries), 'global.g_struct')

    def test_container_expands_to_array_elements(self):
        window = self.explorer()
        self.assertEqual(sorted(window.tree.get_children('')), ['global.g_array', 'global.g_struct'])
        window.tree.item('global.g_array', open=True)
        window._populate_open()
        self.assertEqual(list(window.tree.get_children('global.g_array')),
                         ['global.g_array[0]', 'global.g_array[1]', 'global.g_array[2]'])
        window.tree.item('global.g_struct', open=True)
        window._populate_open()
        self.assertEqual(list(window.tree.get_children('global.g_struct')),
                         ['global.g_struct.a', 'global.g_struct.b'])

    def test_native_open_populates_only_event_target(self):
        window = self.explorer()
        tree = window.tree
        tree.tk.call('ttk::treeview::OpenItem', str(tree), 'global.g_array')
        self.assertEqual(len(tree.get_children('global.g_array')), 3)
        self.assertEqual(tree.get_children('global.g_struct'), ('global.g_struct::dummy',))
        self.assertEqual(window.visible, 5)
        tree.item('global.g_array', open=False)
        tree.tk.call('ttk::treeview::OpenItem', str(tree), 'global.g_array')
        self.assertEqual(window.visible, 5)

    def test_search_only_expands_matching_paths_and_ancestors(self):
        window = self.explorer()
        window.query.set('g_struct.b');window._rebuild()
        self.assertTrue(window.tree.item('global.g_struct', 'open'))
        self.assertEqual(window.tree.get_children('global.g_struct'), ('global.g_struct.b',))
        self.assertFalse(window.tree.exists('global.g_struct.a'))
        self.assertFalse(window.tree.exists('global.g_array'))

    def test_budget_retains_recovery_placeholder_and_focusing_frees_nodes(self):
        window = self.explorer()
        with patch('debug_explorer.MAX_VISIBLE_NODES', 5):
            window._populate('global.g_array')
            self.assertEqual(window.visible, 5)
            window._populate('global.g_struct')
            self.assertEqual(window.tree.get_children('global.g_struct'), ('global.g_struct::dummy',))
            self.assertIn('上限', window.tree.item('global.g_struct::dummy', 'text'))
            window.tree.selection_set('global.g_struct');window.tree.focus('global.g_struct')
            window._focus_selected_branch()
            self.assertEqual(window.tree.get_children('global.g_struct'),
                             ('global.g_struct.a', 'global.g_struct.b'))
            self.assertLessEqual(window.visible, 5)

    def test_pages_keep_all_array_elements_reachable(self):
        window = self.explorer()
        with patch('debug_explorer.PAGE_SIZE', 2):
            window._populate('global.g_array')
            self.assertEqual(window.tree.get_children('global.g_array'),
                             ('global.g_array[0]', 'global.g_array[1]', 'global.g_array::dummy'))
            self.assertIn('加载更多', window.tree.item('global.g_array::dummy', 'text'))
            window._populate('global.g_array')
            self.assertEqual(window.tree.get_children('global.g_array'),
                             ('global.g_array[0]', 'global.g_array[1]', 'global.g_array[2]'))
            self.assertEqual(window.visible, 5)

    def test_missing_historical_key_is_explicitly_not_collected(self):
        window = self.explorer()
        self.assertEqual(window._text_for({}, 'global.g_array[0]'), ('—', '未采集（当前记录）'))

    def test_bulk_add_container_members(self):
        added = []
        window = self.explorer(added)
        window.tree.selection_set('global.g_array')
        window._add_container_members()
        self.assertEqual(added, ['global.g_array[0]', 'global.g_array[1]', 'global.g_array[2]'])

    def test_search_finds_nested_member_and_shows_current_value(self):
        added = []
        window = self.explorer(added)
        window.query.set('g_array[2]')
        window._rebuild()
        self.assertTrue(window.tree.exists('global.g_array[2]'))
        self.assertTrue(window.tree.item('global.g_array[2]', 'open'))
        window.tree.selection_set('global.g_array[2]')
        window._add_selected()
        self.assertEqual(added, ['global.g_array[2]'])

    def test_sim_app_leaf_members_and_bulk_add(self):
        app = self.app
        catalog = synthetic_catalog()
        app.debug_definitions = {item.key: item for item in catalog.variables}
        app._debug_native_catalog = lambda: catalog
        self.assertEqual(app._debug_leaf_members('global.g_array'),
                         ['global.g_array[0]', 'global.g_array[1]', 'global.g_array[2]'])
        self.assertEqual(app._debug_leaf_members('global.g_struct'),
                         ['global.g_struct.a', 'global.g_struct.b'])
        app.debug_watch_keys = []
        app.debug_curve_keys = []
        added = app._debug_add_keys(app._debug_leaf_members('global.g_array'))
        self.assertEqual(added, 3)
        self.assertEqual(len(app.debug_watch_keys), 3)

    def test_workarea_is_a_draggable_two_pane_splitter(self):
        app = self.app
        self.assertIsInstance(app.debug_workarea, tk.PanedWindow)
        self.assertEqual(len(app.debug_workarea.panes()), 2)
        first, second = app.debug_workarea.panes()
        self.assertGreater(app.debug_workarea.sash_coord(0)[0], 100)
        app.debug_workarea.sash_place(0, 520, 0)
        app.update_idletasks()
        self.assertNotEqual(app.debug_workarea.sash_coord(0)[0], 0)

    def test_follow_toggle_is_visible_and_controls_cursor(self):
        app = self.app
        app._debug_set_follow(False)
        self.assertFalse(app.debug_follow_latest)
        self.assertFalse(app.debug_follow_var.get())
        self.assertIn('固定', app.debug_follow_hint.get())
        app._debug_set_follow(True)
        self.assertTrue(app.debug_follow_latest)
        self.assertTrue(app.debug_follow_var.get())

    def test_condition_probe_explains_missing_record(self):
        app = self.app
        app.debug_trace_path = None
        app.process = None
        text = app._debug_condition_probe({'key': 'global.g_array[0]', 'op': '>', 'value': 1})
        self.assertIn('没有已加载', text)


if __name__ == '__main__':
    unittest.main(verbosity=2)
