"""完整32项只读原始记录，保留发送池、控制池与标量的不同语义。

AI协作草稿，责任工程师待确认。主机模拟验证不代表原子快照或物理硬件验收。
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: capture/full_capture.py
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import time

from board_tools.replay_capture_core import ReplaySessionWriter, _parse_measurements


@dataclass(frozen=True)
class RawLocation:
    """来自匹配A2L和生成报告的一个原始对象；地址和长度不从历史记录复制。"""

    symbol: str
    address: int
    extension: int
    length: int
    kind: str
    frame_id: int | None


def parse_raw_locations(a2l, report, required):
    """交叉核对完整32项A2L/报告；纯解析，调用者负责验证构建来源。"""
    definitions = _parse_measurements(Path(a2l).read_text(encoding='utf-8'))
    rows = report['measurements']
    declared = {row['name']: row for row in rows}
    if len(rows) != 32 or len(declared) != 32 or set(declared) != set(required):
        raise ValueError('完整原始记录要求32项唯一且齐全的生成报告')
    if not report.get('capture_contract'):
        raise ValueError('请选择完整32项模式生成的A2L')
    locations = []
    for name, spec in required.items():
        body = definitions.get(name, '')
        addresses = re.findall(r'\bECU_ADDRESS\s+(0x[0-9a-fA-F]+|\d+)\b', body)
        lengths = re.findall(r'\bMATRIX_DIM\s+(\d+)\b', body)
        extensions = re.findall(r'\bECU_ADDRESS_EXTENSION\s+(0x[0-9a-fA-F]+|\d+)\b', body)
        if len(addresses) != 1 or len(lengths) != 1 or len(extensions) > 1:
            raise ValueError('原始对象地址/长度不唯一：' + name)
        address = int(addresses[0], 0)
        extension = int(extensions[0], 0) if extensions else 0
        length = int(lengths[0])
        if (length != spec['length'] or length != declared[name]['length']
                or address != declared[name]['address'] or extension != 0
                or address < 0 or address + length > 0x100000000):
            raise ValueError('原始对象与构建报告不匹配：' + name)
        kind = ('scalar' if name == 'GenuApaWorkSta' else
                'receive' if name == 'PC_Send_Data_6F2_ecu0_0_pool' else 'send')
        match = re.search(r'_([0-9A-Fa-f]+)_ecu0_0_pool$', name)
        if kind == 'send' and match is None:
            raise ValueError('发送池缺少已定义报文标识：' + name)
        ident = int(match[1], 16) if kind == 'send' else None
        locations.append(RawLocation(name, address, extension, length, kind, ident))
    previous = None
    for location in sorted(locations, key=lambda row: row.address):
        if previous and location.address < previous.address + previous.length:
            raise ValueError('原始对象地址重叠：' + location.symbol)
        previous = location
    return tuple(locations)


def read_observation(client, location):
    """只读两次确认发布头或原始对象；保留失败快照，不能证明跨核原子性。"""
    started = time.monotonic_ns()
    raw = client.read_memory(location.address, location.length, location.extension)
    size = 3 if location.kind == 'send' else location.length
    confirmation = client.read_memory(location.address, size, location.extension)
    ended = time.monotonic_ns()
    if len(raw) != location.length or len(confirmation) != size:
        raise ValueError('XCP返回原始对象长度不符：' + location.symbol)
    status = 'stable_raw_only'
    counter = update = None
    if confirmation != raw[:size]:
        status = 'changed_during_read'
    elif location.kind == 'send':
        update, counter = raw[0] & 15, raw[0] >> 4
        if int.from_bytes(raw[1:3], 'little') != location.frame_id:
            status = 'identity_mismatch'
        elif update != 1 or not 1 <= counter <= 15:
            status = 'unpublished'
        else:
            status = 'published_header_stable'
    return {'symbol': location.symbol, 'kind': location.kind,
            'started_ns': started, 'ended_ns': ended, 'raw_hex': raw.hex(),
            'confirmation_hex': confirmation.hex(), 'status': status,
            'producer_counter': counter, 'update_flag': update,
            'atomic_snapshot_verified': False}


class RawArchive:
    """逐次追加真实原始读取；完整对象覆盖与有效发布覆盖分别统计。"""

    def __init__(self, directory, locations, binding):
        """排他创建侧车文件，记录完整对象位置和构建绑定，不覆盖既有数据。"""
        self.locations = {row.symbol: row for row in locations}
        if len(locations) != 32 or len(self.locations) != 32:
            raise ValueError('原始记录必须包含完整32项')
        self.path = Path(directory) / 'full32_raw.jsonl'
        self.file = self.path.open('x', encoding='utf-8')
        self.counts = {name: 0 for name in self.locations}
        self.stable = dict(self.counts)
        self.published = dict(self.counts)
        self.anomalies = dict(self.counts)
        self.binding = binding
        self.last_ns = None
        self.summary = None

    def write(self, observation):
        """验证来源/长度/顺序后保存字节；不将未知控制池或标量编码为CAN帧。"""
        if self.file.closed:
            raise RuntimeError('完整原始记录已关闭')
        location = self.locations[observation['symbol']]
        if len(bytes.fromhex(observation['raw_hex'])) != location.length:
            raise ValueError('原始记录字节数不符')
        ended = observation['ended_ns']
        if (observation['started_ns'] > ended
                or self.last_ns is not None and ended < self.last_ns):
            raise ValueError('原始记录时间倒退')
        self.file.write(json.dumps(observation, ensure_ascii=False) + '\n')
        self.last_ns = ended
        name, status = location.symbol, observation['status']
        self.counts[name] += 1
        self.stable[name] += int(status in ('stable_raw_only', 'published_header_stable'))
        self.published[name] += int(status == 'published_header_stable')
        self.anomalies[name] += int(status not in ('stable_raw_only', 'published_header_stable'))

    def flush(self):
        """刷新已追加原始记录，不改变生产者计数或时间。"""
        if not self.file.closed:
            self.file.flush()

    def close(self, reason):
        """关闭并绑定文件指纹；只报告主机观察，硬件与原子性始终未验收。"""
        if self.summary is not None:
            return self.summary
        self.file.close()
        digest = hashlib.sha256()
        with self.path.open('rb') as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(block)
        self.summary = {'file': self.path.name, 'sha256': digest.hexdigest(),
                        'object_count': 32, 'observed_objects': sum(v > 0 for v in self.counts.values()),
                        'missing_objects': [n for n, v in self.counts.items() if not v],
                        'unpublished_send_objects': [n for n, v in self.published.items()
                                                     if self.locations[n].kind == 'send' and not v],
                        'poll_counts': self.counts, 'stable_counts': self.stable,
                        'published_counts': self.published, 'anomaly_counts': self.anomalies,
                        'build_binding': self.binding, 'close_reason': reason,
                        'hardware_accepted': False, 'atomic_snapshot_verified': False,
                        'scope': '主机接收时间与原始字节；有限计数无法排除整圈回卷，不证明发布时刻或完整带宽'}
        return self.summary


class FullReplaySessionWriter(ReplaySessionWriter):
    """在已有19池回放ASC旁保存完整32项原始对象；共享启停和分段生命周期。"""

    def __init__(self, output_root, locations, a2l_path, dbc_path, raw_locations, binding):
        """先建立既有ASC会话，再创建完整原始记录；创建失败关闭已有文件。"""
        super().__init__(output_root, locations, a2l_path, dbc_path)
        try:
            self.raw_archive = RawArchive(self.session_dir, raw_locations, binding)
        except Exception:
            super().close('capture_failed')
            raise

    def flush(self, force=False):
        """沿用原会话刷新节拍，强制刷新时同时保存原始对象。"""
        previous = self.last_flush_ns
        super().flush(force)
        if hasattr(self, 'raw_archive') and (force or previous != self.last_flush_ns):
            self.raw_archive.flush()

    def close(self, reason='stopped', next_segment=None):
        """先关闭完整原始记录，原会话manifest同时记录其实际覆盖与指纹。"""
        if hasattr(self, 'raw_archive'):
            self.manifest['full32_raw'] = self.raw_archive.close(reason)
        return super().close(reason, next_segment)
