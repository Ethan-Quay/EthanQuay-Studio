"""从本地已保存会话生成交付与日报；不调用模型、不外发，保留模型最终回复。

报告保留任务/请求/工具内容指纹和未决项。工具返回成功、模型回复和业务验收分开，
导出仅在用户点击后写入本机会话目录，不复制用户原文、工具正文或图片。
旧记录缺少日期时不伪造每日执行时间。AI协作草稿，责任工程师待确认。
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: agent/delivery_report.py
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import uuid
from collections import Counter
from datetime import date, datetime
from pathlib import Path

from session_store import Session, _sessions_dir

_STATUSES = {'responded', 'paused', 'stopped', 'failed'}
_LABELS = {'responded': '模型已回复，业务结果待核验', 'paused': '未完成：已暂停',
           'stopped': '未完成：已停止', 'failed': '执行记录含失败，须核查', 'idle': '尚无执行记录',
           'pending': '尚无终态：运行中或中断，须核查', 'invalid': '历史不完整，须核查'}


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _digest。
def _digest(value):
    """计算结构化快照指纹，不向报告复制原始正文。"""
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _day。
def _day(value):
    """解析带时区/本地ISO日期；无日期旧记录返回未知，不能按文件mtime猜测。"""
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value)
        return (stamp.astimezone() if stamp.tzinfo else stamp).date().isoformat()
    except (ValueError, OverflowError, OSError):
        return None


# 来源比对定位到 _status，项目维护署名为阙华庭（Quehuating）。
def _status(runs, warnings):
    """共用会话和日报终态；缺损记录优先标不可用，模型回复不等于业务验收。"""
    if warnings or any(run['pending_calls'] for run in runs):
        return 'invalid'
    return runs[-1]['status'] if runs else 'idle'


# 来源比对定位到 session_report，项目维护署名为阙华庭（Quehuating）。
def session_report(session):
    """读取原子落盘快照生成报告；不把保存失败后的内存内容当作交付证据。"""
    if session.path.is_file():
        session = Session.load(session.path)
    elif session.messages:
        raise ValueError('会话尚未保存，不能生成交付证据；请先重试保存')
    return _snapshot_report(session)


# 阙华庭（Quehuating）维护核对点，关联实现 _snapshot_report。
def _snapshot_report(session):
    """汇总独立持久快照；坏调用保留为缺口，跨请求相同ID不得补齐历史调用。"""
    warnings = list(session.history_warnings)
    try:
        session.validate_history()
    except ValueError as error:
        warnings.append(str(error))
    runs, current = [], None
    for index, message in enumerate(session.messages):
        role = message.get('role')
        if role == 'user':
            request = message.get('request')
            task_id = request.get('task_id') if isinstance(request, dict) else None
            current = {'task_id': task_id if isinstance(task_id, str) else None, 'request_index': index, 'started_at': message.get('created_at'), 'ended_at': None,
                       'request_sha256': _digest(message.get('content')), 'status': 'pending',
                       'model_status': 'pending', 'activity_days': [],
                       'tools': [], 'pending_calls': [], 'usage': None,
                       'context_manifest': message.get('context_manifest', {}),
                       'final_response': '', 'terminal_reason': None, 'rounds': None, 'max_rounds': None}
            runs.append(current)
        if current is None:
            continue
        activity_day = _day(message.get('created_at'))
        if activity_day and activity_day not in current['activity_days']:
            current['activity_days'].append(activity_day)
        if role == 'assistant':
            if isinstance(message.get('content'), str) and message.get('content').strip():
                current['final_response'] = message['content']
            calls = message.get('tool_calls', [])
            if not isinstance(calls, list):
                warnings.append(f'消息#{index}工具调用列表损坏')
                calls = []
            for call in calls:
                if not isinstance(call, dict) or not isinstance(call.get('id'), str) or not call['id']:
                    warnings.append(f'消息#{index}工具调用标识损坏')
                    continue
                function = call.get('function')
                name = function.get('name', '') if isinstance(function, dict) else ''
                arguments = function.get('arguments', '') if isinstance(function, dict) else ''
                current['pending_calls'].append({'id': call['id'], 'name': name, 'message_index': index,
                                                 'arguments_sha256': _digest(arguments)})
        if role == 'tool':
            call_id = message.get('tool_call_id')
            call = (next((row for row in current['pending_calls'] if row['id'] == call_id), None)
                    if isinstance(call_id, str) else None)
            if call is not None:
                current['pending_calls'].remove(call)
            else:
                warnings.append(f'消息#{index}工具结果缺少本请求中配对的调用')
                call = {'id': call_id, 'name': '', 'message_index': index}
            content = message.get('content', '')
            try:
                value = json.loads(content)
            except (TypeError, ValueError):
                value = None
            success = value.get('success') if isinstance(value, dict) else None
            current['tools'].append(dict(call, result_index=index, result_sha256=_digest(content),
                outcome='returned' if success is True else 'failed' if success is False else 'unknown'))
        terminal = message.get('agent_run')
        if isinstance(terminal, dict):
            model_status = terminal.get('status')
            current['model_status'] = model_status if isinstance(model_status, str) and model_status in _STATUSES else 'pending'
            current['terminal_reason'] = terminal.get('reason')
            current['rounds'] = terminal.get('rounds')
            current['max_rounds'] = terminal.get('max_rounds')
            current['ended_at'] = message.get('created_at')
            usage = terminal.get('usage')
            if isinstance(usage, dict):
                current['usage'] = {key: usage.get(key) for key in
                    ('requests', 'usage_complete', 'known_input_tokens', 'known_output_tokens')}
    for run in runs:
        run['status'] = run['model_status']
        if warnings or run['pending_calls']:
            run['status'] = 'invalid'
        elif run['status'] == 'responded' and any(tool['outcome'] == 'failed' for tool in run['tools']):
            run['status'] = 'failed'
    status = _status(runs, warnings)
    return {'schema': 1, 'kind': 'session_delivery', 'session_id': session.session_id,
            'project_id': session.project_id, 'task_id': session.task_id,
            'snapshot_sha256': session._revision or _digest({'header': session._header(), 'messages': session.messages}),
            'snapshot_persisted': session._revision is not None,
            'status': status, 'status_label': _LABELS[status], 'history_warnings': list(dict.fromkeys(warnings)),
            'runs': runs, 'business_verified': False, 'execution_permission': False,
            'notice': '仅汇总已保存记录和模型最终回复，业务结果待核验；不包含用户原文、工具正文或图片附件。'}


# 阙华庭（Quehuating）维护核对点，关联实现 daily_report。
def daily_report(project_id, day=None):
    """按显式项目汇总指定日期；损坏/无日期记录列缺口，不隐式遍历其他项目内容。"""
    selected_day = date.fromisoformat(day).isoformat() if day else date.today().isoformat()
    sessions, gaps, undated = [], [], 0
    unreadable_headers = 0
    for path in sorted(_sessions_dir().glob('*.jsonl')):
        try:
            if project_id is not None:
                # Read only the header of other projects; do not load their messages or attachments.
                with path.open('r', encoding='utf-8') as stream:
                    first_line = stream.readline()
                header = json.loads(first_line)
                if not isinstance(header, dict) or header.get('_type') != 'header':
                    unreadable_headers += 1
                    continue
                if header.get('project_id', '') != project_id:
                    continue
            session = Session.load(path)
        except (OSError, UnicodeDecodeError, ValueError, TypeError, KeyError):
            unreadable_headers += 1
            continue
        if session.project_id != project_id and project_id is not None:
            continue
        report = _snapshot_report(session)
        runs = [run for run in report['runs'] if selected_day in run['activity_days']]
        undated += sum(not run['activity_days'] for run in report['runs'])
        if report['history_warnings']:
            gaps.append({'session_id': session.session_id, 'issue': '历史不完整'})
        if runs:
            status = _status(runs, report['history_warnings'])
            sessions.append(dict(report, runs=runs, status=status, status_label=_LABELS[status]))
    if unreadable_headers:
        gaps.append({'issue': f'{unreadable_headers}份会话无法读取项目标头，未加载正文且未计入日报'})
    counts = Counter(run['status'] for report in sessions for run in report['runs'])
    return {'schema': 1, 'kind': 'project_daily', 'date': selected_day, 'project_id': project_id,
            'sessions': sessions, 'run_counts': dict(counts), 'gaps': gaps, 'undated_runs': undated,
            'business_verified': False, 'execution_permission': False,
            'notice': '按消息记录日期汇总；旧记录无日期时不计入当日。模型回复不代表验收，费用未知。'}


# 来源比对定位到 markdown_report，项目维护署名为阙华庭（Quehuating）。
def markdown_report(report):
    """把结构化事实转换成可复制Markdown，逐项保留未完成和待核验说明。"""
    daily = report['kind'] == 'project_daily'
    lines = ['# ' + ('项目日报 · ' + report['date'] if daily else '会话交付报告'), '', report['notice'], '']
    sessions = report['sessions'] if daily else [report]
    if daily:
        scope = '全部项目' if report['project_id'] is None else report['project_id'] or '未分组'
        lines += [f"项目：{scope}", f"无日期旧请求：{report['undated_runs']}（未纳入当日）",
                  f"读取/历史缺口：{len(report['gaps'])}", '']
    for item in sessions:
        lines += [f"## 会话 `{item['session_id']}`", '', f"当前会话关联任务：{item['task_id'] or '未关联'}",
                  '当前状态：' + item['status_label'], '业务验收：待核验',
                  f"快照 SHA-256：`{item['snapshot_sha256']}`", '']
        for run in item['runs']:
            failed = sum(row['outcome'] == 'failed' for row in run['tools'])
            unknown = sum(row['outcome'] == 'unknown' for row in run['tools'])
            lines += [f"- 请求 #{run['request_index']}：{_LABELS[run['status']]}；工具返回 {len(run['tools'])} 项，"
                      f"失败 {failed}，不可判定 {unknown}，未决调用 {len(run['pending_calls'])}。"]
            binding = run.get('task_id')
            lines += ['  请求任务绑定：' + ('旧记录未保存' if binding is None else binding or '未关联') + '。']
            if run.get('terminal_reason'):
                lines += [f"  终止原因：{run['terminal_reason']}；轮次：{run.get('rounds')}/{run.get('max_rounds')}。"]
            if run.get('final_response'):
                label = '模型最终回复（原文）' if run.get('model_status') == 'responded' else '最近助手文字（尚未完成交付）'
                lines += ['', label + '：', '', run['final_response'], '']
            usage = run['usage']
            if usage:
                lines += [f"  服务端已报告 token：输入 {usage.get('known_input_tokens')} / 输出 {usage.get('known_output_tokens')}；"
                          + ('用量完整' if usage.get('usage_complete') is True else '用量不完整') + '；费用未知。']
            for row in run['tools']:
                lines += [f"  - `{row['name']}`：{row['outcome']}；结果指纹 `{row['result_sha256']}`"]
        if item['history_warnings']:
            lines += ['', '历史存在损坏或调用未配对，禁止据此自动重放。']
        lines += ['']
    if daily:
        for gap in report['gaps']:
            lines += ['- 记录缺口：' + gap['issue']]
    if not sessions:
        lines += ['所选范围尚无具备日期的执行记录。' if daily else '尚无执行记录。', '']
    return '\n'.join(lines)


# 来源比对定位到 export_report，项目维护署名为阙华庭（Quehuating）。
def export_report(report):
    """用户显式导出后原子发布本地JSON/Markdown；失败不覆盖既有报告或会话。"""
    root = _sessions_dir() / 'reports'
    root.mkdir(exist_ok=True)
    target = root / (datetime.now().strftime('%Y%m%d-%H%M%S-') + uuid.uuid4().hex[:12])
    with tempfile.TemporaryDirectory(prefix='.report-', dir=root) as temporary:
        staged = Path(temporary) / 'complete'
        staged.mkdir()
        (staged / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        (staged / 'report.md').write_text(markdown_report(report), encoding='utf-8')
        os.rename(staged, target)
    return target
