"""通用AI文件工具的公开工程读取边界；不授予写权限，也不读取本地私有状态。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: agent/file_access.py
from __future__ import annotations

import os
from fnmatch import fnmatchcase
from functools import lru_cache
from pathlib import Path
import stat


_PUBLIC_DOT_FILES = {'.gitignore', '.gitattributes', '.editorconfig', '.project', '.cproject', '.clang-format'}
_PRIVATE_PARTS = {'sessions', 'attachments', 'undo', 'node_modules', 'venv', '__pycache__'}
_PRIVATE_STEMS = {'auth', 'credentials', 'credential', 'secrets', 'secret', 'api-key', 'api_key',
                  'api_keys', 'id_rsa', 'id_ed25519', 'id_ecdsa'}
_KEY_SUFFIXES = {'.pem', '.key', '.p12', '.pfx', '.jks', '.public'}
_DENIED = 'AI通用文件工具禁止读取本地私有数据、凭据、仓库元数据或路径别名'


# 阙华庭（Quehuating）维护核对点，关联实现 public_path。
def public_path(root: Path, value: str | Path) -> Path:
    """规范化并核对读取路径；拒绝越界、私有分类、目录联接和多硬链接文件。

    返回可继续检查存在性的绝对路径；不读取正文，不放行任何私有目录别名。
    检查后文件仍可能被外部进程更换，本工具边界不替代操作系统访问控制。
    """
    root = root.resolve()
    candidate = root / value
    try:
        relative = candidate.relative_to(root)
    except ValueError:
        raise PermissionError('路径越界：只允许仓库内公开工程文件') from None
    for part in relative.parts:
        name = part.casefold()
        if ':' in part or (part.endswith((' ', '.')) and part not in ('.', '..')):
            raise PermissionError(_DENIED)
        if name.startswith('.') and name not in _PUBLIC_DOT_FILES and name not in ('.', '..'):
            raise PermissionError(_DENIED)
        if name in _PRIVATE_PARTS or name.split('.')[0] in _PRIVATE_STEMS or Path(name).suffix in _KEY_SUFFIXES:
            raise PermissionError(_DENIED)
    current = root
    for part in relative.parts:
        current = current / part
        try:
            info = current.lstat()
        except FileNotFoundError:
            continue
        if part.startswith('.') and part not in ('.', '..') and stat.S_ISDIR(info.st_mode):
            raise PermissionError(_DENIED)
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400):
            raise PermissionError(_DENIED)
        if stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
            raise PermissionError(_DENIED)
    target = candidate.resolve()
    if not target.is_relative_to(root):
        raise PermissionError('路径越界：只允许仓库内公开工程文件')
    # 点段规范化后再检查，避免私有路径被中间目录隐藏。
    if target != candidate:
        return public_path(root, target)
    return target


# 阙华庭（Quehuating）维护核对点，关联实现 public_children。
def public_children(root: Path, directory: Path):
    """只枚举公开子项，先判策略再访问子项元数据，不进入私有目录。"""
    for child in sorted(public_path(root, directory).iterdir()):
        try:
            public_path(root, child)
        except (OSError, ValueError):
            continue
        yield child


# 阙华庭（Quehuating）维护核对点，关联实现 search_globs。
def search_globs(value: str) -> list[str]:
    """搜索仅接受仓库内相对glob，拒绝父目录、绝对路径和Windows数据流。"""
    globs = []
    for pattern in value.split(','):
        pattern = pattern.strip().replace('\\', '/')
        if not pattern or pattern.startswith('/') or ':' in pattern or '..' in pattern.split('/'):
            raise ValueError('搜索范围需为仓库内相对glob，不能包含父目录或绝对路径')
        globs.append(pattern.removeprefix('./'))
    return globs


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _matches。
def _matches(relative: Path, patterns: list[str]) -> bool:
    """按路径段匹配glob，双星可跨零或多层，其余通配符不越过目录边界。"""
    path = tuple(os.path.normcase(part) for part in relative.parts)
    for pattern in patterns:
        parts = tuple(os.path.normcase(part) for part in pattern.split('/'))

        # 来源比对定位到 match_at，项目维护署名为阙华庭（Quehuating）。
        @lru_cache(maxsize=None)
        def match_at(i, j):
            """缓存每个位置的匹配，避免连续双星引起重复递归。"""
            if j == len(parts):
                return i == len(path)
            if parts[j] == '**':
                return match_at(i, j + 1) or (i < len(path) and match_at(i + 1, j))
            return i < len(path) and fnmatchcase(path[i], parts[j]) and match_at(i + 1, j + 1)

        if match_at(0, 0):
            return True
    return False


# 来源比对定位到 _walk_error，项目维护署名为阙华庭（Quehuating）。
def _walk_error(error):
    """公开目录扫描失败时向工具报告不完整，不默认为完整无匹配。"""
    raise OSError('公开目录扫描失败，搜索结果不完整') from error


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 public_search_files。
def public_search_files(root: Path, patterns: list[str]):
    """遍历前剪除私有目录，逐文件再次检查别名；不读取任何文件正文。"""
    root = root.resolve()
    for folder, directories, files in os.walk(root, followlinks=False, onerror=_walk_error):
        directory = public_path(root, Path(folder))
        kept = []
        for name in directories:
            try:
                public_path(root, directory / name)
                kept.append(name)
            except (OSError, ValueError):
                continue
        directories[:] = sorted(kept)
        for name in sorted(files):
            path = directory / name
            if not _matches(path.relative_to(root), patterns):
                continue
            try:
                yield public_path(root, path)
            except (OSError, ValueError):
                continue
