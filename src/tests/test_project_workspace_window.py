"""项目总览真实Tk集成测试：读取一致性、明确切换、导航、错误和关闭。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_project_workspace_window.py
import json
from pathlib import Path
import threading
import time
import tkinter as tk
import unittest
from unittest.mock import patch

from agent_tools import TOOL_SCHEMAS, tool_studio_project
from ai_workspace_page import AiWorkspacePage
from tests.gui_support import TkTestCase, isolated_studio


class ProjectWorkspaceWindowTests(TkTestCase):
    """复用真实聊天页、存储和窗口；无模型请求或硬件访问。"""

    def _pump(self, root, condition, timeout=12):
        """驱动主线程等待只读后台完成；不阻塞Studio事件循环。"""
        deadline = time.monotonic() + timeout
        while not condition() and time.monotonic() < deadline:
            root.update()
            threading.Event().wait(.01)
        root.update()
        self.assertTrue(condition())

    def _page(self):
        """建立实际Tk聊天页，由测试隔离上下文负责本地目录清理。"""
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        page = AiWorkspacePage(root)
        self.addCleanup(page.destroy)
        project_a = page._store.create_project('车型A')['id']
        project_b = page._store.create_project('车型B')['id']
        sessions = []
        for project, title in [(project_a, 'A记录'), (project_b, 'B记录')]:
            session = page._store.new_session(project_id=project)
            session.title = title
            session.append_message('user', 'private-' + title)
            sessions.append(session)
        page._session = sessions[0]
        return root, page, sessions

    def test_real_window_tabs_and_tool_keep_actual_session_project(self):
        """主列表全部筛选时总览和模型都绑定当前会话项目，原文不回传给工具。"""
        with isolated_studio():
            root, page, sessions = self._page()
            self.assertIsNone(page._project_id)
            read = page._bound_project_reader(sessions[0])
            dialog = page._show_project_workspace()
            self._pump(root, lambda: not dialog._busy)
            self.assertEqual(dialog.project_id, sessions[0].project_id)
            self.assertEqual(dialog.snapshot['summary']['sessions'], 1)
            self.assertEqual(len(dialog.notebook.tabs()), 5)
            self.assertEqual(len(dialog.tables['sessions'].get_children()), 1)
            page._session = sessions[1]
            response = read(view='sessions')
            self.assertEqual(response['project_id'], sessions[0].project_id)
            self.assertEqual(response['rows'][0]['id'], sessions[0].session_id)
            self.assertNotIn('private-', json.dumps(response))
            self.assertFalse(tool_studio_project()['success'])
            schema = next(row['function'] for row in TOOL_SCHEMAS if row['function']['name'] == 'studio_project')
            self.assertNotIn('project_id', schema['parameters']['properties'])
            self.assertFalse(schema['parameters']['additionalProperties'])
            dialog.destroy()
            reopened = page._show_project_workspace()
            self._pump(root, lambda: not reopened._busy)
            self.assertEqual(reopened.project_id, sessions[1].project_id)

    def test_explicit_project_switch_and_open_saved_session(self):
        """总览切换不改聊天归属，用户打开关联会话后才经原导航流程切换。"""
        with isolated_studio():
            root, page, sessions = self._page()
            dialog = page._show_project_workspace()
            self._pump(root, lambda: not dialog._busy)
            target = next(i for i, row in enumerate(dialog._choices) if row[0] == sessions[1].project_id)
            dialog.project_combo.current(target)
            dialog._project_changed()
            self._pump(root, lambda: not dialog._busy)
            self.assertEqual(dialog.snapshot['sessions'][0]['id'], sessions[1].session_id)
            self.assertEqual(page._session.session_id, sessions[0].session_id)
            tree = dialog.tables['sessions']
            tree.selection_set(tree.get_children()[0])
            dialog._select()
            self.assertIn(sessions[1].session_id, dialog.detail.get('1.0', 'end'))
            dialog.open_button.invoke()
            self.assertEqual(page._session.session_id, sessions[1].session_id)
            self.assertIn('private-B记录', page._chat_text.get('1.0', 'end'))
            page._streaming = True
            with self.assertRaisesRegex(ValueError, '先停止'):
                page._workspace_open_session(sessions[0].session_id)
            page._streaming = False

    def test_refresh_error_keeps_snapshot_and_closing_does_not_call_tk_from_worker(self):
        """刷新失败保留上次事实；后台读取中关窗只丢弃显示，不触发执行。"""
        with isolated_studio():
            root, page, sessions = self._page()
            dialog = page._show_project_workspace()
            self._pump(root, lambda: not dialog._busy)
            previous = dialog.snapshot
            with patch.object(dialog.reader, 'snapshot', side_effect=OSError('fixture read failed')):
                dialog.refresh()
                self._pump(root, lambda: not dialog._busy)
            self.assertIs(dialog.snapshot, previous)
            self.assertIn('保留上次快照', dialog.status.cget('text'))
            entered, release, finished = threading.Event(), threading.Event(), threading.Event()
            original = dialog.reader.snapshot
            def blocked(project):
                """模拟一次慢磁盘读取，关闭窗口后仍可安全返回普通数据。"""
                entered.set()
                release.wait(4)
                try:
                    return original(project)
                finally:
                    finished.set()
            with patch.object(dialog.reader, 'snapshot', side_effect=blocked):
                dialog.refresh()
                self._pump(root, entered.is_set)
                dialog.destroy()
                release.set()
                self._pump(root, finished.is_set)
            self.assertTrue(dialog._closed)
            self.assertIsNone(dialog._poll_id)


if __name__ == '__main__':
    unittest.main(verbosity=2)
