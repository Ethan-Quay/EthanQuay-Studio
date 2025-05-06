"""列出仓库内Skill元数据并保守判定准入；仅只读，不运行Skill或发放工具权限。

准入字段是本地声明，不认证操作者身份；未来执行器必须另核对绑定任务、已批准SHA和允许工具。
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: agent/skill_catalog.py
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path, PurePosixPath

if __package__:
    from .file_access import public_children, public_path
else:
    from file_access import public_children, public_path

_CATALOG = 'docs/07_环境与接手/能力与依赖清单.json'
_SKILLS_DIRECTORY = 'skills'
_MAX_SKILL_BYTES = 512_000
_NAME = re.compile(r'^[a-z0-9][a-z0-9-]{0,63}$')


# 阙华庭（Quehuating）维护核对点，关联实现 _read_bounded。
def _read_bounded(path):
    """限量读取公开文件；只读取上限加一字节，超限时明确失败。"""
    with path.open('rb') as stream:
        raw = stream.read(_MAX_SKILL_BYTES + 1)
    if len(raw) > _MAX_SKILL_BYTES:
        raise ValueError('Skill文件超过512000字节上限')
    return raw


# 来源比对定位到 _unique_json_object，项目维护署名为阙华庭（Quehuating）。
def _unique_json_object(pairs):
    """拒绝JSON重复字段，避免审批和清单内容被后项静默覆盖。"""
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Skill能力清单包含重复JSON字段：' + key)
        result[key] = value
    return result


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _source_path。
def _source_path(value):
    """接受PUBLIC相对或仓库前缀手册路径；非文件来源返回None，越界路径拒绝。"""
    if not isinstance(value, str) or not value.strip() or len(value) > 1000:
        raise ValueError('Skill来源必须为非空限长字符串')
    relative = value.removeprefix('Public Studio/').removeprefix('./')
    is_file_source = 'SKILL.md' in relative or relative.startswith('skills/')
    if not is_file_source:
        return None
    parts = relative.split('/')
    if (len(parts) != 3 or parts[0] != 'skills' or parts[2] != 'SKILL.md'
            or not _NAME.fullmatch(parts[1]) or str(PurePosixPath(relative)) != relative):
        raise ValueError('Skill来源必须为skills/<名称>/SKILL.md')
    return relative


# 来源比对定位到 _parse_frontmatter，项目维护署名为阙华庭（Quehuating）。
def _parse_frontmatter(body):
    """解析限定的Skill YAML前置区；只接受name/description/version纯文本，不执行YAML。"""
    lines = body.splitlines()
    if not lines or lines[0].strip() != '---':
        raise ValueError('Skill缺少YAML前置区')
    try:
        end = next(i for i, line in enumerate(lines[1:], 1) if line.strip() == '---')
    except StopIteration:
        raise ValueError('Skill前置区没有结束标记') from None
    fields = {}
    for line in lines[1:end]:
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        key, separator, value = line.partition(':')
        if not separator or key.strip() not in ('name', 'description', 'version'):
            raise ValueError('Skill前置区包含不支持字段')
        if key.strip() in fields:
            raise ValueError('Skill前置区包含重复字段：' + key.strip())
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        if not value or len(value) > 1000:
            raise ValueError('Skill前置字段为空或过长')
        fields[key.strip()] = value
    if not _NAME.fullmatch(fields.get('name', '')) or not fields.get('description'):
        raise ValueError('Skill名称或描述无效')
    return fields


# 阙华庭（Quehuating）维护核对点，关联实现 _read_skill。
def _read_skill(repo_root, public_root, relative):
    """通过公开路径策略读取单个限长Skill，返回UTF-8原文和SHA-256。"""
    if _source_path(relative) != relative:
        raise ValueError('Skill来源不是规范化的手册路径')
    path = public_path(repo_root, public_root / relative)
    if not path.is_relative_to(public_root) or path.name != 'SKILL.md':
        raise ValueError('Skill来源不是仓库内SKILL.md')
    if not path.is_file():
        raise FileNotFoundError('Skill文件不存在：' + relative)
    raw = _read_bounded(path)
    return raw.decode('utf-8-sig'), hashlib.sha256(raw).hexdigest()


# 来源比对定位到 _triggers，项目维护署名为阙华庭（Quehuating）。
def _triggers(value):
    """规范化能力清单中的触发短语，拒绝把任意对象转成任务规则。"""
    if isinstance(value, str):
        return [part.strip() for part in re.split(r'[，,；;、|]', value) if part.strip()]
    if isinstance(value, list) and all(isinstance(part, str) and part.strip() for part in value):
        return value
    return []


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _describe_skill。
def _describe_skill(repo_root, public_root, relative, row, catalog_error=''):
    """将公开Skill元数据与审批指纹比对；输出只供查看，不授予执行权限。"""
    item = {'path': relative, 'registration_id': row.get('编号', '') if row else '', 'id': '', 'title': relative, 'version': 'unknown', 'summary': '',
            'sha256': '', 'triggers': [], 'status': 'unavailable', 'admitted': False,
            'execution_permission': False, 'execution_blocker': '尚未核验声明式步骤清单及执行准入',
            'admission_identity_verified': False, 'permissions': [], 'reason': ''}
    try:
        body, digest = _read_skill(repo_root, public_root, relative)
        front = _parse_frontmatter(body)
        if front['name'] != PurePosixPath(relative).parent.name:
            raise ValueError('Skill名称与所在目录不一致')
        item.update(id=front['name'], title=front['name'], summary=front['description'], sha256=digest)
        if catalog_error:
            item.update(status='catalog_invalid', reason='能力清单无效：' + catalog_error)
            return item
        if row is None:
            item.update(status='unregistered', reason='未登记在Public Studio能力清单中；默认不准入')
            return item
        identifier = row.get('编号')
        if (row.get('类型') != 'Skill' or _source_path(row.get('来源')) != relative or
                not isinstance(identifier, str) or not identifier.strip()):
            item.update(status='invalid_registration', reason='能力清单ID/类型/路径与Skill前置区不匹配')
            return item
        version = row.get('版本')
        if not isinstance(version, str) or not version.strip():
            item.update(status='invalid_registration', reason='能力清单未登记固定版本')
            return item
        declared_version = front.get('version')
        if declared_version and declared_version != version:
            item.update(status='version_mismatch', reason='Skill前置区版本与能力清单版本不一致')
            item['version'] = version
            return item
        item['version'] = version
        item['triggers'] = _triggers(row.get('触发'))
        admission = row.get('执行准入')
        if row.get('等级') == '必需' and front['name'] == 'project-protocol':
            item.update(status='mandatory_policy', admitted=True,
                        reason='项目强制规范包；仅代表需阅读，不代表获得自动工具执行权')
            return item
        if not isinstance(admission, dict):
            item.update(status='candidate', reason='无显式准入记录；默认不准入')
            return item
        state = admission.get('状态')
        if state == '附条件通过':
            item.update(status='conditional', reason='附条件准入需要人工核对条件；未满足前保持关闭')
            item['conditions'] = admission.get('条件', [])
            return item
        if state != '通过':
            item.update(status='candidate', reason='准入状态为' + str(state or '缺失'))
            return item
        if admission.get('批准SHA256') != digest:
            item.update(status='stale', reason='Skill内容指纹与批准记录不匹配，准入失效')
            return item
        if not all(isinstance(admission.get(key), str) and admission[key].strip()
                   for key in ('批准人', '批准依据')):
            item.update(status='invalid_approval', reason='批准记录缺少批准人或依据')
            return item
        permissions = admission.get('允许工具')
        if not isinstance(permissions, list) or not all(isinstance(value, str) and re.fullmatch(r'[a-z][a-z0-9_]{0,63}', value)
                                                              for value in permissions) or len(set(permissions)) != len(permissions):
            item.update(status='invalid_approval', reason='准入工具范围必须为字符串数组')
            return item
        item.update(status='admitted', admitted=True, permissions=permissions,
                    reason='记录绑定当前Skill指纹；审批身份仍是本地声明，尚未认证')
    except (OSError, UnicodeError, ValueError, TypeError, KeyError) as error:
        item.update(status='unavailable', reason=str(error))
    return item


# 阙华庭（Quehuating）维护核对点，关联实现 discover_skills。
def discover_skills(public_root, task_text='', *, include_unmatched=True):
    """列出仓库Skill元数据与失效/准入缺口；全程只读、只返回元数据，不注入Skill正文。"""
    requested_root = Path(public_root).absolute()
    repo_root = requested_root.parent
    try:
        public_root = public_path(repo_root, requested_root)
    except (OSError, ValueError) as error:
        return {'schema': 1, 'skills': [], 'errors': [str(error)], 'execution_permission': False,
                'notice': 'Skill根目录不符合公开文件读取策略。'}
    errors = []
    catalog_rows = []
    by_path = {}
    references = []
    try:
        catalog_path = public_path(repo_root, public_root / _CATALOG)
        raw = _read_bounded(catalog_path)
        catalog = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=_unique_json_object)
        if (not isinstance(catalog, dict) or catalog.get('版本') != '1.0.0'
                or not isinstance(catalog.get('清单'), list)
                or not all(isinstance(row, dict) for row in catalog['清单'])):
            raise ValueError('Skill能力清单结构或版本无效')
        catalog_rows = [row for row in catalog['清单'] if row.get('类型') == 'Skill']
        identifiers = set()
        for row in catalog_rows:
            identifier = row.get('编号')
            if not isinstance(identifier, str) or not identifier.strip() or len(identifier) > 128:
                raise ValueError('Skill能力清单编号无效')
            if identifier in identifiers:
                raise ValueError('Skill能力清单存在重复编号')
            identifiers.add(identifier)
            relative = _source_path(row.get('来源'))
            if relative is None:
                references.append(row)
            elif relative in by_path:
                raise ValueError('Skill能力清单存在重复来源路径')
            else:
                by_path[relative] = row
    except (OSError, UnicodeError, ValueError, TypeError, AttributeError) as error:
        errors.append(str(error))
        catalog_rows = []
        by_path = {}
        references = []
    discovered = {}
    directory = public_root / _SKILLS_DIRECTORY
    try:
        for child in public_children(repo_root, directory):
            if not child.is_dir():
                continue
            relative = f'{_SKILLS_DIRECTORY}/{child.name}/SKILL.md'
            path = public_path(repo_root, public_root / relative)
            if path.is_file():
                discovered[relative] = by_path.get(relative)
    except (OSError, ValueError) as error:
        errors.append('无法枚举Skill目录：' + str(error))
    for relative in by_path:
        discovered.setdefault(relative, by_path[relative])
    skills = []
    task = task_text.casefold() if isinstance(task_text, str) else ''
    for relative, row in sorted(discovered.items()):
        item = _describe_skill(repo_root, public_root, relative, row, '; '.join(errors))
        if __package__:
            from .skill_execution import execution_metadata
        else:
            from skill_execution import execution_metadata
        item.update(execution_metadata(public_root, item, row))
        matched = (item['status'] == 'mandatory_policy' or include_unmatched or
                   bool(item['triggers']) and any(trigger.casefold() in task for trigger in item['triggers']))
        item['matched'] = matched
        if include_unmatched or matched or item['status'] == 'mandatory_policy':
            skills.append(item)
    for row in references:
        triggers = _triggers(row.get('触发'))
        matched = include_unmatched or any(trigger.casefold() in task for trigger in triggers)
        if not matched:
            continue
        skills.append({'path': row['来源'], 'registration_id': row['编号'], 'id': row['编号'],
                       'title': row.get('能力', row['编号']), 'version': row.get('版本', 'unknown'),
                       'summary': row.get('替代', ''), 'sha256': '', 'triggers': triggers,
                       'matched': bool(matched), 'status': 'reference_only', 'admitted': False,
                       'execution_permission': False, 'execution_blocker': '等效流程或宿主能力引用，不是可执行Skill包',
                       'admission_identity_verified': False, 'permissions': [],
                       'reason': '仅展示能力依赖引用；未读取手册文件，也不授予工具权限'})
    return {'schema': 1, 'skills': skills, 'errors': errors,
            'execution_permission': False,
            'notice': '元数据目录不执行Skill；未准入正文不会注入提示；本地批准字段不认证身份。'}


# 来源比对定位到 skill_candidate，项目维护署名为阙华庭（Quehuating）。
def skill_candidate(public_root, relative, task_text='', reason=''):
    """返回单个Skill的准入概要，路由用途始终不能传递执行许可。"""
    catalog = discover_skills(public_root, task_text, include_unmatched=True)
    item = next((row for row in catalog['skills'] if row['path'] == relative), None)
    if item is None:
        return {'path': relative, 'status': 'unavailable', 'admitted': False,
                'execution_permission': False, 'reason': 'Skill未出现在安全目录中'}
    item = dict(item)
    if reason:
        item['route_reason'] = reason
    item['execution_permission'] = False
    return item
