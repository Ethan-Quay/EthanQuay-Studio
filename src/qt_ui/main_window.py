# -*- coding: utf-8 -*-
"""EthanQuay/ETHANQUAY/PublicTarget Studio PySide6 (Qt6) 主窗口与启动入口；AI协作草稿，责任工程师待确认。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: qt_ui/main_window.py
from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys
import traceback
from PySide6.QtCore import QSize, Qt, QThread, Signal, QTimer
from PySide6.QtGui import QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

_APPLICATION_DIR = (Path(sys.executable).resolve().parent / 'engine'
                    if getattr(sys, 'frozen', False) else Path(__file__).resolve().parent.parent)
_SUBPACKAGES = ('core', 'agent', 'replay', 'capture', 'analysis', 'a2l', 'tools_pages', 'build')


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 ensure_application_path。
def ensure_application_path() -> Path:
    """将 Studio application 子目录按既有优先级加入 sys.path，复用全部后端模块。"""
    for sub in _SUBPACKAGES:
        public_subdir = _APPLICATION_DIR / sub
        if public_subdir.is_dir() and str(public_subdir) not in sys.path:
            sys.path.insert(0, str(public_subdir))
    if str(_APPLICATION_DIR) not in sys.path:
        sys.path.append(str(_APPLICATION_DIR))
    return _APPLICATION_DIR


ensure_application_path()

import app_identity as ident
from project_context import diagnose, load_settings, normalize_settings, state_dir, workspace, write_json
from qt_ui.ai_panel import AiAssistantPanel
from qt_ui.bench_panel import SideBenchPanel
from qt_ui.debug_cockpit import DebugCockpitPage
from qt_ui.dialogs import CommandItem, CommandPaletteDialog, GovernancePage, SettingsAboutPage
from qt_ui.theme import build_stylesheet, get_palette, svg_icon
from qt_ui.workers import active_workers
from qt_ui.studio_bridge import QtStudioBridge
from studio_jobs import StudioJobs


# 来源比对定位到 _detect_git_branch，项目维护署名为阙华庭（Quehuating）。
def _detect_git_branch(repo_path: Path) -> str:
    """快速只读获取目录 Git 分支名；非 Git 仓库或无 git 命令时返回空字符串。"""
    try:
        public_result = subprocess.run(
            ['git', '-C', str(repo_path), 'branch', '--show-current'],
            capture_output=True,
            text=True,
            timeout=2,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        if public_result.returncode == 0:
            return public_result.stdout.strip()
    except Exception:
        pass
    return ''


class _DiagnoseWorker(QThread):
    """后台执行 project_context.diagnose，避免窗口启动或切换工程时阻塞界面。"""

    finished_report = Signal(dict, str)
    failed_report = Signal(str)

    # 阙华庭（Quehuating）维护核对点，关联实现 __init__。
    def __init__(self, repo: str | None):
        """记录待检测工程目录。"""
        super().__init__()
        self._repo = repo

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 run。
    def run(self) -> None:
        """调用真实工程诊断与 Git 分支读取，异常明确上报。"""
        try:
            report = diagnose(self._repo or None)
            branch = _detect_git_branch(Path(report.get('repo', '')))
            self.finished_report.emit(report, branch)
        except Exception as exc:
            self.failed_report.emit(str(exc))


class StudioMainWindow(QMainWindow):
    """Studio Qt6 产品级主外壳：46px 顶栏 + 54px 图标轨 + 左极简 AI / 右侧边工程台。"""

    # 阙华庭（Quehuating）维护核对点，关联实现 __init__。
    def __init__(self, theme_mode: str = 'light', auto_diagnose: bool = True):
        """初始化配置、界面骨架、双向信号联动与初始主题（默认浅色精致工业白）。"""
        super().__init__()
        self._theme_mode = theme_mode if theme_mode in ('light', 'dark') else 'light'
        self._tool_home = _APPLICATION_DIR
        self._product_root = workspace()
        self._settings, self._setting_warnings = load_settings(self._tool_home)
        self._diag_worker: _DiagnoseWorker | None = None
        self._active_diag_workers: list[_DiagnoseWorker] = []
        self._bench_maximized = False
        self._last_report: dict | None = None
        self._diag_pending = False
        self._closing = False
        self._close_ready = False
        self._jobs = StudioJobs()
        self._capture_panel = None
        self._public_embedded_tools = {}
        self._last_job_signature = None

        self.setWindowTitle(f'{ident.APP_NAME}')
        self._apply_adaptive_geometry()

        self._build_shell()
        self._wire_signals()
        self._jobs.start_guard = self._engine_start_guard
        self._debug_page._job_busy = lambda: self._jobs.busy() or bool(self._capture_panel and self._capture_panel.busy())
        self._qt_bridge = QtStudioBridge(self, self._jobs)
        self._ai_panel._registry_factory = self._qt_bridge.registry
        self._ai_panel._project_root_provider = lambda: self._settings.get('repo') or self._product_root
        self._jobs_timer = QTimer(self)
        self._jobs_timer.setInterval(250)
        self._jobs_timer.timeout.connect(self._update_engine_job)
        self._jobs_timer.start()
        self._close_timer = QTimer(self)
        self._close_timer.setInterval(50)
        self._close_timer.timeout.connect(self._check_close_ready)
        self._register_shortcuts()
        self.apply_theme(self._theme_mode)
        self._settings_page.load_settings(self._settings)
        self._bench_panel.apply_replay_settings(self._settings)
        self._update_project_pill(Path(self._settings.get('repo', str(self._product_root))), '')
        for warn in self._setting_warnings:
            self._bench_panel.append_log(f'[配置提示] {warn}')
        if auto_diagnose:
            self.refresh_diagnosis()

    # 阙华庭（Quehuating）维护核对点，关联实现 _apply_adaptive_geometry。
    def _apply_adaptive_geometry(self) -> None:
        """按当前主屏幕逻辑分辨率与 Windows DPI 缩放自适应主窗口尺寸，防止 125%/150% 缩放下超屏。"""
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            self.resize(1360, 840)
            self.setMinimumSize(960, 620)
            return
        avail = screen.availableGeometry()
        min_w = min(960, max(760, int(avail.width() * 0.72)))
        min_h = min(620, max(520, int(avail.height() * 0.72)))
        self.setMinimumSize(min_w, min_h)
        target_w = min(1440, max(min_w, int(avail.width() * 0.90)))
        target_h = min(880, max(min_h, int(avail.height() * 0.88)))
        self.resize(target_w, target_h)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _build_shell。
    def _build_shell(self) -> None:
        """搭建顶栏、左侧图标轨与核心堆栈工作区。"""
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        root.addWidget(self._build_top_bar())

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self._build_activity_rail())

        # AI会话与功能页分别固定在左右两侧，右侧工作台内部切换。
        self._main_stack = QStackedWidget()
        self._splitter = QSplitter(Qt.Orientation.Horizontal)
        self._splitter.setObjectName('AiWorkspaceSplitter')
        self._splitter.smaintainerdleWidth(3)
        self._splitter.setChildrenCollapsible(False)

        self._ai_panel = AiAssistantPanel(theme_mode=self._theme_mode)
        self._ai_panel.setMinimumWidth(300)
        self._bench_panel = SideBenchPanel(theme_mode=self._theme_mode)

        self._debug_page = DebugCockpitPage(self._tool_home, theme_mode=self._theme_mode)
        self._gov_page = GovernancePage(self._product_root)
        self._settings_page = SettingsAboutPage(self._tool_home)

        self._main_stack.addWidget(self._bench_panel)
        self._main_stack.addWidget(self._debug_page)
        self._main_stack.addWidget(self._gov_page)
        self._main_stack.addWidget(self._settings_page)
        self._main_stack.setMinimumWidth(560)
        self._splitter.addWidget(self._ai_panel)
        self._splitter.addWidget(self._main_stack)
        self._splitter.setStretchFactor(0, 0)
        self._splitter.setStretchFactor(1, 1)
        self._splitter.setSizes([410, 980])
        body.addWidget(self._splitter, 1)
        root.addLayout(body, 1)
        self.setCentralWidget(central)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _build_top_bar。
    def _build_top_bar(self) -> QWidget:
        """构建 46px 极简产品顶栏：品牌、工程切换胶囊、Ctrl+K 命令触发与三颗状态灯。"""
        bar = QWidget()
        bar.setObjectName('TopBar')
        bar.setFixedHeight(46)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(14, 0, 14, 0)
        layout.setSpacing(10)

        badge = QLabel('Z')
        badge.setObjectName('BrandBadge')
        badge.setFixedSize(26, 26)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(badge)

        title = QLabel(ident.APP_NAME)
        title.setObjectName('BrandTitle')
        title.setMaximumWidth(180)
        title.setToolTip(ident.APP_NAME)
        layout.addWidget(title)

        self._project_pill = QPushButton('载入工程中…')
        self._project_pill.setObjectName('ProjectPill')
        self._project_pill.setMaximumWidth(240)
        self._project_pill.setCursor(Qt.CursorShape.PointingHandCursor)
        self._project_pill.setToolTip('切换当前工程目录或刷新工程诊断')
        self._project_pill.clicked.connect(self._open_project_menu)
        layout.addWidget(self._project_pill)

        layout.addStretch(1)

        self._cmd_trigger = QPushButton('搜索命令    Ctrl+K')
        self._cmd_trigger.setObjectName('CommandTrigger')
        self._cmd_trigger.setMinimumWidth(150)
        self._cmd_trigger.setMaximumWidth(280)
        self._cmd_trigger.setCursor(Qt.CursorShape.PointingHandCursor)
        self._cmd_trigger.clicked.connect(self.open_command_palette)
        layout.addWidget(self._cmd_trigger)

        layout.addStretch(1)

        self._pill_host = QPushButton('● 宿主检测中')
        self._pill_host.setObjectName('StatusPillWarn')
        self._pill_host.setCursor(Qt.CursorShape.PointingHandCursor)
        self._pill_host.clicked.connect(lambda: self.select_rail('settings'))
        layout.addWidget(self._pill_host)

        self._pill_ai = QPushButton('● AI · 待配置')
        self._pill_ai.setObjectName('StatusPillWarn')
        self._pill_ai.setCursor(Qt.CursorShape.PointingHandCursor)
        layout.addWidget(self._pill_ai)

        self._pill_env = QPushButton('● 环境检测中')
        self._pill_env.setObjectName('StatusPillWarn')
        self._pill_env.setCursor(Qt.CursorShape.PointingHandCursor)
        self._pill_env.clicked.connect(lambda: self.select_rail('settings'))
        layout.addWidget(self._pill_env)

        self._bench_toggle_btn = QPushButton('')
        self._bench_toggle_btn.setObjectName('GhostButton')
        self._bench_toggle_btn.setCheckable(True)
        self._bench_toggle_btn.setChecked(True)
        self._bench_toggle_btn.setFixedSize(32, 32)
        self._bench_toggle_btn.setToolTip('显示 / 收起右侧工程台')
        self._bench_toggle_btn.clicked.connect(self.toggle_bench_visibility)
        layout.addWidget(self._bench_toggle_btn)

        self._theme_btn = QPushButton('')
        self._theme_btn.setObjectName('GhostButton')
        self._theme_btn.setFixedSize(32, 32)
        self._theme_btn.setToolTip('一键切换 浅色工业白 / 深色科技汇报主题')
        self._theme_btn.clicked.connect(self.toggle_theme)
        layout.addWidget(self._theme_btn)
        return bar

    # 阙华庭（Quehuating）维护核对点，关联实现 _build_activity_rail。
    def _build_activity_rail(self) -> QWidget:
        """构建 54px 左侧极简图标轨，将 17 页收拢为 4 大业务工作台 + 底部设置。"""
        rail = QWidget()
        rail.setObjectName('ActivityRail')
        rail.setFixedWidth(54)
        layout = QVBoxLayout(rail)
        layout.setContentsMargins(7, 12, 7, 12)
        layout.setSpacing(8)

        self._rail_group = QButtonGroup(self)
        self._rail_group.setExclusive(True)
        self._rail_buttons: dict[str, tuple[QPushButton, str]] = {}

        top_items = [
            ('ai', 'sparkles', 'AI 协同工作台（默认首页）'),
            ('debug', 'bug', '源码中断调试、变量监视与曲线示波器'),
            ('sim', 'play', '离线回灌任务队列'),
            ('calib', 'radar', '实车采集、A2L 与标定工具'),
            ('capture', 'terminal', '实车数据采集'),
            ('a2l', 'folder', '生成 A2L'),
            ('zone', 'radar', '车型几何与 Zone 区域编辑'),
            ('tools', 'more', 'SDW、日志解析与工程工具'),
            ('gov', 'clipboard', '项目治理、Skill 与任务台账'),
        ]
        for idx, (key, icon_name, tip) in enumerate(top_items):
            btn = QPushButton('')
            btn.setObjectName('RailButton')
            btn.setCheckable(True)
            btn.setFixedSize(40, 40)
            btn.setIconSize(QSize(20, 20))
            btn.setToolTip(tip)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            if idx == 0:
                btn.setChecked(True)
            btn.clicked.connect(lambda _c=False, k=key: self.select_rail(k))
            self._rail_group.addButton(btn, idx)
            self._rail_buttons[key] = (btn, icon_name)
            layout.addWidget(btn)

        layout.addStretch(1)

        set_btn = QPushButton('')
        set_btn.setObjectName('RailButton')
        set_btn.setCheckable(True)
        set_btn.setFixedSize(40, 40)
        set_btn.setIconSize(QSize(20, 20))
        set_btn.setToolTip('系统设置、工具链诊断与关于版权')
        set_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        set_btn.clicked.connect(lambda: self.select_rail('settings'))
        self._rail_group.addButton(set_btn, len(top_items))
        self._rail_buttons['settings'] = (set_btn, 'settings')
        layout.addWidget(set_btn)
        return rail

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _wire_signals。
    def _wire_signals(self) -> None:
        """连接 AI 助手、侧边工程台、源码调试台、治理页与设置页之间的双向联动信号。"""
        self._pill_ai.clicked.connect(self._ai_panel.open_model_settings)
        self._ai_panel.bench_tab_requested.connect(self._show_bench_tab)
        self._ai_panel.diagnose_requested.connect(self.refresh_diagnosis)
        self._ai_panel.log_emitted.connect(self._bench_panel.append_log)
        self._ai_panel.model_status_changed.connect(self._on_ai_status_changed)

        self._bench_panel.ask_ai_requested.connect(self._route_context_to_ai)
        self._bench_panel.refresh_diagnose_requested.connect(self.refresh_diagnosis)
        self._bench_panel.maximize_toggled.connect(self.toggle_bench_maximize)
        self._bench_panel.collapse_requested.connect(self._collapse_bench)
        self._bench_panel.start_job_requested.connect(self.start_engine_job)
        self._bench_panel.cancel_job_requested.connect(self._cancel_engine_job)
        self._bench_panel.replay_settings_changed.connect(self._update_replay_settings)
        self._bench_panel.open_tool_requested.connect(self.open_tool)
        self._bench_panel.open_debug_cockpit_requested.connect(self._open_debug_cockpit)

        self._debug_page.ask_ai_requested.connect(self._route_context_to_ai)
        self._debug_page.open_tool_requested.connect(self.open_tool)
        self._debug_page.log_emitted.connect(self._bench_panel.append_log)

        self._gov_page.ask_ai_requested.connect(self._route_context_to_ai)
        self._settings_page.settings_saved.connect(self._on_settings_saved)
        self._settings_page.diagnose_requested.connect(self.refresh_diagnosis)
        self._settings_page.tools_requested.connect(self.open_engineering_tools)

    # 来源比对定位到 _register_shortcuts，项目维护署名为阙华庭（Quehuating）。
    def _register_shortcuts(self) -> None:
        """注册全局键盘快捷键（Ctrl+K 打开命令面板）。"""
        shortcut = QShortcut(QKeySequence('Ctrl+K'), self)
        shortcut.activated.connect(self.open_command_palette)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 apply_theme。
    def apply_theme(self, mode: str) -> None:
        """应用指定主题到全局 QSS、矢量图标、源码编辑器、曲线示波器与 2D 画布。"""
        self._theme_mode = mode
        p = get_palette(mode)
        self.setUpdatesEnabled(False)
        try:
            self.setStyleSheet(build_stylesheet(mode))
        finally:
            self.setUpdatesEnabled(True)

        self._cmd_trigger.setIcon(svg_icon('search', p.text_muted, 14))
        self._bench_toggle_btn.setIcon(svg_icon('panel_right', p.text_secondary, 16))
        self._theme_btn.setIcon(svg_icon('moon' if mode == 'light' else 'sun', p.text_secondary, 16))
        self._refresh_rail_icons()
        self._ai_panel.set_theme(mode)
        self._bench_panel.set_theme(mode)
        self._debug_page.set_theme(mode)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _refresh_rail_icons。
    def _refresh_rail_icons(self) -> None:
        """根据当前选中态与主题刷新图标轨矢量颜色。"""
        p = get_palette(self._theme_mode)
        for _key, (btn, icon_name) in self._rail_buttons.items():
            color = p.accent if btn.isChecked() else p.text_secondary
            btn.setIcon(svg_icon(icon_name, color, 20))

    # 阙华庭（Quehuating）维护核对点，关联实现 toggle_theme。
    def toggle_theme(self) -> None:
        """在浅色精致工业白与深色科技汇报主题之间切换。"""
        self.apply_theme('dark' if self._theme_mode == 'light' else 'light')
        self._bench_panel.append_log(f'[主题] 已切换至 {self._theme_mode} 主题')

    # 阙华庭（Quehuating）维护核对点，关联实现 current_theme。
    def current_theme(self) -> str:
        """返回当前主题标识（light 或 dark）。"""
        return self._theme_mode

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 select_rail。
    def select_rail(self, key: str) -> None:
        """保持 AI 会话常驻，将工作内容呈现在右侧工作区。"""
        self._main_stack.setVisible(True)
        self._ai_panel.setVisible(True)
        self._bench_maximized = False
        self._bench_toggle_btn.setChecked(True)
        if key in self._rail_buttons:
            self._rail_buttons[key][0].setChecked(True)
        if key == 'ai':
            self._ensure_bench_visible()
            self._bench_panel.select_tab('overview')
        elif key == 'debug':
            self._debug_page.apply_settings(self._settings)
            self._main_stack.setCurrentWidget(self._debug_page)
        elif key == 'sim':
            self._main_stack.setCurrentWidget(self._bench_panel)
            self._ensure_bench_visible()
            self._bench_panel.select_tab('replay')
        elif key == 'calib':
            self._main_stack.setCurrentWidget(self._bench_panel)
            self._ensure_bench_visible()
            self._bench_panel.select_tab('calibration')
        elif key == 'capture':
            self.open_capture_panel()
        elif key == 'tools':
            self.open_engineering_tools()
        elif key in ('a2l', 'zone'):
            self.open_tool(key)
        elif key == 'gov':
            self._gov_page.reload_data()
            self._main_stack.setCurrentWidget(self._gov_page)
        elif key == 'settings':
            self._main_stack.setCurrentWidget(self._settings_page)
        self._refresh_rail_icons()

    # 来源比对定位到 _open_debug_cockpit，项目维护署名为阙华庭（Quehuating）。
    def _open_debug_cockpit(self, trace_path: str = '') -> None:
        """切换至源码中断与曲线调试工作台，如附带 .sqlite3 路径则同步载入。"""
        self.select_rail('debug')
        if trace_path:
            self._debug_page.load_trace_file(Path(trace_path))

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _ensure_bench_visible。
    def _ensure_bench_visible(self) -> None:
        """确保右侧工程台可见并同步顶栏开关按钮状态。"""
        self._main_stack.setCurrentWidget(self._bench_panel)
        self._main_stack.setVisible(True)
        self._bench_panel.setVisible(True)
        self._bench_toggle_btn.setChecked(True)

    # 来源比对定位到 _show_bench_tab，项目维护署名为阙华庭（Quehuating）。
    def _show_bench_tab(self, tab_key: str) -> None:
        """由 AI 助手联动唤起指定右侧工程台子视图。"""
        if tab_key == 'waveform':
            self.select_rail('debug')
            return
        self._main_stack.setCurrentWidget(self._bench_panel)
        self._ensure_bench_visible()
        self._bench_panel.select_tab(tab_key)

    # 阙华庭（Quehuating）维护核对点，关联实现 _route_context_to_ai。
    def _route_context_to_ai(self, text: str) -> None:
        """由右侧工程台、源码调试台或治理页将上下文一键注入左侧 AI 输入框。"""
        self._main_stack.setVisible(True)
        self._bench_toggle_btn.setChecked(True)
        self._ai_panel.setVisible(True)
        self._bench_maximized = False
        self._ai_panel.prefill_context(text, focus=True)

    # 阙华庭（Quehuating）维护核对点，关联实现 toggle_bench_visibility。
    def toggle_bench_visibility(self) -> None:
        """切换右侧功能工作区的显示。"""
        public_visible = self._bench_toggle_btn.isChecked()
        self._ai_panel.setVisible(True)
        self._main_stack.setVisible(public_visible)
        self._bench_maximized = False

    # 阙华庭（Quehuating）维护核对点，关联实现 _collapse_bench。
    def _collapse_bench(self) -> None:
        """点击工作区关闭按钮时隐藏右侧页面，保留 AI 会话。"""
        self._bench_maximized = False
        self._ai_panel.setVisible(True)
        self._main_stack.setVisible(False)
        self._bench_toggle_btn.setChecked(False)

    # 来源比对定位到 toggle_bench_maximize，项目维护署名为阙华庭（Quehuating）。
    def toggle_bench_maximize(self) -> None:
        """调整左右分屏宽度，AI会话保持可见，当前工程页面保持选中。"""
        self._bench_maximized = not self._bench_maximized
        self._ai_panel.setVisible(True)
        self._main_stack.setVisible(True)
        self._bench_toggle_btn.setChecked(True)
        if self._bench_maximized:
            self._splitter.setSizes([300, max(560, self._splitter.width() - 300)])
        else:
            self._splitter.setSizes([410, max(560, self._splitter.width() - 410)])

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _open_project_menu。
    def _open_project_menu(self) -> None:
        """展开工程上下文菜单：切换目录、重新诊断、打开资源管理器或经典引擎。"""
        menu = QMenu(self)
        act_choose = menu.addAction('切换工程目录…')
        act_choose.triggered.connect(self._choose_repo_directory)
        act_refresh = menu.addAction('刷新当前工程诊断')
        act_refresh.triggered.connect(self.refresh_diagnosis)
        act_explore = menu.addAction('在资源管理器中打开工程目录')
        act_explore.triggered.connect(self._open_repo_folder)
        menu.addSeparator()
        capture = menu.addAction('板载采集与回放…')
        capture.triggered.connect(self.open_capture_panel)
        act_classic = menu.addAction('工程工具…')
        act_classic.triggered.connect(self.open_engineering_tools)
        menu.exec(self._project_pill.mapToGlobal(self._project_pill.rect().bottomLeft()))

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _choose_repo_directory。
    def _choose_repo_directory(self) -> None:
        """选择并保存新的工程根目录，随后刷新全局诊断状态。"""
        current = str(self._settings.get('repo', '') or self._product_root)
        chosen = QFileDialog.getExistingDirectory(self, '选择 Studio 或固件工程根目录', current)
        if not chosen:
            return
        try:
            updated = dict(self._settings)
            updated['repo'] = chosen
            normalized, warnings = normalize_settings(updated, self._tool_home)
            write_json(state_dir() / 'gui_settings.json', normalized)
            self._on_settings_saved(normalized)
            if warnings:
                QMessageBox.information(self, '工程切换提示', '\n'.join(warnings))
        except Exception as exc:
            QMessageBox.warning(self, '切换工程失败', str(exc))

    # 来源比对定位到 _open_repo_folder，项目维护署名为阙华庭（Quehuating）。
    def _open_repo_folder(self) -> None:
        """使用系统文件浏览器打开当前选定工程目录。"""
        repo = Path(self._settings.get('repo', '') or self._product_root)
        if repo.is_dir() and hasattr(os, 'startfile'):
            try:
                os.startfile(str(repo))
            except OSError as exc:
                QMessageBox.warning(self, '打开目录失败', str(exc))

    # 阙华庭（Quehuating）维护核对点，关联实现 _project_in_use。
    def _project_in_use(self):
        """工程绑定保持到作业、流程、采集和调试都已结束。"""
        return (self._ai_panel._worker is not None or self._jobs.busy() or
                self._debug_page._is_running() or self._qt_bridge.workflows._active is not None or
                bool(self._capture_panel and self._capture_panel.busy()))

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _on_settings_saved。
    def _on_settings_saved(self, normalized: dict) -> None:
        """接收设置页或顶栏更新后的配置并触发重新诊断与调试目录刷新。"""
        if self._project_in_use():
            self._bench_panel.append_log('[工程] 当前任务运行中，配置保留到任务结束后再应用')
            self._deferred_settings = dict(normalized)
            return
        if self._ai_panel._permissions is not None:
            self._ai_panel._permissions.revoke()
        self._ai_panel._permissions = None
        if self._capture_panel is not None:
            self._capture_panel.reject()
        for public_page, public_dialog in self._public_embedded_tools.values():
            public_dialog._timer.stop()
            public_loading = getattr(public_dialog, '_loading', None)
            if public_loading is not None:
                public_loading.request_stop()
            if self._main_stack.currentWidget() is public_page:
                self._main_stack.setCurrentWidget(self._bench_panel)
            self._main_stack.removeWidget(public_page)
            public_page.deleteLater()
        self._public_embedded_tools.clear()
        self._settings = dict(normalized)
        self._settings_page.load_settings(self._settings)
        self._debug_page.apply_settings(self._settings)
        self._update_project_pill(Path(self._settings.get('repo', str(self._product_root))), '')
        self.refresh_diagnosis()

    # 阙华庭（Quehuating）维护核对点，关联实现 _update_project_pill。
    def _update_project_pill(self, repo: Path, branch: str) -> None:
        """刷新顶栏工程/分支胶囊显示文字。"""
        label = repo.name or str(repo)
        if branch:
            label = f'{label} · {branch}'
        self._project_pill.setText(f'{label}  ▾')
        self._project_pill.setToolTip(str(repo))

    # 来源比对定位到 _set_pill_style，项目维护署名为阙华庭（Quehuating）。
    def _set_pill_style(self, btn: QPushButton, level: str, text: str) -> None:
        """按语义等级刷新状态胶囊样式并强制重新应用 QSS。"""
        obj = {'ok': 'StatusPillOk', 'warn': 'StatusPillWarn', 'err': 'StatusPillErr'}[level]
        btn.setObjectName(obj)
        btn.setText(text)
        btn.style().unpolish(btn)
        btn.style().polish(btn)

    # 阙华庭（Quehuating）维护核对点，关联实现 _on_ai_status_changed。
    def _on_ai_status_changed(self, ready: bool, label: str) -> None:
        """同步 AI 模型接入状态到顶栏状态胶囊。"""
        self._set_pill_style(self._pill_ai, 'ok' if ready else 'warn', f'● {label}')

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 refresh_diagnosis。
    def refresh_diagnosis(self) -> None:
        """启动后台线程执行真实工程与依赖诊断，安全保留线程引用直至完成。"""
        if self._closing:
            return
        if self._diag_worker is not None:
            self._diag_pending = True
            return
        self._diag_pending = False
        repo = self._settings.get('repo') or str(self._product_root)
        self._set_pill_style(self._pill_host, 'warn', '● 宿主检测中')
        self._set_pill_style(self._pill_env, 'warn', '● 环境检测中')
        worker = _DiagnoseWorker(repo)
        worker.finished_report.connect(self._on_diagnosis_ready)
        worker.failed_report.connect(self._on_diagnosis_failed)
        worker.finished.connect(lambda w=worker: self._retire_diag_worker(w))
        self._active_diag_workers.append(worker)
        self._diag_worker = worker
        worker.start()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _retire_diag_worker。
    def _retire_diag_worker(self, worker: _DiagnoseWorker) -> None:
        """诊断线程结束后安全移除引用。"""
        if worker in self._active_diag_workers:
            self._active_diag_workers.remove(worker)
        if self._diag_worker is worker:
            self._diag_worker = None
        worker.deleteLater()
        if self._diag_pending and not self._closing:
            self.refresh_diagnosis()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _on_diagnosis_ready。
    def _on_diagnosis_ready(self, report: dict, branch: str) -> None:
        """将后台诊断结果同步到顶栏、工程台与设置页。"""
        if self._closing or str(report.get('repo', '')) != str(self._settings.get('repo', '')):
            return
        self._last_report = report
        self._update_project_pill(Path(report.get('repo', '')), branch)

        host_ok = bool(report.get('host_ready'))
        self._set_pill_style(self._pill_host, 'ok' if host_ok else 'warn', '● 宿主就绪' if host_ok else '● 宿主待构建')

        deps = report.get('dependencies', {})
        deps_ok = all(item.get('available') and item.get('compatible') for item in deps.values())
        self._set_pill_style(self._pill_env, 'ok' if deps_ok else 'err', '● 依赖正常' if deps_ok else '● 依赖需修复')

        self._bench_panel.apply_diagnosis(report, self._settings)
        self._settings_page.apply_diagnosis(report)
        self._bench_panel.append_log(f"[诊断] 完成：{report.get('repo')}（宿主={'就绪' if host_ok else '待处理'}）")

    # 阙华庭（Quehuating）维护核对点，关联实现 _on_diagnosis_failed。
    def _on_diagnosis_failed(self, error: str) -> None:
        """诊断异常时明确置红状态灯并记录真实错误，不伪造就绪。"""
        worker = self.sender()
        if self._closing or (worker is not None and worker._repo != self._settings.get('repo')):
            return
        self._set_pill_style(self._pill_host, 'err', '● 诊断失败')
        self._set_pill_style(self._pill_env, 'err', '● 检测异常')
        self._bench_panel.append_log(f'[诊断][错误] {error}')

    # 阙华庭（Quehuating）维护核对点，关联实现 build_command_items。
    def build_command_items(self) -> list[CommandItem]:
        """构造 Ctrl+K 全局命令面板条目清单。"""
        return [
            CommandItem('切换浅色 / 深色主题', '在精致工业白与深色科技汇报风间切换', 'theme dark light 主题', self.toggle_theme),
            CommandItem('进入 AI 协同首页', '显示左 AI 助手与右侧边工程台分屏', 'ai home chat 对话', lambda: self.select_rail('ai')),
            CommandItem('打开源码中断调试与曲线工作台', 'C源码点击断点、F5/F10/F11中断单步、变量监视与6路示波器', 'debug breakpoint source gdb 断点 调试 曲线', lambda: self.select_rail('debug')),
            CommandItem('打开回灌任务队列', '右侧工程台切至离线 ASC 回灌队列', 'replay asc 回灌', lambda: self._show_bench_tab('replay')),
            CommandItem('打开波形与诊断时间轴', '加载 .sqlite3 交互诊断记录', 'waveform trace 波形', lambda: self._show_bench_tab('waveform')),
            CommandItem('打开标定与 A2L 工具', '检查 ELF/MAP/HEX 与标定工具入口', 'a2l zone sdw 标定', lambda: self._show_bench_tab('calibration')),
            CommandItem('查看项目治理与 Skill 目录', '查看项目状态台账、Skill 准入与任务单', 'gov skill task 治理', lambda: self.select_rail('gov')),
            CommandItem('打开系统设置与版权声明', '配置工程目录、GCC/Python/DBC 及查看关于', 'settings about 设置 版权', lambda: self.select_rail('settings')),
            CommandItem('新建 AI 对话会话', '回到空白欢迎态并保留历史记录', 'new session 新建', self._ai_panel.start_new_session),
            CommandItem('配置 AI 模型连接', '设置中转站地址、Key 与协议', 'model key relay 模型', self._ai_panel.open_model_settings),
            CommandItem('一键导入 CC Switch 配置', '读取本机激活的 Codex provider', 'cc switch import 导入', self._ai_panel.import_cc_switch),
            CommandItem('刷新当前工程诊断', '重新检查依赖、宿主 DLL 与 Debug 产物', 'diagnose refresh 诊断 刷新', self.refresh_diagnosis),
            CommandItem('最大化 / 还原侧边工程台', '在分屏与大视野工程台间切换', 'maximize fullscreen 最大化', self.toggle_bench_maximize),
            CommandItem('板载采集与回放', 'Qt只读采集与录制ASC回放', 'xcp capture board 采集', self.open_capture_panel),
            CommandItem('工程工具', 'SDW、日志解析与A2L生成', 'sdw a2l 日志 工具', self.open_engineering_tools),
        ]

    # 来源比对定位到 open_command_palette，项目维护署名为阙华庭（Quehuating）。
    def open_command_palette(self) -> None:
        """弹出 Ctrl+K 快速命令面板。"""
        dialog = CommandPaletteDialog(self.build_command_items(), self)
        dialog.exec()

    # 阙华庭（Quehuating）维护核对点，关联实现 _engine_start_guard。
    def _engine_start_guard(self):
        """所有手动和AI作业入口共用调试互斥校验。"""
        if self._closing:
            return '工作台正在关闭'
        if self._capture_panel is not None and self._capture_panel.busy():
            return '板载采集或回放加载中，请先结束当前任务'
        if self._debug_page._is_running():
            return '源码调试运行中，请先结束调试再执行工程任务'
        return ''

    # 阙华庭（Quehuating）维护核对点，关联实现 start_engine_job。
    def start_engine_job(self, operation='run', arguments=None):
        """Qt按钮与AI共享真实工程作业，固定当前队列与配置。"""
        if isinstance(operation, bool):
            operation = 'run'
        if self._debug_page._is_running():
            return {'success': False, 'error': '请先结束源码调试，再执行工程作业'}
        if operation == 'run':
            operation = 'kpi' if self._bench_panel._mode_combo.currentIndex() == 2 else 'run'
            arguments = {'files': [str(path) for path in self._bench_panel._asc_files],
                         'outputs': self._bench_panel.replay_outputs()}
        public_settings = dict(self._settings)
        if operation in ('run', 'kpi'):
            public_settings.update(self._bench_panel._public_kpi_settings)
        result = self._jobs.start(operation, public_settings, arguments)
        if not result.get('success'):
            self._bench_panel.append_log('[任务] ' + result.get('error', '启动失败'))
            self._bench_panel._job_status.setText(result.get('error', '启动失败'))
        else:
            if operation in ('run', 'kpi'):
                self._bench_panel._public_kpi_settings['kpi_coverage'] = False
            self._public_auto_trace_job_id = result['job_id'] if operation == 'run' and self._bench_panel._mode_combo.currentIndex() == 0 else ''
            self._bench_panel.set_job_status({**result, 'busy': True})
        return result

    # 来源比对定位到 _update_engine_job，项目维护署名为阙华庭（Quehuating）。
    def _update_engine_job(self):
        """限频显示状态快照，终态后刷新工程产物。"""
        deferred = getattr(self, '_deferred_settings', None)
        if deferred is not None and not self._project_in_use():
            self._deferred_settings = None
            self._on_settings_saved(deferred)
        result = self._jobs.status()
        if not result.get('success'):
            return
        signature = (result.get('job_id'), result.get('state'), result.get('cleanup_pending'))
        if result.get('cleanup_pending'):
            self.statusBar().showMessage('进程回收未确认，已暂停新任务和源码调试。正在复查进程组。', 2000)
        if signature != self._last_job_signature:
            self._last_job_signature = signature
            self._bench_panel.append_log('[任务] ' + str(signature) + ' ' + str(result.get('error', '')))
            if result.get('state') == 'completed':
                self.refresh_diagnosis()
                public_traces = result.get('trace_files') or []
                if (result.get('job_id') == getattr(self, '_public_auto_trace_job_id', '') and
                        len(public_traces) == 1 and self._bench_panel.current_tab_key() == 'replay'):
                    self._open_debug_cockpit(public_traces[0])
        self._bench_panel.set_job_status({**result, 'busy': self._jobs.busy()})


    def _cancel_engine_job(self, public_job_id):
        """停止新Qt当前显示的任务，并展示真实取消结果。"""
        public_result = self._jobs.cancel(public_job_id, expected_repo=self._settings['repo'])
        if not public_result.get('success'):
            self._bench_panel._job_status.setText(public_result.get('error', '停止失败'))
        self._update_engine_job()

    def _update_replay_settings(self, public_changes):
        """将回灌选择保存到现有本机配置，当前已启动任务持有独立快照。"""
        try:
            public_normalized, public_warnings = normalize_settings({**self._settings, **public_changes}, self._tool_home)
            write_json(state_dir() / 'gui_settings.json', public_normalized)
        except (OSError, ValueError) as public_error:
            self._bench_panel._job_status.setText('保存回灌配置失败 ' + str(public_error))
            return
        self._settings = public_normalized
        self._settings_page.load_settings(self._settings)
        self._bench_panel.apply_replay_settings(self._settings)
        for public_warning in public_warnings:
            self._bench_panel.append_log('[配置] ' + public_warning)

    # 阙华庭（Quehuating）维护核对点，关联实现 open_capture_panel。
    def open_capture_panel(self):
        """打开Qt原生采集页，复用已有只读连接与录制后端。"""
        if self._capture_panel is None:
            from qt_ui.capture_panel import CapturePanel
            self._capture_panel = CapturePanel(self._settings, self)
            self._capture_panel.context_requested.connect(self._route_context_to_ai)
            self._capture_panel.public_replay_requested.connect(self._public_add_capture_to_replay)
            self._capture_panel.finished.connect(self._capture_closed)
        self._capture_panel.show()
        self._capture_panel.raise_()

    def _public_add_capture_to_replay(self, public_path):
        '复用当前工程队列追加已关闭的板载录制文件。'
        try:
            self._bench_panel.add_asc_files([public_path])
            self._show_bench_tab('replay')
        except ValueError as public_error:
            self._bench_panel._job_status.setText(str(public_error))

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _capture_closed。
    def _capture_closed(self):
        """后台结束并关闭采集页后释放实例，再次打开可重新连接。"""
        panel = self._capture_panel
        self._capture_panel = None
        if panel is not None:
            panel.deleteLater()

    # 来源比对定位到 open_tool，项目维护署名为阙华庭（Quehuating）。
    def _public_embed_tool(self, operation):
        """在主工作区构建可复用工具页，保留后台作业与定时轮询生命周期。"""
        public_key = 'zone' if operation == 'zone' else 'engineering'
        public_entry = self._public_embedded_tools.get(public_key)
        if public_entry is None:
            if public_key == 'zone':
                from qt_ui.zone_panel import ZonePanel
                public_dialog = ZonePanel(self._jobs, self._settings, self, public_embedded=True)
                public_title = '车型几何与区域草稿'
            else:
                from qt_ui.engineering_tools import EngineeringToolsDialog
                public_dialog = EngineeringToolsDialog(self._jobs, self._settings, self, public_embedded=True)
                public_title = '标定、A2L 与工程工具'
            public_dialog.setWindowFlags(Qt.WindowType.Widget)
            public_page = QWidget()
            public_layout = QVBoxLayout(public_page)
            public_layout.setContentsMargins(0, 0, 0, 0)
            public_header = QWidget()
            public_header_layout = QHBoxLayout(public_header)
            public_header_layout.setContentsMargins(12, 6, 12, 6)
            public_title_label = QLabel(public_title)
            public_title_label.setObjectName('SectionTitle')
            public_header_layout.addWidget(public_title_label)
            public_header_layout.addStretch(1)
            public_return = QPushButton('返回工作台')
            public_return.setObjectName('GhostButton')
            public_return.clicked.connect(lambda: self._show_bench_tab('calibration'))
            public_header_layout.addWidget(public_return)
            public_layout.addWidget(public_header)
            public_layout.addWidget(public_dialog, 1)
            self._main_stack.addWidget(public_page)
            public_entry = (public_page, public_dialog)
            self._public_embedded_tools[public_key] = public_entry
        public_page, public_dialog = public_entry
        if operation != 'zone':
            public_index = public_dialog._tool.findData(operation)
            if public_index >= 0:
                public_dialog._tool.setCurrentIndex(public_index)
        public_dialog.show()
        self._main_stack.setCurrentWidget(public_page)
        self._main_stack.setVisible(True)
        self._ai_panel.setVisible(True)
        self._bench_toggle_btn.setChecked(True)
        public_rail = operation if operation in ('a2l', 'zone') else 'tools'
        self._rail_buttons[public_rail][0].setChecked(True)
        self._refresh_rail_icons()

    def open_tool(self, operation):
        """工具直接在主工作区显示，采集面板保留独立会话。"""
        if operation == 'capture':
            self.open_capture_panel()
            return
        self._public_embed_tool(operation)

    # 阙华庭（Quehuating）维护核对点，关联实现 open_engineering_tools。
    def open_engineering_tools(self):
        """在右侧主工作区显示工程工具。"""
        self._public_embed_tool('sync')

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 closeEvent。
    def closeEvent(self, event) -> None:
        """保持事件循环响应，全部后台任务实际结束后完成窗口关闭。"""
        if self._close_ready:
            super().closeEvent(event)
            return
        event.ignore()
        if self._closing:
            return
        self._closing = True
        self._jobs_timer.stop()
        for _, public_dialog in self._public_embedded_tools.values():
            public_dialog._timer.stop()
        self._qt_bridge.close()
        self._jobs.close()
        if self._capture_panel is not None:
            self._capture_panel.reject()
        self._ai_panel.begin_shutdown()
        self._debug_page.begin_shutdown()
        for worker in active_workers():
            worker.request_stop()
        self._close_timer.start()
        self._check_close_ready()

    # 阙华庭（Quehuating）维护核对点，关联实现 _check_close_ready。
    def _check_close_ready(self):
        """定时检查结束条件，避免GUI线程中的无限期wait。"""
        if self._jobs.busy() and self._jobs.status().get('cleanup_pending'):
            self.statusBar().showMessage('正在等待进程组退出，回收未确认。请检查后台作业日志。')
            return
        if (self._jobs.busy() or (self._capture_panel is not None and self._capture_panel.busy()) or self._qt_bridge.workflows._active is not None or self._ai_panel._worker is not None or
                self._debug_page.active_workers() or self._active_diag_workers or
                any(worker.isRunning() for worker in active_workers())):
            return
        self._close_timer.stop()
        self._close_ready = True
        self.close()


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 run_qt_studio。
def run_qt_studio(argv: list[str] | None = None) -> int:
    """PySide6 外壳主入口；支持 --theme 与 --smoke-ui（无阻塞构造校验后正常退出）。"""
    parser = argparse.ArgumentParser(description='EthanQuay/ETHANQUAY/PublicTarget Studio (PySide6)')
    parser.add_argument('--theme', choices=('light', 'dark'), default='light', help='初始界面主题')
    parser.add_argument('--smoke-ui', action='store_true', help='仅构造 Qt 主窗口完成冒烟检查后退出')
    parser.add_argument('--smoke-report', type=Path, help='输出本次Qt入口及关闭结果')
    args = parser.parse_args(argv)

    # 阙华庭（Quehuating）维护核对点，关联实现 _safe_excepthook。
    def _safe_excepthook(exc_type, exc_value, exc_tb) -> None:
        """记录槽函数未捕获异常至 stderr，防止非致命 Python 错误直接打崩主事件循环。"""
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        traceback.print_exception(exc_type, exc_value, exc_tb, file=sys.stderr)

    if not args.smoke_ui:
        sys.excepthook = _safe_excepthook

    from qt_ui.runtime_health import install_fault_log, RuntimeHealth
    stream = install_fault_log(state_dir() / 'logs')
    app = QApplication.instance() or QApplication(sys.argv)
    health = RuntimeHealth(stream, app)
    app.aboutToQuit.connect(health.close)
    app.setApplicationName(ident.APP_NAME)
    window = StudioMainWindow(theme_mode=args.theme, auto_diagnose=not args.smoke_ui)
    if args.smoke_ui:
        app.setQuitOnLastWindowClosed(False)
        timer = QTimer(window)
        timer.setInterval(20)
        # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 finish_smoke。
        def finish_smoke():
            """让已排队的关闭回调有机会在应用退出前完成。"""
            if window._close_ready:
                timer.stop()
                app.quit()
        timer.timeout.connect(finish_smoke)
        timer.start()
        QTimer.singleShot(0, window.close)
        code = int(app.exec())
        if args.smoke_report is not None:
            from source_debugger import _atomic_json
            _atomic_json(args.smoke_report, {'gui_constructed': True, 'ui': 'qt',
                'repo': window._settings.get('repo'), 'closed_cleanly': window._close_ready,
                'hardware_connected': False, 'algorithm_executed': False})
        return code
    window.show()
    return int(app.exec())


if __name__ == '__main__':
    raise SystemExit(run_qt_studio())
