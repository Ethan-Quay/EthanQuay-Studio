"""Qt后台短任务、取消信号与活动线程登记；AI协作草稿，责任工程师待确认。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: qt_ui/workers.py
from __future__ import annotations

import threading
from PySide6.QtCore import QThread, Signal, Slot

_ACTIVE = set()


# 来源比对定位到 active_workers，项目维护署名为阙华庭（Quehuating）。
def active_workers():
    """返回仍受宿主持有的后台任务，供窗口异步关闭检查。"""
    return tuple(_ACTIVE)


class TaskWorker(QThread):
    """执行有超时约束的文件或网络操作，结果只经信号传给主线程。"""

    succeeded = Signal(object)
    failed = Signal(str)

    # 阙华庭（Quehuating）维护核对点，关联实现 __init__。
    def __init__(self, operation, cancel=None, cancellable=True):
        """绑定无参任务及可选取消函数，保持线程引用直到finished。"""
        super().__init__()
        self._operation = operation
        self._cancel = cancel
        self._cancellable = cancellable
        self.stopped = threading.Event()
        _ACTIVE.add(self)
        self.finished.connect(self._release)

    # 阙华庭（Quehuating）维护核对点，关联实现 request_stop。
    def request_stop(self):
        """标记取消并中断支持取消的底层操作，取消后的结果停止发布。"""
        if not self._cancellable:
            return
        self.stopped.set()
        if self._cancel is not None:
            self._cancel()

    # 来源比对定位到 run，项目维护署名为阙华庭（Quehuating）。
    def run(self):
        """在后台执行任务，明确发布成功或失败，始终由finished收尾。"""
        try:
            public_value = self._operation()
            if not self.stopped.is_set():
                self.succeeded.emit(public_value)
        except Exception as error:
            if not self.stopped.is_set():
                self.failed.emit(str(error))

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _release。
    @Slot()
    def _release(self):
        """在线程完成后释放任务闭包与全局持有，避免积累历史任务。"""
        _ACTIVE.discard(self)
        self._operation = None
        self._cancel = None
        self.deleteLater()
