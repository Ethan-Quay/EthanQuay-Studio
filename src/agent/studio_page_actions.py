"""Studio页面动作适配；复用现有计算/控制器，明确区分接受、完成和失败。

AI协作草稿，责任工程师待确认。此层不执行任意脚本，不更换编译器，不控制硬件。
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: agent/studio_page_actions.py
from dataclasses import asdict
import json
import math
from pathlib import Path


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 integer。
def integer(value, minimum=0, maximum=0xFFFFFFFF):
    """验证整数索引/时间，拒绝布尔、负值及隐式字符串转换。"""
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f'需为{minimum}至{maximum}的整数')
    return value


# 阙华庭（Quehuating）维护核对点，关联实现 finite。
def finite(value):
    """输入必须是有限数值，不把nan或字符串当作有效安装参数。"""
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError('需为有限数值')
    return value


class PageActions:
    """按固定页面编号调用明确的方法，返回可核验的状态和证据。"""

    # 来源比对定位到 _idle，项目维护署名为阙华庭（Quehuating）。
    def _idle(self):
        """活动主作业或硬件采集期间禁止改写本次输入配置。"""
        s = self.studio
        if s.process is not None or getattr(getattr(s, 'board_console', None), 'worker', None) is not None:
            raise ValueError('作业或硬件采集正在运行，先停止再修改输入/配置')

    # 阙华庭（Quehuating）维护核对点，关联实现 _file。
    def _file(self, value, suffixes):
        """显式输入须存在且为预期数据类型，不执行传入路径。"""
        if not isinstance(value, str) or not value.strip():
            raise ValueError('必须提供非空文件路径')
        path = Path(value).expanduser().resolve()
        if not path.is_file() or path.suffix.lower() not in suffixes:
            raise ValueError('输入文件不存在或格式不支持：'+str(path))
        return path

    # 来源比对定位到 _output，项目维护署名为阙华庭（Quehuating）。
    def _output(self, value):
        """导出固定到受保护源码外的新文件，已有结果不能覆盖。"""
        from project_context import workspace
        from engineering_paths import check_export_path
        path = check_export_path(value, workspace())
        if path.exists():
            raise FileExistsError('输出已存在，请选择新文件名：'+str(path))
        return path

    # 来源比对定位到 _ok，项目维护署名为阙华庭（Quehuating）。
    def _ok(self, page, **extra):
        """同步操作返回状态快照，异步操作另外标记accepted。"""
        return {**self._inspect(page, 'summary'), 'operation_status': 'completed', **extra}

    # 阙华庭（Quehuating）维护核对点，关联实现 _start_job。
    def _start_job(self, operation, kpi=False):
        """预检后调用既有作业入口；只返回accepted，不以进程启动冒充测试通过。"""
        self._idle()
        s = self.studio
        if operation in ('run', 'kpi'):
            if not s.files:
                raise ValueError('01页尚无ASC输入')
            for path in s.files:
                self._file(str(path), {'.asc'})
            self._file(s.dbc.get(), {'.dbc'})
        from project_context import workspace
        from engineering_paths import check_export_path
        check_export_path(Path(s.output.get())/'agent-preflight.json', workspace())
        if operation in ('test', 'check') or (operation == 'run' and s.run_mode.get() != 'kpi_direct'):
            from sim_app import require_current_host
            require_current_host(s.repo.get())
        previous = s.job
        if kpi:
            s._start_kpi()
        else:
            s._start(operation)
        if s.process is None or s.job == previous:
            raise ValueError('页面未启动新作业，请查看02运行日志和页面提示')
        return {'success': True, 'operation_status': 'accepted', 'job': str(s.job),
                'pid': s.process.pid, 'status_file': str(Path(s.job)/'status.json'),
                'next': 'studio_inspect 02 full读取作业终态，不能将accepted称为成功完成'}

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _page_01。
    def _page_01(self, operation, args):
        """管理ASC队列及真实作业，不修改原日志。"""
        s = self.studio
        if operation == 'start':
            return self._start_job('run')
        if operation == 'stop':
            if s.process is None:
                raise ValueError('当前无活动回灌任务')
            if s.debug_control_path:
                if not s._debug_control('stop'):
                    raise ValueError(s.debug_status.get())
            else:
                s._cancel()
                if '取消' not in s.state.get():
                    raise ValueError('取消操作未确认')
            return self._ok('01', operation_status='accepted', next='读取02页等待cancelled/completed终态')
        self._idle()
        if operation == 'add_files':
            paths = [self._file(path, {'.asc'}) for path in args['paths']]
            s._add(paths)
        elif operation == 'clear_files':
            s._clear()
        elif operation == 'remove_files':
            indexes = {integer(i, 0, len(s.files)-1) for i in args['indexes']}
            s.files = [p for i, p in enumerate(s.files) if i not in indexes]
            s._render_files()
        return self._ok('01')

    # 阙华庭（Quehuating）维护核对点，关联实现 _page_02。
    def _page_02(self, operation, args):
        """从当前实际job读取尾部日志；没有作业明确返回无数据。"""
        if not self.studio.job:
            raise ValueError('当前尚无作业日志')
        return self._ok('02', log_tail=self._tail(self.studio.job, args.get('lines', 80)))

    # 来源比对定位到 _trace，项目维护署名为阙华庭（Quehuating）。
    def _trace(self):
        """只有加载了真实记录才开放取样，不从当前DLL伪造过去。"""
        path = self.studio.debug_trace_path
        if not path or not Path(path).is_file():
            raise ValueError('03页尚未加载诊断记录，先load_trace或执行ASC')
        return self.studio._debug_reader()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _keys。
    def _keys(self, keys, numeric=False):
        """核对变量目录和类型，所有key有效后才改监视/曲线。"""
        definitions = self.studio.debug_definitions
        for key in keys:
            if key not in definitions:
                raise ValueError('变量key不存在：'+key)
            if numeric and definitions[key].kind == 'text':
                raise ValueError('容器不能用于数值曲线或条件：'+key)
        return keys

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _page_03。
    def _page_03(self, operation, args):
        """完成历史载入、分页变量检索、真实取样和时间轴控制闭环。"""
        s = self.studio
        if operation == 'compare':
            return self._start_comparison(args)
        if operation == 'compare_result':
            state = self._comparison_state()
            variables = list(getattr(self, '_agent_diff_variables', {}).items())
            offset, limit = args.get('offset', 0), args.get('limit', 100)
            return {'success': True, 'comparison': state, 'variables': dict(variables[offset:offset+limit]),
                    'pagination': {'offset': offset, 'limit': limit, 'total': len(variables)}}
        if operation in ('measure', 'clear_measure', 'set_view', 'reset_view', 'set_follow'):
            with self._trace() as reader:
                bounds = reader.bounds()
                if not bounds['frames']:
                    raise ValueError('记录尚无样本')
            if operation == 'measure':
                s.debug_measure_a_ms, s.debug_measure_b_ms = args['a_ms'], args['b_ms']
                s._debug_measure_cache = None
                s._debug_measure_marks = None
                with s._debug_reader() as reader:
                    s._studio_draw_measurement(reader, s.debug_definitions)
            elif operation == 'clear_measure':
                s._debug_measure_clear()
            elif operation == 'set_view':
                first, last = args['first_ms'], args['last_ms']
                if not bounds['first_ms'] <= first < last <= bounds['last_ms']:
                    raise ValueError('视窗需位于记录范围内且first_ms小于last_ms')
                s.debug_view_first_ms, s.debug_view_last_ms = first, last
                s.debug_plot_cache = None
                s._debug_redraw_view()
            elif operation == 'reset_view':
                s._debug_curve_zoom_reset()
            else:
                s._debug_set_follow(args['enabled'])
            return self._ok('03')
        if operation == 'load_trace':
            self._idle()
            path = self._file(args['path'], {'.sqlite3'})
            from trace_store import TraceReader
            with TraceReader(path) as reader:
                reader.bounds()
            s.debug_control_path = None
            if not s._attach_debug_trace(path, select=False):
                raise ValueError(s.debug_status.get())
            s.last_output = path.parent
            return self._ok('03')
        if operation == 'variables':
            return self._inspect('03', 'full', args.get('query', ''), args.get('offset', 0), args.get('limit', 100))
        if operation in ('sample', 'curve', 'events'):
            with self._trace() as reader:
                if operation == 'events':
                    first, last = args.get('first_ms', 0), args.get('last_ms', 0xFFFFFFFF)
                    if last < first:
                        raise ValueError('事件时间窗口反向')
                    return {'success': True, 'trace': str(reader.path), 'events': reader.events(first, last, limit=args.get('limit', 100))}
                keys = self._keys(args['keys'])
                if any(key not in reader.key_indexes for key in keys):
                    raise ValueError('所选变量未录入当前记录，不能用当前DLL值替代')
                if operation == 'curve':
                    rows = reader.curve(keys, args['first_ms'], args['last_ms'], max_points=args.get('max_points', 500))
                    return {'success': True, 'trace': str(reader.path), 'keys': keys, 'points': rows,
                            'sampled': True, 'note': '有界抽样曲线，不能据此证明全量无极值/无退化'}
                sample = reader.at(args.get('milliseconds', s.debug_cursor_ms), keys=keys)
                if sample is None:
                    raise ValueError('游标之前没有记录样本')
                values = sample['values']
                return {'success': True, 'trace': str(reader.path), 'seq': sample['seq'], 'time_ms': sample['time_ms'],
                        'values': {key: {'value': values.get(key), 'status': values.status(key) if hasattr(values, 'status')
                                         else 'recorded' if values.get(key) is not None else 'missing'} for key in keys}}
        if operation in ('continue', 'pause', 'step', 'run_all') and s.process is not None:
            if not s._debug_control(operation):
                raise ValueError(s.debug_status.get())
            return self._ok('03', operation_status='accepted', mode='live_engine')
        if operation in ('seek', 'latest', 'next_event', 'continue', 'pause', 'step', 'run_all'):
            with self._trace() as reader:
                if not reader.bounds()['frames']:
                    raise ValueError('诊断记录尚无样本')
            if operation == 'seek':
                s._debug_seek(args['milliseconds'])
            elif operation == 'latest':
                s._debug_latest()
            elif operation == 'next_event':
                if not s.debug_event_times:
                    raise ValueError('当前记录无事件')
                s._debug_next_event()
            else:
                sent = s._debug_control(operation) if s.process is not None else s._history_command(operation)
                if not sent:
                    raise ValueError(s.debug_status.get())
                return self._ok('03', operation_status='accepted' if s.process else 'completed',
                                mode='live_engine' if s.process else 'recorded_history')
        elif operation == 'set_speed':
            speed = args['speed']
            if s.process is not None:
                from control_channel import send_control_command
                if not s.debug_control_path:
                    raise ValueError('当前作业无可控回放通道')
                send_control_command(s.debug_control_path, playback_speed=speed)
            s.debug_speed.set('极速' if speed == 0 else str(speed)+'x')
        elif operation == 'set_condition':
            key = self._keys([args['key']], numeric=True)[0]
            from control_channel import parse_condition
            condition = parse_condition({'key': key, 'op': args['operator'], 'value': args['value']})
            if not condition:
                raise ValueError('无效断点条件')
            if s.process is not None and not s._debug_control('configure', condition):
                raise ValueError(s.debug_status.get())
            s.debug_condition.set(condition['text'])
            s.debug_condition_key.set(s._variable_display(key))
            s.debug_condition_op.set(args['operator'])
            s.debug_condition_value.set(str(args['value']))
            if s.process is None:
                s._debug_set_condition()
            else:
                s._update_breakpoint_status({'state': s.debug_control_state, 'condition': condition})
        elif operation == 'clear_condition':
            if s.process is not None and not s._debug_control('configure', None):
                raise ValueError(s.debug_status.get())
            if s.process is None:
                s._debug_clear_condition()
            else:
                s.debug_condition.set('')
                s.debug_condition_key.set('')
                s.debug_condition_value.set('')
                s._update_breakpoint_status({'state': s.debug_control_state, 'condition': None})
        elif operation == 'add_variable':
            self._keys([args['key']])
            s._debug_add_keys([args['key']])
            s._debug_rerender_tree()
        elif operation == 'remove_variable':
            key = self._keys([args['key']])[0]
            s.debug_watch_keys = [k for k in s.debug_watch_keys if k != key]
            s.debug_curve_keys = [k for k in s.debug_curve_keys if k != key]
            s.debug_watch_explicit_empty = not bool(s.debug_watch_keys)
            s._debug_sync_watch_list()
            s._debug_rerender_tree()
        elif operation == 'clear_variables':
            s._debug_clear_variables()
        elif operation == 'set_curves':
            keys = self._keys(args['keys'], numeric=True)
            for i, variable in enumerate(s._debug_curve_vars()):
                variable.set(s._variable_display(keys[i]) if i < len(keys) else '')
            s._debug_update_curves()
        return self._ok('03')


    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _comparison_state。
    def _comparison_state(self):
        """主线程消费后台差分结果，只返回有界摘要；完整差异另行分页。"""
        import queue
        state = getattr(self, '_agent_diff_state', {'status': 'idle'})
        channel = getattr(self, '_agent_diff_queue', None)
        if state.get('status') == 'running' and channel is not None:
            try:
                summary, error = channel.get_nowait()
            except queue.Empty:
                return dict(state)
            if error is not None:
                state = {**state, 'status': 'failed', 'error': error}
            else:
                self._agent_diff_variables = summary.pop('variables', {})
                for key in ('missing_in_baseline', 'missing_in_candidate'):
                    items = summary.get(key, [])
                    summary[key+'_count'] = len(items)
                    summary[key] = items[:50]
                state = {**state, 'status': 'completed', 'summary': summary}
                self.studio.last_diff = Path(state['output'])
            self._agent_diff_state = state
        return dict(state)

    # 来源比对定位到 _start_comparison，项目维护署名为阙华庭（Quehuating）。
    def _start_comparison(self, args):
        """复用共享差分算法在线程中计算；主线程检查输入和输出，任务状态可轮询。"""
        import queue
        import threading
        from trace_store import TraceReader
        if self._comparison_state().get('status') == 'running' or getattr(self.studio, '_debug_diff_running', False):
            raise ValueError('已有差分作业运行中，请先读取终态')
        baseline = self._file(args['baseline'], {'.sqlite3'})
        candidate = self._file(args['candidate'], {'.sqlite3'})
        for path in (baseline, candidate):
            with TraceReader(path) as reader:
                reader.bounds()
        output = self._output(args['output'])
        channel = queue.Queue()
        self._agent_diff_queue = channel
        self._agent_diff_variables = {}
        self._agent_diff_state = {'status': 'running', 'output': str(output),
                                  'baseline': str(baseline), 'candidate': str(candidate)}
        tolerance, max_rows = args.get('tolerance', 0.0), args.get('max_rows', 100000)

        # 阙华庭（Quehuating）维护核对点，关联实现 compare。
        def compare():
            """工作线程只读记录并写新报告，不访问Tk对象；失败通过队列保留。"""
            try:
                from diagnostic_diff import compare_traces
                channel.put((compare_traces(baseline, candidate, output, tolerance=tolerance, max_rows=max_rows), None))
            except Exception as exc:
                channel.put((None, str(exc)))
        threading.Thread(target=compare, daemon=True, name='studio-agent-trace-diff').start()
        return {'success': True, 'operation_status': 'accepted', 'comparison': dict(self._agent_diff_state),
                'next': 'studio_operate 03 compare_result轮询终态与分页差异；人工停止请求不会中断已开始的差分'}

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _page_04。
    def _page_04(self, operation, args):
        """返回页面实际覆盖文字，保留S1级别和来源限定。"""
        return self._ok('04')

    # 来源比对定位到 _page_05，项目维护署名为阙华庭（Quehuating）。
    def _page_05(self, operation, args):
        """工具路径由人设置；AI仅能改已校验任务字段和启动限定作业。"""
        if operation == 'refresh_health':
            health = getattr(self.studio, 'project_health', None)
            if health is None or not health.refresh():
                raise ValueError('工程健康检测入口不可用')
            return {**self._inspect('05', 'summary'), 'operation_status': 'accepted',
                    'next': 'studio_inspect 05读取health.status和诊断依据'}
        if operation in ('check', 'test', 'sync', 'diagnose'):
            return self._start_job(operation)
        self._idle()
        s = self.studio
        if operation == 'set':
            values = args['values']
            if 'dbc' in values:
                self._file(values['dbc'], {'.dbc'})
            if 'kpi_config' in values:
                self._file(values['kpi_config'], {'.ini'})
            if 'output' in values:
                from engineering_paths import check_export_path
                from project_context import workspace
                check_export_path(Path(values['output'])/'preflight', workspace())
            for key, value in values.items():
                getattr(s, key).set(value)
            s._update_run_caption()
        elif operation == 'save':
            s._save()
        return self._ok('05')

    # 来源比对定位到 _page_06，项目维护署名为阙华庭（Quehuating）。
    def _page_06(self, operation, args):
        """严格验证输出key，避免normalize隐式回退成另一组输出。"""
        self._idle()
        keys = args['outputs']
        if set(keys)-set(self.studio.export_vars):
            raise ValueError('未知输出key：'+str(set(keys)-set(self.studio.export_vars)))
        self.studio._set_outputs(keys, args.get('preset', 'AI草稿'))
        return self._ok('06')

    # 来源比对定位到 _page_07，项目维护署名为阙华庭（Quehuating）。
    def _page_07(self, operation, args):
        """尊重direct/simulation路径，返回真实KPI结果而非只有行数。"""
        s = self.studio
        if operation == 'start':
            return self._start_job('kpi' if s.kpi_mode.get() == 'direct' else 'run', kpi=True)
        self._idle()
        if operation == 'configure':
            values = args['values']
            if 'config' in values:
                from pdc_kpi import load_config
                load_config(self._file(values['config'], {'.ini'}))
            mapping = {'config': s.kpi_config, 'system': s.kpi_system, 'road': s.kpi_road,
                       'obstacle': s.kpi_obstacle, 'source': s.kpi_source, 'mode': s.kpi_mode}
            for key, value in values.items():
                mapping[key].set(value)
        elif operation == 'load_results':
            path = self._file(args['path'], {'.json'})
            if path.name != 'batch_kpi_summary.json':
                raise ValueError('必须选择batch_kpi_summary.json')
            data = json.loads(path.read_text(encoding='utf-8'))
            if not isinstance(data.get('results'), list):
                raise ValueError('KPI摘要缺少results')
            s._load_kpi(path.parent)
        return self._ok('07')

    # 阙华庭（Quehuating）维护核对点，关联实现 _page_08。
    def _page_08(self, operation, args):
        """有界读取当前结果，或把诊断结果交给03，不启动外部程序。"""
        s = self.studio
        if operation == 'load_trace':
            return self._page_03('load_trace', args)
        if operation == 'refresh':
            s._studio_refresh_results()
            return self._inspect('08', 'full')
        path = self._file(args['path'], {'.json', '.txt', '.log', '.csv', '.md'})
        if s.last_output is None or not path.is_relative_to(Path(s.last_output).resolve()):
            raise ValueError('仅允许读取当前结果目录内的产物')
        if path.stat().st_size > 128*1024:
            raise ValueError('结果文件超过128KB，请使用对应页面分页接口')
        return {'success': True, 'path': str(path), 'content': path.read_text(encoding='utf-8', errors='replace')}

    # 阙华庭（Quehuating）维护核对点，关联实现 _page_09。
    def _page_09(self, operation, args):
        """仅离线板载记录自动化；硬件前置条件可读，不自动连接实车。"""
        s = self.studio
        p = s.board_console
        if operation == 'import_files':
            return self._page_01('add_files', args)
        if operation == 'capture_preflight':
            return self._ok('09', hardware_ready=False, reason='硬件/32项生产者及车型验证需单独验收',
                            a2l_exists=Path(s.board_a2l.get()).is_file(), dbc_exists=Path(s.board_dbc.get()).is_file())
        if p.worker is not None:
            raise ValueError('硬件采集中不允许切换离线记录')
        if operation == 'load_recording':
            path = self._file(args['path'], {'.asc'})
            self._file(p.dbc_var.get(), {'.dbc'})
            p.load_recording(path)
            if p.source_mode != 'loading':
                raise ValueError(p.status_var.get())
            return self._ok('09', operation_status='accepted', next='读取09页source_mode和status确认加载完成')
        if p.recording is None or p.source_mode != 'offline':
            raise ValueError('需先加载离线ASC记录')
        if operation == 'seek':
            p.show_time(args['seconds'])
        elif operation == 'play':
            p.play()
        elif operation == 'pause':
            p.pause()
        elif operation == 'step':
            p.step()
        return self._ok('09')

    # 阙华庭（Quehuating）维护核对点，关联实现 _page_10。
    def _page_10(self, operation, args):
        """车辆草稿先完整构造再应用，保持页面预览与导出使用同一份几何。"""
        import zone_editor as zone
        z = self.studio.zone_editor
        project = z._build_project_from_ui()
        if operation in ('set_vehicle', 'set_probes', 'set_groups'):
            data = zone._project_to_dict(project)
            if operation == 'set_vehicle':
                data['vehicle'].update(args['values'])
            elif operation == 'set_probes':
                previous = {item['name'].upper(): item for item in data['probes']}
                data['probes'] = [dict(item) for item in args['probes']]
                for item in data['probes']:
                    if not all(k in item for k in ('name','x','y','yaw')):
                        raise ValueError('每个探头需显式提供name/x/y/yaw')
                    for key, value in item.items():
                        if key != 'name' and value is not None:
                            finite(value)
                    old = previous.get(item['name'].upper(), {})
                    for key in ('height_std', 'height_low', 'height_high'):
                        if key not in item:
                            item[key] = old.get(key)
                if len({item['name'].upper() for item in data['probes']}) != 12:
                    raise ValueError('探头名称重复')
            else:
                zone.validate_groups(args['groups'])
                data['groups'] = args['groups']
            project = zone._project_from_dict(data)
            z._apply_project_to_ui(project)
        elif operation == 'load_project':
            path = self._file(args['path'], {'.json', '.xlsx'})
            project = zone.load_vehicle_project(path) if path.suffix == '.json' else zone.load_vehicle_project_from_excel(path)
            z._apply_project_to_ui(project)
        elif operation == 'undo':
            z._undo_area_change()
        elif operation in ('auto_generate', 'generate_preview'):
            if operation == 'auto_generate':
                project.groups = zone.generate_area_lines_from_probes(project.probes)
            zone.validate_groups(project.groups)
            z._push_undo_groups()
            z._apply_groups_state(project.groups, redraw=True)
        elif operation == 'export':
            path = self._output(args['path'])
            kind = args['format']
            if path.suffix.lower() != '.'+kind:
                raise ValueError('导出扩展名与format不符')
            path.parent.mkdir(parents=True, exist_ok=True)
            if kind == 'json':
                path.write_text(json.dumps(zone._project_to_dict(project), ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
            elif kind == 'c':
                path.write_text(zone.generate_full_c_code(project), encoding='utf-8')
            elif kind == 'svg':
                zone.render_svg(project.groups, path, project.config)
            else:
                zone.export_upper_computer_excel(project, path)
            return self._ok('10', artifact=str(path), draft=True)
        return self._ok('10')

    # 阙华庭（Quehuating）维护核对点，关联实现 _page_11。
    def _page_11(self, operation, args):
        """距离解析按实际启动状态和结果行确认，不把文件路径当解析成功。"""
        p = self.studio.probe_distance_panel
        if operation == 'cancel':
            if not p._running:
                raise ValueError('\u5f53\u524d\u6ca1\u6709\u8fd0\u884c\u4e2d\u7684\u8ddd\u79bb\u89e3\u6790')
            p.cancel()
            return self._ok('11', operation_status='accepted', job_id=(p._current_job or {}).get('id'),
                            next='\u7b49\u5f8511\u9875running=false\u5e76\u786e\u8ba4status\u4e3acancelled')
        if operation == 'rows':
            result_job = getattr(p, '_result_job', None)
            if not p.results_current():
                raise ValueError('当前解析尚未成功完成；页面保留的旧结果不属于本次输入')
            index = integer(args.get('index', 0), 0, len(p.results)-1)
            result = p.results[index]
            offset, limit = args.get('offset', 0), args.get('limit', 100)
            return {'success': True, 'job_id': result_job.get('id') if result_job else None,
                    'source': str(result.asc_path), 'rows': result.rows[offset:offset+limit],
                    'offset': offset, 'total': len(result.rows)}
        if p._running:
            raise ValueError('距离解析正在运行，先等待完成')
        if operation == 'set_input':
            from probe_distances import get_distance_source_config
            if 'distance_source_var' in args:
                config = get_distance_source_config(args['distance_source_var'])
                if not config.available:
                    raise ValueError('距离源未适配')
            for key, value in args.items():
                getattr(p, key).set(value)
            p._on_source_change()
        elif operation == 'run':
            self._file(p.dbc_var.get(), {'.dbc'})
            if not Path(p.input_var.get()).exists():
                raise ValueError('距离提取输入不存在')
            from engineering_paths import check_export_path
            from project_context import workspace
            output = check_export_path(p.output_var.get(), workspace())
            if output.exists() and (not output.is_dir() or any(output.iterdir())):
                raise FileExistsError('解析输出目录非空，请选择新目录，避免覆盖已有证据')
            p._run()
            if not p._running:
                raise ValueError(p.status_var.get())
            return self._ok('11', operation_status='accepted', next='studio_inspect 11 full等待running=false并读取结果')
        return self._ok('11')

    # 来源比对定位到 _page_12，项目维护署名为阙华庭（Quehuating）。
    def _page_12(self, operation, args):
        """绑定生成输入和现有后台job，未生成/失败不能应用板端。"""
        p = self.studio.a2l_page
        busy = bool(getattr(p, '_job_active', False))
        if operation == 'cancel':
            if not busy:
                raise ValueError('当前无A2L生成作业')
            p.cancel()
            return self._ok('12', operation_status='accepted', job_id=getattr(getattr(p, 'job', None), 'id', None))
        if busy:
            raise ValueError('A2L正在生成，不能修改本次输入')
        if operation == 'autofill':
            p.autofill()
        elif operation == 'set':
            for key, value in args['values'].items():
                p.fields[key].set(value)
            if 'pattern' in args:
                p.pattern.set(args['pattern'])
            if 'full_capture' in args:
                p.current_capture.set(args['full_capture'])
            p._clear_result()
        elif operation == 'start':
            from a2l_runtime import validate_request
            self._output(p.fields['output'].get())
            validate_request(p.request())
            previous = p.job
            p.start()
            if p.job is None or p.job is previous:
                raise ValueError(p.status.get())
            return self._ok('12', operation_status='accepted', next='读取12页running、report和status确认终态')
        return self._ok('12')

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _page_13。
    def _page_13(self, operation, args):
        """先执行共享SDW校验再改页面；导出时保留未舍入结果及单位。"""
        from sdw_calculator import calculate_sdw, result_text
        p = self.studio.sdw_calculator
        if operation == 'reset':
            p.reset()
        elif operation == 'calculate':
            coordinates, unit = args['coordinates'], args.get('unit', p.unit.get())
            calculate_sdw(*(coordinates[k] for k in ('ax','ay','bx','by')), unit)
            for key, value in coordinates.items():
                p.coordinates[key].set(str(value))
            p.unit.set(unit)
            if not p.calculate():
                raise ValueError(p.status.get())
        elif operation == 'export':
            if p.result is None:
                raise ValueError('先calculate，当前没有有效计算结果')
            path = self._output(args['path'])
            if path.suffix.lower() != '.'+args['format']:
                raise ValueError('输出扩展名与format不符')
            text = result_text(p.result) if args['format'] == 'txt' else json.dumps(asdict(p.result), ensure_ascii=False, indent=2)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open('x', encoding='utf-8') as output:
                output.write(text+'\n')
            return self._ok('13', artifact=str(path))
        return self._ok('13')

    # 阙华庭（Quehuating）维护核对点，关联实现 _page_14。
    def _page_14(self, operation, args):
        """关联磁盘printf日志，不把清空显示当删除记录。"""
        s = self.studio
        if operation == 'attach':
            path = self._file(args['trace_path'], {'.sqlite3'})
            from printf_console import PRINTF_FILENAME
            if not path.with_name(PRINTF_FILENAME).is_file():
                raise ValueError('当前记录无配套printf.log，不会重新执行C代码')
            if not s._printf_attach_record(path):
                raise ValueError(s.printf_status.get())
        elif operation == 'open_log':
            path = self._file(args['path'], {'.log', '.txt'})
            s._printf_choose(path, manual=True)
        elif operation == 'clear':
            s._printf_clear()
        return self._ok('14')
