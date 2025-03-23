# -*- coding: utf-8 -*-
"""EthanQuay/ETHANQUAY/PublicTarget完整宿主工作台入口与冻结EXE任务分发。作者：阙华庭（Ethan Quay）。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: core/sim_app.py
from __future__ import annotations
import sys
from pathlib import Path

# 把所有功能子目录加入 sys.path（在任何本地 import 之前）
# 做什么：sim_app.py 在子目录 core/ 里，其他模块分布在兄弟子目录，必须先把它们全加入路径
# 为何：模块级 import 在函数调用前执行，path 注入必须在最顶部
# 注意：application/ 本身放在最后，避免 replay/ 目录被当作 replay package 优先匹配
_APP_DIR = Path(__file__).resolve().parent.parent  # → application/
for _sub in ('core', 'agent', 'replay', 'capture', 'analysis', 'a2l', 'tools_pages', 'build'):
    _d = _APP_DIR / _sub
    if _d.is_dir():
        while str(_d) in sys.path:
            sys.path.remove(str(_d))
        sys.path.insert(0, str(_d))
# application/ 加到最后，子目录的 .py 优先级高于同名的子目录 package
if str(_APP_DIR) not in sys.path:
    sys.path.append(str(_APP_DIR))
import argparse
import contextlib
import ctypes as C
import datetime as dt
import json
import math
import os
from pathlib import Path
import runpy
import subprocess
import sys
import time
import traceback
import uuid
import tkinter as tk
from tkinter import ttk,filedialog,messagebox
from sim_runtime import home,command,hidden_flags,verification_mode,external_tools
from output_options import OPTIONS,PRESETS,DEFAULT,normalize
from trace_store import TraceReader
from control_channel import read_control_state, send_control_command
from control_channel import parse_condition
from ui_theme import (BG, PANEL, PANEL_ALT, FG, MUTED, EDGE, ACCENT, SUCCESS,
                      SUCCESS_BG, DANGER, DANGER_BG, WARNING)
APP_VERSION='2.4.29'
MAX_DEBUG_TREE_CHILDREN=400
MAX_DEBUG_TREE_DEPTH=8


# 来源比对定位到 _tree_parent_key，项目维护署名为阙华庭（Quehuating）。
def _tree_parent_key(key):
    """从 global.a[0].b 解析父路径；根变量返回 None。"""
    index=max(key.rfind('.'),key.rfind('['))
    if index<=0:return None
    parent=key[:index]
    if parent in ('global','static','local_static'):return None
    return parent
import app_identity as identity
from app_identity import AUTHOR_LINE as APP_AUTHOR
from project_context import defaults, firmware_project_path, load_settings, state_dir, require_current_host
OPERATIONS={'sync','test','check','run','source_debuggee','diagnose','kpi','board_prepare'}
from collections import deque
_RECENT_RESOURCE_READS=deque(maxlen=20)
TRACE_FILENAME='交互诊断记录.sqlite3'
TRACE_VIEW_KEYS=('vehicle.public_speed_0_01_kmh','vehicle.speed_qf','vehicle.pdc_status','odo.x_mm','odo.y_mm','pdc.distance.PDC_FML_Dis','algorithm.USS_FML1_Dis','algorithm.USS_FML2_Dis','tracking.FML.follow0_valid','tracking.FML.force_follow0','tracking.FML.follow0_distance_mm','coord.FML.object_car_x_mm','coord.FML.object_car_y_mm')
DEBUG_VARIABLE_GROUPS=(
    ('全部全局变量','global.'),
    ('文件/函数静态','static.'),
    ('指针/地址','@pointer'),
    ('\u5168\u90e8',''),
    ('\u65f6\u95f4','time_ms'),
    ('\u8f66\u8eab\u4e0e\u8f66\u901f','vehicle.'),
    ('发波模式与来源','wave.'),
    ('ODO','odo.'),
    ('PDC\u8f93\u51fa','pdc.'),
    ('\u7b97\u6cd5\u8f93\u51fa','algorithm.'),
    ('SDW\u8f93\u51fa','sdw.'),
    ('综合报文参考','reference.'),
    ('\u8ddf\u8e2a','tracking.'),
    ('\u8ddf\u968f\u7ed3\u6784','follow.'),
    ('\u76ee\u6807\u5750\u6807','coord.'),
    ('\u539f\u59cb\u56de\u6ce2','raw.'),
)
_NO_CONDITION_UPDATE=object()

# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 redirect_native_stdio。
@contextlib.contextmanager
def redirect_native_stdio(log):
    """把本地 C printf 与 Python stdout/stderr 汇入同一个任务日志。"""
    saved=None
    try:
        for stream in (sys.stdout,sys.stderr):
            try: stream.flush()
            except Exception: pass
        saved=(os.dup(1),os.dup(2))
        os.dup2(log.fileno(),1);os.dup2(log.fileno(),2)
        with contextlib.redirect_stdout(log),contextlib.redirect_stderr(log):
            yield
    finally:
        try: C.CDLL(None).fflush(None)
        except Exception: pass
        if saved is not None:
            try: os.dup2(saved[0],1);os.dup2(saved[1],2)
            finally:
                for fd in saved:
                    try: os.close(fd)
                    except OSError: pass

# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _resource_read_audit。
def _resource_read_audit(event,args):
    """只在自身进程记录最近读取资源路径，供错误定位；不改解码/权限，不保存内容。"""
    if event=='open' and args and isinstance(args[0],(str,bytes)):
        try:
            name=str(args[0])
            if name.endswith(('.txt','.json','.zip','.pyz','METADATA','WHEEL','RECORD')):_RECENT_RESOURCE_READS.append(name)
        except Exception:pass
sys.addaudithook(_resource_read_audit)


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 atomic_json。
def atomic_json(path,value):
    """Publish one JSON update atomically; tolerate short Windows file-lock races."""
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_name(f'.{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp')
    temporary.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
    try:
        for attempt in range(12):
            try:
                temporary.replace(path)
                return
            except (PermissionError, FileExistsError):
                if attempt >= 11: raise
                time.sleep(0.02*(attempt+1))
    finally:
        try: temporary.unlink()
        except OSError: pass

# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 engine_dispatch。
def engine_dispatch(operation,args):
    """所有后台入口共用失败边界，错误写日志并退出，不能弹窗阻塞任务。"""
    try:
        if operation=='sync':
            from current_build import build
            parser=argparse.ArgumentParser();parser.add_argument('--repo',type=Path,required=True);parser.add_argument('--sync-python',default='');options=parser.parse_args(args)
            return build(options.repo)
        if operation=='check':
            from current_runtime import active_build
            path,manifest=active_build()
            print('SOURCE_CHECK_OK',manifest['head'],len(manifest['sources']),path);return 0
        if operation in ('board_capture_test','timeline_test','output_domain_test','a2l_test'):
            import unittest,importlib
            test_module=importlib.import_module({'a2l_test':'tests.test_a2l_generation','timeline_test':'tests.test_studio_playback','board_capture_test':'tests.test_board_capture_live','output_domain_test':'tests.test_pdc_output_domains'}[operation])
            suite=unittest.defaultTestLoader.loadTestsFromModule(test_module)
            result=unittest.TextTestRunner(stream=sys.stdout,verbosity=2).run(suite)
            return 0 if result.wasSuccessful() else 1
        if operation=='a2l_acceptance':
            from a2l_acceptance import main as acceptance
            return acceptance(args)
        if operation=='board_test':
            from board_acceptance import main as board_test
            return board_test(args)
        if operation in ('board_capture','board_prepare'):
            from board_tool_bridge import dispatch
            return dispatch(operation,args)
        if operation=='test' and not args:
            from studio_selfcheck import main as selfcheck
            return selfcheck()
        modules={'replay':'replay_v2','test':'tests.test_v2','kpi':'pdc_kpi'}
        if operation not in modules:raise ValueError('未知引擎操作')
        sys.argv=[operation,*args]
        runpy.run_module(modules[operation],run_name='__main__');return 0
    except SystemExit as error:return int(error.code or 0)
    except Exception as error:
        # check/sync也在边界内：冻结EXE异常不能触发PyInstaller错误窗口。
        traceback.print_exc()
        print('ENGINE_IMPORT_OR_EXECUTION_FAILED',operation,type(error).__name__,str(error),flush=True)
        if isinstance(error,UnicodeDecodeError):
            print('BAD_UTF8_PREFIX',repr(error.object[:48]),'POSITION',error.start,'READ_PATHS',list(_RECENT_RESOURCE_READS),flush=True)
        return 1


from process_tree import (
    spawn_owned_process_tree as _spawn_owned_process_tree,
    terminate_owned_process_tree as _terminate_owned_process_tree,
)


# 阙华庭（Quehuating）维护核对点，关联实现 worker_command。
def worker_command(operation, job_path, sync_python, current_python, script_path, *, frozen=False):
    """按任务类型生成后台命令；同步构建使用配置的Python。"""
    interpreter = current_python
    if operation == 'sync' and sync_python.strip() and not frozen:
        interpreter = sync_python.strip()
    command = [interpreter] if frozen else [interpreter, str(script_path)]
    return command + ['--job', str(job_path)]


# 来源比对定位到 worker，项目维护署名为阙华庭（Quehuating）。
def worker(spec_path):
    """输入GUI任务文件；运行自有子进程引擎、写日志/状态。仅一向读取正式仓库，不commit/push。"""
    spec=json.loads(Path(spec_path).read_text(encoding='utf-8'))
    if spec['operation'] not in OPERATIONS:raise ValueError('任务操作未授权')
    os.environ['PUBLIC_SIM_HOME']=str(Path(spec['home']).resolve());os.environ['PUBLIC_SIM_REPO']=spec['repo'];os.environ['PUBLIC_SIM_GCC']=spec['gcc'];os.environ['PUBLIC_SIM_VERIFY']=spec['verification']
    os.environ['PUBLIC_SIM_GIT']=spec.get('git','')
    if spec.get('board_tool_dir'):os.environ['PUBLIC_PDC_XCP_TOOL_DIR']=spec['board_tool_dir']
    directory=Path(spec_path).parent;status=directory/'status.json';result=0
    os.environ['PUBLIC_SIM_ENGINE_LOG']=str(directory/'worker.log')
    atomic_json(status,{'state':'running','operation':spec['operation'],'started':time.time()})
    with (directory/'worker.log').open('a',encoding='utf-8',buffering=1) as log,redirect_native_stdio(log):
        try:
            print(identity.APP_NAME,APP_VERSION,'by 阙华庭 (Ethan Quay/Ethan Quay)','task',spec['operation'],flush=True)
            if spec['operation'] in ('test','check','run') and not spec.get('source_debug'):
                require_current_host(spec['repo'])
            if spec['operation']=='diagnose':
                result=resource_diagnostics(directory/'resource_diagnostics.json')
            elif spec['operation']=='sync':
                print('同步构建Python:',sys.executable,flush=True)
                try:
                    import elftools
                except ImportError as error:
                    raise RuntimeError('当前同步构建Python缺少pyelftools；请在工具链与配置中选择含pyelftools 0.32的Python。当前解释器：'+sys.executable) from error
                from current_build import build
                result=build(spec['repo'])
            elif spec['operation']=='test':result=engine_dispatch('test',[])
            elif spec['operation']=='check':result=engine_dispatch('check',[])
            elif spec['operation']=='kpi':
                from pdc_kpi import analyze_files
                args=argparse.Namespace(files=[Path(x) for x in spec['files']],output=Path(spec['output']),dbc=spec.get('dbc') or None,protected_repo=spec['repo'],**spec['kpi'])
                result=analyze_files(args)
            elif spec['operation'] in ('run','source_debuggee'):
                if spec['operation']=='run' and spec.get('source_debug'):
                    from source_debugger import run_source_debugger
                    result=run_source_debugger(spec,directory)
                elif spec['operation']=='source_debuggee':
                    if len(spec['files'])!=1:raise ValueError('源码调试一次只允许一个ASC')
                    expected_build=spec.get('expected_build')
                    if not isinstance(expected_build,dict):raise ValueError('源码调试缺少固定宿主构建绑定')
                    os.environ['PUBLIC_SIM_EXPECTED_BUILD']=json.dumps(expected_build,ensure_ascii=False)
                    from replay_v2 import main as replay_main
                    source=Path(spec['files'][0])
                    arguments=['--asc',str(source),'--output',spec['output'],'--profile',spec['profile'],
                               '--outputs',','.join(spec.get('outputs') or []),
                               '--playback-speed',str(spec.get('playback_speed',0.0)),
                               '--source-scene',source.parent.name]
                    if spec.get('dbc'):arguments.extend(['--dbc',spec['dbc']])
                    if spec.get('control'):arguments.extend(['--control',spec['control']])
                    if spec.get('require_wave_mode'):arguments.append('--require-wave-mode')
                    if spec.get('break_when'):arguments.extend(['--break-when',json.dumps(spec['break_when'],ensure_ascii=False)])
                    result=replay_main(arguments)
                else:
                    from batch_replay_v2 import batch
                    paths=[Path(x) for x in spec['files']]
                    if not paths:raise ValueError('没有选择ASC')
                    if any(not p.is_file() or p.suffix.lower()!='.asc' for p in paths):raise ValueError('当前只支持已验证ASC，BLF仍未验收')
                    print('CASE_TOTAL',len(paths),'profile',spec['profile'],'verification',spec['verification'],flush=True)
                    args=argparse.Namespace(input_root=None,files=paths,representative=False,limit=None,output=Path(spec['output']),profile=spec['profile'],dbc=Path(spec['dbc']) if spec.get('dbc') else None,timeout=spec['timeout'],outputs=spec.get('outputs'),control=Path(spec['control']) if spec.get('control') else None,break_when=spec.get('break_when'),playback_speed=spec.get('playback_speed',0.0),require_wave_mode=spec.get('require_wave_mode',False),**spec['kpi'])
                    result=batch(args)
            elif spec['operation']=='board_prepare':
                result=engine_dispatch('board_prepare',[
                    '--tool-dir',spec['board_tool_dir'],'--repo',spec['repo'],
                    '--source',spec['source'],'--dbc',spec['board_dbc'],
                    '--output',spec['output'],'--manifest',spec['manifest'],
                ])
            if spec['operation'] in ('run','source_debuggee') and result==2:
                atomic_json(status,{'state':'stopped','operation':spec['operation'],'exit_code':2,'output':spec['output'],'error':'用户停止回灌，保留部分记录；剩余日志未执行','finished':time.time()})
                print('TASK_STOPPED; 剩余日志未执行，当前记录为部分输出。',flush=True)
                return 2
            if result:raise RuntimeError(f'引擎退出码{result}，查看上方日志')
            print('TASK_DONE; 已覆盖检查完成，不等于全部旧功能/实车性能验收。',flush=True)
            atomic_json(status,{'state':'done','operation':spec['operation'],'exit_code':0,'output':spec.get('output'),'finished':time.time()})
            return 0
        except Exception as error:
            traceback.print_exc()
            if isinstance(error,UnicodeDecodeError):print('BAD_UTF8_PREFIX',repr(error.object[:48]),'READ_PATHS',list(_RECENT_RESOURCE_READS),flush=True)
            atomic_json(status,{'state':'failed','operation':spec['operation'],'error':str(error),'exit_code':1});return 1

# 来源比对定位到 resource_diagnostics，项目维护署名为阙华庭（Quehuating）。
def resource_diagnostics(destination):
    """检查自身发行资源编码与依赖导入；错误完整入报告，不忽略字节或改变保护策略。"""
    import importlib
    bundle=Path(getattr(sys,'_MEIPASS',Path(__file__).resolve().parent))
    records=[]
    candidates=[home()/'legacy_excel_schema.json',home()/'build/v2/manifest.json']
    candidates+=list(bundle.glob('*.dist-info/METADATA'))+list(bundle.glob('*.dist-info/entry_points.txt'))
    for path in candidates:
        try:
            data=path.read_bytes();entry={'file':str(path),'bytes':len(data),'prefix_hex':data[:24].hex()}
            try:data.decode('utf-8-sig');entry['utf8_valid']=True
            except UnicodeDecodeError as error:entry['utf8_valid']=False;entry['decode_error']=str(error)
            records.append(entry)
        except Exception as error:records.append({'file':str(path),'read_error':str(error)})
    imports={}
    for module in ['cantools','openpyxl','excel_report_v2','replay_v2']:
        try:
            from sim_dependencies import dbc_library
            value=dbc_library() if module=='cantools' else importlib.import_module(module);imports[module]={'ok':True,'file':getattr(value,'__file__',None)}
        except Exception as error:
            imports[module]={'ok':False,'error':str(error),'traceback':traceback.format_exc(),'recent_paths':list(_RECENT_RESOURCE_READS)}
            if isinstance(error,UnicodeDecodeError):imports[module]['bad_prefix']=repr(error.object[:48])
    atomic_json(destination,{'resources':records,'imports':imports,'exe':sys.executable,'frozen':getattr(sys,'frozen',False),'path':sys.path})
    print('RESOURCE_DIAGNOSTICS',json.dumps(imports,ensure_ascii=False),flush=True)
    return int(any(not value['ok'] for value in imports.values()))

from studio_ui import StudioMixin
from printf_console import PrintfConsoleMixin

class Workbench(PrintfConsoleMixin,StudioMixin,tk.Tk):
    """浅色诊断工作台；Tk主线程只更新界面，耗时任务使用独立进程。"""
    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 __init__。
    def __init__(self,smoke=False):
        """输入smoke仅测试布局；创建工具界面/配置，禁止自动构建、回灌或修改正式源码。"""
        super().__init__();self.title(identity.APP_NAME+' · 回灌、分析与工程工具 · 原Studio作者：阙华庭');self.geometry('1240x850');self.minsize(1080,730);self.configure(bg=BG)
        if smoke:self.withdraw()
        self.tool_home=home();self.config_path=state_dir()/'gui_settings.json'
        config,config_warnings=load_settings(self.tool_home)
        if config_warnings:
            print('Studio配置迁移：'+'；'.join(config_warnings),file=sys.stderr)
        self.repo=tk.StringVar(value=config.get('repo',''));self.gcc=tk.StringVar(value=config.get('gcc',''))
        self.git=tk.StringVar(value=config.get('git',''));self.log_root=tk.StringVar(value=config.get('log_root',''))
        self.sync_python=tk.StringVar(value=config.get('sync_python',''))
        self.dbc=tk.StringVar(value=config.get('dbc',''));self.output=tk.StringVar(value=config.get('output',str(self.tool_home/'results')))
        self.profile=tk.StringVar(value='strict');self.verification=tk.StringVar(value='live');self.run_mode=tk.StringVar(value=config.get('run_mode','debug'));self.run_button_text=tk.StringVar(value='开始交互调试')
        self.export_vars={key:tk.BooleanVar(value=key in config.get('outputs',DEFAULT)) for key in OPTIONS};self.export_preset=tk.StringVar(value='快速查看' if config.get('outputs',DEFAULT)==DEFAULT else '自定义')
        self.require_wave_mode=tk.BooleanVar(value=bool(config.get('require_wave_mode',False)))
        self.kpi_config=tk.StringVar(value=config.get('kpi_config',str(self.tool_home/'pdc_kpi_v3.ini')))
        self.kpi_system=tk.StringVar(value=config.get('kpi_system','自动'));self.kpi_road=tk.StringVar(value=config.get('kpi_road','自动'))
        self.kpi_obstacle=tk.StringVar(value=config.get('kpi_obstacle',''));self.kpi_coverage=tk.BooleanVar(value=config.get('kpi_coverage',False))
        self.kpi_source=tk.StringVar(value=config.get('kpi_source','实车录制'));self.kpi_filter=tk.StringVar(value='全部');self.kpi_rows=[];self.kpi_display_rows=[];self.kpi_view=tk.StringVar(value='障碍物汇总')
        self.kpi_mode=tk.StringVar(value='direct' if self.run_mode.get()=='kpi_direct' else 'simulation');self.kpi_button_text=tk.StringVar()
        self.kpi_status=tk.StringVar(value='尚未生成本批KPI结果')
        self.board_network=config.get('board_network',{})
        self.board_a2l_value=config.get('board_a2l','')
        self.board_dbc_value=config.get('board_dbc','')
        self.board_capture_dir_value=config.get('board_capture_dir',str(Path.home()/'Documents'/'PDC_XCP_Logs'))
        self.board_replay_dir_value=config.get('board_replay_dir',str(state_dir()/'board_replay'))
        self.board_tool_status=tk.StringVar(value='未连接板端；启动窗口后仍需手动连接')
        self.board_capture_process=None;self.board_capture_log=None
        self.board_capture_button=None;self.board_prepare_button=None
        self._debug_select_pending=False
        self.timeout=tk.IntVar(value=config.get('timeout',900));self.files=[];self.process=None;self.job=None;self.last_output=None;self.log_offset=0;self.job_start=0;self.debug_trace_path=None;self.debug_cursor_ms=0;self.debug_follow_latest=True;self.debug_refreshing=False;self.debug_tree=None;self.debug_canvas=None;self.debug_control_path=None;self.debug_control_state="";self.last_diff=None;self.debug_event_times=[];self.debug_condition=tk.StringVar(value=config.get('debug_condition',''));self.debug_condition_key=tk.StringVar(value=config.get('debug_condition_key',''));self.debug_condition_op=tk.StringVar(value=config.get('debug_condition_op','>'));self.debug_condition_value=tk.StringVar(value=config.get('debug_condition_value',''));self.debug_speed=tk.StringVar(value=config.get('debug_speed','1x'));self.debug_primary=tk.StringVar(value=TRACE_VIEW_KEYS[5]);self.debug_secondary=tk.StringVar(value=TRACE_VIEW_KEYS[6]);self.debug_tertiary=tk.StringVar(value=TRACE_VIEW_KEYS[7]);self.debug_quaternary=tk.StringVar(value=TRACE_VIEW_KEYS[1]);self.debug_status=tk.StringVar(value='未加载交互诊断记录');self.debug_time=tk.StringVar(value='时间：—');self.debug_breakpoint_state=tk.StringVar(value='未设置条件断点');self.debug_cursor_condition=tk.StringVar(value='游标条件：未设置');self.debug_hover_text=tk.StringVar(value='鼠标移动到曲线上查看该时刻的变量值');self.debug_watch_keys=[];self.debug_curve_keys=[];self.debug_variable_box=None;self.debug_watch_list=None;self.debug_primary_box=None;self.debug_secondary_box=None;self.debug_condition_box=None;self.debug_definitions={};self.debug_display_to_key={};self.debug_watch_explicit_empty=False;self.debug_curve_points=[];self.debug_notebook=None;self.debug_page=None;self.debug_breakpoint_led=None;self.debug_hover_item=None;self.debug_curve_cursor_item=None;self.debug_measure_text=tk.StringVar(value='测量游标：第一次点击曲线设置 A 起点；第二次点击设置 B 终点。');self.debug_view_first_ms=None;self.debug_view_last_ms=None;self.debug_measure_a_ms=None;self.debug_measure_b_ms=None;self.debug_measure_phase='A';self.debug_hover_ms=None;self.debug_live_bounds=None;self._debug_live_timer=None
        self.source_debug_configs=config.get('source_debug_configs',{}) if isinstance(config.get('source_debug_configs',{}),dict) else {}
        self.source_debug_control_path=None;self.source_debug_status_path=None;self.source_debug_sequence=0;self._source_debug_last_stamp=None;self._source_debugger_window=None
        self.debug_variable_root=tk.StringVar(value='全部变量组');self.debug_variable_root_box=None;self.debug_follow_var=tk.BooleanVar(value=True);self.debug_follow_hint=tk.StringVar(value='跟随最新帧（取消勾选可固定游标复查某一帧）');self.debug_workarea=None;self._debug_explorer=None;self._debug_last_values=None;self.debug_picker_hint=tk.StringVar(value='支持名称/成员/源文件搜索；最多显示500条候选');self.debug_variable_group=tk.StringVar(value='\u5168\u90e8');self.debug_variable_group_box=None;self.debug_variable_sync_button=None;self.debug_curve_boxes=[];self.debug_catalog_definitions={}
        try:
            from diagnostic_catalog import full_variable_definitions
            self.debug_catalog_definitions={item.key:item for item in full_variable_definitions() if getattr(item,'available',True)}
            self.debug_definitions=dict(self.debug_catalog_definitions)
        except Exception as error:
            self.debug_status.set("全局变量目录不可用："+str(error)+"；请同步源码并构建，仅保留基础变量目录")
            from diagnostic_catalog import variable_definitions
            self.debug_catalog_definitions={item.key:item for item in variable_definitions() if item.available};self.debug_definitions=dict(self.debug_catalog_definitions)
        self.state=tk.StringVar(value='离线工具就绪 · 运行前核对当前工程DLL与输入');self.version_text=tk.StringVar();self.count_text=tk.StringVar(value='未选择日志');self.detail=tk.StringVar(value='正式源码只读同步；所有结果与缺失项均保留来源。')
        self._style();self._layout();self._studio_finish();self._printf_layout();self._about_layout();self._set_debug_definitions(self.debug_definitions);self._refresh_version();self.bind_all('<Control-s>',lambda event:self._save_workspace());self.bind_all('<Control-o>',lambda event:self._add_files());self.bind_all('<Control-r>',lambda event:self._start('run'));self.bind_all('<Escape>',lambda event:self._cancel());self.bind_all('<F5>',lambda event:(self._refresh_version(),self._render_files()));self.protocol('WM_DELETE_WINDOW',self._close)
        self._update_run_caption()
        self.after(250,self._poll)
        self._debug_live_timer=self.after(1,self._debug_live_tick)
    # 来源比对定位到 _style，项目维护署名为阙华庭（Quehuating）。
    def _style(self):
        self._studio_style()

    # 来源比对定位到 _layout，项目维护署名为阙华庭（Quehuating）。
    def _layout(self):
        """创建版本/配置、日志队列、运行输出与覆盖页面；按钮调用对应后端，不留空功能按钮。"""
        notebook=self._studio_shell()
        page,page_tab=self._studio_scroll_page(notebook,16)
        logs=ttk.Frame(notebook,padding=12);debug_page=ttk.Frame(notebook,padding=12)
        coverage,coverage_tab=self._studio_scroll_page(notebook,14)
        self.debug_notebook=notebook;self.debug_page=debug_page
        notebook.add(page_tab,text='回灌任务');notebook.add(logs,text='运行日志');notebook.add(debug_page,text='变量/时间轴');notebook.add(coverage_tab,text='功能覆盖与来源')
        advanced,advanced_tab=self._studio_scroll_page(notebook,20);notebook.add(advanced_tab,text='工具链与配置')
        export_page,export_tab=self._studio_scroll_page(notebook,20);notebook.add(export_tab,text='输出文件设置');self._debug_layout(debug_page)
        kpi_page,kpi_tab=self._studio_scroll_page(notebook,16);notebook.add(kpi_tab,text='障碍物KPI');self._kpi_layout(kpi_page)
        ttk.Label(export_page,text='只生成你勾选的文件',font=('Microsoft YaHei UI',15,'bold')).pack(anchor='w')
        ttk.Label(export_page,text='未选项目不采集诊断、不建表、不写入/读回；算法仍按原调度执行。运行摘要和错误日志始终保留。',wraplength=1050,foreground='#566C86').pack(anchor='w',pady=10)
        presets=ttk.Frame(export_page);presets.pack(fill='x',pady=10);ttk.Label(presets,text='输出预设：').pack(side='left');combo=ttk.Combobox(presets,textvariable=self.export_preset,values=list(PRESETS)+['自定义'],state='readonly',width=22);combo.pack(side='left',padx=10);combo.bind('<<ComboboxSelected>>',self._apply_preset)
        ttk.Button(presets,text='全选',command=lambda:self._set_outputs(list(OPTIONS),'完整导出')).pack(side='left',padx=8);ttk.Button(presets,text='全不选（仅摘要）',command=lambda:self._set_outputs([],'仅运行摘要')).pack(side='left')
        checks=ttk.Frame(export_page);checks.pack(fill='both',expand=True)
        for index,(key,(name,note)) in enumerate(OPTIONS.items()):
            row=index//2;column=index%2;box=ttk.Frame(checks,padding=(5,6));box.grid(row=row,column=column,sticky='ew',padx=10);ttk.Checkbutton(box,text=name,variable=self.export_vars[key],command=lambda:self.export_preset.set('自定义')).pack(anchor='w');ttk.Label(box,text=note,foreground='#75849B',wraplength=480).pack(anchor='w',padx=24)
        checks.columnconfigure(0,weight=1);checks.columnconfigure(1,weight=1)
        ttk.Label(export_page,text='默认“快速查看”：NewLog + PDC最终/分区 + 批次总览。选择会保存，下一次启动自动恢复。结果按场景＋原Log命名，并附来源索引CSV。',foreground='#2463B4').pack(anchor='w',pady=10)
        ttk.Label(advanced,text='GCC编译器（仅同步构建需要）',font=('Microsoft YaHei UI',12,'bold')).pack(anchor='w',pady=(0,12));ttk.Entry(advanced,textvariable=self.gcc,width=105).pack(fill='x');ttk.Button(advanced,text='选择gcc.exe',command=self._choose_gcc).pack(anchor='w',pady=10);ttk.Label(advanced,text='同步方向始终为正式仓库→宿主快照/DLL。本机需Python及必要依赖；已有匹配DLL时可离线回放，重新构建需要Git与64位MinGW-w64 GCC。\n源码修改后不得直接用旧DLL冒充新版本，先点击同步构建。',wraplength=1050).pack(anchor='w',pady=15)
        ttk.Label(advanced,text='同步 Python（自动选择本机私有runtime；也可选择公司已授权的本机Python）',font=('Microsoft YaHei UI',12,'bold')).pack(anchor='w',pady=(6,8))
        ttk.Entry(advanced,textvariable=self.sync_python,width=105).pack(fill='x')
        ttk.Button(advanced,text='选择 python.exe',command=self._choose_sync_python).pack(anchor='w',pady=8)
        ttk.Label(advanced,text='同步在随包或指定Python中执行，日志会记录解释器和具体失败文件。文件保护容器不能靠切换编码修复。',wraplength=1050).pack(anchor='w',pady=8)
        ttk.Label(advanced,text='Git（留空从PATH检测，仅同步构建需要）',font=('Microsoft YaHei UI',12,'bold')).pack(anchor='w',pady=6)
        ttk.Entry(advanced,textvariable=self.git,width=105).pack(fill='x')
        ttk.Button(advanced,text='选择git.exe',command=self._choose_git).pack(anchor='w',pady=8)
        ttk.Button(advanced,text='检查资源与依赖编码',command=lambda:self._start('diagnose')).pack(anchor='w',pady=10)
        page.columnconfigure(0,weight=1);page.rowconfigure(2,weight=1)
        ttk.Checkbutton(advanced,text='验收门禁：缺少可信发波模式、模式过期或模式3未确认时停止（旧Log可取消此项作诊断）',variable=self.require_wave_mode).pack(anchor='w',pady=8)
        source=ttk.LabelFrame(page,text='① 正式源码与宿主版本',style='Card.TLabelframe',padding=12);source.grid(row=0,column=0,sticky='ew',pady=(0,10));source.columnconfigure(1,weight=1)
        ttk.Label(source,text='当前项目/仓库').grid(row=0,column=0,padx=(0,12),sticky='w');ttk.Entry(source,textvariable=self.repo).grid(row=0,column=1,sticky='ew');ttk.Button(source,text='选择目录',command=lambda:self._folder(self.repo)).grid(row=0,column=2,padx=8)
        ttk.Button(source,text='导入任意项目…',command=self._import_project).grid(row=0,column=3,padx=(0,8))
        self.sync_button=ttk.Button(source,text='构建当前工程仿真DLL',style='Primary.TButton',command=lambda:self._start('sync'));self.sync_button.grid(row=0,column=4)
        ttk.Label(source,text='源码核验').grid(row=1,column=0,pady=(10,0),sticky='w')
        modes=ttk.Frame(source);modes.grid(row=1,column=1,sticky='w',pady=(10,0));ttk.Radiobutton(modes,text='核验当前工作区（推荐）',variable=self.verification,value='live').pack(side='left');ttk.Radiobutton(modes,text='冻结版本（当前宿主未适配）',variable=self.verification,value='frozen',state='disabled').pack(side='left',padx=15)
        self.check_button=ttk.Button(source,text='核对版本',command=lambda:self._start('check'));self.check_button.grid(row=1,column=2,pady=(10,0));self.test_button=ttk.Button(source,text='运行自检',command=lambda:self._start('test'));self.test_button.grid(row=1,column=3,pady=(10,0))
        settings=ttk.LabelFrame(page,text='② 输入与结果设置',style='Card.TLabelframe',padding=12);settings.grid(row=1,column=0,sticky='ew',pady=(0,10));settings.columnconfigure(1,weight=1)
        ttk.Label(settings,text='结果目录').grid(row=0,column=0,padx=(0,12),sticky='w');ttk.Entry(settings,textvariable=self.output).grid(row=0,column=1,sticky='ew');ttk.Button(settings,text='选择目录',command=lambda:self._folder(self.output)).grid(row=0,column=2,padx=8)
        ttk.Label(settings,text='DBC（空=绑定版本）').grid(row=1,column=0,pady=8,sticky='w');ttk.Entry(settings,textvariable=self.dbc).grid(row=1,column=1,sticky='ew');ttk.Button(settings,text='选择DBC',command=self._choose_dbc).grid(row=1,column=2,padx=8)
        opt=ttk.Frame(settings);opt.grid(row=2,column=0,columnspan=3,sticky='w');ttk.Label(opt,text='缺失输入策略：').pack(side='left');ttk.Radiobutton(opt,text='旧受控策略（当前宿主未适配）',variable=self.profile,value='controlled',state='disabled').pack(side='left',padx=8);ttk.Radiobutton(opt,text='严格对照 strict',variable=self.profile,value='strict').pack(side='left',padx=8)
        ttk.Label(settings,text='当前宿主使用真实401与6F3输入；缺失或过期输入会跳过调度并记录原因。使用日志真实挡位，不补造正常输入。',foreground='#9A6B20').grid(row=3,column=0,columnspan=3,sticky='w',pady=(7,0))
        mode=ttk.Frame(settings);mode.grid(row=4,column=0,columnspan=3,sticky='w',pady=(9,0));ttk.Label(mode,text='运行模式：').pack(side='left');ttk.Radiobutton(mode,text='交互调试',variable=self.run_mode,value='debug',command=self._update_run_caption).pack(side='left',padx=8);ttk.Radiobutton(mode,text='仿真 / NewLog',variable=self.run_mode,value='newlog',command=self._update_run_caption).pack(side='left',padx=8);ttk.Radiobutton(mode,text='直接Log KPI（不仿真）',variable=self.run_mode,value='kpi_direct',command=self._update_run_caption).pack(side='left',padx=8)
        queue=ttk.LabelFrame(page,text='③ 选择日志 · 单文件/多文件/目录批量',style='Card.TLabelframe',padding=10);queue.grid(row=2,column=0,sticky='nsew');queue.columnconfigure(0,weight=1);queue.rowconfigure(1,weight=1)
        toolbar=ttk.Frame(queue);toolbar.grid(row=0,column=0,sticky='ew',pady=(0,8))
        ttk.Button(toolbar,text='添加ASC文件',command=self._add_files).pack(side='left');ttk.Button(toolbar,text='添加整个目录',command=self._add_folder).pack(side='left',padx=7);ttk.Button(toolbar,text='加载3个代表场景',command=self._representative).pack(side='left');ttk.Button(toolbar,text='移除选中',command=self._remove).pack(side='left',padx=7);ttk.Button(toolbar,text='清空',command=self._clear).pack(side='left');ttk.Label(toolbar,textvariable=self.count_text).pack(side='right')
        self.tree=ttk.Treeview(queue,columns=('name','scenario','size','path'),show='headings',selectmode='extended')
        for key,title,width in [('name','日志文件',225),('scenario','场景/目录',150),('size','大小 MB',90),('path','完整来源路径',500)]:self.tree.heading(key,text=title);self.tree.column(key,width=width,minwidth=70)
        self.tree.grid(row=1,column=0,sticky='nsew');bar=ttk.Scrollbar(queue,orient='vertical',command=self.tree.yview);bar.grid(row=1,column=1,sticky='ns');self.tree.configure(yscrollcommand=bar.set)
        footer=ttk.Frame(page);footer.grid(row=3,column=0,sticky='ew',pady=(12,0));self.run_button=ttk.Button(footer,textvariable=self.run_button_text,style='Primary.TButton',command=lambda:self._start('run'));self.run_button.pack(side='left')
        self.cancel_button=ttk.Button(footer,text='取消当前任务',command=self._cancel,state='disabled');self.cancel_button.pack(side='left',padx=8);ttk.Button(footer,text='打开结果',command=self._open_result).pack(side='left');ttk.Button(footer,text='保存工作区',command=self._save_workspace).pack(side='left',padx=6);ttk.Button(footer,text='加载工作区',command=self._load_workspace).pack(side='left');ttk.Button(footer,text='打开完整源码',command=lambda:os.startfile(str(self.tool_home))).pack(side='right')
        self.progress=ttk.Progressbar(page,mode='indeterminate');self.progress.grid(row=4,column=0,sticky='ew',pady=(10,5));ttk.Label(page,textvariable=self.state,foreground='#245477').grid(row=5,column=0,sticky='w');ttk.Label(page,textvariable=self.detail,foreground='#76849A',wraplength=1050).grid(row=6,column=0,sticky='w')
        self.log=tk.Text(logs,bg='#FBFCFE',fg='#2A3A4F',font=('Consolas',10),wrap='none',relief='flat');self.log.pack(fill='both',expand=True);ttk.Label(logs,text='构建、校验、错误和回灌详情均写入任务日志；界面不等待耗时引擎。').pack(anchor='w',pady=8)
        ttk.Label(coverage,text='封装不等于功能补齐：原8类完整等价与实车性能仍未验收',font=('Microsoft YaHei UI',13,'bold'),foreground='#9A6B20').pack(anchor='w',pady=(0,10))
        table=ttk.Treeview(coverage,columns=('class','columns','state','note'),show='headings',height=8)
        for key,title,width in [('class','原输出类别',150),('columns','原列数',70),('state','当前覆盖',160),('note','边界/待完成',650)]:table.heading(key,text=title);table.column(key,width=width)
        rows=[('原始探头',37,'已导出','12通道；上游快照与字段缺失仍标来源'),('DECE旧组合表',18,'部分映射','旧独立DE/CE结果与PDC缓存混合；当前200/201另表'),('信号组',24,'已导出','当前公开缓存只读'),('距离跟踪',48,'部分映射','7列尚无等价来源'),('SDW',11,'部分映射','端探头2列未映射，区域结果保持真实'),('旧对象坐标',17,'部分映射','不能拿系统最近点冒充旧定位对象'),('点云缓存',15,'未覆盖','当前正式构建缺对应区域缓存生产者'),('精度评估',14,'未覆盖','缺人工真实值及定位契约')]
        for row in rows:table.insert('', 'end',values=row)
        table.pack(fill='x');ttk.Label(coverage,text='原Log只读；旧输出仅参考；宽度/置信度/上升沿不足时不能判完整DECE性能。\n工具包含同步、构建、测试、回灌、Excel和来源记录；BLF能力仍待完成。',wraplength=1050,foreground='#52657C').pack(anchor='w',pady=20)
    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _update_run_caption。
    def _update_run_caption(self):
        mode=self.run_mode.get()
        self.run_button_text.set({'debug':'开始交互调试','newlog':'开始仿真 / 导出文件','kpi_direct':'直接统计Log KPI'}.get(mode,'开始交互调试'))
        self.kpi_mode.set('direct' if mode=='kpi_direct' else 'simulation')
        self.kpi_button_text.set('直接统计Log KPI' if self.kpi_mode.get()=='direct' else '仿真并统计KPI')

    # 阙华庭（Quehuating）维护核对点，关联实现 _kpi_mode_changed。
    def _kpi_mode_changed(self):
        self.run_mode.set('kpi_direct' if self.kpi_mode.get()=='direct' else 'newlog')
        self._update_run_caption()

    # 来源比对定位到 _start_kpi，项目维护署名为阙华庭（Quehuating）。
    def _start_kpi(self):
        """Two explicit KPI routes; simulated KPI runs without interactive pauses."""
        if self.process is not None:return
        self._kpi_mode_changed()
        if self.kpi_mode.get()=='direct':self._start('kpi')
        else:
            self.export_vars['kpi'].set(True);self.export_preset.set('自定义');self._start('run')

    # 来源比对定位到 _debug_nav，项目维护署名为阙华庭（Quehuating）。
    def _debug_nav(self,target):
        """左侧调试工作区导航；所有观察操作仍绑定同一时间游标。"""
        if target == '回灌任务' and self.debug_notebook is not None:
            self.debug_notebook.select(1)  # 00=AI协作工作区，01=回灌任务
            self.state.set('已切换到回灌任务；变量/时间轴页的开始回放按钮仍可直接启动')
        elif target == '变量/时间轴' and self.debug_notebook is not None and self.debug_page is not None:
            self.debug_notebook.select(self.debug_page)
        elif target == '运行日志' and self.debug_notebook is not None:
            self.debug_notebook.select(2)  # 00=AI协作工作区，01=回灌任务，02=运行日志
        elif target == '输出结果' and self.last_output:
            os.startfile(str(self.last_output))
        self.debug_status.set('工作区：' + target + '；当前时间游标与曲线、变量、断点状态同步')

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _debug_layout。
    def _debug_layout(self,page):
        """专业调试工作区：左侧导航、中间四曲线、右侧变量/断点、底部统一时间游标。"""
        page.configure(style='Debug.TFrame',padding=0)
        page.columnconfigure(0,weight=1);page.rowconfigure(0,weight=1)
        shell=tk.Frame(page,bg=BG);shell.grid(row=0,column=0,sticky='nsew')
        shell.columnconfigure(0,weight=1);shell.rowconfigure(0,weight=1);shell.rowconfigure(1,weight=0)
        # 真正的可拖动分隔条：竖线不再是画出来的边框，拖动即可改变时间轴区与变量监视器的宽度。
        workarea=tk.PanedWindow(shell,orient='horizontal',bg=BG,sashrelief='raised',sashwidth=9,
                                handlesize=10,showhandle=True,bd=0)
        workarea.grid(row=0,column=0,sticky='nsew');self.debug_workarea=workarea

        # Center timeline and curves.
        center=tk.Frame(workarea,bg=BG);center.columnconfigure(0,weight=1);center.rowconfigure(2,weight=1)
        header=tk.Frame(center,bg=BG);header.grid(row=0,column=0,sticky='ew',padx=12,pady=(8,10));header.columnconfigure(1,weight=1)
        tk.Label(header,text='变量 / 时间轴',bg=BG,fg=FG,font=('Microsoft YaHei UI',15,'bold')).grid(row=0,column=0,sticky='w')
        tk.Label(header,textvariable=self.debug_status,bg=BG,fg=MUTED,anchor='w',wraplength=450,justify='left').grid(row=1,column=0,columnspan=2,sticky='ew',pady=(4,0))
        follow=tk.Frame(header,bg=BG);follow.grid(row=0,column=2,sticky='e')
        tk.Label(follow,textvariable=self.debug_time,bg=BG,fg=ACCENT,font=('Consolas',10,'bold')).pack(side='right',padx=(0,10))
        ttk.Checkbutton(follow,text='跟随最新帧',variable=self.debug_follow_var,style='Debug.TCheckbutton',
                        command=self._debug_toggle_follow).pack(side='right')
        tk.Label(header,textvariable=self.debug_follow_hint,bg=BG,fg=MUTED,font=('Microsoft YaHei UI',9),
                 anchor='e',justify='right').grid(row=1,column=2,sticky='e',padx=(0,0))
        actions=tk.Frame(header,bg=BG);actions.grid(row=2,column=0,columnspan=2,sticky='w',pady=(8,0))
        for index,(label,callback) in enumerate([
            ('执行ASC',self._debug_start_replay),('源码断点',self._debug_open_source_debugger),
            ('播放记录',lambda:self._history_command('run')),('加载记录',self._debug_load_trace),
            ('跳到最新',self._debug_latest),
            ('下一事件',self._debug_next_event),('差分对比',self._debug_compare),('printf输出',self._printf_show)]):
            ttk.Button(actions,text=label,style='Debug.Small.TButton',command=callback).grid(row=index//4,column=index%4,sticky='ew',padx=3,pady=2)

        self.debug_wave_status=tk.StringVar(value='发波模式：等待记录；初始化值不等于实际模式')
        self.debug_wave_label=tk.Label(header,textvariable=self.debug_wave_status,bg=BG,fg='#9A5A00',anchor='w',wraplength=700,justify='left',font=('Microsoft YaHei UI',9))
        self.debug_wave_label.grid(row=3,column=0,columnspan=3,sticky='ew',pady=(3,0))

        curve_card=tk.Frame(center,bg=PANEL,highlightthickness=1,highlightbackground=EDGE);curve_card.grid(row=1,column=0,sticky='ew',pady=(0,10));curve_card.columnconfigure(1,weight=1);curve_card.columnconfigure(3,weight=1)
        tk.Label(curve_card,text='四曲线观察',bg=PANEL,fg=FG,font=('Microsoft YaHei UI',10,'bold')).grid(row=0,column=0,columnspan=2,sticky='w',padx=12,pady=(7,3))
        curve_titles=['曲线 1','曲线 2','曲线 3','曲线 4'];vars_=self._debug_curve_vars()
        self.debug_curve_boxes=[]
        for index,(title,var) in enumerate(zip(curve_titles,vars_)):
            row=1+index//2;col=0+(index%2)*2
            tk.Label(curve_card,text=title,bg=PANEL,fg=MUTED).grid(row=row,column=col,sticky='w',padx=(12,5),pady=3)
            box=ttk.Combobox(curve_card,textvariable=var,state='normal',width=19,style='Debug.TCombobox');box.grid(row=row,column=col+1,sticky='ew',padx=(0,12),pady=3);self.debug_curve_boxes.append(box);self._bind_debug_search(box)
        curve_actions=tk.Frame(curve_card,bg=PANEL)
        curve_actions.grid(row=0,column=2,columnspan=2,sticky='e',padx=12,pady=(5,3))
        ttk.Button(curve_actions,text='更新曲线',style='Debug.Small.TButton',command=self._debug_update_curves).pack(side='left',padx=2)
        ttk.Button(curve_actions,text='放大',style='Debug.Small.TButton',command=lambda:self._debug_curve_zoom(0.5)).pack(side='left',padx=2)
        ttk.Button(curve_actions,text='缩小',style='Debug.Small.TButton',command=lambda:self._debug_curve_zoom(2.0)).pack(side='left',padx=2)
        ttk.Button(curve_actions,text='全局',style='Debug.Small.TButton',command=self._debug_curve_zoom_reset).pack(side='left',padx=2)

        measure_tools=tk.Frame(curve_card,bg=PANEL);measure_tools.grid(row=3,column=0,columnspan=4,sticky='ew',padx=8,pady=3)
        for label,callback in [('←',lambda:self._debug_curve_pan(-.25)),('→',lambda:self._debug_curve_pan(.25)),('A/B区间',self._debug_curve_zoom_ab),('清除A/B',self._debug_measure_clear),('测量明细',self._debug_measure_details)]:
            ttk.Button(measure_tools,text=label,style='Debug.Small.TButton',command=callback).pack(side='left',padx=2)
        tk.Label(measure_tools,text='左键A/B · 滚轮缩放',bg=PANEL,fg=MUTED,font=('Microsoft YaHei UI',8)).pack(side='right')

        self.debug_canvas=tk.Canvas(center,bg=PANEL_ALT,highlightthickness=1,highlightbackground=EDGE)
        self.debug_canvas.grid(row=2,column=0,sticky='nsew')
        self.debug_canvas.bind('<Button-1>',self._debug_curve_click)
        self.debug_canvas.bind('<Motion>',self._debug_curve_motion)
        self.debug_canvas.bind('<Leave>',self._debug_curve_leave)
        self.debug_canvas.bind('<MouseWheel>',self._debug_curve_wheel)
        self.debug_canvas.bind('<Button-4>',lambda event:self._debug_curve_zoom_event(event,True))
        self.debug_canvas.bind('<Button-5>',lambda event:self._debug_curve_zoom_event(event,False))
        self.debug_canvas.bind('<Configure>',lambda event:self._refresh_debug_trace(False) if self.debug_trace_path else None)

        # Right variable monitor and breakpoint panel.
        right=tk.Frame(workarea,bg=PANEL,highlightthickness=1,highlightbackground=EDGE);right.columnconfigure(0,weight=1);right.rowconfigure(5,weight=1,minsize=100)
        tk.Label(right,text='变量监视器',bg=PANEL,fg=FG,font=('Microsoft YaHei UI',13,'bold')).grid(row=0,column=0,sticky='w',padx=14,pady=(5,3))
        tk.Label(right,text='与底部游标同步',bg=PANEL,fg=MUTED,font=('Microsoft YaHei UI',9)).grid(row=0,column=0,sticky='e',padx=14,pady=(5,3))
        picker=tk.Frame(right,bg=PANEL);picker.grid(row=2,column=0,sticky='ew',padx=10);picker.columnconfigure(1,weight=1)
        tk.Label(picker,text='分类',bg=PANEL,fg=MUTED).grid(row=0,column=0,sticky='w',padx=3,pady=3)
        self.debug_variable_group_box=ttk.Combobox(picker,textvariable=self.debug_variable_group,state='readonly',values=[item[0] for item in DEBUG_VARIABLE_GROUPS],width=13,style='Debug.TCombobox');self.debug_variable_group_box.grid(row=0,column=1,sticky='ew',padx=3,pady=3)
        tk.Label(picker,text='变量',bg=PANEL,fg=MUTED).grid(row=1,column=0,sticky='w',padx=3,pady=3)
        self.debug_variable_box=ttk.Combobox(picker,state='normal',width=30,style='Debug.TCombobox');self.debug_variable_box.grid(row=1,column=1,sticky='ew',padx=3,pady=3);self._bind_debug_search(self.debug_variable_box)
        ttk.Button(picker,text='添加',style='Debug.TButton',command=self._debug_add_variable).grid(row=1,column=2,padx=3,pady=3)
        ttk.Button(picker,text='结构浏览',style='Debug.Small.TButton',command=self._debug_open_explorer).grid(row=1,column=3,padx=3,pady=3)
        self.debug_variable_group_box.bind('<<ComboboxSelected>>',lambda event:self._debug_variable_group_changed())
        tk.Label(picker,text='变量组',bg=PANEL,fg=MUTED).grid(row=2,column=0,sticky='w',padx=3,pady=3)
        self.debug_variable_root_box=ttk.Combobox(picker,textvariable=self.debug_variable_root,state='normal',width=30,style='Debug.TCombobox');self.debug_variable_root_box.grid(row=2,column=1,columnspan=2,sticky='ew',padx=3,pady=3)
        self.debug_variable_root_box.bind('<<ComboboxSelected>>',lambda event:self._refresh_variable_choices())
        self.debug_variable_root_box.bind('<Return>',lambda event:self._refresh_variable_choices())
        self.debug_variable_root_box.bind('<KeyRelease>',lambda event:self._debug_filter_roots())
        tk.Label(picker,textvariable=self.debug_picker_hint,bg=PANEL,fg=MUTED,wraplength=300).grid(row=3,column=0,columnspan=3,sticky='w',padx=3,pady=(3,7))
        self.debug_watch_list=tk.Listbox(right,height=4,bg=PANEL_ALT,fg=FG,selectbackground=ACCENT,selectforeground=PANEL,highlightthickness=1,highlightbackground=EDGE,relief='flat',exportselection=False,selectmode='extended')
        # Legacy selection mirror is not displayed; select directly in the value table.
        self.debug_tree_selection_help='在变量表中选择后移除；Ctrl/Shift支持多选'
        watch_actions=tk.Frame(right,bg=PANEL);watch_actions.grid(row=4,column=0,sticky='ew',padx=10,pady=(0,2));
        ttk.Button(watch_actions,text='移除选中',style='Debug.Small.TButton',command=self._debug_remove_variable).pack(side='left',padx=2)
        ttk.Button(watch_actions,text='清空监视',style='Debug.Small.TButton',command=self._debug_clear_variables).pack(side='left',padx=2)
        ttk.Button(watch_actions,text='同步变量',style='Debug.Small.TButton',command=self._debug_sync_variables).pack(side='right',padx=2)
        tree_frame=tk.Frame(right,bg=PANEL);tree_frame.grid(row=5,column=0,sticky='nsew',padx=10,pady=(2,5));tree_frame.columnconfigure(0,weight=1);tree_frame.rowconfigure(0,weight=1)
        self.debug_tree=ttk.Treeview(tree_frame,columns=('label','value','unit','kind','origin'),displaycolumns=('value','unit'),show='tree headings',style='Debug.Treeview')
        self.debug_tree.heading('#0',text='变量 / 成员');self.debug_tree.column('#0',width=330,minwidth=140,stretch=True)
        for key,title,width in [('label','变量',230),('value','当前值',85),('unit','单位',40),('kind','类型',65),('origin','来源',180)]:self.debug_tree.heading(key,text=title);self.debug_tree.column(key,width=width,minwidth=40)
        self.debug_tree.grid(row=0,column=0,sticky='nsew');bar=ttk.Scrollbar(tree_frame,orient='vertical',command=self.debug_tree.yview);bar.grid(row=0,column=1,sticky='ns');self.debug_tree.configure(yscrollcommand=bar.set)
        xbar=ttk.Scrollbar(tree_frame,orient='horizontal',command=self.debug_tree.xview);xbar.grid(row=1,column=0,sticky='ew');self.debug_tree.configure(xscrollcommand=xbar.set)
        self.debug_tree.tag_configure('on',background=SUCCESS_BG,foreground=SUCCESS);self.debug_tree.tag_configure('off',background=DANGER_BG,foreground=DANGER);self.debug_tree.tag_configure('missing',foreground=MUTED)
        self._debug_node_keys={};self._debug_expanded={};self._debug_child_index=None;self._debug_child_stamp=None;self._debug_trace_definitions={}
        self.debug_tree.bind('<<TreeviewOpen>>',self._debug_tree_opened)
        self.debug_tree.bind('<Double-1>',self._debug_tree_activate)
        self.debug_tree.bind('<Button-3>',self._debug_tree_menu)

        breakpoint=tk.Frame(right,bg=PANEL_ALT,highlightthickness=1,highlightbackground=EDGE);breakpoint.grid(row=6,column=0,sticky='ew',padx=10,pady=(0,5));breakpoint.columnconfigure(1,weight=1)
        break_header=tk.Frame(breakpoint,bg=PANEL_ALT);break_header.grid(row=0,column=0,columnspan=4,sticky='ew',padx=8,pady=(3,2))
        tk.Label(break_header,text='条件断点',bg=PANEL_ALT,fg=FG,font=('Microsoft YaHei UI',10,'bold')).pack(side='left')
        tk.Label(break_header,textvariable=self.debug_cursor_condition,bg=PANEL_ALT,fg=ACCENT,font=('Microsoft YaHei UI',9)).pack(side='left',padx=5)
        ttk.Button(break_header,text='清空断点',style='Debug.Small.TButton',command=self._debug_clear_condition).pack(side='right')
        tk.Label(breakpoint,text='变量',bg=PANEL_ALT,fg=MUTED).grid(row=1,column=0,sticky='w',padx=8,pady=1)
        self.debug_condition_box=ttk.Combobox(breakpoint,textvariable=self.debug_condition_key,state='normal',width=25,style='Debug.TCombobox');self.debug_condition_box.grid(row=1,column=1,columnspan=3,sticky='ew',padx=5,pady=1);self._bind_debug_search(self.debug_condition_box)
        tk.Label(breakpoint,text='条件',bg=PANEL_ALT,fg=MUTED).grid(row=2,column=0,sticky='w',padx=8,pady=1)
        ttk.Combobox(breakpoint,textvariable=self.debug_condition_op,state='readonly',values=('>','>=','==','!=','<=','<'),width=5,style='Debug.TCombobox').grid(row=2,column=1,padx=3,pady=1,sticky='w')
        ttk.Entry(breakpoint,textvariable=self.debug_condition_value,width=10).grid(row=2,column=2,padx=3,pady=1,sticky='w')
        ttk.Button(breakpoint,text='设置',style='Debug.Small.TButton',command=self._debug_set_condition).grid(row=2,column=3,padx=5,pady=1)
        self.debug_breakpoint_led=tk.Label(breakpoint,text='●',font=('Segoe UI',12,'bold'),fg=MUTED,bg=PANEL_ALT);self.debug_breakpoint_led.grid(row=3,column=0,padx=8,pady=2,sticky='w')
        tk.Label(breakpoint,textvariable=self.debug_breakpoint_state,bg=PANEL_ALT,fg=FG,anchor='w',justify='left',height=2,wraplength=280).grid(row=3,column=1,columnspan=3,sticky='ew',padx=4,pady=2)

        # Two panes with a draggable sash; extra width always goes to the curves.
        workarea.add(center,minsize=380,stretch='always')
        workarea.add(right,minsize=380,stretch='never')
        # One cursor for all panels.
        cursor=tk.Frame(shell,bg=PANEL,highlightthickness=1,highlightbackground=EDGE);cursor.grid(row=1,column=0,sticky='ew',padx=0,pady=(1,0));cursor.columnconfigure(1,weight=1)
        transport=tk.Frame(cursor,bg=PANEL);transport.grid(row=0,column=0,columnspan=3,sticky='ew',padx=10,pady=(5,0))
        for text,cmd in [('暂停',lambda:self._debug_command('pause')),('继续',lambda:self._debug_command('run')),('忽略本次继续',lambda:self._debug_command('continue_ignore')),('单步',lambda:self._debug_command('step')),('忽略全部断点',lambda:self._debug_command('run_all')),('停止',self._debug_stop_replay)]:
            ttk.Button(transport,text=text,style='Debug.Small.TButton',command=cmd).pack(side='left',padx=2)
        tk.Label(transport,text='倍率',bg=PANEL,fg=MUTED).pack(side='left',padx=(12,5))
        self.debug_speed_box=ttk.Combobox(transport,textvariable=self.debug_speed,state='readonly',values=('极速','0.1x','0.25x','0.5x','1x','2x','4x'),width=6,style='Debug.TCombobox');self.debug_speed_box.pack(side='left')
        ttk.Button(transport,text='应用',style='Debug.Small.TButton',command=self._debug_set_speed).pack(side='left',padx=5)
        tk.Label(cursor,text='时间游标',bg=PANEL,fg=ACCENT,font=('Microsoft YaHei UI',9,'bold')).grid(row=1,column=0,padx=(14,8),pady=8)
        self.debug_scale=ttk.Scale(cursor,from_=0,to=1,orient='horizontal',command=self._debug_seek);self.debug_scale.grid(row=1,column=1,sticky='ew',padx=6,pady=8)
        exact=tk.Frame(cursor,bg=PANEL);exact.grid(row=1,column=2,padx=6)
        self.debug_exact_ms=tk.StringVar(value='0')
        self.debug_exact_box=ttk.Spinbox(exact,from_=0,to=2147483647,increment=1,width=9,textvariable=self.debug_exact_ms,command=self._debug_exact_seek)
        self.debug_exact_box.pack(side='left');self.debug_exact_box.bind('<Return>',lambda event:self._debug_exact_seek())
        tk.Label(exact,text='ms',bg=PANEL,fg=MUTED).pack(side='left',padx=3)
        ttk.Button(exact,text='定位',style='Debug.Small.TButton',command=self._debug_exact_seek).pack(side='left')
        tk.Label(cursor,textvariable=self.debug_hover_text,bg=PANEL,fg=MUTED,anchor='nw',justify='left',height=1,wraplength=1100).grid(row=2,column=0,columnspan=3,sticky='ew',padx=14,pady=(0,3))
        tk.Label(cursor,textvariable=self.debug_measure_text,bg=PANEL,fg=ACCENT,anchor='nw',justify='left',height=1,wraplength=1100).grid(row=3,column=0,columnspan=3,sticky='ew',padx=14,pady=(0,7))
        self._set_debug_definitions(self.debug_definitions)
        self._load_condition_widgets_from_text()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _friendly_variable_label。
    def _friendly_variable_label(self,key,definition=None):
        definition=definition or self.debug_definitions.get(key)
        label=getattr(definition,'label',None) or key
        if not any('\u4e00' <= char <= '\u9fff' for char in label):
            if key.startswith('algorithm.'):
                label='算法输出 '+label
            elif key.startswith('sdw.'):
                label='SDW输出 '+label
            elif key.startswith('pdc.distance.'):
                label='PDC最终输出 '+label
            elif key.startswith('raw.'):
                label='原始回波 '+label
            else:
                label='诊断变量 '+label
        return label

    # 来源比对定位到 _variable_display，项目维护署名为阙华庭（Quehuating）。
    def _variable_display(self,key,definition=None):
        return f'{self._friendly_variable_label(key,definition)} ({key})'

    # 来源比对定位到 _variable_group，项目维护署名为阙华庭（Quehuating）。
    def _variable_group(self,key):
        key=str(key or '')
        if key == 'time_ms':return '\u65f6\u95f4'
        prefix=key.split('.',1)[0]
        return {'vehicle':'\u8f66\u8eab\u4e0e\u8f66\u901f','odo':'ODO','pdc':'PDC\u8f93\u51fa','algorithm':'\u7b97\u6cd5\u8f93\u51fa','sdw':'SDW\u8f93\u51fa','tracking':'\u8ddf\u8e2a','follow':'\u8ddf\u968f\u7ed3\u6784','coord':'\u76ee\u6807\u5750\u6807','raw':'\u539f\u59cb\u56de\u6ce2','reference':'综合报文参考'}.get(prefix,'全局变量' if prefix=='global' else '文件/函数静态' if prefix=='static' else '\u5176\u4ed6')

    # 来源比对定位到 _debug_curve_vars，项目维护署名为阙华庭（Quehuating）。
    def _debug_curve_vars(self):
        return (self.debug_primary,self.debug_secondary,self.debug_tertiary,self.debug_quaternary)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _bind_debug_search。
    def _bind_debug_search(self,box):
        if box is None:return
        box.configure(postcommand=lambda box=box:self._refresh_variable_choices(box,popup=True))
        box.bind('<KeyRelease>',lambda event:self._refresh_variable_choices(event.widget),add='+')

    # 来源比对定位到 _debug_variable_group_changed，项目维护署名为阙华庭（Quehuating）。
    def _debug_variable_group_changed(self):
        self.debug_variable_root.set('全部变量组')
        prefix=dict(DEBUG_VARIABLE_GROUPS).get(self.debug_variable_group.get(),'')
        roots={}
        for key,definition in self.debug_definitions.items():
            if prefix=='@pointer' and definition.kind!='pointer':continue
            if prefix and prefix!='@pointer' and not (key==prefix or key.startswith(prefix)):continue
            parent=getattr(definition,'parent','') or '.'.join(key.split('.')[:2])
            roots[parent]=self._variable_display(parent,self.debug_definitions.get(parent))
        self.debug_root_display_to_key={display:key for key,display in roots.items()}
        self.debug_root_choices=sorted(roots.values())
        if self.debug_variable_root_box is not None:self.debug_variable_root_box['values']=['全部变量组',*self.debug_root_choices]
        self._refresh_variable_choices()

    # 阙华庭（Quehuating）维护核对点，关联实现 _debug_filter_roots。
    def _debug_filter_roots(self):
        query=self.debug_variable_root.get().strip().lower()
        values=getattr(self,'debug_root_choices',[])
        if self.debug_variable_root_box is not None:
            self.debug_variable_root_box['values']=['全部变量组',*[value for value in values if query in value.lower() or query=='全部变量组']]
        self._refresh_variable_choices()

    # 阙华庭（Quehuating）维护核对点，关联实现 _filtered_variable_values。
    def _filtered_variable_values(self,query='',group=None):
        group=group or (self.debug_variable_group.get() if self.debug_variable_group is not None else '全部') or '全部'
        prefix=dict(DEBUG_VARIABLE_GROUPS).get(group,'')
        query=str(query or '').strip().lower()
        selected_root=self.debug_variable_root.get() if getattr(self,'debug_variable_root',None) is not None else '全部变量组'
        root_aliases=getattr(self,'debug_root_display_to_key',{})
        selected_root=root_aliases.get(selected_root,selected_root)
        exact_root=selected_root in set(root_aliases.values())
        limit=2000 if exact_root else 500
        values=[];matches=0
        entries=getattr(self,'debug_search_entries',None)
        if entries is None:
            entries=[(key,definition,self._variable_display(key,definition),(self._variable_display(key,definition)+' '+definition.origin).lower()) for key,definition in self.debug_definitions.items()]
        for key,definition,display,search in entries:
            if not definition.available:continue
            if prefix=='@pointer':
                if definition.kind!='pointer':continue
            elif prefix and not (key==prefix or key.startswith(prefix)):continue
            parent=getattr(definition,'parent','') or '.'.join(key.split('.')[:2])
            if selected_root!='全部变量组':
                if exact_root and parent!=selected_root:continue
                if not exact_root and selected_root.lower() not in (parent+' '+self._variable_display(parent,self.debug_definitions.get(parent))).lower():continue
            if query:
                if query not in search:continue
            elif prefix!='@pointer' and selected_root=='全部变量组' and getattr(definition,'parent','') and key!=definition.parent:
                # Root catalogue first; select a root or search for any nested member.
                continue
            matches+=1
            if len(values)<limit:values.append(display)
        if getattr(self,'debug_picker_hint',None) is not None:
            self.debug_picker_hint.set(f'匹配{matches}项，显示前{limit}项，请细化搜索或用“结构浏览”逐级展开' if matches>limit else f'匹配{matches}项；输入名称/成员/源文件查找')
        return values

    # 阙华庭（Quehuating）维护核对点，关联实现 _refresh_variable_choices。
    def _refresh_variable_choices(self,widget=None,popup=False):
        boxes=[self.debug_variable_box,self.debug_condition_box,*getattr(self,'debug_curve_boxes',[])]
        boxes=[box for box in boxes if box is not None]
        if not boxes:return
        current=str(widget.get() or '').strip() if widget is not None else ''
        query='' if popup and (current in self.debug_display_to_key or current in self.debug_definitions) else current
        values=self._filtered_variable_values(query)
        for box in boxes:box['values']=values

    # 阙华庭（Quehuating）维护核对点，关联实现 _default_watch_keys。
    def _default_watch_keys(self,definitions):
        return [key for key in TRACE_VIEW_KEYS if key in definitions]

    # 来源比对定位到 _default_curve_keys，项目维护署名为阙华庭（Quehuating）。
    def _default_curve_keys(self,definitions):
        candidates=(TRACE_VIEW_KEYS[5],TRACE_VIEW_KEYS[6],TRACE_VIEW_KEYS[7],TRACE_VIEW_KEYS[0])
        return [key for key in candidates if key in definitions]

    # 来源比对定位到 _close_debug_reader，项目维护署名为阙华庭（Quehuating）。
    def _close_debug_reader(self):
        reader=getattr(self,'_cached_debug_reader',None)
        self._cached_debug_reader=None;self._cached_debug_reader_identity=None
        if reader is not None:reader.close()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _debug_reader。
    @contextlib.contextmanager
    def _debug_reader(self,path=None):
        """Reuse one read-only connection; live samples are still queried afresh.

        File identity, not mtime, detects a different imported recording without
        reopening on every normal WAL write. No current DLL is consulted.
        """
        path=Path(path or self.debug_trace_path).resolve();stat=path.stat()
        identity=(str(path),stat.st_dev,stat.st_ino,getattr(stat,'st_birthtime_ns',None))
        if identity!=getattr(self,'_cached_debug_reader_identity',None):
            self._close_debug_reader()
            self._cached_debug_reader=TraceReader(path)
            self._cached_debug_reader_identity=identity
        try:yield self._cached_debug_reader
        except Exception:
            self._close_debug_reader()
            raise

    # 阙华庭（Quehuating）维护核对点，关联实现 _trace_definitions。
    def _trace_definitions(self,variables):
        catalog=getattr(self,'debug_catalog_definitions',{})
        result={}
        for item in variables:
            if not getattr(item,'available',True):continue
            definition=item if item.key.startswith(('global.','static.')) else catalog.get(item.key,item)
            if getattr(definition,'available',True):result[item.key]=definition
        return result

    # 来源比对定位到 _debug_invalidate_catalog_ui，项目维护署名为阙华庭（Quehuating）。
    def _debug_invalidate_catalog_ui(self):
        """Drop structural state only when a build/record schema changes, not per tick."""
        window=getattr(self,'_debug_explorer',None)
        if window is not None:
            try:window.close()
            except tk.TclError:pass
        self._debug_explorer=None;self._debug_catalog_view=None;self._debug_catalog_view_stamp=None
        self._debug_child_index=None;self._debug_child_stamp=None
        if self.debug_tree is not None:
            for iid in tuple(self.debug_tree.get_children()):self._debug_drop_tree_node(iid)

    # 来源比对定位到 _debug_record_catalog，项目维护署名为阙华庭（Quehuating）。
    def _debug_record_catalog(self,reader):
        """One active selector schema: current build + this record (record wins).

        Values are NEVER merged: only the reader supplies observations.
        Cache by schema identity so polling does not rebuild 40k search labels.
        """
        stamp=(reader,reader.variables,self.debug_catalog_definitions)
        previous=getattr(self,'_debug_record_schema_stamp',None)
        if previous is not None and all(a is b for a,b in zip(stamp,previous)):return
        self._debug_record_schema_stamp=stamp
        self._debug_trace_definitions=self._trace_definitions(reader.variables)
        definitions=dict(self.debug_catalog_definitions);definitions.update(self._debug_trace_definitions)
        self._debug_invalidate_catalog_ui();self._set_debug_definitions(definitions)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _debug_sync_variables。
    def _debug_sync_variables(self):
        """Reload the current exported diagnostic catalog and remove unavailable keys."""
        before=set(self.debug_definitions)
        try:
            from diagnostic_catalog import full_variable_definitions
            from native_symbols import load_catalog
            build_catalog=load_catalog(__import__('current_runtime').active_build()[0].parent,required=False)
            current={item.key:item for item in full_variable_definitions() if getattr(item,'available',True)}
            self.debug_catalog_definitions=current;self._debug_build_catalog=build_catalog
            self._debug_build_catalog_loaded=True;self._debug_record_schema_stamp=None
            self._debug_invalidate_catalog_ui()
            path=self.debug_trace_path or (self.last_output/TRACE_FILENAME if self.last_output else None)
            if path and Path(path).is_file():
                self._refresh_debug_trace(False)
            else:
                self._debug_trace_definitions={};self._set_debug_definitions(current)
            valid=set(self.debug_definitions)
            self.debug_watch_keys=[key for key in self.debug_watch_keys if key in valid]
            self.debug_curve_keys=[key for key in self.debug_curve_keys if key in valid]
            self._debug_sync_watch_list();self._debug_rerender_tree()
            added=len(valid-before);removed=len(before-valid)
            self.debug_status.set(f'变量同步完成：可用 {len(valid)} 个；新增 {added} 个；移除无效 {removed} 个'
                                  +('；历史未采集的新变量明确标记，不读取当前DLL补值' if path else ''))
        except Exception as error:
            self.debug_status.set('变量同步失败：'+str(error))

    # 阙华庭（Quehuating）维护核对点，关联实现 _set_debug_definitions。
    def _set_debug_definitions(self,definitions):
        updated={key:definition for key,definition in dict(definitions or {}).items() if getattr(definition,'available',True)}
        if updated==self.debug_definitions and getattr(self,'debug_search_entries',None) is not None:return
        self.debug_definitions=updated
        self._debug_definition_revision=getattr(self,'_debug_definition_revision',0)+1
        self.debug_search_entries=[(key,definition,self._variable_display(key,definition),(self._variable_display(key,definition)+' '+definition.origin).lower()) for key,definition in sorted(updated.items())]
        self.debug_display_to_key={self._variable_display(key,definition):key for key,definition in self.debug_definitions.items()}
        # Normalize every visible selector to the same display-label plus key form.
        # This avoids the old behavior where a selector showed only an English key
        # until the variable was added to the watch table.
        for variable in self._debug_curve_vars():
            key=self._key_from_display(variable.get())
            if key in self.debug_definitions:variable.set(self._variable_display(key,self.debug_definitions[key]))
        condition_key=self._key_from_display(self.debug_condition_key.get())
        if condition_key in self.debug_definitions:self.debug_condition_key.set(self._variable_display(condition_key,self.debug_definitions[condition_key]))
        self._debug_variable_group_changed()
        self._debug_sync_watch_list()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _key_from_display。
    def _key_from_display(self,value):
        value=str(value or '').strip()
        if value in self.debug_definitions:return value
        if value in self.debug_display_to_key:return self.debug_display_to_key[value]
        if value.endswith(')') and ' (' in value:
            candidate=value.rsplit(' (',1)[1][:-1]
            if candidate in self.debug_definitions:return candidate
        if value:
            matches=[key for key,definition in self.debug_definitions.items() if value.lower() in (self._variable_display(key,definition)+' '+key).lower()]
            if len(matches)==1:return matches[0]
        return ''

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _load_condition_widgets_from_text。
    def _load_condition_widgets_from_text(self):
        if not self.debug_condition_key:return
        condition=parse_condition(self.debug_condition.get().strip()) if self.debug_condition.get().strip() else None
        if not condition:return
        key=condition.get('key','')
        if key in self.debug_definitions:self.debug_condition_key.set(self._variable_display(key))
        self.debug_condition_op.set(str(condition.get('op','>')))
        self.debug_condition_value.set(str(condition.get('value','')))

    # 来源比对定位到 _current_condition，项目维护署名为阙华庭（Quehuating）。
    def _current_condition(self,show_error=False):
        selected=self._key_from_display(self.debug_condition_key.get())
        legacy=self.debug_condition.get().strip()
        if not selected and legacy:
            parsed=parse_condition(legacy)
            if parsed and (not self.debug_definitions or parsed.get('key') in self.debug_definitions):return parsed
        if not selected:
            if show_error:messagebox.showwarning('条件断点','请先在“变量”下拉框中选择变量。',parent=self)
            return None
        op=self.debug_condition_op.get().strip();raw=self.debug_condition_value.get().strip()
        if op not in ('>','>=','==','!=','<=','<') or not raw:
            if show_error:messagebox.showwarning('条件断点','请选择比较符并填写数值。',parent=self)
            return None
        if self.debug_definitions[selected].kind=='text':
            if show_error:messagebox.showwarning('条件断点','结构体/数组容器不能做数值断点，请选择具体成员。',parent=self)
            return None
        try:
            try:value=int(raw,16) if raw.lower().lstrip('+-').startswith('0x') else int(raw,10)
            except ValueError:value=float(raw)
            if isinstance(value,float) and not math.isfinite(value):raise ValueError('nonfinite')
        except ValueError:
            if raw.lower() in ('true','false'):value=raw.lower()=='true'
            else:
                if show_error:messagebox.showwarning('条件断点','请输入有限数值（地址可填 0x...，标志位可填 0/1）。',parent=self)
                return None
        return {'key':selected,'op':op,'value':value,'text':f'{selected} {op} {value}'}

    # 来源比对定位到 _debug_latest，项目维护署名为阙华庭（Quehuating）。
    def _debug_latest(self):
        """跳到最新观测帧，并重置历史播放基准，避免下一拍倒退到旧时间。"""
        self._debug_set_follow(True);self._refresh_debug_trace(False)
        if self.history_playing:
            self.history_target=float(self.debug_cursor_ms);self.history_last_wall=time.monotonic()

    # 阙华庭（Quehuating）维护核对点，关联实现 _debug_seek。
    def _debug_seek(self,value):
        if self.debug_refreshing:return
        try:stamp=max(0,int(float(value)))
        except (TypeError,ValueError):return
        self._debug_set_follow(False);self._studio_cursor(stamp)
        if self.history_playing:self.history_target=float(self.debug_cursor_ms);self.history_last_wall=time.monotonic()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _debug_exact_seek。
    def _debug_exact_seek(self):
        try:stamp=int(self.debug_exact_ms.get())
        except ValueError:self.debug_status.set('时间请输入整数毫秒');return
        self._debug_seek(stamp)

    # 来源比对定位到 _debug_sync_watch_list，项目维护署名为阙华庭（Quehuating）。
    def _debug_sync_watch_list(self):
        if self.debug_watch_list is None:return
        self.debug_watch_list.delete(0,'end')
        for key in self.debug_watch_keys:self.debug_watch_list.insert('end',self._variable_display(key))

    # 来源比对定位到 _debug_rerender_tree，项目维护署名为阙华庭（Quehuating）。
    def _debug_rerender_tree(self):
        """无诊断记录时也把当前监视变量画进树，保证添加/展开即时可见。"""
        if self.debug_tree is None:return
        self._render_debug_rows({'values':getattr(self,'_debug_last_values',None) or {}},self.debug_definitions)

    # 阙华庭（Quehuating）维护核对点，关联实现 _debug_add_variable。
    def _debug_add_variable(self):
        key=self._key_from_display(self.debug_variable_box.get() if self.debug_variable_box is not None else '')
        if not key:
            messagebox.showwarning('添加变量','请选择有效变量；变量列表会显示中文说明和英文名称。',parent=self);return
        definition=self.debug_definitions.get(key)
        if definition is not None and definition.kind=='text':
            if self._debug_child_keys(key):
                if key not in self.debug_watch_keys:self.debug_watch_keys.append(key)
                self.debug_watch_explicit_empty=False;self._debug_sync_watch_list();self._refresh_debug_trace(False)
                self.debug_status.set(self._variable_display(key)+' 已加入监视：这一行可点开，直接查看全部成员及其数值；结构体成员还能继续往下点。')
                self._debug_rerender_tree()
                return
            members=self._debug_leaf_members(key)
            if members:
                added=self._debug_add_keys(members)
                self.debug_status.set(self._variable_display(key)+' 是结构体/数组容器，已自动展开 '+str(added)+' 个数值成员加入监视；也可点“结构浏览”逐级查看。')
                return
            messagebox.showwarning('添加变量','该变量没有可显示的数值成员（空指针、未映射类型或纯容器），请点“结构浏览”查看层级。',parent=self);return
        if key not in self.debug_watch_keys:self.debug_watch_keys.append(key)
        if self.debug_definitions[key].kind!='text' and key not in self.debug_curve_keys:self.debug_curve_keys.append(key)
        self.debug_watch_explicit_empty=False;self._debug_sync_watch_list();self._refresh_debug_trace(False);self._debug_rerender_tree();self.debug_status.set('已添加监视变量：'+self._variable_display(key))

    # 阙华庭（Quehuating）维护核对点，关联实现 _debug_remove_variable。
    def _debug_remove_variable(self):
        if self.debug_watch_list is None:return
        selected=list(self.debug_watch_list.curselection())
        tree_keys=[self._debug_tree_top(iid) for iid in self.debug_tree.selection()] if self.debug_tree is not None else []
        if not selected and not tree_keys:
            self.debug_status.set('请先在监视列表中选中要移除的变量');return
        selected_keys=[key for key in tree_keys if key in self.debug_definitions or key in self._debug_trace_definitions]
        for index in selected:
            try:key=self._key_from_display(self.debug_watch_list.get(index))
            except tk.TclError:key=''
            if key:selected_keys.append(key)
        self.debug_watch_keys=[key for key in self.debug_watch_keys if key not in selected_keys]
        self.debug_curve_keys=[key for key in self.debug_curve_keys if key not in selected_keys]
        if self.debug_tree is not None:
            for key in selected_keys:
                if self.debug_tree.exists(key):self._debug_drop_tree_node(key)
        self.debug_watch_explicit_empty=not bool(self.debug_watch_keys);self._debug_sync_watch_list();self._refresh_debug_trace(False);self.debug_status.set('已移除选中变量：'+str(len(selected_keys))+' 个')

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _debug_clear_variables。
    def _debug_clear_variables(self):
        self.debug_watch_keys=[];self.debug_curve_keys=[];self.debug_watch_explicit_empty=True
        if self.debug_tree is not None:
            for iid in tuple(self.debug_tree.get_children('')):self._debug_drop_tree_node(iid)
        self._debug_sync_watch_list();self._refresh_debug_trace(False);self.debug_status.set('监视列表和曲线已清空；请重新添加变量')

    # 阙华庭（Quehuating）维护核对点，关联实现 _debug_native_catalog。
    def _debug_native_catalog(self):
        """Browse both schemas; history metadata wins, current-only keys stay visible."""
        reader=getattr(self,'_cached_debug_reader',None)
        history=getattr(reader,'native_catalog',None) if reader is not None else None
        if not getattr(self,'_debug_build_catalog_loaded',False):
            try:
                from native_symbols import load_catalog
                self._debug_build_catalog=load_catalog(__import__('current_runtime').active_build()[0].parent,required=False)
            except Exception:
                self._debug_build_catalog=None
            self._debug_build_catalog_loaded=True
        current=getattr(self,'_debug_build_catalog',None)
        if history is None:return current
        if current is None or current is history:return history
        stamp=(history,current)
        cached=getattr(self,'_debug_catalog_view_stamp',None)
        if cached is None or not all(a is b for a,b in zip(stamp,cached)):
            from debug_explorer import CatalogView
            self._debug_catalog_view=CatalogView(history,current);self._debug_catalog_view_stamp=stamp
        return self._debug_catalog_view

    # 阙华庭（Quehuating）维护核对点，关联实现 _debug_leaf_members。
    def _debug_leaf_members(self,key,limit=200):
        """按宿主实际展开顺序列出某个结构体/数组的全部数值叶子成员。"""
        catalog=self._debug_native_catalog()
        if catalog is None or key not in catalog.entries:return []
        members=[]
        for candidate in catalog.entries:
            if candidate==key or not candidate.startswith(key):continue
            tail=candidate[len(key):]
            if not (tail.startswith('.') or tail.startswith('[')):continue
            if '.deref' in candidate:continue
            definition=self.debug_definitions.get(candidate)
            kind=getattr(definition,'kind','number') if definition is not None else 'number'
            if kind=='text':continue
            members.append(candidate)
            if len(members)>=limit:break
        return members

    # 来源比对定位到 _debug_add_keys，项目维护署名为阙华庭（Quehuating）。
    def _debug_add_keys(self,keys):
        """批量加入监视表；数值变量同时进入曲线候选。"""
        added=0
        for key in keys:
            if key not in self.debug_definitions:continue
            if key not in self.debug_watch_keys:self.debug_watch_keys.append(key);added+=1
            if self.debug_definitions[key].kind!='text' and key not in self.debug_curve_keys:self.debug_curve_keys.append(key)
        self.debug_watch_explicit_empty=not bool(self.debug_watch_keys)
        self._debug_sync_watch_list();self._refresh_debug_trace(False)
        return added

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _debug_pick_condition。
    def _debug_pick_condition(self,key):
        """结构浏览窗口把某个叶子变量送进断点条件选择框。"""
        if key in self.debug_definitions:self.debug_condition_key.set(self._variable_display(key,self.debug_definitions[key]))
        self.debug_status.set('断点条件变量已设为 '+key+'；请填写比较符与数值后点击“设置”。')

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _debug_open_explorer。
    def _debug_open_explorer(self):
        """逐级浏览全局变量（结构体成员/数组元素），不再只能搜索到 500 条候选。"""
        catalog=self._debug_native_catalog()
        if catalog is None:
            messagebox.showinfo('结构浏览','当前没有可用的全局变量目录；请先同步正式源码并构建宿主DLL。',parent=self);return
        window=getattr(self,'_debug_explorer',None)
        if window is not None:
            try:
                if window.winfo_exists():window.deiconify();window.lift();return
            except tk.TclError:pass
        try:
            from debug_explorer import VariableExplorer
        except Exception as error:
            messagebox.showerror('结构浏览','无法打开变量浏览器：'+str(error),parent=self);return
        explorer=VariableExplorer(self,catalog=catalog,definitions=self.debug_definitions,
                                  label_provider=lambda key:self._variable_display(key,self.debug_definitions.get(key)),
                                  on_add=self._debug_add_keys,on_condition=self._debug_pick_condition,
                                  value_provider=lambda:getattr(self,'_debug_last_values',None))
        explorer.protocol('WM_DELETE_WINDOW',explorer.close)
        self._debug_explorer=explorer

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _debug_toggle_follow。
    def _debug_toggle_follow(self):
        """勾选跟随最新帧；取消勾选则把游标固定在当前帧复核数值。"""
        self._debug_set_follow(bool(self.debug_follow_var.get()))
        if self.debug_trace_path:self._refresh_debug_trace(False)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _debug_set_follow。
    def _debug_set_follow(self,value):
        self.debug_follow_latest=bool(value)
        try:self.debug_follow_var.set(bool(value))
        except tk.TclError:pass
        self.debug_follow_hint.set('跟随最新帧（取消勾选可固定游标复查某一帧）' if value
                                   else '游标已固定：数值停在当前帧；取消固定或点“跳到最新”才会继续跟随回放')

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _debug_condition_probe。
    def _debug_condition_probe(self,condition):
        """说明这个断点在当前记录里到底能不能命中，避免“设了没反应”无从判断。"""
        path=self.debug_trace_path
        if not path or not Path(path).is_file():
            return '；当前没有已加载的诊断记录：断点只在“执行ASC”实时回灌或加载记录后逐帧求值'
        if self.process is not None:return ''
        try:
            from control_channel import condition_matches
            seen=matched=0;first=None
            with self._debug_reader(path) as reader:
                for sample in reader.iter_samples(keys=[condition['key']]):
                    values=sample['values']
                    if values.get(condition['key']) is None:continue
                    seen+=1
                    if condition_matches(condition,values):
                        matched+=1
                        if first is None:first=sample['time_ms']
            if not seen:
                return '；已加载记录中该变量始终为空/不可读，断点不会命中：请核对下标、成员名与是否已采集该帧'
            if not matched:
                return f'；已加载记录中该变量有 {seen} 帧有值，但没有一帧满足此条件'
            return f'；已加载记录中最早在第 {first} ms 命中，共 {matched} 帧满足'
        except Exception as error:
            return '；记录暂停/扫描失败：'+str(error)

    # 来源比对定位到 _debug_open_source_debugger，项目维护署名为阙华庭（Quehuating）。
    def _debug_open_source_debugger(self):
        """在03变量/时间轴打开当前构建的只读源码断点窗口。"""
        window=getattr(self,'_source_debugger_window',None)
        if window is not None and window.window.winfo_exists():
            window.window.deiconify();window.window.lift();return
        from source_debugger_ui import SourceDebuggerWindow
        self._source_debugger_window=SourceDebuggerWindow(self)

    # 来源比对定位到 _debug_start_replay，项目维护署名为阙华庭（Quehuating）。
    def _debug_start_replay(self,source_debug=None):
        """从03页面启动ASC实时回灌，可选绑定当前GDB/MI源码断点配置。"""
        if self.process is not None:
            self.debug_status.set('交互回放已在运行；请使用当前调试窗口中的控制按钮')
            return
        if not self.files:
            self.debug_status.set('未选择ASC；请先添加日志')
            messagebox.showinfo('开始回放','请先在“回灌任务”页添加ASC文件。',parent=self)
            return
        if source_debug is not None and len(self.files)!=1:
            self.debug_status.set('源码调试每次处理一个ASC，请将任务列表缩减到单个文件')
            messagebox.showinfo('源码调试','请在回灌任务中仅保留一个ASC文件，再启动源码调试。',parent=self)
            return
        self.run_mode.set('debug')
        self._update_run_caption()
        self.history_playing=False
        self.debug_control_state='starting'
        self.debug_status.set('正在启动源码调试回灌' if source_debug is not None else '正在启动交互回放：将重新执行当前ASC')
        if source_debug is None:self._start('run')
        else:self._start('run',source_debug=source_debug)

    # 来源比对定位到 _source_debug_command，项目维护署名为阙华庭（Quehuating）。
    def _source_debug_command(self,command,**fields):
        """向源码调试控制器发送带递增序号的命令和参数。"""
        path=self.source_debug_control_path
        if self.process is None or not path or self.process.poll() is not None:
            return False
        try:
            self.source_debug_sequence+=1
            payload={'sequence':self.source_debug_sequence,'command':command};payload.update(fields);atomic_json(path,payload)
            return True
        except (OSError,ValueError,TypeError) as error:
            self.debug_status.set('源码调试控制命令未发送：'+str(error))
            return False

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _debug_stop_replay。
    def _debug_stop_replay(self):
        """优先请求GDB/MI调试目标在下一个帧边界安全停止。"""
        if self.process is not None and self.source_debug_control_path:
            if not self._source_debug_command('stop'):
                self.debug_status.set('源码调试停止命令未发送；可确认后终止本任务进程树')
                return False
            self.debug_status.set('已请求停止源码调试回灌；正在保存当前记录')
            return True
        if self.process is not None and self.debug_control_path and Path(self.debug_control_path).is_file():
            if not self._debug_control('stop'):
                self.debug_status.set('回放停止命令未发送；可确认后终止本任务进程树')
                return False
            self.debug_status.set('\u5df2\u8bf7\u6c42\u505c\u6b62\u56de\u653e\uff1b\u6b63\u5728\u4fdd\u5b58\u5f53\u524d\u8bca\u65ad\u8bb0\u5f55')
            return True
        if self.process is not None:
            return False
        self._history_command('stop')
        return True

    # 阙华庭（Quehuating）维护核对点，关联实现 _poll_debug_control。
    def _poll_debug_control(self):
        """Reflect live control state in the main progress/status area."""
        path=self.debug_control_path
        if not path or not Path(path).is_file() or self.process is None:
            return
        try:
            data=read_control_state(path)
        except (OSError,ValueError,UnicodeError):
            return
        state=str(data.get('state','unknown'))
        seq=data.get('last_seq');time_ms=data.get('last_time_ms')
        hit=data.get('condition_hit') if isinstance(data.get('condition_hit'),dict) else {}
        if state == 'condition_hit' and hit:
            seq=hit.get('seq',seq);time_ms=hit.get('time_ms',time_ms)
        frame_text=f'\u7b2c{int(seq)+1}\u5e27' if isinstance(seq,(int,float)) else '\u5e27\u6570\u672a\u77e5'
        time_text=f'{time_ms} ms' if time_ms is not None else '\u65f6\u95f4\u672a\u77e5'
        if state=='condition_hit':
            self.progress.stop()
            variable=hit.get('variable','');value=hit.get('value','')
            self.state.set(f'\u5df2\u547d\u4e2d\u6761\u4ef6\u65ad\u70b9\uff1a{frame_text} / {time_text} / {variable}={value}')
            self.detail.set('\u56de\u653e\u5df2\u6682\u505c\uff1b\u5f53\u524dNewLog\u4e3a\u65ad\u70b9\u524d\u7684\u4e34\u65f6\u7247\u6bb5\uff0c\u70b9\u51fb\u201c\u7ee7\u7eed\u201d\u624d\u4f1a\u5b8c\u6574\u8f93\u51fa')
        elif state in ('paused','stepping'):
            self.progress.stop()
            self.state.set(f'\u56de\u653e\u5df2\u6682\u505c\uff1a{frame_text} / {time_text}\uff1b\u53ef\u7ee7\u7eed\u6216\u5355\u6b65')
        elif state=='running':
            self.progress.start(10)
            self.state.set(f'\u4ea4\u4e92\u56de\u653e\u4e2d\uff1a\u5df2\u6267\u884c{frame_text} / {time_text}')
        elif state=='completed':
            self.progress.stop()
            self.state.set('\u4ea4\u4e92\u56de\u653e\u5b8c\u6210\uff1aNewLog\u548c\u8bca\u65ad\u8bb0\u5f55\u5df2\u5b8c\u6574\u751f\u6210')
        elif state=='stopped':
            self.progress.stop()
            self.state.set(f'\u56de\u653e\u5df2\u505c\u6b62\uff1a{frame_text} / {time_text}\uff1b\u5f53\u524d\u8bb0\u5f55\u4e3a\u90e8\u5206\u8f93\u51fa')
        self.debug_control_state=state
        self._update_breakpoint_status(data)
        self._poll_source_debug_status()

    # 阙华庭（Quehuating）维护核对点，关联实现 _poll_source_debug_status。
    def _poll_source_debug_status(self):
        """将GDB/MI源码停止位置和watchpoint值反映到03状态栏。"""
        path=self.source_debug_status_path
        if not path or not Path(path).is_file():return
        try:data=json.loads(Path(path).read_text(encoding='utf-8'))
        except (OSError,UnicodeError,ValueError):return
        stamp=data.get('updated_at')
        if stamp==self._source_debug_last_stamp:return
        self._source_debug_last_stamp=stamp
        state=str(data.get('state','unknown'));location=data.get('location') or {}
        source=location.get('source');line=location.get('line');function=location.get('function')
        where=f'{function or ""} · {source or ""}:{line or "—"}' if source else ''
        if state in ('breakpoint_hit','watchpoint_hit','paused','stepping','replay_paused'):
            self.progress.stop();self.state.set(f'源码调试暂停：{where or data.get("message",state)}')
        elif state in ('running','pausing'):
            self.progress.start(10);self.state.set(data.get('message','源码调试运行中'))
        elif state=='stopping':
            self.state.set(data.get('message','正在安全停止源码调试回灌'))
        elif state=='completed':
            self.progress.stop();self.state.set('源码调试回灌完成：trace与输出已关闭')
        elif state=='stopped':
            self.progress.stop();self.state.set('源码调试回灌已停止：当前结果为部分输出')
        elif state=='failed':
            self.progress.stop();self.state.set('源码调试失败：'+str(data.get('error','查看worker.log')))
        change=data.get('value_change')
        if isinstance(change,dict):
            self.detail.set(f'全局watchpoint {change.get("old")} → {change.get("new")} · {where}')

    # 阙华庭（Quehuating）维护核对点，关联实现 _debug_control。
    def _debug_control(self,command,condition_marker=_NO_CONDITION_UPDATE):
        """向活动回灌发送控制命令；源码调试时委托唯一控制器仲裁写入。"""
        path=self.debug_control_path
        if not path or self.process is None:
            self.debug_status.set('当前没有正在运行的可控回放；请点击开始回放重新执行ASC')
            self._update_breakpoint_status({'state':'idle','condition':None})
            return False
        options={}
        if condition_marker is not _NO_CONDITION_UPDATE:options['condition']=condition_marker
        if command in ('run','continue','continue_ignore','run_all','step'):
            self._debug_set_follow(True)
        if self.source_debug_control_path:
            request={'replay_command':command,'options':options}
            if not self._source_debug_command('replay_control',**request):return False
        else:
            try:send_control_command(path,command,**options)
            except (OSError,ValueError,RuntimeError) as error:
                self.debug_status.set('控制命令未发送：'+str(error));return False
        self.debug_status.set('命令已发送，等待引擎确认：'+command)
        return True

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _debug_command。
    def _debug_command(self,command):
        if self.process is None:self._history_command(command)
        else:self._debug_control(command)

    # 阙华庭（Quehuating）维护核对点，关联实现 _debug_set_condition。
    def _debug_set_condition(self):
        condition=self._current_condition(show_error=True)
        if not condition:return
        self.debug_condition.set(condition['text'])
        if self.debug_trace_path:self._studio_cursor(self.debug_cursor_ms)
        active=self.process is not None and self.debug_control_path is not None
        if active:self._debug_control('configure',condition)
        state=self.debug_control_state or 'idle'
        self._update_breakpoint_status({'state':state,'condition':condition})
        suffix='下一调度边界生效' if active else '点击“播放记录”读取历史，或“执行ASC”重新计算'
        self.debug_status.set('条件已设置：'+self._variable_display(condition['key'])+' '+condition['op']+' '+str(condition['value'])+'；'+suffix+self._debug_condition_probe(condition))

    # 来源比对定位到 _debug_clear_condition，项目维护署名为阙华庭（Quehuating）。
    def _debug_clear_condition(self):
        self.debug_condition.set('');self.debug_condition_key.set('');self.debug_condition_value.set('');self.debug_condition_op.set('>')
        if self.process is not None:self._debug_control('configure',None)
        self.history_hit=False;self.history_ignore_until_false=False
        self.debug_cursor_condition.set('游标条件：未设置')
        self._update_breakpoint_status({'state':self.debug_control_state,'condition':None})
        self.debug_status.set('条件断点已清空；保持当前运行/暂停状态')

    # 阙华庭（Quehuating）维护核对点，关联实现 _speed_value。
    def _speed_value(self):
        value=self.debug_speed.get().strip().lower()
        if value in ('极速','max','0'):return 0.0
        try:return max(0.0,float(value.rstrip('x')))
        except ValueError:return 1.0

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _debug_set_speed。
    def _debug_set_speed(self):
        """应用回放倍率；源码调试期间由唯一控制器转发到回灌通道。"""
        speed=self._speed_value();path=self.debug_control_path
        if path and self.process is not None:
            if self.source_debug_control_path:
                sent=self._source_debug_command('replay_control',replay_command=None,
                                                options={'playback_speed':speed})
                if not sent:return
            else:
                try:send_control_command(path,playback_speed=speed)
                except (OSError,ValueError,RuntimeError) as error:
                    self.debug_status.set('倍率未应用：'+str(error));return
        self.debug_status.set('回放倍率：'+('极速' if speed==0 else str(speed)+'x'))

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _debug_update_curves。
    def _debug_update_curves(self):
        keys=[]
        for variable in self._debug_curve_vars():
            key=self._key_from_display(variable.get())
            if key and self.debug_definitions[key].kind=='text':
                messagebox.showwarning('更新曲线','结构体/数组容器不可绘制数值曲线，请选择成员：'+key,parent=self);return
            if key and key not in keys:keys.append(key)
        if not keys:
            messagebox.showwarning('\u66f4\u65b0\u66f2\u7ebf', '\u8bf7\u81f3\u5c11\u9009\u62e91\u67644\u4e2a\u6709\u6548\u53d8\u91cf\uff0c\u518d\u70b9\u51fb\u66f4\u65b0\u66f2\u7ebf\u3002', parent=self);return
        self.debug_curve_keys=keys;self.debug_watch_explicit_empty=False
        for key in keys:
            if key not in self.debug_watch_keys:self.debug_watch_keys.append(key)
        self._debug_sync_watch_list();self._refresh_debug_trace(False);self.debug_status.set('\u66f2\u7ebf\u5df2\u66f4\u65b0\uff1a'+str(len(keys))+' \u6761')

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _update_breakpoint_status。
    def _update_breakpoint_status(self,data=None):
        if data is None and self.debug_control_path:
            try:data=read_control_state(self.debug_control_path)
            except (OSError,ValueError):data={}
        data=data or {};condition=parse_condition(data.get('condition'));state=str(data.get('state','idle'));hit=data.get('condition_hit')
        if not condition:
            color=MUTED;text='未设置条件断点' if state not in ('paused','stepping') else '未设置断点；当前为手动暂停/单步'
        elif state=='condition_hit' and isinstance(hit,dict):
            color=DANGER;text=f"断点已触发 · 第{hit.get('seq','-')}帧 / {hit.get('time_ms','-')}ms · {hit.get('variable','')}={hit.get('value','')}"
        elif state=='running':
            color=SUCCESS;text='条件已启用，回放运行中，等待触发'
        elif state in ('paused','stepping'):
            color=WARNING;text='条件已设置，但当前为手动暂停/单步状态'
        elif state=='completed':
            color=SUCCESS;text='回放完成；本次未在运行态命中条件断点'
        else:
            color=MUTED;text='条件已设置；状态：'+state
        self.debug_breakpoint_state.set(text)
        if self.debug_breakpoint_led is not None:self.debug_breakpoint_led.configure(fg=color)

    # 阙华庭（Quehuating）维护核对点，关联实现 _debug_compare。
    def _debug_compare(self):
        """选择两份只读记录后后台计算差分，避免大量原生变量比较阻塞Tk主线程。"""
        if getattr(self,'_debug_diff_running',False):
            self.state.set('差分仍在计算，请等待当前比较完成');return
        baseline=filedialog.askopenfilename(parent=self,title='选择基线诊断记录',initialdir=self.output.get() or None,filetypes=[('交互诊断记录','*.sqlite3')])
        if not baseline:return
        candidate=filedialog.askopenfilename(parent=self,title='选择候选诊断记录',initialdir=self.output.get() or None,filetypes=[('交互诊断记录','*.sqlite3')])
        if not candidate:return
        try:
            from engineering_paths import check_export_path
            stamp=dt.datetime.now().strftime('%Y%m%d_%H%M%S_%f')
            out=check_export_path(Path(self.output.get()).expanduser().resolve()/'comparisons'/('diff_'+stamp),self.repo.get())
        except Exception as error:
            messagebox.showerror('差分失败',str(error),parent=self);return
        import queue,threading
        results=queue.SimpleQueue()
        # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 compare。
        def compare():
            """工作线程只读SQLite并写新报告；通过队列交回结果，不访问Tk对象。"""
            try:
                from diagnostic_diff import compare_traces
                results.put((compare_traces(baseline,candidate,out,max_rows=100000),None))
            except Exception as error:results.put((None,str(error)))
        self._debug_diff_running=True;self.state.set('正在后台生成差分，变量和时间轴可继续操作…')
        threading.Thread(target=compare,daemon=True,name='studio-trace-diff').start()
        self.after(100,lambda:self._debug_poll_compare(results,out))

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _debug_poll_compare。
    def _debug_poll_compare(self,results,out):
        """在Tk线程轮询差分结果；完成时登记报告，失败保留具体原因。"""
        import queue
        try:summary,error=results.get_nowait()
        except queue.Empty:
            self.after(100,lambda:self._debug_poll_compare(results,out));return
        self._debug_diff_running=False
        if error:
            self.state.set('差分失败');messagebox.showerror('差分失败',error,parent=self);return
        self.last_diff=out
        self.state.set(f"差分完成 · {summary['different_variable_count']}个变量 / {summary['different_cell_count']}个差异单元格")
        self.detail.set(str(out/'diff_summary.xlsx'))
        messagebox.showinfo('差分完成','已生成：'+str(out/'diff_summary.xlsx'),parent=self)

    # 来源比对定位到 _debug_next_event，项目维护署名为阙华庭（Quehuating）。
    def _debug_next_event(self):
        """定位下一个已记录事件并取消跟随；没有事件时显示原因。"""
        if not self.debug_event_times:self.debug_status.set('当前诊断记录没有事件标记');return
        candidates=[item for item in self.debug_event_times if item>self.debug_cursor_ms];target=(candidates[0] if candidates else self.debug_event_times[0]);self._debug_seek(target)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _find_trace。
    def _find_trace(self,value):
        if not value:return None
        path=Path(value)
        if path.is_file() and path.suffix.lower()=='.sqlite3':return path
        if path.is_dir():
            direct=path/TRACE_FILENAME
            if direct.is_file():return direct
            candidates=sorted(path.rglob(TRACE_FILENAME),key=lambda item:item.stat().st_mtime,reverse=True)
            if candidates:return candidates[0]
        return None

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _attach_debug_trace。
    def _attach_debug_trace(self,value,select=False):
        """载入有效轨迹并重置游标视图；保留任务结果根目录，避免丢失批次产物。"""
        path=self._find_trace(value)
        if path is None:return False
        try:
            with self._debug_reader(path) as reader:reader.bounds()
        except Exception as error:
            self.debug_status.set('记录尚未就绪或格式无效：'+str(error));return False
        record_changed=path!=self.debug_trace_path
        if path!=self.debug_trace_path:
            self.history_playing=False;self.history_hit=False;self.debug_plot_cache=None
            self.debug_view_first_ms=None;self.debug_view_last_ms=None;self.debug_measure_a_ms=None;self.debug_measure_b_ms=None;self.debug_measure_phase='A';self.debug_hover_ms=None;self.debug_live_bounds=None
            self._debug_measure_cache=None;self._debug_measure_marks=None;self._debug_present_key=None;self.debug_bounds=None
        self.debug_trace_path=path;self.debug_control_path=self.debug_control_path if self.debug_control_path and Path(self.debug_control_path).is_file() else None;self._debug_set_follow(True);self.debug_cursor_ms=0;self._debug_last_values=None;self._refresh_debug_trace(False)
        if self.process is None and (record_changed or self.printf_root is None):self._printf_attach_record(path)
        if select and self.debug_notebook is not None and self.debug_page is not None:self.debug_notebook.select(self.debug_page)
        return True

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _debug_load_trace。
    def _debug_load_trace(self):
        """空闲时从文件对话框加载历史记录，将结果入口定位到对应案例目录。"""
        value=filedialog.askopenfilename(parent=self,title='加载交互诊断记录',filetypes=[('交互诊断记录','*.sqlite3')],initialdir=str(self.output.get() or ''))
        if not value:return
        if self.process is not None:
            messagebox.showinfo('回放正在运行','请先停止当前回放，再加载其他历史记录，避免断开当前控制。',parent=self);return
        self.debug_control_path=None
        if self._attach_debug_trace(value,select=True):self.last_output=Path(value).parent

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _debug_open。
    def _debug_open(self):
        path=self.debug_trace_path or (self.last_output/TRACE_FILENAME if self.last_output else None)
        if path and Path(path).is_file():os.startfile(str(path))
        else:messagebox.showinfo('尚无诊断记录','请先在“交互调试”模式运行ASC。',parent=self)

    # 来源比对定位到 _refresh_debug_trace，项目维护署名为阙华庭（Quehuating）。
    def _refresh_debug_trace(self,live=True):
        """读取正在写入或已完成的SQLite trace；读不到时保留已有界面，不伪装成空记录。"""
        path=self.debug_trace_path or (self.last_output/TRACE_FILENAME if self.last_output else None)
        if not path or not Path(path).is_file():return
        try:
            with self._debug_reader(path) as reader:
                bounds=reader.bounds();metadata=reader.metadata();status=metadata.get('status','unknown');events=reader.events(limit=10000);self.debug_event_times=sorted({int(item['time_ms']) for item in events});last_ms=bounds['last_ms'] if bounds['last_ms'] is not None else 0;self.debug_status.set(f"{status} \u00b7 \u5df2\u8bb0\u5f55 {bounds['frames']} \u5e27 \u00b7 \u6700\u65b0 {last_ms} ms \u00b7 {len(reader.variables)} \u4e2a\u53d8\u91cf \u00b7 \u4e8b\u4ef6 {len(events)}")
                max_ms=max(1,last_ms);self.debug_refreshing=True;self.debug_scale.configure(to=max_ms);cursor=last_ms if self.debug_follow_latest or self.debug_cursor_ms>max_ms else self.debug_cursor_ms;self.debug_cursor_ms=cursor;self.debug_scale.configure(from_=bounds['first_ms'] or 0);self.debug_scale.set(cursor);self.debug_refreshing=False
                sample=reader.at(cursor);self.debug_time.set(self._debug_time_caption(cursor,sample));self.debug_exact_ms.set(str(cursor));self._debug_record_catalog(reader);definitions=self.debug_definitions
                curve_defaults=(TRACE_VIEW_KEYS[5],TRACE_VIEW_KEYS[6],TRACE_VIEW_KEYS[7],TRACE_VIEW_KEYS[0])
                for variable,fallback in zip(self._debug_curve_vars(),curve_defaults):
                    key=self._key_from_display(variable.get()) or (fallback if fallback in definitions else '')
                    variable.set(self._variable_display(key,definitions.get(key)) if key else '')
                self.debug_watch_keys=[key for key in self.debug_watch_keys if key in definitions or key in self.debug_definitions]
                if not self.debug_watch_keys and not self.debug_watch_explicit_empty:self.debug_watch_keys=self._default_watch_keys(definitions)
                self.debug_curve_keys=[key for key in self.debug_curve_keys if key in definitions or key in self.debug_definitions]
                if not self.debug_curve_keys and not self.debug_watch_explicit_empty:self.debug_curve_keys=self._default_curve_keys(definitions)
                self._debug_sync_watch_list();self._debug_present_key=None;self._render_debug_rows(sample,definitions);self._render_debug_curves(reader,bounds,definitions);self._update_breakpoint_status()
        except Exception as error:
            self.debug_refreshing=False;self.debug_status.set(('诊断记录正在写入，等待刷新：' if live else '诊断记录读取失败：')+str(error));self._update_breakpoint_status()

    # 来源比对定位到 _debug_merged_definitions，项目维护署名为阙华庭（Quehuating）。
    def _debug_merged_definitions(self,definitions=None):
        """Selectors, watch tree, curves and breakpoints share the active schema."""
        return self.debug_definitions

    # 来源比对定位到 _render_debug_rows，项目维护署名为阙华庭（Quehuating）。
    def _render_debug_rows(self,sample,definitions):
        definitions=self._debug_merged_definitions(definitions)
        condition=self._current_condition(False)
        values=sample.get('values',{}) if sample else {};self._debug_last_values=values
        from wave_inputs import display_status
        wave_text,wave_ok=display_status(values);self.debug_wave_status.set(wave_text)
        self.debug_wave_label.configure(fg='#187549' if wave_ok else '#9A5A00')
        if not condition:self.debug_cursor_condition.set('游标条件：未设置')
        elif values.get(condition['key']) is None:self.debug_cursor_condition.set('游标条件：缺失值')
        else:
            from control_channel import condition_matches
            self.debug_cursor_condition.set('游标条件：'+('满足' if condition_matches(condition,values) else '不满足'))
        if self.debug_tree is None:return
        values=sample['values'] if sample else {};keys=[]
        for selected in tuple(self.debug_watch_keys)+tuple(self.debug_curve_keys):
            if selected in definitions and selected not in keys:keys.append(selected)
        # Stable IDs preserve selection while live polling updates values.
        for old in self.debug_tree.get_children():
            if old not in keys:self._debug_drop_tree_node(old)
        for index,key in enumerate(keys):
            definition=definitions[key];created=not self.debug_tree.exists(key)
            if created:
                self.debug_tree.insert('',index,iid=key,text=self._variable_display(key,definition),values=(),tags=(),
                                       open=definition.kind=='text')
                self._debug_node_keys[key]=key
            self.debug_tree.move(key,'',index)
            self.debug_tree.item(key,values=self._debug_tree_row(key,definition,values,None),tags=(self._debug_tree_tag(key,definition,values),))
            # Arrays and structs open themselves: one add shows the whole member column.
            if definition.kind=='text' and not self._debug_expanded.get(key):
                self._debug_fill_children(key,key,definitions,values,1)
        self._debug_refresh_tree_values(definitions,values)

    # ---------- 变量表树形展开 ----------
    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _debug_children_index。
    def _debug_children_index(self):
        """一次建立 父->子 索引，避免每次展开都扫描全部目录条目。"""
        catalog=self._debug_native_catalog()
        if catalog is None:return {}
        stamp=(id(catalog),len(catalog.entries))
        if self._debug_child_stamp==stamp and self._debug_child_index is not None:return self._debug_child_index
        index={}
        for candidate in catalog.entries:
            parent=_tree_parent_key(candidate)
            if parent:index.setdefault(parent,[]).append(candidate)
        self._debug_child_index=index;self._debug_child_stamp=stamp
        return index

    # 阙华庭（Quehuating）维护核对点，关联实现 _debug_child_keys。
    def _debug_child_keys(self,key):
        """直接子成员：数组元素或结构体成员，保持目录原有顺序。"""
        return self._debug_children_index().get(key,[])

    # 阙华庭（Quehuating）维护核对点，关联实现 _debug_child_label。
    def _debug_child_label(self,key,parent_key):
        """子节点只显示相对名（[0] / 成员名），避免整列重复长前缀。"""
        tail=key[len(parent_key):] if parent_key and key.startswith(parent_key) else key
        return tail.lstrip('.') or key

    # 来源比对定位到 _debug_tree_row，项目维护署名为阙华庭（Quehuating）。
    def _debug_tree_row(self,key,definition,values,parent_key=None):
        value=values.get(key) if hasattr(values,'get') else None
        display='—' if value is None else ('有效' if definition.kind=='flag' and bool(value) else '无效' if definition.kind=='flag' else f'{value:g}' if isinstance(value,float) else str(value))
        if hasattr(values,'display'):
            native_display=values.display(key)
            if native_display is not None:display=native_display
        unrecorded=bool(self.debug_trace_path) and key not in self._debug_trace_definitions
        if unrecorded:display='未采集（当前记录）'
        note='当前构建有定义，但当前记录未采集' if unrecorded else (values.status(key) if hasattr(values,'status') else '')
        label=self._variable_display(key,definition) if parent_key is None else self._debug_child_label(key,parent_key)
        return (label,display,definition.unit,definition.kind,
                definition.origin+('；'+note if note else '')+('；'+definition.note if definition.note else '')+('；未映射' if not definition.available else ''))

    # 来源比对定位到 _debug_tree_tag，项目维护署名为阙华庭（Quehuating）。
    def _debug_tree_tag(self,key,definition,values):
        value=values.get(key) if hasattr(values,'get') else None
        return 'missing' if value is None else 'on' if definition.kind=='flag' and bool(value) else 'off' if definition.kind=='flag' else ''

    # 来源比对定位到 _debug_fill_children，项目维护署名为阙华庭（Quehuating）。
    def _debug_fill_children(self,iid,key,definitions,values,depth):
        """展开一层成员；再下一层点击时继续展开，支持逐级 drill-down。"""
        for child_iid in tuple(self.debug_tree.get_children(iid)):
            if child_iid.endswith('#dummy'):self.debug_tree.delete(child_iid)
        children=self._debug_child_keys(key)
        self._debug_expanded[iid]=True
        if not children:return 0
        if depth>=MAX_DEBUG_TREE_DEPTH:
            self.debug_tree.insert(iid,'end',iid=iid+'::deep',text='层级过深，请用“结构浏览”继续查看',values=('','','',''),tags=('missing',))
            return 0
        shown=children[:MAX_DEBUG_TREE_CHILDREN]
        for child in shown:
            child_iid=iid+'::'+child;definition=definitions.get(child)
            if definition is None:continue
            self._debug_node_keys[child_iid]=child
            if self.debug_tree.exists(child_iid):
                self.debug_tree.move(child_iid,iid,'end');continue
            self.debug_tree.insert(iid,'end',iid=child_iid,text=self._debug_child_label(child,key),
                                   values=self._debug_tree_row(child,definition,values,key),
                                   tags=(self._debug_tree_tag(child,definition,values),))
            if self._debug_child_keys(child):
                self.debug_tree.insert(child_iid,'end',iid=child_iid+'#dummy',text='…',values=('','','',''))
        if len(children)>len(shown):
            self.debug_tree.insert(iid,'end',iid=iid+'::more',
                                   text=f'…还有 {len(children)-len(shown)} 个成员未列出，可用“结构浏览”批量加入',
                                   values=('','','',''),tags=('missing',))
        return len(shown)

    # 来源比对定位到 _debug_tree_opened，项目维护署名为阙华庭（Quehuating）。
    def _debug_tree_opened(self,event=None):
        """展开箭头：按需加载该层成员，懒加载避免一次铺开上万个节点。"""
        definitions=self._debug_merged_definitions();values=getattr(self,'_debug_last_values',None) or {}
        # Tk sends TreeviewOpen before changing the focused item's open flag.
        # Only the event target needs loading; unrelated branches stay lazy.
        if event is not None:
            candidates=[self.debug_tree.focus()]
        else:
            candidates=[iid for iid in self._debug_node_keys
                        if self.debug_tree.exists(iid) and self.debug_tree.item(iid,'open')]
        for iid in candidates:
            if iid not in self._debug_node_keys or not self.debug_tree.exists(iid):continue
            if self._debug_expanded.get(iid):continue
            depth=1;parent=self.debug_tree.parent(iid)
            while parent:
                depth+=1;parent=self.debug_tree.parent(parent)
            self._debug_fill_children(iid,self._debug_node_keys[iid],definitions,values,depth)
        self._debug_refresh_tree_values(definitions,values)

    # 来源比对定位到 _debug_refresh_tree_values，项目维护署名为阙华庭（Quehuating）。
    def _debug_refresh_tree_values(self,definitions,values):
        """只刷新已经展开出来的节点，未展开的容器不额外开销。"""
        for iid,key in list(self._debug_node_keys.items()):
            if '::' not in iid:continue
            definition=definitions.get(key)
            if definition is None:continue
            try:
                if not self.debug_tree.exists(iid):
                    self._debug_node_keys.pop(iid,None);self._debug_expanded.pop(iid,None);continue
            except tk.TclError:continue
            parent=self.debug_tree.parent(iid)
            self.debug_tree.item(iid,values=self._debug_tree_row(key,definition,values,self._debug_node_keys.get(parent)),
                                 tags=(self._debug_tree_tag(key,definition,values),))

    # 来源比对定位到 _debug_drop_tree_node，项目维护署名为阙华庭（Quehuating）。
    def _debug_drop_tree_node(self,iid):
        for child in tuple(self.debug_tree.get_children(iid)):self._debug_drop_tree_node(child)
        self._debug_node_keys.pop(iid,None);self._debug_expanded.pop(iid,None)
        try:self.debug_tree.delete(iid)
        except tk.TclError:pass

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _debug_tree_key。
    def _debug_tree_key(self,iid):return self._debug_node_keys.get(iid,iid)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _debug_tree_top。
    def _debug_tree_top(self,iid):
        while True:
            parent=self.debug_tree.parent(iid)
            if not parent:return iid
            iid=parent

    # 来源比对定位到 _debug_tree_activate，项目维护署名为阙华庭（Quehuating）。
    def _debug_tree_activate(self,event=None):
        """双击：容器切换展开，数值成员直接显示到四曲线。"""
        iid=self.debug_tree.focus()
        if not iid:return
        key=self._debug_tree_key(iid);definition=self.debug_definitions.get(key)
        if definition is None:return
        if definition.kind=='text':
            opened=not self.debug_tree.item(iid,'open')
            self.debug_tree.item(iid,open=opened)
            if opened:self._debug_tree_opened()
            return 'break'
        self._debug_add_curve_key(key)
        return 'break'

    # 阙华庭（Quehuating）维护核对点，关联实现 _debug_tree_menu。
    def _debug_tree_menu(self,event):
        """按选中变量显示复制、绘图、断点与移除操作；仅在Tk主线程响应菜单。"""
        iid=self.debug_tree.identify_row(event.y)
        if not iid:return
        self.debug_tree.selection_set(iid);self.debug_tree.focus(iid)
        key=self._debug_tree_key(iid);definition=self.debug_definitions.get(key)
        menu=tk.Menu(self,tearoff=0)
        menu.add_command(label='复制变量名',command=lambda:self._debug_copy_key(key))
        if definition is not None and definition.kind!='text':
            menu.add_command(label='显示到四曲线',command=lambda:self._debug_add_curve_key(key))
            menu.add_command(label='设为断点变量',command=lambda:self._debug_pick_condition(key))
        else:
            menu.add_command(label='展开 / 折叠这一层',command=lambda:self._debug_tree_activate())
        menu.add_command(label='移除该监视变量',command=self._debug_remove_variable)
        try:menu.tk_popup(event.x_root,event.y_root)
        finally:menu.grab_release()

    # 阙华庭（Quehuating）维护核对点，关联实现 _debug_copy_key。
    def _debug_copy_key(self,key):
        self.clipboard_clear();self.clipboard_append(key)
        self.debug_status.set('已复制变量名：'+key)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _debug_add_curve_key。
    def _debug_add_curve_key(self,key):
        """把数值成员直接显示到四曲线；优先补空位，四条已满时替换第四条。"""
        definition=self.debug_definitions.get(key)
        if definition is None or definition.kind=='text':return
        keys=list(dict.fromkeys(self.debug_curve_keys))[:4]
        if key in keys:slot=keys.index(key)
        else:
            slot=min(len(keys),3)
            if slot<len(keys):keys[slot]=key
            else:keys.append(key)
        for index,variable in enumerate(self._debug_curve_vars()):
            variable.set(self._variable_display(keys[index]) if index<len(keys) else '')
        self._debug_update_curves()
        self.debug_status.set(f'曲线{slot+1}已显示：'+self._variable_display(key,definition))
    # 来源比对定位到 _kpi_options，项目维护署名为阙华庭（Quehuating）。
    def _kpi_options(self):
        """返回本次配置/身份与覆盖声明；覆盖确认不持久化，避免下次自动假定测试完整。"""
        return {'kpi_config':self.kpi_config.get(),'kpi_system':self.kpi_system.get(),'kpi_road':self.kpi_road.get(),'kpi_obstacle':self.kpi_obstacle.get().strip(),'kpi_coverage':self.kpi_coverage.get(),'kpi_source':self.kpi_source.get()}
    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _kpi_layout。
    def _kpi_layout(self,page):
        """创建可选KPI与实车ASC统计页；不执行算法或修改正式源码。"""
        ttk.Label(page,text='最终PDC · 障碍物KPI统计',font=('Microsoft YaHei UI',16,'bold')).pack(anchor='w')
        modes=ttk.Frame(page);modes.pack(fill='x',pady=10)
        ttk.Label(modes,text='统计方式').pack(side='left',padx=(0,12))
        ttk.Radiobutton(modes,text='仿真后统计KPI',variable=self.kpi_mode,value='simulation',command=self._kpi_mode_changed).pack(side='left',padx=8)
        ttk.Radiobutton(modes,text='直接统计Log（不仿真）',variable=self.kpi_mode,value='direct',command=self._kpi_mode_changed).pack(side='left',padx=8)
        ttk.Checkbutton(page,text='仿真 / 交互调试时附加KPI汇总',variable=self.export_vars['kpi'],command=lambda:self.export_preset.set('自定义')).pack(anchor='w',pady=(0,10))
        config=ttk.Frame(page);config.pack(fill='x');ttk.Label(config,text='KPI配置').pack(side='left');ttk.Entry(config,textvariable=self.kpi_config).pack(side='left',fill='x',expand=True,padx=10)
        ttk.Button(config,text='选择配置',command=self._choose_kpi).pack(side='left');ttk.Button(config,text='校验配置',command=self._validate_kpi).pack(side='left',padx=8);ttk.Button(config,text='编辑配置',command=lambda:os.startfile(self.kpi_config.get())).pack(side='left')
        options=ttk.Frame(page);options.pack(fill='x',pady=10)
        for label,var,values in [('系统',self.kpi_system,['自动','前','后','前后']),('路面',self.kpi_road,['自动','ALL','柏油路','环氧路','水泥路']),('已有ASC来源',self.kpi_source,['实车录制','已有仿真ASC','未知来源ASC'])]:
            ttk.Label(options,text=label).pack(side='left',padx=(0,6));ttk.Combobox(options,textvariable=var,values=values,state='readonly',width=13).pack(side='left',padx=(0,16))
        obstacle=ttk.Frame(page);obstacle.pack(fill='x');ttk.Label(obstacle,text='障碍物名称覆盖（同类批次可填写，空=按完整源路径识别）').pack(side='left');ttk.Entry(obstacle,textvariable=self.kpi_obstacle,width=34).pack(side='left',padx=10)
        ttk.Checkbutton(page,text='高障碍物无报警时，确认已覆盖KPI测试区间以判定应报未报（禁报无报警直接符合）',variable=self.kpi_coverage).pack(anchor='w',pady=12)
        actions=ttk.Frame(page);actions.pack(fill='x');self.kpi_start_button=ttk.Button(actions,textvariable=self.kpi_button_text,style='Primary.TButton',command=self._start_kpi);self.kpi_start_button.pack(side='left')
        ttk.Button(actions,text='打开KPI Excel',command=self._open_kpi).pack(side='left',padx=10);ttk.Label(actions,text='结论筛选').pack(side='left',padx=10);combo=ttk.Combobox(actions,textvariable=self.kpi_filter,values=['全部','符合KPI','不符合KPI','数据不足','配置待确认'],state='readonly',width=15);combo.pack(side='left');combo.bind('<<ComboboxSelected>>',lambda _:self._render_kpi())
        ttk.Label(actions,text='显示').pack(side='left',padx=(15,5));view=ttk.Combobox(actions,textvariable=self.kpi_view,values=['障碍物汇总','逐Log明细'],state='readonly',width=13);view.pack(side='left');view.bind('<<ComboboxSelected>>',lambda _:self._render_kpi())
        ttk.Label(page,textvariable=self.kpi_status,foreground='#245477',wraplength=1040).pack(anchor='w',pady=12)
        table=ttk.Frame(page);table.pack(fill='both',expand=True);table.columnconfigure(0,weight=1);table.rowconfigure(0,weight=1)
        self.kpi_tree=ttk.Treeview(table,columns=('obstacle','system','rule','range','verdict','direction','source'),show='headings')
        for key,label,width in [('obstacle','障碍物',140),('system','系统',55),('rule','KPI要求',180),('range','最终报警范围',175),('verdict','结论',105),('direction','输出方位',200),('source','Log数量 / 来源',230)]:self.kpi_tree.heading(key,text=label);self.kpi_tree.column(key,width=width,minwidth=50)
        for tag,color in [('符合KPI','#E2F1E6'),('不符合KPI','#FCE4E1'),('数据不足','#FFF3D2'),('配置待确认','#FFE8CE')]:self.kpi_tree.tag_configure(tag,background=color)
        self.kpi_tree.grid(row=0,column=0,sticky='nsew');scroll=ttk.Scrollbar(table,orient='vertical',command=self.kpi_tree.yview);scroll.grid(row=0,column=1,sticky='ns');horizontal=ttk.Scrollbar(table,orient='horizontal',command=self.kpi_tree.xview);horizontal.grid(row=1,column=0,sticky='ew');self.kpi_tree.configure(yscrollcommand=scroll.set,xscrollcommand=horizontal.set)
        self.kpi_tree.bind('<<TreeviewSelect>>',self._kpi_reason)
        ttk.Label(page,text='红区≤30cm；黄区30<d≤70；绿区70<d≤150。只用最终PDC距离，511无效；算法16分区不计入KPI。\n禁报无报警按抑制报警判符合；缺少数据/配置冲突另行提示；每批一份Excel，含障碍物汇总、逐Log明细、方位、连续段与原始来源。',foreground='#66778B').pack(anchor='w',pady=12)
    # 阙华庭（Quehuating）维护核对点，关联实现 _choose_kpi。
    def _choose_kpi(self):
        """选择UTF-8 ini/txt配置；取消保持原值，不复制或覆盖用户文件。"""
        value=filedialog.askopenfilename(parent=self,filetypes=[('KPI配置','*.ini *.txt'),('全部文件','*.*')])
        if value:self.kpi_config.set(value)
    # 阙华庭（Quehuating）维护核对点，关联实现 _validate_kpi。
    def _validate_kpi(self):
        """只读校验，显示重复/别名高低冲突行；不擅自修正用户阈值。"""
        try:
            from pdc_kpi import load_config
            config=load_config(self.kpi_config.get());self.kpi_status.set(f"规则{len(config['rules'])}条；提示{len(config['warnings'])}项。"+ '；'.join(f"第{w['line']}行 {w['obstacle']}：{w['description']}" for w in config['warnings'])[:1500])
        except Exception as error:messagebox.showerror('KPI配置错误',str(error),parent=self)
    # 来源比对定位到 _load_kpi，项目维护署名为阙华庭（Quehuating）。
    def _load_kpi(self,directory):
        """读取本次完成的KPI摘要供GUI查看；部分产物/失败任务不显示为通过。"""
        path=Path(directory)/'batch_kpi_summary.json'
        if not path.is_file():return
        try:
            data=json.loads(path.read_text(encoding='utf-8'));self.kpi_rows=[r for v in data['results'] for r in v['rows']];self._render_kpi();mode='直接Log统计（未仿真）' if data.get('analysis_mode')=='direct_log' else '仿真输出统计';self.kpi_status.set(f'{mode}；本批{len(data["results"])}份Log，{len(self.kpi_rows)}条系统明细；统一一份KPI Excel。')
        except (OSError,ValueError,KeyError) as error:self.kpi_status.set('KPI摘要读取失败：'+str(error))
    # 来源比对定位到 _render_kpi，项目维护署名为阙华庭（Quehuating）。
    def _render_kpi(self):
        """按当前结论筛选内存结果，仅更新Treeview，不重跑算法或文件解析。"""
        self.kpi_tree.delete(*self.kpi_tree.get_children())
        if self.kpi_view.get()=='障碍物汇总':
            from pdc_kpi import summarize_rows
            self.kpi_display_rows=[{**r,'最终报警输出范围':r['各Log最终报警范围'],'结论':r['汇总结论'],'原Log完整路径':str(r['Log数量'])+'份Log','原因':f"符合{r['符合数量']}，不符合{r['不符合数量']}，数据不足{r['数据不足数量']}，待确认{r['配置待确认数量']}；不符合Log：{r['不符合Log']}"} for r in summarize_rows(self.kpi_rows)]
        else:self.kpi_display_rows=self.kpi_rows
        for index,row in enumerate(self.kpi_display_rows):
            if self.kpi_filter.get() not in ('全部',row['结论']):continue
            self.kpi_tree.insert('','end',iid=str(index),values=[row[k] for k in ['障碍物','系统','KPI要求','最终报警输出范围','结论','输出方位','原Log完整路径']],tags=(row['结论'],))
    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _kpi_reason。
    def _kpi_reason(self,event=None):
        """选中KPI行时显示判定原因和原Log来源；不以图形颜色掩盖数据不足。"""
        selected=self.kpi_tree.selection()
        if selected:
            row=self.kpi_display_rows[int(selected[0])];self.kpi_status.set(row['原因']+' | '+row['原Log完整路径'])
    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _open_kpi。
    def _open_kpi(self):
        """打开本次已有KPI汇总，不存在时给出提示；不自动共享。"""
        path=Path(self.last_output or self.output.get())/'批次PDC_KPI汇总.xlsx'
        if path.is_file():os.startfile(str(path))
        else:messagebox.showinfo('没有KPI结果','添加ASC后，在障碍物KPI页选择统计方式并开始。',parent=self)
    # 来源比对定位到 _folder，项目维护署名为阙华庭（Quehuating）。
    def _folder(self,variable):
        """选择目录；取消不修改配置，选择后更新指定路径变量。"""
        value=filedialog.askdirectory(parent=self)
        if value:variable.set(value)
    # 来源比对定位到 _import_project，项目维护署名为阙华庭（Quehuating）。
    def _import_project(self):
        """扫描任意仓库并由用户确认构建文件路径后保存本机导入清单。"""
        from project_import import import_project, inspect_project
        root=filedialog.askdirectory(parent=self,title='选择要导入的项目仓库')
        if not root:return
        try:discovery=inspect_project(root)
        except (OSError,ValueError) as error:
            messagebox.showerror('项目扫描失败',str(error),parent=self);return
        dialog=tk.Toplevel(self);dialog.title('检查项目文件并导入');dialog.transient(self);dialog.grab_set();dialog.geometry('760x590')
        dialog.columnconfigure(0,weight=1);dialog.rowconfigure(4,weight=1)
        ttk.Label(dialog,text='项目根目录').grid(row=0,column=0,sticky='w',padx=16,pady=(14,4))
        ttk.Label(dialog,text=discovery['root'],wraplength=710).grid(row=1,column=0,sticky='w',padx=16)
        ttk.Label(dialog,text='检测到的构建入口或源码路径（可多选；可补选其他文件）').grid(row=2,column=0,sticky='nw',padx=16,pady=(14,4))
        ttk.Label(dialog,text='导入后可将此仓库用于AI文件浏览和代码检索。构建/链接需要项目适配器，当前仿真DLL仅适配EthanQuay固件工程。',wraplength=710).grid(row=3,column=0,sticky='w',padx=16,pady=(0,8))
        listing=ttk.Frame(dialog);listing.grid(row=4,column=0,sticky='nsew',padx=16);listing.columnconfigure(0,weight=1);listing.rowconfigure(0,weight=1)
        paths=tk.Listbox(listing,selectmode='extended',exportselection=False,height=16);paths.grid(row=0,column=0,sticky='nsew')
        scrollbar=ttk.Scrollbar(listing,orient='vertical',command=paths.yview);scrollbar.grid(row=0,column=1,sticky='ns');paths.configure(yscrollcommand=scrollbar.set)
        build_files=discovery['build_files']
        for item in build_files:paths.insert('end',item)
        if build_files:paths.selection_set(0,'end')
        elif discovery['source_files']:
            for item in discovery['source_files'][:1000]:paths.insert('end',item)
        else:paths.insert('end','未发现常见构建文件或源文件，请点击“添加文件路径”指定入口文件。')
        # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 add_file。
        def add_file():
            value=filedialog.askopenfilename(parent=dialog,title='选择仓库内构建或配置文件',initialdir=discovery['root'])
            if not value:return
            from pathlib import Path as FilePath
            candidate=FilePath(value).resolve()
            base=FilePath(discovery['root'])
            if not candidate.is_file() or not candidate.is_relative_to(base):
                messagebox.showerror('路径无效','请选择所选仓库内的现存文件。',parent=dialog);return
            relative=candidate.relative_to(base).as_posix()
            existing=paths.get(0,'end')
            if relative in existing:
                index=existing.index(relative)
            else:
                paths.insert('end',relative);index=paths.size()-1
            paths.selection_set(index)
            paths.see(index)
        # 阙华庭（Quehuating）维护核对点，关联实现 confirm_import。
        def confirm_import():
            chosen=[paths.get(index) for index in paths.curselection()]
            chosen=[item for item in chosen if item and not item.startswith('未发现常见构建文件')]
            previous_repo=self.repo.get()
            try:
                target,payload=import_project(discovery['root'],chosen,state_dir())
                self.repo.set(payload['root'])
                self._save()
            except (OSError,ValueError) as error:
                self.repo.set(previous_repo)
                messagebox.showerror('导入失败',str(error),parent=dialog);return
            dialog.destroy()
            systems='、'.join(payload['build_systems']) or '未识别'
            messagebox.showinfo('项目已导入并设为当前项目',f"仓库：{payload['root']}\n构建入口：{systems}\n源码文件：{payload['source_count']}\n配置：{target}\n\n项目路径已保存为当前仓库。当前回放与仿真DLL构建仍要求具有专用宿主适配器的EthanQuay固件工程。",parent=self)
        actions=ttk.Frame(dialog);actions.grid(row=5,column=0,sticky='e',padx=16,pady=14)
        ttk.Button(actions,text='添加文件路径',command=add_file).pack(side='left',padx=4)
        ttk.Button(actions,text='取消',command=dialog.destroy).pack(side='left',padx=4)
        ttk.Button(actions,text='导入项目',style='Primary.TButton',command=confirm_import).pack(side='left',padx=4)
    # 阙华庭（Quehuating）维护核对点，关联实现 _choose_dbc。
    def _choose_dbc(self):
        """选择DBC文件；取消保持原绑定，使用自定义版本时引擎仍做协议校验。"""
        value=filedialog.askopenfilename(parent=self,filetypes=[('DBC','*.dbc')])
        if value:self.dbc.set(value)
    # 阙华庭（Quehuating）维护核对点，关联实现 _choose_sync_python。
    def _choose_sync_python(self):
        """选择本机已安装且获准访问源码的Python；仅保存路径，不修改文件保护策略或安装软件。"""
        value=filedialog.askopenfilename(title='选择本机 python.exe',filetypes=[('Python','python*.exe')],parent=self)
        if value:self.sync_python.set(value)
    # 来源比对定位到 _choose_git，项目维护署名为阙华庭（Quehuating）。
    def _choose_git(self):
        """选择当前电脑Git，取消不改配置；不安装软件或修改系统PATH。"""
        value=filedialog.askopenfilename(parent=self,filetypes=[('Git executable','git.exe')])
        if value:self.git.set(value)
    # 阙华庭（Quehuating）维护核对点，关联实现 _choose_gcc。
    def _choose_gcc(self):
        """用户指定本机GCC可执行文件，不更改系统PATH或安装其它工具链。"""
        value=filedialog.askopenfilename(parent=self,filetypes=[('GCC executable','gcc.exe'),('Executable','*.exe')])
        if value:self.gcc.set(value)
    # 来源比对定位到 _choose_board_a2l，项目维护署名为阙华庭（Quehuating）。
    def _choose_board_a2l(self):
        value=filedialog.askopenfilename(parent=self,title='选择与当前板载固件匹配的A2L',initialdir=str(Path(self.repo.get())/'Asr/01_AsrConfig/output/bin'),filetypes=[('A2L文件','*.a2l')])
        if value:self.board_a2l.set(value);self._save()
    # 阙华庭（Quehuating）维护核对点，关联实现 _choose_board_dbc。
    def _choose_board_dbc(self):
        value=filedialog.askopenfilename(parent=self,title='选择XCP录制解码DBC',initialdir=str(Path(self.board_dbc.get()).parent) if self.board_dbc.get() else None,filetypes=[('DBC文件','*.dbc')])
        if value:self.board_dbc.set(value);self._save()
    # 来源比对定位到 _choose_board_capture_dir，项目维护署名为阙华庭（Quehuating）。
    def _choose_board_capture_dir(self):
        value=filedialog.askdirectory(parent=self,title='选择板载XCP录制目录',initialdir=self.board_capture_dir.get() or None)
        if value:self.board_capture_dir.set(value);self._save()
    # 阙华庭（Quehuating）维护核对点，关联实现 _choose_board_replay_dir。
    def _choose_board_replay_dir(self):
        value=filedialog.askdirectory(parent=self,title='选择受控ASC回灌输出目录',initialdir=self.board_replay_dir.get() or None)
        if value:self.board_replay_dir.set(value);self._save()
    # 阙华庭（Quehuating）维护核对点，关联实现 _check_board_capture_contract。
    def _check_board_capture_contract(self):
        try:
            from board_tool_bridge import resolve_tool_directory,validate_capture_contract
            result=validate_capture_contract(resolve_tool_directory(self.repo.get()),self.board_a2l.get(),self.board_dbc.get())
        except Exception as error:
            self.board_tool_status.set('契约检查失败：'+str(error));messagebox.showerror('XCP录制契约无效',str(error),parent=self);return False
        self.board_tool_status.set(f"契约通过：{result['input_pool_count']}个回灌输入池；未连接板端；A2L池长与DBC信号已核对。")
        self._save();return True
    # 阙华庭（Quehuating）维护核对点，关联实现 _launch_board_capture。
    def _launch_board_capture(self):
        from board_capture_page import launch_capture
        launch_capture(self)
    # 阙华庭（Quehuating）维护核对点，关联实现 _import_board_capture_asc。
    def _import_board_capture_asc(self):
        values=filedialog.askopenfilenames(parent=self,title='导入PDC_XCP录制ASC',initialdir=self.board_capture_dir.get() or None,filetypes=[('ASC日志','*.asc')])
        if values:self._add(values);self.board_tool_status.set(f'已将{len(values)}个录制ASC加入主回灌队列。')
    # 阙华庭（Quehuating）维护核对点，关联实现 _prepare_board_vehicle_replay。
    def _prepare_board_vehicle_replay(self):
        if self.process is not None:
            messagebox.showinfo('任务执行中','请等待当前主任务结束后再准备回灌ASC。',parent=self);return
        source=filedialog.askopenfilename(parent=self,title='选择旧实车ASC',initialdir=self.log_root.get() or None,filetypes=[('ASC日志','*.asc')])
        if not source:return
        dbc=Path(self.board_dbc.get()).expanduser()
        if not dbc.is_file():messagebox.showerror('DBC不存在','请先选择当前项目所用DBC。',parent=self);return
        output=filedialog.asksaveasfilename(parent=self,title='保存受控回灌ASC',initialdir=self.board_replay_dir.get() or None,initialfile=Path(source).stem+'_vehicle_replay.asc',defaultextension='.asc',filetypes=[('ASC日志','*.asc')])
        if not output:return
        try:
            from board_tool_bridge import resolve_tool_directory
            from engineering_paths import check_export_path
            repo=Path(self.repo.get()).expanduser().resolve();tool_dir=resolve_tool_directory(repo)
            output_path=check_export_path(output,repo);manifest=output_path.with_suffix('.manifest.json');check_export_path(manifest,repo)
            if output_path.exists() or manifest.exists():raise FileExistsError('目标ASC或manifest已存在，请选择新文件名。')
            job=self.tool_home/'jobs'/dt.datetime.now().strftime('%Y%m%d_%H%M%S_%f');job.mkdir(parents=True,exist_ok=False)
            spec={'operation':'board_prepare','home':str(self.tool_home.resolve()),'repo':str(repo),'gcc':self.gcc.get(),'git':self.git.get(),'verification':'frozen','profile':'controlled','board_tool_dir':str(tool_dir),'source':str(Path(source).resolve()),'board_dbc':str(dbc.resolve()),'output':str(output_path),'manifest':str(manifest)}
            atomic_json(job/'job.json',spec)
            argv=[sys.executable] if getattr(sys,'frozen',False) else [sys.executable,str(Path(__file__).resolve())]
            argv+=['--job',str(job/'job.json')]
            env=os.environ.copy();env.update({'PYTHONIOENCODING':'utf-8','PUBLIC_PDC_XCP_TOOL_DIR':str(tool_dir)})
            self.process=_spawn_owned_process_tree(argv,env=env,cwd=self.tool_home,creationflags=hidden_flags())
            self.job=job;self.log_offset=0;self.last_output=output_path;self.debug_trace_path=None;self.debug_control_path=None
            self.state.set('正在按实车输入契约准备受控回灌ASC');self.detail.set(str(job/'worker.log'));self.progress.start(10)
            for button in [self.run_button,self.sync_button,self.test_button,self.check_button,self.kpi_start_button]:button.configure(state='disabled')
            self.board_prepare_button.configure(state='disabled');self.cancel_button.configure(state='normal')
        except Exception as error:
            self.process=None;messagebox.showerror('无法准备回灌ASC',str(error),parent=self)
    # 来源比对定位到 _refresh_version，项目维护署名为阙华庭（Quehuating）。
    def _refresh_version(self):
        """只读当前宿主manifest显示版本/文件数，不以界面标签代替源码哈希验收。"""
        try:
            from current_runtime import active_build
            path,value=active_build(verify_sources=False)
            self.version_text.set(f"工作台 {APP_VERSION} | 当前工程DLL {value['head'][:10]} | {len(value['sources'])}份当前C源码 | PDC/DECE/SDW")
        except (OSError,ValueError,KeyError):self.version_text.set(f'工作台 {APP_VERSION} · 尚未构建宿主，请先同步正式源码')
    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _add。
    def _add(self,paths):
        """添加现存ASC路径并去重；仅读取大小，不在GUI主线程解析大文件。"""
        existing={str(x.resolve()).lower() for x in self.files}
        for value in paths:
            path=Path(value).resolve()
            if path.is_file() and path.suffix.lower()=='.asc' and str(path).lower() not in existing:self.files.append(path);existing.add(str(path).lower())
        self._render_files()
    # 阙华庭（Quehuating）维护核对点，关联实现 _render_files。
    def _render_files(self):
        """刷新日志表和总大小；不删除原Log或自动启动任务。"""
        self.tree.delete(*self.tree.get_children())
        total=0;missing=0
        for index,path in enumerate(self.files):
            try:size=path.stat().st_size;total+=size;label=f'{size/1048576:.2f}'
            except OSError:missing+=1;label='文件不可读'
            self.tree.insert('','end',iid=str(index),values=(path.name,path.parent.name,label,str(path)))
        self.count_text.set(f'{len(self.files)} 个日志 · {total/1048576:.1f} MB'+(f' · {missing} 个不可读' if missing else ''))
    # 来源比对定位到 _add_files，项目维护署名为阙华庭（Quehuating）。
    def _add_files(self):
        """单选/多选ASC；取消无副作用。"""
        self._add(filedialog.askopenfilenames(parent=self,initialdir=self.log_root.get() or None,filetypes=[('ASC日志','*.asc')]))
    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _add_folder。
    def _add_folder(self):
        """添加目录下ASC；不解压ZIP、不删除数据，提示批量范围。"""
        value=filedialog.askdirectory(parent=self,initialdir=self.log_root.get() or None)
        if value:self.log_root.set(value);self._add(sorted(Path(value).rglob('*.asc')))
    # 阙华庭（Quehuating）维护核对点，关联实现 _representative。
    def _representative(self):
        """只读选择已定义路沿/PVC/地锁三个较小案例，取消时不启动引擎。"""
        value=self.log_root.get() or filedialog.askdirectory(parent=self,title='选择代表案例所在的Log根目录')
        if not value:return
        root=Path(value);self.log_root.set(value)
        if not root.is_dir():messagebox.showwarning('缺少数据','请手动添加当前机器的ASC日志。',parent=self);return
        paths=list(root.rglob('*.asc'));chosen=[]
        for label in ['10cm','pvc','地锁']:
            candidates=[p for p in paths if label.lower() in str(p).lower()]
            if candidates:chosen.append(min(candidates,key=lambda p:p.stat().st_size))
        self._add(chosen)
    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _remove。
    def _remove(self):
        """仅移除队列选中项，不操作原文件。"""
        selected={int(x) for x in self.tree.selection()};self.files=[p for i,p in enumerate(self.files) if i not in selected];self._render_files()
    # 阙华庭（Quehuating）维护核对点，关联实现 _clear。
    def _clear(self):
        """清空内存任务列表，不删除任何Log。"""
        self.files=[];self._render_files()
    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _outputs。
    def _outputs(self):
        """返回本次勾选输出键；不包含不可关闭的小型运行摘要。"""
        return [key for key,var in self.export_vars.items() if var.get()]
    # 阙华庭（Quehuating）维护核对点，关联实现 _set_outputs。
    def _set_outputs(self,keys,preset):
        """仅更新界面选项；空集合代表仅摘要，不改算法或原Log。"""
        selected=normalize(keys)
        for key,var in self.export_vars.items():var.set(key in selected)
        self.export_preset.set(preset)
    # 来源比对定位到 _apply_preset，项目维护署名为阙华庭（Quehuating）。
    def _apply_preset(self,event=None):
        """选择预设时更新勾选；自定义保留当前值。"""
        label=self.export_preset.get()
        if label in PRESETS:self._set_outputs(PRESETS[label],label)
    # 来源比对定位到 _save，项目维护署名为阙华庭（Quehuating）。
    def _save(self):
        """保存路径与模式到本工具设置文件，不保存凭据、不写正式仓库。"""
        atomic_json(self.config_path,{'repo':self.repo.get(),'gcc':self.gcc.get(),'git':self.git.get(),'log_root':self.log_root.get(),'sync_python':self.sync_python.get(),'dbc':self.dbc.get(),'output':self.output.get(),'profile':self.profile.get(),'verification':self.verification.get(),'run_mode':self.run_mode.get(),'timeout':self.timeout.get(),'outputs':self._outputs(),'debug_condition':self.debug_condition.get(),'debug_condition_key':self.debug_condition_key.get(),'debug_condition_op':self.debug_condition_op.get(),'debug_condition_value':self.debug_condition_value.get(),'debug_speed':self.debug_speed.get(),'require_wave_mode':self.require_wave_mode.get(),'board_network':self.board_console.network_settings(),'board_a2l':self.board_a2l.get(),'board_dbc':self.board_dbc.get(),'board_capture_dir':self.board_capture_dir.get(),'board_replay_dir':self.board_replay_dir.get(),'debug_curves':[variable.get() for variable in self._debug_curve_vars()],'source_debug_configs':self.source_debug_configs,**self._kpi_options()})
    # 来源比对定位到 _start，项目维护署名为阙华庭（Quehuating）。
    def _start(self,operation,source_debug=None):
        """启动一个限定操作的自有后台进程；运行中禁止同步/编译与回灌并发。"""
        if self.process is not None:return
        if operation=='sync' and firmware_project_path(self.repo.get()) is None:
            messagebox.showinfo('当前项目没有构建适配器','该项目已经导入，但Studio尚无此构建系统的编译/链接适配器。当前构建支持PUBLIC_TARGET与EthanQuay_EXAMPLE_MODEL固件工程。',parent=self);return
        if operation in ('test','check') or (operation=='run' and self.run_mode.get()!='kpi_direct'):
            try:require_current_host(self.repo.get())
            except (OSError,ValueError,RuntimeError) as error:
                messagebox.showerror('当前工程宿主准入',str(error),parent=self)
                return
        panel=getattr(self,'board_console',None)
        if panel is not None and panel.worker is not None:
            messagebox.showinfo('板载采集运行中','请先停止XCP采集和录制，再开始仿真/构建任务。',parent=self);return
        if operation=='run' and self.run_mode.get()=='kpi_direct':operation='kpi'
        if operation in ('run','kpi') and not self.files:messagebox.showinfo('请选择日志','先添加ASC文件、目录或三个代表案例。',parent=self);return
        if operation in ('run','kpi'):
            missing=[str(path) for path in self.files if not path.is_file()]
            if missing:
                messagebox.showerror('日志不可读','以下日志已移动或删除，请重新选择：\n'+'\n'.join(missing[:10]),parent=self);return
        selected_outputs=['kpi'] if operation=='kpi' else self._outputs()
        if operation=='run' and self.run_mode.get()=='debug' and 'trace' not in selected_outputs:selected_outputs.append('trace')
        if operation=='run' and not selected_outputs and not messagebox.askyesno('仅摘要模式','没有勾选可视文件，将仅运行算法并保留小型摘要/日志，是否继续？',parent=self):return
        if operation in ('run','test','check') and self.verification.get()!='live':
            messagebox.showerror('源码核验模式','当前工程宿主仅支持核验当前工作区，请选择推荐模式后重试。',parent=self);return
        if operation=='run' and self.profile.get()!='strict':
            messagebox.showerror('输入策略','当前宿主仅适配严格真实输入，请选择strict后重试。',parent=self);return
        directory=None
        source_debug_control_path=None
        source_debug_status_path=None
        try:
            if operation=='kpi' and not self.dbc.get().strip():
                raise ValueError('请明确选择与日志匹配的DBC，不能自动回退旧工程协议。')
            if operation=='kpi' or operation=='run' and self.export_vars['kpi'].get():
                from pdc_kpi import load_config
                load_config(self.kpi_config.get())
            self._save();stamp=dt.datetime.now().strftime('%Y%m%d_%H%M%S_%f');directory=state_dir()/'jobs'/stamp;directory.mkdir(parents=True)
            output=Path(self.output.get()).expanduser().resolve()/(('kpi_direct_'+stamp) if operation=='kpi' else ('run_'+stamp+'_'+self.profile.get()))
            from engineering_paths import check_export_path
            output=check_export_path(output,self.repo.get())
            control_path=directory/'control.json' if operation=='run' and self.run_mode.get()=='debug' else None
            source_debug_control_path=directory/'source-debugger-control.json' if source_debug is not None else None
            source_debug_status_path=directory/'source-debugger-status.json' if source_debug is not None else None
            if source_debug is not None:
                if operation!='run' or self.run_mode.get()!='debug':raise ValueError('源码调试仅支持03实时ASC回灌')
                source_debug=dict(source_debug);source_debug['command_path']=str(source_debug_control_path);source_debug['status_path']=str(source_debug_status_path)
                atomic_json(source_debug_control_path,{'sequence':0,'command':None})
                atomic_json(source_debug_status_path,{'state':'starting','source_digest':source_debug.get('source_digest'),'dll_sha256':source_debug.get('dll_sha256')})
            condition=None
            if operation=='run' and self.run_mode.get()=='debug' and (self.debug_condition.get().strip() or self.debug_condition_key.get().strip() or self.debug_condition_value.get().strip()):
                condition=self._current_condition(show_error=True)
                if condition is None:
                    if source_debug_status_path is not None:
                        self._publish_source_debug_start_failure(
                            source_debug_status_path,source_debug_control_path,directory,
                            source_debug,'回灌条件校验失败，源码调试未启动')
                    else:
                        self.debug_control_state='failed'
                        self._update_breakpoint_status({'state':'failed','condition':None})
                    return
            playback_speed=self._speed_value() if operation=='run' and self.run_mode.get()=='debug' else 0.0
            if control_path:atomic_json(control_path,{'protocol':2,'request_id':'initial','command':'run','state':'running','condition':condition,'condition_hit':None,'playback_speed':playback_speed,'last_seq':None,'last_time_ms':None})
            spec={'operation':operation,'home':str(self.tool_home.resolve()),'repo':self.repo.get(),'gcc':self.gcc.get(),'git':self.git.get(),'log_root':self.log_root.get(),'sync_python':self.sync_python.get(),'dbc':self.dbc.get(),'verification':self.verification.get(),'profile':self.profile.get(),'run_mode':self.run_mode.get(),'files':list(map(str,self.files)),'timeout':self.timeout.get(),'output':str(output),'outputs':selected_outputs,'control':str(control_path) if control_path else None,'break_when':condition,'playback_speed':playback_speed,'require_wave_mode':self.require_wave_mode.get(),'source_debug':source_debug,'kpi':self._kpi_options()}
            atomic_json(directory/'job.json',spec)
            argv=worker_command(operation,directory/'job.json',self.sync_python.get(),
                                sys.executable,Path(__file__).resolve(),
                                frozen=getattr(sys,'frozen',False))
            env=os.environ.copy();env['PYTHONIOENCODING']='utf-8';self.process=_spawn_owned_process_tree(argv,env=env,cwd=self.tool_home,creationflags=hidden_flags());self.source_debug_control_path=source_debug_control_path;self.source_debug_status_path=source_debug_status_path;self.source_debug_sequence=0;self._source_debug_last_stamp=None;self.job=directory;self.log_offset=0;self.job_start=time.monotonic();self.debug_trace_path=output/TRACE_FILENAME if operation=='run' and self.run_mode.get()=='debug' else None;self.debug_control_path=control_path;self.debug_follow_latest=True;self.state.set({'run':'正在交互回灌并记录变量' if self.run_mode.get()=='debug' else '正在回灌并生成NewLog/Excel','sync':'正在同步正式源码和增量构建宿主','test':'正在运行自检','check':'正在核对源码/DLL版本','diagnose':'正在检查资源和依赖编码','kpi':'正在统计已有ASC的最终PDC KPI'}[operation]);self.detail.set(str(directory/'worker.log'));self.progress.start(10)
            self._debug_select_pending=control_path is not None
            if operation=='kpi':self.state.set('正在直接统计Log KPI · 不构建DLL、不执行算法')
            for button in [self.run_button,self.sync_button,self.test_button,self.check_button,self.kpi_start_button]:button.configure(state='disabled')
            self.cancel_button.configure(state='normal')
            if operation in ('run','kpi'):self.last_output=output
            if operation=='run':
                self.history_playing=False;self.history_hit=False;self._close_debug_reader()
                self.debug_plot_cache=None;self.debug_live_bounds=None;self.debug_bounds=None
                self._debug_present_key=None;self._debug_last_values=None
                self._debug_set_follow(True)
                if self.run_mode.get()=='debug':
                    self.debug_control_state='starting';self.debug_status.set('正在启动本次ASC，等待首帧记录…')
                self.debug_wave_status.set('发波模式：等待本次回灌输入核验；不沿用上次结果')
                self.debug_wave_label.configure(fg='#9A5A00')
                self._printf_start(output)
        except Exception as error:
            if self.process is not None:
                try:
                    stopped=_terminate_owned_process_tree(self.process)
                except (OSError,subprocess.TimeoutExpired):
                    stopped=False
                if stopped:
                    self.process=None
                else:
                    error=RuntimeError(str(error)+'；后台进程树未确认退出，请使用取消任务重试')
            if source_debug_status_path is not None and directory is not None:
                try:
                    self._publish_source_debug_start_failure(
                        source_debug_status_path,source_debug_control_path,directory,
                        source_debug,error)
                except (OSError,TypeError,ValueError) as status_error:
                    error=RuntimeError(str(error)+'；启动失败状态写入也失败：'+str(status_error))
            elif operation=='run' and self.run_mode.get()=='debug':
                self.debug_control_state='failed'
                self._update_breakpoint_status({'state':'failed','condition':None})
            messagebox.showerror('无法启动',str(error),parent=self)
    # 来源比对定位到 _publish_source_debug_start_failure，项目维护署名为阙华庭（Quehuating）。
    def _publish_source_debug_start_failure(self,status_path,control_path,directory,source_debug,error):
        """将启动前校验或后台进程创建失败发布为可轮询的终态。"""
        self.job=directory
        self.source_debug_control_path=control_path
        self.source_debug_status_path=status_path
        self.source_debug_sequence=0
        self._source_debug_last_stamp=None
        self.debug_control_state='failed'
        self.debug_status.set('源码调试启动失败：'+str(error))
        self._update_breakpoint_status({'state':'failed','condition':None})
        status={'state':'failed','source_digest':source_debug.get('source_digest'),
                'dll_sha256':source_debug.get('dll_sha256'),'updated_at':time.time(),
                'error':str(error)}
        atomic_json(status_path,status)
        atomic_json(directory/'status.json',{
            'state':'failed','operation':'run','updated_at':time.time(),'error':str(error)})
    # 阙华庭（Quehuating）维护核对点，关联实现 _debug_live_tick。
    def _debug_live_tick(self):
        """1ms最佳努力呈现；只取最新提交，不在每毫秒全表COUNT/重建曲线。"""
        self._debug_live_timer=None
        active=self.process is not None and str(self.debug_notebook.select())==str(self.debug_page)
        try:
            if active and self.debug_follow_latest and self.debug_trace_path:
                with self._debug_reader() as reader:
                    tail=reader.connection.execute('SELECT seq,time_ms FROM samples ORDER BY time_ms DESC LIMIT 1').fetchone()
                if tail and tail!=self.debug_live_bounds:
                    self.debug_live_bounds=tail
                    first=(getattr(self,'debug_bounds',None) or {}).get('first_ms') or 0
                    self.debug_bounds={'frames':tail[0]+1,'first_ms':first,'last_ms':tail[1]}
                    self.debug_scale.configure(to=max(1,tail[1]))
                    self._studio_cursor(tail[1])
        except (OSError,ValueError,RuntimeError) as error:
            self.debug_status.set('实时记录等待刷新：'+str(error))
        self._debug_live_timer=self.after(1 if active else 100,self._debug_live_tick)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _poll。
    def _poll(self):
        """定时读取日志与任务状态，Tk主线程不阻塞于DLL、文件解析或编译器。"""
        if self.process is not None and self.job is not None:
            log=self.job/'worker.log'
            if log.exists():
                try:
                    with log.open('r',encoding='utf-8',errors='replace') as stream:stream.seek(self.log_offset);text=stream.read();self.log_offset=stream.tell()
                    if text:self.log.insert('end',text);self.log.see('end')
                except OSError:pass
            if self.debug_control_path and (not self.debug_trace_path or not Path(self.debug_trace_path).is_file()):
                self._attach_debug_trace(self.last_output,select=False)
            if self.debug_trace_path:self._refresh_debug_trace(True)
            self._poll_debug_control()
            code=self.process.poll();status={}
            if code is not None and getattr(self.process,'_public_job_handle',None) is not None:
                if not _terminate_owned_process_tree(self.process):
                    self.state.set('任务worker已退出，但其子进程尚未确认回收')
                    self.debug_status.set('任务进程树回收未确认；保留取消入口以便重试')
                    self.after(250,self._poll)
                    return
            if code is not None:
                try:status=json.loads((self.job/'status.json').read_text(encoding='utf-8'))
                except (OSError,ValueError):status={'state':'failed','error':f'进程退出{code}，请看日志'}
                op=status.get('operation')
                self.progress.stop();done_text='直接Log KPI统计完成 · 未执行仿真' if op=='kpi' else '实车ASC准备完成，已加入回灌队列' if op=='board_prepare' else '任务执行完成 · 覆盖缺口仍未验收';self.state.set(done_text if status['state']=='done' else '已停止回灌 · 部分记录已保留，剩余日志未执行' if status['state']=='stopped' else '任务未完成：'+status.get('error','查看日志'))
                if status.get('output'):self.last_output=Path(status['output'])
                if status['state']=='done' and op=='board_prepare' and self.last_output and self.last_output.is_file():
                    self._add([self.last_output]);self.debug_notebook.select(1);self._studio_selection()  # 01=回灌任务（00=AI协作工作区）
                    self.detail.set('已生成ASC与manifest；0x401为工具生成的受控触发帧。原Log未修改。')
                elif status['state']=='done' and op in ('run','kpi') and self.last_output:self._load_kpi(self.last_output)
                if status.get('operation')=='run' and (self.debug_trace_path or (status.get('state')=='done' and self.run_mode.get()=='debug')):
                    attached=self._attach_debug_trace(self.last_output,select=False)
                    if not attached:self._refresh_debug_trace(False)
                self.process=None
                for button in [self.run_button,self.sync_button,self.test_button,self.check_button,self.kpi_start_button]:button.configure(state='normal')
                if self.board_prepare_button is not None:self.board_prepare_button.configure(state='normal')
                self.cancel_button.configure(state='disabled');self._refresh_version()
                if status.get('operation')=='sync' and status.get('state')=='done':self._debug_sync_variables()
            # 首帧可读后仅跳转一次；失败/停止不抢焦点，不等整个回灌结束。
            if self._debug_select_pending and (self.debug_bounds or {}).get('frames',0)>0 and (code is None or status.get('state')=='done'):
                self.debug_notebook.select(self.debug_page);self._debug_select_pending=False
            if code is not None:self._debug_select_pending=False
        if self.board_capture_process is not None and self.board_capture_process.poll() is not None:
            self.board_capture_process=None
            if self.board_capture_button is not None:self.board_capture_button.configure(state='normal')
            self.board_tool_status.set('XCP窗口已关闭；已录制ASC保留在录制目录。')
            if self.board_capture_log is not None:
                try:self.board_capture_log.close()
                except OSError:pass
                self.board_capture_log=None
        self._printf_poll()
        self.after(250,self._poll)
    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _cancel。
    def _cancel(self,retry_control=True,already_confirmed=False):
        """用户明确取消时，先请求正常停止，失败后确认并终止本工具进程树。"""
        if self.process is None:return
        if retry_control and self.debug_control_path and Path(self.debug_control_path).is_file():
            if self._debug_stop_replay():return
        if not already_confirmed and not messagebox.askyesno('取消当前任务','终止本工具当前任务及子进程？已生成部分结果会保留，不标成功。',parent=self):return
        process=self.process
        if not _terminate_owned_process_tree(process):
            self.debug_status.set('强制停止未确认成功；任务仍可能运行，请检查任务日志后重试')
            self.state.set('任务进程树尚未确认退出')
            return
        self.process=None
        self.debug_control_path=None
        self.source_debug_control_path=None
        self.debug_control_state='cancelled'
        status={'state':'cancelled','updated_at':time.time(),
                'error':'用户确认强制终止，部分产物未验收'}
        try:
            if self.job is not None:atomic_json(self.job/'status.json',status)
            if self.source_debug_status_path:
                source_status={}
                try:
                    source_status=json.loads(Path(self.source_debug_status_path).read_text(encoding='utf-8'))
                except (OSError,UnicodeError,json.JSONDecodeError):
                    pass
                atomic_json(self.source_debug_status_path,{
                    **source_status,**status,
                    'message':'本任务进程树已由用户确认强制终止'})
        except (OSError,TypeError,ValueError) as error:
            self.debug_status.set('进程树已终止，但取消状态未能完整写入：'+str(error))
        self.progress.stop()
        self.state.set('任务已取消；部分产物未验收')
    # 来源比对定位到 _workspace_payload，项目维护署名为阙华庭（Quehuating）。
    def _workspace_payload(self):
        return {'workspace_version':1,'tool_version':APP_VERSION,'saved_at':dt.datetime.now().isoformat(timespec='seconds'),'files':[str(path) for path in self.files], 'settings':{'repo':self.repo.get(),'gcc':self.gcc.get(),'git':self.git.get(),'log_root':self.log_root.get(),'sync_python':self.sync_python.get(),'dbc':self.dbc.get(),'output':self.output.get(),'profile':self.profile.get(),'verification':self.verification.get(),'run_mode':self.run_mode.get(),'timeout':self.timeout.get(),'outputs':self._outputs(),'debug_condition':self.debug_condition.get(),'debug_condition_key':self.debug_condition_key.get(),'debug_condition_op':self.debug_condition_op.get(),'debug_condition_value':self.debug_condition_value.get(),'debug_speed':self.debug_speed.get(),'require_wave_mode':self.require_wave_mode.get(),'board_network':self.board_console.network_settings(),'board_a2l':self.board_a2l.get(),'board_dbc':self.board_dbc.get(),'board_capture_dir':self.board_capture_dir.get(),'board_replay_dir':self.board_replay_dir.get(),'debug_curves':[variable.get() for variable in self._debug_curve_vars()],'source_debug_configs':self.source_debug_configs,**self._kpi_options()}}

    # 阙华庭（Quehuating）维护核对点，关联实现 _save_workspace。
    def _save_workspace(self):
        """保存场景级配置和 ASC 队列；不复制/修改原始日志或正式仓库。"""
        value=filedialog.asksaveasfilename(parent=self,defaultextension='.workspace.json',filetypes=[('HostSim工作区','*.workspace.json'),('JSON','*.json')],initialfile='交互调试.workspace.json')
        if not value:return
        try:
            from engineering_paths import check_export_path
            target=check_export_path(value,self.repo.get())
            atomic_json(target,self._workspace_payload());self.state.set('工作区已保存：'+str(value));self.detail.set('下次加载工作区不会自动运行，需人工确认后开始回放。')
        except (OSError,TypeError,ValueError) as error:
            messagebox.showerror('保存工作区失败',str(error),parent=self)

    # 来源比对定位到 _load_workspace，项目维护署名为阙华庭（Quehuating）。
    def _load_workspace(self):
        """空闲时恢复工作区；迁移旧策略到当前宿主支持项，缺失日志明确提示。"""
        if self.process is not None:
            messagebox.showinfo('任务正在执行','请先停止当前任务，再加载工作区。',parent=self);return
        value=filedialog.askopenfilename(parent=self,filetypes=[('HostSim工作区','*.workspace.json'),('JSON','*.json')])
        if not value:return
        try:
            from project_context import normalize_settings
            from engineering_paths import check_export_path
            origin=Path(value).resolve()
            data=json.loads(origin.read_text(encoding='utf-8-sig'))
            if not isinstance(data,dict) or data.get('workspace_version') != 1:
                raise ValueError('不支持的工作区版本')
            settings,warnings=normalize_settings(data.get('settings',{}),self.tool_home)
            check_export_path(Path(settings['output'])/'workspace-check.json',self.repo.get())
            files=data.get('files',[])
            if not isinstance(files,list) or any(not isinstance(item,str) for item in files):
                raise ValueError('工作区files必须是路径字符串数组')
            files=[(origin.parent/Path(item)).resolve() for item in files]
            available=[item for item in files if item.is_file() and item.suffix.lower()=='.asc']
            if self.board_console.worker is not None:
                raise ValueError('请先断开XCP连接，再恢复网络配置')
            mapping={'repo':self.repo,'gcc':self.gcc,'git':self.git,'log_root':self.log_root,'sync_python':self.sync_python,'dbc':self.dbc,'output':self.output,'profile':self.profile,'verification':self.verification,'run_mode':self.run_mode,'debug_condition':self.debug_condition,'debug_condition_key':self.debug_condition_key,'debug_condition_op':self.debug_condition_op,'debug_condition_value':self.debug_condition_value,'debug_speed':self.debug_speed,'require_wave_mode':self.require_wave_mode,'board_a2l':self.board_a2l,'board_dbc':self.board_dbc,'board_capture_dir':self.board_capture_dir,'board_replay_dir':self.board_replay_dir,'kpi_config':self.kpi_config,'kpi_system':self.kpi_system,'kpi_road':self.kpi_road,'kpi_obstacle':self.kpi_obstacle,'kpi_source':self.kpi_source}
            for key,var in mapping.items():
                if key in settings:var.set(settings[key])
            if 'timeout' in settings:self.timeout.set(int(settings['timeout']))
            if 'debug_curves' in settings and isinstance(settings['debug_curves'],list):
                for variable,value in zip(self._debug_curve_vars(),settings['debug_curves']):variable.set(str(value))
            self._set_outputs(settings.get('outputs',DEFAULT),'工作区')
            migrated=settings.get('profile','strict')!='strict' or settings.get('verification','live')!='live'
            self.profile.set('strict');self.verification.set('live')
            self._update_run_caption()
            self.board_network=dict(settings.get('board_network',{}))
            for name,value in self.board_network.items():
                variable=getattr(self.board_console,name+'_var',None)
                if variable is not None:variable.set(str(value))
            self.kpi_coverage.set(settings.get('kpi_coverage',False))
            self.files=available;self._render_files()
            missing=len(files)-len(self.files);self.state.set('工作区已加载：'+str(value));self.detail.set('已恢复配置、网络、输出选择和ASC队列。'+'；'.join(warnings)+(f' 有{missing}个路径不存在，已不加入队列。' if missing else '')+(' 旧输入/冻结策略已迁移为当前宿主的strict与实时源码核验。' if migrated else ''))
        except (OSError,ValueError,TypeError,KeyError) as error:
            messagebox.showerror('加载工作区失败',str(error),parent=self)

    # 来源比对定位到 _open_result，项目维护署名为阙华庭（Quehuating）。
    def _open_result(self):
        """用户点击打开已有结果/总览；不自动共享或发送文件。"""
        path=self.last_output if self.last_output and self.last_output.exists() else Path(self.output.get())
        if not path.exists():messagebox.showinfo('尚无结果','请先运行回灌。',parent=self);return
        overview=path/'批次总览.xlsx';os.startfile(str(overview if overview.exists() else path))
    # 阙华庭（Quehuating）维护核对点，关联实现 destroy。
    def destroy(self):
        """Cancel this Tk interpreter's timers before destroying its widgets."""
        a2l_page=getattr(self,'a2l_page',None)
        if a2l_page is not None and not a2l_page.shutdown(timeout=2):
            raise RuntimeError('A2L 生成任务仍在退出，请稍候再关闭')
        panel=getattr(self,'board_console',None)
        if panel is not None and not panel.shutdown(timeout=2):
            raise RuntimeError('板载采集仍在收尾，请先停止连接和录制')
        self.history_playing=False
        if self._debug_live_timer is not None:
            try:self.after_cancel(self._debug_live_timer)
            except tk.TclError:pass
            self._debug_live_timer=None
        self._close_debug_reader()
        window=getattr(self,'_debug_explorer',None)
        if window is not None:
            try:window.close()
            except Exception:pass
        try:
            self.progress.stop()
            # ttk timers may contain Tcl lists rather than Python command names.
            for task in self.tk.call('after','info'):self.tk.call('after','cancel',task)
        except tk.TclError:pass
        try:
            super().destroy()
        except tk.TclError:
            # ???????????????? Tcl ??????????
            pass

    # 来源比对定位到 _close，项目维护署名为阙华庭（Quehuating）。
    def _close(self):
        """退出时保存设置；活动任务需用户决定，不后台偷偷继续或杀无关进程。"""
        panel=getattr(self,'board_console',None)
        a2l_page=getattr(self,'a2l_page',None)
        if a2l_page is not None and not a2l_page.shutdown():
            self.state.set('正在停止 A2L 生成任务后退出…')
            self.after(50,self._close)
            return
        if panel is not None and panel.worker is not None:
            if not getattr(self,'_board_closing',False):
                if not messagebox.askyesno('停止板载采集并退出','退出会停止XCP采集并完整关闭当前录制文件，是否继续？',parent=self):return
                self._board_closing=True
            if not panel.shutdown():
                self.state.set('正在停止板载采集并保存录制…')
                self.after(50,self._close)
                return
        if self.process is not None:
            if not messagebox.askyesno('任务正在执行','退出并取消当前任务？',parent=self):return
            self._cancel(retry_control=False,already_confirmed=True)
            if self.process is not None:return
        try:self._save()
        except OSError:pass
        self.destroy()

# 阙华庭（Quehuating）维护核对点，关联实现 main。
def main():
    """GUI/冻结引擎/任务文件入口；worker不创建GUI，解决打包后的递归启动问题。"""
    if '--engine' in sys.argv:
        index=sys.argv.index('--engine');operation=sys.argv[index+1];args=sys.argv[index+2:]
        # windowed EXE子进程可能无stdout；使用调用方指定的日志或标准管道。
        if sys.stdout is None:sys.stdout=open(os.environ.get('PUBLIC_SIM_ENGINE_LOG',os.devnull),'a',encoding='utf-8',buffering=1)
        if sys.stderr is None:sys.stderr=sys.stdout
        # 冻结EXE不保证遵循PYTHONIOENCODING；与父进程日志管道显式统一UTF-8。
        for stream in (sys.stdout,sys.stderr):
            if hasattr(stream,'reconfigure'):stream.reconfigure(encoding='utf-8',errors='backslashreplace')
        return engine_dispatch(operation,args)
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--job',type=Path);parser.add_argument('--smoke-ui',action='store_true');parser.add_argument('--smoke-report',type=Path);args=parser.parse_args()
    if args.job:return worker(args.job)
    app=Workbench(smoke=args.smoke_ui)
    if args.smoke_ui:
        try:
            app.update()
            tabs=[app.debug_notebook.tab(item,'text') for item in app.debug_notebook.tabs()]
            required={'AI协作工作区','回灌任务','变量/时间轴','障碍物KPI','结果浏览','Zone 区域编辑','探头距离提取','USS Log解析','生成A2L','SDW 参数计算'}
            assert required.issubset(set(tabs)),str(required-set(tabs))
            selected_repo=Path(app.repo.get()).expanduser().resolve()
            assert __import__('project_context').project_root(selected_repo)==selected_repo
            smoke_report={'gui_constructed':True,'tabs':tabs,'repo':app.repo.get(),
                'settings':str(app.config_path),'a2l_elf':app.a2l_page.fields['elf'].get(),
                'hardware_connected':False,'algorithm_executed':False}
            if args.smoke_report:atomic_json(args.smoke_report,smoke_report)
            if sys.stdout is not None:print(json.dumps(smoke_report,ensure_ascii=False,indent=2))
            return 0
        finally:app.destroy()
    app.mainloop();return 0
if __name__=='__main__':raise SystemExit(main())
