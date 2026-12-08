"""Light presentation contracts; these tests never build or change algorithm sources."""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_ui_theme.py
import os
from pathlib import Path
import tempfile
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

import ui_theme as theme


def luminance(color):
    channels = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in channels]
    return sum(v * weight for v, weight in zip(linear, (.2126, .7152, .0722)))


def contrast(a, b):
    light, dark = sorted((luminance(a), luminance(b)), reverse=True)
    return (light + .05) / (dark + .05)


def descendants(widget):
    yield widget
    for child in widget.winfo_children():
        yield from descendants(child)


class LightThemeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        """用真实应用资源及隔离状态创建窗口，保留本机设置。"""
        from sim_app import Workbench
        cls.folder = tempfile.TemporaryDirectory()
        cls.environment = patch.dict(os.environ, {
            'PUBLIC_SIM_HOME': cls.folder.name,
            'PUBLIC_SIM_DATA_HOME': str(Path(cls.folder.name) / 'engineering'),
        })
        cls.environment.start()
        from tests.gui_support import isolated_studio
        cls.isolation = isolated_studio()
        cls.isolation.__enter__()
        try:
            cls.app = Workbench(smoke=True)
            cls.app.update_idletasks()
        except Exception:
            cls.isolation.__exit__(None, None, None)
            cls.environment.stop()
            cls.folder.cleanup()
            raise

    @classmethod
    def tearDownClass(cls):
        """先销毁窗口，再释放状态补丁及自有临时目录。"""
        cls.app.destroy()
        cls.isolation.__exit__(None, None, None)
        cls.environment.stop()
        cls.folder.cleanup()

    def test_palette_surfaces_and_text_contrast(self):
        for background in (theme.BG, theme.PANEL, theme.PANEL_ALT, theme.SELECT_BG):
            self.assertGreater(luminance(background), .8)
            for foreground in (theme.FG, theme.MUTED):
                self.assertGreaterEqual(contrast(foreground, background), 4.5)
        for fg, bg in ((theme.ACCENT, theme.PANEL), (theme.SUCCESS, theme.SUCCESS_BG),
                       (theme.DANGER, theme.DANGER_BG), (theme.WARNING, theme.WARNING_BG)):
            self.assertGreaterEqual(contrast(fg, bg), 4.5)
        self.assertEqual(len(set(theme.COLORS)), 4)

    def test_all_pages_keep_light_native_surfaces(self):
        """逐页核对导航对应及可读背景，页面数来自当前工作台。"""
        app = self.app
        self.assertEqual(len(app.debug_notebook.tabs()), len(app.studio_nav_buttons))
        self.assertGreaterEqual(len(app.studio_nav_buttons), 15)
        for index in range(len(app.studio_nav_buttons)):
            app._studio_nav(index)
            app.update_idletasks()
            self.assertEqual(app.debug_notebook.index(app.debug_notebook.select()), index)
            self.assertEqual(app.studio_nav_buttons[index].cget('style'), 'Studio.Selected.TButton')
        checked = 0
        for widget in descendants(app):
            if isinstance(widget, (tk.Frame, tk.Label, tk.Canvas, tk.Text, tk.Listbox)):
                rgb = widget.winfo_rgb(widget.cget('background'))
                color = '#' + ''.join(f'{round(c / 257):02x}' for c in rgb)
                self.assertGreater(luminance(color), .65, str(widget))
                checked += 1
        self.assertGreater(checked, 30)

    def test_native_text_and_listboxes_keep_readable_selection(self):
        widgets = [w for w in descendants(self.app) if isinstance(w, (tk.Text, tk.Listbox))]
        self.assertTrue(widgets)
        for widget in widgets:
            for option, expected in (('background', theme.PANEL), ('foreground', theme.FG),
                                     ('selectbackground', theme.ACCENT), ('selectforeground', theme.PANEL)):
                self.assertEqual(widget.cget(option).upper(), expected.upper(), (str(widget), option))

    def test_form_selection_and_disabled_states(self):
        style = ttk.Style(self.app)
        for name in ('TEntry', 'TCombobox', 'Debug.TCombobox', 'TSpinbox'):
            self.assertEqual(style.lookup(name, 'fieldbackground', ('readonly',)), theme.PANEL)
            self.assertEqual(style.lookup(name, 'foreground', ('readonly',)), theme.FG)
            self.assertEqual(style.lookup(name, 'fieldbackground', ('disabled',)), theme.DISABLED_BG)
        for name in ('TButton', 'Debug.TButton', 'Primary.TButton', 'Debug.Primary.TButton'):
            self.assertEqual(style.lookup(name, 'background', ('disabled',)), theme.DISABLED_BG)
            self.assertEqual(style.lookup(name, 'foreground', ('disabled',)), theme.DISABLED_FG)
        self.assertEqual(style.lookup('Primary.TButton', 'background', ('active',)), theme.ACCENT_HOVER)
        self.assertEqual(style.lookup('Primary.TButton', 'background', ('pressed',)), theme.ACCENT_PRESSED)
        self.assertEqual(style.lookup('Debug.Treeview', 'background', ('selected',)), theme.SELECT_BG)
        self.assertEqual(style.lookup('Debug.Treeview', 'foreground', ('selected',)), theme.FG)

    def test_dropdown_popup_uses_the_same_light_palette(self):
        app = self.app
        popup = app.tk.call('ttk::combobox::PopdownWindow', str(app.debug_variable_box))
        listbox = str(popup) + '.f.l'
        for option, expected in (('-background', theme.PANEL), ('-foreground', theme.FG),
                                 ('-selectbackground', theme.ACCENT), ('-selectforeground', theme.PANEL)):
            self.assertEqual(str(app.tk.call(listbox, 'cget', option)).upper(), expected.upper())

    def test_boolean_tags_and_breakpoint_colors_keep_their_meaning(self):
        app = self.app
        for name, bg, fg in (('on', theme.SUCCESS_BG, theme.SUCCESS),
                             ('off', theme.DANGER_BG, theme.DANGER)):
            self.assertEqual(app.debug_tree.tag_configure(name)['background'], bg)
            self.assertEqual(app.debug_tree.tag_configure(name)['foreground'], fg)
        condition = {'key': 'time_ms', 'op': '>', 'value': 100}
        for state, color in (('running', theme.SUCCESS), ('paused', theme.WARNING),
                             ('condition_hit', theme.DANGER), ('completed', theme.SUCCESS)):
            app._update_breakpoint_status({'state': state, 'condition': condition,
                'condition_hit': {'seq': 6, 'time_ms': 120, 'variable': 'time_ms', 'value': 120}})
            self.assertEqual(app.debug_breakpoint_led.cget('foreground'), color)
        app._update_breakpoint_status({'state': 'idle', 'condition': None})
        self.assertEqual(app.debug_breakpoint_led.cget('foreground'), theme.MUTED)

    def test_embedded_engineering_canvases_do_not_restore_dark_styles(self):
        from probe_distances import UI_THEME
        app = self.app
        self.assertEqual(app.zone_editor.preview_canvas.cget('background'), theme.PANEL)
        self.assertEqual(app.probe_distance_panel.preview_canvas.cget('background'), theme.PANEL_ALT)
        self.assertEqual(app.sdw_calculator.diagram.cget('background'), theme.PANEL)
        self.assertEqual(UI_THEME['text'], theme.FG)
        for index in (8, 9, 10, 2):
            app._studio_nav(index)
            app.update_idletasks()
            self.assertEqual(ttk.Style(app).lookup('Treeview', 'background'), theme.PANEL)
            self.assertEqual(ttk.Style(app).lookup('Primary.TButton', 'background'), theme.ACCENT)

    def test_four_trace_tracks_use_light_alternating_backgrounds(self):
        from trace_store import TraceReader, TraceWriter, Variable
        app = self.app
        path = Path(self.folder.name) / 'theme_trace.sqlite3'
        keys = [f'theme.variable{i}' for i in range(4)]
        variables = [Variable(key, f'测试变量{i}', 'cm', 'number', 'theme') for i, key in enumerate(keys)]
        with TraceWriter(path, variables, {}) as writer:
            for seq in range(4):
                writer.append(seq, seq * 20, {key: seq + i for i, key in enumerate(keys)})
        self.assertTrue(app._attach_debug_trace(path, select=False))
        app.debug_curve_keys = keys
        app.debug_plot_cache = None
        with TraceReader(path) as reader:
            app._render_debug_curves(reader, reader.bounds(), app.debug_definitions)
        canvas = app.debug_canvas
        tracks = canvas.find_withtag('track')
        self.assertEqual(len(tracks), 4)
        for i, item in enumerate(tracks):
            self.assertEqual(canvas.itemcget(item, 'fill'), theme.PANEL if i % 2 == 0 else theme.BG)
        app.debug_trace_path = None

    def test_zone_svg_exports_light_surfaces_and_readable_labels(self):
        import zone_editor as zone
        path = Path(self.folder.name) / 'light-zone.svg'
        groups = zone.parse_groups_from_c_text(zone.DEFAULT_INLINE_C_TEXT)
        zone.render_svg(groups, path, zone.default_render_config())
        root = ET.parse(path).getroot()
        namespace = {'s': 'http://www.w3.org/2000/svg'}
        rectangles = root.findall('.//s:rect', namespace)
        self.assertEqual(rectangles[0].get('fill'), theme.BG)
        self.assertTrue(any(rect.get('fill') == theme.PANEL for rect in rectangles))
        text_colors = {text.get('fill') for text in root.findall('.//s:text', namespace)}
        self.assertIn(theme.FG, text_colors)
        for color in text_colors:
            if color and color.startswith('#'):
                self.assertGreaterEqual(contrast(color, theme.PANEL), 4.5)


if __name__ == '__main__':
    unittest.main(verbosity=2)
