"""Read-only ASC timeline for the embedded board console. No socket or algorithm execution."""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: replay/board_replay.py
from __future__ import annotations
from bisect import bisect_right
from dataclasses import dataclass
from collections import defaultdict
from pathlib import Path
from threading import Event
from asc_io import iter_frames
from board_tools.pdc_xcp_gui import MultiFrameDecoder
from board_tools.replay_capture_core import ALL_CAPTURE_SPECS

@dataclass(frozen=True)
class RecordedFrame:
    time_s: float
    ident: int
    payload: bytes
    channel: int

class ReplayCancelled(Exception):
    pass

class BoardRecording:
    MAX_FRAMES = 2000000
    MAX_BYTES = 384 * 1024 * 1024

    def __init__(self, path, dbc, cancel=None):
        self.path = Path(path)
        self.decoder = MultiFrameDecoder(Path(dbc))
        self.frames = []
        self.index = defaultdict(list)
        self.times_by_id = defaultdict(list)
        self.decode_errors = {}
        self.capture_manifest = None
        self.capture_warning = ""
        self.cancel = cancel or Event()
        specs = {spec.frame_id: spec for spec in ALL_CAPTURE_SPECS}
        size = 0
        for source in iter_frames(self.path):
            if self.cancel.is_set(): raise ReplayCancelled()
            if source.ident not in specs: continue
            frame = RecordedFrame(source.timestamp, source.ident, source.payload, source.channel)
            key = (frame.channel, frame.ident)
            self.index[key].append(len(self.frames))
            self.times_by_id[key].append(frame.time_s)
            self.frames.append(frame)
            size += len(frame.payload) + 192
            if len(self.frames) > self.MAX_FRAMES or size > self.MAX_BYTES:
                raise ValueError('ASC超过可视回放内存上限，请先按时间拆分；原Log未修改')
        if not self.frames: raise ValueError('ASC没有本工具支持的PDC/DECE/探头/车身报文')
        self.channels = sorted({frame.channel for frame in self.frames})
        self.times_by_channel = {
            channel: sorted({frame.time_s for frame in self.frames if frame.channel == channel})
            for channel in self.channels}
        self._read_capture_extent()

    def _read_capture_extent(self):
        """只接受同目录且SHA256绑定到当前ASC的录制终点；不按帧数压缩静止段或通信间隙。"""
        manifest=self.path.parent/'capture_manifest.json'
        if not manifest.is_file():return
        import json,hashlib,math
        try:
            data=json.loads(manifest.read_text(encoding='utf-8-sig'))
            if data.get('asc_file')!=self.path.name:return
            if not data.get('asc_sha256'):return
            digest=hashlib.sha256()
            with self.path.open('rb') as stream:
                for block in iter(lambda:stream.read(1024*1024),b''):
                    if self.cancel.is_set():raise ReplayCancelled()
                    digest.update(block)
            if digest.hexdigest()!=data['asc_sha256']:
                self.capture_warning="录制manifest与ASC哈希不符，忽略侧车时间范围"
                return
            duration=float(data['recording_duration_s'])
            if not math.isfinite(duration) or duration<max(frame.time_s for frame in self.frames):
                raise ValueError("manifest持续时间不合法")
            self.capture_manifest=data
            for channel,times in self.times_by_channel.items():
                self.times_by_channel[channel]=sorted(set([0.0,*times,duration]))
            if (data.get('capture_quality')!='no_observed_sampling_gap'
                    or str(data.get('status','')).startswith('invalid')
                    or data.get('missing_required_inputs')):
                self.capture_warning="本录制存在采样缺口/无效输入；时间轴保留实际录制时长，不代表数据齐全"
        except (ValueError,OSError,KeyError,TypeError) as error:
            self.capture_warning="录制时间侧车未采用："+str(error)

    def bounds(self, channel):
        times = self.times_by_channel[int(channel)]
        return times[0], times[-1]

    def next_time(self, channel, current):
        times = self.times_by_channel[int(channel)]
        index = bisect_right(times, current + 1e-9)
        return times[index] if index < len(times) else None

    def at(self, channel, time_s):
        result = {}
        for (bus, ident), indices in self.index.items():
            if bus != int(channel): continue
            cursor = bisect_right(self.times_by_id[(bus, ident)], time_s + 1e-9) - 1
            if cursor < 0: continue
            frame = self.frames[indices[cursor]]
            message = self.decoder.messages.get(ident)
            error = None
            decoded = {}
            if message is None:
                error = 'DBC缺少该报文定义'
            elif len(frame.payload) < message.length:
                error = f'ASC有效载荷{len(frame.payload)}字节，小于DBC要求{message.length}；不补零'
            else:
                try:
                    decoded = message.decode(frame.payload[:message.length], decode_choices=False, scaling=True)
                except Exception as exc:
                    error = str(exc)
            result[ident] = {'frame': frame, 'decoded': decoded, 'error': error,
                             'read_count': cursor + 1, 'age_s': max(0, time_s-frame.time_s)}
        return result
