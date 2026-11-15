"""GUI测试的真实应用路径与独立状态目录；AI协作草稿，责任工程师待确认。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/gui_support.py
from contextlib import contextmanager, ExitStack
from pathlib import Path
import gc
import unittest
import tempfile
from unittest.mock import patch


class TkTestCase(unittest.TestCase):
    """将已销毁窗口的引用环留在测试主线程回收，避免后台析构Tcl解释器。"""

    def setUp(self):
        """最先注册最后执行的回收；具体测试先停止任务、销毁窗口并清除属性。"""
        super().setUp()
        self.addCleanup(gc.collect)


@contextmanager
def isolated_studio():
    """使用真实应用资源并隔离设置、任务和结果，禁止测试覆盖用户配置。"""
    import sim_app
    import project_context
    import sim_runtime
    import session_store
    app = Path(__file__).resolve().parents[1]
    local = project_context.state_dir()
    local.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='test-ui-', dir=local) as folder, ExitStack() as stack:
        state = Path(folder)
        for module in (sim_app, project_context, session_store):
            stack.enter_context(patch.object(module, 'state_dir', lambda repo=None: state))
        for module in (sim_app, sim_runtime):
            stack.enter_context(patch.object(module, 'home', lambda: app))
        stack.enter_context(patch.object(session_store, 'home', lambda: state / 'legacy-disabled'))
        yield state
