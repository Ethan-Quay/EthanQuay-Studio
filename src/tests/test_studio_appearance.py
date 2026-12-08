# -*- coding: utf-8 -*-
"""V2.4.14 appearance contracts: brand bar, nav groups and selection bars; no algorithm sources touched."""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_studio_appearance.py
import os
from pathlib import Path
import tempfile
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import patch

import ui_theme as theme


class StudioAppearanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        """隔离用户设置并加载真实应用资源；类结束时还原补丁。"""
        from tests.gui_support import isolated_studio
        context=isolated_studio();context.__enter__()
        cls.addClassCleanup(context.__exit__,None,None,None)
        from sim_app import Workbench
        cls.folder = tempfile.TemporaryDirectory()
        cls.environment = patch.dict(os.environ, {
            'PUBLIC_SIM_HOME': cls.folder.name,
            'PUBLIC_SIM_DATA_HOME': str(Path(cls.folder.name) / 'engineering'),
        })
        cls.environment.start()
        try:
            cls.app = Workbench(smoke=True)
            cls.app.update_idletasks()
        except Exception:
            cls.environment.stop()
            cls.folder.cleanup()
            raise

    @classmethod
    def tearDownClass(cls):
        cls.app.destroy()
        cls.environment.stop()
        cls.folder.cleanup()

    def test_brand_bar_shows_version_chip(self):
        from sim_app import APP_VERSION
        self.assertEqual(self.app.studio_version_chip.cget('text'), 'V' + APP_VERSION)
        style = ttk.Style(self.app)
        self.assertEqual(style.lookup('Brand.Logo.TLabel', 'background'), theme.ACCENT)
        self.assertEqual(style.lookup('Brand.Chip.TLabel', 'background'), theme.SELECT_BG)

    def test_nav_groups_and_selection_bars(self):
        """验证各功能组与每个页签的选中状态，新增页面仍须保持一一对应。"""
        app = self.app
        self.assertEqual(len(app.studio_nav_buttons), len(app.debug_notebook.tabs()))
        self.assertEqual(len(app.studio_nav_bars), len(app.debug_notebook.tabs()))
        nav_items = app.studio_nav_canvas.winfo_children()[0]
        group_labels = [w.cget('text') for w in nav_items.winfo_children()
                        if isinstance(w, ttk.Label)]
        self.assertEqual(group_labels, ['AI协作', '仿真调试', '配置与分析', '工程工具', '关于'])
        for index in range(len(app.debug_notebook.tabs())):
            app._studio_nav(index)
            app.update_idletasks()
            self.assertEqual(app.studio_nav_buttons[index].cget('style'), 'Studio.Selected.TButton')
            row, bar = app.studio_nav_bars[index]
            self.assertEqual(row.cget('style'), 'Nav.RowSelected.TFrame')
            self.assertEqual(bar.cget('style'), 'Nav.SelectedBar.TFrame')
            if index:
                previous_row, previous_bar = app.studio_nav_bars[index - 1]
                self.assertEqual(previous_row.cget('style'), 'Nav.Row.TFrame')
                self.assertEqual(previous_bar.cget('style'), 'Nav.Bar.TFrame')

    def test_selected_bar_style_uses_accent(self):
        style = ttk.Style(self.app)
        self.assertEqual(style.lookup('Nav.SelectedBar.TFrame', 'background'), theme.ACCENT)
        self.assertEqual(style.lookup('Nav.RowSelected.TFrame', 'background'), theme.SELECT_BG)
        self.assertEqual(style.lookup('Nav.Group.TLabel', 'foreground'), theme.MUTED)


if __name__ == '__main__':
    unittest.main(verbosity=2)
