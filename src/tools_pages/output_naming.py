# -*- coding: utf-8 -*-
"""只管理仿真输出命名与来源，不修改输入、ASC内容或算法。作者：阙华庭（Ethan Quay）。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tools_pages/output_naming.py
import hashlib
import os
from pathlib import Path
import re


def safe_label(value, limit=64):
    """输入原始名称和字符上限；返回Windows安全名称。截短/替换时保留原文哈希，原始路径另存来源索引。"""
    if limit < 12:
        raise ValueError("名称上限至少12字符，保留截短哈希")
    original = str(value)
    clean = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', original).strip().rstrip('. ')
    clean = clean or 'unnamed'
    if clean.split('.')[0].upper() in {'CON', 'PRN', 'AUX', 'NUL', *('COM'+str(n) for n in range(1,10)), *('LPT'+str(n) for n in range(1,10))}:
        clean = '_' + clean
    if clean != original or len(clean) > limit:
        suffix = '__' + hashlib.sha256(original.encode('utf-8')).hexdigest()[:8]
        clean = clean[:limit-len(suffix)].rstrip('. ') + suffix
    return clean


def common_input_root(paths, supplied=None):
    """输入已选ASC及可选目录根；返回共同父目录，GUI多选自动计算。跨盘返回None，不猜测同一场景。"""
    if supplied is not None:
        return Path(supplied).resolve()
    try:
        return Path(os.path.commonpath([str(Path(p).resolve().parent) for p in paths]))
    except ValueError:
        return None


def describe_source(source, root=None):
    """输入ASC及批次根；输出真实完整路径、相对路径、文件名和场景。仅路径元数据，不推断性能真值。"""
    source = Path(source).resolve()
    root = Path(root).resolve() if root is not None else None
    if root is not None and source.is_relative_to(root):
        relative = source.relative_to(root)
        scene = '__'.join(relative.parent.parts) if relative.parent.parts else root.name
    else:
        relative = source
        scene = source.parent.name or source.drive.rstrip(':\\')
    return {'input':str(source), 'input_relative':str(relative), 'source_name':source.name,
            'source_stem':source.stem, 'scene':scene or '根目录'}


def case_directory(index, identity, profile):
    """输入批次顺序、来源、模式；返回序号+场景+原文件+模式，最多112字符，不改变调度或覆盖既有目录。"""
    if index < 1 or profile not in ('strict','controlled'):
        raise ValueError('无效案例序号或模式')
    return f"{index:03d}_{safe_label(identity['scene'],44)}__{safe_label(identity['source_stem'],48)}__{profile}"


def asc_names(source, scene=None):
    """输入原ASC与明确场景（缺省取父目录）；返回可辨识NewLog/InputOnly名，最大112字符，ASC字节格式不变。"""
    identity = describe_source(source)
    prefix = safe_label(scene or identity['scene'],40) + '__' + safe_label(identity['source_stem'],48)
    return {'asc_new':prefix+'_NewLog.asc', 'asc_input':prefix+'_InputOnly.asc'}
