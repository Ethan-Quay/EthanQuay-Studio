"""验证通用项目扫描和本机导入清单；不运行被导入仓库中的构建脚本。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_project_import.py
from pathlib import Path
import json
import tempfile
import unittest

from project_import import import_project, inspect_project
from project_context import (current_project_root, firmware_project_path, host_blockers,
                                normalize_settings, project_root, workspace)
from repo_map import get_repo_map
from unittest.mock import patch


class ProjectImportTests(unittest.TestCase):
    """验证任意目录可扫描、文件路径被限制在仓库内且导入不改写仓库。"""

    def test_import_detects_common_build_files_without_public_model_layout(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            repo = base / "sample-project"
            source = repo / "src" / "main.c"
            source.parent.mkdir(parents=True)
            source.write_text("int main(void) { return 0; }\n", encoding="utf-8")
            build_file = repo / "CMakeLists.txt"
            build_file.write_text("project(sample)\n", encoding="utf-8")

            discovery = inspect_project(repo)
            target, imported = import_project(repo, [build_file], base / "studio")

            self.assertEqual(discovery["build_files"], ["CMakeLists.txt"])
            self.assertEqual(discovery["source_files"], ["src/main.c"])
            self.assertEqual(imported["build_files"], ["CMakeLists.txt"])
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), imported)
            self.assertTrue(build_file.is_file())
            self.assertFalse((repo / ".public-studio").exists())

    def test_import_rejects_files_outside_selected_repository(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            repo = base / "repo"
            repo.mkdir()
            outside = base / "outside.txt"
            outside.write_text("not part of repo", encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "仓库内"):
                import_project(repo, [outside], base / "studio")

    def test_generic_repository_remains_selected_after_settings_reload(self):
        """普通Git仓库可进入Studio项目上下文并在设置重载后保留。"""
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            repo = base / "sample-project"
            (repo / ".git").mkdir(parents=True)
            (repo / "src").mkdir()

            self.assertEqual(project_root(repo), repo.resolve())
            with self.assertRaises(FileNotFoundError):
                workspace(repo)
            settings, warnings = normalize_settings({"repo": str(repo)}, base / "studio")

            self.assertEqual(settings["repo"], str(repo.resolve()))
            self.assertEqual(warnings, [])
            self.assertIn("尚无对应宿主适配器", host_blockers(repo)[0])

    def test_ethanquay_example_model_firmware_layout_is_supported_by_workspace_and_host_paths(self):
        """识别EthanQuay_EXAMPLE_MODEL源码布局并解析其Debug产物，不将其误报为通用工程。"""
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary) / 'firmware'
            firmware = repo / 'EthanQuay_EXAMPLE_MODEL'
            (repo / '.git').mkdir(parents=True)
            for relative in ('USS_BASE', 'EthanQuay_Driver_Lib', 'Debug'):
                (firmware / relative).mkdir(parents=True)
            (firmware / 'Debug/PUBLIC_TARGET.elf').write_bytes(b'elf')
            (firmware / 'Debug/PUBLIC_TARGET.map').write_bytes(b'map')
            (firmware / 'Debug/EthanQuay_EXAMPLE_MODEL.hex').write_bytes(b'hex')

            self.assertEqual(project_root(repo), repo.resolve())
            self.assertEqual(workspace(repo), repo.resolve())
            self.assertEqual(firmware_project_path(repo), firmware.resolve())
            self.assertTrue(host_blockers(repo)[0].startswith('当前工程宿主需要构建或更新：'))
            artifacts = __import__('project_context').build_inputs(repo)
            self.assertEqual(artifacts, {
                'elf': firmware / 'Debug/PUBLIC_TARGET.elf',
                'map': firmware / 'Debug/PUBLIC_TARGET.map',
                'hex': firmware / 'Debug/EthanQuay_EXAMPLE_MODEL.hex',
            })
            self.assertTrue(all(path.is_file() for path in artifacts.values()))

    def test_agent_project_root_follows_imported_repository_setting(self):
        """导入后的普通仓库成为Agent读写工具的边界根目录。"""
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            product = base / "studio-product"
            product.mkdir()
            repo = base / "ordinary-repository"
            (repo / ".git").mkdir(parents=True)
            settings = product / ".public-studio"
            settings.mkdir()
            (settings / "gui_settings.json").write_text(
                json.dumps({"repo": str(repo)}), encoding="utf-8")
            with patch("project_context.workspace", return_value=product):
                self.assertEqual(current_project_root(), product)
            import_project(repo, [], settings)

            with patch("project_context.workspace", return_value=product):
                self.assertEqual(current_project_root(), repo.resolve())
            import agent_tools
            with patch("project_context.current_project_root", return_value=repo.resolve()):
                self.assertEqual(agent_tools._project_root(), repo.resolve())
                source = repo / "src" / "main.py"
                source.parent.mkdir()
                source.write_text("print('imported')\n", encoding="utf-8")
                self.assertTrue(agent_tools.tool_read_file("src/main.py")["success"])
                with patch.object(agent_tools, "_repo_root", return_value=product), \
                        patch.object(agent_tools, "active_scope", return_value=object()):
                    result = agent_tools.tool_write_file("src/main.py", "changed\n", "test")
                self.assertFalse(result["success"])
                self.assertIn("文件未修改", result["error"])
                self.assertEqual(source.read_text(encoding="utf-8"), "print('imported')\n")

    def test_generic_repository_sources_appear_in_agent_map(self):
        """通用仓库的src源码能够进入Agent仓库符号地图。"""
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary)
            source = repo / "src" / "sample.c"
            source.parent.mkdir()
            source.write_text("int GenericProjectStart(void) { return 1; }\n", encoding="utf-8")

            result = get_repo_map(repo).build()

            files = [entry["file"] for entries in result["modules"].values() for entry in entries]
            self.assertIn("src/sample.c", files)


if __name__ == "__main__":
    unittest.main(verbosity=2)
