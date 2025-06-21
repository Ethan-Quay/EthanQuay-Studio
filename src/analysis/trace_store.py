# -*- coding: utf-8 -*-
"""Disk-backed diagnostic history; independent of algorithm execution.

A trace is observations, not a substitute for a fresh run. Explicit variable
metadata and evidence classes prevent missing values/heuristics being presented
as real flags or executed branches. SQLite readers never modify the recording.
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: analysis/trace_store.py
from __future__ import annotations
from dataclasses import asdict, dataclass
from pathlib import Path
import json
import math
import re
import sqlite3
import zlib

CONTRACT = 'hostsim-diagnostic-history-v1'
MAX_VARIABLES = 250000
MAX_SAMPLE_BYTES = 2 * 1024 * 1024
EVIDENCE = {'observed', 'heuristic', 'executed', 'annotated'}
STATES = {'running', 'completed', 'failed', 'cancelled'}


@dataclass(frozen=True)
class Variable:
    key: str
    label: str
    unit: str
    kind: str
    origin: str
    available: bool = True
    note: str = ''
    parent: str = ''


def _variables(variables):
    variables = tuple(variables)
    if not variables or len(variables) > MAX_VARIABLES:
        raise ValueError('变量数量必须在1..250000')
    public_keys = [public_variable.key for public_variable in variables]
    if len(set(public_keys)) != len(public_keys):
        raise ValueError('变量key重复，不能混淆来源或回波序号')
    for public_variable in variables:
        if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.\[\]]{0,511}', public_variable.key):
            raise ValueError('非法变量key: '+public_variable.key)
        if public_variable.kind not in {'number', 'flag', 'enum', 'text', 'pointer'} or not public_variable.origin or not public_variable.label:
            raise ValueError('变量必须注明类型、来源和名称')
    return variables


def _scalar(value):
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    raise ValueError('变量只支持标量；数组/结构体必须按字段展开')


def _decode(blob, size):
    public_inflater = zlib.decompressobj()
    raw = public_inflater.decompress(blob, MAX_SAMPLE_BYTES + 1)
    if len(raw) > MAX_SAMPLE_BYTES or not public_inflater.eof or public_inflater.unused_data or public_inflater.unconsumed_tail:
        raise ValueError('诊断帧损坏或解压大小越界')
    public_values = json.loads(raw)
    if not isinstance(public_values, list) or len(public_values) != size:
        raise ValueError('诊断帧与变量schema不匹配')
    return [_scalar(value) for value in public_values]


class TraceWriter:
    """Exclusive new file; bounded commit groups, no in-memory full-log table."""
    def __init__(self, path, variables, metadata, *, commit_every=10, native_catalog=None):
        self.path = Path(path)
        self.variables = _variables(variables)
        self.keys = tuple(variable.key for variable in self.variables)
        self.native_catalog = native_catalog
        if native_catalog is not None and set(self.keys).intersection(native_catalog.entries):
            raise ValueError('基础变量与原生全局变量key重复')
        self.key_set = set(self.keys) | (set(native_catalog.entries) if native_catalog is not None else set())
        self.commit_every = max(1, int(commit_every))
        encoded_metadata = json.dumps(metadata, ensure_ascii=False, allow_nan=False)
        # Claim ownership before sqlite3.connect, which normally opens existing files.
        with self.path.open('xb'):
            pass
        self.connection = sqlite3.connect(self.path, timeout=3)
        self.connection.execute('PRAGMA journal_mode=WAL')
        self.connection.execute('PRAGMA synchronous=NORMAL')
        self.connection.executescript("""
            CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE variables(ordinal INTEGER PRIMARY KEY, definition TEXT NOT NULL);
            CREATE TABLE samples(seq INTEGER PRIMARY KEY, time_ms INTEGER UNIQUE NOT NULL, data BLOB NOT NULL);
            CREATE INDEX samples_time ON samples(time_ms);
            CREATE TABLE events(id INTEGER PRIMARY KEY, seq INTEGER NOT NULL, time_ms INTEGER NOT NULL,
                kind TEXT NOT NULL, variable TEXT NOT NULL, evidence TEXT NOT NULL, detail TEXT NOT NULL);
            CREATE INDEX events_time ON events(time_ms);
        """)
        self.connection.executemany('INSERT INTO metadata VALUES (?,?)', [('contract', json.dumps(CONTRACT)), ('status', json.dumps('running')), ('provenance', encoded_metadata)])
        self.connection.executemany('INSERT INTO variables VALUES (?,?)', [(index,json.dumps(asdict(variable),ensure_ascii=False)) for index,variable in enumerate(self.variables)])
        if native_catalog is not None:
            self.connection.execute('CREATE TABLE native_samples(seq INTEGER PRIMARY KEY, data BLOB NOT NULL)')
            self.connection.execute('INSERT INTO metadata VALUES (?,?)', ('native_catalog', json.dumps(native_catalog.data, ensure_ascii=False, separators=(',', ':'))))
        self.connection.commit()
        self.last_seq = -1
        self.last_time = -1
        self.frame_count = 0
        self.pending = 0
        self.closed = False

    def append(self, seq, time_ms, values, *, native_snapshot=None):
        if self.closed:
            raise ValueError('记录已关闭')
        if type(seq) is not int or type(time_ms) is not int or seq < 0 or time_ms < 0 or time_ms > 0xFFFFFFFF:
            raise ValueError('非法帧序号或uint32毫秒')
        if seq <= self.last_seq or time_ms <= self.last_time:
            raise ValueError('诊断记录必须严格单调，不允许重复帧')
        unknown = set(values) - set(self.keys)
        if unknown:
            raise ValueError('未注册变量: '+','.join(sorted(unknown)))
        ordered = [_scalar(values.get(variable.key)) for variable in self.variables]
        if any(not variable.available and value is not None for variable,value in zip(self.variables,ordered)):
            raise ValueError('未映射变量不能伪造值')
        raw = json.dumps(ordered,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode('utf-8')
        if len(raw) > MAX_SAMPLE_BYTES:
            raise ValueError('诊断帧超过大小上限')
        native_blob = None
        if self.native_catalog is not None:
            if native_snapshot is None:
                raise ValueError('完整全局变量记录缺少该帧原生快照，拒绝伪造值')
            native_blob = native_snapshot.to_blob()
        self.connection.execute('INSERT INTO samples VALUES (?,?,?)', (seq,time_ms,zlib.compress(raw,1)))
        if native_blob is not None:
            self.connection.execute('INSERT INTO native_samples VALUES (?,?)', (seq,native_blob))
        self.last_seq, self.last_time = seq, time_ms
        self.frame_count += 1
        self.pending += 1
        if self.pending >= self.commit_every:
            self.flush()

    def event(self, seq, time_ms, kind, *, variable='', evidence='observed', previous=None, current=None, note='', source_ref=''):
        if self.closed or evidence not in EVIDENCE:
            raise ValueError('事件状态或证据类型非法')
        if variable and variable not in self.key_set:
            raise ValueError('事件引用未注册变量')
        if evidence == 'executed' and not source_ref:
            raise ValueError('实际执行事件必须注明源码位置，不能由输出倒推')
        if type(seq) is not int or type(time_ms) is not int or seq < 0 or not 0 <= time_ms <= 0xFFFFFFFF:
            raise ValueError('非法事件时刻')
        detail=json.dumps({'previous':_scalar(previous),'current':_scalar(current),'note':note,'source_ref':source_ref},ensure_ascii=False,allow_nan=False)
        self.connection.execute('INSERT INTO events(seq,time_ms,kind,variable,evidence,detail) VALUES (?,?,?,?,?,?)', (seq,time_ms,kind,variable,evidence,detail))

    def flush(self):
        if self.closed:
            raise ValueError('记录已关闭')
        self.connection.commit()
        self.pending = 0

    def close(self, status='completed'):
        if self.closed:
            return
        if status not in STATES or status == 'running':
            raise ValueError('非法结束状态')
        try:
            self.connection.execute('UPDATE metadata SET value=? WHERE key=?',(json.dumps(status),'status'))
            self.connection.execute('INSERT OR REPLACE INTO metadata VALUES (?,?)',('frames',json.dumps(self.frame_count)))
            self.flush()
            try:self.connection.execute('PRAGMA wal_checkpoint(PASSIVE)')
            except sqlite3.OperationalError:pass
        finally:
            self.connection.close()
            self.closed=True

    def __enter__(self):
        return self

    def __exit__(self, kind, error, traceback):
        """关闭并提交已记录帧；用户停止标为cancelled，异常保留failed语义。"""
        from control_channel import ReplayStopped
        self.close('cancelled' if isinstance(error,ReplayStopped) else 'failed' if kind else 'completed')


class TraceReader:
    """Indexed, read-only history; bounded curve samples and event queries."""
    def __init__(self, path):
        self.path=Path(path).resolve()
        self.connection=sqlite3.connect(self.path.as_uri()+'?mode=ro',uri=True,timeout=5,isolation_level=None)
        self.connection.execute('PRAGMA busy_timeout=5000')
        try:
            if self.metadata().get('contract') != CONTRACT:
                raise ValueError('不支持的诊断记录契约')
            rows=self.connection.execute('SELECT definition FROM variables ORDER BY ordinal').fetchall()
            self.variables=_variables(Variable(**json.loads(row[0])) for row in rows)
            self.dense_variables=self.variables
            self.dense_keys=tuple(variable.key for variable in self.dense_variables)
            row=self.connection.execute("SELECT value FROM metadata WHERE key='native_catalog'").fetchone()
            self.native_catalog=None
            if row is not None:
                from native_symbols import catalog_from_json
                self.native_catalog=catalog_from_json(row[0])
                if set(self.dense_keys).intersection(self.native_catalog.entries):
                    raise ValueError('历史变量schema存在重复key')
                self.variables=(*self.variables,*self.native_catalog.variables)
            self.keys=tuple(variable.key for variable in self.variables)
            self.key_indexes={key:index for index,key in enumerate(self.keys)}
        except Exception:
            self.connection.close()
            raise

    def metadata(self):
        return {key:json.loads(value) for key,value in self.connection.execute("SELECT key,value FROM metadata WHERE key!='native_catalog'")}

    def bounds(self):
        count,first,last=self.connection.execute('SELECT COUNT(*),MIN(time_ms),MAX(time_ms) FROM samples').fetchone()
        return {'frames':count,'first_ms':first,'last_ms':last}

    def _sample(self, row, keys=None):
        if row is None:
            return None
        seq,time_ms,blob=row
        values=_decode(blob,len(self.dense_keys))
        values=dict(zip(self.dense_keys,values))
        native_values=None
        if self.native_catalog is not None and (keys is None or any(key in self.native_catalog.entries for key in keys)):
            from native_symbols import NativeValues,NativeSnapshot
            native_row=self.connection.execute('SELECT data FROM native_samples WHERE seq=?',(seq,)).fetchone()
            if native_row is None:
                raise ValueError('原生全局变量历史缺帧，不读取当前DLL冒充历史值')
            native_values=NativeValues(self.native_catalog,NativeSnapshot.from_blob(native_row[0]))
        result=ObservedValues(values,native_values)
        return {'seq':seq,'time_ms':time_ms,'values':result} if self.native_catalog is not None else {'seq':seq,'time_ms':time_ms,'values':values}

    def at(self, time_ms, *, keys=None):
        """Latest recorded sample at or before cursor, never a future value."""
        row=self.connection.execute('SELECT seq,time_ms,data FROM samples WHERE time_ms<=? ORDER BY time_ms DESC LIMIT 1',(int(time_ms),)).fetchone()
        return self._sample(row,keys)

    def iter_samples(self, first_ms=None, last_ms=None, *, keys=None):
        """Iterate samples in time order without loading the whole trace into memory."""
        first = 0 if first_ms is None else int(first_ms)
        last = 0xFFFFFFFF if last_ms is None else int(last_ms)
        cursor=self.connection.execute('SELECT seq,time_ms,data FROM samples WHERE time_ms BETWEEN ? AND ? ORDER BY time_ms,seq',(first,last))
        try:
            for row in cursor:
                yield self._sample(row,keys)
        finally:
            cursor.close()

    def curve(self, keys, first_ms, last_ms, *, max_points=2000):
        if last_ms < first_ms or max_points < 2 or max_points > 10000:
            raise ValueError('非法曲线窗口或点数上限')
        keys=tuple(keys)
        for key in keys:
            if key not in self.key_indexes:raise KeyError(key)
        total=self.connection.execute('SELECT COUNT(*) FROM samples WHERE time_ms BETWEEN ? AND ?',(first_ms,last_ms)).fetchone()[0]
        stride=max(1,math.ceil(max(0,total-1)/(max_points-1)))
        output=[]
        native_only=bool(keys) and self.native_catalog is not None and all(key in self.native_catalog.entries for key in keys)
        if native_only:
            # Four native tracks must not decode and validate 1075 unrelated
            # dense fields on every plotted frame. Missing native frames remain
            # an explicit error (LEFT JOIN), never an invisible gap/zero.
            from native_symbols import NativeSnapshot, NativeValues
            query='SELECT s.seq,s.time_ms,n.data FROM samples s LEFT JOIN native_samples n ON n.seq=s.seq WHERE s.time_ms BETWEEN ? AND ? ORDER BY s.time_ms'
        else:
            query='SELECT seq,time_ms,data FROM samples WHERE time_ms BETWEEN ? AND ? ORDER BY time_ms'
        cursor=self.connection.execute(query,(first_ms,last_ms))
        try:
            for index,(seq,time_ms,blob) in enumerate(cursor):
                if index % stride and index != total-1:
                    continue
                if native_only:
                    if blob is None:raise ValueError('原生全局变量历史缺帧，不读取当前DLL冒充历史值')
                    values=NativeValues(self.native_catalog,NativeSnapshot.from_blob(blob))
                else:
                    values=self._sample((seq,time_ms,blob),keys)['values']
                output.append((time_ms,[values.get(key) for key in keys]))
        finally:
            cursor.close()
        return output

    def iter_events(self, first_ms=None, last_ms=None):
        """按记录顺序完整迭代事件，不套用界面分页上限，保留次数与详细字段。"""
        clauses, values = [], []
        if first_ms is not None:
            clauses.append('time_ms >= ?')
            values.append(first_ms)
        if last_ms is not None:
            clauses.append('time_ms <= ?')
            values.append(last_ms)
        where = ' WHERE ' + ' AND '.join(clauses) if clauses else ''
        cursor = self.connection.execute('SELECT seq,time_ms,kind,variable,evidence,detail FROM events' + where + ' ORDER BY id', values)
        try:
            for seq, time_ms, kind, variable, evidence, detail in cursor:
                yield {'seq': seq, 'time_ms': time_ms, 'kind': kind, 'variable': variable, 'evidence': evidence, **json.loads(detail)}
        finally:
            cursor.close()

    def events(self, first_ms=0, last_ms=0xFFFFFFFF, *, limit=1000):
        if not 1 <= limit <= 10000:
            raise ValueError('非法事件数量上限')
        rows=self.connection.execute('SELECT seq,time_ms,kind,variable,evidence,detail FROM events WHERE time_ms BETWEEN ? AND ? ORDER BY time_ms,id LIMIT ?',(first_ms,last_ms,limit)).fetchall()
        return [{'seq':seq,'time_ms':time_ms,'kind':kind,'variable':variable,'evidence':evidence,**json.loads(detail)} for seq,time_ms,kind,variable,evidence,detail in rows]

    def close(self):
        self.connection.close()

    def __enter__(self):
        return self

    def __exit__(self, kind, error, traceback):
        self.close()


from collections.abc import Mapping
class ObservedValues(Mapping):
    def __init__(self, dense, native=None):
        self.dense, self.native = dense, native
    def __getitem__(self, key):
        if key in self.dense:return self.dense[key]
        if self.native is not None:return self.native[key]
        raise KeyError(key)
    def __iter__(self):
        yield from self.dense
        if self.native is not None:yield from self.native
    def __len__(self):
        return len(self.dense)+(len(self.native) if self.native is not None else 0)
    def status(self,key):
        return self.native.status(key) if self.native is not None and key in self.native else ''
    def display(self,key):
        return self.native.display(key) if self.native is not None and key in self.native else None
