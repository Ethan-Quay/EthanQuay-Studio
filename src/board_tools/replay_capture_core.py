"""PDC/DECE XCP回灌录制核心。

本模块只处理A2L发送池契约、原始快照校验、新帧判定和EthanQuay ASC序列化，
不包含GUI。录制原则是保留原始Payload，不通过DBC解码值重新编码报文。
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: board_tools/replay_capture_core.py
from __future__ import annotations

import csv
import dataclasses
import datetime as dt
import json
import re
import time
from pathlib import Path
from typing import Iterable

POOL_META_LENGTH = 3
ASC_DECLARED_LENGTH = 64
ASC_TRAILING_ZERO_LENGTH = 36


@dataclasses.dataclass(frozen=True)
class PoolSpec:
    """一个XCP发送池的数据契约。"""

    name: str
    symbol_candidates: tuple[str, ...]
    frame_id: int
    payload_length: int
    role: str
    expected_period_ms: int
    freshness_source: str

    @property
    def pool_length(self) -> int:
        return POOL_META_LENGTH + self.payload_length


@dataclasses.dataclass(frozen=True)
class PoolLocation:
    """由A2L解析得到的发送池位置。"""

    spec: PoolSpec
    symbol: str
    address: int
    address_extension: int
    matrix_dim: int | None


@dataclasses.dataclass(frozen=True)
class PoolSnapshot:
    """一次经过长度、更新标志和报文ID校验的原始发送池快照。"""

    location: PoolLocation
    wall_time: float
    monotonic_ns: int
    update_flag: int
    pool_counter: int
    raw_pool: bytes
    payload: bytes


@dataclasses.dataclass(frozen=True)
class FreshnessDecision:
    """新帧判定结果。"""

    should_record: bool
    missed_frames: int
    reason: str
    anomaly: bool = False


def _echo_spec(sensor: str, frame_id: int, period_ms: int) -> PoolSpec:
    return PoolSpec(
        name=f"{sensor}_EchoData",
        symbol_candidates=(f"{sensor}_EchoData_{frame_id:X}_ecu0_0_pool",),
        frame_id=frame_id,
        payload_length=64,
        role="replay_input_raw_echo",
        expected_period_ms=period_ms,
        freshness_source="dbc_Update_Cnt_u8",
    )


VEHICLE_INPUT_SPEC = PoolSpec(
    name="VehicleInfo",
    symbol_candidates=(
        "VehicelInf_6F3_ecu0_0_pool",
        "Vehicellnf_6F3_ecu0_0_pool",
    ),
    frame_id=0x6F3,
    payload_length=64,
    role="replay_input_vehicle_and_status",
    expected_period_ms=20,
    freshness_source="xcp_pool_counter_u4",
)


PDC_STATE_INPUT_SPEC = PoolSpec(
    name="Vehicle_App_CAN_Sig",
    symbol_candidates=("Vehicle_App_CAN_Sig_401_ecu0_0_pool",),
    frame_id=0x401,
    payload_length=16,
    role="replay_input_pdc_state",
    expected_period_ms=20,
    freshness_source="xcp_pool_counter_u4",
)

RAW_ECHO_SPECS = (
    _echo_spec("FLS", 0x6F4, 80),
    _echo_spec("FL", 0x6F5, 160),
    _echo_spec("FML", 0x6F6, 160),
    _echo_spec("FMR", 0x6F7, 160),
    _echo_spec("FR", 0x6F8, 160),
    _echo_spec("FRS", 0x6F9, 80),
    _echo_spec("RRS", 0x6FA, 80),
    _echo_spec("RR", 0x6FB, 160),
    _echo_spec("RMR", 0x6FC, 160),
    _echo_spec("RML", 0x6FD, 160),
    _echo_spec("RL", 0x6FE, 160),
    _echo_spec("RLS", 0x6FF, 80),
)

# 0x401是原仿真程序调用PDC_20ms_Task的节拍源，必须与车辆信息和原始探头
# 一起录制；0x300只是算法结果参考，不能替代0x401驱动回灌。
REPLAY_INPUT_SPECS = (VEHICLE_INPUT_SPEC, *RAW_ECHO_SPECS, PDC_STATE_INPUT_SPEC)

REFERENCE_OUTPUT_SPECS = (
    PoolSpec("DC_CE_Front", ("DC_CE_Front_200_ecu0_0_pool",), 0x200, 64,
             "reference_output_dece", 10, "xcp_pool_counter_u4"),
    PoolSpec("DC_CE_Rear", ("DC_CE_Rear_201_ecu0_0_pool",), 0x201, 64,
             "reference_output_dece", 10, "xcp_pool_counter_u4"),
    PoolSpec("RSPA_NFD_Dis_SnsStatus", ("RSPA_NFD_Dis_SnsStatus_104_ecu0_0_pool",),
             0x104, 48, "reference_output_pdc_nfd", 20, "xcp_pool_counter_u4"),
    PoolSpec("PDC_App_Sig", ("PDC_App_Sig_300_ecu0_0_pool",), 0x300, 64,
             "reference_output_pdc", 20, "xcp_pool_counter_u4"),
)

DIAGNOSTIC_INPUT_SPEC = PoolSpec('Uss_ErrorData', ('Uss_ErrorData_402_ecu0_0_pool',),
                                 0x402, 64, 'replay_input_diagnostic', 100,
                                 'xcp_pool_counter_u4')
ALL_CAPTURE_SPECS = (*REPLAY_INPUT_SPECS, DIAGNOSTIC_INPUT_SPEC, *REFERENCE_OUTPUT_SPECS)


def pool_freshness_token(snapshot):
    """返回当前CAN_IL发布代次及1..15循环模数；只计算，不修改记录字节。"""
    return snapshot.pool_counter, 15


def _parse_measurements(a2l_text: str) -> dict[str, str]:
    """提取测量定义，重名即失败；禁止后定义覆盖地址而读错变量。"""
    measurements = {}
    for match in re.finditer(
            r"/begin\s+MEASUREMENT\s+(?P<name>\S+)(?P<body>.*?)/end\s+MEASUREMENT",
            a2l_text, re.IGNORECASE | re.DOTALL):
        name = match.group('name')
        if name in measurements:
            raise ValueError('A2L含重复测量定义：' + name)
        measurements[name] = match.group('body')
    return measurements


def parse_a2l_locations(a2l_path: Path, specs: Iterable[PoolSpec]) -> list[PoolLocation]:
    """从A2L解析指定发送池，严格检查数组长度，防止跨变量读取。"""
    text = a2l_path.read_text(encoding="utf-8", errors="replace")
    measurements = _parse_measurements(text)
    locations: list[PoolLocation] = []
    missing: list[str] = []

    for spec in specs:
        matches = [name for name in spec.symbol_candidates if name in measurements]
        if len(matches) > 1:
            raise ValueError('A2L含多个候选别名，无法唯一选择：' + ', '.join(matches))
        selected_name = matches[0] if matches else None
        if selected_name is None:
            missing.append("/".join(spec.symbol_candidates))
            continue
        body = measurements[selected_name]
        address_match = re.search(r"\bECU_ADDRESS\s+(0x[0-9A-Fa-f]+|\d+)", body)
        extension_match = re.search(
            r"\bECU_ADDRESS_EXTENSION\s+(0x[0-9A-Fa-f]+|\d+)", body)
        matrix_match = re.search(r"\bMATRIX_DIM\s+(\d+)", body)
        if address_match is None:
            raise ValueError(f"A2L变量缺少ECU_ADDRESS：{selected_name}")
        matrix_dim = int(matrix_match.group(1)) if matrix_match else None
        if matrix_dim != spec.pool_length:
            raise ValueError(
                f"A2L变量长度不符合发送池契约：{selected_name}，"
                f"期望{spec.pool_length}，实际{matrix_dim}"
            )
        locations.append(PoolLocation(
            spec=spec,
            symbol=selected_name,
            address=int(address_match.group(1), 0),
            address_extension=int(extension_match.group(1), 0) if extension_match else 0,
            matrix_dim=matrix_dim,
        ))

    if missing:
        raise ValueError("A2L缺少回灌录制变量：" + "，".join(missing))
    return locations


def parse_pool_snapshot(location: PoolLocation, raw_pool: bytes,
                        wall_time: float | None = None,
                        monotonic_ns: int | None = None) -> PoolSnapshot:
    """校验并拆分发送池；原始Payload不做解码重组或单位换算。"""
    if len(raw_pool) != location.spec.pool_length:
        raise ValueError(
            f"{location.symbol}长度错误：期望{location.spec.pool_length}，实际{len(raw_pool)}"
        )
    meta = raw_pool[0]
    update_flag = meta & 0x0F
    pool_counter = (meta >> 4) & 0x0F
    frame_id = int.from_bytes(raw_pool[1:3], "little")
    if frame_id != location.spec.frame_id:
        raise ValueError(
            f"{location.symbol}报文ID错误：期望0x{location.spec.frame_id:03X}，"
            f"实际0x{frame_id:03X}"
        )
    if update_flag != 1:
        raise ValueError(f"{location.symbol}更新标志无效：{update_flag}")
    return PoolSnapshot(
        location=location,
        wall_time=time.time() if wall_time is None else wall_time,
        monotonic_ns=time.monotonic_ns() if monotonic_ns is None else monotonic_ns,
        update_flag=update_flag,
        pool_counter=pool_counter,
        raw_pool=raw_pool,
        payload=raw_pool[POOL_META_LENGTH:],
    )


class FreshnessTracker:
    """按生产者计数判断新帧，并显式报告重复、跳帧和同计数异数据。"""

    def __init__(self) -> None:
        self._state: dict[int, tuple[int, bytes]] = {}

    def reset(self) -> None:
        self._state.clear()

    def observe(self, snapshot: PoolSnapshot, token: int, modulus: int) -> FreshnessDecision:
        if modulus <= 1:
            raise ValueError("计数模数必须大于1")
        frame_id = snapshot.location.spec.frame_id
        token %= modulus
        previous = self._state.get(frame_id)
        self._state[frame_id] = (token, snapshot.payload)
        if previous is None:
            return FreshnessDecision(True, 0, "initial")
        previous_token, previous_payload = previous
        if token == previous_token:
            if snapshot.payload == previous_payload:
                return FreshnessDecision(False, 0, "duplicate")
            return FreshnessDecision(True, 0, "counter_unchanged_but_payload_changed", True)
        delta = (token - previous_token) % modulus
        return FreshnessDecision(True, max(0, delta - 1), "updated")


class EthanQuayReplayAscWriter:
    """按EthanQuay V1.6.7格式写ASC，逐字节保存有效Payload。"""

    WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
    MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
              "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

    def __init__(self, path: Path, started_at: float | None = None) -> None:
        self.path = path
        self.started_at = time.time() if started_at is None else started_at
        self.file = path.open("w", encoding="ascii", newline="")
        self.rows = 0
        self.file.write(self.format_header(self.started_at))

    @classmethod
    def format_header(cls, timestamp: float) -> str:
        value = dt.datetime.fromtimestamp(timestamp)
        hour12 = value.hour % 12 or 12
        am_pm = "AM" if value.hour < 12 else "PM"
        date_text = (
            f"{cls.WEEKDAYS[value.weekday()]} {cls.MONTHS[value.month - 1]} "
            f"{value.day:02d} {hour12:02d}:{value.minute:02d}:{value.second:02d} "
            f"{am_pm} {value.year:04d}"
        )
        return (
            f"date {date_text}\r\n"
            "base hex timestamps absolute\r\n"
            "// version 7.0.0\r\n"
            "// EthanQuay\r\n"
        )

    @staticmethod
    def format_frame(elapsed_s: float, frame_id: int, payload: bytes) -> str:
        if len(payload) > ASC_DECLARED_LENGTH:
            raise ValueError(f"ASC有效Payload不能超过64字节，实际{len(payload)}")
        payload64 = payload.ljust(ASC_DECLARED_LENGTH, b"\x00")
        fixed_100_bytes = payload64  # Canonical 64-byte ASC; legacy zero trailers are input-only.
        data_text = " ".join(f"{byte:02X}" for byte in fixed_100_bytes)
        return (
            f"{max(0.0, elapsed_s):09.6f} CANFD 1 {frame_id:03X} "
            f"Rx 1 0 d 15 64 {data_text} \r\n"
        )

    def write(self, snapshot: PoolSnapshot, elapsed_s: float | None = None) -> None:
        elapsed = snapshot.wall_time - self.started_at if elapsed_s is None else elapsed_s
        self.file.write(self.format_frame(
            elapsed, snapshot.location.spec.frame_id, snapshot.payload))
        self.rows += 1
        if self.rows % 10 == 0:
            self.file.flush()

    def close(self) -> None:
        if not self.file.closed:
            self.file.flush()
            self.file.close()


class ReplaySessionWriter:
    """同时保存回灌ASC和包含XCP池元数据的审计侧车文件。"""

    CSV_FIELDS = (
        "time_iso", "epoch_s", "elapsed_s", "monotonic_ns", "frame_id", "symbol",
        "role", "xcp_update_flag", "xcp_pool_counter", "freshness_token",
        "missed_frames", "decision_reason", "raw_pool_hex", "payload_hex",
    )

    def __init__(self, output_root: Path, locations: Iterable[PoolLocation],
                 a2l_path: Path, dbc_path: Path, started_at: float | None = None) -> None:
        """排他创建一次录制；ASC使用主机单调时钟，绝不按帧数压缩时间。"""
        self.started_at = time.time() if started_at is None else started_at
        self.started_ns = time.monotonic_ns()
        self.locations = tuple(locations)
        self.specs = {item.spec.frame_id:item.spec for item in self.locations}
        stamp = dt.datetime.fromtimestamp(self.started_at).strftime("%Y%m%d_%H%M%S_%f")
        self.session_dir = output_root / f"PDC_REPLAY_{stamp}"
        self.session_dir.mkdir(parents=True, exist_ok=False)
        self.asc = EthanQuayReplayAscWriter(self.session_dir / f"Log_{stamp}.asc", self.started_at)
        self.csv_file = (self.session_dir / "xcp_pool_integrity.csv").open(
            "w", newline="", encoding="utf-8-sig")
        self.csv_writer = csv.DictWriter(self.csv_file, fieldnames=self.CSV_FIELDS)
        self.csv_writer.writeheader()
        self.rows = 0
        self.frame_counts = {item.spec.frame_id: 0 for item in self.locations}
        self.sample_stats = {}
        self.first_elapsed = None
        self.last_elapsed = None
        self.last_flush_ns = self.started_ns
        self.closed = False
        self.manifest_path = self.session_dir / "capture_manifest.json"
        self.manifest = {
            "status": "recording_not_yet_validated",
            "started_at": dt.datetime.fromtimestamp(self.started_at).astimezone().isoformat(),
            "a2l": str(a2l_path.resolve()),
            "dbc": str(dbc_path.resolve()),
            "asc_contract": "CANFD channel 1; declared 64; 64 payload tokens; no extra trailer",
            "asc_file": self.asc.path.name,
            "time_source": "host_monotonic_ns; observed receive time, not ECU generation time",
            "pools": [
                {"name": item.spec.name, "symbol": item.symbol,
                 "frame_id": f"0x{item.spec.frame_id:03X}", "address": f"0x{item.address:08X}",
                 "address_extension": item.address_extension,
                 "pool_length": item.spec.pool_length, "payload_length": item.spec.payload_length,
                 "role": item.spec.role, "expected_period_ms": item.spec.expected_period_ms,
                 "freshness_source": item.spec.freshness_source}
                for item in self.locations],
        }
        self._save_manifest()

    def _save_manifest(self):
        """只写本次独占会话的侧车记录；不修改ASC或用户的源Log。"""
        self.manifest_path.write_text(
            json.dumps(self.manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def elapsed(self, monotonic_ns=None):
        return max(0.0, ((time.monotonic_ns() if monotonic_ns is None else monotonic_ns)
                         - self.started_ns) / 1_000_000_000.0)

    def observe(self, snapshot: PoolSnapshot, decision: FreshnessDecision):
        """记录每次真实成功采样的间隔；即使生产者没更新，也不把重复帧伪造成新帧。"""
        ident=snapshot.location.spec.frame_id
        elapsed=self.elapsed(snapshot.monotonic_ns)
        row=self.sample_stats.setdefault(ident, {
            "polls":0,"first_s":elapsed,"last_s":elapsed,"max_poll_gap_ms":0.0,
            "producer_missed_minimum":0,"same_counter_payload_changes":0,"duplicates":0})
        if row["polls"]:
            row["max_poll_gap_ms"]=max(row["max_poll_gap_ms"],(elapsed-row["last_s"])*1000)
            row["producer_missed_minimum"]+=decision.missed_frames
        row["polls"]+=1
        row["last_s"]=elapsed
        row["duplicates"]+=int(not decision.should_record)
        row["same_counter_payload_changes"]+=int(decision.anomaly)

    def write(self, snapshot: PoolSnapshot, freshness_token: int,
              decision: FreshnessDecision, observed: bool = False) -> None:
        """只追加真实新快照，保留原始Payload；CSV与ASC使用完全相同的单调相对时间。"""
        if self.closed: raise RuntimeError("录制已关闭")
        if not observed: self.observe(snapshot,decision)
        elapsed=self.elapsed(snapshot.monotonic_ns)
        if self.last_elapsed is not None and elapsed < self.last_elapsed:
            raise ValueError("录制快照单调时间倒退")
        self.asc.write(snapshot,elapsed_s=elapsed)
        self.csv_writer.writerow({
            "time_iso": dt.datetime.fromtimestamp(snapshot.wall_time).astimezone().isoformat(
                timespec="milliseconds"),
            "epoch_s": f"{snapshot.wall_time:.6f}", "elapsed_s": f"{elapsed:.6f}",
            "monotonic_ns": snapshot.monotonic_ns,
            "frame_id": f"0x{snapshot.location.spec.frame_id:03X}",
            "symbol": snapshot.location.symbol,"role": snapshot.location.spec.role,
            "xcp_update_flag": snapshot.update_flag,"xcp_pool_counter": snapshot.pool_counter,
            "freshness_token": freshness_token,"missed_frames": decision.missed_frames,
            "decision_reason": decision.reason,"raw_pool_hex": snapshot.raw_pool.hex(" ").upper(),
            "payload_hex": snapshot.payload.hex(" ").upper(),
        })
        if self.first_elapsed is None: self.first_elapsed=elapsed
        self.last_elapsed=elapsed
        self.rows+=1
        self.frame_counts[snapshot.location.spec.frame_id]+=1
        self.flush()

    def flush(self, force=False):
        """至多每500ms刷ASC/CSV；不把UI刷新频率作为数据落盘时钟。"""
        now=time.monotonic_ns()
        if force or now-self.last_flush_ns >= 500_000_000:
            self.asc.file.flush()
            self.csv_file.flush()
            self.last_flush_ns=now

    def close(self, reason="stopped", next_segment=None):
        """关闭并生成所有已采池的时长/采样质量报告；必需输入单独列出，不代替性能验收。"""
        if self.closed:return self.manifest
        duration=max(self.elapsed(),self.last_elapsed or 0.0)
        self.asc.close()
        if not self.csv_file.closed:
            self.csv_file.flush()
            self.csv_file.close()
        required_ids={item.frame_id for item in self.specs.values() if item.role.startswith("replay_input")}
        missing=sorted(ident for ident in required_ids if not self.frame_counts.get(ident))
        sparse=[]
        sparse_observed=[]
        sampling={}
        for ident,row in self.sample_stats.items():
            expected=self.specs[ident].expected_period_ms
            coverage_gap=max(row["first_s"]*1000,(duration-row["last_s"])*1000,
                             row["max_poll_gap_ms"])
            result={**row,"expected_period_ms":expected,
                    "coverage_gap_ms":round(coverage_gap,3)}
            sampling[f"0x{ident:03X}"]=result
            if coverage_gap>max(100,expected*2.5) or row["producer_missed_minimum"]:
                sparse_observed.append(f"0x{ident:03X}")
                if ident in required_ids:
                    sparse.append(f"0x{ident:03X}")
        import hashlib
        digest=hashlib.sha256()
        with self.asc.path.open("rb") as stream:
            for block in iter(lambda:stream.read(1024*1024),b""):digest.update(block)
        self.manifest.update({
            "status":"complete_required_inputs" if not missing else "invalid_missing_required_inputs",
            "required_id_presence_only":True,
            "capture_quality":"capture_interrupted" if reason=="capture_failed" else
                              "missing_required_inputs" if missing else
                              "sampling_gaps" if sparse_observed else "no_observed_sampling_gap",
            "quality_scope":"observed host polls only; not ECU/vehicle performance acceptance",
            "producer_missed_note":"minimum inferred from wrapping counters; full missed generations cannot be recovered",
            "ended_at":dt.datetime.now().astimezone().isoformat(),
            "recording_duration_s":round(duration,6),
            "asc_first_time_s":self.first_elapsed,"asc_last_time_s":self.last_elapsed,
            "asc_sha256":digest.hexdigest(),"recorded_rows":self.rows,
            "frame_counts":{f"0x{k:03X}":v for k,v in sorted(self.frame_counts.items())},
            "missing_required_ids":[f"0x{k:03X}" for k in missing],
            "sparse_required_ids":sparse,"sparse_observed_ids":sparse_observed,
            "sampling":sampling,"close_reason":reason,
            "next_segment":str(next_segment) if next_segment else None,
        })
        self._save_manifest()
        self.closed=True
        return self.manifest
