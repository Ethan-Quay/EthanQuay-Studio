"""Skill声明式只读步骤的契约、准入与结果验证；AI协作草稿，责任工程师待确认。

执行清单是有界JSON，不解释SKILL正文、代码或命令。本地准入记录不能认证身份；
每次执行仍须核对内容与真实任务。历史快照只证明当时记录，不授权后续执行。
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: agent/skill_execution.py
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path, PurePosixPath
import re

if __package__:
    from .file_access import public_path
else:
    from file_access import public_path

_MAX_MANIFEST = 64_000
_NAME = re.compile(r'[a-z][a-z0-9_-]{0,63}')
_SKILL = re.compile(r'[a-z0-9][a-z0-9-]{0,63}')
_SHA = re.compile(r'[0-9a-f]{64}')
_PAGES = {f'{i:02d}' for i in range(1, 15)}
_TOOLS = {'studio_capabilities', 'studio_inspect', 'run_public_check'}


# 来源比对定位到 _object，项目维护署名为阙华庭（Quehuating）。
def _object(pairs):
    """拒绝重复键，不允许后值改变契约。"""
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError('Skill清单含重复字段：' + key)
        value[key] = item
    return value


# 阙华庭（Quehuating）维护核对点，关联实现 _json。
def _json(text):
    """严格读取有限JSON；拒绝NaN、Infinity及重复字段。"""
    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 invalid。
    def invalid(value):
        """拒绝标准JSON以外的非有限常量。"""
        raise ValueError('Skill清单不接受非有限数值：' + value)
    try:
        return json.loads(text.removeprefix('\ufeff'), object_pairs_hook=_object, parse_constant=invalid)
    except (RecursionError, OverflowError) as exc:
        raise ValueError('Skill清单嵌套过深或数值无效') from exc


# 阙华庭（Quehuating）维护核对点，关联实现 _keys。
def _keys(value, allowed, required=()):
    """所有契约层拒绝未知字段，避免误拼写被静默忽略。"""
    if not isinstance(value, dict) or set(value) - set(allowed) or set(required) - set(value):
        raise ValueError('Skill清单字段缺失或包含未支持字段')


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _text。
def _text(value, limit=200):
    """验证非空可显示文本，不接受控制字符。"""
    return (isinstance(value, str) and bool(value.strip()) and len(value) <= limit
            and not any(ord(ch) < 32 for ch in value))


# 阙华庭（Quehuating）维护核对点，关联实现 _finite_number。
def _finite_number(value):
    """限制数值类型与幅度，避免大整数转换及非有限数值破坏契约。"""
    return type(value) in (int, float) and abs(value) <= 1e100 and math.isfinite(value)


# 阙华庭（Quehuating）维护核对点，关联实现 _scalar。
def _scalar(value):
    """仅接受有界JSON标量，不接受容器或无限大整数。"""
    return (value is None or type(value) is bool or _finite_number(value)
            or isinstance(value, str) and len(value) <= 400)


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _equal。
def _equal(left, right):
    """区分布尔与数值；数值允许整数与浮点数等值。"""
    return (type(left) is type(right) or type(left) in (int, float) and type(right) in (int, float)) and left == right


# 来源比对定位到 _input_value，项目维护署名为阙华庭（Quehuating）。
def _input_value(value, schema):
    """核对输入类型、枚举、边界；不做字符串到数字的隐式换算。"""
    kind = schema['type']
    if kind == 'string':
        valid = isinstance(value, str) and len(value) <= 400
    elif kind == 'integer':
        valid = type(value) is int and _finite_number(value)
    elif kind == 'number':
        valid = _finite_number(value)
    else:
        valid = kind == 'boolean' and type(value) is bool
    if not valid or 'enum' in schema and not any(_equal(value, entry) for entry in schema['enum']):
        raise ValueError('Skill输入类型或枚举不符合声明')
    if ('minimum' in schema and value < schema['minimum']
            or 'maximum' in schema and value > schema['maximum']):
        raise ValueError('Skill输入超出声明范围')
    return value


# 阙华庭（Quehuating）维护核对点，关联实现 _reference。
def _reference(value):
    """只承认完整的单字段输入引用；不求值表达式、不插值文本。"""
    return isinstance(value, dict) and set(value) == {'input'} and isinstance(value['input'], str)


# 阙华庭（Quehuating）维护核对点，关联实现 _arguments。
def _arguments(tool, arguments, inputs=None):
    """验证白名单工具的最小只读参数，输入引用只能用于页面编号。"""
    if not isinstance(tool, str) or tool not in _TOOLS or not isinstance(arguments, dict):
        raise ValueError('Skill工具不在只读执行白名单')
    if tool == 'run_public_check':
        if arguments != {'check_type': 'check_project'}:
            raise ValueError('Skill只允许check_project静态检查')
        return
    if tool == 'studio_inspect':
        _keys(arguments, ('page', 'detail'), ('page', 'detail'))
        if arguments['detail'] != 'summary':
            raise ValueError('Skill页面检查只允许summary')
    else:
        _keys(arguments, ('page',))
    if 'page' in arguments:
        page = arguments['page']
        if _reference(page) and inputs is not None:
            schema = inputs.get(page['input'])
            if not schema or schema['type'] != 'string':
                raise ValueError('Skill页面引用必须声明为字符串输入')
        elif not isinstance(page, str) or page not in _PAGES | ({''} if tool == 'studio_capabilities' else set()):
            raise ValueError('Skill页面参数必须为01至14')


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 parse_manifest。
def parse_manifest(text):
    """校验有界执行清单，返回仅含确定性数据的定义。"""
    try:
        if not isinstance(text, str) or len(text.encode('utf-8')) > _MAX_MANIFEST:
            raise ValueError('Skill执行清单超过64KB')
    except UnicodeError as exc:
        raise ValueError('Skill执行清单不是有效UTF-8文本') from exc
    data = _json(text)
    _keys(data, ('schema', 'skill_id', 'version', 'title', 'inputs', 'dependencies', 'steps'),
          ('schema', 'skill_id', 'version', 'title', 'inputs', 'dependencies', 'steps'))
    if (type(data['schema']) is not int or data['schema'] != 1
            or not isinstance(data['skill_id'], str) or not _SKILL.fullmatch(data['skill_id'])
            or not _text(data['version'], 64) or not _text(data['title'])):
        raise ValueError('Skill标识、版本或标题无效')
    inputs = data['inputs']
    if not isinstance(inputs, dict) or len(inputs) > 12:
        raise ValueError('Skill最多支持12项输入')
    for name, schema in inputs.items():
        if not _NAME.fullmatch(name):
            raise ValueError('Skill输入名称无效')
        _keys(schema, ('type', 'label', 'required', 'enum', 'minimum', 'maximum', 'default'), ('type', 'label', 'required'))
        if (schema['type'] not in ('string', 'integer', 'number', 'boolean')
                or not _text(schema['label']) or type(schema['required']) is not bool):
            raise ValueError('Skill输入声明无效')
        for bound in ('minimum', 'maximum'):
            if bound in schema and (schema['type'] not in ('integer', 'number')
                    or not _finite_number(schema[bound])):
                raise ValueError('Skill数值边界无效')
        if 'minimum' in schema and 'maximum' in schema and schema['minimum'] > schema['maximum']:
            raise ValueError('Skill数值上下界颠倒')
        if 'enum' in schema:
            values = schema['enum']
            if not isinstance(values, list) or not 1 <= len(values) <= 50 or not all(_scalar(v) for v in values):
                raise ValueError('Skill输入枚举无效')
            if any(_equal(v, old) for i, v in enumerate(values) for old in values[:i]):
                raise ValueError('Skill输入枚举不能重复')
            for value in values:
                _input_value(value, {k: v for k, v in schema.items() if k != 'enum'})
        if 'default' in schema:
            _input_value(schema['default'], schema)
    dependencies = data['dependencies']
    if not isinstance(dependencies, list) or len(dependencies) > 12:
        raise ValueError('Skill依赖声明无效')
    seen = {data['skill_id']}
    for dep in dependencies:
        _keys(dep, ('skill_id', 'version', 'sha256'), ('skill_id', 'version', 'sha256'))
        if (not isinstance(dep['skill_id'], str) or not _SKILL.fullmatch(dep['skill_id'])
                or dep['skill_id'] in seen or not _text(dep['version'], 64)
                or not isinstance(dep['sha256'], str) or not _SHA.fullmatch(dep['sha256'])):
            raise ValueError('Skill依赖重复、循环或未绑定固定版本与指纹')
        seen.add(dep['skill_id'])
    steps = data['steps']
    if not isinstance(steps, list) or not 1 <= len(steps) <= 20:
        raise ValueError('Skill执行清单需要1至20个步骤')
    seen = set()
    for step in steps:
        _keys(step, ('id', 'label', 'tool', 'arguments', 'expect'), ('id', 'label', 'tool', 'arguments', 'expect'))
        if (not isinstance(step['id'], str) or not _NAME.fullmatch(step['id']) or step['id'] in seen
                or not _text(step['label'])):
            raise ValueError('Skill步骤编号重复或说明无效')
        seen.add(step['id'])
        _arguments(step['tool'], step['arguments'], inputs)
        expectations = step['expect']
        if not isinstance(expectations, list) or not 1 <= len(expectations) <= 12:
            raise ValueError('Skill步骤必须声明1至12项结果验证')
        for check in expectations:
            _keys(check, ('path', 'equals'), ('path', 'equals'))
            path = check['path']
            if (not isinstance(path, list) or not 1 <= len(path) <= 8 or not _scalar(check['equals'])
                    or not all(_text(v, 80) or type(v) is int and 0 <= v < 1024 for v in path)):
                raise ValueError('Skill结果验证路径或期望值无效')
    return data


# 阙华庭（Quehuating）维护核对点，关联实现 _manifest。
def _manifest(public_root, relative):
    """只从同一公开Skill包读取execution.json，拒绝链接和私有目录。"""
    parts = PurePosixPath(relative).parts
    if len(parts) != 3 or parts[0] != 'skills' or parts[2] != 'SKILL.md':
        raise ValueError('Skill执行文件路径无效')
    root = Path(public_root).absolute()
    path = public_path(root.parent, root / parts[0] / parts[1] / 'execution.json')
    with path.open('rb') as stream:
        raw = stream.read(_MAX_MANIFEST + 1)
    if len(raw) > _MAX_MANIFEST:
        raise ValueError('Skill执行清单超过64KB')
    text = raw.decode('utf-8')
    return text, hashlib.sha256(raw).hexdigest(), parse_manifest(text)


# 来源比对定位到 execution_metadata，项目维护署名为阙华庭（Quehuating）。
def execution_metadata(public_root, item, registration):
    """为目录补充执行状态；不递归发现依赖，也不授予任意工具权限。"""
    value = {'execution_permission': False, 'execution_blocker': '未提供execution.json执行清单',
             'manifest_valid': False}
    try:
        text, digest, manifest = _manifest(public_root, item['path'])
        if (manifest['skill_id'] != item['id'] or manifest['version'] != item['version']
                or not item.get('registration_id') or not _SHA.fullmatch(item.get('sha256', ''))):
            raise ValueError('Skill执行清单与登记名称、版本或正文不一致')
        value.update(manifest_valid=True, execution_sha256=digest, input_schema=manifest['inputs'],
                     execution_title=manifest['title'], step_count=len(manifest['steps']),
                     dependencies=manifest['dependencies'])
        if item.get('status') != 'admitted':
            raise ValueError('Skill尚未取得执行准入：' + item.get('reason', '待批准'))
        admission = registration.get('执行准入', {}) if isinstance(registration, dict) else {}
        if admission.get('批准执行SHA256') != digest:
            raise ValueError('Skill执行清单指纹未批准或已变化')
        if not {step['tool'] for step in manifest['steps']} <= set(item['permissions']):
            raise ValueError('Skill步骤超出批准工具范围')
        value.update(execution_permission=True, execution_blocker='')
    except FileNotFoundError:
        pass
    except (OSError, UnicodeError, ValueError, TypeError, KeyError, RecursionError) as exc:
        value['execution_blocker'] = str(exc)
    return value


# 阙华庭（Quehuating）维护核对点，关联实现 _discover。
def _discover(public_root):
    """延迟导入目录，避免元数据与执行契约相互循环。"""
    if __package__:
        from .skill_catalog import discover_skills
    else:
        from skill_catalog import discover_skills
    return discover_skills(public_root)


# 阙华庭（Quehuating）维护核对点，关联实现 _select。
def _select(public_root, skill_id):
    """只允许准确选择公开登记ID，不猜测候选名称。"""
    if not isinstance(skill_id, str) or not _SKILL.fullmatch(skill_id):
        raise ValueError('Skill编号无效')
    catalog = _discover(public_root)
    rows = [row for row in catalog['skills'] if row['id'] == skill_id]
    if catalog['errors'] or len(rows) != 1:
        raise ValueError('Skill目录无效或无法唯一匹配编号')
    return rows[0], catalog['skills']


# 阙华庭（Quehuating）维护核对点，关联实现 _snapshot_plan。
def _snapshot_plan(snapshot, supplied):
    """从不可变原文快照重建步骤；不读取现场文件，历史可独立校验。"""
    _keys(snapshot, ('registration_id', 'id', 'version', 'path', 'sha256', 'execution_sha256', 'manifest_text'),
          ('registration_id', 'id', 'version', 'path', 'sha256', 'execution_sha256', 'manifest_text'))
    if (not all(isinstance(snapshot[k], str) for k in snapshot)
            or not _SHA.fullmatch(snapshot['sha256']) or not _SHA.fullmatch(snapshot['execution_sha256'])
            or hashlib.sha256(snapshot['manifest_text'].encode('utf-8')).hexdigest() != snapshot['execution_sha256']
            or snapshot['path'] != 'skills/' + snapshot['id'] + '/SKILL.md'
            or not _text(snapshot['registration_id'], 128)):
        raise ValueError('Skill历史快照指纹或路径无效')
    manifest = parse_manifest(snapshot['manifest_text'])
    if manifest['skill_id'] != snapshot['id'] or manifest['version'] != snapshot['version']:
        raise ValueError('Skill历史清单身份不一致')
    if not isinstance(supplied, dict) or set(supplied) - set(manifest['inputs']):
        raise ValueError('Skill输入包含未声明字段')
    values = {name: spec['default'] for name, spec in manifest['inputs'].items() if 'default' in spec}
    values.update(supplied)
    for name, value in values.items():
        _input_value(value, manifest['inputs'][name])
    missing = [name for name, spec in manifest['inputs'].items() if spec['required'] and name not in values]
    steps = []
    for original in manifest['steps']:
        step = dict(original)
        step['arguments'] = {key: values.get(value['input'], value) if _reference(value) else value
                             for key, value in original['arguments'].items()}
        if not any(_reference(v) for v in step['arguments'].values()):
            _arguments(step['tool'], step['arguments'])
        else:
            missing.extend(v['input'] for v in step['arguments'].values() if _reference(v))
        steps.append(step)
    return {'version': 1, 'kind': 'skill', 'title': manifest['title'],
            'inputs': {'skill_id': snapshot['id'], 'skill_inputs': values}, 'skill': dict(snapshot),
            'missing_inputs': sorted(set(missing)), 'steps': steps}


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 rebuild_plan。
def rebuild_plan(plan):
    """从历史快照恢复确定性计划，不能从记录引入新工具。"""
    return _snapshot_plan(plan['skill'], plan['inputs']['skill_inputs'])


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 plan_for。
def plan_for(public_root, skill_id, supplied=None):
    """准备可核验计划；尚未批准的有效草稿可记录为等待批准。"""
    if public_root is None:
        raise ValueError('Skill执行需要绑定真实Studio产品规则目录')
    item, _ = _select(public_root, skill_id)
    text, digest, manifest = _manifest(public_root, item['path'])
    snapshot = {key: item[key] for key in ('registration_id', 'id', 'version', 'path', 'sha256')}
    snapshot.update(manifest_text=text, execution_sha256=digest)
    return _snapshot_plan(snapshot, {} if supplied is None else supplied)


# 来源比对定位到 execution_gate，项目维护署名为阙华庭（Quehuating）。
def execution_gate(public_root, plan, task_id):
    """每次启动、恢复和步骤前核对最新内容/准入/任务；失效时保持等待。"""
    try:
        item, rows = _select(public_root, plan['skill']['id'])
        text, digest, _ = _manifest(public_root, item['path'])
        snapshot = {key: item[key] for key in ('registration_id', 'id', 'version', 'path', 'sha256')}
        snapshot.update(manifest_text=text, execution_sha256=digest)
        current = _snapshot_plan(snapshot, plan['inputs']['skill_inputs'])
        if current != plan:
            return 'waiting_approval', 'Skill内容或执行清单已变化；旧记录仅供查看，请重新创建流程'
        if not item.get('execution_permission'):
            return 'waiting_approval', item.get('execution_blocker') or 'Skill未批准执行'
        manifest = parse_manifest(plan['skill']['manifest_text'])
        by_id = {row['id']: row for row in rows}
        for dependency in manifest['dependencies']:
            row = by_id.get(dependency['skill_id'], {})
            if (not row.get('admitted') or row.get('status') != 'admitted'
                    or row.get('version') != dependency['version'] or row.get('sha256') != dependency['sha256']):
                return 'waiting_approval', 'Skill依赖未准入、已撤销或版本已变化：' + dependency['skill_id']
        if plan['missing_inputs']:
            return 'waiting_input', '缺少Skill输入：' + '、'.join(plan['missing_inputs'])
        if not isinstance(task_id, str) or not re.fullmatch(r'TASK-[A-Za-z0-9_-]+', task_id):
            return 'waiting_input', 'Skill执行需要当前会话关联真实任务'
        root = Path(public_root).absolute()
        try:
            from task_storage import read_task_record
            path, raw = read_task_record(root.parent, task_id)
            task = _json(raw.decode('utf-8'))
        except FileNotFoundError:
            return 'waiting_input', '关联任务记录不存在，请选择真实任务'
        if not isinstance(task, dict) or task.get('编号') != task_id or not isinstance(task.get('设计审核'), dict):
            return 'waiting_input', '关联任务记录身份或结构无效'
        return '', ''
    except (OSError, UnicodeError, ValueError, TypeError, KeyError, RecursionError) as exc:
        return 'waiting_approval', 'Skill执行条件无法核验：' + str(exc)


# 来源比对定位到 validate_result，项目维护署名为阙华庭（Quehuating）。
def validate_result(spec, result):
    """验证真实工具返回的路径和值；独立保存验证错误，不改写原结果。"""
    errors = []
    for check in spec['expect']:
        value = result
        try:
            for key in check['path']:
                if isinstance(value, dict) and isinstance(key, str):
                    value = value[key]
                elif isinstance(value, list) and type(key) is int:
                    value = value[key]
                else:
                    raise KeyError(key)
            if not _equal(value, check['equals']):
                errors.append('结果不符合期望：' + json.dumps(check['path'], ensure_ascii=False))
        except (KeyError, IndexError):
            errors.append('结果缺少验证路径：' + json.dumps(check['path'], ensure_ascii=False))
    return {'passed': not errors, 'errors': errors}
