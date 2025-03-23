"""当前工程Studio自检：验证活动DLL及离线基础链路；AI协作草稿，责任工程师待确认。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: core/studio_selfcheck.py
import ctypes as C
import importlib
import json
import os
from pathlib import Path
import sys
import traceback
import unittest


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 main。
def main():
    """在任务子进程中自检实际当前DLL，报告只写本机任务目录，失败返回非零。"""
    from current_runtime import current_host_class
    from project_context import state_dir
    log = os.environ.get('PUBLIC_SIM_ENGINE_LOG')
    directory = Path(log).parent if log else state_dir() / 'selfcheck'
    directory.mkdir(parents=True, exist_ok=True)
    report = {'passed': False, 'scope': '当前DLL指纹、缺失输入拒绝、变量目录及ASC/轨迹/控制信道；不代表实车性能验收'}
    try:
        host = current_host_class()('strict')
        if host.ready(0):
            raise AssertionError('缺失401/6F3仍被判为就绪')
        output = (C.c_uint8 * 201)()
        code = host.dll.HostV2_Tick(0, output, len(output))
        if code != -6:
            raise AssertionError(f'缺失输入未拒绝调度：{code}')
        report['dll'] = str(host.path)
        report['dll_sha256'] = host.manifest['dll_sha256']
        report['head'] = host.manifest['head']
        report['native_variables'] = len(host.native_catalog.entries)
        report['missing_input_exit_code'] = code
        report['current_host_status'] = host.status()
        if not host.native_catalog.entries:
            raise AssertionError('当前DLL没有变量目录')
        names = ('tests.test_asc_io', 'tests.test_trace_store', 'tests.test_control_v2')
        suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromModule(importlib.import_module(name)) for name in names)
        result = unittest.TextTestRunner(stream=sys.stdout, verbosity=2).run(suite)
        report.update(passed=result.wasSuccessful(), python_tests=result.testsRun,
                      failures=len(result.failures), errors=len(result.errors))
    except Exception:
        report['error'] = traceback.format_exc()
        print(report['error'], flush=True)
    destination = directory / 'current_selfcheck.json'
    destination.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print('CURRENT_STUDIO_SELFCHECK', json.dumps(report, ensure_ascii=False), flush=True)
    print('REPORT', destination, flush=True)
    return 0 if report['passed'] else 1
