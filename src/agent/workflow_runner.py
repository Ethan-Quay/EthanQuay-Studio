"""Studio固定只读流程的逐步执行与本地证据；AI协作草稿，责任工程师待确认。

只允许内置计划或已准入Skill的声明式只读步骤，不执行正文或任意命令。记录仅在本机保存；
指纹用于检出内容不一致，不代表身份鉴别、算法验收或人工批准。
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: agent/workflow_runner.py
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import uuid

if __package__:
    from . import skill_execution
else:
    import skill_execution

_VERSION = 1
_MAX_RECORD_BYTES = 5_000_000
_MAX_RESULT_BYTES = 256_000
_MAX_PRIOR_FAILURES = 8
_MAX_FAILURE_REASON = 512
_ALL_PAGES = tuple(f'{i:02d}' for i in range(1, 15))
_KINDS = {'studio_inspection': 'Studio 01–14只读巡检', 'project_check': 'PUBLIC项目静态检查',
          'manual_inspection': '本人手动巡检 · 规则与页面',
          'vehicle_intake': 'EXAMPLE_MODEL · 资料核对与供体比较',
          'new_vehicle_preflight': '新车型初始化 · 自动路由与静态门禁'}
_MANUAL_ONLY = {'manual_inspection', 'vehicle_intake'}
_STEP_STATES = {'pending', 'running', 'passed', 'failed', 'cancelled'}
_STATES = _STEP_STATES | {'waiting_input', 'waiting_approval'}
_ID = re.compile(r'[0-9a-f]{32}')
_IO_LOCK = threading.RLock()


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _now。
def _now():
    """返回UTC时间文本供本地步骤排序，不提供可信时间认证。"""
    return datetime.now(timezone.utc).isoformat()


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _encoded。
def _encoded(value):
    """序列化确定性的JSON；拒绝NaN与非JSON工具结果。"""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(',', ':')).encode('utf-8')


# 来源比对定位到 _digest，项目维护署名为阙华庭（Quehuating）。
def _digest(value):
    """计算步骤定义或结果的内容指纹，不授予任何权限。"""
    return hashlib.sha256(_encoded(value)).hexdigest()


# 来源比对定位到 _object，项目维护署名为阙华庭（Quehuating）。
def _object(pairs):
    """拒绝本地历史的重复JSON键，避免后值掩盖原步骤。"""
    public_value = {}
    for key, public_item in pairs:
        if key in public_value:
            raise ValueError('流程记录含重复字段：' + key)
        public_value[key] = public_item
    return public_value


# 来源比对定位到 definition，项目维护署名为阙华庭（Quehuating）。
def definition(kind, pages=None):
    """定义当前可执行流程；本人手动巡检始终按01至14全量读取。"""
    public_plan = _build_plan(kind, pages)
    if kind == 'manual_inspection' and not is_full_manual_plan(public_plan):
        raise ValueError('本人手动巡检要求按顺序覆盖01至14；局部检查请选择Studio只读巡检')
    return public_plan


# 阙华庭（Quehuating）维护核对点，关联实现 is_full_manual_plan。
def is_full_manual_plan(plan):
    """判断已验证的计划是否覆盖完整有序的手动巡检；旧局部记录只供查看。"""
    return plan.get('kind') == 'manual_inspection' and plan.get('inputs', {}).get('pages') == list(_ALL_PAGES)


# 来源比对定位到 _build_plan，项目维护署名为阙华庭（Quehuating）。
def _build_plan(kind, pages=None):
    """构造固定计划；用于读取旧记录时仍能验证旧的局部手动巡检定义。"""
    if kind not in _KINDS:
        raise ValueError('未知内置流程；候选Skill不能在此执行')
    if kind == 'project_check':
        if pages is not None:
            raise ValueError('项目检查不接受页面参数')
        steps = [{'id': 'project', 'label': '项目结构、引用及静态证据',
                  'tool': 'run_public_check', 'arguments': {'check_type': 'check_project'}}]
        inputs = {}
    elif kind == 'vehicle_intake':
        if pages is not None:
            raise ValueError('EXAMPLE_MODEL资料核对不接受页面或文件参数')
        inputs = {}
        steps = [{'id': 'example_model', 'label': '核对满载资料与当前供体基准',
                  'tool': 'inspect_vehicle_intake', 'arguments': {}}]
    elif kind == 'new_vehicle_preflight':
        if pages is not None:
            raise ValueError('新车型初始化预检不接受页面参数')
        inputs = {}
        steps = [
            {'id': 'context', 'label': '按新车型关键词加载PUBLIC规则、模块路由和Skill准入状态',
             'tool': 'route_task_context', 'arguments': {'task': '新车型初始化 车型适配 安装参数 车身尺寸 探头坐标 探头安装参数 PDC分区 SDW 参数主记录'}} ,
            {'id': 'project', 'label': '核验Public Studio项目结构与源码证据门禁',
             'tool': 'run_public_check', 'arguments': {'check_type': 'check_project'}},
        ]
    else:
        pages = list(_ALL_PAGES) if pages is None else pages
        if (not isinstance(pages, list) or not pages or len(pages) > len(_ALL_PAGES)
                or not all(isinstance(page, str) and page in _ALL_PAGES for page in pages)
                or len(set(pages)) != len(pages)):
            raise ValueError('页面必须为不重复的01至14列表')
        inputs = {'pages': list(pages)}
        steps = [{'id': 'capabilities', 'label': '读取页面能力目录',
                  'tool': 'studio_capabilities', 'arguments': {}}]
        steps += [{'id': 'page_' + page, 'label': page + ' 页面真实状态',
                   'tool': 'studio_inspect', 'arguments': {'page': page, 'detail': 'summary'}} for page in pages]
    if kind == 'manual_inspection':
        steps.insert(0, {'id': 'project', 'label': '项目结构、引用及静态证据',
                         'tool': 'run_public_check', 'arguments': {'check_type': 'check_project'}})
    return {'version': _VERSION, 'kind': kind, 'title': _KINDS[kind], 'inputs': inputs, 'steps': steps}


# 阙华庭（Quehuating）维护核对点，关联实现 catalog。
def catalog(public_root=None):
    """列出可手动启动的固定流程，明确只读边界与无模型成本。"""
    rows = [{'kind': kind, 'title': title, 'read_only': True, 'model_calls': 0,
             'manual_only': kind in _MANUAL_ONLY,
             'max_tool_calls': 16 if kind == 'manual_inspection' else (2 if kind == 'new_vehicle_preflight' else (1 if kind in ('project_check', 'vehicle_intake') else 15)),
             'limit': '仅软件状态观察；不证明硬件、车型或KPI通过'} for kind, title in _KINDS.items()]
    if public_root is not None:
        for item in skill_execution._discover(public_root)['skills']:
            if item.get('manifest_valid'):
                rows.append({'kind': 'skill', 'skill_id': item['id'],
                             'title': item['execution_title'], 'input_schema': item['input_schema'],
                             'read_only': True, 'model_calls': 0, 'manual_only': False,
                             'max_tool_calls': item['step_count'], 'dependencies': item['dependencies'],
                             'execution_permission': item['execution_permission'],
                             'limit': item['execution_blocker'] or '逐步核对准入；不代表业务验收'})
    return rows


class WorkflowBusy(RuntimeError):
    """表示同一流程被另一个执行者持有，或当前已有在制流程。"""


class WorkflowStore:
    """在指定本机目录原子保存逐步结果；文件锁跨进程阻止重复执行。"""

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 __init__。
    def __init__(self, directory, *, create=True, public_root=None):
        """绑定无重定向的本地目录；只读汇总使用create=False，不创建缺失目录。"""
        raw = Path(directory).absolute()
        for part in (raw, *raw.parents):
            if part.exists() and part.resolve() != part:
                raise ValueError('流程状态目录不能通过链接重定向')
        if create:
            raw.mkdir(parents=True, exist_ok=True)
        self.directory = raw
        self.public_root = Path(public_root).absolute() if public_root is not None else None

    # 阙华庭（Quehuating）维护核对点，关联实现 _path。
    def _path(self, run_id, extension='json'):
        """校验流程标识与最终文件边界；不接受路径或链接文件。"""
        if not isinstance(run_id, str) or not _ID.fullmatch(run_id):
            raise ValueError('流程编号必须为32位小写十六进制')
        path = self.directory / (run_id + '.' + extension)
        if path.is_symlink() or path.resolve().parent != self.directory:
            raise ValueError('流程文件不能是链接或越界路径')
        return path

    # 阙华庭（Quehuating）维护核对点，关联实现 lock。
    @contextmanager
    def lock(self, run_id):
        """持有OS非阻塞文件锁；进程退出自动释放，不依赖易残留的PID锁。"""
        path = self._path(run_id, 'lock')
        with path.open('a+b') as stream:
            stream.seek(0, os.SEEK_END)
            if not stream.tell():
                stream.write(b'0')
                stream.flush()
            stream.seek(0)
            try:
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise WorkflowBusy('流程正在执行或无法取得独占锁') from exc
            try:
                yield
            finally:
                stream.seek(0)
                if os.name == 'nt':
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(stream, fcntl.LOCK_UN)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 create。
    def create(self, kind, pages=None, project_id='', session_id='', task_id='', *, skill_id='', skill_inputs=None):
        """新建待执行记录，只写本地状态；输入不允许定义任意步骤。"""
        if kind == 'skill':
            if pages is not None:
                raise ValueError('Skill请使用声明的skill_inputs，不能使用内置页面参数')
            plan = skill_execution.plan_for(self.public_root, skill_id, skill_inputs)
        else:
            if skill_id or skill_inputs is not None:
                raise ValueError('内置流程不接受Skill参数')
            plan = definition(kind, pages)
        for value in (project_id, session_id, task_id):
            if not isinstance(value, str) or len(value) > 200:
                raise ValueError('项目、会话、任务编号必须为不超过200字的文本')
        record = {'schema': _VERSION, 'id': uuid.uuid4().hex, 'plan': plan, 'plan_sha256': _digest(plan),
                  'project_id': project_id, 'session_id': session_id, 'task_id': task_id,
                  'created_at': _now(), 'updated_at': _now(), 'status': 'pending', 'error': '',
                  'steps': [{'id': step['id'], 'status': 'pending', 'attempts': 0} for step in plan['steps']]}
        with self.lock(record['id']):
            if self._path(record['id']).exists():
                raise ValueError('流程编号已存在')
            self.save(record)
        return record

    # 阙华庭（Quehuating）维护核对点，关联实现 _validate。
    def _validate(self, record):
        """将本地计划与代码定义逐项比对，校验已有结果；历史绝不扩大工具权限。"""
        if not isinstance(record, dict) or record.get('schema') != _VERSION:
            raise ValueError('流程记录版本不支持')
        plan = record.get('plan')
        if not isinstance(plan, dict) or not isinstance(plan.get('inputs'), dict):
            raise ValueError('流程定义缺失')
        expected = (skill_execution.rebuild_plan(plan) if plan.get('kind') == 'skill'
                    else _build_plan(plan.get('kind'), **plan['inputs']))
        if plan != expected or record.get('plan_sha256') != _digest(expected):
            raise ValueError('流程定义已变化，不能恢复旧记录')
        if record.get('status') not in _STATES:
            raise ValueError('流程状态无效')
        steps = record.get('steps')
        if not isinstance(steps, list) or len(steps) != len(plan['steps']):
            raise ValueError('流程步骤数量不匹配')
        incomplete = False
        for step, spec in zip(steps, plan['steps']):
            if (not isinstance(step, dict) or step.get('id') != spec['id'] or step.get('status') not in _STEP_STATES
                    or type(step.get('attempts')) is not int or step['attempts'] < 0):
                raise ValueError('流程步骤状态无效')
            # 手动巡检各项相互独立，恢复早先失败项时后续成功证据仍须保留。
            if step['status'] == 'passed' and incomplete and plan['kind'] != 'manual_inspection':
                raise ValueError('流程步骤不能跳过前置依赖')
            incomplete |= step['status'] not in (('passed', 'failed') if plan['kind'] == 'manual_inspection' else ('passed',))
            history = step.get('prior_failures', [])
            if not isinstance(history, list) or len(history) > _MAX_PRIOR_FAILURES:
                raise ValueError('步骤历史失败数量无效')
            last_attempt = 0
            for failure in history:
                if (not isinstance(failure, dict) or type(failure.get('attempt')) is not int
                        or not last_attempt < failure['attempt'] < step['attempts']
                        or not isinstance(failure.get('finished_at'), str) or len(failure['finished_at']) > 40
                        or not isinstance(failure.get('result_sha256'), str)
                        or not re.fullmatch(r'[0-9a-f]{64}', failure['result_sha256'])
                        or not isinstance(failure.get('reason'), str) or len(failure['reason']) > _MAX_FAILURE_REASON):
                    raise ValueError('步骤历史失败证据无效')
                last_attempt = failure['attempt']
            if 'result' in step and step.get('result_sha256') != _digest(step['result']):
                raise ValueError('工具结果指纹不一致')
            if plan['kind'] == 'skill' and 'result' in step:
                validation = skill_execution.validate_result(spec, step['result'])
                if step.get('result_validation') != validation:
                    raise ValueError('Skill结果验证证据与真实结果不一致')
            if step['status'] == 'passed' and ('result' not in step or not _passed(step['result'])
                    or plan['kind'] == 'skill' and step['result_validation']['passed'] is not True):
                raise ValueError('完成步骤缺少真实成功结果')
        if record['status'] == 'passed' and (incomplete or any(step['status'] != 'passed' for step in steps)):
            raise ValueError('流程尚有未完成步骤，不能标为完成')

    # 来源比对定位到 prepare_skill，项目维护署名为阙华庭（Quehuating）。
    def prepare_skill(self, run_id, project_id=None, *, skill_inputs=None, task_id=None, session_id=None):
        """在首次调用前补齐声明输入及真实任务；已有证据的计划与任务不可重新标记。"""
        with self.lock(run_id):
            record = self.in_project(run_id, project_id)
            if record['plan']['kind'] != 'skill' or record['status'] == 'passed':
                return record
            attempted = any(step['attempts'] for step in record['steps'])
            plan = record['plan']
            if skill_inputs is not None:
                if not isinstance(skill_inputs, dict):
                    raise ValueError('Skill输入必须是对象')
                supplied = dict(plan['inputs']['skill_inputs'])
                supplied.update(skill_inputs)
                candidate = skill_execution.rebuild_plan({**plan, 'inputs': {'skill_inputs': supplied}})
                if attempted and candidate != plan:
                    raise ValueError('已有执行证据，不能修改Skill输入；请创建新的流程')
                record.update(plan=candidate, plan_sha256=_digest(candidate))
            if task_id is not None:
                if not isinstance(task_id, str) or len(task_id) > 200:
                    raise ValueError('任务编号必须为不超过200字的文本')
                if attempted and task_id != record['task_id']:
                    raise ValueError('已有执行证据，不能变更关联任务；请切回原任务或创建新的流程')
                record['task_id'] = task_id
            if not attempted and session_id is not None:
                if not isinstance(session_id, str) or len(session_id) > 200:
                    raise ValueError('会话编号必须为不超过200字的文本')
                record['session_id'] = session_id
            if not _save_gate(self, record):
                record.update(status='pending', error='', updated_at=_now())
                self.save(record)
            return record

    # 阙华庭（Quehuating）维护核对点，关联实现 load。
    def load(self, run_id):
        """限量读取与校验本地记录；损坏文件保留原样并明确报错。"""
        with _IO_LOCK:
            with self._path(run_id).open('rb') as stream:
                raw = stream.read(_MAX_RECORD_BYTES + 1)
        if len(raw) > _MAX_RECORD_BYTES:
            raise ValueError('流程记录过大')
        record = json.loads(raw, object_pairs_hook=_object)
        self._validate(record)
        if record.get('id') != run_id:
            raise ValueError('流程文件编号不匹配')
        return record

    # 阙华庭（Quehuating）维护核对点，关联实现 save。
    def save(self, record):
        """在执行锁内原子替换记录；写入失败抛出异常，禁止继续后续步骤。"""
        self._validate(record)
        target = self._path(record['id'])
        raw = _encoded(record)
        if len(raw) > _MAX_RECORD_BYTES:
            raise ValueError('流程记录过大')
        fd, temporary = tempfile.mkstemp(prefix='.workflow-', suffix='.tmp', dir=self.directory)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            with _IO_LOCK:
                for attempt in range(5):
                    try:
                        os.replace(temporary, target)
                        break
                    except PermissionError as exc:
                        if os.name != 'nt' or getattr(exc, 'winerror', None) not in (5, 32, 33) or attempt == 4:
                            raise
                        threading.Event().wait(.01 * (attempt + 1))
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    # 阙华庭（Quehuating）维护核对点，关联实现 in_project。
    def in_project(self, run_id, project_id):
        """不能验证归属时拒绝带作用域读取，避免暴露坏记录的文件名或正文。"""
        if project_id is None:
            return self.load(run_id)
        try:
            record = self.load(run_id)
        except (OSError, ValueError, TypeError, KeyError):
            raise ValueError('流程不存在或无法确认属于当前项目') from None
        if record.get('project_id') != project_id:
            raise ValueError('流程不存在或无法确认属于当前项目')
        return record

    # 来源比对定位到 list_runs，项目维护署名为阙华庭（Quehuating）。
    def list_runs(self, project_id=None):
        """列出本地历史；无法确认归属的坏记录在项目内只用于计数。"""
        rows = []
        for path in self.directory.glob('*.json'):
            try:
                record = self.load(path.stem)
                if project_id is None or record['project_id'] == project_id:
                    rows.append(record)
            except (OSError, ValueError, TypeError, KeyError) as exc:
                rows.append({'id': path.stem, 'status': 'corrupt', 'error': str(exc), 'updated_at': ''}
                            if project_id is None else {'status': 'corrupt'})
        return sorted(rows, key=lambda row: row.get('updated_at', ''), reverse=True)


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _passed。
def _passed(result):
    """只有显式success为true且检查器未失败才通过，accepted不能冒充完成。"""
    return (isinstance(result, dict) and result.get('success') is True
            and result.get('passed', True) is True and not result.get('accepted'))


# 来源比对定位到 _result_error，项目维护署名为阙华庭（Quehuating）。
def _result_error(result):
    """为步骤失败提取可读原因；格式异常给出明确说明。"""
    if not isinstance(result, dict):
        return '工具返回格式无效'
    return str(result.get('error') or result.get('output') or result.get('raw') or '工具未返回已完成成功结果')


# 来源比对定位到 _require_resumable，项目维护署名为阙华庭（Quehuating）。
def _require_resumable(record):
    """旧局部手动巡检保留证据，但不能执行或作为全量巡检恢复。"""
    if record['plan']['kind'] == 'manual_inspection' and not is_full_manual_plan(record['plan']):
        raise ValueError('旧巡检不覆盖完整01至14，仅供查看；请开始新的手动巡检')


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _save_cancelled。
def _save_cancelled(store, record):
    """持久化明确的停止终态，保留现有步骤证据。"""
    record.update(status='cancelled', error='用户已停止；未完成只读步骤可显式恢复', updated_at=_now())
    store.save(record)
    return record


# 来源比对定位到 _save_gate，项目维护署名为阙华庭（Quehuating）。
def _save_gate(store, record):
    """检查当前Skill执行条件，等待状态保留原步骤证据且不计为工具调用。"""
    if record['plan']['kind'] != 'skill':
        return False
    state, reason = skill_execution.execution_gate(store.public_root, record['plan'], record['task_id'])
    if not state:
        return False
    record.update(status=state, error=reason, updated_at=_now())
    store.save(record)
    return True


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _step_error。
def _step_error(step):
    """分别保留工具失败与声明验证失败；不把验证失败伪装成工具原始返回。"""
    validation = step.get('result_validation', {})
    if not validation.get('passed', True):
        return '；'.join(validation['errors'])
    return _result_error(step.get('result'))


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 run_workflow。
def run_workflow(store, run_id, registry, stop_flag=None):
    """顺序执行固定只读步骤；持锁、先记开始再调用、结果落盘后才推进。"""
    stop = stop_flag if stop_flag is not None else threading.Event()
    with store.lock('0' * 32), store.lock(run_id):
        record = store.load(run_id)
        _require_resumable(record)
        if record['status'] == 'passed':
            return record
        if _save_gate(store, record):
            return record
        record.update(status='running', error='', updated_at=_now())
        store.save(record)
        for step, spec in zip(record['steps'], record['plan']['steps']):
            if step['status'] == 'passed':
                continue
            if stop.is_set():
                return _save_cancelled(store, record)
            previous = step.copy()
            if step['status'] == 'failed' and step.get('result_sha256'):
                history = step.get('prior_failures', []) + [{
                    'attempt': step['attempts'], 'finished_at': step.get('finished_at', ''),
                    'result_sha256': step['result_sha256'],
                    'reason': _step_error(step)[:_MAX_FAILURE_REASON],
                }]
                step['prior_failures'] = history[-_MAX_PRIOR_FAILURES:]
            step.update(status='running', attempts=step['attempts'] + 1, started_at=_now())
            for key in ('result', 'result_sha256', 'result_validation', 'finished_at'):
                step.pop(key, None)
            store.save(record)
            try:
                tool = registry.get(spec['tool'])
            except Exception as exc:
                tool, registry_error = None, exc
            else:
                registry_error = None
            if stop.is_set():
                step.clear()
                step.update(previous)
                return _save_cancelled(store, record)
            if record['plan']['kind'] == 'skill':
                state, reason = skill_execution.execution_gate(store.public_root, record['plan'], record['task_id'])
                if state:
                    step.clear()
                    step.update(previous)
                    record.update(status=state, error=reason, updated_at=_now())
                    store.save(record)
                    return record
            try:
                if record['plan']['kind'] == 'new_vehicle_preflight' and spec['tool'] == 'route_task_context':
                    arguments = dict(spec['arguments'])
                    arguments.update(task_id=record['task_id'], include_content=False)
                else:
                    arguments = dict(spec['arguments'])
                if registry_error is not None:
                    raise registry_error
                if not callable(tool):
                    raise ValueError('只读工具不可用：' + spec['tool'])
                result = tool(**arguments)
                if (record['plan']['kind'] == 'new_vehicle_preflight'
                        and spec['tool'] == 'route_task_context'
                        and result.get('success') and result.get('complete') is not True):
                    result.update(success=False, error='Required context is incomplete; inspect routing gaps.')
                if len(_encoded(result)) > _MAX_RESULT_BYTES:
                    raise ValueError('工具结果超过本地步骤上限')
            except Exception as exc:
                result = {'success': False, 'error': str(exc)}
            validation = (skill_execution.validate_result(spec, result)
                          if record['plan']['kind'] == 'skill' else None)
            passed = _passed(result) and (validation is None or validation['passed'])
            if validation is not None:
                step['result_validation'] = validation
            step.update(status='passed' if passed else 'failed', result=result,
                        result_sha256=_digest(result), finished_at=_now())
            record['updated_at'] = _now()
            if not passed:
                if stop.is_set():
                    return _save_cancelled(store, record)
                record['error'] = _step_error(step)
                if record['plan']['kind'] != 'manual_inspection':
                    record['status'] = 'failed'
                    store.save(record)
                    return record
            store.save(record)
            if not passed and stop.is_set():
                return _save_cancelled(store, record)
        if record['plan']['kind'] == 'new_vehicle_preflight':
            skill_path = 'skills/new-platform-init/SKILL.md'
            routed = record['steps'][0].get('result') or {}
            candidate = next((item for item in routed.get('skill_candidates', [])
                              if item.get('path') == skill_path), {})
            if candidate.get('admitted') is not True:
                record.update(status='waiting_approval',
                              error='New-vehicle Skill admission required (status: ' + str(candidate.get('status', 'unavailable')) + '). Restart preflight after approval.',
                              updated_at=_now())
                store.save(record)
                return record
        failed = sum(step['status'] != 'passed' for step in record['steps'])
        if failed and stop.is_set():
            return _save_cancelled(store, record)
        record.update(status='failed' if failed else 'passed',
                      error=f'{failed}项只读检查未通过；详见步骤证据' if failed else '', updated_at=_now())
        store.save(record)
        return record


# 来源比对定位到 report_markdown，项目维护署名为阙华庭（Quehuating）。
def report_markdown(record):
    """以真实步骤和失败原因生成报告；内容可由界面展示或由模型读取。"""
    lines = ['# ' + record['plan']['title'], '', '流程：' + record['id'],
             '状态：' + record['status'], '项目：' + (record['project_id'] or '未分组'),
             '任务：' + (record['task_id'] or '未关联'), '',
             '仅验证固定软件工具读取/检查；不代表车型、硬件、KPI或人工验收。', '']
    if record['plan']['kind'] == 'manual_inspection' and not is_full_manual_plan(record['plan']):
        lines.extend(['旧局部巡检记录，仅供查看；不能用于完整巡检通过或恢复执行。', ''])
    if record.get('error'):
        lines.extend(['原因：' + record['error'], ''])
    for spec, step in zip(record['plan']['steps'], record['steps']):
        lines.extend(['## ' + spec['label'], '状态：' + step['status'] + '；尝试次数：' + str(step['attempts'])])
        if record['plan']['kind'] == 'vehicle_intake' and step['status'] == 'passed':
            from vehicle_intake import intake_markdown
            lines.extend(['', intake_markdown(step['result'])])
        elif 'result' in step:
            lines.extend(['', '```json', json.dumps(step['result'], ensure_ascii=False, indent=2), '```'])
        if 'result_validation' in step:
            lines.extend(['', '声明式结果验证：', '```json',
                          json.dumps(step['result_validation'], ensure_ascii=False, indent=2), '```'])
        for failure in step.get('prior_failures', []):
            lines.extend(['', '此前失败（原结果指纹与有限原因）：', '```json',
                          json.dumps(failure, ensure_ascii=False, indent=2), '```'])
        lines.append('')
    return '\n'.join(lines)


class WorkflowService:
    """共享UI和模型的在制流程控制器；无自动启动、无模型调用。"""

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 __init__。
    def __init__(self, store, registry_factory):
        """绑定本地存储和既有工具注册表工厂；工具调用复用原有线程与取消门禁。"""
        self.store = store
        self.registry_factory = registry_factory
        self._guard = threading.Lock()
        self._active = None
        self._stop = None
        self._errors = {}
        self._closed = False

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 launch。
    def launch(self, kind='', pages=None, run_id='', project_id=None, session_id=None, task_id=None, *,
               user_initiated=False, skill_id='', skill_inputs=None, registry_factory=None):
        """显式新建或恢复单个流程，立即返回accepted；完成须另查状态。"""
        with self._guard:
            if self._closed:
                raise ValueError('流程控制器已关闭')
            if self._active:
                raise WorkflowBusy('已有流程执行中，请等待或停止')
            if kind in _MANUAL_ONLY and not user_initiated:
                raise ValueError('该手动流程只能在界面点击开始，模型不能启动或恢复')
            record = (self.store.in_project(run_id, project_id) if run_id else
                      self.store.create(kind, pages, project_id or '', session_id or '', task_id or '',
                                         skill_id=skill_id, skill_inputs=skill_inputs))
            if record['plan']['kind'] in _MANUAL_ONLY and not user_initiated:
                raise ValueError('该手动流程只能在界面点击开始，模型不能启动或恢复')
            _require_resumable(record)
            if record['status'] == 'passed':
                self._errors.pop(record['id'], None)
                return {'success': True, 'accepted': False, 'id': record['id'], 'status': 'passed'}
            if record['plan']['kind'] == 'skill':
                record = self.store.prepare_skill(record['id'], project_id, skill_inputs=skill_inputs,
                                                  task_id=task_id, session_id=session_id)
                if record['status'] in ('waiting_input', 'waiting_approval'):
                    return {'success': True, 'accepted': False, 'id': record['id'],
                            'status': record['status'], 'error': record['error']}
            stop = threading.Event()
            self._active, self._stop = record['id'], stop
            self._errors.pop(record['id'], None)
            worker = threading.Thread(target=self._worker, args=(record['id'], stop, registry_factory or self.registry_factory), daemon=True)
            worker.start()
            return {'success': True, 'accepted': True, 'id': record['id'], 'status': 'running'}

    # 来源比对定位到 _worker，项目维护署名为阙华庭（Quehuating）。
    def _worker(self, run_id, stop, registry_factory):
        """后台执行并保留落盘故障；关闭UI不丢弃当前结果保存。"""
        try:
            run_workflow(self.store, run_id, registry_factory(stop), stop)
        except WorkflowBusy:
            self._record_resource_busy(run_id)
        except Exception as exc:
            self._errors[run_id] = str(exc)
        finally:
            with self._guard:
                self._active, self._stop = None, None

    # 阙华庭（Quehuating）维护核对点，关联实现 _record_resource_busy。
    def _record_resource_busy(self, run_id):
        """同一流程在别处运行时保留其状态；其它流程占用资源时落盘明确的可恢复失败。"""
        try:
            with self.store.lock(run_id):
                record = self.store.load(run_id)
                if record['status'] != 'passed':
                    record.update(status='failed', error='执行资源被其它流程占用；没有继续执行步骤，请稍后点击恢复', updated_at=_now())
                    self.store.save(record)
        except WorkflowBusy:
            # 同一记录正在另一执行者手中，绝不覆盖其运行状态。
            return
        except Exception as exc:
            self._errors[run_id] = str(exc)

    # 来源比对定位到 status，项目维护署名为阙华庭（Quehuating）。
    def status(self, run_id, *, project_id=None):
        """按项目返回证据与可恢复状态；重启不自动重跑，运行态须由OS锁确认。"""
        record = self.store.in_project(run_id, project_id)
        if record['status'] == 'running' and self._active != run_id:
            try:
                with self.store.lock(run_id):
                    # 从读取到取得锁之间可能已经完成，必须重新读取终态。
                    record = self.store.in_project(run_id, project_id)
                    if record['status'] == 'running':
                        record.update(status='interrupted', error='上次执行已中断；点击恢复后继续未完成只读步骤')
            except WorkflowBusy:
                return record
        if record['status'] in ('passed', 'failed', 'cancelled', 'waiting_input', 'waiting_approval'):
            self._errors.pop(run_id, None)
        elif run_id in self._errors:
            record.update(status='interrupted', error='执行或保存失败：' + self._errors[run_id])
        return record

    # 来源比对定位到 cancel，项目维护署名为阙华庭（Quehuating）。
    def cancel(self, run_id):
        """仅停止本控制器正在执行的指定流程；不谎称已中断当前工具。"""
        with self._guard:
            if self._active != run_id or self._stop is None:
                return {'success': False, 'error': '该流程当前未在本窗口执行'}
            self._stop.set()
        return {'success': True, 'id': run_id, 'status': 'stopping', 'message': '停止已请求，当前只读工具返回后生效'}

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 cancel_active。
    def cancel_active(self):
        """请求停止当前窗口的在制流程；供工作区停止按钮使用，不暴露内部状态。"""
        with self._guard:
            run_id = self._active
        if run_id is None:
            return {'success': False, 'error': '当前没有在制流程'}
        return self.cancel(run_id)

    # 阙华庭（Quehuating）维护核对点，关联实现 close。
    def close(self):
        """关闭控制器并请求停止；后台仍保存已执行步骤，禁止新启动。"""
        with self._guard:
            self._closed = True
            if self._stop is not None:
                self._stop.set()

    # 阙华庭（Quehuating）维护核对点，关联实现 tool。
    def tool(self, action, kind='', run_id='', pages=None, project_id=None, session_id=None, task_id=None,
             skill_id='', skill_inputs=None, *, registry_factory=None):
        """提供单一受控模型接口；历史正文不含任何额外执行授权。"""
        try:
            if action == 'catalog':
                return {'success': True, 'workflows': catalog(self.store.public_root)}
            if action == 'list':
                rows = self.store.list_runs(project_id)
                return {'success': True, 'runs': [{'id': row['id'], 'status': row['status'],
                        'title': row['plan']['title'], 'error': row.get('error', '')}
                        for row in rows if row['status'] != 'corrupt' and row['plan']['kind'] != 'vehicle_intake'],
                        'unreadable_records': sum(row['status'] == 'corrupt' for row in rows)}
            if action == 'start':
                if run_id:
                    raise ValueError('start不能指定旧流程编号，请用resume')
                return self.launch(kind, pages, project_id=project_id, session_id=session_id, task_id=task_id,
                                   skill_id=skill_id, skill_inputs=skill_inputs, registry_factory=registry_factory)
            if action == 'resume':
                return self.launch(run_id=run_id, project_id=project_id, session_id=session_id, task_id=task_id,
                                   skill_inputs=skill_inputs, registry_factory=registry_factory)
            if action == 'cancel':
                record = self.store.in_project(run_id, project_id)
                if record['plan']['kind'] in _MANUAL_ONLY:
                    raise ValueError('手动流程只能由界面操作停止')
                return self.cancel(run_id)
            if action in ('status', 'report'):
                record = self.status(run_id, project_id=project_id)
                if record['plan']['kind'] == 'vehicle_intake':
                    raise ValueError('EXAMPLE_MODEL资料核对结果只在本机流程窗口查看')
                if action == 'report':
                    return {'success': True, 'id': run_id, 'status': record['status'], 'markdown': report_markdown(record)}
                return {'success': True, 'id': run_id, 'status': record['status'], 'error': record['error'],
                        'steps': [{key: step[key] for key in ('id', 'status', 'attempts')} for step in record['steps']]}
            raise ValueError('未知流程操作')
        except (OSError, ValueError, TypeError, KeyError, WorkflowBusy) as exc:
            return {'success': False, 'error': str(exc)}
