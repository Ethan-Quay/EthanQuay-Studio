"""复用既有后端的Qt工程工具入口与任务进度；AI协作草稿，责任工程师待确认。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: qt_ui/engineering_tools.py
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QPlainTextEdit, QPushButton, QStackedWidget,
                               QVBoxLayout, QWidget)


class EngineeringToolsDialog(QDialog):
    """当前Qt样式中的工程工具，执行统一受管后台作业。"""

    # 阙华庭（Quehuating）维护核对点，关联实现 __init__。
    def __init__(self, jobs, settings, parent=None, *, public_embedded=False):
        """固定工程配置，按工具建立必要输入并延续主窗口主题。"""
        super().__init__(parent)
        self._public_embedded = public_embedded
        self.setWindowTitle('工程工具')
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, not public_embedded)
        self.resize(660, 540)
        self._jobs, self._settings = jobs, copy.deepcopy(settings)
        self._job_id = ''
        self._last_result = None
        self._fields = {}
        root = QVBoxLayout(self)
        self._tool = QComboBox()
        for title, key in (('同步宿主构建', 'sync'), ('源码与宿主检查', 'check'),
                           ('宿主自检', 'test'), ('环境诊断', 'diagnose'),
                           ('SDW两点计算', 'sdw'), ('USS日志解析', 'parse_log'),
                           ('探头距离提取', 'probe_distances'), ('诊断记录差分', 'trace_diff'), ('生成A2L', 'a2l'),
                           ('Zone区域草稿生成', 'zone'), ('采集契约预检', 'capture_preflight'),
                           ('实车ASC输入转换', 'board_prepare')):
            self._tool.addItem(title, key)
        root.addWidget(self._tool)
        self._stack = QStackedWidget()
        for index in range(self._tool.count()):
            key = self._tool.itemData(index)
            page = QWidget()
            form = QFormLayout(page)
            fields = {}
            definitions = {'sdw': [('ax', 'A点X', '0'), ('ay', 'A点Y', '0'),
                                    ('bx', 'B点X', ''), ('by', 'B点Y', ''), ('unit', '单位', 'mm')],
                           'parse_log': [('path', '日志文件', '')],
                           'probe_distances': [('dbc', 'DBC文件', settings.get('dbc', '')),
                                               ('source', 'ASC文件或目录', '')],
                           'trace_diff': [('baseline', '基线诊断记录', ''), ('candidate', '候选诊断记录', ''),
                                          ('tolerance', '数值容差', '0')],
                           'a2l': [('elf', 'ELF文件', ''), ('map', 'MAP文件', ''),
                                   ('hex', 'HEX文件', ''), ('protocol', 'A2L模板（可选）', ''),
                                   ('pattern', '池名称正则', r'.*_pool')],
                           'zone': [('path', '车型JSON或Excel', '')],
                           'capture_preflight': [('a2l', 'A2L文件', ''), ('dbc', 'DBC文件', '')],
                           'board_prepare': [('source', '原始ASC', ''), ('dbc', 'DBC文件', '')]}
            for name, label, initial in definitions.get(key, []):
                edit = QLineEdit(initial)
                fields[name] = edit
                if name in ('path', 'elf', 'map', 'hex', 'protocol', 'a2l', 'dbc', 'source', 'baseline', 'candidate'):
                    row = QHBoxLayout()
                    row.addWidget(edit)
                    browse = QPushButton('选择…')
                    browse.clicked.connect(lambda checked=False, target=edit: self._browse(target))
                    row.addWidget(browse)
                    if key == 'probe_distances' and name == 'source':
                        public_directory_button = QPushButton('目录…')
                        public_directory_button.clicked.connect(lambda checked=False, public_target=edit: self._browse_directory(public_target))
                        row.addWidget(public_directory_button)
                    form.addRow(label, row)
                else:
                    form.addRow(label, edit)
            if key == 'probe_distances':
                self._public_distance_source = QComboBox()
                for public_label, public_value in (('PDC/SDW 报文距离', 'internal'),
                                             ('DECE 输出距离', 'dece'), ('原始回波距离', 'echo')):
                    self._public_distance_source.addItem(public_label, public_value)
                form.addRow('距离来源', self._public_distance_source)
            elif key == 'a2l':
                self._public_current_capture = QCheckBox('完整 32 项采集池')
                form.addRow('采集模式', self._public_current_capture)
                public_inputs_button = QPushButton('填入当前工程 Debug 构建产物')
                public_inputs_button.clicked.connect(self._populate_a2l_inputs)
                form.addRow(public_inputs_button)
            self._fields[key] = fields
            self._stack.addWidget(page)
        self._tool.currentIndexChanged.connect(self._stack.setCurrentIndex)
        root.addWidget(self._stack)
        actions = QHBoxLayout()
        self._run = QPushButton('执行')
        self._run.setObjectName('PrimaryButton')
        self._run.clicked.connect(self._start)
        cancel = QPushButton('停止任务')
        cancel.clicked.connect(self._cancel)
        actions.addWidget(self._run)
        actions.addWidget(cancel)
        self._public_open_output = QPushButton('打开结果目录')
        self._public_open_output.setEnabled(False)
        self._public_open_output.clicked.connect(self._open_result)
        actions.addWidget(self._public_open_output)
        self._public_view_uss = QPushButton('查看 USS 记录')
        self._public_view_uss.setEnabled(False)
        self._public_view_uss.clicked.connect(self._public_open_uss)
        actions.addWidget(self._public_view_uss)
        history = QPushButton('最近作业')
        history.clicked.connect(self._show_history)
        actions.addWidget(history)
        actions.addStretch(1)
        root.addLayout(actions)
        self._status = QLabel('选择工具并填写输入')
        root.addWidget(self._status)
        self._output = QPlainTextEdit()
        self._output.setReadOnly(True)
        self._output.setMaximumBlockCount(1000)
        root.addWidget(self._output, 1)
        self._timer = QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self._refresh)
        self._timer.start()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _browse。
    def _browse(self, edit):
        """由工程师选择工具输入，避免推测构建产物和协议文件。"""
        public_value, _ = QFileDialog.getOpenFileName(self, '选择输入文件')
        if public_value:
            edit.setText(public_value)

    def _browse_directory(self, public_target):
        '选择待处理的 ASC 目录并保留原始目录路径。'
        public_directory = QFileDialog.getExistingDirectory(self, '选择 ASC 目录')
        if public_directory:
            public_target.setText(public_directory)

    def _populate_a2l_inputs(self):
        '根据当前工程路径填入真实 Debug 产物，缺项留待用户确认。'
        from a2l_runtime import build_inputs
        try:
            public_inputs = build_inputs(self._settings['repo'])
            for public_name in ('elf', 'map', 'hex'):
                public_value = public_inputs.get(public_name)
                if public_value:
                    self._fields['a2l'][public_name].setText(str(public_value))
        except (OSError, ValueError, KeyError, TypeError) as public_error:
            self._status.setText('读取当前工程构建产物失败：' + str(public_error))

    def _open_result(self):
        '打开当前任务实际输出所在目录。'
        if not self._job_id:
            return
        public_result = self._jobs.status(self._job_id)
        public_output = Path(public_result.get('output') or '')
        if not public_output.is_dir():
            public_output = public_output.parent
        if public_output.is_dir() and hasattr(os, 'startfile'):
            os.startfile(str(public_output))

    def _public_open_uss(self):
        '查看当前 USS 作业导出的完整记录。'
        if not self._job_id:
            return
        public_result = self._jobs.status(self._job_id).get('result') or {}
        public_csv = public_result.get('csv')
        if public_csv and Path(public_csv).is_file():
            from .uss_records import UssRecordsDialog
            public_dialog = UssRecordsDialog(public_csv, self)
            public_dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            public_dialog.open()

    # 来源比对定位到 _start，项目维护署名为阙华庭（Quehuating）。
    def _start(self):
        """手动执行与AI使用同一作业服务和失败处理。"""
        public_operation = self._tool.currentData()
        args = {key: edit.text().strip() for key, edit in self._fields[public_operation].items()}
        if public_operation == 'probe_distances':
            args['distance_source'] = self._public_distance_source.currentData()
        elif public_operation == 'a2l':
            args['current_capture'] = self._public_current_capture.isChecked()
        public_result = self._jobs.start(public_operation, self._settings, args)
        if public_result.get('success'):
            self._job_id = public_result['job_id']
            self._public_open_output.setEnabled(False)
            self._public_view_uss.setEnabled(False)
            self._run.setEnabled(False)
        else:
            self._status.setText(public_result.get('error', '启动失败'))

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _show_history。
    def _show_history(self):
        """后台读取本工程历史，保留作业编号、输出位置与未确认状态。"""
        from .workers import TaskWorker
        if getattr(self, '_history_worker', None) is not None:
            return
        repo = self._settings['repo']
        worker = TaskWorker(lambda: self._jobs.history(repo))
        self._history_worker = worker
        worker.finished.connect(self._history_finished)
        worker.succeeded.connect(self._history_loaded)
        worker.failed.connect(self._status.setText)
        worker.start()

    # 阙华庭（Quehuating）维护核对点，关联实现 _history_finished。
    def _history_finished(self):
        """解除已完成的历史查询引用。"""
        self._history_worker = None

    # 来源比对定位到 _history_loaded，项目维护署名为阙华庭（Quehuating）。
    def _history_loaded(self, rows):
        """仅展示保存的作业结果，未确认状态由工程师核对实际产物。"""
        self._run.setEnabled(not self._jobs.busy())
        self._status.setText(f'本工程最近作业，共 {len(rows)} 条')
        self._output.setPlainText('\n\n'.join(
            f"{row['job_id']}  {row['operation']}  {row['state']}\n{row.get('output') or row['directory']}"
            for row in rows))

    # 阙华庭（Quehuating）维护核对点，关联实现 _cancel。
    def _cancel(self):
        """取消当前窗口启动的任务，避免停止其他工具任务。"""
        if self._job_id:
            result = self._jobs.cancel(self._job_id)
            if not result.get('success'):
                self._status.setText(result.get('error', '取消失败'))

    # 阙华庭（Quehuating）维护核对点，关联实现 _refresh。
    def _refresh(self):
        """读取内存快照，结果改变时才更新日志和结构化产物。"""
        if not self._job_id:
            return
        result = self._jobs.status(self._job_id)
        self._public_open_output.setEnabled(result.get('state') == 'completed' and bool(result.get('output')))
        self._public_view_uss.setEnabled(result.get('state') == 'completed' and
                                      result.get('operation') == 'parse_log' and
                                      bool((result.get('result') or {}).get('csv')))
        self._status.setText(str(result.get('state', '')) + ' ' + str(result.get('error', '')))
        text = result.get('log_tail', '')
        if result.get('result') is not None:
            text += '\n' + json.dumps(result['result'], ensure_ascii=False, indent=2)
        if text != self._last_result:
            self._last_result = text
            self._output.setPlainText(text[-30000:])
        self._run.setEnabled(not self._jobs.busy())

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
