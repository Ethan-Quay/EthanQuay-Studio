"""Studio宿主创建随机任务，并把工程师批准的实施范围保存为可核验记录。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: agent/workspace_tasks.py
from __future__ import annotations

from contextlib import nullcontext
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import uuid

from file_access import public_path
from write_scope import WriteScope, _READINGS, _LOCK
from task_storage import (task_path as stored_task_path, task_evidence_dir,
                          task_artifact_reference)

# 阙华庭（Quehuating）维护核对点，关联实现 _json_bytes。
def _json_bytes(value):
    """生成可人工审阅的UTF-8记录。"""
    return (json.dumps(value, ensure_ascii=False, indent=2) + '\n').encode('utf-8')


# 阙华庭（Quehuating）维护核对点，关联实现 task_path。
def task_path(root, task_id):
    """限制宿主任务记录路径，拒绝模型提供的任意目标。"""
    if not re.fullmatch(r'TASK-[A-Za-z0-9_-]+', task_id or ''):
        raise ValueError('任务编号无效')
    return stored_task_path(root, task_id)


# 阙华庭（Quehuating）维护核对点，关联实现 create_task。
def create_task(root, objective, model="未提供", *, project_root=None):
    """从版本2模板排他创建调查任务，唯一编号避免覆盖已有任务。"""
    objective = objective.strip()
    if not objective or len(objective) > 6000:
        raise ValueError('请填写1至6000字的问题与期望结果')
    root = Path(root).resolve()
    public = root
    data = json.loads(public_path(root, public / 'metadata/templates/任务与审核.json').read_text(encoding='utf-8-sig'))
    public_task_id = 'TASK-' + datetime.now().strftime('%Y%m%d') + '-ADHOC-' + uuid.uuid4().hex[:12].upper()
    selected = Path(project_root).resolve() if project_root is not None else None
    report = (project_report(root, selected, public_task_id, model) if selected is not None else
              _startup_report(root, public_task_id, model, require_success=False))
    for name in _READINGS:
        public_path(root, public / name).read_text(encoding='utf-8-sig')
    public_folder = task_evidence_dir(root, public_task_id)
    public_folder.mkdir(parents=True, exist_ok=False)
    startup_ref = task_artifact_reference(root, public_task_id, public_folder / 'startup.json')
    files_ref = task_artifact_reference(root, public_task_id, public_folder / 'files.json')
    (public_folder / 'startup.json').write_bytes(_json_bytes(report))
    (public_folder / 'files.json').write_bytes(_json_bytes({'路径基准': 'repository', '文件': []}))
    data.update({'编号': public_task_id, '目标': objective, '目标车型': ['待调查确认'],
                 '车型矩阵': [{'车型': '待调查确认', '状态': '未执行', '原因': '新建调查任务，实施前确认实际范围'}],
                 '基线': report['基础探测']['git'].get('HEAD') or '本地Git基线未确认',
                 '启动报告': startup_ref, '读取确认': report['必读文件sha256'],
                 '差异文件': files_ref,
                 '依赖检查': [
                     {'编号': 'SKILL-PUBLIC', '本任务必需': True, '可用': True, '依据': '宿主完整读取必读协议与规范并执行startup'},
                     {'编号': 'MCP-FILES', '本任务必需': True, '可用': True, '依据': 'Studio内置工程文件读取与检索工具'}],
                 '实施状态': '调查', '正式代码接入': False, 'Studio随机任务': True,
                 '必要验证条件': [{'名称': '只读调查条件', '状态': '具备', '依据': 'Studio内置工程文件读取与检索工具'}],
                 '任务约束': ['先调查影响范围，实施前通过权限窗口确认文件和必要验证条件'],
                 '回退': '工程文件写入由Studio生成逐文件备份，可在恢复备份入口操作'})
    if selected is not None:
        data.update({'检查范围': 'studio-project', '工程路径': str(selected),
                     '目标车型': ['由任务范围确认'], '能力缺口': []})
    path = stored_task_path(root, public_task_id, allow_legacy=False)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('xb') as stream:
        stream.write(_json_bytes(data))
    return public_task_id


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 prepare_implementation。
def prepare_implementation(root, task_id, paths, reason, verification, model, critical=False, review_available=False, commit_context=None, *, project_root=None):
    """按真实人工申请运行接手探测并绑定文件快照，保留最终验收待审核状态。"""
    root = Path(root).resolve()
    record = task_path(root, task_id)
    previous = record.read_bytes()
    public_data = json.loads(previous)
    selected = Path(project_root).resolve() if project_root is not None else root
    project_task = public_data.get('检查范围') == 'studio-project'
    if project_task and (public_data.get('工程路径') != str(selected) or not public_data.get('Studio随机任务')):
        raise ValueError('任务所属工程不匹配，请关联当前工程的任务')
    if not project_task and selected != root:
        raise ValueError('旧任务尚未绑定当前导入工程，请新建本工程任务')
    if not project_task and public_data.get('检查范围', 'firmware') != 'firmware':
        raise ValueError('独立治理任务不能申请Studio工程实施授权')
    if public_data.get('人工审核', {}).get('状态') != '待人工审核':
        raise ValueError('该任务已有审核结论，请新建随机任务承接后续修改')
    conditions = public_data.get('必要验证条件', [])
    if not isinstance(conditions, list) or any(not isinstance(row, dict) or row.get('状态') not in ('具备', '不适用') for row in conditions):
        raise ValueError('任务已登记未具备的验证条件，请先核实更新任务条件后申请')
    if public_data.get('能力缺口'):
        raise ValueError('任务已登记能力缺口，请先核实并关闭缺口')
    if not reason.strip() or not verification.strip():
        raise ValueError('需要填写修改目的及已具备的验证条件与依据')
    critical = bool(critical or public_data.get('关键变更'))
    if critical and not review_available:
        raise ValueError('关键变更需要确认独立审查能力已具备')
    gate = WriteScope(root, task_id)
    gate.project_root = selected
    public_members = []
    for value in paths:
        target, relative = gate._target(value)
        row = {'路径': relative.as_posix(), 'sha256': hashlib.sha256(target.read_bytes() if target.exists() else b'').hexdigest()}
        if not target.exists():
            row['新建'] = True
        public_members.append(row)
    if not public_members or len({row['路径'] for row in public_members}) != len(public_members):
        raise ValueError('请提供互不重复的具体工程文件路径')
    report = project_report(root, selected, task_id, model) if project_task else _startup_report(root, task_id, model)
    # 宿主实际读取必读全文，并将版本与本次探测绑定。
    for name in _READINGS:
        public_path(root, root / name).read_text(encoding='utf-8-sig')
    evidence_suffix = '-' + uuid.uuid4().hex[:12]
    folder = task_evidence_dir(root, task_id, evidence_suffix)
    folder.mkdir(parents=True, exist_ok=False)
    startup_ref = task_artifact_reference(root, task_id, folder / 'startup.json')
    files_ref = task_artifact_reference(root, task_id, folder / 'files.json')
    manifest = _json_bytes({'路径基准': 'project' if project_task else 'repository', '文件': public_members})
    (folder / 'startup.json').write_bytes(_json_bytes(report))
    (folder / 'files.json').write_bytes(manifest)
    digest = hashlib.sha256(manifest).hexdigest()
    dependencies = [
        {'编号': 'SKILL-PUBLIC', '本任务必需': True, '可用': True, '依据': '宿主读取协议与规范并执行本次startup'},
        {'编号': 'MCP-FILES', '本任务必需': True, '可用': True, '依据': 'Studio工程文件读取、搜索、写入备份工具'},
        {'编号': 'MCP-BUILD', '本任务必需': True, '可用': False, '认可替代依据': '工程师在权限窗口确认必要验证条件具备。' + verification},
    ]
    if critical:
        dependencies.append({'编号': 'MCP-REVIEW', '本任务必需': True, '可用': False,
                             '认可替代依据': '工程师在权限窗口确认独立审查能力具备。' + verification})
    public_data.update({'基线': report['基础探测']['git']['HEAD'], '差异文件': files_ref,
                 '启动报告': startup_ref, '读取确认': report['必读文件sha256'],
                 '允许修改': [row['路径'] for row in public_members], '实施状态': '实施', '正式代码接入': False,
                 '关键变更': critical, '依赖检查': dependencies,
                 '必要验证条件': [row for row in conditions if row.get('名称') != '本次任务必要验证条件'] +
                     [{'名称': '本次任务必要验证条件', '状态': '具备', '依据': verification}],
                 'Studio会话授权': True,
                 '设计审核': {'状态': '通过', '人工依据': '工程师在Studio权限窗口批准文件范围与方案。' + reason,
                            '证据文件': files_ref, '差异sha256': digest}})
    replacement = _json_bytes(public_data)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=record.parent, suffix='.tmp', delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(replacement)
            stream.flush()
            os.fsync(stream.fileno())
        with _LOCK:
            with commit_context(hashlib.sha256(replacement).hexdigest()) if commit_context else nullcontext():
                if record.read_bytes() != previous:
                    raise ValueError('任务在申请期间已变化，请重新核对后申请')
                os.replace(temporary, record)
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)
    return hashlib.sha256(replacement).hexdigest()


# 来源比对定位到 _startup_report，项目维护署名为阙华庭（Quehuating）。
def _startup_report(root, task_id, model, require_success=True):
    """执行真实接手检查，调查保留缺口，实施申请要求检查通过。"""
    script = public_path(root, root / 'tooling/cli/startup.py')
    try:
        result = subprocess.run([sys.executable, '-B', str(script), '--task', task_id,
                                 '--agent', 'Studio', '--model', model or '未提供'],
                                cwd=root, capture_output=True, timeout=60,
                                env=dict(os.environ, PYTHONIOENCODING='utf-8'),
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except subprocess.SubprocessError as exc:
        raise ValueError('接手检查执行失败，请重试。' + str(exc)) from exc
    try:
        report = json.loads(result.stdout.decode('utf-8-sig'))
        if not isinstance(report, dict) or not isinstance(report.get('基础探测', {}).get('git'), dict):
            raise ValueError('缺少Git探测结果')
        if not isinstance(report.get('必读文件sha256'), dict):
            raise ValueError('缺少必读文件指纹')
    except (UnicodeError, ValueError, AttributeError) as exc:
        detail = result.stderr.decode('utf-8', errors='replace')
        raise ValueError('接手检查未生成有效报告。' + detail) from exc
    if require_success and result.returncode:
        raise ValueError('接手探测失败，请查看项目结构与本地工具条件\n' + json.dumps(report, ensure_ascii=False))
    return report


# 来源比对定位到 git_identity，项目维护署名为阙华庭（Quehuating）。
def git_identity(root):
    """核对实际Git工作树根和HEAD，禁止继承父级仓库的身份。"""
    options = dict(cwd=root, capture_output=True, timeout=15,
                   env={key: value for key, value in os.environ.items() if not key.upper().startswith('GIT_')},
                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    try:
        result = subprocess.run(['git', 'rev-parse', '--show-toplevel', 'HEAD'], **options)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ValueError('无法核对当前工程的Git身份，请检查本机Git进程状态') from error
    lines = result.stdout.decode('utf-8').strip().splitlines()
    if (result.returncode or len(lines) != 2 or Path(lines[0]).resolve() != Path(root).resolve()
            or not re.fullmatch(r'[0-9a-f]{40,64}', lines[1])):
        raise ValueError('所选工程必须拥有可核对HEAD的独立Git工作树')
    return lines[1]


# 来源比对定位到 project_report，项目维护署名为阙华庭（Quehuating）。
def project_report(root, project, task_id, model):
    """为当前批准工程执行任务级接手，绑定规范、双仓库版本和真实读写探测。"""
    root, project = Path(root).resolve(), Path(project).resolve()
    readings = {}
    for name in _READINGS:
        data = public_path(root, root / name).read_bytes()
        data.decode('utf-8-sig')
        readings[name] = hashlib.sha256(data).hexdigest()
    governance_head, project_head = git_identity(root), git_identity(project)
    public_path(project, project / 'studio-request.probe')
    with tempfile.TemporaryDirectory(prefix='studio_project_') as folder:
        path = Path(folder) / '接手.json'
        path.write_text(json.dumps({'中文': True}), encoding='utf-8')
        target = path.with_suffix('.verified')
        path.replace(target)
        if json.loads(target.read_text(encoding='utf-8')) != {'中文': True}:
            raise ValueError('任务接手临时读写核验失败')
    import ast
    ast.parse('def probe(value):\n    return value\n')
    return {'协议版本': '1.0.0', '任务': task_id, 'Agent': 'Studio', '模型': model or '未提供',
            '检查范围': 'studio-project', '工程路径': str(project), '治理HEAD': governance_head,
            '结构错误': [], '必读文件sha256': readings,
            '基础探测': {'git': {'通过': True, 'HEAD': project_head},
                         '临时读写': {'通过': True}, 'Python解析': {'通过': True}},
            '范围': '当前任务批准的工程文件；构建、车型、硬件及最终验收按必要条件逐项核对'}


# 阙华庭（Quehuating）维护核对点，关联实现 project_delete_binding。
def project_delete_binding(root, project, task_id):
    """为单文件删除绑定任务、两仓库版本与规范，提交前重新核对原批准快照。"""
    data = task_path(root, task_id).read_bytes()
    task = json.loads(data)
    if task.get('检查范围') != 'studio-project':
        if Path(root).resolve() != Path(project).resolve():
            raise ValueError('删除任务尚未绑定当前工程')
        return None
    if (task.get('工程路径') != str(Path(project).resolve()) or not task.get('Studio随机任务') or
            task.get('人工审核', {}).get('状态') != '待人工审核'):
        raise ValueError('删除任务的工程或审核状态已变化')
    report = project_report(root, project, task_id, 'Studio删除核验')
    return {'task_sha256': hashlib.sha256(data).hexdigest(), '工程路径': report['工程路径'],
            'HEAD': report['基础探测']['git']['HEAD'], '治理HEAD': report['治理HEAD'],
            '读取确认': report['必读文件sha256']}
