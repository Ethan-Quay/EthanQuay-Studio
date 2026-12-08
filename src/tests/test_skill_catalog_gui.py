"""Studio 00页Skill目录只读展示测试；不调用真实模型或执行Skill。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_skill_catalog_gui.py
import json
from pathlib import Path
import tkinter as tk
import unittest
from unittest.mock import patch

import agent_tools
from ai_workspace_page import AiWorkspacePage
from tests.gui_support import TkTestCase, isolated_studio


class SkillCatalogGuiTests(TkTestCase):
    """以真实Tk窗口核对Skill状态、摘要与执行权提示。"""

    def test_left_panel_opens_metadata_only_catalog(self):
        """草稿Skill可见版本、指纹和未准入原因；正文和执行按钮不出现。"""
        with isolated_studio() as state:
            repo = Path(state) / 'repo'
            public = repo / 'Public Studio'
            (public / 'skills/new-platform-init').mkdir(parents=True)
            (public / 'skills/project-protocol').mkdir(parents=True)
            (public / 'skills/new-platform-init/SKILL.md').write_text(
                '---\nname: new-platform-init\ndescription: 车型初始化候选\nversion: 1.3\n---\nSECRET-SKILL-BODY',
                encoding='utf-8')
            (public / 'skills/project-protocol/SKILL.md').write_text(
                '---\nname: project-protocol\ndescription: 强制协议入口\nversion: 1.0.0\n---\nPOLICY BODY',
                encoding='utf-8')
            catalog = {'版本':'1.0.0','清单':[
                {'编号':'SKILL-PUBLIC','类型':'Skill','能力':'强制入口','等级':'必需','触发':'全部研发任务',
                 '来源':'skills/project-protocol/SKILL.md','版本':'1.0.0','安装状态':'项目包已提供',
                 '替代':'协议等效流程','权限':'规则阅读','安装提醒':'必需'},
                {'编号':'SKILL-NEW-VEHICLE-INIT','类型':'Skill','能力':'车型初始化候选','等级':'按任务必需',
                 '触发':['新车型'],'来源':'skills/new-platform-init/SKILL.md','版本':'1.3',
                 '安装状态':'草稿未准入','替代':'只读调查','权限':'仅元数据显示','安装提醒':'需要审核',
                 '执行准入':{'状态':'待审核','批准SHA256':'','批准人':'','批准依据':'','允许工具':[]}}
            ]}
            (public / 'docs/07_环境与接手').mkdir(parents=True)
            (public / 'docs/07_环境与接手/能力与依赖清单.json').write_text(
                json.dumps(catalog,ensure_ascii=False),encoding='utf-8')
            root = tk.Tk()
            root.withdraw()
            page = AiWorkspacePage(root)
            def all_children(widget):
                """遍历页面，验证目录入口只有一个，避免重复插入按钮。"""
                for child in widget.winfo_children():
                    yield child
                    yield from all_children(child)
            buttons = [widget for widget in all_children(page)
                       if widget.winfo_class() in ('Button', 'TButton') and widget.cget('text') == 'Skill目录']
            self.assertEqual(len(buttons), 1)
            with patch.object(agent_tools,'_publicrda_root',return_value=public):
                dialog = page._show_skill_catalog()
                self.assertIsNotNone(dialog)
                def descendants(widget):
                    """遍历对话框子控件，避免依赖Tk/ttk具体Frame类型。"""
                    for child in widget.winfo_children():
                        yield child
                        yield from descendants(child)
                widgets = list(descendants(dialog))
                listing = next(widget for widget in widgets if isinstance(widget,tk.Listbox))
                detail = next(widget for widget in widgets if isinstance(widget,tk.Text))
                self.assertTrue(any('new-platform-init' in listing.get(i) or '车型初始化候选' in listing.get(i)
                                    for i in range(listing.size())))
                shown = detail.get('1.0','end')
                self.assertIn('candidate',shown)
                self.assertIn('execution_permission',shown)
                self.assertIn('false',shown)
                self.assertNotIn('SECRET-SKILL-BODY',shown)
                self.assertNotIn('POLICY BODY',shown)
                self.assertFalse(any(isinstance(w,tk.Button) and '执行' in w.cget('text')
                                     for w in dialog.winfo_children()))
                dialog.destroy()
            page.destroy();root.destroy()


if __name__=='__main__':unittest.main(verbosity=2)
