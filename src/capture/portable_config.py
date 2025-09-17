# -*- coding: utf-8 -*-
"""可搬移发行包的初始路径配置；不改变算法输入或核验门禁。作者：阙华庭（Ethan Quay）。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: capture/portable_config.py
from pathlib import Path
import json
import os
import shutil


def defaults(tool_home):
    """按当前仓库和本机环境生成设置，不读取旧工程manifest或个人固定路径。"""
    from project_context import defaults as project_defaults
    return project_defaults(tool_home)
