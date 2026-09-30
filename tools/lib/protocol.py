"""校验用户决策和新任务接入条件；不能验证Agent理解或人工身份真实性。"""

# 项目维护与来源识别由Ethan Quay（Ethan Quay）登记。
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# 本次历史盘点变更为AI协作草稿，责任工程师待确认。
# 文件位置 tools/lib/protocol.py
import hashlib
import json
import re
from pathlib import Path
from paths import FIRMWARE, GOVERNANCE, SCOPES, ROOT
from evidence_manifest import check_dependencies as _check_dependencies

VERSION = '1.0.0'
DECISIONS = 'metadata/rules/研发决策.json'
CATALOG = 'docs/07_环境与接手/能力与依赖清单.json'
REQUIRED_READINGS = (
    'PUBLIC_PROTOCOL.md', 'metadata/rules/代码规范.md',
    'metadata/rules/验证与人工审核.md',
    'metadata/rules/禁止清单与格式标准.md',
    'metadata/prompts/任务执行.md',
    'docs/07_环境与接手/接手与能力分级.md',
)


def load(path):
    """只读UTF-8 JSON，异常交由调用者报告。"""
    return json.loads(path.read_text(encoding='utf-8'))


def digest(path):
    """计算文件SHA-256用于版本绑定，不声明语义正确。"""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inside(root, value):
    """解析已有项目内证据文件，拒绝越界、空值和绝对路径。"""
    if not isinstance(value, str) or not value or Path(value).is_absolute():
        raise ValueError('证据路径必须是项目内相对路径')
    path = (root / value).resolve()
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        raise ValueError('证据缺失或越界: ' + value)
    return path


def check_protocol(root=ROOT):
    """检查20项选择、必读资料和依赖清单；不调用网络或安装依赖。"""
    errors = []
    for name in (*REQUIRED_READINGS, 'skills/public-rda/SKILL.md'):
        if not (root / name).is_file():
            errors.append('缺少强制入口: ' + name)
    try:
        data = load(root / DECISIONS)
        rows = data['决策']
        if data.get('协议版本') != VERSION or len(rows) != 20:
            raise ValueError('协议版本或20项决策不完整')
        for i, row in enumerate(rows, 1):
            if row.get('编号') != f'DEC-{i:02}' or row.get('选择') != ('B' if i == 18 else 'A') or not row.get('决定'):
                raise ValueError('用户决策缺失或偏移')
        if rows[17]['决定'] != '只交调查和方案，暂不接入正式代码':
            raise ValueError('DEC-18验证缺口门禁被改变')
        catalog = load(root / CATALOG)
        if catalog.get('版本') != VERSION or not isinstance(catalog.get('预批准外部安装'), list):
            raise ValueError('依赖清单版本或安装范围无效')
        if not isinstance(catalog.get('清单'), list) or not catalog['清单']:
            raise ValueError('依赖清单为空')
        seen = set()
        for row in catalog['清单']:
            if not isinstance(row, dict) or not row.get('编号') or row['编号'] in seen:
                raise ValueError('依赖编号缺失或重复')
            seen.add(row['编号'])
            if row.get('等级') not in ('必需', '按任务必需', '可选'):
                raise ValueError('依赖等级无效')
            if not all(row.get(k) for k in ('来源', '版本', '触发', '替代', '权限', '安装提醒')):
                raise ValueError('依赖缺少来源/版本/触发/替代/权限/安装提醒')
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        errors.append(str(exc))
    return errors



def check_task_base(data, root=ROOT):
    """校验所有任务的基础字段、车型证据和人工决定；只读且不代填批准。"""
    errors = []
    try:
        if not isinstance(data, dict):
            raise ValueError('任务顶层必须为对象')
        for name in ('编号', '目标', '基线'):
            if not isinstance(data.get(name), str) or not data[name].strip():
                raise ValueError('任务缺少' + name)
        if not isinstance(data.get('目标车型'), list) or not data['目标车型'] or not all(isinstance(v, str) and v.strip() for v in data['目标车型']):
            raise ValueError('任务缺少目标车型数组')
        diff = inside(root, data.get('差异文件'))
        matrix = data.get('车型矩阵')
        if not isinstance(matrix, list) or not matrix:
            raise ValueError('缺少车型矩阵')
        for row in matrix:
            if not isinstance(row, dict) or not isinstance(row.get('车型'), str) or not row['车型'].strip() or row.get('状态') not in ('通过', '失败', '未执行', '不适用'):
                raise ValueError('车型矩阵无效')
            if row['状态'] == '未执行' and not row.get('原因'):
                raise ValueError('未执行缺少原因')
            if row['状态'] == '通过':
                inside(root, row.get('证据文件'))
        approval = data.get('人工审核')
        if not isinstance(approval, dict) or approval.get('状态') not in ('待人工审核', '通过', '附条件通过', '退回', '拒绝', '已撤销'):
            raise ValueError('人工审核状态无效')
        if approval['状态'] != '待人工审核':
            if not all(isinstance(approval.get(k), str) and approval[k].strip() for k in ('审核人', '日期', '依据', '范围', '差异sha256')):
                raise ValueError('人工决定缺少审核人/日期/依据/范围/差异绑定')
            if approval['差异sha256'] != digest(diff):
                raise ValueError('人工审核与差异不匹配')
    except (OSError, UnicodeError, ValueError, KeyError, TypeError, AttributeError) as exc:
        errors.append(str(exc))
    return errors


def check_dependencies(data, root=ROOT):
    """按项目能力清单核对任务依赖，返回是否存在不可用能力。"""
    return _check_dependencies(data, root)


def check_validation(data, root=ROOT):
    """检查登记的验证结果及文件证据；失败或缺测不能正式接入或声明可审核。"""
    rows = data.get('验证')
    if not isinstance(rows, list):
        raise ValueError('验证必须为数组')
    ready = data['正式代码接入'] or data['实施状态'] == '可审核'
    passed = False
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get('命令'), str) or not row['命令'].strip() or row.get('结果') not in ('通过', '失败', '未执行', '不适用'):
            raise ValueError('验证缺少命令或有效结果')
        if row['结果'] in ('通过', '失败'):
            inside(root, row.get('证据文件'))
        elif not row.get('原因'):
            raise ValueError('未执行或不适用验证缺少原因')
        passed |= row['结果'] == '通过'
        if ready and row['结果'] in ('失败', '未执行'):
            raise ValueError('验证失败或未执行，不能正式接入或声明可审核')
    if ready and not passed:
        raise ValueError('正式接入或可审核缺少通过的实际验证')
    if ready and any(row['状态'] in ('失败', '未执行') for row in data['车型矩阵']):
        raise ValueError('车型矩阵失败或未执行，不能正式接入或声明可审核')


def check_task(data, root=ROOT, *, expected_readings=None, public_archived_gaps=None):
    """统一校验任务字段；expected_readings仅供受信历史快照回看使用。"""
    errors = check_task_base(data, root)
    if errors:
        return errors
    try:
        if type(data.get('记录版本')) is not int or data['记录版本'] != 2 or data.get('协议版本') != VERSION:
            raise ValueError('新任务必须使用记录版本2及当前协议')
        if data.get('实施状态') not in ('调查', '方案', '实施', '可审核'):
            raise ValueError('实施状态无效')
        if type(data.get('正式代码接入')) is not bool or type(data.get('关键变更')) is not bool:
            raise ValueError('正式接入及关键变更必须为布尔值')
        missing_models = set(data['目标车型']) - {row['车型'] for row in data['车型矩阵']}
        if missing_models:
            raise ValueError('车型矩阵缺少目标车型: ' + ', '.join(sorted(missing_models)))
        implementing = data['正式代码接入'] or data['实施状态'] in ('实施', '可审核')
        conditions = data.get('必要验证条件')
        if not isinstance(conditions, list) or not conditions:
            raise ValueError('缺少必要验证条件，不能用空数组绕过')
        for row in conditions:
            if not isinstance(row, dict) or not row.get('名称') or row.get('状态') not in ('具备', '缺失', '不适用') or not row.get('依据'):
                raise ValueError('验证条件缺少状态或依据')
        if any(row['状态'] == '缺失' for row in conditions) and implementing:
            raise ValueError('DEC-18: 缺必要验证条件时只交调查和方案，不接入正式代码')
        report = load(inside(root, data.get('启动报告')))
        if report.get('协议版本') != VERSION or not report.get('Agent') or not report.get('模型'):
            raise ValueError('启动身份/协议版本缺失')
        if report.get('任务') not in (data['编号'], data['目标']):
            raise ValueError('启动报告与任务不匹配')
        scope = data.get('检查范围', FIRMWARE)
        if scope not in SCOPES or report.get('检查范围', FIRMWARE) != scope:
            raise ValueError('任务检查范围与启动报告不匹配')
        if scope == GOVERNANCE and (data['正式代码接入'] or data.get('Studio会话授权') or
                                    any(row['状态'] != '不适用' for row in data['车型矩阵'])):
            raise ValueError('独立治理范围禁止正式代码接入、Studio写入授权或车型验证结论')
        if not isinstance(report.get('结构错误'), list):
            raise ValueError('启动报告缺少结构错误数组')
        bindings = report.get('必读文件sha256', {})
        confirmations = data.get('读取确认', {})
        for name in REQUIRED_READINGS:
            expected = digest(root / name) if expected_readings is None else expected_readings[name]
            if bindings.get(name) != expected or confirmations.get(name) != expected:
                raise ValueError('启动或读取确认已过期: ' + name)
        if not isinstance(data.get('任务约束'), list) or not data['任务约束'] or not all(isinstance(v, str) and v.strip() for v in data['任务约束']):
            raise ValueError('必须明确任务约束')
        if not isinstance(data.get('能力缺口'), list):
            raise ValueError('能力缺口必须为数组')
        unavailable = check_dependencies(data, root)
        probes = report.get('基础探测', {})
        usable = all(probes.get(k, {}).get('通过') is True for k in ('git', '临时读写', 'Python解析'))
        git = probes.get('git', {})
        if git.get('通过') is True:
            head = git.get('HEAD')
            if not isinstance(head, str) or not re.fullmatch(r'[0-9a-fA-F]{40,64}', head) or head[:7] not in data['基线']:
                raise ValueError('启动Git基线缺失、畸形或与任务不匹配')
        # 历史盘点也须核对后续验证与审查证据。当前探测、依赖和结构错误始终阻断。
        if implementing and (unavailable or not usable or report['结构错误']):
            raise ValueError('启动结构/必要能力缺口尚未解决，只能调查或方案')
        check_validation(data, root)
        diff_hash = digest(inside(root, data['差异文件']))
        if data['关键变更'] and data['正式代码接入']:
            design = data.get('设计审核', {})
            if design.get('状态') != '通过' or not design.get('人工依据') or design.get('差异sha256') != diff_hash:
                raise ValueError('关键变更缺少绑定当前差异的人工设计审核')
            inside(root, design.get('证据文件'))
        if data['关键变更'] and data['实施状态'] == '可审核':
            review = data.get('独立审查', {})
            if review.get('状态') != '已完成' or review.get('差异sha256') != diff_hash:
                raise ValueError('关键变更尚未完成绑定当前差异的独立Agent审查')
            inside(root, review.get('证据文件'))
        if implementing and data['能力缺口']:
            if (public_archived_gaps is None or expected_readings is None or scope != GOVERNANCE
                    or data['实施状态'] != '实施' or data['正式代码接入'] or
                    data['人工审核']['状态'] != '待人工审核' or
                    not all(isinstance(public_gap, str) and public_gap.strip() for public_gap in data['能力缺口'])):
                raise ValueError('启动结构/必要能力缺口尚未解决，只能调查或方案')
            public_archived_gaps.extend(data['能力缺口'])
    except (OSError, UnicodeError, ValueError, KeyError, TypeError, AttributeError) as exc:
        errors.append(str(exc))
    return errors
