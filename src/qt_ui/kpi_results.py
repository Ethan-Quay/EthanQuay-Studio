"""新 Qt KPI 结果筛选与逐条原因查看；AI协作草稿，责任工程师待确认。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtWidgets import (QComboBox, QDialog, QHBoxLayout, QLabel, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout)

from .workers import TaskWorker


def public_load_kpi(public_path):
    """读取实际 KPI 摘要，并复用既有障碍物汇总口径。"""
    from pdc_kpi import summarize_rows
    public_data = json.loads(Path(public_path).read_text(encoding='utf-8-sig'))
    public_rows = [public_row for public_result in public_data['results'] for public_row in public_result['rows']]
    public_summary = []
    for public_row in summarize_rows(public_rows):
        public_summary.append({**public_row, '最终报警输出范围': public_row['各Log最终报警范围'],
                            '结论': public_row['汇总结论'], '原Log完整路径': str(public_row['Log数量']) + ' 份日志',
                            '原因': f"符合 {public_row['符合数量']}，不符合 {public_row['不符合数量']}，数据不足 {public_row['数据不足数量']}，待确认 {public_row['配置待确认数量']}；不符合日志：{public_row['不符合Log']}"})
    return public_data.get('analysis_mode', ''), public_rows, public_summary


class KpiResultsDialog(QDialog):
    """显示障碍物汇总和逐日志明细，并保留原结论及原因。"""

    def __init__(self, public_path, parent=None):
        """后台读取本次任务实际产物。"""
        super().__init__(parent)
        self.setWindowTitle('KPI 统计结果')
        self.resize(1050, 620)
        self._public_rows = []
        self._public_summary = []
        self._public_display = []
        self._public_offset = 0
        self._public_closed = False
        public_layout = QVBoxLayout(self)
        public_controls = QHBoxLayout()
        self._public_view = QComboBox()
        self._public_view.addItems(('障碍物汇总', '逐日志明细'))
        self._public_view.currentIndexChanged.connect(self._public_reset)
        public_controls.addWidget(self._public_view)
        self._public_filter = QComboBox()
        self._public_filter.addItems(('全部', '符合KPI', '不符合KPI', '数据不足', '配置待确认'))
        self._public_filter.currentIndexChanged.connect(self._public_reset)
        public_controls.addWidget(self._public_filter)
        public_controls.addStretch(1)
        public_layout.addLayout(public_controls)
        self._public_table = QTableWidget()
        self._public_table.setColumnCount(7)
        self._public_table.setHorizontalHeaderLabels(('障碍物', '系统', 'KPI要求', '最终报警范围', '结论', '输出方位', '日志来源'))
        self._public_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._public_table.itemSelectionChanged.connect(self._public_show_reason)
        public_layout.addWidget(self._public_table, 1)
        self._public_reason = QLabel()
        self._public_reason.setWordWrap(True)
        public_layout.addWidget(self._public_reason)
        public_footer = QHBoxLayout()
        self._public_previous = QPushButton('上一页')
        self._public_previous.clicked.connect(self._public_previous_page)
        public_footer.addWidget(self._public_previous)
        self._public_next = QPushButton('下一页')
        self._public_next.clicked.connect(self._public_next_page)
        public_footer.addWidget(self._public_next)
        self._public_status = QLabel('正在读取 KPI 结果…')
        public_footer.addWidget(self._public_status, 1)
        public_layout.addLayout(public_footer)
        self._public_worker = TaskWorker(lambda: public_load_kpi(public_path))
        self._public_worker.succeeded.connect(self._public_loaded)
        self._public_worker.failed.connect(self._public_status.setText)
        self._public_worker.finished.connect(self._public_finished)
        self._public_worker.start()

    def _public_loaded(self, public_result):
        """接收当前结果，展示真实统计方式。"""
        if self._public_closed:
            return
        self._public_mode, self._public_rows, self._public_summary = public_result
        self._public_render()

    def _public_finished(self):
        """释放已完成的后台任务引用。"""
        self._public_worker = None

    def _public_reset(self):
        """切换口径或结论时返回第一页。"""
        self._public_offset = 0
        self._public_render()

    def _public_previous_page(self):
        """显示上一页。"""
        self._public_offset = max(0, self._public_offset - 100)
        self._public_render()

    def _public_next_page(self):
        """显示下一页。"""
        self._public_offset += 100
        self._public_render()

    def _public_render(self):
        """显示选定视图和结论的当前页。"""
        public_source = self._public_summary if self._public_view.currentIndex() == 0 else self._public_rows
        public_filter = self._public_filter.currentText()
        self._public_display = [public_row for public_row in public_source if public_filter == '全部' or public_row.get('结论') == public_filter]
        public_page = self._public_display[self._public_offset:self._public_offset + 100]
        public_fields = ('障碍物', '系统', 'KPI要求', '最终报警输出范围', '结论', '输出方位', '原Log完整路径')
        self._public_table.setRowCount(len(public_page))
        for public_index, public_row in enumerate(public_page):
            for public_column, public_key in enumerate(public_fields):
                self._public_table.setItem(public_index, public_column, QTableWidgetItem(str(public_row.get(public_key, ''))))
        self._public_previous.setEnabled(self._public_offset > 0)
        self._public_next.setEnabled(self._public_offset + len(public_page) < len(self._public_display))
        self._public_status.setText(f"{getattr(self, '_public_mode', '')} · 共 {len(self._public_display)} 条")
        self._public_reason.clear()

    def _public_show_reason(self):
        """显示选中条目的原始原因与来源。"""
        public_index = self._public_offset + self._public_table.currentRow()
        if 0 <= public_index < len(self._public_display):
            public_row = self._public_display[public_index]
            self._public_reason.setText(str(public_row.get('原因', '')) + '\n' + str(public_row.get('原Log完整路径', '')))

    def done(self, public_result):
        """关闭时取消尚未发布的结果。"""
        self._public_closed = True
        if self._public_worker is not None:
            self._public_worker.request_stop()
        super().done(public_result)
