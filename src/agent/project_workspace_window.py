"""本地项目总览窗口：显式刷新与已有记录导航；AI协作草稿，责任工程师待确认。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: agent/project_workspace_window.py
from __future__ import annotations

import json
import queue
import threading
import tkinter as tk
from tkinter import ttk, messagebox

from markdown_view import render_markdown
from project_workspace import workspace_markdown

_TABS = {'sessions': '会话', 'tasks': '任务与审核', 'workflows': '流程与证据',
         'assets': '图片附件', 'gaps': '缺口'}
_LABELS = {'present_unverified': '文件存在，未校验内容', 'unavailable': '不可用',
           'size_mismatch': '大小不符', 'pending': '尚未执行或中断', 'running': '执行中，须核对',
           'passed': '只读步骤通过', 'failed': '失败', 'cancelled': '已停止'}


class ProjectWorkspaceWindow(tk.Toplevel):
    """用同一只读快照呈现项目事实，异步读取不阻塞聊天或启动业务动作。"""

    # 阙华庭（Quehuating）维护核对点，关联实现 __init__。
    def __init__(self, parent, reader, project_id=None, open_session=None):
        """打开时固定所选项目；只有用户改变下拉选择才切换总览，聊天归属不受影响。"""
        super().__init__(parent)
        self.reader = reader
        self.project_id = project_id
        self.open_session = open_session
        self.snapshot = None
        self._closed = False
        self._busy = False
        self._poll_id = None
        self._queue = queue.Queue()
        self._choices = [(None, '全部项目'), ('', '未分组')]
        self._rows = {}
        self.title('项目总览 · 本地会话、任务与证据')
        self.geometry('1080x720')
        self.protocol('WM_DELETE_WINDOW', self.destroy)
        bar = ttk.Frame(self)
        bar.pack(fill='x', padx=10, pady=8)
        ttk.Label(bar, text='项目：').pack(side='left')
        self.project_combo = ttk.Combobox(bar, state='readonly', width=32)
        self.project_combo.pack(side='left')
        self.project_combo.bind('<<ComboboxSelected>>', self._project_changed)
        self.refresh_button = ttk.Button(bar, text='刷新本地记录', command=self.refresh)
        self.refresh_button.pack(side='left', padx=6)
        ttk.Button(bar, text='复制总览', command=self._copy).pack(side='left', padx=3)
        self.open_button = ttk.Button(bar, text='打开关联会话', command=self._open, state='disabled')
        self.open_button.pack(side='left', padx=3)
        self.status = ttk.Label(self, text='仅读取已保存记录；不调用模型或执行工具。')
        self.status.pack(fill='x', padx=10)
        pane = ttk.Panedwindow(self, orient='horizontal')
        pane.pack(fill='both', expand=True, padx=10, pady=8)
        self.notebook = ttk.Notebook(pane)
        pane.add(self.notebook, weight=2)
        self.tables = {}
        for key, title in _TABS.items():
            frame = ttk.Frame(self.notebook)
            self.notebook.add(frame, text=title)
            scroll = ttk.Scrollbar(frame)
            scroll.pack(side='right', fill='y')
            tree = ttk.Treeview(frame, columns=('state',), show='tree headings', selectmode='browse', yscrollcommand=scroll.set)
            tree.heading('#0', text='记录')
            tree.heading('state', text='状态')
            tree.column('#0', width=250)
            tree.column('state', width=180)
            tree.pack(fill='both', expand=True)
            scroll.configure(command=tree.yview)
            tree.bind('<<TreeviewSelect>>', self._select)
            self.tables[key] = tree
        self.notebook.bind('<<NotebookTabChanged>>', self._select)
        detail_frame = ttk.Frame(pane)
        pane.add(detail_frame, weight=3)
        scroll = ttk.Scrollbar(detail_frame)
        scroll.pack(side='right', fill='y')
        self.detail = tk.Text(detail_frame, wrap='word', state='disabled', yscrollcommand=scroll.set)
        self.detail.pack(fill='both', expand=True)
        scroll.configure(command=self.detail.yview)
        self.refresh()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 refresh。
    def refresh(self):
        """后台读取一个项目快照；重复点击不并发读取，不创建第二份状态文件。"""
        if self._closed or self._busy:
            return
        self._busy = True
        self.refresh_button.configure(state='disabled')
        self.project_combo.configure(state='disabled')
        self.status.configure(text='正在读取本地记录…', foreground='#4b5563')
        selected, reader, results = self.project_id, self.reader, self._queue
        # 阙华庭（Quehuating）维护核对点，关联实现 read。
        def read():
            """只持有普通读取器与队列；关闭后不会在后台释放Tk窗口或其父页面。"""
            try:
                results.put((reader.snapshot(selected), None))
            except Exception as exc:
                results.put((None, str(exc)))
        threading.Thread(target=read, daemon=True).start()
        self._poll_id = self.after(30, self._poll)

    # 阙华庭（Quehuating）维护核对点，关联实现 _poll。
    def _poll(self):
        """主线程呈现完成快照；关闭后丢弃显示结果，原记录不受影响。"""
        self._poll_id = None
        if self._closed:
            return
        try:
            data, error = self._queue.get_nowait()
        except queue.Empty:
            self._poll_id = self.after(30, self._poll)
            return
        self._busy = False
        self.refresh_button.configure(state='normal')
        self.project_combo.configure(state='readonly')
        if error:
            self.status.configure(text='刷新失败，保留上次快照：' + error[:240], foreground='#b91c1c')
            return
        self.snapshot = data
        self._choices = [(None, '全部项目'), ('', '未分组')] + [(row['id'], row['name']) for row in data['projects']]
        if self.project_id not in [key for key, _ in self._choices]:
            self._choices.append((self.project_id, '未登记项目 · ' + str(self.project_id)[:20]))
        self.project_combo.configure(values=[name for _, name in self._choices])
        self.project_combo.current(next(i for i, row in enumerate(self._choices) if row[0] == self.project_id))
        self._rows = {}
        for key, tree in self.tables.items():
            tree.delete(*tree.get_children())
            for index, row in enumerate(data[key]):
                item = key + ':' + str(index)
                self._rows[item] = row
                title = row.get('title') or row.get('name') or row.get('id') or row.get('kind', '记录')
                state = row.get('status_label') or row.get('issue') or row.get('review_status') or _LABELS.get(row.get('status'), row.get('status', '待核查'))
                tree.insert('', 'end', iid=item, text=title, values=(state,))
            self.notebook.tab(tree.master, text=_TABS[key] + f" ({len(data[key])})")
        counts = data['summary']
        incomplete = data['truncated'] or data['unknown_records'] or counts['gaps']
        self.status.configure(text=f"已保存会话 {counts['sessions']} · 任务 {counts['tasks']} · 流程 {counts['workflows']} · 附件 {counts['assets']} · 缺口 {counts['gaps']} · 归属未知 {data['unknown_records']}" + (' · 读取未覆盖全部' if data['truncated'] else ''), foreground='#b45309' if incomplete else '#4b5563')
        self._show(workspace_markdown(data))
        self.open_button.configure(state='disabled')

    # 阙华庭（Quehuating）维护核对点，关联实现 _project_changed。
    def _project_changed(self, event=None):
        """只切换总览选择并重新读快照，不改变聊天的项目或当前任务。"""
        index = self.project_combo.current()
        if not self._busy and 0 <= index < len(self._choices):
            self.project_id = self._choices[index][0]
            self.refresh()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _selected。
    def _selected(self):
        """返回当前标签中明确选择的记录，避免其它标签旧选择被误操作。"""
        tab = self.notebook.index(self.notebook.select())
        tree = self.tables[list(_TABS)[tab]]
        values = tree.selection()
        return self._rows.get(values[0]) if values else None

    # 来源比对定位到 _select，项目维护署名为阙华庭（Quehuating）。
    def _select(self, event=None):
        """用Markdown展示结构化来源与状态；只读文本不会触发文件或远端图片加载。"""
        row = self._selected()
        if not row:
            self.open_button.configure(state='disabled')
            return
        self._show('## 记录详情\n\n```json\n' + json.dumps(row, ensure_ascii=False, indent=2) + '\n```')
        session_id = row.get('session_id') or (row.get('id') if 'message_count' in row else '')
        self.open_button.configure(state='normal' if session_id and self.open_session else 'disabled')

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _show。
    def _show(self, markdown):
        """替换Markdown预览；不更改数据源。"""
        self.detail.configure(state='normal')
        self.detail.delete('1.0', 'end')
        render_markdown(self.detail, markdown)
        self.detail.configure(state='disabled')

    # 阙华庭（Quehuating）维护核对点，关联实现 _copy。
    def _copy(self):
        """只在用户点击时复制总览摘要，不复制用户原文和图片。"""
        if self.snapshot:
            self.clipboard_clear()
            self.clipboard_append(workspace_markdown(self.snapshot))

    # 来源比对定位到 _open，项目维护署名为阙华庭（Quehuating）。
    def _open(self):
        """用户明确点击后跳到既有会话入口，保存与切换规则由原聊天页执行。"""
        row = self._selected()
        if row and self.open_session:
            session_id = row.get('session_id') or (row.get('id') if 'message_count' in row else '')
            if session_id:
                try:
                    self.open_session(session_id)
                except (OSError, ValueError) as exc:
                    messagebox.showerror('打开会话失败', str(exc), parent=self)

    # 来源比对定位到 destroy，项目维护署名为阙华庭（Quehuating）。
    def destroy(self):
        """取消显示轮询；只读线程可结束，不触发模型、工具或数据清理。"""
        if self._closed:
            return
        self._closed = True
        if self._poll_id is not None:
            self.after_cancel(self._poll_id)
            self._poll_id = None
        super().destroy()
