
# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_wave_gui.py
import unittest,tempfile,os,json
from pathlib import Path
from unittest.mock import patch


class WaveGuiTests(unittest.TestCase):
    def setUp(self):
        """独立保存测试设置；模拟任务启动时隔离真实DLL准入。"""
        from tests.gui_support import isolated_studio
        context=isolated_studio();context.__enter__()
        self.addCleanup(context.__exit__,None,None,None)
        guard=patch('sim_app.require_current_host');guard.start();self.addCleanup(guard.stop)

    def test_mode_gate_persists_and_enters_job_not_direct_kpi(self):
        from sim_app import Workbench
        with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{'PUBLIC_SIM_HOME':folder}):
            app=Workbench(smoke=True)
            try:
                app.require_wave_mode.set(True);app._save()
                self.assertTrue(app._workspace_payload()['settings']['require_wave_mode'])
                source=Path(folder)/'case.asc';source.write_text('base hex timestamps absolute\n',encoding='utf-8')
                app.files=[source];app.verification.set('live');app._set_outputs(['trace'],'自定义')
                with patch('sim_app._spawn_owned_process_tree') as launch,patch('sim_app.messagebox.showerror') as error:
                    app._start('run')
                error.assert_not_called();launch.assert_called_once()
                spec=json.loads((app.job/'job.json').read_text(encoding='utf-8'))
                self.assertTrue(spec['require_wave_mode'])
            finally:app.destroy()
            second=Workbench(smoke=True)
            try:self.assertTrue(second.require_wave_mode.get())
            finally:second.destroy()

    def test_timeline_status_follows_selected_observation(self):
        from sim_app import Workbench
        from trace_store import TraceWriter
        from diagnostic_catalog import variable_definitions
        with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{'PUBLIC_SIM_HOME':folder}):
            path=Path(folder)/'交互诊断记录.sqlite3'
            variables=[v for v in variable_definitions()if v.key.startswith('wave.') or v.key=='time_ms']
            with TraceWriter(path,variables,{})as w:
                w.append(0,0,{'time_ms':0,'wave.valid':0,'wave.rte_mode':0})
                w.append(1,20,{'time_ms':20,'wave.valid':1,'wave.recorded_mode':1,'wave.actual_operating_mode':4,'wave.rte_mode':1,'wave.pdc_mode':1})
            app=Workbench(smoke=True)
            try:
                self.assertTrue(app._attach_debug_trace(path))
                app._studio_cursor(20);self.assertIn('高定频',app.debug_wave_status.get())
                app._studio_cursor(0);self.assertIn('不可作实车',app.debug_wave_status.get())
                self.assertIn('wave.recorded_mode',app.debug_definitions)
                self.assertEqual(len(app.debug_curve_boxes),4)
            finally:app.destroy()


if __name__=='__main__':unittest.main()
