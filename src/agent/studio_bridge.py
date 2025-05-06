"""00 AI工作区到Studio 01-14页面的受控桥接；AI协作草稿，责任工程师待确认。

不绕过页面现有校验，不直接修改固件源码；所有Tk对象访问调度到Studio主线程。
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: agent/studio_bridge.py
from __future__ import annotations

import threading
import queue
import json
import math
import time
from dataclasses import asdict
from pathlib import Path
from tkinter import messagebox


from studio_contracts import ACTIONS, PAGE_NAMES, capabilities, validate_arguments
from studio_page_actions import PageActions, integer

PAGE_DEFINITIONS = {page: (PAGE_NAMES[int(page)-1], tuple(actions)) for page, actions in ACTIONS.items()}


_BRIDGE = None


# 来源比对定位到 bind_studio，项目维护署名为阙华庭（Quehuating）。
def bind_studio(studio):
    """绑定当前Studio窗口；页面销毁时可传None解除绑定。"""
    global _BRIDGE
    if studio is None and _BRIDGE is not None:
        _BRIDGE.close()
    _BRIDGE = StudioBridge(studio) if studio is not None else None
    return _BRIDGE


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 inspect_page。
def inspect_page(page: str = "01", detail: str = "summary") -> dict:
    """读取01-14页面的结构化状态；不会切换页面或启动任务。"""
    try:
        return _require().call(lambda bridge: bridge._inspect(page, detail))
    except Exception as exc:
        return {"success": False, "error": str(exc)}


# 阙华庭（Quehuating）维护核对点，关联实现 operate_page。
def operate_page(page: str, operation: str, arguments: dict | None = None) -> dict:
    """调用页面白名单动作；写入、计算、回灌和硬件动作均返回真实状态。"""
    try:
        return _require().call(lambda bridge: bridge._operate(page, operation, arguments or {}))
    except Exception as exc:
        return {"success": False, "error": str(exc)}


class StudioBridge(PageActions):
    """把后台Agent工具安全调度到Tk主线程。"""

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 __init__。
    def __init__(self, studio):
        """在Tk主线程创建队列；后台线程只排队，禁止直接调用Tk的after。"""
        self.studio = studio
        self._closed = False
        self._owner = threading.get_ident()
        self._queue = queue.Queue()
        self._timer = studio.after(50, self._drain) if hasattr(studio, 'tk') else None
        self._cancel = None

    # 阙华庭（Quehuating）维护核对点，关联实现 _drain。
    def _drain(self):
        """在窗口主线程排空工具队列，关闭、取消、超时的请求不会迟到执行。"""
        if self._closed:
            return
        for _ in range(20):
            try:
                run = self._queue.get_nowait()
            except queue.Empty:
                break
            run()
            if self._closed:
                return
        if not self._closed:
            self._timer = self.studio.after(50, self._drain)

    # 阙华庭（Quehuating）维护核对点，关联实现 close。
    def close(self):
        """关闭当前桥接并取消自己的定时器，唤醒后台等候者，不影响其他窗口。"""
        self._closed = True
        if self._timer is not None and threading.get_ident() == self._owner:
            try:
                self.studio.after_cancel(self._timer)
            except Exception:
                pass
        while not self._queue.empty():
            try:
                self._queue.get_nowait()()
            except queue.Empty:
                break
        # 后台只保留桥接队列；在Tk主线程解除解释器和窗口引用。
        self._timer = None
        self.studio = None

    # 阙华庭（Quehuating）维护核对点，关联实现 registry。
    def registry(self, stop_flag=None):
        """为当前00页请求返回绑定本窗口和停止标志的工具，避免全局窗口串用。"""
        # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 inspect。
        def inspect(page='01', detail='summary', query='', offset=0, limit=100):
            """读取当前窗口分页状态，不使用发送前的旧ASC列表快照。"""
            return self.call(lambda bridge: bridge._inspect(page, detail, query, offset, limit), stop_flag=stop_flag)
        # 阙华庭（Quehuating）维护核对点，关联实现 operate。
        def operate(page, operation, arguments=None):
            """只在本次请求未停止时执行页面白名单动作。"""
            return self.call(lambda bridge: bridge._operate(page, operation, arguments or {}), stop_flag=stop_flag)
        # 阙华庭（Quehuating）维护核对点，关联实现 catalog。
        def catalog(page=''):
            """返回动作参数契约，模型无需猜测operation和arguments。"""
            return capabilities(page)
        # 来源比对定位到 files，项目维护署名为阙华庭（Quehuating）。
        def files():
            """实时读取ASC队列；工具读出的列表与01页保持一致。"""
            result = inspect('01')
            if not result.get('success'):
                return result
            values = result['state']['files']
            return {'success': True, 'asc_files': values, 'count': len(values)}
        return {'studio_inspect': inspect, 'studio_operate': operate,
                'studio_capabilities': catalog, 'list_asc_files': files}

    # 阙华庭（Quehuating）维护核对点，关联实现 call。
    def call(self, callback, timeout=120.0, stop_flag=None):
        """主线程直接读取，后台请求排队；超时取消未开始的动作并明确运行中状态。"""
        done, abandoned = threading.Event(), threading.Event()
        result = []
        started = []
        # 来源比对定位到 run，项目维护署名为阙华庭（Quehuating）。
        def run():
            """实际执行前再次检查窗口、时限和人工停止；结果必须可序列化。"""
            if abandoned.is_set() or self._closed or (stop_flag and stop_flag.is_set()):
                result.append({'success': False, 'cancelled': True, 'error': '请求已停止、超时或窗口已关闭，动作未执行'})
                done.set()
                return
            started.append(True)
            self._cancel = stop_flag
            try:
                value = callback(self)
                json.dumps(value, ensure_ascii=False, allow_nan=False)
                result.append(value)
            except Exception as exc:
                result.append({'success': False, 'error': str(exc)})
            finally:
                self._cancel = None
                done.set()
        if self._closed:
            return {'success': False, 'error': 'Studio窗口已关闭'}
        if threading.get_ident() == self._owner:
            run()
        else:
            self._queue.put(run)
            deadline = time.monotonic() + timeout
            while not done.wait(.05):
                if self._closed or (stop_flag and stop_flag.is_set()) or time.monotonic() >= deadline:
                    abandoned.set()
                    return {'success': False, 'cancelled': True, 'operation_started': bool(started),
                            'error': 'Studio请求停止或超时；未开始动作已取消，运行中作业请按页面状态核对'}
        return result[0]

    # 来源比对定位到 _var，项目维护署名为阙华庭（Quehuating）。
    @staticmethod
    def _var(obj, name, default=None):
        """Studio主线程中的_var辅助逻辑。"""
        value = getattr(obj, name, default)
        try:
            return value.get() if hasattr(value, "get") else value
        except Exception:
            return default

    # 阙华庭（Quehuating）维护核对点，关联实现 _value。
    @staticmethod
    def _value(variable, default=''):
        """读取StringVar/BooleanVar本身，避免把变量对象当作有value属性的数据。"""
        return variable.get() if variable is not None and hasattr(variable, 'get') else default

    # 来源比对定位到 _path，项目维护署名为阙华庭（Quehuating）。
    @staticmethod
    def _path(value):
        """Studio主线程中的_path辅助逻辑。"""
        if value in (None, ""):
            return None
        return str(Path(value).resolve())

    # 阙华庭（Quehuating）维护核对点，关联实现 _tabs。
    def _tabs(self):
        """Studio主线程中的_tabs辅助逻辑。"""
        notebook = getattr(self.studio, "debug_notebook", None)
        if notebook is None:
            return []
        return [{"index": i, "name": notebook.tab(tab, "text")} for i, tab in enumerate(notebook.tabs())]

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _base。
    def _base(self, page, detail):
        """Studio主线程中的_base辅助逻辑。"""
        name, actions = PAGE_DEFINITIONS[page]
        notebook = getattr(self.studio, "debug_notebook", None)
        selected = None
        if notebook is not None:
            try:
                selected = notebook.tab(notebook.select(), "text")
            except Exception:
                pass
        return {"success": True, "page": page, "page_name": name, "detail": detail,
                "allowed_operations": list(actions), "selected_page": selected,
                "tabs": self._tabs() if detail == "full" else None}

    # 阙华庭（Quehuating）维护核对点，关联实现 _inspect。
    def _inspect(self, page: str, detail: str, query="", offset=0, limit=100):
        """Studio主线程中的_inspect辅助逻辑。"""
        if page not in PAGE_DEFINITIONS:
            return {"success": False, "error": f"页面必须是01至14：{page}"}
        if detail not in ("summary", "full"):
            return {"success": False, "error": "detail只能是summary或full"}
        offset = integer(offset, 0, 250000)
        limit = integer(limit, 1, 500)
        out = self._base(page, detail)
        out['contract_version'] = 1
        s = self.studio
        if page == "01":
            files = [str(p) for p in getattr(s, "files", [])]
            out["state"] = {"files": files, "count": len(files), "run_mode": self._var(s, "run_mode"),
                             "profile": self._var(s, "profile"), "verification": self._var(s, "verification"),
                             "process_running": getattr(s, "process", None) is not None,
                             "output": self._var(s, "output"), "dbc": self._var(s, "dbc"),
                             "last_output": self._path(getattr(s, "last_output", None))}
        elif page == "02":
            process = getattr(s, "process", None)
            out["state"] = {"job": str(getattr(s, "job", "") or ""), "detail": self._var(s, "detail"),
                            "process_running": bool(process and process.poll() is None),
                            "state": self._var(s, "state"), "last_output": self._path(getattr(s, "last_output", None)),
                            "printf_status": self._var(s, "printf_status")}
            out["log_tail"] = self._tail(getattr(s, "job", None), 80) if detail == "full" else []
            job = getattr(s, 'job', None)
            status_file = Path(job)/'status.json' if job else None
            out['job_status'] = json.loads(status_file.read_text(encoding='utf-8')) if status_file and status_file.is_file() else None
            if job and detail == 'full':
                spec = Path(job)/'job.json'
                out['job_spec'] = json.loads(spec.read_text(encoding='utf-8')) if spec.is_file() else None

        elif page == "03":
            out["state"] = {"status": self._var(s, "debug_status"), "time": self._var(s, "debug_time"),
                            "cursor_ms": getattr(s, "debug_cursor_ms", 0),
                            "trace": self._path(getattr(s, "debug_trace_path", None)),
                            "control_state": getattr(s, "debug_control_state", ""),
                            "follow_latest": getattr(s, "debug_follow_latest", False),
                            "watch_keys": list(getattr(s, "debug_watch_keys", [])),
                            "curve_keys": list(getattr(s, "debug_curve_keys", [])),
                            "event_times_ms": list(getattr(s, "debug_event_times", []))[:500],
                            "condition": self._var(s, "debug_condition"),
                            "speed": self._var(s, "debug_speed"),
                            "last_values": self._observed_values(s)}
            if detail == "full":
                defs = dict(getattr(s, "debug_definitions", {}))
                if getattr(s, 'debug_trace_path', None):
                    with s._debug_reader() as reader:
                        defs.update({v.key: v for v in reader.variables})
                matching = [value for key, value in defs.items()
                            if not query or query.casefold() in (key+' '+value.label+' '+value.origin).casefold()]
                matching.sort(key=lambda v: (v.key.casefold() != query.casefold(), v.key))
                recorded = set(reader.keys) if getattr(s, 'debug_trace_path', None) else set()
                out['variables'] = [{**asdict(v), 'recorded': v.key in recorded} for v in matching[offset:offset+limit]]
                out['pagination'] = {'offset': offset, 'limit': limit, 'total': len(matching),
                                     'next_offset': offset+limit if offset+limit<len(matching) else None}
            if getattr(s, 'debug_trace_path', None):
                with s._debug_reader() as reader:
                    out['record'] = {'path': str(reader.path), 'metadata': reader.metadata(), 'bounds': reader.bounds()}

            out['measurement'] = {'a_ms': s.debug_measure_a_ms, 'b_ms': s.debug_measure_b_ms,
                                  'sample_times_ms': getattr(s, 'debug_measure_sample_times', None),
                                  'rows': getattr(s, 'debug_measure_rows', []), 'text': s.debug_measure_text.get()}
            out['view'] = {'first_ms': s.debug_view_first_ms, 'last_ms': s.debug_view_last_ms}
            out['comparison'] = self._comparison_state()

        elif page == "04":
            out["state"] = {"evidence_level": "S1页面声明，非实际运行覆盖",
                            "content": self._page_text(4), "last_output": self._path(getattr(s, "last_output", None))}
        elif page == "05":
            out["state"] = {key: self._var(s, key) for key in ("repo", "gcc", "git", "log_root", "sync_python",
                            "dbc", "timeout", "verification", "profile", "run_mode", "kpi_config")}
            health = getattr(s, 'project_health', None)
            out['health'] = health.result if health is not None else {'status': 'unavailable'}
        elif page == "06":
            out["state"] = {"outputs": list(getattr(s, "_outputs", lambda: [])()),
                            "preset": self._var(s, "export_preset"),
                            "available_outputs": list(getattr(s, "export_vars", {}).keys())}
        elif page == "07":
            out["state"] = {"status": self._var(s, "kpi_status"), "system": self._var(s, "kpi_system"),
                            "road": self._var(s, "kpi_road"), "obstacle": self._var(s, "kpi_obstacle"),
                            "source": self._var(s, "kpi_source"), "coverage": self._var(s, "kpi_coverage"),
                            "rows": len(getattr(s, "kpi_rows", [])), "view": self._var(s, "kpi_view")}
            if detail == 'full':
                rows = list(getattr(s, 'kpi_rows', []))
                out['rows'] = rows[offset:offset+limit]
                out['pagination'] = {'offset': offset, 'limit': limit, 'total': len(rows)}
            out['state']['mode'] = self._var(s, 'kpi_mode')
            out['state']['config'] = self._var(s, 'kpi_config')
        elif page == "08":
            result = getattr(s, "last_output", None)
            out["state"] = {"last_output": self._path(result), "exists": bool(result and Path(result).exists()),
                            "children": self._children(result) if detail == "full" else []}
        elif page == "09":
            panel = getattr(s, "board_console", None)
            out["state"] = {"status": self._var(s, "board_tool_status"), "a2l": self._var(s, "board_a2l"),
                            "dbc": self._var(s, "board_dbc"), "capture_dir": self._var(s, "board_capture_dir"),
                            "replay_dir": self._var(s, "board_replay_dir"),
                            "worker_running": bool(panel and getattr(panel, "worker", None)),
                            "last_saved_directory": str(getattr(panel, "last_saved_directory", "") or "")}
        elif page == "10":
            z = getattr(s, "zone_editor", None)
            out["state"] = self._zone_state(z)
        elif page == "11":
            out["state"] = self._probe_state(getattr(s, "probe_distance_panel", None))
        elif page == "12":
            p = getattr(s, "a2l_page", None)
            out["state"] = {"fields": {key: self._value(getattr(p, "fields", {}).get(key))
                                         for key in ("elf", "map", "hex", "protocol", "output")} if p else {},
                            "pattern": self._var(p, "pattern"), "full_capture": self._var(p, "current_capture"),
                            "status": self._var(p, "status"), "report": getattr(p, "report", None) if detail == "full" else bool(getattr(p, "report", None)),
                            "job_id": getattr(getattr(p, "job", None), "id", None),
                            "running": bool(p and getattr(p, "_job_active", False))}
        elif page == "13":
            p = getattr(s, "sdw_calculator", None)
            out["state"] = {"coordinates": {key: self._value(getattr(p, "coordinates", {}).get(key))
                                             for key in ("ax", "ay", "bx", "by")} if p else {},
                            "unit": self._var(p, "unit"),
                            "values": {key: self._value(getattr(p, "values", {}).get(key))
                                        for key in ("dx", "dy", "distance", "cos_theta", "sin_theta")} if p else {},
                            "status": self._var(p, "status"),
                            "result": asdict(p.result) if p and p.result is not None else None}
        elif page == "14":
            out["state"] = {"status": self._var(s, "printf_status"), "path": self._var(s, "printf_path"),
                            "files": list(getattr(s, "printf_files", [])),
                            "text_chars": len(self._text(s, "printf_text"))}
            if detail == "full":
                out["text_tail"] = self._text(s, "printf_text")[-12000:]
        if page == '09':
            p = s.board_console
            out['state'].update({'source_mode': p.source_mode, 'time_s': p.replay_time,
                                 'channel': p.channel_var.get(), 'status': p.status_var.get(),
                                 'decoded': p.latest_decoded if detail == 'full' else None})
        return out

    # 来源比对定位到 _observed_values，项目维护署名为阙华庭（Quehuating）。
    def _observed_values(self, studio):
        """只返回已选变量的记录值和有效性，不展开数十万原生变量。"""
        values = getattr(studio, '_debug_last_values', None)
        if values is None:
            return None
        keys = list(dict.fromkeys(studio.debug_watch_keys + studio.debug_curve_keys))[:100]
        result = {}
        for key in keys:
            value = values.get(key)
            result[key] = {'value': value, 'status': values.status(key) if hasattr(values, 'status')
                           else 'recorded' if value is not None else 'missing'}
        return result

    # 阙华庭（Quehuating）维护核对点，关联实现 _page_text。
    def _page_text(self, index):
        """读取实际页面标签和文本，避免把底部全局提示冒充覆盖结果。"""
        page = self.studio.nametowidget(self.studio.debug_notebook.tabs()[index])
        output = []
        # 阙华庭（Quehuating）维护核对点，关联实现 walk。
        def walk(widget):
            """沿实际页面查找展示内容，限制文本量。"""
            if widget.winfo_class() == 'Text':
                output.append(widget.get('1.0', 'end-1c')[:12000])
            elif 'text' in widget.keys() and widget.cget('text'):
                output.append(str(widget.cget('text')))
            for child in widget.winfo_children():
                walk(child)
        walk(page)
        return '\n'.join(output)[:16000]

    # 阙华庭（Quehuating）维护核对点，关联实现 _operate。
    def _operate(self, page, operation, args):
        """在执行前验证完整参数和白名单，派发明确页面处理器，不调用任意属性。"""
        if page not in PAGE_DEFINITIONS or operation not in ACTIONS[page]:
            return {'success': False, 'error': '页面或动作未登记，请先调用studio_capabilities'}
        validate_arguments(page, operation, args)
        if operation == 'inspect':
            return self._inspect(page, args.get('detail', 'summary'))
        effect = ACTIONS[page][operation]['effect']
        if effect in ('job_confirm', 'write_confirm'):
            if not self._confirm(PAGE_NAMES[int(page)-1], ACTIONS[page][operation]['description'], args):
                return {'success': False, 'cancelled': True, 'error': '工程师取消，未执行动作'}
        if self._closed or (self._cancel and self._cancel.is_set()):
            return {'success': False, 'cancelled': True, 'error': '请求停止，未执行动作'}
        return getattr(self, '_page_'+page)(operation, args)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _confirm。
    def _confirm(self, title, description, arguments):
        """对生成、执行和持久化动作进行当次人工确认，工具不能自我授权。"""
        accepted = messagebox.askyesno(title, description + "\n\n本次AI工具调用参数：\n" +
                                        str(arguments)[:1600] + "\n\n是否继续？",
                                        parent=self.studio)
        return bool(accepted) and not self._closed and not (self._cancel and self._cancel.is_set())

    # 阙华庭（Quehuating）维护核对点，关联实现 _tail。
    @staticmethod
    def _tail(job, lines):
        """Studio主线程中的_tail辅助逻辑。"""
        if not job: return []
        path = Path(job) / "worker.log"
        if not path.is_file(): return []
        with path.open('rb') as stream:
            stream.seek(max(0, path.stat().st_size - 65536))
            tail = stream.read(65536)
        return tail.decode('utf-8', errors='replace').splitlines()[-integer(lines, 1, 300):]


    # 阙华庭（Quehuating）维护核对点，关联实现 _text。
    @staticmethod
    def _text(studio, name):
        """Studio主线程中的_text辅助逻辑。"""
        widget = getattr(studio, name, None)
        try: return widget.get("1.0", "end")
        except Exception: return ""

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _paths。
    @staticmethod
    def _paths(values):
        """Studio主线程中的_paths辅助逻辑。"""
        if not isinstance(values, list): return []
        return [Path(v).resolve() for v in values if isinstance(v, str) and Path(v).is_file() and Path(v).suffix.lower() == ".asc"]

    # 阙华庭（Quehuating）维护核对点，关联实现 _children。
    @staticmethod
    def _children(value):
        """Studio主线程中的_children辅助逻辑。"""
        if not value or not Path(value).is_dir(): return []
        try: return [{"name": p.name, "type": "dir" if p.is_dir() else "file", "size": p.stat().st_size} for p in sorted(Path(value).iterdir())[:200]]
        except OSError as exc: return [{"error": str(exc)}]

    # 阙华庭（Quehuating）维护核对点，关联实现 _probe_state。
    @staticmethod
    def _probe_state(panel):
        """Studio主线程中的_probe_state辅助逻辑。"""
        if panel is None: return {"available": False}
        return {"available": True, "input": panel.input_var.get(), "dbc": panel.dbc_var.get(), "output": panel.output_var.get(), "source": panel.distance_source_var.get(), "status": panel.status_var.get(), "results": len(panel.results), "records": panel.record_count_var.get(), "running": panel._running,
                "current_job": getattr(panel, '_current_job', None), "result_job": getattr(panel, '_result_job', None),
                "results_current": panel.results_current(),
                "sources": self_sources(),
                "result_files": [str(v.asc_path) for v in panel.results]}

    # 阙华庭（Quehuating）维护核对点，关联实现 _zone_state。
    @staticmethod
    def _zone_state(zone):
        """Studio主线程中的_zone_state辅助逻辑。"""
        if zone is None: return {"available": False}
        return {"available": True, "vehicle": {k: v.get() for k, v in zone.vehicle_vars.items()}, "brand": zone.brand_var.get(), "model": zone.model_var.get(), "current_project": str(zone._current_project_path or ""), "groups": zone._last_groups, "probes": [asdict(p) for p in zone._collect_probe_specs()], "source": zone.input_source_var.get(), "output": zone.output_path_var.get()}


# 阙华庭（Quehuating）维护核对点，关联实现 _require。
def _require() -> StudioBridge:
    """Studio主线程中的_require辅助逻辑。"""
    if _BRIDGE is None or _BRIDGE._closed:
        raise RuntimeError("当前AI请求没有绑定Studio窗口；请在Studio的00 AI协作工作区中调用")
    return _BRIDGE


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 self_sources。
def self_sources():
    """按距离提取模块的实际配置返回距离源ID和语义，避免名称猜测。"""
    from probe_distances import DISTANCE_SOURCE_CONFIGS
    return {k: asdict(v) for k, v in DISTANCE_SOURCE_CONFIGS.items()}
