"""Qt主线程调度与统一工程工具适配，取消后排队动作失效；AI协作草稿，责任工程师待确认。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: qt_ui/studio_bridge.py
from __future__ import annotations

import copy
import threading
import time
from PySide6.QtCore import QObject, Signal, Slot

JOB_SCHEMA = {'type': 'function', 'function': {
    'name': 'studio_job', 'description': '启动、检查或取消Qt工程任务。执行结果须查询终态及日志。',
    'parameters': {'type': 'object', 'properties': {
        'action': {'type': 'string', 'enum': ['start', 'status', 'cancel', 'history']},
        'operation': {'type': 'string', 'enum': ['sync', 'check', 'test', 'diagnose', 'run', 'kpi', 'sdw', 'parse_log', 'probe_distances', 'trace_diff', 'a2l', 'unit_test', 'zone', 'capture_preflight', 'board_prepare']},
        'job_id': {'type': 'string'}, 'arguments': {'type': 'object'}}, 'required': ['action']}}}


class QtStudioBridge(QObject):
    """后台通过排队信号访问UI，耗时作业始终交给统一任务服务。"""

    requested = Signal(object)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 __init__。
    def __init__(self, window, jobs):
        """绑定所属窗口和任务服务，禁止全局Tk桥接串用。"""
        super().__init__(window)
        self.window, self.jobs = window, jobs
        self.closed = threading.Event()
        self._owner = threading.get_ident()
        from workflow_runner import WorkflowService, WorkflowStore
        from project_context import state_dir, workspace
        self.workflows = WorkflowService(
            WorkflowStore(state_dir() / 'workflow_runs', public_root=workspace()), self.workflow_registry)
        self.requested.connect(self._execute)

    # 来源比对定位到 close，项目维护署名为阙华庭（Quehuating）。
    def close(self):
        """关闭后队列请求统一失败，后台等候者及时退出。"""
        self.closed.set()
        self.workflows.close()

    # 阙华庭（Quehuating）维护核对点，关联实现 _execute。
    @Slot(object)
    def _execute(self, request):
        """在执行前检查停止、时限和窗口归属，避免迟到操作。"""
        if (self.closed.is_set() or request['cancel'].is_set() or
                time.monotonic() >= request['deadline']):
            request['result'] = {'success': False, 'error': '请求已取消或窗口已关闭'}
        else:
            try:
                request['result'] = request['operation']()
            except Exception as error:
                request['result'] = {'success': False, 'error': str(error)}
        request['done'].set()

    # 阙华庭（Quehuating）维护核对点，关联实现 call。
    def call(self, operation, stop, timeout=10):
        """等待一次短UI操作，超时取消尚未开始的动作。"""
        public_request = {'operation': operation, 'cancel': stop, 'done': threading.Event(),
                   'deadline': time.monotonic() + timeout, 'result': None}
        if threading.get_ident() == self._owner:
            self._execute(public_request)
        else:
            self.requested.emit(public_request)
        while not public_request['done'].wait(.05):
            if stop.is_set() or self.closed.is_set() or time.monotonic() >= public_request['deadline']:
                public_request['deadline'] = 0
                return {'success': False, 'error': 'Qt请求已取消或超时'}
        return public_request['result']

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 workflow_registry。
    def workflow_registry(self, stop, captured=None):
        """流程工具绑定原工程，后台线程不依赖后续设置文件的变化。"""
        from agent_tools import TOOL_REGISTRY
        from project_context import project_request
        fixed = captured or self.call(lambda: {'settings': copy.deepcopy(self.window._settings)}, stop)
        selected = (fixed.get('settings') or {}).get('repo')
        # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 bind。
        def bind(tool):
            """每次工具调用核对窗口工程并进入相同文件根上下文。"""
            # 来源比对定位到 execute，项目维护署名为阙华庭（Quehuating）。
            def execute(**arguments):
                """拒绝旧工程请求，随后调用原工具实现。"""
                check = self.call(lambda: {'success': self.window._settings.get('repo') == selected}, stop)
                if not check.get('success'):
                    return {'success': False, 'error': '工程已切换或请求已停止'}
                with project_request(selected):
                    return tool(**arguments)
            return execute
        return {**{name: bind(tool) for name, tool in TOOL_REGISTRY.items()},
                **self.registry(stop, fixed)}

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 registry。
    def registry(self, stop, captured=None):
        """绑定请求时工程，切工程后拒绝旧请求继续启动任务。"""
        captured = captured or self.call(lambda: {'success': True, 'settings': copy.deepcopy(self.window._settings),
            'session_id': getattr(self.window._ai_panel._session, 'session_id', ''),
            'task_id': getattr(self.window._ai_panel._session, 'task_id', '')}, stop)
        settings = captured.get('settings') or {}
        repo = settings.get('repo')

        # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 current。
        def current(operation):
            """每次访问UI前复核当前工程，保护跨会话操作。"""
            # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 checked。
            def checked():
                """只在工程仍匹配时执行已登记操作。"""
                if self.window._settings.get('repo') != repo:
                    return {'success': False, 'error': '工程已切换，请在新工程重新发起任务'}
                return operation()
            return self.call(checked, stop)

        # 来源比对定位到 inspect，项目维护署名为阙华庭（Quehuating）。
        def inspect(page='01', detail='summary', query='', offset=0, limit=100):
            """读取Qt真实队列、任务、工程与停驻状态。"""
            return current(lambda: self._inspect(str(page), detail))

        # 来源比对定位到 operate，项目维护署名为阙华庭（Quehuating）。
        def operate(page, operation, arguments=None):
            """只执行已列出的Qt页面操作，输入映射沿用现有控件方法。"""
            return current(lambda: self._operate(str(page), operation, arguments or {}))

        # 来源比对定位到 job，项目维护署名为阙华庭（Quehuating）。
        def job(action, operation='', job_id='', arguments=None):
            """与手动按钮共用任务服务，启动时固定工程配置。"""
            if stop.is_set() or self.closed.is_set():
                return {'success': False, 'error': '请求已停止'}
            checked = current(lambda: {'success': True})
            if not checked.get('success'):
                return checked
            if action == 'history':
                return {'success': True, 'jobs': self.jobs.history(repo)}
            if action == 'status':
                return self.jobs.status(job_id, expected_repo=repo)
            if action == 'cancel':
                return self.jobs.cancel(job_id, expected_repo=repo)
            if action == 'start':
                return current(lambda: self.jobs.start(operation, settings, arguments))
            return {'success': False, 'error': '未知任务动作'}

        # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 catalog。
        def catalog(page=''):
            """返回当前实际可执行能力及参数示例。"""
            return {'success': True, 'ui': 'qt', 'pages': {
                '01': ['add_files', 'clear_files', 'start', 'stop'],
                '02': ['log_tail'], '03': ['pause', 'continue', 'next', 'step', 'finish', 'stop', 'add_watch'],
                '05': ['sync', 'check', 'test', 'diagnose']},
                'jobs': JOB_SCHEMA['function']['parameters'],
                'examples': {'sdw': {'ax': 0, 'ay': 0, 'bx': 3, 'by': 4, 'unit': 'mm'},
                             'parse_log': {'path': '日志绝对路径'},
                             'probe_distances': {'dbc': 'DBC绝对路径', 'source': 'ASC文件或目录', 'distance_source': 'internal'},
                             'trace_diff': {'baseline': '基线记录路径', 'candidate': '候选记录路径', 'tolerance': 0},
                             'unit_test': {'modules': ['tools.studio.application.tests.test_sdw_calculator']}}}

        # 来源比对定位到 workflow，项目维护署名为阙华庭（Quehuating）。
        def workflow(**arguments):
            """绑定当前工程会话启动或恢复现有只读流程，保留手动专用限制。"""
            import hashlib
            identity = hashlib.sha256(str(repo).encode('utf-8')).hexdigest()[:16]
            if arguments.get('action') == 'start' and arguments.get('kind') == 'studio_inspection' and not arguments.get('pages'):
                arguments['pages'] = ['01', '03', '05']
            checked = current(lambda: {'success': True})
            if not checked.get('success'):
                return checked
            return self.workflows.tool(**arguments, project_id=identity,
                registry_factory=lambda task_stop: self.workflow_registry(task_stop, captured),
                session_id=captured.get('session_id', ''), task_id=captured.get('task_id', ''))

        # 来源比对定位到 project，项目维护署名为阙华庭（Quehuating）。
        def project(view='summary', offset=0, limit=50):
            """返回当前工程已核验状态，分页参数仅接受有界整数。"""
            if type(offset) is not int or type(limit) is not int or offset < 0 or not 1 <= limit <= 100:
                return {'success': False, 'error': '分页参数无效'}
            return current(lambda: {'success': True, 'repo': repo,
                'settings': copy.deepcopy(settings), 'diagnosis': copy.deepcopy(self.window._last_report),
                'task': captured.get('task_id', ''), 'session': captured.get('session_id', '')})

        # 来源比对定位到 files，项目维护署名为阙华庭（Quehuating）。
        def files():
            """从同一Qt队列读取文件，保证AI和手动执行输入一致。"""
            return current(lambda: {'success': True,
                'asc_files': [str(path) for path in self.window._bench_panel._asc_files]})

        return {'studio_inspect': inspect, 'studio_operate': operate,
                'studio_capabilities': catalog, 'studio_job': job, 'list_asc_files': files,
                'studio_workflow': workflow, 'studio_project': project}

    # 来源比对定位到 _inspect，项目维护署名为阙华庭（Quehuating）。
    def _inspect(self, page, detail):
        """返回内存状态，长列表和磁盘读取由后台接口负责。"""
        if page == '01':
            public_state = {'files': [str(path) for path in self.window._bench_panel._asc_files],
                     'process_running': self.jobs.busy()}
        elif page == '02':
            return self.jobs.status(expected_repo=self.window._settings.get('repo'))
        elif page == '03':
            public_debug = self.window._debug_page
            public_state = {'state': public_debug._debug_state, 'inferior_stopped': public_debug._inferior_stopped,
                     'location': public_debug._stop_location, 'watch_values': dict(public_debug._last_values),
                     'call_stack': copy.deepcopy(public_debug._public_stopped_context['call_stack']),
                     'locals': copy.deepcopy(public_debug._public_stopped_context['locals']),
                     'breakpoints': copy.deepcopy(public_debug._breakpoints),
                     'command_error': copy.deepcopy(public_debug._command_error)}
        elif page == '05':
            public_state = dict(self.window._settings)
        else:
            return {'success': False, 'error': 'Qt尚未提供此页面接口，请查看studio_capabilities'}
        return {'success': True, 'page': page, 'state': public_state}

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _operate。
    def _operate(self, page, operation, arguments):
        """复用Qt按钮的实际执行方法，不绕过调试停驻门禁。"""
        if page == '05' and operation in ('sync', 'check', 'test', 'diagnose'):
            return self.jobs.start(operation, self.window._settings, arguments)
        if page == '01':
            bench = self.window._bench_panel
            if operation == 'start':
                return self.window.start_engine_job()
            if operation == 'stop':
                return self.jobs.cancel()
            if operation == 'clear_files':
                bench._clear_asc_queue()
            elif operation == 'add_files':
                bench.add_asc_files(arguments.get('files', []))
            else:
                return {'success': False, 'error': '未知队列操作'}
            return self._inspect(page, 'summary')
        if page == '03' and operation == 'add_watch':
            public_debug = self.window._debug_page
            public_key = arguments.get('key')
            if not isinstance(public_key, str) or not public_key.strip():
                return {'success': False, 'error': '请提供变量完整名称'}
            public_directory = public_debug._variable_directory
            if public_directory is None or public_key not in public_directory.items:
                return {'success': False, 'error': '变量不在当前已加载目录中'}
            public_debug.add_watch_variable(public_key, plot=bool(arguments.get('plot', False)))
            return {'success': public_key in public_debug._watch_keys, 'key': public_key}
        if page == '03' and operation in ('pause', 'continue', 'next', 'step', 'finish', 'stop'):
            debug = self.window._debug_page
            if not debug._is_running():
                return {'success': False, 'error': '当前没有源码调试会话'}
            if operation in ('next', 'step', 'finish') and not debug._inferior_stopped:
                return {'success': False, 'error': '请先暂停目标'}
            debug._send_debug_command(operation)
            return {'success': True, 'operation_status': 'accepted'}
        return {'success': False, 'error': '未知Qt操作，请读取studio_capabilities'}
