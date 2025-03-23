# -*- coding: utf-8 -*-
"""源码/冻结EXE统一运行边界。作者：阙华庭（Ethan Quay）。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: core/sim_runtime.py
import os
from pathlib import Path
import subprocess
import sys

# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 home。
def home():
    """返回工具工作目录；环境指定必须绝对路径；不返回或写入正式仓库。"""
    if os.environ.get('PUBLIC_SIM_HOME'):
        value=Path(os.environ['PUBLIC_SIM_HOME'])
        if not value.is_absolute():raise ValueError('PUBLIC_SIM_HOME必须绝对路径')
        return value
    # 冻结EXE在同级 engine/ 目录；源码模式：sim_runtime.py 在 core/，application/ 是上一级
    if getattr(sys,'frozen',False):return Path(sys.executable).resolve().parent/'engine'
    return Path(__file__).resolve().parents[1]  # core/ → application/

# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 hidden_flags。
def hidden_flags():
    """返回后台子进程的Windows隐藏标志；其它平台0，无副作用。"""
    return subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0

# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 command。
def command(operation,args):
    """输入允许的引擎操作和字符串参数；输出安全argv数组，不拼shell或执行任意命令。"""
    if operation not in ['sync','replay','test','check','kpi']:raise ValueError(operation)
    if getattr(sys,'frozen',False):return [sys.executable,'--engine',operation,*map(str,args)]
    # 源码与冻结版本共用引擎分发，子进程统一初始化功能模块路径。
    return [sys.executable,str(home()/'core/sim_app.py'),'--engine',operation,*map(str,args)]

# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 bounded。
def bounded(base,relative):
    """校验清单相对路径不越出base；返回绝对路径，拒绝绝对路径和..。"""
    relative=Path(relative)
    if relative.is_absolute() or '..' in relative.parts:raise ValueError('清单路径越界')
    target=(Path(base)/relative).resolve()
    if not target.is_relative_to(Path(base).resolve()):raise ValueError('清单路径越界')
    return target

# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 verification_mode。
def verification_mode():
    """返回live或frozen；冻结版本必须显式选择，不能因源码变化偷偷回退。"""
    mode=os.environ.get('PUBLIC_SIM_VERIFY','live')
    if mode not in ['live','frozen']:raise ValueError('未知源码核验模式')
    return mode

# 来源比对定位到 snapshot_path，项目维护署名为阙华庭（Quehuating）。
def snapshot_path(manifest):
    """按内容寻址定位本机编译快照；不存在时沿用原清单路径，不伪造来源。"""
    local=home()/'build/current_source'/manifest['source_digest'][:16]
    return local if local.exists() else Path(manifest['snapshot'])

# 来源比对定位到 host_file，项目维护署名为阙华庭（Quehuating）。
def host_file(row):
    """按工具相对路径定位夹具，支持发行目录迁移；不读取任意清单绝对路径。"""
    if row.get('relative'):return bounded(home(),row['relative'])
    value=row['file'].replace('\\','/')
    for folder in ['src','compat']:
        marker='/'+folder+'/'
        if marker in value:return bounded(home(),folder+'/'+value.split(marker,1)[1])
    raise ValueError('无法解析夹具相对路径')


from contextlib import contextmanager
# 阙华庭（Quehuating）维护核对点，关联实现 external_tools。
@contextmanager
def external_tools():
    """冻结进程调用本机编译器时暂时恢复系统DLL搜索；退出后还原，不改系统配置。"""
    previous=None
    if getattr(sys,'frozen',False) and os.name=='nt':
        import ctypes
        kernel=ctypes.WinDLL('kernel32',use_last_error=True);buffer=ctypes.create_unicode_buffer(32768)
        kernel.GetDllDirectoryW(len(buffer),buffer);previous=buffer.value;kernel.SetDllDirectoryW(None)
    try:yield
    finally:
        if previous is not None:kernel.SetDllDirectoryW(previous or None)
