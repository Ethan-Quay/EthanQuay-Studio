"""03变量/时间轴的只读源码浏览、源码断点和全局watchpoint窗口。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: core/source_debugger_ui.py

import json
import os
from pathlib import Path
import tkinter as tk
from tkinter import ttk

from source_debugger import (
    SourceDebugError,
    load_source_catalog,
    validate_source_debug_settings,
)
import ui_theme as theme


class SourceDebuggerWindow:
    """显示活动host快照源码，并将调试控制委托给Studio回灌worker。"""

    # 阙华庭（Quehuating）维护核对点，关联实现 __init__。
    def __init__(self, app):
        """读取当前工程构建快照，创建只读源码面板和GDB/MI控制栏。"""
        self.app = app
        self.window = tk.Toplevel(app)
        self.window.title('源码断点 · 当前Host构建快照')
        self.window.geometry('1180x760')
        self.window.minsize(900, 580)
        self.window.transient(app)
        self.window.configure(bg=theme.BG)
        self.window.protocol('WM_DELETE_WINDOW', self.close)
        self.catalog = None
        self.settings = None
        self.current_source = None
        self.current_line = None
        self._stale_settings = None
        self._last_status_stamp = None
        self._configuration_locked = None
        self._configuration_widgets = []
        self.status_text = tk.StringVar(value='正在加载当前宿主构建源码')
        self.build_text = tk.StringVar(value='')
        self.watch_expression = tk.StringVar(value='')
        self._build()
        self.reload_catalog()
        self._poll_status()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _build。
    def _build(self):
        """创建源码文件、代码行号、全局符号和调试控制区域。"""
        self.window.columnconfigure(0, weight=1)
        self.window.rowconfigure(1, weight=1)

        header = tk.Frame(self.window, bg=theme.BG)
        header.grid(row=0, column=0, sticky='ew', padx=12, pady=(10, 6))
        header.columnconfigure(0, weight=1)
        tk.Label(header, textvariable=self.build_text, bg=theme.BG, fg=theme.MUTED,
                 anchor='w', justify='left', wraplength=900).grid(row=0, column=0, sticky='ew')
        refresh_button = ttk.Button(header, text='刷新构建源码', command=self.reload_catalog)
        refresh_button.grid(row=0, column=1, padx=4)
        self._configuration_widgets.append(refresh_button)

        body = ttk.Panedwindow(self.window, orient='horizontal')
        body.grid(row=1, column=0, sticky='nsew', padx=10, pady=4)
        left = ttk.Frame(body, padding=6)
        center = ttk.Frame(body, padding=4)
        right = ttk.Frame(body, padding=6)
        body.add(left, weight=1)
        body.add(center, weight=4)
        body.add(right, weight=2)
        left.rowconfigure(1, weight=1)
        left.rowconfigure(3, weight=1)
        left.columnconfigure(0, weight=1)
        ttk.Label(left, text='本次构建源码').grid(row=0, column=0, sticky='w', pady=(0, 4))
        self.file_tree = ttk.Treeview(left, show='tree', selectmode='browse')
        self.file_tree.grid(row=1, column=0, sticky='nsew')
        self.file_tree.bind('<<TreeviewSelect>>', self._source_selected)
        file_scroll = ttk.Scrollbar(left, orient='vertical', command=self.file_tree.yview)
        file_scroll.grid(row=1, column=1, sticky='ns')
        self.file_tree.configure(yscrollcommand=file_scroll.set)
        ttk.Label(left, text='源码断点').grid(row=2, column=0, sticky='w', pady=(9, 3))
        self.breakpoint_list = tk.Listbox(left, height=8, exportselection=False,
                                          bg=theme.PANEL, fg=theme.FG,
                                          selectbackground=theme.ACCENT,
                                          highlightthickness=1, highlightbackground=theme.EDGE)
        self.breakpoint_list.grid(row=3, column=0, sticky='nsew')
        self.breakpoint_list.bind('<Double-1>', self._breakpoint_selected)
        remove_breakpoint = ttk.Button(left, text='移除所选断点', command=self._remove_breakpoint)
        remove_breakpoint.grid(row=4, column=0, sticky='ew', pady=(4, 0))
        self._configuration_widgets.append(remove_breakpoint)

        center.rowconfigure(1, weight=1)
        center.columnconfigure(0, weight=1)
        ttk.Label(center, text='只读编译快照。点击左侧行号栏切换断点').grid(row=0, column=0, sticky='w')
        code_frame = ttk.Frame(center)
        code_frame.grid(row=1, column=0, sticky='nsew', pady=(4, 0))
        code_frame.rowconfigure(0, weight=1)
        code_frame.columnconfigure(1, weight=1)
        self.gutter = tk.Text(code_frame, width=6, wrap='none', state='disabled',
                              font=('Consolas', 10), bg=theme.PANEL_ALT, fg=theme.MUTED,
                              relief='flat', padx=5, pady=5, takefocus=0)
        self.gutter.grid(row=0, column=0, sticky='ns')
        self.gutter.bind('<Button-1>', self._toggle_line_breakpoint)
        self.code = tk.Text(code_frame, wrap='none', state='disabled',
                            font=('Consolas', 10), bg=theme.PANEL, fg=theme.FG,
                            insertbackground=theme.FG, relief='flat', padx=7, pady=5)
        self.code.grid(row=0, column=1, sticky='nsew')
        vertical = ttk.Scrollbar(code_frame, orient='vertical', command=self._scroll_source)
        vertical.grid(row=0, column=2, sticky='ns')
        horizontal = ttk.Scrollbar(code_frame, orient='horizontal', command=self.code.xview)
        horizontal.grid(row=1, column=1, sticky='ew')
        self.code.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        self.gutter.configure(yscrollcommand=lambda first, last: vertical.set(first, last))
        self.code.tag_configure('breakpoint', background=theme.DANGER_BG)
        self.code.tag_configure('current-line', background=theme.WARNING_BG)
        self.gutter.tag_configure('breakpoint', foreground=theme.DANGER, font=('Consolas', 10, 'bold'))
        self.gutter.tag_configure('current-line', background=theme.WARNING_BG)

        right.rowconfigure(5, weight=1)
        right.columnconfigure(0, weight=1)
        ttk.Label(right, text='全局变量watchpoint').grid(row=0, column=0, sticky='w')
        ttk.Label(right, text='选择全局根变量后可补成员或数组下标').grid(row=1, column=0, sticky='w', pady=(2, 4))
        self.global_box = ttk.Combobox(right, textvariable=self.watch_expression, state='normal')
        self.global_box.grid(row=2, column=0, sticky='ew', pady=2)
        self._configuration_widgets.append(self.global_box)
        add_watchpoint = ttk.Button(right, text='添加watchpoint', command=self._add_watchpoint)
        add_watchpoint.grid(row=3, column=0, sticky='ew', pady=(2, 5))
        self._configuration_widgets.append(add_watchpoint)
        ttk.Label(right, text='已设置监视点').grid(row=4, column=0, sticky='w', pady=(6, 3))
        self.watchpoint_list = tk.Listbox(right, height=8, exportselection=False,
                                          bg=theme.PANEL, fg=theme.FG,
                                          selectbackground=theme.ACCENT,
                                          highlightthickness=1, highlightbackground=theme.EDGE)
        self.watchpoint_list.grid(row=5, column=0, sticky='nsew')
        remove_watchpoint = ttk.Button(right, text='移除所选watchpoint', command=self._remove_watchpoint)
        remove_watchpoint.grid(row=6, column=0, sticky='ew', pady=(4, 8))
        self._configuration_widgets.append(remove_watchpoint)
        clear_breakpoints = ttk.Button(right, text='清空全部断点', command=self._clear_breakpoints)
        clear_breakpoints.grid(row=7, column=0, sticky='ew', pady=2)
        self._configuration_widgets.append(clear_breakpoints)

        footer = ttk.Frame(self.window, padding=(10, 6))
        footer.grid(row=2, column=0, sticky='ew')
        footer.columnconfigure(0, weight=1)
        ttk.Label(footer, textvariable=self.status_text, wraplength=750).grid(row=0, column=0, sticky='w')
        actions = ttk.Frame(footer)
        actions.grid(row=0, column=1, sticky='e')
        for label, command in (
            ('启动源码调试', self.start_debug),
            ('继续', lambda: self._send_command('continue')),
            ('暂停', lambda: self._send_command('pause')),
            ('单步进入', lambda: self._send_command('step')),
            ('单步越过', lambda: self._send_command('next')),
            ('停止回灌', self.stop_debug),
        ):
            button = ttk.Button(actions, text=label, command=command)
            button.pack(side='left', padx=2)
            if label == '启动源码调试':
                self._configuration_widgets.append(button)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _update_configuration_lock。
    def _update_configuration_lock(self):
        """源码调试活动期间锁定断点配置，避免界面设置与GDB实际断点不一致。"""
        locked = self.app.process is not None and self.app.source_debug_control_path is not None
        if locked == self._configuration_locked:
            return locked
        self._configuration_locked = locked
        for widget in self._configuration_widgets:
            widget.configure(state='disabled' if locked else 'normal')
        return locked

    # 来源比对定位到 _allow_configuration_change，项目维护署名为阙华庭（Quehuating）。
    def _allow_configuration_change(self):
        """确认当前没有运行中的源码调试任务再允许修改断点配置。"""
        if self._update_configuration_lock():
            self.status_text.set('源码调试运行期间已锁定断点配置，请停止回灌后再修改。')
            return False
        return True

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 reload_catalog。
    def reload_catalog(self):
        """刷新活动构建清单，运行中只读取本次调试固定的构建快照。"""
        active = self._update_configuration_lock()
        if active and self.catalog is not None:
            return
        previous_binding = None
        if self.catalog is not None:
            previous_binding = (self.catalog['source_digest'], self.catalog['dll_sha256'], self.catalog['manifest_sha256'])
        expected_build = self._active_source_debug_build() if active else None
        if active and expected_build is None:
            self.status_text.set('正在等待源码调试器固定本次构建快照。')
            return
        try:
            catalog = load_source_catalog(self.app.repo.get(), expected_build=expected_build)
        except (OSError, ValueError, KeyError, RuntimeError) as error:
            self.catalog = None
            self.status_text.set('当前工程源码目录不可用：' + str(error))
            self.build_text.set('请先同步/构建当前工程，再加载源码快照。')
            return

        key = self._settings_key(catalog['repo'])
        saved = self.app.source_debug_configs.get(key)
        self.catalog = catalog
        current_binding = (catalog['source_digest'], catalog['dll_sha256'], catalog['manifest_sha256'])
        if previous_binding != current_binding:
            self.current_line = None
        self._stale_settings = None
        if saved:
            binding_matches = all(saved.get(name) == catalog.get(name) for name in (
                'repo', 'manifest_sha256', 'source_digest', 'dll_sha256', 'global_variables_sha256'))
            has_entries = bool(saved.get('breakpoints') or saved.get('watchpoints'))
            if binding_matches and not has_entries:
                self.settings = self._empty_settings(catalog)
                self.status_text.set('当前构建尚未设置源码断点或全局watchpoint。')
            else:
                try:
                    self.settings = validate_source_debug_settings(saved, catalog)
                except (SourceDebugError, TypeError, KeyError, ValueError):
                    self.settings = self._empty_settings(catalog)
                    self._stale_settings = saved
                    self.status_text.set('已发现绑定旧构建的断点，当前不会使用。清除后可按新快照重新设置。')
                else:
                    self.status_text.set('当前构建绑定的断点已加载。')
        else:
            self.settings = self._empty_settings(catalog)
            self.status_text.set('当前构建尚未设置源码断点或全局watchpoint。')

        self.build_text.set(
            f"构建 {catalog['source_digest'][:16]} · DLL SHA-256 {catalog['dll_sha256'][:16]} · "
            f"{len(catalog['files'])} 个C/H源码文件 · {len(catalog['globals'])} 个全局符号"
        )
        self.file_tree.delete(*self.file_tree.get_children())
        self._file_ids = {}
        for relative in sorted(catalog['files'], key=str.casefold):
            item_id = self.file_tree.insert('', 'end', text=relative)
            self._file_ids[item_id] = relative
        self.global_box.configure(values=sorted(catalog['globals'], key=str.casefold))
        self._render_breakpoints()
        self._render_watchpoints()
        if self._file_ids:
            first = next(iter(self._file_ids))
            self.file_tree.selection_set(first)
            self.file_tree.focus(first)
            self._load_source(self._file_ids[first])

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _active_source_debug_build。
    def _active_source_debug_build(self):
        """从本次调试的只读任务描述读取已固定的manifest和DLL指纹。"""
        if self.app.job is None:
            return None
        path = Path(self.app.job) / 'source_debug_inferior' / 'job.json'
        try:
            spec = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, UnicodeError, json.JSONDecodeError):
            return None
        expected_build = spec.get('expected_build')
        return expected_build if isinstance(expected_build, dict) else None

    # 阙华庭（Quehuating）维护核对点，关联实现 _settings_key。
    @staticmethod
    def _settings_key(repo):
        """为本机工具设置提供稳定的项目路径键。"""
        return os.path.normcase(str(Path(repo).resolve()))

    # 来源比对定位到 _empty_settings，项目维护署名为阙华庭（Quehuating）。
    @staticmethod
    def _empty_settings(catalog):
        """创建绑定到当前构建的空断点集合。"""
        return {
            'repo': catalog['repo'],
            'manifest_sha256': catalog['manifest_sha256'],
            'source_digest': catalog['source_digest'],
            'dll_sha256': catalog['dll_sha256'],
            'global_variables_sha256': catalog['global_variables_sha256'],
            'breakpoints': [],
            'watchpoints': [],
        }

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _ensure_current_binding。
    def _ensure_current_binding(self):
        """用户开始配置时切换到当前快照，旧构建断点不会隐式迁移。"""
        if not self._allow_configuration_change():
            raise SourceDebugError('源码调试运行期间不可修改断点配置')
        if self.catalog is None:
            raise SourceDebugError('当前没有可用的活动宿主构建')
        if self._stale_settings is not None:
            self.settings = self._empty_settings(self.catalog)
            self._stale_settings = None
        return self.settings

    # 来源比对定位到 _save_settings，项目维护署名为阙华庭（Quehuating）。
    def _save_settings(self):
        """将当前构建绑定的断点保存在Studio本机设置中。"""
        if self.catalog is None or self.settings is None:
            return
        key = self._settings_key(self.catalog['repo'])
        self.app.source_debug_configs[key] = dict(self.settings)
        self.app._save()
        self._stale_settings = None

    # 来源比对定位到 _source_selected，项目维护署名为阙华庭（Quehuating）。
    def _source_selected(self, _event=None):
        """切换代码视图到用户选中的构建源码文件。"""
        selection = self.file_tree.selection()
        if selection:
            relative = self._file_ids.get(selection[0])
            if relative:
                self._load_source(relative)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _load_source。
    def _load_source(self, relative):
        """只读显示指定快照源码并刷新行号断点标记。"""
        if self.catalog is None:
            return
        source = self.catalog['files'].get(relative)
        if source is None:
            return
        try:
            lines = Path(source['path']).read_text(encoding='utf-8-sig').splitlines()
        except (OSError, UnicodeError) as error:
            self.status_text.set('源码读取失败：' + str(error))
            return
        previous_line = self.current_line if relative == self.current_source else None
        self.current_source = relative
        self.code.configure(state='normal')
        self.gutter.configure(state='normal')
        self.code.delete('1.0', 'end')
        self.gutter.delete('1.0', 'end')
        for number, line in enumerate(lines, 1):
            self.code.insert('end', line + '\n')
            self.gutter.insert('end', f'{number:5d}  ' + ('●' if self._has_breakpoint(relative, number) else ' ') + '\n')
            if self._has_breakpoint(relative, number):
                self.code.tag_add('breakpoint', f'{number}.0', f'{number}.end')
                self.gutter.tag_add('breakpoint', f'{number}.0', f'{number}.end')
        self.code.configure(state='disabled')
        self.gutter.configure(state='disabled')
        self.current_line = None
        if previous_line is not None and 0 < previous_line <= len(lines):
            self._highlight_line(previous_line)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _has_breakpoint。
    def _has_breakpoint(self, relative, line):
        """检查当前快照源码行是否已设置断点。"""
        return bool(self.settings and any(
            item.get('source') == relative and item['line'] == line
            for item in self.settings['breakpoints']))

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _toggle_line_breakpoint。
    def _toggle_line_breakpoint(self, event):
        """根据行号栏点击位置添加或移除源码行断点。"""
        if not self._allow_configuration_change():
            return 'break'
        if self.current_source is None or self.catalog is None:
            return 'break'
        try:
            line = int(self.gutter.index(f'@0,{event.y}').split('.')[0])
            settings = self._ensure_current_binding()
            existing = next((item for item in settings['breakpoints']
                             if item.get('source') == self.current_source and item['line'] == line), None)
            if existing:
                settings['breakpoints'].remove(existing)
            else:
                file_info = self.catalog['files'][self.current_source]
                settings['breakpoints'].append({
                    'source': self.current_source,
                    'line': line,
                    'sha256': file_info['sha256'],
                })
            self._save_settings()
            self._load_source(self.current_source)
            self._render_breakpoints()
            self.status_text.set(f'{self.current_source}:{line} ' + ('断点已设置' if existing is None else '断点已移除'))
        except (ValueError, SourceDebugError) as error:
            self.status_text.set(str(error))
        return 'break'

    # 阙华庭（Quehuating）维护核对点，关联实现 _scroll_source。
    def _scroll_source(self, *arguments):
        """同步代码与行号栏的垂直滚动位置。"""
        self.code.yview(*arguments)
        self.gutter.yview(*arguments)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _render_breakpoints。
    def _render_breakpoints(self):
        """刷新源码断点列表并显示文件相对路径和行号。"""
        self.breakpoint_list.delete(0, 'end')
        if not self.settings:
            return
        for item in self.settings['breakpoints']:
            label = (item['function'] + '()' if item.get('kind') == 'function' else
                     f"{item['source']}:{item['line']}")
            self.breakpoint_list.insert('end', label)

    # 阙华庭（Quehuating）维护核对点，关联实现 _breakpoint_selected。
    def _breakpoint_selected(self, _event=None):
        """双击断点列表后定位对应源码行。"""
        selection = self.breakpoint_list.curselection()
        if not selection or not self.settings:
            return
        item = self.settings['breakpoints'][selection[0]]
        if item.get('kind') == 'function':
            self.status_text.set('函数位置将在加载DLL、命中断点后显示。')
            return
        for item_id, relative in self._file_ids.items():
            if relative == item['source']:
                self.file_tree.selection_set(item_id)
                self.file_tree.see(item_id)
                self._load_source(relative)
                self._highlight_line(item['line'])
                break

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _highlight_line。
    def _highlight_line(self, line):
        """突出显示当前GDB停止行，不改动源码内容。"""
        self.code.tag_remove('current-line', '1.0', 'end')
        self.gutter.tag_remove('current-line', '1.0', 'end')
        if type(line) is int and line > 0:
            self.code.tag_add('current-line', f'{line}.0', f'{line}.end')
            self.gutter.tag_add('current-line', f'{line}.0', f'{line}.end')
            self.code.see(f'{line}.0')
            self.gutter.see(f'{line}.0')
            self.current_line = line

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _remove_breakpoint。
    def _remove_breakpoint(self):
        """移除列表中选中的源码断点。"""
        if not self._allow_configuration_change():
            return
        selection = self.breakpoint_list.curselection()
        if not selection or not self.settings:
            return
        item = self.settings['breakpoints'].pop(selection[0])
        self._save_settings()
        self._render_breakpoints()
        if item.get('source') == self.current_source:
            self._load_source(self.current_source)

    # 来源比对定位到 _add_watchpoint，项目维护署名为阙华庭（Quehuating）。
    def _add_watchpoint(self):
        """添加绑定当前DLL全局目录的watchpoint表达式。"""
        if not self._allow_configuration_change():
            return
        if self.catalog is None:
            return
        expression = self.watch_expression.get().strip()
        try:
            settings = self._ensure_current_binding()
            candidate = dict(settings)
            candidate['watchpoints'] = [*settings['watchpoints'], {'expression': expression}]
            self.settings = validate_source_debug_settings(candidate, self.catalog)
        except SourceDebugError as error:
            self.status_text.set(str(error))
            return
        self.watch_expression.set('')
        self._save_settings()
        self._render_watchpoints()
        self.status_text.set('watchpoint已绑定当前DLL：' + expression)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _render_watchpoints。
    def _render_watchpoints(self):
        """刷新当前构建已登记的全局watchpoint列表。"""
        self.watchpoint_list.delete(0, 'end')
        if self.settings:
            for item in self.settings['watchpoints']:
                self.watchpoint_list.insert('end', item['expression'])

    # 来源比对定位到 _remove_watchpoint，项目维护署名为阙华庭（Quehuating）。
    def _remove_watchpoint(self):
        """移除列表中选中的全局watchpoint。"""
        if not self._allow_configuration_change():
            return
        selection = self.watchpoint_list.curselection()
        if not selection or not self.settings:
            return
        self.settings['watchpoints'].pop(selection[0])
        self._save_settings()
        self._render_watchpoints()

    # 来源比对定位到 _clear_breakpoints，项目维护署名为阙华庭（Quehuating）。
    def _clear_breakpoints(self):
        """清除当前项目断点和watchpoint，并解除过期构建绑定。"""
        if not self._allow_configuration_change():
            return
        if self.catalog is None:
            return
        self.settings = self._empty_settings(self.catalog)
        self._stale_settings = None
        self._save_settings()
        self._render_breakpoints()
        self._render_watchpoints()
        if self.current_source:
            self._load_source(self.current_source)
        self.status_text.set('当前构建的源码断点和watchpoint已清空。')

    # 阙华庭（Quehuating）维护核对点，关联实现 start_debug。
    def start_debug(self):
        """要求Workbench用当前唯一ASC和本构建断点启动实际回灌。"""
        if self.catalog is None or self.settings is None:
            self.status_text.set('没有可用构建，无法启动源码调试。')
            return
        if self._stale_settings is not None:
            self.status_text.set('断点属于旧构建。请清空后在当前快照重新设置。')
            return
        try:
            validate_source_debug_settings(self.settings, self.catalog)
        except SourceDebugError as error:
            self.status_text.set(str(error))
            return
        self.app._debug_start_replay(source_debug=self.settings)
        self._update_configuration_lock()

    # 来源比对定位到 _send_command，项目维护署名为阙华庭（Quehuating）。
    def _send_command(self, command):
        """向活动GDB/MI控制器发送继续、暂停或单步命令。"""
        if not self.app._source_debug_command(command):
            self.status_text.set('当前没有活动源码调试任务。')

    # 阙华庭（Quehuating）维护核对点，关联实现 stop_debug。
    def stop_debug(self):
        """请求GDB/MI回灌在下一个宿主帧边界安全停止。"""
        if self.app.process is None:
            self.status_text.set('当前没有活动源码调试任务。')
            return
        if not self.app._debug_stop_replay():
            self.status_text.set('停止命令未发送，正在申请确认后终止任务进程树。')
            self.app._cancel(retry_control=False)

    # 来源比对定位到 _poll_status，项目维护署名为阙华庭（Quehuating）。
    def _poll_status(self):
        """轮询调试器状态并将停止位置映射回当前只读源码快照。"""
        if not self.window.winfo_exists():
            return
        if self._update_configuration_lock() and self.catalog is None:
            self.reload_catalog()
        path = self.app.source_debug_status_path
        if path and Path(path).is_file():
            try:
                status = json.loads(Path(path).read_text(encoding='utf-8'))
            except (OSError, UnicodeError, json.JSONDecodeError):
                status = None
            if status and status.get('updated_at') != self._last_status_stamp:
                self._last_status_stamp = status.get('updated_at')
                self._show_status(status)
        self.window.after(180, self._poll_status)

    # 来源比对定位到 _show_status，项目维护署名为阙华庭（Quehuating）。
    def _show_status(self, status):
        """显示GDB/MI状态、停止源行和全局值变化。"""
        state = status.get('state', 'unknown')
        location = status.get('location') or {}
        message = status.get('message') or state
        source_path = location.get('source')
        line = location.get('line')
        if source_path and self.catalog:
            normalized = os.path.normcase(str(Path(source_path).resolve()))
            for relative, item in self.catalog['files'].items():
                if os.path.normcase(str(Path(item['path']).resolve())) == normalized:
                    if relative != self.current_source:
                        self._select_source(relative)
                    self._highlight_line(line)
                    message = f"{state} · {location.get('function') or ''} · {relative}:{line}"
                    break
        change = status.get('value_change')
        if isinstance(change, dict):
            message += f" · {change.get('old')} → {change.get('new')}"
        if status.get('error'):
            message += ' · ' + str(status['error'])
        self.status_text.set(message)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _select_source。
    def _select_source(self, relative):
        """通过构建清单映射选择指定源码文件。"""
        for item_id, candidate in self._file_ids.items():
            if candidate == relative:
                self.file_tree.selection_set(item_id)
                self.file_tree.see(item_id)
                self._load_source(relative)
                return

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 close。
    def close(self):
        """关闭源码窗口但保留当前回灌任务和调试控制器。"""
        self.window.destroy()
