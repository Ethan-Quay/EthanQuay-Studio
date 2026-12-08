# -*- coding: utf-8 -*-

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_studio_playback.py
import hashlib
import json
from contextlib import contextmanager
import os
import tempfile
import unittest
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import Mock, patch
from trace_store import TraceWriter, Variable

class StudioPlaybackTests(unittest.TestCase):
    def setUp(self):
        """加载真实应用资源并把本次GUI配置隔离到独立状态目录。"""
        from tests.gui_support import isolated_studio
        context = isolated_studio()
        context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        from sim_app import Workbench
        self.folder=tempfile.TemporaryDirectory()
        self.old=os.environ.get('PUBLIC_SIM_HOME')
        os.environ['PUBLIC_SIM_HOME']=self.folder.name
        self.trace=Path(self.folder.name)/'trace.sqlite3'
        variables=[Variable('time_ms','仿真时间','ms','number','scheduler'),Variable('vehicle.speed','公共车速','km/h','number','vehicle')]
        with TraceWriter(self.trace,variables,{}) as writer:
            for i in range(21):writer.append(i,i*20,{'time_ms':i*20,'vehicle.speed':i})
        self.digest=hashlib.sha256(self.trace.read_bytes()).hexdigest()
        self.app=Workbench(smoke=True)
        self.callback_errors=[]
        self.app.report_callback_exception=lambda *args:self.callback_errors.append(args)
        self.assertTrue(self.app._attach_debug_trace(self.trace,select=True))
        self.app._studio_cursor(0)

    def tearDown(self):
        for task in self.app.tk.call('after','info'):
            self.app.after_cancel(task)
        self.app.destroy()
        self.assertEqual(hashlib.sha256(self.trace.read_bytes()).hexdigest(),self.digest)
        if self.old is None:os.environ.pop('PUBLIC_SIM_HOME',None)
        else:os.environ['PUBLIC_SIM_HOME']=self.old
        self.folder.cleanup()
        self.assertEqual(self.callback_errors,[], 'Tk callback exceptions must fail acceptance')

    def tick(self,seconds):
        # Clock injection is deterministic; do not depend on wall-clock/GUI rendering speed.
        self.app.history_last_wall=100.
        with patch('studio_ui.time.monotonic',return_value=100.+seconds):self.app._history_tick()

    def condition(self,value):
        self.app.debug_condition_key.set(self.app._variable_display('time_ms'))
        self.app.debug_condition_op.set('>=')
        self.app.debug_condition_value.set(str(value))
        self.app._debug_set_condition()

    @contextmanager
    def started_replay(self, mode='debug'):
        """隔离子进程和宿主构建，保留真实Tk启动/轮询及本次记录读取；源ASC不得改写。"""
        app=self.app;source=Path(self.folder.name)/'source.asc'
        original=b'date Tue Nov 24 2026\nbase hex timestamps absolute\n'
        source.write_bytes(original);app.files=[source]
        app.run_mode.set(mode);app.profile.set('strict');app.verification.set('live')
        app.output.set(str(Path(self.folder.name)/'output'))
        app._set_outputs(['trace'],'test')
        app.debug_notebook.select(1)
        process=Mock();process.poll.return_value=None
        with patch('sim_app.require_current_host'), patch('sim_app._spawn_owned_process_tree',return_value=process), \
                patch('sim_app._terminate_owned_process_tree', return_value=True), \
                patch.object(app,'_save'), patch.object(app,'_printf_start'), \
                patch.object(app,'_printf_poll'), patch.object(app,'_refresh_version'), \
                patch('sim_app.messagebox.showerror') as error:
            try:
                app._start('run')
                error.assert_not_called();self.assertIs(app.process,process)
                yield process
                error.assert_not_called()
            finally:
                app.process=None
                self.assertEqual(source.read_bytes(),original)

    def test_debug_start_waits_for_first_readable_frame_and_navigates_once(self):
        """点击启动不跳页；缺记录/空记录继续等待，首帧就绪才切换且不反复抢焦点。"""
        app=self.app
        with self.started_replay() as process:
            self.assertEqual(app.debug_control_state,'starting')
            self.assertEqual(app.debug_notebook.index(app.debug_notebook.select()),1)
            app._poll()
            self.assertEqual(app.debug_notebook.index(app.debug_notebook.select()),1)
            path=app.debug_trace_path;path.parent.mkdir(parents=True)
            with TraceWriter(path,[Variable('time_ms','time','ms','number','test')],{},commit_every=1) as writer:
                app._poll()
                self.assertEqual(app.debug_notebook.index(app.debug_notebook.select()),1)
                writer.append(0,0,{'time_ms':0});app._poll()
                self.assertIs(app.process,process)
                self.assertEqual(app.debug_notebook.select(),str(app.debug_page))
                self.assertEqual(app.debug_bounds['frames'],1)
                app.debug_notebook.select(1);app._poll()
                self.assertEqual(app.debug_notebook.index(app.debug_notebook.select()),1)
            (app.job/'status.json').write_text(json.dumps({'state':'done','operation':'run'}),encoding='utf-8')
            process.poll.return_value=0;app._poll()
            self.assertEqual(app.debug_notebook.index(app.debug_notebook.select()),1)

    def test_debug_completion_selects_only_successful_nonempty_record(self):
        """快速完成仍能切页，失败/停止/空记录不得跳转。"""
        app=self.app
        for state,frames in [('failed',1),('stopped',1),('done',0),('done',1)]:
            with self.subTest(state=state,frames=frames), self.started_replay() as process:
                path=app.debug_trace_path;path.parent.mkdir(parents=True)
                with TraceWriter(path,[Variable('time_ms','time','ms','number','test')],{}) as writer:
                    if frames:writer.append(0,0,{'time_ms':0})
                (app.job/'status.json').write_text(json.dumps({'state':state,'operation':'run','error':'test failure'}),encoding='utf-8')
                process.poll.return_value=0 if state=='done' else 1
                app._poll();self.assertIsNone(app.process)
                expected=str(app.debug_page) if state=='done' and frames else app.debug_notebook.tabs()[1]
                self.assertEqual(app.debug_notebook.select(),expected)
                if state=='failed':self.assertIn('test failure',app.state.get())

    def test_noninteractive_completion_does_not_select_debug_page(self):
        """普通批量回灌不得启用交互自动跳转。"""
        app=self.app
        with self.started_replay(mode='batch') as process:
            (app.job/'status.json').write_text(json.dumps({'state':'done','operation':'run'}),encoding='utf-8')
            process.poll.return_value=0;app._poll()
            self.assertEqual(app.debug_notebook.index(app.debug_notebook.select()),1)

    def test_readonly_reader_is_reused_sees_new_commits_and_switches_records(self):
        from trace_store import TraceReader
        app=self.app
        with app._debug_reader() as first:
            self.assertEqual(first.bounds()['frames'],21)
        with patch('sim_app.TraceReader',side_effect=AssertionError('cursor reopened schema')):
            app._studio_cursor(40);app._studio_cursor(80)
            with app._debug_reader() as second:self.assertIs(first,second)
        live=Path(self.folder.name)/'live.sqlite3'
        variable=Variable('time_ms','时间','ms','number','test')
        with TraceWriter(live,[variable],{},commit_every=1) as writer:
            writer.append(0,0,{'time_ms':0})
            self.assertTrue(app._attach_debug_trace(live,select=True))
            with app._debug_reader() as current:
                self.assertIsNot(current,first);self.assertEqual(current.bounds()['frames'],1)
            writer.append(1,20,{'time_ms':20})
            with app._debug_reader() as current:self.assertEqual(current.bounds()['frames'],2)
        app._close_debug_reader()
        self.assertIsNone(app._cached_debug_reader)
        app._attach_debug_trace(self.trace,select=True)

    def test_destroy_cancels_scheduled_callbacks(self):
        from sim_app import Workbench
        other=Workbench(smoke=True)
        self.assertTrue(other.tk.call('after','info'))
        other.destroy()
        self.assertFalse(other.tk.call('after','info'))

    def test_play_pause_step_and_unconditional_continue(self):
        self.app.debug_speed.set('1x')
        self.app._debug_command('run');self.tick(.081)
        self.assertEqual(self.app.debug_cursor_ms,81)
        self.app._debug_command('pause');self.tick(.2)
        self.assertEqual(self.app.debug_cursor_ms,81)
        self.app._debug_command('step')
        self.assertEqual(self.app.debug_cursor_ms,100)
        self.app._debug_command('run');self.tick(.041)
        self.assertEqual(self.app.debug_cursor_ms,141)

    def test_speed_and_completion_restart(self):
        self.app.debug_speed.set('0.25x');self.app._history_command('run');self.tick(.4)
        self.assertEqual(self.app.debug_cursor_ms,100)
        self.app.debug_speed.set('4x');self.tick(.1)
        self.assertEqual(self.app.debug_cursor_ms,400)
        self.assertEqual(self.app.debug_control_state,'completed')
        self.app._history_command('run')
        self.assertEqual(self.app.debug_cursor_ms,0)

    def test_breakpoint_checks_crossed_frames_and_continues(self):
        self.condition(100);self.app._history_command('run');self.tick(.301)
        self.assertEqual(self.app.debug_cursor_ms,100)
        self.assertEqual(self.app.debug_control_state,'condition_hit')
        self.assertIn('触发',self.app.debug_breakpoint_state.get())
        self.app._debug_command('run');self.tick(.081)
        self.assertEqual(self.app.debug_cursor_ms,181)
        self.assertTrue(self.app.history_playing)

    def test_clear_condition_keeps_running_and_run_all_ignores(self):
        self.condition(100);self.app._history_command('run_all');self.tick(.301)
        self.assertEqual(self.app.debug_cursor_ms,301)
        self.app._debug_clear_condition()
        self.assertTrue(self.app.history_playing)
        self.assertEqual(self.app.debug_condition.get(),'')
        self.tick(.101);self.assertEqual(self.app.debug_cursor_ms,400)

    def test_visible_selection_survives_refresh_and_can_be_removed(self):
        self.app.debug_watch_keys=['time_ms','vehicle.speed'];self.app.debug_curve_keys=[]
        self.app._refresh_debug_trace(False)
        self.app.debug_tree.selection_set('vehicle.speed')
        self.app._studio_cursor(60)
        self.assertEqual(self.app.debug_tree.selection(),('vehicle.speed',))
        self.app._debug_remove_variable()
        self.assertNotIn('vehicle.speed',self.app.debug_watch_keys)
        self.assertFalse(self.app.debug_tree.exists('vehicle.speed'))
        self.app._debug_clear_variables();self.app._refresh_debug_trace(False)
        self.assertEqual(self.app.debug_tree.get_children(),())

    def test_readonly_history_cannot_take_over_live_engine(self):
        self.app.process=object()
        self.assertFalse(self.app._history_command('run'))
        self.assertFalse(self.app.history_playing)
        self.app.process=None

    def test_four_track_canvas_and_cursor_are_linked(self):
        self.app.debug_curve_keys=['time_ms','vehicle.speed']
        self.app._refresh_debug_trace(False)
        self.app._studio_cursor(120)
        self.assertEqual(int(float(self.app.debug_scale.get())),120)
        self.assertIn('120 ms',self.app.debug_time.get())
        self.assertIn('6km/h',self.app.debug_hover_text.get())
        rows=[self.app.debug_tree.item(i,'values') for i in self.app.debug_tree.get_children()]
        self.assertTrue(any('公共车速' in row[0] and str(row[1])=='6' for row in rows))

    def test_condition_snapshot_follows_shared_cursor(self):
        self.condition(100)
        self.app._studio_cursor(60)
        self.assertEqual(self.app.debug_cursor_condition.get(),'游标条件：不满足')
        self.app._studio_cursor(120)
        self.assertEqual(self.app.debug_cursor_condition.get(),'游标条件：满足')
        self.app._debug_clear_condition()
        self.assertEqual(self.app.debug_cursor_condition.get(),'游标条件：未设置')

    def _canvas_x_for_time(self,stamp):
        first,last,left,right,_=self.app.debug_plot_geometry
        return left+(right-left)*(stamp-first)/(last-first) if last>first else left

    def test_hover_does_not_move_playback_and_ab_measurement_cycles(self):
        app=self.app
        app.debug_curve_keys=['time_ms','vehicle.speed']
        app._refresh_debug_trace(False)
        app._debug_seek('120')
        before_cursor=app.debug_cursor_ms;before_scale=float(app.debug_scale.get())
        app._debug_curve_motion(SimpleNamespace(x=self._canvas_x_for_time(61)))
        self.assertEqual(app.debug_cursor_ms,before_cursor)
        self.assertEqual(float(app.debug_scale.get()),before_scale)
        self.assertIn('不改变播放游标',app.debug_hover_text.get())
        app._debug_curve_click(SimpleNamespace(x=self._canvas_x_for_time(40)))
        self.assertEqual(app.debug_measure_a_ms,40);self.assertIsNone(app.debug_measure_b_ms)
        app._debug_curve_click(SimpleNamespace(x=self._canvas_x_for_time(100)))
        self.assertEqual(app.debug_measure_b_ms,100)
        self.assertIn('Δt=60 ms',app.debug_measure_text.get())
        self.assertIn('Δy2=3',app.debug_measure_text.get())
        app._refresh_debug_trace(False)
        self.assertIn('Δt=60 ms',app.debug_measure_text.get())
        self.assertNotIn('读取失败',app.debug_status.get())
        app._debug_curve_click(SimpleNamespace(x=self._canvas_x_for_time(200)))
        self.assertEqual(app.debug_measure_a_ms,200);self.assertIsNone(app.debug_measure_b_ms)

    def test_curve_zoom_changes_only_view_and_direct_seek_keeps_one_ms_position(self):
        app=self.app
        app.debug_curve_keys=['time_ms','vehicle.speed']
        app._refresh_debug_trace(False)
        app._debug_seek('0')
        with app._debug_reader() as reader:bounds=reader.bounds()
        full=bounds['last_ms']-bounds['first_ms']
        app._debug_curve_zoom(0.5,100)
        self.assertLess(app.debug_view_last_ms-app.debug_view_first_ms,full)
        self.assertEqual(app.debug_cursor_ms,0)
        app._debug_seek('61')
        self.assertEqual(app.debug_cursor_ms,61)
        self.assertEqual(int(float(app.debug_scale.get())),61)
        app._debug_curve_zoom_reset()
        self.assertIsNone(app.debug_view_first_ms);self.assertIsNone(app.debug_view_last_ms)

    def test_one_ms_playback_shows_sample_time_without_fake_values(self):
        app=self.app;app._history_command('run');self.tick(.001)
        self.assertEqual(app.debug_cursor_ms,1)
        self.assertIn('样本 0 ms',app.debug_time.get())
        self.assertEqual(app._debug_last_values['vehicle.speed'],0)
        app._history_command('pause');app.debug_exact_ms.set('61');app._debug_exact_seek()
        self.assertEqual(app.debug_cursor_ms,61)
        self.assertIn('样本 60 ms',app.debug_time.get())
        self.assertEqual(app._debug_last_values['vehicle.speed'],3)
        self.assertEqual(app.debug_exact_box.cget('increment'),1)

    def test_measurement_details_survive_render_reverse_zero_and_clear(self):
        app=self.app;app.debug_curve_keys=['time_ms','vehicle.speed'];app._debug_seek('120');app._debug_redraw_view()
        for stamp in (100,40):app._debug_curve_click(SimpleNamespace(x=self._canvas_x_for_time(stamp)))
        self.assertIn('Δt=-60 ms',app.debug_measure_text.get());self.assertIn('Δy2=-3',app.debug_measure_text.get())
        app._debug_measure_details();app._debug_redraw_view()
        self.assertEqual(len(app.debug_measure_detail_tree.get_children()),2)
        self.assertEqual(app.debug_measure_rows[1][3],'-3')
        for stamp in (61,61):app._debug_curve_click(SimpleNamespace(x=self._canvas_x_for_time(stamp)))
        self.assertIn('Δt=0 ms',app.debug_measure_text.get())
        self.assertEqual(app.debug_measure_rows[1][5],'—')
        self.assertEqual(app.debug_measure_sample_times,(60,60))
        app._debug_measure_clear();self.assertIsNone(app.debug_measure_a_ms)
        self.assertEqual(app.debug_measure_detail_tree.get_children(),())
        self.assertEqual(app.debug_cursor_ms,120)

    def test_zoom_pan_preserve_playing_follow_and_measurement(self):
        app=self.app;app.debug_curve_keys=['time_ms','vehicle.speed'];app._debug_redraw_view()
        app._studio_cursor(80);app._debug_set_follow(True)
        for stamp in (40,200):app._debug_curve_click(SimpleNamespace(x=self._canvas_x_for_time(stamp)))
        app._debug_curve_zoom(0.5,100)
        self.assertEqual(app.debug_cursor_ms,80);self.assertTrue(app.debug_follow_latest)
        app._debug_curve_zoom_ab();self.assertEqual(app.debug_plot_geometry[:2],(40,200))
        app._debug_curve_pan(.25);self.assertEqual(app.debug_plot_geometry[:2],(80,240))
        self.assertEqual((app.debug_measure_a_ms,app.debug_measure_b_ms),(40,200))
        app._history_command('run');app._debug_curve_zoom_reset()
        self.assertTrue(app.history_playing);self.assertEqual(app.debug_cursor_ms,80)

    def test_zoom_between_samples_keeps_real_preceding_observation(self):
        app=self.app;app.debug_curve_keys=['vehicle.speed'];app._debug_seek('61')
        app.debug_view_first_ms=61;app.debug_view_last_ms=62;app.debug_plot_cache=None;app._debug_redraw_view()
        self.assertEqual(app.debug_plot_geometry[:2],(61,62))
        self.assertTrue(app.debug_curve_points)
        self.assertTrue(all(p['value']==3 for p in app.debug_curve_points))
        self.assertEqual(app._debug_last_values['vehicle.speed'],3)

    def test_switching_trace_resets_ab_view_and_presented_cache(self):
        app=self.app;app._debug_curve_zoom(.5,100)
        app.debug_measure_a_ms=20;app.debug_measure_b_ms=60
        other=Path(self.folder.name)/'other.sqlite3'
        with TraceWriter(other,[Variable('time_ms','时间','ms','number','test')],{}) as writer:
            writer.append(0,1000,{'time_ms':1000});writer.append(1,1020,{'time_ms':1020})
        self.assertTrue(app._attach_debug_trace(other))
        self.assertIsNone(app.debug_measure_a_ms);self.assertIsNone(app.debug_measure_b_ms)
        self.assertIsNone(app.debug_view_first_ms);self.assertEqual(app.debug_plot_geometry[:2],(1000,1020))

    def test_live_presenter_is_scheduled_and_only_redraws_new_commits(self):
        app=self.app;self.assertIsNotNone(app._debug_live_timer)
        live=Path(self.folder.name)/'new-live.sqlite3'
        with TraceWriter(live,[Variable('time_ms','时间','ms','number','test')],{},commit_every=1) as writer:
            writer.append(0,0,{'time_ms':0});app._attach_debug_trace(live,select=True)
            writer.append(1,20,{'time_ms':20});app.process=object()
            try:
                with patch.object(app,'_refresh_debug_trace',side_effect=AssertionError('1ms must not rebuild full curves')):
                    app._debug_live_tick()
                    self.assertEqual(app.debug_cursor_ms,20)
                    self.assertEqual(app._debug_last_values['time_ms'],20)
                    with patch.object(app,'_studio_cursor') as present:
                        app._debug_live_tick();present.assert_not_called()
            finally:app.process=None

    def test_entire_studio_navigation_and_minimum_geometry(self):
        """逐页验证导航与最小窗口尺寸下的工作区布局。"""
        app=self.app;app.geometry('1160x760');app.deiconify();app.update()
        self.assertEqual(len(app.debug_notebook.tabs()),len(app.studio_nav_buttons))
        self.assertIn('变量/时间轴',[app.debug_notebook.tab(tab,'text') for tab in app.debug_notebook.tabs()])
        for index in range(len(app.studio_nav_buttons)):
            app._studio_nav(index);app.update()
            self.assertEqual(app.debug_notebook.index(app.debug_notebook.select()),index)
        app.debug_notebook.select(app.debug_page);app.update()
        # Long structure/member names must not consume the variable table height.
        app.debug_hover_text.set(('global.GstrSnsRawData[0][0].MasterData.u16Dis[0]=65535 | ')*20);app.update()
        self.assertGreater(app.debug_canvas.winfo_width(),300)
        self.assertGreater(app.debug_canvas.winfo_height(),120)
        self.assertGreater(app.debug_tree.winfo_height(),80)
        for widget in [app.debug_tree,app.debug_scale,*app.debug_curve_boxes]:
            self.assertLessEqual(widget.winfo_rootx()+widget.winfo_width(),app.winfo_rootx()+app.winfo_width()+2)
            self.assertLessEqual(widget.winfo_rooty()+widget.winfo_height(),app.winfo_rooty()+app.winfo_height()+2)

    def test_scalar_double_click_replaces_fourth_curve_and_updates_selectors(self):
        """四曲线已满时双击新变量，实际图形和四个选择框必须同步。"""
        app=self.app;path=Path(self.folder.name)/'six.sqlite3'
        keys=[f'channel.{i}' for i in range(6)]
        with TraceWriter(path,[Variable(key,key,'','number','test') for key in keys],{}) as writer:
            for seq in range(4):writer.append(seq,seq*20,{key:seq+i for i,key in enumerate(keys)})
        app._attach_debug_trace(path);app._debug_clear_variables()
        for variable,key in zip(app._debug_curve_vars(),keys):variable.set(key)
        app._debug_update_curves();app._debug_add_keys([keys[4]])
        app.debug_tree.focus(keys[4]);app._debug_tree_activate()
        expected=keys[:3]+[keys[4]]
        self.assertEqual(app.debug_curve_keys,expected)
        self.assertEqual([app._key_from_display(v.get()) for v in app._debug_curve_vars()],expected)
        self.assertTrue(any(p['key']==keys[4] for p in app.debug_curve_points))
        self.assertIn('曲线4已显示',app.debug_status.get())

    def test_next_event_and_latest_rebase_running_history_clock(self):
        """播放中定位事件或最新帧后，后续刷新不得回到原播放位置。"""
        app=self.app;app.debug_speed.set('1x');app._studio_cursor(20)
        app._history_command('run');app.debug_event_times=[200]
        with patch('sim_app.time.monotonic',return_value=100.):app._debug_next_event()
        self.assertEqual(app.debug_cursor_ms,200);self.tick(.02)
        self.assertEqual(app.debug_cursor_ms,220)
        with patch('sim_app.time.monotonic',return_value=100.):app._debug_latest()
        self.assertEqual(app.debug_cursor_ms,400);self.tick(.01)
        self.assertEqual(app.debug_cursor_ms,400)
        self.assertEqual(app.debug_control_state,'completed')

    def test_results_page_refreshes_by_name_and_rejects_switch_during_run(self):
        """结果页插入AI页后仍刷新；运行时双击历史记录不能切换控制对象。"""
        app=self.app;app.last_output=self.trace.parent
        index=next(i for i,t in enumerate(app.debug_notebook.tabs()) if app.debug_notebook.tab(t,'text')=='结果浏览')
        with patch.object(app,'_studio_refresh_results') as refresh:
            app._studio_nav(index);app._studio_selection();self.assertTrue(refresh.called)
        app._studio_refresh_results()
        row=next(i for i in app.studio_results.get_children() if app.studio_results.item(i,'values')[0]==self.trace.name)
        app.studio_results.selection_set(row);app.process=object()
        try:
            with patch.object(app,'_attach_debug_trace') as attach:
                app._studio_open_result();attach.assert_not_called()
            self.assertIn('先停止',app.debug_status.get())
        finally:app.process=None
        app.debug_control_path=self.trace.parent/'stale-control.json';app._studio_open_result()
        self.assertIsNone(app.debug_control_path)
        self.assertEqual(app.last_output,self.trace.parent)

    def test_speed_control_failure_is_visible_and_keeps_task(self):
        """控制信道写入失败时保留任务对象，并给出可见错误。"""
        app=self.app;process=object();app.process=process;app.debug_control_path=self.trace.parent/'control.json'
        try:
            with patch('sim_app.send_control_command',side_effect=OSError('test locked')):app._debug_set_speed()
            self.assertIn('倍率未应用',app.debug_status.get());self.assertIs(app.process,process)
        finally:app.process=None

    def test_diff_runs_in_background_and_exports_real_report(self):
        """比较实际记录时Tk仍可定位；报告由后台完成，原始记录不改写。"""
        import threading,time
        from diagnostic_diff import compare_traces
        app=self.app;candidate=self.trace.parent/'candidate.sqlite3'
        with TraceWriter(candidate,[Variable('time_ms','仿真时间','ms','number','scheduler'),Variable('vehicle.speed','公共车速','km/h','number','vehicle')],{}) as writer:
            for i in range(21):writer.append(i,i*20,{'time_ms':i*20,'vehicle.speed':i+1})
        started=threading.Event();release=threading.Event()
        def delayed(*args,**kwargs):
            """控制工作线程等待，证明GUI可继续响应后执行真实差分。"""
            started.set()
            if not release.wait(5):raise TimeoutError('GUI未释放差分工作线程')
            return compare_traces(*args,**kwargs)
        app.output.set(str(self.trace.parent/'reports'))
        with patch('sim_app.filedialog.askopenfilename',side_effect=[str(self.trace),str(candidate)]), patch('diagnostic_diff.compare_traces',side_effect=delayed), patch('sim_app.messagebox.showinfo'), patch('sim_app.messagebox.showerror') as error:
            app._debug_compare()
            try:
                self.assertTrue(started.wait(2));self.assertTrue(app._debug_diff_running)
                app._debug_seek(200);self.assertEqual(app.debug_cursor_ms,200)
            finally:release.set()
            deadline=time.monotonic()+10
            while app._debug_diff_running and time.monotonic()<deadline:app.update();time.sleep(.02)
            self.assertFalse(app._debug_diff_running);error.assert_not_called()
        self.assertTrue((app.last_diff/'diff_summary.xlsx').is_file())
        self.assertIn('差分完成',app.state.get())


if __name__=='__main__':unittest.main(verbosity=2)
