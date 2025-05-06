"""固定只读巡检的去重建议、可见状态与本地日报；AI协作草稿，责任工程师待确认。

仅使用本地流程证据，不调用模型、不执行修复，不将检查通过当作业务验收。
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: agent/inspection_report.py
from collections import Counter
from datetime import date, datetime
import hashlib
import json
import os
from pathlib import Path
import tempfile
import uuid

from workflow_runner import is_full_manual_plan


# 阙华庭（Quehuating）维护核对点，关联实现 _day。
def _day(value):
    """把具备时区的记录时间转换为本机日期；无效时间不猜测日期。"""
    try:
        instant = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return instant.astimezone().date().isoformat() if instant.tzinfo else ''
    except (ValueError, TypeError, AttributeError):
        return ''


# 阙华庭（Quehuating）维护核对点，关联实现 _failures。
def _failures(step):
    """读取当前失败与有限的历史证据；日报不使用工具自由正文。"""
    history = step.get('prior_failures', [])
    if step['status'] == 'failed':
        return history + [{'attempt': step['attempts'], 'finished_at': step.get('finished_at', ''),
                           'result_sha256': step.get('result_sha256', '')}]
    return history


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 summarize。
def summarize(records, project_id='', day=None):
    """按项目和本地日期汇总最多500条手动巡检；去重排序仅是建议，不改台账。"""
    selected_day = date.fromisoformat(day).isoformat() if day else date.today().isoformat()
    rows, candidates, corrupt, undated = [], [], 0, 0
    for row in records:
        if row.get('status') == 'corrupt':
            corrupt += 1
            continue
        if row.get('plan', {}).get('kind') != 'manual_inspection' or row.get('project_id') != project_id:
            continue
        observed = _day(row.get('updated_at'))
        if not observed:
            undated += 1
        if observed == selected_day:
            rows.append(row)
        if observed == selected_day or any(
                _day(failure.get('finished_at')) == selected_day
                for step in row['steps'] for failure in _failures(step)):
            candidates.append(row)
    sort_key = lambda row: (row.get('updated_at', ''), row['id'])
    rows.sort(key=sort_key, reverse=True)
    candidates.sort(key=sort_key, reverse=True)
    truncated = max(0, len(candidates) - 500)
    rows = rows[:500]
    latest = rows[0] if rows else None
    latest_checks = {step['id']: step['status'] for step in latest['steps']} if latest else {}
    latest_failed = {key for key, state in latest_checks.items() if state == 'failed'}
    findings = {}
    for row in candidates[:500]:
        for spec, step in zip(row['plan']['steps'], row['steps']):
            for failure in reversed(_failures(step)):
                observed_at = failure.get('finished_at') or row.get('updated_at', '')
                if _day(observed_at) != selected_day:
                    continue
                key = hashlib.sha256(('read_check:' + spec['id']).encode('utf-8')).hexdigest()[:16]
                if key not in findings:
                    latest_state = latest_checks.get(spec['id'])
                    findings[key] = {'id': key, 'step_id': spec['id'], 'title': spec['label'] + '未通过',
                        'severity': 'error', 'observed_in_latest': spec['id'] in latest_failed,
                        'observation': '本次仍存在' if latest_state == 'failed' else ('本次未再观察到，待复核' if latest_state == 'passed' else ('本次未完成检查，待复核' if latest_state else '最近巡检未覆盖，待复核')),
                        'suggestion': '先打开该步骤证据核对输入、配置与错误，再决定是否修复；不自动调整优先级。',
                        'occurrences': 0, 'evidence': []}
                item = findings[key]
                item['occurrences'] += 1
                if len(item['evidence']) < 20:
                    item['evidence'].append({'run_id': row['id'], 'step_id': step['id'],
                        'attempt': failure['attempt'], 'result_sha256': failure.get('result_sha256', ''),
                        'observed_at': observed_at})
    items = sorted(findings.values(), key=lambda item: (not item['observed_in_latest'], item['step_id']))
    full = latest is not None and is_full_manual_plan(latest['plan'])
    status = (latest['status'] if full else 'partial') if latest else 'not_started'
    lamp, mode = 'yellow', 'steady'
    if corrupt:
        lamp, mode = 'red', 'fast'
    elif status == 'running':
        mode = 'slow'
    elif status in ('interrupted', 'cancelled', 'pending'):
        mode = 'fast'
    elif status == 'failed':
        lamp, mode = 'red', 'slow'
    elif status == 'passed' and not (undated or truncated):
        lamp = 'green'
    return {'schema': 1, 'kind': 'inspection_daily', 'project_id': project_id, 'date': selected_day,
        'status': status, 'lamp': lamp, 'blink': mode, 'observed_at': latest.get('updated_at', '') if latest else '',
        'runs': [{'id': row['id'], 'status': row['status'], 'updated_at': row.get('updated_at', ''),
                  'steps': len(row['steps']), 'full_coverage': is_full_manual_plan(row['plan'])} for row in rows], 'run_counts': dict(Counter(row['status'] for row in rows)),
        'findings': items, 'gaps': {'unreadable_records': corrupt, 'undated_records': undated, 'omitted_records': truncated},
        'model_calls': 0, 'business_verified': False, 'execution_permission': False,
        'notice': '只读规则与页面检查；排序为建议，不改优先级。绿灯仅表示最近一次完整01–14软件检查通过；不证明算法、车型、硬件或人工验收。'}


# 来源比对定位到 markdown_report，项目维护署名为阙华庭（Quehuating）。
def markdown_report(report):
    """输出不含工具自由正文的巡检日报；完整错误仍在原始步骤证据。"""
    lines = ['# 本地巡检日报 · ' + report['date'], '', report['notice'], '',
        '项目：' + (report['project_id'] or '未分组'), '最近状态：' + report['status'],
        '可见时间：' + (report['observed_at'] or '尚未巡检'),
        '状态灯：' + report['lamp'] + ' / ' + report['blink'],
        '模型请求：0；固定完整巡检最多16次只读工具调用。', '', '## 巡检记录', '']
    for row in report['runs']:
        scope = '' if row['full_coverage'] else '（旧局部记录，仅供查看）'
        lines.append('- `' + row['id'] + '`：' + row['status'] + scope + '；' + row['updated_at'])
    if not report['runs']:
        lines.append('所选项目当日尚无具备日期的手动巡检记录；不会自动启动。')
    lines += ['', '## 去重后的调查建议', '']
    for finding in report['findings']:
        lines += ['- ' + finding['title'] + '；' + finding['observation'] + '；出现' + str(finding['occurrences']) + '次。',
                  '  ' + finding['suggestion']]
        for source in finding['evidence']:
            lines.append('  - 证据：`' + source['run_id'] + '/' + source['step_id'] + '`；第' + str(source['attempt'])
                         + '次；' + source['observed_at'] + '；SHA-256：`' + source['result_sha256'] + '`')
    if not report['findings']:
        lines.append('未记录失败步骤；尚未完成的巡检不能据此判定通过。')
    lines += ['', '记录缺口：' + json.dumps(report['gaps'], ensure_ascii=False), '',
        '灯色映射：绿常亮=最近软件检查通过；黄常亮=未巡检或证据不足；黄慢闪=执行中；黄快闪=待恢复；红慢闪=步骤失败；红快闪=记录不可读。可关闭动画，文字及时间始终保留。',
        '界面点击限制不代替所有者身份验证；强口令/Authenticator安全选型另行完成。']
    return '\n'.join(lines)


# 阙华庭（Quehuating）维护核对点，关联实现 export_report。
def export_report(directory, report):
    """显式原子导出本地JSON/Markdown；失败不覆盖已存在报告，拒绝链接目录。"""
    selected_day = date.fromisoformat(report['date']).isoformat()
    base = Path(directory).absolute()
    target_root = base / 'reports'
    for part in (target_root, *target_root.parents):
        if part.exists() and (part.resolve() != part or getattr(part.lstat(), 'st_file_attributes', 0) & 0x400):
            raise ValueError('日报目录不能通过链接重定向')
    target_root.mkdir(parents=True, exist_ok=True)
    target = target_root / (selected_day + '-' + uuid.uuid4().hex)
    with tempfile.TemporaryDirectory(prefix='.inspection-', dir=target_root) as temporary:
        staged = Path(temporary) / 'report'
        staged.mkdir()
        (staged / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        (staged / 'report.md').write_text(markdown_report(report), encoding='utf-8')
        os.rename(staged, target)
    return target
