"""Writable engineering data and guarded exports for the integrated tools."""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tools_pages/engineering_paths.py
from pathlib import Path
import os


def data_dir() -> Path:
    """工程工具状态按仓库隔离，不与另一工程或其他用户的默认目录混用。"""
    from project_context import state_dir
    override = os.environ.get('PUBLIC_SIM_DATA_HOME', '').strip()
    path = Path(override).expanduser() if override else state_dir() / 'engineering'
    if not path.is_absolute():
        raise ValueError('PUBLIC_SIM_DATA_HOME必须是绝对路径')
    from project_context import workspace
    repo = workspace()
    if override and path.resolve().is_relative_to(repo) and not path.resolve().is_relative_to(state_dir().resolve() / 'engineering'):
        raise ValueError('工程数据目录不能指向正式源码目录')
    if path.resolve() != path.absolute():
        raise ValueError('工程数据目录不能通过目录联接或符号链接重定向')
    path.mkdir(parents=True, exist_ok=True)
    return path


def export_dir() -> Path:
    path = data_dir() / 'exports'
    path.mkdir(parents=True, exist_ok=True)
    return path


def seed_vehicle_library() -> Path:
    """Copy bundled starting models once; retain locally edited models."""
    from sim_runtime import home
    target = data_dir() / 'vehicle_library'
    target.mkdir(parents=True, exist_ok=True)
    sources = (home() / 'assets/vehicle_library', Path(__file__).resolve().parent.parent / 'assets/vehicle_library')
    for source in sources:
        if source.is_dir():
            for path in source.glob('*.json'):
                destination = target / path.name
                if not destination.exists():
                    # Text reads also work with enterprise encrypted source files.
                    destination.write_text(path.read_text(encoding='utf-8-sig'), encoding='utf-8')
            break
    return target


def check_export_path(path, protected_repo='') -> Path:
    """解析实际导出路径；仅允许外部结果或受控本机输出，拒绝源码目录及越界目录联接。"""
    target = Path(path).expanduser().resolve()
    if protected_repo and str(protected_repo).strip():
        repo = Path(protected_repo).expanduser().resolve()
        from project_context import state_dir
        local = state_dir(repo)
        outputs = ('results', 'engineering/exports', 'capture', 'board_replay')
        if local.resolve() != local.absolute():
            raise ValueError('Studio状态目录不能通过目录联接或符号链接指向源码或其他目录。')
        allowed = False
        for folder in outputs:
            destination = (local / folder).resolve()
            if not destination.is_relative_to(local):
                raise ValueError('Studio结果目录不能通过目录联接或符号链接离开状态目录。')
            allowed |= target.is_relative_to(destination)
        if (target == repo or target.is_relative_to(repo)) and not allowed:
            raise ValueError('请将导出文件保存到结果目录；修改正式仓库代码需要单独确认。')
    return target


def write_export(path, text, protected_repo='') -> Path:
    target = check_export_path(path, protected_repo)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding='utf-8')
    return target
