# -*- coding: utf-8 -*-

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_gui_workflow.py
import json
import os
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

class GuiWorkflowTests(unittest.TestCase):
    def setUp(self):
        """隔离本机设置并显式提供测试DBC；模拟启动用例不调用真实宿主。"""
        from tests.gui_support import isolated_studio
        from sim_runtime import home
        state = self.enterContext(isolated_studio()) if hasattr(self, 'enterContext') else None
        if state is None:
            context = isolated_studio()
            state = context.__enter__()
            self.addCleanup(context.__exit__, None, None, None)
        (state/'gui_settings.json').write_text(json.dumps({'dbc':str(home()/'assets/PUBLIC_TARGET_Log.dbc')}),encoding='utf-8')
        guard = patch('sim_app.require_current_host')
        guard.start()
        self.addCleanup(guard.stop)

    def test_sync_worker_uses_configured_python(self):
        """同步构建必须使用界面配置的解释器，其他任务沿用Studio解释器。"""
        from sim_app import worker_command
        job = Path('PUBLIC_ROOT/studio/jobs/job.json')
        script = Path('PUBLIC_ROOT/studio/sim_app.py')
        configured = 'PUBLIC_ROOT/example/python.exe'
        current = 'PUBLIC_ROOT/system/python.exe'
        self.assertEqual(worker_command('sync',job,configured,current,script),
                         [configured,str(script),'--job',str(job)])
        self.assertEqual(worker_command('run',job,configured,current,script),
                         [current,str(script),'--job',str(job)])
        self.assertEqual(worker_command('sync',job,configured,current,script,frozen=True),
                         [current,'--job',str(job)])

    def test_sync_button_launches_configured_python(self):
        """从回灌页构建入口启动时，后台任务采用配置的同步Python。"""
        from sim_app import Workbench
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'PUBLIC_SIM_HOME': folder}):
            app = Workbench(smoke=True)
            try:
                repo = Path(folder) / 'repo'
                repo.mkdir()
                configured = 'PUBLIC_ROOT/example/python.exe'
                app.repo.set(str(repo))
                app.sync_python.set(configured)
                app.output.set(str(Path(folder) / 'results'))
                with patch('sim_app.firmware_project_path', return_value=repo / 'PUBLIC_TARGET'), \
                     patch('sim_app._spawn_owned_process_tree') as launch:
                    app._start('sync')
                command = launch.call_args.args[0]
                self.assertEqual(command[0], configured)
                self.assertEqual(command[1], str(Path(__file__).resolve().parents[1] / 'core' / 'sim_app.py'))
                spec = json.loads((app.job / 'job.json').read_text(encoding='utf-8'))
                self.assertEqual(spec['sync_python'], configured)
            finally:
                app.destroy()

    @contextmanager
    def kpi_app(self):
        from sim_app import Workbench
        from sim_runtime import home
        config=home()/'pdc_kpi_v3.ini'
        with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{'PUBLIC_SIM_HOME':folder}):
            app=Workbench(smoke=True)
            try:
                source=Path(folder)/'case.asc';source.write_text('base hex timestamps absolute\n',encoding='utf-8')
                app.files=[source];app.kpi_config.set(str(config));app.repo.set(str(Path(folder)/'unavailable_repo'))
                yield app
            finally:app.destroy()

    def test_direct_kpi_task_ignores_debug_and_export_settings(self):
        with self.kpi_app() as app:
            app.run_mode.set('kpi_direct');app._update_run_caption();app.verification.set('frozen')
            app.debug_condition.set('not a valid condition');app.debug_speed.set('0.1x');app._set_outputs(['asc_new','trace','pdc'],'自定义')
            with patch('sim_app._spawn_owned_process_tree') as launch,patch('sim_app.messagebox.askokcancel',side_effect=AssertionError('direct KPI must not ask about DLL')),patch('sim_app.messagebox.showerror') as error:
                app._start('run')
            error.assert_not_called();launch.assert_called_once()
            spec=json.loads((app.job/'job.json').read_text(encoding='utf-8'))
            self.assertEqual(spec['operation'],'kpi');self.assertEqual(spec['outputs'],['kpi']);self.assertIsNone(spec['control']);self.assertIsNone(spec['break_when']);self.assertEqual(spec['playback_speed'],0)
            self.assertTrue(Path(spec['output']).name.startswith('kpi_direct_'));self.assertIsNone(app.debug_trace_path);self.assertIn('不执行算法',app.state.get())
            self.assertEqual(app._outputs(),['asc_new','pdc','trace']);self.assertEqual(app.kpi_mode.get(),'direct')

    def test_kpi_simulation_button_executes_run_without_debug_pauses(self):
        with self.kpi_app() as app:
            app.kpi_mode.set('simulation');app.run_mode.set('debug');app.verification.set('live');app.debug_condition.set('not a valid condition');app._set_outputs(['asc_new'],'自定义')
            with patch('sim_app._spawn_owned_process_tree') as launch,patch('sim_app.messagebox.showerror') as error:
                app._start_kpi()
            error.assert_not_called();launch.assert_called_once()
            spec=json.loads((app.job/'job.json').read_text(encoding='utf-8'))
            self.assertEqual(spec['operation'],'run');self.assertEqual(spec['run_mode'],'newlog');self.assertEqual(spec['outputs'],['asc_new','kpi']);self.assertIsNone(spec['control']);self.assertIsNone(spec['break_when']);self.assertEqual(spec['playback_speed'],0)

    def test_direct_kpi_mode_restores_and_does_not_override_debug_start(self):
        from sim_app import Workbench
        with self.kpi_app() as app:
            app.kpi_mode.set('direct');app._kpi_mode_changed();app._save()
            restored=Workbench(smoke=True)
            try:
                self.assertEqual(restored.run_mode.get(),'kpi_direct');self.assertEqual(restored.kpi_mode.get(),'direct');self.assertEqual(restored.run_button_text.get(),'直接统计Log KPI');self.assertEqual(restored.kpi_button_text.get(),'直接统计Log KPI')
                restored.files=list(app.files)
                with patch.object(restored,'_start') as start:restored._debug_start_replay()
                start.assert_called_once_with('run');self.assertEqual(restored.run_mode.get(),'debug');self.assertEqual(restored.kpi_mode.get(),'simulation')
            finally:restored.destroy()

    def test_debug_variable_picker_groups_searches_and_removes_with_four_curves(self):
        from sim_app import Workbench, DEBUG_VARIABLE_GROUPS
        old=os.environ.get('PUBLIC_SIM_HOME')
        try:
            with tempfile.TemporaryDirectory() as folder:
                os.environ['PUBLIC_SIM_HOME']=folder
                app=Workbench(smoke=True)
                self.assertEqual(len(app.debug_curve_boxes),4)
                vehicle_group=next(label for label,prefix in DEBUG_VARIABLE_GROUPS if prefix=='vehicle.')
                app.debug_variable_group.set(vehicle_group)
                app._refresh_variable_choices()
                values=list(app.debug_variable_box['values'])
                self.assertTrue(values)
                self.assertTrue(all('(vehicle.' in value for value in values))
                app.debug_variable_group.set('\u5168\u90e8')
                app._refresh_variable_choices()
                app.debug_variable_box.set('USS_FML1_Dis')
                app._refresh_variable_choices(app.debug_variable_box)
                matches=list(app.debug_variable_box['values'])
                self.assertEqual(len(matches),1)
                self.assertEqual(app._key_from_display(matches[0]),'algorithm.USS_FML1_Dis')
                app.debug_variable_box.set(matches[0]);app._debug_add_variable()
                self.assertIn('algorithm.USS_FML1_Dis',app.debug_watch_keys)
                app.debug_watch_list.selection_set(0);app._debug_remove_variable()
                self.assertNotIn('algorithm.USS_FML1_Dis',app.debug_watch_keys)
                app.destroy()
        finally:
            if old is None:os.environ.pop('PUBLIC_SIM_HOME',None)
            else:os.environ['PUBLIC_SIM_HOME']=old

    def test_debug_start_replay_switches_to_debug_mode(self):
        from sim_app import Workbench
        old=os.environ.get('PUBLIC_SIM_HOME')
        try:
            with tempfile.TemporaryDirectory() as folder:
                os.environ['PUBLIC_SIM_HOME']=folder
                asc=Path(folder)/'case.asc';asc.write_text('base hex timestamps absolute\n',encoding='utf-8')
                app=Workbench(smoke=True);app.files=[asc];app.run_mode.set('newlog')
                with patch.object(app,'_start') as starter:
                    app._debug_start_replay()
                self.assertEqual(app.run_mode.get(),'debug')
                starter.assert_called_once_with('run')
                app.destroy()
        finally:
            if old is None:os.environ.pop('PUBLIC_SIM_HOME',None)
            else:os.environ['PUBLIC_SIM_HOME']=old

    def test_workspace_round_trip_without_autorun(self):
        from sim_app import Workbench
        old=os.environ.get('PUBLIC_SIM_HOME')
        try:
            with tempfile.TemporaryDirectory() as folder:
                os.environ['PUBLIC_SIM_HOME']=folder
                asc=Path(folder)/'case.asc';asc.write_text('base hex timestamps absolute\n',encoding='utf-8')
                workspace=Path(folder)/'case.workspace.json'
                app=Workbench(smoke=True);app.files=[asc];app.run_mode.set('debug');app.debug_condition.set('algorithm.USS_FML1_Dis > 200');app._set_outputs(['trace','asc_new'],'交互调试')
                payload=app._workspace_payload();workspace.write_text(json.dumps(payload,ensure_ascii=False),encoding='utf-8');app.destroy()
                app=Workbench(smoke=True);app.files=[]
                with patch('sim_app.filedialog.askopenfilename',return_value=str(workspace)):
                    app._load_workspace()
                self.assertEqual([str(x) for x in app.files],[str(asc.resolve())]);self.assertEqual(app.run_mode.get(),'debug');self.assertEqual(app.debug_condition.get(),'algorithm.USS_FML1_Dis > 200');self.assertEqual(app._outputs(),['asc_new','trace']);self.assertIsNone(app.process);app.destroy()
        finally:
            if old is None:os.environ.pop('PUBLIC_SIM_HOME',None)
            else:os.environ['PUBLIC_SIM_HOME']=old

    def test_source_debugger_opens_from_03_action(self):
        """03页面源码断点入口创建独立源码窗口且不启动回灌。"""
        from sim_app import Workbench
        from unittest.mock import Mock
        app=Workbench(smoke=True)
        try:
            with patch('source_debugger_ui.SourceDebuggerWindow',return_value=Mock()) as window:
                app._debug_open_source_debugger()
            window.assert_called_once_with(app)
            self.assertIsNone(app.process)
        finally:
            app.destroy()

    def test_source_debug_run_binds_worker_job_to_command_and_status_files(self):
        """源码调试worker配置独立的任务内MI命令和状态文件。"""
        from sim_app import Workbench
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ,{'PUBLIC_SIM_HOME':folder}):
            root=Path(folder);asc=root/'case.asc';asc.write_text('base hex timestamps absolute\n',encoding='utf-8')
            output=root/'output';app=Workbench(smoke=True);app.files=[asc];app.output.set(str(output));app.run_mode.set('debug')
            config={'repo':str(root),'source_digest':'fixture-source','dll_sha256':'fixture-dll',
                    'global_variables_sha256':'fixture-globals','breakpoints':[{'source':'src.c','line':4,'sha256':'source-file'}],
                    'watchpoints':[]}
            process=Mock();process.poll.return_value=None
            try:
                with patch('sim_app.require_current_host'),patch('sim_app._spawn_owned_process_tree',return_value=process),\
                     patch.object(app,'_save'),patch.object(app,'_printf_start'),patch.object(app,'_printf_poll'),\
                     patch.object(app,'_refresh_version'):
                    app._start('run',source_debug=config)
                job=json.loads((app.job/'job.json').read_text(encoding='utf-8'))
                source=job['source_debug']
                self.assertTrue(Path(source['command_path']).is_file())
                self.assertTrue(Path(source['status_path']).is_file())
                self.assertEqual(source['repo'],config['repo'])
                self.assertEqual(source['breakpoints'],config['breakpoints'])
            finally:
                app.process=None
                app.destroy()

if __name__=='__main__':unittest.main(verbosity=2)
