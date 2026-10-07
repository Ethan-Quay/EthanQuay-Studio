"""工程健康显示的真实Tk、后台线程、配置变化、失败和关闭生命周期验证。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_project_health.py
import tempfile
import threading
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from project_page import ProjectHealth, health_rows
from studio_bridge import StudioBridge


def fixture_report(repo):
    """构造仅包含环境事实的报告，不构造硬件或算法通过结论。"""
    return {'repo': str(repo), 'python_version': '3.10', 'gui_environment_ready': True,
            'host_ready': True, 'host_blockers': [],
            'dependencies': {'cantools': {'available': True, 'compatible': True}},
            'artifacts': {'elf': {'exists': True, 'path': str(Path(repo) / 'app.elf')},
                          'hex': {'exists': False, 'path': str(Path(repo) / 'app.hex')}}}


class ProjectHealthTests(unittest.TestCase):
    """隔离窗口与磁盘目录，使用真实事件循环消费后台普通数据。"""

    def setUp(self):
        """构造工程变量和可观察动作，初始布局不执行宿主构建。"""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.update_idletasks()
        self.addCleanup(self.root.destroy)
        self.root.repo = tk.StringVar(self.root, value=self.temp.name)
        self.root.dbc = tk.StringVar(self.root, value='')
        self.root.process = None
        self.root._choose_dbc = Mock()
        self.root._start = Mock()
        self.errors = []
        self.root.report_callback_exception = lambda *args: self.errors.append(args)
        self.health = ProjectHealth(self.root, self.root)
        self.root.project_health = self.health

    def pump(self, condition):
        """在限定时间内处理主线程事件，错误或未完成均作为失败报告。"""
        deadline = time.monotonic() + 4
        while not condition() and time.monotonic() < deadline:
            self.root.update()
            time.sleep(.01)
        self.assertTrue(condition())
        self.assertEqual(self.errors, [])

    def test_health_scope_does_not_infer_hardware_from_files(self):
        """显示文件、依赖、宿主和设备的各自依据，缺失HEX不伪称完整产物。"""
        report = fixture_report(self.temp.name)
        report['host_ready'] = False
        report['host_blockers'] = ['source changed']
        rows = {row[0]: row for row in health_rows(report, {})}
        self.assertEqual(rows['host'][2], '需更新')
        self.assertEqual(rows['hex'][2], '未找到')
        self.assertEqual(rows['hardware'][2], '按设备核验')
        self.assertEqual(rows['model'][2], '待配置')

    def test_background_probe_detail_and_actions(self):
        """诊断离开主线程执行，详情和操作按钮复用当前工程入口。"""
        main_thread = threading.get_ident()
        threads = []

        def probe(repo):
            """记录诊断线程并返回受控报告。"""
            threads.append(threading.get_ident())
            return fixture_report(repo)

        with patch('project_page.diagnose', side_effect=probe):
            self.health.refresh()
            self.pump(lambda: self.health.result['status'] == 'completed')
        self.assertNotEqual(threads[0], main_thread)
        self.root._start.assert_not_called()
        self.health.open()
        self.assertEqual(self.health._tree.item('host', 'values')[1], '就绪')
        buttons = self.health._window.winfo_children()[-1].winfo_children()
        next(w for w in buttons if w.cget('text') == '构建当前宿主').invoke()
        self.root._start.assert_called_once_with('sync')
        with patch('project_page.state_dir', return_value=Path(self.temp.name)), \
             patch('project_page.write_json') as save, patch('project_page.messagebox.showinfo'):
            self.health.export()
        save.assert_called_once()
        self.assertEqual(save.call_args.args[1]['status'], 'completed')

    def test_config_change_discards_old_results_and_does_not_duplicate_active_probe(self):
        """慢检测期间界面仍能响应，配置变更后的旧结果被丢弃并重新核实。"""
        release = threading.Event()
        self.addCleanup(release.set)
        calls = []

        def probe(repo):
            """首轮阻塞，便于验证窗口及配置修改仍可处理。"""
            calls.append(repo)
            release.wait(3)
            return fixture_report(repo)

        with patch('project_page.diagnose', side_effect=probe):
            self.health.refresh()
            self.health.refresh()
            self.assertEqual(len(calls), 1)
            self.root.after(10, lambda: self.root.dbc.set(str(Path(self.temp.name) / 'new.dbc')))
            self.pump(lambda: bool(self.root.dbc.get()))
            release.set()
            self.pump(lambda: self.health.result['status'] == 'completed')
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.health.result['configuration']['dbc'], self.root.dbc.get())

    def test_diagnose_failure_is_visible_and_can_retry(self):
        """检测错误显示真实原因，恢复条件后手动重试可到达新终态。"""
        with patch('project_page.diagnose', side_effect=OSError('fixture denied')):
            self.health.refresh()
            self.pump(lambda: self.health.result['status'] == 'failed')
        self.assertIn('fixture denied', self.health.result['error'])
        with patch('project_page.diagnose', side_effect=fixture_report):
            self.health.refresh()
            self.pump(lambda: self.health.result['status'] == 'completed')

    def test_close_during_probe_leaves_worker_independent_of_tk(self):
        """窗口关闭后后台只返回普通队列数据，不再次调用Tk。"""
        release = threading.Event()
        self.addCleanup(release.set)

        def probe(repo):
            """在页面销毁后完成报告，模拟源码指纹计算仍在运行。"""
            release.wait(3)
            return fixture_report(repo)

        with patch('project_page.diagnose', side_effect=probe):
            self.health.refresh()
            worker = self.health._worker
            self.health.destroy()
            release.set()
            worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(self.errors, [])

    def test_agent_refresh_and_inspect_share_same_status(self):
        """05页Agent刷新只受理检测，随后inspect返回相同真实结果。"""
        bridge = StudioBridge(self.root)
        self.addCleanup(bridge.close)
        with patch('project_page.diagnose', side_effect=fixture_report):
            result = bridge._operate('05', 'refresh_health', {})
            self.assertEqual(result['operation_status'], 'accepted')
            self.assertEqual(result['health']['status'], 'checking')
            self.pump(lambda: self.health.result['status'] == 'completed')
        status = bridge._inspect('05', 'full')
        self.assertEqual(status['health'], self.health.result)
        self.assertTrue(status['health']['report']['host_ready'])

    def test_closed_ai_page_does_not_access_destroyed_tcl_variables(self):
        """AI页面已关闭时不再读取其Tk模型变量，工程诊断仍可完成。"""
        from types import SimpleNamespace
        model = Mock(side_effect=AssertionError('destroyed Tcl variable'))
        self.root.ai_workspace = SimpleNamespace(_closed=True, _client=None, _request_model=model)
        with patch('project_page.diagnose', side_effect=fixture_report):
            self.health.refresh()
            self.pump(lambda: self.health.result['status'] == 'completed')
        model.assert_not_called()
        self.assertFalse(self.health.result['configuration']['model_configured'])
        self.assertEqual(self.health.result['check_id'], 1)


if __name__ == '__main__':
    unittest.main()
