"""当前仓库EXE资源选择及冻结入口验证，不在单元测试中执行PyInstaller。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_current_package.py
import tempfile
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import build_gui_exe
import project_context
import board_tool_bridge


class CurrentPackageTests(unittest.TestCase):
    """检查维护代码/资源选取和显式配置失败行为，避免把本机会话装入发行包。"""

    def test_resource_inventory_has_current_modules_and_excludes_private_state(self):
        """资源清单覆盖Agent、宿主边界和协议，且全部来自固定应用目录。"""
        resources = {path.as_posix() for path in build_gui_exe.resource_files()}
        for name in ('core/sim_app.py', 'agent/context_router.py', 'agent/context_budget.py',
                     'capture/current_build.py', 'current_host/current_api.c', 'compat/host_printf.c',
                     'assets/a2l/novosns_tricore.a2l.in', 'board_tools/record_replay_asc.py'):
            self.assertIn(name, resources)
        self.assertFalse(any('sessions/' in name or 'attachments/' in name or '.public-studio' in name for name in resources))
        self.assertFalse(any(name.startswith('build/current_source') for name in resources))
        self.assertEqual(build_gui_exe.ROOT.name, 'application')

    def test_internal_board_tools_resolve_after_directory_move(self):
        """内部板载工具按真实兄弟目录定位，外部显式错误仍须报告。"""
        with patch.dict('os.environ', {'PUBLIC_PDC_XCP_TOOL_DIR': '', 'PUBLIC_SIM_REPO': ''}):
            path = board_tool_bridge.resolve_tool_directory()
        self.assertEqual(path, build_gui_exe.ROOT / 'board_tools')
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(FileNotFoundError, '显式板载工具目录'):
                board_tool_bridge.resolve_tool_directory(explicit=folder)

    def test_frozen_defaults_do_not_treat_studio_exe_as_python(self):
        """冻结GUI的EXE不传给A2L脚本充当普通Python解释器。"""
        with patch('project_context.sys.frozen', True, create=True):
            settings = project_context.defaults(build_gui_exe.ROOT)
        self.assertEqual(settings['sync_python'], '')

    def test_directory_package_resolution_preserves_legacy_module_interfaces(self):
        """模拟冻结导入优先选目录包，原有FINAL和read_source接口仍可调用。"""
        source = '\n'.join([
            'import tests,sys',
            'from pathlib import Path',
            'app=str(Path.cwd())',
            "[sys.modules.pop(name,None) for name in ('replay','build')]",
            'sys.path.remove(app)', 'sys.path.insert(0,app)',
            'import replay,build',
            'from replay.replay import FINAL',
            "assert hasattr(replay,'__path__') and hasattr(build,'__path__')",
            'assert replay.FINAL==FINAL and callable(build.read_source)',
        ])
        result = subprocess.run([sys.executable, '-X', 'utf8', '-c', source], cwd=build_gui_exe.ROOT,
                                env=dict(os.environ, PYTHONPATH=str(build_gui_exe.ROOT)),
                                capture_output=True, text=True, encoding='utf-8', timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
