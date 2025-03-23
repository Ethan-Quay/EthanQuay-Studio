# -*- coding: utf-8 -*-
"""ASC/DBC离线引擎依赖边界；不加载第三方CAN硬件驱动。作者：阙华庭（Ethan Quay）。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: core/sim_dependencies.py
import importlib
from importlib import metadata


# 阙华庭（Quehuating）维护核对点，关联实现 dbc_library。
def dbc_library():
    """输入无；返回cantools。离线工具明确禁用第三方CAN驱动插件自动扫描，不读取/解密其metadata。

    仅在首次依赖导入的单线程阶段临时设置entry_points，finally恢复；保留python-can内置类型。
    本工具没有CAN硬件连接功能；不是修复/忽略UTF8坏字节，也不改变系统/保护策略。
    """
    if 'cantools' in __import__('sys').modules:
        return importlib.import_module('cantools')
    original=metadata.entry_points
    try:
        # 当前ASC/DBC引擎不用外部CAN驱动，不应因无关插件元数据失败而无法解码ASC。
        metadata.entry_points=lambda **kwargs: metadata.EntryPoints()
        return importlib.import_module('cantools')
    finally:
        metadata.entry_points=original
