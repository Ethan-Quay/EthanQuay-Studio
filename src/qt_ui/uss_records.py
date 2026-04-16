"""新 Qt USS 记录分页筛选，复用后台导出的完整 CSV；AI协作草稿，责任工程师待确认。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
from __future__ import annotations

import csv
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout)

from .workers import TaskWorker


def public_read_page(public_path, public_query, public_offset, public_cancel):
    """读取匹配行数和指定页，保留完整 CSV 字段及取消语义。"""
    public_selected = []
    public_total = 0
    public_search = public_query.casefold().strip()
    with Path(public_path).open(encoding='utf-8-sig', newline='') as public_stream:
        public_reader = csv.reader(public_stream)
        public_headers = next(public_reader, [])
        for public_row in public_reader:
            if public_cancel.is_set():
                return None
            if public_search and not any(public_search in public_cell.casefold() for public_cell in public_row):
                continue
            if public_offset <= public_total < public_offset + 100:
                public_selected.append(public_row)
            public_total += 1
    return public_headers, public_selected, public_total, public_offset


class UssRecordsDialog(QDialog):
    """查看解析后的完整 USS 记录，并按文本筛选和分页。"""

    def __init__(self, public_path, parent=None):
        """固定本次作业的 CSV，后台扫描避免阻塞界面。"""
        super().__init__(parent)
        self.setWindowTitle('USS 日志记录')
        self.resize(1100, 620)
        self._public_path = Path(public_path)
        self._public_offset = 0
        self._public_worker = None
        self._public_closed = False
        public_layout = QVBoxLayout(self)
        self._public_query = QLineEdit()
        self._public_query.setPlaceholderText('搜索时间、状态、数值或原始日志')
        public_layout.addWidget(self._public_query)
        self._public_table = QTableWidget()
        self._public_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        public_layout.addWidget(self._public_table, 1)
        public_footer = QHBoxLayout()
        self._public_previous = QPushButton('上一页')
        self._public_previous.clicked.connect(self._public_previous_page)
        public_footer.addWidget(self._public_previous)
        self._public_next = QPushButton('下一页')
        self._public_next.clicked.connect(self._public_next_page)
        public_footer.addWidget(self._public_next)
        self._public_status = QLabel()
        public_footer.addWidget(self._public_status, 1)
        public_layout.addLayout(public_footer)
        self._public_debounce = QTimer(self)
        self._public_debounce.setSingleShot(True)
        self._public_debounce.setInterval(200)
        self._public_debounce.timeout.connect(self._public_search)
        self._public_query.textChanged.connect(self._public_debounce.start)
        self._public_load()

    def _public_search(self):
        """从首页搜索当前文本。"""
        self._public_offset = 0
        self._public_load()

    def _public_previous_page(self):
        """请求上一页匹配结果。"""
        self._public_offset = max(0, self._public_offset - 100)
        self._public_load()

    def _public_next_page(self):
        """请求下一页匹配结果。"""
        self._public_offset += 100
        self._public_load()

    def _public_load(self):
        """取消过期扫描并在后台读取当前查询页。"""
        if self._public_worker is not None:
            self._public_worker.request_stop()
        public_path = self._public_path
        public_query = self._public_query.text()
        public_offset = self._public_offset
        public_worker = TaskWorker(lambda: public_read_page(public_path, public_query, public_offset, public_worker.stopped))
        self._public_worker = public_worker
        public_worker.succeeded.connect(self._public_render)
        public_worker.failed.connect(self._public_failed)
        public_worker.finished.connect(self._public_finished)
        self._public_previous.setEnabled(False)
        self._public_next.setEnabled(False)
        self._public_status.setText('正在读取记录…')
        public_worker.start()

    def _public_render(self, public_result):
        """仅显示当前请求的实际记录，不改变 CSV 原文。"""
        if self._public_closed or self.sender() is not self._public_worker or public_result is None:
            return
        public_headers, public_rows, public_total, public_offset = public_result
        self._public_table.setColumnCount(len(public_headers))
        self._public_table.setHorizontalHeaderLabels(public_headers)
        self._public_table.setRowCount(len(public_rows))
        for public_row_number, public_row in enumerate(public_rows):
            for public_column, public_value in enumerate(public_row[:len(public_headers)]):
                self._public_table.setItem(public_row_number, public_column, QTableWidgetItem(public_value))
        self._public_previous.setEnabled(public_offset > 0)
        self._public_next.setEnabled(public_offset + len(public_rows) < public_total)
        self._public_status.setText(f'匹配 {public_total} 条，当前显示 {len(public_rows)} 条')

    def _public_failed(self, public_error):
        """展示当前请求的读取失败原因。"""
        if not self._public_closed and self.sender() is self._public_worker:
            self._public_status.setText('读取失败：' + public_error)

    def _public_finished(self):
        """仅解除已完成的当前线程引用。"""
        if self.sender() is self._public_worker:
            self._public_worker = None

    def done(self, public_result):
        """关闭时取消当前文件扫描。"""
        self._public_closed = True
        self._public_debounce.stop()
        if self._public_worker is not None:
            self._public_worker.request_stop()
        super().done(public_result)
