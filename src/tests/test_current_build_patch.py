"""宿主构建的源码补丁仅匹配已确认的数据接口布局。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_current_build_patch.py
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

APPLICATION = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APPLICATION / "core"))
sys.path.insert(0, str(APPLICATION / "capture"))

from current_build import safe_project_path, source_patch


class CurrentBuildPatchTests(unittest.TestCase):
    """验证旧Noise布局继续修复，当前RTE指针表布局不再触发过期补丁。"""

    def test_legacy_noise_pointer_declaration_is_patched_in_host_copy(self):
        """旧版数组首元素指针声明只在宿主副本中改写。"""
        source = "LpstrGstrSnsRawData = &GstrSnsRawData;\n"
        result, changes = source_patch(Path("NoiseDet_Process.c"), source)
        self.assertEqual(result, "LpstrGstrSnsRawData = &GstrSnsRawData[0][0];\n")
        self.assertEqual(len(changes), 1)

    def test_current_noise_rte_pointer_table_needs_no_patch(self):
        """新版显式传感器指针表无需旧补丁，并保持源文本不变。"""
        source = (
            "if ((GpstrNoiseDet_SnsRawData[LeGroup][LenSnsCh] != NULL_PTR)) {\n"
            "    value = GpstrNoiseDet_SnsRawData[LeGroup][LenSnsCh]->u16Dis0;\n"
            "}\n"
        )
        result, changes = source_patch(Path("NoiseDet_Process.c"), source)
        self.assertEqual(result, source)
        self.assertEqual(changes, [])

    def test_current_pdc_vehicle_type_parameter_needs_no_host_patch(self):
        """EthanQuay布局直接使用调用方车型输入时保持宿主副本不变。"""
        source = (
            'static void PDC_MaintainSingleDisFollow(VehicleTypeType LenuVEH_Type)\n'
            '{\n'
            '    if (LenuVEH_Type == VEHTYPE_EXAMPLE_MODEL_A)\n'
            '    {\n'
            '        run_vehicle_logic();\n'
            '    }\n'
            '}\n'
        )
        result, changes = source_patch(Path("PDC_DisFollow_Prg.c"), source)
        self.assertEqual(result, source)
        self.assertEqual(changes, [])

    def test_inconsistent_pdc_vehicle_type_patch_fails_closed(self):
        """只有局部声明却没有配套车型读取时不猜测如何修补。"""
        source = (
            'static void PDC_MaintainSingleDisFollow(VehicleTypeType LenuVEH_Type)\n'
            '{\n'
            '    VehicleTypeType LenuVEH_Type;\n'
            '}\n'
        )
        with self.assertRaisesRegex(ValueError, "PDC车型输入实现与已识别布局不一致"):
            source_patch(Path("PDC_DisFollow_Prg.c"), source)

    def test_unknown_noise_layout_fails_closed(self):
        """没有旧锚点也没有新版接口证据时，拒绝静默跳过补丁。"""
        with self.assertRaisesRegex(ValueError, "Noise宿主数据接口布局未知"):
            source_patch(Path("NoiseDet_Process.c"), "void NoiseDet_Process(void) {}\n")


class CurrentBuildPathTests(unittest.TestCase):
    """验证宿主构建只读取当前固件工程内的真实源码路径。"""

    def test_project_path_accepts_real_files_inside_firmware_root(self):
        """工程内源码解析后仍位于固件根目录时允许进入宿主构建。"""
        with tempfile.TemporaryDirectory() as temporary:
            firmware = Path(temporary) / "firmware"
            source = firmware / "USS_BASE" / "ASWC" / "source.c"
            source.parent.mkdir(parents=True)
            source.write_text("void source(void) {}\n", encoding="utf-8")

            self.assertEqual(safe_project_path(source, firmware), source.resolve())

    @unittest.skipUnless(sys.platform == "win32", "Windows junction is needed to exercise reparse-point resolution")
    def test_project_path_rejects_source_reached_through_external_junction(self):
        """目录junction指向工程外时拒绝读取其C源码。"""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            firmware = root / "firmware"
            outside = root / "outside"
            firmware.mkdir()
            outside.mkdir()
            source = outside / "source.c"
            source.write_text("void source(void) {}\n", encoding="utf-8")
            junction = firmware / "linked"
            command = f'mklink /J \"{junction}\" \"{outside}\"'
            result = subprocess.run(
                command, shell=True, capture_output=True, text=True, check=False
            )
            if result.returncode != 0:
                self.skipTest("Could not create temporary junction: " + result.stdout + result.stderr)

            try:
                with self.assertRaisesRegex(ValueError, "越出当前固件工程"):
                    safe_project_path(junction / "source.c", firmware)
            finally:
                junction.rmdir()


if __name__ == "__main__":
    unittest.main()
