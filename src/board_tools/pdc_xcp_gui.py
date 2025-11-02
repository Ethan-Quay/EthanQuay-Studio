"""Unified PDC/DECE XCP bench GUI.

Author: 阙华庭（Ethan Quay）
Purpose: read-only XCP monitoring plus byte-exact ASC capture for the existing replay simulator.
The GUI never writes MCU memory and never reconstructs raw frames from decoded values.
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: board_tools/pdc_xcp_gui.py
from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import math
import os
import queue
import re
import socket
import struct
import threading
import time
import traceback
from pathlib import Path
from typing import Any, Callable, Iterable

from sim_dependencies import dbc_library
cantools = dbc_library()
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from board_capture_runtime import CaptureEvents, plan_batches, PollScheduler

from .replay_capture_core import (
    ALL_CAPTURE_SPECS,
    PDC_STATE_INPUT_SPEC,
    RAW_ECHO_SPECS,
    REPLAY_INPUT_SPECS,
    FreshnessDecision,
    FreshnessTracker,
    PoolLocation,
    PoolSnapshot,
    ReplaySessionWriter,
    EthanQuayReplayAscWriter,
    parse_a2l_locations,
    parse_pool_snapshot,
    pool_freshness_token,
)

APP_TITLE = "PDC / DECE XCP Project Console"
FRAME_ID = 0x300
POOL_LENGTH = 67
PAYLOAD_LENGTH = 64
SYMBOL_NAME = "PDC_App_Sig_300_ecu0_0_pool"
WHITE_BG = "#F5F7FA"
PANEL_BG = "#FFFFFF"
BORDER = "#D9E0E8"
TEXT = "#172033"
MUTED = "#667085"
BLUE = "#2563EB"
BLUE_LIGHT = "#EAF2FF"
COLOR_RED = "#EF4444"
COLOR_YELLOW = "#F5C542"
COLOR_GREEN = "#35B86B"
COLOR_CLEAR = "#FFFFFF"
COLOR_UNKNOWN = "#EEF1F5"

ALGORITHM_ZONE_ORDER = [
    "LSFM", "LSF", "FL", "FML", "FMR", "FR", "RSF", "RSFM",
    "RSRM", "RSR", "RR", "RMR", "RML", "RL", "LSR", "LSRM",
]
# 原EthanQuay WinPDC的32个算法距离空间顺序。数字1/2是独立分区，不能合并为一个色块。
ALGORITHM_FRONT_LAYOUT = ("FL1", "FL2", "FML1", "FML2", "FMR2", "FMR1", "FR2", "FR1")
ALGORITHM_RIGHT_LAYOUT = ("RSF1", "RSF2", "RSFM1", "RSFM2", "RSRM2", "RSRM1", "RSR2", "RSR1")
ALGORITHM_REAR_LAYOUT = ("RL1", "RL2", "RML1", "RML2", "RMR2", "RMR1", "RR2", "RR1")
ALGORITHM_LEFT_LAYOUT = ("LSF1", "LSF2", "LSFM1", "LSFM2", "LSRM2", "LSRM1", "LSR2", "LSR1")
ALGORITHM_DISTANCE_LAYOUT = (
    ALGORITHM_FRONT_LAYOUT + ALGORITHM_RIGHT_LAYOUT
    + ALGORITHM_REAR_LAYOUT + ALGORITHM_LEFT_LAYOUT
)
FINAL_DISTANCE_ORDER = [
    "PDC_FLS_Dis", "PDC_FL_Dis", "PDC_FML_Dis", "PDC_FMR_Dis",
    "PDC_FR_Dis", "PDC_FRS_Dis", "PDC_RLS_Dis", "PDC_RL_Dis",
    "PDC_RML_Dis", "PDC_RMR_Dis", "PDC_RR_Dis", "PDC_RRS_Dis",
]
FINAL_SENSOR_LAYOUT = (
    ("PDC_FLS_Dis", "FLS"), ("PDC_FL_Dis", "FL"),
    ("PDC_FML_Dis", "FML"), ("PDC_FMR_Dis", "FMR"),
    ("PDC_FR_Dis", "FR"), ("PDC_FRS_Dis", "FRS"),
    ("PDC_RLS_Dis", "RLS"), ("PDC_RL_Dis", "RL"),
    ("PDC_RML_Dis", "RML"), ("PDC_RMR_Dis", "RMR"),
    ("PDC_RR_Dis", "RR"), ("PDC_RRS_Dis", "RRS"),
)
RAW_SENSOR_BY_ID = {spec.frame_id: spec.name.split("_", 1)[0] for spec in RAW_ECHO_SPECS}
REPLAY_REQUIRED_IDS = tuple(spec.frame_id for spec in ALL_CAPTURE_SPECS if spec.role.startswith("replay_input"))
REFERENCE_IDS = (0x200, 0x201, 0x104, 0x300)
MONITOR_PERIOD_MS = {
    0x401: 20, 0x6F3: 20, 0x300: 40, 0x200: 100, 0x201: 100, 0x104: 100,
    **{spec.frame_id: spec.expected_period_ms for spec in RAW_ECHO_SPECS},
}
# 所有已声明池均参与只读采集，包括0x104参考输出；实际采样缺口写入录制清单。
LIVE_POLL_SKIP_IDS = frozenset()

LABELS = {
    "overview": "\u0050\u0044\u0043\u603b\u89c8",
    "dece": "\u0044\u0045\u0043\u0045\u76d1\u63a7",
    "raw": "\u539f\u59cb\u63a2\u5934",
    "flags": "\u72b6\u6001\u4e0e\u6807\u5fd7\u4f4d",
    "record": "\u5f55\u5236\u4e0e\u56de\u704c",
    "connect": "\u8fde\u63a5\u5e76\u5f00\u59cb\u8bfb\u53d6",
    "stop": "\u505c\u6b62",
    "start_record": "\u5f00\u59cb\u5f55\u5236",
    "stop_record": "\u505c\u6b62\u5f55\u5236",
    "open_dir": "\u6253\u5f00\u5f55\u5236\u76ee\u5f55",
    "not_seen": "\u672a\u8bfb\u53d6",
    "online": "\u6b63\u5e38\u66f4\u65b0",
    "inactive": "\u672a\u6fc0\u6d3b/\u65e0\u6709\u6548\u6570\u636e",
    "final": "\u0050\u0044\u0043\u6700\u7ec8\u8f93\u51fa (12\u8def)",
    "algorithm": "\u0050\u0044\u0043\u7b97\u6cd5\u5206\u533a\u8ddd\u79bb (16\u533a x 2)",
    "connection": "\u8fde\u63a5\u914d\u7f6e",
    "record_contract": "\u4eff\u771f\u56de\u704c\u5fc5\u9700\u62a5\u6587\u5b8c\u6574\u6027",
    "log": "\u8fd0\u884c\u65e5\u5fd7",
}


def distance_color(value: Any) -> tuple[str, str]:
    """Return background/text colors for the agreed PDC distance thresholds."""
    if not isinstance(value, (int, float)):
        return COLOR_UNKNOWN, MUTED
    if value <= 30:
        return COLOR_RED, "#FFFFFF"
    if value <= 70:
        return COLOR_YELLOW, "#332600"
    if value < 150:
        return COLOR_GREEN, "#FFFFFF"
    return COLOR_CLEAR, TEXT


def format_value(value: Any) -> str:
    if value is None:
        return "--"
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else f"{value:.3f}".rstrip("0").rstrip(".")
    return str(value)


class XcpError(RuntimeError):
    """XCP transport or response validation failure, optionally with protocol code."""

    def __init__(self, message: str, code: int | None = None) -> None:
        super().__init__(message)
        self.code = code


@dataclasses.dataclass(frozen=True)
class A2lMeasurement:
    name: str
    address: int
    address_extension: int
    matrix_dim: int | None


@dataclasses.dataclass(frozen=True)
class XcpResponse:
    transport_counter: int
    payload: bytes


@dataclasses.dataclass(frozen=True)
class PdcSample:
    wall_time: float
    monotonic_ns: int
    update_flag: int
    update_count: int
    can_id: int
    raw67: bytes
    payload64: bytes
    decoded: dict[str, Any]
    latency_ms: float


def parse_a2l_measurement(path: Path, symbol: str = SYMBOL_NAME) -> A2lMeasurement:
    text = path.read_text(encoding="utf-8", errors="replace")
    match = re.search(
        rf"/begin\s+MEASUREMENT\s+{re.escape(symbol)}\b(?P<body>.*?)/end\s+MEASUREMENT",
        text, re.IGNORECASE | re.DOTALL,
    )
    if match is None:
        raise ValueError(f"A2L symbol not found: {symbol}")
    body = match.group("body")
    address = re.search(r"\bECU_ADDRESS\s+(0x[0-9A-Fa-f]+|\d+)", body)
    extension = re.search(r"\bECU_ADDRESS_EXTENSION\s+(0x[0-9A-Fa-f]+|\d+)", body)
    matrix = re.search(r"\bMATRIX_DIM\s+(\d+)", body)
    if address is None:
        raise ValueError(f"A2L symbol has no ECU_ADDRESS: {symbol}")
    return A2lMeasurement(
        symbol, int(address.group(1), 0),
        int(extension.group(1), 0) if extension else 0,
        int(matrix.group(1)) if matrix else None,
    )


def parse_pool(raw67: bytes, decoded: dict[str, Any], latency_ms: float) -> PdcSample:
    if len(raw67) != POOL_LENGTH:
        raise ValueError(f"PDC pool length must be {POOL_LENGTH}, got {len(raw67)}")
    meta = raw67[0]
    return PdcSample(
        time.time(), time.monotonic_ns(), meta & 0x0F, (meta >> 4) & 0x0F,
        int.from_bytes(raw67[1:3], "little"), raw67, raw67[3:], decoded, latency_ms,
    )


class MultiFrameDecoder:
    """Decode every monitored DBC frame while preserving raw payload for recording."""

    def __init__(self, dbc_path: Path) -> None:
        self.db = cantools.database.load_file(str(dbc_path), strict=False)
        self.messages: dict[int, Any] = {}
        for spec in ALL_CAPTURE_SPECS:
            try:
                self.messages[spec.frame_id] = self.db.get_message_by_frame_id(spec.frame_id)
            except KeyError:
                pass

    def decode(self, frame_id: int, payload: bytes) -> dict[str, Any]:
        message = self.messages.get(frame_id)
        if message is None:
            return {}
        normalized = payload[:message.length].ljust(message.length, b"\x00")
        return message.decode(normalized, decode_choices=False, scaling=True)

    def units(self, frame_id: int) -> dict[str, str]:
        message = self.messages.get(frame_id)
        if message is None:
            return {}
        return {signal.name: signal.unit or "" for signal in message.signals}


class XcpUdpClient:
    """Read-only XCP-on-UDP master implementing CONNECT, SET_MTA and UPLOAD."""

    def __init__(self, local_ip: str, local_port: int, remote_ip: str,
                 remote_port: int, timeout_s: float = 0.35) -> None:
        self.local = (local_ip, local_port)
        self.remote = (remote_ip, remote_port)
        self.timeout_s = timeout_s
        self.sock: socket.socket | None = None
        self.tx_counter = 0
        self.max_cto = 255
        self.short_upload_supported: bool | None = None

    def open(self) -> None:
        self.close()
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(self.timeout_s)
        try:
            sock.bind(self.local)
            sock.connect(self.remote)
        except Exception:
            sock.close()
            raise
        self.sock = sock
        self.short_upload_supported = None

    def close(self) -> None:
        if self.sock is not None:
            self.sock.close()
            self.sock = None

    def _transact(self, command: bytes, description: str) -> XcpResponse:
        if self.sock is None:
            raise XcpError("UDP socket is not open")
        counter = self.tx_counter
        self.tx_counter = (counter + 1) & 0xFFFF
        self.sock.send(struct.pack("<HH", len(command), counter) + command)
        deadline = time.monotonic() + self.timeout_s
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"{description} response timeout")
            self.sock.settimeout(remaining)
            raw = self.sock.recv(4096)
            if len(raw) < 5:
                continue
            length, rx_counter = struct.unpack_from("<HH", raw, 0)
            # ECU Ethernet response CTR is an independent transmit sequence (EB Xcp_AddFrameHeader),
            # not an echo of the command CTR. Pool ID/length/validity are checked after read.
            payload = raw[4:4 + length]
            if len(payload) != length or not payload:
                continue
            if payload[0] == 0xFE:
                code = f"0x{payload[1]:02X}" if len(payload) > 1 else "unknown"
                raise XcpError(f"{description} XCP error: {code}", code=payload[1] if len(payload) > 1 else None)
            if payload[0] == 0xFF:
                return XcpResponse(rx_counter, payload)

    def connect_xcp(self, retries: int = 3) -> XcpResponse:
        last: Exception | None = None
        for _ in range(retries):
            try:
                response = self._transact(b"\xFF\x00", "CONNECT")
                if len(response.payload) < 8:
                    raise XcpError(f"CONNECT response too short: {len(response.payload)}")
                self.max_cto = response.payload[3]
                if self.max_cto<2 or (response.payload[2] & 0x07):
                    raise XcpError("ECU字节序/地址粒度不匹配当前按字节只读契约")
                return response
            except (TimeoutError, OSError, XcpError) as exc:
                last = exc
        raise XcpError(f"CONNECT failed after {retries} attempts: {last}")

    def short_upload(self, address: int, size: int, extension: int = 0) -> bytes:
        """用只读SHORT_UPLOAD一次请求读取一个XCP内存块，降低SET_MTA往返延迟。"""
        if not 1 <= size <= min(255, self.max_cto - 1):
            raise ValueError(f"SHORT_UPLOAD size {size} exceeds MAX_CTO {self.max_cto}")
        command = bytes([0xF4, size, 0, extension & 0xFF]) + struct.pack("<I", address)
        response = self._transact(command, "SHORT_UPLOAD")
        if len(response.payload) != size + 1:
            raise XcpError(f"SHORT_UPLOAD length mismatch: expected {size + 1}, got {len(response.payload)}")
        return response.payload[1:]

    def read_memory(self, address: int, size: int, extension: int = 0) -> bytes:
        """只读读取池数据；优先SHORT_UPLOAD，旧ECU不支持时按一次错误回退UPLOAD。"""
        if size < 1:
            raise ValueError("读取长度必须大于0")
        chunk_limit = min(255, self.max_cto - 1)
        if chunk_limit<1 or address<0 or address+size>0x100000000:
            raise ValueError("ECU MAX_CTO/地址范围无效")
        if self.short_upload_supported is not False:
            try:
                chunks = [self.short_upload(address + offset, min(chunk_limit, size - offset), extension)
                          for offset in range(0, size, chunk_limit)]
                self.short_upload_supported = True
                return b"".join(chunks)
            except XcpError as error:
                # 0x20 is ERR_CMD_UNKNOWN; access/length errors are never hidden.
                # Other errors are real access/transport failures and must not be hidden.
                if error.code != 0x20:
                    raise
                self.short_upload_supported = False
        set_mta = b"\xF6\x00\x00" + bytes([extension & 0xFF]) + struct.pack("<I", address)
        response = self._transact(set_mta, "SET_MTA")
        if response.payload != b"\xFF":
            raise XcpError(f"SET_MTA response invalid: {response.payload.hex(' ')}")
        chunks = []
        remaining = size
        while remaining:
            chunk_size = min(remaining, chunk_limit)
            response = self._transact(bytes([0xF5, chunk_size]), "UPLOAD")
            if len(response.payload) != chunk_size + 1:
                raise XcpError(f"UPLOAD length mismatch: expected {chunk_size + 1}, got {len(response.payload)}")
            chunks.append(response.payload[1:])
            remaining -= chunk_size
        return b"".join(chunks)


EthanQuayAscWriter = EthanQuayReplayAscWriter


@dataclasses.dataclass(frozen=True)
class CaptureConfig:
    a2l_path: Path
    dbc_path: Path
    output_root: Path
    local_ip: str
    local_port: int
    remote_ip: str
    remote_port: int
    timeout_s: float
    binding: dict | None = None
    full_raw: bool = False


class UnifiedCaptureWorker(threading.Thread):
    """单线程只读XCP采集与可靠录制；显示合并与ASC采集完全分离。"""
    def __init__(self, config: CaptureConfig, events) -> None:
        """保存只读连接与录制模式，线程运行前不创建网络连接或结果文件。"""
        super().__init__(daemon=True,name="PdcXcpCapture")
        self.config=config
        self.events=events
        self.stop_event=threading.Event()
        self.record_request=threading.Event()
        self.recording=False
        self.writer=None
        self.client=XcpUdpClient(config.local_ip,config.local_port,config.remote_ip,
                                 config.remote_port,config.timeout_s)
        self.decoder=None
        self.locations=[]
        self.tracker=FreshnessTracker()
        self.read_counts={}
        self.record_counts={}
        self.invalid_counts={}
        self.last_error={}
        self.valid_ids=set()
        self.contract_ready_emitted=False
        self.last_sample_ns={}
        self.started=0.0
        self._output_lock=threading.Lock()
        self.output_root=Path(config.output_root)
        self.latest_snapshots={}
        self.raw_locations=()
        self.extra_raw_locations=()
        self.extra_raw_index=0

    def stop(self):
        """请求采集线程停止；文件由线程自己关闭，不从UI跨线程关闭文件。"""
        self.stop_event.set()

    def set_output_root(self,output_root):
        """提交已由UI校验的新目录；工作线程在下次读前切换会话，无需重连ECU。"""
        with self._output_lock:self.output_root=Path(output_root)

    def set_recording(self,enabled):
        if enabled:self.record_request.set()
        else:self.record_request.clear()

    def _emit(self,kind,payload):
        self.events.put((kind,payload))

    def _freshness_token(self,snapshot,decoded):
        """保留DBC代次规则，发送池计数与CLI共用1..15回卷语义。"""
        if snapshot.location.spec.freshness_source=="dbc_Update_Cnt_u8":
            value=decoded.get("Update_Cnt")
            if isinstance(value,(int,float)):return int(value),256
        # CAN_IL.c publishes 1..15 then wraps to 1 (0 is the reset value).
        return pool_freshness_token(snapshot)

    def _new_writer(self, output_root):
        """按本次连接固定模式建立会话，完整记录与ASC共享生命周期。"""
        if self.config.full_raw:
            from full_capture import FullReplaySessionWriter
            return FullReplaySessionWriter(output_root, self.locations,
                self.config.a2l_path, self.config.dbc_path, self.raw_locations, self.config.binding)
        return ReplaySessionWriter(output_root, self.locations,
            self.config.a2l_path, self.config.dbc_path)

    def _archive_observation(self, location):
        """读取完整对象并追加原始侧车；无录制时不额外增加网络负载。"""
        if self.writer is None or not self.config.full_raw:
            return
        from full_capture import read_observation
        observation = read_observation(self.client, location)
        self.writer.raw_archive.write(observation)

    def _close_writer(self,reason="stopped",next_segment=None):
        if self.writer is None:return
        writer=self.writer
        self.writer=None
        self.recording=False
        summary=writer.close(reason,next_segment)
        self._emit("recording",(False,writer.session_dir,summary))

    def _sync_recorder(self):
        """处理启停/路径切换；新目录先成功创建再关闭旧文件，失败则保留原录制。"""
        with self._output_lock:requested_root=self.output_root
        if self.writer is not None and self.record_request.is_set():
            if self.writer.session_dir.parent.resolve()!=requested_root.resolve():
                try:
                    replacement=self._new_writer(requested_root)
                except Exception as error:
                    with self._output_lock:self.output_root=self.writer.session_dir.parent
                    self._emit("output_error",str(error))
                    return
                old=self.writer
                try:
                    summary=old.close("output_switched",replacement.session_dir)
                except Exception:
                    replacement.close("capture_failed")
                    raise
                if self.config.binding:
                    replacement.manifest['build_binding']=self.config.binding
                    replacement._save_manifest()
                self.writer=replacement
                self.record_counts={item.spec.frame_id:0 for item in self.locations}
                self._emit("recording",(False,old.session_dir,summary))
                self._emit("recording",(True,replacement.session_dir))
                self.recording=True
            return
        if self.writer is not None:
            self._close_writer()
            return
        if not self.record_request.is_set():return
        missing=sorted(set(REPLAY_REQUIRED_IDS)-self.valid_ids)
        if missing:
            self.record_request.clear()
            self._emit("record_blocked",missing)
            return
        try:
            self.writer=self._new_writer(requested_root)
        except Exception as error:
            self.record_request.clear()
            self._emit("output_error",str(error))
            return
        if self.config.binding:
            self.writer.manifest['build_binding'] = self.config.binding
            self.writer._save_manifest()
        self.recording=True
        self.record_counts={item.spec.frame_id:0 for item in self.locations}
        self._emit("recording",(True,self.writer.session_dir))

    def _report_pool_error(self,ident,message):
        previous=self.last_error.get(ident)
        now=time.monotonic()
        if previous is None or previous[0]!=message or now-previous[1]>2:
            self.last_error[ident]=(message,now)
            self._emit("pool_error",(ident,message))

    def _accept_sample(self,location,raw,latency_ms):
        """校验池ID/有效位后独立落盘；计数/原始字节不因图形降帧而丢弃。"""
        ident=location.spec.frame_id
        snapshot=parse_pool_snapshot(location,raw)
        decoded=self.decoder.decode(ident,snapshot.payload)
        token,modulus=self._freshness_token(snapshot,decoded)
        decision=self.tracker.observe(snapshot,token,modulus)
        self.read_counts[ident]+=1
        previous=self.last_sample_ns.get(ident)
        gap=(snapshot.monotonic_ns-previous)/1_000_000 if previous is not None else None
        self.last_sample_ns[ident]=snapshot.monotonic_ns
        self.latest_snapshots[ident]=snapshot
        self.valid_ids.add(ident)
        self.last_error.pop(ident,None)
        if not self.contract_ready_emitted and set(REPLAY_REQUIRED_IDS).issubset(self.valid_ids):
            self.contract_ready_emitted=True
            self._emit("contract_ready",tuple(REPLAY_REQUIRED_IDS))
        if self.writer is not None:
            self.writer.observe(snapshot,decision)
            if decision.should_record or not self.writer.frame_counts.get(ident):
                # First observed snapshot belongs in this recording even if the producer
                # counter has not changed since monitoring started; sidecar retains "duplicate".
                self.writer.write(snapshot,token,decision,observed=True)
                self.record_counts[ident]+=1
        self._emit("snapshot",{
            "snapshot":snapshot,"decoded":decoded,"decision":decision,"freshness_token":token,
            "latency_ms":latency_ms,"sample_gap_ms":gap,"read_counts":dict(self.read_counts),
            "record_counts":dict(self.record_counts),"invalid_counts":dict(self.invalid_counts)})

    def run(self):
        """使用已协商的MAX_CTO批读相邻A2L池，实时PDC优先且不饿死原始探头。"""
        failure=None
        try:
            if self.config.binding:
                from current_build import sha
                if sha(self.config.a2l_path) != self.config.binding['a2l_sha256'] or sha(self.config.dbc_path) != self.config.binding['dbc_sha256']:
                    raise ValueError('启动前A2L或DBC内容变化，连接已取消')
            self.decoder=MultiFrameDecoder(self.config.dbc_path)
            self.locations=parse_a2l_locations(self.config.a2l_path,ALL_CAPTURE_SPECS)
            if self.config.binding:
                from current_build import sha
                if sha(self.config.a2l_path) != self.config.binding['a2l_sha256'] or sha(self.config.dbc_path) != self.config.binding['dbc_sha256']:
                    raise ValueError('读取协议期间A2L或DBC变化，连接已取消')
            if self.config.full_raw:
                import json
                from current_capture import load_contract
                from full_capture import parse_raw_locations
                report=json.loads(self.config.a2l_path.with_suffix('.generation.json').read_text(encoding='utf-8'))
                self.raw_locations=parse_raw_locations(self.config.a2l_path,report,load_contract()[0])
                if not self.config.binding or not self.config.binding.get('full_raw_capture'):
                    raise ValueError('完整32项录制缺少已核对构建绑定')
                if sha(self.config.a2l_path.with_suffix('.generation.json')) != self.config.binding['report_sha256']:
                    raise ValueError('完整32项生成报告变化，连接已取消')
                self.extra_raw_locations=self.raw_locations
            self.read_counts={item.spec.frame_id:0 for item in self.locations}
            self.invalid_counts=dict(self.read_counts)
            self.record_counts=dict(self.read_counts)
            self.client.open()
            response=self.client.connect_xcp()
            self.started=time.monotonic()
            live=[x for x in self.locations if x.spec.frame_id not in LIVE_POLL_SKIP_IDS]
            batches=plan_batches(live,min(255,self.client.max_cto-1))
            scheduler=PollScheduler(batches,MONITOR_PERIOD_MS,time.monotonic())
            self._emit("connected",{
                "response":response.payload.hex(" ").upper(),"locations":self.locations,
                "batches":[list(b.ids) for b in batches],"skipped_ids":list(LIVE_POLL_SKIP_IDS)})
            for ident in LIVE_POLL_SKIP_IDS:
                self._emit("pool_skipped",(ident,"不轮询非必要参考池，优先PDC/原始输入"))
            while not self.stop_event.is_set():
                self._sync_recorder()
                now=time.monotonic()
                index=scheduler.choose(now)
                delay=scheduler.due[index]-now
                if delay>0:
                    if self.stop_event.wait(min(delay,0.01)):break
                    continue
                batch=scheduler.batches[index]
                started=time.perf_counter()
                failed=False
                try:
                    raw=self.client.read_memory(batch.address,batch.size,batch.extension)
                except (TimeoutError,OSError) as error:
                    raise RuntimeError("XCP通信中断，已停止并保留录制；请检查网络后重连："+str(error)) from error
                except XcpError as error:
                    # Some target memory access policies reject a span containing alignment
                    # bytes. Split that batch into individual declared symbols, never broaden it.
                    if len(batch.locations)>1:
                        split=plan_batches(batch.locations,min(255,self.client.max_cto-1),enabled=False)
                        scheduler=PollScheduler(scheduler.batches[:index]+split+scheduler.batches[index+1:],
                                                MONITOR_PERIOD_MS,time.monotonic())
                        self._emit("transport_info","批读被ECU拒绝，已退回各A2L池单独只读："+str(error))
                        continue
                    for loc in batch.locations:
                        self.invalid_counts[loc.spec.frame_id]+=1
                        self._report_pool_error(loc.spec.frame_id,str(error))
                    scheduler.finish(index,time.monotonic(),failed=True)
                    continue
                latency=(time.perf_counter()-started)*1000
                for loc in batch.locations:
                    offset=loc.address-batch.address
                    piece=raw[offset:offset+loc.spec.pool_length]
                    try:
                        parse_pool_snapshot(loc,piece)
                        # 分块/批量读取后再读取发布头；代次变化则丢弃，不能把撕裂样本当完整帧。
                        confirmation = self.client.read_memory(loc.address, 3, loc.address_extension)
                        if confirmation != piece[:3]:
                            raise ValueError('采样期间发布代次变化，已丢弃不一致样本')
                    except ValueError as error:
                        failed=True
                        self.invalid_counts[loc.spec.frame_id]+=1
                        self._report_pool_error(loc.spec.frame_id,str(error))
                        continue
                    self._accept_sample(loc,piece,latency)
                scheduler.finish(index,time.monotonic(),failed=failed and len(batch.locations)==1)
                if self.writer is not None and self.extra_raw_locations:
                    location=self.extra_raw_locations[self.extra_raw_index % len(self.extra_raw_locations)]
                    self.extra_raw_index+=1
                    self._archive_observation(location)
                if self.writer is not None:self.writer.flush()
        except Exception:
            failure=traceback.format_exc()
            self._emit("fatal",failure)
        finally:
            try:self._close_writer(reason="capture_failed" if failure else "connection_stopped")
            finally:
                self.client.close()
                self._emit("stopped",None)


def apply_white_theme(root: tk.Tk) -> None:
    root.configure(bg=WHITE_BG)
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass
    style.configure("TFrame", background=WHITE_BG)
    style.configure("Panel.TFrame", background=PANEL_BG)
    style.configure("TLabel", background=WHITE_BG, foreground=TEXT, font=("Microsoft YaHei UI", 9))
    style.configure("Panel.TLabel", background=PANEL_BG, foreground=TEXT, font=("Microsoft YaHei UI", 9))
    style.configure("Title.TLabel", background=WHITE_BG, foreground=TEXT,
                    font=("Microsoft YaHei UI", 18, "bold"))
    style.configure("Section.TLabel", background=PANEL_BG, foreground=TEXT,
                    font=("Microsoft YaHei UI", 11, "bold"))
    style.configure("Muted.TLabel", background=PANEL_BG, foreground=MUTED,
                    font=("Microsoft YaHei UI", 8))
    style.configure("Status.TLabel", background=BLUE_LIGHT, foreground=BLUE,
                    font=("Microsoft YaHei UI", 9, "bold"), padding=(10, 6))
    style.configure("TButton", font=("Microsoft YaHei UI", 9), padding=(11, 7))
    style.configure("Primary.TButton", background=BLUE, foreground="#FFFFFF")
    style.map("Primary.TButton", background=[("active", "#1D4ED8"), ("disabled", "#9DB7E8")])
    style.configure("TEntry", fieldbackground="#FFFFFF", foreground=TEXT, padding=5)
    style.configure("TNotebook", background=WHITE_BG, borderwidth=0)
    style.configure("TNotebook.Tab", background="#E9EDF3", foreground=MUTED,
                    font=("Microsoft YaHei UI", 9), padding=(18, 9))
    style.map("TNotebook.Tab", background=[("selected", "#FFFFFF")],
              foreground=[("selected", BLUE)])
    style.configure("Treeview", background="#FFFFFF", fieldbackground="#FFFFFF",
                    foreground=TEXT, rowheight=27, bordercolor=BORDER, borderwidth=1,
                    font=("Consolas", 9))
    style.configure("Treeview.Heading", background="#EFF3F8", foreground=TEXT,
                    font=("Microsoft YaHei UI", 9, "bold"), relief="flat")
    style.map("Treeview", background=[("selected", "#DCEAFF")], foreground=[("selected", TEXT)])
    style.configure("TLabelframe", background=PANEL_BG, bordercolor=BORDER, borderwidth=1)
    style.configure("TLabelframe.Label", background=PANEL_BG, foreground=TEXT,
                    font=("Microsoft YaHei UI", 10, "bold"))


class ScrollFrame(ttk.Frame):
    def __init__(self, master: tk.Misc, **kwargs: Any) -> None:
        super().__init__(master, **kwargs)
        self.canvas = tk.Canvas(self, bg=WHITE_BG, highlightthickness=0)
        scrollbar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.body = ttk.Frame(self.canvas, style="Panel.TFrame")
        self.window = self.canvas.create_window((0, 0), window=self.body, anchor="nw")
        self.canvas.configure(yscrollcommand=scrollbar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self.body.bind("<Configure>", lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self.window, width=e.width))


def responsive_redraw(method):
    def draw(self):
        method(self)
        width, height = self.design_size
        scale = min(max(self.winfo_width(), 1) / width, max(self.winfo_height(), 1) / height)
        self.scale("all", 0, 0, scale, scale)
        self.move("all", (self.winfo_width()-width*scale)/2, (self.winfo_height()-height*scale)/2)
        for item in self.find_all():
            if self.type(item) == "text":
                spec = self.tk.splitlist(self.itemcget(item, "font"))
                if len(spec) > 1:
                    self.itemconfigure(item, font=(spec[0], max(6, int(abs(int(spec[1]))*scale)), *spec[2:]))
    return draw


from pdc_output_contract import SDW_FINAL

class FinalOutputCanvas(tk.Canvas):
    """Balanced white vehicle dashboard using equal rounded sensor blocks."""

    def __init__(self, master: tk.Misc) -> None:
        super().__init__(master, bg="#FFFFFF", highlightthickness=1,
                         highlightbackground=BORDER, height=490, width=760)
        self.design_size = (760, 490)
        self.values: dict[str, Any] = {name: None for name, _label in FINAL_SENSOR_LAYOUT}
        self.bind("<Configure>", lambda _event: self.redraw())

    def rounded_rect(self, x1: float, y1: float, x2: float, y2: float,
                     radius: float, **kwargs: Any) -> int:
        points = [
            x1 + radius, y1, x2 - radius, y1, x2, y1, x2, y1 + radius,
            x2, y2 - radius, x2, y2, x2 - radius, y2, x1 + radius, y2,
            x1, y2, x1, y2 - radius, x1, y1 + radius, x1, y1,
        ]
        return self.create_polygon(points, smooth=True, splinesteps=16, **kwargs)

    def update_values(self, decoded: dict[str, Any]) -> None:
        for name, _label in FINAL_SENSOR_LAYOUT:
            self.values[name] = decoded.get(name)
        self.redraw()

    @responsive_redraw
    def redraw(self) -> None:
        self.delete("all")
        width = self.design_size[0]
        height = self.design_size[1]
        cx = width / 2
        block_w = min(96.0, (width - 90.0) / 6.0 - 8.0)
        block_h = 52.0
        gap = 8.0
        start_x = cx - (6 * block_w + 5 * gap) / 2
        top_y = 48.0
        bottom_y = height - top_y - block_h

        self.create_text(cx, 20, text="PDC 前后8路 / SDW 侧边4路最终距离", fill=TEXT,
                         font=("Microsoft YaHei UI", 12, "bold"))
        car_w, car_h = min(190.0, width * 0.25), min(260.0, height * 0.50)
        car_x1, car_y1 = cx - car_w / 2, height / 2 - car_h / 2
        car_x2, car_y2 = cx + car_w / 2, height / 2 + car_h / 2
        self.rounded_rect(car_x1, car_y1, car_x2, car_y2, 34,
                          fill="#E7EBF0", outline="#8D99A8", width=2)
        self.rounded_rect(car_x1 + 18, car_y1 + 42, car_x2 - 18, car_y2 - 42, 22,
                          fill="#FFFFFF", outline="#B8C1CC", width=1)
        self.rounded_rect(car_x1 + 30, car_y1 + 60, car_x2 - 30, car_y1 + 113, 12,
                          fill="#BFD4E6", outline="#8AA6BD")
        self.rounded_rect(car_x1 + 30, car_y2 - 113, car_x2 - 30, car_y2 - 60, 12,
                          fill="#BFD4E6", outline="#8AA6BD")
        self.create_line(cx, car_y1 + 18, cx, car_y2 - 18, fill="#D3D9E1", width=2)
        self.create_text(cx, height / 2, text="PUBLIC_TARGET\nPDC / SDW", justify="center",
                         fill=BLUE, font=("Microsoft YaHei UI", 14, "bold"))
        self.create_text(cx, top_y + block_h + 16, text="FRONT", fill=MUTED,
                         font=("Consolas", 9, "bold"))
        self.create_text(cx, bottom_y - 16, text="REAR", fill=MUTED,
                         font=("Consolas", 9, "bold"))

        for index, (name, label) in enumerate(FINAL_SENSOR_LAYOUT[:6]):
            self._draw_sensor(start_x + index * (block_w + gap), top_y, block_w, block_h, name, label)
        for index, (name, label) in enumerate(FINAL_SENSOR_LAYOUT[6:]):
            self._draw_sensor(start_x + index * (block_w + gap), bottom_y, block_w, block_h, name, label)

        legend_y = height / 2 + car_h / 2 + 25
        if legend_y < bottom_y - 35:
            items = [("<=30", COLOR_RED), ("31-70", COLOR_YELLOW),
                     ("71-149", COLOR_GREEN), (">=150", COLOR_CLEAR)]
            total = len(items) * 88
            lx = cx - total / 2
            for text, color in items:
                self.create_rectangle(lx, legend_y, lx + 18, legend_y + 12,
                                      fill=color, outline=BORDER)
                self.create_text(lx + 24, legend_y + 6, text=text, anchor="w",
                                 fill=MUTED, font=("Consolas", 8))
                lx += 88

    def _draw_sensor(self, x: float, y: float, w: float, h: float,
                     name: str, label: str) -> None:
        value = self.values.get(name)
        bg, fg = distance_color(value)
        self.rounded_rect(x, y, x + w, y + h, 10, fill=bg, outline="#AEB8C4", width=1)
        self.create_text(x + w / 2, y + 15, text=("SDW " if name in SDW_FINAL else "PDC ")+label, fill=fg,
                         font=("Microsoft YaHei UI", 9, "bold"))
        value_text = "--" if value is None else f"{format_value(value)} cm"
        self.create_text(x + w / 2, y + 36, text=value_text, fill=fg,
                         font=("Consolas", 11, "bold"))


class AlgorithmDistanceCanvas(tk.Canvas):
    """按原EthanQuay WinPDC空间语义显示32个PDC算法分区距离。"""

    # /***************************************************************************
    #  * 函数名称: AlgorithmDistanceCanvas.__init__
    #  *
    #  * 功能描述: 创建白色车辆环视画布，初始化32个算法距离为未知值
    #  *
    #  * 输入参数: master--Tk父控件；距离数据尚未输入
    #  *
    #  * 输出参数: 无
    #  *
    #  * 返回值: 无
    #  *
    #  * 其它说明: 画布只负责显示，不读写MCU，不改变XCP、DBC和录制数据
    #  *
    #  * 修改日期                版本号       修改人                 修改内容
    #  * 2026-10-07 11:30:00     V0.1         阙华庭（Ethan Quay）   初次创建
    #  ***************************************************************************/
    def __init__(self, master: tk.Misc) -> None:
        super().__init__(master, bg=PANEL_BG, highlightthickness=1,
                         highlightbackground=BORDER, height=520, width=700)
        self.design_size = (700, 520)
        self.values: dict[str, Any] = {
            f"USS_{zone}_Dis": None for zone in ALGORITHM_DISTANCE_LAYOUT
        }
        self.bind("<Configure>", lambda _event: self.redraw())

    # /***************************************************************************
    #  * 函数名称: AlgorithmDistanceCanvas.update_values
    #  *
    #  * 功能描述: 接收0x300的DBC解码快照并刷新32个算法距离
    #  *
    #  * 输入参数: decoded--DBC解码字典；键为USS_<分区>_Dis，单位cm；缺失为未知
    #  *
    #  * 输出参数: 无
    #  *
    #  * 返回值: 无
    #  *
    #  * 其它说明: 每次0x300快照到达时调用；仅更新显示缓存，无外部副作用
    #  *
    #  * 修改日期                版本号       修改人                 修改内容
    #  * 2026-10-07 11:30:00     V0.1         阙华庭（Ethan Quay）   初次创建
    #  ***************************************************************************/
    def update_values(self, decoded: dict[str, Any]) -> None:
        for zone in ALGORITHM_DISTANCE_LAYOUT:
            signal = f"USS_{zone}_Dis"
            self.values[signal] = decoded.get(signal)
        self.redraw()

    # /***************************************************************************
    #  * 函数名称: AlgorithmDistanceCanvas._draw_zone
    #  *
    #  * 功能描述: 绘制一个独立算法分区，并按距离门限独立着色
    #  *
    #  * 输入参数: points--多边形坐标；zone--分区名；font_size--字体；label_position/anchor--外置标签位置和锚点
    #  *
    #  * 输出参数: 无
    #  *
    #  * 返回值: 无
    #  *
    #  * 其它说明: 距离单位cm；无效或缺失值显示--和灰色，绝不伪造成正常距离
    #  *
    #  * 修改日期                版本号       修改人                 修改内容
    #  * 2026-10-07 11:30:00     V0.1         阙华庭（Ethan Quay）   初次创建
    #  ***************************************************************************/
    def _draw_zone(
        self,
        points: list[float],
        zone: str,
        font_size: int = 8,
        label_position: tuple[float, float] | None = None,
        label_anchor: str = "center",
    ) -> None:
        signal = f"USS_{zone}_Dis"
        value = self.values.get(signal)
        bg, fg = distance_color(value)
        self.create_polygon(points, fill=bg, outline="#667085", width=1)
        xs = points[0::2]
        ys = points[1::2]
        center_x = sum(xs) / len(xs)
        center_y = sum(ys) / len(ys)
        self.create_text(
            center_x, center_y,
            text=format_value(value),
            fill=fg, justify="center",
            font=("Microsoft YaHei UI", font_size, "bold"),
        )
        if label_position is not None:
            self.create_text(
                label_position[0], label_position[1], text=zone,
                anchor=label_anchor, fill=TEXT,
                font=("Microsoft YaHei UI", font_size, "bold"),
            )

    # /***************************************************************************
    #  * 函数名称: AlgorithmDistanceCanvas._draw_vehicle
    #  *
    #  * 功能描述: 绘制车辆俯视轮廓，为前后扇区和左右侧区提供空间参照
    #  *
    #  * 输入参数: cx--车辆中心X；top/bottom--车头和车尾Y；width--车宽，单位像素
    #  *
    #  * 输出参数: 无
    #  *
    #  * 返回值: 无
    #  *
    #  * 其它说明: 仅为界面示意，不代表车辆几何标定或探头安装参数
    #  *
    #  * 修改日期                版本号       修改人                 修改内容
    #  * 2026-10-07 11:30:00     V0.1         阙华庭（Ethan Quay）   初次创建
    #  ***************************************************************************/
    def _draw_vehicle(self, cx: float, top: float, bottom: float, width: float) -> None:
        half = width / 2
        body = [
            cx - half * 0.78, top,
            cx + half * 0.78, top,
            cx + half, top + 34,
            cx + half * 0.92, bottom - 34,
            cx + half * 0.70, bottom,
            cx - half * 0.70, bottom,
            cx - half * 0.92, bottom - 34,
            cx - half, top + 34,
        ]
        self.create_polygon(body, smooth=True, splinesteps=24,
                            fill="#E7EBF0", outline="#7E8C9E", width=2)
        glass_top = top + (bottom - top) * 0.18
        glass_bottom = top + (bottom - top) * 0.43
        self.create_polygon(
            cx - half * 0.62, glass_top,
            cx + half * 0.62, glass_top,
            cx + half * 0.54, glass_bottom,
            cx - half * 0.54, glass_bottom,
            fill="#BFD4E6", outline="#8AA6BD",
        )
        rear_glass_top = top + (bottom - top) * 0.63
        rear_glass_bottom = top + (bottom - top) * 0.82
        self.create_polygon(
            cx - half * 0.54, rear_glass_top,
            cx + half * 0.54, rear_glass_top,
            cx + half * 0.62, rear_glass_bottom,
            cx - half * 0.62, rear_glass_bottom,
            fill="#BFD4E6", outline="#8AA6BD",
        )
        self.create_line(cx, top + 16, cx, bottom - 16, fill="#CED5DE", width=2)
        self.create_text(cx, (top + bottom) / 2, text="PUBLIC_TARGET\nPDC", justify="center",
                         fill=BLUE, font=("Microsoft YaHei UI", 12, "bold"))
        self.create_text(cx, top + 12, text="FRONT", fill=MUTED,
                         font=("Consolas", 7, "bold"))

    # /***************************************************************************
    #  * 函数名称: AlgorithmDistanceCanvas.redraw
    #  *
    #  * 功能描述: 按原上位机空间顺序重绘前后8扇区及左右各8个纵向分区
    #  *
    #  * 输入参数: 无；使用当前画布尺寸和最近一次0x300解码快照
    #  *
    #  * 输出参数: 无
    #  *
    #  * 返回值: 无
    #  *
    #  * 其它说明: 窗口缩放或新数据到达时调用；32个分区始终独立显示和着色
    #  *
    #  * 修改日期                版本号       修改人                 修改内容
    #  * 2026-10-07 11:30:00     V0.1         阙华庭（Ethan Quay）   初次创建
    #  ***************************************************************************/
    @responsive_redraw
    def redraw(self) -> None:
        self.delete("all")
        width = float(self.design_size[0])
        height = float(self.design_size[1])
        cx = width / 2
        top_limit = 54.0
        bottom_limit = height - 54.0

        # 参考“扇区示意.png”：长车身为视觉主体，前后半环只占较窄空间。
        car_width = min(150.0, width * 0.235)
        car_height = min(350.0, car_width * 2.30, (bottom_limit - top_limit) * 0.72)
        car_top = (top_limit + bottom_limit - car_height) / 2
        car_bottom = car_top + car_height
        car_left = cx - car_width / 2
        car_right = cx + car_width / 2

        fan_outer_radius_x = min(width * 0.36, car_width * 1.43)
        fan_inner_radius_x = car_width * 0.48
        fan_outer_radius_y = min(112.0, max(72.0, car_height * 0.34))
        fan_inner_radius_y = max(15.0, car_height * 0.055)
        front_center_y = car_top + 11.0
        rear_center_y = car_bottom - 11.0

        front_outer: list[tuple[float, float]] = []
        front_inner: list[tuple[float, float]] = []
        rear_outer: list[tuple[float, float]] = []
        rear_inner: list[tuple[float, float]] = []
        for boundary in range(9):
            theta = math.pi - math.pi * boundary / 8
            cosine = math.cos(theta)
            sine = math.sin(theta)
            front_outer.append((
                cx + fan_outer_radius_x * cosine,
                front_center_y - fan_outer_radius_y * sine,
            ))
            front_inner.append((
                cx + fan_inner_radius_x * cosine,
                front_center_y - fan_inner_radius_y * sine,
            ))
            rear_outer.append((
                cx + fan_outer_radius_x * cosine,
                rear_center_y + fan_outer_radius_y * sine,
            ))
            rear_inner.append((
                cx + fan_inner_radius_x * cosine,
                rear_center_y + fan_inner_radius_y * sine,
            ))

        for index, zone in enumerate(ALGORITHM_FRONT_LAYOUT):
            outer1, outer2 = front_outer[index], front_outer[index + 1]
            inner1, inner2 = front_inner[index], front_inner[index + 1]
            theta = math.pi - math.pi * (index + 0.5) / 8
            label_position = (
                cx + (fan_outer_radius_x + 22.0) * math.cos(theta),
                front_center_y - (fan_outer_radius_y + 14.0) * math.sin(theta),
            )
            self._draw_zone(
                [outer1[0], outer1[1], outer2[0], outer2[1],
                 inner2[0], inner2[1], inner1[0], inner1[1]],
                zone, font_size=8, label_position=label_position,
            )

        for index, zone in enumerate(ALGORITHM_REAR_LAYOUT):
            inner1, inner2 = rear_inner[index], rear_inner[index + 1]
            outer1, outer2 = rear_outer[index], rear_outer[index + 1]
            theta = math.pi - math.pi * (index + 0.5) / 8
            label_position = (
                cx + (fan_outer_radius_x + 22.0) * math.cos(theta),
                rear_center_y + (fan_outer_radius_y + 14.0) * math.sin(theta),
            )
            self._draw_zone(
                [inner1[0], inner1[1], inner2[0], inner2[1],
                 outer2[0], outer2[1], outer1[0], outer1[1]],
                zone, font_size=8, label_position=label_position,
            )

        side_gap = max(25.0, car_width * 0.22)
        side_width = min(82.0, car_width * 0.60)
        side_top = car_top + 17.0
        side_bottom = car_bottom - 17.0
        row_gap = 4.0
        row_height = (side_bottom - side_top - 7 * row_gap) / 8
        left_x2 = car_left - side_gap
        left_x1 = left_x2 - side_width
        right_x1 = car_right + side_gap
        right_x2 = right_x1 + side_width
        for index, (left_zone, right_zone) in enumerate(
            zip(ALGORITHM_LEFT_LAYOUT, ALGORITHM_RIGHT_LAYOUT)
        ):
            y1 = side_top + index * (row_height + row_gap)
            y2 = y1 + row_height
            self._draw_zone(
                [left_x1, y1, left_x2, y1, left_x2, y2, left_x1, y2],
                left_zone, font_size=8,
                label_position=(left_x1 - 9.0, (y1 + y2) / 2), label_anchor="e",
            )
            self._draw_zone(
                [right_x1, y1, right_x2, y1, right_x2, y2, right_x1, y2],
                right_zone, font_size=8,
                label_position=(right_x2 + 9.0, (y1 + y2) / 2), label_anchor="w",
            )

        # 车辆最后绘制，使前后半环与车头/车尾自然叠接，复刻原WinPDC层次。
        self._draw_vehicle(cx, car_top, car_bottom, car_width)
        self.create_text(cx, height - 13, text="单位: cm  |  32个独立算法分区",
                         fill=MUTED, font=("Microsoft YaHei UI", 8))



class PdcXcpPanel(ttk.Frame):
    def __init__(self, master, *, a2l_var, dbc_var, log_dir_var,
                 protect_output=None, on_status=None, on_saved=None) -> None:
        """建立当前采集面板与连接前模式选择；构造时不自动连接设备。"""
        super().__init__(master)
        self._timers = set()
        self._disposed = False
        self.protect_output = protect_output or (lambda path: path)
        self.on_status = on_status or (lambda text: None)
        self.on_saved = on_saved or (lambda directory: None)
        self.events = CaptureEvents()
        self.worker: UnifiedCaptureWorker | None = None
        self.pending_by_id: dict[int, dict[str, Any]] = {}
        self.pool_state: dict[int, str] = {}
        self.latest_decoded: dict[int, dict[str, Any]] = {}
        self.last_render = 0.0
        self.last_log_by_id: dict[int, float] = {}
        self.live_cache = {}
        self.last_record_summary = None
        self._ui_record_update = 0.0

        self.a2l_var = a2l_var
        self.dbc_var = dbc_var
        self.log_dir_var = log_dir_var
        self.local_ip_var = tk.StringVar(master=self, value="198.18.36.100")
        self.local_port_var = tk.StringVar(master=self, value="8888")
        self.remote_ip_var = tk.StringVar(master=self, value="198.18.36.1")
        self.remote_port_var = tk.StringVar(master=self, value="8888")
        self.status_var = tk.StringVar(master=self, value="\u5c31\u7eea\uff1a\u7b49\u5f85\u8fde\u63a5")
        self.summary_var = tk.StringVar(master=self, value="XCP -- | 0x300 -- | Replay 0/14")
        self.record_var = tk.StringVar(master=self, value="当前未录制")
        self.full_raw_var = tk.BooleanVar(master=self, value=False)
        self.record_quality_var = tk.StringVar(master=self, value="尚无本次录制验收结果")
        self.record_metrics_var = tk.StringVar(master=self, value="等待本次录制")
        self.output_hint_var = tk.StringVar(master=self, value="连接后修改路径立即应用；录制中应用会新建分段")
        self.health_var = tk.StringVar(master=self, value="PDC实时性：尚未连接")

        self.algorithm_canvas: AlgorithmDistanceCanvas
        self.dece_items: dict[str, str] = {}
        self.raw_items: dict[str, str] = {}
        self.flag_trees: dict[int, ttk.Treeview] = {}
        self.flag_items: dict[int, dict[str, str]] = {}
        self.record_items: dict[int, str] = {}

        self._build_connection_panel()
        self._build_record_toolbar()
        self._build_notebook()
        self.notebook.bind("<<NotebookTabChanged>>", self._refresh_live_tab, add="+")
        self._build_footer()
        if not self._disposed:
            self._schedule(20, self._poll_events)

    def _build_header(self) -> None:
        header = ttk.Frame(self, padding=(18, 14, 18, 8))
        header.pack(fill="x")
        left = ttk.Frame(header)
        left.pack(side="left", fill="x", expand=True)
        ttk.Label(left, text="PDC / DECE XCP PROJECT CONSOLE", style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            left,
            text="\u677f\u7aef\u539f\u59cb\u6570\u636e\u76d1\u63a7  |  \u7b97\u6cd5/\u6700\u7ec8\u8f93\u51fa  |  \u4eff\u771f\u56de\u704c\u5f55\u5236",
            foreground=MUTED,
        ).pack(anchor="w", pady=(3, 0))
        ttk.Label(header, textvariable=self.status_var, style="Status.TLabel").pack(side="right", padx=(12, 0))

    def _build_connection_panel(self) -> None:
        panel = ttk.Frame(self, style="Panel.TFrame", padding=12)
        panel.pack(fill="x", padx=18, pady=(0, 10))
        for column in (1, 3, 5, 7):
            panel.columnconfigure(column, weight=1)

        ttk.Label(panel, text="A2L", style="Panel.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Entry(panel, textvariable=self.a2l_var).grid(row=0, column=1, columnspan=3, sticky="ew", padx=(6, 6))
        ttk.Button(panel, text="...", width=3, command=lambda: self._browse_file(self.a2l_var, "*.a2l")).grid(row=0, column=4)
        ttk.Label(panel, text="DBC", style="Panel.TLabel").grid(row=0, column=5, sticky="e", padx=(12, 0))
        ttk.Entry(panel, textvariable=self.dbc_var).grid(row=0, column=6, columnspan=2, sticky="ew", padx=(6, 6))
        ttk.Button(panel, text="...", width=3, command=lambda: self._browse_file(self.dbc_var, "*.dbc")).grid(row=0, column=8)

        fields = [
            ("PC IP", self.local_ip_var), ("PC Port", self.local_port_var),
            ("MCU IP", self.remote_ip_var), ("MCU Port", self.remote_port_var),
        ]
        for index, (label, variable) in enumerate(fields):
            base = index * 2
            ttk.Label(panel, text=label, style="Panel.TLabel").grid(row=1, column=base, sticky="e", pady=(9, 0))
            ttk.Entry(panel, textvariable=variable, width=18).grid(
                row=1, column=base + 1, sticky="ew", padx=(6, 10), pady=(9, 0))

        button_frame = ttk.Frame(panel, style="Panel.TFrame")
        button_frame.grid(row=1, column=8, sticky="e", pady=(9, 0))
        self.start_button = ttk.Button(button_frame, text=LABELS["connect"], style="Primary.TButton", command=self._start)
        self.start_button.pack(side="left", padx=(0, 6))
        self.stop_button = ttk.Button(button_frame, text=LABELS["stop"], command=self._stop, state="disabled")
        self.stop_button.pack(side="left")

    def _build_record_toolbar(self):
        """常驻顶部录制条，实车查看任一页都可立即开启录制。"""
        frame=ttk.Frame(self,style="Panel.TFrame",padding=(8,5))
        self.record_controls=frame
        frame.pack(fill="x",padx=4,pady=(2,3))
        first=ttk.Frame(frame,style="Panel.TFrame");first.pack(fill="x")
        self.record_button=ttk.Button(first,text=LABELS["start_record"],style="Primary.TButton",
            command=self._toggle_record,state="disabled")
        self.record_button.pack(side="left",padx=(0,6))
        self.full_raw_check=ttk.Checkbutton(first,text="完整32项原始记录",variable=self.full_raw_var)
        self.full_raw_check.pack(side="left",padx=6)
        self.record_light=ttk.Label(first,text="● 未录制",foreground="#667085")
        self.record_light.pack(side="left",padx=(0,8))
        self.health_label=ttk.Label(first,textvariable=self.health_var)
        self.health_label.pack(side="left",fill="x",expand=True)
        ttk.Label(first,textvariable=self.record_metrics_var).pack(side="right",padx=6)
        second=ttk.Frame(frame,style="Panel.TFrame");second.pack(fill="x",pady=(3,0))
        ttk.Label(second,text="Output / 录制目录").pack(side="left")
        self.record_output_entry=ttk.Entry(second,textvariable=self.log_dir_var)
        self.record_output_entry.pack(side="left",fill="x",expand=True,padx=6)
        self.record_output_entry.bind("<Return>",lambda _event:self._apply_output())
        self.record_choose_button=ttk.Button(second,text="浏览",command=self._browse_record_output)
        self.record_choose_button.pack(side="left")
        self.output_apply_button=ttk.Button(second,text="应用/录制中分段切换",command=self._apply_output)
        self.output_apply_button.pack(side="left",padx=4)
        self.record_open_button=ttk.Button(second,text=LABELS["open_dir"],command=self._open_log_dir)
        self.record_open_button.pack(side="left")
        ttk.Label(frame,textvariable=self.output_hint_var,wraplength=1050,
                  style="Muted.TLabel").pack(anchor="w",pady=(2,0))


    def _apply_output(self):
        """校验并热更新录制目录；活动录制在采集线程边界切换独立分段。"""
        try:
            value=self.log_dir_var.get().strip()
            if not value:raise ValueError("录制目录不能为空")
            path=self.protect_output(Path(value).expanduser())
            if not path.is_absolute():raise ValueError("录制目录必须是绝对路径")
            path.mkdir(parents=True,exist_ok=True)
            self.log_dir_var.set(str(path))
            if self.worker is not None:self.worker.set_output_root(path)
            studio=getattr(self,"studio",None)
            if studio is not None:studio._save()
            active=self.worker is not None and self.worker.record_request.is_set()
            self.output_hint_var.set("目录已应用："+str(path)+
                ("；当前文件保留在原目录，采集线程将新建下一录制分段" if active else
                 "；当前XCP连接保持不变，开始录制立即使用此目录"))
            return True
        except (OSError,ValueError) as error:
            self.output_hint_var.set("目录未应用/未生效，当前录制不变："+str(error))
            messagebox.showerror("录制目录无效",str(error),parent=self)
            return False

    def _browse_record_output(self):
        value=filedialog.askdirectory(parent=self,initialdir=self.log_dir_var.get() or None)
        if value:
            self.log_dir_var.set(value)
            self._apply_output()

    def _build_notebook(self) -> None:
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True, padx=4, pady=(0, 4))
        self._build_overview_tab()
        self._build_dece_tab()
        self._build_raw_tab()
        self._build_flags_tab()
        self._build_record_tab()

    def _build_overview_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=10)
        self.notebook.add(tab, text=LABELS["overview"])
        tab.columnconfigure(0, weight=1, uniform="overview")
        tab.columnconfigure(1, weight=1, uniform="overview")
        tab.rowconfigure(0, weight=1)

        left = ttk.Frame(tab, style="Panel.TFrame", padding=10)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        self.final_canvas = FinalOutputCanvas(left)
        self.final_canvas.pack(fill="both", expand=True)

        right = ttk.Frame(tab, style="Panel.TFrame", padding=10)
        right.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        ttk.Label(right, text=LABELS["algorithm"], style="Section.TLabel").pack(anchor="w", pady=(0, 8))
        self.algorithm_canvas = AlgorithmDistanceCanvas(right)
        self.algorithm_canvas.pack(fill="both", expand=True)

    @staticmethod
    def _make_tree(parent: tk.Misc, columns: Iterable[str], headings: Iterable[str],
                   widths: Iterable[int]) -> ttk.Treeview:
        columns = tuple(columns)
        tree = ttk.Treeview(parent, columns=columns, show="headings")
        for column, heading, width in zip(columns, headings, widths):
            tree.heading(column, text=heading)
            tree.column(column, width=width, minwidth=60, anchor="center", stretch=True)
        yscroll = ttk.Scrollbar(parent, orient="vertical", command=tree.yview)
        xscroll = ttk.Scrollbar(parent, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)
        tree.grid(row=0, column=0, sticky="nsew")
        yscroll.grid(row=0, column=1, sticky="ns")
        xscroll.grid(row=1, column=0, sticky="ew")
        parent.rowconfigure(0, weight=1)
        parent.columnconfigure(0, weight=1)
        return tree

    def _build_dece_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=10)
        self.notebook.add(tab, text=LABELS["dece"])
        info = ttk.Label(
            tab,
            text="0x200 / 0x201  |  NearDet, Noise, Object Distance, Peak Height, Work Mode",
            style="Status.TLabel",
        )
        info.pack(fill="x", pady=(0, 8))
        holder = ttk.Frame(tab, style="Panel.TFrame")
        holder.pack(fill="both", expand=True)
        columns = ("sensor", "source", "state", "work", "near", "noise", "d1", "d2", "p1", "p2", "hidden", "meta")
        headings = ("Sensor", "CAN ID", "Pool", "Work", "NearDet", "Noise", "Obj1 Dis", "Obj2 Dis", "Peak1", "Peak2", "NoDisplay", "XCP Cnt")
        widths = (75, 75, 130, 70, 75, 75, 85, 85, 80, 80, 90, 75)
        self.dece_tree = self._make_tree(holder, columns, headings, widths)
        for frame_id, sensors in ((0x200, ("FLS", "FL", "FML", "FMR", "FR", "FRS")),
                                  (0x201, ("RLS", "RL", "RML", "RMR", "RR", "RRS"))):
            for sensor in sensors:
                self.dece_items[sensor] = self.dece_tree.insert(
                    "", "end", values=(sensor, f"0x{frame_id:03X}", LABELS["not_seen"], "--", "--", "--", "--", "--", "--", "--", "--", "--"))

    def _build_raw_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=10)
        self.notebook.add(tab, text=LABELS["raw"])
        ttk.Label(
            tab,
            text="0x6F4 - 0x6FF  |  Raw payload is recorded byte-for-byte; table values are display-only DBC decoding.",
            style="Status.TLabel",
        ).pack(fill="x", pady=(0, 8))
        holder = ttk.Frame(tab, style="Panel.TFrame")
        holder.pack(fill="both", expand=True)
        columns = ("sensor", "id", "state", "work", "flag", "cnt", "master", "left", "right", "echo", "nfd", "noise", "meta")
        headings = ("Sensor", "CAN ID", "Pool", "Work", "UpdateFlg", "UpdateCnt", "Master D0..3", "Left D0..3", "Right D0..3", "Echo L/M/R", "NFD Dis", "NoiseSum", "XCP Cnt")
        widths = (70, 75, 125, 65, 80, 80, 210, 210, 210, 110, 80, 90, 75)
        self.raw_tree = self._make_tree(holder, columns, headings, widths)
        for spec in RAW_ECHO_SPECS:
            sensor = RAW_SENSOR_BY_ID[spec.frame_id]
            self.raw_items[sensor] = self.raw_tree.insert(
                "", "end", values=(sensor, f"0x{spec.frame_id:03X}", LABELS["not_seen"], "--", "--", "--", "--", "--", "--", "--", "--", "--", "--"))

    def _build_flags_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=10)
        self.notebook.add(tab, text=LABELS["flags"])
        panes = ttk.Panedwindow(tab, orient="horizontal")
        panes.pack(fill="both", expand=True)
        definitions = (
            (0x300, "0x300 PDC Output Flags"),
            (0x401, "0x401 PDC State Input"),
            (0x6F3, "0x6F3 Vehicle / NFD / Noise Flags"),
        )
        for frame_id, title in definitions:
            frame = ttk.Labelframe(panes, text=title, padding=6)
            panes.add(frame, weight=1)
            tree = ttk.Treeview(frame, columns=("name", "value"), show="headings")
            tree.heading("name", text="Signal")
            tree.heading("value", text="Value")
            tree.column("name", width=210, anchor="w")
            tree.column("value", width=85, anchor="center")
            scroll = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
            tree.configure(yscrollcommand=scroll.set)
            tree.pack(side="left", fill="both", expand=True)
            scroll.pack(side="right", fill="y")
            self.flag_trees[frame_id] = tree
            self.flag_items[frame_id] = {}

    def _build_record_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=10)
        self.notebook.add(tab, text=LABELS["record"])
        tab.columnconfigure(0, weight=3)
        tab.columnconfigure(1, weight=2)
        tab.rowconfigure(2, weight=1)

        ttk.Label(tab,textvariable=self.record_quality_var,wraplength=950,
                  foreground="#9A5A00").grid(row=0,column=0,columnspan=2,sticky="ew",pady=(0,4))
        ttk.Label(tab,textvariable=self.record_metrics_var,wraplength=950).grid(
            row=1,column=0,columnspan=2,sticky="ew",pady=(0,8))

        left = ttk.Labelframe(tab, text=LABELS["record_contract"], padding=6)
        left.grid(row=2, column=0, sticky="nsew", padx=(0, 4))
        columns = ("id", "role", "state", "read", "record", "required")
        headings = ("CAN ID", "Role", "State", "Read", "Recorded", "Replay Required")
        widths = (80, 210, 170, 75, 85, 110)
        self.record_tree = self._make_tree(left, columns, headings, widths)
        for spec in ALL_CAPTURE_SPECS:
            required = "YES" if spec.frame_id in REPLAY_REQUIRED_IDS else "REF"
            self.record_items[spec.frame_id] = self.record_tree.insert(
                "", "end", values=(f"0x{spec.frame_id:03X}", spec.role, LABELS["not_seen"], 0, 0, required))

        right = ttk.Labelframe(tab, text=LABELS["log"], padding=6)
        right.grid(row=2, column=1, sticky="nsew", padx=(4, 0))
        self.log_text = tk.Text(right, bg="#FFFFFF", fg=TEXT, insertbackground=TEXT,
                                relief="flat", wrap="word", font=("Consolas", 9))
        log_scroll = ttk.Scrollbar(right, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=log_scroll.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        log_scroll.pack(side="right", fill="y")

    def _build_footer(self) -> None:
        footer = ttk.Frame(self, padding=(18, 0, 18, 10))
        footer.pack(fill="x")
        ttk.Label(footer, textvariable=self.summary_var).pack(side="left")
        ttk.Label(footer, text="Read-only XCP | no ECU memory write", foreground=MUTED).pack(side="right")


    def _browse_file(self, variable: tk.StringVar, pattern: str) -> None:
        value = filedialog.askopenfilename(parent=self, filetypes=[("Project file", pattern), ("All files", "*.*")])
        if value:
            variable.set(value)

    def _browse_directory(self) -> None:
        value = filedialog.askdirectory(parent=self, initialdir=self.log_dir_var.get())
        if value:
            self.log_dir_var.set(value)
            self._apply_output()

    def _open_log_dir(self) -> None:
        path = Path(self.log_dir_var.get().strip())
        path = self.protect_output(path)
        path.mkdir(parents=True, exist_ok=True)
        os.startfile(path)  # type: ignore[attr-defined]

    def _append_log(self, text: str) -> None:
        stamp = dt.datetime.now().strftime("%H:%M:%S.%f")[:-3]
        self.log_text.insert("end", f"[{stamp}] {text}\n")
        lines = int(self.log_text.index("end-1c").split(".")[0])
        if lines > 800:
            self.log_text.delete("1.0", "120.0")
        if self.log_text.winfo_ismapped(): self.log_text.see("end")

    def _start(self) -> None:
        """校验文件与输出目录，按连接时固定模式启动只读采集线程。"""
        if self.worker is not None:
            return
        try:
            a2l = Path(self.a2l_var.get().strip())
            dbc = Path(self.dbc_var.get().strip())
            output = Path(self.log_dir_var.get().strip())
            if not a2l.is_file():
                raise FileNotFoundError(f"A2L not found: {a2l}")
            if not dbc.is_file():
                raise FileNotFoundError(f"DBC not found: {dbc}")
            # Fail before the thread starts if any required A2L pool is absent or has a bad length.
            locations = parse_a2l_locations(a2l, ALL_CAPTURE_SPECS)
            MultiFrameDecoder(dbc)
            output = self.protect_output(output)
            output.mkdir(parents=True, exist_ok=True)
            config = CaptureConfig(
                a2l, dbc, output,
                self.local_ip_var.get().strip(), int(self.local_port_var.get()),
                self.remote_ip_var.get().strip(), int(self.remote_port_var.get()),
                0.35, getattr(self,'capture_binding',None), bool(self.full_raw_var.get()),
            )
            self.pool_state.clear()
            self.latest_decoded.clear()
            self.pending_by_id.clear()
            self.live_cache.clear()
            while True:
                try:self.events.get_nowait()
                except queue.Empty:break
            self.worker = UnifiedCaptureWorker(config, self.events)
            self.worker.start()
            self.full_raw_check.configure(state="disabled")
            self.start_button.configure(state="disabled")
            self.stop_button.configure(state="normal")
            self.record_button.configure(state="disabled")
            self.status_var.set("\u6b63\u5728\u8fde\u63a5XCP...")
            self._append_log(
                f"Contract OK: {len(locations)} pools; replay requires "
                + ", ".join(f"0x{x:03X}" for x in REPLAY_REQUIRED_IDS))
        except Exception as exc:
            messagebox.showerror("连接失败", str(exc), parent=self)
            self.status_var.set("连接失败：" + str(exc))
            self._append_log(f"Start failed: {exc}")

    def _stop(self) -> None:
        if self.worker is not None:
            self.worker.stop()
            self.status_var.set("\u6b63\u5728\u505c\u6b62...")

    def _toggle_record(self) -> None:
        if self.worker is None:
            return
        enabled = not self.worker.record_request.is_set()
        if enabled and not self._apply_output():return
        self.worker.set_recording(enabled)
        self.record_button.configure(text=LABELS["stop_record"] if enabled else LABELS["start_record"])
        if enabled:
            self.last_record_summary=None
            self.record_quality_var.set("当前录制尚未结束，覆盖/采样质量待验收")
            self.record_var.set("\u6b63\u5728\u521b\u5efa\u591a\u62a5\u6587\u56de\u704cASC...")

    def _poll_events(self) -> None:
        """消费采集事件并显示本次覆盖；完整原始记录状态以保存的manifest为准。"""
        try:
            processed = 0
            while processed < 500:
                kind, payload = self.events.get_nowait()
                processed += 1
                if kind == "snapshot":
                    snapshot: PoolSnapshot = payload["snapshot"]
                    self.pending_by_id[snapshot.location.spec.frame_id] = payload
                elif kind == "connected":
                    self.status_var.set("XCP已连接，正在校验回放输入池")
                    self.record_button.configure(state="disabled")
                    self._append_log(f"CONNECT response: {payload['response']}")
                elif kind == "contract_ready":
                    self.status_var.set("回放输入池有效，可以开始录制")
                    self.record_button.configure(state="normal")
                    self._append_log(
                        "Replay contract ready: "
                        + ", ".join(f"0x{x:03X}" for x in payload))
                elif kind == "record_blocked":
                    self.record_button.configure(state="disabled", text=LABELS["start_record"])
                    self.record_var.set("\u5f55\u5236\u88ab\u963b\u6b62\uff1a\u5fc5\u9700\u8f93\u5165\u6c60\u5c1a\u672a\u5168\u90e8\u6709\u6548")
                    self._append_log(
                        "Recording blocked; missing required pools: "
                        + ", ".join(f"0x{x:03X}" for x in payload))
                elif kind == "pool_error":
                    frame_id, message = payload
                    self.pool_state[frame_id] = LABELS["inactive"]
                    self.live_cache.pop(frame_id,None)
                    self.pending_by_id.pop(frame_id,None)
                    if frame_id==0x300:self._update_pdc({})
                    self._mark_pool_error(frame_id, message)
                elif kind == "recording":
                    enabled, directory = payload[:2]
                    summary=payload[2] if len(payload)>2 else None
                    if enabled:
                        self.record_quality_var.set("当前分段录制中；停止或切换目录后报告实际覆盖")
                    if summary is not None:
                        self.last_record_summary=summary
                        duration=summary.get("recording_duration_s",0)
                        quality=summary.get("capture_quality","not_verified")
                        sparse=summary.get("sparse_required_ids",[])
                        missing=summary.get("missing_required_ids",[])
                        first=summary.get("asc_first_time_s");last=summary.get("asc_last_time_s")
                        span=(f"ASC {first:.3f}–{last:.3f}s" if first is not None and last is not None
                              else "ASC无有效输入样本")
                        self.record_quality_var.set(
                            f"录制墙钟{duration:.2f}s；{span}；保存{summary.get('recorded_rows',0)}帧；"
                            +("缺失输入："+",".join(missing) if missing else
                              "采样缺口："+",".join(sparse[:10])+"，数据不完整" if sparse else
                              "录制中断，请检查manifest" if quality=="capture_interrupted" else
                              "未观察到采样缺口（仍需台架验证）"))
                        self._append_log("录制质量："+self.record_quality_var.get())
                        raw_summary=summary.get('full32_raw')
                        if raw_summary:
                            self.record_quality_var.set(self.record_quality_var.get()+
                                f"；原始对象{raw_summary['observed_objects']}/32，未发布发送池{len(raw_summary['unpublished_send_objects'])}项")
                            self._append_log("完整原始记录："+str(directory / raw_summary['file']))
                    self.record_var.set(
                        ("\u6b63\u5728\u5f55\u5236\uff1a" if enabled else "\u5f55\u5236\u5df2\u4fdd\u5b58\uff1a") + str(directory))
                    self.record_button.configure(text=LABELS["stop_record"] if enabled else LABELS["start_record"])
                    self._append_log(("Recording started: " if enabled else "Recording saved: ") + str(directory))
                    if not enabled: self.on_saved(Path(directory))
                elif kind == "output_error":
                    self.output_hint_var.set("目录/录制请求失败；原会话未迁移："+str(payload))
                    self._append_log(self.output_hint_var.get())
                    if self.worker and not self.worker.record_request.is_set():
                        self.record_button.configure(text=LABELS["start_record"])
                elif kind == "pool_skipped":
                    ident,message=payload
                    self.pool_state[ident]="未轮询："+message
                elif kind == "transport_info":
                    self._append_log(str(payload))
                elif kind == "fatal":
                    self.record_quality_var.set("采集异常中断；数据仅保存已观察部分，不作为完整性能回灌")
                    self.status_var.set("\u91c7\u96c6\u5931\u8d25")
                    self._append_log(payload)
                    messagebox.showerror("采集失败", payload, parent=self)
                elif kind == "stopped":
                    self.status_var.set("\u5df2\u505c\u6b62")
                    self.start_button.configure(state="normal")
                    self.stop_button.configure(state="disabled")
                    self.record_button.configure(state="disabled", text=LABELS["start_record"])
                    self.worker = None
                    self.full_raw_check.configure(state="normal")
                    self.record_light.configure(text="● 已停止录制",foreground="#667085")
                    self.health_var.set("XCP已停止；图形保留最后一次真实样本")
        except queue.Empty:
            pass

        status = self.status_var.get()
        if status != getattr(self, '_previous_status', None):
            self._previous_status = status
            self.on_status(status)
        now = time.monotonic()
        if self.pending_by_id:
            pending=list(self.pending_by_id.values())
            self.pending_by_id.clear()
            for data in pending:
                snapshot=data["snapshot"]
                ident=snapshot.location.spec.frame_id
                self.live_cache[ident]=data
                self.latest_decoded[ident]=data["decoded"]
                self.pool_state[ident]=LABELS["online"] if data["decision"].should_record else "已读取/无新帧"
            self._refresh_live_tab()
            self.last_render=now
        self._refresh_capture_health()
        if not self._disposed:self._schedule(20,self._poll_events)

    def _refresh_live_tab(self,event=None):
        """仅绘制当前页；各ID最新原始快照已由独立录制链路保存，不因隐藏而停止采集。"""
        if not self.live_cache:return
        try:index=self.notebook.index(self.notebook.select())
        except tk.TclError:return
        if index==0:
            row=self.live_cache.get(0x300)
            if row:self._update_pdc(row["decoded"])
        elif index==1:
            for ident in (0x200,0x201):
                row=self.live_cache.get(ident)
                if row:self._update_dece(ident,row["decoded"],row["snapshot"])
        elif index==2:
            for ident in RAW_SENSOR_BY_ID:
                row=self.live_cache.get(ident)
                if row:self._update_raw(ident,row["decoded"],row["snapshot"])
        elif index==3:
            for ident in self.flag_trees:
                row=self.live_cache.get(ident)
                if row:self._update_flags(ident,row["decoded"])
        elif index==4:
            row=max(self.live_cache.values(),key=lambda x:x["snapshot"].monotonic_ns)
            self._update_record_contract(row)

    def _render_snapshot(self,data):
        """兼容单帧显示调用，缓存后按当前可见页绘制。"""
        ident=data["snapshot"].location.spec.frame_id
        self.live_cache[ident]=data
        self.latest_decoded[ident]=data["decoded"]
        self.pool_state[ident]=LABELS["online"]
        self._refresh_live_tab()

    def _refresh_capture_health(self):
        """显示实际0x300到达间隔/显示队列年龄与录制时长，不能把读取耗时当整链路延迟。"""
        if self.worker is None:return
        now=time.monotonic()
        if now-self._ui_record_update<0.1:return
        self._ui_record_update=now
        row=self.live_cache.get(0x300)
        if row:
            age=max(0,(time.monotonic_ns()-row["snapshot"].monotonic_ns)/1_000_000)
            gap=row.get("sample_gap_ms")
            gap_text="首次样本" if gap is None else f"采样间隔{gap:.0f}ms"
            protocol="SHORT_UPLOAD" if self.worker.client.short_upload_supported else "兼容UPLOAD"
            self.health_var.set(f"PDC {gap_text} · 显示年龄{age:.0f}ms · {protocol}")
            self.health_label.configure(foreground="#C00000" if age>250 or gap is not None and gap>150 else "#126B3B")
        writer=self.worker.writer
        if writer is not None:
            elapsed=writer.elapsed()
            self.record_light.configure(text=f"● 录制中 {elapsed:.1f}s / {writer.rows}帧",
                                        foreground="#C00000")
            self.record_metrics_var.set(f"本段 {elapsed:.1f}s · {writer.rows}帧")
        elif self.worker.record_request.is_set():
            self.record_light.configure(text="● 等待首样本",foreground="#9A5A00")
        else:self.record_light.configure(text="● 监控中 / 未录制",foreground="#126B3B")
        self.summary_var.set(self.health_var.get()+" | 回灌输入 "+
                             str(sum(k in self.latest_decoded for k in REPLAY_REQUIRED_IDS))+"/14")

    def _update_pdc(self, decoded: dict[str, Any]) -> None:
        final={k:decoded.get(k) for k in self.final_canvas.values}
        algorithm={k:decoded.get(k) for k in self.algorithm_canvas.values}
        if final!=self.final_canvas.values:self.final_canvas.update_values(decoded)
        if algorithm!=self.algorithm_canvas.values:self.algorithm_canvas.update_values(decoded)

    def _update_dece(self, frame_id: int, decoded: dict[str, Any], snapshot: PoolSnapshot) -> None:
        sensors = ("FLS", "FL", "FML", "FMR", "FR", "FRS") if frame_id == 0x200 else ("RLS", "RL", "RML", "RMR", "RR", "RRS")
        for sensor in sensors:
            values = (
                sensor, f"0x{frame_id:03X}", self.pool_state[frame_id],
                format_value(decoded.get(f"{sensor}_SnsWorkMode")),
                format_value(decoded.get(f"{sensor}_NearDetFlag")),
                format_value(decoded.get(f"{sensor}_SnsNoiseState")),
                format_value(decoded.get(f"{sensor}_RxObj1_Dis")),
                format_value(decoded.get(f"{sensor}_RxObj2_Dis")),
                format_value(decoded.get(f"{sensor}_RxObj1_PeakHight")),
                format_value(decoded.get(f"{sensor}_RxObj2_PeakHight")),
                format_value(decoded.get(f"{sensor}_DE_CE_NoDisplay")),
                ("--" if snapshot.pool_counter is None else f"{snapshot.pool_counter:X}"),
            )
            self.dece_tree.item(self.dece_items[sensor], values=values)

    @staticmethod
    def _series(decoded: dict[str, Any], prefix: str, count: int = 4) -> str:
        return "/".join(format_value(decoded.get(f"{prefix}_{index}")) for index in range(count))

    def _update_raw(self, frame_id: int, decoded: dict[str, Any], snapshot: PoolSnapshot) -> None:
        sensor = RAW_SENSOR_BY_ID[frame_id]
        values = (
            sensor, f"0x{frame_id:03X}", self.pool_state[frame_id],
            format_value(decoded.get("SnsWorkSts")), format_value(decoded.get("UpdateFlg")),
            format_value(decoded.get("Update_Cnt")), self._series(decoded, "Master_Distance"),
            self._series(decoded, "LeftListen_Distance"), self._series(decoded, "RightListen_Distance"),
            "/".join(format_value(decoded.get(name)) for name in ("LeftEchoCnt", "MasterEchoCnt", "RightEchoCnt")),
            format_value(decoded.get("NFD_Cal_Dis")), format_value(decoded.get("NoiseSum")),
            ("--" if snapshot.pool_counter is None else f"{snapshot.pool_counter:X}"),
        )
        self.raw_tree.item(self.raw_items[sensor], values=values)

    def _flag_names(self, frame_id: int, decoded: dict[str, Any]) -> list[str]:
        if frame_id == 0x401:
            return sorted(decoded)
        if frame_id == 0x300:
            keys = ("Sts", "Fault", "Warn", "Work", "Mute", "Min_Dis")
            return [name for name in sorted(decoded) if any(key in name for key in keys)]
        keys = ("Flag", "Status", "Sts", "Car_", "PAS_", "NFD", "Noise", "Covered", "Gravel")
        return [name for name in sorted(decoded) if any(key in name for key in keys)]

    def _update_flags(self, frame_id: int, decoded: dict[str, Any]) -> None:
        tree = self.flag_trees[frame_id]
        items = self.flag_items[frame_id]
        for name in self._flag_names(frame_id, decoded):
            value = format_value(decoded.get(name))
            if name not in items:
                items[name] = tree.insert("", "end", values=(name, value))
            else:
                tree.item(items[name], values=(name, value))

    def _update_record_contract(self, data: dict[str, Any]) -> None:
        read_counts: dict[int, int] = data["read_counts"]
        record_counts: dict[int, int] = data["record_counts"]
        for frame_id, item in self.record_items.items():
            values = list(self.record_tree.item(item, "values"))
            values[2] = self.pool_state.get(frame_id, LABELS["not_seen"])
            values[3] = read_counts.get(frame_id, 0)
            values[4] = record_counts.get(frame_id, 0)
            self.record_tree.item(item, values=values)

    def _mark_pool_error(self, frame_id: int, message: str) -> None:
        if frame_id in self.record_items:
            values = list(self.record_tree.item(self.record_items[frame_id], "values"))
            values[2] = LABELS["inactive"]
            self.record_tree.item(self.record_items[frame_id], values=values)
        if frame_id in (0x200, 0x201):
            sensors = ("FLS", "FL", "FML", "FMR", "FR", "FRS") if frame_id == 0x200 else ("RLS", "RL", "RML", "RMR", "RR", "RRS")
            for sensor in sensors:
                values = list(self.dece_tree.item(self.dece_items[sensor], "values"))
                values[2] = LABELS["inactive"]
                self.dece_tree.item(self.dece_items[sensor], values=values)
        if frame_id in RAW_SENSOR_BY_ID:
            sensor = RAW_SENSOR_BY_ID[frame_id]
            values = list(self.raw_tree.item(self.raw_items[sensor], "values"))
            values[2] = LABELS["inactive"]
            self.raw_tree.item(self.raw_items[sensor], values=values)
        now = time.monotonic()
        if now - self.last_log_by_id.get(frame_id, 0.0) >= 2.0:
            self._append_log(f"0x{frame_id:03X} unavailable: {message}")
            self.last_log_by_id[frame_id] = now

    def _schedule(self, ms, func):
        owner=self.winfo_toplevel()
        holder=[]
        def invoke():
            if holder:self._timers.discard(holder[0])
            if not self._disposed and self.winfo_exists():func()
        token=owner.after(ms,invoke)
        holder.append(token);self._timers.add(token)
        return token

    def shutdown(self, timeout=0):
        if self.worker is not None:
            self.worker.stop()
            if timeout: self.worker.join(timeout)
            if self.worker.is_alive(): return False
            self.worker = None
        self._disposed = True
        owner=self.winfo_toplevel()
        for token in list(self._timers):
            try: owner.after_cancel(token)
            except tk.TclError: pass
        self._timers.clear()
        return True

    def destroy(self):
        if not self.shutdown(timeout=2):
            raise RuntimeError("采集仍在收尾，请先停止录制和连接后再退出")
        super().destroy()


class PdcXcpGui(tk.Tk):
    """Compatibility standalone wrapper; HostSim only instantiates PdcXcpPanel."""
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("1500x920")
        apply_white_theme(self)
        a2l, dbc = default_paths()
        self.panel = PdcXcpPanel(self, a2l_var=tk.StringVar(self, str(a2l)),
            dbc_var=tk.StringVar(self, str(dbc)),
            log_dir_var=tk.StringVar(self, str(Path.home() / "Documents/PDC_XCP_Logs")))
        self.panel.pack(fill="both", expand=True)
        self.panel.record_button.pack(side="left",padx=4)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _on_close(self):
        if self.panel.shutdown(): self.destroy()
        else: self.after(50, self._on_close)


def default_paths() -> tuple[Path, Path]:
    """使用当前仓库的本机输入位置，不再访问原作者电脑的DBC和固件目录。"""
    from project_context import state_dir
    inputs=state_dir()/'inputs'
    return inputs/'select-firmware.a2l', inputs/'select-protocol.dbc'


def run_probe(args: argparse.Namespace) -> int:
    a2l = Path(args.a2l)
    dbc = Path(args.dbc)
    location = parse_a2l_locations(a2l, [next(spec for spec in ALL_CAPTURE_SPECS if spec.frame_id == 0x300)])[0]
    decoder = MultiFrameDecoder(dbc)
    client = XcpUdpClient(args.local_ip, args.local_port, args.remote_ip, args.remote_port, args.timeout)
    try:
        client.open()
        response = client.connect_xcp()
        started = time.perf_counter()
        raw = client.read_memory(location.address, location.spec.pool_length, location.address_extension)
        snapshot = parse_pool_snapshot(location, raw)
        decoded = decoder.decode(0x300, snapshot.payload)
        print(f"CONNECT={response.payload.hex(' ').upper()}")
        print(f"A2L_ADDRESS=0x{location.address:08X}")
        print(f"POOL_LEN={len(raw)} FLAG={snapshot.update_flag} COUNT={snapshot.pool_counter:X} ID=0x300")
        print(f"LATENCY_MS={(time.perf_counter() - started) * 1000.0:.2f}")
        for zone in ALGORITHM_ZONE_ORDER:
            print(f"{zone:4s}: D1={format_value(decoded.get(f'USS_{zone}1_Dis')):>4s} D2={format_value(decoded.get(f'USS_{zone}2_Dis')):>4s}")
        return 0
    finally:
        client.close()


def main() -> int:
    a2l, dbc = default_paths()
    parser = argparse.ArgumentParser(description="Unified PDC/DECE XCP project console")
    parser.add_argument("--probe", action="store_true")
    parser.add_argument("--a2l", default=str(a2l))
    parser.add_argument("--dbc", default=str(dbc))
    parser.add_argument("--local-ip", default="198.18.36.100")
    parser.add_argument("--local-port", type=int, default=8888)
    parser.add_argument("--remote-ip", default="198.18.36.1")
    parser.add_argument("--remote-port", type=int, default=8888)
    parser.add_argument("--timeout", type=float, default=0.35)
    args = parser.parse_args()
    if args.probe:
        return run_probe(args)
    app = PdcXcpGui()
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
