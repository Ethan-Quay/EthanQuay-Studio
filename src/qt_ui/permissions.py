"""Qt工程授权确认窗，复用宿主任务和权限契约；AI协作草稿，责任工程师待确认。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: qt_ui/permissions.py
from __future__ import annotations

import time
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QLabel,
                               QLineEdit, QPlainTextEdit, QVBoxLayout)


# 来源比对定位到 show_agent_question，项目维护署名为阙华庭（Quehuating）。
def show_agent_question(parent, worker, question):
    """只展示当前任务的有效申请，返回结果经Event交给后台权限服务。"""
    if worker is None or worker.stop.is_set() or time.monotonic() >= question['deadline']:
        question['done'].set()
        return
    proposal = question['proposal']
    dialog = QDialog(parent)
    dialog.setWindowTitle('研发操作确认')
    dialog.resize(600, 440)
    layout = QVBoxLayout(dialog)
    description = QLabel(str(proposal.get('reason', '')))
    description.setWordWrap(True)
    layout.addWidget(description)
    details = QPlainTextEdit()
    details.setReadOnly(True)
    if question['kind'] == 'write':
        details.setPlainText(str(proposal.get('path', '')) + '\n\n' + str(proposal.get('content', '')))
    else:
        details.setPlainText('工程 ' + str(proposal.get('root', '')) + '\n任务 ' + str(proposal.get('task_id', '')) + '\n' +
                             '操作 ' + str(proposal.get('mode', '')) + '\n' +
                             '\n'.join(proposal.get('paths', [])))
    layout.addWidget(details)
    verification = QLineEdit(str(proposal.get('verification', '')))
    verification.setPlaceholderText('实际具备的验证条件与依据')
    critical = QCheckBox('关键变更')
    critical.setChecked(bool(proposal.get('critical')))
    review = QCheckBox('已具备独立审查能力')
    for widget in (verification, critical, review):
        widget.setVisible(question['kind'] == 'permissions' and proposal.get('mode') == 'write_project')
        layout.addWidget(widget)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.button(QDialogButtonBox.StandardButton.Ok).setText('批准本次操作')
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    timer = QTimer(dialog)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 check_lifetime。
    def check_lifetime():
        """过期、停止或关闭时取消尚未回答的确认窗。"""
        if worker.stop.is_set() or worker.closed.is_set() or time.monotonic() >= question['deadline']:
            dialog.reject()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 finish。
    def finish(code):
        """返回工程师实际选择，后台仍核验范围、版本与撤销状态。"""
        timer.stop()
        valid = code == QDialog.DialogCode.Accepted and not worker.stop.is_set()
        if valid and question['kind'] == 'write':
            question['answer'] = True
        elif valid:
            question['answer'] = {
                **proposal, 'verification': verification.text().strip(),
                'critical': critical.isChecked(), 'review_available': review.isChecked(),
                'delete_confirmed': proposal.get('mode') == 'delete_project',
            }
        question['done'].set()
        dialog.deleteLater()

    timer.timeout.connect(check_lifetime)
    dialog.finished.connect(finish)
    timer.start(100)
    dialog.open()
