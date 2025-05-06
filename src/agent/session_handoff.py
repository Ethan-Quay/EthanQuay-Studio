"""跨会话续跑：读取本地来源、校验同项目/任务的引用，并重新判定证据是否有效。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: agent/session_handoff.py
import json
import re


_MAX_CHAIN = 8
_MAX_CONTEXT_CHARS = 24000
_ID = re.compile(r'[A-Za-z0-9_-]{1,128}')
_SHA = re.compile(r'[0-9a-f]{64}')


# 阙华庭（Quehuating）维护核对点，关联实现 validate_handoff。
def validate_handoff(value):
    """校验本机会话头的续跑来源与工程师填写的断点；旧会话无此字段。"""
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != {'source_id', 'source_sha256', 'project_id', 'task_id', 'progress'}:
        raise ValueError('续跑记录格式损坏')
    for key in ('source_id', 'project_id', 'task_id'):
        if not isinstance(value[key], str) or not _ID.fullmatch(value[key]):
            raise ValueError('续跑的来源、项目或任务标识不合法')
    digest = value['source_sha256']
    if not isinstance(digest, str) or not _SHA.fullmatch(digest):
        raise ValueError('续跑的来源指纹损坏')
    progress = value['progress']
    if not isinstance(progress, str) or not progress.strip() or len(progress) > 2000:
        raise ValueError('请填写续跑断点和下一步，最多2000个字符')
    return dict(value)


# 阙华庭（Quehuating）维护核对点，关联实现 make_handoff。
def make_handoff(source, progress):
    """引用已保存来源，不复制附件、工具正文或授权；进度必须由工程师填写。"""
    if not source.project_id or not source.task_id or not source.task_plan.strip() or source.plan_task_id != source.task_id:
        raise ValueError('续跑需要项目内已关联任务并保存了任务路线的会话')
    return validate_handoff({'source_id': source.session_id, 'source_sha256': source.revision,
                             'project_id': source.project_id, 'task_id': source.task_id, 'progress': progress})


# 阙华庭（Quehuating）维护核对点，关联实现 load_handoff。
def load_handoff(session, load_source):
    """按保存时的SHA读来源会话链，返回原文、进度、证据索引和路由锚点。"""
    binding = (session.project_id, session.task_id)
    visited = {session.session_id}
    steps, manifests = [], []
    plan_matches = True
    parent = validate_handoff(session.handoff)
    while parent:
        if (parent['project_id'], parent['task_id']) != binding:
            raise ValueError('续跑引用与当前项目或任务不匹配')
        source_id = parent['source_id']
        if source_id in visited or len(steps) >= _MAX_CHAIN:
            raise ValueError('续跑来源存在循环或链路过长，请核对任务路线后用普通会话重新开始')
        visited.add(source_id)
        source = load_source(source_id)
        if source is None or source.revision != parent['source_sha256']:
            raise ValueError('续跑来源已改变、删除或无法读取，请核对原会话后重新建立续跑')
        if (source.project_id, source.task_id) != binding:
            raise ValueError('不能跨项目或任务读取续跑来源')
        if source.plan_task_id != source.task_id or not source.task_plan.strip():
            raise ValueError('来源会话没有已保存的同任务路线')
        plan_matches = plan_matches and (session.task_plan == source.task_plan)
        checkpoint = source.checkpoint(include_all_tools=True)
        requests = []
        for index, message in enumerate(source.messages):
            if message['role'] != 'user':
                continue
            request = message.get('request', {})
            if not isinstance(request, dict) or request.get('task_id') not in (None, binding[1]):
                raise ValueError('来源历史包含其他任务的请求，无法安全续跑')
            if request.get('project_id', binding[0]) != binding[0]:
                raise ValueError('来源历史包含其他项目的请求，无法安全续跑')
            text = message.get('content')
            if text is None:
                text = ''
            if not isinstance(text, str):
                raise ValueError('来源会话的用户原文格式损坏')
            images = message.get('images', [])
            if not isinstance(images, list):
                raise ValueError('来源会话的附件引用损坏')
            if not request.get('continuation'):
                requests.append({'message_index': index, 'verbatim': text, 'attachments_in_source': len(images)})
            manifest = message.get('context_manifest', {})
            if not isinstance(manifest, dict) or not isinstance(manifest.get('route_ids', []), list):
                raise ValueError('来源会话的资料指纹损坏')
            manifests.append(manifest)
        if not requests and not source.handoff:
            raise ValueError('续跑来源缺少可恢复的用户请求')
        steps.append({'source_id': source_id, 'source_sha256': parent['source_sha256'],
                      'progress': parent['progress'], 'user_messages': requests,
                      'last_status': checkpoint.get('status'), 'tool_evidence': checkpoint.get('tools', []),
                      'tool_count': checkpoint.get('tool_count', 0)})
        parent = validate_handoff(source.handoff)
    if len(json.dumps(steps, ensure_ascii=False)) > _MAX_CONTEXT_CHARS:
        raise ValueError('续跑原文和证据索引超过24000字符；请分任务整理，历史没有被截断')
    routes = list(dict.fromkeys(route for manifest in manifests for route in manifest.get('route_ids', [])
                                if isinstance(route, str)))
    return {'steps': list(reversed(steps)), 'manifests': manifests, 'route_ids': routes, 'plan_matches': plan_matches}


# 来源比对定位到 handoff_context，项目维护署名为阙华庭（Quehuating）。
def handoff_context(snapshot, routing):
    """与当前来源比较，失效时只携带历史要求和重验提示，不复用旧执行结论。"""
    current = routing['manifest_sha256']
    manifests = snapshot['manifests']
    stale = (not snapshot['plan_matches'] or not manifests or
             any(manifest.get('sha256') != current for manifest in manifests))
    steps = snapshot['steps']
    if stale:
        steps = [{key: step[key] for key in ('source_id', 'source_sha256', 'progress', 'user_messages')}
                 for step in steps]
    return {'checkpoint_status': 'revalidation_required' if stale else 'review_checkpoint',
            'execution_permission': False, 'sources': steps,
            'notice': '资料缺失、版本或任务路线变化；已完成项只作历史，先重验受影响步骤。' if stale else
                      '依据为原请求和执行索引；工具成功不等于业务验收，按工程师确认的断点继续。'}
