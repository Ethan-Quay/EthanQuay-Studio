
# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tools_pages/zone_editor.py
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import re
import sys
import xml.etree.ElementTree as ET
from dataclasses import asdict
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from xml.sax.saxutils import escape as xml_escape

import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from engineering_paths import data_dir, export_dir, seed_vehicle_library, write_export, check_export_path
from ui_theme import BG, PANEL, FG, MUTED, EDGE, GRID, ACCENT, SUCCESS, WARNING, DANGER


DEFAULT_VEHICLE = {
    "vehicle_length": 4500.0,
    "vehicle_width": 1800.0,
    "wheelbase": 2700.0,
    "front_overhang": 900.0,
    "rear_overhang": 900.0,
}

DEFAULT_PROBES = [
    ("FLS", 1800.0, 750.0, 1.571),
    ("FL", 1900.0, 500.0, 0.785),
    ("FML", 2000.0, 250.0, 0.262),
    ("FMR", 2000.0, -250.0, -0.262),
    ("FR", 1900.0, -500.0, -0.785),
    ("FRS", 1800.0, -750.0, -1.571),
    ("RRS", -1800.0, -750.0, 1.571),
    ("RR", -1900.0, -500.0, 0.785),
    ("RMR", -2000.0, -250.0, 0.262),
    ("RML", -2000.0, 250.0, -0.262),
    ("RL", -1900.0, 500.0, -0.785),
    ("RLS", -1800.0, 750.0, -1.571),
]

SENSOR_ORDER = {
    "FRONT": ["FLS", "FL", "FML", "FMR", "FR", "FRS"],
    "REAR": ["RLS", "RL", "RML", "RMR", "RR", "RRS"],
}

SENSOR_EXPORT_INDEX = {
    "FRONT": ["PDC_SNS_CH_FLS", "PDC_SNS_CH_FL", "PDC_SNS_CH_FML", "PDC_SNS_CH_FMR", "PDC_SNS_CH_FR", "PDC_SNS_CH_FRS"],
    "REAR": ["PDC_SNS_CH_RLS", "PDC_SNS_CH_RL", "PDC_SNS_CH_RML", "PDC_SNS_CH_RMR", "PDC_SNS_CH_RR", "PDC_SNS_CH_RRS"],
}

SENSOR_COMMENTS = {
    "FRONT": [
        "/* 前左侧探头的X、Y坐标 */",
        "/* 前左角探头的X、Y坐标 */",
        "/* 前左中探头的X、Y坐标 */",
        "/* 前右中探头的X、Y坐标 */",
        "/* 前右角探头的X、Y坐标 */",
        "/* 前右侧探头的X、Y坐标 */",
    ],
    "REAR": [
        "/* 后左侧探头的X、Y坐标 */",
        "/* 后左角探头的X、Y坐标 */",
        "/* 后左中探头的X、Y坐标 */",
        "/* 后右中探头的X、Y坐标 */",
        "/* 后右角探头的X、Y坐标 */",
        "/* 后右侧探头的X、Y坐标 */",
    ],
}

AREA_LINE_NAMES = [f"PDC_AREA_LINE_{idx}_{idx + 1}" for idx in range(5)]
LIBRARY_VERSION = 1
PROBE_TABLE_COLUMNS = [
    ("name", "探头位置", 80),
    ("x", "X", 78),
    ("y", "Y", 78),
    ("yaw", "角度(弧度)", 92),
    ("yaw_deg", "角度(角度)", 92),
    ("height_std", "标准高", 82),
    ("height_low", "低高", 78),
    ("height_high", "高高", 78),
]
AREA_TABLE_COLUMNS = [
    ("group", "组", 52),
    ("line", "分区线", 92),
    ("start_x", "起点X", 78),
    ("start_y", "起点Y", 78),
    ("end_x", "终点X", 78),
    ("end_y", "终点Y", 78),
]
FIXED_AREA_LINE_LENGTH_MM = 1500.0
OUTER_AREA_CORNER_WEIGHT = 0.78

COORD_PATTERN = re.compile(
    r"\.f32AreaStart_X\s*=\s*([\-0-9\.]+),\s*"
    r"\.f32AreaStart_Y\s*=\s*([\-0-9\.]+),\s*"
    r"\.f32AreaEnd_X\s*=\s*([\-0-9\.]+),\s*"
    r"\.f32AreaEnd_Y\s*=\s*([\-0-9\.]+),",
    re.MULTILINE,
)
GROUP_START_PATTERN = re.compile(r"\[PDC_SNS_GROUP_(FRONT|REAR)\]\s*=\s*\{")

DEFAULT_INLINE_C_TEXT = """static const PDC_AreaLineCoor_array_t GsaPDC_AreaLineCoor_HS11_P_Flash =
{
    [PDC_SNS_GROUP_FRONT] =
    {
        [PDC_AREA_LINE_0_1] =
        {
            .f32AreaStart_X = 3463.0,
            .f32AreaStart_Y = 813.5,
            .f32AreaEnd_X   = 4098.238,
            .f32AreaEnd_Y   = 2172.35,
        },

        [PDC_AREA_LINE_1_2] =
        {
            .f32AreaStart_X = 3670.0,
            .f32AreaStart_Y = 511.5,
            .f32AreaEnd_X   = 5110.727,
            .f32AreaEnd_Y   = 929.0,
        },

        [PDC_AREA_LINE_2_3] =
        {
            .f32AreaStart_X = 3766.0,
            .f32AreaStart_Y = 0.0,
            .f32AreaEnd_X   = 5266.0,
            .f32AreaEnd_Y   = 0.0,
        },

        [PDC_AREA_LINE_3_4] =
        {
            .f32AreaStart_X = 3670.0,
            .f32AreaStart_Y = -511.5,
            .f32AreaEnd_X   = 5110.727,
            .f32AreaEnd_Y   = -929.0,
        },

        [PDC_AREA_LINE_4_5] =
        {
            .f32AreaStart_X = 3463.0,
            .f32AreaStart_Y = -813.5,
            .f32AreaEnd_X   = 4098.238,
            .f32AreaEnd_Y   = -2172.35,
        },
    },

    [PDC_SNS_GROUP_REAR] =
    {
        [PDC_AREA_LINE_0_1] =
        {
            .f32AreaStart_X = -652.5,
            .f32AreaStart_Y = 811.0,
            .f32AreaEnd_X   = -1263.862,
            .f32AreaEnd_Y   = 2180.758,
        },

        [PDC_AREA_LINE_1_2] =
        {
            .f32AreaStart_X = -908.5,
            .f32AreaStart_Y = 514.5,
            .f32AreaEnd_X   = -2353.21,
            .f32AreaEnd_Y   = 918.0,
        },

        [PDC_AREA_LINE_2_3] =
        {
            .f32AreaStart_X = -983.0,
            .f32AreaStart_Y = 0.0,
            .f32AreaEnd_X   = -2483.0,
            .f32AreaEnd_Y   = 0.0,
        },

        [PDC_AREA_LINE_3_4] =
        {
            .f32AreaStart_X = -908.5,
            .f32AreaStart_Y = -514.5,
            .f32AreaEnd_X   = -2353.21,
            .f32AreaEnd_Y   = -918.0,
        },

        [PDC_AREA_LINE_4_5] =
        {
            .f32AreaStart_X = -652.5,
            .f32AreaStart_Y = -811.0,
            .f32AreaEnd_X   = -1263.862,
            .f32AreaEnd_Y   = -2180.758,
        },
    },
};
"""


@dataclass(frozen=True)
class Probe:
    name: str
    x: float
    y: float
    yaw: float


@dataclass(frozen=True)
class RenderConfig:
    vehicle_length: float
    vehicle_width: float
    wheelbase: float
    front_overhang: float
    rear_overhang: float
    probes: list[Probe]


@dataclass
class ProbeSpec:
    name: str
    x: float
    y: float
    yaw: float
    height_std: float | None = None
    height_low: float | None = None
    height_high: float | None = None
    yaw_deg: float | None = None

    def normalized_name(self) -> str:
        return self.name.strip().upper()

    def computed_yaw_deg(self) -> float:
        if self.yaw_deg is not None:
            return float(self.yaw_deg)
        return round(math.degrees(self.yaw), 3)


@dataclass
class VehicleMeta:
    brand: str = "UNKNOWN"
    model: str = "DEFAULT"
    source_excel: str = ""
    updated_at: str = ""


@dataclass
class TriangleParam:
    master_angle: float
    master_sin: float
    master_cos: float
    right_angle: float
    left_sin: float
    left_cos: float
    left_distance: float
    right_sin: float
    right_cos: float
    right_distance: float


@dataclass
class VehicleProject:
    meta: VehicleMeta
    config: RenderConfig
    probes: list[ProbeSpec]
    groups: dict[str, list[tuple[float, float, float, float]]]
    triangles: dict[str, list[TriangleParam]]


def default_render_config() -> RenderConfig:
    return RenderConfig(
        vehicle_length=DEFAULT_VEHICLE["vehicle_length"],
        vehicle_width=DEFAULT_VEHICLE["vehicle_width"],
        wheelbase=DEFAULT_VEHICLE["wheelbase"],
        front_overhang=DEFAULT_VEHICLE["front_overhang"],
        rear_overhang=DEFAULT_VEHICLE["rear_overhang"],
        probes=[Probe(*row) for row in DEFAULT_PROBES],
    )


def default_probe_specs() -> list[ProbeSpec]:
    return [ProbeSpec(name=name, x=x, y=y, yaw=yaw) for name, x, y, yaw in DEFAULT_PROBES]


def probe_specs_to_render_config(
    probes: list[ProbeSpec],
    vehicle_length: float,
    vehicle_width: float,
    wheelbase: float,
    front_overhang: float,
    rear_overhang: float,
) -> RenderConfig:
    return RenderConfig(
        vehicle_length=vehicle_length,
        vehicle_width=vehicle_width,
        wheelbase=wheelbase,
        front_overhang=front_overhang,
        rear_overhang=rear_overhang,
        probes=[Probe(name=p.normalized_name(), x=p.x, y=p.y, yaw=p.yaw) for p in probes],
    )


def _repo_root() -> Path:
    return Path(__file__).resolve().parent


def vehicle_library_dir() -> Path:
    return seed_vehicle_library()


def backups_dir() -> Path:
    return data_dir() / "backups"


def _slugify(value: str) -> str:
    slug = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff_-]+", "_", value.strip())
    slug = re.sub(r"_+", "_", slug).strip("_")
    return slug or "unnamed"


def vehicle_slug(meta: VehicleMeta) -> str:
    return f"{_slugify(meta.brand)}__{_slugify(meta.model)}"


def _utc_now_text() -> str:
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _copy_probe_specs(probes: list[ProbeSpec]) -> list[ProbeSpec]:
    return [ProbeSpec(**asdict(probe)) for probe in probes]


def _copy_optional_groups(
    groups: dict[str, list[tuple[float, float, float, float]]] | None,
) -> dict[str, list[tuple[float, float, float, float]]] | None:
    if groups is None:
        return None
    return _copy_groups(groups)


def parse_groups_from_c_text(text: str) -> dict[str, list[tuple[float, float, float, float]]]:
    groups: dict[str, list[tuple[float, float, float, float]]] = {}
    group_matches = list(GROUP_START_PATTERN.finditer(text))
    for index, match in enumerate(group_matches):
        group_name = match.group(1)
        body_start = match.end()
        body_end = group_matches[index + 1].start() if index + 1 < len(group_matches) else len(text)
        body = text[body_start:body_end]
        coords: list[tuple[float, float, float, float]] = []
        for c in COORD_PATTERN.finditer(body):
            sx, sy, ex, ey = map(float, c.groups())
            coords.append((sx, sy, ex, ey))
        # Complete C exports contain later FRONT/REAR arrays for triangles.
        # Keep the first actual area array instead of replacing it with no lines.
        if coords and not groups.get(group_name):
            groups[group_name] = coords
    return groups


def parse_groups_from_csv(path: Path) -> dict[str, list[tuple[float, float, float, float]]]:
    import csv

    groups: dict[str, list[tuple[float, float, float, float]]] = {"FRONT": [], "REAR": []}
    with path.open("r", encoding="utf-8-sig", newline="") as fp:
        reader = csv.DictReader(fp)
        if reader.fieldnames is None:
            raise ValueError("CSV has no header row.")
        normalized = {name.lower().strip(): name for name in reader.fieldnames}

        required = ["group", "start_x", "start_y", "end_x", "end_y"]
        missing = [name for name in required if name not in normalized]
        if missing:
            raise ValueError(
                "CSV must include headers: group,start_x,start_y,end_x,end_y. "
                f"Missing: {', '.join(missing)}"
            )

        for row in reader:
            raw_group = (row[normalized["group"]] or "").strip().upper()
            if raw_group not in groups:
                continue
            sx = float(row[normalized["start_x"]])
            sy = float(row[normalized["start_y"]])
            ex = float(row[normalized["end_x"]])
            ey = float(row[normalized["end_y"]])
            groups[raw_group].append((sx, sy, ex, ey))

    return groups


def parse_groups_from_json(path: Path) -> dict[str, list[tuple[float, float, float, float]]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    raw_groups = data.get("groups")
    if not isinstance(raw_groups, dict):
        raise ValueError("JSON must include object field: groups")

    groups: dict[str, list[tuple[float, float, float, float]]] = {"FRONT": [], "REAR": []}
    for group in ("FRONT", "REAR"):
        lines = raw_groups.get(group, [])
        if not isinstance(lines, list):
            continue
        for item in lines:
            if not isinstance(item, list | tuple) or len(item) != 4:
                raise ValueError(f"JSON groups.{group} item must be [start_x,start_y,end_x,end_y]")
            sx, sy, ex, ey = map(float, item)
            groups[group].append((sx, sy, ex, ey))
    return groups


def parse_groups_from_text(text: str) -> dict[str, list[tuple[float, float, float, float]]]:
    groups: dict[str, list[tuple[float, float, float, float]]] = {"FRONT": [], "REAR": []}
    for idx, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split(",")]
        if len(parts) != 5:
            raise ValueError(f"Line {idx}: expected GROUP,start_x,start_y,end_x,end_y")
        group = parts[0].upper()
        if group not in groups:
            raise ValueError(f"Line {idx}: group must be FRONT or REAR")
        sx, sy, ex, ey = map(float, parts[1:])
        groups[group].append((sx, sy, ex, ey))
    return groups


def load_groups(input_source: str, input_path: Path | None, inline_text: str = "") -> dict[str, list[tuple[float, float, float, float]]]:
    if input_source == "c":
        if input_path is None:
            raise ValueError("C source requires --input path")
        return parse_groups_from_c_text(input_path.read_text(encoding="utf-8", errors="ignore"))
    if input_source == "c_text":
        return parse_groups_from_c_text(inline_text)
    if input_source == "csv":
        if input_path is None:
            raise ValueError("CSV source requires --input path")
        return parse_groups_from_csv(input_path)
    if input_source == "json":
        if input_path is None:
            raise ValueError("JSON source requires --input path")
        return parse_groups_from_json(input_path)
    if input_source == "text":
        return parse_groups_from_text(inline_text)
    raise ValueError(f"Unsupported input source: {input_source}")


def validate_groups(groups: dict[str, list[tuple[float, float, float, float]]]) -> None:
    if "FRONT" not in groups or "REAR" not in groups:
        raise ValueError("Data must include FRONT and REAR groups.")
    if not groups["FRONT"] or not groups["REAR"]:
        raise ValueError("FRONT and REAR groups must each contain at least one line.")
    for lines in groups.values():
        for line in lines:
            if len(line) != 4 or not all(math.isfinite(value) for value in line):
                raise ValueError('Zone 坐标必须是有限数值。')


def _normalize_probe_name(name: str) -> str:
    return name.strip().upper()


def _infer_probe_group(name: str) -> str:
    normalized = _normalize_probe_name(name)
    if normalized.startswith("F"):
        return "FRONT"
    if normalized.startswith("R"):
        return "REAR"
    raise ValueError(f"Cannot infer probe group from name: {name}")


def _ordered_group_probes(probes: list[ProbeSpec], group_name: str) -> list[ProbeSpec]:
    ordered_names = SENSOR_ORDER[group_name]
    by_name = {_normalize_probe_name(probe.name): probe for probe in probes if _infer_probe_group(probe.name) == group_name}
    ordered = [by_name[name] for name in ordered_names if name in by_name]
    if len(ordered) == len(ordered_names):
        return ordered

    fallback = [probe for probe in probes if _infer_probe_group(probe.name) == group_name]
    fallback.sort(key=lambda item: item.y, reverse=True)
    return fallback


def _require_group_probes(probes: list[ProbeSpec], group_name: str, expected_count: int = 6) -> list[ProbeSpec]:
    ordered = _ordered_group_probes(probes, group_name)
    if len(ordered) < expected_count:
        raise ValueError(f"{group_name} probe count must be at least {expected_count}.")
    return ordered[:expected_count]


def _average_angle(angle_a: float, angle_b: float) -> float:
    return math.atan2(math.sin(angle_a) + math.sin(angle_b), math.cos(angle_a) + math.cos(angle_b))


def _weighted_average_angle(
    angle_a: float,
    angle_b: float,
    weight_a: float,
    weight_b: float,
) -> float:
    return math.atan2(
        weight_a * math.sin(angle_a) + weight_b * math.sin(angle_b),
        weight_a * math.cos(angle_a) + weight_b * math.cos(angle_b),
    )


def _calculate_end_point_by_target_y(
    start_x: float,
    start_y: float,
    target_y: float,
    line_length: float,
    is_front_area: bool,
) -> tuple[float, float, float, float]:
    delta_y = target_y - start_y
    if abs(delta_y) > line_length:
        raise ValueError("Target Y is out of area line length range.")
    delta_x = math.sqrt(line_length * line_length - delta_y * delta_y)
    end_x = start_x + delta_x if is_front_area else start_x - delta_x
    return round(start_x, 3), round(start_y, 3), round(end_x, 3), round(target_y, 3)


def _project_sensor_line(
    start_x: float,
    start_y: float,
    sensor_x: float,
    sensor_y: float,
    sensor_angle: float,
    local_x: float,
    local_y: float,
) -> tuple[float, float, float, float]:
    cos_a = math.cos(sensor_angle)
    sin_a = math.sin(sensor_angle)
    end_x = sensor_x + local_x * cos_a - local_y * sin_a
    end_y = sensor_y + local_y * cos_a + local_x * sin_a
    return round(start_x, 3), round(start_y, 3), round(end_x, 3), round(end_y, 3)


def _project_outer_line_toward_corner(
    side_probe: ProbeSpec,
    corner_probe: ProbeSpec,
    line_length: float,
    *,
    reverse_x: bool = False,
) -> tuple[float, float, float, float]:
    start_x = (side_probe.x + corner_probe.x) / 2.0
    start_y = (side_probe.y + corner_probe.y) / 2.0
    angle = _weighted_average_angle(
        side_probe.yaw,
        corner_probe.yaw,
        1.0 - OUTER_AREA_CORNER_WEIGHT,
        OUTER_AREA_CORNER_WEIGHT,
    )
    local_x = -line_length if reverse_x else line_length
    return _project_sensor_line(start_x, start_y, start_x, start_y, angle, local_x, 0.0)


def generate_area_lines_from_probes(probes: list[ProbeSpec], line_length: float = 1500.0) -> dict[str, list[tuple[float, float, float, float]]]:
    groups: dict[str, list[tuple[float, float, float, float]]] = {"FRONT": [], "REAR": []}

    front = _require_group_probes(probes, "FRONT")
    rear = _require_group_probes(probes, "REAR")

    def midpoint(a: ProbeSpec, b: ProbeSpec) -> tuple[float, float]:
        return (a.x + b.x) / 2.0, (a.y + b.y) / 2.0

    groups["FRONT"].append(_project_outer_line_toward_corner(front[0], front[1], line_length))

    groups["REAR"].append(_project_outer_line_toward_corner(rear[0], rear[1], line_length, reverse_x=True))

    start_x, start_y = midpoint(front[1], front[2])
    groups["FRONT"].append(_calculate_end_point_by_target_y(start_x, start_y, front[0].y, line_length, True))

    start_x, start_y = midpoint(rear[1], rear[2])
    groups["REAR"].append(_calculate_end_point_by_target_y(start_x, start_y, rear[0].y, line_length, False))

    start_x = (front[2].x + front[3].x) / 2.0
    groups["FRONT"].append((round(start_x, 3), 0.0, round(start_x + line_length, 3), 0.0))

    start_x = (rear[2].x + rear[3].x) / 2.0
    groups["REAR"].append((round(start_x, 3), 0.0, round(start_x - line_length, 3), 0.0))

    start_x, start_y = midpoint(front[3], front[4])
    groups["FRONT"].append(_calculate_end_point_by_target_y(start_x, start_y, front[5].y, line_length, True))

    start_x, start_y = midpoint(rear[3], rear[4])
    groups["REAR"].append(_calculate_end_point_by_target_y(start_x, start_y, rear[5].y, line_length, False))

    groups["FRONT"].append(_project_outer_line_toward_corner(front[5], front[4], line_length))

    groups["REAR"].append(_project_outer_line_toward_corner(rear[5], rear[4], line_length, reverse_x=True))

    return groups


def _triangle_pair(left: ProbeSpec, right: ProbeSpec | None, prev_right: tuple[float, float, float] | None) -> TriangleParam:
    master_angle = round(left.yaw, 4)
    master_sin = round(math.sin(left.yaw), 4)
    master_cos = round(math.cos(left.yaw), 4)

    if prev_right is None:
        left_sin = 0.0
        left_cos = 0.0
        left_distance = 0.0
    else:
        left_sin, left_cos, left_distance = prev_right

    if right is None:
        right_angle = 0.0
        right_sin = 0.0
        right_cos = 0.0
        right_distance = 0.0
    else:
        if abs(left.y - right.y) < 1e-9:
            lf_angle = 0.0
        else:
            lf_angle = math.atan(-(left.x - right.x) / (left.y - right.y))
        right_angle = round(lf_angle, 4)
        right_sin = round(math.sin(lf_angle), 4)
        right_cos = round(math.cos(lf_angle), 4)
        right_distance = round(math.hypot(right.x - left.x, right.y - left.y), 4)

    return TriangleParam(
        master_angle=master_angle,
        master_sin=master_sin,
        master_cos=master_cos,
        right_angle=right_angle,
        left_sin=left_sin,
        left_cos=left_cos,
        left_distance=left_distance,
        right_sin=right_sin,
        right_cos=right_cos,
        right_distance=right_distance,
    )


def generate_triangle_params(probes: list[ProbeSpec]) -> dict[str, list[TriangleParam]]:
    result: dict[str, list[TriangleParam]] = {"FRONT": [], "REAR": []}
    for group_name in ("FRONT", "REAR"):
        ordered = _require_group_probes(probes, group_name)
        prev_right: tuple[float, float, float] | None = None
        for idx, left in enumerate(ordered):
            right = ordered[idx + 1] if idx + 1 < len(ordered) else None
            triangle = _triangle_pair(left, right, prev_right)
            result[group_name].append(triangle)
            prev_right = (triangle.right_sin, triangle.right_cos, triangle.right_distance)
    return result


def build_vehicle_project(
    *,
    brand: str,
    model: str,
    source_excel: str,
    vehicle_length: float,
    vehicle_width: float,
    wheelbase: float,
    front_overhang: float,
    rear_overhang: float,
    probes: list[ProbeSpec],
    groups: dict[str, list[tuple[float, float, float, float]]] | None = None,
) -> VehicleProject:
    dimensions = (vehicle_length, vehicle_width, wheelbase, front_overhang, rear_overhang)
    if not all(math.isfinite(value) for value in dimensions):
        raise ValueError('车身尺寸必须是有限数值')
    if vehicle_length <= 0 or vehicle_width <= 0 or wheelbase <= 0 or front_overhang < 0 or rear_overhang < 0:
        raise ValueError('车长、车宽和轴距必须大于零，前后悬不能为负')
    if wheelbase >= vehicle_length or front_overhang >= vehicle_length or rear_overhang >= vehicle_length:
        raise ValueError('轴距和前后悬必须小于车长')
    if abs((wheelbase + front_overhang + rear_overhang) - vehicle_length) > 1.0:
        raise ValueError('车长应等于轴距与前后悬之和（允许1 mm录入舍入误差）')
    for probe in probes:
        if not all(math.isfinite(value) for value in (probe.x, probe.y, probe.yaw)):
            raise ValueError(f'{probe.name} 的坐标或角度不是有限数值')
        for field in ('height_std', 'height_low', 'height_high'):
            value = getattr(probe, field)
            if value is not None and (not math.isfinite(value) or value < 0):
                raise ValueError(f'{probe.name} 的 {field} 无效')
    if groups is None:
        groups = generate_area_lines_from_probes(probes)
    config = probe_specs_to_render_config(probes, vehicle_length, vehicle_width, wheelbase, front_overhang, rear_overhang)
    triangles = generate_triangle_params(probes)
    return VehicleProject(
        meta=VehicleMeta(brand=brand, model=model, source_excel=source_excel, updated_at=_utc_now_text()),
        config=config,
        probes=_copy_probe_specs(probes),
        groups=_copy_groups(groups),
        triangles=triangles,
    )


def _project_to_dict(project: VehicleProject) -> dict[str, object]:
    return {
        "version": LIBRARY_VERSION,
        "meta": asdict(project.meta),
        "vehicle": {
            "vehicle_length": project.config.vehicle_length,
            "vehicle_width": project.config.vehicle_width,
            "wheelbase": project.config.wheelbase,
            "front_overhang": project.config.front_overhang,
            "rear_overhang": project.config.rear_overhang,
        },
        "probes": [asdict(probe) for probe in project.probes],
        "groups": {
            group_name: [list(line) for line in project.groups.get(group_name, [])]
            for group_name in ("FRONT", "REAR")
        },
    }


def _project_from_dict(data: dict[str, object]) -> VehicleProject:
    meta_raw = data.get("meta")
    vehicle_raw = data.get("vehicle")
    probes_raw = data.get("probes")
    groups_raw = data.get("groups")
    if not isinstance(meta_raw, dict) or not isinstance(vehicle_raw, dict) or not isinstance(probes_raw, list) or not isinstance(groups_raw, dict):
        raise ValueError("Invalid vehicle project file.")
    if any(vehicle_raw.get(key) is None for key in ('vehicle_length', 'vehicle_width', 'wheelbase', 'front_overhang', 'rear_overhang')):
        raise ValueError('车型文件缺少车身尺寸，不能代入默认车型尺寸')

    probes = [ProbeSpec(**item) for item in probes_raw if isinstance(item, dict)]
    groups = {
        "FRONT": [tuple(map(float, row)) for row in groups_raw.get("FRONT", [])],
        "REAR": [tuple(map(float, row)) for row in groups_raw.get("REAR", [])],
    }
    return build_vehicle_project(
        brand=str(meta_raw.get("brand", "UNKNOWN")),
        model=str(meta_raw.get("model", "DEFAULT")),
        source_excel=str(meta_raw.get("source_excel", "")),
        vehicle_length=float(vehicle_raw["vehicle_length"]),
        vehicle_width=float(vehicle_raw["vehicle_width"]),
        wheelbase=float(vehicle_raw["wheelbase"]),
        front_overhang=float(vehicle_raw["front_overhang"]),
        rear_overhang=float(vehicle_raw["rear_overhang"]),
        probes=probes,
        groups=groups,
    )


def save_vehicle_project(project: VehicleProject, path: Path | None = None) -> Path:
    library_dir = vehicle_library_dir()
    library_dir.mkdir(parents=True, exist_ok=True)
    if path is None:
        path = library_dir / f"{vehicle_slug(project.meta)}.json"
    project.meta.updated_at = _utc_now_text()
    path.write_text(json.dumps(_project_to_dict(project), ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def create_vehicle_backup(project: VehicleProject) -> Path:
    backup_root = backups_dir() / vehicle_slug(project.meta)
    backup_root.mkdir(parents=True, exist_ok=True)
    timestamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    backup_path = backup_root / f"{timestamp}.json"
    backup_path.write_text(json.dumps(_project_to_dict(project), ensure_ascii=False, indent=2), encoding="utf-8")
    return backup_path


def load_vehicle_project(path: Path) -> VehicleProject:
    return _project_from_dict(json.loads(path.read_text(encoding="utf-8")))


def list_vehicle_library_files() -> list[Path]:
    root = vehicle_library_dir()
    if not root.exists():
        return []
    return sorted(root.glob("*.json"))


def list_vehicle_backups(slug: str) -> list[Path]:
    root = backups_dir() / slug
    if not root.exists():
        return []
    return sorted(root.glob("*.json"), reverse=True)


def _svg_line(x1: float, y1: float, x2: float, y2: float, color: str, width: float) -> str:
    return (
        f'<line x1="{x1:.2f}" y1="{y1:.2f}" x2="{x2:.2f}" y2="{y2:.2f}" '
        f'stroke="{color}" stroke-width="{width:.2f}" />'
    )


def _svg_circle(cx: float, cy: float, radius: float, color: str, opacity: float = 1.0) -> str:
    return f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="{radius:.2f}" fill="{color}" fill-opacity="{opacity:.2f}" />'


def _svg_text(
    x: float,
    y: float,
    text: str,
    *,
    color: str = FG,
    size: int = 12,
    anchor: str = "middle",
) -> str:
    return (
        f'<text x="{x:.2f}" y="{y:.2f}" fill="{color}" font-size="{size}" '
        f'font-family="Segoe UI" text-anchor="{anchor}">{text}</text>'
    )


def _svg_polyline(points: list[tuple[float, float]], color: str, width: float) -> str:
    points_text = " ".join(f"{x:.2f},{y:.2f}" for x, y in points)
    return f'<polyline points="{points_text}" fill="none" stroke="{color}" stroke-width="{width:.2f}" />'


def _svg_polygon(points: list[tuple[float, float]], color: str, opacity: float = 1.0) -> str:
    points_text = " ".join(f"{x:.2f},{y:.2f}" for x, y in points)
    return f'<polygon points="{points_text}" fill="{color}" fill-opacity="{opacity:.2f}" />'


def _svg_quadratic_curve(
    start: tuple[float, float],
    control: tuple[float, float],
    end: tuple[float, float],
    color: str,
    width: float,
) -> str:
    return (
        f'<path d="M {start[0]:.2f},{start[1]:.2f} Q {control[0]:.2f},{control[1]:.2f} {end[0]:.2f},{end[1]:.2f}" '
        f'fill="none" stroke="{color}" stroke-width="{width:.2f}" />'
    )


def _build_mapper(
    world_min_x: float,
    world_max_x: float,
    world_min_y: float,
    world_max_y: float,
    view_left: float,
    view_top: float,
    view_width: float,
    view_height: float,
) -> tuple[Callable[[float, float], tuple[float, float]], float]:
    map_point, _, scale, _, _ = _build_mapper_with_inverse(
        world_min_x,
        world_max_x,
        world_min_y,
        world_max_y,
        view_left,
        view_top,
        view_width,
        view_height,
    )
    return map_point, scale


def _build_mapper_with_inverse(
    world_min_x: float,
    world_max_x: float,
    world_min_y: float,
    world_max_y: float,
    view_left: float,
    view_top: float,
    view_width: float,
    view_height: float,
) -> tuple[Callable[[float, float], tuple[float, float]], Callable[[float, float], tuple[float, float]], float, float, float]:
    scale_x = view_width / (world_max_x - world_min_x)
    scale_y = view_height / (world_max_y - world_min_y)
    scale = min(scale_x, scale_y)

    used_width = (world_max_x - world_min_x) * scale
    used_height = (world_max_y - world_min_y) * scale

    offset_x = view_left + (view_width - used_width) / 2.0
    offset_y = view_top + (view_height - used_height) / 2.0

    def map_point(x: float, y: float) -> tuple[float, float]:
        px = offset_x + (x - world_min_x) * scale
        py = offset_y + (world_max_y - y) * scale
        return px, py

    def unmap_point(px: float, py: float) -> tuple[float, float]:
        x = world_min_x + (px - offset_x) / scale
        y = world_max_y - (py - offset_y) / scale
        return x, y

    return map_point, unmap_point, scale, offset_x, offset_y


def _compute_synced_vehicle_outline(config: RenderConfig) -> tuple[float, float, float]:
    # Keep body outline at least large enough to contain probe installation points.
    # Margin keeps probes visually on/inside the body edge instead of exactly touching it.
    probe_margin_x = 80.0
    probe_margin_y = 60.0

    base_front_x = config.front_overhang + config.wheelbase
    base_rear_x = -config.rear_overhang
    base_half_w = config.vehicle_width / 2.0

    if not config.probes:
        return base_front_x, base_rear_x, base_half_w

    max_probe_x = max(p.x for p in config.probes)
    min_probe_x = min(p.x for p in config.probes)
    max_abs_probe_y = max(abs(p.y) for p in config.probes)

    front_x = max(base_front_x, max_probe_x + probe_margin_x)
    rear_x = min(base_rear_x, min_probe_x - probe_margin_x)
    half_w = max(base_half_w, max_abs_probe_y + probe_margin_y)
    return front_x, rear_x, half_w


def _group_zone_labels(group_name: str) -> list[str]:
    if group_name == "FRONT":
        return ["FL", "FLM", "FRM", "FR"]
    if group_name == "REAR":
        return ["RL", "RLM", "RRM", "RR"]
    return []


def _arc_control_point(a: tuple[float, float], b: tuple[float, float]) -> tuple[float, float]:
    mx = (a[0] + b[0]) / 2.0
    my = (a[1] + b[1]) / 2.0
    seg_dx = b[0] - a[0]
    seg_dy = b[1] - a[1]
    seg_len = math.hypot(seg_dx, seg_dy)

    out_len = math.hypot(mx, my)
    if out_len < 1e-6:
        nx, ny = 0.0, 1.0
    else:
        nx, ny = mx / out_len, my / out_len

    bend = max(120.0, min(320.0, 0.42 * seg_len))
    return mx + nx * bend, my + ny * bend


def _quadratic_midpoint(
    a: tuple[float, float],
    c: tuple[float, float],
    b: tuple[float, float],
) -> tuple[float, float]:
    t = 0.5
    omt = 1.0 - t
    x = omt * omt * a[0] + 2.0 * omt * t * c[0] + t * t * b[0]
    y = omt * omt * a[1] + 2.0 * omt * t * c[1] + t * t * b[1]
    return x, y


def _copy_groups(groups: dict[str, list[tuple[float, float, float, float]]]) -> dict[str, list[tuple[float, float, float, float]]]:
    return {
        "FRONT": [tuple(line) for line in groups.get("FRONT", [])],
        "REAR": [tuple(line) for line in groups.get("REAR", [])],
    }


def _groups_to_c_code(groups: dict[str, list[tuple[float, float, float, float]]], symbol_name: str = "GsaPDC_AreaLineCoor_Flash") -> str:
    lines: list[str] = []
    lines.append(f"static const PDC_AreaLineCoor_array_t __CONST_USS {symbol_name} =")
    lines.append("{")
    for group_name in ("FRONT", "REAR"):
        lines.append(f"    [PDC_SNS_GROUP_{group_name}] =")
        lines.append("    {")
        for idx, (sx, sy, ex, ey) in enumerate(groups.get(group_name, [])):
            lines.append(f"        [PDC_AREA_LINE_{idx}_{idx + 1}] =")
            lines.append("        {")
            lines.append(f"            .f32AreaStart_X = {sx:.3f},")
            lines.append(f"            .f32AreaStart_Y = {sy:.3f},")
            lines.append(f"            .f32AreaEnd_X   = {ex:.3f},")
            lines.append(f"            .f32AreaEnd_Y   = {ey:.3f},")
            lines.append("        },")
            lines.append("")
        lines.append("    },")
        lines.append("")
    lines.append("};")
    return "\n".join(lines)


def _c_suffix(model: str) -> str:
    return re.sub(r"[^0-9A-Za-z_]+", "_", model.strip()) or "MODEL"


def _ordered_export_probes(project: VehicleProject, group_name: str) -> list[ProbeSpec]:
    return _require_group_probes(project.probes, group_name)


def generate_full_c_code(project: VehicleProject) -> str:
    for probe in project.probes:
        for field in ('height_std', 'height_low', 'height_high'):
            value = getattr(probe, field)
            if value is None or not math.isfinite(value) or value <= 0:
                raise ValueError(f'{probe.name} 的 {field} 未提供或无效，不能生成包含探头高度的 C 配置')
    model_suffix = _c_suffix(project.meta.model)
    timestamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    triangles = project.triangles or generate_triangle_params(project.probes)
    groups = project.groups or generate_area_lines_from_probes(project.probes)

    front_probes = _ordered_export_probes(project, "FRONT")
    rear_probes = _ordered_export_probes(project, "REAR")

    lines: list[str] = []
    lines.append("/*******************************************************************************")
    lines.append(" * @file               PDC_SnsCarParaCfg.c")
    lines.append(" * @brief              Generated by PDC visualization tool")
    lines.append(f" * @date               {timestamp}")
    lines.append("*******************************************************************************/")
    lines.append("")
    lines.append("/* =============================== [Includes] =============================== */")
    lines.append('#include "PDC_SnsCarParaCfg.h"')
    lines.append("")
    lines.append(f"/*************************** 车型配置：{project.meta.brand}-{project.meta.model} ***************************/")
    lines.append("")
    lines.append("/* 配置参数1：探头安装位置及角度 */")
    lines.append(f"static const PDC_SnsCoor_array_t GsaPDC_SnsCoor_{model_suffix}_Flash =")
    lines.append("{")
    for group_name, probes in (("FRONT", front_probes), ("REAR", rear_probes)):
        lines.append(f"    [PDC_SNS_GROUP_{group_name}] =")
        lines.append("    {")
        for idx, probe in enumerate(probes):
            lines.append(f"        {SENSOR_COMMENTS[group_name][idx]}")
            lines.append(f"        [{SENSOR_EXPORT_INDEX[group_name][idx]}] =")
            lines.append("        {")
            lines.append(f"            .f32Sns_X            = {probe.x:.3f},")
            lines.append(f"            .f32Sns_Y            = {probe.y:.3f},")
            lines.append(f"            .f32Sns_Angle        = {probe.yaw:.4f}, /* 角度值:{probe.computed_yaw_deg():.3f}° */")
            lines.append("        },")
            if idx < len(probes) - 1:
                lines.append("")
        lines.append("    },")
        if group_name == "FRONT":
            lines.append("")
    lines.append("};")
    lines.append("")
    lines.append("/* 配置参数2：PDC模块内部细节分区；用于判断PDC点到保杠的距离及相对关系 */")
    lines.append(f"static const PDC_AreaLineCoor_array_t GsaPDC_AreaLineCoor_{model_suffix}_Flash =")
    lines.append("{")
    for group_name in ("FRONT", "REAR"):
        lines.append(f"    [PDC_SNS_GROUP_{group_name}] =")
        lines.append("    {")
        for idx, (sx, sy, ex, ey) in enumerate(groups[group_name]):
            lines.append(f"        [{AREA_LINE_NAMES[idx]}] =")
            lines.append("        {")
            lines.append(f"            .f32AreaStart_X = {sx:.3f},")
            lines.append(f"            .f32AreaStart_Y = {sy:.3f},")
            lines.append(f"            .f32AreaEnd_X   = {ex:.3f},")
            lines.append(f"            .f32AreaEnd_Y   = {ey:.3f},")
            lines.append("        },")
            if idx < len(groups[group_name]) - 1:
                lines.append("")
        lines.append("    },")
        if group_name == "FRONT":
            lines.append("")
    lines.append("};")
    lines.append("")
    lines.append("/* 配置参数3：探头在不同模式下的安装高度，用于回波信号组确认 */")
    lines.append(f"static const PDC_SnsHeight_array_t GsaPDC_SnsHeight_{model_suffix}_Flash =")
    lines.append("{")
    for group_name, probes in (("FRONT", front_probes), ("REAR", rear_probes)):
        lines.append(f"    [PDC_SNS_GROUP_{group_name}] =")
        lines.append("    {")
        for idx, probe in enumerate(probes):
            lines.append(f"        [{SENSOR_EXPORT_INDEX[group_name][idx]}] =")
            lines.append("        {")
            lines.append(f"            .u16SuspenStdSnsHeight      = {probe.height_std:.3f},")
            lines.append(f"            .u16SuspenLowSnsHeight      = {probe.height_low:.3f},")
            lines.append(f"            .u16SuspenHighSnsHeight     = {probe.height_high:.3f},")
            lines.append("        },")
            if idx < len(probes) - 1:
                lines.append("")
        lines.append("    },")
        if group_name == "FRONT":
            lines.append("")
    lines.append("};")
    lines.append("")
    lines.append("/* 配置参数4：用于计算三角算法使用的坐标转换参数 */")
    lines.append(f"static const PDC_SnsTriangleCoor_array_t GsaPDC_SnsTriangleCoor_{model_suffix}_Flash =")
    lines.append("{")
    for group_name in ("FRONT", "REAR"):
        lines.append(f"    [PDC_SNS_GROUP_{group_name}] =")
        lines.append("    {")
        for idx, triangle in enumerate(triangles[group_name]):
            lines.append(f"        [{SENSOR_EXPORT_INDEX[group_name][idx]}] =")
            lines.append("        {")
            lines.append(f"            .f32SnsMas_Angle            = {triangle.master_angle:.4f},")
            lines.append(f"            .f32SnsMas_SinA             = {triangle.master_sin:.4f},")
            lines.append(f"            .f32SnsMas_CosA             = {triangle.master_cos:.4f},")
            lines.append(f"            .f32SnsTo_RightAngle        = {triangle.right_angle:.4f},")
            lines.append(f"            .f32SnsLeftSinA             = {triangle.left_sin:.4f},")
            lines.append(f"            .f32SnsLeftCosA             = {triangle.left_cos:.4f},")
            lines.append(f"            .f32SnsToLeftDis            = {triangle.left_distance:.4f},")
            lines.append(f"            .f32SnsRightSinA            = {triangle.right_sin:.4f},")
            lines.append(f"            .f32SnsRightCosA            = {triangle.right_cos:.4f},")
            lines.append(f"            .f32SnsToRightDis           = {triangle.right_distance:.4f},")
            lines.append("        },")
            if idx < len(triangles[group_name]) - 1:
                lines.append("")
        lines.append("    },")
        if group_name == "FRONT":
            lines.append("")
    lines.append("};")
    lines.append("")
    lines.append("/* 配置参数5：车身参数 */")
    lines.append(f"static const PDC_VehiclePara_t GsaPDC_VehiclePara_{model_suffix}_Flash =")
    lines.append("{")
    lines.append(f"    .f32VehicleLength     = {project.config.vehicle_length:.3f},")
    lines.append(f"    .f32VehicleWidth      = {project.config.vehicle_width:.3f},")
    lines.append(f"    .f32Wheelbase         = {project.config.wheelbase:.3f},")
    lines.append(f"    .f32FrontOverhang     = {project.config.front_overhang:.3f},")
    lines.append(f"    .f32RearOverhang      = {project.config.rear_overhang:.3f},")
    lines.append("};")
    return "\n".join(lines)


def _xlsx_col_name(index: int) -> str:
    result = ""
    value = index + 1
    while value > 0:
        value, remainder = divmod(value - 1, 26)
        result = chr(ord("A") + remainder) + result
    return result


def _build_sheet_xml(rows: list[list[object]]) -> str:
    parts = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">',
        "<sheetData>",
    ]
    for row_idx, row in enumerate(rows, start=1):
        parts.append(f'<row r="{row_idx}">')
        for col_idx, value in enumerate(row):
            if value == "":
                continue
            cell_ref = f"{_xlsx_col_name(col_idx)}{row_idx}"
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                parts.append(f'<c r="{cell_ref}"><v>{value}</v></c>')
            else:
                text = xml_escape(str(value))
                parts.append(f'<c r="{cell_ref}" t="inlineStr"><is><t>{text}</t></is></c>')
        parts.append("</row>")
    parts.append("</sheetData>")
    parts.append("</worksheet>")
    return "".join(parts)


def write_simple_xlsx(path: Path, sheet_name: str, rows: list[list[object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    sheet_xml = _build_sheet_xml(rows)
    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f'<sheets><sheet name="{xml_escape(sheet_name)}" sheetId="1" r:id="rId1"/></sheets>'
        "</workbook>"
    )
    workbook_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        "</Relationships>"
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        "</Relationships>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        "</Types>"
    )
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", workbook_rels)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)


def export_upper_computer_excel(project: VehicleProject, path: Path) -> None:
    front = _ordered_export_probes(project, "FRONT")
    rear = _ordered_export_probes(project, "REAR")
    rows: list[list[object]] = [["探头索引", "探头位置", "探头X坐标", "探头Y坐标", "探头角度", "标准高", "低高", "高高"]]
    export_names = front + [None] + list(reversed(rear))
    export_labels = SENSOR_ORDER["FRONT"] + [""] + list(reversed(SENSOR_ORDER["REAR"]))
    export_indexes: list[object] = [1, 2, 3, 4, 5, 6, ""] + [7, 8, 9, 10, 11, 12]
    for idx, label, probe in zip(export_indexes, export_labels, export_names):
        if probe is None:
            rows.append(["", "", "", "", ""])
        else:
            rows.append([idx, label, round(probe.x, 3), round(probe.y, 3), round(probe.yaw, 4),
                         *[round(v, 3) if v is not None else '' for v in (probe.height_std, probe.height_low, probe.height_high)]])

    rows.append(["", "", "", "", ""])
    rows.append(["车长", "车宽", "轴距", "前悬", "后悬"])
    rows.append([
        round(project.config.vehicle_length, 3),
        round(project.config.vehicle_width, 3),
        round(project.config.wheelbase, 3),
        round(project.config.front_overhang, 3),
        round(project.config.rear_overhang, 3),
    ])
    rows.append(["", "", "", "", ""])
    rows.append(["车厂", "车型", "", "", ""])
    rows.append([project.meta.brand, project.meta.model, "", "", ""])
    rows.append(["", "", "", "", ""])
    rows.append(["更新日期", "更新时间", "", "", ""])
    stamp = dt.datetime.now()
    rows.append([stamp.strftime("%Y-%m-%d"), stamp.strftime("%H:%M:%S"), "", "", ""])
    rows.append([])
    rows.append(['Zone组', '分区线', '起点X', '起点Y', '终点X', '终点Y'])
    for group in ('FRONT', 'REAR'):
        for index, line in enumerate(project.groups[group]):
            rows.append([group, AREA_LINE_NAMES[index] if index < len(AREA_LINE_NAMES) else str(index), *line])
    write_simple_xlsx(path, "探头安装参数和车身参数", rows)


def draw_boundary_svg(
    groups: dict[str, list[tuple[float, float, float, float]]],
    config: RenderConfig,
    canvas_x: float,
    canvas_y: float,
    canvas_w: float,
    canvas_h: float,
) -> str:
    coords = groups["FRONT"] + groups["REAR"]

    all_x = [v for line in coords for v in (line[0], line[2])]
    all_y = [v for line in coords for v in (line[1], line[3])]

    world_min_x = min(all_x) - 700.0
    world_max_x = max(all_x) + 700.0
    world_min_y = min(all_y) - 700.0
    world_max_y = max(all_y) + 700.0

    map_point, scale = _build_mapper(
        world_min_x,
        world_max_x,
        world_min_y,
        world_max_y,
        canvas_x,
        canvas_y,
        canvas_w,
        canvas_h,
    )

    parts: list[str] = []

    parts.append(
        f'<rect x="{canvas_x:.2f}" y="{canvas_y:.2f}" width="{canvas_w:.2f}" height="{canvas_h:.2f}" fill="{PANEL}" stroke="{EDGE}" stroke-width="1" />'
    )

    grid_step = 500.0
    gx_start = math.floor(world_min_x / grid_step) * grid_step
    gx_end = math.ceil(world_max_x / grid_step) * grid_step
    gy_start = math.floor(world_min_y / grid_step) * grid_step
    gy_end = math.ceil(world_max_y / grid_step) * grid_step

    gx = gx_start
    while gx <= gx_end + 1e-6:
        x1, y1 = map_point(gx, world_min_y)
        x2, y2 = map_point(gx, world_max_y)
        parts.append(_svg_line(x1, y1, x2, y2, GRID, 0.9))
        gx += grid_step

    gy = gy_start
    while gy <= gy_end + 1e-6:
        x1, y1 = map_point(world_min_x, gy)
        x2, y2 = map_point(world_max_x, gy)
        parts.append(_svg_line(x1, y1, x2, y2, GRID, 0.9))
        gy += grid_step

    if world_min_x <= 0.0 <= world_max_x and world_min_y <= 0.0 <= world_max_y:
        ox, oy = map_point(0.0, 0.0)
        parts.append(_svg_line(ox - 16, oy, ox + 16, oy, MUTED, 1.2))
        parts.append(_svg_line(ox, oy - 16, ox, oy + 16, MUTED, 1.2))
        parts.append(_svg_circle(ox, oy, 3.5, MUTED))

    for index, (sx, sy, ex, ey) in enumerate(coords):
        psx, psy = map_point(sx, sy)
        pex, pey = map_point(ex, ey)
        if index < 5:
            label = f"F{index + 1}"
        else:
            label = f"R{index - 4}"
        is_center_line = index in (2, 7)
        line_color = SUCCESS
        line_width = 4.0 if is_center_line else max(1.8, 2.2 * scale / 140.0)
        point_radius = 6.2 if is_center_line else 5.5
        end_radius = 7.2 if is_center_line else 6.6

        parts.append(_svg_line(psx, psy, pex, pey, line_color, line_width))
        parts.append(_svg_circle(psx, psy, point_radius, line_color))
        parts.append(_svg_circle(pex, pey, end_radius, line_color))

        mid_x = (psx + pex) / 2.0
        mid_y = (psy + pey) / 2.0
        dx = pex - psx
        dy = pey - psy
        length = math.hypot(dx, dy) or 1.0
        offset_x = -dy / length * 18.0
        offset_y = dx / length * 18.0
        parts.append(_svg_text(mid_x + offset_x, mid_y + offset_y - 2.0, label, color=FG, size=11))

    # Connect adjacent end points with smooth arcs and annotate sector labels.
    for group_name in ("FRONT", "REAR"):
        lines = groups.get(group_name, [])
        if len(lines) < 2:
            continue

        end_points_world = [(line[2], line[3]) for line in lines]

        labels = _group_zone_labels(group_name)
        for idx, label in enumerate(labels):
            if idx + 1 >= len(end_points_world):
                break
            p1 = end_points_world[idx]
            p2 = end_points_world[idx + 1]
            pc = _arc_control_point(p1, p2)
            pp1 = map_point(p1[0], p1[1])
            ppc = map_point(pc[0], pc[1])
            pp2 = map_point(p2[0], p2[1])
            parts.append(_svg_quadratic_curve(pp1, ppc, pp2, ACCENT, 2.8))

            label_world = _quadratic_midpoint(p1, pc, p2)
            lx, ly = map_point(label_world[0], label_world[1])
            parts.append(_svg_text(lx, ly, label, color=DANGER, size=21))

    front_x, rear_x, half_w = _compute_synced_vehicle_outline(config)
    corner_r = 250.0

    car_outline_world = [
        (rear_x + corner_r, half_w),
        (front_x - corner_r, half_w),
        (front_x, half_w - corner_r),
        (front_x, -half_w + corner_r),
        (front_x - corner_r, -half_w),
        (rear_x + corner_r, -half_w),
        (rear_x, -half_w + corner_r),
        (rear_x, half_w - corner_r),
        (rear_x + corner_r, half_w),
    ]
    car_outline_points = [map_point(x, y) for x, y in car_outline_world]
    parts.append(_svg_polyline(car_outline_points, WARNING, 6.0))

    x_left = rear_x + 420.0
    x_right = front_x - 300.0
    y_top = half_w - 20.0
    y_bottom = -half_w + 20.0

    def add_arrow(y_val: float) -> None:
        shaft_h = 65.0
        head_len = 270.0
        head_h = 170.0
        shaft = [
            (x_left, y_val + shaft_h / 2),
            (x_right - head_len, y_val + shaft_h / 2),
            (x_right - head_len, y_val - shaft_h / 2),
            (x_left, y_val - shaft_h / 2),
        ]
        head = [
            (x_right, y_val),
            (x_right - head_len, y_val + head_h / 2),
            (x_right - head_len, y_val - head_h / 2),
        ]
        parts.append(_svg_polygon([map_point(x, y) for x, y in shaft], WARNING))
        parts.append(_svg_polygon([map_point(x, y) for x, y in head], WARNING))

    add_arrow(y_top)
    add_arrow(y_bottom)

    cx, cy = map_point((front_x + rear_x) / 2.0, 0.0)
    parts.append(_svg_circle(cx, cy, 16.0, WARNING, opacity=0.78))

    for probe in config.probes:
        p0x, p0y = map_point(probe.x, probe.y)
        tip_x = probe.x + 180.0 * math.cos(probe.yaw)
        tip_y = probe.y + 180.0 * math.sin(probe.yaw)
        p1x, p1y = map_point(tip_x, tip_y)
        parts.append(_svg_circle(p0x, p0y, 4.2, SUCCESS, opacity=0.95))
        parts.append(_svg_line(p0x, p0y, p1x, p1y, WARNING, 1.4))
        label_dx = 16.0 if probe.y >= 0 else -16.0
        anchor = "start" if probe.y >= 0 else "end"
        parts.append(_svg_text(p0x + label_dx, p0y - 8.0, probe.name, color=FG, size=9, anchor=anchor))

    parts.append(
        f'<text x="{canvas_x + 12:.2f}" y="{canvas_y + 24:.2f}" fill="{FG}" font-size="18" font-family="Segoe UI">PDC Boundary Lines</text>'
    )
    parts.append(
        _svg_text(
            canvas_x + 12,
            canvas_y + 45,
            "Green: boundary lines | Yellow: vehicle model from parameters",
            color=MUTED,
            size=10,
            anchor="start",
        )
    )

    return "\n".join(parts)


def render_svg(
    groups: dict[str, list[tuple[float, float, float, float]]],
    output: Path,
    config: RenderConfig,
    width: int = 1400,
    height: int = 760,
    margin: int = 28,
) -> None:
    validate_groups(groups)
    boundary_svg = draw_boundary_svg(groups, config, margin, margin, width - margin * 2, height - margin * 2)

    svg = f'''<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">
    <rect x="0" y="0" width="{width}" height="{height}" fill="{BG}" />
    {boundary_svg}
</svg>
'''

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(svg, encoding="utf-8")


def parse_probe_text(text: str) -> list[Probe]:
    probes: list[Probe] = []
    for idx, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = [item.strip() for item in line.split(",")]
        if len(parts) != 4:
            raise ValueError(f"Probe line {idx}: expected name,x,y,yaw")
        name = parts[0]
        probes.append(Probe(name=name, x=float(parts[1]), y=float(parts[2]), yaw=float(parts[3])))

    if not probes:
        raise ValueError("Probe list is empty.")
    return probes


def probes_to_text(probes: list[Probe]) -> str:
    return "\n".join(f"{p.name},{p.x},{p.y},{p.yaw}" for p in probes)


def _xlsx_column_index(cell_ref: str) -> int:
    letters = "".join(ch for ch in cell_ref if ch.isalpha()).upper()
    value = 0
    for ch in letters:
        value = value * 26 + (ord(ch) - ord("A") + 1)
    return max(0, value - 1)


def _xlsx_sheet_name_map(path: Path) -> dict[str, str]:
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    rel_ns = "{http://schemas.openxmlformats.org/package/2006/relationships}"
    with zipfile.ZipFile(path) as zf:
        workbook_root = ET.fromstring(zf.read("xl/workbook.xml"))
        rel_root = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
        rel_map = {
            rel.get("Id", ""): rel.get("Target", "")
            for rel in rel_root.findall(f"{rel_ns}Relationship")
        }
        mapping: dict[str, str] = {}
        for sheet in workbook_root.findall(f".//{ns}sheet"):
            name = sheet.get("name")
            rel_id = sheet.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")
            if not name or not rel_id or rel_id not in rel_map:
                continue
            target = rel_map[rel_id].lstrip("/")
            if not target.startswith("xl/"):
                target = f"xl/{target}"
            mapping[name] = target
        return mapping


def _xlsx_sheet_rows(path: Path, sheet_name: str | None = None) -> list[list[str]]:
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
        sheet_map = _xlsx_sheet_name_map(path)
        if not sheet_map:
            raise ValueError("Excel workbook has no readable sheets.")

        if sheet_name is None:
            sheet_xml_path = next(iter(sheet_map.values()))
        else:
            if sheet_name not in sheet_map:
                raise ValueError(f"Excel sheet not found: {sheet_name}")
            sheet_xml_path = sheet_map[sheet_name]
        if sheet_xml_path not in names:
            raise ValueError("Excel sheet xml not found in workbook.")

        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in names:
            shared_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in shared_root.findall(f"{ns}si"):
                text = "".join((node.text or "") for node in si.iter() if node.tag == f"{ns}t")
                shared_strings.append(text)

        sheet_root = ET.fromstring(zf.read(sheet_xml_path))
        rows: list[list[str]] = []
        for row_node in sheet_root.findall(f".//{ns}sheetData/{ns}row"):
            row_values: list[str] = []
            for cell in row_node.findall(f"{ns}c"):
                ref = cell.get("r", "")
                column_index = _xlsx_column_index(ref)
                while len(row_values) <= column_index:
                    row_values.append("")

                cell_type = cell.get("t")
                if cell_type == "inlineStr":
                    value_text = "".join((node.text or "") for node in cell.iter() if node.tag == f"{ns}t")
                else:
                    value_node = cell.find(f"{ns}v")
                    value_text = "" if value_node is None else (value_node.text or "").strip()
                    if cell_type == "s" and value_text.isdigit():
                        idx = int(value_text)
                        value_text = shared_strings[idx] if 0 <= idx < len(shared_strings) else ""
                row_values[column_index] = value_text
            while row_values and row_values[-1] == "":
                row_values.pop()
            rows.append(row_values)
    return rows


def _find_header_index(headers: list[str], candidates: list[str]) -> int:
    normalized = [h.strip().lower() for h in headers]
    for candidate in candidates:
        cand = candidate.strip().lower()
        if cand in normalized:
            return normalized.index(cand)
    raise ValueError(f"Excel missing required column: {candidates[0]}")


def _parse_float(value: str, field_name: str) -> float:
    text = value.strip()
    if not text:
        raise ValueError(f"Excel field is empty: {field_name}")
    return float(text)


def _optional_float(value: str) -> float | None:
    """区分未提供的空字段与显式数值零。"""
    return float(value) if str(value).strip() else None


def _extract_table_rows(rows: list[list[str]], required_headers: list[str]) -> tuple[list[str], list[dict[str, str]], int]:
    for row_index, row in enumerate(rows):
        normalized = {cell.strip() for cell in row}
        if all(header in normalized for header in required_headers):
            headers = row
            data_rows: list[dict[str, str]] = []
            for data_row in rows[row_index + 1 :]:
                if not data_row:
                    continue
                row_dict: dict[str, str] = {}
                for idx, header in enumerate(headers):
                    if not header:
                        continue
                    row_dict[header] = data_row[idx].strip() if idx < len(data_row) else ""
                data_rows.append(row_dict)
            return headers, data_rows, row_index
    raise ValueError("Cannot find expected Excel header row.")


# Qt 严格导入为 AI 协作草稿，责任工程师待确认。原 Tk 导入兼容规则保持不变。
def _build_source_probe_specs(data_rows: list[dict[str, str]]) -> list[ProbeSpec]:
    probe_rows = {
        _normalize_probe_name(row.get("探头位置", "")): row
        for row in data_rows
        if row.get("探头位置", "").strip()
    }
    probes: list[ProbeSpec] = []
    for group_name in ("FRONT", "REAR"):
        for probe_name in SENSOR_ORDER[group_name]:
            row = probe_rows.get(probe_name)
            if row is None:
                continue
            probes.append(
                ProbeSpec(
                    name=probe_name,
                    x=_parse_float(row.get("探头X坐标", ""), f"{probe_name}.x"),
                    y=_parse_float(row.get("探头Y坐标", ""), f"{probe_name}.y"),
                    yaw=_parse_float(row.get("探头角度(弧度值)", ""), f"{probe_name}.yaw"),
                    height_std=_optional_float(row.get("探头安装高度_标准悬架", "")),
                    height_low=_optional_float(row.get("探头安装高度_低悬架", "")),
                    height_high=_optional_float(row.get("探头安装高度_高悬架", "")),
                    yaw_deg=_optional_float(row.get("探头角度(角度值)", "")),
                )
            )
    if len(probes) < 12:
        raise ValueError("Source Excel does not contain the expected 12 named probes.")
    return probes


def _load_project_from_source_excel(path: Path, *, public_require_identity: bool = False) -> VehicleProject:
    """读取指定 Excel 的毫米、弧度车型数据。严格导入拒绝空车型和重复通道，不修改输入文件。"""
    rows = _xlsx_sheet_rows(path, "探头安装参数及车身参数")
    headers, data_rows, _ = _extract_table_rows(
        rows,
        ["探头位置", "探头X坐标", "探头Y坐标", "探头安装高度_标准悬架", "探头安装高度_低悬架", "探头安装高度_高悬架", "探头角度(弧度值)", "探头角度(角度值)"],
    )
    if public_require_identity:
        public_names = [_normalize_probe_name(public_row.get('探头位置', '')) for public_row in data_rows]
        if any(public_names.count(public_name) != 1 for public_name in SENSOR_ORDER['FRONT'] + SENSOR_ORDER['REAR']):
            raise ValueError('原始 Excel 探头重复或缺失')
    probes = _build_source_probe_specs(data_rows)

    if len(data_rows) <= 20:
        raise ValueError("Source Excel row count is not enough for vehicle metadata parsing.")

    row_vehicle = data_rows[18]
    row_brand = data_rows[20]
    col0 = headers[0]
    col1 = headers[1] if len(headers) > 1 else headers[0]
    col2 = headers[2] if len(headers) > 2 else headers[0]
    col3 = headers[3] if len(headers) > 3 else headers[0]
    col4 = headers[4] if len(headers) > 4 else headers[0]

    if public_require_identity and not row_brand.get(col1, '').strip():
        raise ValueError('原始 Excel 车型标识为空，不能从文件名推断')
    return build_vehicle_project(
        brand=row_brand.get(col0, "").strip() or "UNKNOWN",
        model=row_brand.get(col1, "").strip() or path.stem,
        source_excel=str(path),
        vehicle_length=_parse_float(row_vehicle.get(col0, ""), "vehicle_length"),
        vehicle_width=_parse_float(row_vehicle.get(col1, ""), "vehicle_width"),
        wheelbase=_parse_float(row_vehicle.get(col2, ""), "wheelbase"),
        front_overhang=_parse_float(row_vehicle.get(col3, ""), "front_overhang"),
        rear_overhang=_parse_float(row_vehicle.get(col4, ""), "rear_overhang"),
        probes=probes,
    )


def _load_project_from_summary_excel(path: Path, *, public_require_identity: bool = False) -> VehicleProject:
    """读取指定 Excel 的毫米、弧度车型数据。严格导入拒绝空车型和重复通道，不修改输入文件。"""
    rows = _xlsx_sheet_rows(path)
    if not rows:
        raise ValueError("Excel is empty.")

    header_row_idx = -1
    for i, row in enumerate(rows):
        if {"探头位置", "探头X坐标", "探头Y坐标"}.issubset({cell.strip() for cell in row}):
            header_row_idx = i
            break
    if header_row_idx < 0:
        raise ValueError("Cannot find probe header row in Excel.")

    headers = rows[header_row_idx]
    idx_name = _find_header_index(headers, ["探头位置", "探头名称", "name"])
    idx_x = _find_header_index(headers, ["探头X坐标", "x", "probe_x"])
    idx_y = _find_header_index(headers, ["探头Y坐标", "y", "probe_y"])
    idx_yaw = _find_header_index(headers, ["探头角度", "探头角度(弧度值)", "yaw", "角度"])
    height_indexes = [headers.index(name) if name in headers else -1 for name in ('标准高', '低高', '高高')]

    probes: list[ProbeSpec] = []
    for row in rows[header_row_idx + 1 :]:
        if not row or idx_name >= len(row):
            continue
        name = row[idx_name].strip()
        if not name:
            continue
        normalized = _normalize_probe_name(name)
        if normalized not in SENSOR_ORDER["FRONT"] + SENSOR_ORDER["REAR"]:
            continue
        x_text = row[idx_x].strip() if idx_x < len(row) else ""
        y_text = row[idx_y].strip() if idx_y < len(row) else ""
        yaw_text = row[idx_yaw].strip() if idx_yaw < len(row) else ""
        if not x_text or not y_text or not yaw_text:
            continue
        probes.append(
            ProbeSpec(
                name=normalized,
                x=float(x_text),
                y=float(y_text),
                yaw=float(yaw_text),
                yaw_deg=round(math.degrees(float(yaw_text)), 3),
                height_std=_optional_float(row[height_indexes[0]]) if 0 <= height_indexes[0] < len(row) else None,
                height_low=_optional_float(row[height_indexes[1]]) if 0 <= height_indexes[1] < len(row) else None,
                height_high=_optional_float(row[height_indexes[2]]) if 0 <= height_indexes[2] < len(row) else None,
            )
        )

    if public_require_identity:
        public_names = [public_probe.normalized_name() for public_probe in probes]
        if sorted(public_names) != sorted(SENSOR_ORDER['FRONT'] + SENSOR_ORDER['REAR']):
            raise ValueError('汇总 Excel 探头重复或缺失')
    if not probes:
        raise ValueError("No probe rows found in Excel.")

    vehicle_length = vehicle_width = wheelbase = front_overhang = rear_overhang = None
    brand = "UNKNOWN"
    model = '' if public_require_identity else path.stem

    for i, row in enumerate(rows):
        if row[:5] == ["车长", "车宽", "轴距", "前悬", "后悬"] and i + 1 < len(rows):
            values = rows[i + 1]
            if len(values) >= 5:
                vehicle_length = float(values[0])
                vehicle_width = float(values[1])
                wheelbase = float(values[2])
                front_overhang = float(values[3])
                rear_overhang = float(values[4])
        if row[:2] == ["车厂", "车型"] and i + 1 < len(rows):
            values = rows[i + 1]
            if len(values) >= 2:
                brand = values[0] or brand
                model = values[1] or model

    if public_require_identity and not model.strip():
        raise ValueError('汇总 Excel 车型标识为空，不能从文件名推断')
    if any(value is None for value in (vehicle_length, vehicle_width, wheelbase, front_overhang, rear_overhang)):
        raise ValueError('Excel 缺少完整车长、车宽、轴距、前悬或后悬，不能使用默认车型尺寸')
    groups = generate_area_lines_from_probes(probes)
    # New exports preserve edited areas; older installation sheets still derive them.
    for index, row in enumerate(rows):
        if row[:6] == ['Zone组', '分区线', '起点X', '起点Y', '终点X', '终点Y']:
            imported = {'FRONT': [], 'REAR': []}
            for item in rows[index+1:]:
                if len(item) >= 6 and item[0] in imported:
                    imported[item[0]].append(tuple(float(value) for value in item[2:6]))
            validate_groups(imported)
            groups = imported
            break
    return build_vehicle_project(
        brand=brand,
        model=model,
        source_excel=str(path),
        vehicle_length=vehicle_length,
        vehicle_width=vehicle_width,
        wheelbase=wheelbase,
        front_overhang=front_overhang,
        rear_overhang=rear_overhang,
        probes=probes,
        groups=groups,
    )


def load_vehicle_project_from_excel(path: Path, *, public_require_identity: bool = False) -> VehicleProject:
    """读取指定 Excel 的毫米、弧度车型数据。严格导入拒绝空车型和重复通道，不修改输入文件。"""
    if path.suffix.lower() != ".xlsx":
        raise ValueError("Only .xlsx is supported for Excel import.")

    sheet_map = _xlsx_sheet_name_map(path)
    if "探头安装参数及车身参数" in sheet_map:
        return _load_project_from_source_excel(path, public_require_identity=public_require_identity)
    return _load_project_from_summary_excel(path, public_require_identity=public_require_identity)


def load_render_config_from_excel(path: Path) -> RenderConfig:
    return load_vehicle_project_from_excel(path).config


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generic PDC area visualizer with GUI and multi-source inputs.")
    parser.add_argument("--gui", action="store_true", help="Launch desktop GUI.")
    parser.add_argument("--input-source", choices=["c", "c_text", "csv", "json", "text"], default="c_text", help="Input source type.")
    parser.add_argument("--input", type=Path, help="Input file path for c/csv/json sources.")
    parser.add_argument("--text-file", type=Path, help="Text file path for text input source.")
    parser.add_argument("--inline-text", type=str, default=DEFAULT_INLINE_C_TEXT, help="Inline text for c_text/text source.")
    parser.add_argument("--output", type=Path, default=Path("pdc_area_visualization.svg"), help="Output SVG path.")
    parser.add_argument("--width", type=int, default=1400, help="SVG width.")
    parser.add_argument("--height", type=int, default=760, help="SVG height.")
    return parser.parse_args()


class ZoneEditor(ttk.Frame):
    """Embedded Zone editor; shares the Studio's single Tk interpreter."""
    def __init__(self, parent, protected_repo=None) -> None:
        super().__init__(parent)
        self.protected_repo = protected_repo or (lambda: '')

        self.input_source_var = tk.StringVar(value="c_text")
        self.input_path_var = tk.StringVar(value="")
        self.output_path_var = tk.StringVar(value=str(export_dir() / "pdc_area_visualization.svg"))
        self.width_var = tk.StringVar(value="1400")
        self.height_var = tk.StringVar(value="760")
        self.inline_hint_var = tk.StringVar(value="")
        self.save_svg_var = tk.BooleanVar(value=False)
        self.preview_zoom = 1.0
        self.preview_pan_x = 0.0
        self.preview_pan_y = 0.0
        self._last_groups: dict[str, list[tuple[float, float, float, float]]] | None = None
        self._last_config: RenderConfig | None = None
        self._preview_transform: dict[str, float] | None = None
        self._line_screen_cache: list[tuple[str, int, tuple[float, float], tuple[float, float]]] = []
        self._drag_target: dict[str, object] | None = None
        self.edit_mode_var = tk.BooleanVar(value=False)
        self.symmetric_drag_var = tk.BooleanVar(value=True)
        self.bg_image_path_var = tk.StringVar(value="")
        self._bg_photo: tk.PhotoImage | None = None
        self.brand_var = tk.StringVar(value="UNKNOWN")
        self.model_var = tk.StringVar(value="HS11_P")
        self.current_vehicle_var = tk.StringVar(value="")
        self.source_excel_var = tk.StringVar(value="")
        self._vehicle_library_values: list[str] = []
        self._vehicle_library_map: dict[str, Path] = {}
        self._current_project_path: Path | None = None
        self._project_probes: list[ProbeSpec] = default_probe_specs()
        self._current_project: VehicleProject | None = None
        self._probe_editor: ttk.Entry | None = None
        self._probe_edit_item: str | None = None
        self._probe_edit_column: str | None = None
        self._area_editor: ttk.Entry | None = None
        self._area_edit_item: str | None = None
        self._area_edit_column: str | None = None
        self._template_code_cache = DEFAULT_INLINE_C_TEXT
        self._undo_groups: list[dict[str, list[tuple[float, float, float, float]]]] = []
        self._baseline_groups: dict[str, list[tuple[float, float, float, float]]] | None = None
        self._drag_snapshot_taken = False

        cfg = default_render_config()
        self.vehicle_vars = {
            "vehicle_length": tk.StringVar(value=str(cfg.vehicle_length)),
            "vehicle_width": tk.StringVar(value=str(cfg.vehicle_width)),
            "wheelbase": tk.StringVar(value=str(cfg.wheelbase)),
            "front_overhang": tk.StringVar(value=str(cfg.front_overhang)),
            "rear_overhang": tk.StringVar(value=str(cfg.rear_overhang)),
        }

        self._build_ui(cfg)
        self._current_project = build_vehicle_project(
            brand=self.brand_var.get(),
            model=self.model_var.get(),
            source_excel="",
            vehicle_length=cfg.vehicle_length,
            vehicle_width=cfg.vehicle_width,
            wheelbase=cfg.wheelbase,
            front_overhang=cfg.front_overhang,
            rear_overhang=cfg.rear_overhang,
            probes=self._project_probes,
            groups=parse_groups_from_c_text(DEFAULT_INLINE_C_TEXT),
        )
        self._last_config = self._current_project.config
        self._apply_groups_state(self._current_project.groups, set_baseline=True, clear_undo=True)
        self._refresh_vehicle_library_choices()

    def _build_ui(self, cfg: RenderConfig) -> None:
        outer = ttk.Frame(self, padding=12)
        outer.pack(fill='both', expand=True)
        ttk.Label(outer, text='Zone 区域编辑', font=('Microsoft YaHei UI', 16, 'bold')).pack(anchor='w')
        ttk.Label(outer, text='车辆与探头参数 → 自动生成分区 → 拖动微调 → 导出 C / SVG / Excel；坐标单位 mm，角度 rad。').pack(anchor='w', pady=(3, 8))
        library = ttk.Frame(outer)
        library.pack(fill='x', pady=(0, 10))
        ttk.Label(library, text='车型库').pack(side='left')
        self.vehicle_combo = ttk.Combobox(library, textvariable=self.current_vehicle_var, state='readonly', width=32)
        self.vehicle_combo.pack(side='left', fill='x', expand=True, padx=8)
        for label, action in [('载入', self._load_selected_vehicle), ('新建', self._new_vehicle), ('保存车型', self._save_vehicle), ('另存车型', self._save_vehicle_as), ('恢复备份', self._restore_vehicle_backup)]:
            ttk.Button(library, text=label, command=action).pack(side='left', padx=3)

        body = ttk.Panedwindow(outer, orient='horizontal')
        body.pack(fill='both', expand=True)
        left = ttk.Frame(body, width=520)
        right = ttk.LabelFrame(body, text='车辆与 Zone 预览')
        body.add(left, weight=5)
        body.add(right, weight=6)
        tabs = ttk.Notebook(left)
        tabs.pack(fill='both', expand=True, padx=(0, 8))
        self.editor_tabs = tabs
        config = ttk.Frame(tabs, padding=10)
        probes = ttk.Frame(tabs, padding=8)
        areas = ttk.Frame(tabs, padding=8)
        for panel, label in [(config, '车型 / 输入'), (probes, '探头参数'), (areas, 'Zone 分区')]:
            tabs.add(panel, text=label)
        config.columnconfigure(1, weight=1)
        row = 0
        for label, var in [('品牌', self.brand_var), ('车型', self.model_var), ('车长 L (mm)', self.vehicle_vars['vehicle_length']), ('车宽 W (mm)', self.vehicle_vars['vehicle_width']), ('轴距 WB (mm)', self.vehicle_vars['wheelbase']), ('前悬 FOH (mm)', self.vehicle_vars['front_overhang']), ('后悬 ROH (mm)', self.vehicle_vars['rear_overhang']), ('来源 Excel', self.source_excel_var)]:
            ttk.Label(config, text=label).grid(row=row, column=0, sticky='w', pady=4)
            ttk.Entry(config, textvariable=var).grid(row=row, column=1, columnspan=2, sticky='ew', padx=(10, 0), pady=4)
            row += 1
        sources = ttk.Frame(config)
        sources.grid(row=row, column=0, columnspan=3, sticky='ew', pady=8)
        for value, label in [('c_text', '粘贴 C'), ('c', 'C 文件'), ('csv', 'CSV'), ('json', 'JSON'), ('text', '手工')]:
            ttk.Radiobutton(sources, text=label, value=value, variable=self.input_source_var, command=self._on_source_change).pack(side='left', padx=3)
        row += 1
        ttk.Label(config, text='输入文件').grid(row=row, column=0, sticky='w')
        self.input_entry = ttk.Entry(config, textvariable=self.input_path_var)
        self.input_entry.grid(row=row, column=1, sticky='ew', padx=10)
        ttk.Button(config, text='浏览', command=self._browse_input).grid(row=row, column=2)
        row += 1
        ttk.Label(config, textvariable=self.inline_hint_var, wraplength=450, foreground=MUTED).grid(row=row, column=0, columnspan=3, sticky='w', pady=10)
        row += 1
        ttk.Checkbutton(config, text='预览时保存 SVG', variable=self.save_svg_var).grid(row=row, column=0, columnspan=3, sticky='w')
        row += 1
        ttk.Entry(config, textvariable=self.output_path_var).grid(row=row, column=0, columnspan=2, sticky='ew', pady=5)
        ttk.Button(config, text='位置', command=self._browse_output).grid(row=row, column=2, padx=(6, 0))

        def table(parent, columns):
            wrap = ttk.Frame(parent)
            wrap.pack(fill='both', expand=True)
            view = ttk.Treeview(wrap, columns=[c[0] for c in columns], show='headings', height=8)
            for key, title, width in columns:
                view.heading(key, text=title)
                view.column(key, width=width, minwidth=width, anchor='center')
            y = ttk.Scrollbar(wrap, orient='vertical', command=view.yview)
            x = ttk.Scrollbar(wrap, orient='horizontal', command=view.xview)
            view.configure(yscrollcommand=y.set, xscrollcommand=x.set)
            view.grid(row=0, column=0, sticky='nsew')
            y.grid(row=0, column=1, sticky='ns')
            x.grid(row=1, column=0, sticky='ew')
            wrap.rowconfigure(0, weight=1)
            wrap.columnconfigure(0, weight=1)
            return view

        tools = ttk.Frame(probes)
        tools.pack(fill='x', pady=(0, 8))
        ttk.Button(tools, text='导入 Excel', command=self._import_probe_from_excel).pack(side='left')
        ttk.Button(tools, text='根据探头生成分区', command=self._auto_generate_from_probes).pack(side='left', padx=6)
        ttk.Label(probes, text='双击数值编辑；角度和弧度自动换算。', foreground=MUTED).pack(anchor='w', pady=(0, 8))
        self.probe_table = table(probes, PROBE_TABLE_COLUMNS)
        self.probe_table.bind('<Double-1>', self._on_probe_table_double_click)
        self._populate_probe_table(default_probe_specs())
        tools = ttk.Frame(areas)
        tools.pack(fill='x', pady=(0, 8))
        for label, action in [('粘贴 C 导入', self._import_pasted_c_code), ('C 模板', self._show_fixed_c_template), ('撤销', self._undo_area_change), ('恢复基线', self._restore_baseline_groups)]:
            ttk.Button(tools, text=label, command=action).pack(side='left', padx=(0, 4))
        ttk.Label(areas, text='双击表格编辑；勾选右侧”拖动线段”可拖动端点，”对称拖动”同步镜像另一侧。', foreground=MUTED).pack(anchor='w', pady=(0, 8))
        self.area_table = table(areas, AREA_TABLE_COLUMNS)
        self.area_table.bind('<Double-1>', self._on_area_table_double_click)

        for actions in [[('预览 / 应用输入', self._generate), ('载入背景图', self._load_background_image)], [('导出 C 片段', self._export_c_code), ('完整 C', self._export_full_c_file), ('导出 Excel', self._export_upper_excel)]]:
            bar = ttk.Frame(right)
            bar.pack(fill='x', padx=8, pady=(6, 0))
            for label, action in actions:
                ttk.Button(bar, text=label, command=action).pack(side='left', padx=(0, 5))
        bar = ttk.Frame(right)
        bar.pack(fill='x', padx=8, pady=(6, 0))
        ttk.Checkbutton(bar, text='拖动线段', variable=self.edit_mode_var).pack(side='left')
        ttk.Checkbutton(bar, text='对称拖动', variable=self.symmetric_drag_var).pack(side='left', padx=(8, 0))
        for label, action in [('+', lambda: self._zoom_by(1.2)), ('−', lambda: self._zoom_by(1/1.2)), ('重置视图', self._reset_preview_view)]:
            ttk.Button(bar, text=label, command=action, width=8).pack(side='left', padx=3)
        self.zoom_label = ttk.Label(bar, text='100%')
        self.zoom_label.pack(side='right')
        self.preview_canvas = tk.Canvas(right, bg=PANEL, highlightthickness=0)
        self.preview_canvas.pack(fill='both', expand=True, padx=8, pady=8)
        for event, action in [('<MouseWheel>', self._on_preview_mousewheel), ('<Button-4>', self._on_preview_mousewheel), ('<Button-5>', self._on_preview_mousewheel), ('<ButtonPress-1>', self._on_preview_button_press), ('<B1-Motion>', self._on_preview_drag), ('<ButtonRelease-1>', self._on_preview_button_release)]:
            self.preview_canvas.bind(event, action)
        self.preview_canvas.bind('<Configure>', lambda event: self._redraw_last_preview())
        self.status_label = ttk.Label(outer, text='就绪 · 车型与备份保存在用户目录；导出后由你确认合入正式代码。', foreground=ACCENT)
        self.status_label.pack(fill='x', pady=(8, 0))
        self._on_source_change()

    def _on_source_change(self) -> None:
        source = self.input_source_var.get()
        file_based = source in {"c", "csv", "json"}
        if file_based:
            self.input_entry.configure(state="normal")
        else:
            self.input_entry.configure(state="disabled")
        self.inline_hint_var.set(self._inline_hint(source))
        self._sync_coord_text_from_current_state()

    def _inline_hint(self, source: str) -> str:
        if source == "c_text":
            return "\u5f53\u524d\u4f7f\u7528\u56fa\u5b9aC\u683c\u5f0f + \u6570\u5b57\u53c2\u6570\u7a97\u53e3\u3002\u53ef\u7c98\u8d34\u539f\u59cbC\u4ee3\u7801\u5bfc\u5165\uff0c\u4f46\u7f16\u8f91\u4ec5\u9488\u5bf9\u6570\u503c\u53c2\u6570\u3002"
        if source == "text":
            return "\u624b\u5de5\u6a21\u5f0f\u4e0b\u4e5f\u4f7f\u7528\u8fd9\u4e2a\u6570\u5b57\u53c2\u6570\u7a97\u53e3\u3002"
        return "\u6587\u4ef6\u8f93\u5165\u6a21\u5f0f\u4e0b\uff0c\u6b64\u6587\u672c\u6846\u53ef\u5ffd\u7565\u3002"

    def _template_text(self, source: str) -> str:
        if source == "c_text":
            return DEFAULT_INLINE_C_TEXT
        return (
            "# \u793a\u4f8b:\n"
            "FRONT,2000,500,2600,700\n"
            "FRONT,2200,-300,2800,-500\n"
            "REAR,-900,350,-1300,500\n"
            "REAR,-850,-350,-1200,-520\n"
        )

    def _set_coord_text(self, text: str, *, readonly: bool | None = None) -> None:
        self._template_code_cache = text

    def _sync_coord_text_from_groups(self, groups: dict[str, list[tuple[float, float, float, float]]]) -> None:
        code = _groups_to_c_code(groups, symbol_name=f"GsaPDC_AreaLineCoor_{_c_suffix(self.model_var.get())}_Flash")
        self._set_coord_text(code, readonly=True)

    def _sync_coord_text_from_current_state(self) -> None:
        groups = self._last_groups
        if groups is None:
            try:
                groups = self._collect_groups_from_area_table()
            except Exception:
                groups = parse_groups_from_c_text(DEFAULT_INLINE_C_TEXT)
        self._sync_coord_text_from_groups(groups)

    def _show_fixed_c_template(self) -> None:
        self._sync_coord_text_from_current_state()
        dlg = tk.Toplevel(self)
        dlg.title("固定C模板预览")
        dlg.geometry("860x620")
        txt = tk.Text(dlg, wrap=tk.NONE)
        txt.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        txt.insert("1.0", self._template_code_cache)
        txt.configure(state="disabled")

    def _import_pasted_c_code(self) -> None:
        dlg = tk.Toplevel(self)
        dlg.title("粘贴C代码导入")
        dlg.geometry("900x620")
        ttk.Label(
            dlg,
            text="粘贴原始C代码后导入。工具会只提取分区参数，并重新生成固定模板预览。",
        ).pack(anchor=tk.W, padx=10, pady=(10, 4))
        txt = tk.Text(dlg, wrap=tk.NONE)
        txt.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        def import_code() -> None:
            try:
                raw = txt.get("1.0", tk.END).strip()
                if not raw:
                    raise ValueError("请先粘贴C代码。")
                groups = parse_groups_from_c_text(raw)
                validate_groups(groups)
                self._populate_area_table(groups)
                project = self._build_project_from_ui(groups)
                self._apply_project_to_ui(project)
                self.input_source_var.set("c_text")
                self._on_source_change()
                self.status_label.configure(text="已从粘贴C代码导入分区参数，并转换为固定模板")
                dlg.destroy()
            except Exception as exc:  # noqa: BLE001
                messagebox.showerror("错误", str(exc), parent=dlg)

        bar = ttk.Frame(dlg)
        bar.pack(fill=tk.X, padx=10, pady=(0, 10))
        ttk.Button(bar, text="导入", command=import_code).pack(side=tk.LEFT)

    def _apply_groups_state(
        self,
        groups: dict[str, list[tuple[float, float, float, float]]],
        *,
        set_baseline: bool = False,
        clear_undo: bool = False,
        redraw: bool = True,
    ) -> None:
        copied_groups = _copy_groups(groups)
        self._last_groups = copied_groups
        self._populate_area_table(copied_groups)
        self._sync_coord_text_from_groups(copied_groups)
        if set_baseline:
            self._baseline_groups = _copy_groups(copied_groups)
        if clear_undo:
            self._undo_groups.clear()
        if self._current_project is not None:
            self._current_project.groups = _copy_groups(copied_groups)
        if redraw:
            config = self._last_config or self._build_render_config()
            self._last_config = config
            self._draw_preview(copied_groups, config)

    def _push_undo_groups(self) -> None:
        groups = _copy_optional_groups(self._last_groups)
        if groups is None:
            try:
                groups = self._collect_groups_from_area_table()
            except Exception:
                return
        if not self._undo_groups or self._undo_groups[-1] != groups:
            self._undo_groups.append(groups)

    def _undo_area_change(self) -> None:
        if not self._undo_groups:
            messagebox.showinfo("撤销", "当前没有可撤销的分区修改。")
            return
        groups = self._undo_groups.pop()
        self._apply_groups_state(groups)

    def _restore_baseline_groups(self) -> None:
        if self._baseline_groups is None:
            messagebox.showinfo("恢复当前分区", "当前还没有可恢复的基准分区。")
            return
        self._apply_groups_state(self._baseline_groups, clear_undo=True)

    @staticmethod
    def _fixed_length_point(
        move_x: float,
        move_y: float,
        anchor_x: float,
        anchor_y: float,
        length_mm: float = FIXED_AREA_LINE_LENGTH_MM,
    ) -> tuple[float, float] | None:
        vector_x = move_x - anchor_x
        vector_y = move_y - anchor_y
        distance = math.hypot(vector_x, vector_y)
        if distance < 1e-6:
            return None
        scale = length_mm / distance
        return anchor_x + vector_x * scale, anchor_y + vector_y * scale

    def _populate_area_table(self, groups: dict[str, list[tuple[float, float, float, float]]]) -> None:
        for item_id in self.area_table.get_children():
            self.area_table.delete(item_id)
        for group_name in ("FRONT", "REAR"):
            for idx, (sx, sy, ex, ey) in enumerate(groups.get(group_name, [])):
                self.area_table.insert(
                    "",
                    tk.END,
                    values=(
                        group_name,
                        f"PDC_AREA_LINE_{idx}_{idx + 1}",
                        f"{sx:.3f}",
                        f"{sy:.3f}",
                        f"{ex:.3f}",
                        f"{ey:.3f}",
                    ),
                )

    def _commit_area_editor(self) -> None:
        if self._area_editor is None or self._area_edit_item is None or self._area_edit_column is None:
            return
        value = self._area_editor.get().strip()
        values = list(self.area_table.item(self._area_edit_item, "values"))
        original_values = list(values)
        try:
            column_index = [name for name, _, _ in AREA_TABLE_COLUMNS].index(self._area_edit_column)
        except ValueError:
            column_index = -1
        if column_index >= 0:
            if self._area_edit_column in {"group", "line"}:
                values[column_index] = value
            else:
                values[column_index] = f"{float(value):.3f}" if value else values[column_index]
            self.area_table.item(self._area_edit_item, values=values)
        self._area_editor.destroy()
        self._area_editor = None
        self._area_edit_item = None
        self._area_edit_column = None
        if values != original_values:
            self._push_undo_groups()
            groups = self._collect_groups_from_area_table()
            self._apply_groups_state(groups)

    def _cancel_area_editor(self) -> None:
        if self._area_editor is None:
            return
        self._area_editor.destroy()
        self._area_editor = None
        self._area_edit_item = None
        self._area_edit_column = None

    def _on_area_table_double_click(self, event: tk.Event) -> None:
        region = self.area_table.identify("region", event.x, event.y)
        if region != "cell":
            return
        item_id = self.area_table.identify_row(event.y)
        column_id = self.area_table.identify_column(event.x)
        if not item_id or not column_id:
            return
        try:
            column_index = int(column_id.replace("#", "")) - 1
        except ValueError:
            return
        if column_index < 2 or column_index >= len(AREA_TABLE_COLUMNS):
            return

        self._commit_area_editor()
        column_name = AREA_TABLE_COLUMNS[column_index][0]
        x, y, width, height = self.area_table.bbox(item_id, column_id)
        value = self.area_table.set(item_id, column_name)
        editor = ttk.Entry(self.area_table)
        editor.place(x=x, y=y, width=width, height=height)
        editor.insert(0, value)
        editor.select_range(0, tk.END)
        editor.focus_set()
        editor.bind("<Return>", lambda _e: self._commit_area_editor())
        editor.bind("<FocusOut>", lambda _e: self._commit_area_editor())
        editor.bind("<Escape>", lambda _e: self._cancel_area_editor())
        self._area_editor = editor
        self._area_edit_item = item_id
        self._area_edit_column = column_name

    def _collect_groups_from_area_table(self) -> dict[str, list[tuple[float, float, float, float]]]:
        self._commit_area_editor()
        groups: dict[str, list[tuple[float, float, float, float]]] = {"FRONT": [], "REAR": []}
        for item_id in self.area_table.get_children():
            row = self.area_table.item(item_id, "values")
            if not row:
                continue
            group_name = str(row[0]).strip().upper()
            if group_name not in groups:
                raise ValueError(f"Invalid group in area table: {group_name}")
            groups[group_name].append((float(row[2]), float(row[3]), float(row[4]), float(row[5])))
        validate_groups(groups)
        return groups

    def _refresh_vehicle_library_choices(self) -> None:
        self._vehicle_library_map = {}
        values: list[str] = []
        for path in list_vehicle_library_files():
            try:
                project = load_vehicle_project(path)
            except Exception:
                continue
            label = f"{project.meta.brand} - {project.meta.model}"
            self._vehicle_library_map[label] = path
            values.append(label)
        self._vehicle_library_values = values
        if hasattr(self, "vehicle_combo"):
            self.vehicle_combo["values"] = values
        if self.current_vehicle_var.get() not in values and values:
            self.current_vehicle_var.set(values[0])

    def _populate_probe_table(self, probes: list[ProbeSpec]) -> None:
        for item_id in self.probe_table.get_children():
            self.probe_table.delete(item_id)
        for probe in probes:
            self.probe_table.insert(
                "",
                tk.END,
                values=(
                    probe.normalized_name(),
                    f"{probe.x:.3f}",
                    f"{probe.y:.3f}",
                    f"{probe.yaw:.4f}",
                    f"{probe.computed_yaw_deg():.3f}",
                    f"{probe.height_std:.3f}" if probe.height_std is not None else "",
                    f"{probe.height_low:.3f}" if probe.height_low is not None else "",
                    f"{probe.height_high:.3f}" if probe.height_high is not None else "",
                ),
            )

    def _commit_probe_editor(self) -> None:
        if self._probe_editor is None or self._probe_edit_item is None or self._probe_edit_column is None:
            return
        value = self._probe_editor.get().strip()
        values = list(self.probe_table.item(self._probe_edit_item, "values"))
        column_name = self._probe_edit_column
        try:
            column_index = [name for name, _, _ in PROBE_TABLE_COLUMNS].index(column_name)
        except ValueError:
            column_index = -1
        if column_index >= 0:
            if column_name == "name":
                values[column_index] = _normalize_probe_name(value)
            else:
                values[column_index] = value

            try:
                if column_name == "yaw" and value:
                    yaw = float(value)
                    values[4] = f"{math.degrees(yaw):.3f}"
                    values[3] = f"{yaw:.4f}"
                elif column_name == "yaw_deg" and value:
                    yaw_deg = float(value)
                    values[3] = f"{math.radians(yaw_deg):.4f}"
                    values[4] = f"{yaw_deg:.3f}"
                elif column_name in {"x", "y", "height_std", "height_low", "height_high"} and value:
                    values[column_index] = f"{float(value):.3f}"
            except ValueError:
                pass
            self.probe_table.item(self._probe_edit_item, values=values)
        self._probe_editor.destroy()
        self._probe_editor = None
        self._probe_edit_item = None
        self._probe_edit_column = None

    def _cancel_probe_editor(self) -> None:
        if self._probe_editor is None:
            return
        self._probe_editor.destroy()
        self._probe_editor = None
        self._probe_edit_item = None
        self._probe_edit_column = None

    def _on_probe_table_double_click(self, event: tk.Event) -> None:
        region = self.probe_table.identify("region", event.x, event.y)
        if region != "cell":
            return
        item_id = self.probe_table.identify_row(event.y)
        column_id = self.probe_table.identify_column(event.x)
        if not item_id or not column_id:
            return
        try:
            column_index = int(column_id.replace("#", "")) - 1
        except ValueError:
            return
        if column_index < 0 or column_index >= len(PROBE_TABLE_COLUMNS):
            return

        self._commit_probe_editor()
        column_name = PROBE_TABLE_COLUMNS[column_index][0]
        x, y, width, height = self.probe_table.bbox(item_id, column_id)
        value = self.probe_table.set(item_id, column_name)
        editor = ttk.Entry(self.probe_table)
        editor.place(x=x, y=y, width=width, height=height)
        editor.insert(0, value)
        editor.select_range(0, tk.END)
        editor.focus_set()
        editor.bind("<Return>", lambda _e: self._commit_probe_editor())
        editor.bind("<FocusOut>", lambda _e: self._commit_probe_editor())
        editor.bind("<Escape>", lambda _e: self._cancel_probe_editor())
        self._probe_editor = editor
        self._probe_edit_item = item_id
        self._probe_edit_column = column_name

    def _collect_probe_specs(self) -> list[ProbeSpec]:
        self._commit_probe_editor()
        probes: list[ProbeSpec] = []
        for item_id in self.probe_table.get_children():
            row = self.probe_table.item(item_id, "values")
            if not row:
                continue
            normalized = _normalize_probe_name(str(row[0]))
            if not normalized:
                continue
            probes.append(
                ProbeSpec(
                    name=normalized,
                    x=float(row[1]),
                    y=float(row[2]),
                    yaw=float(row[3]),
                    yaw_deg=float(row[4]),
                    height_std=_optional_float(row[5]) if len(row) > 5 else None,
                    height_low=_optional_float(row[6]) if len(row) > 6 else None,
                    height_high=_optional_float(row[7]) if len(row) > 7 else None,
                )
            )
        if not probes:
            raise ValueError("Probe table is empty.")
        return probes

    def _build_project_from_ui(self, groups: dict[str, list[tuple[float, float, float, float]]] | None = None) -> VehicleProject:
        probes = self._collect_probe_specs()
        if groups is None:
            groups = self._last_groups if self._last_groups is not None else generate_area_lines_from_probes(probes)
        return build_vehicle_project(
            brand=self.brand_var.get().strip() or "UNKNOWN",
            model=self.model_var.get().strip() or "DEFAULT",
            source_excel=self.source_excel_var.get().strip(),
            vehicle_length=float(self.vehicle_vars["vehicle_length"].get().strip()),
            vehicle_width=float(self.vehicle_vars["vehicle_width"].get().strip()),
            wheelbase=float(self.vehicle_vars["wheelbase"].get().strip()),
            front_overhang=float(self.vehicle_vars["front_overhang"].get().strip()),
            rear_overhang=float(self.vehicle_vars["rear_overhang"].get().strip()),
            probes=probes,
            groups=groups,
        )

    def _apply_project_to_ui(self, project: VehicleProject, redraw: bool = True) -> None:
        self.brand_var.set(project.meta.brand)
        self.model_var.set(project.meta.model)
        self.source_excel_var.set(project.meta.source_excel)
        self.vehicle_vars["vehicle_length"].set(str(project.config.vehicle_length))
        self.vehicle_vars["vehicle_width"].set(str(project.config.vehicle_width))
        self.vehicle_vars["wheelbase"].set(str(project.config.wheelbase))
        self.vehicle_vars["front_overhang"].set(str(project.config.front_overhang))
        self.vehicle_vars["rear_overhang"].set(str(project.config.rear_overhang))
        self._project_probes = _copy_probe_specs(project.probes)
        self._current_project = project
        self._populate_probe_table(project.probes)
        self._last_config = project.config
        self._apply_groups_state(project.groups, set_baseline=True, clear_undo=True, redraw=redraw)

    def _new_vehicle(self) -> None:
        self._current_project_path = None
        self._current_project = build_vehicle_project(
            brand="UNKNOWN",
            model="NEW_MODEL",
            source_excel="",
            vehicle_length=DEFAULT_VEHICLE["vehicle_length"],
            vehicle_width=DEFAULT_VEHICLE["vehicle_width"],
            wheelbase=DEFAULT_VEHICLE["wheelbase"],
            front_overhang=DEFAULT_VEHICLE["front_overhang"],
            rear_overhang=DEFAULT_VEHICLE["rear_overhang"],
            probes=default_probe_specs(),
            groups=parse_groups_from_c_text(DEFAULT_INLINE_C_TEXT),
        )
        self._apply_project_to_ui(self._current_project)
        self.status_label.configure(text="已新建车型草稿")

    def _save_vehicle(self) -> None:
        project = self._build_project_from_ui()
        save_path = self._current_project_path
        save_path = save_vehicle_project(project, save_path)
        backup_path = create_vehicle_backup(project)
        self._current_project_path = save_path
        self._current_project = project
        label = f"{project.meta.brand} - {project.meta.model}"
        self.current_vehicle_var.set(label)
        self._refresh_vehicle_library_choices()
        self._baseline_groups = _copy_groups(project.groups)
        self._undo_groups.clear()
        self.status_label.configure(text=f"已保存车型，备份: {backup_path.name}")

    def _save_vehicle_as(self) -> None:
        brand = simpledialog.askstring("另存为", "输入车厂名称：", initialvalue=self.brand_var.get(), parent=self)
        if brand is None:
            return
        model = simpledialog.askstring("另存为", "输入车型名称：", initialvalue=self.model_var.get(), parent=self)
        if model is None:
            return
        self.brand_var.set(brand.strip() or "UNKNOWN")
        self.model_var.set(model.strip() or "DEFAULT")
        self._current_project_path = None
        self._save_vehicle()

    def _load_selected_vehicle(self) -> None:
        label = self.current_vehicle_var.get().strip()
        path = self._vehicle_library_map.get(label)
        if path is None:
            messagebox.showwarning("提示", "请选择已保存车型。")
            return
        project = load_vehicle_project(path)
        self._current_project_path = path
        self._apply_project_to_ui(project)
        self.status_label.configure(text=f"已载入车型: {label}")

    def _restore_vehicle_backup(self) -> None:
        brand = self.brand_var.get().strip() or "UNKNOWN"
        model = self.model_var.get().strip() or "DEFAULT"
        slug = vehicle_slug(VehicleMeta(brand=brand, model=model))
        backups = list_vehicle_backups(slug)
        if not backups:
            messagebox.showwarning("提示", "当前车型没有备份。")
            return

        dlg = tk.Toplevel(self)
        dlg.title("恢复备份")
        dlg.geometry("520x320")
        ttk.Label(dlg, text="选择要恢复的备份：").pack(anchor=tk.W, padx=10, pady=(10, 4))
        listbox = tk.Listbox(dlg)
        listbox.pack(fill=tk.BOTH, expand=True, padx=10, pady=6)
        for item in backups:
            listbox.insert(tk.END, item.name)
        listbox.selection_set(0)

        def restore_selected() -> None:
            selection = listbox.curselection()
            if not selection:
                return
            path = backups[selection[0]]
            project = load_vehicle_project(path)
            self._current_project_path = None
            self._apply_project_to_ui(project)
            self.status_label.configure(text=f"已恢复备份: {path.name}")
            dlg.destroy()

        ttk.Button(dlg, text="恢复", command=restore_selected).pack(pady=(0, 10))

    def _auto_generate_from_probes(self) -> None:
        try:
            project = self._build_project_from_ui(generate_area_lines_from_probes(self._collect_probe_specs()))
            self._apply_project_to_ui(project)
            self.status_label.configure(text="已根据探头参数自动生成分区参数")
        except Exception as exc:  # noqa: BLE001
            self.status_label.configure(text=f"失败: {exc}")
            messagebox.showerror("错误", str(exc))

    def _browse_input(self) -> None:
        source = self.input_source_var.get()
        if source == "c":
            path = filedialog.askopenfilename(filetypes=[("C\u6587\u4ef6", "*.c"), ("\u6240\u6709\u6587\u4ef6", "*.*")])
        elif source == "csv":
            path = filedialog.askopenfilename(filetypes=[("CSV\u6587\u4ef6", "*.csv"), ("\u6240\u6709\u6587\u4ef6", "*.*")])
        else:
            path = filedialog.askopenfilename(filetypes=[("JSON\u6587\u4ef6", "*.json"), ("\u6240\u6709\u6587\u4ef6", "*.*")])

        if path:
            self.input_path_var.set(path)

    def _browse_output(self) -> None:
        path = filedialog.asksaveasfilename(
            defaultextension=".svg",
            filetypes=[("SVG\u6587\u4ef6", "*.svg"), ("\u6240\u6709\u6587\u4ef6", "*.*")],
            initialfile="pdc_area_visualization.svg",
        )
        if path:
            self.output_path_var.set(path)

    def _import_probe_from_excel(self) -> None:
        try:
            default_excel = next(Path.cwd().glob("*\u63a2\u5934\u5b89\u88c5\u53c2\u6570*\u6c47\u603b\u8868*.xlsx"), None)
            selected = filedialog.askopenfilename(
                title="\u9009\u62e9\u6e90Excel\u6216\u6c47\u603bExcel",
                initialdir=str(Path.cwd()),
                initialfile=default_excel.name if default_excel else "",
                filetypes=[("Excel\u6587\u4ef6", "*.xlsx"), ("\u6240\u6709\u6587\u4ef6", "*.*")],
            )
            if not selected:
                return
            project = load_vehicle_project_from_excel(Path(selected))
            self._current_project_path = None
            self._apply_project_to_ui(project)
            self.status_label.configure(text="\u5df2\u5bfc\u5165Excel\u63a2\u5934/\u8f66\u8f86/\u5206\u533a\u53c2\u6570")
            messagebox.showinfo("\u6210\u529f", "Excel\u5bfc\u5165\u5b8c\u6210\uff0c\u53ef\u76f4\u63a5\u9884\u89c8\u3001\u7f16\u8f91\u6216\u5bfc\u51fa\u3002")
        except Exception as exc:  # noqa: BLE001
            self.status_label.configure(text=f"\u5931\u8d25: {exc}")
            messagebox.showerror("\u9519\u8bef", str(exc))

    def _load_background_image(self) -> None:
        path = filedialog.askopenfilename(
            title="\u9009\u62e9\u80cc\u666f\u56fe\u50cf",
            filetypes=[("PNG\u56fe\u50cf", "*.png"), ("GIF\u56fe\u50cf", "*.gif"), ("\u6240\u6709\u6587\u4ef6", "*.*")],
        )
        if not path:
            return
        try:
            self._bg_photo = tk.PhotoImage(file=path)
            self.bg_image_path_var.set(path)
            self._redraw_last_preview()
            self.status_label.configure(text="\u80cc\u666f\u56fe\u52a0\u8f7d\u6210\u529f")
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("\u9519\u8bef", f"\u80cc\u666f\u56fe\u52a0\u8f7d\u5931\u8d25: {exc}")

    def _export_c_code(self) -> None:
        if self._last_groups is None:
            messagebox.showwarning("\u63d0\u793a", "\u8bf7\u5148\u751f\u6210\u4e00\u6b21\u9884\u89c8\u3002")
            return
        code = _groups_to_c_code(self._last_groups, symbol_name=f"GsaPDC_AreaLineCoor_{_c_suffix(self.model_var.get())}_Flash")

        dlg = tk.Toplevel(self)
        dlg.title("\u5bfc\u51faC\u4ee3\u7801")
        dlg.geometry("860x620")
        txt = tk.Text(dlg, wrap=tk.NONE)
        txt.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        txt.insert("1.0", code)

        bar = ttk.Frame(dlg)
        bar.pack(fill=tk.X, padx=10, pady=(0, 10))

        def copy_all() -> None:
            self.clipboard_clear()
            self.clipboard_append(code)
            self.status_label.configure(text="\u5df2\u590d\u5236C\u4ee3\u7801\u5230\u526a\u8d34\u677f")

        def apply_to_inline() -> None:
            self.input_source_var.set("c_text")
            self._on_source_change()
            groups = parse_groups_from_c_text(code)
            self._populate_area_table(groups)
            self._sync_coord_text_from_groups(groups)
            self.status_label.configure(text="\u5df2\u5199\u56de\u5206\u533a\u53c2\u6570\u6570\u5b57\u7a97\u53e3")

        def save_to_file() -> None:
            output = filedialog.asksaveasfilename(
                title="\u4fdd\u5b58\u5206\u533aC\u4ee3\u7801",
                defaultextension=".c",
                initialfile=f"GsaPDC_AreaLineCoor_{_c_suffix(self.model_var.get())}_Flash.c",
                filetypes=[("C\u6587\u4ef6", "*.c"), ("\u6240\u6709\u6587\u4ef6", "*.*")],
            )
            if not output:
                return
            try:
                write_export(output, code, self.protected_repo())
            except (OSError, ValueError) as exc:
                messagebox.showerror('导出失败', str(exc), parent=dlg)
                return
            self.status_label.configure(text="\u5206\u533aC\u4ee3\u7801\u5df2\u4fdd\u5b58")

        ttk.Button(bar, text="\u590d\u5236\u5168\u90e8", command=copy_all).pack(side=tk.LEFT)
        ttk.Button(bar, text="\u5199\u56de\u6570\u5b57\u53c2\u6570\u8868", command=apply_to_inline).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(bar, text="\u4fdd\u5b58\u5230\u6587\u4ef6", command=save_to_file).pack(side=tk.LEFT, padx=(8, 0))

    def _export_full_c_file(self) -> None:
        try:
            project = self._build_project_from_ui()
            code = generate_full_c_code(project)
            default_name = f"PDC_SnsCarParaCfg_{_c_suffix(project.meta.model)}.c"
            output = filedialog.asksaveasfilename(
                title="\u5bfc\u51fa\u5b8c\u6574C\u6587\u4ef6",
                defaultextension=".c",
                initialfile=default_name,
                filetypes=[("C\u6587\u4ef6", "*.c"), ("\u6240\u6709\u6587\u4ef6", "*.*")],
            )
            if not output:
                return
            write_export(output, code, self.protected_repo())
            self.status_label.configure(text="\u5b8c\u6574C\u6587\u4ef6\u5df2\u5bfc\u51fa")
        except Exception as exc:  # noqa: BLE001
            self.status_label.configure(text=f"\u5931\u8d25: {exc}")
            messagebox.showerror("\u9519\u8bef", str(exc))

    def _export_upper_excel(self) -> None:
        try:
            project = self._build_project_from_ui()
            default_name = f"{project.meta.brand}_{project.meta.model}\u63a2\u5934\u5b89\u88c5\u53c2\u6570\u6c47\u603b\u8868(\u4e0a\u4f4d\u673a\u4f7f\u7528)_{dt.datetime.now().strftime('%Y_%m_%d')}.xlsx"
            output = filedialog.asksaveasfilename(
                title="\u5bfc\u51fa\u4e0a\u4f4d\u673aExcel",
                defaultextension=".xlsx",
                initialfile=default_name,
                filetypes=[("Excel\u6587\u4ef6", "*.xlsx"), ("\u6240\u6709\u6587\u4ef6", "*.*")],
            )
            if not output:
                return
            export_upper_computer_excel(project, check_export_path(output, self.protected_repo()))
            self.status_label.configure(text="\u4e0a\u4f4d\u673aExcel\u5df2\u5bfc\u51fa")
        except Exception as exc:  # noqa: BLE001
            self.status_label.configure(text=f"\u5931\u8d25: {exc}")
            messagebox.showerror("\u9519\u8bef", str(exc))

    def _screen_to_world(self, sx: float, sy: float) -> tuple[float, float] | None:
        if self._preview_transform is None:
            return None
        t = self._preview_transform
        zoom = t["zoom"]
        cx = t["canvas_cx"]
        cy = t["canvas_cy"]
        pan_x = t["pan_x"]
        pan_y = t["pan_y"]
        base_px = cx + (sx - pan_x - cx) / zoom
        base_py = cy + (sy - pan_y - cy) / zoom

        scale = t["scale"]
        offset_x = t["offset_x"]
        offset_y = t["offset_y"]
        world_max_x = t["world_max_x"]
        world_max_y = t["world_max_y"]
        wx = world_max_x - (base_py - offset_y) / scale
        wy = world_max_y - (base_px - offset_x) / scale
        return wx, wy

    @staticmethod
    def _point_to_segment_distance(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
        vx = bx - ax
        vy = by - ay
        denom = vx * vx + vy * vy
        if denom <= 1e-9:
            return math.hypot(px - ax, py - ay)
        t = ((px - ax) * vx + (py - ay) * vy) / denom
        t = max(0.0, min(1.0, t))
        qx = ax + t * vx
        qy = ay + t * vy
        return math.hypot(px - qx, py - qy)

    def _on_preview_button_press(self, event: tk.Event) -> None:
        if not self.edit_mode_var.get() or self._last_groups is None:
            return

        hit_radius = 12.0
        nearest: tuple[float, dict[str, object]] | None = None
        for group_name, line_index, p0, p1 in self._line_screen_cache:
            d0 = math.hypot(event.x - p0[0], event.y - p0[1])
            if d0 <= hit_radius and (nearest is None or d0 < nearest[0]):
                nearest = (d0, {"type": "handle", "group": group_name, "index": line_index, "which": "start"})
            d1 = math.hypot(event.x - p1[0], event.y - p1[1])
            if d1 <= hit_radius and (nearest is None or d1 < nearest[0]):
                nearest = (d1, {"type": "handle", "group": group_name, "index": line_index, "which": "end"})

        if nearest is not None:
            self._drag_target = nearest[1]
            self._drag_snapshot_taken = False
            return

        seg_threshold = 8.0
        nearest_handle: tuple[float, dict[str, object]] | None = None
        for group_name, line_index, p0, p1 in self._line_screen_cache:
            d = self._point_to_segment_distance(event.x, event.y, p0[0], p0[1], p1[0], p1[1])
            if d > seg_threshold:
                continue

            d0 = math.hypot(event.x - p0[0], event.y - p0[1])
            d1 = math.hypot(event.x - p1[0], event.y - p1[1])
            if d0 <= d1:
                candidate = (d0, {"type": "handle", "group": group_name, "index": line_index, "which": "start"})
            else:
                candidate = (d1, {"type": "handle", "group": group_name, "index": line_index, "which": "end"})

            if nearest_handle is None or candidate[0] < nearest_handle[0]:
                nearest_handle = candidate

        self._drag_target = nearest_handle[1] if nearest_handle is not None else None
        self._drag_snapshot_taken = False

    @staticmethod
    def _symmetric_index(index: int, group_size: int) -> int | None:
        """返回对称线的 index；中心线（index == group_size // 2）返回 None。"""
        mid = group_size // 2
        if index == mid:
            return None
        return group_size - 1 - index

    def _apply_symmetric(self, groups: dict[str, list[tuple[float, float, float, float]]], group_name: str, index: int) -> None:
        """把 group_name[index] 的改动镜像到对称线（Y 轴取反）。"""
        lines = groups.get(group_name, [])
        sym = self._symmetric_index(index, len(lines))
        if sym is None or sym < 0 or sym >= len(lines):
            return
        sx, sy, ex, ey = lines[index]
        lines[sym] = (sx, -sy, ex, -ey)

    def _on_preview_drag(self, event: tk.Event) -> None:
        if not self.edit_mode_var.get() or self._last_groups is None or self._drag_target is None:
            return
        target = self._drag_target
        group_name = str(target["group"])
        index = int(target["index"])
        lines = self._last_groups.get(group_name, [])
        if index < 0 or index >= len(lines):
            return

        current_line = lines[index]
        if target["type"] == "handle":
            world = self._screen_to_world(float(event.x), float(event.y))
            if world is None:
                return
            wx, wy = world
            sx, sy, ex, ey = current_line
            if not self._drag_snapshot_taken:
                self._push_undo_groups()
                self._drag_snapshot_taken = True
            if target["which"] == "start":
                fixed_point = self._fixed_length_point(wx, wy, ex, ey)
                if fixed_point is None:
                    return
                new_sx, new_sy = fixed_point
                lines[index] = (new_sx, new_sy, ex, ey)
            else:
                fixed_point = self._fixed_length_point(wx, wy, sx, sy)
                if fixed_point is None:
                    return
                new_ex, new_ey = fixed_point
                lines[index] = (sx, sy, new_ex, new_ey)
            if self.symmetric_drag_var.get():
                self._apply_symmetric(self._last_groups, group_name, index)
        self._apply_groups_state(self._last_groups)

    def _on_preview_button_release(self, _event: tk.Event) -> None:
        self._drag_target = None
        self._drag_snapshot_taken = False

    def _build_render_config(self) -> RenderConfig:
        probes = self._collect_probe_specs()
        return probe_specs_to_render_config(
            probes,
            vehicle_length=float(self.vehicle_vars["vehicle_length"].get().strip()),
            vehicle_width=float(self.vehicle_vars["vehicle_width"].get().strip()),
            wheelbase=float(self.vehicle_vars["wheelbase"].get().strip()),
            front_overhang=float(self.vehicle_vars["front_overhang"].get().strip()),
            rear_overhang=float(self.vehicle_vars["rear_overhang"].get().strip()),
        )

    def _draw_preview(self, groups: dict[str, list[tuple[float, float, float, float]]], config: RenderConfig) -> None:
        self.preview_canvas.update_idletasks()
        canvas_w = max(self.preview_canvas.winfo_width(), 100)
        canvas_h = max(self.preview_canvas.winfo_height(), 100)
        margin = 26.0
        draw_w = max(canvas_w - margin * 2.0, 20.0)
        draw_h = max(canvas_h - margin * 2.0, 20.0)

        coords = groups["FRONT"] + groups["REAR"]
        all_x = [v for line in coords for v in (line[0], line[2])]
        all_y = [v for line in coords for v in (line[1], line[3])]

        world_min_x = min(all_x) - 700.0
        world_max_x = max(all_x) + 700.0
        world_min_y = min(all_y) - 700.0
        world_max_y = max(all_y) + 700.0

        preview_width = world_max_y - world_min_y
        preview_height = world_max_x - world_min_x
        scale_x = draw_w / preview_width
        scale_y = draw_h / preview_height
        scale = min(scale_x, scale_y)
        used_width = preview_width * scale
        used_height = preview_height * scale
        offset_x = margin + (draw_w - used_width) / 2.0
        offset_y = margin + (draw_h - used_height) / 2.0

        def map_point(x: float, y: float) -> tuple[float, float]:
            px = offset_x + (world_max_y - y) * scale
            py = offset_y + (world_max_x - x) * scale
            return px, py

        zoom = max(self.preview_zoom, 0.2)
        center_x = canvas_w / 2.0
        center_y = canvas_h / 2.0

        def map_zoomed(x: float, y: float) -> tuple[float, float]:
            px, py = map_point(x, y)
            px = center_x + (px - center_x) * zoom + self.preview_pan_x
            py = center_y + (py - center_y) * zoom + self.preview_pan_y
            return px, py

        self._preview_transform = {
            "scale": scale,
            "offset_x": offset_x,
            "offset_y": offset_y,
            "world_max_x": world_max_x,
            "world_max_y": world_max_y,
            "canvas_cx": center_x,
            "canvas_cy": center_y,
            "zoom": zoom,
            "pan_x": self.preview_pan_x,
            "pan_y": self.preview_pan_y,
        }

        self.preview_canvas.delete("all")
        self.preview_canvas.create_rectangle(0, 0, canvas_w, canvas_h, fill=PANEL, outline="")

        if self._bg_photo is not None:
            self.preview_canvas.create_image(canvas_w / 2.0, canvas_h / 2.0, image=self._bg_photo)
            self.preview_canvas.create_rectangle(0, 0, canvas_w, canvas_h, fill=PANEL, outline="", stipple="gray50")

        p0x, p0y = map_zoomed(world_max_x, world_max_y)
        p1x, p1y = map_zoomed(world_min_x, world_min_y)
        self.preview_canvas.create_rectangle(p0x, p0y, p1x, p1y, outline=EDGE, width=1)

        grid_step = 500.0
        gx_start = math.floor(world_min_x / grid_step) * grid_step
        gx_end = math.ceil(world_max_x / grid_step) * grid_step
        gy_start = math.floor(world_min_y / grid_step) * grid_step
        gy_end = math.ceil(world_max_y / grid_step) * grid_step

        gx = gx_start
        while gx <= gx_end + 1e-6:
            x1, y1 = map_zoomed(gx, world_min_y)
            x2, y2 = map_zoomed(gx, world_max_y)
            self.preview_canvas.create_line(x1, y1, x2, y2, fill=GRID, width=1)
            gx += grid_step

        gy = gy_start
        while gy <= gy_end + 1e-6:
            x1, y1 = map_zoomed(world_min_x, gy)
            x2, y2 = map_zoomed(world_max_x, gy)
            self.preview_canvas.create_line(x1, y1, x2, y2, fill=GRID, width=1)
            gy += grid_step

        if world_min_x <= 0.0 <= world_max_x and world_min_y <= 0.0 <= world_max_y:
            ox, oy = map_zoomed(0.0, 0.0)
            self.preview_canvas.create_line(ox - 16, oy, ox + 16, oy, fill=MUTED, width=1)
            self.preview_canvas.create_line(ox, oy - 16, ox, oy + 16, fill=MUTED, width=1)

        self._line_screen_cache = []

        for index, (sx, sy, ex, ey) in enumerate(coords):
            psx, psy = map_zoomed(sx, sy)
            pex, pey = map_zoomed(ex, ey)
            self._line_screen_cache.append(("FRONT" if index < len(groups.get("FRONT", [])) else "REAR", index if index < len(groups.get("FRONT", [])) else index - len(groups.get("FRONT", [])), (psx, psy), (pex, pey)))
            is_center_line = index in (2, 7)
            line_w = (3.2 if is_center_line else max(1.6, 2.0 * scale / 140.0)) * zoom
            self.preview_canvas.create_line(psx, psy, pex, pey, fill=SUCCESS, width=line_w)
            r0 = (5.4 if is_center_line else 4.8) * zoom
            r1 = (6.2 if is_center_line else 5.6) * zoom
            self.preview_canvas.create_oval(psx - r0, psy - r0, psx + r0, psy + r0, fill=SUCCESS, outline="")
            self.preview_canvas.create_oval(pex - r1, pey - r1, pex + r1, pey + r1, fill=SUCCESS, outline="")

            if self.edit_mode_var.get():
                hs = max(3.0, 4.2 * zoom)
                self.preview_canvas.create_oval(psx - hs, psy - hs, psx + hs, psy + hs, outline=DANGER, width=max(1.0, 1.3 * zoom))
                self.preview_canvas.create_oval(pex - hs, pey - hs, pex + hs, pey + hs, outline=DANGER, width=max(1.0, 1.3 * zoom))

        for group_name in ("FRONT", "REAR"):
            lines = groups.get(group_name, [])
            if len(lines) < 2:
                continue

            end_points_world = [(line[2], line[3]) for line in lines]

            labels = _group_zone_labels(group_name)
            for idx, label in enumerate(labels):
                if idx + 1 >= len(end_points_world):
                    break
                p1 = end_points_world[idx]
                p2 = end_points_world[idx + 1]
                pc = _arc_control_point(p1, p2)
                spx, spy = map_zoomed(p1[0], p1[1])
                cpx, cpy = map_zoomed(pc[0], pc[1])
                epx, epy = map_zoomed(p2[0], p2[1])
                self.preview_canvas.create_line(
                    spx,
                    spy,
                    cpx,
                    cpy,
                    epx,
                    epy,
                    smooth=True,
                    splinesteps=20,
                    fill=ACCENT,
                    width=max(1.2, 2.2 * zoom),
                )

                label_world = _quadratic_midpoint(p1, pc, p2)
                px, py = map_zoomed(label_world[0], label_world[1])
                self.preview_canvas.create_text(
                    px,
                    py,
                    text=label,
                    fill=DANGER,
                    font=("Microsoft YaHei UI", max(9, int(13 * zoom)), "bold"),
                )

        front_x, rear_x, half_w = _compute_synced_vehicle_outline(config)
        corner_r = 250.0
        car_outline_world = [
            (rear_x + corner_r, half_w),
            (front_x - corner_r, half_w),
            (front_x, half_w - corner_r),
            (front_x, -half_w + corner_r),
            (front_x - corner_r, -half_w),
            (rear_x + corner_r, -half_w),
            (rear_x, -half_w + corner_r),
            (rear_x, half_w - corner_r),
            (rear_x + corner_r, half_w),
        ]
        car_pts: list[float] = []
        for x, y in car_outline_world:
            px, py = map_zoomed(x, y)
            car_pts.extend([px, py])
        self.preview_canvas.create_line(*car_pts, fill=WARNING, width=max(1.0, 4 * zoom))

        for probe in config.probes:
            p0x, p0y = map_zoomed(probe.x, probe.y)
            tip_x = probe.x + 180.0 * math.cos(probe.yaw)
            tip_y = probe.y + 180.0 * math.sin(probe.yaw)
            p1x, p1y = map_zoomed(tip_x, tip_y)
            pr = max(1.5, 3.5 * zoom)
            self.preview_canvas.create_oval(p0x - pr, p0y - pr, p0x + pr, p0y + pr, fill=SUCCESS, outline="")
            self.preview_canvas.create_line(p0x, p0y, p1x, p1y, fill=WARNING, width=max(1.0, zoom))

        self.preview_canvas.create_text(
            margin + 8,
            margin + 8,
            anchor="nw",
            fill=FG,
            font=("Microsoft YaHei UI", 10, "bold"),
            text="PDC Boundary Lines",
        )

        self.zoom_label.configure(text=f"{int(zoom * 100)}%")

    def _zoom_by(self, ratio: float, focus_x: float | None = None, focus_y: float | None = None) -> None:
        old_zoom = self.preview_zoom
        new_zoom = max(0.2, min(8.0, old_zoom * ratio))
        if abs(new_zoom - old_zoom) < 1e-9:
            return

        self.preview_canvas.update_idletasks()
        cx = self.preview_canvas.winfo_width() / 2.0
        cy = self.preview_canvas.winfo_height() / 2.0
        fx = cx if focus_x is None else focus_x
        fy = cy if focus_y is None else focus_y

        # Keep the mouse focus point stable when zooming.
        scale_ratio = new_zoom / old_zoom
        self.preview_pan_x = fx - cx - scale_ratio * (fx - cx - self.preview_pan_x)
        self.preview_pan_y = fy - cy - scale_ratio * (fy - cy - self.preview_pan_y)
        self.preview_zoom = new_zoom
        self._redraw_last_preview()

    def _reset_preview_view(self) -> None:
        self.preview_zoom = 1.0
        self.preview_pan_x = 0.0
        self.preview_pan_y = 0.0
        self._redraw_last_preview()

    def _redraw_last_preview(self) -> None:
        if self._last_groups is not None and self._last_config is not None:
            self._draw_preview(self._last_groups, self._last_config)

    def _on_preview_mousewheel(self, event: tk.Event) -> None:
        if hasattr(event, "delta") and event.delta != 0:
            ratio = 1.12 if event.delta > 0 else 1 / 1.12
        elif getattr(event, "num", 0) == 4:
            ratio = 1.12
        elif getattr(event, "num", 0) == 5:
            ratio = 1 / 1.12
        else:
            return
        self._zoom_by(ratio, float(event.x), float(event.y))

    def _generate(self) -> None:
        try:
            source = self.input_source_var.get()
            input_path = Path(self.input_path_var.get()) if self.input_path_var.get().strip() else None
            if source in {"c_text", "text"}:
                groups = self._collect_groups_from_area_table()
            else:
                inline_text = ""
                groups = load_groups(source, input_path, inline_text)
            cfg = self._build_render_config()
            self._last_groups = _copy_groups(groups)
            self._last_config = cfg
            self._project_probes = self._collect_probe_specs()
            self._current_project = build_vehicle_project(
                brand=self.brand_var.get().strip() or "UNKNOWN",
                model=self.model_var.get().strip() or "DEFAULT",
                source_excel=self.source_excel_var.get().strip(),
                vehicle_length=cfg.vehicle_length,
                vehicle_width=cfg.vehicle_width,
                wheelbase=cfg.wheelbase,
                front_overhang=cfg.front_overhang,
                rear_overhang=cfg.rear_overhang,
                probes=self._project_probes,
                groups=self._last_groups,
            )
            self._populate_area_table(self._last_groups)
            self._sync_coord_text_from_groups(self._last_groups)
            self._draw_preview(self._last_groups, cfg)

            if self.save_svg_var.get():
                if not self.output_path_var.get().strip():
                    raise ValueError("请选择 SVG 输出文件。")
                output = check_export_path(self.output_path_var.get().strip(), self.protected_repo())
                width = int(self.width_var.get().strip())
                height = int(self.height_var.get().strip())
                render_svg(self._last_groups, output, cfg, width=width, height=height)
                self.status_label.configure(text=f"\u5df2\u9884\u89c8\u5e76\u4fdd\u5b58: {output}")
                messagebox.showinfo("\u6210\u529f", f"\u5df2\u5728\u4e0a\u4f4d\u673a\u663e\u793a\uff0c\u5e76\u5df2\u4fdd\u5b58SVG:\n{output}")
            else:
                self.status_label.configure(text="\u5df2\u5728\u4e0a\u4f4d\u673a\u9884\u89c8")
        except Exception as exc:  # noqa: BLE001
            self.status_label.configure(text=f"\u5931\u8d25: {exc}")
            messagebox.showerror("\u9519\u8bef", str(exc))


def run_cli(args: argparse.Namespace) -> None:
    inline_text = args.inline_text or DEFAULT_INLINE_C_TEXT
    input_path = args.input
    if args.input_source in {"c_text", "text"}:
        if args.text_file and args.text_file.exists():
            inline_text = args.text_file.read_text(encoding="utf-8")
        elif not inline_text.strip():
            raise ValueError("c_text/text source requires --text-file or --inline-text")

    if args.input_source in {"c", "csv", "json"} and input_path is None:
        if args.input_source == "c":
            for candidate in Path.cwd().glob("*.c"):
                text = candidate.read_text(encoding="utf-8", errors="ignore")
                if "PDC_SNS_GROUP_FRONT" in text and "PDC_SNS_GROUP_REAR" in text:
                    input_path = candidate
                    break
        if input_path is None:
            raise ValueError("Please provide --input for selected input source.")

    groups = load_groups(args.input_source, input_path, inline_text)
    config = default_render_config()
    render_svg(groups, args.output, config, width=args.width, height=args.height)
    print(f"Saved visualization to: {args.output}")


def main() -> None:
    args = parse_args()
    if args.gui or len(sys.argv) == 1:
        root = tk.Tk()
        root.title('Zone 区域编辑')
        root.geometry('1400x860')
        ZoneEditor(root).pack(fill='both', expand=True)
        root.mainloop()
    else:
        run_cli(args)


if __name__ == "__main__":
    main()
