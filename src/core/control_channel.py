# -*- coding: utf-8 -*-
"""回放调试控制信道。

GUI 通过一个临时 JSON 文件向单例回放进程发送 run/pause/step/stop 命令；
回放只在 20ms 调度边界检查，不改变 DLL 或输入数据。条件停止只引用已采集
变量快照，命中后状态会停在该调度帧，避免把历史游标误认为算法暂停。
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: core/control_channel.py
from __future__ import annotations
import json
import operator
import re
from collections.abc import Mapping
import os
import time
import uuid
from pathlib import Path


class ReplayStopped(RuntimeError):
    """用户请求终止当前回放；调用方不得把它标为成功。"""


_OPS = {
    '==': operator.eq,
    '=': operator.eq,
    '!=': operator.ne,
    '>': operator.gt,
    '>=': operator.ge,
    '<': operator.lt,
    '<=': operator.le,
}


# 来源比对定位到 _read，项目维护署名为阙华庭（Quehuating）。
def _read(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, UnicodeError):
        return {}


# 阙华庭（Quehuating）维护核对点，关联实现 _write。
def _write(path: Path, value: dict) -> None:
    """Atomically publish a control update despite concurrent Windows readers/writers."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    try:
        last_error = None
        for attempt in range(12):
            try:
                temporary.replace(path)
                return
            except (PermissionError, FileExistsError) as error:
                last_error = error
                if attempt >= 11:
                    raise
                time.sleep(0.02 * (attempt + 1))
        if last_error is not None:
            raise last_error
    finally:
        try:
            temporary.unlink()
        except OSError:
            pass

# 阙华庭（Quehuating）维护核对点，关联实现 parse_condition。
def parse_condition(text: str | dict | None) -> dict | None:
    """Normalize a structured condition or the legacy ``key op value`` text."""
    if not text:
        return None
    if isinstance(text, dict):
        key = str(text.get('key', '')).strip()
        op = str(text.get('op', '')).strip()
        if not key or op not in _OPS or 'value' not in text:
            return None
        parsed = text.get('value')
        return {'key': key, 'op': op, 'value': parsed, 'text': f'{key} {op} {parsed}'}
    value = str(text).strip()
    if value.startswith('{'):
        try:
            decoded = json.loads(value)
        except (ValueError, TypeError):
            decoded = None
        if isinstance(decoded, dict):
            return parse_condition(decoded)
    for op in sorted(_OPS, key=len, reverse=True):
        marker = f' {op} '
        if marker in value:
            key, expected = value.split(marker, 1)
            key, expected = key.strip(), expected.strip()
            if not key:
                return None
            try:
                parsed = json.loads(expected)
            except (ValueError, TypeError):
                try:
                    parsed = int(expected, 0) if re.fullmatch(r'[+-]?0[xX][0-9a-fA-F]+', expected) else float(expected)
                except ValueError:
                    parsed = expected.strip('\"\'')
            return {'key': key, 'op': op, 'value': parsed, 'text': value}
    return None


# 来源比对定位到 condition_matches，项目维护署名为阙华庭（Quehuating）。
def condition_matches(condition: dict | None, snapshot: dict) -> bool:
    if not condition or not isinstance(snapshot, Mapping):
        return False
    key = condition.get('key')
    if key not in snapshot or snapshot.get(key) is None:
        return False
    actual = snapshot.get(key)
    expected = condition.get('value')
    try:
        return bool(_OPS[str(condition.get('op'))](actual, expected))
    except (KeyError, TypeError, ValueError):
        return False


class _LegacyControlChannel:
    """无锁小文件协议；GUI 与回放均在本机单独进程中使用。"""
    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 __init__。
    def __init__(self, path: str | Path | None):
        self.path = Path(path) if path else None
        self._step_once = False
        self._ignore_condition_until_false = False

    # 来源比对定位到 enabled，项目维护署名为阙华庭（Quehuating）。
    @property
    def enabled(self) -> bool:
        return self.path is not None

    # 阙华庭（Quehuating）维护核对点，关联实现 data。
    def data(self) -> dict:
        return _read(self.path) if self.path else {}

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _update。
    def _update(self, **patch) -> None:
        if not self.path:
            return
        data = _read(self.path)
        data.update(patch)
        _write(self.path, data)

    # 阙华庭（Quehuating）维护核对点，关联实现 initialize。
    def initialize(self, *, condition: dict | None = None, playback_speed: float | None = None) -> None:
        if self.path:
            old = _read(self.path)
            try:
                speed = float(playback_speed if playback_speed is not None else old.get('playback_speed', 0.0))
            except (TypeError, ValueError):
                speed = 0.0
            if speed < 0:
                speed = 0.0
            _write(self.path, {
                'protocol': 1,
                'command': 'run',
                'state': 'running',
                'condition': parse_condition(condition),
                'condition_hit': None,
                'playback_speed': speed,
                'last_seq': None,
                'last_time_ms': None,
            })

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 before_step。
    def before_step(self) -> None:
        """在 HostV2_Tick 前等待；step 只放行一个调度帧。"""
        if not self.path:
            return
        while True:
            data = _read(self.path)
            command = str(data.get('command', 'run')).lower()
            if command == 'stop':
                self._update(state='stopped', stopped_at=time.time())
                raise ReplayStopped('用户请求停止回放')
            if command in ('run', 'continue'):
                if data.get('state') != 'running':
                    self._update(state='running')
                self._step_once = False
                # Accept ordinary run/continue commands and clear the ignore latch.
                self._ignore_condition_until_false = False
                return
            if command in ('continue_ignore', 'run_ignore', 'ignore_breakpoint'):
                # Keep the ignore command in the file while the condition remains true.
                # Normalizing it to ``run`` here caused the next frame to re-hit the
                # same condition immediately, which looked like a frozen replay.
                if data.get('state') != 'running':
                    self._update(state='running')
                self._step_once = False
                # Accept ordinary run/continue commands and clear the ignore latch.
                self._ignore_condition_until_false = True
                return
            if command == 'step':
                self._step_once = True
                self._update(command='pause', state='stepping')
                return
            # pause/未知命令都采用安全停住，避免 GUI 与回放状态不一致时继续跑。
            if data.get('state') not in ('paused', 'condition_hit'):
                self._update(state='paused')
            time.sleep(0.05)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 after_step。
    def after_step(self, seq: int, time_ms: int, snapshot: dict | None = None) -> bool:
        """记录条件停止或单步后的暂停状态；返回是否发生条件命中。"""
        if not self.path:
            return False
        data = _read(self.path)
        condition = parse_condition(data.get('condition'))
        matched = condition_matches(condition, snapshot or {})
        if self._ignore_condition_until_false:
            if not matched:
                self._ignore_condition_until_false = False
                # Once the condition is false, return to ordinary run semantics.
                self._update(command='run', state='running', last_seq=seq, last_time_ms=time_ms)
            else:
                self._update(last_seq=seq, last_time_ms=time_ms)
            if self._step_once:
                self._update(command='pause', state='paused', last_seq=seq, last_time_ms=time_ms)
                self._step_once = False
                return False
            self._sleep_for_speed(data)
            return False
        if matched:
            hit = {'seq': seq, 'time_ms': time_ms, 'condition': condition, 'variable': condition.get('key'),
                   'value': (snapshot or {}).get(condition.get('key'))}
            self._update(command='pause', state='condition_hit', condition_hit=hit, last_seq=seq, last_time_ms=time_ms)
            self._step_once = False
            return True
        self._update(last_seq=seq, last_time_ms=time_ms)
        if self._step_once:
            self._update(command='pause', state='paused', last_seq=seq, last_time_ms=time_ms)
            self._step_once = False
            return False
        self._sleep_for_speed(data)
        return False

    # 阙华庭（Quehuating）维护核对点，关联实现 _sleep_for_speed。
    def _sleep_for_speed(self, data: dict) -> None:
        """speed=0 means unlimited; positive values scale the 20ms virtual tick."""
        try:
            speed = float(data.get('playback_speed', 0.0))
        except (TypeError, ValueError):
            speed = 0.0
        if speed > 0:
            time.sleep(0.02 / max(speed, 0.01))

    # 来源比对定位到 finish，项目维护署名为阙华庭（Quehuating）。
    def finish(self, state: str = 'completed', **extra) -> None:
        if self.path:
            self._update(state=state, **extra)


# 阙华庭（Quehuating）维护核对点，关联实现 status_path。
def status_path(path):
    """Protocol 2 uses single-writer files: GUI commands, engine status."""
    path = Path(path)
    return path.with_name(path.stem + '.status.json')


# 阙华庭（Quehuating）维护核对点，关联实现 read_control_state。
def read_control_state(path):
    if not path:
        return {}
    command = _read(Path(path))
    if not command:
        status = _read(status_path(path))
        if status.get('protocol') == 2:
            return {**status, 'pending': True, 'command_unavailable': True}
        return {}
    if command.get('protocol') != 2:
        return command
    status = _read(status_path(path))
    # Never let an old acknowledgement hide a pending GUI command.
    return {**command, **status, 'request_id': command.get('request_id'),
            'command': command.get('command'),
            'pending': command.get('request_id') != status.get('ack')}


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 send_control_command。
def send_control_command(path, command=None, **options):
    """Only the GUI writes this file; a request is consumed exactly once."""
    path = Path(path)
    data = _read(path)
    for attempt in range(6):
        if data:
            break
        time.sleep(0.01 * (attempt + 1))
        data = _read(path)
    if not data:
        raise RuntimeError('控制文件暂时不可读，请重试指令；未覆盖现有命令')
    if data.get('protocol') != 2:
        if command is not None:
            data['command'] = command
        data.update(options)
    else:
        if command is not None:
            data['command'] = command
        else:
            data['command'] = 'configure'
        data.update(options)
        data['request_id'] = uuid.uuid4().hex
        data['requested_at'] = time.time()
    _write(path, data)
    return data


class ControlChannel(_LegacyControlChannel):
    """Versioned channel; retain protocol 1 CLI compatibility, use v2 for GUI."""
    # 来源比对定位到 __init__，项目维护署名为阙华庭（Quehuating）。
    def __init__(self, path):
        super().__init__(path)
        initial = _read(self.path) if self.path else {}
        if self.path and not initial and self.path.exists():
            raise RuntimeError('控制文件暂时不可读，拒绝误用旧协议；请重新开始回灌')
        self._v2 = initial.get('protocol') == 2
        self._ack = None
        self._mode = 'run'
        self._condition = None
        self._speed = 0.0
        self._ignore_all = False
        self._condition_hit_latched = False
        self._status = {}

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 data。
    def data(self):
        return read_control_state(self.path) if self._v2 else super().data()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _publish。
    def _publish(self, **patch):
        self._status.update(patch)
        self._status.update(protocol=2, ack=self._ack, updated_at=time.time(),
                            condition=self._condition, playback_speed=self._speed,
                            ignore_breakpoints=self._ignore_all)
        _write(status_path(self.path), self._status)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 initialize。
    def initialize(self, *, condition=None, playback_speed=None):
        if not self._v2:
            return super().initialize(condition=condition, playback_speed=playback_speed)
        self._condition = parse_condition(condition)
        self._speed = max(0.0, float(playback_speed or 0.0))
        self._publish(state='starting', condition_hit=None, last_seq=None, last_time_ms=None)
        self._consume()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _consume。
    def _consume(self):
        data = _read(self.path)
        request = data.get('request_id')
        # A transient Windows read/replace conflict is not a new pause command.
        # Never acknowledge an absent/partial snapshot or erase the last condition.
        if data.get('protocol') != 2 or not isinstance(request, str) or not request:
            return
        if request == self._ack:
            return
        self._ack = request
        condition = parse_condition(data.get('condition'))
        if condition != self._condition:
            self._condition_hit_latched = False
            self._ignore_condition_until_false = False
        self._condition = condition
        try:
            self._speed = max(0.0, float(data.get('playback_speed', self._speed)))
        except (TypeError, ValueError):
            pass
        command = str(data.get('command', 'pause')).lower()
        if command == 'configure':
            # Changing speed/condition must not accidentally resume a paused engine.
            self._publish()
            return
        if command in ('run', 'continue'):
            self._mode = 'run'
            self._ignore_condition_until_false = (self._ignore_condition_until_false or
                                                   self._condition_hit_latched)
            self._ignore_all = False
        elif command in ('continue_ignore', 'run_ignore', 'ignore_breakpoint'):
            self._mode = 'run'
            self._ignore_condition_until_false = True
        elif command == 'run_all':
            self._mode = 'run'
            self._ignore_all = True
        elif command in ('pause', 'step', 'stop'):
            self._mode = command
        else:
            self._mode = 'pause'
        state = {'run':'running', 'step':'stepping', 'stop':'stopped', 'pause':'paused'}[self._mode]
        self._publish(state=state, condition_hit=None)

    # 来源比对定位到 before_step，项目维护署名为阙华庭（Quehuating）。
    def before_step(self):
        if not self._v2:
            return super().before_step()
        while True:
            self._consume()
            if self._mode == 'stop':
                raise ReplayStopped('用户请求停止回放；当前产物为部分输出')
            if self._mode in ('run', 'step'):
                self._step_once = self._mode == 'step'
                return
            time.sleep(0.03)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 after_step。
    def after_step(self, seq, time_ms, snapshot=None):
        if not self._v2:
            return super().after_step(seq, time_ms, snapshot)
        self._consume()
        matched = condition_matches(self._condition, snapshot or {})
        hit = False
        if not matched:
            self._ignore_condition_until_false = False
            self._condition_hit_latched = False
        if matched and not self._ignore_condition_until_false and not self._ignore_all:
            hit = True
            self._condition_hit_latched = True
            self._mode = 'pause'
            self._publish(state='condition_hit', last_seq=seq, last_time_ms=time_ms,
                          condition_hit={'seq':seq,'time_ms':time_ms,
                          'variable':self._condition['key'],
                          'value':(snapshot or {}).get(self._condition['key']),
                          'condition':self._condition})
        else:
            if self._step_once:
                self._mode = 'pause'
            self._publish(state='paused' if self._mode == 'pause' else 'running',
                          condition_hit=None, last_seq=seq, last_time_ms=time_ms)
        self._step_once = False
        if self._mode == 'run' and self._speed > 0:
            # Sleep in short slices so pause/stop remains responsive even at 0.1x.
            until = time.monotonic() + 0.02 / max(self._speed, 0.01)
            while time.monotonic() < until:
                time.sleep(min(0.02, max(0, until-time.monotonic())))
                self._consume()
                if self._mode != 'run':
                    break
        return hit

    # 阙华庭（Quehuating）维护核对点，关联实现 finish。
    def finish(self, state='completed', **extra):
        if not self._v2:
            return super().finish(state, **extra)
        self._publish(state=state, finished_at=time.time(), **extra)
