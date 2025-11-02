"""通过XCP读取PDC/DECE原始发送池并录制可回灌ASC。

默认只录制回灌输入：0x6F3和0x6F4～0x6FF。
使用--include-reference时额外录制0x200、0x201、0x104和0x300作为结果对照。
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: board_tools/record_replay_asc.py
from __future__ import annotations

import argparse
import dataclasses
import socket
import struct
import sys
import time
from pathlib import Path
from typing import Any

import cantools

from .replay_capture_core import (
    ALL_CAPTURE_SPECS,
    REFERENCE_OUTPUT_SPECS,
    REPLAY_INPUT_SPECS,
    FreshnessTracker,
    PoolLocation,
    ReplaySessionWriter,
    parse_a2l_locations,
    parse_pool_snapshot,
    pool_freshness_token,
)


class XcpCaptureError(RuntimeError):
    """XCP链路或协议响应不符合只读采集要求。"""


class XcpUdpReader:
    """只实现CONNECT、SET_MTA和UPLOAD的XCP on UDP只读客户端。"""

    def __init__(self, local: tuple[str, int], remote: tuple[str, int],
                 timeout_s: float = 0.35) -> None:
        self.local = local
        self.remote = remote
        self.timeout_s = timeout_s
        self.sock: socket.socket | None = None
        self.transport_counter = 0
        self.max_cto = 255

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

    def close(self) -> None:
        if self.sock is not None:
            self.sock.close()
            self.sock = None

    def _transact(self, command: bytes, description: str) -> bytes:
        if self.sock is None:
            raise XcpCaptureError("UDP套接字未打开")
        tx_counter = self.transport_counter
        self.transport_counter = (self.transport_counter + 1) & 0xFFFF
        self.sock.send(struct.pack("<HH", len(command), tx_counter) + command)
        deadline = time.monotonic() + self.timeout_s
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"{description}响应超时")
            self.sock.settimeout(remaining)
            raw = self.sock.recv(4096)
            if len(raw) < 5:
                continue
            length, _rx_counter = struct.unpack_from("<HH", raw, 0)
            payload = raw[4:4 + length]
            if len(payload) != length or not payload:
                continue
            if payload[0] == 0xFE:
                code = f"0x{payload[1]:02X}" if len(payload) > 1 else "未知"
                raise XcpCaptureError(f"{description}收到XCP错误响应：{code}")
            if payload[0] == 0xFF:
                return payload

    def connect_xcp(self, retries: int = 3) -> bytes:
        last_error: Exception | None = None
        for _ in range(retries):
            try:
                response = self._transact(b"\xFF\x00", "CONNECT")
                if len(response) < 8:
                    raise XcpCaptureError(f"CONNECT响应长度过短：{len(response)}")
                self.max_cto = response[3]
                return response
            except (OSError, TimeoutError, XcpCaptureError) as exc:
                last_error = exc
        raise XcpCaptureError(f"CONNECT连续{retries}次失败：{last_error}")

    def set_mta(self, address: int, extension: int = 0) -> None:
        command = b"\xF6\x00\x00" + bytes([extension & 0xFF]) + struct.pack("<I", address)
        response = self._transact(command, "SET_MTA")
        if response != b"\xFF":
            raise XcpCaptureError(f"SET_MTA响应异常：{response.hex(' ').upper()}")

    def upload(self, size: int) -> bytes:
        if not 1 <= size <= min(255, self.max_cto - 1):
            raise ValueError(f"UPLOAD长度超出当前MAX_CTO：size={size}, MAX_CTO={self.max_cto}")
        response = self._transact(bytes([0xF5, size]), "UPLOAD")
        if len(response) != size + 1:
            raise XcpCaptureError(f"UPLOAD响应长度错误：期望{size + 1}，实际{len(response)}")
        return response[1:]

    def read_memory(self, address: int, size: int, extension: int = 0) -> bytes:
        self.set_mta(address, extension)
        chunks: list[bytes] = []
        remaining = size
        chunk_limit = min(255, self.max_cto - 1)
        while remaining:
            chunk_size = min(remaining, chunk_limit)
            chunks.append(self.upload(chunk_size))
            remaining -= chunk_size
        return b"".join(chunks)


@dataclasses.dataclass
class CaptureStats:
    scans: int = 0
    recorded: int = 0
    duplicates: int = 0
    invalid: int = 0
    missed: int = 0
    anomalies: int = 0
    max_scan_ms: float = 0.0


def default_paths() -> tuple[Path, Path]:
    """使用当前仓库的本机输入位置，不再访问原作者电脑的DBC和固件目录。"""
    from project_context import state_dir
    inputs=state_dir()/'inputs'
    return inputs/'select-firmware.a2l', inputs/'select-protocol.dbc'


def load_update_decoders(dbc_path: Path, locations: list[PoolLocation]) -> dict[int, Any]:
    """仅加载Update_Cnt用于判断数据代次；ASC仍写入原始Payload。"""
    database = cantools.database.load_file(str(dbc_path), strict=False)
    result: dict[int, Any] = {}
    for location in locations:
        if location.spec.freshness_source == "dbc_Update_Cnt_u8":
            message = database.get_message_by_frame_id(location.spec.frame_id)
            if not any(signal.name == "Update_Cnt" for signal in message.signals):
                raise ValueError(f"DBC 0x{location.spec.frame_id:03X}缺少Update_Cnt")
            result[location.spec.frame_id] = message
    return result


def freshness_token(snapshot, decoders: dict[int, Any]) -> tuple[int, int]:
    """保持DBC代次语义；发送池与GUI共用当前CAN_IL的1..15循环规则。"""
    spec = snapshot.location.spec
    if spec.freshness_source == "dbc_Update_Cnt_u8":
        decoded = decoders[spec.frame_id].decode(
            snapshot.payload, decode_choices=False, scaling=False)
        return int(decoded["Update_Cnt"]), 256
    return pool_freshness_token(snapshot)


def print_contract(locations: list[PoolLocation]) -> None:
    print("角色       ID     周期  池长  Payload  地址        A2L变量")
    for item in locations:
        role = "输入" if item.spec.role.startswith("replay_input") else "对照"
        print(
            f"{role:<8} 0x{item.spec.frame_id:03X} "
            f"{item.spec.expected_period_ms:>4}ms {item.spec.pool_length:>4} "
            f"{item.spec.payload_length:>7} 0x{item.address:08X} {item.symbol}"
        )


def capture(args: argparse.Namespace, locations: list[PoolLocation]) -> int:
    decoders = load_update_decoders(args.dbc, locations)
    reader = XcpUdpReader(
        (args.local_ip, args.local_port),
        (args.remote_ip, args.remote_port),
        args.timeout,
    )
    tracker = FreshnessTracker()
    writer: ReplaySessionWriter | None = None
    stats = CaptureStats()
    per_id: dict[int, int] = {item.spec.frame_id: 0 for item in locations}
    last_error: dict[int, str] = {}
    started_monotonic = time.monotonic()
    next_status = started_monotonic + 1.0

    try:
        reader.open()
        response = reader.connect_xcp()
        print(
            "XCP已连接："
            f"resource=0x{response[1]:02X}, comm=0x{response[2]:02X}, "
            f"MAX_CTO={reader.max_cto}, MAX_DTO={int.from_bytes(response[4:6], 'little')}"
        )
        if not args.probe_only:
            writer = ReplaySessionWriter(args.output, locations, args.a2l, args.dbc)
            print(f"录制目录：{writer.session_dir}")

        while True:
            scan_started = time.monotonic()
            for location in locations:
                try:
                    raw = reader.read_memory(
                        location.address, location.spec.pool_length, location.address_extension)
                    now_wall = time.time()
                    snapshot = parse_pool_snapshot(
                        location, raw, now_wall, time.monotonic_ns())
                    token, modulus = freshness_token(snapshot, decoders)
                    decision = tracker.observe(snapshot, token, modulus)
                    last_error.pop(location.spec.frame_id, None)
                    if decision.should_record:
                        per_id[location.spec.frame_id] += 1
                        stats.recorded += 1
                        stats.missed += decision.missed_frames
                        stats.anomalies += int(decision.anomaly)
                        if writer is not None:
                            writer.write(snapshot, token, decision)
                    else:
                        stats.duplicates += 1
                except Exception as exc:
                    stats.invalid += 1
                    message = str(exc)
                    if last_error.get(location.spec.frame_id) != message:
                        print(f"0x{location.spec.frame_id:03X}无有效快照：{message}")
                        last_error[location.spec.frame_id] = message

            stats.scans += 1
            scan_ms = (time.monotonic() - scan_started) * 1000.0
            stats.max_scan_ms = max(stats.max_scan_ms, scan_ms)
            if args.probe_only:
                break
            now = time.monotonic()
            if args.duration > 0 and now - started_monotonic >= args.duration:
                break
            if now >= next_status:
                counts = " ".join(f"{frame_id:03X}:{count}" for frame_id, count in per_id.items())
                print(
                    f"扫描={stats.scans} 录制={stats.recorded} 重复={stats.duplicates} "
                    f"无效={stats.invalid} 推测漏帧={stats.missed} 异常={stats.anomalies} "
                    f"最大扫描={stats.max_scan_ms:.1f}ms | {counts}"
                )
                next_status = now + 1.0
            delay = args.interval / 1000.0 - (time.monotonic() - scan_started)
            if delay > 0:
                time.sleep(delay)
    except KeyboardInterrupt:
        print("收到停止指令，正在关闭录制文件。")
    finally:
        if writer is not None:
            writer.close()
        reader.close()

    print(
        f"结束：扫描={stats.scans}，录制={stats.recorded}，重复={stats.duplicates}，"
        f"无效={stats.invalid}，推测漏帧={stats.missed}，异常={stats.anomalies}，"
        f"最大扫描={stats.max_scan_ms:.1f}ms"
    )
    if args.probe_only:
        valid_ids = sum(1 for count in per_id.values() if count > 0)
        return 0 if valid_ids == len(locations) else 2
    return 0


def parse_args() -> argparse.Namespace:
    default_a2l, default_dbc = default_paths()
    parser = argparse.ArgumentParser(description="PDC/DECE XCP原始数据回灌录制器")
    parser.add_argument("--a2l", type=Path, default=default_a2l)
    parser.add_argument("--dbc", type=Path, default=default_dbc)
    parser.add_argument("--output", type=Path,
                        default=Path.home() / "Documents" / "PDC_XCP_Logs")
    parser.add_argument("--local-ip", default="198.18.36.100")
    parser.add_argument("--local-port", type=int, default=8888)
    parser.add_argument("--remote-ip", default="198.18.36.1")
    parser.add_argument("--remote-port", type=int, default=8888)
    parser.add_argument("--interval", type=int, default=20,
                        help="发送池扫描间隔，单位ms，默认20")
    parser.add_argument("--timeout", type=float, default=0.35,
                        help="单次XCP事务超时，单位秒")
    parser.add_argument("--duration", type=float, default=0,
                        help="录制秒数；0表示直到Ctrl+C")
    parser.add_argument("--include-reference", action="store_true",
                        help="额外录制0x200/201/104/300结果对照帧")
    parser.add_argument("--check-contract", action="store_true",
                        help="只校验并打印A2L发送池契约，不连接板端")
    parser.add_argument("--probe-only", action="store_true",
                        help="只连接并读取每个池一次，不创建录制文件")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.interval < 10:
        raise ValueError("扫描间隔不得小于10ms")
    if not args.a2l.is_file():
        raise FileNotFoundError(f"A2L不存在：{args.a2l}")
    if not args.dbc.is_file():
        raise FileNotFoundError(f"DBC不存在：{args.dbc}")
    specs = ALL_CAPTURE_SPECS if args.include_reference else REPLAY_INPUT_SPECS
    locations = parse_a2l_locations(args.a2l, specs)
    print_contract(locations)
    load_update_decoders(args.dbc, locations)
    if args.check_contract:
        print("A2L/DBC回灌录制契约检查通过。")
        return 0
    args.output.mkdir(parents=True, exist_ok=True)
    return capture(args, locations)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"错误：{error}", file=sys.stderr)
        raise SystemExit(1)
