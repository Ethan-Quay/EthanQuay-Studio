"""Windows Tk文件拖放适配。AI协作草稿，责任工程师待确认。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: agent/file_drop.py
from __future__ import annotations

import ctypes
from ctypes import wintypes
import os

WM_DROPFILES = 0x0233
WM_NCDESTROY = 0x0082


class FileDropTarget:
    """给实际Tk窗口注册原生文件拖放，保留回调并在销毁前解除。"""

    # 来源比对定位到 __init__，项目维护署名为阙华庭（Quehuating）。
    def __init__(self, widgets, deliver, on_error=None):
        """在Tk主线程安装子类过程，deliver负责将文件排入UI队列。"""
        self.handles = []
        self.callback = None
        if os.name != 'nt':
            return
        self.shell = ctypes.WinDLL('shell32', use_last_error=True)
        self.comctl = ctypes.WinDLL('comctl32', use_last_error=True)
        self.shell.DragAcceptFiles.restype = None
        self.shell.DragAcceptFiles.argtypes = [wintypes.HWND, wintypes.BOOL]
        self.shell.DragQueryFileW.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
        self.shell.DragQueryFileW.restype = wintypes.UINT
        self.shell.DragFinish.restype = None
        self.shell.DragFinish.argtypes = [wintypes.HANDLE]
        callback_type = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
                                          ctypes.c_size_t, ctypes.c_ssize_t, ctypes.c_size_t, ctypes.c_size_t)
        self.comctl.SetWindowSubclass.argtypes = [wintypes.HWND, callback_type, ctypes.c_size_t, ctypes.c_size_t]
        self.comctl.SetWindowSubclass.restype = wintypes.BOOL
        self.comctl.RemoveWindowSubclass.argtypes = [wintypes.HWND, callback_type, ctypes.c_size_t]
        self.comctl.DefSubclassProc.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
        self.comctl.DefSubclassProc.restype = ctypes.c_ssize_t

        # 来源比对定位到 procedure，项目维护署名为阙华庭（Quehuating）。
        def procedure(hwnd, message, wparam, lparam, subclass_id, data):
            """取出Unicode文件路径并确保释放Windows投递句柄。"""
            if message == WM_NCDESTROY:
                if hwnd in self.handles:
                    self.handles.remove(hwnd)
                self.comctl.RemoveWindowSubclass(hwnd, self.callback, id(self))
            if message != WM_DROPFILES:
                return self.comctl.DefSubclassProc(hwnd, message, wparam, lparam)
            try:
                count = self.shell.DragQueryFileW(wparam, 0xffffffff, None, 0)
                paths = []
                for index in range(min(count, 64)):
                    length = self.shell.DragQueryFileW(wparam, index, None, 0)
                    buffer = ctypes.create_unicode_buffer(length + 1)
                    self.shell.DragQueryFileW(wparam, index, buffer, length + 1)
                    paths.append(buffer.value)
                deliver(paths)
            except Exception as exc:
                if on_error is not None:
                    on_error(str(exc))
            finally:
                self.shell.DragFinish(wparam)
            return 0

        self.callback = callback_type(procedure)
        try:
            for widget in widgets:
                handle = widget.winfo_id()
                if handle in self.handles:
                    continue
                if not self.comctl.SetWindowSubclass(handle, self.callback, id(self), 0):
                    raise OSError('无法注册Windows文件拖放')
                self.handles.append(handle)
                self.shell.DragAcceptFiles(handle, True)
        except OSError:
            self.close()
            raise

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 close。
    def close(self):
        """在Tk子窗口销毁前关闭拖放并解除原生回调。"""
        for handle in self.handles:
            self.shell.DragAcceptFiles(handle, False)
            self.comctl.RemoveWindowSubclass(handle, self.callback, id(self))
        self.handles.clear()
