"""Qt板载只读采集与记录回放，复用既有XCP和录制后端；AI协作草稿，责任工程师待确认。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: qt_ui/capture_panel.py
from __future__ import annotations

import copy
from pathlib import Path
from queue import Empty
import time
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QSlider, QTabWidget, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)
from .workers import TaskWorker


class CapturePanel(QDialog):
    """手动连接、只读录制和离线回放共用的数据视图。"""

    context_requested = Signal(str)
    public_replay_requested = Signal(str)

    # 来源比对定位到 __init__，项目维护署名为阙华庭（Quehuating）。
    def __init__(self, settings, parent=None):
        """固定工程、DBC和网络配置，窗口创建过程不连接设备。"""
        super().__init__(parent)
        self.setWindowTitle('板载采集与回放')
        self.resize(960, 740)
        self._settings = copy.deepcopy(settings)
        self._worker = None
        self._setup_task = None
        self._recording = None
        self._public_recorded_asc = None
        self._closing = False
        self._playing = False
        self._cursor = 0.0
        self._last_tick = time.monotonic()
        self._latest = {}
        self._trees = {}
        self._last_signature = {}
        self._public_capture_items = {}
        from board_capture_runtime import CaptureEvents
        self._events = CaptureEvents()
        root = QVBoxLayout(self)
        form = QFormLayout()
        self._fields = {}
        network = settings.get('board_network') or {}
        definitions = [('a2l', 'A2L', settings.get('board_a2l', '')),
                       ('dbc', 'DBC', settings.get('board_dbc') or settings.get('dbc', '')),
                       ('output', '录制目录', settings.get('board_capture_dir', '')),
                       ('local_ip', '本机IP', network.get('local_ip', '')),
                       ('local_port', '本机端口', network.get('local_port', '')),
                       ('remote_ip', '设备IP', network.get('remote_ip', '')),
                       ('remote_port', '设备端口', network.get('remote_port', ''))]
        for name, label, value in definitions:
            edit = QLineEdit(str(value))
            self._fields[name] = edit
            if name in ('a2l', 'dbc', 'output'):
                row = QHBoxLayout()
                row.addWidget(edit)
                browse = QPushButton('选择…')
                browse.clicked.connect(lambda checked=False, key=name: self._browse(key))
                row.addWidget(browse)
                form.addRow(label, row)
            else:
                form.addRow(label, edit)
        root.addLayout(form)
        self._full_raw = QCheckBox('完整32项原始记录')
        form.addRow(self._full_raw)
        controls = QHBoxLayout()
        self._connect = QPushButton('连接只读采集')
        self._connect.setObjectName('PrimaryButton')
        self._connect.clicked.connect(self.start_capture)
        self._disconnect = QPushButton('断开')
        self._disconnect.clicked.connect(self.stop_capture)
        self._record = QPushButton('开始录制')
        self._record.setCheckable(True)
        self._record.setEnabled(False)
        self._record.toggled.connect(self._toggle_recording)
        self._open = QPushButton('打开录制ASC…')
        self._open.clicked.connect(self._open_recording)
        self._public_add_replay = QPushButton('加入回灌队列')
        self._public_add_replay.setEnabled(False)
        self._public_add_replay.clicked.connect(self._public_add_recording_to_replay)
        ask = QPushButton('交给AI分析')
        ask.clicked.connect(self._ask_ai)
        for button in (self._connect, self._disconnect, self._record, self._open, self._public_add_replay, ask):
            controls.addWidget(button)
        root.addLayout(controls)
        self._status = QLabel('请选择与当前构建匹配的A2L和DBC')
        self._status.setWordWrap(True)
        root.addWidget(self._status)
        self._tabs = QTabWidget()
        for key, title in (('pdc', 'PDC总览'), ('dece', 'DECE监控'), ('raw', '原始探头'), ('flags', '状态与标志位')):
            tree = QTreeWidget()
            tree.setHeaderLabels(['报文 / 变量', '值', '状态'])
            self._trees[key] = tree
            self._tabs.addTab(tree, title)
        root.addWidget(self._tabs, 1)
        self._tabs.currentChanged.connect(self._render_current)
        playback = QHBoxLayout()
        self._play = QPushButton('播放')
        self._play.clicked.connect(self._toggle_play)
        self._step = QPushButton('下一帧')
        self._step.clicked.connect(self._next_frame)
        self._channels = QComboBox()
        self._channels.currentIndexChanged.connect(self._channel_changed)
        self._slider = QSlider(Qt.Orientation.Horizontal)
        self._slider.setRange(0, 10000)
        self._slider.valueChanged.connect(self._seek)
        playback.addWidget(self._play)
        playback.addWidget(self._step)
        playback.addWidget(self._channels)
        playback.addWidget(self._slider, 1)
        root.addLayout(playback)
        self._timer = QTimer(self)
        self._timer.setInterval(100)
        self._timer.timeout.connect(self._poll)
        self._timer.start()

    # 来源比对定位到 _browse，项目维护署名为阙华庭（Quehuating）。
    def _browse(self, name):
        """工程师选择协议文件或输出目录，保留各字段原始语义。"""
        if name == 'output':
            public_value = QFileDialog.getExistingDirectory(self, '选择录制目录')
        else:
            public_value, _ = QFileDialog.getOpenFileName(self, '选择' + name.upper())
        if public_value:
            self._fields[name].setText(public_value)

    # 阙华庭（Quehuating）维护核对点，关联实现 start_capture。
    def start_capture(self):
        """后台核验构建和录制契约，核验完成后再建立只读连接。"""
        if self._worker is not None or self._setup_task is not None or self._closing:
            return
        host = self.parent()
        if host is not None and hasattr(host, '_jobs') and (host._jobs.busy() or host._debug_page._is_running()):
            self._status.setText('请先结束工程作业或源码调试')
            return
        self._playing = False
        self._public_capture_error = ''
        values = {key: edit.text().strip() for key, edit in self._fields.items()}
        full_raw = self._full_raw.isChecked()
        settings = self._settings
        # 阙华庭（Quehuating）维护核对点，关联实现 prepare。
        def prepare():
            """沿用正式采集绑定与输出保护，失败不打开网络。"""
            from capture_binding import validate_capture
            from engineering_paths import check_export_path
            from board_tools.pdc_xcp_gui import CaptureConfig
            binding = validate_capture(values['a2l'], values['dbc'], settings['repo'], full=full_raw)
            output = check_export_path(Path(values['output']).resolve(), settings['repo'])
            if not values['output']:
                raise ValueError('请明确选择录制输出目录')
            for name in ('local_port', 'remote_port'):
                if not values[name].isdigit() or not 0 <= int(values[name]) <= 65535:
                    raise ValueError('网络端口无效')
            if not values['local_ip'] or not values['remote_ip']:
                raise ValueError('请明确填写本机IP与设备IP')
            return CaptureConfig(Path(values['a2l']), Path(values['dbc']), output,
                values['local_ip'], int(values['local_port']), values['remote_ip'],
                int(values['remote_port']), .35, binding, full_raw)
        worker = TaskWorker(prepare)
        self._setup_task = worker
        worker.succeeded.connect(self._capture_prepared)
        worker.failed.connect(self._failed)
        worker.finished.connect(self._setup_finished)
        self._connect.setEnabled(False)
        self._status.setText('正在核验当前构建与采集协议…')
        worker.start()

    # 来源比对定位到 _capture_prepared，项目维护署名为阙华庭（Quehuating）。
    def _capture_prepared(self, config):
        """当前窗口仍有效时启动既有采集worker，完整保留录制质量判断。"""
        if self._closing or self.sender() is not self._setup_task:
            return
        public_host = self.parent()
        if public_host is not None and hasattr(public_host, '_jobs') and (
                public_host._settings.get('repo') != self._settings.get('repo') or
                public_host._jobs.busy() or public_host._debug_page._is_running()):
            self._status.setText('当前工程或调试状态已改变，请重新连接')
            return
        from board_tools.pdc_xcp_gui import UnifiedCaptureWorker
        self._latest.clear()
        self._last_signature.clear()
        self._recording = None
        from board_capture_runtime import CaptureEvents
        self._events = CaptureEvents()
        self._full_raw.setEnabled(False)
        self._worker = UnifiedCaptureWorker(config, self._events)
        self._worker.start()
        self._open.setEnabled(False)

    # 阙华庭（Quehuating）维护核对点，关联实现 _setup_finished。
    def _setup_finished(self):
        """释放后台校验引用，连接失败或结束时允许重新操作。"""
        if self.sender() is self._setup_task:
            self._setup_task = None
        self._connect.setEnabled(self._worker is None and not self._closing)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _failed。
    def _failed(self, error):
        """显示真实校验或采集失败，已录制结果保持可查看。"""
        self._status.setText(str(error)[-2000:])

    # 来源比对定位到 stop_capture，项目维护署名为阙华庭（Quehuating）。
    def stop_capture(self):
        """请求采集停止，录制文件由所属worker负责关闭。"""
        if self._setup_task is not None:
            self._setup_task.request_stop()
        if self._worker is not None:
            self._worker.stop()
            self._status.setText('正在结束采集并保存录制…')

    # 阙华庭（Quehuating）维护核对点，关联实现 _toggle_recording。
    def _toggle_recording(self, enabled):
        """只向已连接worker发送录制请求，保持显示与可靠落盘分离。"""
        if self._worker is not None:
            self._worker.set_recording(enabled)
        self._record.setText('停止录制' if enabled else '开始录制')

    # 来源比对定位到 _poll，项目维护署名为阙华庭（Quehuating）。
    def _poll(self):
        """每次最多消费32条合并邮箱事件，避免高速输入压垮UI。"""
        for index in range(32):
            try:
                kind, value = self._events.get_nowait()
            except Empty:
                break
            if kind == 'snapshot':
                ident = value['snapshot'].location.spec.frame_id
                public_previous = self._latest.get(ident, {})
                public_decision = value.get('decision')
                public_timestamp_ns = getattr(value['snapshot'], 'monotonic_ns', None)
                public_observed_at = public_timestamp_ns / 1e9 if public_timestamp_ns is not None else time.monotonic()
                public_fresh_at = public_observed_at if public_decision is not None and public_decision.should_record else public_previous.get('public_fresh_at')
                self._latest[ident] = {**value, 'error': None, 'public_fresh_at': public_fresh_at}
            elif kind == 'connected':
                self._status.setText('只读采集已连接，正在等待回放输入池')
            elif kind == 'contract_ready':
                self._record.setEnabled(True)
                self._status.setText('输入池已就绪，可以录制')
            elif kind == 'record_blocked':
                self._record.setChecked(False)
                self._record.setText('开始录制')
                self._record.setEnabled(False)
                self._status.setText('录制受阻，缺少有效输入 ' + str(value))
            elif kind in ('fatal', 'transport_info', 'output_error'):
                self._status.setText(str(value)[-2000:])
                if kind in ('fatal', 'output_error'):
                    self._public_capture_error = str(value)
                    self._record.blockSignals(True)
                    self._record.setChecked(False)
                    self._record.setText('开始录制')
                    self._record.blockSignals(False)
            elif kind == 'stopped':
                public_error = getattr(self, '_public_capture_error', '')
                self._status.setText('采集已结束' + (' · ' + public_error if public_error else ''))
            elif kind in ('pool_error', 'pool_skipped'):
                self._latest[value[0]] = {'decoded': {}, 'error': str(value[1])}
            elif kind == 'recording':
                if isinstance(value, (tuple, list)) and len(value) >= 2:
                    public_recording, public_directory = bool(value[0]), Path(value[1])
                    if not public_recording and len(value) >= 3 and isinstance(value[2], dict):
                        public_filename = value[2].get('asc_file')
                        public_path = public_directory / public_filename if public_filename else None
                        if public_path is not None and public_path.is_file():
                            self._public_recorded_asc = public_path
                            self._public_add_replay.setEnabled(True)
                    self._status.setText(('正在录制 ' if public_recording else '录制已结束 ') + str(public_directory))
                else:
                    self._status.setText(str(value))
        if self._worker is not None and not self._worker.is_alive():
            self._worker = None
            self._full_raw.setEnabled(True)
            self._record.setChecked(False)
            self._record.setText('开始录制')
            self._record.setEnabled(False)
            self._connect.setEnabled(not self._closing)
            self._open.setEnabled(not self._closing)
        if self._playing:
            elapsed = time.monotonic() - self._last_tick
            self._show_time(self._cursor + elapsed)
        self._last_tick = time.monotonic()
        self._render_current()
        if self._closing and self._worker is None and self._setup_task is None:
            self._timer.stop()
            super().done(QDialog.DialogCode.Rejected)

    # 阙华庭（Quehuating）维护核对点，关联实现 _render_current。
    def _render_current(self, *args):
        """按真实报文池分组，并展示原有新鲜度、时效及采集质量。"""
        from board_tools.replay_capture_core import RAW_ECHO_SPECS
        from board_tools.pdc_xcp_gui import MONITOR_PERIOD_MS
        public_tab = ('pdc', 'dece', 'raw', 'flags')[self._tabs.currentIndex()]
        public_raw_ids = {public_spec.frame_id for public_spec in RAW_ECHO_SPECS}
        public_rows = []
        for public_ident, public_item in sorted(self._latest.items()):
            if public_ident in (0x200, 0x201):
                public_group = 'dece'
            elif public_ident in public_raw_ids:
                public_group = 'raw'
            elif public_ident == 0x300:
                public_group = 'pdc'
            else:
                public_group = 'flags'
            if public_group != public_tab:
                continue
            public_state = []
            if 'age_s' in public_item:
                public_age_ms = float(public_item['age_s']) * 1000
                public_state.append(f'ASC已录 · 年龄{public_age_ms:.0f}ms')
                if public_age_ms > max(200, 3 * MONITOR_PERIOD_MS.get(public_ident, 100)):
                    public_state.append('超期')
            elif public_item.get('public_fresh_at') is not None:
                public_age_ms = (time.monotonic() - public_item['public_fresh_at']) * 1000
                public_state.append(f'距观测更新{public_age_ms:.0f}ms')
                if public_age_ms > max(200, 3 * MONITOR_PERIOD_MS.get(public_ident, 100)):
                    public_state.append('超期')
            public_decision = public_item.get('decision')
            if public_decision is not None:
                public_state.append(str(public_decision.reason))
                if getattr(public_decision, 'missed_frames', 0):
                    public_state.append(f'至少丢帧{public_decision.missed_frames}')
                if getattr(public_decision, 'anomaly', False):
                    public_state.append('同计数异数据')
            if public_item.get('latency_ms') is not None:
                public_state.append(f"读取{public_item['latency_ms']:.1f}ms")
            if public_item.get('sample_gap_ms') is not None:
                public_state.append(f"采样间隔{public_item['sample_gap_ms']:.1f}ms")
            public_reads = public_item.get('read_count', public_item.get('read_counts', {}).get(public_ident))
            if public_reads is not None:
                public_state.append(f'读取计数{public_reads}')
            public_records = public_item.get('record_counts', {}).get(public_ident)
            if public_records is not None:
                public_state.append(f'录制计数{public_records}')
            public_invalid = public_item.get('invalid_counts', {}).get(public_ident)
            if public_invalid is not None:
                public_state.append(f'无效计数{public_invalid}')
            if public_item.get('error'):
                public_rows.append((f'0x{public_ident:03X}', '未知', str(public_item['error'])))
            else:
                for public_name, public_value in public_item.get('decoded', {}).items():
                    public_rows.append((f'0x{public_ident:03X} {public_name}', str(public_value), ' · '.join(public_state)))
        public_signature = tuple(public_rows)
        if self._last_signature.get(public_tab) == public_signature:
            return
        self._last_signature[public_tab] = public_signature
        public_tree = self._trees[public_tab]
        public_items = self._public_capture_items.setdefault(public_tab, {})
        public_tree.setUpdatesEnabled(False)
        try:
            if set(public_items) != {public_row[0] for public_row in public_rows}:
                public_tree.clear()
                public_items.clear()
                for public_row in public_rows:
                    public_item = QTreeWidgetItem(public_row)
                    public_tree.addTopLevelItem(public_item)
                    public_items[public_row[0]] = public_item
            else:
                for public_row in public_rows:
                    public_item = public_items[public_row[0]]
                    if public_item.text(1) != public_row[1]:
                        public_item.setText(1, public_row[1])
                    if public_item.text(2) != public_row[2]:
                        public_item.setText(2, public_row[2])
        finally:
            public_tree.setUpdatesEnabled(True)

    # 阙华庭（Quehuating）维护核对点，关联实现 _open_recording。
    def _open_recording(self):
        """选择ASC后在后台构建有界索引，避免界面同步解析大日志。"""
        if self._worker is not None or self._setup_task is not None:
            return
        raw, _ = QFileDialog.getOpenFileName(self, '打开板载录制', '', 'ASC (*.asc)')
        if raw:
            self.load_recording(raw)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 load_recording。
    def load_recording(self, path):
        """以同一回放后端读取记录，保留多通道与不完整输入语义。"""
        if self._worker is not None or self._setup_task is not None or self._closing:
            return
        dbc = self._fields['dbc'].text().strip()
        # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 load。
        def load():
            """工作线程拥有耗时解析过程，取消时停止后端扫描。"""
            from board_replay import BoardRecording
            return BoardRecording(path, dbc, cancel=worker.stopped)
        worker = TaskWorker(load)
        self._setup_task = worker
        worker.succeeded.connect(self._recording_loaded)
        worker.failed.connect(self._failed)
        worker.finished.connect(self._setup_finished)
        worker.start()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _recording_loaded。
    def _recording_loaded(self, recording):
        """应用当前记录并展示真实通道和时间边界。"""
        if self._closing or self.sender() is not self._setup_task:
            return
        self._recording = recording
        self._public_recorded_asc = Path(recording.path)
        self._public_add_replay.setEnabled(self._public_recorded_asc.is_file())
        self._channels.blockSignals(True)
        self._channels.clear()
        for channel in recording.channels:
            self._channels.addItem('通道 ' + str(channel), channel)
        self._channels.blockSignals(False)
        self._channel = recording.channels[0]
        self._bounds = recording.bounds(self._channel)
        self._status.setText(str(recording.path) + ' ' + recording.capture_warning)
        self._show_time(self._bounds[0])

    def _public_add_recording_to_replay(self):
        '将已关闭或已加载的真实 ASC 文件交给新 Qt 回灌队列。'
        if self._public_recorded_asc is None or not self._public_recorded_asc.is_file():
            self._status.setText('录制文件不存在，请重新选择')
            return
        self.public_replay_requested.emit(str(self._public_recorded_asc))
        self._status.setText('已加入回灌队列：' + str(self._public_recorded_asc))

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _channel_changed。
    def _channel_changed(self, index):
        """切换通道后重新核对边界，禁止不同总线的数据混用。"""
        if self._recording is not None and index >= 0:
            self._channel = self._channels.itemData(index)
            self._bounds = self._recording.bounds(self._channel)
            self._latest.clear()
            self._last_signature.clear()
            self._show_time(self._bounds[0])

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _show_time。
    def _show_time(self, value):
        """按当前时间读取同通道最近已发生报文，不跨通道混合。"""
        if self._recording is None:
            return
        self._cursor = min(max(value, self._bounds[0]), self._bounds[1])
        self._latest = self._recording.at(self._channel, self._cursor)
        if self._cursor >= self._bounds[1]:
            self._playing = False
            self._play.setText('播放')
        self._slider.blockSignals(True)
        duration = self._bounds[1] - self._bounds[0]
        self._slider.setValue(int(10000 * (self._cursor - self._bounds[0]) / duration) if duration else 0)
        self._slider.blockSignals(False)

    # 阙华庭（Quehuating）维护核对点，关联实现 _seek。
    def _seek(self, value):
        """滑动时按真实时间定位，缺失字段继续显示未知。"""
        if self._recording is not None:
            self._show_time(self._bounds[0] + value / 10000 * (self._bounds[1] - self._bounds[0]))

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _toggle_play。
    def _toggle_play(self):
        """播放与暂停不触发宿主算法重算。"""
        if self._recording is not None:
            self._playing = not self._playing
            self._last_tick = time.monotonic()
            self._play.setText('暂停' if self._playing else '播放')

    # 来源比对定位到 _next_frame，项目维护署名为阙华庭（Quehuating）。
    def _next_frame(self):
        """定位当前通道下一条实际记录时间。"""
        if self._recording is not None:
            value = self._recording.next_time(self._channel, self._cursor)
            if value is not None:
                self._show_time(value)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _ask_ai。
    def _ask_ai(self):
        """由工程师显式发送当前可见现场和真实错误。"""
        self.context_requested.emit('请分析当前采集或回放现场\n' + self._status.text() + '\n' +
            str(self._latest)[:12000])

    # 阙华庭（Quehuating）维护核对点，关联实现 done。
    def done(self, result):
        """关闭时协作停止，保持事件循环直到网络与文件线程结束。"""
        self._closing = True
        self._playing = False
        self.stop_capture()
        if self._worker is None and self._setup_task is None:
            self._timer.stop()
            super().done(result)

    # 阙华庭（Quehuating）维护核对点，关联实现 busy。
    def busy(self):
        """供主窗口异步关闭检查本页后台所有权。"""
        return self._worker is not None or self._setup_task is not None
