"""在基础Python中恢复Studio依赖路径，再进入源码调试回放worker。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: core/source_debugger_bootstrap.py

import argparse
import json
from pathlib import Path
import runpy
import sys


# 阙华庭（Quehuating）维护核对点，关联实现 main。
def main():
    """读取源码调试任务中的依赖路径并调用Studio原worker入口。"""
    parser = argparse.ArgumentParser()
    parser.add_argument('--job', required=True)
    arguments = parser.parse_args()
    job_path = Path(arguments.job).resolve(strict=True)
    job_spec = json.loads(job_path.read_text(encoding='utf-8'))
    dependency_paths = job_spec.get('debugger_python_paths', [])
    if not isinstance(dependency_paths, list) or any(not isinstance(path, str) for path in dependency_paths):
        raise ValueError('源码调试Python依赖路径格式无效')
    for dependency_path in reversed(dependency_paths):
        if dependency_path not in sys.path:
            sys.path.insert(0, dependency_path)

    app_entry = Path(__file__).resolve().with_name('sim_app.py')
    sys.argv = [str(app_entry), '--job', str(job_path)]
    runpy.run_path(str(app_entry), run_name='__main__')


if __name__ == '__main__':
    main()
