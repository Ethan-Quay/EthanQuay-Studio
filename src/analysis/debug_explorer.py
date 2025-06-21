# -*- coding: utf-8 -*-
"""Hierarchical browser for the DLL-bound native variable catalogue.

The catalogue binds every global/file-static variable and expands struct/union
members, array elements and two pointer levels into leaf keys. A flat dropdown
cannot express 39k leaves, so this window walks the real containment tree: pick
a root, open a branch, read any element, add it to the watch table or pick it
as the breakpoint variable. Read-only: nothing writes the DLL or the record.
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: analysis/debug_explorer.py
from __future__ import annotations
from collections import ChainMap
import tkinter as tk
from tkinter import ttk
from ui_theme import (BG, PANEL, PANEL_ALT, FG, MUTED, EDGE, ACCENT, SELECT_BG)

CONTAINER_KINDS = ('struct', 'union', 'array')
MAX_VISIBLE_NODES = 4000
PAGE_SIZE = 200
MAX_BULK_ADD = 200
SCOPES = (('全部作用域', ''), ('全局变量', 'global.'), ('文件/函数静态', 'static.'))
_DUMMY = '::dummy'


def parent_key(key, entries):
    """Strip the trailing ``.member`` / ``[i]`` / ``.deref`` to find the container."""
    if key.endswith('.deref'):
        candidate = key[:-6]
    else:
        close = key.rfind(']')
        dot = key.rfind('.')
        if close > dot and close > 0:
            candidate = key[:key.rfind('[')]
        elif dot > 0:
            candidate = key[:dot]
        else:
            candidate = ''
    return candidate if candidate and candidate in entries else ''


class CatalogView:
    """Read-only union for browsing, not an address layout or sampling source."""
    def __init__(self,*catalogs):
        self.catalogs=tuple(c for c in catalogs if c is not None)
        self.entries=ChainMap(*(c.entries for c in self.catalogs))

    def node_kind(self,key):
        for catalog in self.catalogs:
            if key in catalog.entries:
                return catalog.actual(catalog.entries[key]['type'])[1]['kind']
        return None


class VariableExplorer(tk.Toplevel):
    """Browse any global variable down to a scalar leaf; add leaves to the watch table."""

    def __init__(self, master, *, catalog, definitions, label_provider=None,
                 on_add=None, on_condition=None, value_provider=None):
        super().__init__(master)
        self.title('全局变量结构浏览 · 逐层展开到数组成员')
        self.configure(bg=BG)
        self.geometry('880x640')
        self.minsize(680, 420)
        self.transient(master)
        self.catalog = catalog
        self.definitions = dict(definitions or {})
        self.label_provider = label_provider or (lambda key: key)
        self.on_add = on_add
        self.on_condition = on_condition
        self.value_provider = value_provider
        self.parents = {}
        self.branches = {}
        self.visible = 0
        self._allowed = None
        self._timer = None
        if catalog is None:
            raise ValueError('缺少全局变量目录；请先同步正式源码并构建宿主DLL')
        entries = catalog.entries
        for key in entries:
            parent = parent_key(key, entries)
            self.parents[key] = parent
            self.branches.setdefault(parent, []).append(key)
        self._build()
        self._rebuild()
        self._schedule_refresh()

    # ---------- tree helpers ----------
    def _kind(self, key):
        node_kind = None
        entry = self.catalog.entries.get(key)
        if entry is not None:
            try:
                node_kind = (self.catalog.node_kind(key) if isinstance(self.catalog, CatalogView)
                             else self.catalog.actual(entry['type'])[1]['kind'])
            except Exception:
                node_kind = None
        definition = self.definitions.get(key)
        kind = getattr(definition, 'kind', 'number')
        return kind, node_kind in CONTAINER_KINDS or bool(self.branches.get(key))

    def _short(self, key):
        parent = self.parents.get(key, '')
        if parent and key.startswith(parent):
            return key[len(parent):]
        return key.split('.', 1)[-1] if '.' in key else key

    def _matches_scope(self, key):
        prefix = dict(SCOPES).get(self.scope.get(), '')
        return True if not prefix else key.startswith(prefix)

    def _children_for(self, item):
        children = self.branches.get(item, ())
        if not item:
            children = [key for key in children if self._matches_scope(key)]
        if self._allowed is not None:
            children = [key for key in children if key in self._allowed]
        return children

    def _insert(self, parent, key):
        if self.tree.exists(key):
            return True
        if self.visible >= MAX_VISIBLE_NODES:
            return False
        self.visible += 1
        kind, container = self._kind(key)
        self.tree.insert(parent, 'end', iid=key, text=self._short(key),
                         values=('', kind if not container else '容器', self.label_provider(key)),
                         tags=('container',) if container else ('leaf',))
        if self._children_for(key):
            self.tree.insert(key, 'end', iid=key + _DUMMY, text='载入成员…', tags=('leaf',))
        return True

    def _pending_marker(self, item):
        pending = sum(not self.tree.exists(key) for key in self._children_for(item))
        marker = item + _DUMMY
        if not pending:
            if self.tree.exists(marker):self.tree.delete(marker)
            return
        full = self.visible >= MAX_VISIBLE_NODES
        text = (f'显示上限已满；还有 {pending} 项，请聚焦此分支或细化搜索' if full
                else f'双击加载更多（还有 {pending} 项）')
        if self.tree.exists(marker):self.tree.item(marker, text=text)
        else:self.tree.insert(item, 'end', iid=marker, text=text, tags=('leaf',))
        self.tree.move(marker, item, 'end')

    def _insert_subtree(self, parent, key, allowed=None):
        if not self._insert(parent, key):return
        self.tree.item(key, open=True)
        for child in self._children_for(key):
            if self.visible >= MAX_VISIBLE_NODES:break
            self._insert_subtree(key, child, allowed)
        self._pending_marker(key)

    def _populate(self, item):
        if item and not self.tree.exists(item):return
        pending = [key for key in self._children_for(item) if not self.tree.exists(key)]
        capacity = max(0, min(PAGE_SIZE, MAX_VISIBLE_NODES-self.visible))
        for child in pending[:capacity]:self._insert(item, child)
        # Never delete the last placeholder on an exhausted branch and leave it
        # falsely empty. It remains an actionable paging/recovery entry.
        self._pending_marker(item)
        if len(pending) > capacity:
            self.hint.set('成员分批载入；双击“加载更多”，达到上限时选分支点“聚焦所选分支”或细化搜索。')

    def _focus_selected_branch(self):
        selected = self.tree.selection()
        item = selected[0] if selected else self.tree.focus()
        if item.endswith(_DUMMY):item = self.tree.parent(item)
        if not item or item not in self.catalog.entries:
            self.hint.set('请选择一个变量分支；也可输入精确名称后筛选。')
            return
        chain = [item]
        while self.parents.get(chain[-1]):chain.append(self.parents[chain[-1]])
        self.tree.delete(*self.tree.get_children());self.visible = 0
        self._allowed = None;self.query.set('')
        parent = ''
        for key in reversed(chain):
            self._insert(parent, key)
            self.tree.item(key, open=True)
            if parent and self.tree.exists(parent + _DUMMY):self.tree.delete(parent + _DUMMY)
            parent = key
        self._populate(item);self.tree.selection_set(item);self.tree.focus(item)
        self.hint.set('已聚焦此分支并释放其它节点；点“筛选/展开”恢复全部目录。')
        self._refresh_values()

    def _walk(self, item=None):
        item = '' if item is None else item
        for child in self.tree.get_children(item):
            yield child
            yield from self._walk(child)

    # ---------- layout ----------
    def _build(self):
        head = tk.Frame(self, bg=BG)
        head.pack(fill='x', padx=12, pady=(10, 6))
        tk.Label(head, text='结构浏览', bg=BG, fg=FG, font=('Microsoft YaHei UI', 13, 'bold')).pack(side='left')
        self.query = tk.StringVar()
        search = ttk.Entry(head, textvariable=self.query, width=26)
        search.pack(side='left', padx=(14, 4))
        search.bind('<Return>', lambda event: self._rebuild())
        self.scope = tk.StringVar(value=SCOPES[0][0])
        ttk.Combobox(head, textvariable=self.scope, state='readonly', width=13,
                     values=[item[0] for item in SCOPES]).pack(side='left', padx=4)
        ttk.Button(head, text='筛选/展开', style='Debug.Small.TButton', command=self._rebuild).pack(side='left', padx=4)
        ttk.Button(head, text='刷新当前值', style='Debug.Small.TButton', command=self._refresh_values).pack(side='left', padx=4)
        self.auto_refresh = tk.BooleanVar(value=True)
        ttk.Checkbutton(head, text='定时刷新', variable=self.auto_refresh).pack(side='right')

        body = tk.Frame(self, bg=BG)
        body.pack(fill='both', expand=True, padx=12)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(1, weight=1)
        self.tree = ttk.Treeview(body, columns=('value', 'kind', 'source'),
                                 displaycolumns=('value', 'kind'), show='tree headings',
                                 height=18, style='Debug.Treeview')
        self.tree.heading('#0', text='变量层级（数组元素/结构体成员）')
        self.tree.heading('value', text='当前值')
        self.tree.heading('kind', text='类型')
        self.tree.column('#0', width=430, minwidth=200)
        self.tree.column('value', width=130, minwidth=80)
        self.tree.column('kind', width=90, minwidth=60, anchor='center')
        bar = ttk.Scrollbar(body, orient='vertical', command=self.tree.yview)
        xbar = ttk.Scrollbar(body, orient='horizontal', command=self.tree.xview)
        self.tree.grid(row=1, column=0, sticky='nsew')
        bar.grid(row=1, column=1, sticky='ns')
        xbar.grid(row=2, column=0, sticky='ew')
        self.tree.configure(yscrollcommand=bar.set, xscrollcommand=xbar.set)
        self.tree.tag_configure('container', foreground=FG)
        self.tree.tag_configure('leaf', foreground=MUTED)
        self.tree.bind('<<TreeviewOpen>>', self._populate_open)
        self.tree.bind('<Double-1>', self._on_activate)
        self.tree.bind('<<TreeviewSelect>>', lambda event: self._describe())

        self.hint = tk.StringVar(value='双击层级左边的三角展开，双击成员加入监视表。')
        tk.Label(self, textvariable=self.hint, bg=BG, fg=MUTED, anchor='w', justify='left',
                 wraplength=840).pack(fill='x', padx=12, pady=(6, 0))
        actions = tk.Frame(self, bg=BG)
        actions.pack(fill='x', padx=12, pady=8)
        buttons = (('加入监视表', self._add_selected),
                   ('把容器全部数值成员加入监视', self._add_container_members),
                   ('设为断点变量', self._set_condition),
                   ('复制变量名', self._copy_key),
                   ('聚焦所选分支', self._focus_selected_branch))
        for text, callback in buttons:
            ttk.Button(actions, text=text, style='Debug.Small.TButton', command=callback).pack(side='left', padx=3)

    # ---------- actions ----------
    def _rebuild(self):
        query = self.query.get().strip().lower()
        self.tree.delete(*self.tree.get_children())
        self.visible = 0;self._allowed = None
        prefix = dict(SCOPES).get(self.scope.get(), '')
        if query:
            allowed = set();matches = 0
            for key in self.catalog.entries:
                if prefix and not key.startswith(prefix):continue
                if query not in key.lower() and query not in self.label_provider(key).lower():continue
                matches += 1;allowed.add(key)
                parent = self.parents.get(key, '')
                while parent:
                    allowed.add(parent);parent = self.parents.get(parent, '')
            self._allowed = allowed
            for root in self._children_for(''):
                if self.visible >= MAX_VISIBLE_NODES:break
                self._insert_subtree('', root, allowed)
            self._pending_marker('')
            extra = '（结果过多，可聚焦分支或细化搜索）' if self.visible >= MAX_VISIBLE_NODES else ''
            self.hint.set(f'命中 {matches} 个变量，展开 {self.visible} 个节点{extra}；只展开匹配路径。')
        else:
            self._populate('')
            self.hint.set(f'共 {len(self._children_for(""))} 个顶层变量、{len(self.catalog.entries)} 项；'
                          '按需展开，双击“加载更多”分页；达到上限可聚焦分支或搜索。')
        self._refresh_values()

    def _populate_open(self, event=None):
        # Native Tk notifies BEFORE setting open=True. Its focus is the target.
        if event is not None:
            candidates = [self.tree.focus()]
        else:
            candidates = [item for item in self._walk()
                          if not item.endswith(_DUMMY) and self.tree.item(item, 'open')]
        for item in candidates:
            if item and item in self.catalog.entries:self._populate(item)
        self._refresh_values()

    def _selected_keys(self):
        keys = []
        for item in self.tree.selection():
            if item.endswith(_DUMMY):
                continue
            keys.append(item)
        return keys

    def _numeric_descendants(self, key, limit=MAX_BULK_ADD):
        found = []
        stack = list(reversed(self.branches.get(key, ())))
        while stack and len(found) < limit:
            current = stack.pop()
            if current.endswith(_DUMMY):
                continue
            children = self.branches.get(current)
            if children:
                stack.extend(reversed(children))
                continue
            kind, _ = self._kind(current)
            if kind != 'text':
                found.append(current)
        return found

    def _add_selected(self):
        keys = [key for key in self._selected_keys() if not self.branches.get(key)]
        if not keys:
            self.hint.set('请选择一个/多个数值叶子节点（结构体或数组本身没有单一数值）。')
            return
        if self.on_add is not None:
            self.on_add(keys)
        self.hint.set(f'已加入监视表 {len(keys)} 个变量；曲线默认取前四个数值变量。')

    def _add_container_members(self):
        selected = self._selected_keys()
        keys = []
        for item in selected:
            members = self._numeric_descendants(item)
            if not members:
                members = [item]
            keys.extend(member for member in members if member not in keys)
        if not keys:
            self.hint.set('请先选择结构体/数组节点。')
            return
        if self.on_add is not None:
            self.on_add(keys[:MAX_BULK_ADD * 2])
        self.hint.set(f'已把容器内的 {min(len(keys), MAX_BULK_ADD * 2)} 个数值成员加入监视表。')

    def _set_condition(self):
        keys = self._selected_keys()
        if not keys:
            self.hint.set('请先选择一个变量作为断点条件变量。')
            return
        if self.on_condition is not None:
            self.on_condition(keys[0])
        self.hint.set('已把断点条件变量设为 ' + self._short(keys[0]) + '；回到“条件断点”区填写比较符与数值后点击设置。')

    def _copy_key(self):
        keys = self._selected_keys()
        if not keys:
            return
        self.clipboard_clear()
        self.clipboard_append(keys[0])

    def _on_activate(self, event):
        item = self.tree.identify_row(event.y)
        if not item:return
        if item.endswith(_DUMMY):
            parent=self.tree.parent(item)
            if self.visible >= MAX_VISIBLE_NODES and parent:
                self.tree.selection_set(parent);self.tree.focus(parent);self._focus_selected_branch()
            else:self._populate(parent)
            self._refresh_values();return 'break'
        if self.branches.get(item):
            opened=not self.tree.item(item, 'open');self.tree.item(item, open=opened)
            if opened:self._populate(item)
            self._refresh_values();return 'break'
        if self.on_add is not None:
            self.on_add([item])
        self.hint.set('已加入监视表：' + item)
        return 'break'

    def _describe(self):
        keys = self._selected_keys()
        if not keys:
            return
        key = keys[0]
        kind, container = self._kind(key)
        definition = self.definitions.get(key)
        origin = getattr(definition, 'origin', '') if definition is not None else ''
        note = getattr(definition, 'note', '') if definition is not None else ''
        self.hint.set(f'{key} · {kind}{"（容器，继续展开看成员）" if container else ""}'
                      + ((' · ' + origin) if origin else '')
                      + ((' · ' + note) if note else ''))

    # ---------- values ----------
    def _text_for(self, mapping, key):
        if mapping is None:
            return '', ''
        try:
            value = mapping[key]
        except (KeyError, TypeError, ValueError):
            return '—', '未采集（当前记录）'
        if hasattr(mapping, 'display'):
            try:
                shown = mapping.display(key)
                if shown is not None:
                    return shown, getattr(mapping, 'status', lambda k: '')(key)
            except Exception:
                pass
        if value is None:
            return '—', '不可读'
        definition = self.definitions.get(key)
        if definition is not None and getattr(definition, 'kind', '') == 'flag':
            return ('有效' if bool(value) else '无效'), ''
        return (f'{value:g}' if isinstance(value, float) else str(value)), ''

    def _refresh_values(self):
        if not self.winfo_exists():
            return
        mapping = self.value_provider() if self.value_provider is not None else None
        for item in self._walk():
            if item.endswith(_DUMMY):
                continue
            text, status = self._text_for(mapping, item)
            shown = ('— ' + status) if (status and text == '—') else text
            current = self.tree.item(item, 'values')
            kind_label = current[1] if len(current) == 3 else ''
            label = current[2] if len(current) == 3 else self.label_provider(item)
            if len(current) != 3 or current[0] != shown:
                self.tree.item(item, values=(shown, kind_label, label))

    def _schedule_refresh(self):
        if self._timer is not None:
            try:
                self.after_cancel(self._timer)
            except tk.TclError:
                pass
        self._timer = self.after(800, self._tick)

    def _tick(self):
        self._timer = None
        if not self.winfo_exists():
            return
        if self.auto_refresh.get():
            self._refresh_values()
        self._schedule_refresh()

    def close(self):
        if self._timer is not None:
            try:
                self.after_cancel(self._timer)
            except tk.TclError:
                pass
            self._timer = None
        try:
            self.destroy()
        except tk.TclError:
            pass
