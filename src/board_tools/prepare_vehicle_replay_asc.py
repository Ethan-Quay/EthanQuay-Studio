# -*- coding: utf-8 -*-
"""将旧EthanQuay实车ASC转换为当前PDC仿真可消费的输入时序。

作者：阙华庭（Ethan Quay）

设计边界：
1. 0x6F3与0x6F4～0x6FF的原始Payload逐字节保留，不通过DBC重新编码；
2. 丢弃旧平台应用层输出，避免旧8字节0x300污染当前64字节输出合同；
3. 0x401是当前仿真专用状态/20ms触发帧，受控假设会写入manifest，不能当作实车原始报文；
4. 0x300零Payload仅作为仿真输出回填槽，不作为算法输入。
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: board_tools/prepare_vehicle_replay_asc.py
from __future__ import annotations

import argparse
import collections
import dataclasses
import hashlib
import json
import math
import re
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, MutableMapping, Sequence

import cantools

VEHICLE_ID = 0x6F3
RAW_IDS = tuple(range(0x6F4, 0x700))
REQUIRED_SOURCE_IDS = (VEHICLE_ID, *RAW_IDS)
TRIGGER_ID = 0x401
OUTPUT_SLOT_ID = 0x300
ASC_LINE_RE = re.compile(
    r"^\s*(\d+(?:\.\d+)?)\s+CANFD\s+(\d+)\s+([0-9A-Fa-f]+)\s+"
    r"(Rx|Tx)\s+\d+\s+\d+\s+d\s+(\d+)\s+(\d+)\s+(.*)$"
)
SENSOR_STATUS_SIGNALS = {
    0x6F4: "FlsSta",
    0x6F5: "FlSta",
    0x6F6: "FmlSta",
    0x6F7: "FmrSta",
    0x6F8: "FrSta",
    0x6F9: "FrsSta",
    0x6FA: "RrsSta",
    0x6FB: "RrSta",
    0x6FC: "RmrSta",
    0x6FD: "RmlSta",
    0x6FE: "RlSta",
    0x6FF: "RlsSta",
}
COVERED_SIGNAL_BY_RAW_ID = {
    0x6F4: "FLS_Covered_Flag",
    0x6F5: "FL_Covered_Flag",
    0x6F6: "FML_Covered_Flag",
    0x6F7: "FMR_Covered_Flag",
    0x6F8: "FR_Covered_Flag",
    0x6F9: "FRS_Covered_Flag",
    0x6FA: "RRS_Covered_Flag",
    0x6FB: "RR_Covered_Flag",
    0x6FC: "RMR_Covered_Flag",
    0x6FD: "RML_Covered_Flag",
    0x6FE: "RL_Covered_Flag",
    0x6FF: "RLS_Covered_Flag",
}


@dataclasses.dataclass(frozen=True)
class AscFrame:
    """保存一个ASC数据帧；时间单位为秒，Payload保持源文件原始字节。"""

    timestamp_s: float
    frame_id: int
    payload: bytes


def sha256_file(path: Path) -> str:
    """计算输入文件SHA256，用于保证回灌来源可追溯。"""

    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest().upper()


def parse_asc(path: Path) -> List[AscFrame]:
    """解析Vector 7.0风格CAN FD ASC；异常数据行直接报错，不静默伪造。"""

    frames: List[AscFrame] = []
    previous_time = -1.0
    with path.open("r", encoding="latin1", errors="strict") as stream:
        for line_number, line in enumerate(stream, 1):
            if not line[:1].isdigit():
                continue
            match = ASC_LINE_RE.match(line)
            if match is None:
                raise ValueError(f"第{line_number}行不是支持的CAN FD ASC格式")
            timestamp_s = float(match.group(1))
            frame_id = int(match.group(3), 16)
            payload_length = int(match.group(6))
            tokens = match.group(7).split()
            if len(tokens) < payload_length:
                raise ValueError(
                    f"第{line_number}行0x{frame_id:X}声明{payload_length}字节，实际仅{len(tokens)}字节"
                )
            payload = bytes(int(token, 16) for token in tokens[:payload_length])
            if timestamp_s < previous_time:
                raise ValueError(f"第{line_number}行时间戳倒退")
            previous_time = timestamp_s
            frames.append(AscFrame(timestamp_s, frame_id, payload))
    if not frames:
        raise ValueError("ASC中没有可解析数据帧")
    return frames


def format_frame(frame: AscFrame) -> str:
    """输出当前仿真兼容的64字节CAN FD数据行；短Payload使用零补齐。"""

    if len(frame.payload) > 64:
        raise ValueError(f"0x{frame.frame_id:X} Payload超过64字节")
    payload = frame.payload + bytes(64 - len(frame.payload))
    data = " ".join(f"{value:02X}" for value in payload)
    return (
        f"{frame.timestamp_s:09.6f} CANFD 1 {frame.frame_id:X} Rx "
        f"1 0 d 15 64 {data}\n"
    )


def sensor_status_from_raw(decoded: Mapping[str, object], covered: bool) -> int:
    """把实车原始探头状态映射到0x401状态：0正常、1故障、2遮挡。"""

    if covered:
        return 2
    work_status = int(decoded.get("SnsWorkSts", 3))
    error_type = int(decoded.get("SnsErrorType", 0))
    if work_status == 2:
        return 2
    if work_status != 0 or error_type != 0:
        return 1
    return 0


def vehicle_motion_state(vehicle: Mapping[str, object]) -> int:
    """按实车车速和左右后轮方向生成0x401运动状态，仅用于状态机输入。"""

    speed = int(vehicle.get("Car_Spd", 0))
    left_dir = int(vehicle.get("Car_RL_Wheel_Dir", 0))
    right_dir = int(vehicle.get("Car_RR_Wheel_Dir", 0))
    if speed == 0 or (left_dir == 0 and right_dir == 0):
        return 1  # StandStillVal1
    if left_dir == 1 or right_dir == 1:
        return 4  # RollgFwdVal1
    if left_dir == 2 or right_dir == 2:
        return 6  # RollgBackwVal1
    return 0  # Unknown


def build_trigger_payload(
    trigger_message,
    vehicle: Mapping[str, object],
    raw_status: Mapping[int, int],
) -> bytes:
    """构造当前0x401状态/触发Payload；受控假设由manifest显式记录。"""

    signals: MutableMapping[str, object] = {
        signal.name: 0 for signal in trigger_message.signals
    }
    signals.update(
        {
            "CarModSts1": 0,              # 正常车辆模式
            "PowerModeState": 0xD,        # 当前源码VMM_USG_MODE_DRVG；旧ASC没有该源信号
            "VehicleSpeedVaild": 1,       # 依据连续车速/轮速动态判为有效
            "GearE2e": 0,                 # 依据连续挡位更新判为未丢失
            "VehicleSpeedE2e": 0,         # 依据连续车速更新判为未丢失
            "PASWorkSta": 0,              # 6F3 PAS激活且12路无错误
            "SceneModSeld": 0,
            "CarConfigParams_isValid": 0,
            "CarConfig_VehType": 0xFF,    # 车型合同不同，明确保持无效
            "VehMtnSt": vehicle_motion_state(vehicle),
            "Apa_Sts_From_ADS": min(int(vehicle.get("Car_APA_Status", 0)), 15),
            "SuspFailr": 0,
        }
    )
    for raw_id, signal_name in SENSOR_STATUS_SIGNALS.items():
        signals[signal_name] = int(raw_status.get(raw_id, 1))
    return trigger_message.encode(signals, strict=True)


def prepare_replay(source: Path, dbc_path: Path, output: Path, manifest_path: Path) -> dict:
    """生成输入保真、输出隔离且带20ms触发节拍的ASC和审计清单。"""

    frames = parse_asc(source)
    source_counts = collections.Counter(frame.frame_id for frame in frames)
    missing = [frame_id for frame_id in REQUIRED_SOURCE_IDS if source_counts[frame_id] == 0]
    if missing:
        raise ValueError("缺少实车输入ID: " + ", ".join(f"0x{x:X}" for x in missing))
    invalid_lengths = [
        (frame.frame_id, len(frame.payload))
        for frame in frames
        if frame.frame_id in REQUIRED_SOURCE_IDS and len(frame.payload) != 64
    ]
    if invalid_lengths:
        raise ValueError(f"输入帧不是64字节: {invalid_lengths[:10]}")

    database = cantools.database.load_file(str(dbc_path), strict=False)
    vehicle_message = database.get_message_by_frame_id(VEHICLE_ID)
    raw_messages = {
        frame_id: database.get_message_by_frame_id(frame_id) for frame_id in RAW_IDS
    }
    trigger_message = database.get_message_by_frame_id(TRIGGER_ID)

    input_frames = [frame for frame in frames if frame.frame_id in REQUIRED_SOURCE_IDS]
    first_seen = {
        frame_id: next(frame.timestamp_s for frame in input_frames if frame.frame_id == frame_id)
        for frame_id in REQUIRED_SOURCE_IDS
    }
    warmup_end_s = max(first_seen.values())
    trigger_start_s = math.ceil(warmup_end_s / 0.02) * 0.02
    final_input_s = max(frame.timestamp_s for frame in input_frames)
    trigger_end_s = math.ceil(final_input_s / 0.02) * 0.02

    output.parent.mkdir(parents=True, exist_ok=True)
    current_vehicle: Dict[str, object] = {}
    current_raw_decoded: Dict[int, Dict[str, object]] = {}
    raw_status: Dict[int, int] = {}
    preserved_counts: collections.Counter[int] = collections.Counter()
    trigger_count = 0
    output_slot_count = 0
    pointer = 0

    with output.open("w", encoding="ascii", newline="\n") as stream:
        stream.write("date Mon Apr 13 09:14:49 AM 2026\n")
        stream.write("base hex timestamps absolute\n")
        stream.write("// version 7.0.0\n")
        stream.write("// Public Studio vehicle-input replay adapter; 0x401 and 0x300 slots are synthetic.\n")
        trigger_time_s = trigger_start_s
        while trigger_time_s <= trigger_end_s + 1e-9:
            while pointer < len(input_frames) and input_frames[pointer].timestamp_s <= trigger_time_s:
                frame = input_frames[pointer]
                stream.write(format_frame(frame))
                preserved_counts[frame.frame_id] += 1
                if frame.frame_id == VEHICLE_ID:
                    current_vehicle = vehicle_message.decode(
                        frame.payload, decode_choices=False, allow_truncated=False
                    )
                else:
                    decoded = raw_messages[frame.frame_id].decode(
                        frame.payload, decode_choices=False, allow_truncated=False
                    )
                    current_raw_decoded[frame.frame_id] = decoded
                    covered_name = COVERED_SIGNAL_BY_RAW_ID[frame.frame_id]
                    covered = bool(current_vehicle.get(covered_name, 0))
                    raw_status[frame.frame_id] = sensor_status_from_raw(decoded, covered)
                pointer += 1

            if current_vehicle and all(frame_id in current_raw_decoded for frame_id in RAW_IDS):
                trigger_payload = build_trigger_payload(
                    trigger_message, current_vehicle, raw_status
                )
                stream.write(
                    format_frame(
                        AscFrame(trigger_time_s + 0.000001, TRIGGER_ID, trigger_payload)
                    )
                )
                stream.write(
                    format_frame(
                        AscFrame(trigger_time_s + 0.000002, OUTPUT_SLOT_ID, bytes(64))
                    )
                )
                trigger_count += 1
                output_slot_count += 1
            trigger_time_s = round(trigger_time_s + 0.02, 9)

    dropped_counts = {
        f"0x{frame_id:X}": count
        for frame_id, count in sorted(source_counts.items())
        if frame_id not in REQUIRED_SOURCE_IDS
    }
    manifest = {
        "schema": 1,
        "status": "prepared_not_yet_simulated",
        "source": str(source),
        "source_sha256": sha256_file(source),
        "dbc": str(dbc_path),
        "dbc_sha256": sha256_file(dbc_path),
        "output": str(output),
        "output_sha256": sha256_file(output),
        "source_duration_s": frames[-1].timestamp_s,
        "warmup_end_s": warmup_end_s,
        "trigger_start_s": trigger_start_s,
        "trigger_end_s": trigger_end_s,
        "trigger_period_ms": 20,
        "trigger_count": trigger_count,
        "output_slot_count": output_slot_count,
        "preserved_input_counts": {
            f"0x{frame_id:X}": preserved_counts[frame_id]
            for frame_id in REQUIRED_SOURCE_IDS
        },
        "dropped_legacy_or_unrelated_counts": dropped_counts,
        "controlled_trigger_assumptions": [
            "0x6F3和0x6F4～0x6FF Payload逐字节保留，未重新编码",
            "CarModSts1固定为正常车辆模式",
            "PowerModeState固定为UsgModDrvg；旧ASC无对应源字段",
            "VehicleSpeedValid/GearE2E/VehicleSpeedE2E按连续动态数据判为有效",
            "PASWorkSta依据6F3激活状态及12路SnsWorkSts/SnsErrorType正常判为Normal",
            "12路状态从原始帧SnsWorkSts/SnsErrorType及6F3 Covered标志映射",
            "VehMtnSt和APA状态随0x6F3动态生成",
            "车型字段保持0xFF无效，未伪造当前车型",
            "0x300为64字节零占位，仿真运行后由当前算法输出覆盖",
        ],
    }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return manifest


def main(argv: Sequence[str] | None = None) -> int:
    """命令行入口；输出关键计数和文件路径，失败时返回非零。"""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="实车ASC路径")
    parser.add_argument("--dbc", required=True, type=Path, help="当前EthanQuay DBC路径")
    parser.add_argument("--output", required=True, type=Path, help="适配后ASC路径")
    parser.add_argument("--manifest", required=True, type=Path, help="审计manifest路径")
    args = parser.parse_args(argv)
    result = prepare_replay(args.source, args.dbc, args.output, args.manifest)
    print(json.dumps({
        "status": result["status"],
        "output": result["output"],
        "output_sha256": result["output_sha256"],
        "trigger_count": result["trigger_count"],
        "preserved_input_counts": result["preserved_input_counts"],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
