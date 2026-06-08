# -*- coding: utf-8 -*-
"""关于与版权页：作者署名、授权边界、第三方组件、免责与侵权处理。

本页只读发行元数据，不写源码、不改工作区；所有文案取自 app_identity。
作者：阙华庭（Ethan Quay / Ethan Quay）。
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tools_pages/about_page.py
from pathlib import Path
import json
import os
import sys
import tkinter as tk
from tkinter import ttk

import app_identity as ident
from ui_theme import BG, PANEL, FG, MUTED, EDGE, ACCENT, SUCCESS, WARNING_BG


def _metadata_paths():
    """按冻结包、开发目录的顺序列出可能存在的发行元数据。"""
    candidates = []
    try:
        from sim_runtime import home
        root = Path(home())
        candidates += [root / '发行版本.json', root.parent / '发行版本.json']
    except Exception:
        pass
    candidates.append(Path(__file__).resolve().parent.parent / '发行版本.json')
    if getattr(sys, 'frozen', False):
        candidates.append(Path(sys.executable).resolve().parent / '发行版本.json')
    return candidates


def load_release_metadata():
    """读取发行版本.json；开发模式下返回 None，不抛异常。"""
    for path in _metadata_paths():
        try:
            if path.is_file():
                return json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
    return None


class AboutPage(ttk.Frame):
    """关于与版权页。"""

    def __init__(self, parent, studio=None):
        super().__init__(parent)
        self.studio = studio
        self._wrappers = []
        self._status = tk.StringVar(value='')
        self.metadata = load_release_metadata()

        canvas = tk.Canvas(self, bg=BG, highlightthickness=0)
        bar = ttk.Scrollbar(self, orient='vertical', command=canvas.yview)
        bar.pack(side='right', fill='y')
        canvas.pack(side='left', fill='both', expand=True)
        canvas.configure(yscrollcommand=bar.set)
        body = tk.Frame(canvas, bg=BG, padx=20, pady=18)
        window = canvas.create_window(0, 0, window=body, anchor='nw')
        body.bind('<Configure>', lambda event: canvas.configure(scrollregion=canvas.bbox('all')))
        canvas.bind('<Configure>', lambda event: canvas.itemconfigure(window, width=event.width))
        canvas.bind('<Enter>', lambda event: canvas.bind_all('<MouseWheel>', self._wheel))
        canvas.bind('<Leave>', lambda event: canvas.unbind_all('<MouseWheel>'))
        self.canvas = canvas
        self._canvas = canvas

        self._header(body)
        self._identity_cards(body)
        self._terms(body)
        self._third_party(body)
        self._legal(body)
        self._actions(body)
        self.bind('<Configure>', self._rewrap)

    # ---------- 构建 ----------
    def _wheel(self, event):
        if event.delta:
            self._canvas.yview_scroll(-1 if event.delta > 0 else 1, 'units')
        return 'break'

    def _header(self, parent):
        tk.Label(parent, text='关于本工具与版权', bg=BG, fg=FG,
                 font=('Microsoft YaHei UI', 16, 'bold')).pack(anchor='w')
        tk.Label(parent, text=f'{ident.APP_NAME}（{ident.APP_NAME_CN}）· {ident.APP_TAGLINE}',
                 bg=BG, fg=MUTED, font=('Microsoft YaHei UI', 10)).pack(anchor='w', pady=(4, 2))
        self.author_label = tk.Label(parent, text=f'作者  {ident.AUTHOR_LINE}',
                                     bg=BG, fg=ACCENT, font=('Microsoft YaHei UI', 10, 'bold'))
        self.author_label.pack(anchor='w', pady=(0, 12))

    def _card(self, parent, title):
        card = tk.Frame(parent, bg=PANEL, highlightbackground=EDGE, highlightthickness=1)
        tk.Label(card, text=title, bg=PANEL, fg=MUTED,
                 font=('Microsoft YaHei UI', 9, 'bold')).pack(anchor='w', padx=14, pady=(10, 4))
        return card

    def _identity_cards(self, parent):
        row = tk.Frame(parent, bg=BG)
        row.pack(fill='x', pady=(0, 14))
        row.columnconfigure(0, weight=3, uniform='cards')
        row.columnconfigure(1, weight=2, uniform='cards')

        left = self._card(row, '作者')
        left.grid(row=0, column=0, sticky='nsew', padx=(0, 10))
        tk.Label(left, text=ident.AUTHOR_NAME, bg=PANEL, fg=FG,
                 font=('Microsoft YaHei UI', 22, 'bold')).pack(anchor='w', padx=14)
        tk.Label(left, text=f'{ident.AUTHOR_PINYIN}  ·  {ident.AUTHOR_EN}', bg=PANEL, fg=ACCENT,
                 font=('Segoe UI', 11, 'bold')).pack(anchor='w', padx=14, pady=(2, 6))
        for line, tone in ((ident.AUTHOR_ROLE, MUTED), (f'项目起始 {ident.PROJECT_START}', MUTED),
                           (ident.COPYRIGHT, FG), (ident.COPYRIGHT_EN, MUTED)):
            tk.Label(left, text=line, bg=PANEL, fg=tone,
                     font=('Microsoft YaHei UI', 9)).pack(anchor='w', padx=14, pady=(0, 2))
        tk.Frame(left, bg=PANEL, height=8).pack(fill='x')

        right = self._card(row, '构建指纹')
        right.grid(row=0, column=1, sticky='nsew')
        self.fingerprint = {}
        for key in ('版本', '构建时间', 'DLL SHA256', '符号目录', '交付形态'):
            self.fingerprint[key] = self._fingerprint_row(right, key, '—')

        version = self._version_text()
        self.fingerprint['版本'].configure(text=version)
        data = self.metadata or {}
        created = str(data.get('created') or '')
        self.fingerprint['构建时间'].configure(text=(created[:19].replace('T', ' ') or '开发模式（未打包）'))
        digest = str(data.get('dll_sha256') or '')
        self.fingerprint['DLL SHA256'].configure(text=(digest[:16] + '…' if digest else '随包未附 DLL'))
        native = data.get('native_variables') or {}
        if native.get('roots'):
            self.fingerprint['符号目录'].configure(
                text=f"{native['roots']} 根 / {int(native.get('expanded_items', 0)):,} 项")
        else:
            self.fingerprint['符号目录'].configure(text='尚未构建宿主')
        self.fingerprint['交付形态'].configure(
            text=('独立 EXE（onedir）' if getattr(sys, 'frozen', False) else '源码运行（开发）'))
        tk.Frame(right, bg=PANEL, height=8).pack(fill='x')

    def _fingerprint_row(self, parent, key, value):
        line = tk.Frame(parent, bg=PANEL)
        line.pack(fill='x', padx=14, pady=1)
        tk.Label(line, text=key, bg=PANEL, fg=MUTED, width=10, anchor='w',
                 font=('Microsoft YaHei UI', 9)).pack(side='left')
        widget = tk.Label(line, text=value, bg=PANEL, fg=FG, anchor='w', padx=8,
                          font=('Consolas', 9) if 'SHA' in key else ('Microsoft YaHei UI', 9))
        widget.pack(side='left', fill='x', expand=True)
        return widget

    def _version_text(self):
        try:
            from sim_app import APP_VERSION
            return 'V' + APP_VERSION
        except Exception:
            return str((self.metadata or {}).get('version') or '—')

    def _section_title(self, parent, text, note=''):
        line = tk.Frame(parent, bg=BG)
        line.pack(fill='x', pady=(6, 4))
        tk.Label(line, text=text, bg=BG, fg=FG,
                 font=('Microsoft YaHei UI', 12, 'bold')).pack(side='left')
        if note:
            tk.Label(line, text=note, bg=BG, fg=MUTED,
                     font=('Microsoft YaHei UI', 9)).pack(side='left', padx=8)
        return line

    def _para(self, parent, text, fg=MUTED, bg=BG, bold=False, pad=(0, 4)):
        label = tk.Label(parent, text=text, bg=bg, fg=fg, justify='left', anchor='w',
                         font=('Microsoft YaHei UI', 9, 'bold' if bold else 'normal'))
        label.pack(fill='x', pady=pad)
        self._wrappers.append(label)
        return label

    def _terms(self, parent):
        self._section_title(parent, '授权与使用边界', '防止未授权复制、转售与署名剥离')
        banner = tk.Frame(parent, bg=WARNING_BG, highlightbackground=EDGE, highlightthickness=1)
        banner.pack(fill='x', pady=(0, 8))
        self.license_label = tk.Label(banner, text=f'{ident.LICENSE_NAME} — {ident.LICENSE_HEADLINE}',
                                      bg=WARNING_BG, fg=FG, justify='left', anchor='w',
                                      font=('Microsoft YaHei UI', 9, 'bold'))
        self.license_label.pack(fill='x', padx=12, pady=8)
        self._wrappers.append(self.license_label)
        for index, (title, body) in enumerate(ident.USAGE_TERMS, 1):
            line = tk.Frame(parent, bg=BG)
            line.pack(fill='x', pady=(0, 4))
            tk.Label(line, text=f'{index:02d}', bg=BG, fg=ACCENT, width=3, anchor='nw',
                     font=('Consolas', 9, 'bold')).pack(side='left', anchor='n')
            label = tk.Label(line, text=f'{title}　{body}', bg=BG, fg=MUTED, justify='left', anchor='w',
                             font=('Microsoft YaHei UI', 9))
            label.pack(side='left', fill='x', expand=True)
            self._wrappers.append(label)

    def _third_party(self, parent):
        self._section_title(parent, '第三方组件', '各自遵循原始许可，未修改其源码')
        card = tk.Frame(parent, bg=PANEL, highlightbackground=EDGE, highlightthickness=1)
        card.pack(fill='x', pady=(0, 8))
        table = ttk.Treeview(card, columns=('name', 'license', 'use'), show='headings', height=len(ident.THIRD_PARTY))
        for key, text, width in (('name', '组件', 220), ('license', '许可', 300), ('use', '用途', 260)):
            table.heading(key, text=text)
            table.column(key, width=width, anchor='w')
        for name, license_name, use in ident.THIRD_PARTY:
            table.insert('', 'end', values=(name, license_name, use))
        table.pack(fill='x', padx=10, pady=8)
        self.third_party_table = table
        self._para(parent, ident.THIRD_PARTY_NOTE, fg=MUTED)

    def _legal(self, parent):
        self._section_title(parent, '商标声明 · 免责声明 · 侵权处理')
        for title, body in (('商标声明', ident.TRADEMARKS), ('免责声明', ident.DISCLAIMER),
                            ('侵权处理', ident.INFRINGEMENT)):
            block = tk.Frame(parent, bg=BG)
            block.pack(fill='x', pady=(0, 6))
            tk.Label(block, text=title, bg=BG, fg=FG, width=8, anchor='nw',
                     font=('Microsoft YaHei UI', 9, 'bold')).pack(side='left', anchor='n')
            label = tk.Label(block, text=body, bg=BG, fg=MUTED, justify='left', anchor='w',
                             font=('Microsoft YaHei UI', 9))
            label.pack(side='left', fill='x', expand=True)
            self._wrappers.append(label)
        self.copyright_label = self._para(parent, f'{ident.COPYRIGHT}　|　{ident.COPYRIGHT_EN}',
                                          fg=FG, bold=True, pad=(10, 4))

    def _actions(self, parent):
        bar = tk.Frame(parent, bg=BG)
        bar.pack(fill='x', pady=(8, 4))
        ttk.Button(bar, text='复制完整声明', style='Primary.TButton',
                   command=self.copy_notice).pack(side='left')
        ttk.Button(bar, text='打开使用说明', command=self.open_guide).pack(side='left', padx=8)
        ttk.Button(bar, text='打开发行目录', command=self.open_release).pack(side='left')
        self.status_label = tk.Label(bar, textvariable=self._status, bg=BG, fg=SUCCESS,
                                     font=('Microsoft YaHei UI', 9))
        self.status_label.pack(side='left', padx=12)
        self._para(parent, ident.SIGNATURE_LINE, fg=MUTED, pad=(12, 10))

    def _rewrap(self, event=None):
        width = event.width if event else self.winfo_width()
        if width < 200:
            width = self._canvas.winfo_width()
        width = max(360, width - 76)
        for label in self._wrappers:
            try:
                label.configure(wraplength=width)
            except tk.TclError:
                pass

    # ---------- 动作 ----------
    def copy_notice(self):
        text = ident.copyright_block()
        self.clipboard_clear()
        self.clipboard_append(text)
        self._status.set('完整声明已复制到剪贴板')
        return text

    def _release_dir(self):
        if getattr(sys, 'frozen', False):
            return Path(sys.executable).resolve().parent
        return Path(__file__).resolve().parent.parent

    def open_guide(self):
        target = self._release_dir() / '使用说明.txt'
        if not target.is_file():
            guides = sorted((Path(__file__).resolve().parent.parent / 'docs').glob('*使用指南.md'))
            target = guides[-1] if guides else None
        if target and target.is_file():
            os.startfile(str(target))
            self._status.set(f'已打开 {target.name}')
            return target
        self._status.set('未找到使用说明')
        return None

    def open_release(self):
        folder = self._release_dir()
        if folder.is_dir():
            os.startfile(str(folder))
            self._status.set(f'已打开 {folder}')
            return folder
        self._status.set('发行目录不可用')
        return None

    def identity_snapshot(self):
        """供测试与诊断使用的结构化署名。"""
        return {'author': ident.AUTHOR_LINE, 'copyright': ident.COPYRIGHT,
                'license': ident.LICENSE_NAME, 'version': self._version_text()}
