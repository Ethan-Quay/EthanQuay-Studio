"""AI工作区的统一权限窗口与可直接发送的任务编排指引。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: agent/workspace_dialogs.py
from __future__ import annotations

import tkinter as tk
from tkinter import ttk, simpledialog, filedialog, messagebox

ORCHESTRATION_GUIDES = (
    ('普通任务编排',
     '适合单个问题修复或明确功能。填写问题现象、期望结果和现有资料，点击新建随机任务后发送下面的命令。'
     'Agent应先调查和列出实施、验证、回退步骤，实施前通过权限窗口申请具体文件。',
     '请开启任务编排，处理当前任务。先调查源码和现有记录，明确目标、影响范围、依赖、实施步骤、验收标准、验证方法和回退方式。'
     '必要信息可以从项目读取时请直接调查。告诉我在Studio中应如何操作，需要我提供什么资料或批准哪些具体文件。'
     '条件具备后调用request_permissions申请实施权限并继续执行，持续核对验证结果和证据，最后列出待人工验收项。'),
    ('系统性任务编排',
     '适合跨模块需求或完整专项。将总目标、涉及模块、输入资料和交付要求补充到命令末尾。'
     'Agent应输出依赖关系和阶段计划，并为可执行子任务创建记录。工程师选择当前子任务进行关联和授权。',
     '请一键开启系统性任务编排，以当前任务为总目标，先调查架构、接口、现有计划、问题与测试证据。'
     '将工作分解为有依赖顺序的子任务，列出每项的输入、允许修改文件、产出、验收标准、必要验证条件、风险、回退和前置任务。'
     '按里程碑组织并标出当前可执行项与缺口，调用create_task为需要执行的子任务创建调查记录，在目标中写明总任务及前置编号。'
     '告诉我如何关联当前子任务、如何批准文件权限，以及继续下一项应发送的命令。逐项完成实施与验证并回报实际状态。'),
    ('已有流程编排',
     '适合巡检或已登记Skill。可点击打开流程编排查看现有入口，也可让Agent发现并运行可用流程。',
     '请查看studio_workflow的catalog，告诉我当前可用的巡检和Skill流程、所需输入与操作方式。'
     '针对当前目标选择已准入流程，说明方案后按工具要求启动。启动后查询status到结束，再读取report，报告真实结果、证据和需要工程师处理的事项。'),
)


from workspace_delete import deletion_snapshot


class PermissionDialog(simpledialog.Dialog):
    """外部读取、工程写入和单文件删除共用窗口，明确用途、文件范围及会话有效期。"""

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 __init__。
    def __init__(self, parent, proposal, is_active=None):
        """只在主线程创建窗口，后台请求失效时自动取消。"""
        self.proposal = proposal
        self.is_active = is_active
        self._poll = None
        self._grab_retry = None
        super().__init__(parent, '权限申请 / 升级')

    # 来源比对定位到 wait_visibility，项目维护署名为阙华庭（Quehuating）。
    def wait_visibility(self, window=None):
        """刷新窗口映射的空闲事件，不在simpledialog构造期间嵌套可重入等待。"""
        if self.winfo_exists():
            self.update_idletasks()

    # 来源比对定位到 grab_set，项目维护署名为阙华庭（Quehuating）。
    def grab_set(self):
        """另一个系统模态窗口持有grab时保留本窗并重试，不降级放行底层页面。"""
        try:
            return super().grab_set()
        except tk.TclError as error:
            if 'another application has grab' not in str(error).casefold():
                if self.winfo_exists():
                    self.cancel()
                return None
            if self.winfo_exists() and self._grab_retry is None:
                self._grab_retry = self.after(100, self._retry_grab)
            return None

    # 来源比对定位到 _retry_grab，项目维护署名为阙华庭（Quehuating）。
    def _retry_grab(self):
        """等待已占用的系统模态释放；关闭或过期申请由既有取消轮询关闭。"""
        self._grab_retry = None
        if self.winfo_exists():
            self.grab_set()

    # 阙华庭（Quehuating）维护核对点，关联实现 body。
    def body(self, master):
        """展示具体文件与必要条件，工程师可编辑后批准或取消。"""
        master.columnconfigure(0, weight=1)
        ttk.Label(master, text='授权仅在当前Studio会话有效，可随时撤销。关闭Studio后需重新申请。', wraplength=660).grid(sticky='w')
        self.mode = tk.StringVar(self, value=self.proposal.get('mode', 'read_external'))
        modes = ttk.Frame(master)
        modes.grid(sticky='w', pady=8)
        ttk.Radiobutton(modes, text='读取工程外文件', variable=self.mode, value='read_external', command=self._update_fields).pack(side='left')
        ttk.Radiobutton(modes, text='升级工程文件写入', variable=self.mode, value='write_project', command=self._update_fields).pack(side='left', padx=16)
        ttk.Radiobutton(modes, text='删除工程文件', variable=self.mode, value='delete_project', command=self._update_fields).pack(side='left')
        current = self.proposal.get('current', {})
        text = '当前任务  ' + (self.proposal.get('task_id') or '未关联')
        text += '\n已批准写入任务  ' + (current.get('write_task') or '无')
        external = current.get('external_files', [])
        text += '\n已批准外部文件\n' + ('\n'.join(external) if external else '无')
        ttk.Label(master, text=text, wraplength=660).grid(sticky='w')
        ttk.Label(master, text='申请文件，每行一个具体路径').grid(sticky='w', pady=(8, 0))
        self.paths = tk.Text(master, width=85, height=5, wrap='none')
        self.paths.grid(sticky='ew')
        self.paths.insert('1.0', '\n'.join(self.proposal.get('paths', [])))
        ttk.Button(master, text='选择外部文件…', command=self._choose_files).grid(sticky='w', pady=4)
        ttk.Label(master, text='用途 / 修改方案').grid(sticky='w')
        self.reason = tk.Text(master, width=85, height=3, wrap='word')
        self.reason.grid(sticky='ew')
        self.reason.insert('1.0', self.proposal.get('reason', ''))
        self.write_fields = ttk.Frame(master)
        self.write_fields.grid(sticky='ew')
        ttk.Label(self.write_fields, text='任务必要验证条件、验证方法及已具备的依据').pack(anchor='w', pady=(8, 0))
        self.verification = tk.Text(self.write_fields, width=85, height=3, wrap='word')
        self.verification.pack(fill='x')
        self.verification.insert('1.0', self.proposal.get('verification', ''))
        self.ready = tk.BooleanVar(self, value=False)
        ttk.Checkbutton(self.write_fields, text='我已核对，本次任务必要验证条件均已具备', variable=self.ready).pack(anchor='w')
        self.critical = tk.BooleanVar(self, value=self.proposal.get('critical', False))
        ttk.Checkbutton(self.write_fields, text='涉及关键变更，需要设计审核和独立审查', variable=self.critical).pack(anchor='w')
        self.review = tk.BooleanVar(self, value=False)
        ttk.Checkbutton(self.write_fields, text='关键变更的独立审查能力已具备，依据已填入上方说明', variable=self.review).pack(anchor='w')
        self.delete_fields = ttk.Frame(master)
        self.delete_fields.grid(sticky='ew')
        ttk.Label(self.delete_fields, text='删除仅批准一个具体文件、执行一次。文件变化后需重新申请。删除前保存原始字节备份，可通过恢复备份找回。', wraplength=660).pack(anchor='w', pady=8)
        self.delete_confirmed = tk.BooleanVar(self, value=False)
        ttk.Checkbutton(self.delete_fields, text='我确认允许Agent删除上方指定的一个工程文件', variable=self.delete_confirmed).pack(anchor='w')
        ttk.Label(master, text='批准读取后，所选文件内容将通过当前模型服务发送给Agent。写入会保存备份，并继续检查任务范围和风险。', wraplength=660).grid(sticky='w', pady=8)
        self._update_fields()
        if self.is_active:
            self.bind('<Visibility>', self._start_active_poll, add='+')
        return self.paths

    # 阙华庭（Quehuating）维护核对点，关联实现 _start_active_poll。
    def _start_active_poll(self, event=None):
        """等权限窗口实际显示后再轮询，避免在 wait_visibility 中提前销毁。"""
        if self.is_active and self._poll is None and self.winfo_viewable():
            self._poll = self.after(100, self._check_active)

    # 阙华庭（Quehuating）维护核对点，关联实现 _update_fields。
    def _update_fields(self):
        """按申请类别显示实施条件，切换类别清除删除确认。"""
        self.delete_confirmed.set(False)
        if self.mode.get() == 'write_project':
            self.write_fields.grid()
        else:
            self.write_fields.grid_remove()
        if self.mode.get() == 'delete_project':
            self.delete_fields.grid()
        else:
            self.delete_fields.grid_remove()

    # 阙华庭（Quehuating）维护核对点，关联实现 _choose_files。
    def _choose_files(self):
        """由工程师选定具体外部文件，保留已有申请路径。"""
        selected = filedialog.askopenfilenames(parent=self, title='选择允许Agent读取的外部文件')
        if selected:
            self.mode.set('read_external')
            self._update_fields()
            current = self.paths.get('1.0', 'end').strip()
            self.paths.insert('end-1c', ('\n' if current else '') + '\n'.join(selected))

    # 阙华庭（Quehuating）维护核对点，关联实现 _check_active。
    def _check_active(self):
        """停止、关闭或超时后取消窗口，防止迟到批准生效。"""
        if not self.is_active():
            self.cancel()
            return
        self._poll = self.after(100, self._check_active)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 buttonbox。
    def buttonbox(self):
        """使用明确的批准和取消按钮。"""
        box = ttk.Frame(self)
        ttk.Button(box, text='批准本次申请', command=self.ok).pack(side='left', padx=8, pady=8)
        ttk.Button(box, text='取消', command=self.cancel).pack(side='left', padx=8, pady=8)
        box.pack()
        self.bind('<Escape>', self.cancel)

    # 来源比对定位到 validate，项目维护署名为阙华庭（Quehuating）。
    def validate(self):
        """批准前核对文件、用途和必要验证条件。"""
        paths = [line.strip() for line in self.paths.get('1.0', 'end').splitlines() if line.strip()]
        reason = self.reason.get('1.0', 'end').strip()
        verification = self.verification.get('1.0', 'end').strip()
        error = ''
        if not paths or not reason:
            error = '请填写具体文件路径和用途'
        elif self.mode.get() == 'write_project':
            if not self.proposal.get('task_id'):
                error = '请先点击新建随机任务或关联任务'
            elif not verification or not self.ready.get():
                error = '请核实必要验证条件，填写依据并勾选确认'
            elif self.critical.get() and not self.review.get():
                error = '请核实独立审查能力，并在验证条件中填写依据'
        delete_snapshot = None
        if not error and self.mode.get() == 'delete_project':
            if len(paths) != 1 or not self.delete_confirmed.get():
                error = '删除须指定一个工程普通文件，并勾选删除确认'
            else:
                try:
                    delete_snapshot = deletion_snapshot(self.proposal['root'], paths[0])
                    proposed = self.proposal.get('delete_snapshot')
                    if proposed is not None and proposed != delete_snapshot:
                        raise ValueError('删除路径或文件自申请后已变化，请取消并重新申请')
                    if not messagebox.askyesno('确认删除文件',
                            '允许Agent删除此文件一次？\n\n' + str(self.proposal['root']) + '\n' + delete_snapshot['path'] +
                            '\n\n用途\n' + reason + '\n\n删除前保存可恢复备份。', parent=self, default='no'):
                        return False
                except (OSError, ValueError, KeyError) as exc:
                    error = str(exc)
        if self.is_active and not self.is_active():
            error = '申请已停止或过期'
        if error:
            messagebox.showwarning('权限申请', error, parent=self)
            return False
        self.result = {'mode': self.mode.get(), 'paths': paths, 'reason': reason, 'verification': verification,
                       'critical': self.critical.get(), 'review_available': self.review.get(),
                       'delete_confirmed': self.delete_confirmed.get(), 'delete_snapshot': delete_snapshot}
        return True

    # 阙华庭（Quehuating）维护核对点，关联实现 cancel。
    def cancel(self, event=None):
        """取消活性/抓取重试并释放窗口，批准结果由simpledialog.ok保留。"""
        for job_name in ('_poll', '_grab_retry'):
            job = getattr(self, job_name, None)
            if job is not None:
                try:
                    self.after_cancel(job)
                except tk.TclError:
                    pass
                setattr(self, job_name, None)
        super().cancel(event)


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 show_orchestration_guide。
def show_orchestration_guide(parent, insert_command, open_workflow):
    """提供操作步骤、完整命令及填入当前输入框的入口。"""
    dialog = tk.Toplevel(parent)
    dialog.title('任务编排指引')
    dialog.geometry('780x580')
    notebook = ttk.Notebook(dialog)
    notebook.pack(fill='both', expand=True, padx=12, pady=12)
    for title, instructions, command in ORCHESTRATION_GUIDES:
        page = ttk.Frame(notebook, padding=12)
        notebook.add(page, text=title)
        ttk.Label(page, text=instructions, wraplength=700).pack(fill='x', pady=(0, 12))
        text = tk.Text(page, wrap='word', height=14)
        text.insert('1.0', command)
        text.configure(state='disabled')
        text.pack(fill='both', expand=True)
        actions = ttk.Frame(page)
        actions.pack(fill='x', pady=10)
        ttk.Button(actions, text='填入输入框', command=lambda value=command: insert_command(value)).pack(side='left')
        ttk.Button(actions, text='复制命令', command=lambda value=command: _copy_command(dialog, value)).pack(side='left', padx=8)
    ttk.Button(dialog, text='打开流程编排', command=open_workflow).pack(pady=(0, 12))
    return dialog


# 阙华庭（Quehuating）维护核对点，关联实现 _copy_command。
def _copy_command(dialog, value):
    """复制完整指令供工程师补充目标或在其他会话使用。"""
    dialog.clipboard_clear()
    dialog.clipboard_append(value)
