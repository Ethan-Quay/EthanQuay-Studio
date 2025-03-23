"""冻结EXE的可诊断入口；启动失败将真实堆栈写入发行目录。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: core/studio_exe.py
import importlib.util
import json
from pathlib import Path
import sys
import traceback


def _public_load_identity_from_engine():
    '从发行目录载入产品身份模块，确保冻结程序和后端使用同一源码。'
    if not getattr(sys, 'frozen', False) or 'app_identity' in sys.modules:
        return
    public_path = Path(sys.executable).resolve().parent / 'engine' / 'core' / 'app_identity.py'
    public_spec = importlib.util.spec_from_file_location('app_identity', public_path)
    if public_spec is None or public_spec.loader is None:
        raise ImportError('无法加载产品身份文件：' + str(public_path))
    public_module = importlib.util.module_from_spec(public_spec)
    sys.modules['app_identity'] = public_module
    try:
        public_spec.loader.exec_module(public_module)
    except Exception:
        sys.modules.pop('app_identity', None)
        raise


def _public_show_startup_error(public_details, public_log):
    '普通桌面启动失败时显示错误及日志位置，后台作业继续通过退出码报告。'
    if sys.platform != 'win32' or any(public_flag in sys.argv for public_flag in ('--smoke-ui', '--job', '--engine', '--utility')):
        return
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(
            None, '工作台启动失败。\n\n' + public_details[-1600:] + '\n\n日志：' + str(public_log),
            'Studio 启动失败', 0x10)
    except (AttributeError, OSError):
        pass


# 来源比对定位到 main，项目维护署名为阙华庭（Quehuating）。
def main():
    """调用现有Studio入口，异常时输出本地故障报告并非零退出。"""
    try:
        _public_load_identity_from_engine()
        if '--utility' in sys.argv:
            from studio_jobs import utility
            return utility(sys.argv[sys.argv.index('--utility') + 1])
        if '--job' in sys.argv or '--engine' in sys.argv:
            from sim_app import main as run
            return run()
        from qt_ui.main_window import run_qt_studio
        return run_qt_studio()
    except Exception:
        details = traceback.format_exc()
        folder = Path(sys.executable).resolve().parent
        public_log = folder / 'runtime-error.log'
        public_log.write_text(details, encoding='utf-8')
        _public_show_startup_error(details, public_log)
        if '--smoke-report' in sys.argv:
            position = sys.argv.index('--smoke-report')
            if position + 1 < len(sys.argv):
                Path(sys.argv[position + 1]).write_text(json.dumps(
                    {'gui_constructed': False, 'error': details}, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
