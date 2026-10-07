
# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/__init__.py
# V2宿主测试包；作者：阙华庭（Ethan Quay）。
import sys
from pathlib import Path

# 把所有功能子目录加入 sys.path，确保测试文件能找到各子目录下的模块
# 做什么：tests/__init__.py 在 tests/ 包被 import 时自动执行，注入路径
# 为何：test 文件直接 import a2l_generator/sim_app 等，需要从各子目录找到
_APP = Path(__file__).resolve().parent.parent  # → application/
for _sub in ('core', 'agent', 'replay', 'capture', 'analysis', 'a2l', 'tools_pages', 'build'):
    _d = _APP / _sub
    if _d.is_dir():
        while str(_d) in sys.path:
            sys.path.remove(str(_d))
        sys.path.insert(0, str(_d))
if str(_APP) not in sys.path:
    sys.path.append(str(_APP))
