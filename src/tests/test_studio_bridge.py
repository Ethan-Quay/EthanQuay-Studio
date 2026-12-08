"""Studio页面工具真实Tk集成测试；隔离本机配置，不调用真实模型或连接硬件。

核对可观察结果、拒绝反例、历史证据不变，以及后台工具主线程调度/取消。
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_studio_bridge.py
import hashlib
import json
import threading
import time
import unittest
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch

from tests.gui_support import TkTestCase, isolated_studio
from sim_app import Workbench
from trace_store import TraceWriter, Variable
from studio_bridge import StudioBridge, PAGE_DEFINITIONS
from studio_contracts import capabilities
import agent_tools
import relay_client


class StudioBridgeTests(TkTestCase):
    """使用真实Studio控制器而非只验证方法被调用。"""

    def setUp(self):
        """把会话、结果、工程草稿都隔离；真实Tk的回调异常直接使测试失败。"""
        super().setUp()
        scope = isolated_studio()
        self.folder = scope.__enter__()
        self.addCleanup(scope.__exit__, None, None, None)
        self.errors = []
        self.app = Workbench(smoke=True)
        self.app.report_callback_exception = lambda *args: self.errors.append(str(args))
        self.bridge = self.app.ai_workspace._studio_bridge
        self.registry = self.bridge.registry()
        self.root = Path(self.app.output.get()).parent
        self.temp = self.folder / 'bridge-fixtures'
        self.temp.mkdir()
        self.trace = self.temp / 'fixture.sqlite3'
        variables = [Variable('time_ms','调度时间','ms','number','test-scheduler'),
                     Variable('vehicle.speed','车速','km/h','number','test-vehicle'),
                     Variable('flag','状态','','flag','test-vehicle')]
        with TraceWriter(self.trace, variables, {'fixture': True, 'vehicle': 'fixture-only'}) as writer:
            for i in range(21):
                writer.append(i, i*20, {'time_ms': i*20, 'vehicle.speed': None if i==2 else i, 'flag': i>2})
            writer.event(5, 100, 'fixture_event', variable='vehicle.speed', current=5)
        self.digest = hashlib.sha256(self.trace.read_bytes()).hexdigest()
        self.addCleanup(self._close)

    def _close(self):
        """主线程关闭窗口并解除测试属性引用，核对原始历史内容不变。"""
        try:
            self.app._close_debug_reader()
            self.app.destroy()
            self.assertEqual(self.errors, [])
            self.assertEqual(hashlib.sha256(self.trace.read_bytes()).hexdigest(), self.digest)
        finally:
            self.registry = None
            self.bridge = None
            self.app = None

    def inspect(self, page, **kwargs):
        """走绑定到00页的同一注册工具，结果必须可JSON化。"""
        result = self.registry['studio_inspect'](page, **kwargs)
        json.dumps(result, ensure_ascii=False, allow_nan=False)
        self.assertTrue(result['success'], result)
        return result

    def op(self, page, operation, arguments=None, success=True):
        """执行结构化工具请求，真实失败不能被包装为成功。"""
        result = self.registry['studio_operate'](page, operation, arguments or {})
        json.dumps(result, ensure_ascii=False, allow_nan=False)
        self.assertEqual(result['success'], success, result)
        return result

    def load(self):
        """载入真实sqlite记录，保持00页在前台，历史来源不依赖当前DLL。"""
        return self.op('03', 'load_trace', {'path': str(self.trace)})

    def test_close_during_queued_action_does_not_reschedule(self):
        """主线程排队回调关闭桥接后立即退出，不访问已解除的Tk引用。"""
        self.bridge._queue.put(self.bridge.close)
        self.bridge._drain()
        self.assertTrue(self.bridge._closed)
        self.assertIsNone(self.bridge._timer)
        self.assertIsNone(self.bridge.studio)

    def test_all_fourteen_pages_have_real_serializable_state(self):
        """逐页实际读取，A2L/SDW值、Zone几何、覆盖页文字不能是占位。"""
        for page in PAGE_DEFINITIONS:
            with self.subTest(page=page):
                self.assertIn('state', self.inspect(page, detail='full'))
        state = self.inspect('12')['state']
        self.assertEqual(state['fields']['elf'], self.app.a2l_page.fields['elf'].get())
        self.app.sdw_calculator.coordinates['ax'].set('123')
        self.assertEqual(self.inspect('13')['state']['coordinates']['ax'], '123')
        self.assertTrue(self.inspect('04')['state']['content'])
        self.assertEqual(len(self.inspect('10')['state']['probes']), 12)

    def test_trace_loading_samples_curves_events_and_missing_values(self):
        """模型可载入、定位、取样、查曲线/事件，missing保留None。"""
        self.load()
        self.op('03','seek',{'milliseconds': 45})
        sample = self.op('03','sample',{'keys':['vehicle.speed']})
        self.assertEqual(sample['time_ms'],40)
        self.assertIsNone(sample['values']['vehicle.speed']['value'])
        self.assertEqual(sample['values']['vehicle.speed']['status'],'missing')
        curve=self.op('03','curve',{'keys':['vehicle.speed'],'first_ms':0,'last_ms':400,'max_points':5})
        self.assertLessEqual(len(curve['points']),5)
        self.assertEqual(curve['points'][-1][0],400)
        events=self.op('03','events')
        self.assertEqual(events['events'][0]['time_ms'],100)

    def test_workspace_real_tools_pause_continue_and_local_replay(self):
        """仅模拟模型流；真实03操作、失败、01查询在暂停续跑后完整保存并可重看。"""
        page = self.app.ai_workspace
        client = relay_client.RelayClient('https://offline.example.test/v1', 'fixture-test')
        page._client = client
        page._round_budget.set('1')
        page._input_text.insert('1.0', '载入轨迹并检查缺失值，再读取回灌状态')

        def tool_stream(calls):
            """为每次真实工具请求生成唯一ID，避免夹具掩盖非法历史。"""
            events = []
            for index, (call_id, name, arguments) in enumerate(calls):
                events.extend([
                    {'type': 'tool_start', 'index': index, 'id': call_id, 'name': name},
                    {'type': 'tool_args', 'index': index, 'args': json.dumps(arguments)},
                    {'type': 'tool_end', 'index': index},
                ])
            return iter([*events, {'type': 'done'}])

        def reply(text):
            """构造明确结束的模型回复，不建立网络连接。"""
            return iter([{'type': 'content', 'text': text}, {'type': 'done'}])

        def pump():
            """主线程处理真实桥接队列和聊天事件，超时直接判失败。"""
            deadline = time.monotonic() + 10
            while page._streaming and time.monotonic() < deadline:
                self.app.update()
                time.sleep(.01)
            self.app.update()
            self.assertFalse(page._streaming)

        first_calls = [
            ('closure-load', 'studio_operate', {'page': '03', 'operation': 'load_trace',
                                               'arguments': {'path': str(self.trace)}}),
            ('closure-seek', 'studio_operate', {'page': '03', 'operation': 'seek',
                                               'arguments': {'milliseconds': 40}}),
            ('closure-sample', 'studio_operate', {'page': '03', 'operation': 'sample',
                                                 'arguments': {'keys': ['vehicle.speed']}}),
            ('closure-invalid', 'studio_operate', {'page': '03', 'operation': 'invalid-fixture'}),
        ]
        with patch.object(client, 'stream_chat', side_effect=[
                tool_stream(first_calls), reply('已取得缺失值，状态查询尚未完成')]) as model, \
                patch('ai_workspace_page._build_system_prompt', return_value='offline'):
            page._on_send()
            pump()
        self.assertEqual(model.call_count, 2)
        session_id = page._session.session_id
        saved = page._store.load_session(session_id)
        saved.validate_history()
        self.assertEqual(saved.messages[-1]['agent_run']['status'], 'paused')
        self.assertEqual(str(page._continue_btn.cget('state')), 'normal')
        results = [json.loads(m['content']) for m in saved.messages if m['role'] == 'tool']
        self.assertEqual(len(results), 4)
        self.assertTrue(all(result['success'] for result in results[:3]))
        self.assertEqual(results[2]['time_ms'], 40)
        self.assertIsNone(results[2]['values']['vehicle.speed']['value'])
        self.assertEqual(results[2]['values']['vehicle.speed']['status'], 'missing')
        self.assertFalse(results[3]['success'])
        self.assertIn(results[3]['error'], page._chat_text.get('1.0', 'end'))
        self.assertEqual(self.app.debug_cursor_ms, 40)
        page._session = saved
        page._refresh_chat_view()
        self.assertEqual([json.loads(detail[1]) for detail in page._tool_result_details.values()], results)
        page._round_budget.set('3')
        with patch.object(client, 'stream_chat', side_effect=[
                tool_stream([('closure-status', 'studio_inspect', {'page': '01'})]),
                reply('缺失值已保留；回灌状态已读取；无效操作已明确失败。')]) as model, \
                patch('ai_workspace_page._build_system_prompt', return_value='offline'):
            page._continue_btn.invoke()
            pump()
        self.assertEqual(model.call_count, 2)
        saved = page._store.load_session(session_id)
        saved.validate_history()
        self.assertEqual(saved.messages[-1]['agent_run']['status'], 'responded')
        results = [json.loads(m['content']) for m in saved.messages if m['role'] == 'tool']
        self.assertEqual(len(results), 5, '续跑不得重复执行旧工具')
        self.assertTrue(results[-1]['success'])
        self.assertIn('state', results[-1])
        before_replay = saved.path.read_bytes()
        page._session = saved
        page._refresh_chat_view()
        self.assertEqual([json.loads(detail[1]) for detail in page._tool_result_details.values()], results)
        self.assertEqual(len(page._chat_text.tag_ranges('tool-detail-link')), 10)
        self.assertIn('缺失值已保留', page._chat_text.get('1.0', 'end'))
        self.assertEqual(saved.path.read_bytes(), before_replay)
        self.assertEqual(hashlib.sha256(self.trace.read_bytes()).hexdigest(), self.digest)
        self.assertEqual(self.errors, [])

    def test_timeline_monitor_condition_and_step_use_real_controller(self):
        """真实监视/曲线/断点和单步改变页面，源记录字节不变。"""
        self.load()
        self.op('03','clear_variables')
        self.op('03','add_variable',{'key':'vehicle.speed'})
        self.assertIn('vehicle.speed',self.app.debug_watch_keys)
        self.op('03','set_curves',{'keys':['time_ms','vehicle.speed']})
        self.assertEqual(self.app.debug_curve_keys,['time_ms','vehicle.speed'])
        self.op('03','set_condition',{'key':'vehicle.speed','operator':'>=','value':7})
        self.assertEqual(self.app._current_condition()['value'],7)
        self.op('03','set_condition',{'key':'flag','operator':'==','value':True})
        self.assertIs(self.app._current_condition()['value'],True)
        self.op('03','clear_condition')
        self.op('03','seek',{'milliseconds':80})
        self.op('03','step')
        self.assertEqual(self.app.debug_cursor_ms,100)
        self.op('03','set_speed',{'speed':.25})
        self.assertEqual(self.app.debug_speed.get(),'0.25x')
        self.op('03','remove_variable',{'key':'vehicle.speed'})
        self.assertNotIn('vehicle.speed',self.app.debug_watch_keys)

    def test_variable_search_is_paginated_and_returns_units_and_origin(self):
        """变量目录返回实际单位/来源和下一页；未知key拒绝取样。"""
        self.load()
        result=self.op('03','variables',{'query':'vehicle.speed','limit':1})
        self.assertEqual(result['variables'][0]['key'], 'vehicle.speed')
        self.assertTrue(result['variables'][0]['recorded'])
        self.assertEqual(result['variables'][0]['unit'],'km/h')
        self.assertIsNotNone(result['pagination']['next_offset'])
        self.assertIn('origin',result['variables'][0])
        self.op('03','sample',{'keys':['unknown.fixture']},success=False)

    def test_thread_queue_runs_on_owner_without_tk_thread_calls(self):
        """后台请求不使用Tk.after，主线程pump后才执行请求。"""
        ids=[]
        output=[]
        def work():
            """从工具线程请求主线程读取，记录执行线程身份。"""
            output.append(self.bridge.call(lambda bridge: {'success':True,'owner':threading.get_ident()}))
        thread=threading.Thread(target=work);thread.start()
        deadline=time.monotonic()+3
        while thread.is_alive() and time.monotonic()<deadline:
            self.app.update()
            time.sleep(.01)
        thread.join(.1)
        self.assertFalse(thread.is_alive())
        self.assertEqual(output[0]['owner'],threading.get_ident())

    def test_timeout_and_stop_cancel_queued_actions_before_mutation(self):
        """队列超时或用户停止后再pump也不能迟到执行原动作。"""
        effects=[];output=[]
        def work():
            """故意不pump，等待工具超时。"""
            output.append(self.bridge.call(lambda bridge:effects.append('bad'),timeout=.02))
        thread=threading.Thread(target=work);thread.start();thread.join(.2)
        self.assertFalse(thread.is_alive())
        self.app.update()
        self.assertFalse(output[0]['success'])
        self.assertEqual(effects,[])
        stop=threading.Event();stop.set()
        registry=self.bridge.registry(stop)
        denied=registry['studio_operate']('01','clear_files',{})
        self.assertFalse(denied['success'])

    def test_full_argument_validation_is_atomic(self):
        """含未知字段、字符串布尔/数字和非法输出时不部分更新页面。"""
        old=self.app.run_mode.get()
        self.op('05','set',{'values':{'run_mode':'newlog','timeout':-1}},success=False)
        self.assertEqual(self.app.run_mode.get(),old)
        self.op('06','set',{'outputs':['unknown-output']},success=False)
        self.op('12','set',{'values':{},'full_capture':'false'},success=False)
        self.op('03','seek',{'milliseconds':True},success=False)
        self.op('01','write_anything',{},success=False)

    def test_queue_asc_files_are_live_and_missing_input_is_not_partly_added(self):
        """发送后ASC队列变化也能读到，混合不存在输入全批拒绝。"""
        asc=self.temp/'actual.asc';asc.write_text('base hex timestamps absolute\n',encoding='utf-8')
        self.op('01','add_files',{'paths':[str(asc)]})
        self.assertEqual(self.registry['list_asc_files']()['asc_files'],[str(asc.resolve())])
        self.op('01','add_files',{'paths':[str(asc),str(self.temp/'missing.asc')]},success=False)
        self.assertEqual(len(self.app.files),1)
        self.op('01','remove_files',{'indexes':[0]})
        self.assertEqual(self.app.files,[])

    def test_background_start_returns_accepted_and_refusal_is_failure(self):
        """使用真实启动控制器和job文件，隔离子进程，失败不返回假成功。"""
        from sim_runtime import home
        asc=self.temp/'input.asc';asc.write_text('base hex timestamps absolute\n',encoding='utf-8')
        self.op('01','add_files',{'paths':[str(asc)]})
        self.op('05','set',{'values':{'dbc':str(home()/'assets/PUBLIC_TARGET_Log.dbc'),'run_mode':'kpi_direct'}})
        with patch('studio_bridge.messagebox.askyesno',return_value=False):
            result=self.op('01','start',success=False)
        self.assertTrue(result['cancelled'])
        self.assertIsNone(self.app.process)
        with patch('studio_bridge.messagebox.askyesno',return_value=True), patch('sim_app._spawn_owned_process_tree') as process:
            process.return_value.pid=12345
            result=self.op('01','start')
        self.assertEqual(result['operation_status'],'accepted')
        job=json.loads((self.app.job/'job.json').read_text(encoding='utf-8'))
        self.assertEqual(job['operation'],'kpi')
        self.app.process=None

    def test_sdw_math_export_and_refusal_preserve_evidence(self):
        """已知3-4-5计算和导出回读正确；拒绝时磁盘无文件。"""
        args={'coordinates':{'ax':0,'ay':0,'bx':3,'by':4},'unit':'mm'}
        result=self.op('13','calculate',args)
        self.assertEqual(result['state']['result']['distance'],5)
        dest=Path(self.app.output.get())/'sdw.json'
        with patch('studio_bridge.messagebox.askyesno',return_value=False):
            self.op('13','export',{'path':str(dest),'format':'json'},success=False)
        self.assertFalse(dest.exists())
        with patch('studio_bridge.messagebox.askyesno',return_value=True):
            self.op('13','export',{'path':str(dest),'format':'json'})
        self.assertEqual(json.loads(dest.read_text(encoding='utf-8'))['distance'],5)
        self.op('13','calculate',{'coordinates':{'ax':0,'ay':0,'bx':0,'by':0}},success=False)
        self.assertEqual(self.app.sdw_calculator.result.distance,5)

    def test_zone_draft_preview_exports_actual_geometry(self):
        """改车宽后预览和JSON同源；非法区域不改变现有区域。"""
        old=self.app.zone_editor._last_groups.copy()
        self.op('10','set_groups',{'groups':{'FRONT':[[float('nan'),0,1,2]],'REAR':[[0,0,1,2]]}},success=False)
        self.assertEqual(old,self.app.zone_editor._last_groups)
        self.op('10','set_vehicle',{'values':{'vehicle_width':1900}})
        self.assertEqual(self.app.zone_editor._last_config.vehicle_width,1900)
        self.op('10','generate_preview')
        dest=Path(self.app.output.get())/'zone.json'
        with patch('studio_bridge.messagebox.askyesno',return_value=True):
            self.op('10','export',{'path':str(dest),'format':'json'})
        exported=json.loads(dest.read_text(encoding='utf-8'))
        self.assertEqual(exported['vehicle']['vehicle_width'],1900)

    def test_zone_probe_update_preserves_omitted_heights_and_rejects_bad_geometry(self):
        """桥接操作保留省略高度并拒绝无效车身尺寸。"""
        editor = self.app.zone_editor
        project = editor._build_project_from_ui()
        project.probes[0].height_std = 517
        editor._apply_project_to_ui(project)
        items = [{'name': p.name, 'x': p.x, 'y': p.y, 'yaw': p.yaw} for p in project.probes]
        self.op('10', 'set_probes', {'probes': items})
        self.assertEqual(editor._build_project_from_ui().probes[0].height_std, 517)
        items[0]['height_std'] = None
        self.op('10', 'set_probes', {'probes': items})
        self.assertIsNone(editor._build_project_from_ui().probes[0].height_std)
        before = editor._build_project_from_ui().config.vehicle_width
        self.op('10', 'set_vehicle', {'values': {'vehicle_width': 0}}, success=False)
        self.assertEqual(editor._build_project_from_ui().config.vehicle_width, before)

    def test_distance_cancel_action_keeps_cancelled_job_identity(self):
        """AI请求停止距离提取后保留原作业标识及取消终态。"""
        panel = self.app.probe_distance_panel
        panel._running = True
        panel._current_job = {'id': 'distance-fixture', 'status': 'running'}
        panel._cancel_event.clear()
        result = self.op('11', 'cancel')
        self.assertEqual(result['operation_status'], 'accepted')
        self.assertEqual(result['job_id'], 'distance-fixture')
        self.assertTrue(panel._cancel_event.is_set())

    def test_distance_rows_do_not_assign_previous_result_to_failed_job(self):
        """失败的新解析保留旧结果，但工具不得当作新任务结果返回。"""
        panel = self.app.probe_distance_panel
        panel.results = [SimpleNamespace(asc_path=Path('old.asc'), rows=[{'value': 1}])]
        panel._result_job = {'id': 'old', 'status': 'completed'}
        panel._current_job = {'id': 'old', 'status': 'completed', 'input': str(Path(panel.input_var.get().strip())),
                              'dbc': str(Path(panel.dbc_var.get().strip())),
                              'output': str(Path(panel.output_var.get().strip())),
                              'distance_source': panel.distance_source_var.get()}
        self.assertEqual(self.op('11', 'rows', {'index': 0})['job_id'], 'old')
        panel.input_var.set('new.asc')
        self.op('11', 'rows', {'index': 0}, success=False)
        panel._current_job = {'id': 'new', 'status': 'failed'}
        self.op('11', 'rows', {'index': 0}, success=False)
        state = self.inspect('11')['state']
        self.assertEqual(state['current_job']['id'], 'new')
        self.assertEqual(state['result_job']['id'], 'old')

    def test_kpi_result_rows_and_printf_are_readable(self):
        """加载真实格式KPI摘要与配套printf后读到具体内容，非仅行数。"""
        summary=self.temp/'batch_kpi_summary.json'
        # 使用实际KPI页面可接受的空批次，避免伪造人工性能结论。
        summary.write_text(json.dumps({'analysis_mode':'direct_log','results':[]}),encoding='utf-8')
        self.op('07','load_results',{'path':str(summary)})
        self.assertEqual(self.inspect('07',detail='full')['rows'],[])
        from printf_console import PRINTF_FILENAME
        log=self.temp/PRINTF_FILENAME;log.write_text('fixture evidence 517mm\n',encoding='utf-8')
        self.op('14','attach',{'trace_path':str(self.trace)})
        self.assertIn('517mm',self.inspect('14',detail='full')['text_tail'])
        self.op('14','clear')
        self.assertEqual(self.inspect('14')['state']['text_chars'],1)
        self.assertIn('517mm',log.read_text(encoding='utf-8'))

    def test_hardware_actions_remain_unavailable_but_preflight_is_real(self):
        """采集准入不足时只读前置条件，不能伪造硬件通过。"""
        pre=self.op('09','capture_preflight')
        self.assertFalse(pre['hardware_ready'])
        self.op('09','connect',success=False)
        self.op('09','step',success=False)

    def test_missing_page_inputs_are_explicit_failures(self):
        """无记录、无ASC或无A2L时均不伪造可执行状态。"""
        self.op('03','step',success=False)
        self.op('03','sample',{'keys':['time_ms']},success=False)
        with patch('studio_bridge.messagebox.askyesno',return_value=True):
            self.op('01','start',success=False)
            self.app.a2l_page.fields['elf'].set(str(self.temp/'missing.elf'))
            self.op('12','start',success=False)

    def test_schema_catalog_is_discoverable_and_closed_bridge_rejects_work(self):
        """从模型工具可发现真实参数，窗口关闭后旧注册表也不能执行。"""
        names=[v['function']['name'] for v in agent_tools.TOOL_SCHEMAS]
        self.assertIn('studio_capabilities',names)
        contract=capabilities('03')['pages']['03']['operations']['seek']
        self.assertEqual(contract['parameters']['properties']['milliseconds']['type'],'integer')
        self.bridge.close()
        result=self.registry['studio_inspect']('01')
        self.assertFalse(result['success'])

    def test_board_offline_asc_load_seek_and_step_without_socket(self):
        """读取已录ASC并单步，无硬件连接或外部进程。"""
        from tests.test_board_embedded import write_fixture, DBC
        asc=write_fixture(self.temp/'board.asc')
        self.app.board_console.dbc_var.set(str(DBC))
        with patch('socket.socket',side_effect=AssertionError('offline must not connect')):
            self.op('09','load_recording',{'path':str(asc)})
            deadline=time.monotonic()+4
            while self.app.board_console.source_mode=='loading' and time.monotonic()<deadline:
                self.app.update()
                time.sleep(.01)
            self.op('09','seek',{'seconds':.1})
            values=self.inspect('09',detail='full')['state']['decoded']
            self.assertEqual(values[0x300]['PDC_FML_Dis'],60)
            self.op('09','step')
            self.assertAlmostEqual(self.app.board_console.replay_time,.2)

    def test_distance_parse_export_rows_and_source_fingerprints(self):
        """微型真实DBC/ASC经页面后台解析、落盘并分页读取，源件不变。"""
        from tests.test_engineering_tools import ProbeIntegrationTests
        dbc,asc=ProbeIntegrationTests.fixture(self,self.temp)
        before={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in (dbc,asc)}
        output=Path(self.app.output.get())/'probe-fixture'
        self.op('11','set_input',{'dbc_var':str(dbc),'input_var':str(asc),'output_var':str(output)})
        with patch('studio_bridge.messagebox.askyesno',return_value=True):
            accepted=self.op('11','run')
        self.assertEqual(accepted['operation_status'],'accepted')
        deadline=time.monotonic()+4
        while self.app.probe_distance_panel._running and time.monotonic()<deadline:
            self.app.update()
            time.sleep(.01)
        rows=self.op('11','rows',{'index':0,'offset':0,'limit':2})
        self.assertEqual([row['FML'] for row in rows['rows']],[60,20])
        self.assertTrue(list(output.glob('*.csv')))
        exported = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in output.iterdir() if p.is_file()}
        with patch('studio_bridge.messagebox.askyesno',return_value=True):
            self.op('11','run',success=False)
        self.assertEqual(exported, {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in output.iterdir() if p.is_file()})
        self.assertEqual(before,{str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in (dbc,asc)})

    def test_source_export_and_executable_configuration_are_rejected(self):
        """工具不能借修改repo/编译器路径或输出目录写入正式源码。"""
        from project_context import workspace
        self.op('05','set',{'values':{'repo':'UNTRUSTED_ROOT/other','sync_python':'untrusted.exe'}},success=False)
        old=self.app.output.get()
        self.op('05','set',{'values':{'output':str(workspace()/'PUBLIC_TARGET')}},success=False)
        self.assertEqual(self.app.output.get(),old)
        with patch('studio_bridge.messagebox.askyesno',return_value=True):
            self.op('10','export',{'path':str(workspace()/'PUBLIC_TARGET/agent-test.c'),'format':'c'},success=False)
        self.assertFalse((workspace()/'PUBLIC_TARGET/agent-test.c').exists())

    def test_inactive_start_method_cannot_be_reported_as_accepted(self):
        """页面方法拒绝启动且返回None时，桥接必须返回失败。"""
        from sim_runtime import home
        asc=self.temp/'dummy.asc';asc.write_text('base hex timestamps absolute\n',encoding='utf-8')
        self.op('01','add_files',{'paths':[str(asc)]})
        self.op('05','set',{'values':{'dbc':str(home()/'assets/PUBLIC_TARGET_Log.dbc'),'run_mode':'kpi_direct'}})
        with patch('studio_bridge.messagebox.askyesno',return_value=True),patch.object(self.app,'_start'):
            self.op('01','start',success=False)


    def test_measurement_and_view_are_real_and_do_not_move_playback(self):
        """A/B真实样本差与视窗可读，测量不推进记录游标。"""
        self.load()
        self.op('03', 'set_curves', {'keys':['vehicle.speed']})
        self.op('03', 'seek', {'milliseconds':80})
        self.op('03', 'measure', {'a_ms':100,'b_ms':200})
        state=self.inspect('03')
        self.assertEqual(state['state']['cursor_ms'],80)
        self.assertEqual(state['measurement']['sample_times_ms'],(100,200))
        self.assertEqual(state['measurement']['rows'][0][3],'5')
        self.op('03','set_view',{'first_ms':80,'last_ms':240})
        self.assertEqual(self.inspect('03')['view'],{'first_ms':80,'last_ms':240})
        self.op('03','set_view',{'first_ms':300,'last_ms':200},success=False)
        self.op('03','reset_view')
        self.assertIsNone(self.inspect('03')['view']['first_ms'])
        self.op('03','clear_measure')
        self.assertIsNone(self.inspect('03')['measurement']['a_ms'])

    def test_comparison_produces_report_and_pollable_real_summary(self):
        """同一记录差分生成真实JSON/Excel，并保护已有输出。"""
        output=Path(self.app.output.get())/'comparison-fixture'
        with patch('studio_bridge.messagebox.askyesno',return_value=True):
            result=self.op('03','compare',{'baseline':str(self.trace),'candidate':str(self.trace),'output':str(output)})
        self.assertEqual(result['operation_status'],'accepted')
        deadline=time.monotonic()+20
        while time.monotonic()<deadline:
            result=self.op('03','compare_result')
            if result['comparison']['status']!='running':
                break
            self.app.update();time.sleep(.01)
        self.assertEqual(result['comparison']['status'],'completed',result)
        self.assertEqual(result['comparison']['summary']['different_cell_count'],0)
        self.assertTrue((output/'diff_summary.xlsx').is_file())
        self.assertEqual(json.loads((output/'diff_summary.json').read_text(encoding='utf-8'))['alignment']['matched_frames'],21)
        with patch('studio_bridge.messagebox.askyesno',return_value=True):
            self.op('03','compare',{'baseline':str(self.trace),'candidate':str(self.trace),'output':str(output)},success=False)

    def test_comparison_failure_remains_failure_after_acceptance(self):
        """异步失败写入可轮询错误，不将accepted或目录存在冒充通过。"""
        output=Path(self.app.output.get())/'comparison-failed'
        with patch('studio_bridge.messagebox.askyesno',return_value=True), patch('diagnostic_diff.compare_traces',side_effect=ValueError('fixture diff failed')):
            self.op('03','compare',{'baseline':str(self.trace),'candidate':str(self.trace),'output':str(output)})
            deadline=time.monotonic()+5
            while time.monotonic()<deadline:
                result=self.op('03','compare_result')
                if result['comparison']['status']!='running':
                    break
                self.app.update();time.sleep(.01)
        self.assertEqual(result['comparison']['status'],'failed')
        self.assertIn('fixture diff failed',result['comparison']['error'])


class StudioRulesTests(unittest.TestCase):
    """规则从Public Studio动态加载，缺失时必须明确失败。"""

    def test_prompt_includes_canonical_rules_and_current_task(self):
        """实际发送提示包含当前PUBLIC规则，不复制旧文档常量。"""
        from ai_workspace_page import _build_system_prompt, _load_studio_rules
        with patch.dict('ai_workspace_page.TOOL_REGISTRY', {'read_task_record': lambda **kwargs: {
                'success': True, 'task_id': 'TASK-FIXTURE', 'constraints': ['fixture']}}):
            prompt = _build_system_prompt('TASK-FIXTURE')
        self.assertIn(_load_studio_rules(), prompt)
        self.assertIn('TASK-FIXTURE', prompt)
        self.assertIn('studio_capabilities', prompt)

    def test_missing_rules_fail_instead_of_silently_removing_constraints(self):
        """丢失规则或空文件不会以无约束提示发请求。"""
        from ai_workspace_page import _build_system_prompt
        with patch('ai_workspace_page._STUDIO_RULES_PATH') as source:
            source.read_text.side_effect = FileNotFoundError('fixture missing')
            with self.assertRaises(FileNotFoundError):
                _build_system_prompt()
            source.read_text.side_effect = None
            source.read_text.return_value = ''
            with self.assertRaises(ValueError):
                _build_system_prompt()


if __name__ == '__main__':
    unittest.main()
