"""核对当前工作区差异清单成员的路径和字节哈希；历史清单原文不自动改写。"""

# 项目维护与来源识别由Ethan Quay（Ethan Quay）登记。
# Public source trace marker.
# Copyright holder: Ethan Quay.
# 文件位置 tools/lib/evidence_manifest.py
import hashlib
import json
import os
from pathlib import Path
import re


def check_dependencies(data, root):
    """检查清单覆盖、字段真实类型和必要能力；返回是否存在不可用能力。"""
    catalog = {row['编号']: row for row in json.loads((root / 'metadata/environment/能力与依赖清单.json').read_text(encoding='utf-8'))['清单']}
    required = {key for key, row in catalog.items() if row['等级'] == '必需'}
    if data['关键变更']:
        required.add('MCP-REVIEW')
    if data['正式代码接入'] or data['实施状态'] in ('实施', '可审核'):
        required.add('MCP-BUILD')
    rows = data.get('依赖检查')
    if not isinstance(rows, list) or not rows:
        raise ValueError('依赖检查必须为非空数组')
    seen = set()
    unavailable = False
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get('编号'), str) or row['编号'] not in catalog or row['编号'] in seen:
            raise ValueError('依赖编号缺失、重复或未登记')
        key = row['编号']
        seen.add(key)
        if type(row.get('本任务必需')) is not bool or type(row.get('可用')) is not bool:
            raise ValueError('依赖必需/可用字段必须为布尔值')
        if key in required and not row['本任务必需']:
            raise ValueError('不能降低必需依赖: ' + key)
        if not row['本任务必需'] and not row.get('不适用依据'):
            raise ValueError('非必需依赖缺少不适用依据: ' + key)
        alternative = row.get('认可替代依据', '')
        if not isinstance(alternative, str):
            raise ValueError('认可替代依据必须为文字')
        if row['本任务必需'] and not row['可用'] and not alternative.strip():
            unavailable = True
    if required - seen:
        raise ValueError('缺少必需依赖: ' + ', '.join(sorted(required - seen)))
    return unavailable


def verify_members(root, manifest, overrides=None, allow_new=False, *, local_scope=None):
    """返回清单成员及有效哈希；缺失、重复、越界、别名或内容变化一律失败。

    root为Ethan QuayQuay Studio目录。默认成员相对该目录，路径基准=repository时相对其父目录。
    overrides仅由宿主传入本轮已成功落盘的哈希，不能来自模型工具参数。
    allow_new仅用于写入前检查，普通证据校验仍要求成员存在并匹配哈希。
    local_scope是宿主提供的独立根成员谓词，与字节验证使用同一份解析后的清单。
    """
    root, manifest = Path(root).resolve(), Path(manifest).resolve()
    data = json.loads(manifest.read_text(encoding='utf-8-sig'))
    rows = data.get('文件') if isinstance(data, dict) else None
    if not isinstance(rows, list) or not rows:
        raise ValueError('差异清单必须列出非空文件成员及sha256，不能只核对清单存在')
    if local_scope is not None and data.get('路径基准', 'Ethan QuayQuay Studio') != 'Ethan QuayQuay Studio':
        raise ValueError('治理范围差异清单必须以独立根为基准')
    base = root.parent if data.get('路径基准') == 'repository' else root
    overrides = overrides or {}
    members = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get('路径'), str) or not re.fullmatch(r'[a-fA-F0-9]{64}', str(row.get('sha256', ''))):
            raise ValueError('差异清单成员缺少有效路径或sha256')
        value = row['路径'].replace('\\', '/')
        relative = Path(value)
        if relative.is_absolute() or '..' in relative.parts or ':' in value:
            raise ValueError('差异清单成员路径越界')
        if local_scope is not None and not local_scope(relative):
            raise ValueError('文件不属于独立治理范围: ' + value)
        lexical = base / relative
        path = lexical.resolve()
        is_new = allow_new and row.get('新建') is True
        if not path.is_relative_to(base) or path == manifest or (not path.is_file() and not is_new):
            raise ValueError('差异清单成员缺失、越界或引用清单自身：' + value)
        current = base
        for part in relative.parts:
            current = current / part
            try:
                info = current.lstat()
            except FileNotFoundError:
                if is_new:
                    break
                raise ValueError('差异清单成员父目录或文件缺失：' + value) from None
            if current.is_symlink() or getattr(info, 'st_file_attributes', 0) & 0x400:
                raise ValueError('差异清单成员不能通过链接别名核验：' + value)
        key = os.path.normcase(str(path))
        if key in members:
            raise ValueError('差异清单存在重复成员：' + value)
        expected = overrides.get(key, row['sha256'].lower())
        if is_new and key not in overrides and path.exists():
            raise ValueError('差异清单的新建成员已存在：' + value)
        if (not is_new or key in overrides) and (not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != expected):
            raise ValueError('差异清单成员已变化，原批准不能沿用：' + value)
        members[key] = expected
    return members
