# -*- coding: utf-8 -*-
"""关于页与作者署名契约；不构建引擎、不改正式源码。作者：阙华庭（Ethan Quay）。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_about_page.py
import os
import unittest
from unittest.mock import patch

import app_identity as ident


def descendants(widget):
    yield widget
    for child in widget.winfo_children():
        yield from descendants(child)


class AboutPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        """使用当前应用和隔离本机状态创建完整窗口，避免伪造缺失的工程根。"""
        from sim_app import Workbench
        from tests.gui_support import isolated_studio
        cls.environment = isolated_studio()
        cls.environment.__enter__()
        try:
            cls.app = Workbench(smoke=True)
            cls.app.update_idletasks()
        except Exception:
            cls.environment.__exit__(None,None,None)
            raise

    @classmethod
    def tearDownClass(cls):
        """销毁窗口及隔离状态，不改用户配置。"""
        cls.app.destroy()
        cls.environment.__exit__(None,None,None)

    def test_about_page_is_last_tab(self):
        from about_page import AboutPage
        app = self.app
        tabs = app.debug_notebook.tabs()
        self.assertEqual(len(tabs), len(app.studio_nav_buttons))
        self.assertIsInstance(app.about_page, AboutPage)
        self.assertEqual(app.about_page, app.debug_notebook.nametowidget(tabs[-1]))
        self.assertEqual(app.debug_notebook.tab(tabs[-1], 'text'), '关于与版权')

    def test_author_and_copyright_labels(self):
        page = self.app.about_page
        self.assertIn(ident.AUTHOR_NAME, page.author_label.cget('text'))
        for token in (ident.AUTHOR_NAME, ident.AUTHOR_PINYIN, ident.AUTHOR_EN):
            self.assertIn(token, page.copyright_label.cget('text'))
        snapshot = page.identity_snapshot()
        self.assertEqual(snapshot['author'], ident.AUTHOR_LINE)
        self.assertEqual(snapshot['license'], ident.LICENSE_NAME)
        from sim_app import APP_VERSION
        self.assertEqual(snapshot['version'], 'V' + APP_VERSION)

    def test_full_notice_covers_anti_infringement(self):
        notice = self.app.about_page.copy_notice()
        for token in (ident.AUTHOR_NAME, ident.AUTHOR_PINYIN, ident.AUTHOR_EN,
                      '保留所有权利', ident.LICENSE_NAME, '禁止商业销售', '商标声明',
                      '免责声明', '侵权处理', 'MinGW-w64 GCC', 'PyInstaller'):
            self.assertIn(token, notice)

    def test_third_party_table_rows(self):
        page = self.app.about_page
        rows = page.third_party_table.get_children()
        self.assertEqual(len(rows), len(ident.THIRD_PARTY))
        names = [page.third_party_table.item(row, 'values')[0] for row in rows]
        self.assertIn('cantools', names)
        self.assertIn('pyelftools', names)

    def test_identity_is_single_source(self):
        import sim_app
        import studio_ui
        self.assertEqual(sim_app.APP_AUTHOR, ident.AUTHOR_LINE)
        self.assertEqual(studio_ui.ident.AUTHOR_LINE, ident.AUTHOR_LINE)
        self.assertIn(ident.AUTHOR_NAME, self.app.title())

    def test_single_identity_module_exists_once(self):
        from pathlib import Path
        root = Path(__file__).resolve().parent.parent
        self.assertTrue((root / 'core/app_identity.py').is_file())
        self.assertTrue((root / 'tools_pages/about_page.py').is_file())


if __name__ == '__main__':
    unittest.main()
