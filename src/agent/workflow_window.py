"""Studio只读流程控制窗口；AI协作草稿，责任工程师待确认。

手动启动、停止与恢复，本地查看逐步证据。轮询仅访问本地记录，不发模型请求。
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: agent/workflow_window.py
from __future__ import annotations
import json
import tkinter as tk
from tkinter import ttk, messagebox
from workflow_runner import catalog, is_full_manual_plan, report_markdown
from markdown_view import render_markdown


class WorkflowWindow(tk.Toplevel):
    """在单个项目范围查看在制任务与历史结果，允许中断后显式恢复。"""

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 __init__。
    def __init__(self, parent, service, project_id=None, session_id='', task_id=''):
        """绑定既有服务与当前上下文；关闭窗口只停止轮询，停止任务使用明确按钮。"""
        super().__init__(parent)
        self.title('受限流程 · 本地执行与证据')
        self.geometry('960x680')
        self.service = service
        self.project_id = project_id
        self.session_id, self.task_id = session_id, task_id
        self._timer = None
        self._ids = []
        self._selected = ''
        self._last_report = None
        self._closed = False
        self._catalog = catalog(service.store.public_root)
        self._input_schema = {}
        self._input_vars = {}
        self._input_options = {}
        self._form_run_id = ''
        self._initial_selection = True
        self.protocol('WM_DELETE_WINDOW', self.destroy)
        bar = ttk.Frame(self)
        bar.pack(fill='x', padx=8, pady=8)
        ttk.Label(bar, text='固定只读步骤 · 不调用模型 · 不代表算法/硬件验收').pack(anchor='w')
        ttk.Label(bar, text='绑定项目：' + (self.project_id or '未分组')).pack(anchor='w')
        self.kind = ttk.Combobox(bar, state='readonly', values=[row['title'] for row in self._catalog], width=38)
        self.kind.current(0)
        self.kind.bind('<<ComboboxSelected>>', self._choose_kind)
        self.kind.pack(side='left', pady=6)
        self.start_button = ttk.Button(bar, text='启动流程', command=self._start)
        self.start_button.pack(side='left', padx=5)
        self.resume_button = ttk.Button(bar, text='恢复所选', command=self._resume)
        self.resume_button.pack(side='left', padx=5)
        self.stop_button = ttk.Button(bar, text='停止所选', command=self._cancel)
        self.stop_button.pack(side='left', padx=5)
        ttk.Button(bar, text='复制报告', command=self._copy).pack(side='left', padx=5)
        self.input_frame = ttk.LabelFrame(self, text='流程输入 · 任务：' + (self.task_id or '未绑定，请先在会话中绑定真实任务'))
        self.input_frame.pack(fill='x', padx=8, pady=4)
        self._draw_inputs({})
        self.status_label = ttk.Label(self, text='仅本地保存；重启后不会自动运行')
        self.status_label.pack(fill='x', padx=8)
        pane = ttk.Panedwindow(self, orient='horizontal')
        pane.pack(fill='both', expand=True, padx=8, pady=8)
        self.listing = tk.Listbox(pane, exportselection=False, width=32)
        pane.add(self.listing, weight=1)
        self.listing.bind('<<ListboxSelect>>', self._select)
        frame = ttk.Frame(pane)
        pane.add(frame, weight=3)
        scroll = ttk.Scrollbar(frame)
        scroll.pack(side='right', fill='y')
        self.detail = tk.Text(frame, wrap='word', yscrollcommand=scroll.set, state='disabled')
        self.detail.pack(fill='both', expand=True)
        scroll.configure(command=self.detail.yview)
        self._daily_mode = False
        self._inspection_report = None
        self._animation = True
        self._inspection_tick = 0
        extra = ttk.Frame(self)
        extra.pack(fill='x', padx=8, pady=4)
        ttk.Button(extra, text='开始本人巡检（0模型调用）', command=self._start_inspection).pack(side='left')
        ttk.Button(extra, text='巡检日报', command=self._show_daily).pack(side='left', padx=4)
        ttk.Button(extra, text='导出巡检日报', command=self._export_daily).pack(side='left')
        self._animation_button = ttk.Button(extra, text='关闭灯光动画', command=self._toggle_animation)
        self._animation_button.pack(side='left', padx=4)
        self.inspection_lamp = ttk.Label(self, text='● 尚未巡检', foreground='#d97706')
        self.inspection_lamp.pack(fill='x', padx=8, pady=4)
        self._refresh()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _context。
    def _context(self):
        """给新流程绑定窗口打开时的项目/会话/任务，避免切换项目后串用。"""
        return {'project_id': self.project_id or '', 'session_id': self.session_id, 'task_id': self.task_id}

    # 阙华庭（Quehuating）维护核对点，关联实现 select_skill。
    def select_skill(self, skill_id):
        """从目录跳转到指定Skill的输入表单，不产生执行副作用。"""
        for index, row in enumerate(self._catalog):
            if row.get('skill_id') == skill_id:
                self.kind.current(index)
                self._choose_kind()
                self.lift()
                return
        raise ValueError('执行目录中未找到该Skill；请刷新目录')

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _choose_kind。
    def _choose_kind(self, event=None):
        """只在用户改变流程选择时重建输入，定时刷新保留尚未提交的编辑。"""
        index = self.kind.current()
        if index >= 0:
            self._form_run_id = ''
            self._selected = ''
            self.listing.selection_clear(0, 'end')
            self.start_button.configure(state='normal')
            self.input_frame.configure(text='流程输入 · 当前会话任务：' + (self.task_id or '未绑定'))
            self._draw_inputs(self._catalog[index].get('input_schema', {}))
            self._daily_mode = False
            self._show_record()

    # 阙华庭（Quehuating）维护核对点，关联实现 _draw_inputs。
    def _draw_inputs(self, schema, values=None, locked=False):
        """按声明创建枚举、布尔和文本控件；已尝试步骤的输入仅供查看。"""
        for child in self.input_frame.winfo_children():
            child.destroy()
        self._input_schema, self._input_vars, self._input_options = schema, {}, {}
        values = values or {}
        if not schema:
            ttk.Label(self.input_frame, text='此流程无需额外输入。').grid(row=0, column=0, sticky='w', padx=6, pady=4)
        for index, (name, spec) in enumerate(schema.items()):
            label = spec['label'] + (' *' if spec['required'] else '')
            ttk.Label(self.input_frame, text=label).grid(row=index, column=0, sticky='w', padx=6, pady=3)
            choices = spec.get('enum', [True, False] if spec['type'] == 'boolean' else None)
            value = values.get(name, spec.get('default', ''))
            shown = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
            variable = tk.StringVar(self, value=shown)
            self._input_vars[name] = variable
            if choices is not None:
                options = {v if isinstance(v, str) else json.dumps(v, ensure_ascii=False): v for v in choices}
                self._input_options[name] = options
                widget = ttk.Combobox(self.input_frame, textvariable=variable, values=[''] + list(options),
                                      state='disabled' if locked else 'readonly', width=34)
            else:
                widget = ttk.Entry(self.input_frame, textvariable=variable, state='disabled' if locked else 'normal', width=36)
            widget.grid(row=index, column=1, sticky='ew', padx=6, pady=3)
            bounds = ' · '.join(f'{key}={spec[key]}' for key in ('minimum', 'maximum') if key in spec)
            ttk.Label(self.input_frame, text=spec['type'] + (' · ' + bounds if bounds else '')).grid(row=index, column=2, sticky='w')
        self.input_frame.columnconfigure(1, weight=1)

    # 来源比对定位到 _collect_inputs，项目维护署名为阙华庭（Quehuating）。
    def _collect_inputs(self):
        """收集显式输入并保留类型；空项由执行器标为等待输入。"""
        from skill_execution import _input_value
        values = {}
        for name, variable in self._input_vars.items():
            raw = variable.get()
            if raw == '':
                continue
            spec = self._input_schema[name]
            try:
                if name in self._input_options:
                    value = self._input_options[name][raw]
                elif spec['type'] == 'string':
                    value = raw
                else:
                    value = json.loads(raw)
                values[name] = _input_value(value, spec)
            except (ValueError, KeyError, TypeError) as exc:
                raise ValueError(spec['label'] + '：输入类型或范围不正确') from exc
        return values

    # 来源比对定位到 _prepare_record_inputs，项目维护署名为阙华庭（Quehuating）。
    def _prepare_record_inputs(self):
        """显式选中历史时恢复其输入快照，避免轮询重置用户编辑。"""
        record = self.service.status(self._selected, project_id=self.project_id)
        plan = record['plan']
        schema, values = {}, {}
        if plan['kind'] == 'skill':
            from skill_execution import parse_manifest
            schema = parse_manifest(plan['skill']['manifest_text'])['inputs']
            values = plan['inputs']['skill_inputs']
        index = next((index for index, row in enumerate(self._catalog)
                      if row['kind'] == plan['kind'] and (plan['kind'] != 'skill'
                      or row.get('skill_id') == plan['inputs']['skill_id'])), None)
        if index is None:
            self.kind.set(plan['title'] + '（仅历史）')
        else:
            self.kind.current(index)
        self.start_button.configure(state='disabled' if index is None else 'normal')
        self.input_frame.configure(text='流程输入 · 历史记录任务：' + (record['task_id'] or '未绑定'))
        self._form_run_id = self._selected
        self._draw_inputs(schema, values, locked=any(step['attempts'] for step in record['steps']))

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _start。
    def _start(self):
        """用所选声明与输入创建流程，缺输入和待准入保持可见等待状态。"""
        index = self.kind.current()
        if index < 0:
            return
        row = self._catalog[index]
        arguments = {'kind': row['kind']}
        try:
            if row['kind'] == 'skill':
                arguments.update(skill_id=row['skill_id'], skill_inputs=self._collect_inputs())
            result = self._launch_from_click(**arguments)
            self._action_result(result)
            if result.get('id'):
                self._prepare_record_inputs()
        except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
            self._action_result({'success': False, 'error': str(exc)})

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _resume。
    def _resume(self):
        """显式恢复并重新核验准入；已完成步骤不重复调用。"""
        if self._selected:
            try:
                if self._form_run_id != self._selected:
                    self._prepare_record_inputs()
                record = self.service.status(self._selected, project_id=self.project_id)
                arguments = {'run_id': self._selected, 'session_id': record['session_id'],
                             'task_id': record['task_id'] or self.task_id}
                if record['plan']['kind'] == 'skill':
                    arguments['skill_inputs'] = self._collect_inputs()
                result = self._launch_from_click(**arguments)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                result = {'success': False, 'error': str(exc)}
            self._action_result(result)

    # 阙华庭（Quehuating）维护核对点，关联实现 _cancel。
    def _cancel(self):
        """请求停止当前只读流程，提示当前工具返回后生效。"""
        if self._selected:
            self._action_result(self.service.cancel(self._selected))

    # 阙华庭（Quehuating）维护核对点，关联实现 _action_result。
    def _action_result(self, result):
        """呈现失败、受理或停止请求；accepted只显示执行中，不显示完成。"""
        if not result.get('success'):
            messagebox.showerror('流程未执行', result.get('error', '未知错误'), parent=self)
        else:
            self._selected = result.get('id', self._selected)
            self.status_label.configure(text=result.get('error') or result.get('message') or ('已受理，等待步骤结果' if result.get('accepted') else '状态：' + result.get('status', '')))
        self._refresh(schedule=False)

    # 来源比对定位到 _select，项目维护署名为阙华庭（Quehuating）。
    def _select(self, event=None):
        """选择历史记录并按真实步骤生成报告，不触发任何执行。"""
        self._daily_mode = False
        chosen = self.listing.curselection()
        if chosen:
            self._selected = self._ids[chosen[0]]
        try:
            if self._selected and self._form_run_id != self._selected:
                self._prepare_record_inputs()
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.status_label.configure(text='输入快照不可读取：' + str(exc))
        self._show_record()

    # 阙华庭（Quehuating）维护核对点，关联实现 _show_record。
    def _show_record(self):
        """显示成功、失败和中断证据；损坏记录保持错误，不当成空历史。"""
        text = '选择一条本地流程查看逐步证据。'
        state = ''
        vehicle_result = False
        reason = ''
        if self._selected:
            try:
                record = self.service.status(self._selected, project_id=self.project_id)
                text, state = report_markdown(record), record['status']
                reason = record.get('error', '')
                vehicle_result = record['plan']['kind'] == 'vehicle_intake' and state == 'passed'
                if record['plan']['kind'] == 'manual_inspection' and not is_full_manual_plan(record['plan']):
                    state = 'partial'
            except (OSError, ValueError, KeyError, TypeError) as exc:
                text, state = '记录不可读取：' + str(exc), 'corrupt'
        self.resume_button.configure(state='normal' if state in ('pending', 'failed', 'cancelled', 'interrupted', 'waiting_input', 'waiting_approval') else 'disabled')
        self.stop_button.configure(state='normal' if state == 'running' else 'disabled')
        if text != self._last_report:
            self._last_report = text
            self.detail.configure(state='normal')
            self.detail.delete('1.0', 'end')
            render_markdown(self.detail, text)
            self.detail.configure(state='disabled')
        if self._selected:
            shown = '核对完成，初始化资料待补齐' if vehicle_result else state
            self.status_label.configure(text='所选状态：' + shown + (' · ' + reason if reason else '') + ' · 结果仅本地保存')

    # 阙华庭（Quehuating）维护核对点，关联实现 _refresh。
    def _refresh(self, schedule=True):
        """在Tk主线程定期刷新本地状态；窗口关闭后不再安排回调。"""
        if self._closed:
            return
        try:
            rows = self.service.store.list_runs(self.project_id)
            self.listing.delete(0, 'end')
            self._ids = []
            visible = []
            for row in rows:
                if row['status'] == 'corrupt':
                    visible.append(row)
                    continue
                try:
                    if row['status'] in ('pending', 'running'):
                        row = self.service.status(row['id'], project_id=self.project_id)
                except (OSError, ValueError, KeyError, TypeError):
                    visible.append({'status': 'corrupt'})
                    continue
                visible.append(row)
                self._ids.append(row['id'])
                status = row['status']
                if status == 'passed' and row['plan']['kind'] == 'vehicle_intake':
                    status = '资料待补齐'
                self.listing.insert('end', status + ' · ' + row['plan']['title'])
            if self._initial_selection:
                self._initial_selection = False
                if self._ids:
                    self._selected = self._ids[0]
                    self._prepare_record_inputs()
            if self._selected in self._ids:
                self.listing.selection_set(self._ids.index(self._selected))
            from inspection_report import summarize
            self._inspection_report = summarize(visible, self.project_id or '')
            self._update_inspection_lamp()
            if self._daily_mode:
                self._show_daily()
            else:
                self._show_record()
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self._inspection_report = None
            self.inspection_lamp.configure(text='● 巡检：读取失败', foreground='#dc2626')
            self.status_label.configure(text='流程历史读取失败：' + str(exc))
        if schedule:
            self._timer = self.after(400, self._refresh)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _launch_from_click。
    def _launch_from_click(self, **arguments):
        """由按钮启动；历史续跑保留原绑定，模型工具不能传入手动准入标识。"""
        try:
            context = {**self._context(), **arguments}
            return self.service.launch(**context, user_initiated=True)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
            return {'success': False, 'error': str(exc)}

    # 来源比对定位到 _start_inspection，项目维护署名为阙华庭（Quehuating）。
    def _start_inspection(self):
        """本人显式点击后新建固定16步巡检；已有运行由共享服务拒绝重复启动。"""
        self._daily_mode = False
        self._action_result(self._launch_from_click(kind='manual_inspection'))

    # 阙华庭（Quehuating）维护核对点，关联实现 _toggle_animation。
    def _toggle_animation(self):
        """关闭动画仍保留灯色、状态、时间和日报详情。"""
        self._animation = not self._animation
        self._animation_button.configure(text='关闭灯光动画' if self._animation else '开启灯光动画')
        self._update_inspection_lamp()

    # 阙华庭（Quehuating）维护核对点，关联实现 _update_inspection_lamp。
    def _update_inspection_lamp(self):
        """主线程更新可见的软件检查状态；不会把业务未知标为通过。"""
        report = self._inspection_report
        if report is None:
            return
        self._inspection_tick += 1
        phase = self._inspection_tick // (3 if report['blink'] == 'slow' else 1)
        visible = not self._animation or report['blink'] == 'steady' or phase % 2 == 0
        color = {'green': '#16a34a', 'yellow': '#d97706', 'red': '#dc2626'}[report['lamp']]
        text = '● 巡检：' + report['status'] + ' · ' + (report['observed_at'] or '尚未开始') + ' · 详见巡检日报'
        self.inspection_lamp.configure(text=text, foreground=color if visible else '#64748b')

    # 阙华庭（Quehuating）维护核对点，关联实现 _show_daily。
    def _show_daily(self):
        """显示同源本地日报和去重建议；不执行模型、工具或文件写入。"""
        from inspection_report import markdown_report
        self._daily_mode = True
        if self._inspection_report is None:
            return
        text = markdown_report(self._inspection_report)
        if text != self._last_report:
            self._last_report = text
            self.detail.configure(state='normal')
            self.detail.delete('1.0', 'end')
            render_markdown(self.detail, text)
            self.detail.configure(state='disabled')
        self.status_label.configure(text='本地巡检日报 · 仅软件检查 · 不代表业务验收')

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _export_daily。
    def _export_daily(self):
        """用户点击后导出当前项目巡检日报；失败在窗口中明确显示。"""
        from inspection_report import export_report
        if self._inspection_report is None:
            return
        try:
            target = export_report(self.service.store.directory, self._inspection_report)
            self.status_label.configure(text='巡检日报已导出：' + str(target))
        except (OSError, ValueError, TypeError, KeyError) as exc:
            messagebox.showerror('巡检日报导出失败', str(exc), parent=self)

    # 阙华庭（Quehuating）维护核对点，关联实现 _copy。
    def _copy(self):
        """复制当前报告原始Markdown，便于粘贴到本地问题单。"""
        if self._last_report:
            self.clipboard_clear()
            self.clipboard_append(self._last_report)

    # 来源比对定位到 destroy，项目维护署名为阙华庭（Quehuating）。
    def destroy(self):
        """停止本窗口轮询；后台任务由工作区关闭或停止按钮负责取消。"""
        if self._closed:
            return
        self._closed = True
        if self._timer is not None:
            self.after_cancel(self._timer)
            self._timer = None
        super().destroy()
