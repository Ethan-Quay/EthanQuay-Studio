"""EXAMPLE_MODEL已核对资料、供体、只读权限和真实Tk入口回归。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_vehicle_intake.py
from __future__ import annotations

import copy
import hashlib
from pathlib import Path
import tempfile
import threading
import time
import tkinter as tk
import unittest
from unittest.mock import patch

import project_context
import vehicle_intake as intake
import workflow_runner as wf
from ai_workspace_page import AiWorkspacePage
from tests.gui_support import TkTestCase, isolated_studio


class VehicleIntakeTests(TkTestCase):
    """使用当前工程真实口径和独立资料副本验证，不触及固件和用户状态。"""

    def setUp(self):
        """复制最小真实输入集合，允许更改副本以验证失效路径。"""
        super().setUp()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name) / '隔离 车型核对'
        self.public_root = project_context.workspace()
        self.firmware_root = project_context.current_project_root()
        fixture_sources = []
        for key, relative, label, expected in intake._SOURCES:
            source_root = self.firmware_root if key == 'firmware' else self.public_root
            source = source_root / relative
            target = self.repo / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            raw = source.read_bytes()
            target.write_bytes(raw)
            if key == 'firmware':
                normalized_sha = hashlib.sha256(raw.replace(b'\r\n', b'\n')).hexdigest()
                fixture_sources.append((key, relative, label, normalized_sha))
            else:
                fixture_sources.append((key, relative, label, expected))
        expected_sources = patch.object(intake, '_SOURCES', tuple(fixture_sources))
        expected_sources.start()
        self.addCleanup(expected_sources.stop)

    def test_separate_public_and_firmware_roots_match_isolated_snapshot(self):
        """PUBLIC证据与外部固件分仓时，同一来源核验结果保持一致。"""
        result = intake.inspect_vehicle_intake(self.firmware_root, public_root=self.public_root)
        isolated = intake.inspect_vehicle_intake(self.repo)
        self.assertEqual(result, isolated)
        self.assertEqual(result['sources']['input']['root'], 'project-protocol')
        self.assertEqual(result['sources']['firmware']['root'], 'firmware')

    def test_real_installation_and_recommendations(self):
        """EXAMPLE_MODEL前后均用满载值，供体可核对，缺尺寸不代表通过初始化。"""
        before = hashlib.sha256((self.repo / intake._FIRMWARE).read_bytes()).hexdigest()
        result = intake.inspect_vehicle_intake(self.repo)
        probes = result['probes']
        self.assertEqual(len(probes), 12)
        self.assertEqual([(probes[c]['pdf_id'], probes[c]['name'], probes[c]['height_full_mm'])
                          for c in ('FML', 'FMR', 'RML', 'RMR')],
                         [('F3', 'FLM', 513), ('F4', 'FRM', 513), ('R3', 'RLM', 514), ('R4', 'RRM', 514)])
        self.assertEqual((probes['FMR']['y_mm'], probes['RML']['yaw_deg'], probes['RMR']['yaw_deg']), (-345, -5.6, 5.6))
        self.assertEqual(result['groups']['front']['recommended'], ['EXAMPLE_MODEL_A'])
        self.assertEqual(result['groups']['rear']['recommended'], ['EXAMPLE_MODEL_B'])
        by_name = {r['vehicle']: r for r in result['groups']['rear']['candidates']}
        self.assertEqual([by_name[v]['mean_abs_height_delta_mm'] for v in ('EXAMPLE_MODEL_B', 'EXAMPLE_MODEL_A')], [46, 47])
        self.assertTrue(by_name['EXAMPLE_MODEL_C']['historical'])
        self.assertEqual(result['case_status'], 'needs_input')
        self.assertEqual(set(result['missing_dimensions']), {'length_mm', 'width_mm', 'wheelbase_mm', 'front_overhang_mm', 'rear_overhang_mm'})
        self.assertEqual(result['bumper_compensation'], 'deferred')
        self.assertFalse(result['threshold_donor_selected'] or result['firmware_generated'])
        self.assertEqual(result['sources']['firmware']['sha256'], before)
        self.assertEqual(hashlib.sha256((self.repo / intake._FIRMWARE).read_bytes()).hexdigest(), before)

    def test_source_loss_and_mutation(self):
        """旧快照完整保留，缺原始资料或修改公共参数/提取记录都会明确失败。"""
        original = intake.inspect_vehicle_intake(self.repo)
        for _, relative, label, _ in intake._SOURCES:
            with self.subTest(source=label):
                path = self.repo / relative
                raw = path.read_bytes()
                path.write_bytes(raw + b' ')
                with self.assertRaisesRegex(ValueError, '版本不一致'):
                    intake.inspect_vehicle_intake(self.repo)
                path.unlink()
                with self.assertRaisesRegex(ValueError, '不存在或不可读'):
                    intake.inspect_vehicle_intake(self.repo)
                path.write_bytes(raw)
        self.assertEqual(intake.inspect_vehicle_intake(self.repo), original)

    def test_lf_checkout_preserves_calculation(self):
        """Git换行差异可兼容，但结果仍带实际文件指纹。"""
        original = intake.inspect_vehicle_intake(self.repo)
        for _, relative, _, _ in intake._SOURCES:
            path = self.repo / relative
            path.write_bytes(path.read_bytes().replace(b'\r\n', b'\n'))
        current = intake.inspect_vehicle_intake(self.repo)
        self.assertEqual(current['groups'], original['groups'])
        for source in current['sources'].values():
            self.assertEqual(source['sha256'], source['lf_sha256'])

    def test_missing_height_and_historical_tie(self):
        """一侧满载缺失不得排序；历史车型即使高度相等也不入选。"""
        probes = copy.deepcopy(intake.inspect_vehicle_intake(self.repo)['probes'])
        channels = ('FML', 'FMR')
        installed = {c: {'x_mm': 0, 'y_mm': 0, 'yaw_rad': 0, 'height_mm': 513} for c in channels}
        donors = {vehicle: copy.deepcopy(installed) for vehicle in ('EXAMPLE_MODEL_A', 'EXAMPLE_MODEL_B', 'EXAMPLE_MODEL_C')}
        donors['EXAMPLE_MODEL_B']['FML']['x_mm'] = 3700
        tied = intake._compare_group(probes, donors, channels)
        self.assertEqual(tied['recommended'], ['EXAMPLE_MODEL_B', 'EXAMPLE_MODEL_A'])
        probes['FML']['height_full_mm'] = None
        missing = intake._compare_group(probes, donors, channels)
        self.assertEqual(missing['recommended'], [])
        self.assertEqual(missing['missing_full_height'], ['F3'])
        self.assertIsNone(missing['candidates'][0]['channels'][0]['delta_height_mm'])

    def test_manual_only_resume_preserves_status_and_rejects_stale_sources(self):
        """停止前没有结果，源改变后恢复会失败；模型不能借此进入或读正文。"""
        store = wf.WorkflowStore(self.repo / '.public-studio/workflows')
        checks = {'inspect_vehicle_intake': lambda: intake.inspect_vehicle_intake(self.repo)}
        service = wf.WorkflowService(store, lambda _stop: checks)
        record = store.create('vehicle_intake', project_id='vehicle-p1')
        token = threading.Event()
        token.set()
        stopped = wf.run_workflow(store, record['id'], checks, token)
        self.assertEqual(stopped['status'], 'cancelled')
        self.assertEqual(stopped['steps'][0]['attempts'], 0)
        for action, args in [('start', {'kind': 'vehicle_intake'}), *[(a, {'run_id': record['id']})
                             for a in ('resume', 'cancel', 'status', 'report')]]:
            self.assertFalse(service.tool(action, project_id='vehicle-p1', **args)['success'])
        self.assertEqual(service.tool('list', project_id='vehicle-p1')['runs'], [])
        self.assertFalse(service.tool('report', project_id='vehicle-p2', run_id=record['id'])['success'])
        firmware = self.repo / intake._FIRMWARE
        raw = firmware.read_bytes()
        firmware.write_bytes(raw + b'X')
        failed = wf.run_workflow(store, record['id'], checks)
        self.assertEqual(failed['status'], 'failed')
        self.assertIn('版本不一致', failed['error'])
        firmware.write_bytes(raw)
        completed = wf.run_workflow(store, record['id'], checks)
        self.assertEqual(completed['status'], 'passed')
        self.assertEqual(completed['steps'][0]['attempts'], 2)
        self.assertEqual(len(completed['steps'][0]['prior_failures']), 1)
        self.assertIn('初始化资料待补齐', wf.report_markdown(completed))

    def test_real_ai_page_offline_entry_and_reopen(self):
        """在00页打开并显式执行EXAMPLE_MODEL，关闭和重新打开仍显示本地证据。"""
        with isolated_studio() as state, patch.object(project_context, 'workspace', return_value=self.repo):
            root = tk.Tk()
            root.withdraw()
            try:
                page = AiWorkspacePage(root)
                window = page._show_workflow_window()
                self.assertIsNotNone(window)
                self.assertEqual(list((state / 'workflows').glob('*.json')), [])
                titles = [row['kind'] for row in wf.catalog()]
                window.kind.current(titles.index('vehicle_intake'))
                window.start_button.invoke()
                deadline = time.monotonic() + 5
                while window.service._active and time.monotonic() < deadline:
                    root.update()
                    threading.Event().wait(.01)
                self.assertIsNone(window.service._active)
                window._refresh(schedule=False)
                self.assertIn('初始化资料待补齐', window.status_label.cget('text'))
                shown = window.detail.get('1.0', 'end')
                self.assertIn('F3/FLM：513', shown)
                self.assertIn('R3/RLM：514', shown)
                self.assertIn('高度最接近：EXAMPLE_MODEL_A', shown)
                self.assertIn('高度最接近：EXAMPLE_MODEL_B', shown)
                window.destroy()
                reopened = page._show_workflow_window()
                self.assertIn('R3/RLM：514', reopened.detail.get('1.0', 'end'))
                self.assertEqual(len(list((state / 'workflows').glob('*.json'))), 1)
            finally:
                root.destroy()
