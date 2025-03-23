"""统一Qt与AI的受管工程作业，复用现有构建回灌引擎；AI协作草稿，责任工程师待确认。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: core/studio_jobs.py
from __future__ import annotations

import copy
import hashlib
import tempfile
from contextlib import closing
from datetime import datetime
import json
import os
import re
import sqlite3
from pathlib import Path
import sys
import threading
import time
import uuid

APPLICATION = (Path(sys.executable).resolve().parent / 'engine'
               if getattr(sys, 'frozen', False) else Path(__file__).resolve().parents[1])
for sub in ('core', 'agent', 'replay', 'capture', 'analysis', 'a2l', 'tools_pages', 'build'):
    value = str(APPLICATION / sub)
    if value not in sys.path:
        sys.path.insert(0, value)

from process_tree import owned_group_gone, spawn_owned_process_tree, terminate_owned_process_tree
from project_context import state_dir
from source_debugger import _atomic_json

OPERATIONS = ('sync', 'check', 'test', 'diagnose', 'run', 'kpi', 'sdw', 'parse_log', 'probe_distances', 'trace_diff', 'a2l', 'unit_test', 'zone', 'capture_preflight', 'board_prepare')


def _public_zone_input(public_args):
    """从已载入的车型快照或单次文件读取生成项目和字节指纹；Excel 在独立临时副本中解析。"""
    from zone_editor import _project_from_dict, load_vehicle_project_from_excel
    if 'snapshot' in public_args:
        _public_zone_identity(public_args['snapshot'])
        return _project_from_dict(public_args['snapshot']), public_args['source_sha256']
    public_source = Path(public_args['path']).resolve()
    with public_source.open('rb') as public_stream:
        public_before = os.fstat(public_stream.fileno())
        public_bytes = public_stream.read()
        public_after = os.fstat(public_stream.fileno())
    if public_before.st_mtime_ns != public_after.st_mtime_ns or len(public_bytes) != public_before.st_size:
        raise ValueError('读取时车型文件已变化，请重新导入')
    public_sha = hashlib.sha256(public_bytes).hexdigest()
    if public_source.suffix.lower() != '.xlsx':
        public_data = json.loads(public_bytes.decode('utf-8-sig'))
        _public_zone_identity(public_data)
        return _project_from_dict(public_data), public_sha
    with tempfile.TemporaryDirectory(prefix='public-zone-') as public_dir:
        public_copy = Path(public_dir) / public_source.name
        public_copy.write_bytes(public_bytes)
        public_project = load_vehicle_project_from_excel(public_copy, public_require_identity=True)
        public_project.meta.source_excel = str(public_source)
        return public_project, public_sha


def _public_zone_identity(public_data):
    """在 JSON 或快照进入兼容解析器前核对原始车型，拒绝缺失标识被默认名称替代。"""
    public_model = public_data['meta'].get('model')
    if not isinstance(public_model, str) or not public_model.strip():
        raise ValueError('车型标识为空，请核实原始输入')


def _public_zone_files(public_args, public_stage, public_output):
    """将毫米、弧度快照生成至自有临时目录，返回最终路径。只有缺高度允许省略完整 C。"""
    from zone_editor import (AREA_LINE_NAMES, SENSOR_ORDER, ProbeSpec, _groups_to_c_code, _project_to_dict,
                             build_vehicle_project, export_upper_computer_excel, generate_full_c_code,
                             render_svg, validate_groups)
    public_project, public_sha = _public_zone_input(public_args)
    if public_args.get('probes') is not None:
        public_dims = public_args.get('dimensions') or {public_key: getattr(public_project.config, public_key) for public_key in
            ('vehicle_length', 'vehicle_width', 'wheelbase', 'front_overhang', 'rear_overhang')}
        public_project = build_vehicle_project(brand=public_project.meta.brand, model=public_project.meta.model,
            source_excel=public_project.meta.source_excel, groups=public_args.get('groups'),
            probes=[ProbeSpec(**public_row) for public_row in public_args['probes']], **public_dims)
    validate_groups(public_project.groups)
    for public_group, public_lines in public_project.groups.items():
        if public_group not in SENSOR_ORDER or len(public_lines) > len(AREA_LINE_NAMES):
            raise ValueError(f'{public_group} 无法导出，每个前后组最多支持 {len(AREA_LINE_NAMES)} 条分区线')
    public_names = [public_probe.normalized_name() for public_probe in public_project.probes]
    if sorted(public_names) != sorted(SENSOR_ORDER['FRONT'] + SENSOR_ORDER['REAR']):
        raise ValueError('探头名称重复、缺少或与导出通道不匹配，无法确认对应关系')
    public_data = _project_to_dict(public_project)
    _atomic_json(public_stage / 'vehicle.json', public_data)
    render_svg(public_project.groups, public_stage / 'preview.svg', public_project.config)
    public_missing = [f'{public_probe.name}.{public_key}' for public_probe in public_project.probes
                   for public_key in ('height_std', 'height_low', 'height_high') if not getattr(public_probe, public_key)]
    if not public_missing:
        (public_stage / 'parameters.c').write_text(generate_full_c_code(public_project), encoding='utf-8')
    (public_stage / 'area_lines.c').write_text(_groups_to_c_code(public_project.groups), encoding='utf-8')
    export_upper_computer_excel(public_project, public_stage / 'vehicle.xlsx')
    return {'project': public_data, 'preview': str(public_output / 'preview.svg'), 'source_sha256': public_sha,
            'line_source': str(public_output / 'area_lines.c'), 'excel': str(public_output / 'vehicle.xlsx'),
            'c_source': None if public_missing else str(public_output / 'parameters.c'), 'draft': True,
            'export_errors': ['高度缺失或无效 ' + ', '.join(public_missing)] if public_missing else []}


def _public_publish_zone(public_stage, public_output, public_result):
    """核对所有承诺的文件后同盘重命名目录。目标已存在、文件为空或缺项时保留原件并报错。"""
    public_files = ['vehicle.json', 'preview.svg', 'area_lines.c', 'vehicle.xlsx']
    if public_result['c_source']:
        public_files.append('parameters.c')
    for public_name in public_files:
        public_path = public_stage / public_name
        if public_path.is_symlink() or not public_path.is_file() or not public_path.stat().st_size:
            raise ValueError('导出文件缺失或为空 ' + public_name)
    if os.path.lexists(public_output):
        raise FileExistsError('导出目标已存在，禁止覆盖 ' + str(public_output))
    public_stage.rename(public_output)


def _public_zone_worker(public_spec, public_directory):
    """后台模式等待监控线程确认回收后发布。独立调用在结果写入成功后发布，退出清理临时目录。"""
    public_output = Path(public_spec['output'])
    public_output.parent.mkdir(parents=True, exist_ok=True)
    if public_spec.get('zone_staging'):
        public_stage = Path(public_spec['zone_staging'])
        public_result = _public_zone_files(public_spec['arguments'], public_stage, public_output)
        _atomic_json(public_directory / 'result.json', public_result)
    else:
        with tempfile.TemporaryDirectory(dir=public_output.parent, prefix='.zone-') as public_temp:
            public_stage = Path(public_temp)
            public_result = _public_zone_files(public_spec['arguments'], public_stage, public_output)
            _atomic_json(public_directory / 'result.json', public_result)
            try:
                _public_publish_zone(public_stage, public_output, public_result)
            except Exception:
                (public_directory / 'result.json').unlink(missing_ok=True)
                raise
    return 0


class StudioJobs:
    """固定每个作业的工程与参数，单活动任务防止共享产物并发写入。"""

    # 来源比对定位到 __init__，项目维护署名为阙华庭（Quehuating）。
    def __init__(self, application=APPLICATION):
        """初始化轻量内存状态；耗时文件与进程操作均由后台线程执行。"""
        self.application = Path(application)
        self._lock = threading.RLock()
        self._jobs = {}
        self._thread = None
        self._public_pending_cleanup = None
        self._stop = threading.Event()
        self._closed = False
        self.start_guard = None

    # 阙华庭（Quehuating）维护核对点，关联实现 start。
    def start(self, operation, settings, arguments=None):
        """接受已授权操作及配置快照，立即返回任务ID，后台执行真实引擎。"""
        if self.start_guard is not None:
            public_error = self.start_guard()
            if public_error:
                return {'success': False, 'error': public_error}
        if not isinstance(settings, dict) or not isinstance(settings.get('repo'), str) or not settings['repo'].strip():
            return {'success': False, 'error': '请明确选择工程'}
        if operation not in OPERATIONS:
            return {'success': False, 'error': '不支持的工程操作'}
        arguments = {} if arguments is None else copy.deepcopy(arguments)
        if not isinstance(arguments, dict):
            return {'success': False, 'error': 'arguments必须为对象'}
        with self._lock:
            if self._closed:
                return {'success': False, 'error': '工作台正在关闭'}
            if self._public_cleanup_blocked():
                return {'success': False, 'error': '上次进程回收未确认，暂不能开始新任务或源码调试'}
            if self._thread is not None and self._thread.is_alive():
                return {'success': False, 'error': '已有工程任务正在执行，请等待完成或取消'}
            public_job_id = 'qt_' + datetime.now().strftime('%Y%m%d_%H%M%S_') + uuid.uuid4().hex[:8]
            self._stop = threading.Event()
            self._jobs[public_job_id] = {'job_id': public_job_id, 'operation': operation, 'state': 'queued',
                                  'repo': str(settings.get('repo', '')), 'created_at': time.time()}
            while len(self._jobs) > 100:
                self._jobs.pop(next(iter(self._jobs)))
            self._thread = threading.Thread(target=self._run,
                args=(public_job_id, copy.deepcopy(settings), arguments, self._stop), daemon=True)
            self._thread.start()
            return {'success': True, 'operation_status': 'accepted', **copy.deepcopy(self._jobs[public_job_id])}

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 status。
    def status(self, job_id='', expected_repo=None):
        """返回内存中的真实状态快照，UI轮询无需读取磁盘。"""
        with self._lock:
            if not job_id and self._jobs:
                job_id = next(reversed(self._jobs))
            row = self._jobs.get(job_id)
            if row is not None and expected_repo is not None and str(Path(row['repo']).resolve()) != str(Path(expected_repo).resolve()):
                return {'success': False, 'error': '任务属于其他工程'}
            return {'success': row is not None, **copy.deepcopy(row or {}),
                    **({'error': '尚无对应任务'} if row is None else {})}

    # 阙华庭（Quehuating）维护核对点，关联实现 history。
    def history(self, repo, limit=30):
        """按工程读取磁盘作业结果，重启后保留原结果，绝不自动重跑。"""
        from heapq import nlargest
        root = state_dir() / 'jobs'
        selected = Path(repo).resolve()
        rows = []
        if not root.is_dir():
            return rows
        for directory in nlargest(300, root.glob('qt_*'), key=lambda path: path.name):
            if directory.is_symlink() or directory.resolve().parent != root.resolve():
                continue
            try:
                status_file = directory / 'qt-status.json'
                source = status_file if status_file.is_file() else directory / 'job.json'
                if source.resolve().parent != directory.resolve():
                    continue
                data = json.loads(source.read_text(encoding='utf-8'))
                if Path(data['repo']).resolve() != selected:
                    continue
                row = {key: data.get(key) for key in ('operation', 'output', 'exit_code', 'error')}
                with self._lock:
                    active = self._jobs.get(directory.name, {}).get('state')
                row.update(job_id=directory.name, directory=str(directory),
                           state=active or data.get('state') or 'unconfirmed')
                rows.append(row)
                if len(rows) >= limit:
                    break
            except (OSError, ValueError, TypeError, KeyError):
                continue
        return rows

    # 阙华庭（Quehuating）维护核对点，关联实现 cancel。
    def cancel(self, job_id='', expected_repo=None):
        """只取消匹配的当前活动作业，后台负责回收完整进程树。"""
        with self._lock:
            current = next(reversed(self._jobs), '') if self._jobs else ''
            if expected_repo is not None and current and str(Path(self._jobs[current]['repo']).resolve()) != str(Path(expected_repo).resolve()):
                return {'success': False, 'error': '任务属于其他工程'}
            if job_id and job_id != current:
                return {'success': False, 'error': '只能取消当前活动任务'}
            if (self._thread is None or not self._thread.is_alive() or
                    self._jobs[current]['state'] in ('failed', 'completed', 'cancelled')):
                return {'success': False, 'error': '当前没有运行中的任务'}
            self._stop.set()
            self._jobs[current]['state'] = 'cancelling'
            return {'success': True, 'job_id': current, 'operation_status': 'accepted'}

    # 来源比对定位到 close，项目维护署名为阙华庭（Quehuating）。
    def close(self):
        """阻止新作业并请求停止当前作业，关闭窗口时不等待主线程。"""
        with self._lock:
            self._closed = True
            self._stop.set()

    def _public_cleanup_blocked(self):
        """持锁检查上次作业的回收状态。只读探测组消失后解除互斥，历史失败和产物状态不变。"""
        if self._public_pending_cleanup is None:
            return False
        public_id, public_process = self._public_pending_cleanup
        if not owned_group_gone(public_process):
            return True
        self._jobs[public_id]['cleanup_pending'] = False
        self._jobs[public_id]['group_exit_confirmed'] = True
        self._public_pending_cleanup = None
        return False

    # 阙华庭（Quehuating）维护核对点，关联实现 busy。
    def busy(self):
        """返回后台监控线程是否仍在执行或回收进程。"""
        with self._lock:
            return (self._thread is not None and self._thread.is_alive()) or self._public_cleanup_blocked()

    # 来源比对定位到 _update，项目维护署名为阙华庭（Quehuating）。
    def _update(self, job_id, **fields):
        """在锁内更新作业字段，所有界面消费者读取一致快照。"""
        with self._lock:
            self._jobs[job_id].update(fields)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _specification。
    def _specification(self, job_id, settings, arguments):
        """按既有worker协议构造固定输入，输出路径沿用工程导出校验。"""
        from engineering_paths import check_export_path
        operation = self._jobs[job_id]['operation']
        repo = str(Path(settings['repo']).resolve())
        directory = state_dir() / 'jobs' / job_id
        directory.mkdir(parents=True, exist_ok=False)
        output_root = settings.get('output') or str(state_dir() / 'results')
        output = check_export_path(Path(output_root) / job_id, repo)
        timeout = float(settings.get('timeout', 300))
        if not 1 <= timeout <= 86400:
            raise ValueError('任务超时必须为1至86400秒')
        files = arguments.get('files', [])
        if operation in ('run', 'kpi') and (not isinstance(files, list) or not files):
            raise ValueError('请明确选择ASC文件')
        for value in files:
            path = Path(value)
            if not path.is_file() or path.suffix.lower() != '.asc':
                raise ValueError('ASC文件无效：' + str(value))
        kpi = {key: settings.get(key, default) for key, default in (
            ('kpi_config', str(self.application / 'pdc_kpi_v3.ini')), ('kpi_system', '自动'),
            ('kpi_road', '自动'), ('kpi_obstacle', ''), ('kpi_coverage', False), ('kpi_source', '未知来源ASC'))}
        from output_options import normalize
        outputs = normalize(arguments.get('outputs', ['trace']))
        spec = {**settings, 'home': str(self.application), 'repo': repo, 'operation': operation,
                'verification': 'live', 'profile': 'strict', 'run_mode': 'sim', 'timeout': timeout,
                'files': files, 'output': str(output), 'outputs': outputs,
                'source_debug': None, 'control': None, 'break_when': None, 'playback_speed': 0,
                'require_wave_mode': bool(settings.get('require_wave_mode', False)), 'kpi': kpi,
                'arguments': arguments}
        _atomic_json(directory / 'job.json', spec)
        return directory, spec

    # 阙华庭（Quehuating）维护核对点，关联实现 _command。
    def _command(self, directory, spec):
        """生成参数列表，复用既有引擎CLI，单测入口限定项目模块名。"""
        operation = spec['operation']
        python = spec.get('sync_python') if operation == 'sync' else sys.executable
        python = python or sys.executable
        if operation == 'unit_test':
            import re
            modules = spec['arguments'].get('modules', [])
            if not isinstance(modules, list) or not modules or not all(isinstance(value, str) and
                    re.fullmatch(r'tools\.[A-Za-z0-9_.]+', value) for value in modules):
                raise ValueError('请指定tools包内的测试模块')
        public_utility_operations = ('sdw', 'parse_log', 'probe_distances', 'trace_diff', 'a2l', 'unit_test', 'zone', 'capture_preflight', 'board_prepare')
        script = self.application / 'core' / ('studio_jobs.py' if operation in public_utility_operations else 'sim_app.py')
        flag = '--utility' if operation in public_utility_operations else '--job'
        if getattr(sys, 'frozen', False):
            return [sys.executable, flag, str(directory / 'job.json')]
        return [python, '-X', 'utf8', '-B', str(script), flag, str(directory / 'job.json')]

    # 阙华庭（Quehuating）维护核对点，关联实现 _run。
    def _run(self, job_id, settings, arguments, stop):
        """启动受管进程、限时监控、保留日志，并在任何出口回收完整进程树。"""
        public_stage = None
        process = None
        directory = None
        started = time.monotonic()
        try:
            directory, spec = self._specification(job_id, settings, arguments)
            if spec['operation'] == 'zone':
                public_target = Path(spec['output'])
                public_target.parent.mkdir(parents=True, exist_ok=True)
                public_stage = tempfile.TemporaryDirectory(dir=public_target.parent, prefix='.zone-')
                spec['zone_staging'] = public_stage.name
                _atomic_json(directory / 'job.json', spec)
            command = self._command(directory, spec)
            self._update(job_id, state='starting', directory=str(directory), output=spec['output'],
                         file_count=len(spec['files']))
            env = dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONDONTWRITEBYTECODE='1')
            if stop.is_set():
                self._update(job_id, state='cancelled')
                return
            process = spawn_owned_process_tree(command, env=env,
                cwd=self.application.parents[2] if spec['operation'] == 'unit_test' else self.application,
                creationflags=getattr(__import__('subprocess'), 'CREATE_NO_WINDOW', 0))
            self._update(job_id, state='running', pid=process.pid)
            timed_out = False
            while process.poll() is None:
                if stop.wait(.15):
                    break
                if time.monotonic() - started > spec['timeout']:
                    timed_out = True
                    break
                self._read_progress(job_id, directory)
                self._update(job_id, elapsed_seconds=time.monotonic() - started)
            if stop.is_set() or timed_out:
                self._update(job_id, state='cancelling' if stop.is_set() else 'failed',
                             error='已取消' if stop.is_set() else '任务执行超时')
            else:
                self._read_progress(job_id, directory)
                self._update(job_id, state='finishing' if process.returncode == 0 else 'failed',
                             exit_code=process.returncode)
                result = directory / 'result.json'
                if result.is_file():
                    self._update(job_id, result=json.loads(result.read_text(encoding='utf-8')))
        except Exception as error:
            self._update(job_id, state='cancelled' if stop.is_set() else 'failed', error=str(error))
        finally:
            if process is not None:
                try:
                    cleaned = terminate_owned_process_tree(process)
                    self._update(job_id, cleanup_succeeded=bool(cleaned))
                    if not cleaned:
                        self._update(job_id, state='failed', cleanup_error='进程树回收失败')
                except Exception as error:
                    self._update(job_id, state='failed', cleanup_succeeded=False, cleanup_error=str(error))
                with self._lock:
                    if not self._jobs[job_id]['cleanup_succeeded']:
                        self._public_pending_cleanup = (job_id, process)
                        self._jobs[job_id]['cleanup_pending'] = True
            if directory is not None:
                self._read_progress(job_id, directory)
                self._read_outputs(job_id)
            self._update(job_id, elapsed_seconds=time.monotonic() - started)
            if public_stage is not None:
                self._public_finish_zone(job_id, directory, public_stage, public_target, stop)
            else:
                final = self.status(job_id)
                final_state = {'finishing': 'completed', 'cancelling': 'cancelled'}.get(final.get('state'), final.get('state'))
                final['state'] = final_state
                if directory is not None:
                    try:
                        _atomic_json(directory / 'qt-status.json', final)
                    except (OSError, ValueError) as error:
                        self._update(job_id, state='failed', persistence_error=str(error))
                    else:
                        self._update(job_id, state=final_state)
                else:
                    self._update(job_id, state=final_state)

    def _public_finish_zone(self, public_id, public_dir, public_stage, public_output, public_stop):
        """持锁核对作业终态。取消、生成或回收失败时丢弃暂存，状态写入失败只撤回本次发布的目录。"""
        with self._lock:
            public_row = self._jobs[public_id]
            public_path = Path(public_stage.name)
            public_published = None
            try:
                if public_row['state'] != 'failed' and public_stop.is_set():
                    public_row['state'] = 'cancelled'
                if public_row['state'] == 'finishing':
                    if not public_row.get('cleanup_succeeded') or not public_row.get('result'):
                        raise ValueError('未确认进程回收或分区导出结果')
                    public_identity = public_path.stat()
                    _public_publish_zone(public_path, public_output, public_row['result'])
                    public_published = public_identity
                    public_row['state'] = 'completed'
                else:
                    public_row.pop('result', None)
                    (public_dir / 'result.json').unlink(missing_ok=True)
                _atomic_json(public_dir / 'qt-status.json', self.status(public_id))
            except (OSError, ValueError, KeyError, TypeError) as public_error:
                public_row.update(state='failed', error=str(public_error))
                public_row.pop('result', None)
                try:
                    if public_published is not None and os.path.samestat(public_output.lstat(), public_published):
                        public_output.rename(public_path)
                    (public_dir / 'result.json').unlink(missing_ok=True)
                    _atomic_json(public_dir / 'qt-status.json', self.status(public_id))
                except OSError as public_write_error:
                    public_row['persistence_error'] = str(public_write_error)
            finally:
                try:
                    public_stage.cleanup()
                except OSError as public_cleanup_error:
                    public_row['staging_error'] = str(public_cleanup_error)

    # 来源比对定位到 _read_progress，项目维护署名为阙华庭（Quehuating）。
    def _read_progress(self, job_id, directory):
        """只读取有限日志尾部和状态，磁盘IO仅发生在监控线程。"""
        values = {}
        log = directory / 'worker.log'
        try:
            if log.is_file():
                with log.open('rb') as stream:
                    stream.seek(max(0, log.stat().st_size - 16000))
                    values['log_tail'] = stream.read(16000).decode('utf-8', errors='replace')
            status = directory / 'status.json'
            if status.is_file():
                values['engine_status'] = json.loads(status.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return
        matches = list(re.finditer(r'^CASE\s+(\d+)\s*/\s*(\d+)\s+(.+?)\s+RESULT\s+(.+)$',
                                   values.get('log_tail', ''), re.MULTILINE))
        if matches:
            case = matches[-1]
            values['progress'] = {'case': int(case[1]), 'total': int(case[2]),
                                  'source': case[3].strip(), 'output': case[4].strip()}
        engine = values.get('engine_status', {})
        if engine.get('error'):
            values['error'] = str(engine['error'])
        self._update(job_id, **values)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _read_outputs。
    def _read_outputs(self, job_id):
        """后台定位本任务真实结果及有帧记录，界面完成后可直接打开。 """
        row = self.status(job_id)
        output = Path(row['output']) if row.get('output') else None
        if output is None or not output.is_dir():
            return
        traces, warnings = [], []
        try:
            for path in output.rglob('*.sqlite3'):
                try:
                    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True,
                                                 timeout=.2)) as connection:
                        count = connection.execute('SELECT COUNT(*) FROM samples').fetchone()[0]
                    if count:
                        traces.append(str(path))
                except (OSError, sqlite3.Error) as error:
                    warnings.append(path.name + '：' + str(error))
            batch = output / 'batch_summary.json'
            summary = json.loads(batch.read_text(encoding='utf-8')) if batch.is_file() else {}
            self._update(job_id, trace_files=sorted(traces),
                         batch_result={key: summary.get(key) for key in
                                       ('selected', 'unique', 'duplicates', 'failed', 'unprocessed', 'stopped')}
                                      if summary else {},
                         output_warnings=warnings)
        except (OSError, ValueError) as error:
            self._update(job_id, output_warnings=[str(error)])


# 来源比对定位到 utility，项目维护署名为阙华庭（Quehuating）。
def utility(spec_path):
    """运行可复用工程工具并写出结构化结果，失败返回非零。"""
    from contextlib import redirect_stdout, redirect_stderr
    from dataclasses import asdict
    spec_path = Path(spec_path)
    spec = json.loads(spec_path.read_text(encoding='utf-8'))
    public_args = spec['arguments']
    directory = spec_path.parent
    operation = spec['operation']
    with (directory / 'worker.log').open('a', encoding='utf-8', buffering=1) as log:
        with redirect_stdout(log), redirect_stderr(log):
            try:
                if operation == 'sdw':
                    from sdw_calculator import calculate_sdw
                    result = asdict(calculate_sdw(**public_args))
                elif operation == 'parse_log':
                    from uss_log_parser import parse_log_file, audit_print_cadence, record_csv_text
                    source = Path(public_args['path'])
                    if source.stat().st_size > 32 * 1024 * 1024:
                        raise ValueError('日志超过32MB，请先按时间段拆分')
                    parsed = parse_log_file(source)
                    public_output = Path(spec['output'])
                    public_output.mkdir(parents=True, exist_ok=False)
                    public_csv = public_output / 'USS日志解析.csv'
                    public_csv.write_text(record_csv_text(parsed.records), encoding='utf-8', newline='')
                    result = {'source': str(source), 'encoding': parsed.encoding,
                              'line_count': parsed.line_count, 'records': len(parsed.records),
                              'valid_records': sum(row.valid for row in parsed.records),
                              'cadence': asdict(audit_print_cadence(parsed.records)),
                              'csv': str(public_csv)}
                elif operation == 'probe_distances':
                    from probe_distances import process_files
                    public_results = process_files(
                        Path(public_args['dbc']).resolve(),
                        Path(public_args['source']).resolve(),
                        Path(spec['output']),
                        distance_source=public_args.get('distance_source', 'internal'),
                        protected_repo=spec['repo'])
                    result = {'files': [
                        {'source': str(public_item.asc_path), 'distance_source': public_item.distance_source,
                         'samples': len(public_item.rows), 'sensors': public_item.sensor_order,
                         'wide_csv': str(public_item.csv_wide_path), 'probe_csv': str(public_item.csv_long_path),
                         'chart': str(public_item.svg_path)}
                        for public_item in public_results]}
                elif operation == 'trace_diff':
                    from diagnostic_diff import compare_traces
                    public_tolerance = float(public_args.get('tolerance') or 0)
                    result = compare_traces(
                        public_args['baseline'], public_args['candidate'],
                        spec['output'], tolerance=public_tolerance)
                elif operation == 'a2l':
                    from a2l_runtime import A2LRequest, default_template, main, read_result
                    request = A2LRequest(
                        **{key: Path(public_args[key]).resolve() for key in ('elf', 'map', 'hex')},
                        protocol=Path(public_args.get('protocol') or default_template()).resolve(),
                        output=Path(spec['output']).with_suffix('.a2l'), protected_repo=spec['repo'],
                        pattern=public_args.get('pattern') or r'.*_pool',
                        current_capture=bool(public_args.get('current_capture', False)))
                    code = main(request.arguments())
                    if code:
                        raise ValueError('A2L生成失败，请查看worker.log')
                    result = read_result(request)
                elif operation == 'zone':
                    return _public_zone_worker(spec, directory)
                elif operation == 'capture_preflight':
                    from board_tool_bridge import resolve_tool_directory, validate_capture_contract
                    tool = resolve_tool_directory(spec['repo'], public_args.get('tool_dir', ''))
                    result = validate_capture_contract(tool, public_args['a2l'], public_args['dbc'])
                elif operation == 'board_prepare':
                    from board_tool_bridge import prepare_vehicle_replay
                    from board_tool_bridge import resolve_tool_directory
                    public_output = Path(spec['output']).with_suffix('.asc')
                    code = prepare_vehicle_replay([
                        '--tool-dir', str(resolve_tool_directory(spec['repo'], public_args.get('tool_dir', ''))),
                        '--repo', spec['repo'], '--source', public_args['source'], '--dbc', public_args['dbc'],
                        '--output', str(public_output), '--manifest', str(public_output.with_suffix('.manifest.json'))])
                    if code:
                        raise ValueError('实车回灌输入转换失败')
                    result = {'output': str(public_output), 'manifest': str(public_output.with_suffix('.manifest.json'))}
                elif operation == 'unit_test':
                    import unittest
                    from project_context import workspace
                    product = workspace()
                    sys.path.insert(0, str(product))
                    suite = unittest.defaultTestLoader.loadTestsFromNames(public_args['modules'])
                    outcome = unittest.TextTestRunner(stream=log, verbosity=2).run(suite)
                    result = {'tests': outcome.testsRun, 'failures': len(outcome.failures),
                              'errors': len(outcome.errors), 'skipped': len(outcome.skipped)}
                    _atomic_json(directory / 'result.json', result)
                    return 0 if outcome.wasSuccessful() else 1
                else:
                    raise ValueError('未知工具操作')
                _atomic_json(directory / 'result.json', result)
                print(json.dumps(result, ensure_ascii=False, default=str), flush=True)
                return 0
            except Exception:
                import traceback
                traceback.print_exc()
                return 1


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--utility', type=Path, required=True)
    raise SystemExit(utility(parser.parse_args().utility))
