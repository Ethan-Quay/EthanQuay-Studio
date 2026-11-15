"""Engineering import/export, embedded editing and async distance parsing contracts."""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_engineering_tools.py
import contextlib
import json
import math
import os
import subprocess
import sys
from pathlib import Path
import tempfile
import time
import tkinter as tk
import unittest
from unittest.mock import patch

import engineering_paths as paths
import zone_editor as zone
import probe_distances as probe


@contextlib.contextmanager
def environment():
    with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'PUBLIC_SIM_DATA_HOME': folder}):
        yield Path(folder)


class ImportPathTests(unittest.TestCase):
    """验证调用方预先设置路径时，应用仍解析实际回灌模块。"""

    def test_replay_module_precedes_same_named_package(self):
        """子进程模拟含全部子目录的PYTHONPATH，检查模块来源与关键符号。"""
        app = Path(__file__).resolve().parents[1]
        paths = [str(app / name) for name in ('core', 'agent', 'replay', 'capture', 'analysis', 'a2l', 'tools_pages', 'build')]
        env = dict(os.environ, PYTHONPATH=os.pathsep.join(paths + [str(app)]))
        result = subprocess.run([sys.executable, '-c', 'import sim_app,replay; assert hasattr(replay,"FINAL")'],
                                cwd=app, env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)


class ZoneIntegrationTests(unittest.TestCase):
    def project(self):
        cfg = zone.default_render_config()
        return zone.build_vehicle_project(brand='TEST', model='PUBLIC_SENSOR', source_excel='',
            vehicle_length=cfg.vehicle_length, vehicle_width=cfg.vehicle_width,
            wheelbase=cfg.wheelbase, front_overhang=cfg.front_overhang,
            rear_overhang=cfg.rear_overhang, probes=zone.default_probe_specs(),
            groups=zone.parse_groups_from_c_text(zone.DEFAULT_INLINE_C_TEXT))

    def test_library_and_backup_roundtrip_do_not_write_installation(self):
        with environment() as folder:
            project = self.project()
            saved = zone.save_vehicle_project(project)
            self.assertTrue(saved.is_relative_to(folder))
            self.assertEqual(zone.load_vehicle_project(saved).groups, project.groups)
            backup = zone.create_vehicle_backup(project)
            self.assertTrue(backup.is_relative_to(folder))
            self.assertEqual(zone.load_vehicle_project(backup).probes, project.probes)
            self.assertTrue(zone.list_vehicle_library_files())
            saved.write_text(saved.read_text(encoding='utf-8')+'\n', encoding='utf-8')
            before = saved.read_bytes()
            paths.seed_vehicle_library()
            self.assertEqual(saved.read_bytes(), before)

    def test_c_svg_and_excel_roundtrip(self):
        with environment() as folder:
            project = self.project()
            for index, item in enumerate(project.probes):
                item.height_std, item.height_low, item.height_high = 1 + index, 100 + index, 200 + index
            code = zone.generate_full_c_code(project)
            self.assertEqual(zone.parse_groups_from_c_text(code), project.groups)
            self.assertIn('PDC_SNS_CH_FML', code)
            self.assertIn('PDC_SNS_CH_RMR', code)
            svg = folder/'preview.svg'
            zone.render_svg(project.groups, svg, project.config)
            self.assertIn('<svg', svg.read_text(encoding='utf-8'))
            xlsx = folder/'vehicle.xlsx'
            zone.export_upper_computer_excel(project, xlsx)
            loaded = zone.load_vehicle_project_from_excel(xlsx)
            self.assertEqual(loaded.groups, project.groups)
            self.assertEqual(len(loaded.probes), 12)
            self.assertEqual([(p.name, p.height_std, p.height_low, p.height_high) for p in loaded.probes],
                             [(p.name, p.height_std, p.height_low, p.height_high) for p in project.probes])

    def test_missing_height_is_preserved_and_c_export_refuses(self):
        with environment() as folder:
            project = self.project()
            project.probes[0].height_std = 0.0
            target = folder / 'missing.xlsx'
            zone.export_upper_computer_excel(project, target)
            loaded = zone.load_vehicle_project_from_excel(target)
            self.assertEqual(loaded.probes[0].height_std, 0.0)
            self.assertIsNone(loaded.probes[0].height_low)
            with self.assertRaisesRegex(ValueError, '未提供或无效'):
                zone.generate_full_c_code(loaded)

    def test_source_import_does_not_invent_height_or_yaw_degrees(self):
        rows = [{'探头位置': name, '探头X坐标': '1', '探头Y坐标': '2', '探头角度(弧度值)': '0.5',
                 '探头安装高度_标准悬架': '0', '探头安装高度_低悬架': '',
                 '探头安装高度_高悬架': '300', '探头角度(角度值)': ''}
                for group in ('FRONT', 'REAR') for name in zone.SENSOR_ORDER[group]]
        probes = zone._build_source_probe_specs(rows)
        self.assertEqual(probes[0].height_std, 0.0)
        self.assertIsNone(probes[0].height_low)
        self.assertEqual(probes[0].height_high, 300.0)
        self.assertAlmostEqual(probes[0].computed_yaw_deg(), math.degrees(.5), places=2)

    def test_invalid_geometry_rejected(self):
        for length, width, wheelbase, front, rear in [(0, 1, 1, 0, 0), (10, -1, 5, 1, 1),
                                                       (10, 1, 11, 1, 1), (10, 1, 5, -1, 1),
                                                       (float('nan'), 1, 5, 1, 1), (10, 1, 5, 4, 4)]:
            with self.subTest(values=(length, width, wheelbase, front, rear)), self.assertRaises(ValueError):
                zone.build_vehicle_project(brand='TEST', model='TEST', source_excel='', vehicle_length=length,
                    vehicle_width=width, wheelbase=wheelbase, front_overhang=front, rear_overhang=rear,
                    probes=zone.default_probe_specs())
        data = zone._project_to_dict(self.project())
        del data['vehicle']['vehicle_width']
        with self.assertRaisesRegex(ValueError, '缺少车身尺寸'):
            zone._project_from_dict(data)

    def test_generated_middle_lines_are_centered_on_vehicle_axis(self):
        """Studio一键分区的PDC_AREA_LINE_2_3是中线，起终点Y固定为0。"""
        probes = zone.default_probe_specs()
        groups = zone.generate_area_lines_from_probes(probes)
        front, rear = groups['FRONT'][2], groups['REAR'][2]
        self.assertEqual((front[1], front[3]), (0.0, 0.0))
        self.assertEqual((rear[1], rear[3]), (0.0, 0.0))
        ordered = {probe.normalized_name(): probe for probe in probes}
        self.assertEqual(front[0], (ordered['FML'].x + ordered['FMR'].x) / 2)
        self.assertEqual(rear[0], (ordered['RML'].x + ordered['RMR'].x) / 2)
        self.assertEqual(front[2], front[0] + zone.FIXED_AREA_LINE_LENGTH_MM)
        self.assertEqual(rear[2], rear[0] - zone.FIXED_AREA_LINE_LENGTH_MM)

    def test_geometry_and_guarded_exports(self):
        groups = zone.generate_area_lines_from_probes(zone.default_probe_specs())
        self.assertEqual([len(groups[k]) for k in ('FRONT', 'REAR')], [5, 5])
        for lines in groups.values():
            for sx, sy, ex, ey in lines:
                self.assertAlmostEqual(math.hypot(ex-sx, ey-sy), 1500, delta=.01)
        with environment() as folder:
            repo=folder/'formal';repo.mkdir()
            with self.assertRaises(ValueError):paths.write_export(repo/'cfg.c', 'test', repo)
            self.assertFalse((repo/'cfg.c').exists())
            self.assertEqual(paths.write_export(folder/'exports/cfg.c', 'test', repo).read_text(), 'test')

    def test_all_zone_gui_exports_block_formal_repository(self):
        with environment() as folder:
            repo=folder/'formal';repo.mkdir()
            root=tk.Tk();root.withdraw()
            try:
                editor=zone.ZoneEditor(root, protected_repo=lambda: str(repo))
                with patch('zone_editor.messagebox.showerror') as error, patch('zone_editor.filedialog.asksaveasfilename', return_value=str(repo/'zone.c')):
                    editor._export_full_c_file()
                    self.assertEqual(error.call_count,1)
                with patch('zone_editor.messagebox.showerror') as error, patch('zone_editor.filedialog.asksaveasfilename', return_value=str(repo/'zone.xlsx')):
                    editor._export_upper_excel()
                    self.assertEqual(error.call_count,1)
                editor.output_path_var.set(str(repo/'zone.svg'))
                editor.save_svg_var.set(True)
                with patch('zone_editor.messagebox.showerror') as error:
                    editor._generate()
                    self.assertEqual(error.call_count,1)
                self.assertEqual(list(repo.iterdir()),[])
            finally:root.destroy()

    def test_embedded_editor_preview_modify_undo_and_save(self):
        with environment():
            root=tk.Tk();root.withdraw()
            try:
                editor=zone.ZoneEditor(root);editor.pack(fill='both',expand=True)
                root.update()
                self.assertEqual(len(editor.probe_table.get_children()), 12)
                self.assertEqual(len(editor.area_table.get_children()), 10)
                self.assertTrue(editor.preview_canvas.find_all())
                original=zone._copy_groups(editor._last_groups)
                changed=zone._copy_groups(original)
                changed['FRONT'][0]=(3400., 800., 4100., 2100.)
                editor._push_undo_groups()
                editor._apply_groups_state(changed)
                editor._undo_area_change()
                self.assertEqual(editor._last_groups, original)
                editor._save_vehicle()
                self.assertTrue(editor._current_project_path.is_file())
            finally:root.destroy()


class ProbeIntegrationTests(unittest.TestCase):
    def fixture(self, folder):
        dbc=folder/'test.dbc'
        signals=''.join(f' SG_ PDC_{sensor}_Dis : {i*16}|16@1+ (1,0) [0|65535] "cm" ECU\n' for i,sensor in enumerate(probe.PROBE_DISPLAY_ORDER))
        dbc.write_text('VERSION ""\nNS_ :\nBS_:\nBU_: ECU\nBO_ 768 PDC_App_Sig: 24 ECU\n'+signals,encoding='utf-8')
        asc=folder/'test.asc'
        asc.write_text('date Sat Oct 10 11:34:48:324 2026\n'+''.join(f'{t:.3f} CANFD 1 300 Rx d 12 24 '+ ' '.join([f'{distance:02X} 00']*12)+'\n' for t,distance in [(0,60),(.02,20)]),encoding='utf-8')
        return dbc,asc

    def test_capture_date_formats_do_not_depend_on_locale(self):
        cases = {
            'date Sat Oct 10 11:34:48:324 2026':'2026-10-10T11:34:48.324',
            'date Sat Oct 10 11:34:48.324 2026':'2026-10-10T11:34:48.324',
            'date Sat Oct 10 11:34:48 PM 2026':'2026-10-10T23:34:48.000',
            'date Sat Oct 10 12:00:00 AM 2026':'2026-10-10T00:00:00.000',
            'date Sat Oct 10 12:00:00 PM 2026':'2026-10-10T12:00:00.000',
        }
        for header, expected in cases.items():
            with self.subTest(header=header):
                self.assertEqual(probe.parse_header_date(header).isoformat(timespec='milliseconds'),expected)
        self.assertIsNone(probe.parse_header_date('date unsupported format'))
        self.assertIsNone(probe.parse_header_date('date Sat Oct 32 11:34:48 2026'))

    def test_distance_decode_and_exports_preserve_values(self):
        with environment() as folder:
            dbc,asc=self.fixture(folder)
            results=probe.process_files(dbc,asc,folder/'output')
            self.assertEqual(len(results),1)
            self.assertEqual([r['FML'] for r in results[0].rows],[60,20])
            self.assertEqual(results[0].rows[0]['timestamp'],'2026-10-10T11:34:48.324')
            self.assertTrue(results[0].csv_wide_path.is_file())
            self.assertTrue(results[0].csv_long_path.is_file())
            self.assertIn('<svg',results[0].svg_path.read_text(encoding='utf-8'))
            self.assertFalse(probe.get_distance_source_config('external').available)
            for key in (probe.DISTANCE_SOURCE_DECE,probe.DISTANCE_SOURCE_ECHO):
                self.assertTrue(probe.get_distance_source_config(key).available)

    def three_source_fixture(self, folder):
        """DBC/ASC with PDC_App_Sig + DC_CE_Front/Rear + 12 <probe>_EchoData messages."""
        sensors=list(probe.PROBE_DISPLAY_ORDER)
        lines=['VERSION ""','NS_ :','BS_:','BU_: ECU','']
        lines.append('BO_ 768 PDC_App_Sig: 32 ECU')
        for i,sensor in enumerate(sensors):
            lines.append(f' SG_ PDC_{sensor}_Dis : {i*16}|16@1+ (1,0) [0|65535] "cm" ECU')
        for message_id,group in ((512,sensors[:6]),(513,sensors[6:])):
            name='DC_CE_Front' if message_id==512 else 'DC_CE_Rear'
            lines.append(f'BO_ {message_id} {name}: 16 ECU')
            for i,sensor in enumerate(group):
                lines.append(f' SG_ {sensor}_RxObj1_Dis : {i*16}|16@1+ (1,0) [0|65535] "cm" ECU')
        for index,sensor in enumerate(sensors):
            lines.append(f'BO_ {1780+index} {sensor}_EchoData: 8 ECU')
            lines.append(f' SG_ Master_Distance_0 : 0|16@1+ (1,0) [0|65535] "" ECU')
        dbc=folder/'three.dbc'
        dbc.write_text('\n'.join(lines)+'\n',encoding='utf-8')

        def payload(values):
            return ' '.join(f'{value & 0xFF:02X} {(value >> 8) & 0xFF:02X}' for value in values)

        def frame(timestamp,message_id,values):
            data=payload(values)
            return f'{timestamp:.3f} CANFD 1 {message_id:03X} Rx d {len(values)*2} {len(values)*2} {data}\n'

        asc=folder/'three.asc'
        body=['date Sat Oct 10 11:34:48:324 2026\n']
        for timestamp,base in ((0.0,0),(0.02,100)):
            body.append(frame(timestamp,768,[base+value for value in range(1,13)]))
            body.append(frame(timestamp,512,[base+201+value for value in range(1,7)]))
            body.append(frame(timestamp,513,[base+201+value for value in range(7,13)]))
            for index in range(12):
                body.append(frame(timestamp,1780+index,[base*10+301+index]))
        asc.write_text(''.join(body),encoding='utf-8')
        return dbc,asc

    def test_distance_sources_are_exclusive_and_unit_normalised(self):
        with environment() as folder:
            dbc,asc=self.three_source_fixture(folder)
            self.assertEqual(probe.DISTANCE_SOURCE_ORDER,(probe.DISTANCE_SOURCE_INTERNAL,probe.DISTANCE_SOURCE_DECE,probe.DISTANCE_SOURCE_ECHO))
            for key in probe.DISTANCE_SOURCE_ORDER:
                signals=probe.parse_dbc_signals(dbc,key)
                self.assertEqual([signal.sensor_name for signal in signals],list(probe.PROBE_DISPLAY_ORDER))
            internal=probe.process_files(dbc,asc,folder/'out',distance_source=probe.DISTANCE_SOURCE_INTERNAL)[0]
            self.assertEqual(internal.rows[0]['FLS'],1)
            self.assertEqual(internal.rows[0]['RLS'],7)
            dece=probe.process_files(dbc,asc,folder/'out',distance_source=probe.DISTANCE_SOURCE_DECE)[0]
            self.assertEqual(dece.rows[0]['FLS'],202)
            self.assertEqual(dece.rows[0]['RLS'],208)
            echo=probe.process_files(dbc,asc,folder/'out',distance_source=probe.DISTANCE_SOURCE_ECHO)[0]
            self.assertAlmostEqual(echo.rows[0]['FLS'],30.1,places=6)
            self.assertAlmostEqual(echo.rows[0]['RLS'],30.7,places=6)
            # 三个口径各自成文件，互不覆盖；每次只产出一个口径的结果。
            wide={internal.csv_wide_path.name,dece.csv_wide_path.name,echo.csv_wide_path.name}
            self.assertEqual(len(wide),3)
            for path in (internal.csv_wide_path,dece.csv_wide_path,echo.csv_wide_path):
                self.assertTrue(path.is_file())
            self.assertEqual(echo.distance_source,probe.DISTANCE_SOURCE_ECHO)

    def test_gui_exposes_three_way_source_selector(self):
        with environment() as folder:
            dbc,asc=self.three_source_fixture(folder)
            root=tk.Tk();root.withdraw()
            try:
                from tkinter import ttk
                frame=ttk.Frame(root);frame.pack()
                panel=probe.ProbeDistanceGui(frame,embedded=True,dbc=str(dbc),input_path=str(asc),output_path=str(folder/'gui'))
                buttons=[child for child in panel.source_frame.winfo_children() if child.winfo_class()=='TRadiobutton']
                self.assertEqual([button.cget('text') for button in buttons],['PDC/SDW 报文','DECE 输出','原始回波'])
                self.assertEqual([button.cget('value') for button in buttons],list(probe.DISTANCE_SOURCE_ORDER))
                self.assertIn('PDC_App_Sig',panel.source_note_var.get())
                panel.distance_source_var.set(probe.DISTANCE_SOURCE_ECHO)
                panel._on_source_change()
                self.assertIn('Master_Distance_0',panel.source_note_var.get())
                self.assertIn('原始回波',panel.status_var.get())
            finally:root.destroy()

    def test_distance_batch_cancel_is_explicit_and_writes_no_success_files(self):
        """已取消的距离作业在输出成功前停止，不生成假成功结果。"""
        from threading import Event
        with environment() as folder:
            dbc, asc = self.fixture(folder)
            output = folder / 'cancelled'
            cancel = Event()
            cancel.set()
            with self.assertRaises(probe.ProcessingCancelled):
                probe.process_files(dbc, asc, output, cancel_event=cancel)
            self.assertFalse(any(output.glob('*_wide.csv')))

    def test_distance_exports_reject_formal_repository(self):
        with environment() as folder:
            dbc,asc=self.fixture(folder)
            repo=folder/'formal';repo.mkdir()
            with self.assertRaises(ValueError):
                probe.process_files(dbc,asc,repo/'exports',protected_repo=str(repo))
            self.assertEqual(list(repo.iterdir()),[])

    def test_embedded_parse_runs_asynchronously_without_replacing_theme(self):
        with environment() as folder:
            dbc,asc=self.fixture(folder)
            root=tk.Tk();root.withdraw()
            try:
                from tkinter import ttk
                style=ttk.Style(root);style.theme_use('clam')
                style.configure('Primary.TButton',background='#123456')
                frame=ttk.Frame(root);frame.pack()
                panel=probe.ProbeDistanceGui(frame,embedded=True,dbc=str(dbc),input_path=str(asc),output_path=str(folder/'out'))
                self.assertEqual(style.lookup('Primary.TButton','background'),'#123456')
                with patch.object(panel,'_finish_run',wraps=panel._finish_run) as finish, patch('probe_distances.messagebox.showerror') as error:
                    panel._run()
                    deadline=time.monotonic()+10
                    while panel._running and time.monotonic()<deadline:
                        root.update();time.sleep(.01)
                    self.assertFalse(panel._running)
                    error.assert_not_called()
                    finish.assert_called_once()
                    self.assertEqual(len(panel.results[0].rows),2)
                    previous = panel._result_job['id']
                    self.assertEqual(panel._result_job['status'], 'completed')
                    panel.output_var.set(str(folder/'out-failure'))
                    with patch('probe_distances.process_files', side_effect=ValueError('synthetic failure')):
                        panel._run()
                        deadline=time.monotonic()+10
                        while panel._running and time.monotonic()<deadline:
                            root.update();time.sleep(.01)
                    self.assertEqual(panel._current_job['status'], 'failed')
                    self.assertNotEqual(panel._current_job['id'], previous)
                    self.assertEqual(panel._result_job['id'], previous)
                    self.assertEqual(len(panel.results[0].rows),2)
            finally:root.destroy()


if __name__=='__main__':unittest.main(verbosity=2)
