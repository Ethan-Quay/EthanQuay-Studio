# -*- coding: utf-8 -*-
"""专业 IDE 级源码中断调试、变量监视与多通道曲线工作台；复用 source_debugger 与 TraceReader；AI协作草稿，责任工程师待确认。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: qt_ui/debug_cockpit.py
from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from PySide6.QtCore import QSize, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QKeySequence, QPixmap, QIcon, QPainter, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QScrollArea,
    QLabel,
    QLineEdit,
    QLayout,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .code_viewer import SourceCodeViewer
from .theme import get_palette, svg_icon
from .waveform_widget import CHANNEL_COLORS, WaveformCanvas, _format_number

_TRACE_FILENAME = '交互诊断记录.sqlite3'
_MAX_CURVE_CHANNELS = len(CHANNEL_COLORS)
_MAX_SUGGESTIONS = 40

# 常用回灌标准观测变量（与 sim_app.TRACE_VIEW_KEYS 同源），空输入点击时优先提示。
_RECOMMENDED_VARS: tuple[str, ...] = (
    'pdc.distance.PDC_FML_Dis',
    'pdc.distance.PDC_FMR_Dis',
    'pdc.distance.PDC_RML_Dis',
    'pdc.distance.PDC_RMR_Dis',
    'algorithm.USS_FML1_Dis',
    'algorithm.USS_FML2_Dis',
    'vehicle.public_speed_0_01_kmh',
    'vehicle.speed_qf',
    'vehicle.pdc_status',
    'odo.x_mm',
    'odo.y_mm',
    'tracking.FML.follow0_valid',
    'tracking.FML.force_follow0',
    'tracking.FML.follow0_distance_mm',
    'coord.FML.object_car_x_mm',
    'coord.FML.object_car_y_mm',
)


class _SearchLineEdit(QLineEdit):
    """支持点击聚焦即展开提示、上下方向键切换候选与 Esc 收起的变量搜索框。"""

    focused = Signal()
    move_down = Signal()
    move_up = Signal()
    escape_pressed = Signal()

    # 阙华庭（Quehuating）维护核对点，关联实现 focusInEvent。
    def focusInEvent(self, event) -> None:
        """获取焦点时主动通知外部弹出变量候选列表。"""
        super().focusInEvent(event)
        self.focused.emit()

    # 阙华庭（Quehuating）维护核对点，关联实现 mousePressEvent。
    def mousePressEvent(self, event) -> None:
        """已聚焦时再次点击同样触发候选列表展示，避免用户疑惑无反应。"""
        super().mousePressEvent(event)
        self.focused.emit()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 keyPressEvent。
    def keyPressEvent(self, event) -> None:
        """拦截上下方向键与 Esc 键用于操作下方候选列表。"""
        key = event.key()
        if key == Qt.Key.Key_Down:
            self.move_down.emit()
            return
        if key == Qt.Key.Key_Up:
            self.move_up.emit()
            return
        if key == Qt.Key.Key_Escape:
            self.escape_pressed.emit()
            return
        super().keyPressEvent(event)


class _SymbolExpandWorker(QThread):
    """后台极速展开 global_variables.json 的全部结构体/数组成员键，支持随时协作取消不阻塞退出。"""

    symbols_ready = Signal(str, object)
    failed = Signal(str)

    # 阙华庭（Quehuating）维护核对点，关联实现 __init__。
    def __init__(self, build_dir: str, dll_sha: str):
        """绑定目标构建目录、DLL 指纹与协作取消事件。"""
        super().__init__()
        self._build_dir = build_dir
        self._dll_sha = dll_sha
        self._cancel = threading.Event()

    # 来源比对定位到 request_cancel，项目维护署名为阙华庭（Quehuating）。
    def request_cancel(self) -> None:
        """置位取消事件以在数毫秒内中止遍历。"""
        self._cancel.set()

    # 阙华庭（Quehuating）维护核对点，关联实现 run。
    def run(self) -> None:
        """轻量遍历 types/roots 收集完整可检索键名（不构造昂贵内存偏移表），确保退出安全。"""
        try:
            from native_symbols import load_catalog
            public_catalog = load_catalog(self._build_dir)
            if public_catalog.data.get('dll_sha256') != self._dll_sha:
                raise ValueError('后台读取的变量目录已切换构建，请刷新源码快照')
            if self._cancel.is_set():
                return
            public_catalog.variables
            if not self._cancel.is_set():
                self.symbols_ready.emit(self._dll_sha, public_catalog)
        except Exception as error:
            if not self._cancel.is_set():
                self.failed.emit('原生变量目录加载失败：' + str(error))


# 来源比对定位到 _atomic_json，项目维护署名为阙华庭（Quehuating）。
def _atomic_json(path: Path, data: dict) -> None:
    """以临时文件原子替换写入 JSON，与 source_debugger 命令通道契约一致。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'.{path.name}.{os.getpid()}.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(tmp, path)


# 来源比对定位到 _dot_icon，项目维护署名为阙华庭（Quehuating）。
def _dot_icon(color_hex: str, size: int = 10) -> QIcon:
    """绘制单色实心小圆点图标，用于变量表与下方曲线通道 1:1 色彩关联。"""
    public_scale = 2
    pm = QPixmap(size * public_scale, size * public_scale)
    pm.fill(Qt.GlobalColor.transparent)
    public_painter = QPainter(pm)
    try:
        public_painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        public_painter.setPen(Qt.PenStyle.NoPen)
        public_painter.setBrush(QColor(color_hex))
        public_painter.drawEllipse(2, 2, (size - 2) * public_scale - 2, (size - 2) * public_scale - 2)
    finally:
        public_painter.end()
    pm.setDevicePixelRatio(public_scale)
    return QIcon(pm)


from process_tree import spawn_owned_process_tree, terminate_owned_process_tree
from .workers import TaskWorker


class _StatusPollWorker(QThread):
    """后台工作线程：脱离UI主线程执行status.json读取与trace边界检测，杜绝磁盘IO阻塞UI渲染。"""

    status_ready = Signal(dict)
    trace_bounds_ready = Signal(dict)

    # 阙华庭（Quehuating）维护核对点，关联实现 __init__。
    def __init__(self, status_path: Path | None, trace_path: Path | None, parent: QWidget | None = None) -> None:
        """记录状态文件与Trace路径，初始化异步轮询工作线程。"""
        super().__init__(parent)
        self._status_path = status_path
        self._trace_path = trace_path
        self._last_stamp: float | None = None
        self._last_bounds: dict | None = None
        self._stopped = False

    # 来源比对定位到 request_stop，项目维护署名为阙华庭（Quehuating）。
    def request_stop(self) -> None:
        """协作式请求停止后台状态文件轮询循环。"""
        self._stopped = True

    # 来源比对定位到 run，项目维护署名为阙华庭（Quehuating）。
    def run(self) -> None:
        """在后台独立线程执行带退避重试的状态读取，将最新状态发布到UI主线程。"""
        while not self._stopped:
            if self._status_path and self._status_path.is_file():
                for attempt in range(3):
                    try:
                        content = self._status_path.read_text(encoding='utf-8')
                        payload = json.loads(content)
                        if not isinstance(payload, dict):
                            break
                        stamp = payload.get('updated_at')
                        if stamp != self._last_stamp:
                            self._last_stamp = stamp
                            self.status_ready.emit(payload)
                        break
                    except (PermissionError, OSError):
                        time.sleep(0.012)
                    except ValueError:
                        break
            if self._stopped:
                break
            time.sleep(0.065)


class _TraceReadWorker(QThread):
    """在后台独占TraceReader连接，合并过时的曲线、游标及边界读取请求。"""

    opened = Signal(int, object, dict)
    bounds_ready = Signal(int, dict)
    public_navigation_ready = Signal(int, int, object)
    values_ready = Signal(int, int, int, object)
    value_details_ready = Signal(int, int, int, object)
    curve_ready = Signal(int, int, object)
    failed = Signal(int, str)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 __init__。
    def __init__(self, path: Path, generation: int):
        """记录Trace路径和会话编号，所有SQLite操作只在工作线程执行。"""
        super().__init__()
        self._path = Path(path)
        self._generation = generation
        self._condition = threading.Condition()
        self._pending: dict[str, tuple] = {}
        self._stopping = False

    # 阙华庭（Quehuating）维护核对点，关联实现 request。
    def request(self, kind: str, *arguments: object) -> None:
        """覆盖同类旧请求，避免拖动游标或回灌时累积大量过期查询。"""
        with self._condition:
            if not self._stopping:
                self._pending[kind] = arguments
                self._condition.notify()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 request_stop。
    def request_stop(self) -> None:
        """请求停止并唤醒等待中的工作线程。"""
        with self._condition:
            self._stopping = True
            self._pending.clear()
            self._condition.notify()

    # 阙华庭（Quehuating）维护核对点，关联实现 run。
    def run(self) -> None:
        """创建并关闭线程内SQLite连接，通过信号返回当前请求的结果。"""
        reader = None
        try:
            from trace_store import TraceReader
            reader = TraceReader(self._path)
            bounds = reader.bounds()
            if self._stopping:
                return
            self.opened.emit(self._generation, reader, bounds)
            while True:
                with self._condition:
                    while not self._pending and not self._stopping:
                        self._condition.wait()
                    if self._stopping:
                        break
                    pending = self._pending
                    self._pending = {}
                for kind, args in pending.items():
                    if self._stopping:
                        break
                    try:
                        if kind == 'bounds':
                            current = reader.bounds()
                            if current != bounds:
                                bounds = current
                                self.bounds_ready.emit(self._generation, current)
                        elif kind == 'values':
                            sequence, time_ms, keys = args
                            sample = reader.at(time_ms, keys=keys)
                            values = None if sample is None else {
                                key: sample['values'].get(key) for key in keys
                            }
                            details = {key: {} for key in keys}
                            if sample is not None:
                                observed = sample['values']
                                if hasattr(observed, 'display'):
                                    details = {key: {'display': observed.display(key), 'status': observed.status(key)}
                                               for key in keys}
                            self.value_details_ready.emit(self._generation, sequence, time_ms, details)
                            self.values_ready.emit(self._generation, sequence, time_ms, values)
                        elif kind in ('public_next_sample', 'public_next_event'):
                            public_sequence, public_time_ms = args
                            public_table = 'samples' if kind == 'public_next_sample' else 'events'
                            public_row = reader.connection.execute(
                                f'SELECT time_ms FROM {public_table} WHERE time_ms > ? ORDER BY time_ms LIMIT 1',
                                (public_time_ms,)).fetchone()
                            self.public_navigation_ready.emit(self._generation, public_sequence, public_row[0] if public_row else None)
                        elif kind == 'curve':
                            sequence, keys, first_ms, last_ms = args[:4]
                            public_windows = args[4] if len(args) > 4 else None
                            if public_windows is None:
                                rows = reader.curve(keys, first_ms, last_ms, max_points=1200)
                                public_result = (keys, first_ms, last_ms, rows)
                            else:
                                public_rows = {}
                                for public_key, (public_first, public_last) in public_windows.items():
                                    if self._stopping:
                                        break
                                    public_rows[public_key] = [(public_time, public_values[0]) for public_time, public_values in
                                                         reader.curve([public_key], public_first, public_last, max_points=1200)]
                                public_result = (keys, first_ms, last_ms, public_rows, public_windows)
                            if not self._stopping:
                                self.curve_ready.emit(self._generation, sequence, public_result)
                    except Exception as error:
                        self.failed.emit(self._generation, f'{kind}: {error}')
        except Exception as error:
            self.failed.emit(self._generation, str(error))
        finally:
            if reader is not None:
                reader.close()


class DebugCockpitPage(QWidget):
    """黄金三联调试工作台：左源码树与断点 + 中上高亮源码 + 中下变量曲线 + 右同色变量监视。"""

    ask_ai_requested = Signal(str)
    open_tool_requested = Signal(str)
    log_emitted = Signal(str)

    # 阙华庭（Quehuating）维护核对点，关联实现 __init__。
    def __init__(self, tool_home: Path, parent=None, theme_mode: str = 'light'):
        """构建三联调试布局、快捷键与实时状态/诊断记录轮询定时器。"""
        super().__init__(parent)
        self.setObjectName('PaneContainer')
        self._tool_home = Path(tool_home)
        self._theme_mode = theme_mode
        self._settings: dict = {}
        self._pending_settings: dict | None = None
        self._catalog: dict | None = None
        self._catalog_task = None
        self._closed_for_updates = False
        self._loaded_source_stamp = None
        self._workspace_files: dict[str, dict] = {}
        self._current_source: str | None = None
        self._breakpoints: list[dict] = []
        self._function_locations: dict[str, list[dict]] = {}
        self._watchpoints: list[dict] = []
        self._asc_path: Path | None = None

        # 运行期进程与 GDB/MI 控制通道状态
        self._process: subprocess.Popen | None = None
        self._control_path: Path | None = None
        self._status_path: Path | None = None
        self._trace_path: Path | None = None
        self._status_worker: _StatusPollWorker | None = None
        self._command_seq = 0
        self._last_status_stamp: float | None = None
        self._debug_state = 'idle'
        self._inferior_stopped: bool = False
        self._interrupt_pending: bool = False
        self._thread_id: str | None = None
        self._command_error: dict | None = None
        self._stop_location: dict | None = None
        self._public_stopped_context = {'call_stack': [], 'locals': []}
        self._watchpoint_delta: str = ''

        # TraceReader 与变量监视/曲线绑定状态
        self._trace_reader = None
        self._trace_worker: _TraceReadWorker | None = None
        self._retired_status_workers = set()
        self._cleanup_tasks = set()
        self._retired_trace_workers: list[_TraceReadWorker] = []
        self._trace_generation = 0
        self._trace_values_sequence = 0
        self._trace_curve_sequence = 0
        self._trace_rendered_curve_sequence = 0
        self._trace_curve_request = None
        self._public_curve_cache = None
        self._public_curve_request_frames = {}
        self._public_curve_requested_windows = None
        self._public_curve_overview = None
        self._public_curve_refresh_timer = QTimer(self)
        self._public_curve_refresh_timer.setSingleShot(True)
        self._public_curve_refresh_timer.setInterval(35)
        self._public_curve_refresh_timer.timeout.connect(self._public_flush_curve_window)
        self._trace_silent = False
        self._trace_bounds: dict | None = None
        self._cursor_ms: int | None = None
        self._public_navigation_sequence = 0
        self._public_playback_clock = None
        self._public_playback_timer = QTimer(self)
        self._public_playback_timer.setInterval(40)
        self._public_playback_timer.timeout.connect(self._public_playback_tick)
        self._watch_keys: list[str] = []
        self._curve_keys: list[str] = []
        self._last_values: dict[str, object] = {}
        self._prev_values: dict[str, object] = {}
        self._updating_watch_table = False

        # 多级变量检索索引：[(symbol_key, lower_key, source_tag, priority)]
        self._native_expanded_keys: list[str] = []
        self._symbol_index: list[tuple[str, str, str, int]] = []
        self._native_catalog = None
        self._variable_directory = None
        self._variable_browser = None
        self._variable_workers = set()
        self._search_worker = None
        self._pending_search_commit = False
        self._expanded_watch_keys = set()
        self._watch_children_pages = {}
        self._watch_items = {}
        self._watch_tree_signature = None
        self._value_details = {}
        self._symbol_worker: _SymbolExpandWorker | None = None
        self._active_symbol_workers: list[_SymbolExpandWorker] = []
        self._suggest_timer = QTimer(self)
        self._suggest_timer.setSingleShot(True)
        self._suggest_timer.setInterval(55)
        self._suggest_timer.timeout.connect(self._update_var_suggestions)
        self._member_refresh_timer = QTimer(self)
        self._member_refresh_timer.setSingleShot(True)
        self._member_refresh_timer.timeout.connect(self._refresh_watch_members)

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(120)
        self._poll_timer.timeout.connect(self._poll_runtime)
        self._trace_refresh_timer = QTimer(self)
        self._trace_refresh_timer.setSingleShot(True)
        self._trace_refresh_timer.setInterval(500)
        self._trace_refresh_timer.timeout.connect(self._refresh_live_trace)

        self._build_ui()
        self._register_shortcuts()
        self.set_theme(theme_mode)
        self._sync_symbol_completer()
        self._sync_transport_buttons()

    # 阙华庭（Quehuating）维护核对点，关联实现 _build_ui。
    def _build_ui(self) -> None:
        """装配顶部调试控制条与三联主工作区。"""
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        public_controls = self._build_control_bar()
        public_control_scroll = QScrollArea()
        public_control_scroll.setFrameShape(QFrame.Shape.NoFrame)
        public_control_scroll.setWidgetResizable(True)
        public_control_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        public_control_scroll.setFixedHeight(62)
        public_control_scroll.setWidget(public_controls)
        root.addWidget(public_control_scroll)

        self._outer_split = QSplitter(Qt.Orientation.Horizontal)
        self._outer_split.smaintainerdleWidth(3)
        self._outer_split.setChildrenCollapsible(False)

        self._outer_split.addWidget(self._build_left_explorer())
        self._outer_split.addWidget(self._build_center_stack())
        self._outer_split.addWidget(self._build_right_inspector())
        self._outer_split.setSizes([240, 820, 320])
        # 窄屏保留三栏和工具按钮的可读尺寸，通过横向滚动访问完整工作区。
        self._outer_split.setMinimumWidth(1080)
        self._public_content_scroll = QScrollArea()
        self._public_content_scroll.setWidgetResizable(True)
        self._public_content_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._public_content_scroll.setWidget(self._outer_split)
        root.addWidget(self._public_content_scroll, 1)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _build_control_bar。
    def _build_control_bar(self) -> QWidget:
        """构建 44px 极简调试控制岛：状态胶囊、ASC 选择、F5/F6/F10/F11 控制组与问 AI。"""
        bar = QWidget()
        bar.setObjectName('PaneHeader')
        bar.setFixedHeight(44)
        hl = QHBoxLayout(bar)
        hl.setContentsMargins(12, 0, 12, 0)
        hl.setSpacing(6)

        self._state_pill = QPushButton('● 空闲 · 等待选择源码断点')
        self._state_pill.setObjectName('StatusPillWarn')
        self._state_pill.setToolTip('当前源码调试与回灌运行状态')
        self._state_pill.clicked.connect(self.reload_catalog)
        hl.addWidget(self._state_pill)

        self._asc_btn = QPushButton('选择调试 ASC…')
        self._asc_btn.setObjectName('ProjectPill')
        self._asc_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._asc_btn.setToolTip('选择用于单条实时源码中断调试的实车 ASC 日志')
        self._asc_btn.clicked.connect(self._pick_asc_file)
        hl.addWidget(self._asc_btn)

        hl.addStretch(1)

        # 悬浮分段式调试控制组
        transport = QFrame()
        transport.setObjectName('SegmentBar')
        tl = QHBoxLayout(transport)
        tl.setContentsMargins(4, 2, 4, 2)
        tl.setSpacing(3)

        self._run_btn = QPushButton('启动 / 继续')
        self._run_btn.setObjectName('PrimaryButton')
        self._run_btn.setToolTip('启动源码断点回灌，或在命中断点后继续运行 (F5)')
        self._run_btn.clicked.connect(self._on_run_or_continue)
        tl.addWidget(self._run_btn)

        self._pause_btn = QPushButton('')
        self._pause_btn.setObjectName('GhostButton')
        self._pause_btn.setFixedSize(30, 28)
        self._pause_btn.setToolTip('中断暂停 (F6)')
        self._pause_btn.clicked.connect(lambda: self._send_debug_command('pause'))
        tl.addWidget(self._pause_btn)

        self._next_btn = QPushButton('')
        self._next_btn.setObjectName('GhostButton')
        self._next_btn.setFixedSize(30, 28)
        self._next_btn.setToolTip('单步跳过 Step Over (F10)')
        self._next_btn.clicked.connect(lambda: self._send_debug_command('next'))
        tl.addWidget(self._next_btn)

        self._step_btn = QPushButton('')
        self._step_btn.setObjectName('GhostButton')
        self._step_btn.setFixedSize(30, 28)
        self._step_btn.setToolTip('单步进入 Step Into (F11)')
        self._step_btn.clicked.connect(lambda: self._send_debug_command('step'))
        tl.addWidget(self._step_btn)

        self._finish_btn = QPushButton('')
        self._finish_btn.setObjectName('GhostButton')
        self._finish_btn.setFixedSize(30, 28)
        self._finish_btn.setToolTip('单步跳出 Step Out (Shift+F11)')
        self._finish_btn.clicked.connect(lambda: self._send_debug_command('finish'))
        tl.addWidget(self._finish_btn)

        self._stop_btn = QPushButton('')
        self._stop_btn.setObjectName('GhostButton')
        self._stop_btn.setFixedSize(30, 28)
        self._stop_btn.setToolTip('安全停止调试会话 (Shift+F5)')
        self._stop_btn.clicked.connect(self._stop_debug_session)
        tl.addWidget(self._stop_btn)
        hl.addWidget(transport)

        hl.addStretch(1)

        self._load_trace_btn = QPushButton('加载 .sqlite3')
        self._load_trace_btn.setObjectName('GhostButton')
        self._load_trace_btn.setToolTip('打开历史交互诊断记录，联动查看变量值与曲线')
        self._load_trace_btn.clicked.connect(self._pick_trace_file)
        hl.addWidget(self._load_trace_btn)

        self._reload_src_btn = QPushButton('')
        self._reload_src_btn.setObjectName('GhostButton')
        self._reload_src_btn.setFixedSize(30, 28)
        self._reload_src_btn.setToolTip('重新核对当前活动构建快照源码与全局符号')
        self._reload_src_btn.clicked.connect(self.reload_catalog)
        hl.addWidget(self._reload_src_btn)

        self._ask_ai_btn = QPushButton('问 AI')
        self._ask_ai_btn.setObjectName('GhostButton')
        self._ask_ai_btn.setToolTip('打包当前断点行、选中变量值与时间游标交给 AI 协助定位')
        self._ask_ai_btn.clicked.connect(self._ask_ai_debug_context)
        hl.addWidget(self._ask_ai_btn)
        hl.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        return bar

    # 阙华庭（Quehuating）维护核对点，关联实现 _build_left_explorer。
    def _build_left_explorer(self) -> QWidget:
        """构建左侧源码文件树与断点/Watchpoint 列表。"""
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(10, 10, 6, 10)
        layout.setSpacing(8)

        src_head = QHBoxLayout()
        src_title = QLabel('构建快照源码')
        src_title.setObjectName('SectionTitle')
        src_head.addWidget(src_title)
        src_head.addStretch(1)
        self._src_count_lbl = QLabel('0 文件')
        self._src_count_lbl.setObjectName('MutedLabel')
        src_head.addWidget(self._src_count_lbl)
        layout.addLayout(src_head)

        self._file_filter = QLineEdit()
        self._file_filter.setPlaceholderText('筛选 .c / .h 文件…')
        self._file_filter.textChanged.connect(self._rebuild_file_tree)
        layout.addWidget(self._file_filter)

        vsplit = QSplitter(Qt.Orientation.Vertical)
        vsplit.smaintainerdleWidth(3)

        self._file_tree = QTreeWidget()
        self._file_tree.setHeaderHidden(True)
        self._file_tree.setAlternatingRowColors(True)
        self._file_tree.itemClicked.connect(self._on_file_item_clicked)
        vsplit.addWidget(self._file_tree)

        bp_box = QWidget()
        bl = QVBoxLayout(bp_box)
        bl.setContentsMargins(0, 6, 0, 0)
        bl.setSpacing(6)
        bp_head = QHBoxLayout()
        bp_title = QLabel('断点与 Watchpoint')
        bp_title.setObjectName('SectionTitle')
        bp_head.addWidget(bp_title)
        bp_head.addStretch(1)
        self._bp_del_btn = QPushButton('')
        self._bp_del_btn.setObjectName('GhostButton')
        self._bp_del_btn.setFixedSize(26, 26)
        self._bp_del_btn.setToolTip('移除选中的断点或 Watchpoint')
        self._bp_del_btn.clicked.connect(self._remove_selected_breakpoint)
        bp_head.addWidget(self._bp_del_btn)
        bl.addLayout(bp_head)

        function_row = QHBoxLayout()
        self._function_input = QLineEdit()
        self._function_input.setPlaceholderText('C 函数名，例如 Pdc_Manage')
        self._function_input.setToolTip('填写函数名，启动后由当前 DLL 调试符号解析位置')
        self._function_input.returnPressed.connect(self._add_function_breakpoint)
        function_row.addWidget(self._function_input, 1)
        self._function_add_btn = QPushButton('添加函数断点')
        self._function_add_btn.clicked.connect(self._add_function_breakpoint)
        function_row.addWidget(self._function_add_btn)
        bl.addLayout(function_row)

        self._bp_list = QListWidget()
        self._bp_list.setAlternatingRowColors(True)
        self._bp_list.itemDoubleClicked.connect(self._on_bp_activated)
        bl.addWidget(self._bp_list, 1)
        vsplit.addWidget(bp_box)
        vsplit.setSizes([460, 220])
        layout.addWidget(vsplit, 1)
        return panel

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _build_center_stack。
    def _build_center_stack(self) -> QWidget:
        """构建中栏上下分屏：上方高品味 C 源码阅读与点击断点，下方多通道变量曲线示波器。"""
        wrap = QWidget()
        layout = QVBoxLayout(wrap)
        layout.setContentsMargins(6, 10, 6, 10)
        layout.setSpacing(0)

        self._center_split = QSplitter(Qt.Orientation.Vertical)
        self._center_split.smaintainerdleWidth(5)
        self._center_split.setChildrenCollapsible(False)

        # ---- 上：源码阅读卡片 ----
        code_card = QFrame()
        code_card.setObjectName('Card')
        cl = QVBoxLayout(code_card)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)

        code_head = QWidget()
        code_head.setObjectName('PaneHeader')
        code_head.setFixedHeight(36)
        chl = QHBoxLayout(code_head)
        chl.setContentsMargins(12, 0, 10, 0)
        chl.setSpacing(8)

        self._code_path_lbl = QLabel('请从左侧选择 C / H 源码，单击左侧行号沟槽即可打断点')
        self._code_path_lbl.setObjectName('SecondaryLabel')
        chl.addWidget(self._code_path_lbl, 1)

        self._build_badge = QLabel('未绑定宿主构建')
        self._build_badge.setObjectName('MutedLabel')
        chl.addWidget(self._build_badge)

        self._code_find = QLineEdit()
        self._code_find.setPlaceholderText('行内查找…')
        self._code_find.setFixedWidth(150)
        self._code_find.returnPressed.connect(self._find_in_source)
        chl.addWidget(self._code_find)
        cl.addWidget(code_head)

        self._code_viewer = SourceCodeViewer(theme_mode=self._theme_mode)
        self._code_viewer.breakpoint_toggled.connect(self._toggle_breakpoint_on_line)
        self._code_viewer.watchpoint_requested.connect(self._add_watchpoint_expression)
        self._code_viewer.watch_variable_requested.connect(self._add_watch_from_code)
        self._code_viewer.ask_ai_snippet_requested.connect(self._ask_ai_code_snippet)
        cl.addWidget(self._code_viewer, 1)
        self._center_split.addWidget(code_card)

        # ---- 下：多通道变量曲线示波器卡片 ----
        wave_card = QFrame()
        wave_card.setObjectName('Card')
        wl = QVBoxLayout(wave_card)
        wl.setContentsMargins(10, 8, 10, 10)
        wl.setSpacing(6)

        w_head = QHBoxLayout()
        w_title = QLabel('变量曲线示波器')
        w_title.setObjectName('SectionTitle')
        w_head.addWidget(w_title)

        self._time_badge = QLabel('时间游标：—')
        self._time_badge.setObjectName('MutedLabel')
        w_head.addWidget(self._time_badge)
        w_head.addStretch(1)
        self._public_play = QPushButton('播放')
        self._public_play.setToolTip('按时间播放已加载的诊断记录')
        self._public_play.clicked.connect(self._public_toggle_playback)
        self._public_play.setEnabled(False)
        w_head.addWidget(self._public_play)
        self._public_step_sample = QPushButton('下一帧')
        self._public_step_sample.setToolTip('跳转到下一采样时间')
        self._public_step_sample.clicked.connect(lambda: self._public_navigate_trace('public_next_sample'))
        self._public_step_sample.setEnabled(False)
        w_head.addWidget(self._public_step_sample)
        self._public_next_event = QPushButton('下一事件')
        self._public_next_event.clicked.connect(lambda: self._public_navigate_trace('public_next_event'))
        self._public_next_event.setEnabled(False)
        w_head.addWidget(self._public_next_event)
        self._public_speed = QComboBox()
        for public_speed in (0.1, 0.25, 0.5, 1.0, 2.0, 4.0):
            self._public_speed.addItem(f'{public_speed:g}×', public_speed)
        self._public_speed.setCurrentIndex(3)
        self._public_speed.currentIndexChanged.connect(self._public_playback_speed_changed)
        w_head.addWidget(self._public_speed)
        public_compare = QPushButton('记录差分')
        public_compare.clicked.connect(lambda: self.open_tool_requested.emit('trace_diff'))
        w_head.addWidget(public_compare)
        public_printf = QPushButton('算法日志')
        public_printf.clicked.connect(self._public_open_printf)
        w_head.addWidget(public_printf)

        self._legend_label = QLabel('')
        self._legend_label.setObjectName('MutedLabel')
        w_head.addWidget(self._legend_label)

        self._norm_chk = QCheckBox('独立归一化')
        self._norm_chk.setToolTip('将不同量纲的曲线按各自极值归一化至 0–100% 同屏比对趋势')
        self._norm_chk.toggled.connect(self._on_normalize_toggled)
        w_head.addWidget(self._norm_chk)

        public_y_range_button = QPushButton('纵轴范围')
        public_y_range_button.setToolTip('为所选监视变量设置纵轴上下限，不改变原始数据')
        public_y_range_button.clicked.connect(self._public_choose_y_range)
        w_head.addWidget(public_y_range_button)

        self._fit_btn = QPushButton('全窗')
        self._fit_btn.setObjectName('GhostButton')
        self._fit_btn.setToolTip('还原完整时间范围（也可双击波形图）')
        self._fit_btn.clicked.connect(lambda: self._waveform.fit_view())
        w_head.addWidget(self._fit_btn)
        public_wave_controls = QWidget()
        public_wave_controls.setLayout(w_head)
        w_head.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        public_wave_scroll = QScrollArea()
        public_wave_scroll.setFrameShape(QFrame.Shape.NoFrame)
        public_wave_scroll.setWidgetResizable(True)
        public_wave_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        public_wave_scroll.setFixedHeight(52)
        public_wave_scroll.setWidget(public_wave_controls)
        wl.addWidget(public_wave_scroll)

        self._waveform = WaveformCanvas(theme_mode=self._theme_mode)
        self._waveform.cursor_moved.connect(self._on_waveform_cursor_moved)
        self._waveform.window_changed.connect(self._on_waveform_window_changed)
        wl.addWidget(self._waveform, 1)
        self._center_split.addWidget(wave_card)

        self._center_split.setSizes([450, 310])
        layout.addWidget(self._center_split, 1)
        return wrap

    # 阙华庭（Quehuating）维护核对点，关联实现 _build_right_inspector。
    def _build_right_inspector(self) -> QWidget:
        """构建右侧变量监视表（带同色曲线开关）、全局符号检索与中断上下文卡片。"""
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(6, 10, 10, 10)
        layout.setSpacing(10)

        # ---- 1. 变量监视与曲线绑定卡 ----
        watch_card = QFrame()
        watch_card.setObjectName('Card')
        wl = QVBoxLayout(watch_card)
        wl.setContentsMargins(12, 10, 12, 10)
        wl.setSpacing(8)

        w_head = QHBoxLayout()
        w_title = QLabel('变量监视与曲线绑定')
        w_title.setObjectName('SectionTitle')
        w_head.addWidget(w_title)
        w_head.addStretch(1)
        self._sym_count_lbl = QLabel('0 符号')
        self._sym_count_lbl.setObjectName('MutedLabel')
        w_head.addWidget(self._sym_count_lbl)
        wl.addLayout(w_head)

        add_row = QHBoxLayout()
        add_row.setSpacing(6)
        self._var_search = _SearchLineEdit()
        self._var_search.setPlaceholderText('点击或输入搜索变量（如 PDC_FML / speed / CarConFig）…')
        self._var_search.focused.connect(self._show_var_suggestions)
        self._var_search.textChanged.connect(self._variable_query_changed)
        self._var_search.move_down.connect(lambda: self._move_suggestion_cursor(1))
        self._var_search.move_up.connect(lambda: self._move_suggestion_cursor(-1))
        self._var_search.escape_pressed.connect(self._hide_var_suggestions)
        self._var_search.returnPressed.connect(self._commit_var_search)
        add_row.addWidget(self._var_search, 1)

        add_watch_btn = QPushButton('+ 监视')
        add_watch_btn.setToolTip('加入下方监视表并默认勾选曲线')
        add_watch_btn.clicked.connect(self._commit_var_search)
        add_row.addWidget(add_watch_btn)

        self._add_wpt_btn = QPushButton('')
        self._add_wpt_btn.setObjectName('GhostButton')
        self._add_wpt_btn.setFixedSize(30, 28)
        self._add_wpt_btn.setToolTip('为当前输入表达式添加全局写监视断点 (Watchpoint)')
        self._add_wpt_btn.clicked.connect(lambda: self._add_watchpoint_expression(self._var_search.text().strip()))
        add_row.addWidget(self._add_wpt_btn)
        browse = QPushButton('浏览…')
        browse.setToolTip('浏览全部变量、数组元素和指针成员')
        browse.clicked.connect(self._open_variable_browser)
        add_row.addWidget(browse)
        wl.addLayout(add_row)

        self._var_suggest_list = QListWidget()
        self._var_suggest_list.setAlternatingRowColors(True)
        self._var_suggest_list.setMaximumHeight(140)
        self._var_suggest_list.setVisible(False)
        self._var_suggest_list.itemClicked.connect(self._on_suggestion_picked)
        wl.addWidget(self._var_suggest_list)

        self._watch_tree = QTreeWidget()
        self._watch_tree.setHeaderLabels(['变量名', '当前值', '曲线'])
        self._watch_tree.setRootIsDecorated(True)
        self._watch_tree.setUniformRowHeights(True)
        self._watch_tree.setAlternatingRowColors(True)
        self._watch_tree.setMinimumHeight(160)
        header = self._watch_tree.header()
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(48)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self._watch_tree.setColumnWidth(0, 240)
        self._watch_tree.setColumnWidth(1, 140)
        self._watch_tree.setColumnWidth(2, 50)
        self._watch_tree.itemChanged.connect(self._on_watch_item_changed)
        self._watch_tree.itemExpanded.connect(self._watch_expanded)
        self._watch_tree.itemCollapsed.connect(self._watch_collapsed)
        self._watch_tree.itemDoubleClicked.connect(self._watch_activated)
        wl.addWidget(self._watch_tree, 1)

        watch_foot = QHBoxLayout()
        hint = QLabel(f'勾选“曲线”即同色绘制（最多 {_MAX_CURVE_CHANNELS} 路）')
        hint.setObjectName('MutedLabel')
        watch_foot.addWidget(hint, 1)
        rm_btn = QPushButton('移除选中')
        rm_btn.setObjectName('GhostButton')
        rm_btn.clicked.connect(self._remove_selected_watch)
        watch_foot.addWidget(rm_btn)
        wl.addLayout(watch_foot)

        # 局部变量表（显示第0帧入参与局部变量）
        local_title_row = QHBoxLayout()
        local_title = QLabel('当前栈帧局部变量与入参 (Frame #0)')
        local_title.setObjectName('SectionTitle')
        local_title_row.addWidget(local_title)
        local_title_row.addStretch(1)
        self._local_count_lbl = QLabel('0 变量')
        self._local_count_lbl.setObjectName('MutedLabel')
        local_title_row.addWidget(self._local_count_lbl)
        wl.addLayout(local_title_row)

        self._locals_tree = QTreeWidget()
        self._locals_tree.setHeaderLabels(['变量 / 参数', '类型', '数值'])
        self._locals_tree.setRootIsDecorated(False)
        self._locals_tree.setAlternatingRowColors(True)
        self._locals_tree.setMinimumHeight(110)
        self._locals_tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self._locals_tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self._locals_tree.header().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        wl.addWidget(self._locals_tree, 1)

        layout.addWidget(watch_card, 3)

        # ---- 2. 中断上下文、调用栈与 Watchpoint 变化卡 ----
        ctx_card = QFrame()
        ctx_card.setObjectName('Card')
        cl = QVBoxLayout(ctx_card)
        cl.setContentsMargins(12, 10, 12, 10)
        cl.setSpacing(6)

        c_head = QHBoxLayout()
        c_title = QLabel('调用栈与中断上下文')
        c_title.setObjectName('SectionTitle')
        c_head.addWidget(c_title)
        c_head.addStretch(1)
        self._stack_depth_lbl = QLabel('0 帧')
        self._stack_depth_lbl.setObjectName('MutedLabel')
        c_head.addWidget(self._stack_depth_lbl)
        cl.addLayout(c_head)

        self._stack_tree = QTreeWidget()
        self._stack_tree.setHeaderLabels(['帧', '函数', '源码位置'])
        self._stack_tree.setRootIsDecorated(False)
        self._stack_tree.setAlternatingRowColors(True)
        self._stack_tree.setMinimumHeight(100)
        self._stack_tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self._stack_tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self._stack_tree.header().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self._stack_tree.itemDoubleClicked.connect(self._on_stack_frame_activated)
        cl.addWidget(self._stack_tree, 1)

        self._loc_lbl = QLabel('停驻位置：未中断')
        self._loc_lbl.setObjectName('SecondaryLabel')
        self._loc_lbl.setWordWrap(True)
        cl.addWidget(self._loc_lbl)

        self._wpt_lbl = QLabel('Watchpoint 变化：—')
        self._wpt_lbl.setObjectName('MutedLabel')
        self._wpt_lbl.setWordWrap(True)
        cl.addWidget(self._wpt_lbl)

        self._trace_info_lbl = QLabel('诊断记录：未加载（可点上方“加载 .sqlite3”或直接启动调试）')
        self._trace_info_lbl.setObjectName('MutedLabel')
        self._trace_info_lbl.setWordWrap(True)
        cl.addWidget(self._trace_info_lbl)
        layout.addWidget(ctx_card, 2)
        return panel

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _register_shortcuts。
    def _register_shortcuts(self) -> None:
        """绑定标准 IDE 调试快捷键（F5/F6/F10/F11/Shift+F11/Shift+F5）。"""
        QShortcut(QKeySequence('F5'), self).activated.connect(self._on_run_or_continue)
        QShortcut(QKeySequence('F6'), self).activated.connect(lambda: self._send_debug_command('pause'))
        QShortcut(QKeySequence('F10'), self).activated.connect(lambda: self._send_debug_command('next'))
        QShortcut(QKeySequence('F11'), self).activated.connect(lambda: self._send_debug_command('step'))
        QShortcut(QKeySequence('Shift+F11'), self).activated.connect(lambda: self._send_debug_command('finish'))
        QShortcut(QKeySequence('Shift+F5'), self).activated.connect(self._stop_debug_session)

    # 阙华庭（Quehuating）维护核对点，关联实现 set_theme。
    def set_theme(self, mode: str) -> None:
        """同步整个调试工作台的主题与 SVG 线性图标颜色。"""
        self._theme_mode = mode
        p = get_palette(mode)
        self._run_btn.setIcon(svg_icon('play', '#FFFFFF', 14))
        self._pause_btn.setIcon(svg_icon('pause', p.text_secondary, 15))
        self._next_btn.setIcon(svg_icon('step_over', p.text_secondary, 16))
        self._step_btn.setIcon(svg_icon('step_into', p.text_secondary, 16))
        self._finish_btn.setIcon(svg_icon('step_out', p.text_secondary, 16))
        self._stop_btn.setIcon(svg_icon('stop', p.danger, 14))
        self._reload_src_btn.setIcon(svg_icon('refresh', p.text_secondary, 15))
        self._ask_ai_btn.setIcon(svg_icon('sparkles', p.accent, 14))
        self._load_trace_btn.setIcon(svg_icon('activity', p.text_secondary, 15))
        self._bp_del_btn.setIcon(svg_icon('trash', p.text_secondary, 14))
        self._fit_btn.setIcon(svg_icon('fit', p.text_secondary, 14))
        self._add_wpt_btn.setIcon(svg_icon('eye', p.accent, 15))
        self._code_viewer.set_theme(mode)
        self._waveform.set_theme(mode)

    # 阙华庭（Quehuating）维护核对点，关联实现 apply_settings。
    def apply_settings(self, settings: dict) -> None:
        """接收主窗口配置，活动会话期间延迟应用，退出后载入对应构建快照。"""
        if self._is_running():
            self._pending_settings = dict(settings)
            self.log_emitted.emit('[调试] 工程配置已保存，将在当前调试结束后应用。')
            return
        prev_repo = self._settings.get('repo')
        self._settings = dict(settings)
        if self._settings.get('repo') != prev_repo or (self._catalog is None and self._catalog_task is None):
            self.reload_catalog()

    # 阙华庭（Quehuating）维护核对点，关联实现 reload_catalog。
    def reload_catalog(self) -> None:
        """后台核验构建快照与源码，加载期间清除过期调试配置。"""
        if self._is_running() or self._closed_for_updates:
            return
        previous = self._catalog
        requested_repo = str(self._settings.get('repo', '') or '').strip()
        if self._catalog_task is None or getattr(self, '_catalog_loading_repo', None) != requested_repo:
            self._catalog_restore = (previous, list(self._breakpoints), list(self._watchpoints), dict(self._function_locations))
        self._catalog_loading_repo = requested_repo
        self._catalog = None
        self._workspace_files = {}
        self._loaded_source_stamp = None
        self._clear_debug_configuration()
        self._refresh_breakpoint_list()
        if self._catalog_task is not None:
            self._catalog_task.request_stop()
        repo = str(self._settings.get('repo', '') or '').strip()
        # 阙华庭（Quehuating）维护核对点，关联实现 load。
        def load():
            """耗时哈希、符号目录和降级源码扫描全部在后台执行。"""
            from source_debugger import load_source_catalog
            try:
                if not repo:
                    raise ValueError('请先选择工程目录')
                return {'catalog': load_source_catalog(repo), 'files': {}, 'error': ''}
            except Exception as error:
                files = {}
                for sub in ('PUBLIC_TARGET/USS_BASE', 'EthanQuay_EXAMPLE_MODEL/USS_BASE', 'ASWC'):
                    base = Path(repo) / sub
                    if not repo or not base.is_dir():
                        continue
                    for path in base.rglob('*'):
                        if worker.stopped.is_set():
                            return {}
                        if path.suffix.lower() in ('.c', '.h') and path.is_file():
                            relative = path.relative_to(Path(repo)).as_posix()
                            files[relative] = {'relative': relative, 'path': str(path), 'sha256': '', 'line_count': 0}
                            if len(files) >= 200:
                                break
                    break
                return {'catalog': None, 'files': files, 'error': str(error)}
        worker = TaskWorker(load)
        self._catalog_task = worker
        worker.succeeded.connect(self._catalog_loaded)
        worker.failed.connect(self.log_emitted)
        worker.finished.connect(self._catalog_finished)
        self._build_badge.setText('正在核验构建快照…')
        worker.start()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _catalog_loaded。
    def _catalog_loaded(self, result) -> None:
        """只应用当前工程后台结果并复用既有源码与符号显示。"""
        if self.sender() is not self._catalog_task or self._closed_for_updates:
            return
        self._catalog = result.get('catalog')
        previous, breakpoints, watchpoints, locations = self._catalog_restore
        if previous is not None and self._catalog is not None and all(
                previous.get(key) == self._catalog.get(key) for key in
                ('repo', 'manifest_sha256', 'source_digest', 'dll_sha256', 'global_variables_sha256')):
            self._breakpoints = breakpoints
            self._watchpoints = watchpoints
            self._function_locations = locations
        self._refresh_breakpoint_list()
        self._native_expanded_keys = []
        self._native_catalog = None
        if self._catalog is not None:
            self._workspace_files = dict(self._catalog['files'])
            digest = str(self._catalog.get('source_digest', ''))[:10]
            self._build_badge.setText(f'已绑定构建快照 · {digest}')
            self._set_state_pill('ok', f'● 构建已绑定 · {len(self._workspace_files)} 源文件')
            self._start_native_symbol_expand(self._catalog)
        else:
            self._workspace_files = result.get('files', {})
            self._build_badge.setText('未绑定宿主构建（仅只读浏览）')
            self._set_state_pill('warn', '● 未构建宿主 · 只读浏览')
            self.log_emitted.emit('[调试] 构建快照不可用：' + result.get('error', ''))
        self._sync_symbol_completer()
        self._src_count_lbl.setText(f'{len(self._workspace_files)} 文件')
        self._rebuild_file_tree()
        if self._workspace_files:
            relative = self._current_source if self._current_source in self._workspace_files else sorted(self._workspace_files)[0]
            self._open_source_file(relative)
        else:
            self._current_source = None
            self._code_path_lbl.setText('请选择源码文件')
            self._code_viewer.load_source('', '')
        self._sync_transport_buttons()

    # 来源比对定位到 _catalog_finished，项目维护署名为阙华庭（Quehuating）。
    def _catalog_finished(self) -> None:
        """后台加载实际结束后释放当前任务引用。"""
        if self.sender() is self._catalog_task:
            self._catalog_task = None

    # 阙华庭（Quehuating）维护核对点，关联实现 _clear_debug_configuration。
    def _clear_debug_configuration(self) -> None:
        """构建变化或加载失败时清除断点及解析位置，避免跨快照复用配置。"""
        self._breakpoints.clear()
        self._watchpoints.clear()
        self._function_locations.clear()
        self._stop_location = None

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _rebuild_file_tree。
    def _rebuild_file_tree(self) -> None:
        """按路径层级构建源码树并应用文件名关键词过滤。"""
        self._file_tree.clear()
        query = self._file_filter.text().strip().lower()
        folders: dict[tuple[str, ...], QTreeWidgetItem] = {}
        p = get_palette(self._theme_mode)
        code_icon = svg_icon('file_code', p.text_secondary, 14)

        for rel in sorted(self._workspace_files):
            if query and query not in rel.lower():
                continue
            parts = rel.split('/')
            parent_item = None
            for depth in range(len(parts) - 1):
                key = tuple(parts[:depth + 1])
                if key not in folders:
                    node = QTreeWidgetItem([parts[depth]])
                    if parent_item is None:
                        self._file_tree.addTopLevelItem(node)
                    else:
                        parent_item.addChild(node)
                    folders[key] = node
                parent_item = folders[key]
            leaf = QTreeWidgetItem([parts[-1]])
            leaf.setIcon(0, code_icon)
            leaf.setData(0, Qt.ItemDataRole.UserRole, rel)
            if parent_item is None:
                self._file_tree.addTopLevelItem(leaf)
            else:
                parent_item.addChild(leaf)

        if query:
            self._file_tree.expandAll()
        elif self._file_tree.topLevelItemCount() <= 4:
            self._file_tree.expandToDepth(1)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _on_file_item_clicked。
    def _on_file_item_clicked(self, item: QTreeWidgetItem, _column: int) -> None:
        """单击源码树文件节点打开对应只读源码。"""
        rel = item.data(0, Qt.ItemDataRole.UserRole)
        if rel:
            self._open_source_file(rel)

    # 来源比对定位到 _open_source_file，项目维护署名为阙华庭（Quehuating）。
    def _open_source_file(self, relative: str, focus_line: int | None = None) -> None:
        """读取编译快照文件内容并加载至 C 语法高亮源码编辑器。"""
        meta = self._workspace_files.get(relative)
        if not meta:
            return
        path = Path(meta['path'])
        try:
            info = path.stat()
        except OSError as error:
            self.log_emitted.emit(f'[源码] 读取 {relative} 失败：{error}')
            return
        stamp = (str(path), info.st_mtime_ns, info.st_size)
        if self._current_source == relative and self._loaded_source_stamp == stamp:
            lines = {bp['line'] for bp in self._breakpoints if bp.get('source') == relative}
            self._code_viewer.set_breakpoints(lines)
            active = self._stop_location.get('line') if self._stop_location and self._stop_location.get('source') == relative else None
            self._code_viewer.set_active_line(active)
            if focus_line:
                self._code_viewer.scroll_to_line(focus_line)
            return
        try:
            raw = path.read_bytes()
        except OSError as error:
            self.log_emitted.emit(f'[源码] 打开 {relative} 失败：{error}')
            return
        self._loaded_source_stamp = stamp
        text = None
        for enc in ('utf-8-sig', 'gb18030', 'latin-1'):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            text = raw.decode('utf-8', errors='replace')
        self._current_source = relative
        self._code_path_lbl.setText(relative)
        bp_lines = {bp['line'] for bp in self._breakpoints if bp.get('source') == relative}
        active_line = None
        if self._stop_location and self._stop_location.get('source') == relative:
            active_line = self._stop_location.get('line')
        self._code_viewer.load_source(relative, text, breakpoints=bp_lines, active_line=active_line)
        if focus_line:
            self._code_viewer.scroll_to_line(focus_line)

    # 阙华庭（Quehuating）维护核对点，关联实现 _find_in_source。
    def _find_in_source(self) -> None:
        """在当前打开的源码中查找下一个匹配文本。"""
        term = self._code_find.text().strip()
        if not term:
            return
        if not self._code_viewer.find(term):
            cursor = self._code_viewer.textCursor()
            cursor.movePosition(cursor.MoveOperation.Start)
            self._code_viewer.setTextCursor(cursor)
            self._code_viewer.find(term)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _toggle_breakpoint_on_line。
    def _toggle_breakpoint_on_line(self, line: int) -> None:
        """单击行号栏添加或移除当前快照文件的断点，停驻期间直接下发动态增删命令。"""
        if not self._current_source:
            return
        running = self._is_running()
        inferior_stopped = running and self._inferior_stopped
        if running and not inferior_stopped:
            QMessageBox.information(self, '目标运行中', '目标正在高速运行，请先暂停（F6）或命中断点后再增删断点。')
            return
        if self._catalog is None:
            QMessageBox.information(self, '尚未绑定宿主构建', '请先构建工程并刷新源码快照，再设置断点。')
            return
        meta = self._workspace_files.get(self._current_source)
        if not meta or not 1 <= line <= meta['line_count']:
            return
        existing = next(
            (bp for bp in self._breakpoints if bp.get('source') == self._current_source and bp['line'] == line),
            None,
        )
        if running and inferior_stopped:
            if existing is not None:
                self._send_debug_command('delete_breakpoint', breakpoint={
                    'kind': 'line',
                    'source': self._current_source,
                    'line': int(line),
                })
            else:
                self._send_debug_command('insert_breakpoint', breakpoint={
                    'kind': 'line',
                    'source': self._current_source,
                    'line': int(line),
                    'sha256': meta.get('sha256', ''),
                })
            return

        if existing is not None:
            self._breakpoints.remove(existing)
        else:
            self._breakpoints.append({
                'source': self._current_source,
                'line': int(line),
                'sha256': meta.get('sha256', ''),
            })
            self._breakpoints.sort(key=lambda item: (item.get('source', ''), item.get('line', 0)))
        bp_lines = {bp['line'] for bp in self._breakpoints if bp.get('source') == self._current_source}
        self._code_viewer.set_breakpoints(bp_lines)
        self._refresh_breakpoint_list()

    # 阙华庭（Quehuating）维护核对点，关联实现 _add_function_breakpoint。
    def _add_function_breakpoint(self) -> None:
        """添加去重的C函数断点，停驻期间直接下发动态添加命令。"""
        running = self._is_running()
        inferior_stopped = running and self._inferior_stopped
        if running and not inferior_stopped:
            QMessageBox.information(self, '目标运行中', '目标正在高速运行，请先暂停（F6）后再添加函数断点。')
            return
        if self._catalog is None:
            QMessageBox.information(self, '尚未绑定宿主构建', '请先构建工程并刷新源码快照，再设置函数断点。')
            return
        from source_debugger import SourceDebugError, validate_function_name
        try:
            name = validate_function_name(self._function_input.text().strip())
        except SourceDebugError as exc:
            QMessageBox.warning(self, '函数名无效', str(exc))
            return
        if running and inferior_stopped:
            self._send_debug_command('insert_breakpoint', breakpoint={'kind': 'function', 'function': name})
            self._function_input.clear()
            return

        if not any(bp.get('function') == name for bp in self._breakpoints):
            self._breakpoints.append({'kind': 'function', 'function': name})
            self._refresh_breakpoint_list()
        self._function_input.clear()

    # 来源比对定位到 _add_watchpoint_expression，项目维护署名为阙华庭（Quehuating）。
    def _add_watchpoint_expression(self, expression: str) -> None:
        """校验并添加全局变量写监视断点（Watchpoint）。"""
        expr = expression.strip()
        if not expr:
            return
        if self._is_running():
            QMessageBox.information(self, '配置已锁定', '调试会话运行中不能修改 Watchpoint。')
            return
        if self._catalog is not None:
            try:
                from source_debugger import _global_root
                root = _global_root(expr)
                if root not in self._catalog['globals']:
                    QMessageBox.warning(self, '符号不在当前 DLL', f'全局符号「{root}」未在当前活动 DLL 符号表中找到。')
                    return
            except Exception as exc:
                QMessageBox.warning(self, 'Watchpoint 表达式无效', str(exc))
                return
        if not any(w['expression'] == expr for w in self._watchpoints):
            self._watchpoints.append({'expression': expr})
            self._refresh_breakpoint_list()
            self.log_emitted.emit(f'[调试] 已添加全局 Watchpoint：{expr}')

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _refresh_breakpoint_list。
    def _refresh_breakpoint_list(self) -> None:
        """同步左侧断点与 Watchpoint 汇总列表。"""
        self._bp_list.clear()
        for bp in self._breakpoints:
            if bp.get('kind') == 'function':
                item = QListWidgetItem(f"● {bp['function']}()")
                item.setData(Qt.ItemDataRole.UserRole, ('function', bp['function']))
                item.setToolTip('启动后解析函数位置，解析完成后双击定位源码')
                self._bp_list.addItem(item)
                continue
            name = Path(bp['source']).name
            offset_text = ''
            locations = bp.get('locations') or []
            if locations and isinstance(locations[0], dict) and locations[0].get('relocated'):
                res_line = locations[0].get('resolved_line', bp['line'])
                diff = locations[0].get('line_offset', res_line - bp['line'])
                offset_text = f" ↷ 第{res_line}行 ({'+' if diff > 0 else ''}{diff})"
            item = QListWidgetItem(f"● {name}:{bp['line']}{offset_text}")
            item.setData(Qt.ItemDataRole.UserRole, ('bp', bp['source'], bp['line']))
            item.setToolTip(f"{bp['source']}:{bp['line']}{offset_text}")
            self._bp_list.addItem(item)
        for wpt in self._watchpoints:
            item = QListWidgetItem(f"👁 {wpt['expression']}")
            item.setData(Qt.ItemDataRole.UserRole, ('wpt', wpt['expression'], 0))
            self._bp_list.addItem(item)

    # 来源比对定位到 _on_bp_activated，项目维护署名为阙华庭（Quehuating）。
    def _on_bp_activated(self, item: QListWidgetItem) -> None:
        """双击断点项直接跳转到对应源码文件及行号。"""
        payload = item.data(Qt.ItemDataRole.UserRole)
        if payload and payload[0] == 'bp':
            self._open_source_file(payload[1], focus_line=payload[2])
        elif payload and payload[0] == 'function':
            locations = self._function_locations.get(payload[1], [])
            if locations:
                self._open_source_file(locations[0]['source'], focus_line=locations[0]['line'])
            else:
                self.log_emitted.emit('[调试] 函数位置将在启动调试、加载 DLL 符号后解析。')

    # 阙华庭（Quehuating）维护核对点，关联实现 _remove_selected_breakpoint。
    def _remove_selected_breakpoint(self) -> None:
        """移除左侧列表当前选中的断点或 Watchpoint，停驻期间直接下发动态删除命令。"""
        running = self._is_running()
        inferior_stopped = running and self._inferior_stopped
        if running and not inferior_stopped:
            QMessageBox.information(self, '目标运行中', '目标正在高速运行，请先暂停（F6）后再删除断点。')
            return
        item = self._bp_list.currentItem()
        if item is None:
            return
        payload = item.data(Qt.ItemDataRole.UserRole)
        if not payload:
            return
        if running and inferior_stopped:
            if payload[0] == 'bp':
                self._send_debug_command('delete_breakpoint', breakpoint={
                    'kind': 'line',
                    'source': payload[1],
                    'line': int(payload[2]),
                })
            elif payload[0] == 'function':
                self._send_debug_command('delete_breakpoint', breakpoint={
                    'kind': 'function',
                    'function': payload[1],
                })
            elif payload[0] == 'wpt':
                QMessageBox.information(self, 'Watchpoint 锁定', 'Watchpoint 不支持运行期动态移除，请在下次启动前调整。')
            return

        if payload[0] == 'bp':
            self._breakpoints = [
                bp for bp in self._breakpoints if not (bp.get('source') == payload[1] and bp['line'] == payload[2])
            ]
            if self._current_source == payload[1]:
                self._code_viewer.set_breakpoints(
                    {bp['line'] for bp in self._breakpoints if bp.get('source') == self._current_source}
                )
        elif payload[0] == 'function':
            self._breakpoints = [bp for bp in self._breakpoints if bp.get('function') != payload[1]]
            self._function_locations.pop(payload[1], None)
        elif payload[0] == 'wpt':
            self._watchpoints = [w for w in self._watchpoints if w['expression'] != payload[1]]
        self._refresh_breakpoint_list()

    # ------------------------------------------------------------------ #
    # 变量监视表 & 多通道曲线示波器联动                                      #
    # ------------------------------------------------------------------ #

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _start_native_symbol_expand。
    def _start_native_symbol_expand(self, catalog: dict) -> None:
        """启动后台线程展开 global_variables.json 的全部成员键；旧线程安全取消并保留引用至结束。"""
        if self._symbol_worker is not None and self._symbol_worker.isRunning():
            self._symbol_worker.request_cancel()
        build_dir = str(catalog.get('build_dir', '') or '')
        dll_sha = str(catalog.get('dll_sha256', '') or '')
        if not build_dir:
            return
        worker = _SymbolExpandWorker(build_dir, dll_sha)
        worker.symbols_ready.connect(self._on_native_symbols_ready)
        worker.failed.connect(self.log_emitted)
        worker.finished.connect(lambda w=worker: self._retire_symbol_worker(w))
        self._active_symbol_workers.append(worker)
        self._symbol_worker = worker
        worker.start()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _retire_symbol_worker。
    def _retire_symbol_worker(self, worker: _SymbolExpandWorker) -> None:
        """后台符号线程正常结束后安全释放引用。"""
        if worker in self._active_symbol_workers:
            self._active_symbol_workers.remove(worker)
        if self._symbol_worker is worker:
            self._symbol_worker = None
        worker.deleteLater()

    # 来源比对定位到 _on_native_symbols_ready，项目维护署名为阙华庭（Quehuating）。
    def _on_native_symbols_ready(self, dll_sha: str, symbols) -> None:
        """采用与DLL绑定的完整目录，包含静态变量及原有安全指针解引用。"""
        if self._catalog is None or str(self._catalog.get('dll_sha256', '')) != dll_sha:
            return
        if self.sender() is not None and self.sender() is not self._symbol_worker:
            return
        self._native_catalog = symbols if hasattr(symbols, 'entries') else None
        self._native_expanded_keys = symbols.entries.keys() if self._native_catalog is not None else symbols
        self._sync_symbol_completer()
        self.log_emitted.emit(f'[调试] 原生变量目录就绪：共 {len(self._native_expanded_keys):,} 个符号')

    # 阙华庭（Quehuating）维护核对点，关联实现 _track_variable_worker。
    def _track_variable_worker(self, worker):
        """页面持有所有目录与查询线程，关闭时等待它们实际退出。"""
        self._variable_workers.add(worker)
        worker.finished.connect(lambda: self._variable_workers.discard(worker))

    # 来源比对定位到 _sync_symbol_completer，项目维护署名为阙华庭（Quehuating）。
    def _sync_symbol_completer(self) -> None:
        """后台合并完整原生目录与历史元数据，建立一次父子索引供惰性展开。"""
        from .variable_browser import VariableDirectory
        reader = self._trace_reader
        variables = getattr(reader, 'variables', ())
        trace_keys = getattr(reader, 'keys', ())
        historical = getattr(reader, 'native_catalog', None)
        catalogs = tuple(catalog for catalog in (historical, self._native_catalog) if catalog is not None)
        roots = tuple((self._catalog or {}).get('globals', {}))
        extras = (*trace_keys, *_RECOMMENDED_VARS, *self._native_expanded_keys)
        old = getattr(self, '_index_worker', None)
        if old is not None:
            old.request_stop()
        self._index_worker = None
        asynchronous = sum(len(catalog.entries) for catalog in catalogs) + len(extras) > 4000
        # 来源比对定位到 build，项目维护署名为阙华庭（Quehuating）。
        def build():
            """工作线程拥有完整索引构建，输入为固定快照的只读类型信息。"""
            return VariableDirectory(variables, catalogs, roots, extras,
                                     worker.stopped.is_set if asynchronous else lambda: False)
        if asynchronous:
            worker = TaskWorker(build)
            self._index_worker = worker
            self._track_variable_worker(worker)
            worker.succeeded.connect(self._index_loaded)
            worker.finished.connect(self._index_finished)
            worker.failed.connect(self.log_emitted)
            self._sym_count_lbl.setText('正在建立完整变量目录…')
            worker.start()
        else:
            self._apply_variable_directory(build())

    # 阙华庭（Quehuating）维护核对点，关联实现 _apply_variable_directory。
    def _apply_variable_directory(self, directory):
        """更新只读目录并保持已选择监视项，已有中文标签按可见项显示。"""
        if self._search_worker is not None:
            self._search_worker.request_stop()
            self._search_worker = None
        self._variable_directory = directory
        self._symbol_index = directory.index
        self._sym_count_lbl.setText(f'{len(directory.items):,} 符号')
        self._rebuild_watch_table()
        if self._variable_browser is not None:
            self._variable_browser.set_directory(directory)
        if self._var_suggest_list.isVisible():
            self._update_var_suggestions()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _index_loaded。
    def _index_loaded(self, directory):
        """只接收当前工程快照的后台结果。"""
        if self.sender() is self._index_worker and not self._closed_for_updates:
            self._apply_variable_directory(directory)

    # 来源比对定位到 _index_finished，项目维护署名为阙华庭（Quehuating）。
    def _index_finished(self):
        """当前目录构建完成后解除引用，旧构建完成不影响新任务。"""
        if self.sender() is self._index_worker:
            self._index_worker = None

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _open_variable_browser。
    def _open_variable_browser(self):
        """打开完整分页选择器，可逐层展开或按名称、中文和源文件查找。"""
        if self._variable_directory is None:
            self.log_emitted.emit('[变量] 完整变量目录正在加载，请稍后重试')
            return
        if self._variable_browser is None:
            from .variable_browser import VariableBrowser
            browser = VariableBrowser(self._variable_directory, self)
            self._variable_browser = browser
            browser.watch_requested.connect(self.add_watch_variable)
            browser.watch_batch_requested.connect(self.add_watch_variables)
            browser.finished.connect(self._variable_browser_closed)
        self._variable_browser.show()
        self._variable_browser.raise_()

    # 阙华庭（Quehuating）维护核对点，关联实现 _variable_browser_closed。
    def _variable_browser_closed(self):
        """关闭后释放选择器，后台查询由线程登记持有至退出。"""
        browser, self._variable_browser = self._variable_browser, None
        if browser is not None:
            browser.deleteLater()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _clear_search_silently。
    def _clear_search_silently(self) -> None:
        """静默清空搜索框并停止防抖定时器，防止 55ms 后候选框幽灵回弹。"""
        self._suggest_timer.stop()
        if self._search_worker is not None:
            self._search_worker.request_stop()
            self._search_worker = None
        self._var_search.blockSignals(True)
        try:
            self._var_search.clear()
        finally:
            self._var_search.blockSignals(False)
        self._var_suggest_list.setVisible(False)
        self._pending_search_commit = False

    # 来源比对定位到 _show_var_suggestions，项目维护署名为阙华庭（Quehuating）。
    def _show_var_suggestions(self) -> None:
        """聚焦搜索框时立即刷新并展示变量候选抽屉。"""
        self._suggest_timer.stop()
        self._update_var_suggestions()
        self._var_suggest_list.setVisible(self._var_suggest_list.count() > 0)

    # 来源比对定位到 _hide_var_suggestions，项目维护署名为阙华庭（Quehuating）。
    def _hide_var_suggestions(self) -> None:
        """收起变量候选抽屉并取消挂起的防抖刷新。"""
        self._suggest_timer.stop()
        self._var_suggest_list.setVisible(False)
        if self._search_worker is not None:
            self._search_worker.request_stop()
            self._search_worker = None

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _move_suggestion_cursor。
    def _move_suggestion_cursor(self, step: int) -> None:
        """通过键盘上下方向键在候选变量列表中移动选中行。"""
        if not self._var_suggest_list.isVisible():
            self._show_var_suggestions()
            return
        count = self._var_suggest_list.count()
        if count <= 0:
            return
        row = self._var_suggest_list.currentRow()
        next_row = 0 if row < 0 else (row + step) % count
        self._var_suggest_list.setCurrentRow(next_row)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _query_symbol_suggestions。
    def _query_symbol_suggestions(self, query: str, limit: int = _MAX_SUGGESTIONS) -> list[tuple[str, str]]:
        """毫秒级排序检索变量候选：空输入优先展示常用观测与顶层符号，非空按前缀/段首/子串分层排序。"""
        tokens = [tok for tok in query.strip().lower().split() if tok]
        if not tokens:
            return [(key, tag) for key, _low, tag, _pri in self._symbol_index[:limit]]

        first_tok = tokens[0]
        buckets: list[list[tuple[str, str]]] = [[], [], [], []]
        for key, low, tag, pri in self._symbol_index:
            if not all(tok in low for tok in tokens):
                continue
            tail = low.rsplit('.', 1)[-1]
            if low.startswith(first_tok) or tail.startswith(first_tok):
                rank = 0 if pri <= 1 else 1
            else:
                rank = 2 if pri <= 2 else 3
            buckets[rank].append((key, tag))
            if rank == 0 and len(buckets[0]) >= limit:
                break

        results: list[tuple[str, str]] = []
        for bucket in buckets:
            for item in bucket:
                results.append(item)
                if len(results) >= limit:
                    return results
        return results

    # 来源比对定位到 _variable_query_changed，项目维护署名为阙华庭（Quehuating）。
    def _variable_query_changed(self, text):
        """输入变化立即作废旧搜索与回车意图，防抖只控制新查询启动。"""
        self._pending_search_commit = False
        if self._search_worker is not None:
            self._search_worker.request_stop()
            self._search_worker = None
        self._var_suggest_list.clear()
        self._suggest_timer.start()

    # 来源比对定位到 _update_var_suggestions，项目维护署名为阙华庭（Quehuating）。
    def _update_var_suggestions(self) -> None:
        """完整目录查询在后台执行，最近40项用于快捷选择，其余可分页浏览。"""
        if self._closed_for_updates:
            return
        if self._search_worker is not None:
            self._search_worker.request_stop()
            self._search_worker = None
        query = self._var_search.text().strip()
        directory = self._variable_directory
        if directory is None:
            self._show_suggestion_rows(self._query_symbol_suggestions(query))
            return
        if len(directory.items) <= 4000:
            self._show_suggestion_rows([(key, directory.items[key].source)
                                        for key in directory.search(query, limit=_MAX_SUGGESTIONS)['keys']])
            return
        worker = TaskWorker(lambda: directory.search(query, limit=_MAX_SUGGESTIONS,
                                                      cancelled=worker.stopped.is_set))
        worker.query = query
        self._search_worker = worker
        self._track_variable_worker(worker)
        worker.succeeded.connect(self._search_loaded)
        worker.finished.connect(self._search_finished)
        worker.failed.connect(self.log_emitted)
        self._var_suggest_list.clear()
        worker.start()

    # 来源比对定位到 _search_loaded，项目维护署名为阙华庭（Quehuating）。
    def _search_loaded(self, result):
        """快速连续输入时丢弃旧查询，显示完整匹配数量及有界快捷候选。"""
        if (self.sender() is self._search_worker and not self._closed_for_updates and
                self._search_worker.query == self._var_search.text().strip()):
            self._show_suggestion_rows([(key, self._variable_directory.items[key].source)
                                        for key in result['keys']])
            self._var_suggest_list.setToolTip(
                f"匹配 {result['total']:,} 项，快捷列表显示前 {_MAX_SUGGESTIONS} 项，可打开浏览查看全部")
            if self._pending_search_commit == (self._search_worker.query, id(self._variable_directory)):
                self._pending_search_commit = False
                if result['keys']:
                    key = result['keys'][0]
                    self._clear_search_silently()
                    self.add_watch_variable(key, plot=True)
                else:
                    self.log_emitted.emit('[变量] 没有匹配的已登记变量，请在浏览中核对名称')

    # 来源比对定位到 _search_finished，项目维护署名为阙华庭（Quehuating）。
    def _search_finished(self):
        """查询结束后只解除本轮引用。"""
        if self.sender() is self._search_worker:
            self._search_worker = None

    # 来源比对定位到 _show_suggestion_rows，项目维护署名为阙华庭（Quehuating）。
    def _show_suggestion_rows(self, matches):
        """只创建可见候选控件，完整名称与已有中文说明放入提示。"""
        self._var_suggest_list.clear()
        directory = self._variable_directory
        for key, tag in matches:
            info = directory.items.get(key) if directory is not None else None
            label = info.label if info is not None else ''
            item = QListWidgetItem(key + (f'  {label}' if label and label != key else '') + f'  [{tag}]')
            item.setData(Qt.ItemDataRole.UserRole, key)
            item.setToolTip(directory.tooltip(key) if directory is not None else key)
            self._var_suggest_list.addItem(item)
        if matches:
            self._var_suggest_list.setCurrentRow(0)
        self._var_suggest_list.setVisible(bool(matches) and
                                         (self._var_search.hasFocus() or bool(self._var_search.text().strip())))

    # 阙华庭（Quehuating）维护核对点，关联实现 _on_suggestion_picked。
    def _on_suggestion_picked(self, item: QListWidgetItem) -> None:
        """单击候选变量立即加入监视表并绑定曲线，同时静默清空搜索框收起抽屉。"""
        key = item.data(Qt.ItemDataRole.UserRole)
        if key:
            self._clear_search_silently()
            self.add_watch_variable(str(key), plot=True)

    # 阙华庭（Quehuating）维护核对点，关联实现 _commit_var_search。
    def _commit_var_search(self) -> None:
        """回车或点「+ 监视」前先同步最新筛选结果，消除 55ms 防抖竞态。"""
        raw = self._var_search.text().strip()
        if self._suggest_timer.isActive():
            self._suggest_timer.stop()
            self._update_var_suggestions()
        if self._search_worker is not None:
            directory = self._variable_directory
            if directory is None or raw not in directory.items:
                self._pending_search_commit = (raw, id(directory))
                return
        selected = self._var_suggest_list.currentItem() if not self._var_suggest_list.isHidden() else None
        key = ''
        if selected is not None:
            cand = str(selected.data(Qt.ItemDataRole.UserRole) or '')
            if self._variable_directory is not None or not raw or all(tok in cand.lower() for tok in raw.lower().split()):
                key = cand
        if not key and raw:
            key = raw
        if not key:
            self._show_var_suggestions()
            return
        self._clear_search_silently()
        self.add_watch_variable(key, plot=True)

    # 来源比对定位到 _add_watch_from_code，项目维护署名为阙华庭（Quehuating）。
    def _add_watch_from_code(self, ident: str) -> None:
        """由源码右键菜单将标识符加入监视表；若 Trace 中存在带前缀匹配则优先匹配。"""
        self.add_watch_variable(ident, plot=True)

    # 来源比对定位到 _is_plottable_key，项目维护署名为阙华庭（Quehuating）。
    def _is_plottable_key(self, key: str) -> bool:
        """判断变量是否可绘制数值曲线（排除结构体/联合体/数组等非标量容器）。"""
        if self._variable_directory is not None and key in self._variable_directory.items:
            kind = self._variable_directory.items[key].kind
            if kind in ('struct', 'union', 'array', 'void', 'function', 'unsupported', 'text'):
                return False
        if self._trace_reader is not None and self._trace_reader.native_catalog is not None:
            entry = self._trace_reader.native_catalog.entries.get(key)
            if entry is not None:
                _, node = self._trace_reader.native_catalog.actual(entry['type'])
                if node.get('kind') in ('struct', 'union', 'array', 'void', 'function', 'unsupported'):
                    return False
        val = self._last_values.get(key)
        if isinstance(val, str):
            return False
        return True

    # 阙华庭（Quehuating）维护核对点，关联实现 add_watch_variable。
    def add_watch_variable(self, key: str, plot: bool = True, *, refresh: bool = True) -> None:
        """添加变量到监视表；始终保证即时可见，已载入 Trace 时自动对齐真实键并保护非标量容器。"""
        cleaned = str(key or '').strip()
        if not cleaned:
            return
        resolved = cleaned
        if self._trace_reader is not None and cleaned not in self._trace_reader.key_indexes:
            if f'global.{cleaned}' in self._trace_reader.key_indexes:
                resolved = f'global.{cleaned}'
            else:
                match = next(
                    (k for k in self._trace_reader.keys if k.endswith('.' + cleaned) or k.endswith(':' + cleaned)),
                    None,
                )
                if match:
                    resolved = match
        if resolved not in self._watch_keys:
            if len(self._watch_keys) >= 3000:
                self.log_emitted.emit('[变量] 当前监视项已达3000项，请移除部分监视后再添加')
                return
            self._watch_keys.append(resolved)
        can_plot = plot and self._is_plottable_key(resolved)
        if can_plot and resolved not in self._curve_keys and len(self._curve_keys) < _MAX_CURVE_CHANNELS:
            self._curve_keys.append(resolved)
        if not refresh:
            return
        if self._cursor_ms is not None:
            self._refresh_values_at(self._cursor_ms)
        else:
            self._rebuild_watch_table()
        # 刷新取值后再复核一次，若取回的值是结构体字符串则移出曲线通道，避免无效折线
        if resolved in self._curve_keys and not self._is_plottable_key(resolved):
            self._curve_keys.remove(resolved)
            self._rebuild_watch_table()
        self._refresh_waveform()

    # 来源比对定位到 add_watch_variables，项目维护署名为阙华庭（Quehuating）。
    def add_watch_variables(self, selected):
        """一批变量合并更新一次树和曲线，复用单项校验及通道限制。"""
        for key, plot in selected:
            self.add_watch_variable(key, plot=plot, refresh=False)
        self._refresh_watch_members()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _refresh_watch_members。
    def _refresh_watch_members(self):
        """在Qt节点事件返回后再重建，防止删除仍被事件栈使用的条目。"""
        if self._closed_for_updates:
            return
        self._rebuild_watch_table()
        if self._cursor_ms is not None:
            self._refresh_values_at(self._cursor_ms)
        self._refresh_waveform()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _remove_selected_watch。
    def _remove_selected_watch(self) -> None:
        """移除监视表中当前选中的变量并同步更新下方曲线。"""
        item = self._watch_tree.currentItem()
        if item is None:
            return
        key = item.data(0, Qt.ItemDataRole.UserRole)
        if key in self._watch_keys:
            self._watch_keys.remove(key)
        if key in self._curve_keys:
            self._curve_keys.remove(key)
        self._rebuild_watch_table()
        self._refresh_waveform()

    # 来源比对定位到 _channel_color，项目维护署名为阙华庭（Quehuating）。
    def _channel_color(self, key: str) -> str | None:
        """返回已勾选曲线变量的 1:1 通道颜色，未勾选返回 None。"""
        if key not in self._curve_keys:
            return None
        return CHANNEL_COLORS[self._curve_keys.index(key) % len(CHANNEL_COLORS)]

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _rebuild_watch_table。
    def _rebuild_watch_table(self) -> None:
        """保持展开状态，仅在结构变化时重建有界节点，其余刷新只更新值。"""
        directory = self._variable_directory
        signature = (tuple(self._watch_keys), tuple(self._curve_keys), id(directory),
                     frozenset(self._expanded_watch_keys), tuple(self._watch_children_pages.items()))
        self._updating_watch_table = True
        self._watch_tree.blockSignals(True)
        self._watch_tree.setUpdatesEnabled(False)
        try:
            if signature != self._watch_tree_signature:
                selected = self._watch_tree.currentItem()
                selected_key = selected.data(0, Qt.ItemDataRole.UserRole) if selected is not None else None
                self._watch_tree.clear()
                self._watch_items = {}
                self._watch_visible_count = 0
                self._remaining_watch_roots = len(self._watch_keys)
                for key in self._watch_keys:
                    self._remaining_watch_roots -= 1
                    self._insert_watch_item(None, key, 0)
                self._watch_tree_signature = signature
                if selected_key in self._watch_items:
                    self._watch_tree.setCurrentItem(self._watch_items[selected_key][0])
            p = get_palette(self._theme_mode)
            for key, items in self._watch_items.items():
                value = self._last_values.get(key)
                details = self._value_details.get(key, {})
                text = details.get('display')
                if text is None:
                    text = _format_number(value) if isinstance(value, (int, float, bool)) else str(value) if value is not None else '—'
                for item in items:
                    item.setText(1, text)
                    item.setToolTip(1, details.get('status', '') or text)
                    changed = key in self._prev_values and self._prev_values[key] != value and value is not None
                    item.setBackground(1, QBrush(QColor(p.accent_soft)) if changed else QBrush())
        finally:
            self._watch_tree.setUpdatesEnabled(True)
            self._watch_tree.blockSignals(False)
            self._updating_watch_table = False

    # 来源比对定位到 _insert_watch_item，项目维护署名为阙华庭（Quehuating）。
    def _insert_watch_item(self, parent, key, depth):
        """惰性创建监视节点，每层成员分页，容器保留展开入口。"""
        directory = self._variable_directory
        info = directory.items.get(key) if directory is not None else None
        label = key
        if parent is not None:
            parent_key = parent.data(0, Qt.ItemDataRole.UserRole)
            label = key[len(parent_key):] if key.startswith(parent_key) else key
        item = QTreeWidgetItem([label, '—', ''])
        item.setData(0, Qt.ItemDataRole.UserRole, key)
        item.setToolTip(0, directory.tooltip(key) if directory is not None else key)
        self._watch_items.setdefault(key, []).append(item)
        self._watch_visible_count += 1
        if parent is None:
            self._watch_tree.addTopLevelItem(item)
        else:
            parent.addChild(item)
        color = self._channel_color(key)
        if color is not None:
            item.setIcon(0, _dot_icon(color))
        if self._is_plottable_key(key):
            item.setCheckState(2, Qt.CheckState.Checked if color else Qt.CheckState.Unchecked)
        children = directory.children.get(key, ()) if directory is not None else ()
        if children:
            if key in self._expanded_watch_keys and depth < 16:
                count = min(len(children), self._watch_children_pages.get(key, 200))
                for child in children[:count]:
                    if self._watch_visible_count >= 3000 - self._remaining_watch_roots:
                        break
                    self._insert_watch_item(item, child, depth + 1)
                shown = item.childCount()
                if shown < len(children):
                    more = QTreeWidgetItem([f'双击加载更多，剩余 {len(children) - shown} 项'])
                    more.setData(0, Qt.ItemDataRole.UserRole + 1, key)
                    item.addChild(more)
                item.setExpanded(True)
            else:
                item.addChild(QTreeWidgetItem(['展开查看成员…']))
        return item

    # 阙华庭（Quehuating）维护核对点，关联实现 _watch_expanded。
    def _watch_expanded(self, item):
        """展开时只请求当前可见成员的历史值。"""
        key = item.data(0, Qt.ItemDataRole.UserRole)
        if key:
            self._expanded_watch_keys.add(key)
            self._member_refresh_timer.start(0)

    # 阙华庭（Quehuating）维护核对点，关联实现 _watch_collapsed。
    def _watch_collapsed(self, item):
        """折叠后停止请求隐藏成员，已选曲线继续保留。"""
        key = item.data(0, Qt.ItemDataRole.UserRole)
        if key:
            self._expanded_watch_keys.discard(key)
            self._member_refresh_timer.start(0)

    # 来源比对定位到 _watch_activated，项目维护署名为阙华庭（Quehuating）。
    def _watch_activated(self, item, column):
        """数组成员按需追加，达到显示容量时可打开结构浏览聚焦。"""
        key = item.data(0, Qt.ItemDataRole.UserRole + 1)
        if key:
            if sum(len(items) for items in self._watch_items.values()) >= 3000:
                self._open_variable_browser()
                return
            self._watch_children_pages[key] = self._watch_children_pages.get(key, 200) + 200
            self._member_refresh_timer.start(0)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _on_watch_item_changed。
    def _on_watch_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        """勾选/取消监视表的「曲线」列时即时同步示波器通道与同色圆点。"""
        if self._updating_watch_table or column != 2:
            return
        key = item.data(0, Qt.ItemDataRole.UserRole)
        checked = item.checkState(2) == Qt.CheckState.Checked
        if checked:
            if not self._is_plottable_key(key):
                QMessageBox.information(self, '非标量变量无法绘图', f'「{key}」是结构体/联合体/数组容器，请搜索并添加其具体标量成员进行曲线绘制。')
                self._member_refresh_timer.start(0)
                return
            if key not in self._curve_keys:
                if len(self._curve_keys) >= _MAX_CURVE_CHANNELS:
                    QMessageBox.information(self, '曲线通道已满', f'同屏最多同时显示 {_MAX_CURVE_CHANNELS} 路曲线，请先取消其他通道。')
                    self._member_refresh_timer.start(0)
                    return
                self._curve_keys.append(key)
        elif key in self._curve_keys:
            self._curve_keys.remove(key)
        self._member_refresh_timer.start(0)

    # 来源比对定位到 _pick_trace_file，项目维护署名为阙华庭（Quehuating）。
    def _pick_trace_file(self) -> None:
        """选择历史交互诊断记录 .sqlite3 并载入变量与曲线。"""
        out_dir = str(self._settings.get('output', '') or '')
        picked, _ = QFileDialog.getOpenFileName(self, '选择交互诊断记录', out_dir, 'SQLite 诊断记录 (*.sqlite3)')
        if picked:
            self.load_trace_file(Path(picked))

    # 阙华庭（Quehuating）维护核对点，关联实现 load_trace_file。
    def load_trace_file(self, path: Path, *, silent: bool = False) -> None:
        """后台打开诊断记录，切换记录时丢弃旧线程返回的结果。"""
        self._close_trace_reader()
        self._trace_path = Path(path)
        self._trace_info_lbl.setText('正在加载诊断记录：' + self._trace_path.name)
        self._trace_silent = silent
        generation = self._trace_generation
        worker = _TraceReadWorker(self._trace_path, generation)
        worker.opened.connect(self._on_trace_opened)
        worker.bounds_ready.connect(self._on_trace_bounds)
        worker.public_navigation_ready.connect(self._public_navigation_result)
        worker.values_ready.connect(self._on_trace_values)
        worker.value_details_ready.connect(self._on_trace_value_details)
        worker.curve_ready.connect(self._on_trace_curve)
        worker.failed.connect(self._on_trace_error)
        worker.finished.connect(lambda w=worker: self._retire_trace_worker(w))
        self._trace_worker = worker
        worker.start()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _retire_trace_worker。
    def _retire_trace_worker(self, worker: _TraceReadWorker) -> None:
        """后台连接关闭后移除线程引用，允许失败后重新加载。"""
        if worker in self._retired_trace_workers:
            self._retired_trace_workers.remove(worker)
        if self._trace_worker is worker:
            self._trace_worker = None
        worker.deleteLater()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _close_trace_reader。
    def _close_trace_reader(self) -> None:
        """取消旧Trace请求，由其所属线程关闭SQLite连接。"""
        self._trace_generation += 1
        self._public_stop_playback()
        self._public_curve_refresh_timer.stop()
        self._public_curve_overview = None
        self._public_navigation_sequence += 1
        for public_button in (self._public_play, self._public_step_sample, self._public_next_event):
            public_button.setEnabled(False)
        if getattr(self, '_index_worker', None) is not None:
            self._index_worker.request_stop()
            self._index_worker = None
        if self._search_worker is not None:
            self._search_worker.request_stop()
            self._search_worker = None
        self._pending_search_commit = False
        self._variable_directory = None
        self._symbol_index = []
        if self._variable_browser is not None:
            self._variable_browser.reject()
        self._trace_refresh_timer.stop()
        self._trace_curve_request = None
        self._public_curve_cache = None
        self._public_curve_request_frames.clear()
        self._public_curve_requested_windows = None
        self._waveform._public_y_ranges.clear()
        self._trace_reader = None
        self._trace_bounds = None
        self._value_details.clear()
        self._last_values.clear()
        self._prev_values.clear()
        self._cursor_ms = None
        if not self._closed_for_updates:
            self._waveform.set_series([])
            self._legend_label.clear()
            self._trace_info_lbl.setText('未加载诊断记录')
            self._time_badge.setText('时间游标：—')
            self._rebuild_watch_table()
        worker = self._trace_worker
        self._trace_worker = None
        if worker is not None:
            worker.request_stop()
            self._retired_trace_workers.append(worker)

    # 来源比对定位到 _on_trace_opened，项目维护署名为阙华庭（Quehuating）。
    def _on_trace_opened(self, generation: int, reader: object, bounds: dict) -> None:
        """使用后台加载的只读目录初始化变量与曲线，忽略已切换记录的结果。"""
        if generation != self._trace_generation:
            return
        self._trace_retry_at = 0.0
        self._trace_retry_delay = .2
        self._trace_reader = reader
        self._trace_bounds = bounds
        for public_button in (self._public_play, self._public_step_sample, self._public_next_event):
            public_button.setEnabled(bool(bounds.get('frames')))
        self._sync_symbol_completer()
        frames = bounds.get('frames', 0)
        first_ms = bounds.get('first_ms')
        last_ms = bounds.get('last_ms')
        self._trace_info_lbl.setText(
            f'已加载：{self._trace_path.name} · {frames} 帧 ({first_ms} ms ~ {last_ms} ms) · {len(reader.keys):,} 可观测变量'
        )
        if not self._watch_keys and reader.keys:
            preferred = [k for k in reader.keys[:12] if any(tok in k.lower() for tok in ('dist', 'pdc', 'echo', 'speed'))]
            initial = (preferred or list(reader.keys))[:4]
            self._watch_keys = list(initial)
            self._curve_keys = list(initial[:3])
        if last_ms is not None:
            self._cursor_ms = int(last_ms)
            self._waveform.set_cursor_ms(self._cursor_ms, emit=False)
            self._refresh_values_at(self._cursor_ms)
        self._refresh_waveform(reset_view=True)
        self.log_emitted.emit(f'[调试] 已加载诊断记录：{self._trace_path.name}（{frames} 帧）')

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _on_trace_bounds。
    def _on_trace_bounds(self, generation: int, bounds: dict) -> None:
        """仅处理当前记录的新边界，更新实时游标并请求后台采样。"""
        if generation != self._trace_generation or bounds.get('last_ms') is None:
            return
        self._trace_bounds = bounds
        if not self._trace_refresh_timer.isActive():
            self._trace_refresh_timer.start()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _refresh_live_trace。
    def _refresh_live_trace(self) -> None:
        """合并短时间内的边界变化，使用最新帧刷新游标和曲线。"""
        if not self._trace_bounds or self._trace_bounds.get('last_ms') is None:
            return
        last_ms = int(self._trace_bounds['last_ms'])
        self._cursor_ms = last_ms
        self._waveform.set_cursor_ms(last_ms, emit=False)
        self._refresh_values_at(last_ms)
        self._refresh_waveform(reset_view=False)

    # 阙华庭（Quehuating）维护核对点，关联实现 _on_trace_error。
    def _on_trace_error(self, generation: int, message: str) -> None:
        """显示当前记录的读取错误，后台自动探测时只记录日志。"""
        if generation != self._trace_generation:
            return
        if self._trace_reader is None:
            self._trace_info_lbl.setText('诊断记录不可用：' + message)
        if self._trace_reader is None and self._trace_silent and self._is_running():
            delay = min(2.0, getattr(self, '_trace_retry_delay', .2) * 2)
            self._trace_retry_delay = delay
            self._trace_retry_at = time.monotonic() + delay
            if getattr(self, '_last_live_trace_error', None) == message:
                return
            self._last_live_trace_error = message
        if self._trace_reader is None and not self._trace_silent:
            QMessageBox.warning(self, '加载诊断记录失败', message)
        self.log_emitted.emit(f'[调试][Trace错误] {message}')

    # 阙华庭（Quehuating）维护核对点，关联实现 _refresh_values_at。
    def _refresh_values_at(self, time_ms: int) -> None:
        """立即更新游标，将监视变量读取交给后台线程并丢弃过期请求。"""
        self._time_badge.setText(f'时间游标：{time_ms} ms')
        if self._trace_reader is None or self._trace_worker is None or not self._watch_keys:
            self._rebuild_watch_table()
            return
        self._rebuild_watch_table()
        keys = [key for key in dict.fromkeys([*self._watch_items, *self._curve_keys])
                if key in self._trace_reader.key_indexes]
        if keys:
            self._trace_values_sequence += 1
            self._trace_worker.request('values', self._trace_values_sequence, int(time_ms), keys)

    # 阙华庭（Quehuating）维护核对点，关联实现 _on_trace_value_details。
    def _on_trace_value_details(self, generation, sequence, time_ms, details):
        """保留指针十六进制、枚举说明和NULL等原始不可读原因。"""
        if generation == self._trace_generation and sequence == self._trace_values_sequence:
            self._value_details.update(details)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _on_trace_values。
    def _on_trace_values(self, generation: int, sequence: int, time_ms: int, values: object) -> None:
        """只应用最新游标请求的真实值，过期结果不会覆盖新状态。"""
        if generation != self._trace_generation or sequence != self._trace_values_sequence:
            return
        if values is None:
            for key in self._watch_items:
                self._last_values[key] = None
                self._value_details[key] = {'display': '该时刻无采样', 'status': '当前游标之前没有已录制样本'}
            self._prev_values.clear()
            self._rebuild_watch_table()
            return
        self._prev_values = dict(self._last_values)
        self._last_values.update(values)
        self._rebuild_watch_table()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _refresh_waveform。
    def _refresh_waveform(self, reset_view: bool = False) -> None:
        """根据当前可视窗口排队读取曲线，不在Qt界面线程执行SQLite查询。"""
        self._trace_curve_sequence += 1
        self._trace_curve_request = None
        if self._trace_reader is None or self._trace_worker is None or not self._trace_bounds:
            self._waveform.set_series([])
            self._legend_label.setText('')
            return
        first_ms = self._trace_bounds.get('first_ms')
        last_ms = self._trace_bounds.get('last_ms')
        if first_ms is None or last_ms is None:
            self._waveform.set_series([])
            return
        plot_keys = [key for key in self._curve_keys if key in self._trace_reader.key_indexes]
        if not plot_keys:
            self._waveform.set_series([], full_range=(int(first_ms), int(last_ms)), reset_view=reset_view)
            self._legend_label.setText('未勾选曲线通道')
            return
        if reset_view:
            win_lo, win_hi = int(first_ms), int(last_ms)
        else:
            cur_lo, cur_hi = self._waveform.view_range()
            win_lo = max(int(first_ms), cur_lo)
            win_hi = min(int(last_ms), cur_hi)
            if win_hi <= win_lo:
                win_lo, win_hi = int(first_ms), int(last_ms)
        public_views = {public_key: self._waveform.track_view_range(public_key) for public_key in plot_keys}
        # 阙华庭（Quehuating）维护。独立横轴按各自可见窗验证，避免单轨缩放被其他轨道全程范围掩盖。
        public_caches = [public_cache for public_cache in (self._public_curve_cache, self._public_curve_overview)
                      if public_cache and public_cache[0] == plot_keys and
                      public_cache[1] <= win_lo and public_cache[2] >= win_hi and
                      (public_cache[5] is None or all(
                          public_cache[5][public_key][0] <= public_range[0] and public_cache[5][public_key][1] >= public_range[1]
                          for public_key, public_range in public_views.items()))]
        if public_caches:
            public_cache = min(public_caches, key=lambda public_item: (
                public_item[4] != self._trace_bounds.get('frames'),
                not isinstance(public_item[3], dict),
                (public_item[2] - public_item[1]) / max(1, len(public_item[3]) - 1)))
            self._public_show_curve(plot_keys, first_ms, last_ms, public_cache[3], reset_view)
            public_visible = min(sum(public_range[0] <= public_time <= public_range[1] for public_time, _ in
                                  (public_cache[3][public_key] if isinstance(public_cache[3], dict) else public_cache[3]))
                              for public_key, public_range in public_views.items())
            public_exact = self._trace_bounds.get('frames', 1201) <= 1200
            if public_cache[4] == self._trace_bounds.get('frames') and (public_exact or public_visible >= 400):
                return
        public_span = max(1, win_hi - win_lo)
        public_fetch_lo = max(int(first_ms), win_lo - public_span // 2)
        public_fetch_hi = min(int(last_ms), win_hi + public_span // 2)
        self._trace_curve_request = (self._trace_curve_sequence, plot_keys, int(first_ms), int(last_ms),
                                     reset_view, public_fetch_lo, public_fetch_hi)
        self._public_curve_request_frames[self._trace_curve_sequence] = self._trace_bounds.get('frames')
        for public_sequence in sorted(self._public_curve_request_frames)[:-16]:
            del self._public_curve_request_frames[public_sequence]
        self._public_curve_requested_windows = None
        if not self._waveform.sync_x() and not reset_view:
            self._public_curve_requested_windows = {
                public_key: (max(int(first_ms), public_range[0] - (public_range[1] - public_range[0]) // 2),
                          min(int(last_ms), public_range[1] + (public_range[1] - public_range[0]) // 2))
                for public_key, public_range in public_views.items()}
            self._trace_worker.request('curve', self._trace_curve_sequence, plot_keys, public_fetch_lo, public_fetch_hi,
                                        self._public_curve_requested_windows)
        else:
            self._trace_worker.request('curve', self._trace_curve_sequence, plot_keys, public_fetch_lo, public_fetch_hi)

    # 来源比对定位到 _on_trace_curve，项目维护署名为阙华庭（Quehuating）。
    def _on_trace_curve(self, generation: int, sequence: int, result: object) -> None:
        """接收同一窗口已完成的最新曲线，避免实时更新使结果持续失效。"""
        if generation != self._trace_generation or sequence <= self._trace_rendered_curve_sequence:
            return
        if not self._trace_bounds or not self._curve_keys or self._trace_curve_request is None:
            return
        _, keys, first_ms, last_ms, reset_view, win_lo, win_hi = self._trace_curve_request
        result_keys, result_lo, result_hi, rows = result[:4]
        public_windows = result[4] if len(result) > 4 else None
        if (result_keys != keys or (result_lo, result_hi) != (win_lo, win_hi) or
                public_windows != self._public_curve_requested_windows):
            return
        self._trace_rendered_curve_sequence = sequence
        public_frames = self._public_curve_request_frames.pop(sequence, None)
        self._public_curve_cache = (list(keys), win_lo, win_hi, rows, public_frames, public_windows)
        if public_windows is None and (win_lo, win_hi) == (first_ms, last_ms):
            self._public_curve_overview = self._public_curve_cache
        self._public_show_curve(keys, first_ms, last_ms, rows, reset_view)

    def _public_show_curve(self, public_keys, public_first, public_last, public_rows, public_reset):
        '立即绘制已缓存的真实采样，后台完成后再更新当前窗口的细节。'
        public_series = []
        for public_index, public_key in enumerate(public_keys):
            if isinstance(public_rows, dict):
                public_points = public_rows[public_key]
            else:
                public_points = [(int(public_time), public_values[public_index]) for public_time, public_values in public_rows]
            public_directory = self._variable_directory
            public_metadata = public_directory.items.get(public_key) if public_directory else None
            public_series.append({'key': public_key, 'label': public_metadata.label if public_metadata else public_key.split('.')[-1],
                               'unit': public_metadata.unit if public_metadata else '',
                               'kind': public_metadata.kind if public_metadata else 'number',
                               'color': CHANNEL_COLORS[public_index % len(CHANNEL_COLORS)], 'points': public_points})
        self._waveform.set_series(public_series, full_range=(public_first, public_last), reset_view=public_reset)
        self._legend_label.setText(f'{len(public_series)} 路曲线')

    def _public_choose_y_range(self):
        """在同一设置框选择变量和显示量程，原始采样及游标读数保持完整。"""
        public_keys = list(self._curve_keys)
        if not public_keys:
            QMessageBox.information(self, '纵轴范围', '请先勾选需要显示的曲线。')
            return
        public_dialog = QDialog(self)
        public_dialog.setWindowTitle('纵轴范围')
        public_layout = QFormLayout(public_dialog)
        public_channel = QComboBox()
        public_channel.addItems(public_keys)
        public_auto = QCheckBox('自动显示完整量程')
        public_lower = QDoubleSpinBox()
        public_upper = QDoubleSpinBox()
        for public_spin in (public_lower, public_upper):
            public_spin.setRange(-1e15, 1e15)
            public_spin.setDecimals(3)
        public_layout.addRow('曲线', public_channel)
        public_layout.addRow(public_auto)
        public_layout.addRow('下限', public_lower)
        public_layout.addRow('上限', public_upper)
        public_note = QLabel('自定义范围用于放大有效数据。越界值在边缘显示，游标和变量表保留原始读数。')
        public_note.setWordWrap(True)
        public_layout.addRow(public_note)
        public_error = QLabel()
        public_layout.addRow(public_error)
        public_actions = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        public_actions.rejected.connect(public_dialog.reject)
        public_layout.addRow(public_actions)

        def public_load_range():
            """切换变量时恢复当前量程，未固定的曲线使用当前可视轴。"""
            public_key = public_channel.currentText()
            public_range = self._waveform._public_y_ranges.get(public_key)
            public_auto.setChecked(public_range is None)
            if public_range is None:
                public_track = next((public_item for public_item in self._waveform._series if public_item['key'] == public_key),
                                  {'key': public_key, 'points': []})
                public_range = self._waveform._track_y_axis(public_track, self._waveform.track_view_range(public_key))[:2]
            public_lower.setValue(public_range[0])
            public_upper.setValue(public_range[1])
            public_lower.setEnabled(not public_auto.isChecked())
            public_upper.setEnabled(not public_auto.isChecked())
            public_error.clear()

        def public_apply_range():
            """检查上下限后应用显示量程，错误保持在当前设置框。"""
            try:
                if public_auto.isChecked():
                    self._waveform.public_set_y_range(public_channel.currentText())
                else:
                    self._waveform.public_set_y_range(public_channel.currentText(), public_lower.value(), public_upper.value())
            except ValueError as public_exception:
                public_error.setText(str(public_exception))
                return
            public_dialog.accept()

        public_channel.currentIndexChanged.connect(public_load_range)
        public_auto.toggled.connect(lambda public_checked: public_lower.setEnabled(not public_checked))
        public_auto.toggled.connect(lambda public_checked: public_upper.setEnabled(not public_checked))
        public_actions.accepted.connect(public_apply_range)
        public_load_range()
        public_dialog.exec()

    def _public_open_printf(self):
        '查看当前诊断记录配套日志或手动选择其他算法日志。'
        from .printf_panel import PrintfPanel
        public_path = self._trace_path.parent / '算法printf.log' if self._trace_path else None
        public_dialog = PrintfPanel(public_path, self)
        public_dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        public_dialog.open()

    def _public_stop_playback(self):
        '停止历史播放定时器，保留当前实际游标。'
        self._public_playback_timer.stop()
        self._public_playback_clock = None
        if hasattr(self, '_public_play'):
            self._public_play.setText('播放')

    def _public_toggle_playback(self):
        '按当前倍速播放历史记录，源码调试运行时保持互斥。'
        if self._public_playback_timer.isActive():
            self._public_stop_playback()
            return
        if not self._trace_bounds or self._is_running():
            return
        public_first = self._trace_bounds.get('first_ms')
        public_last = self._trace_bounds.get('last_ms')
        if public_first is None or public_last is None:
            return
        if self._cursor_ms is None or self._cursor_ms >= public_last:
            self._public_set_trace_cursor(int(public_first))
        self._public_playback_clock = (time.monotonic(), int(self._cursor_ms))
        self._public_playback_timer.start()
        self._public_play.setText('暂停')

    def _public_playback_speed_changed(self):
        '变速时以当前游标重设时间基准。'
        if self._public_playback_timer.isActive():
            self._public_playback_clock = (time.monotonic(), int(self._cursor_ms))

    def _public_playback_tick(self):
        '根据单调时钟刷新记录游标，结束后停在最后采样。'
        if self._public_playback_clock is None or not self._trace_bounds or self._is_running():
            self._public_stop_playback()
            return
        public_started, public_initial = self._public_playback_clock
        public_target = public_initial + int((time.monotonic() - public_started) * 1000 * self._public_speed.currentData())
        public_last = int(self._trace_bounds['last_ms'])
        self._public_set_trace_cursor(min(public_target, public_last))
        if public_target >= public_last:
            self._public_stop_playback()

    def _public_set_trace_cursor(self, public_time_ms):
        '同步曲线游标与后台变量读取，丢弃过时的导航结果。'
        self._public_navigation_sequence += 1
        self._cursor_ms = public_time_ms
        self._waveform.set_cursor_ms(public_time_ms, emit=False)
        self._refresh_values_at(public_time_ms)

    def _public_navigate_trace(self, public_kind):
        '在后台查询下一真实采样或事件时间。'
        if self._trace_worker is None or self._cursor_ms is None or self._is_running():
            return
        self._public_stop_playback()
        self._public_navigation_sequence += 1
        self._trace_worker.request(public_kind, self._public_navigation_sequence, int(self._cursor_ms))

    def _public_navigation_result(self, public_generation, public_sequence, public_time_ms):
        '仅应用当前记录和最新导航请求的查询结果。'
        if public_generation != self._trace_generation or public_sequence != self._public_navigation_sequence:
            return
        if public_time_ms is None:
            self._trace_info_lbl.setText('当前游标之后没有匹配记录')
            return
        self._public_set_trace_cursor(int(public_time_ms))

    # 来源比对定位到 _on_waveform_cursor_moved，项目维护署名为阙华庭（Quehuating）。
    def _on_waveform_cursor_moved(self, time_ms: int) -> None:
        """拖动或点击示波器游标时实时刷新右侧变量表数值。"""
        self._public_stop_playback()
        self._public_navigation_sequence += 1
        self._cursor_ms = time_ms
        self._refresh_values_at(time_ms)

    # 阙华庭（Quehuating）维护核对点，关联实现 _on_waveform_window_changed。
    def _on_waveform_window_changed(self, _first_ms: int, _last_ms: int) -> None:
        """缩放或平移时先保持QPainter立即重绘，合并 35ms 内的后台取数请求。"""
        if self._closed_for_updates:
            return
        self._trace_curve_request = None
        # 缩小超出细节缓存时立即回显全程概览，随后异步细化。
        public_overview = self._public_curve_overview
        public_detail = self._public_curve_cache
        public_detail_covers = bool(public_detail and public_detail[0] == self._curve_keys and
                                public_detail[1] <= _first_ms and public_detail[2] >= _last_ms and
                                (public_detail[5] is None or all(
                                    public_detail[5][public_key][0] <= self._waveform.track_view_range(public_key)[0] and
                                    public_detail[5][public_key][1] >= self._waveform.track_view_range(public_key)[1]
                                    for public_key in self._curve_keys)))
        if not public_detail_covers and public_overview and public_overview[0] == self._curve_keys and self._trace_bounds:
            self._public_show_curve(public_overview[0], self._trace_bounds['first_ms'],
                                 self._trace_bounds['last_ms'], public_overview[3], False)
        self._public_curve_refresh_timer.start()

    def _public_flush_curve_window(self) -> None:
        """仅执行最新一次曲线取数，避免滚轮连续触发 SQLite 查询。"""
        self._refresh_waveform(reset_view=False)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _on_normalize_toggled。
    def _on_normalize_toggled(self, checked: bool) -> None:
        """切换曲线示波器独立归一化模式。"""
        self._waveform.set_normalize(checked)

    # ------------------------------------------------------------------ #
    # 真实 GDB/MI 源码中断调试会话控制（复用 sim_app.py --job 后端）         #
    # ------------------------------------------------------------------ #

    # 来源比对定位到 _pick_asc_file，项目维护署名为阙华庭（Quehuating）。
    def _pick_asc_file(self) -> None:
        """选择单条用于源码中断调试的实车 ASC 日志文件。"""
        start = str(self._settings.get('log_root', '') or '')
        picked, _ = QFileDialog.getOpenFileName(self, '选择调试用 ASC 日志', start, 'CAN ASC 日志 (*.asc)')
        if picked:
            self._asc_path = Path(picked)
            self._asc_btn.setText(f'{self._asc_path.name}  ▾')
            self._asc_btn.setToolTip(str(self._asc_path))

    # 来源比对定位到 _is_running，项目维护署名为阙华庭（Quehuating）。
    def _is_running(self) -> bool:
        """判断当前是否存在仍在运行的调试子进程。"""
        return self._process is not None and self._process.poll() is None

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _on_run_or_continue。
    def _on_run_or_continue(self) -> None:
        """未启动时发起新的真实源码调试回灌；已在断点停住时发送 continue 继续。"""
        if self._is_running():
            self._send_debug_command('continue')
            return
        self._start_debug_session()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _start_debug_session。
    def _start_debug_session(self) -> None:
        """校验活动构建、断点与 ASC 后，按既有 sim_app.py --job 契约启动 GDB/MI 调试进程。"""
        if getattr(self, '_job_busy', lambda: False)():
            self.log_emitted.emit('[调试] 工程任务执行中，请等待完成后启动源码调试')
            return
        if self._catalog is None:
            QMessageBox.warning(self, '尚未绑定宿主构建', '请通过工程工具完成当前工程宿主同步构建，再刷新源码快照。')
            return
        if self._asc_path is None or not self._asc_path.is_file():
            self._pick_asc_file()
            if self._asc_path is None or not self._asc_path.is_file():
                return
        if not self._breakpoints and not self._watchpoints:
            QMessageBox.warning(self, '请先设置断点', '请在源码左侧行号沟槽单击打至少一个断点，或在右侧添加全局 Watchpoint。')
            return

        try:
            from engineering_paths import check_export_path
            from project_context import state_dir
            from source_debugger import validate_source_debug_settings

            raw_source_cfg = {
                'repo': self._catalog['repo'],
                'manifest_sha256': self._catalog['manifest_sha256'],
                'source_digest': self._catalog['source_digest'],
                'dll_sha256': self._catalog['dll_sha256'],
                'global_variables_sha256': self._catalog['global_variables_sha256'],
                'breakpoints': list(self._breakpoints),
                'watchpoints': list(self._watchpoints),
            }
            validated = validate_source_debug_settings(raw_source_cfg, self._catalog)

            stamp = dt.datetime.now().strftime('%Y%m%d_%H%M%S_%f')
            job_dir = state_dir() / 'jobs' / f'qt_debug_{stamp}'
            job_dir.mkdir(parents=True, exist_ok=True)

            out_base = Path(self._settings.get('output', '') or (state_dir() / 'results')).expanduser().resolve()
            out_dir = check_export_path(out_base / f'qt_debug_{stamp}_strict', self._catalog['repo'])

            control_path = job_dir / 'control.json'
            sd_cmd_path = job_dir / 'source-debugger-control.json'
            sd_status_path = job_dir / 'source-debugger-status.json'
            validated['command_path'] = str(sd_cmd_path)
            validated['status_path'] = str(sd_status_path)

            _atomic_json(control_path, {
                'protocol': 2, 'request_id': 'initial', 'command': 'run', 'state': 'running',
                'condition': None, 'condition_hit': None, 'playback_speed': 1.0,
                'last_seq': None, 'last_time_ms': None,
            })
            _atomic_json(sd_cmd_path, {'sequence': 0, 'command': None})
            _atomic_json(sd_status_path, {
                'state': 'starting',
                'manifest_sha256': validated['manifest_sha256'],
                'source_digest': validated['source_digest'],
                'dll_sha256': validated['dll_sha256'],
            })

            spec = {
                'operation': 'run',
                'home': str(self._tool_home.resolve()),
                'repo': self._catalog['repo'],
                'gcc': self._settings.get('gcc', ''),
                'git': self._settings.get('git', ''),
                'log_root': self._settings.get('log_root', ''),
                'sync_python': self._settings.get('sync_python', ''),
                'dbc': self._settings.get('dbc', ''),
                'verification': 'live',
                'profile': 'strict',
                'run_mode': 'debug',
                'files': [str(self._asc_path)],
                'timeout': int(self._settings.get('timeout', 900) or 900),
                'output': str(out_dir),
                'outputs': ['trace'],
                'control': str(control_path),
                'break_when': None,
                'playback_speed': 1.0,
                'require_wave_mode': False,
                'source_debug': validated,
                'kpi': {},
            }
            job_json = job_dir / 'job.json'
            _atomic_json(job_json, spec)

            env = os.environ.copy()
            env['PYTHONDONTWRITEBYTECODE'] = '1'
            env['PYTHONIOENCODING'] = 'utf-8'
            from sim_app import worker_command
            cmd = worker_command('run', job_json, '', sys.executable,
                                 self._tool_home / 'core' / 'sim_app.py', frozen=getattr(sys, 'frozen', False))
            flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
            self._process = spawn_owned_process_tree(cmd, cwd=str(self._tool_home), env=env, creationflags=flags)
            self._control_path = sd_cmd_path
            self._status_path = sd_status_path
            self._close_trace_reader()
            self._cursor_ms = None
            self._last_values.clear()
            self._prev_values.clear()
            self._trace_path = out_dir / _TRACE_FILENAME
            self._trace_retry_at = 0.0
            self._trace_retry_delay = .2
            self._last_live_trace_error = None
            self._command_seq = 0
            self._inferior_stopped = False
            self._interrupt_pending = False
            self._thread_id = None
            self._command_error = None
            self._function_locations.clear()
            self._last_status_stamp = None
            self._debug_state = 'starting'
            self._code_viewer.set_breakpoints_locked(True)
            self._set_state_pill('warn', '● 正在启动 GDB/MI 源码调试…')
            self._sync_transport_buttons()
            self._retire_status_worker()
            self._status_worker = _StatusPollWorker(self._status_path, self._trace_path, self)
            self._status_worker.status_ready.connect(self._apply_worker_status)
            self._status_worker.start()
            self._poll_timer.start()
            self.log_emitted.emit(f'[调试] 已启动源码中断调试：{self._asc_path.name}')
        except Exception as exc:
            QMessageBox.warning(self, '启动源码调试失败', str(exc))
            self.log_emitted.emit(f'[调试][错误] {exc}')

    # 来源比对定位到 _send_debug_command，项目维护署名为阙华庭（Quehuating）。
    def _send_debug_command(self, command: str, **kwargs: object) -> None:
        """向正在运行的 source_debugger 控制文件原子写入调试命令（continue/pause/next/step/stop/insert_breakpoint/delete_breakpoint）。"""
        if not self._is_running() or self._control_path is None:
            return
        self._command_seq += 1
        payload = {'sequence': self._command_seq, 'command': command, **kwargs}
        try:
            _atomic_json(self._control_path, payload)
            desc = f'{command} ({kwargs.get("breakpoint")})' if 'breakpoint' in kwargs else command
            self.log_emitted.emit(f'[调试] 发送命令：{desc}')
        except Exception as exc:
            self.log_emitted.emit(f'[调试][命令失败] {exc}')

    # 来源比对定位到 _stop_debug_session，项目维护署名为阙华庭（Quehuating）。
    def _stop_debug_session(self) -> None:
        """向调试进程请求安全停机，避免粗暴杀进程损坏 Trace 文件。"""
        if not self._is_running():
            return
        self._send_debug_command('stop')
        self._set_state_pill('warn', '● 正在安全停止调试…')

    # 阙华庭（Quehuating）维护核对点，关联实现 _poll_runtime。
    def _poll_runtime(self) -> None:
        """定时轮询 source-debugger-status.json 与实时 SQLite 诊断记录，同步源码行、变量与曲线。"""
        if self._status_worker is None and self._status_path and self._status_path.is_file():
            try:
                payload = json.loads(self._status_path.read_text(encoding='utf-8'))
                stamp = payload.get('updated_at')
                if stamp != self._last_status_stamp:
                    self._last_status_stamp = stamp
                    self._apply_debug_status(payload)
            except (OSError, ValueError):
                pass

        if self._trace_path and self._trace_path.is_file():
            if self._trace_reader is None and self._trace_worker is None and time.monotonic() >= getattr(self, '_trace_retry_at', 0):
                self.load_trace_file(self._trace_path, silent=True)
            elif self._trace_worker is not None:
                self._trace_worker.request('bounds')

        if self._process is not None and self._process.poll() is not None:
            code = self._process.returncode
            self._schedule_cleanup(self._process)
            self._process = None
            self._poll_timer.stop()
            self._retire_status_worker()
            self._code_viewer.set_breakpoints_locked(False)
            self._inferior_stopped = False
            self._interrupt_pending = False
            self._command_error = None
            if self._debug_state not in ('completed', 'failed', 'stopped'):
                self._debug_state = 'completed' if code == 0 else 'stopped'
                self._set_state_pill('ok' if code == 0 else 'warn', f'● 调试会话已结束（退出码 {code}）')
            self._sync_transport_buttons()
            if self._pending_settings is not None:
                pending_settings = self._pending_settings
                self._pending_settings = None
                self.apply_settings(pending_settings)

    # 来源比对定位到 _retire_status_worker，项目维护署名为阙华庭（Quehuating）。
    def _retire_status_worker(self):
        """保有轮询线程直到退出，界面线程可以继续处理事件。"""
        worker, self._status_worker = self._status_worker, None
        if worker is not None:
            self._retired_status_workers.add(worker)
            worker.finished.connect(self._status_worker_finished)
            worker.request_stop()
            if not worker.isRunning():
                self._retired_status_workers.discard(worker)
                worker.deleteLater()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _status_worker_finished。
    def _status_worker_finished(self):
        """释放已结束的旧轮询线程，不读取旧会话事件。"""
        worker = self.sender()
        if worker in self._retired_status_workers:
            self._retired_status_workers.remove(worker)
            worker.deleteLater()

    # 阙华庭（Quehuating）维护核对点，关联实现 _apply_worker_status。
    def _apply_worker_status(self, payload: dict) -> None:
        """只接收当前调试会话的轮询结果，忽略已结束会话排队中的信号。"""
        if not self._closed_for_updates and self.sender() is self._status_worker and self._status_worker is not None:
            self._apply_debug_status(payload)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _apply_debug_status。
    def _apply_debug_status(self, payload: dict) -> None:
        """根据 GDB/MI 最新状态更新顶栏状态胶囊、源码命中行、Watchpoint 差值与波形锚线。"""
        state = str(payload.get('state', 'running'))
        self._debug_state = state
        self._inferior_stopped = bool(payload.get('inferior_stopped', False))
        self._public_stopped_context = {
            'call_stack': list(payload.get('call_stack') or []) if self._inferior_stopped else [],
            'locals': list(payload.get('locals') or []) if self._inferior_stopped else [],
        }
        self._interrupt_pending = bool(payload.get('interrupt_pending', False))
        self._thread_id = payload.get('thread_id')

        location = payload.get('location') if isinstance(payload.get('location'), dict) else None
        self._stop_location = location
        raw_bps = payload.get('breakpoints')
        if isinstance(raw_bps, list):
            for bp in raw_bps:
                if isinstance(bp, dict) and bp.get('kind') == 'function' and bp.get('locations'):
                    self._function_locations[bp['function']] = bp['locations']
            if self._is_running() or (raw_bps and not self._breakpoints):
                merged_bps: list[dict] = []
                for bp in raw_bps:
                    if not isinstance(bp, dict):
                        continue
                    if bp.get('kind') == 'function':
                        merged_bps.append({'kind': 'function', 'function': bp['function']})
                    else:
                        merged_bps.append({
                            'kind': 'line',
                            'source': bp['source'],
                            'line': int(bp['line']),
                            'sha256': bp.get('sha256', ''),
                            'locations': bp.get('locations') or [],
                        })
                self._breakpoints = merged_bps
                if self._current_source:
                    bp_lines = {bp['line'] for bp in self._breakpoints if bp.get('source') == self._current_source}
                    self._code_viewer.set_breakpoints(bp_lines)
                self._refresh_breakpoint_list()

        if state in ('breakpoint_hit', 'watchpoint_hit', 'paused', 'replay_paused'):
            source_path = (location.get('source') or location.get('file')) if location else None
            if source_path and location.get('line'):
                rel = self._resolve_catalog_relative(str(source_path))
                line = int(location['line'])
                if rel:
                    self._stop_location = {'source': rel, 'line': line, 'function': location.get('function', '')}
                    if self._current_source != rel:
                        self._open_source_file(rel, focus_line=line)
                    self._code_viewer.set_active_line(line, scroll=True)
                fn = location.get('function', '')
                tag = '变量改写中断' if state == 'watchpoint_hit' else ('断点中断' if state == 'breakpoint_hit' else '已暂停')
                short = Path(rel or source_path).name
                self._set_state_pill('warn', f'● {tag} · {short}:{line}')
                th_tag = f' (线程 {self._thread_id})' if self._thread_id else ''
                self._loc_lbl.setText(f'停驻位置：{rel or source_path}:{line}（{fn or "未知函数"}）{th_tag}')
            else:
                t_ms = payload.get('time_ms')
                frame = payload.get('frame')
                self._set_state_pill('warn', f'● 帧暂停 · Frame #{frame} · {t_ms} ms')
                self._loc_lbl.setText(f'帧边界暂停：Frame #{frame} @ {t_ms} ms')
            if self._cursor_ms is not None:
                self._waveform.set_breakpoint_anchor_ms(self._cursor_ms)
            change = payload.get('value_change')
            if isinstance(change, dict):
                self._watchpoint_delta = f"old={change.get('old')} → new={change.get('new')}"
                self._wpt_lbl.setText(f'Watchpoint 变化：{self._watchpoint_delta}')
        elif state == 'pausing' or self._interrupt_pending:
            self._set_state_pill('warn', '● 正在中断目标…')
            self._loc_lbl.setText('中断请求已下发，等待目标停驻…')
        elif state in ('running', 'stepping', 'starting'):
            self._code_viewer.set_active_line(None, scroll=False)
            self._set_state_pill('ok', f"● {payload.get('message') or '回灌运行中'}")
        elif state == 'failed':
            err = payload.get('error') or payload.get('message') or '未知错误'
            self._set_state_pill('err', f'● 调试失败 · {str(err)[:28]}')
            self._loc_lbl.setText(f'错误：{err}')
            self.log_emitted.emit(f'[调试][失败] {err}')
        elif state in ('completed', 'stopped'):
            self._code_viewer.set_active_line(None, scroll=False)
            self._set_state_pill('ok' if state == 'completed' else 'warn', '● 调试已完成' if state == 'completed' else '● 已停止')

        self._update_call_stack_and_locals(payload)

        cmd_err = payload.get('command_error')
        if isinstance(cmd_err, dict) and cmd_err.get('message'):
            self._command_error = cmd_err
            err_msg = str(cmd_err['message'])
            self._loc_lbl.setText(f'命令提示：{err_msg}')
            self.log_emitted.emit(f'[调试][命令提示] {err_msg}')
        elif state != 'pausing':
            self._command_error = None

        self._sync_transport_buttons()

    # 阙华庭（Quehuating）维护核对点，关联实现 _update_call_stack_and_locals。
    def _update_call_stack_and_locals(self, payload: dict) -> None:
        """更新右侧调用栈树和第0帧局部变量与参数列表；恢复运行时自动清空。"""
        call_stack = payload.get('call_stack') or []
        self._stack_tree.clear()
        if isinstance(call_stack, list) and call_stack:
            self._stack_depth_lbl.setText(f'{len(call_stack)} 帧')
            for frame in call_stack:
                if not isinstance(frame, dict):
                    continue
                fid = str(frame.get('frame_id', '0'))
                fn = str(frame.get('function', '??'))
                file_str = str(frame.get('file') or '')
                line = frame.get('line')
                pos = f'{Path(file_str).name}:{line}' if (file_str and line is not None) else (file_str or '—')
                item = QTreeWidgetItem([f'#{fid}', fn, pos])
                item.setData(0, Qt.ItemDataRole.UserRole, frame)
                item.setToolTip(0, f"Frame #{fid} {fn} @ {file_str}:{line}")
                self._stack_tree.addTopLevelItem(item)
            if self._stack_tree.topLevelItemCount() > 0:
                self._stack_tree.setCurrentItem(self._stack_tree.topLevelItem(0))
        else:
            self._stack_depth_lbl.setText('0 帧')

        locals_list = payload.get('locals') or []
        self._locals_tree.clear()
        if isinstance(locals_list, list) and locals_list:
            self._local_count_lbl.setText(f'{len(locals_list)} 变量')
            for var in locals_list:
                if not isinstance(var, dict):
                    continue
                name = str(var.get('name', ''))
                is_arg = bool(var.get('is_argument', False))
                tag = f'📦 {name}' if is_arg else f'🔹 {name}'
                var_type = str(var.get('type') or '—')
                val = var.get('value')
                val_str = '— (复合类型)' if val is None else str(val)
                item = QTreeWidgetItem([tag, var_type, val_str])
                item.setToolTip(0, f"{'函数入参' if is_arg else '局部变量'}：{name}")
                self._locals_tree.addTopLevelItem(item)
        else:
            self._local_count_lbl.setText('0 变量')

    # 阙华庭（Quehuating）维护核对点，关联实现 _on_stack_frame_activated。
    def _on_stack_frame_activated(self, item: QTreeWidgetItem, _column: int) -> None:
        """双击调用栈帧立即跳转到对应源文件与行号。"""
        frame = item.data(0, Qt.ItemDataRole.UserRole)
        if not isinstance(frame, dict):
            return
        file_path = frame.get('file')
        line = frame.get('line')
        if file_path and line is not None:
            rel = self._resolve_catalog_relative(str(file_path))
            if rel:
                self._open_source_file(rel, focus_line=int(line))
                self._code_viewer.set_active_line(int(line), scroll=True)

    # 来源比对定位到 _resolve_catalog_relative，项目维护署名为阙华庭（Quehuating）。
    def _resolve_catalog_relative(self, file_path: str) -> str | None:
        """将 GDB 返回的绝对或相对路径反查为当前快照字典中的标准相对路径。"""
        norm = Path(file_path).as_posix().lower()
        for rel, meta in self._workspace_files.items():
            if rel.lower() == norm or Path(str(meta['path'])).as_posix().lower() == norm:
                return rel
        return None

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _set_state_pill。
    def _set_state_pill(self, level: str, text: str) -> None:
        """按语义等级更新调试状态胶囊样式。"""
        obj = {'ok': 'StatusPillOk', 'warn': 'StatusPillWarn', 'err': 'StatusPillErr'}[level]
        self._state_pill.setObjectName(obj)
        self._state_pill.setText(text)
        self._state_pill.style().unpolish(self._state_pill)
        self._state_pill.style().polish(self._state_pill)

    # 来源比对定位到 _sync_transport_buttons，项目维护署名为阙华庭（Quehuating）。
    def _sync_transport_buttons(self) -> None:
        """按运行/中断状态启用或禁用控制按钮，杜绝误触发。"""
        running = self._is_running()
        inferior_stopped = running and (
            self._inferior_stopped or self._debug_state in ('breakpoint_hit', 'watchpoint_hit', 'paused')
        )
        replay_paused = running and self._debug_state == 'replay_paused'
        paused = inferior_stopped or replay_paused

        self._run_btn.setText('继续' if running else '启动调试')
        self._run_btn.setEnabled((not running) or (paused and not self._interrupt_pending))
        self._pause_btn.setEnabled(running and not paused and not self._interrupt_pending)
        self._next_btn.setEnabled(inferior_stopped and not self._interrupt_pending)
        self._step_btn.setEnabled(inferior_stopped and not self._interrupt_pending)
        self._finish_btn.setEnabled(inferior_stopped and not self._interrupt_pending)
        self._stop_btn.setEnabled(running)
        can_edit_bp = (not running) or (inferior_stopped and not self._interrupt_pending)
        self._function_input.setEnabled(can_edit_bp)
        self._function_add_btn.setEnabled(can_edit_bp)
        self._bp_del_btn.setEnabled(can_edit_bp)
        self._reload_src_btn.setEnabled(not running)
        self._code_viewer.set_breakpoints_locked(running and not inferior_stopped)

    # 阙华庭（Quehuating）维护核对点，关联实现 _ask_ai_code_snippet。
    def _ask_ai_code_snippet(self, source_name: str, line: int, excerpt: str) -> None:
        """将源码右键选中的代码片段交给 AI 助手分析。"""
        self.ask_ai_requested.emit(
            f'请分析 `{source_name}` 第 {line} 行附近的逻辑与潜在边界问题：{chr(10)}```c{chr(10)}{excerpt}{chr(10)}```'
        )

    # 阙华庭（Quehuating）维护核对点，关联实现 _ask_ai_debug_context。
    def _ask_ai_debug_context(self) -> None:
        """汇总当前断点位置、时间游标与监视变量快照发送给 AI 助手协同定位。"""
        parts = [f'调试状态：{self._state_pill.text()}']
        if self._stop_location:
            parts.append(f"停驻位置：{self._stop_location.get('source', '')}:{self._stop_location.get('line', '')}")
        elif self._current_source:
            parts.append(f'当前查看源码：{self._current_source}')
        if self._cursor_ms is not None:
            parts.append(f'时间游标：{self._cursor_ms} ms')
        if self._watchpoint_delta:
            parts.append(f'Watchpoint 变化：{self._watchpoint_delta}')
        if self._watch_keys:
            snap = '，'.join(f'{k}={self._last_values.get(k, "—")}' for k in self._watch_keys[:8])
            parts.append(f'监视变量：{snap}')
        self.ask_ai_requested.emit('请结合以下调试现场协助分析根因：' + chr(10) + chr(10).join(parts))

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 begin_shutdown。
    def begin_shutdown(self) -> None:
        """请求页面协作停止，主窗口继续处理事件直到实际结束。"""
        if self._closed_for_updates:
            return
        self._closed_for_updates = True
        if self._variable_browser is not None:
            self._variable_browser.reject()
        for variable_worker in list(self._variable_workers):
            variable_worker.request_stop()
        if getattr(self, '_index_worker', None) is not None:
            self._index_worker.request_stop()
        self._poll_timer.stop()
        self._suggest_timer.stop()
        self._member_refresh_timer.stop()
        self._trace_refresh_timer.stop()
        self._public_curve_refresh_timer.stop()
        if self._catalog_task is not None:
            self._catalog_task.request_stop()
        if self._status_worker is not None:
            self._status_worker.request_stop()
        for worker in list(self._active_symbol_workers):
            worker.request_cancel()
        self._close_trace_reader()
        process = self._process
        if process is not None:
            if process.poll() is None:
                self._send_debug_command('stop')
            self._process = None
            self._schedule_cleanup(process)

    # 来源比对定位到 _schedule_cleanup，项目维护署名为阙华庭（Quehuating）。
    def _schedule_cleanup(self, process):
        """调试正常退出、异常退出及关窗共用后台回收流程。"""
        status_path = self._status_path
        # 阙华庭（Quehuating）维护核对点，关联实现 cleanup。
        def cleanup():
            """给调试worker协作退出时间，核验进程树回收并保留证据。"""
            try:
                process.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                pass
            success = terminate_owned_process_tree(process)
            if status_path is not None:
                _atomic_json(status_path.with_name('qt-cleanup.json'), {
                    'pid': process.pid, 'cleanup_succeeded': bool(success),
                })
            if not success:
                raise RuntimeError('源码调试进程树回收失败')
        worker = TaskWorker(cleanup, cancellable=False)
        self._cleanup_tasks.add(worker)
        worker.finished.connect(self._cleanup_finished)
        worker.failed.connect(self.log_emitted)
        worker.start()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _cleanup_finished。
    def _cleanup_finished(self):
        """清理线程销毁前解除本页引用，避免访问失效的Qt对象。"""
        self._cleanup_tasks.discard(self.sender())

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 active_workers。
    def active_workers(self):
        """返回尚在退出的工作线程及调试进程，供主窗口检查。"""
        workers = [*self._variable_workers, self._status_worker, self._catalog_task, getattr(self, '_index_worker', None), *self._cleanup_tasks, *self._retired_status_workers, *self._active_symbol_workers, *self._retired_trace_workers]
        active = [worker for worker in workers if worker is not None and worker.isRunning()]
        if self._is_running():
            active.append(self._process)
        return active

    # 阙华庭（Quehuating）维护核对点，关联实现 shutdown。
    def shutdown(self) -> None:
        """独立测试宿主关闭时等待本页全部线程，主窗口保持异步关闭。"""
        self.begin_shutdown()
        for worker in self.active_workers():
            worker.wait()
