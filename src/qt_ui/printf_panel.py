"""新 Qt 算法 printf 日志查看；AI协作草稿，责任工程师待确认。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
from __future__ import annotations

from pathlib import Path
import shutil

from PySide6.QtCore import QTimer
from PySide6.QtGui import QTextDocument
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QFileDialog,
                               QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QVBoxLayout)

from .workers import TaskWorker


class PrintfPanel(QDialog):
    """后台增量读取真实日志，提供查找、复制与完整原件保存。"""

    def __init__(self, public_path=None, parent=None):
        """绑定可选的配套日志，关闭后结束后台读取。"""
        super().__init__(parent)
        self.setWindowTitle('算法 printf 输出')
        self.resize(950, 620)
        self._public_tail = None
        self._public_worker = None
        self._public_generation = 0
        self._public_closed = False
        public_layout = QVBoxLayout(self)
        public_actions = QHBoxLayout()
        public_open = QPushButton('打开日志…')
        public_open.clicked.connect(self._public_choose)
        public_actions.addWidget(public_open)
        self._public_encoding = QComboBox()
        self._public_encoding.addItems(('自动', 'UTF-8', 'GB18030'))
        self._public_encoding.currentIndexChanged.connect(self._public_encoding_changed)
        public_actions.addWidget(self._public_encoding)
        self._public_follow = QCheckBox('自动滚动')
        self._public_follow.setChecked(True)
        public_actions.addWidget(self._public_follow)
        public_copy = QPushButton('复制显示')
        public_copy.clicked.connect(lambda: QApplication.clipboard().setText(self._public_output.toPlainText()))
        public_actions.addWidget(public_copy)
        public_save = QPushButton('保存完整日志…')
        public_save.clicked.connect(self._public_save)
        public_actions.addWidget(public_save)
        public_layout.addLayout(public_actions)
        public_search_row = QHBoxLayout()
        self._public_search = QLineEdit()
        self._public_search.setPlaceholderText('查找当前显示内容')
        self._public_search.returnPressed.connect(self._public_find)
        public_search_row.addWidget(self._public_search, 1)
        public_find_button = QPushButton('查找下一处')
        public_find_button.clicked.connect(self._public_find)
        public_search_row.addWidget(public_find_button)
        public_layout.addLayout(public_search_row)
        self._public_output = QPlainTextEdit()
        self._public_output.setReadOnly(True)
        self._public_output.document().setMaximumBlockCount(5000)
        public_layout.addWidget(self._public_output, 1)
        self._public_status = QLabel('选择算法printf.log；历史诊断记录本身不会重新执行算法。')
        self._public_status.setWordWrap(True)
        public_layout.addWidget(self._public_status)
        self._public_timer = QTimer(self)
        self._public_timer.setInterval(400)
        self._public_timer.timeout.connect(self._public_poll)
        self._public_timer.start()
        if public_path and Path(public_path).is_file():
            self._public_set_path(public_path)

    def _public_choose(self):
        """选择已有日志，取消时保持当前内容。"""
        public_path, _ = QFileDialog.getOpenFileName(self, '打开算法日志', '', '日志 (*.log *.txt);;所有文件 (*)')
        if public_path:
            self._public_set_path(public_path)

    def _public_set_path(self, public_path):
        """切换日志时使旧后台读取结果失效。"""
        from printf_console import PrintfTail
        self._public_generation += 1
        public_mode = {'自动': 'auto', 'UTF-8': 'utf-8', 'GB18030': 'gb18030'}[self._public_encoding.currentText()]
        self._public_tail = PrintfTail(public_path, public_mode)
        self._public_output.clear()
        self._public_status.setText(str(public_path))
        self._public_poll()

    def _public_encoding_changed(self):
        """切换编码后从文件开始重新读取。"""
        if self._public_tail is not None:
            self._public_set_path(self._public_tail.path)

    def _public_poll(self):
        """后台增量读短块并保持单次任务独占。"""
        if self._public_tail is None or self._public_worker is not None or self._public_closed:
            return
        public_tail = self._public_tail
        public_generation = self._public_generation
        self._public_worker = TaskWorker(lambda: (public_generation, public_tail.read()))
        self._public_worker.succeeded.connect(self._public_append)
        self._public_worker.failed.connect(self._public_status.setText)
        self._public_worker.finished.connect(self._public_finished)
        self._public_worker.start()

    def _public_append(self, public_result):
        """只显示当前日志的新内容并限制窗口内存。"""
        public_generation, public_text = public_result
        if self._public_closed or public_generation != self._public_generation or not public_text:
            return
        self._public_output.moveCursor(self._public_output.textCursor().MoveOperation.End)
        self._public_output.insertPlainText(public_text)
        if self._public_output.document().characterCount() > 240000:
            public_cursor = self._public_output.textCursor()
            public_cursor.movePosition(public_cursor.MoveOperation.Start)
            public_cursor.movePosition(public_cursor.MoveOperation.Right, public_cursor.MoveMode.KeepAnchor,
                                    self._public_output.document().characterCount() - 240000)
            public_cursor.removeSelectedText()
        if self._public_follow.isChecked():
            self._public_output.verticalScrollBar().setValue(self._public_output.verticalScrollBar().maximum())
        self._public_status.setText(f'已读 {self._public_tail.offset:,} 字节 · {self._public_tail.effective_encoding} · {self._public_tail.path}')

    def _public_finished(self):
        """解除已完成读取任务的引用。"""
        self._public_worker = None

    def _public_find(self):
        """搜索当前可见缓存，未找到时从头循环。"""
        public_query = self._public_search.text()
        if not public_query:
            return
        if not self._public_output.find(public_query):
            public_cursor = self._public_output.textCursor()
            public_cursor.movePosition(public_cursor.MoveOperation.Start)
            self._public_output.setTextCursor(public_cursor)
            if not self._public_output.find(public_query):
                self._public_status.setText('当前显示内容没有匹配项')
        self._public_follow.setChecked(False)

    def _public_save(self):
        """复制完整原始日志，后台完成后报告结果。"""
        if self._public_tail is None or self._public_worker is not None:
            return
        public_source = self._public_tail.path
        public_target, _ = QFileDialog.getSaveFileName(self, '保存完整日志', public_source.name, '日志 (*.log)')
        if not public_target or Path(public_target).resolve() == public_source.resolve():
            return
        self._public_worker = TaskWorker(lambda: shutil.copyfile(public_source, public_target))
        self._public_worker.succeeded.connect(lambda public_value: self._public_status.setText('已保存 ' + str(public_value)))
        self._public_worker.failed.connect(self._public_status.setText)
        self._public_worker.finished.connect(self._public_finished)
        self._public_worker.start()

    def done(self, public_result):
        """结束轮询，等待中的后台任务由全局线程登记回收。"""
        self._public_closed = True
        self._public_timer.stop()
        if self._public_worker is not None:
            self._public_worker.request_stop()
        super().done(public_result)
