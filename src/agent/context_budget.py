"""本地上下文预算与证据按需读取；保留用户要求、任务规则和工具配对。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: agent/context_budget.py
from __future__ import annotations

import copy
import hashlib
import json
import math


# 当前完整项目规则及工具定义约需2.5万输入token；为图片和工具结果预留空间。
DEFAULT_INPUT_BUDGET = 48000
EVIDENCE_SCHEMA = {
    'type': 'function',
    'function': {
        'name': 'read_tool_evidence',
        'description': '读取本会话已压缩工具结果原文。使用结果中的reference，按字符offset/limit分页。不能读取其他会话或任意文件。',
        'parameters': {'type': 'object', 'properties': {
            'reference': {'type': 'string'}, 'offset': {'type': 'integer', 'minimum': 0},
            'limit': {'type': 'integer', 'minimum': 1, 'maximum': 4000}},
            'required': ['reference'], 'additionalProperties': False},
    },
}


class ContextLimitError(ValueError):
    """关键内容无法在预算内完整发送时，关闭请求并保留本地历史。"""


# 阙华庭（Quehuating）维护核对点，关联实现 validate_budget。
def validate_budget(value):
    """校验工程师设置的估算输入预算，范围不代表服务端模型上限。"""
    if type(value) is not int or not 4096 <= value <= 1000000:
        raise ValueError('估算输入预算必须为4096至1000000的整数')
    return value


# 来源比对定位到 _text，项目维护署名为阙华庭（Quehuating）。
def _text(value):
    """按稳定JSON格式获得指纹和估算输入，字符串保留原文。"""
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True)


# 阙华庭（Quehuating）维护核对点，关联实现 _estimate。
def _estimate(messages, tools):
    """按UTF-8字节估算文本token，单图预留4096；实际计量以服务端为准。"""
    image_count = 0
    items = []
    for message in messages:
        item = dict(message)
        content = item.get('content')
        if isinstance(content, list):
            parts = []
            for part in content:
                if isinstance(part, dict) and part.get('type') == 'image_url':
                    image_count += 1
                    parts.append({'type': 'image_url', 'image_url': '[image]'})
                else:
                    parts.append(part)
            item['content'] = parts
        items.append(item)
    size = len(_text({'messages': items, 'tools': tools or []}).encode('utf-8'))
    return math.ceil(size / 3) + 16 * len(messages) + image_count * 4096, image_count


class ContextAssembler:
    """每次模型请求使用独立的证据索引；仅压缩已返回工具结果，原会话不修改。"""

    # 阙华庭（Quehuating）维护核对点，关联实现 __init__。
    def __init__(self, budget=DEFAULT_INPUT_BUDGET):
        """保存显式预算和当前请求可读取的证据引用。"""
        self.budget = validate_budget(budget)
        self.sources = {}
        self.report = {}

    # 来源比对定位到 read，项目维护署名为阙华庭（Quehuating）。
    def read(self, reference, offset=0, limit=2000):
        """按字符返回本会话索引中已授权证据，拒绝伪造引用及无效分页。"""
        if not isinstance(reference, str) or reference not in self.sources:
            return {'success': False, 'error': '引用不存在于当前会话已压缩的工具证据中'}
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 4000:
            return {'success': False, 'error': '分页须使用非负offset及1至4000的limit'}
        text = self.sources[reference]
        return {'success': True, 'reference': reference, 'offset': offset, 'total_characters': len(text),
                'content': text[offset:offset + limit],
                'next_offset': offset + limit if offset + limit < len(text) else None}

    # 来源比对定位到 assemble，项目维护署名为阙华庭（Quehuating）。
    def assemble(self, messages, tools=None):
        """在预算内组装完整关键上下文，工具明细可恢复；放不下时明确失败。"""
        # 只接受wire字段，持久化元数据不会重复发给模型。
        fields = ('role', 'content', 'tool_calls', 'tool_call_id', 'name')
        output = [{k: copy.deepcopy(v) for k, v in m.items() if k in fields} for m in messages]
        original, _ = _estimate(output, tools)
        seen_images, duplicates = {}, 0
        for index, message in enumerate(output):
            if not isinstance(message.get('content'), list):
                continue
            for part_index, part in enumerate(message['content']):
                if not isinstance(part, dict) or part.get('type') != 'image_url':
                    continue
                digest = hashlib.sha256(_text(part.get('image_url')).encode('utf-8')).hexdigest()
                if digest in seen_images:
                    message['content'][part_index] = {'type': 'text', 'text':
                        f'[图片与本次上下文消息{seen_images[digest]}中的图片完全相同，SHA256={digest}]'}
                    duplicates += 1
                else:
                    seen_images[digest] = index

        candidates = []
        for index, message in enumerate(output):
            if message.get('role') != 'tool':
                continue
            text = _text(message.get('content', ''))
            digest = hashlib.sha256(text.encode('utf-8')).hexdigest()
            reference = f'tool-{index}-{digest[:24]}'
            self.sources[reference] = text
            if len(text) < 1600:
                continue
            candidates.append((index, text, reference, digest))

        compacted = []
        current, images = _estimate(output, tools)
        # 优先压缩旧结果，最近一轮仅在仍超额时按同一可恢复规则处理。
        for index, text, reference, digest in candidates:
            if current <= self.budget:
                break
            state = {}
            try:
                value = json.loads(text)
                if isinstance(value, dict):
                    for key in ('success', 'error', 'status', 'passed', 'operation_status', 'path', 'artifact',
                                'task_id', 'job_id', 'sha256', 'backup_id', 'count', 'total'):
                        if key in value and isinstance(value[key], (str, bool, int, float, type(None))):
                            state[key] = value[key][:400] if isinstance(value[key], str) else value[key]
            except ValueError:
                pass
            summary = {'context_compacted': True, 'reference': reference, 'sha256': digest,
                       'original_characters': len(text), 'state': state, 'preview': text[:350],
                       'read_more': '调用read_tool_evidence按reference分页读取原文；预览不能代替完整证据'}
            compressed = _text(summary)
            if len(compressed.encode('utf-8')) >= len(text.encode('utf-8')):
                continue
            output[index]['content'] = compressed
            compacted.append({'reference': reference, 'message_index': index, 'sha256': digest,
                              'original_characters': len(text)})
            current, images = _estimate(output, tools)

        self.report = {'budget': self.budget, 'estimated_input_tokens': current,
                       'original_estimated_input_tokens': original, 'image_count': images,
                       'duplicate_images_replaced': duplicates, 'compacted_results': compacted,
                       'messages': len(output), 'within_budget': current <= self.budget,
                       'estimate_method': 'UTF-8字节/3及消息开销，单图预留4096；非服务端精确token计量',
                       'preserved': '全部用户/系统消息、助手文字、任务路线与工具调用配对'}
        if current > self.budget:
            raise ContextLimitError(f'关键上下文估算{current} token，超过输入预算{self.budget}；'
                                    '已保留完整历史。可调整上下文预算或整理任务路线后另开会话，禁止静默截断要求。')
        return output
