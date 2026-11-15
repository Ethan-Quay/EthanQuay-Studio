# -*- coding: utf-8 -*-
"""便携发行路径与同步工具链边界测试，不能代替其他实体电脑验收。作者：阙华庭（Ethan Quay）。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_portability.py
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

APPLICATION = Path(__file__).resolve().parents[1]
for directory in ('core', 'capture'):
    path = str(APPLICATION / directory)
    if path not in sys.path:
        sys.path.insert(0, path)
from portable_config import defaults
from project_context import default_sync_python
from sync_runtime import resolve_python,resolve_tool,resolve_toolchain,compiler_response_text
from portable_runtime import install,install_build_dependencies


class PortabilityTests(unittest.TestCase):
    """检查无个人路径、私有Python优先、显式配置失败及64位工具链契约。"""

    def test_sync_python_defaults_to_private_runtime(self):
        """无启动器环境变量时优先使用产品状态目录内的Python环境。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            scripts = 'Scripts' if os.name == 'nt' else 'bin'
            executable = 'python.exe' if os.name == 'nt' else 'python'
            private_python = root / '.public-studio' / 'venv' / scripts / executable
            private_python.parent.mkdir(parents=True)
            private_python.touch()
            with patch.dict(os.environ, {'PUBLIC_STUDIO_PYTHON': ''}):
                resolved = default_sync_python(root, 'system-python')
            self.assertEqual(resolved, str(private_python.resolve()))

    def test_empty_saved_sync_python_uses_private_default(self):
        """旧设置中空解释器沿用自动检测出的私有Python。"""
        from project_context import normalize_settings
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            scripts = 'Scripts' if os.name == 'nt' else 'bin'
            executable = 'python.exe' if os.name == 'nt' else 'python'
            private_python = root / '.public-studio' / 'venv' / scripts / executable
            private_python.parent.mkdir(parents=True)
            private_python.touch()
            with patch('project_context.workspace', return_value=root), patch.dict(os.environ, {'PUBLIC_STUDIO_PYTHON': ''}):
                settings, _ = normalize_settings({'sync_python': ''}, root)
            self.assertEqual(settings['sync_python'], str(private_python.resolve()))

    def test_sync_python_prefers_launcher_runtime(self):
        """启动器明确指定的可用Python优先于产品目录默认环境。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            launcher_python = root / 'launcher-python.exe'
            launcher_python.touch()
            with patch.dict(os.environ, {'PUBLIC_STUDIO_PYTHON': str(launcher_python)}):
                resolved = default_sync_python(root, 'system-python')
            self.assertEqual(resolved, str(launcher_python.resolve()))

    def test_sync_python_frozen_default_uses_frozen_worker(self):
        """冻结发行包由自身worker运行，不返回外部解释器。"""
        self.assertEqual(default_sync_python(Path('.'), 'frozen.exe', frozen=True), '')
    def test_product_root_is_independent_of_external_project_selection(self):
        """产品根目录定位不读取无效外部工程环境变量。"""
        from project_context import workspace
        product = workspace()
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'PUBLIC_SIM_REPO': str(Path(directory) / 'missing')}):
            self.assertEqual(defaults(Path(directory))['repo'], str(product))
            with self.assertRaises(FileNotFoundError):
                workspace(Path(directory) / 'missing')

    def test_external_firmware_project_does_not_need_a_second_agents_file(self):
        """固件工程只按固件目录识别，不要求复制产品规则文件。"""
        from project_context import workspace
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'PUBLIC_TARGET/USS_BASE').mkdir(parents=True)
            self.assertEqual(workspace(root), root.resolve())

    def test_selected_firmware_root_survives_settings_reload(self):
        """用户选择的固件工程路径在本机配置重载后继续使用。"""
        from project_context import normalize_settings
        with tempfile.TemporaryDirectory() as directory:
            firmware = Path(directory)
            (firmware / 'PUBLIC_TARGET/USS_BASE').mkdir(parents=True)
            settings, warnings = normalize_settings({'repo': str(firmware)}, Path(directory))
            self.assertEqual(settings['repo'], str(firmware.resolve()))
            self.assertEqual(warnings, [])

    def test_current_host_uses_worker_selected_repo_when_argument_is_omitted(self):
        """回放宿主构造器继承worker显式设置的PUBLIC_SIM_REPO。"""
        from current_runtime import active_build
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory) / 'selected-project'
            repo.mkdir()
            with patch.dict(os.environ, {'PUBLIC_SIM_REPO': str(repo)}):
                with patch('current_runtime.workspace', side_effect=lambda value: Path(value)) as locate:
                    with self.assertRaises(FileNotFoundError):
                        active_build()
            locate.assert_called_once_with(str(repo))

    def test_bundled_python_precedes_external_runtime(self):
        with tempfile.TemporaryDirectory() as t:
            engine=Path(t)/'engine';engine.mkdir();runtime=Path(t)/'runtime/python';runtime.mkdir(parents=True);python=runtime/'python.exe';python.touch()
            with patch('sync_runtime.probe_python',return_value=(python,{'version':[3,13,13],'bits':64})) as probe:
                self.assertEqual(resolve_python(engine)[0],python);probe.assert_called_once_with(python)
    def test_explicit_missing_compiler_never_falls_back(self):
        with patch('sync_runtime.shutil.which',return_value='PUBLIC_ROOT/other/gcc.exe') as lookup:
            with self.assertRaisesRegex(ValueError,'路径无效'):resolve_tool('gcc','PUBLIC_ROOT/definitely-missing/gcc.exe')
            lookup.assert_not_called()
    def test_no_compiler_explains_offline_scope(self):
        with patch('sync_runtime.shutil.which',return_value=None):
            with self.assertRaisesRegex(FileNotFoundError,'离线回灌不需要'):resolve_tool('gcc')
    def test_32bit_compiler_is_rejected_before_build(self):
        with patch('sync_runtime.resolve_tool',side_effect=[Path('gcc.exe'),Path('git.exe')]),patch('sync_runtime.subprocess.run',side_effect=[subprocess.CompletedProcess([],0,'git version',''),subprocess.CompletedProcess([],0,'i686-w64-mingw32','')]):
            with self.assertRaisesRegex(RuntimeError,'x64'):resolve_toolchain()
    def test_git_failure_is_not_ignored(self):
        with patch('sync_runtime.resolve_tool',side_effect=[Path('gcc.exe'),Path('git.exe')]),patch('sync_runtime.subprocess.run',side_effect=[subprocess.CompletedProcess([],1,'','denied'),subprocess.CompletedProcess([],0,'x86_64-w64-mingw32','')]):
            with self.assertRaisesRegex(RuntimeError,'Git检测失败'):resolve_toolchain()
    def test_runtime_archive_hash_is_checked_before_install(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);archive=root/'fake.zip';archive.write_bytes(b'not official')
            with self.assertRaisesRegex(ValueError,'SHA256'):install(archive,root/'app')
            self.assertFalse((root/'app').exists())

    def test_build_dependency_is_bundled_with_license_and_exact_hashes(self):
        import hashlib
        with tempfile.TemporaryDirectory() as t:
            engine=Path(t)/'中文 带空格'/ 'engine'
            result=install_build_dependencies(engine)
            self.assertEqual((result['name'],result['version']),('pyelftools','0.32'))
            self.assertTrue((engine/result['license']).is_file())
            self.assertTrue((engine/'elftools/dwarf/dwarfinfo.py').is_file())
            self.assertNotIn('__pycache__',' '.join(result['files_sha256']))
            for path,digest in result['files_sha256'].items():
                self.assertEqual(hashlib.sha256((engine/path).read_bytes()).hexdigest(),digest,path)
            self.assertEqual(json.loads((engine/'build_dependencies.json').read_text(encoding='utf-8')),result)
            with self.assertRaises(FileExistsError):install_build_dependencies(engine)

    def test_wrong_build_dependency_version_is_rejected_before_writing(self):
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as t,patch('portable_runtime.importlib.metadata.distribution',return_value=Mock(version='999.0')):
            engine=Path(t)/'engine'
            with self.assertRaisesRegex(ValueError,'0.32'):install_build_dependencies(engine)
            self.assertFalse(engine.exists())

    def test_incomplete_build_dependency_is_rejected_before_writing(self):
        from unittest.mock import Mock
        fake=Mock(version='0.32',files=[])
        fake.locate_file.return_value=Path('elftools')
        with tempfile.TemporaryDirectory() as t,patch('portable_runtime.importlib.metadata.distribution',return_value=fake):
            engine=Path(t)/'engine'
            with self.assertRaisesRegex(ValueError,'不完整'):install_build_dependencies(engine)
            self.assertFalse(engine.exists())

    def test_compiler_internal_paths_are_relative(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t)/'中文 带空格';root.mkdir();source=root/'build/source/example.c'
            result=compiler_response_text(['-c',source,'-o',root/'build/example.o'],root)
            self.assertEqual([json.loads(x) for x in result.splitlines()],['-c','build/source/example.c','-o','build/example.o'])
    def test_link_map_uses_relative_path(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);self.assertEqual(json.loads(compiler_response_text(['-Wl,-Map,'+str(root/'build/test.map')],root)),'-Wl,-Map,build/test.map')
    def test_external_compiler_path_argument_is_preserved(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t)/'tool';root.mkdir();other=Path(t)/'external/example.h'
            self.assertEqual(json.loads(compiler_response_text([other],root)),str(other).replace(chr(92),'/'))
    def test_macro_and_warning_arguments_unchanged(self):
        args=['-DPDC_HOST_SIM=1','-std=gnu11','-Wno-error=incompatible-pointer-types']
        self.assertEqual([json.loads(x) for x in compiler_response_text(args,Path.cwd()).splitlines()],args)

if __name__=='__main__':unittest.main(verbosity=2)
