# -*- coding: utf-8 -*-
"""动态侧边工程台（右侧协同画布）；聚合概览、回灌队列、波形诊断与标定/A2L；AI协作草稿，责任工程师待确认。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: qt_ui/bench_panel.py
from __future__ import annotations

from datetime import datetime
import os
from pathlib import Path
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QDialog,
    QFileSystemModel,
    QProgressBar,
    QTreeView,
    QSplitter,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QScrollArea,
    QStackedWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .theme import get_palette, svg_icon
from .vehicle_canvas import VehicleSensorCanvas

_TAB_KEYS = (
    ('overview', '概览'),
    ('replay', '回灌队列'),
    ('calibration', '标定与 A2L'),
)

_VEHICLE_REFERENCES = (
    'EXAMPLE_MODEL_A（参考拓扑）',
    'EXAMPLE_MODEL_B（参考拓扑）',
    'EXAMPLE_MODEL_D（参考拓扑）',
    'EXAMPLE_MODEL_E（参考拓扑）',
    'EXAMPLE_MODEL_C（参考拓扑）',
    'EXAMPLE_MODEL（待满载复核）',
)


class SideBenchPanel(QWidget):
    """可拖宽、可折叠、可最大化的侧边工程台，支持与左侧 AI 助手双向联动。"""

    ask_ai_requested = Signal(str)
    refresh_diagnose_requested = Signal()
    maximize_toggled = Signal()
    collapse_requested = Signal()
    start_job_requested = Signal()
    cancel_job_requested = Signal(str)
    replay_settings_changed = Signal(dict)
    open_tool_requested = Signal(str)
    open_debug_cockpit_requested = Signal(str)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 __init__。
    def __init__(self, parent=None, theme_mode: str = 'light'):
        """构建工程台头部、四视图堆栈与底部可折叠日志抽屉。"""
        super().__init__(parent)
        self.setObjectName('PaneContainer')
        self._theme_mode = theme_mode
        self._last_report: dict | None = None
        self._last_output_dir: Path | None = None
        self._asc_files: list[Path] = []
        self._folder_scan = None
        from output_options import DEFAULT
        self._public_export_options = {0: ['trace'], 1: list(DEFAULT)}
        self._public_job_traces = []
        self._public_kpi_result = None
        self._maintainer_job_output = ''
        self._maintainer_displayed_job_id = ''
        self._public_job_log_tail = ''
        self._public_kpi_settings = {'kpi_coverage': False}

        self._build_ui()
        self.set_theme(theme_mode)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _build_ui。
    def _build_ui(self) -> None:
        """装配分段导航头、四个业务视图和底部折叠终端抽屉。"""
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        header = QWidget()
        header.setObjectName('PaneHeader')
        header.setFixedHeight(42)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(12, 0, 10, 0)
        hl.setSpacing(8)

        seg_bar = QFrame()
        seg_bar.setObjectName('SegmentBar')
        seg_layout = QHBoxLayout(seg_bar)
        seg_layout.setContentsMargins(2, 2, 2, 2)
        seg_layout.setSpacing(2)

        self._tab_group = QButtonGroup(self)
        self._tab_group.setExclusive(True)
        self._tab_buttons: dict[str, QPushButton] = {}
        for index, (key, title) in enumerate(_TAB_KEYS):
            btn = QPushButton(title)
            btn.setObjectName('SegmentButton')
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            if index == 0:
                btn.setChecked(True)
            btn.clicked.connect(lambda _checked=False, k=key: self.select_tab(k))
            self._tab_group.addButton(btn, index)
            self._tab_buttons[key] = btn
            seg_layout.addWidget(btn)
        hl.addWidget(seg_bar)
        hl.addStretch(1)

        self._ask_ai_btn = QPushButton('问 AI')
        self._ask_ai_btn.setObjectName('GhostButton')
        self._ask_ai_btn.setToolTip('将当前工程台上下文带入左侧 AI 输入框')
        self._ask_ai_btn.clicked.connect(self._handoff_current_context)
        hl.addWidget(self._ask_ai_btn)

        self._term_btn = QPushButton('')
        self._term_btn.setObjectName('GhostButton')
        self._term_btn.setCheckable(True)
        self._term_btn.setFixedWidth(30)
        self._term_btn.setToolTip('展开/收起底部运行日志抽屉')
        self._term_btn.clicked.connect(self._toggle_terminal)
        hl.addWidget(self._term_btn)

        self._max_btn = QPushButton('')
        self._max_btn.setObjectName('GhostButton')
        self._max_btn.setFixedWidth(30)
        self._max_btn.setToolTip('最大化 / 还原侧边工程台')
        self._max_btn.clicked.connect(self.maximize_toggled.emit)
        hl.addWidget(self._max_btn)

        self._close_btn = QPushButton('')
        self._close_btn.setObjectName('GhostButton')
        self._close_btn.setFixedWidth(30)
        self._close_btn.setToolTip('收起侧边工程台，进入纯 AI 专注模式')
        self._close_btn.clicked.connect(self.collapse_requested.emit)
        hl.addWidget(self._close_btn)
        root.addWidget(header)

        self._stack = QStackedWidget()
        self._stack.addWidget(self._build_overview_page())
        self._stack.addWidget(self._build_replay_page())
        self._stack.addWidget(self._build_calibration_page())
        root.addWidget(self._stack, 1)

        self._terminal_drawer = QFrame()
        self._terminal_drawer.setObjectName('TerminalDrawer')
        self._terminal_drawer.setFixedHeight(155)
        self._terminal_drawer.setVisible(False)
        tl = QVBoxLayout(self._terminal_drawer)
        tl.setContentsMargins(10, 6, 10, 8)
        tl.setSpacing(4)
        t_head = QHBoxLayout()
        t_title = QLabel('运行日志 / 诊断输出')
        t_title.setObjectName('SecondaryLabel')
        t_head.addWidget(t_title)
        t_head.addStretch(1)
        clear_btn = QPushButton('清空')
        clear_btn.setObjectName('GhostButton')
        clear_btn.clicked.connect(lambda: self._terminal_view.clear())
        t_head.addWidget(clear_btn)
        tl.addLayout(t_head)

        self._terminal_view = QPlainTextEdit()
        self._terminal_view.setMaximumBlockCount(2000)
        self._terminal_view.setObjectName('TerminalView')
        self._terminal_view.setReadOnly(True)
        tl.addWidget(self._terminal_view)
        root.addWidget(self._terminal_drawer)

    # 阙华庭（Quehuating）维护核对点，关联实现 _build_overview_page。
    def _build_overview_page(self) -> QWidget:
        """构建工程概览页：真实健康指标卡 + 2D 12探头画布 + 最近产物列表。"""
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        public_layout = QVBoxLayout(body)
        public_layout.setContentsMargins(16, 14, 16, 16)
        public_layout.setSpacing(12)

        public_cards_row = QHBoxLayout()
        public_cards_row.setSpacing(10)
        self._card_repo, self._val_repo, self._sub_repo = self._make_metric_card('当前工程', '检测中…', '正在读取工作区')
        self._card_host, self._val_host, self._sub_host = self._make_metric_card('宿主与依赖', '检测中…', 'Python / GCC / DLL')
        self._card_art, self._val_art, self._sub_art = self._make_metric_card('Debug 编译产物', '检测中…', 'ELF / MAP / HEX')
        public_cards_row.addWidget(self._card_repo, 1)
        public_cards_row.addWidget(self._card_host, 1)
        public_cards_row.addWidget(self._card_art, 1)
        public_layout.addLayout(public_cards_row)

        veh_card = QFrame()
        veh_card.setObjectName('Card')
        vl = QVBoxLayout(veh_card)
        vl.setContentsMargins(14, 12, 14, 12)
        vl.setSpacing(8)
        v_head = QHBoxLayout()
        v_title = QLabel('多车型超声波拓扑视图')
        v_title.setObjectName('SectionTitle')
        v_head.addWidget(v_title)
        v_head.addStretch(1)
        self._vehicle_combo = QComboBox()
        self._vehicle_combo.addItems(list(_VEHICLE_REFERENCES))
        self._vehicle_combo.currentTextChanged.connect(self._on_vehicle_changed)
        v_head.addWidget(self._vehicle_combo)
        self._refresh_btn = QPushButton('刷新诊断')
        self._refresh_btn.setObjectName('GhostButton')
        self._refresh_btn.clicked.connect(self.refresh_diagnose_requested.emit)
        v_head.addWidget(self._refresh_btn)
        vl.addLayout(v_head)

        self._vehicle_canvas = VehicleSensorCanvas(theme_mode=self._theme_mode)
        self._vehicle_canvas.sensor_clicked.connect(self._on_sensor_clicked)
        vl.addWidget(self._vehicle_canvas)

        self._sensor_note = QLabel('提示：点击任意探头可将通道上下文带入左侧 AI 进行阈值/过滤排查。')
        self._sensor_note.setObjectName('MutedLabel')
        vl.addWidget(self._sensor_note)
        public_layout.addWidget(veh_card)

        res_card = QFrame()
        res_card.setObjectName('Card')
        rl = QVBoxLayout(res_card)
        rl.setContentsMargins(14, 12, 14, 12)
        rl.setSpacing(8)
        r_head = QHBoxLayout()
        r_title = QLabel('最近回灌与诊断产物')
        r_title.setObjectName('SectionTitle')
        r_head.addWidget(r_title)
        r_head.addStretch(1)
        open_dir_btn = QPushButton('打开结果目录')
        open_dir_btn.setObjectName('GhostButton')
        open_dir_btn.clicked.connect(self._open_output_dir)
        r_head.addWidget(open_dir_btn)
        rl.addLayout(r_head)

        self._results_tree = QTreeWidget()
        self._results_tree.setHeaderLabels(['文件', '大小', '位置'])
        self._results_tree.setRootIsDecorated(False)
        self._results_tree.setAlternatingRowColors(True)
        self._results_tree.setMinimumHeight(180)
        self._results_tree.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._results_tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self._results_tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self._results_tree.header().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self._results_tree.itemDoubleClicked.connect(self._on_result_activated)
        rl.addWidget(self._results_tree)
        public_layout.addWidget(res_card, 1)
        scroll.setWidget(body)
        return scroll

    # 来源比对定位到 _build_replay_page，项目维护署名为阙华庭（Quehuating）。
    def _build_replay_page(self) -> QWidget:
        """新Qt内完整选择回灌输入和输出，展示真实进度及可打开的结果。"""
        public_page = QWidget()
        public_layout = QVBoxLayout(public_page)
        public_layout.setContentsMargins(16, 14, 16, 16)
        public_card = QFrame()
        public_card.setObjectName('Card')
        public_body = QVBoxLayout(public_card)
        public_body.setContentsMargins(14, 12, 14, 12)
        public_head = QHBoxLayout()
        public_title = QLabel('离线回灌任务队列')
        public_title.setObjectName('SectionTitle')
        public_head.addWidget(public_title)
        public_head.addStretch(1)
        self._mode_combo = QComboBox()
        self._mode_combo.addItems(['离线回灌（生成诊断记录）', '仿真 / NewLog 批量导出', '直接统计 Log KPI'])
        self._mode_combo.currentIndexChanged.connect(self._replay_mode_changed)
        public_head.addWidget(self._mode_combo)
        public_body.addLayout(public_head)
        public_dbc_row = QHBoxLayout()
        self._dbc_label = QLabel('当前 DBC 未配置')
        self._dbc_label.setObjectName('MutedLabel')
        self._dbc_label.setWordWrap(True)
        public_dbc_row.addWidget(self._dbc_label, 1)
        self._public_choose_dbc = QPushButton('选择 DBC…')
        self._public_choose_dbc.clicked.connect(self._select_replay_dbc)
        public_dbc_row.addWidget(self._public_choose_dbc)
        public_body.addLayout(public_dbc_row)
        public_outputs_row = QHBoxLayout()
        self._public_export_summary = QLabel('输出交互诊断记录')
        self._public_export_summary.setWordWrap(True)
        public_outputs_row.addWidget(self._public_export_summary, 1)
        self._public_export_options_button = QPushButton('导出选项…')
        self._public_export_options_button.clicked.connect(self._choose_replay_outputs)
        public_outputs_row.addWidget(self._public_export_options_button)
        self._public_kpi_options_button = QPushButton('KPI 选项…')
        self._public_kpi_options_button.clicked.connect(self._choose_kpi_options)
        public_outputs_row.addWidget(self._public_kpi_options_button)
        public_body.addLayout(public_outputs_row)
        public_actions = QHBoxLayout()
        public_add_file = QPushButton('添加 ASC 文件')
        public_add_file.clicked.connect(self._add_asc_files)
        public_add_directory = QPushButton('添加目录')
        public_add_directory.clicked.connect(self._add_asc_folder)
        public_clear = QPushButton('清空')
        public_clear.setObjectName('GhostButton')
        public_clear.clicked.connect(self._clear_asc_queue)
        public_actions.addWidget(public_add_file)
        public_actions.addWidget(public_add_directory)
        public_actions.addWidget(public_clear)
        public_actions.addStretch(1)
        public_ask = QPushButton('发给 AI 预检')
        public_ask.clicked.connect(self._ask_ai_about_queue)
        public_actions.addWidget(public_ask)
        public_body.addLayout(public_actions)
        self._asc_list = QListWidget()
        self._asc_list.setAlternatingRowColors(True)
        self._public_replay_splitter = QSplitter(Qt.Orientation.Vertical)
        self._public_replay_splitter.addWidget(self._asc_list)
        self._public_job_results = QTreeView()
        self._public_job_results.setAlternatingRowColors(True)
        self._public_job_results_model = QFileSystemModel(self)
        self._public_job_results_model.setReadOnly(True)
        self._public_job_results.setModel(self._public_job_results_model)
        self._public_job_results.doubleClicked.connect(self._job_result_activated)
        self._public_job_results.setColumnWidth(0, 280)
        self._public_job_results.setVisible(False)
        self._public_replay_splitter.addWidget(self._public_job_results)
        public_body.addWidget(self._public_replay_splitter, 1)
        self._public_job_progress = QProgressBar()
        self._public_job_progress.setVisible(False)
        public_body.addWidget(self._public_job_progress)
        self._public_job_detail = QLabel()
        self._public_job_detail.setWordWrap(True)
        public_body.addWidget(self._public_job_detail)
        self._public_replay_log = QPlainTextEdit()
        self._public_replay_log.setReadOnly(True)
        self._public_replay_log.setMaximumBlockCount(500)
        self._public_replay_log.setMaximumHeight(130)
        self._public_replay_log.setVisible(False)
        public_body.addWidget(self._public_replay_log)
        public_results_row = QHBoxLayout()
        self._public_view_job_trace = QPushButton('查看波形与变量')
        self._public_view_job_trace.setEnabled(False)
        self._public_view_job_trace.clicked.connect(self._open_job_trace)
        public_results_row.addWidget(self._public_view_job_trace)
        self._public_view_kpi = QPushButton('查看 KPI 结果')
        self._public_view_kpi.setEnabled(False)
        self._public_view_kpi.clicked.connect(self._public_open_kpi_results)
        public_results_row.addWidget(self._public_view_kpi)
        self._public_open_job_folder = QPushButton('打开本任务结果目录')
        self._public_open_job_folder.setEnabled(False)
        self._public_open_job_folder.clicked.connect(self._open_job_output)
        public_results_row.addWidget(self._public_open_job_folder)
        public_results_row.addStretch(1)
        public_body.addLayout(public_results_row)
        public_footer = QHBoxLayout()
        self._job_status = QLabel('选择日志后开始执行，完成后查看诊断记录或导出文件')
        self._job_status.setObjectName('MutedLabel')
        self._job_status.setWordWrap(True)
        public_footer.addWidget(self._job_status, 1)
        self._public_cancel_job = QPushButton('停止任务')
        self._public_cancel_job.setEnabled(False)
        self._public_cancel_job.clicked.connect(lambda: self.cancel_job_requested.emit(self._maintainer_displayed_job_id))
        public_footer.addWidget(self._public_cancel_job)
        self._public_start_job = QPushButton('开始执行')
        self._public_start_job.setObjectName('PrimaryButton')
        self._public_start_job.clicked.connect(self.start_job_requested.emit)
        public_footer.addWidget(self._public_start_job)
        public_body.addLayout(public_footer)
        public_layout.addWidget(public_card, 1)
        return public_page

    # 来源比对定位到 _build_calibration_page，项目维护署名为阙华庭（Quehuating）。
    def _build_calibration_page(self) -> QWidget:
        """构建标定、A2L 与实车工具聚合视图。"""
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(16, 14, 16, 16)
        layout.setSpacing(12)

        a2l_card = QFrame()
        a2l_card.setObjectName('Card')
        al = QVBoxLayout(a2l_card)
        al.setContentsMargins(14, 12, 14, 12)
        al.setSpacing(6)
        a_title = QLabel('Debug 产物与 A2L 就绪检查')
        a_title.setObjectName('SectionTitle')
        al.addWidget(a_title)
        self._a2l_detail = QLabel('正在读取当前工程 ELF / MAP / HEX 文件状态…')
        self._a2l_detail.setObjectName('SecondaryLabel')
        self._a2l_detail.setWordWrap(True)
        al.addWidget(self._a2l_detail)
        layout.addWidget(a2l_card)

        grid = QGridLayout()
        grid.setSpacing(10)
        tools = [
            ('生成 A2L（19 / 30 / 32 池）', '核对 ELF/MAP/HEX 符号与装载地址；完整 32 池缺项自动阻断'),
            ('板载只读录制 / 回灌', '19 池 ASC + 32 项原始 JSONL，不含烧录或控制报文发送'),
            ('Zone 区域编辑', '车身与 12 探头安装几何、盲区线预览与草稿导出'),
            ('SDW 计算与日志解析', '两点几何距离、探头距离提取与 USS Log 结构化解析'),
        ]
        for idx, (name, desc) in enumerate(tools):
            box = QFrame()
            box.setObjectName('Card')
            bl = QVBoxLayout(box)
            bl.setContentsMargins(14, 12, 14, 12)
            bl.setSpacing(4)
            lbl = QLabel(name)
            lbl.setObjectName('SectionTitle')
            sub = QLabel(desc)
            sub.setObjectName('MutedLabel')
            sub.setWordWrap(True)
            bl.addWidget(lbl)
            bl.addWidget(sub)
            ask = QPushButton('打开工具 →')
            ask.setObjectName('GhostButton')
            operation = ('a2l', 'capture', 'zone', 'sdw')[idx]
            ask.clicked.connect(lambda checked=False, key=operation: self.open_tool_requested.emit(key))
            bl.addWidget(ask, 0, Qt.AlignmentFlag.AlignLeft)
            grid.addWidget(box, idx // 2, idx % 2)
        layout.addLayout(grid)
        layout.addStretch(1)
        return page

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _make_metric_card。
    def _make_metric_card(self, title: str, value: str, sub: str) -> tuple[QFrame, QLabel, QLabel]:
        """创建统一留白与层级结构的指标卡片。"""
        card = QFrame()
        card.setObjectName('Card')
        cl = QVBoxLayout(card)
        cl.setContentsMargins(14, 11, 14, 11)
        cl.setSpacing(3)
        t_lbl = QLabel(title)
        t_lbl.setObjectName('MutedLabel')
        v_lbl = QLabel(value)
        v_lbl.setObjectName('MetricValue')
        s_lbl = QLabel(sub)
        s_lbl.setObjectName('MutedLabel')
        s_lbl.setWordWrap(True)
        cl.addWidget(t_lbl)
        cl.addWidget(v_lbl)
        cl.addWidget(s_lbl)
        return card, v_lbl, s_lbl

    # 来源比对定位到 set_theme，项目维护署名为阙华庭（Quehuating）。
    def set_theme(self, mode: str) -> None:
        """更新侧边工程台矢量图标与 2D 车辆画布主题。"""
        self._theme_mode = mode
        p = get_palette(mode)
        self._ask_ai_btn.setIcon(svg_icon('sparkles', p.accent, 14))
        self._term_btn.setIcon(svg_icon('terminal', p.text_secondary, 15))
        self._max_btn.setIcon(svg_icon('maximize', p.text_secondary, 14))
        self._close_btn.setIcon(svg_icon('close', p.text_secondary, 15))
        self._refresh_btn.setIcon(svg_icon('refresh', p.text_secondary, 14))
        self._vehicle_canvas.set_theme(mode)

    # 来源比对定位到 select_tab，项目维护署名为阙华庭（Quehuating）。
    def select_tab(self, key: str) -> None:
        """按业务键名切换侧边工程台子视图并同步分段高亮。"""
        if key == 'waveform':
            self.open_debug_cockpit_requested.emit('')
            return
        for index, (tab_key, _title) in enumerate(_TAB_KEYS):
            if tab_key == key:
                self._stack.setCurrentIndex(index)
                self._tab_buttons[tab_key].setChecked(True)
                return

    # 阙华庭（Quehuating）维护核对点，关联实现 current_tab_key。
    def current_tab_key(self) -> str:
        """返回当前激活子视图的键名。"""
        return _TAB_KEYS[self._stack.currentIndex()][0]

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 apply_diagnosis。
    def apply_diagnosis(self, report: dict, settings: dict) -> None:
        """将真实 project_context.diagnose 报告渲染到指标卡、A2L 面板与产物列表。"""
        self._last_report = report
        repo = Path(report.get('repo', ''))
        self._val_repo.setText(repo.name or str(repo))
        self._sub_repo.setText(str(repo))

        deps = report.get('dependencies', {})
        ok_deps = sum(1 for item in deps.values() if item.get('available') and item.get('compatible'))
        host_ready = bool(report.get('host_ready'))
        self._val_host.setText('宿主就绪' if host_ready else '待同步/通用项目')
        blockers = report.get('host_blockers') or []
        host_sub = f"Python {report.get('python_version', '?')} · 核心依赖 {ok_deps}/{len(deps)}"
        if blockers:
            host_sub += f' · {blockers[0][:36]}'
        self._sub_host.setText(host_sub)

        artifacts = report.get('artifacts', {})
        found = [k.upper() for k, item in artifacts.items() if item.get('exists')]
        self._val_art.setText(f'{len(found)}/{len(artifacts)} 已检出')
        self._sub_art.setText('、'.join(found) if found else '当前目录未发现 Debug ELF/MAP/HEX')

        lines = []
        for kind, item in artifacts.items():
            status = '存在' if item.get('exists') else '缺失'
            size = f"（{item['size'] / 1024:.1f} KB）" if item.get('size') else ''
            lines.append(f"{kind.upper()}：{status}{size} — {item.get('path', '')}")
        self._a2l_detail.setText('\n'.join(lines) if lines else '无产物记录')

        dbc = str(settings.get('dbc', '') or '').strip()
        self._dbc_label.setText(f'当前 DBC：{dbc}' if dbc else '当前 DBC：未显式配置（使用工程绑定版本）')
        out_dir = Path(settings.get('output', '') or (Path(report.get('state', '.')) / 'results'))
        self._last_output_dir = out_dir
        self._refresh_results_list(out_dir)

    # 阙华庭（Quehuating）维护核对点，关联实现 _refresh_results_list。
    def _refresh_results_list(self, output_dir: Path) -> None:
        """后台扫描最近产物，逐文件取消检查并只保留25项。"""
        import heapq
        from .workers import TaskWorker
        previous = getattr(self, '_result_scan', None)
        if previous is not None:
            previous.request_stop()
        root = Path(output_dir)
        # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 scan。
        def scan():
            """在工作线程遍历产物目录，限制内存并允许协作取消。"""
            newest = []
            for directory, folders, files in os.walk(root):
                if worker.stopped.is_set():
                    return []
                for name in files:
                    if worker.stopped.is_set():
                        return []
                    path = Path(directory) / name
                    if path.suffix.lower() not in {'.sqlite3', '.asc', '.json', '.xlsx', '.csv', '.log'}:
                        continue
                    try:
                        info = path.stat()
                    except OSError:
                        continue
                    row = (info.st_mtime_ns, str(path), info.st_size)
                    if len(newest) < 25:
                        heapq.heappush(newest, row)
                    else:
                        heapq.heappushpop(newest, row)
            return sorted(newest, reverse=True)
        worker = TaskWorker(scan)
        self._result_scan = worker
        worker.succeeded.connect(self._apply_result_scan)
        worker.finished.connect(self._result_scan_finished)
        worker.start()

    # 阙华庭（Quehuating）维护核对点，关联实现 _apply_result_scan。
    def _apply_result_scan(self, rows) -> None:
        """仅当前扫描能更新产物列表，旧工程结果自动失效。"""
        if self.sender() is not getattr(self, '_result_scan', None):
            return
        self._results_tree.clear()
        for stamp, raw, size in rows:
            path = Path(raw)
            item = QTreeWidgetItem([path.name, f'{size / 1024:.1f} KB', raw])
            item.setData(0, Qt.ItemDataRole.UserRole, raw)
            self._results_tree.addTopLevelItem(item)

    # 阙华庭（Quehuating）维护核对点，关联实现 _result_scan_finished。
    def _result_scan_finished(self) -> None:
        """后台扫描完成后释放当前任务引用。"""
        if self.sender() is getattr(self, '_result_scan', None):
            self._result_scan = None

    # 阙华庭（Quehuating）维护核对点，关联实现 _on_vehicle_changed。
    def _on_vehicle_changed(self, text: str) -> None:
        """切换 2D 拓扑参考车型标签，明确注明静态参考边界。"""
        self._vehicle_canvas.set_vehicle_context(text, '静态拓扑示意 · 未载入实车回放记录')

    # 阙华庭（Quehuating）维护核对点，关联实现 _on_sensor_clicked。
    def _on_sensor_clicked(self, code: str, label: str) -> None:
        """点击 2D 画布探头时提示当前通道并方便一键发给 AI。"""
        self._sensor_note.setText(f'已选中通道：{code}（{label}）—— 点击右上角“问 AI”可带入该通道排查。')

    # 阙华庭（Quehuating）维护核对点，关联实现 _on_result_activated。
    def _on_result_activated(self, item: QTreeWidgetItem, _column: int) -> None:
        """双击产物时：SQLite 诊断记录载入波形页，其他文件交给系统默认打开。"""
        raw = item.data(0, Qt.ItemDataRole.UserRole)
        if not raw:
            return
        path = Path(raw)
        if path.suffix.lower() == '.sqlite3':
            self.load_trace_file(path)
        elif path.is_file() and hasattr(os, 'startfile'):
            try:
                os.startfile(str(path))
            except OSError as exc:
                self.append_log(f'[结果] 打开文件失败：{exc}')

    # 来源比对定位到 _pick_trace_file，项目维护署名为阙华庭（Quehuating）。
    def _pick_trace_file(self) -> None:
        """选择本机 SQLite 交互诊断记录并读取真实元数据。"""
        start = str(self._last_output_dir) if self._last_output_dir and self._last_output_dir.is_dir() else ''
        selected, _ = QFileDialog.getOpenFileName(self, '选择交互诊断记录', start, 'SQLite 诊断记录 (*.sqlite3)')
        if selected:
            self.load_trace_file(Path(selected))

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 load_trace_file。
    def load_trace_file(self, path: Path) -> None:
        """统一交给异步调试记录工作台读取，保留此处文件摘要。"""
        self.open_debug_cockpit_requested.emit(str(path))

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 set_job_status。
    def set_job_status(self, result) -> None:
        """从任务快照展示真实运行状态、耗时、日志及当前任务的结果目录。"""
        public_state = result.get('state', '')
        public_busy = result.get('busy', public_state in ('queued', 'starting', 'running', 'finishing', 'cancelling'))
        public_states = {'queued': '等待启动', 'starting': '正在准备', 'running': '正在执行',
                      'finishing': '正在整理结果', 'completed': '已完成', 'failed': '执行失败',
                      'cancelling': '正在停止', 'cancelled': '已停止'}
        public_text = public_states.get(public_state, public_state)
        if result.get('elapsed_seconds') is not None:
            public_text += f" · 已用 {float(result['elapsed_seconds']):.1f} 秒"
        if result.get('error'):
            public_text += ' · ' + str(result['error'])
        self._job_status.setText(public_text)
        public_job_id = result.get('job_id', '')
        if public_job_id != self._maintainer_displayed_job_id:
            self._maintainer_job_output = ''
            self._public_job_traces = []
            self._public_kpi_result = None
            self._public_job_results.setVisible(False)
        self._maintainer_displayed_job_id = public_job_id
        self._public_start_job.setEnabled(not public_busy)
        self._public_cancel_job.setEnabled(public_busy and public_state != 'cancelling')
        self._mode_combo.setEnabled(not public_busy)
        self._public_choose_dbc.setEnabled(not public_busy)
        self._public_kpi_options_button.setEnabled(not public_busy)
        self._public_export_options_button.setEnabled(not public_busy and self._mode_combo.currentIndex() != 2)
        self._public_job_progress.setVisible(public_busy)
        self._public_job_progress.setRange(0, 0 if public_busy else 1)
        public_progress = result.get('progress') or {}
        public_detail = ''
        if public_progress:
            public_detail = f"正在处理第 {public_progress['case']} / {public_progress['total']} 个文件\n{public_progress['source']}"
        elif public_busy:
            public_detail = '正在校验输入或执行宿主，请查看下方运行日志'
        public_batch = result.get('batch_result') or {}
        if not public_busy and public_batch:
            public_detail = f"选中 {public_batch.get('selected', 0)} 个文件，失败 {public_batch.get('failed', 0)}，未执行 {public_batch.get('unprocessed', 0)}"
        self._public_job_detail.setText(public_detail)
        public_tail = result.get('log_tail', '')
        if public_tail != self._public_job_log_tail:
            self._public_job_log_tail = public_tail
            self._public_replay_log.setPlainText(public_tail[-16000:])
            self._public_replay_log.setVisible(bool(public_tail))
            self._public_replay_log.verticalScrollBar().setValue(self._public_replay_log.verticalScrollBar().maximum())
        public_output = str(result.get('output') or '')
        if public_output and public_output != self._maintainer_job_output and Path(public_output).is_dir():
            self._maintainer_job_output = public_output
            self._public_job_results.setRootIndex(self._public_job_results_model.setRootPath(public_output))
            self._public_job_results.setVisible(True)
        self._public_open_job_folder.setEnabled(bool(self._maintainer_job_output))
        self._public_job_traces = list(result.get('trace_files') or [])
        self._public_view_job_trace.setEnabled(bool(self._public_job_traces))
        public_kpi = Path(public_output) / 'batch_kpi_summary.json' if public_output else None
        self._public_kpi_result = public_kpi if public_state == 'completed' and public_kpi and public_kpi.is_file() else None
        self._public_view_kpi.setEnabled(self._public_kpi_result is not None)

    def _public_open_kpi_results(self):
        '查看当前任务实际生成的 KPI 汇总与逐日志记录。'
        if self._public_kpi_result is None:
            return
        from .kpi_results import KpiResultsDialog
        public_dialog = KpiResultsDialog(self._public_kpi_result, self)
        public_dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        public_dialog.open()

    # 阙华庭（Quehuating）维护核对点，关联实现 add_asc_files。
    def add_asc_files(self, files) -> None:
        """手动和AI共用队列追加入口，拒绝非ASC或不存在的输入。"""
        if not isinstance(files, list) or not all(isinstance(value, str) for value in files):
            raise ValueError('文件列表必须为字符串数组')
        paths = [Path(value).resolve() for value in files]
        if any(not path.is_file() or path.suffix.lower() != '.asc' for path in paths):
            raise ValueError('请选择有效ASC文件')
        for path in paths:
            if path not in self._asc_files:
                self._asc_files.append(path)
                self._asc_list.addItem(QListWidgetItem(f'{path.name}  —  {path.parent}'))

    # 阙华庭（Quehuating）维护核对点，关联实现 _add_asc_files。
    def _add_asc_files(self) -> None:
        """向回灌队列添加单个或多个 ASC 文件。"""
        paths, _ = QFileDialog.getOpenFileNames(self, '选择 ASC 日志', '', 'CAN ASC 日志 (*.asc);;所有文件 (*.*)')
        self.add_asc_files(paths)

    # 阙华庭（Quehuating）维护核对点，关联实现 _add_asc_folder。
    def _add_asc_folder(self) -> None:
        """扫描所选目录下全部 ASC 日志并加入队列。"""
        folder = QFileDialog.getExistingDirectory(self, '选择包含 ASC 的目录')
        if not folder:
            return
        from .workers import TaskWorker
        if self._folder_scan is not None:
            self._folder_scan.request_stop()
        # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 scan。
        def scan():
            """在后台遍历目录并响应取消，界面只接收已排好序的路径。"""
            paths = []
            for path in Path(folder).rglob('*.[aA][sS][cC]'):
                if worker.stopped.is_set():
                    break
                if path.is_file():
                    paths.append(path)
            return sorted(paths)
        worker = TaskWorker(scan)
        self._folder_scan = worker
        worker.succeeded.connect(self._folder_loaded)
        worker.failed.connect(self.append_log)
        worker.finished.connect(self._folder_finished)
        worker.start()

    # 阙华庭（Quehuating）维护核对点，关联实现 _folder_loaded。
    def _folder_loaded(self, paths):
        """成批追加新条目，避免对大队列反复线性查重。"""
        if self.sender() is self._folder_scan:
            seen = set(self._asc_files)
            fresh = [path for path in paths if path not in seen]
            self._asc_files.extend(fresh)
            self._asc_list.addItems([f'{path.name}  —  {path.parent}' for path in fresh])

    # 来源比对定位到 _folder_finished，项目维护署名为阙华庭（Quehuating）。
    def _folder_finished(self):
        """释放此次扫描，忽略先前目录的迟到回调。"""
        if self.sender() is self._folder_scan:
            self._folder_scan = None

    # 来源比对定位到 _clear_asc_queue，项目维护署名为阙华庭（Quehuating）。
    def _clear_asc_queue(self) -> None:
        """清空当前展示队列（不删除磁盘文件）。"""
        if self._folder_scan is not None:
            self._folder_scan.request_stop()
            self._folder_scan = None
        self._asc_files.clear()
        self._asc_list.clear()

    # 阙华庭（Quehuating）维护核对点，关联实现 _ask_ai_about_queue。
    def _ask_ai_about_queue(self) -> None:
        """将当前队列摘要发送到左侧 AI 输入框。"""
        if not self._asc_files:
            self.ask_ai_requested.emit('我准备执行离线 ASC 回灌，请列出开始前必须核对的 DBC、宿主 DLL 和模式检查项。')
            return
        sample = '、'.join(p.name for p in self._asc_files[:5])
        self.ask_ai_requested.emit(
            f'当前回灌队列包含 {len(self._asc_files)} 份 ASC（示例：{sample}），运行模式为「{self._mode_combo.currentText()}」，请协助核对前置条件。'
        )

    # 来源比对定位到 _open_output_dir，项目维护署名为阙华庭（Quehuating）。
    def _open_output_dir(self) -> None:
        """在系统资源管理器打开当前结果目录。"""
        if self._last_output_dir and self._last_output_dir.is_dir() and hasattr(os, 'startfile'):
            try:
                os.startfile(str(self._last_output_dir))
            except OSError as exc:
                self.append_log(f'[结果] 打开目录失败：{exc}')
        else:
            self.append_log('[结果] 结果目录尚未生成或不存在。')

    # 阙华庭（Quehuating）维护核对点，关联实现 _handoff_current_context。
    def _handoff_current_context(self) -> None:
        """根据当前工程台激活页，向左侧 AI 注入精准上下文。"""
        tab = self.current_tab_key()
        if tab == 'overview':
            repo = self._val_repo.text()
            host = self._val_host.text()
            self.ask_ai_requested.emit(f'当前工程为 {repo}，宿主状态为「{host}」。{self._sensor_note.text()}')
        elif tab == 'replay':
            self._ask_ai_about_queue()
        else:
            self.ask_ai_requested.emit(f'请核查当前 Debug 产物与 A2L 就绪情况：\n{self._a2l_detail.text()}')

    # 来源比对定位到 _toggle_terminal，项目维护署名为阙华庭（Quehuating）。
    def _toggle_terminal(self) -> None:
        """切换底部可折叠运行日志抽屉可见性。"""
        visible = self._term_btn.isChecked()
        self._terminal_drawer.setVisible(visible)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 append_log。
    def append_log(self, message: str) -> None:
        """向底部日志抽屉追加带时间戳的单行记录。"""
        stamp = datetime.now().strftime('%H:%M:%S')
        self._terminal_view.appendPlainText(f'[{stamp}] {message}')

    def replay_outputs(self):
        """返回当前模式的完整合法输出选择，诊断模式包含必要记录。"""
        from output_options import normalize
        public_mode = self._mode_combo.currentIndex()
        public_selected = list(self._public_export_options.get(public_mode, ['kpi']))
        if public_mode == 0 and 'trace' not in public_selected:
            public_selected.append('trace')
        return normalize(public_selected)

    def _update_export_summary(self, *public_args):
        """根据实际选择显示输出摘要。"""
        from output_options import OPTIONS
        if not hasattr(self, '_public_export_summary'):
            return
        public_mode = self._mode_combo.currentIndex()
        public_selected = self.replay_outputs()
        self._public_export_options_button.setEnabled(public_mode != 2)
        public_names = [OPTIONS[public_key][0] for public_key in public_selected]
        self._public_export_summary.setText('输出 ' + ('、'.join(public_names[:3]) if public_names else '运行摘要') +
                                         (f' 等 {len(public_names)} 项' if len(public_names) > 3 else ''))

    def _choose_replay_outputs(self):
        """以原引擎全部预设与文件定义配置回灌输出。"""
        from .dialogs import OutputOptionsDialog
        public_mode = self._mode_combo.currentIndex()
        public_dialog = OutputOptionsDialog(self.replay_outputs(), self, required=('trace',) if public_mode == 0 else ())
        if public_dialog.exec() == QDialog.DialogCode.Accepted:
            self._public_export_options[public_mode] = public_dialog.selected_outputs()
            self.replay_settings_changed.emit({'outputs': self.replay_outputs()})
            self._update_export_summary()

    def _select_replay_dbc(self):
        """就地选择当前回灌DBC，并交给主工作台保存。"""
        public_selected, _ = QFileDialog.getOpenFileName(self, '选择回灌 DBC', '', 'DBC (*.dbc)')
        if public_selected:
            self._dbc_label.setText('当前 DBC ' + public_selected)
            self.replay_settings_changed.emit({'dbc': public_selected})

    def _job_result_activated(self, public_index):
        """从本任务文件树直接查看记录或打开导出文件。"""
        public_path = Path(self._public_job_results_model.filePath(public_index))
        if public_path.suffix.lower() == '.sqlite3' and public_path.is_file():
            self.open_debug_cockpit_requested.emit(str(public_path))
        elif public_path.is_file() and public_path.suffix.lower() in ('.asc', '.json', '.xlsx', '.csv', '.log', '.a2l', '.svg', '.c', '.h'):
            try:
                os.startfile(str(public_path))
            except (OSError, AttributeError) as public_error:
                self._job_status.setText('打开产物失败 ' + str(public_error))

    def _open_job_trace(self):
        """单份诊断记录直接查看，多份记录在结果树中明确选择。"""
        public_current = self._public_job_results.currentIndex()
        public_selected = Path(self._public_job_results_model.filePath(public_current))
        if public_selected.is_file() and public_selected.suffix.lower() == '.sqlite3':
            self.open_debug_cockpit_requested.emit(str(public_selected))
        elif len(self._public_job_traces) == 1:
            self.open_debug_cockpit_requested.emit(self._public_job_traces[0])
        else:
            self._job_status.setText('本任务包含多份诊断记录，请在结果目录树中双击所需记录')

    def _open_job_output(self):
        """打开当前显示任务的产物根目录。"""
        if self._maintainer_job_output:
            try:
                os.startfile(self._maintainer_job_output)
            except (OSError, AttributeError) as public_error:
                self._job_status.setText('打开目录失败 ' + str(public_error))

    def _choose_kpi_options(self):
        '配置回灌 KPI 口径，覆盖确认只保留至下一次任务。'
        from .dialogs import KpiOptionsDialog
        public_dialog = KpiOptionsDialog(self._public_kpi_settings, self)
        if public_dialog.exec() == QDialog.DialogCode.Accepted:
            self._public_kpi_settings = public_dialog.values()
            self.replay_settings_changed.emit({
                public_key: public_value for public_key, public_value in self._public_kpi_settings.items()
                if public_key != 'kpi_coverage'
            })

    def apply_replay_settings(self, public_settings):
        """恢复当前运行模式、输出选择和DBC，参数与主工作台保持同步。"""
        from output_options import normalize, DEFAULT
        for public_key in ('kpi_config', 'kpi_system', 'kpi_road', 'kpi_obstacle', 'kpi_source'):
            if public_key in public_settings:
                self._public_kpi_settings[public_key] = public_settings[public_key]
        public_mode = {'debug': 0, 'batch': 1, 'newlog': 1, 'kpi_direct': 2}.get(public_settings.get('run_mode'), 0)
        self._mode_combo.blockSignals(True)
        self._mode_combo.setCurrentIndex(public_mode)
        self._mode_combo.blockSignals(False)
        if public_mode in (0, 1):
            self._public_export_options[public_mode] = normalize(public_settings.get('outputs', DEFAULT if public_mode == 1 else ['trace']))
        self._dbc_label.setText('当前 DBC ' + str(public_settings.get('dbc') or '使用工程绑定版本'))
        self._update_export_summary()

    def _replay_mode_changed(self, public_index):
        """用户切换运行模式时保存对应输出选择。"""
        self._update_export_summary()
        self.replay_settings_changed.emit({'run_mode': ('debug', 'batch', 'kpi_direct')[public_index],
                                          'outputs': self.replay_outputs()})
