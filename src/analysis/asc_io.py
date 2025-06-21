# -*- coding: utf-8 -*-
"""Strict, streaming ASC input shared by the replay and diagnostic readers.

Supported: the project's ID-before-Rx CANFD dialect and numeric Vector/
python-can CANFD/CAN data frames (absolute timestamps, hex or decimal base).
Transport trailer fields are metadata, not extra payload bytes. Unsupported
frames/relative timestamps are rejected explicitly instead of silently skipped.
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: analysis/asc_io.py
from __future__ import annotations
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re
from typing import Iterator

DLC_LENGTHS = (0, 1, 2, 3, 4, 5, 6, 7, 8, 12, 16, 20, 24, 32, 48, 64)
MAX_TIME_MS = 0xFFFFFFFF
MAX_TIME_S = Decimal(MAX_TIME_MS) / 1000
MAX_LINE_BYTES = 1024 * 1024
PARSER_CONTRACT = 'asc-absolute-channel-preserving-v1'


@dataclass(frozen=True)
class AscFrame:
    timestamp: float
    ident: int
    payload: bytes
    channel: int
    direction: str
    extended: bool
    original: bytes
    line_number: int
    dialect: str
    base: int


@dataclass(frozen=True)
class AscInspection:
    channel: int
    first_timestamp: float
    last_timestamp: float
    counts: Counter
    channels: dict
    frame_count: int
    base: int


def _fail(number: int, message: str):
    raise ValueError(f'ASC第{number}行: {message}')


def _time(token: str, number: int) -> Decimal:
    try:
        value = Decimal(token)
    except InvalidOperation:
        _fail(number, '非法时间戳')
    if not value.is_finite() or value < 0 or value > MAX_TIME_S:
        _fail(number, f'时间戳必须有限、非负且不超过{MAX_TIME_S}s（宿主uint32毫秒范围）')
    return value


def _integer(token: str, base: int, number: int, field: str) -> int:
    if not re.fullmatch(r'[0-9a-fA-F]+', token):
        _fail(number, f'非法{field}: {token!r}')
    try:
        return int(token, base)
    except ValueError:
        _fail(number, f'非法{field}: {token!r}')


def _payload(tokens: list[str], length: int, base: int, number: int) -> bytes:
    if len(tokens) < length:
        _fail(number, 'payload length mismatch（载荷不足）')
    data = [_integer(token, base, number, '载荷字节') for token in tokens[:length]]
    if any(value > 255 for value in data):
        _fail(number, '载荷字节越界')
    return bytes(data)


def iter_frames(path) -> Iterator[AscFrame]:
    """Read bounded lines, reject malformed time/data, retain exact raw lines."""
    previous = Decimal(-1)
    seen = 0
    base = 16
    blocks = 0
    with Path(path).open('rb') as stream:
        number = 0
        while True:
            line = stream.readline(MAX_LINE_BYTES + 1)
            if not line:
                break
            number += 1
            if len(line) > MAX_LINE_BYTES:
                _fail(number, '行长度超过安全上限')
            decoded = (line[3:] if number == 1 and line.startswith(b'\xef\xbb\xbf') else line).decode('latin1').strip()
            if not decoded or decoded.startswith(('//', ';')):
                continue
            lower = decoded.lower()
            if lower.startswith('base '):
                header = re.fullmatch(r'base\s+(hex|dec)\s+timestamps\s+(absolute|relative)', lower)
                if header is None:
                    _fail(number, '不支持的base/timestamps声明')
                if header[2] != 'absolute':
                    _fail(number, '暂不支持relative增量时间；请导出absolute ASC，不进行隐式换算')
                base = 16 if header[1] == 'hex' else 10
                continue
            if lower.startswith('date ') or lower in {'internal events logged', 'no internal events logged'}:
                continue
            if lower.startswith('begin triggerblock'):
                blocks += 1
                if blocks > 1:
                    _fail(number, '多触发块时间原点未定义，请拆分为单独Log')
                continue
            if lower == 'end triggerblock':
                continue
            event = re.fullmatch(r'(\S+)\s+(?:Start|End) of measurement(?:\s.*)?', decoded, re.IGNORECASE)
            if event:
                _time(event[1], number)
                continue
            fields = decoded.split()
            if len(fields) < 3:
                _fail(number, 'unsupported ASC（无法识别的数据行）')
            timestamp = _time(fields.pop(0), number)
            if timestamp < previous:
                _fail(number, 'time reversed（时间倒退）')
            is_fd = fields[0].upper() == 'CANFD'
            if is_fd:
                fields.pop(0)
            channel = _integer(fields.pop(0), 10, number, '通道')
            if not 1 <= channel <= 65535:
                _fail(number, '通道必须在1..65535')
            if not fields:
                _fail(number, '帧字段不足')
            standard_fd = is_fd and fields[0] in {'Rx', 'Tx'}
            if standard_fd and len(fields) < 6:
                _fail(number, 'CANFD字段不足')
            if standard_fd:
                direction = fields.pop(0)
                ident_token = fields.pop(0)
                dialect = 'vector_canfd'
            else:
                ident_token = fields.pop(0)
                if not fields or fields[0] not in {'Rx', 'Tx'}:
                    _fail(number, 'unsupported ASC（缺少Rx/Tx）')
                direction = fields.pop(0)
                dialect = 'private_canfd' if is_fd else 'vector_can'
            extended = ident_token.lower().endswith('x')
            ident = _integer(ident_token[:-1] if extended else ident_token, base, number, 'CAN ID')
            if ident > 0x1FFFFFFF:
                _fail(number, 'CAN ID越界')
            extended = extended or ident > 0x7FF
            if is_fd:
                if standard_fd and fields and fields[0] not in {'0', '1'}:
                    # Vector optionally inserts one symbolic frame-name column.
                    fields.pop(0)
                minimum = 4 if standard_fd else 5
                if len(fields) < minimum:
                    _fail(number, 'CANFD字段不足')
                brs, esi = fields.pop(0), fields.pop(0)
                if brs not in {'0', '1'} or esi not in {'0', '1'}:
                    _fail(number, 'CANFD BRS/ESI不是布尔值')
                if not standard_fd and fields.pop(0).lower() != 'd':
                    _fail(number, '仅支持CANFD数据帧')
                dlc = _integer(fields.pop(0), base if standard_fd else 10, number, 'DLC')
                length = _integer(fields.pop(0), 10, number, '数据长度')
                if dlc >= len(DLC_LENGTHS) or length != DLC_LENGTHS[dlc]:
                    _fail(number, 'DLC mismatch（DLC与长度不一致）')
            else:
                if len(fields) < 2 or fields.pop(0).lower() != 'd':
                    _fail(number, '仅支持CAN数据帧，远程/错误帧未映射')
                length = _integer(fields.pop(0), base, number, 'CAN长度')
                if length > 8:
                    _fail(number, 'CAN长度超过8')
            payload = _payload(fields, length, base, number)
            trailer = fields[length:]
            if trailer:
                # The original board recorder appended exactly 36 zero byte tokens after a
                # private CANFD 64-byte payload. Accept that specific legacy envelope only;
                # never treat its trailer as sensor data or silently truncate arbitrary bytes.
                legacy_zero_trailer = (is_fd and not standard_fd and length == 64 and
                    len(trailer) == 36 and all(value == '00' for value in trailer))
                vector_trailer = (standard_fd and len(trailer) == 8 and
                    all(re.fullmatch(r'[0-9a-fA-F]+', value) for value in trailer))
                if not (legacy_zero_trailer or vector_trailer):
                    _fail(number, 'payload length mismatch（多余字节或不支持的尾部字段）')
            previous = timestamp
            seen += 1
            yield AscFrame(float(timestamp), ident, payload, channel, direction, extended, line, number, dialect, base)
    if not seen:
        raise ValueError('empty ASC（无有效数据帧）')


def inspect_asc(path, *, input_lengths: dict, raw_ids: set, vehicle_ids: set, channel=None) -> AscInspection:
    """Validate before opening an output/DLL; never merge input from two buses."""
    counts = {}; spans = {}; invalid = []; bases = set()
    for frame in iter_frames(path):
        bases.add(frame.base)
        count = counts.setdefault(frame.channel, Counter())
        count[frame.ident] += 1
        spans.setdefault(frame.channel, [frame.timestamp, frame.timestamp])[1] = frame.timestamp
        if frame.ident in input_lengths and len(frame.payload) != input_lengths[frame.ident]:
            invalid.append((frame.channel, frame.line_number, frame.ident))
    if len(bases) != 1:
        raise ValueError('单个ASC内发生base切换，不能混合格式导出')
    candidates = sorted(ch for ch, cnt in counts.items() if any(cnt.get(key, 0) for key in input_lengths))
    if channel is None:
        if len(candidates) > 1:
            raise ValueError(f'多个通道包含算法输入{candidates}，请显式选择--channel；禁止混合总线回灌')
        if not candidates:
            raise ValueError('Log没有可回灌的算法输入（只有旧输出/无关报文）')
        channel = candidates[0]
    if channel not in candidates:
        raise ValueError(f'所选通道{channel}没有可用算法输入')
    for ch, number, ident in invalid:
        if ch == channel:
            _fail(number, f'0x{ident:X}协议长度错误')
    selected = counts[channel]
    if not any(selected.get(key, 0) for key in raw_ids):
        raise ValueError('Log没有原始回波输入0x6F4..0x6FF，不能报告算法回灌完成')
    if not any(selected.get(key, 0) for key in vehicle_ids):
        raise ValueError('Log缺少车身/ODO输入'+','.join(f'0x{key:X}' for key in sorted(vehicle_ids))+'，原始回波无法有效注入')
    first, last = spans[channel]
    return AscInspection(channel, first, last, selected, {str(ch): sum(cnt.values()) for ch, cnt in counts.items()}, sum(selected.values()), bases.pop())


def format_frame(timestamp, ident, payload, channel=1, direction='Rx', base=16):
    """Write the existing private dialect while preserving an explicit bus."""
    if not 1 <= channel <= 65535 or direction not in {'Rx', 'Tx'}:
        raise ValueError('非法通道或方向')
    _time(str(timestamp), 0)
    if not 0 <= ident <= 0x1FFFFFFF:
        raise ValueError('非法CAN ID')
    if base not in {10, 16}:
        raise ValueError('非法base')
    dlc = DLC_LENGTHS.index(len(payload))
    identifier = f'{ident:X}' if base == 16 else str(ident)
    data = ' '.join(f'{byte:02X}' if base == 16 else str(byte) for byte in payload)
    return f'{timestamp:.6f} CANFD {channel} {identifier} {direction} 1 0 d {dlc} {len(payload)} ' + data + '\n'
