"""Qt车型几何与区域草稿编辑，复用原Zone后端；AI协作草稿，责任工程师待确认。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: qt_ui/zone_panel.py
from __future__ import annotations

import copy
import json
import math
from pathlib import Path
from PySide6.QtCore import QByteArray, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtSvgWidgets import QSvgWidget
from PySide6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QMessageBox, QSplitter, QTabWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)
from .workers import TaskWorker
from .zone_canvas import ZoneCanvas


class ZonePanel(QDialog):
    """编辑显式导入车型的探头参数，生成独立可检查草稿和预览。"""

    # 阙华庭（Quehuating）维护核对点，关联实现 __init__。
    def __init__(self, jobs, settings, parent=None, *, public_embedded=False):
        """保持Qt主题，默认无车型数据，导入后才允许计算。"""
        super().__init__(parent)
        self._public_embedded = public_embedded
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self.setWindowTitle('车型几何与区域草稿')
        self.resize(1100, 760)
        self._jobs, self._settings = jobs, copy.deepcopy(settings)
        self._path = None
        self._job_id = ''
        self._last_result = None
        self._loading = None
        self._public_project = self._public_output = self._public_request = None
        self._public_version = 0
        self._public_updating = False
        self._public_dirty = False
        self._public_undo, self._public_redo = [], []
        root = QVBoxLayout(self)
        public_controls = QHBoxLayout()
        load = QPushButton('导入车型JSON / Excel…')
        load.clicked.connect(self._choose)
        generate = QPushButton('生成并导出草稿')
        generate.setObjectName('PrimaryButton')
        generate.clicked.connect(self._generate)
        public_controls.addWidget(load)
        public_save = QPushButton('另存车型…')
        public_save.clicked.connect(self._public_save)
        public_controls.addWidget(public_save)
        public_controls.addWidget(generate)
        self._public_open = QPushButton('查看导出目录')
        self._public_open.setEnabled(False)
        self._public_open.clicked.connect(self._public_open_output)
        public_controls.addWidget(self._public_open)
        public_controls.addStretch(1)
        root.addLayout(public_controls)
        self._status = QLabel('导入车型后编辑探头坐标、角度与安装高度。坐标单位mm，角度rad。')
        self._status.setWordWrap(True)
        root.addWidget(self._status)
        public_dimensions = QFormLayout()
        self._public_dimension_edits = {}
        for public_name, public_label in (('vehicle_length', '车长 mm'), ('vehicle_width', '车宽 mm'),
                                     ('wheelbase', '轴距 mm'), ('front_overhang', '前悬 mm'),
                                     ('rear_overhang', '后悬 mm')):
            public_edit = QLineEdit()
            public_edit.setPlaceholderText('导入后显示当前尺寸')
            self._public_dimension_edits[public_name] = public_edit
            public_dimensions.addRow(public_label, public_edit)
        root.addLayout(public_dimensions)
        public_split = QSplitter(Qt.Orientation.Horizontal)
        self._table = QTableWidget(0, 7)
        self._table.setHorizontalHeaderLabels(['探头', 'X mm', 'Y mm', '角度 rad', '标准高 mm', '最低高 mm', '最高高 mm'])
        self._preview = QSvgWidget()
        public_tabs = QTabWidget()
        public_tabs.addTab(self._table, '探头参数')
        public_area_page = QWidget()
        public_area_layout = QVBoxLayout(public_area_page)
        self._public_manual_groups = QCheckBox('使用表格中的区域线段')
        public_area_layout.addWidget(self._public_manual_groups)
        self._public_groups_table = QTableWidget(0, 5)
        self._public_groups_table.setHorizontalHeaderLabels(['区域 FRONT / REAR', 'X1 mm', 'Y1 mm', 'X2 mm', 'Y2 mm'])
        public_area_layout.addWidget(self._public_groups_table)
        public_group_actions = QHBoxLayout()
        public_add_group = QPushButton('添加线段')
        public_add_group.clicked.connect(self._public_add_line)
        public_remove_group = QPushButton('删除选中线段')
        public_remove_group.clicked.connect(self._public_remove_line)
        public_group_actions.addWidget(public_add_group)
        public_group_actions.addWidget(public_remove_group)
        public_area_layout.addLayout(public_group_actions)
        public_tabs.addTab(public_area_page, '区域线段')
        public_split.addWidget(public_tabs)
        self._public_canvas = ZoneCanvas()
        self._public_views = QTabWidget()
        public_page = QWidget()
        public_layout = QVBoxLayout(public_page)
        public_layout.setContentsMargins(4, 4, 4, 4)
        public_bar = QHBoxLayout()
        self._public_fixed = QCheckBox('定长 1500 mm')
        self._public_fixed.setChecked(True)
        self._public_mirror = QCheckBox('对称')
        self._public_fixed.toggled.connect(lambda public_on: setattr(self._public_canvas, 'fixed_length', public_on))
        self._public_mirror.toggled.connect(lambda public_on: setattr(self._public_canvas, 'symmetric', public_on))
        public_bar.addWidget(self._public_fixed)
        public_bar.addWidget(self._public_mirror)
        self._public_back, self._public_forward = QPushButton('撤销'), QPushButton('重做')
        self._public_back.clicked.connect(lambda: self._public_history(False))
        self._public_forward.clicked.connect(lambda: self._public_history(True))
        public_fit = QPushButton('适应')
        public_fit.clicked.connect(self._public_canvas.fit)
        for public_button in (self._public_back, self._public_forward, public_fit):
            public_bar.addWidget(public_button)
        public_layout.addLayout(public_bar)
        public_layout.addWidget(self._public_canvas, 1)
        public_hint = QLabel('拖端点或线身编辑，滚轮缩放，拖空白平移')
        public_layout.addWidget(public_hint)
        self._public_canvas.coordinates.connect(public_hint.setText)
        self._public_views.addTab(public_page, '区域编辑')
        self._public_views.addTab(self._preview, '导出预览')
        self._public_views.setTabEnabled(1, False)
        public_split.addWidget(self._public_views)
        self._public_canvas.selected.connect(lambda public_row: public_tabs.setCurrentIndex(1))
        self._public_canvas.selected.connect(self._public_groups_table.selectRow)
        self._public_canvas.edited.connect(self._public_apply_lines)
        self._public_groups_table.currentCellChanged.connect(lambda public_row, *_: self._public_canvas.select_row(public_row))
        self._public_groups_table.itemChanged.connect(self._public_line_changed)
        self._table.itemChanged.connect(self._public_changed)
        self._public_manual_groups.toggled.connect(self._public_changed)
        for public_edit in self._public_dimension_edits.values():
            public_edit.textChanged.connect(self._public_changed)
        self._public_baseline = self._public_previous = self._public_snapshot()
        self._public_refresh()
        public_split.setSizes([560, 540])
        root.addWidget(public_split, 1)
        self._timer = QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self._poll)
        self._timer.start()

    # 来源比对定位到 _choose，项目维护署名为阙华庭（Quehuating）。
    def _choose(self):
        """选择既有车型资料，后台完整校验尺寸和探头参数。"""
        public_path, _ = QFileDialog.getOpenFileName(self, '导入车型资料', '', '车型资料 (*.json *.xlsx)')
        if public_path:
            self.load_project(public_path)

    # 来源比对定位到 load_project，项目维护署名为阙华庭（Quehuating）。
    def load_project(self, path):
        """请求导入。用户取消、启动或解析失败均保留原车型与编辑版本。"""
        if self._public_request is not None:
            self._status.setText('请等待当前作业完成后切换车型')
            return
        if self._public_dirty:
            public_button = QMessageBox.StandardButton
            public_choice = QMessageBox.question(self, '切换车型', '当前车型有未保存的修改，是否先另存？',
                public_button.Save | public_button.Discard | public_button.Cancel, public_button.Cancel)
            if public_choice != public_button.Discard and (public_choice != public_button.Save or not self._public_save()):
                return
        self._public_submit({'path': str(path)}, str(path))

    def _public_submit(self, public_args, public_path=None):
        """提交单个请求并冻结编辑版本。路径仅在导入成功后切换，生成沿用当前快照。"""
        public_result = self._jobs.start('zone', self._settings, public_args)
        if not public_result.get('success'):
            self._status.setText(public_result.get('error', '启动失败'))
            return
        self._job_id = public_result['job_id']
        self._public_request = (self._job_id, self._public_version, public_path)
        self._public_output = None
        self._public_open.setEnabled(False)
        self._public_views.setTabEnabled(1, False)
        self._status.setText('正在导入车型…' if public_path else '正在导出当前版本…')

    def _public_snapshot(self):
        """按界面顺序冻结文本和手工开关，保留空格及未完成的数字，供撤销和版本检查。"""
        return (tuple(public_edit.text() for public_edit in self._public_dimension_edits.values()),
                self._public_manual_groups.isChecked(),
                *(tuple(tuple(public_grid.item(public_r, public_c).text() if public_grid.item(public_r, public_c) else ''
                              for public_c in range(public_grid.columnCount())) for public_r in range(public_grid.rowCount()))
                  for public_grid in (self._table, self._public_groups_table)))

    def _public_restore(self, public_data):
        """在界面线程一次性恢复两个表和尺寸，屏蔽回填信号，调用者负责登记一次版本。"""
        self._public_updating = True
        try:
            for public_edit, public_value in zip(self._public_dimension_edits.values(), public_data[0]):
                public_edit.setText(public_value)
            self._public_manual_groups.setChecked(public_data[1])
            for public_grid, public_rows in zip((self._table, self._public_groups_table), public_data[2:]):
                public_grid.setRowCount(len(public_rows))
                for public_r, public_row in enumerate(public_rows):
                    for public_c, public_value in enumerate(public_row):
                        public_grid.setItem(public_r, public_c, QTableWidgetItem(public_value))
        finally:
            self._public_updating = False

    def _public_line_changed(self, *_):
        """线段表改动自动选择手工模式，防止导出时被自动算法覆盖。"""
        if self._public_updating:
            return
        self._public_manual_groups.setChecked(True)
        self._public_changed()

    def _public_changed(self, *_, public_record=True):
        """任何有效改动递增版本，含撤销和改回原值。过期 SVG 与目录入口同步失效。"""
        if self._public_updating:
            return
        public_state = self._public_snapshot()
        if public_state == self._public_previous:
            return
        if public_record:
            self._public_undo.append(self._public_previous)
            del self._public_undo[:-100]
            self._public_redo.clear()
        self._public_previous = public_state
        self._public_version += 1
        self._public_dirty = public_state != self._public_baseline
        self._public_views.setTabEnabled(1, False)
        self._public_open.setEnabled(False)
        self._status.setText('已修改，重新生成后可查看导出文件' if self._public_dirty else '已回到保存的版本')
        self._public_refresh()

    def _public_history(self, public_redo):
        """以完整编辑快照撤销或重做一次手势，空栈不操作，不跨车型回退。"""
        public_from, public_to = (self._public_redo, self._public_undo) if public_redo else (self._public_undo, self._public_redo)
        if public_from:
            public_to.append(self._public_previous)
            self._public_restore(public_from.pop())
            self._public_changed(public_record=False)

    def _public_refresh(self):
        """将有效毫米坐标反映到画布。若一行未填完，停止手势，防止镜像行错位。"""
        self._public_back.setEnabled(bool(self._public_undo))
        self._public_forward.setEnabled(bool(self._public_redo))
        public_dims, _, public_sensors, public_rows = self._public_previous
        try:
            public_lines = {public_i: (public_row[0].strip().upper(), tuple(map(float, public_row[1:])))
                         for public_i, public_row in enumerate(public_rows)}
            public_probes = [(float(public_row[1]), float(public_row[2])) for public_row in public_sensors]
            _, public_width, public_wheel, public_front, public_rear = map(float, public_dims)
            public_body = (public_front + public_wheel, -public_rear, public_width/2)
            if (any(public_name not in ('FRONT', 'REAR') for public_name, _ in public_lines.values()) or
                    not all(math.isfinite(public_val) for public_seq in [public_body, *public_probes,
                        *(public_xy for _, public_xy in public_lines.values())] for public_val in public_seq)):
                raise ValueError('请核对表格')
        except ValueError:
            self._public_canvas.set_geometry({}, [], None)
            self._public_canvas.fit()
            if self._public_project:
                self._status.setText('请补全尺寸、探头坐标和线段，区域应为 FRONT 或 REAR')
            return
        self._public_canvas.set_geometry(public_lines, public_probes, public_body)

    def _public_apply_lines(self, public_lines):
        """把手势改变的行写回表格，镜像与源线合并为一次撤销。输入单位 mm。"""
        self._public_updating = True
        try:
            for public_row, (_, public_line) in public_lines.items():
                for public_column, public_value in enumerate(public_line, 1):
                    public_item = self._public_groups_table.item(public_row, public_column)
                    if float(public_item.text()) != public_value:
                        public_item.setText(str(public_value))
        finally:
            self._public_updating = False
        self._public_line_changed()

    def _public_add_line(self):
        """新增一行空线段，必须明确区域和毫米坐标才允许生成。"""
        self._public_groups_table.insertRow(self._public_groups_table.rowCount())
        self._public_line_changed()

    def _public_remove_line(self):
        """删除选中行并记录可撤销的编辑。未选择时不操作。"""
        public_row = self._public_groups_table.currentRow()
        if public_row >= 0:
            self._public_groups_table.removeRow(public_row)
            self._public_line_changed()

    def _public_arguments(self):
        """收集当前尺寸、探头和可选手工线段，输入 mm 与 rad，空高度保留为缺失。"""
        if self._public_project is None:
            raise ValueError('请先导入车型资料')
        public_dims, public_manual, public_rows, public_lines = self._public_snapshot()
        public_keys = ('name', 'x', 'y', 'yaw', 'height_std', 'height_low', 'height_high')
        public_probes = [{public_key: public_val.strip() if public_key == 'name' else
                       None if public_key.startswith('height') and not public_val.strip() else float(public_val)
                       for public_key, public_val in zip(public_keys, public_row)} for public_row in public_rows]
        public_args = {'path': self._path, 'snapshot': copy.deepcopy(self._public_project),
                    'source_sha256': self._public_source_sha, 'probes': public_probes,
                    'dimensions': dict(zip(self._public_dimension_edits, map(float, public_dims)))}
        if public_manual:
            public_groups = {'FRONT': [], 'REAR': []}
            for public_index, public_line in enumerate(public_lines, 1):
                public_name = public_line[0].strip().upper()
                if public_name not in public_groups or not all(public_line[1:]):
                    raise ValueError(f'请补全第 {public_index} 行的 FRONT / REAR 和四个坐标')
                public_groups[public_name].append(list(map(float, public_line[1:])))
            public_args['groups'] = public_groups
        return public_args

    def _public_save(self):
        """在用户选择的允许目录独占创建 JSON 草稿。取消、重名或校验失败不切换车型。"""
        from engineering_paths import check_export_path
        from zone_editor import _project_to_dict, build_vehicle_project, ProbeSpec, validate_groups
        try:
            public_args = self._public_arguments()
            public_meta = self._public_project['meta']
            public_project = build_vehicle_project(brand=public_meta['brand'], model=public_meta['model'],
                source_excel=public_meta.get('source_excel', ''), **public_args['dimensions'],
                probes=[ProbeSpec(**public_row) for public_row in public_args['probes']], groups=public_args.get('groups'))
            validate_groups(public_project.groups)
            public_path, _ = QFileDialog.getSaveFileName(self, '另存车型草稿（新文件）', '', '车型 (*.json)')
            if not public_path:
                return False
            public_target = check_export_path(Path(public_path).with_suffix('.json'), self._settings['repo'])
            public_text = json.dumps(_project_to_dict(public_project), ensure_ascii=False, indent=2, allow_nan=False)
            with public_target.open('x', encoding='utf-8') as public_stream:
                public_stream.write(public_text + '\n')
            self._public_baseline = self._public_previous
            self._public_dirty = False
            self._status.setText('已另存 ' + str(public_target))
            return True
        except (ValueError, OSError, KeyError, TypeError) as public_error:
            self._status.setText('保存失败，原编辑已保留。' + str(public_error))
            return False

    def _public_open_output(self):
        """仅打开当前成功发布的草稿目录，交给系统文件管理器。"""
        if self._public_open.isEnabled() and self._public_output:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self._public_output))

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _generate。
    def _generate(self):
        """为当前版本提交导出，不重新读取原车型路径，不允许覆盖未消费的请求。"""
        if self._public_request is not None:
            self._status.setText('请等待当前作业完成')
            return
        try:
            self._public_submit(self._public_arguments())
        except ValueError as public_error:
            self._status.setText('无法生成，请检查数值。' + str(public_error))

    # 来源比对定位到 _poll，项目维护署名为阙华庭（Quehuating）。
    def _poll(self):
        """仅发布请求号和编辑版本均匹配的完成结果。旧版本、取消和回收失败保留旧草稿。"""
        if self._public_request is None:
            return
        public_id, public_version, public_path = self._public_request
        public_state = self._jobs.status(public_id)
        public_stage = public_state.get('state')
        if public_stage not in ('completed', 'failed', 'cancelled'):
            return
        self._public_request = None
        self._last_result = public_id
        if public_stage != 'completed':
            public_reason = (public_state.get('cleanup_error') or public_state.get('persistence_error') or public_state.get('error') or
                          public_state.get('log_tail', '').strip().split('\n')[-1] or public_stage)
            self._status.setText('作业未完成，保留原编辑。' + str(public_reason))
            return
        if (public_state.get('job_id') != public_id or public_version != self._public_version or
                self._public_canvas._public_drag is not None):
            self._status.setText('保留提交后的编辑，未回填过期结果')
            return
        result = public_state.get('result', {})
        if not result.get('project') or not result.get('source_sha256'):
            self._status.setText('结果缺少车型或来源信息，未回填')
            return
        project = result['project']
        if public_path is not None:
            self._path = public_path
            self._public_source_sha = result['source_sha256']
            self._public_project = copy.deepcopy(project)
            self._public_undo.clear()
            self._public_redo.clear()
            public_keys = ('name', 'x', 'y', 'yaw', 'height_std', 'height_low', 'height_high')
            public_probes = tuple(tuple('' if public_probe.get(public_key) is None else str(public_probe[public_key])
                                     for public_key in public_keys) for public_probe in project['probes'])
            public_dims = tuple(str(project['vehicle'][public_name]) for public_name in self._public_dimension_edits)
            self._public_baseline = (public_dims, True, public_probes, self._public_rows(project))
            self._public_restore(self._public_baseline)
            self._public_previous = self._public_baseline
            self._public_version += 1
            self._public_dirty = False
            self._public_refresh()
            self._public_canvas.fit()
        elif not self._public_manual_groups.isChecked():
            public_dims, _, public_probes, _ = self._public_previous
            self._public_restore((public_dims, False, public_probes, self._public_rows(project)))
            self._public_changed()
        self._public_output = public_state['output']
        self._public_open.setEnabled(True)
        self._public_views.setTabEnabled(1, False)
        public_full = '完整 C' if result.get('c_source') else '完整 C 未生成'
        self._status.setText(f"{project['meta']['model']}  ·  JSON / SVG / Excel / 线段 C / {public_full}  " +
                             ' '.join(result.get('export_errors', [])))
        worker = TaskWorker(lambda: Path(result['preview']).read_bytes())
        self._loading = worker
        self._public_preview_version = self._public_version
        worker.finished.connect(self._preview_finished)
        worker.failed.connect(self._preview_failed)
        worker.succeeded.connect(self._preview_loaded)
        worker.start()

    @staticmethod
    def _public_rows(public_project):
        """从已校验的结果按前后组顺序取毫米文本，不和其它车型合并。"""
        return tuple((public_group, *map(str, public_line)) for public_group in ('FRONT', 'REAR')
                     for public_line in public_project['groups'][public_group])

    # 阙华庭（Quehuating）维护核对点，关联实现 _preview_loaded。
    def _preview_loaded(self, data):
        """显示当前任务SVG，正式参数文件仍由工程师审核采用。"""
        if self.sender() is self._loading and self._public_preview_version == self._public_version:
            self._preview.load(QByteArray(data))
            self._public_views.setTabEnabled(1, True)


    # 阙华庭（Quehuating）维护核对点，关联实现 _preview_failed。
    def _preview_failed(self, error):
        """当前预览读取失败时展示原因。"""
        if self.sender() is self._loading and self._public_preview_version == self._public_version:
            self._status.setText(str(error))

    # 来源比对定位到 _preview_finished，项目维护署名为阙华庭（Quehuating）。
    def _preview_finished(self):
        """释放已结束的预览读取任务，取消后同样清理引用。"""
        if self.sender() is self._loading:
            self._loading = None

    # 来源比对定位到 done，项目维护署名为阙华庭（Quehuating）。
    def done(self, result):
        """关闭预览时停止界面轮询，作业继续由主窗口管理。"""
        self._timer.stop()
        if self._loading is not None:
            self._loading.request_stop()
        super().done(result)

    def reject(self):
        """嵌入工作区时保留当前编辑页，独立窗口继续使用原有关闭流程。"""
        if not self._public_embedded:
            super().reject()

    def showEvent(self, public_event):
        """页面重新显示时恢复内存快照轮询。"""
        super().showEvent(public_event)
        self._timer.start()

    def hideEvent(self, public_event):
        """页面隐藏时停止界面刷新，后台任务由主窗口继续管理。"""
        self._timer.stop()
        super().hideEvent(public_event)
