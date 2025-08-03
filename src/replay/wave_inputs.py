"""Recorded wave/threshold input V1. Never infer a mode from old reserved zeros.

The compact extension changes only unused bits / previously unwritten mode fields
in the existing 64-byte frames. It records threshold RTE input, separately from
the actual operating-profile enum. It is not a claim of physical equivalence.
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: replay/wave_inputs.py
from __future__ import annotations
from collections import Counter

CONTRACT = 'novosns-recorded-wave-v1'
MODE_LABELS = {0:'低定频',1:'高定频',2:'扫频低档',3:'扫频高档'}
ACTUAL_LABELS = {1:'混合低速',2:'ADV中速',3:'ADV高速',4:'STD低速',5:'STD中速',6:'STD高速'}
MAX_AGE_MS = 200


def decode_vehicle(payload):
    """Decode only V1-marked 6F3. None means legacy/unrecognized, not low mode."""
    if len(payload) != 64:
        raise ValueError('发波模式6F3长度必须为64字节')
    if payload[63] & 0x18 != 0x10:
        return None
    mode = (payload[55] >> 6) & 3
    actual = (payload[63] & 3) | ((payload[18] >> 5) & 4)
    valid = bool(payload[63] & 4)
    compatible = (actual == 1 or actual in (4,5,6) and mode in (0,1)
                  or actual == 2 and mode == 2 or actual == 3 and mode == 3)
    reason = '' if valid and compatible else '记录无效/工作模式未确认或与阈值模式不兼容'
    return {'mode':mode,'actual_operating_mode':actual,'valid':valid and compatible,'reason':reason}


def decode_raw(payload):
    if len(payload) != 64:
        raise ValueError('发波模式RawSns长度必须为64字节')
    mode = payload[63] & 3
    meas = (payload[0] >> 3) & 7
    valid = bool(payload[0] & 0x80)
    compatible = (mode < 2 and meas == 0) or (mode >= 2 and meas in (1,2))
    return {'mode':mode,'valid':valid and compatible,'measurement_type':meas,
            'reason':'' if valid and compatible else '回波模式未记录或与测量类型不兼容'}


def inspect_wave_frames(frames, channel):
    counts=Counter()
    for frame in frames:
        if frame.channel != channel or frame.ident != 0x6F3:
            continue
        counts['vehicle_frames'] += 1
        row=decode_vehicle(frame.payload)
        if row is not None:
            counts['protocol_frames'] += 1
            counts['valid_frames' if row['valid'] else 'invalid_frames'] += 1
    return dict(counts)


class WaveInputs:
    """Track recorded input in ASC order; never fill backwards from future data."""
    def __init__(self, *, require=False, preflight=None):
        self.require=require
        self.preflight=preflight or {}
        self.record=None
        self.time_ms=None
        self.counters=Counter()
        self.modes=Counter()
        self.previous_mode=None
        self.issues=[]
        self.last={}

    def vehicle(self, payload, time_ms):
        self.record=decode_vehicle(payload)
        self.time_ms=int(time_ms)
        self.counters['vehicle_frames'] += 1
        if self.record is None:
            self.counters['legacy_vehicle_frames'] += 1

    def raw(self, payload, time_ms, sensor):
        self.counters['raw_frames'] += 1
        row=decode_raw(payload)
        current=self.at(time_ms)
        if current['valid'] and row['valid']:
            self.counters['recorded_raw_frames'] += 1
            if row['mode'] != current['mode']:
                self.counters['raw_mode_mismatches'] += 1
                if len(self.issues) < 50:
                    self.issues.append({'time_ms':time_ms,'sensor':sensor,'kind':'raw_mode_mismatch',
                                        'measurement_mode':row['mode'],'current_rte_mode':current['mode']})
        else:
            self.counters['unconfirmed_raw_frames'] += 1
        if self.require and (not current['valid'] or not row['valid'] or row['mode'] != current['mode']):
            raise ValueError(f'发波模式不可验收：{sensor} {time_ms}ms，回波同代次模式缺失或与当前RTE记录不一致')
        return row if self.record is not None else None

    def at(self, time_ms):
        age=None if self.time_ms is None else int(time_ms)-self.time_ms
        valid=bool(self.record is not None and self.record['valid'] and age is not None and 0<=age<=MAX_AGE_MS)
        reason=('Log未记录V1可信模式' if self.record is None else self.record['reason']
                if not self.record['valid'] else '模式快照过期/时间未到' if not valid else '')
        return {'valid':valid,'mode':self.record['mode'] if valid else None,
                'actual_operating_mode':self.record['actual_operating_mode'] if self.record is not None else None,
                'age_ms':age,'reason':reason}

    def before_tick(self, time_ms, host):
        row=self.at(time_ms)
        if not row['valid']:
            if self.require and self.counters['raw_frames']:
                raise ValueError(f'发波模式不可验收：{time_ms}ms，{row["reason"]}；请使用新版采集代码录制Log')
        else:
            if self.require and row['mode']==3:
                raise ValueError('发波模式3的PDC/DECE选表设计尚未确认，不能作模式一致性验收；可取消验收门禁作诊断')
            host.wave_mode(row['mode'],time_ms)
        self.last=row
        return row

    def after_tick(self, time_ms, host):
        row=self.last
        observed=host.read_wave_mode()
        rte,pdc=observed if observed is not None else (None,None)
        if row['valid'] and (rte != row['mode'] or pdc != row['mode']):
            raise RuntimeError(f'发波模式写入/消费不一致：记录{row["mode"]}，RTE={rte}，PDC={pdc}；请重新同步DLL')
        valid=bool(row['valid'] and observed is not None)
        self.counters['ticks'] += 1
        self.counters['confirmed_ticks' if valid else 'unconfirmed_ticks'] += 1
        if not valid and self.counters['raw_frames']:
            self.counters['active_unconfirmed_ticks'] += 1
        if valid:
            self.modes[str(row['mode'])] += 1
            if self.previous_mode is not None and self.previous_mode != row['mode']:
                self.counters['mode_changes'] += 1
            self.previous_mode=row['mode']
        self.last={**row,'valid':valid,'rte_mode':rte,'pdc_mode':pdc}
        return {'wave.valid':int(valid),'wave.recorded_mode':row['mode'],
                'wave.actual_operating_mode':row['actual_operating_mode'],
                'wave.rte_mode':rte,'wave.pdc_mode':pdc,'wave.age_ms':row['age_ms'],
                'wave.mode_changes':self.counters['mode_changes'],
                'wave.raw_mode_mismatches':self.counters['raw_mode_mismatches'],
                'wave.unconfirmed_raw_frames':self.counters['unconfirmed_raw_frames'],
                'wave.selection_review_required':int(valid and row['mode']==3)}

    def summary(self):
        complete=bool(self.counters['confirmed_ticks'] and self.counters['raw_frames']
                      and not self.counters['active_unconfirmed_ticks']
                      and not self.counters['unconfirmed_raw_frames'] and not self.counters['raw_mode_mismatches'])
        return {'contract':CONTRACT,'policy':'require' if self.require else 'diagnostic','source':'recorded_6F3_and_raw_v1' if self.preflight.get('protocol_frames') else 'missing',
                'input_mode_coverage_complete':complete,'vehicle_fidelity_accepted':False,
                'counters':dict(self.counters),'mode_histogram':dict(self.modes),'preflight':self.preflight,
                'issues':self.issues,'mode3_table_review_required':bool(self.modes.get('3')),
                'boundary':'记录的阈值RTE与实际工作枚举分别解码；缺失不推断；不代替板端/实车验收；模式3选表设计待确认'}


def display_status(values):
    """UI/historical rendering depends only on the selected observation row."""
    valid=values.get('wave.valid')
    if valid is None:
        return '发波模式：此历史记录没有模式来源核验字段',False
    if not valid:
        rte=values.get('wave.rte_mode')
        suffix=f'；当前RTE={rte}仅为观测值' if rte is not None else ''
        return '发波模式：来源缺失/无效/过期，不可作实车等价验收'+suffix,False
    mode=values.get('wave.recorded_mode');actual=values.get('wave.actual_operating_mode')
    text=f'已录阈值模式：{MODE_LABELS.get(mode,mode)}({mode}) · 实际工作：{ACTUAL_LABELS.get(actual,actual)}({actual})'
    review=(values.get('wave.selection_review_required') or values.get('wave.raw_mode_mismatches')
            or values.get('wave.unconfirmed_raw_frames'))
    if review:
        text+=' · 选表/回波代次一致性待确认'
    return text,not bool(review)
