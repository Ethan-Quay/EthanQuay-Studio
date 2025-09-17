"""HostSim engineering page for the repository-owned board capture/replay tools."""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: capture/board_capture_page.py
from __future__ import annotations

import datetime as dt
import os
from pathlib import Path
import subprocess
import sys
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from engineering_paths import check_export_path
from sim_runtime import hidden_flags


def _default_a2l(repo: Path) -> str:
    return str(repo / "Asr/01_AsrConfig/output/bin/TRICORE_TC39XX_01_AsrConfig_EXAMPLE_VARIANT_FORMAT.a2l")


def _default_dbc(studio) -> str:
    configured = str(studio.dbc.get()).strip()
    if configured and Path(configured).is_file():
        return configured
    bundled = studio.tool_home / "assets/PUBLIC_TARGET_Log.dbc"
    return str(bundled) if bundled.is_file() else ""


def add_board_capture_page(studio) -> None:
    from board_console import BoardConsole
    page = ttk.Frame(studio.debug_notebook, padding=4)
    studio.debug_notebook.add(page, text="板载录制/回灌")
    repo = Path(studio.repo.get()).expanduser() if studio.repo.get() else Path()
    studio.board_a2l = tk.StringVar(studio, str(studio.board_a2l_value or _default_a2l(repo)))
    studio.board_dbc = tk.StringVar(studio, str(studio.board_dbc_value or _default_dbc(studio)))
    studio.board_capture_dir = tk.StringVar(studio, str(studio.board_capture_dir_value))
    studio.board_replay_dir = tk.StringVar(studio, str(studio.board_replay_dir_value))
    studio.board_tool_status = tk.StringVar(studio, "内嵌工作区就绪；未连接板端")
    studio.board_capture_process = None
    studio.board_capture_log = None
    def status(value):
        studio.board_tool_status.set(value)
        if studio.debug_notebook.select()==str(page): studio.state.set('板载工作区 · '+value)
    def saved(directory):
        studio.board_console.last_saved_directory=directory
        studio.detail.set('录制已保存：'+str(directory))
    studio.board_console=BoardConsole(page, studio=studio,
        a2l_var=studio.board_a2l, dbc_var=studio.board_dbc, log_dir_var=studio.board_capture_dir,
        protect_output=lambda path: check_export_path(path,studio.repo.get()),
        on_status=status,on_saved=saved)
    studio.board_console.pack(fill='both',expand=True)
    studio.board_capture_button=studio.board_console.start_button
    studio.board_contract_button=studio.board_console.contract_button
    studio.board_import_button=studio.board_console.import_button
    studio.board_prepare_button=studio.board_console.prepare_button


def choose_file(studio, variable, pattern):
    value = filedialog.askopenfilename(
        parent=studio, filetypes=[("项目文件", pattern), ("所有文件", "*.*")])
    if value:
        variable.set(value)
        studio._save()


def choose_dir(studio, variable):
    value = filedialog.askdirectory(parent=studio, initialdir=variable.get() or None)
    if value:
        variable.set(value)
        studio._save()


def check_contract(studio):
    try:
        from board_tool_bridge import resolve_tool_directory, validate_capture_contract
        repo = Path(studio.repo.get()).expanduser().resolve()
        tool_dir = resolve_tool_directory(repo)
        result = validate_capture_contract(tool_dir, studio.board_a2l.get(), studio.board_dbc.get())
    except Exception as error:
        studio.board_tool_status.set("A2L/DBC契约检查失败：" + str(error))
        messagebox.showerror("XCP录制契约无效", str(error), parent=studio)
        return False
    studio._save()
    studio.board_tool_status.set(
        f"契约通过：{result['input_pool_count']}个回灌输入池，长度/DBC信号匹配；未连接板端。")
    return True


def launch_capture(studio):
    """Compatibility action; focus the existing embedded panel, never launch another GUI."""
    studio.debug_notebook.select(studio.board_console.master)
    studio.board_console.connection_visible.set(True)
    studio.board_console._toggle_connection()


def import_capture(studio):
    values = filedialog.askopenfilenames(
        parent=studio, title="导入PDC_XCP录制ASC",
        initialdir=studio.board_capture_dir.get() or None,
        filetypes=[("ASC日志", "*.asc")])
    if values:
        # Keep replay decoding aligned with the DBC used by the recorder.
        if studio.board_dbc.get().strip():
            studio.dbc.set(studio.board_dbc.get())
            studio._save()
        studio._add(values)
        studio.board_tool_status.set(f"已将{len(values)}个录制ASC加入主回灌队列。")


def prepare_replay(studio):
    studio._prepare_board_vehicle_replay()
