"""Studio 的 USS 日志解析页面。AI协作草稿，责任工程师待确认。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tools_pages/uss_log_parser_page.py

from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from engineering_paths import write_export
from ui_theme import BG, PANEL, PANEL_ALT, FG, MUTED, EDGE, GRID, ACCENT, DANGER, WARNING
from uss_log_parser import (
    PDC_STATUS_NAMES,
    SENSOR_HEADERS,
    USS_COVER_NAMES,
    USS_FAULT_NAMES,
    WAVE_MODE_NAMES,
    USSRecord,
    audit_print_cadence,
    count_field_issues,
    parse_log_file,
    parse_log_text,
    record_csv_text,
)


class USSLogParserPage(ttk.Frame):
    """显示 USS 协议摘要、18 路探头矩阵、全部帧和周期核对。"""

    def __init__(self, parent, *, protected_repo=None):
        """创建页面并绑定日志选择、检索、筛选和 CSV 导出操作。"""
        super().__init__(parent, padding=12, style='USS.Root.TFrame')
        self.protected_repo = protected_repo or (lambda: '')
        self.parsed = None
        self.records = ()
        self.record_by_line = {}
        self.sensor_value_labels = {}
        self._configure_styles()
        self._build_header()
        self._build_summary()
        self._build_snapshot()
        self._build_records()
        self._build_scope_note()

    def _configure_styles(self):
        """设置仅供本页面使用的浅色样式，不改变工作台全局主题。"""
        style = ttk.Style(self)
        style.configure('USS.Root.TFrame', background=BG)
        style.configure('USS.Title.TLabel', background=BG, foreground=FG,
                        font=('Microsoft YaHei UI', 16, 'bold'))
        style.configure('USS.Subtitle.TLabel', background=BG, foreground=MUTED)
        style.configure('USS.File.TLabel', background=BG, foreground=MUTED)
        style.configure('USS.Card.TLabelframe', background=PANEL, bordercolor=EDGE, padding=8)
        style.configure('USS.Card.TLabelframe.Label', background=BG, foreground=MUTED,
                        font=('Microsoft YaHei UI', 9, 'bold'))
        style.configure('USS.CardValue.TLabel', background=PANEL, foreground=FG,
                        font=('Microsoft YaHei UI', 15, 'bold'))
        style.configure('USS.State.TLabel', background=PANEL, foreground=FG,
                        font=('Microsoft YaHei UI', 9, 'bold'))
        style.configure('USS.Sensor.TFrame', background=PANEL, relief='solid', borderwidth=1)
        style.configure('USS.SensorName.TLabel', background=PANEL, foreground=MUTED,
                        font=('Microsoft YaHei UI', 8))
        style.configure('USS.SensorValue.TLabel', background=PANEL, foreground=FG,
                        font=('Consolas', 12, 'bold'))
        style.configure('USS.Alert.TLabel', background=BG, foreground=DANGER,
                        font=('Microsoft YaHei UI', 9, 'bold'))
        style.configure('USS.Info.TLabel', background=BG, foreground=ACCENT)
        style.configure('USS.Treeview', rowheight=25)
        style.configure('USS.Treeview.Heading', font=('Microsoft YaHei UI', 8, 'bold'))

    def _build_header(self):
        """创建标题、文件导入、导出和解析状态区域。"""
        header = ttk.Frame(self, style='USS.Root.TFrame')
        header.pack(fill='x', pady=(0, 8))
        title_area = ttk.Frame(header, style='USS.Root.TFrame')
        title_area.pack(side='left', fill='x', expand=True)
        ttk.Label(title_area, text='USS Log 解析', style='USS.Title.TLabel').pack(anchor='w')
        ttk.Label(
            title_area,
            text='全帧查看 18 路数据、PDC/USS 状态、同频干扰和打印周期',
            style='USS.Subtitle.TLabel',
        ).pack(anchor='w', pady=(2, 0))
        actions = ttk.Frame(header, style='USS.Root.TFrame')
        actions.pack(side='right', anchor='e')
        ttk.Button(actions, text='选择 Log', style='Primary.TButton',
                   command=self._choose_log).pack(side='left', padx=(0, 6))
        self.export_button = ttk.Button(actions, text='导出 CSV', command=self._export_csv, state='disabled')
        self.export_button.pack(side='left')
        self.file_text = tk.StringVar(value='未加载日志')
        ttk.Label(self, textvariable=self.file_text, style='USS.File.TLabel').pack(anchor='w', pady=(0, 8))

    def _build_summary(self):
        """创建记录数、异常数、触发数和时间戳缺失数摘要卡片。"""
        self.summary_vars = {
            'frames': tk.StringVar(value='—'),
            'valid': tk.StringVar(value='—'),
            'issues': tk.StringVar(value='—'),
            'triggers': tk.StringVar(value='—'),
            'missing_time': tk.StringVar(value='—'),
        }
        cards = ttk.Frame(self, style='USS.Root.TFrame')
        cards.pack(fill='x', pady=(0, 8))
        labels = (
            ('USS 帧', 'frames'), ('结构可解析', 'valid'), ('字段异常项', 'issues'),
            ('PDC 6/9', 'triggers'), ('缺时间戳', 'missing_time'),
        )
        for index, (label, key) in enumerate(labels):
            card = ttk.LabelFrame(cards, text=label, style='USS.Card.TLabelframe')
            card.grid(row=0, column=index, sticky='ew', padx=(0 if index == 0 else 5, 0))
            ttk.Label(card, textvariable=self.summary_vars[key], style='USS.CardValue.TLabel').pack(anchor='w')
            cards.columnconfigure(index, weight=1)
        self.cadence_text = tk.StringVar(value='导入日志后核对 PDC 状态 6/9 的 20 秒打印周期。')
        self.cadence_label = ttk.Label(self, textvariable=self.cadence_text, style='USS.Info.TLabel')
        self.cadence_label.pack(fill='x', pady=(0, 8))

    def _build_snapshot(self):
        """创建最新或选中记录的 18 路探头数据矩阵及状态摘要。"""
        self.snapshot = ttk.LabelFrame(self, text='当前记录 · 全部 18 路探头', style='USS.Card.TLabelframe')
        self.snapshot.pack(fill='x', pady=(0, 8))
        self.snapshot_state = tk.StringVar(value='导入日志后显示最新可解析记录。')
        ttk.Label(self.snapshot, textvariable=self.snapshot_state, style='USS.State.TLabel').grid(
            row=0, column=0, columnspan=6, sticky='w', padx=4, pady=(0, 5)
        )
        self.snapshot_status = tk.StringVar(value='')
        ttk.Label(self.snapshot, textvariable=self.snapshot_status, style='USS.Subtitle.TLabel').grid(
            row=0, column=6, columnspan=6, sticky='e', padx=4, pady=(0, 5)
        )
        for index, sensor in enumerate(SENSOR_HEADERS):
            row, column = divmod(index, 6)
            tile = ttk.Frame(self.snapshot, padding=(5, 3), style='USS.Sensor.TFrame')
            tile.grid(row=row + 1, column=column, sticky='ew', padx=3, pady=2)
            ttk.Label(tile, text=sensor, style='USS.SensorName.TLabel').pack(side='left')
            value = tk.StringVar(value='—')
            self.sensor_value_labels[sensor] = value
            ttk.Label(tile, textvariable=value, style='USS.SensorValue.TLabel').pack(side='right')
        for column in range(6):
            self.snapshot.columnconfigure(column, weight=1, uniform='uss-sensor')

    def _build_records(self):
        """创建所有 USS 帧的完整紧凑表格、筛选器和双向滚动条。"""
        panel = ttk.LabelFrame(self, text='全部记录', style='USS.Card.TLabelframe')
        panel.pack(fill='both', expand=True)
        toolbar = ttk.Frame(panel)
        toolbar.pack(fill='x', pady=(0, 5))
        self.filter_mode = tk.StringVar(value='全部')
        ttk.Label(toolbar, text='显示').pack(side='left')
        filter_box = ttk.Combobox(
            toolbar, textvariable=self.filter_mode,
            values=('全部', '仅异常', '仅 PDC 6/9'), state='readonly', width=13,
        )
        filter_box.pack(side='left', padx=(6, 12))
        filter_box.bind('<<ComboboxSelected>>', lambda event: self._render_rows())
        ttk.Label(toolbar, text='查找').pack(side='left')
        self.search_text = tk.StringVar()
        search_entry = ttk.Entry(toolbar, textvariable=self.search_text, width=30)
        search_entry.pack(side='left', padx=6)
        self.search_text.trace_add('write', lambda *_: self._render_rows())
        ttk.Label(toolbar, text='表格包含全部 18 路探头；可横向滚动查看状态和尾随字段。',
                  style='USS.Subtitle.TLabel').pack(side='right')

        self.columns = (
            'line', 'time', 'task', 'dsi0', 'dsi1', *SENSOR_HEADERS,
            'pdc', 'pdc_rlm', 'fault', 'cover', 'interference', 'a', 'wave', 'extra', 'check',
        )
        headings = {
            'line': '行', 'time': '时间', 'task': 'Sns', 'dsi0': 'DSI0', 'dsi1': 'DSI1',
            'pdc': 'PDC 状态', 'pdc_rlm': 'PDC RLM距离', 'fault': 'USS 故障', 'cover': 'USS 覆盖',
            'interference': '同频干扰探头', 'a': 'A 字段', 'wave': '发波模式',
            'extra': '附加字段', 'check': '检查',
        }
        table = ttk.Frame(panel)
        table.pack(fill='both', expand=True)
        self.tree = ttk.Treeview(
            table, columns=self.columns, show='headings', height=8,
            style='USS.Treeview', selectmode='browse',
        )
        for column in self.columns:
            heading = headings.get(column, column)
            width = self._column_width(column)
            self.tree.heading(column, text=heading)
            self.tree.column(column, width=width, minwidth=width, stretch=False, anchor='center')
        self.tree.tag_configure('trigger', background='#EAF1FE')
        self.tree.tag_configure('issue', foreground=WARNING)
        self.tree.tag_configure('malformed', foreground=DANGER)
        vertical = ttk.Scrollbar(table, orient='vertical', command=self.tree.yview)
        horizontal = ttk.Scrollbar(panel, orient='horizontal', command=self.tree.xview)
        self.tree.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        self.tree.pack(side='left', fill='both', expand=True)
        vertical.pack(side='right', fill='y')
        horizontal.pack(fill='x')
        self.tree.bind('<<TreeviewSelect>>', self._select_record)

    def _build_scope_note(self):
        """说明周期规则、编码范围和未定义故障映射的解析边界。"""
        self.scope_text = tk.StringVar(
            value='距离字段按协议范围检查。P 字段解出 PDC/USS 故障/覆盖状态，A 字段解出同频位和发波模式。'
                  '未定义的单探头或 master 芯片故障触发映射不作推断。'
        )
        ttk.Label(self, textvariable=self.scope_text, style='USS.Subtitle.TLabel',
                  wraplength=1200, justify='left').pack(fill='x', pady=(7, 0))

    def _column_width(self, column):
        """返回记录表中各字段的紧凑显示宽度。"""
        if column == 'line':
            return 48
        if column == 'time':
            return 142
        if column in ('task', 'dsi0', 'dsi1'):
            return 48
        if column in SENSOR_HEADERS:
            return 58 if len(column) > 4 else 48
        return {
            'pdc': 125, 'pdc_rlm': 115, 'fault': 105, 'cover': 105, 'interference': 165,
            'a': 68, 'wave': 105, 'extra': 85, 'check': 100,
        }.get(column, 72)

    def _choose_log(self):
        """打开文件选择框并解析用户选定的 .log 或 .txt 文件。"""
        path = filedialog.askopenfilename(
            parent=self,
            title='选择 USS 日志',
            filetypes=(('日志文件', '*.log *.txt'), ('所有文件', '*.*')),
        )
        if path:
            self.load_path(path)

    def load_path(self, path):
        """读取并显示指定日志；读取或解码错误在状态栏和对话框中报告。"""
        try:
            parsed = parse_log_file(path)
        except (OSError, UnicodeError, ValueError) as exc:
            self.file_text.set(f'读取失败：{exc}')
            messagebox.showerror('USS 日志读取失败', str(exc), parent=self)
            return False
        self._show_parsed(parsed)
        return True

    def load_text(self, text, source_name='测试日志'):
        """显示内存中的日志文本，供页面回归和受控文本导入使用。"""
        self._show_parsed(parse_log_text(text, source_name))

    def _show_parsed(self, parsed):
        """更新当前解析结果、摘要卡片、周期提示、传感器矩阵和记录表。"""
        self.parsed = parsed
        self.records = parsed.records
        self.record_by_line = {record.line_number: record for record in self.records}
        valid = [record for record in self.records if record.valid]
        triggers = [record for record in valid if record.is_trigger]
        missing_time = sum(record.timestamp is None for record in self.records)
        self.file_text.set(
            f'{parsed.source_name or "文本输入"}  ·  {parsed.encoding}  ·  '
            f'{parsed.line_count:,} 行  ·  {len(self.records):,} 条 USS 帧'
        )
        self.summary_vars['frames'].set(f'{len(self.records):,}')
        self.summary_vars['valid'].set(f'{len(valid):,}')
        self.summary_vars['issues'].set(f'{count_field_issues(self.records):,}')
        self.summary_vars['triggers'].set(f'{len(triggers):,}')
        self.summary_vars['missing_time'].set(f'{missing_time:,}')
        audit = audit_print_cadence(self.records)
        details = '；'.join(audit.mismatches[:3])
        if len(audit.mismatches) > 3:
            details += '；…'
        self.cadence_text.set(audit.message + (f' {details}' if details else ''))
        self.cadence_label.configure(
            style='USS.Alert.TLabel' if audit.status == 'warning' else 'USS.Info.TLabel'
        )
        self.export_button.configure(state='normal' if self.records else 'disabled')
        latest = next((record for record in reversed(self.records) if record.valid), None)
        self._show_snapshot(latest)
        self._render_rows()

    def _show_snapshot(self, record):
        """将所选记录的 18 路探头值和 P/A 解码状态写入固定矩阵。"""
        if record is None:
            self.snapshot_state.set('没有可解析的 USS 帧。')
            self.snapshot_status.set('')
            for value in self.sensor_value_labels.values():
                value.set('—')
            return
        self.snapshot_state.set(
            f'日志第 {record.line_number} 行'
            + (f'  ·  {record.timestamp_text}' if record.timestamp_text else '  ·  无时间戳')
        )
        self.snapshot_status.set(self._status_summary(record))
        for sensor, value in zip(SENSOR_HEADERS, record.distances):
            self.sensor_value_labels[sensor].set(str(value))

    def _status_summary(self, record):
        """将 PDC、USS 故障/覆盖、同频位和发波模式合并为摘要。"""
        if not record.valid:
            return '帧结构异常'
        pdc_name = self._enum_name(PDC_STATUS_NAMES, record.pdc_code)
        fault_name = self._enum_name(USS_FAULT_NAMES, record.fault_code)
        cover_name = self._enum_name(USS_COVER_NAMES, record.cover_code)
        wave_name = self._enum_name(WAVE_MODE_NAMES, record.wave_mode)
        interference = '、'.join(record.interference) if record.interference else '无同频标志'
        summary = [f'PDC {record.pdc_code} {pdc_name}']
        if fault_name:
            summary.append(fault_name)
        if cover_name:
            summary.append(cover_name)
        summary.append(interference)
        if wave_name:
            summary.append(wave_name)
        if record.pdc_rlm_distance is not None:
            summary.append(f'PDC RLM主发距离 {record.pdc_rlm_distance}')
        return '  ·  '.join(summary)

    def _render_rows(self):
        """按用户所选过滤条件重绘全部 USS 帧，不删改解析结果。"""
        if not hasattr(self, 'tree'):
            return
        self.tree.delete(*self.tree.get_children())
        query = self.search_text.get().strip().casefold()
        mode = self.filter_mode.get()
        for record in self.records:
            if mode == '仅异常' and not self._is_abnormal(record):
                continue
            if mode == '仅 PDC 6/9' and not record.is_trigger:
                continue
            if query and query not in record.raw.casefold() and query not in ' '.join(record.issues).casefold():
                continue
            tag = self._row_tag(record)
            self.tree.insert('', 'end', iid=str(record.line_number),
                             values=self._row_values(record), tags=(tag,) if tag else ())

    def _row_values(self, record):
        """按表头顺序生成一条帧记录，保留 18 路值及未映射尾随内容。"""
        pdc = self._enum_name(PDC_STATUS_NAMES, record.pdc_code)
        fault = self._enum_name(USS_FAULT_NAMES, record.fault_code)
        cover = self._enum_name(USS_COVER_NAMES, record.cover_code)
        wave = self._enum_name(WAVE_MODE_NAMES, record.wave_mode)
        values = list(record.distances) if record.valid else [''] * len(SENSOR_HEADERS)
        task = record.sns_task_status if record.valid else ''
        dsi = record.dsi_status if record.valid else ('', '')
        return (
            record.line_number, record.timestamp_text or '—', task, dsi[0], dsi[1],
            *values,
            f'{record.pdc_code} {pdc}' if record.pdc_code is not None else '',
            record.pdc_rlm_distance if record.pdc_rlm_distance is not None else '',
            fault, cover,
            '、'.join(record.interference) if record.interference else '—',
            f'0x{record.a_raw}' if record.a_raw else '', wave, record.extra,
            self._row_check(record),
        )

    def _row_tag(self, record):
        """按帧结构、字段异常和周期触发为记录选取醒目标记。"""
        if not record.valid:
            return 'malformed'
        if record.issues or record.timestamp is None:
            return 'issue'
        return 'trigger' if record.is_trigger else ''

    def _is_abnormal(self, record):
        """判断记录是否有结构、字段或时间戳问题。"""
        return not record.valid or bool(record.issues) or record.timestamp is None

    def _row_check(self, record):
        """返回记录级别的简短核对状态。"""
        if not record.valid:
            return '帧结构异常'
        if record.issues:
            return f'字段异常 {len(record.issues)} 项'
        return '正常' if record.timestamp is not None else '缺时间戳'

    def _select_record(self, _event=None):
        """根据表格行选择更新上方完整探头矩阵。"""
        selected = self.tree.selection()
        if not selected:
            return
        record = self.record_by_line.get(int(selected[0]))
        if record is not None:
            self._show_snapshot(record)

    def _export_csv(self):
        """将全部已解析 USS 帧导出为带 UTF-8 BOM 的 CSV 文件。"""
        if self.parsed is None or not self.records:
            return
        default_name = Path(self.parsed.source_name or 'USS日志').stem + '_解析.csv'
        path = filedialog.asksaveasfilename(
            parent=self, title='导出 USS 解析 CSV', defaultextension='.csv',
            initialfile=default_name, filetypes=(('CSV 文件', '*.csv'),),
        )
        if not path:
            return
        try:
            write_export(path, record_csv_text(self.records), self.protected_repo())
        except (OSError, ValueError) as exc:
            messagebox.showerror('CSV 导出失败', str(exc), parent=self)
            return
        messagebox.showinfo('CSV 已导出', f'已导出 {len(self.records)} 条 USS 帧。', parent=self)

    @staticmethod
    def _enum_name(names, code):
        """读取协议中有明确定义的枚举文字，未知编码保留为空。"""
        if code is None or not 0 <= code < len(names):
            return ''
        return names[code]
