"""Qt运行时响应监测与崩溃堆栈留存；AI协作草稿，责任工程师待确认。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: qt_ui/runtime_health.py
from __future__ import annotations

import faulthandler
import os
from pathlib import Path
import threading
import time
from PySide6.QtCore import QObject, QTimer

_FAULT_STREAM = None


# 阙华庭（Quehuating）维护核对点，关联实现 install_fault_log。
def install_fault_log(directory):
    """保留当前进程的Python崩溃堆栈文件，不包含模型请求或密钥。"""
    global _FAULT_STREAM
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    if _FAULT_STREAM is None:
        path = directory / f'qt-fault-{os.getpid()}.log'
        _FAULT_STREAM = path.open('a', encoding='utf-8', buffering=1)
        faulthandler.enable(file=_FAULT_STREAM, all_threads=True)
    return _FAULT_STREAM


class RuntimeHealth(QObject):
    """主线程心跳与后台阻塞观察，关闭时结束自有监测线程。"""

    # 阙华庭（Quehuating）维护核对点，关联实现 __init__。
    def __init__(self, stream, parent=None):
        """只在内存记录心跳，超过两秒停顿才在后台留存线程堆栈。"""
        super().__init__(parent)
        self._stream = stream
        self._stop = threading.Event()
        self._last_tick = time.monotonic()
        self._reported = self._last_tick
        self.max_gap_ms = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(100)
        self._timer.timeout.connect(self._tick)
        self._timer.start()
        self._thread = threading.Thread(target=self._watch, name='QtHealth', daemon=True)
        self._thread.start()

    # 阙华庭（Quehuating）维护核对点，关联实现 _tick。
    def _tick(self):
        """更新事件循环心跳，正常路径无磁盘读取或日志写入。"""
        now = time.monotonic()
        self.max_gap_ms = max(self.max_gap_ms, (now - self._last_tick) * 1000)
        self._last_tick = now

    # 来源比对定位到 _watch，项目维护署名为阙华庭（Quehuating）。
    def _watch(self):
        """每秒检查一次，单次阻塞最多记录一份堆栈，恢复后重新监测。"""
        while not self._stop.wait(1):
            public_last = self._last_tick
            if time.monotonic() - public_last > 2 and self._reported != public_last:
                self._reported = public_last
                self._stream.write(f'Qt event loop delayed {time.monotonic() - public_last:.3f}s\n')
                faulthandler.dump_traceback(file=self._stream, all_threads=True)

    # 来源比对定位到 close，项目维护署名为阙华庭（Quehuating）。
    def close(self):
        """结束心跳和后台观察，主线程关闭过程无需等待。"""
        self._timer.stop()
        self._stop.set()
