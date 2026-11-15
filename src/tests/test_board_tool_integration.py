
# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_board_tool_integration.py
from tests.gui_support import isolated_studio
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import board_tool_bridge as bridge
from build_gui_exe import BOARD_TOOL_FILES, copy_board_tool_sources


def make_tool(folder):
    tool = Path(folder) / "tools" / "pdc_xcp_gui"
    tool.mkdir(parents=True)
    for name in bridge.REQUIRED_TOOL_FILES:
        (tool / name).write_text("# fixture\n", encoding="utf-8")
    return tool


class BoardToolBridgeTests(unittest.TestCase):
    def test_package_manifest_copies_only_whitelisted_tool_sources(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "repo"
            source = root / "tools" / "pdc_xcp_gui"
            source.mkdir(parents=True)
            for name in BOARD_TOOL_FILES:
                (source / name).write_text(f"# {name}\n", encoding="utf-8")
            extra = source / "_validation_output"
            extra.mkdir()
            (extra / "captured.asc").write_text("not a distributable source", encoding="utf-8")
            engine = Path(folder) / "engine"

            result = copy_board_tool_sources(root, engine)

            packaged = engine / 'board_tools'
            self.assertEqual(set(result["files_sha256"]), set(BOARD_TOOL_FILES))
            self.assertEqual({p.name for p in packaged.iterdir()}, set(BOARD_TOOL_FILES))
            self.assertFalse((packaged / "_validation_output").exists())

    def test_resolve_requires_complete_whitelisted_source(self):
        with tempfile.TemporaryDirectory() as folder:
            tool = make_tool(folder)
            self.assertEqual(bridge.resolve_tool_directory(explicit=tool), tool.resolve())
            (tool / "record_replay_asc.py").unlink()
            with self.assertRaisesRegex(FileNotFoundError, '显式板载工具目录'):
                bridge.resolve_tool_directory(explicit=tool)

    def test_contract_check_is_offline_and_reports_pool_count(self):
        with tempfile.TemporaryDirectory() as folder:
            tool = make_tool(folder)
            a2l = Path(folder) / "input.a2l"
            dbc = Path(folder) / "input.dbc"
            a2l.write_text("A2L", encoding="utf-8")
            dbc.write_text("DBC", encoding="utf-8")

            class Recorder:
                REPLAY_INPUT_SPECS = ("input",)

                @staticmethod
                def parse_a2l_locations(path, specs):
                    self.assertEqual(path, a2l.resolve())
                    return [type("Location", (), {"spec": type("Spec", (), {"frame_id": 0x401, "pool_length": 19})()})()]

                @staticmethod
                def load_update_decoders(path, locations):
                    self.assertEqual(path, dbc.resolve())
                    self.assertEqual(len(locations), 1)

            with patch("board_tools.record_replay_asc.parse_a2l_locations", side_effect=Recorder.parse_a2l_locations), \
                 patch("board_tools.record_replay_asc.load_update_decoders", side_effect=Recorder.load_update_decoders):
                result = bridge.validate_capture_contract(tool, a2l, dbc)
            self.assertTrue(result["valid"])
            self.assertFalse(result["connected_to_ecu"])
            self.assertEqual(result["pool_ids"], ["0x401"])

    def test_vehicle_adapter_writes_only_new_outputs_and_never_overwrites(self):
        with tempfile.TemporaryDirectory() as folder:
            tool = make_tool(folder)
            repo = Path(folder) / "formal"
            repo.mkdir()
            source = Path(folder) / "source.asc"
            dbc = Path(folder) / "source.dbc"
            output = Path(folder) / "out" / "prepared.asc"
            manifest = output.with_suffix(".manifest.json")
            source.write_bytes(b"original asc")
            dbc.write_bytes(b"dbc")
            (tool / "prepare_vehicle_replay_asc.py").write_text(
                "def prepare_replay(source, dbc, output, manifest):\n"
                "    output.parent.mkdir(parents=True, exist_ok=True)\n"
                "    output.write_bytes(source.read_bytes()+b'|prepared')\n"
                "    manifest.write_text('{\\\"synthetic_trigger\\\":true}', encoding='utf-8')\n"
                "    return {'output': str(output)}\n",
                encoding="utf-8")
            def prepare(source,dbc,output,manifest):
                output.parent.mkdir(parents=True,exist_ok=True)
                output.write_bytes(source.read_bytes()+b'|prepared')
                manifest.write_text('{}',encoding='utf-8')
                return {'output':str(output)}
            with patch('board_tools.prepare_vehicle_replay_asc.prepare_replay',side_effect=prepare):
                result = bridge.prepare_vehicle_replay([
                    "--tool-dir", str(tool), "--repo", str(repo),
                    "--source", str(source), "--dbc", str(dbc),
                    "--output", str(output), "--manifest", str(manifest)])
                self.assertEqual(result, 0)
                self.assertEqual(output.read_bytes(), b"original asc|prepared")
                self.assertEqual(source.read_bytes(), b"original asc")
                with self.assertRaisesRegex(FileExistsError, "拒绝覆盖"):
                    bridge.prepare_vehicle_replay([
                        "--tool-dir", str(tool), "--repo", str(repo),
                        "--source", str(source), "--dbc", str(dbc),
                        "--output", str(output), "--manifest", str(manifest)])

    def test_vehicle_adapter_blocks_exports_inside_formal_repo(self):
        with tempfile.TemporaryDirectory() as folder:
            tool = make_tool(folder)
            repo = Path(folder) / "formal"
            repo.mkdir()
            source = Path(folder) / "source.asc"
            dbc = Path(folder) / "source.dbc"
            source.touch()
            dbc.touch()
            with self.assertRaisesRegex(ValueError, "正式仓库"):
                bridge.prepare_vehicle_replay([
                    "--tool-dir", str(tool), "--repo", str(repo),
                    "--source", str(source), "--dbc", str(dbc),
                    "--output", str(repo / "out.asc"),
                    "--manifest", str(repo / "out.manifest.json")])


class BoardToolPageTests(unittest.TestCase):
    def test_page_exposes_capture_contract_import_and_vehicle_adapter(self):
        from sim_app import Workbench
        with isolated_studio() as folder:
            app = Workbench(smoke=True)
            try:
                labels = [app.debug_notebook.tab(tab, "text") for tab in app.debug_notebook.tabs()]
                self.assertIn("板载录制/回灌", labels)
                self.assertIsNotNone(app.board_capture_button)
                self.assertIsNotNone(app.board_contract_button)
                self.assertIsNotNone(app.board_import_button)
                self.assertIsNotNone(app.board_prepare_button)
            finally:
                app.destroy()

    def test_capture_action_focuses_embedded_panel_without_launch_or_socket(self):
        from sim_app import Workbench
        with isolated_studio() as folder:
            app=Workbench(smoke=True)
            try:
                with patch("sim_app._spawn_owned_process_tree") as launch, patch("socket.socket") as socket:
                    app._launch_board_capture()
                launch.assert_not_called()
                socket.assert_not_called()
                self.assertEqual(app.debug_notebook.select(),str(app.board_console.master))
                self.assertIs(app.board_console.winfo_toplevel(),app)
                self.assertEqual([app.board_console.notebook.tab(t,'text') for t in app.board_console.notebook.tabs()],
                    ['PDC总览','DECE监控','原始探头','状态与标志位','录制与回灌'])
            finally: app.destroy()

    def test_prepare_adapter_job_is_isolated_and_does_not_touch_source(self):
        from sim_app import Workbench
        with isolated_studio() as folder:
            repo = Path(folder) / "repo"
            tool = make_tool(repo)
            source = Path(folder) / "vehicle.asc"
            dbc = Path(folder) / "vehicle.dbc"
            source.write_text("source", encoding="utf-8")
            dbc.write_text("dbc", encoding="utf-8")
            app = Workbench(smoke=True)
            try:
                app.repo.set(str(repo))
                app.board_dbc.set(str(dbc))
                app.log_root.set(folder)
                app.board_replay_dir.set(str(Path(folder) / "exports"))
                with patch("sim_app.filedialog.askopenfilename", return_value=str(source)), \
                     patch("sim_app.filedialog.asksaveasfilename",
                           return_value=str(Path(folder) / "exports" / "prepared.asc")), \
                     patch("sim_app._spawn_owned_process_tree") as launch:
                    launch.return_value.poll.return_value = None
                    app._prepare_board_vehicle_replay()
                spec = json.loads((app.job / "job.json").read_text(encoding="utf-8"))
                self.assertEqual(spec["operation"], "board_prepare")
                self.assertEqual(spec["source"], str(source.resolve()))
                self.assertEqual(spec["board_dbc"], str(dbc.resolve()))
                self.assertFalse((Path(spec["output"])).exists())
                self.assertEqual(source.read_text(encoding="utf-8"), "source")
            finally:
                app.process = None
                app.destroy()

    def test_import_capture_shares_recorder_dbc_and_adds_asc(self):
        from sim_app import Workbench
        from board_capture_page import import_capture
        with isolated_studio() as folder:
            app = Workbench(smoke=True)
            try:
                asc = Path(folder) / "recorded.asc"
                dbc = Path(folder) / "recording.dbc"
                asc.touch(); dbc.touch()
                app.board_dbc.set(str(dbc))
                with patch("board_capture_page.filedialog.askopenfilenames",
                           return_value=[str(asc)]):
                    import_capture(app)
                self.assertEqual(app.files, [asc.resolve()])
                self.assertEqual(app.dbc.get(), str(dbc))
            finally:
                app.destroy()


if __name__ == "__main__":
    unittest.main()
