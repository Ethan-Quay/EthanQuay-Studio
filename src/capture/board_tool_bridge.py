"""Read-only bridge to the repository-owned PDC/XCP capture tools."""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: capture/board_tool_bridge.py
from __future__ import annotations

import argparse
import importlib
import os
from pathlib import Path
import sys

TOOL_RELATIVE = Path("tools") / "pdc_xcp_gui"
REQUIRED_TOOL_FILES = (
    "pdc_xcp_gui.py",
    "replay_capture_core.py",
    "record_replay_asc.py",
    "prepare_vehicle_replay_asc.py",
)


def resolve_tool_directory(repo: str | Path = "", explicit: str | Path = "") -> Path:
    """按显式配置、仓内工具或随应用资源定位辅助工具；返回完整源码目录，不启动硬件。"""
    candidates = []
    if str(explicit).strip():
        path = Path(explicit).expanduser().resolve()
        if not all((path / name).is_file() for name in REQUIRED_TOOL_FILES):
            raise FileNotFoundError('显式板载工具目录缺少必要源码：' + str(path))
        return path
    configured = os.environ.get("PUBLIC_PDC_XCP_TOOL_DIR", "").strip()
    if configured:
        return resolve_tool_directory(explicit=configured)
    if getattr(sys, "frozen", False):
        from sim_runtime import home
        candidates.append(home() / 'board_tools')
        candidates.append(home() / TOOL_RELATIVE)
    if str(repo).strip():
        candidates.append(Path(repo).expanduser() / TOOL_RELATIVE)
    configured_repo = os.environ.get("PUBLIC_SIM_REPO", "").strip()
    if configured_repo:
        candidates.append(Path(configured_repo).expanduser() / TOOL_RELATIVE)

    candidates.append(Path(__file__).resolve().parents[1] / "board_tools")
    seen = set()
    for candidate in candidates:
        path = candidate.resolve()
        if path in seen:
            continue
        seen.add(path)
        if all((path / name).is_file() for name in REQUIRED_TOOL_FILES):
            return path
    attempted = "；".join(map(str, seen)) or "未配置"
    raise FileNotFoundError("未找到完整的Studio内部board_tools或显式配置工具源：" + attempted)


def _import_tool_module(name: str, tool_dir: Path):
    value = str(tool_dir)
    if value not in sys.path:
        sys.path.insert(0, value)
    importlib.invalidate_caches()
    module = importlib.import_module(name)
    if not getattr(sys, "frozen", False):
        module_path = Path(getattr(module, "__file__", "")).resolve()
        if not module_path.is_relative_to(tool_dir):
            raise ImportError("工具模块来源不匹配：" + str(module_path))
    return module


def validate_capture_contract(tool_dir, a2l, dbc):
    """Check A2L/DBC replay pools without opening a socket."""
    tool_path = Path(tool_dir).resolve()
    a2l_path = Path(a2l).expanduser().resolve()
    dbc_path = Path(dbc).expanduser().resolve()
    if not a2l_path.is_file():
        raise FileNotFoundError("A2L不存在：" + str(a2l_path))
    if not dbc_path.is_file():
        raise FileNotFoundError("DBC不存在：" + str(dbc_path))
    from board_tools import record_replay_asc as recorder
    locations = recorder.parse_a2l_locations(a2l_path, recorder.REPLAY_INPUT_SPECS)
    recorder.load_update_decoders(dbc_path, locations)
    return {
        "valid": True,
        "connected_to_ecu": False,
        "input_pool_count": len(locations),
        "pool_ids": [f"0x{item.spec.frame_id:03X}" for item in locations],
        "pool_lengths": {f"0x{item.spec.frame_id:03X}": item.spec.pool_length for item in locations},
        "a2l": str(a2l_path),
        "dbc": str(dbc_path),
    }


def run_capture(args):
    raise RuntimeError('独立板载GUI入口已停用，请在主上位机的板载录制/回灌页直接连接和录制')


def prepare_vehicle_replay(args):
    parser = argparse.ArgumentParser(description="Prepare an old vehicle ASC for the existing offline replay contract")
    parser.add_argument("--tool-dir", required=True)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--dbc", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--manifest", required=True, type=Path)
    options = parser.parse_args(args)
    tool_dir = resolve_tool_directory(options.repo, options.tool_dir)
    repo = Path(options.repo).expanduser().resolve()
    from engineering_paths import check_export_path

    source = options.source.expanduser().resolve()
    dbc = options.dbc.expanduser().resolve()
    output = check_export_path(options.output, repo)
    manifest = check_export_path(options.manifest, repo)
    if not source.is_file():
        raise FileNotFoundError("ASC不存在：" + str(source))
    if not dbc.is_file():
        raise FileNotFoundError("DBC不存在：" + str(dbc))
    if output.exists() or manifest.exists():
        raise FileExistsError("拒绝覆盖已有ASC/manifest，请选择新文件名")
    from board_tools import prepare_vehicle_replay_asc as adapter
    result = adapter.prepare_replay(source, dbc, output, manifest)
    print("VEHICLE_REPLAY_PREPARED", result["output"], flush=True)
    return 0


def dispatch(operation, args):
    if operation == "board_capture":
        return run_capture(args)
    if operation == "board_prepare":
        return prepare_vehicle_replay(args)
    raise ValueError("未知板载工具操作：" + str(operation))
