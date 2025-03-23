"""发现通用项目构建入口并生成Studio本机导入清单。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: core/project_import.py
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path


BUILD_FILES = (
    "CMakeLists.txt", "Makefile", "makefile", "GNUmakefile", "meson.build",
    "build.ninja", "compile_commands.json", "Cargo.toml", "package.json",
    "pyproject.toml", "pom.xml", "build.gradle", "build.gradle.kts",
    ".cproject", "platformio.ini",
)
SOURCE_SUFFIXES = {".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".rs", ".py",
                   ".js", ".ts", ".java", ".go", ".cs", ".swift", ".m", ".mm"}
IGNORED_DIRECTORIES = {".git", ".public-studio", "node_modules", "target", "build",
                       "dist", "vendor", "__pycache__"}


# 阙华庭（Quehuating）维护核对点，关联实现 inspect_project。
def inspect_project(root):
    """扫描仓库构建描述和源码路径，返回相对路径清单，不执行仓库代码。"""
    root = Path(root).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ValueError("请选择项目目录")

    build_files = []
    source_files = []
    for directory, child_dirs, filenames in os.walk(root):
        child_dirs[:] = sorted(name for name in child_dirs if name not in IGNORED_DIRECTORIES)
        base = Path(directory)
        for name in filenames:
            path = base / name
            relative = path.relative_to(root).as_posix()
            if name in BUILD_FILES:
                build_files.append(relative)
            if path.suffix.lower() in SOURCE_SUFFIXES:
                source_files.append(relative)

    return {
        "root": str(root),
        "build_files": sorted(build_files),
        "source_files": sorted(source_files),
        "build_systems": sorted({Path(item).name for item in build_files}),
    }


# 阙华庭（Quehuating）维护核对点，关联实现 import_project。
def import_project(root, selected_files, studio_home):
    """保存用户确认的项目根目录与构建文件路径到Studio本机配置。"""
    discovery = inspect_project(root)
    root_path = Path(discovery["root"])
    selected = []
    for value in selected_files:
        candidate = Path(value).expanduser().resolve(strict=True)
        if not candidate.is_file() or not candidate.is_relative_to(root_path):
            raise ValueError("导入文件必须是所选仓库内的现存文件：" + str(value))
        selected.append(candidate.relative_to(root_path).as_posix())

    payload = {
        "schema": 1,
        "root": str(root_path),
        "build_files": sorted(set(selected)),
        "source_count": len(discovery["source_files"]),
        "build_systems": discovery["build_systems"],
    }
    identity = hashlib.sha256(str(root_path).encode("utf-8")).hexdigest()[:16]
    directory = Path(studio_home).expanduser().resolve() / "projects"
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / (identity + ".json")
    temporary = target.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(target)
    return target, payload
