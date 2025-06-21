
# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: analysis/probe_distances.py
from __future__ import annotations

import argparse
import csv
import html
import math
import re
import sys
import queue
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterable

import tkinter as tk
import tkinter.font as tkfont
from tkinter import filedialog, messagebox, ttk
from ui_theme import (BG, PANEL, PANEL_ALT, FG, MUTED, EDGE, GRID, ACCENT,
                      ACCENT_HOVER, SELECT_BG, DANGER, SUCCESS)


MAX_PLOT_DISTANCE_CM = 150.0
DATE_PREFIX = "date "
MESSAGE_RE = re.compile(r"^BO_\s+(\d+)\s+([A-Za-z0-9_]+)\s*:\s+(\d+)\s+([A-Za-z0-9_]+)")
SIGNAL_RE = re.compile(
    r'^\s*SG_\s+([A-Za-z0-9_]+)\s*:\s*(\d+)\|(\d+)@([01])([+-])\s+\(([^,]+),([^)]+)\)\s+\[([^\]]+)\]\s+"([^"]*)"'
)
PROBE_DISPLAY_ORDER = [
    "FLS",
    "FL",
    "FML",
    "FMR",
    "FR",
    "FRS",
    "RLS",
    "RL",
    "RML",
    "RMR",
    "RR",
    "RRS",
]

DISTANCE_SOURCE_INTERNAL = "internal"
DISTANCE_SOURCE_DECE = "dece"
DISTANCE_SOURCE_ECHO = "echo"
# 历史键位保留，避免既有脚本或导出配置因未知键直接抛错；该源已由 DECE 取代且不可用。
DISTANCE_SOURCE_EXTERNAL = "external"

# 12 个原始回波报文各自只上报本探头数据，报文名与探头名的对应关系显式列出，不做字符串猜测。
ECHO_MESSAGE_SENSORS = {
    "FLS_EchoData": "FLS",
    "FL_EchoData": "FL",
    "FML_EchoData": "FML",
    "FMR_EchoData": "FMR",
    "FR_EchoData": "FR",
    "FRS_EchoData": "FRS",
    "RLS_EchoData": "RLS",
    "RL_EchoData": "RL",
    "RML_EchoData": "RML",
    "RMR_EchoData": "RMR",
    "RR_EchoData": "RR",
    "RRS_EchoData": "RRS",
}


@dataclass(frozen=True)
class DistanceSourceConfig:
    """一个距离来源的取数口径。同一时间只解析其中一种，不混合输出。"""

    key: str
    label: str
    short_label: str
    message_names: tuple[str, ...]
    signal_prefix: str
    signal_suffix: str
    output_tag: str
    available: bool = True
    signal_override: str = ""
    sensor_from_message: dict = field(default_factory=dict, hash=False, compare=False)
    scale_to_cm: float = 1.0
    unit_note: str = ""
    scope_note: str = ""


DISTANCE_SOURCE_CONFIGS = {
    DISTANCE_SOURCE_INTERNAL: DistanceSourceConfig(
        key=DISTANCE_SOURCE_INTERNAL,
        label="PDC/SDW 报文距离",
        short_label="PDC/SDW 报文",
        message_names=("PDC_App_Sig",),
        signal_prefix="PDC_",
        signal_suffix="_Dis",
        output_tag="internal",
        unit_note="cm",
        scope_note="PDC_App_Sig混合报文参考：前后8路PDC；FLS/FRS/RLS/RRS为SDW。PDC_是历史报文名，12路不可合并作PDC统计；511无效",
    ),
    DISTANCE_SOURCE_DECE: DistanceSourceConfig(
        key=DISTANCE_SOURCE_DECE,
        label="DECE 输出距离",
        short_label="DECE 输出",
        message_names=("DC_CE_Front", "DC_CE_Rear"),
        signal_prefix="",
        signal_suffix="_RxObj1_Dis",
        output_tag="dece",
        unit_note="cm",
        scope_note="DC_CE_Front / DC_CE_Rear 的 <探头>_RxObj1_Dis（主目标）；10bit，1023 表示超出量程或无目标",
    ),
    DISTANCE_SOURCE_ECHO: DistanceSourceConfig(
        key=DISTANCE_SOURCE_ECHO,
        label="原始回波距离",
        short_label="原始回波",
        message_names=tuple(ECHO_MESSAGE_SENSORS),
        signal_prefix="",
        signal_suffix="",
        output_tag="echo",
        signal_override="Master_Distance_0",
        sensor_from_message=ECHO_MESSAGE_SENSORS,
        scale_to_cm=0.1,
        unit_note="cm（原始 0.1cm）",
        scope_note="<探头>_EchoData 的 Master_Distance_0（第 1 回波）；65535 表示无回波。该报文为低频上报，曲线会呈阶梯",
    ),
    DISTANCE_SOURCE_EXTERNAL: DistanceSourceConfig(
        key=DISTANCE_SOURCE_EXTERNAL,
        label="PDC外部距离（已停用）",
        short_label="PDC 外部",
        message_names=(),
        signal_prefix="",
        signal_suffix="_Dis",
        output_tag="external",
        available=False,
    ),
}

# 界面单选的展示顺序；EXTERNAL 只保留键位，不进入界面。
DISTANCE_SOURCE_ORDER = (DISTANCE_SOURCE_INTERNAL, DISTANCE_SOURCE_DECE, DISTANCE_SOURCE_ECHO)


def get_distance_source_config(distance_source: str) -> DistanceSourceConfig:
    try:
        return DISTANCE_SOURCE_CONFIGS[distance_source]
    except KeyError as exc:
        raise ValueError(f"Unsupported distance source: {distance_source}") from exc

UI_THEME = {
    "bg": BG,
    "panel": PANEL,
    "panel_alt": PANEL_ALT,
    "card": PANEL,
    "border": EDGE,
    "text": FG,
    "muted": MUTED,
    "accent": ACCENT,
    "accent_soft": SELECT_BG,
    "accent_strong": ACCENT_HOVER,
    "warm": "#c2410c",
    "warm_soft": "#ffedd5",
    "shadow": EDGE,
    "grid": GRID,
    "line": ACCENT,
    "line_fill": SELECT_BG,
    "danger": DANGER,
    "success": SUCCESS,
}


def apply_ttk_theme(root: tk.Tk) -> None:
    style = ttk.Style(root)
    if "clam" in style.theme_names():
        style.theme_use("clam")

    root.configure(background=UI_THEME["bg"])

    style.configure("App.TFrame", background=UI_THEME["bg"])
    style.configure("Panel.TFrame", background=UI_THEME["panel"])
    style.configure("Card.TFrame", background=UI_THEME["card"], relief="flat")
    style.configure("Tool.TRadiobutton", background=UI_THEME["panel"], foreground=UI_THEME["text"], font=("Microsoft YaHei UI", 9))
    style.map("Tool.TRadiobutton", background=[("active", UI_THEME["panel"])])
    style.configure("Header.TLabel", background=UI_THEME["bg"], foreground=UI_THEME["text"], font=("Microsoft YaHei UI", 18, "bold"))
    style.configure("SubHeader.TLabel", background=UI_THEME["bg"], foreground=UI_THEME["muted"], font=("Microsoft YaHei UI", 9))
    style.configure("SectionTitle.TLabel", background=UI_THEME["panel"], foreground=UI_THEME["text"], font=("Microsoft YaHei UI", 10, "bold"))
    style.configure("Field.TLabel", background=UI_THEME["panel"], foreground=UI_THEME["muted"], font=("Microsoft YaHei UI", 9))
    style.configure("Info.TLabel", background=UI_THEME["panel"], foreground=UI_THEME["muted"], font=("Microsoft YaHei UI", 9))
    style.configure(
        "Primary.TButton",
        background=UI_THEME["accent"],
        foreground="#ffffff",
        borderwidth=0,
        focusthickness=0,
        padding=(14, 8),
        font=("Microsoft YaHei UI", 9, "bold"),
    )
    style.map("Primary.TButton", background=[("active", UI_THEME["accent_strong"]), ("pressed", UI_THEME["accent_strong"])])
    style.configure(
        "Secondary.TButton",
        background=UI_THEME["panel_alt"],
        foreground=UI_THEME["text"],
        borderwidth=1,
        relief="solid",
        padding=(10, 6),
        font=("Microsoft YaHei UI", 9),
    )
    style.map("Secondary.TButton", background=[("active", UI_THEME["accent_soft"]), ("pressed", UI_THEME["accent_soft"])])
    style.configure(
        "Pill.TLabel",
        background=UI_THEME["accent_soft"],
        foreground=UI_THEME["accent_strong"],
        padding=(8, 4),
        font=("Microsoft YaHei UI", 8, "bold"),
    )
    style.configure(
        "Status.TLabel",
        background=UI_THEME["warm_soft"],
        foreground=UI_THEME["warm"],
        padding=(10, 6),
        font=("Microsoft YaHei UI", 9),
    )
    style.configure(
        "Modern.TEntry",
        fieldbackground=UI_THEME["card"],
        foreground=UI_THEME["text"],
        bordercolor=UI_THEME["border"],
        lightcolor=UI_THEME["border"],
        darkcolor=UI_THEME["border"],
        insertcolor=UI_THEME["text"],
        padding=8,
    )
    style.configure("TPanedwindow", background=UI_THEME["bg"], sashwidth=8)
    style.configure("Vertical.TScrollbar", background=UI_THEME["panel_alt"], troughcolor=UI_THEME["bg"], bordercolor=UI_THEME["bg"], arrowcolor=UI_THEME["muted"])
    style.configure("Horizontal.TScrollbar", background=UI_THEME["panel_alt"], troughcolor=UI_THEME["bg"], bordercolor=UI_THEME["bg"], arrowcolor=UI_THEME["muted"])


def draw_canvas_card(canvas: tk.Canvas, left: float, top: float, width: float, height: float, *, fill: str, outline: str, shadow: bool = True) -> None:
    if shadow:
        canvas.create_rectangle(left + 5, top + 7, left + width + 5, top + height + 7, fill=UI_THEME["shadow"], outline="")
    canvas.create_rectangle(left, top, left + width, top + height, fill=fill, outline=outline, width=1)


def ellipsize_middle(text: str, max_length: int) -> str:
    if len(text) <= max_length:
        return text
    if max_length <= 3:
        return text[:max_length]

    head_length = max_length // 2 - 1
    tail_length = max_length - head_length - 3
    return f"{text[:head_length]}...{text[-tail_length:]}"


def format_result_list_label(path: Path, input_root: Path, max_length: int = 46) -> str:
    file_name = path.name

    def format_directory_prefix(directory_parts: list[str]) -> str:
        visible_dirs = directory_parts[-3:]
        if not visible_dirs:
            return ""
        directory_text = "/".join(visible_dirs)
        return ellipsize_middle(directory_text, max_length)

    try:
        if input_root.is_file():
            absolute_parent_parts = [part for part in path.parent.parts if part and part != path.anchor]
            directory_prefix = format_directory_prefix(absolute_parent_parts)
        else:
            relative_path = path.relative_to(input_root)
            parts = list(relative_path.parts)
            if len(parts) <= 1:
                absolute_parent_parts = [part for part in path.parent.parts if part and part != path.anchor]
                directory_prefix = format_directory_prefix(absolute_parent_parts)
            else:
                directory_parts = parts[:-1]
                directory_prefix = format_directory_prefix(directory_parts)
    except ValueError:
        absolute_parent_parts = [part for part in path.parent.parts if part and part != path.anchor]
        directory_prefix = format_directory_prefix(absolute_parent_parts)

    compact_file_name = ellipsize_middle(file_name, max_length)
    if not directory_prefix:
        return compact_file_name
    return f"[{directory_prefix}] {compact_file_name}"


def configure_window_size(
    window: tk.Misc,
    *,
    preferred_width: int,
    preferred_height: int,
    min_width: int,
    min_height: int,
    width_ratio: float = 0.9,
    height_ratio: float = 0.9,
) -> None:
    screen_width = window.winfo_screenwidth()
    screen_height = window.winfo_screenheight()

    width = min(preferred_width, max(min_width, int(screen_width * width_ratio)))
    height = min(preferred_height, max(min_height, int(screen_height * height_ratio)))
    safe_min_width = min(min_width, max(480, screen_width - 80))
    safe_min_height = min(min_height, max(420, screen_height - 120))

    x_pos = max((screen_width - width) // 2, 0)
    y_pos = max((screen_height - height) // 2, 0)
    window.geometry(f"{width}x{height}+{x_pos}+{y_pos}")
    window.minsize(safe_min_width, safe_min_height)


@dataclass(frozen=True)
class SignalDef:
    message_id: int
    message_name: str
    signal_name: str
    sensor_name: str
    start_bit: int
    length: int
    byte_order: int
    is_signed: bool
    factor: float
    offset: float
    unit: str


@dataclass(frozen=True)
class DecodeResult:
    asc_path: Path
    distance_source: str
    sensor_order: list[str]
    rows: list[dict[str, object]]
    csv_wide_path: Path
    csv_long_path: Path
    svg_path: Path


@dataclass
class ChartHitRegion:
    sensor: str
    left: float
    top: float
    width: float
    height: float
    plot_left: float
    plot_top: float
    plot_width: float
    plot_height: float
    x_min: float
    x_max: float
    y_min: float
    y_max: float
    points: list[tuple[float, float]]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Decode 12 ultrasonic probe distances from ASC logs using the DBC layout."
    )
    parser.add_argument(
        "--dbc",
        type=Path,
        default=Path("PUBLIC_TARGET_APP+Debug_Msg_V2.7.dbc"),
        help="DBC file path.",
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=Path("EF1E_A2_VIN0601_泛化测试log"),
        help="ASC file or directory.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("decoded_probe_distances"),
        help="Directory for CSV and SVG outputs.",
    )
    parser.add_argument(
        "--print-table",
        action="store_true",
        help="Also print decoded rows to stdout for single-file input.",
    )
    parser.add_argument(
        "--gui",
        action="store_true",
        help="Launch desktop GUI.",
    )
    parser.add_argument(
        "--distance-source",
        choices=list(DISTANCE_SOURCE_ORDER),
        default=DISTANCE_SOURCE_INTERNAL,
        help="Distance source: internal (PDC_App_Sig), dece (DC_CE_Front/Rear) or echo (<probe>_EchoData).",
    )
    return parser.parse_args()


def parse_dbc_signals(dbc_path: Path, distance_source: str = DISTANCE_SOURCE_INTERNAL) -> list[SignalDef]:
    source_config = get_distance_source_config(distance_source)
    if not source_config.available:
        raise ValueError(f"{source_config.label} 尚未接入，请改选 PDC 内部 / DECE 输出 / 原始回波。")
    current_message_id: int | None = None
    current_message_name: str | None = None
    signals: list[SignalDef] = []

    with dbc_path.open("r", encoding="utf-8", errors="ignore") as dbc_file:
        for raw_line in dbc_file:
            line = raw_line.rstrip("\n")
            message_match = MESSAGE_RE.match(line)
            if message_match:
                current_message_id = int(message_match.group(1))
                current_message_name = message_match.group(2)
                continue

            if current_message_id is None or current_message_name not in source_config.message_names:
                continue

            signal_match = SIGNAL_RE.match(line)
            if not signal_match:
                continue

            signal_name = signal_match.group(1)
            if source_config.signal_override:
                # 原始回波报文：每个探头一个报文，信号名固定，探头名由报文名决定。
                if signal_name != source_config.signal_override:
                    continue
                sensor_name = source_config.sensor_from_message.get(current_message_name or "", "")
            else:
                if not signal_name.startswith(source_config.signal_prefix) or not signal_name.endswith(source_config.signal_suffix):
                    continue
                sensor_name = signal_name[len(source_config.signal_prefix) :]
                if source_config.signal_suffix:
                    sensor_name = sensor_name[: -len(source_config.signal_suffix)]

            if sensor_name not in PROBE_DISPLAY_ORDER:
                continue

            signals.append(
                SignalDef(
                    message_id=current_message_id,
                    message_name=current_message_name,
                    signal_name=signal_name,
                    sensor_name=sensor_name,
                    start_bit=int(signal_match.group(2)),
                    length=int(signal_match.group(3)),
                    byte_order=int(signal_match.group(4)),
                    is_signed=signal_match.group(5) == "-",
                    factor=float(signal_match.group(6).strip()) * source_config.scale_to_cm,
                    offset=float(signal_match.group(7).strip()),
                    unit=signal_match.group(9),
                )
            )

    signals.sort(key=lambda item: PROBE_DISPLAY_ORDER.index(item.sensor_name))
    if len(signals) != 12:
        raise ValueError(
            f"Expected 12 probe distance signals for {source_config.label}, found {len(signals)} in {dbc_path}."
        )

    return signals


def get_bit(data: bytes, bit_number: int) -> int:
    byte_index = bit_number // 8
    bit_index = bit_number % 8
    if byte_index >= len(data):
        raise ValueError(f"Bit {bit_number} is outside payload length {len(data)}.")
    return (data[byte_index] >> bit_index) & 1


def decode_little_endian(data: bytes, start_bit: int, length: int) -> int:
    value = 0
    for bit_offset in range(length):
        value |= get_bit(data, start_bit + bit_offset) << bit_offset
    return value


def decode_big_endian(data: bytes, start_bit: int, length: int) -> int:
    value = 0
    bit_position = start_bit
    for _ in range(length):
        value = (value << 1) | get_bit(data, bit_position)
        if bit_position % 8 == 0:
            bit_position += 15
        else:
            bit_position -= 1
    return value


def decode_signal(data: bytes, signal: SignalDef) -> float:
    if signal.byte_order == 1:
        raw_value = decode_little_endian(data, signal.start_bit, signal.length)
    else:
        raw_value = decode_big_endian(data, signal.start_bit, signal.length)

    if signal.is_signed and raw_value & (1 << (signal.length - 1)):
        raw_value -= 1 << signal.length

    return raw_value * signal.factor + signal.offset


def parse_header_date(line: str) -> datetime | None:
    if not line.startswith(DATE_PREFIX):
        return None
    text = line[len(DATE_PREFIX) :].strip()
    # Private captures use HH:MM:SS:milliseconds; Vector also uses AM/PM.
    # Parse English month names explicitly so the machine locale cannot alter it.
    match = re.fullmatch(r"(?:[A-Za-z]+\s+)?([A-Za-z]+)\s+(\d{1,2})\s+(\d{1,2}):(\d{2}):(\d{2})(?:[.:](\d{1,6}))?\s*([AP]M)?\s+(\d{4})", text, re.IGNORECASE)
    if match is None:
        return None
    month, day, hour, minute, second, fraction, ampm, year = match.groups()
    months = {name: index for index, name in enumerate(("jan","feb","mar","apr","may","jun","jul","aug","sep","oct","nov","dec"), 1)}
    try:
        hour = int(hour)
        if ampm:
            if not 1 <= hour <= 12:
                return None
            hour = hour % 12 + (12 if ampm.upper() == "PM" else 0)
        return datetime(int(year), months[month.lower()], int(day), hour, int(minute), int(second), int((fraction or "").ljust(6, "0")))
    except (ValueError, KeyError):
        return None


def parse_asc_payload(tokens: list[str]) -> bytes | None:
    try:
        data_marker = tokens.index("d")
    except ValueError:
        return None

    if data_marker + 2 >= len(tokens):
        return None

    data_length = int(tokens[data_marker + 2], 10)
    data_tokens = tokens[data_marker + 3 : data_marker + 3 + data_length]
    if len(data_tokens) != data_length:
        return None

    return bytes(int(token, 16) for token in data_tokens)


def build_row(
    time_seconds: float,
    base_datetime: datetime | None,
    current_values: dict[str, float | None],
    sensor_order: list[str],
) -> dict[str, object]:
    absolute_time = ""
    if base_datetime is not None:
        absolute_time = (base_datetime + timedelta(seconds=time_seconds)).isoformat(timespec="milliseconds")

    row: dict[str, object] = {
        "timestamp": absolute_time,
        "time_s": round(time_seconds, 6),
    }
    for sensor in sensor_order:
        row[sensor] = current_values.get(sensor)
    return row


def decode_asc_file(asc_path: Path, signals: list[SignalDef], cancel_event=None) -> tuple[list[str], list[dict[str, object]]]:
    sensor_order = [signal.sensor_name for signal in signals]
    signals_by_message: dict[int, list[SignalDef]] = {}
    for signal in signals:
        signals_by_message.setdefault(signal.message_id, []).append(signal)

    rows: list[dict[str, object]] = []
    current_values = {sensor: None for sensor in sensor_order}
    base_datetime: datetime | None = None
    active_timestamp: float | None = None
    active_has_data = False

    with asc_path.open("r", encoding="utf-8", errors="ignore") as asc_file:
        for raw_line in asc_file:
            if cancel_event is not None and cancel_event.is_set():
                raise ProcessingCancelled('?????????')
            stripped = raw_line.strip()
            if not stripped:
                continue

            if base_datetime is None:
                parsed_date = parse_header_date(stripped)
                if parsed_date is not None:
                    base_datetime = parsed_date
                    continue

            if stripped.startswith("//"):
                continue

            tokens = stripped.split()
            if len(tokens) < 5 or tokens[1] not in {"CAN", "CANFD"}:
                continue

            try:
                timestamp = float(tokens[0])
                message_id = int(tokens[3], 16)
            except ValueError:
                continue

            message_signals = signals_by_message.get(message_id)
            if not message_signals:
                continue

            payload = parse_asc_payload(tokens)
            if payload is None:
                continue

            if active_timestamp is None:
                active_timestamp = timestamp
            elif timestamp != active_timestamp:
                if active_has_data:
                    rows.append(build_row(active_timestamp, base_datetime, current_values, sensor_order))
                active_timestamp = timestamp
                active_has_data = False

            for signal in message_signals:
                current_values[signal.sensor_name] = decode_signal(payload, signal)

            active_has_data = True

    if active_timestamp is not None and active_has_data:
        rows.append(build_row(active_timestamp, base_datetime, current_values, sensor_order))

    return sensor_order, rows


def iter_asc_files(input_path: Path) -> Iterable[Path]:
    if input_path.is_file():
        if input_path.suffix.lower() != ".asc":
            raise ValueError(f"Input file is not an ASC log: {input_path}")
        yield input_path
        return

    for asc_file in sorted(input_path.rglob("*.asc")):
        yield asc_file


def make_output_base(input_root: Path, asc_path: Path, output_dir: Path) -> Path:
    if input_root.is_file():
        relative_path = Path(asc_path.stem)
    else:
        relative_path = asc_path.relative_to(input_root).with_suffix("")

    output_base = output_dir.joinpath(*relative_path.parts)
    output_base.parent.mkdir(parents=True, exist_ok=True)
    return output_base


def format_value(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        return f"{value:.6f}".rstrip("0").rstrip(".")
    return str(value)


def write_wide_csv(csv_path: Path, sensor_order: list[str], rows: list[dict[str, object]]) -> None:
    fieldnames = ["timestamp", "time_s", *sensor_order]
    with csv_path.open("w", encoding="utf-8-sig", newline="") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: format_value(row.get(key)) for key in fieldnames})


def write_long_csv(csv_path: Path, sensor_order: list[str], rows: list[dict[str, object]]) -> None:
    fieldnames = ["timestamp", "time_s", "probe_name", "distance_cm"]
    with csv_path.open("w", encoding="utf-8-sig", newline="") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            for sensor in sensor_order:
                writer.writerow(
                    {
                        "timestamp": format_value(row.get("timestamp")),
                        "time_s": format_value(row.get("time_s")),
                        "probe_name": sensor,
                        "distance_cm": format_value(row.get(sensor)),
                    }
                )


def downsample(points: list[tuple[float, float]], max_points: int = 2000) -> list[tuple[float, float]]:
    if len(points) <= max_points:
        return points

    step = math.ceil(len(points) / max_points)
    reduced = points[::step]
    if reduced[-1] != points[-1]:
        reduced.append(points[-1])
    return reduced


def polyline_points(
    points: list[tuple[float, float]],
    x_min: float,
    x_max: float,
    y_min: float,
    y_max: float,
    left: float,
    top: float,
    width: float,
    height: float,
) -> str:
    x_span = x_max - x_min or 1.0
    y_span = y_max - y_min or 1.0
    svg_points: list[str] = []
    for x_value, y_value in points:
        x_pos = left + ((x_value - x_min) / x_span) * width
        y_pos = top + height - ((y_value - y_min) / y_span) * height
        svg_points.append(f"{x_pos:.2f},{y_pos:.2f}")
    return " ".join(svg_points)


def sensor_points_from_rows(rows: list[dict[str, object]], sensor: str) -> list[tuple[float, float]]:
    return [
        (float(row["time_s"]), float(row[sensor]))
        for row in rows
        if row.get(sensor) is not None
    ]


def compute_y_range(points: list[tuple[float, float]]) -> tuple[float, float]:
    y_values = [value for _, value in points]
    y_min = min(y_values)
    y_max = max(y_values)
    if y_min == y_max:
        y_min -= 1.0
        y_max += 1.0

    y_padding = max((y_max - y_min) * 0.08, 2.0)
    return y_min - y_padding, y_max + y_padding


def split_plot_and_overflow_points(points: list[tuple[float, float]]) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    plot_points = [point for point in points if point[1] <= MAX_PLOT_DISTANCE_CM]
    overflow_points = [point for point in points if point[1] > MAX_PLOT_DISTANCE_CM]
    return plot_points, overflow_points


def overflow_ranges_from_points(points: list[tuple[float, float]]) -> list[tuple[float, float, float, int]]:
    if not points:
        return []

    ranges: list[tuple[float, float, float, int]] = []
    index = 0
    while index < len(points):
        if points[index][1] <= MAX_PLOT_DISTANCE_CM:
            index += 1
            continue

        start_index = index
        max_value = points[index][1]
        while index + 1 < len(points) and points[index + 1][1] > MAX_PLOT_DISTANCE_CM:
            index += 1
            max_value = max(max_value, points[index][1])
        end_index = index

        first_time = points[start_index][0]
        last_time = points[end_index][0]
        prev_time = points[start_index - 1][0] if start_index > 0 else None
        next_time = points[end_index + 1][0] if end_index + 1 < len(points) else None

        if prev_time is None:
            left_gap = (next_time - first_time) if next_time is not None else 1.0
            start_time = first_time - max(left_gap / 2, 1e-6)
        else:
            start_time = (prev_time + first_time) / 2

        if next_time is None:
            right_gap = (last_time - prev_time) if prev_time is not None else 1.0
            end_time = last_time + max(right_gap / 2, 1e-6)
        else:
            end_time = (last_time + next_time) / 2

        ranges.append((start_time, end_time, max_value, end_index - start_index + 1))
        index += 1

    return ranges


def compute_display_y_range(points: list[tuple[float, float]]) -> tuple[float, float]:
    if points:
        return compute_y_range(points)
    return 0.0, MAX_PLOT_DISTANCE_CM + max(MAX_PLOT_DISTANCE_CM * 0.08, 2.0)


def nearest_point(points: list[tuple[float, float]], target_x: float) -> tuple[float, float]:
    return min(points, key=lambda item: abs(item[0] - target_x))


def write_svg(svg_path: Path, title: str, sensor_order: list[str], rows: list[dict[str, object]]) -> None:
    if not rows:
        svg_path.write_text("<svg xmlns='http://www.w3.org/2000/svg' width='800' height='120'></svg>", encoding="utf-8")
        return

    columns = 3
    chart_width = 420
    chart_height = 220
    outer_margin = 30
    header_height = 60
    row_count = math.ceil(len(sensor_order) / columns)
    width = outer_margin * 2 + columns * chart_width
    height = header_height + outer_margin + row_count * chart_height

    time_values = [float(row["time_s"]) for row in rows]
    x_min = min(time_values)
    x_max = max(time_values)
    if x_min == x_max:
        x_max = x_min + 1.0

    svg_parts = [
        f"<svg xmlns='http://www.w3.org/2000/svg' width='{width}' height='{height}' viewBox='0 0 {width} {height}'>",
        "<style>",
        "text { font-family: Arial, sans-serif; fill: #222; }",
        ".title { font-size: 24px; font-weight: bold; }",
        ".subtitle { font-size: 12px; fill: #555; }",
        ".axis { stroke: #444; stroke-width: 1; }",
        ".grid { stroke: #dddddd; stroke-width: 1; stroke-dasharray: 3 3; }",
        ".line { fill: none; stroke: #0b6efd; stroke-width: 2; }",
        ".box { fill: #ffffff; stroke: #cccccc; stroke-width: 1; }",
        ".overflow-block { fill: #fca5a5; fill-opacity: 0.22; stroke: none; }",
        ".overflow-label { fill: #b42318; font-size: 11px; font-weight: bold; }",
        "</style>",
        f"<text class='title' x='{outer_margin}' y='32'>{html.escape(title)}</text>",
        "<text class='subtitle' x='30' y='52'>12 probes by name: "
        + html.escape(", ".join(sensor_order))
        + "</text>",
        f"<text class='subtitle' x='{width - outer_margin}' y='52' text-anchor='end'>红色色块 = 511 / 超量程，不参与纵轴缩放</text>",
    ]

    inner_left = 60
    inner_top = 30
    inner_right = 20
    inner_bottom = 36

    for index, sensor in enumerate(sensor_order):
        chart_column = index % columns
        chart_row = index // columns
        chart_left = outer_margin + chart_column * chart_width
        chart_top = header_height + chart_row * chart_height
        plot_left = chart_left + inner_left
        plot_top = chart_top + inner_top
        plot_width = chart_width - inner_left - inner_right
        plot_height = chart_height - inner_top - inner_bottom
        sensor_points = sensor_points_from_rows(rows, sensor)
        plot_points, overflow_points = split_plot_and_overflow_points(sensor_points)
        overflow_ranges = overflow_ranges_from_points(sensor_points)

        svg_parts.append(
            f"<rect class='box' x='{chart_left + 8}' y='{chart_top + 8}' width='{chart_width - 16}' height='{chart_height - 16}' rx='8' ry='8'/>"
        )
        svg_parts.append(f"<text x='{chart_left + 18}' y='{chart_top + 26}'>{html.escape(sensor)}</text>")

        if not sensor_points:
            svg_parts.append(f"<text class='subtitle' x='{chart_left + 18}' y='{chart_top + 48}'>No data</text>")
            continue

        plot_points = downsample(plot_points)
        y_min, y_max = compute_display_y_range(plot_points)

        mid_y = (y_min + y_max) / 2
        for y_value in (y_min, mid_y, y_max):
            y_pos = plot_top + plot_height - ((y_value - y_min) / (y_max - y_min)) * plot_height
            svg_parts.append(
                f"<line class='grid' x1='{plot_left}' y1='{y_pos:.2f}' x2='{plot_left + plot_width}' y2='{y_pos:.2f}'/>"
            )
            svg_parts.append(
                f"<text class='subtitle' x='{chart_left + 14}' y='{y_pos + 4:.2f}'>{format_value(round(y_value, 2))}</text>"
            )

        for x_value in (x_min, (x_min + x_max) / 2, x_max):
            x_pos = plot_left + ((x_value - x_min) / (x_max - x_min)) * plot_width
            svg_parts.append(
                f"<line class='grid' x1='{x_pos:.2f}' y1='{plot_top}' x2='{x_pos:.2f}' y2='{plot_top + plot_height}'/>"
            )
            svg_parts.append(
                f"<text class='subtitle' x='{x_pos - 16:.2f}' y='{plot_top + plot_height + 18:.2f}'>{format_value(round(x_value, 2))}</text>"
            )

        svg_parts.append(
            f"<line class='axis' x1='{plot_left}' y1='{plot_top + plot_height}' x2='{plot_left + plot_width}' y2='{plot_top + plot_height}'/>"
        )
        svg_parts.append(
            f"<line class='axis' x1='{plot_left}' y1='{plot_top}' x2='{plot_left}' y2='{plot_top + plot_height}'/>"
        )
        x_span = x_max - x_min or 1.0
        block_top = plot_top + 2
        block_height = max(plot_height - 4, 1.0)
        for range_start, range_end, _range_max, _range_count in overflow_ranges:
            start_x = plot_left + ((range_start - x_min) / x_span) * plot_width
            end_x = plot_left + ((range_end - x_min) / x_span) * plot_width
            start_x = max(plot_left + 1, min(start_x, plot_left + plot_width - 1))
            end_x = max(plot_left + 1, min(end_x, plot_left + plot_width - 1))
            if end_x < start_x:
                start_x, end_x = end_x, start_x
            if end_x - start_x < 4:
                center_x = (start_x + end_x) / 2
                start_x = max(plot_left + 1, center_x - 2)
                end_x = min(plot_left + plot_width - 1, center_x + 2)
            svg_parts.append(
                f"<rect class='overflow-block' x='{start_x:.2f}' y='{block_top:.2f}' width='{max(end_x - start_x, 1.0):.2f}' height='{block_height:.2f}'/>"
            )
        if len(plot_points) > 1:
            svg_parts.append(
                f"<polyline class='line' points='{polyline_points(plot_points, x_min, x_max, y_min, y_max, plot_left, plot_top, plot_width, plot_height)}'/>"
            )
        elif plot_points:
            point_x, point_y = plot_points[0]
            x_pos = plot_left + ((point_x - x_min) / x_span) * plot_width
            y_pos = plot_top + plot_height - ((point_y - y_min) / (y_max - y_min)) * plot_height
            svg_parts.append(f"<circle cx='{x_pos:.2f}' cy='{y_pos:.2f}' r='3' fill='#0b6efd'/>")
        if overflow_points:
            valid_values = [distance for _, distance in plot_points]
            min_text = format_value(round(min(valid_values), 2)) if valid_values else "--"
            max_text = format_value(round(max(valid_values), 2)) if valid_values else "--"
            svg_parts.append(
                f"<text class='overflow-label' x='{plot_left + plot_width - 6}' y='{plot_top + 14}' text-anchor='end'>511色块 × {len(overflow_points)} · min {min_text} · max {max_text}</text>"
            )
        svg_parts.append(
            f"<text class='subtitle' x='{plot_left}' y='{chart_top + chart_height - 10}'>time_s</text>"
        )
        svg_parts.append(
            f"<text class='subtitle' x='{plot_left + plot_width - 28}' y='{chart_top + 26}'>cm</text>"
        )

    svg_parts.append("</svg>")
    svg_path.write_text("\n".join(svg_parts), encoding="utf-8")


def print_table(sensor_order: list[str], rows: list[dict[str, object]]) -> None:
    headers = ["time_s", *sensor_order]
    print(",".join(headers))
    for row in rows:
        print(",".join(format_value(row.get(header)) for header in headers))


class ProcessingCancelled(Exception):
    """距离解析在输入批次中断时的明确终态。"""


def process_files(
    dbc_path: Path,
    input_path: Path,
    output_dir: Path,
    distance_source: str = DISTANCE_SOURCE_INTERNAL,
    protected_repo: str = "",
    cancel_event=None,
) -> list[DecodeResult]:
    from engineering_paths import check_export_path
    output_dir = check_export_path(output_dir, protected_repo)
    source_config = get_distance_source_config(distance_source)
    signals = parse_dbc_signals(dbc_path, distance_source=distance_source)
    output_dir.mkdir(parents=True, exist_ok=True)

    asc_files = list(iter_asc_files(input_path))
    if not asc_files:
        raise FileNotFoundError(f"No ASC files found under {input_path}")

    results: list[DecodeResult] = []
    for asc_file in asc_files:
        if cancel_event is not None and cancel_event.is_set():
            raise ProcessingCancelled('\u5de5\u7a0b\u5e08\u53d6\u6d88\u8ddd\u79bb\u89e3\u6790')
        sensor_order, rows = decode_asc_file(asc_file, signals, cancel_event=cancel_event)
        output_base = check_export_path(make_output_base(input_path, asc_file, output_dir), protected_repo)
        output_name = f"{output_base.name}_{source_config.output_tag}_probe_distances"
        csv_wide_path = output_base.parent / f"{output_name}_wide.csv"
        csv_long_path = output_base.parent / f"{output_name}_by_probe.csv"
        svg_path = output_base.parent / f"{output_name}.svg"

        if cancel_event is not None and cancel_event.is_set():
            raise ProcessingCancelled('\u5de5\u7a0b\u5e08\u53d6\u6d88\u8ddd\u79bb\u89e3\u6790')
        write_wide_csv(csv_wide_path, sensor_order, rows)
        write_long_csv(csv_long_path, sensor_order, rows)
        write_svg(svg_path, f"{asc_file.name} - {source_config.label}", sensor_order, rows)

        results.append(
            DecodeResult(
                asc_path=asc_file,
                distance_source=distance_source,
                sensor_order=sensor_order,
                rows=rows,
                csv_wide_path=csv_wide_path,
                csv_long_path=csv_long_path,
                svg_path=svg_path,
            )
        )

    return results


class ProbeDistanceGui:
    def __init__(self, root, *, embedded=False, dbc='', input_path='', output_path='', protected_repo=None) -> None:
        self.root = root
        self.protected_repo = protected_repo or (lambda: '')
        if not embedded:
            apply_ttk_theme(self.root)
            self.root.title('探头距离解析工作台')
            configure_window_size(
            self.root,
            preferred_width=1360,
            preferred_height=900,
            min_width=820,
            min_height=600,
            width_ratio=0.88,
            height_ratio=0.88,
        )

        self.embedded = embedded
        self._running = False
        self._messages = queue.Queue()
        self._cancel_event = threading.Event()
        self._current_job = None
        self._result_job = None

        from engineering_paths import export_dir
        self.dbc_var = tk.StringVar(value=dbc)
        self.input_var = tk.StringVar(value=input_path)
        self.output_var = tk.StringVar(value=output_path or str(export_dir() / 'probe_distances'))
        self.distance_source_var = tk.StringVar(value=DISTANCE_SOURCE_INTERNAL)
        self.status_var = tk.StringVar(value="请选择或确认路径后，点击开始解析。")
        self.result_count_var = tk.StringVar(value="0 个日志")
        self.record_count_var = tk.StringVar(value="0 条记录")
        self.selection_var = tk.StringVar(value="尚未选择结果")
        self.results: list[DecodeResult] = []
        self.chart_regions: list[ChartHitRegion] = []
        self.metric_tiles: list[tk.Frame] = []
        self._build_layout()
        self._on_source_change()
        self.root.bind("<Configure>", self._on_root_resize)

    def _build_layout(self) -> None:
        app = ttk.Frame(self.root, style="App.TFrame", padding=(12, 12, 12, 12))
        app.pack(fill=tk.BOTH, expand=True)
        app.rowconfigure(3, weight=1)
        app.columnconfigure(0, weight=1)

        hero = tk.Frame(app, bg=UI_THEME["bg"])
        hero.grid(row=0, column=0, sticky="ew")
        hero.columnconfigure(0, weight=1)

        title_wrap = tk.Frame(hero, bg=UI_THEME["bg"])
        title_wrap.grid(row=0, column=0, sticky="w")
        self.hero_title_label = ttk.Label(title_wrap, text="Probe Distance Studio", style="Header.TLabel")
        self.hero_title_label.pack(anchor="w")
        self.hero_subtitle_label = ttk.Label(
            title_wrap,
            text="同一份 ASC 可分别按 PDC 内部、DECE 输出或原始回波三种口径解析，每次只输出其中一种。",
            style="SubHeader.TLabel",
        )
        self.hero_subtitle_label.pack(anchor="w", pady=(2, 0))

        self.hero_badge = ttk.Label(hero, text="12 探头 / 批量解析 / 曲线联动", style="Pill.TLabel")
        self.hero_badge.grid(row=0, column=1, sticky="e", padx=(16, 0))

        metrics = tk.Frame(app, bg=UI_THEME["bg"])
        metrics.grid(row=1, column=0, sticky="ew", pady=(8, 8))
        self.metrics = metrics
        metrics.columnconfigure((0, 1, 2), weight=1)
        self._build_metric_tile(metrics, 0, "已生成结果", self.result_count_var)
        self._build_metric_tile(metrics, 1, "累计记录", self.record_count_var)
        self._build_metric_tile(metrics, 2, "当前选择", self.selection_var)

        controls_card = tk.Frame(app, bg=UI_THEME["panel"], highlightbackground=UI_THEME["border"], highlightthickness=1)
        controls_card.grid(row=2, column=0, sticky="ew", pady=(0, 6))
        controls_card.columnconfigure(1, weight=1)
        controls_card.columnconfigure(3, weight=0)
        self.controls_card = controls_card

        self.controls_title = ttk.Label(controls_card, text="数据源配置", style="SectionTitle.TLabel")
        self.controls_title.grid(row=0, column=0, sticky="w", padx=8, pady=(5, 1))
        self.controls_hint = ttk.Label(controls_card, text="选择 DBC、ASC 输入和导出目录。", style="Info.TLabel")
        self.controls_hint.grid(row=0, column=1, columnspan=2, sticky="e", padx=8, pady=(5, 1))

        source_frame = ttk.Frame(controls_card, style="Panel.TFrame")
        source_frame.grid(row=0, column=3, sticky="e", padx=(4, 8), pady=(3, 1))
        self.source_frame = source_frame
        for position, source_key in enumerate(DISTANCE_SOURCE_ORDER):
            ttk.Radiobutton(
                source_frame,
                text=DISTANCE_SOURCE_CONFIGS[source_key].short_label,
                value=source_key,
                variable=self.distance_source_var,
                style="Tool.TRadiobutton",
                command=self._on_source_change,
            ).pack(side=tk.LEFT, padx=(0, 8) if position < len(DISTANCE_SOURCE_ORDER) - 1 else 0)

        ttk.Label(controls_card, text="DBC", style="Field.TLabel").grid(row=1, column=0, sticky=tk.W, padx=8, pady=2)
        ttk.Entry(controls_card, textvariable=self.dbc_var, style="Modern.TEntry").grid(row=1, column=1, sticky=tk.EW, padx=5, pady=2)
        ttk.Button(controls_card, text="选择", style="Secondary.TButton", command=self._choose_dbc).grid(row=1, column=2, sticky="w", padx=(0, 8), pady=2)

        ttk.Label(controls_card, text="ASC", style="Field.TLabel").grid(row=2, column=0, sticky=tk.W, padx=8, pady=2)
        ttk.Entry(controls_card, textvariable=self.input_var, style="Modern.TEntry").grid(row=2, column=1, sticky=tk.EW, padx=5, pady=2)
        input_buttons = ttk.Frame(controls_card, style="Panel.TFrame")
        input_buttons.grid(row=2, column=2, sticky=tk.W, padx=(0, 8), pady=2)
        ttk.Button(input_buttons, text="文件", style="Secondary.TButton", command=self._choose_input_file).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(input_buttons, text="目录", style="Secondary.TButton", command=self._choose_input_dir).pack(side=tk.LEFT)

        ttk.Label(controls_card, text="输出", style="Field.TLabel").grid(row=3, column=0, sticky=tk.W, padx=8, pady=2)
        ttk.Entry(controls_card, textvariable=self.output_var, style="Modern.TEntry").grid(row=3, column=1, sticky=tk.EW, padx=5, pady=2)
        ttk.Button(controls_card, text="选择", style="Secondary.TButton", command=self._choose_output_dir).grid(row=3, column=2, sticky="w", padx=(0, 8), pady=2)

        self.source_note_var = tk.StringVar(value="")
        self.source_note_label = ttk.Label(
            controls_card, textvariable=self.source_note_var, style="Info.TLabel"
        )
        self.source_note_label.grid(row=4, column=0, columnspan=3, sticky="w", padx=8, pady=(0, 4))

        action_row = ttk.Frame(controls_card, style="Panel.TFrame")
        action_row.grid(row=1, column=3, rowspan=3, sticky="nsew", padx=(4, 8), pady=2)
        self.action_row = action_row
        action_row.columnconfigure(0, weight=1)
        self.run_button = ttk.Button(action_row, text="开始解析并生成曲线", style="Primary.TButton", command=self._run)
        self.run_button.grid(row=0, column=0, sticky="ew")
        self.cancel_button = ttk.Button(action_row, text="\u53d6\u6d88\u89e3\u6790", command=self.cancel, state="disabled")
        self.cancel_button.grid(row=1, column=0, sticky="ew", pady=(4, 0))
        self.status_label = tk.Label(
            action_row,
            textvariable=self.status_var,
            bg=UI_THEME["warm_soft"],
            fg=UI_THEME["warm"],
            padx=8,
            pady=4,
            anchor="w",
            font=("Microsoft YaHei UI", 9),
        )
        self.status_label.grid(row=1, column=0, sticky="ew", pady=(4, 0))

        lower = ttk.PanedWindow(app, orient=tk.HORIZONTAL)
        lower.grid(row=3, column=0, sticky="nsew")
        self.lower = lower

        left_panel = tk.Frame(lower, bg=UI_THEME["panel"], highlightbackground=UI_THEME["border"], highlightthickness=1, width=270)
        right_panel = tk.Frame(lower, bg=UI_THEME["panel"], highlightbackground=UI_THEME["border"], highlightthickness=1)
        self.left_panel = left_panel
        self.right_panel = right_panel
        left_panel.pack_propagate(False)
        lower.add(left_panel, weight=1)
        lower.add(right_panel, weight=7)

        tk.Label(left_panel, text="结果导航", bg=UI_THEME["panel"], fg=UI_THEME["text"], font=("Microsoft YaHei UI", 11, "bold")).pack(anchor=tk.W, padx=12, pady=(10, 3))
        self.left_hint_label = tk.Label(
            left_panel,
            text="左侧选择日志，右侧查看 12 个探头的整体趋势。单击读数，双击进入细节图。",
            bg=UI_THEME["panel"],
            fg=UI_THEME["muted"],
            justify=tk.LEFT,
            wraplength=240,
            font=("Microsoft YaHei UI", 8),
        )
        self.left_hint_label.pack(anchor=tk.W, padx=12)

        self.result_list = tk.Listbox(
            left_panel,
            exportselection=False,
            bg=UI_THEME["card"],
            fg=UI_THEME["text"],
            selectbackground=UI_THEME["accent"],
            selectforeground="#ffffff",
            highlightthickness=0,
            relief=tk.FLAT,
            activestyle="none",
            font=("Microsoft YaHei UI", 9),
        )
        self.result_list.pack(fill=tk.BOTH, expand=True, padx=12, pady=(8, 8))
        self.result_list.bind("<<ListboxSelect>>", self._on_select_result)

        tk.Label(left_panel, text="结果摘要", bg=UI_THEME["panel"], fg=UI_THEME["text"], font=("Microsoft YaHei UI", 10, "bold")).pack(anchor=tk.W, padx=12)
        self.info_text = tk.Text(
            left_panel,
            height=6,
            wrap=tk.WORD,
            bg=UI_THEME["card"],
            fg=UI_THEME["text"],
            insertbackground=UI_THEME["text"],
            relief=tk.FLAT,
            highlightthickness=0,
            padx=14,
            pady=12,
            font=("Consolas", 9),
        )
        self.info_text.pack(fill=tk.X, padx=12, pady=(6, 10))
        self.info_text.insert(
            tk.END,
            "等待解析结果...\n\n完成处理后，这里会显示日志路径、记录数、探头列表和导出文件位置。",
        )
        self.info_text.configure(state=tk.DISABLED)

        preview_header = tk.Frame(right_panel, bg=UI_THEME["panel"])
        preview_header.pack(fill=tk.X, padx=14, pady=(10, 4))
        self.preview_title_label = tk.Label(preview_header, text="曲线预览", bg=UI_THEME["panel"], fg=UI_THEME["text"], font=("Microsoft YaHei UI", 13, "bold"))
        self.preview_title_label.pack(anchor="w")
        self.preview_subtitle_label = tk.Label(
            preview_header,
            text="每个卡片对应一个探头，统一展示时间维度下的距离变化。",
            bg=UI_THEME["panel"],
            fg=UI_THEME["muted"],
            justify=tk.LEFT,
            font=("Microsoft YaHei UI", 8),
        )
        self.preview_subtitle_label.pack(anchor="w", pady=(1, 0))

        canvas_holder = tk.Frame(right_panel, bg=UI_THEME["panel"])
        canvas_holder.pack(fill=tk.BOTH, expand=True, padx=12, pady=(0, 12))
        self.preview_canvas = tk.Canvas(canvas_holder, background=UI_THEME["panel_alt"], highlightthickness=0)
        y_scroll = ttk.Scrollbar(right_panel, orient=tk.VERTICAL, command=self.preview_canvas.yview)
        self.preview_canvas.configure(yscrollcommand=y_scroll.set)
        self.preview_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        y_scroll.pack(in_=canvas_holder, side=tk.RIGHT, fill=tk.Y)

        self.preview_canvas.bind(
            "<Configure>",
            lambda event: self._draw_result(self._selected_result(), canvas_width=max(event.width, 360)),
        )
        self.preview_canvas.bind("<Button-1>", self._on_preview_click)
        self.preview_canvas.bind("<Double-Button-1>", self._on_preview_double_click)
        self._apply_responsive_layout(self.root.winfo_width())

    def _build_metric_tile(self, parent: tk.Frame, column: int, title: str, variable: tk.StringVar) -> None:
        tile = tk.Frame(parent, bg=UI_THEME["card"], highlightbackground=UI_THEME["border"], highlightthickness=1)
        tile.grid(row=0, column=column, sticky="ew", padx=(0 if column == 0 else 8, 0), ipadx=6, ipady=6)
        self.metric_tiles.append(tile)
        tk.Label(tile, text=title, bg=UI_THEME["card"], fg=UI_THEME["muted"], font=("Microsoft YaHei UI", 8)).pack(anchor="w", padx=12, pady=(8, 2))
        tk.Label(tile, textvariable=variable, bg=UI_THEME["card"], fg=UI_THEME["text"], font=("Microsoft YaHei UI", 13, "bold")).pack(anchor="w", padx=12, pady=(0, 8))

    def _on_root_resize(self, event: tk.Event) -> None:
        if event.widget is self.root:
            self._apply_responsive_layout(event.width)

    def _apply_responsive_layout(self, width: int) -> None:
        compact = width < 1120
        narrow = width < 960
        tight = width < 860
        scale = min(max((width - 820) / 540, 0.0), 1.0)
        left_panel_width = int(220 + 80 * scale)
        preview_subtitle_wrap = max(width - left_panel_width - 160, 260)

        self.left_panel.configure(width=left_panel_width)
        self.preview_title_label.configure(font=("Microsoft YaHei UI", 11 if narrow else 13, "bold"))
        self.preview_subtitle_label.configure(font=("Microsoft YaHei UI", 7 if tight else 8), wraplength=preview_subtitle_wrap)
        self.hero_title_label.configure(style="Header.TLabel")
        self.hero_subtitle_label.configure(style="SubHeader.TLabel")
        self.controls_hint.configure(text="选择 DBC、ASC 输入和导出目录。" if not narrow else "选择 DBC、ASC 输入与导出目录")
        self.info_text.configure(height=4 if tight else 5 if narrow else 6)
        self.run_button.configure(text="开始解析" if tight else "开始解析并生成曲线")

        if compact:
            self.hero_badge.grid_configure(row=1, column=0, sticky="w", padx=0, pady=(10, 0))
            self.left_hint_label.configure(wraplength=max(left_panel_width - 28, 180))
        else:
            self.hero_badge.grid_configure(row=0, column=1, sticky="e", padx=(16, 0), pady=0)
            self.left_hint_label.configure(wraplength=max(left_panel_width - 34, 220))

        for index, tile in enumerate(self.metric_tiles):
            tile.grid_forget()
            if narrow:
                tile.grid(row=index, column=0, sticky="ew", pady=(0 if index == 0 else 8, 0))
            else:
                tile.grid(row=0, column=index, sticky="ew", padx=(0 if index == 0 else 8, 0))

        if narrow:
            self.source_frame.grid_configure(row=4, column=0, columnspan=4, sticky="w", padx=10, pady=(2, 0))
            self.source_note_label.grid_configure(row=5, column=0, columnspan=4, sticky="w", padx=10, pady=(0, 6))
            self.source_note_label.configure(wraplength=max(width - 60, 320))
            self.metrics.grid_configure(pady=(6, 6))
            self.controls_card.grid_configure(pady=(0, 8))
            self.controls_title.grid_configure(padx=10, pady=(8, 1))
            if tight:
                self.controls_hint.grid_remove()
            else:
                self.controls_hint.grid()
                self.controls_hint.grid_configure(row=0, column=1, columnspan=2, sticky="e", padx=10, pady=(8, 1))
            self.action_row.grid_configure(row=1, column=3, rowspan=3, padx=(6, 10), pady=3)
            self.status_label.configure(font=("Microsoft YaHei UI", 8))
        else:
            self.source_frame.grid_configure(row=0, column=3, columnspan=1, sticky="e", padx=(4, 10), pady=(3, 1))
            self.source_note_label.grid_configure(row=4, column=0, columnspan=3, sticky="w", padx=14, pady=(0, 5))
            self.source_note_label.configure(wraplength=max(width - 320, 380))
            self.metrics.grid_configure(pady=(8, 8))
            self.controls_card.grid_configure(pady=(0, 10))
            self.controls_title.grid_configure(padx=14, pady=(10, 2))
            self.controls_hint.grid()
            self.controls_hint.grid_configure(row=0, column=1, columnspan=2, sticky="e", padx=10, pady=(8, 2))
            self.action_row.grid_configure(row=1, column=3, rowspan=3, padx=(6, 10), pady=3)
            self.status_label.configure(font=("Microsoft YaHei UI", 9))

        if narrow:
            self.metrics.columnconfigure((0, 1, 2), weight=0)
            self.metrics.columnconfigure(0, weight=1)
            self.status_label.grid_configure(row=1, column=0, columnspan=1, sticky="ew", padx=0, pady=(6, 0))
        else:
            self.metrics.columnconfigure((0, 1, 2), weight=1)
            self.status_label.grid_configure(row=1, column=0, columnspan=1, sticky="ew", padx=0, pady=(6, 0))

    def _set_status(self, text: str, *, tone: str = "info") -> None:
        self.status_var.set(text)
        if tone == "error":
            self.status_label.configure(bg="#fdecec", fg=UI_THEME["danger"])
        elif tone == "success":
            self.status_label.configure(bg="#e9f8ee", fg=UI_THEME["success"])
        else:
            self.status_label.configure(bg=UI_THEME["warm_soft"], fg=UI_THEME["warm"])

    def _on_source_change(self) -> None:
        """切换距离源时同步口径说明；只影响下一次解析，不混排已有结果。"""
        config = get_distance_source_config(self.distance_source_var.get())
        self.source_note_var.set(f"当前口径 · {config.unit_note}：{config.scope_note}")
        if hasattr(self, "status_var"):
            self.status_var.set(f"已选择{config.label}；点击开始解析后按该口径重新导出。")

    def _choose_dbc(self) -> None:
        path = filedialog.askopenfilename(
            title="选择DBC文件",
            filetypes=[("DBC files", "*.dbc"), ("All files", "*.*")],
        )
        if path:
            self.dbc_var.set(path)

    def _choose_input_file(self) -> None:
        path = filedialog.askopenfilename(
            title="选择ASC文件",
            filetypes=[("ASC files", "*.asc"), ("All files", "*.*")],
        )
        if path:
            self.input_var.set(path)

    def _choose_input_dir(self) -> None:
        path = filedialog.askdirectory(title="选择ASC目录")
        if path:
            self.input_var.set(path)

    def _choose_output_dir(self) -> None:
        path = filedialog.askdirectory(title="选择输出目录")
        if path:
            self.output_var.set(path)

    def results_current(self):
        """当前输入与已完成任务一致时，旧结果才可作为当前解析结果。"""
        job = self._current_job
        if not job or job.get('status') != 'completed' or not self._result_job or self._result_job.get('id') != job.get('id'):
            return False
        current = {'input': str(Path(self.input_var.get().strip())), 'dbc': str(Path(self.dbc_var.get().strip())),
                   'output': str(Path(self.output_var.get().strip())), 'distance_source': self.distance_source_var.get()}
        return all(job.get(key) == value for key, value in current.items())

    def _run(self) -> None:
        if self._running:
            return
        dbc = Path(self.dbc_var.get().strip())
        input_path = Path(self.input_var.get().strip())
        output = Path(self.output_var.get().strip())
        distance_source = self.distance_source_var.get()
        try:
            if not self.input_var.get().strip() or not input_path.exists():
                raise ValueError('请选择 ASC 文件或包含 ASC 的目录。')
            if not dbc.is_file():
                raise ValueError('请选择有效的 DBC 文件。')
            if not self.output_var.get().strip():
                raise ValueError('请选择输出目录。')
            from engineering_paths import check_export_path
            check_export_path(output, self.protected_repo())
            if not get_distance_source_config(distance_source).available:
                raise ValueError('该距离源尚未接入，请改选 PDC 内部 / DECE 输出 / 原始回波。')
        except (OSError, ValueError) as exc:
            messagebox.showerror('输入错误', str(exc), parent=self.root)
            return
        protected_repo = self.protected_repo()
        self._current_job = {'id': uuid.uuid4().hex, 'status': 'running', 'input': str(input_path),
                             'dbc': str(dbc), 'output': str(output), 'distance_source': distance_source}
        self._running = True
        self._cancel_event.clear()
        self.run_button.configure(state='disabled')
        self.cancel_button.configure(state='normal')
        self._set_status('正在解析 ASC 并导出距离曲线；无需仿真算法，请稍候。')

        def work():
            try:
                results = process_files(dbc, input_path, output, distance_source=distance_source, protected_repo=protected_repo, cancel_event=self._cancel_event)
                self._messages.put((True, results))
            except Exception as exc:
                self._messages.put((False, str(exc)))
        threading.Thread(target=work, daemon=True, name='probe-distance-export').start()
        self.root.after(100, lambda: self._poll_run(input_path, distance_source))

    def cancel(self) -> None:
        """设置取消标志，保留已生成文件但不当作本次成功结果。"""
        if self._running:
            self._cancel_event.set()
            self.cancel_button.configure(state='disabled')
            self._set_status('\u6b63\u5728\u53d6\u6d88\u8ddd\u79bb\u89e3\u6790\uff0c\u8bf7\u7b49\u5f85\u5f53\u524d\u6587\u4ef6\u5b89\u5168\u7ed3\u675f。', tone='warning')

    def _poll_run(self, input_path, distance_source):
        try:
            ok, value = self._messages.get_nowait()
        except queue.Empty:
            self.root.after(100, lambda: self._poll_run(input_path, distance_source))
            return
        self._running = False
        self.run_button.configure(state='normal')
        self.cancel_button.configure(state='disabled')
        if not ok:
            self._current_job['status'] = 'cancelled' if value == '\u5de5\u7a0b\u5e08\u53d6\u6d88\u8ddd\u79bb\u89e3\u6790' else 'failed'
            if self._current_job['status'] == 'cancelled':
                self._set_status('\u5df2\u53d6\u6d88\u89e3\u6790\uff1b\u9875\u9762\u4fdd\u7559\u4e0a\u4e00\u6279\u7ed3\u679c\u3002', tone='warning')
            else:
                self._set_status('\u5904\u7406\u5931\u8d25\uff1a' + value + '\uff1b\u9875\u9762\u4fdd\u7559\u4e0a\u4e00\u6279\u7ed3\u679c\u3002', tone='error')
                messagebox.showerror('\u5904\u7406\u5931\u8d25', value, parent=self.root)
            return
        self._finish_run(value, input_path, distance_source)

    def _finish_run(self, results, input_path, distance_source):
        if self._current_job is not None:
            self._current_job['status'] = 'completed' if results else 'no_data'
            self._result_job = dict(self._current_job)
        self.results = results
        self.result_list.delete(0, tk.END)
        for result in results:
            self.result_list.insert(tk.END, format_result_list_label(result.asc_path, input_path))

        total_rows = sum(len(result.rows) for result in results)
        self.result_count_var.set(f"{len(results)} 个日志")
        self.record_count_var.set(f"{total_rows} 条记录")

        if results:
            self.result_list.selection_set(0)
            self.result_list.activate(0)
            self._show_result(0)
        else:
            self.selection_var.set("未生成结果")

        source_label = get_distance_source_config(distance_source).label
        self._set_status(f"处理完成，共生成 {len(results)} 个日志结果，当前使用{source_label}。", tone="success")
        if not results:
            self._set_status('未找到可解析的 ASC 文件或该距离源的记录，请检查输入和 DBC 是否匹配。', tone='error')

    def _selected_result(self) -> DecodeResult | None:
        if not self.results:
            return None
        selection = self.result_list.curselection()
        if not selection:
            return None
        return self.results[selection[0]]

    def _on_select_result(self, _event: object) -> None:
        selection = self.result_list.curselection()
        if selection:
            self._show_result(selection[0])

    def _show_result(self, index: int) -> None:
        result = self.results[index]
        self.selection_var.set(result.asc_path.name)
        self.info_text.configure(state=tk.NORMAL)
        self.info_text.delete("1.0", tk.END)
        self.info_text.insert(
            tk.END,
            "\n".join(
                [
                    f"距离源\n  {get_distance_source_config(result.distance_source).label} · {get_distance_source_config(result.distance_source).unit_note}",
                    f"  {get_distance_source_config(result.distance_source).scope_note}",
                    "",
                    f"日志文件\n  {result.asc_path}",
                    "",
                    f"记录数\n  {len(result.rows)}",
                    "",
                    f"探头顺序\n  {', '.join(result.sensor_order)}",
                    "",
                    f"宽表 CSV\n  {result.csv_wide_path}",
                    "",
                    f"按探头 CSV\n  {result.csv_long_path}",
                    "",
                    f"SVG 曲线图\n  {result.svg_path}",
                ]
            ),
        )
        self.info_text.configure(state=tk.DISABLED)
        self._draw_result(result)

    def _draw_result(self, result: DecodeResult | None, canvas_width: int | None = None) -> None:
        self.preview_canvas.delete("all")
        self.chart_regions = []
        if result is None:
            self.preview_canvas.create_text(
                40,
                48,
                anchor="w",
                text="解析完成后将在这里展示 12 探头的整体曲线。",
                font=("Microsoft YaHei UI", 11, "bold"),
                fill=UI_THEME["muted"],
            )
            return

        width = canvas_width or max(self.preview_canvas.winfo_width(), 360)
        narrow = width < 760
        compact = width < 980
        usable_width = max(width - 48, 280)
        columns = max(1, min(4, int(usable_width // 280)))
        outer_margin = 18 if narrow else 28
        chart_width = max((width - outer_margin * 2) / columns, 240)
        chart_height = 196 if narrow else 212 if compact else 236
        header_height = 118 if narrow else 98 if compact else 112
        row_count = math.ceil(len(result.sensor_order) / columns)
        total_height = header_height + row_count * chart_height + 32
        header_card_height = 88 if narrow else 72
        title_font_size = 12 if narrow else 14 if compact else 16
        subtitle_font_size = 8 if narrow else 9
        legend_font_size = 7 if narrow else 9
        header_right_width = max(width * 0.34, 180)
        header_left_width = max(width - outer_margin * 2 - header_right_width - 56, 180)

        draw_canvas_card(
            self.preview_canvas,
            outer_margin,
            20,
            width - outer_margin * 2 - 12,
            header_card_height,
            fill=UI_THEME["card"],
            outline=UI_THEME["border"],
        )

        self.preview_canvas.create_text(
            outer_margin + 18,
            34 if narrow else 46,
            anchor="w",
            text=f"{result.asc_path.name} - 12探头距离曲线（{get_distance_source_config(result.distance_source).short_label}）",
            width=header_left_width,
            font=("Microsoft YaHei UI", title_font_size, "bold"),
            fill=UI_THEME["text"],
        )
        self.preview_canvas.create_text(
            outer_margin + 18,
            66 if narrow else 72,
            anchor="w",
            text=f"共 {len(result.rows)} 条记录，点击卡片查看读数，双击可进入单探头详情视图。",
            width=header_left_width,
            font=("Microsoft YaHei UI", subtitle_font_size),
            fill=UI_THEME["muted"],
        )
        self.preview_canvas.create_text(
            width - outer_margin - 24,
            54 if narrow else 58,
            anchor="e",
            text="FLS / FL / FML / FMR / FR / FRS / RLS / RL / RML / RMR / RR / RRS",
            width=header_right_width,
            justify=tk.RIGHT,
            font=("Microsoft YaHei UI", legend_font_size, "bold"),
            fill=UI_THEME["accent_strong"],
        )

        time_values = [float(row["time_s"]) for row in result.rows] if result.rows else [0.0, 1.0]
        x_min = min(time_values)
        x_max = max(time_values)
        if x_min == x_max:
            x_max = x_min + 1.0

        for index, sensor in enumerate(result.sensor_order):
            column = index % columns
            row = index // columns
            chart_left = outer_margin + column * chart_width
            chart_top = header_height + row * chart_height
            self._draw_single_chart(
                result.rows,
                sensor,
                chart_left,
                chart_top,
                chart_width - 18,
                chart_height - 18,
                x_min,
                x_max,
            )

        self.preview_canvas.configure(scrollregion=(0, 0, width, total_height))

    def _draw_single_chart(
        self,
        rows: list[dict[str, object]],
        sensor: str,
        left: float,
        top: float,
        width: float,
        height: float,
        x_min: float,
        x_max: float,
    ) -> None:
        inner_left = 56
        inner_right = 14
        inner_top = 38
        inner_bottom = 32
        plot_left = left + inner_left
        plot_top = top + inner_top
        plot_width = width - inner_left - inner_right
        plot_height = height - inner_top - inner_bottom

        draw_canvas_card(self.preview_canvas, left, top, width, height, fill=UI_THEME["card"], outline=UI_THEME["border"])
        self.preview_canvas.create_rectangle(left, top, left + width, top + 10, fill=UI_THEME["accent"], outline="")
        self.preview_canvas.create_rectangle(plot_left, plot_top, plot_left + plot_width, plot_top + plot_height, fill=UI_THEME["card"], outline="")
        self.preview_canvas.create_text(left + 16, top + 24, anchor="w", text=sensor, font=("Microsoft YaHei UI", 11, "bold"), fill=UI_THEME["text"])

        all_points = sensor_points_from_rows(rows, sensor)
        plot_points, overflow_points = split_plot_and_overflow_points(all_points)
        overflow_ranges = overflow_ranges_from_points(all_points)
        points = downsample(plot_points, max_points=1200)
        if not all_points:
            self.preview_canvas.create_text(left + 16, top + 54, anchor="w", text="No data", fill=UI_THEME["muted"], font=("Microsoft YaHei UI", 10, "bold"))
            self.preview_canvas.create_text(left + 16, top + 76, anchor="w", text="当前日志中未捕获到该探头的有效距离样本。", fill=UI_THEME["muted"], font=("Microsoft YaHei UI", 9))
            return

        y_min, y_max = compute_display_y_range(points)
        valid_values = [distance for _, distance in plot_points]
        valid_min_text = format_value(round(min(valid_values), 2)) if valid_values else "--"
        valid_max_text = format_value(round(max(valid_values), 2)) if valid_values else "--"
        self.preview_canvas.create_text(
            left + width - 16,
            top + 24,
            anchor="e",
            text=f"min {valid_min_text} cm   max {valid_max_text} cm",
            font=("Microsoft YaHei UI", 8),
            fill=UI_THEME["muted"],
        )
        if overflow_points:
            self.preview_canvas.create_text(
                left + width - 16,
                top + 40,
                anchor="e",
                text=f"511红色色块 × {len(overflow_points)}",
                font=("Microsoft YaHei UI", 8, "bold"),
                fill="#d9363e",
            )

        for y_value in (y_min, (y_min + y_max) / 2, y_max):
            y_pos = plot_top + plot_height - ((y_value - y_min) / (y_max - y_min)) * plot_height
            self.preview_canvas.create_line(plot_left, y_pos, plot_left + plot_width, y_pos, fill=UI_THEME["grid"], dash=(3, 3))
            self.preview_canvas.create_text(left + 10, y_pos, anchor="w", text=format_value(round(y_value, 2)), font=("Segoe UI", 8), fill=UI_THEME["muted"])

        for x_value in (x_min, (x_min + x_max) / 2, x_max):
            x_pos = plot_left + ((x_value - x_min) / (x_max - x_min)) * plot_width
            self.preview_canvas.create_line(x_pos, plot_top, x_pos, plot_top + plot_height, fill=UI_THEME["grid"], dash=(3, 3))
            self.preview_canvas.create_text(x_pos, plot_top + plot_height + 14, anchor="n", text=format_value(round(x_value, 2)), font=("Segoe UI", 8), fill=UI_THEME["muted"])

        self.preview_canvas.create_line(plot_left, plot_top + plot_height, plot_left + plot_width, plot_top + plot_height, fill=UI_THEME["muted"])
        self.preview_canvas.create_line(plot_left, plot_top, plot_left, plot_top + plot_height, fill=UI_THEME["muted"])
        self.preview_canvas.create_text(plot_left, top + height - 8, anchor="w", text="time_s", font=("Segoe UI", 8), fill=UI_THEME["muted"])
        self.preview_canvas.create_text(plot_left + plot_width, top + 14, anchor="e", text="cm", font=("Segoe UI", 8), fill=UI_THEME["muted"])

        x_span = x_max - x_min or 1.0
        block_top = plot_top + 2
        block_bottom = plot_top + plot_height - 2
        for range_start, range_end, _range_max, _range_count in overflow_ranges:
            start_x = plot_left + ((range_start - x_min) / x_span) * plot_width
            end_x = plot_left + ((range_end - x_min) / x_span) * plot_width
            start_x = max(plot_left + 1, min(start_x, plot_left + plot_width - 1))
            end_x = max(plot_left + 1, min(end_x, plot_left + plot_width - 1))
            if end_x < start_x:
                start_x, end_x = end_x, start_x
            if end_x - start_x < 4:
                center_x = (start_x + end_x) / 2
                start_x = max(plot_left + 1, center_x - 2)
                end_x = min(plot_left + plot_width - 1, center_x + 2)
            self.preview_canvas.create_rectangle(
                start_x,
                block_top,
                end_x,
                block_bottom,
                fill="#f8d2d2",
                outline="",
            )

        flat_points: list[float] = []
        line_points: list[tuple[float, float]] = []
        y_span = y_max - y_min or 1.0
        for time_value, distance in points:
            x_pos = plot_left + ((time_value - x_min) / x_span) * plot_width
            y_pos = plot_top + plot_height - ((distance - y_min) / y_span) * plot_height
            flat_points.extend([x_pos, y_pos])
            line_points.append((x_pos, y_pos))
        if len(line_points) > 1:
            area_points = [line_points[0][0], plot_top + plot_height]
            for x_pos, y_pos in line_points:
                area_points.extend([x_pos, y_pos])
            area_points.extend([line_points[-1][0], plot_top + plot_height])
            self.preview_canvas.create_polygon(*area_points, fill=UI_THEME["accent_soft"], outline="")
            self.preview_canvas.create_line(*flat_points, fill=UI_THEME["line"], width=2, smooth=False)
        elif line_points:
            point_x, point_y = line_points[0]
            self.preview_canvas.create_oval(point_x - 3, point_y - 3, point_x + 3, point_y + 3, fill=UI_THEME["line"], outline="")
        self.preview_canvas.create_text(
            left + width - 8,
            top + height - 8,
            anchor="e",
            text="双击放大",
            font=("Segoe UI", 8, "bold"),
            fill=UI_THEME["accent_strong"],
        )
        self.chart_regions.append(
            ChartHitRegion(
                sensor=sensor,
                left=left,
                top=top,
                width=width,
                height=height,
                plot_left=plot_left,
                plot_top=plot_top,
                plot_width=plot_width,
                plot_height=plot_height,
                x_min=x_min,
                x_max=x_max,
                y_min=y_min,
                y_max=y_max,
                points=all_points,
            )
        )

    def _region_at(self, x_pos: float, y_pos: float) -> ChartHitRegion | None:
        for region in self.chart_regions:
            if region.left <= x_pos <= region.left + region.width and region.top <= y_pos <= region.top + region.height:
                return region
        return None

    def _on_preview_click(self, event: tk.Event) -> None:
        region = self._region_at(self.preview_canvas.canvasx(event.x), self.preview_canvas.canvasy(event.y))
        if region is None or not region.points:
            return

        click_x = self.preview_canvas.canvasx(event.x)
        ratio = min(max((click_x - region.plot_left) / max(region.plot_width, 1.0), 0.0), 1.0)
        target_x = region.x_min + ratio * (region.x_max - region.x_min)
        time_value, distance = nearest_point(region.points, target_x)
        self._set_status(
            f"{region.sensor}: time_s={format_value(round(time_value, 6))}, distance_cm={format_value(round(distance, 3))}"
            + ("（511红色色块）" if distance > MAX_PLOT_DISTANCE_CM else ""),
            tone="info",
        )

    def _on_preview_double_click(self, event: tk.Event) -> None:
        region = self._region_at(self.preview_canvas.canvasx(event.x), self.preview_canvas.canvasy(event.y))
        result = self._selected_result()
        if region is not None and result is not None:
            ChartDetailWindow(self.root, result, region.sensor)


class ChartDetailWindow:
    def __init__(self, parent: tk.Tk, result: DecodeResult, sensor: str) -> None:
        self.result = result
        self.sensor = sensor
        self.points = sensor_points_from_rows(result.rows, sensor)
        self.plot_points, self.overflow_points = split_plot_and_overflow_points(self.points)

        self.window = tk.Toplevel(parent)
        self.window.configure(background=UI_THEME["bg"])
        self.window.title(f"{sensor} 曲线详情 - {result.asc_path.name}")
        configure_window_size(
            self.window,
            preferred_width=1180,
            preferred_height=760,
            min_width=700,
            min_height=520,
            width_ratio=0.82,
            height_ratio=0.82,
        )

        self.status_var = tk.StringVar(value="滚轮缩放，悬停可查看距离；曲线中的红色色块表示 511 / 超量程，且不参与纵轴缩放。")
        self.x_min = min(point[0] for point in self.points) if self.points else 0.0
        self.x_max = max(point[0] for point in self.points) if self.points else 1.0
        if self.x_min == self.x_max:
            self.x_max = self.x_min + 1.0
        self.base_x_min = self.x_min
        self.base_x_max = self.x_max
        self.marker_items: list[int] = []
        self.plot_bounds: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
        self.visible_y_range: tuple[float, float] = (0.0, 1.0)

        self._build_layout()
        self._redraw()

    def _build_layout(self) -> None:
        shell = ttk.Frame(self.window, style="App.TFrame", padding=(18, 18, 18, 18))
        shell.pack(fill=tk.BOTH, expand=True)
        shell.rowconfigure(1, weight=1)
        shell.columnconfigure(0, weight=1)

        toolbar = tk.Frame(shell, bg=UI_THEME["panel"], highlightbackground=UI_THEME["border"], highlightthickness=1)
        toolbar.grid(row=0, column=0, sticky="ew", pady=(0, 14))
        toolbar.columnconfigure(1, weight=1)

        title_block = tk.Frame(toolbar, bg=UI_THEME["panel"])
        title_block.grid(row=0, column=0, sticky="w", padx=16, pady=14)
        tk.Label(title_block, text=f"{self.sensor} 单探头详情", bg=UI_THEME["panel"], fg=UI_THEME["text"], font=("Microsoft YaHei UI", 14, "bold")).pack(anchor="w")
        tk.Label(
            title_block,
            text=f"{self.result.asc_path.name} · 鼠标滚轮缩放，悬停即可读取距离",
            bg=UI_THEME["panel"],
            fg=UI_THEME["muted"],
            font=("Microsoft YaHei UI", 9),
        ).pack(anchor="w", pady=(4, 0))

        action_bar = ttk.Frame(toolbar, style="Panel.TFrame")
        action_bar.grid(row=0, column=1, sticky="e", padx=16)
        ttk.Button(action_bar, text="放大", style="Secondary.TButton", command=lambda: self._zoom(0.8)).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(action_bar, text="缩小", style="Secondary.TButton", command=lambda: self._zoom(1.25)).pack(side=tk.LEFT, padx=6)
        ttk.Button(action_bar, text="重置", style="Primary.TButton", command=self._reset_zoom).pack(side=tk.LEFT, padx=(6, 0))

        self.detail_status_label = tk.Label(
            toolbar,
            textvariable=self.status_var,
            bg=UI_THEME["accent_soft"],
            fg=UI_THEME["accent_strong"],
            padx=12,
            pady=8,
            anchor="w",
            font=("Microsoft YaHei UI", 9),
        )
        self.detail_status_label.grid(row=1, column=0, columnspan=2, sticky="ew", padx=16, pady=(0, 14))

        canvas_frame = tk.Frame(shell, bg=UI_THEME["panel"], highlightbackground=UI_THEME["border"], highlightthickness=1)
        canvas_frame.grid(row=1, column=0, sticky="nsew")
        self.canvas = tk.Canvas(canvas_frame, background=UI_THEME["panel_alt"], highlightthickness=0)
        x_scroll = ttk.Scrollbar(canvas_frame, orient=tk.HORIZONTAL, command=self.canvas.xview)
        y_scroll = ttk.Scrollbar(canvas_frame, orient=tk.VERTICAL, command=self.canvas.yview)
        self.canvas.configure(xscrollcommand=x_scroll.set, yscrollcommand=y_scroll.set)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        y_scroll.grid(row=0, column=1, sticky="ns")
        x_scroll.grid(row=1, column=0, sticky="ew")
        canvas_frame.rowconfigure(0, weight=1)
        canvas_frame.columnconfigure(0, weight=1)

        self.canvas.bind("<Configure>", lambda _event: self._redraw())
        self.canvas.bind("<Motion>", self._on_hover)
        self.canvas.bind("<Leave>", self._on_leave)
        self.canvas.bind("<MouseWheel>", self._on_mousewheel)

    def _visible_points(self, source_points: list[tuple[float, float]]) -> list[tuple[float, float]]:
        visible = [point for point in source_points if self.x_min <= point[0] <= self.x_max]
        return visible or source_points

    def _redraw(self) -> None:
        self.canvas.delete("all")
        width = max(self.canvas.winfo_width(), 420)
        height = max(self.canvas.winfo_height(), 320)
        left = 84
        top = 68
        right = 42
        bottom = 76
        plot_left = left
        plot_top = top
        plot_width = width - left - right
        plot_height = height - top - bottom
        self.plot_bounds = (plot_left, plot_top, plot_width, plot_height)

        draw_canvas_card(
            self.canvas,
            22,
            20,
            width - 44,
            height - 40,
            fill=UI_THEME["card"],
            outline=UI_THEME["border"],
        )
        self.canvas.create_text(left, 36, anchor="w", text=f"{self.sensor} 距离曲线详情", font=("Microsoft YaHei UI", 16, "bold"), fill=UI_THEME["text"])
        self.canvas.create_text(left, 56, anchor="w", text="支持滚轮缩放、重置视图和点击读数；曲线中的红色色块表示 511 / 超量程。", font=("Microsoft YaHei UI", 9), fill=UI_THEME["muted"])
        self.canvas.create_rectangle(plot_left, plot_top, plot_left + plot_width, plot_top + plot_height, outline=UI_THEME["border"], fill=UI_THEME["card"])

        visible_plot_points = downsample(self._visible_points(self.plot_points), max_points=2500)
        visible_all_points = self._visible_points(self.points)
        visible_overflow_points = [point for point in visible_all_points if point[1] > MAX_PLOT_DISTANCE_CM]
        visible_overflow_ranges = overflow_ranges_from_points(visible_all_points)
        visible_valid_values = [distance for _, distance in visible_plot_points]
        if not visible_all_points:
            self.canvas.create_text(left, top + 24, anchor="w", text="No data", fill=UI_THEME["muted"], font=("Microsoft YaHei UI", 10, "bold"))
            return

        y_min, y_max = compute_display_y_range(visible_plot_points)
        self.visible_y_range = (y_min, y_max)
        for y_value in (y_min, (y_min + y_max) / 2, y_max):
            y_pos = plot_top + plot_height - ((y_value - y_min) / (y_max - y_min)) * plot_height
            self.canvas.create_line(plot_left, y_pos, plot_left + plot_width, y_pos, fill=UI_THEME["grid"], dash=(3, 3))
            self.canvas.create_text(18, y_pos, anchor="w", text=format_value(round(y_value, 2)), font=("Segoe UI", 9), fill=UI_THEME["muted"])

        for x_value in (self.x_min, (self.x_min + self.x_max) / 2, self.x_max):
            x_pos = plot_left + ((x_value - self.x_min) / (self.x_max - self.x_min)) * plot_width
            self.canvas.create_line(x_pos, plot_top, x_pos, plot_top + plot_height, fill=UI_THEME["grid"], dash=(3, 3))
            self.canvas.create_text(x_pos, plot_top + plot_height + 18, anchor="n", text=format_value(round(x_value, 3)), font=("Segoe UI", 9), fill=UI_THEME["muted"])

        self.canvas.create_line(plot_left, plot_top + plot_height, plot_left + plot_width, plot_top + plot_height, fill=UI_THEME["muted"])
        self.canvas.create_line(plot_left, plot_top, plot_left, plot_top + plot_height, fill=UI_THEME["muted"])
        self.canvas.create_text(plot_left, plot_top + plot_height + 42, anchor="w", text="time_s", font=("Segoe UI", 9), fill=UI_THEME["muted"])
        self.canvas.create_text(plot_left + plot_width, plot_top - 28, anchor="e", text="cm", font=("Segoe UI", 9), fill=UI_THEME["muted"])

        x_span = self.x_max - self.x_min or 1.0
        block_top = plot_top + 2
        block_bottom = plot_top + plot_height - 2
        for range_start, range_end, _range_max, _range_count in visible_overflow_ranges:
            start_x = plot_left + ((range_start - self.x_min) / x_span) * plot_width
            end_x = plot_left + ((range_end - self.x_min) / x_span) * plot_width
            start_x = max(plot_left + 1, min(start_x, plot_left + plot_width - 1))
            end_x = max(plot_left + 1, min(end_x, plot_left + plot_width - 1))
            if end_x < start_x:
                start_x, end_x = end_x, start_x
            if end_x - start_x < 4:
                center_x = (start_x + end_x) / 2
                start_x = max(plot_left + 1, center_x - 2)
                end_x = min(plot_left + plot_width - 1, center_x + 2)
            self.canvas.create_rectangle(
                start_x,
                block_top,
                end_x,
                block_bottom,
                fill="#f8d2d2",
                outline="",
            )
        if visible_overflow_points:
            self.canvas.create_text(
                plot_left + plot_width - 8,
                plot_top + 14,
                anchor="e",
                text=f"511红色色块 × {len(visible_overflow_points)}",
                font=("Segoe UI", 10, "bold"),
                fill="#b42318",
            )
        y_span = y_max - y_min or 1.0
        flat_points: list[float] = []
        line_points: list[tuple[float, float]] = []
        for time_value, distance in visible_plot_points:
            x_pos = plot_left + ((time_value - self.x_min) / x_span) * plot_width
            y_pos = plot_top + plot_height - ((distance - y_min) / y_span) * plot_height
            flat_points.extend([x_pos, y_pos])
            line_points.append((x_pos, y_pos))

        if len(line_points) > 1:
            area_points = [line_points[0][0], plot_top + plot_height]
            for x_pos, y_pos in line_points:
                area_points.extend([x_pos, y_pos])
            area_points.extend([line_points[-1][0], plot_top + plot_height])
            self.canvas.create_polygon(*area_points, fill=UI_THEME["accent_soft"], outline="")
            self.canvas.create_line(*flat_points, fill=UI_THEME["line"], width=2)
        elif line_points:
            point_x, point_y = line_points[0]
            self.canvas.create_oval(point_x - 3, point_y - 3, point_x + 3, point_y + 3, fill=UI_THEME["line"], outline="")
        valid_min_text = format_value(round(min(visible_valid_values), 2)) if visible_valid_values else "--"
        valid_max_text = format_value(round(max(visible_valid_values), 2)) if visible_valid_values else "--"
        self.canvas.create_text(
            plot_left + plot_width,
            plot_top - 8,
            anchor="e",
            text=f"min {valid_min_text} cm   max {valid_max_text} cm",
            font=("Segoe UI", 9),
            fill=UI_THEME["muted"],
        )
        self.canvas.create_text(
            plot_left + plot_width,
            plot_top + plot_height + 42,
            anchor="e",
            text="鼠标滚轮缩放，悬停读数",
            font=("Segoe UI", 9, "bold"),
            fill=UI_THEME["accent_strong"],
        )
        self.canvas.configure(scrollregion=(0, 0, width, height))

    def _zoom(self, factor: float, center_x: float | None = None) -> None:
        center = center_x if center_x is not None else (self.x_min + self.x_max) / 2
        span = (self.x_max - self.x_min) * factor
        base_span = self.base_x_max - self.base_x_min
        span = max(base_span / 200, min(span, base_span))
        half = span / 2
        self.x_min = max(self.base_x_min, center - half)
        self.x_max = min(self.base_x_max, center + half)
        if self.x_max - self.x_min < span:
            if self.x_min <= self.base_x_min:
                self.x_max = min(self.base_x_max, self.x_min + span)
            if self.x_max >= self.base_x_max:
                self.x_min = max(self.base_x_min, self.x_max - span)
        self._redraw()

    def _reset_zoom(self) -> None:
        self.x_min = self.base_x_min
        self.x_max = self.base_x_max
        self.status_var.set("已重置到全量视图，悬停可查看距离；曲线中的红色色块表示 511 / 超量程。")
        self.detail_status_label.configure(bg=UI_THEME["accent_soft"], fg=UI_THEME["accent_strong"])
        self._clear_marker()
        self._redraw()

    def _on_mousewheel(self, event: tk.Event) -> None:
        plot_left, _plot_top, plot_width, _plot_height = self.plot_bounds
        cursor_x = self.canvas.canvasx(event.x)
        ratio = min(max((cursor_x - plot_left) / max(plot_width, 1.0), 0.0), 1.0)
        center_x = self.x_min + ratio * (self.x_max - self.x_min)
        self._zoom(0.8 if event.delta > 0 else 1.25, center_x=center_x)

    def _clear_marker(self) -> None:
        for item in self.marker_items:
            self.canvas.delete(item)
        self.marker_items = []

    def _update_marker(self, time_value: float, distance: float) -> None:
        plot_left, plot_top, plot_width, plot_height = self.plot_bounds
        y_min, y_max = self.visible_y_range
        point_x = plot_left + ((time_value - self.x_min) / max(self.x_max - self.x_min, 1e-9)) * plot_width
        if distance > MAX_PLOT_DISTANCE_CM:
            point_y = plot_top + plot_height / 2
        else:
            point_y = plot_top + plot_height - ((distance - y_min) / max(y_max - y_min, 1e-9)) * plot_height

        label_anchor = "w"
        label_x = point_x + 10
        if point_x > plot_left + plot_width * 0.72:
            label_anchor = "e"
            label_x = point_x - 10

        label_y = point_y - 10
        if label_y < plot_top + 10:
            label_y = point_y + 14

        self._clear_marker()
        marker_shape = (
            self.canvas.create_rectangle(point_x - 5, point_y - 5, point_x + 5, point_y + 5, fill="#ff4d4f", outline="#ffffff", width=1)
            if distance > MAX_PLOT_DISTANCE_CM
            else self.canvas.create_oval(point_x - 4, point_y - 4, point_x + 4, point_y + 4, fill="#ff4d4f", outline="")
        )
        self.marker_items = [
            marker_shape,
            self.canvas.create_text(
                label_x,
                label_y,
                anchor=label_anchor,
                text=(
                    f"time_s={format_value(round(time_value, 6))}, distance_cm={format_value(round(distance, 3))}"
                    + (" (511红色色块)" if distance > MAX_PLOT_DISTANCE_CM else "")
                ),
                font=("Segoe UI", 9, "bold"),
                fill="#d9363e",
            ),
        ]
        self.status_var.set(
            f"{self.sensor}: time_s={format_value(round(time_value, 6))}, distance_cm={format_value(round(distance, 3))}"
            + ("（511红色色块，未参与纵轴缩放）" if distance > MAX_PLOT_DISTANCE_CM else "")
        )
        self.detail_status_label.configure(bg="#fff3cd", fg="#9a6700")

    def _on_hover(self, event: tk.Event) -> None:
        plot_left, plot_top, plot_width, plot_height = self.plot_bounds
        hover_x = self.canvas.canvasx(event.x)
        hover_y = self.canvas.canvasy(event.y)

        if not (plot_left <= hover_x <= plot_left + plot_width and plot_top <= hover_y <= plot_top + plot_height):
            self._on_leave(event)
            return

        ratio = min(max((hover_x - plot_left) / max(plot_width, 1.0), 0.0), 1.0)
        target_x = self.x_min + ratio * (self.x_max - self.x_min)
        visible_points = self._visible_points(self.points)
        time_value, distance = nearest_point(visible_points, target_x)
        self._update_marker(time_value, distance)

    def _on_leave(self, _event: tk.Event) -> None:
        self._clear_marker()
        self.status_var.set("滚轮缩放，悬停可查看距离；曲线中的红色色块表示 511 / 超量程。")
        self.detail_status_label.configure(bg=UI_THEME["accent_soft"], fg=UI_THEME["accent_strong"])


def run_cli(args: argparse.Namespace) -> None:
    results = process_files(args.dbc, args.input, args.output_dir, distance_source=args.distance_source)
    for result in results:
        print(f"[OK] {result.asc_path}")
        print(f"     source   : {get_distance_source_config(result.distance_source).label}")
        print(f"     rows     : {len(result.rows)}")
        print(f"     wide csv : {result.csv_wide_path}")
        print(f"     by probe : {result.csv_long_path}")
        print(f"     svg      : {result.svg_path}")
        if args.print_table and args.input.is_file():
            print_table(result.sensor_order, result.rows)


def run_gui() -> None:
    root = tk.Tk()
    ProbeDistanceGui(root)
    root.mainloop()


def main() -> None:
    args = parse_args()
    if args.gui or len(sys.argv) == 1:
        run_gui()
        return
    run_cli(args)


if __name__ == "__main__":
    main()
