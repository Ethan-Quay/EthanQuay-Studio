"""Studio工程工具页与独立健康诊断入口装配。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tools_pages/engineering_ui.py
from pathlib import Path
import tkinter as tk
from tkinter import ttk
from zone_editor import ZoneEditor
from probe_distances import ProbeDistanceGui
from sim_runtime import home
from sdw_calculator import SDWCalculator


def engineering_dbc(configured=""):
    """仅使用用户选定的DBC；旧工程示例DBC不能自动代表当前工程。"""
    return configured.strip()


def add_engineering_pages(studio):
    """在同一Studio窗口接入工程工具页；页面初始化不执行算法、构建或硬件操作。
    工程健康由侧栏入口打开独立详情窗，编号页签保持对应的工具职责。
    00 AI协作工作区由 add_ai_workspace_page 挂载，必须在所有页签创建后由 studio_ui 调用以保证 index=0。"""
    from ai_workspace_page import add_ai_workspace_page
    add_ai_workspace_page(studio)
    from project_page import ProjectHealth
    nav_list = studio.studio_nav_canvas.master
    studio.project_health = ProjectHealth(nav_list.master, studio)
    studio.project_health.pack(side='bottom', fill='x', before=nav_list, padx=12, pady=(4, 8))
    from board_capture_page import add_board_capture_page
    add_board_capture_page(studio)
    zone = ZoneEditor(studio.debug_notebook, protected_repo=lambda: studio.repo.get())
    studio.debug_notebook.add(zone, text='Zone 区域编辑')
    studio.zone_editor = zone

    probe = ttk.Frame(studio.debug_notebook)
    studio.debug_notebook.add(probe, text='探头距离提取')
    bar = ttk.Frame(probe, padding=(12, 8))
    bar.pack(fill='x')
    ttk.Label(bar, text='直接读取 Log 已有的 PDC / DECE / 原始回波距离，三选一；不执行算法仿真。').pack(side='left')
    container = ttk.Frame(probe)
    container.pack(fill='both', expand=True)
    panel = ProbeDistanceGui(container, embedded=True, dbc=engineering_dbc(studio.dbc.get()),
                             protected_repo=lambda: studio.repo.get())
    studio.probe_distance_panel = panel

    def use_inputs():
        """带入用户明确选择的DBC和首条ASC，供现有距离提取页面读取。"""
        panel.dbc_var.set(engineering_dbc(studio.dbc.get()))
        if studio.files:
            panel.input_var.set(str(studio.files[0]))
            panel._set_status('已带入回灌列表第一个 ASC；批量解析可在本页选择目录。')
        else:
            panel._set_status('回灌列表还没有 ASC，请在本页选择文件或目录。')
    ttk.Button(bar, text='带入回灌页 ASC / DBC', command=use_inputs).pack(side='right')

    from uss_log_parser_page import USSLogParserPage
    studio.uss_log_parser_page = USSLogParserPage(studio.debug_notebook,
        protected_repo=lambda: studio.repo.get())
    studio.debug_notebook.add(studio.uss_log_parser_page, text='USS Log解析')

    from a2l_ui import A2LGeneratorPage
    studio.a2l_page = A2LGeneratorPage(studio.debug_notebook, studio=studio)
    studio.debug_notebook.add(studio.a2l_page, text='生成A2L')

    sdw = SDWCalculator(studio.debug_notebook, protected_repo=lambda: studio.repo.get())
    studio.debug_notebook.add(sdw, text='SDW 参数计算')
    studio.sdw_calculator = sdw
