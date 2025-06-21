# -*- coding: utf-8 -*-
"""两次交互回放的只读差分。

差分以 trace 的虚拟时间和字段字典为准，不把输入路径相同误认为输出相同；
缺帧、缺变量、None 与数值变化分别列出。输出目录必须不存在，避免覆盖黄金结果。
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: analysis/diagnostic_diff.py
from __future__ import annotations
import argparse
import json
import math
import os
from pathlib import Path
import tempfile
import time
from datetime import datetime
from fractions import Fraction
from itertools import zip_longest

from trace_store import TraceReader
from native_diff import NativeComparisonPlan


DEFAULT_MAX_ROWS = 100_000


def _finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _same(left, right, tolerance):
    """比较真实数值差，整数不先转换float，避免uint64相邻值被合并。"""
    if left is None or right is None:
        return left is right
    if _finite(left) and _finite(right):
        if type(left) is not type(right):
            return abs(Fraction(left) - Fraction(right)) <= Fraction(tolerance)
        return abs(left - right) <= tolerance
    return left == right


def _delta(left, right):
    """保留整数差精度，非数值返回None。"""
    if _finite(left) and _finite(right):
        if type(left) is not type(right):
            value = Fraction(right) - Fraction(left)
            return value.numerator if value.denominator == 1 else float(value)
        return right - left
    return None


def _identical_native_snapshots(left, right):
    """已确认目录一致时，完整原生内存与错误信息相同才能跳过逐变量解码。"""
    left_native, right_native = getattr(left, 'native', None), getattr(right, 'native', None)
    if left_native is None or right_native is None:
        return False
    a, b = left_native.snapshot, right_native.snapshot
    return a.base == b.base and a.blocks == b.blocks and a.errors == b.errors


def _iter(reader):
    return reader.iter_samples()


def _next(iterator):
    try:
        return next(iterator)
    except StopIteration:
        return None


def _publish_staged_directory(stage, output):
    """发布完整差分目录；输入为同盘暂存和新目标路径，成功不返回数据。

    Windows索引/查杀短暂占用目录时有限重试；并发目标不覆盖，永久失败向上传播。
    失败清理由调用者的临时目录负责，不以复制方式留下看似完整的半目录。
    """
    stage, output = Path(stage), Path(output)
    if output.exists():
        raise FileExistsError(f"diff output directory already exists; refusing overwrite: {output}")
    delays = (0.03, 0.06, 0.12, 0.24, 0.48, 0.8)
    for attempt, delay in enumerate(delays, 1):
        try:
            os.rename(stage, output)
            return
        except FileExistsError as error:
            raise FileExistsError(f"diff output directory already exists; refusing overwrite: {output}") from error
        except PermissionError as error:
            # Windows can report an existing destination as an access denial.
            # Never retry into or overwrite a result created by another task.
            if output.exists():
                if not stage.exists():
                    return
                raise FileExistsError(f"diff output directory already exists; refusing overwrite: {output}") from error
            if attempt == len(delays):
                raise
            time.sleep(delay)

def compare_traces(baseline, candidate, output, *, tolerance=0.0, max_rows=DEFAULT_MAX_ROWS):
    """比较记录并在完整导出后发布结果；失败不留下貌似完成的结果目录。"""
    base_path, cand_path, out = map(lambda value: Path(value).resolve(), (baseline, candidate, output))
    if type(tolerance) not in (int, float) or not math.isfinite(tolerance) or tolerance < 0:
        raise ValueError('差分容差必须为有限非负数')
    if type(max_rows) is not int or not 1 <= max_rows <= 1_000_000:
        raise ValueError('差分明细上限必须为1至1000000的整数')
    if out.exists():
        raise FileExistsError(f'差分目录已存在，禁止覆盖: {out}')
    if not base_path.is_file() or not cand_path.is_file():
        raise FileNotFoundError('基线或候选诊断记录不存在')
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.public-diff-', dir=out.parent) as temporary:
        stage = Path(temporary) / 'result'
        summary = _compare_traces_into(base_path, cand_path, stage, tolerance=tolerance, max_rows=max_rows)
        if out.exists():
            raise FileExistsError(f'差分目录已存在，禁止覆盖: {out}')
        _publish_staged_directory(stage, out)
    return summary


def _compare_traces_into(baseline, candidate, output, *, tolerance=0.0, max_rows=DEFAULT_MAX_ROWS):
    """在私有临时目录计算和导出全量差分，异常由调用者报告。"""
    base_path, cand_path, out = map(lambda value: Path(value).resolve(), (baseline, candidate, output))
    if type(tolerance) not in (int, float) or not math.isfinite(tolerance) or tolerance < 0:
        raise ValueError('差分容差必须为有限非负数')
    if type(max_rows) is not int or not 1 <= max_rows <= 1_000_000:
        raise ValueError('差分明细上限必须为1至1000000的整数')
    if out.exists():
        raise FileExistsError(f'差分目录已存在，禁止覆盖: {out}')
    if not base_path.is_file() or not cand_path.is_file():
        raise FileNotFoundError('基线或候选诊断记录不存在')
    out.mkdir(parents=True, exist_ok=False)
    differences = []
    variable_stats = {}
    alignment = {'matched_frames': 0, 'baseline_only_frames': 0, 'candidate_only_frames': 0,
                 'first_baseline_only_ms': None, 'first_candidate_only_ms': None}
    event_differences = []
    with TraceReader(base_path) as base, TraceReader(cand_path) as cand:
        base_meta, cand_meta = base.metadata(), cand.metadata()
        base_provenance, cand_provenance = base_meta.get('provenance') or {}, cand_meta.get('provenance') or {}
        base_source, cand_source = base_provenance.get('source') or {}, cand_provenance.get('source') or {}
        common = [key for key in base.keys if key in cand.key_indexes]
        same_catalog = (base.native_catalog is not None and cand.native_catalog is not None
                        and base.native_catalog.data == cand.native_catalog.data)
        dense_keys = set(base.dense_keys) | set(cand.dense_keys)
        dense_common = [key for key in common if key in dense_keys] if same_catalog else common
        native_plan = NativeComparisonPlan(base.native_catalog, [key for key in common if key not in dense_keys]) if same_catalog else None
        common_order = {key: index for index, key in enumerate(common)}
        missing_base = [key for key in cand.keys if key not in base.key_indexes]
        missing_candidate = [key for key in base.keys if key not in cand.key_indexes]
        left_it, right_it = _iter(base), _iter(cand)
        left, right = _next(left_it), _next(right_it)
        while left is not None or right is not None:
            if left is None:
                alignment['candidate_only_frames'] += 1
                if alignment['first_candidate_only_ms'] is None:
                    alignment['first_candidate_only_ms'] = right['time_ms']
                right = _next(right_it)
                continue
            if right is None:
                alignment['baseline_only_frames'] += 1
                if alignment['first_baseline_only_ms'] is None:
                    alignment['first_baseline_only_ms'] = left['time_ms']
                left = _next(left_it)
                continue
            if left['time_ms'] < right['time_ms']:
                alignment['baseline_only_frames'] += 1
                if alignment['first_baseline_only_ms'] is None:
                    alignment['first_baseline_only_ms'] = left['time_ms']
                left = _next(left_it)
                continue
            if right['time_ms'] < left['time_ms']:
                alignment['candidate_only_frames'] += 1
                if alignment['first_candidate_only_ms'] is None:
                    alignment['first_candidate_only_ms'] = right['time_ms']
                right = _next(right_it)
                continue
            alignment['matched_frames'] += 1
            keys = common
            if native_plan is not None:
                pending = native_plan.fallback if _identical_native_snapshots(left['values'], right['values']) else native_plan.candidates(left['values'], right['values'])
                keys = sorted([*dense_common, *pending], key=common_order.__getitem__)
            for key in keys:
                old, new = left['values'].get(key), right['values'].get(key)
                old_status = left['values'].status(key) if hasattr(left['values'], 'status') else ''
                new_status = right['values'].status(key) if hasattr(right['values'], 'status') else ''
                if _same(old, new, tolerance) and old_status == new_status:
                    continue
                stat = variable_stats.setdefault(key, {'differences': 0, 'first_time_ms': left['time_ms'],
                                                        'max_abs_delta': None, 'baseline_first': old, 'candidate_first': new,
                                                        'baseline_first_status': old_status, 'candidate_first_status': new_status})
                stat['differences'] += 1
                delta = _delta(old, new)
                if delta is not None:
                    stat['max_abs_delta'] = max(abs(delta), stat['max_abs_delta'] or 0.0)
                if len(differences) < max_rows:
                    differences.append({'time_ms': left['time_ms'], 'baseline_seq': left['seq'], 'candidate_seq': right['seq'],
                                        'variable': key, 'baseline': old, 'candidate': new, 'delta': delta,
                                        'baseline_status': old_status, 'candidate_status': new_status})
            left, right = _next(left_it), _next(right_it)
        event_count = 0
        base_event_count = cand_event_count = 0
        for position, (old, new) in enumerate(zip_longest(base.iter_events(), cand.iter_events()), 1):
            base_event_count += old is not None
            cand_event_count += new is not None
            if old == new:
                continue
            event_count += 1
            if len(event_differences) < max_rows:
                event_differences.append({'side': 'changed' if old is not None and new is not None else
                                          ('baseline_only' if new is None else 'candidate_only'),
                                          'event': {'position': position, 'baseline': old, 'candidate': new}})
        summary = {
            'status': 'completed',
            'created_at': datetime.now().isoformat(timespec='seconds'),
            'baseline_trace': str(base_path), 'candidate_trace': str(cand_path),
            'baseline_metadata': {'source': base_source, 'status': base_meta.get('status'), 'frames': base_meta.get('frames'), 'contract': base_meta.get('contract')},
            'candidate_metadata': {'source': cand_source, 'status': cand_meta.get('status'), 'frames': cand_meta.get('frames'), 'contract': cand_meta.get('contract')},
            'input_sha256': {'baseline': base_source.get('\u539fLog_SHA256'), 'candidate': cand_source.get('\u539fLog_SHA256')},
            'dll_sha256': {'baseline': base_source.get('DLL_SHA256'), 'candidate': cand_source.get('DLL_SHA256')},
            'tolerance': tolerance, 'max_difference_rows': max_rows, 'common_variables': len(common),
            'missing_in_baseline': missing_base, 'missing_in_candidate': missing_candidate,
            'alignment': alignment, 'different_variable_count': len(variable_stats),
            'different_cell_count': sum(item['differences'] for item in variable_stats.values()),
            'difference_rows_written': len(differences), 'difference_rows_truncated': max(0, sum(item['differences'] for item in variable_stats.values()) - len(differences)),
            'variables': variable_stats, 'event_difference_count': event_count,
            'event_rows_written': len(event_differences), 'event_rows_truncated': event_count - len(event_differences),
            'baseline_event_count': base_event_count, 'candidate_event_count': cand_event_count,
            'event_comparison': '完整记录顺序、重复次数及全部事件字段；明细仅按max_rows截断',
        }
    (out / 'diff_summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    _write_workbook(out / 'diff_summary.xlsx', summary, differences, event_differences)
    return summary


def _write_workbook(path, summary, differences, event_differences):
    """导出差分，超过Excel整数精度的值作为文本保留，JSON仍存原值。"""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    wb = Workbook()
    ws = wb.active; ws.title = '差异摘要'
    rows = [
        ('状态', summary['status']), ('基线记录', summary['baseline_trace']), ('候选记录', summary['candidate_trace']),
        ('匹配帧数', summary['alignment']['matched_frames']), ('基线独有帧', summary['alignment']['baseline_only_frames']),
        ('候选独有帧', summary['alignment']['candidate_only_frames']), ('差异变量数', summary['different_variable_count']),
        ('差异单元格数', summary['different_cell_count']), ('写入差异行', summary['difference_rows_written']),
        ('截断差异行', summary['difference_rows_truncated']), ('事件差异数', summary['event_difference_count']),
        ('基线输入SHA256', summary['input_sha256']['baseline']), ('候选输入SHA256', summary['input_sha256']['candidate']),
        ('基线DLL SHA256', summary['dll_sha256']['baseline']), ('候选DLL SHA256', summary['dll_sha256']['candidate']),
    ]
    for row in rows: ws.append(row)
    ws.column_dimensions['A'].width = 24; ws.column_dimensions['B'].width = 105
    ws['A1'].font = Font(bold=True)
    for cell in ws['A']: cell.font = Font(bold=True)
    for cell in ws['B']: cell.alignment = Alignment(wrap_text=True, vertical='top')
    var_ws = wb.create_sheet('变量统计'); var_ws.append(['变量', '差异次数', '首次差异_ms', '最大绝对差值', '基线首次值', '候选首次值', '基线首次状态', '候选首次状态'])
    for key, item in sorted(summary['variables'].items(), key=lambda pair: (pair[1]['first_time_ms'], pair[0])):
        var_ws.append([_excel_value(v) for v in [key, item['differences'], item['first_time_ms'], item['max_abs_delta'], item['baseline_first'], item['candidate_first'], item['baseline_first_status'], item['candidate_first_status']]])
    diff_ws = wb.create_sheet('逐帧差异'); diff_ws.append(['时间_ms', '基线序号', '候选序号', '变量', '基线值', '候选值', '差值', '基线状态', '候选状态'])
    for item in differences: diff_ws.append([_excel_value(v) for v in [item['time_ms'], item['baseline_seq'], item['candidate_seq'], item['variable'], item['baseline'], item['candidate'], item['delta'], item['baseline_status'], item['candidate_status']]])
    event_ws = wb.create_sheet('事件差异'); event_ws.append(['侧', '事件'])
    for item in event_differences: event_ws.append([item['side'], json.dumps(item['event'], ensure_ascii=False)])
    for sheet in wb.worksheets:
        sheet.freeze_panes = 'A2' if sheet.max_row > 1 else None
        sheet.auto_filter.ref = sheet.dimensions if sheet.max_row > 1 else None
        for cell in sheet[1]:
            cell.font = Font(bold=True, color='FFFFFF'); cell.fill = PatternFill('solid', fgColor='245477')
        for column in sheet.columns:
            letter = column[0].column_letter
            sheet.column_dimensions[letter].width = min(70, max(12, max(len(str(c.value or '')) for c in column) + 2))
    for row in diff_ws.iter_rows(min_row=2):
        for cell in row:
            cell.fill = PatternFill('solid', fgColor='FCE4E1')
    wb.save(path)


def _excel_value(value):
    """Excel只能准确保留15位数字，大整数写作文本防止导出后失真。"""
    return str(value) if type(value) is int and abs(value) >= 10 ** 15 else value


def create_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', type=Path, required=True)
    parser.add_argument('--candidate', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--tolerance', type=float, default=0.0)
    parser.add_argument('--max-rows', type=int, default=DEFAULT_MAX_ROWS)
    return parser


if __name__ == '__main__':
    args = create_parser().parse_args()
    print(json.dumps(compare_traces(args.baseline, args.candidate, args.output, tolerance=args.tolerance, max_rows=args.max_rows), ensure_ascii=False, indent=2))
