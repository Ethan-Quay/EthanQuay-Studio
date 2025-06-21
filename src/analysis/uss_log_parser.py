"""解析公开 USS 落盘日志中的已定义字段。AI协作草稿，责任工程师待确认。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: analysis/uss_log_parser.py

import csv
from dataclasses import dataclass
from datetime import datetime, timedelta
import io
from pathlib import Path
import re


SENSOR_NAMES = (
    'FLS主发', 'FL主发', 'FLM主发', 'FRM主发', 'FR主发', 'FRS主发',
    'RRS主发', 'RR主发', 'RRM主发', 'RLM主发', 'RL主发', 'RLS主发',
    'FLM右侦听', 'FRM左侦听', 'RLM右侦听', 'RRM左侦听',
    'FLM回波高度', 'RLM回波高度',
)
SENSOR_HEADERS = (
    'FLS', 'FL', 'FLM', 'FRM', 'FR', 'FRS', 'RRS', 'RR', 'RRM', 'RLM', 'RL', 'RLS',
    'FLM右听', 'FRM左听', 'RLM右听', 'RRM左听', 'FLM高度', 'RLM高度',
)
SENSOR_MAXIMUMS = (511,) * 16 + (255, 255)
PDC_STATUS_NAMES = (
    '关闭', '待机', '前后启用', '前部启用', '后部启用',
    '系统故障', '禁用', '初始化', '覆盖', '拖车模式前部启用',
)
USS_FAULT_NAMES = ('正常', '前部USS故障', '后部USS故障', '前后USS故障')
USS_COVER_NAMES = ('正常', '前部USS覆盖', '后部USS覆盖', '前后USS覆盖')
WAVE_MODE_NAMES = ('定频低阈值', '定频高阈值', '扫频低速', '扫频高速')
_TIMESTAMP = re.compile(r'\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\]')
_FRAME = re.compile(
    r'\[LH_USS\]\s*:\s*<public-path>'
    r'P:(\d+)\s+A:([0-9a-fA-F]+)(?:\s+(.*?))?\s*$'
)


_CURRENT_FRAME = re.compile(
    r'\[LH-USS\]\s*:\s*<public-path>'
    r'P:(\d+)\s+A:([0-9a-fA-F]{3})\s+(\d)\s+(\d{3})\s*$'
)


@dataclass(frozen=True)
class USSRecord:
    """一条 USS 帧的解析结果，保留原始行与协议未定义的尾随数据。"""

    line_number: int
    raw: str
    timestamp_text: str
    timestamp: datetime | None
    valid: bool
    issues: tuple[str, ...]
    sns_task_status: int | None = None
    dsi_status: tuple[int, int] = ()
    distances: tuple[int, ...] = ()
    p_value: int | None = None
    p_raw: str = ''
    pdc_code: int | None = None
    fault_code: int | None = None
    cover_code: int | None = None
    a_value: int | None = None
    a_raw: str = ''
    interference: tuple[str, ...] = ()
    wave_mode: int | None = None
    extra: str = ''
    distance_raw: tuple[int, ...] = ()
    pdc_rlm_distance: int | None = None

    @property
    def is_trigger(self):
        """返回 PDC 状态是否为需求记录的 6 或 9。"""
        return self.valid and self.pdc_code in (6, 9)


@dataclass(frozen=True)
class ParsedLog:
    """一份日志的物理行数、来源编码与 USS 帧集合。"""

    source_name: str
    encoding: str
    line_count: int
    records: tuple[USSRecord, ...]


@dataclass(frozen=True)
class CadenceAudit:
    """PDC 状态 6/9 的相邻时间间隔核对结果。"""

    status: str
    message: str
    trigger_count: int
    checked_count: int
    mismatches: tuple[str, ...]


def decode_log_bytes(data):
    """按 BOM、UTF-8、GB18030 顺序解码日志字节并返回文本和编码名。"""
    if data.startswith(b'\xff\xfe') or data.startswith(b'\xfe\xff'):
        return data.decode('utf-16'), 'UTF-16'
    for encoding in ('utf-8-sig', 'gb18030'):
        try:
            return data.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    raise UnicodeError('日志既不是有效的 UTF-8，也不是有效的 GB18030')


def parse_log_file(path):
    """读取一个日志文件并解析 USS 帧；输入文件只读，不产生文件副作用。"""
    source = Path(path)
    text, encoding = decode_log_bytes(source.read_bytes())
    parsed = parse_log_text(text, source.name)
    return ParsedLog(parsed.source_name, encoding, parsed.line_count, parsed.records)


def parse_log_text(text, source_name=''):
    """解析文本中的全部 [LH_USS] 和 [LH-USS] 行，非 USS 行仅计入总行数。"""
    lines = text.splitlines()
    records = tuple(
        record for number, line in enumerate(lines, 1)
        if (record := parse_log_line(line, number)) is not None
    )
    return ParsedLog(source_name, 'text', len(lines), records)


def parse_log_line(raw, line_number):
    """解析单行 USS 数据；结构异常帧仍保留行号、时间戳和原文。"""
    if '[LH_USS]' not in raw and '[LH-USS]' not in raw:
        return None
    stamp_match = _TIMESTAMP.search(raw)
    timestamp_text = stamp_match.group(1) if stamp_match else ''
    timestamp = _parse_timestamp(timestamp_text)
    if '[LH-USS]' in raw:
        return _parse_current_frame(raw, line_number, timestamp_text, timestamp)
    match = _FRAME.search(raw)
    if not match:
        return USSRecord(line_number, raw, timestamp_text, timestamp, False, ('帧结构不符合协议',))

    status_text, distance_text, p_raw, a_raw, extra = match.groups()
    distances = tuple(int(distance_text[index:index + 3]) for index in range(0, 54, 3))
    p_value = int(p_raw, 10)
    a_value = int(a_raw, 16)
    pdc_code = p_value & 0x0F
    fault_code = (p_value >> 4) & 0x03
    cover_code = (p_value >> 6) & 0x03
    wave_mode = (a_value >> 12) & 0x0F
    interference = tuple(
        SENSOR_HEADERS[index]
        for index in range(12)
        if a_value & (1 << index)
    )
    issues = []
    for name, value, maximum in zip(SENSOR_NAMES, distances, SENSOR_MAXIMUMS):
        if value > maximum:
            issues.append(f'{name}={value} 超出 0–{maximum}')
    if p_value > 0xFF:
        issues.append(f'P 字段 {p_raw} 超出 uint8 范围')
    if pdc_code >= len(PDC_STATUS_NAMES):
        issues.append(f'PDC 状态 {pdc_code} 未在协议枚举 0–9 中定义')
    if a_value > 0xFFFF:
        issues.append(f'A 字段 {a_raw} 超出 16 位范围')
    if wave_mode >= len(WAVE_MODE_NAMES):
        issues.append(f'发波模式 {wave_mode} 未在协议枚举 0–3 中定义')

    return USSRecord(
        line_number=line_number,
        raw=raw,
        timestamp_text=timestamp_text,
        timestamp=timestamp,
        valid=True,
        issues=tuple(issues),
        sns_task_status=int(status_text[:2]),
        dsi_status=(int(status_text[2]), int(status_text[3])),
        distances=distances,
        p_value=p_value,
        p_raw=p_raw,
        pdc_code=pdc_code,
        fault_code=fault_code,
        cover_code=cover_code,
        a_value=a_value,
        a_raw=a_raw.upper(),
        interference=interference,
        wave_mode=wave_mode,
        extra=(extra or '').strip(),
        distance_raw=distances,
    )


def _parse_current_frame(raw, line_number, timestamp_text, timestamp):
    """解析自查工具定义的 [LH-USS] 布局，保留压缩回波值和解码高度。"""
    match = _CURRENT_FRAME.search(raw)
    if not match:
        return USSRecord(line_number, raw, timestamp_text, timestamp, False, ('帧结构不符合协议',))

    status_text, distance_text, p_raw, interference_raw, wave_raw, pdc_rlm_raw = match.groups()
    raw_distances = tuple(int(distance_text[index:index + 3]) for index in range(0, 54, 3))
    distances = raw_distances[:16] + tuple(value * 255 for value in raw_distances[16:])
    pdc_code = int(p_raw, 10)
    wave_mode = int(wave_raw, 10)
    pdc_rlm_distance = int(pdc_rlm_raw, 10)
    interference_mask = int(interference_raw, 16)
    interference = tuple(
        SENSOR_HEADERS[index]
        for index in range(12)
        if interference_mask & (1 << index)
    )
    issues = []
    for name, value, maximum in zip(SENSOR_NAMES, raw_distances, SENSOR_MAXIMUMS):
        if value > maximum:
            issues.append(f'{name}={value} 超出 0–{maximum}')
    if pdc_code > 9:
        issues.append(f'PDC 状态 {p_raw} 不在 0–9 范围内')
    if wave_mode > 3:
        issues.append(f'发波模式 {wave_mode} 未在协议枚举 0–3 中定义')
    if pdc_rlm_distance > 511:
        issues.append(f'PDC 算法 RLM 主发距离={pdc_rlm_distance} 超出 0–511')

    return USSRecord(
        line_number=line_number,
        raw=raw,
        timestamp_text=timestamp_text,
        timestamp=timestamp,
        valid=True,
        issues=tuple(issues),
        sns_task_status=int(status_text[:2]),
        dsi_status=(int(status_text[2]), int(status_text[3])),
        distances=distances,
        p_value=pdc_code,
        p_raw=p_raw,
        pdc_code=pdc_code,
        a_value=interference_mask,
        a_raw=interference_raw.upper(),
        interference=interference,
        wave_mode=wave_mode,
        distance_raw=raw_distances,
        pdc_rlm_distance=pdc_rlm_distance,
    )


def audit_print_cadence(records):
    """核对相邻 PDC 状态 6/9 记录是否相隔 20 秒，缺时间戳时跳过该间隔。"""
    triggers = [record for record in records if record.is_trigger]
    checked = 0
    mismatches = []
    previous = None
    for record in records:
        if not record.is_trigger or record.timestamp is None:
            previous = None
            continue
        if previous is not None:
            seconds = int((record.timestamp - previous.timestamp).total_seconds())
            checked += 1
            if seconds != 20:
                mismatches.append(
                    f'{previous.timestamp_text} → {record.timestamp_text}：{seconds} 秒'
                )
        previous = record

    if not triggers:
        return CadenceAudit('info', '未检测到 PDC 状态 6/9，周期未核验。', 0, 0, ())
    if checked == 0:
        return CadenceAudit(
            'info', f'{len(triggers)} 条触发记录不足以核对相邻周期。',
            len(triggers), 0, (),
        )
    if mismatches:
        message = f'发现 {len(mismatches)} 处间隔与 20 秒不符。'
        return CadenceAudit('warning', message, len(triggers), checked, tuple(mismatches))
    return CadenceAudit(
        'ok', f'已核对 {checked} 个相邻间隔，均为 20 秒。',
        len(triggers), checked, (),
    )


def count_field_issues(records):
    """统计可解析帧中字段值异常的总项数，不把时间戳缺失混作字段异常。"""
    return sum(len(record.issues) for record in records if record.valid)


def record_csv_text(records):
    """生成含 18 路探头、P/A 状态、附加字段及原始行的 UTF-8 CSV 文本。"""
    headers = (
        '日志行号', '时间戳', 'Sns任务状态', 'DSI通信状态0', 'DSI通信状态1',
        *SENSOR_NAMES,
        'P字段十进制', 'PDC状态代码', 'PDC状态', 'USS故障代码', 'USS故障状态',
        'USS覆盖代码', 'USS覆盖状态', 'A字段Hex', '同频干扰探头',
        '发波模式代码', '发波模式', 'PDC算法RLM主发距离', '附加字段', '检查结果', '原始日志行',
    )
    output = io.StringIO(newline='')
    csv_writer = csv.writer(output)
    csv_writer.writerow(headers)
    for record in records:
        values = list(record.distances) if record.valid else [''] * len(SENSOR_NAMES)
        row = [
            record.line_number, record.timestamp_text,
            record.sns_task_status if record.valid else '',
            *(record.dsi_status if record.valid else ('', '')),
            *values,
            record.p_value if record.valid else '',
            record.pdc_code if record.valid else '',
            _name(PDC_STATUS_NAMES, record.pdc_code),
            record.fault_code if record.valid else '',
            _name(USS_FAULT_NAMES, record.fault_code),
            record.cover_code if record.valid else '',
            _name(USS_COVER_NAMES, record.cover_code),
            record.a_raw,
            '、'.join(record.interference),
            record.wave_mode if record.valid else '',
            _name(WAVE_MODE_NAMES, record.wave_mode),
            record.pdc_rlm_distance if record.valid else '',
            record.extra,
            _check_text(record),
            record.raw,
        ]
        csv_writer.writerow(row)
    return '\ufeff' + output.getvalue()


def _parse_timestamp(value):
    """将日志时间戳转换为无时区本地时间；非法日期返回空值。"""
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace(',', '.'))
    except ValueError:
        return None


def _name(names, code):
    """按已定义的协议枚举返回名称；无效或未知编码留空。"""
    if code is None or not 0 <= code < len(names):
        return ''
    return names[code]


def _check_text(record):
    """将帧结构和字段检查结果转换为 CSV 中的简短文本。"""
    if not record.valid:
        return '帧结构异常'
    return f'字段异常 {len(record.issues)} 项' if record.issues else '正常'
