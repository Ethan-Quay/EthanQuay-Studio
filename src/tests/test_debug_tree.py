# -*- coding: utf-8 -*-
"""变量监视树的逐级展开契约；合成目录，不依赖 DLL。作者：阙华庭（Ethan Quay）。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_debug_tree.py
import os
import unittest
from unittest.mock import patch

from trace_store import Variable


class FakeCatalog:
    """最小目录：数组 arr[3]（元素是结构体）+ 结构体 obj（含子结构体 sub）。"""

    def __init__(self):
        self.entries = {}
        self._add('global.arr', 'text')
        for index in range(3):
            self._add(f'global.arr[{index}]', 'text')
            self._add(f'global.arr[{index}].a', 'number')
            self._add(f'global.arr[{index}].b', 'number')
        self._add('global.obj', 'text')
        self._add('global.obj.x', 'number')
        self._add('global.obj.sub', 'text')
        self._add('global.obj.sub.y', 'number')
        self._add('global.scalar', 'number')

    def _add(self, key, kind):
        self.entries[key] = {'root': {'key': 'global', 'scope': 'global'}, 'type': kind, 'ops': (), 'bit': None}


def definitions_for(catalog):
    result = {}
    for key, entry in catalog.entries.items():
        kind = 'text' if entry['type'] == 'text' else 'number'
        result[key] = Variable(key, key, 'cm' if kind == 'number' else '', kind, '合成目录')
    return result


class FakeValues(dict):
    def display(self, key):
        return None

    def status(self, key):
        return ''


class DebugTreeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        """隔离用户设置并加载真实应用资源；类结束时还原补丁。"""
        from tests.gui_support import isolated_studio
        context=isolated_studio();context.__enter__()
        cls.addClassCleanup(context.__exit__,None,None,None)
        import tempfile
        from sim_app import Workbench
        cls.folder = tempfile.TemporaryDirectory()
        cls.environment = patch.dict(os.environ, {
            'PUBLIC_SIM_HOME': cls.folder.name,
            'PUBLIC_SIM_DATA_HOME': os.path.join(cls.folder.name, 'engineering'),
        })
        cls.environment.start()
        cls.app = Workbench(smoke=True)
        cls.app.update_idletasks()
        cls.catalog = FakeCatalog()
        cls.app._debug_native_catalog = lambda: cls.catalog
        cls.app._debug_child_index = None
        cls.app._debug_child_stamp = None
        cls.app._set_debug_definitions(definitions_for(cls.catalog))
        cls.app.debug_watch_keys = []
        cls.app.debug_curve_keys = []

    @classmethod
    def tearDownClass(cls):
        cls.app.destroy()
        cls.environment.stop()
        cls.folder.cleanup()

    def setUp(self):
        self.app.debug_watch_keys = []
        self.app.debug_curve_keys = []
        self.app._debug_clear_variables()

    def render(self, **values):
        self.app._render_debug_rows({'values': FakeValues(values)}, self.app.debug_definitions)
        self.app.update_idletasks()

    def test_parent_key_parses_array_and_members(self):
        from sim_app import _tree_parent_key
        self.assertEqual(_tree_parent_key('global.a[0][1]'), 'global.a[0]')
        self.assertEqual(_tree_parent_key('global.a.b'), 'global.a')
        self.assertEqual(_tree_parent_key('global.a[0]'), 'global.a')
        self.assertIsNone(_tree_parent_key('global.a'))
        self.assertEqual(_tree_parent_key('static.file_x.var'), 'static.file_x')

    def test_direct_children_not_deep_leaves(self):
        children = self.app._debug_child_keys('global.arr')
        self.assertEqual(children, ['global.arr[0]', 'global.arr[1]', 'global.arr[2]'])
        self.assertNotIn('global.arr[0].a', children)
        self.assertEqual(self.app._debug_child_keys('global.obj'), ['global.obj.x', 'global.obj.sub'])

    def test_array_added_once_shows_all_elements(self):
        self.app.debug_watch_keys = ['global.arr']
        self.render()
        self.assertTrue(self.app.debug_tree.exists('global.arr'))
        self.assertTrue(self.app.debug_tree.item('global.arr', 'open'))
        kids = self.app.debug_tree.get_children('global.arr')
        self.assertEqual(len(kids), 3)
        self.assertEqual([self.app.debug_tree.item(iid, 'text') for iid in kids], ['[0]', '[1]', '[2]'])
        self.assertEqual(self.app.debug_tree.item(kids[0], 'values')[0], '[0]')

    def test_second_and_third_level_expand(self):
        self.app.debug_watch_keys = ['global.arr']
        self.render()
        element = self.app.debug_tree.get_children('global.arr')[0]
        self.app.debug_tree.item(element, open=True)
        self.app._debug_tree_opened()
        members = self.app.debug_tree.get_children(element)
        self.assertEqual([self.app.debug_tree.item(iid, 'text') for iid in members], ['a', 'b'])
        self.app.debug_watch_keys = ['global.obj']
        self.render()
        sub = 'global.obj::global.obj.sub'
        self.app.debug_tree.item(sub, open=True)
        self.app._debug_tree_opened()
        self.assertEqual([self.app.debug_tree.item(iid, 'text') for iid in self.app.debug_tree.get_children(sub)], ['y'])

    def test_native_tk_open_event_loads_focused_node_before_open_flag(self):
        self.app.debug_watch_keys = ['global.arr', 'global.obj']
        self.render()
        tree = self.app.debug_tree
        element = tree.get_children('global.arr')[0]
        self.assertFalse(tree.item(element, 'open'))
        # Tcl generates <<TreeviewOpen>> BEFORE it sets -open true.
        tree.tk.call('ttk::treeview::OpenItem', str(tree), element)
        self.app.update_idletasks()
        self.assertTrue(tree.item(element, 'open'))
        self.assertEqual([tree.item(i, 'text') for i in tree.get_children(element)], ['a', 'b'])
        other = 'global.obj::global.obj.sub'
        self.assertEqual(tree.get_children(other), (other + '#dummy',))
        tree.tk.call('ttk::treeview::OpenItem', str(tree), other)
        self.assertEqual([tree.item(i, 'text') for i in tree.get_children(other)], ['y'])
        # Reopening the same node must not insert duplicates.
        tree.item(other, open=False)
        tree.tk.call('ttk::treeview::OpenItem', str(tree), other)
        self.assertEqual(len(tree.get_children(other)), 1)

    def test_values_follow_frames(self):
        self.app.debug_watch_keys = ['global.arr']
        self.render(**{'global.arr[0].a': 7})
        element = self.app.debug_tree.get_children('global.arr')[0]
        self.app.debug_tree.item(element, open=True)
        self.app._debug_tree_opened()
        child = element + '::global.arr[0].a'
        self.assertEqual(self.app.debug_tree.item(child, 'values')[1], '7')
        self.render(**{'global.arr[0].a': 9})
        self.assertEqual(self.app.debug_tree.item(child, 'values')[1], '9')

    def test_remove_top_node_drops_whole_branch(self):
        self.app.debug_watch_keys = ['global.arr']
        self.render()
        element = self.app.debug_tree.get_children('global.arr')[0]
        self.assertTrue(self.app.debug_tree.exists(element))
        self.app.debug_tree.selection_set(element)
        self.app._debug_remove_variable()
        self.assertNotIn('global.arr', self.app.debug_watch_keys)
        self.assertFalse(self.app.debug_tree.exists('global.arr'))
        self.assertFalse(self.app.debug_tree.exists(element))
        self.assertEqual(self.app.debug_tree.get_children(), ())

    def test_clear_drops_all_nodes(self):
        self.app.debug_watch_keys = ['global.arr', 'global.scalar']
        self.render()
        self.assertTrue(self.app.debug_tree.get_children())
        self.app._debug_clear_variables()
        self.assertEqual(self.app.debug_tree.get_children(), ())

    def test_large_container_is_capped_with_hint(self):
        from sim_app import MAX_DEBUG_TREE_CHILDREN
        big = FakeCatalog()
        for index in range(MAX_DEBUG_TREE_CHILDREN + 5):
            big._add(f'global.big[{index}]', 'number')
        big._add('global.big', 'text')
        self.app._debug_native_catalog = lambda: big
        self.app._debug_child_index = None
        self.app._debug_child_stamp = None
        self.app._set_debug_definitions(definitions_for(big))
        self.app.debug_watch_keys = ['global.big']
        self.render()
        kids = self.app.debug_tree.get_children('global.big')
        self.assertEqual(len(kids), MAX_DEBUG_TREE_CHILDREN + 1)
        self.assertIn('还有 5 个', self.app.debug_tree.item(kids[-1], 'text'))
        self.app._debug_native_catalog = lambda: self.catalog
        self.app._debug_child_index = None
        self.app._debug_child_stamp = None
        self.app._set_debug_definitions(definitions_for(self.catalog))


if __name__ == '__main__':
    unittest.main()
