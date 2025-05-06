"""EthanQuay/ETHANQUAY/PublicTarget Studio M3a — 00 AI协作工作区页（Studio Tk 页签，置顶）。

做什么：在 Studio notebook 的第 0 位置插入 AI 协作工作区，提供会话制对话界面：
  - 左侧项目与会话列表（新建/切换/移动/重命名/删除）
  - 右侧对话区（流式输出、工具调用展示）
  - 底部输入框与发送/停止按钮
  - 顶部上下文条（当前任务、模型、宪法维护状态）

为何：AI 完全替代软件工程师写代码，工程师需要一个与 AI 对话并查看执行结果的界面。
      Claude Code 负责与工程师一起维护 Public Studio 宪法，EthanQuay/ETHANQUAY/PublicTarget Studio Agent 负责执行项目开发。

在哪看效果：Studio 启动后左侧导航第 00 项"AI协作工作区"，notebook 第 0 页签。

想改什么：
  - 切换默认模型：修改 _DEFAULT_MODEL 常量
  - 修改上下文注入（系统提示词）：修改 _build_system_prompt()
  - 添加工具调用：在 relay_client.py 的 stream_chat 传入 tools 参数后，在此处解析 tool_calls
  - 修改布局比例：修改 _left_width 与 PanedWindow sash 位置
  - 未配置时首次进入自动弹设置窗：_on_page_mapped()；提示文字 _FIRST_CONFIG_HINT
  - 设置窗"获取模型""导入CC Switch"：_open_model_settings() 内 fetch_models()/import_into_form()
  - 思考模式与强度：_request_model() 与 _EFFORT_LABELS；图片附件：_attach_paths()/_on_input_paste()
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: agent/ai_workspace_page.py
from __future__ import annotations

import json
import os
import queue
import time
import threading
import tkinter as tk
from tkinter import ttk, simpledialog, messagebox, filedialog
from pathlib import Path

from app_identity import APP_NAME
from relay_client import (DEFAULT_MODEL, DEFAULT_AGENT_ROUNDS, DEFAULT_PROTOCOL, PROTOCOL_CHAT_COMPLETIONS,
                          PROTOCOL_RESPONSES, REASONING_EFFORTS, RelayClient, RelayConfigError,
                          import_from_cc_switch)
from session_store import SessionStore, Session
from file_input import FILE_TYPES, MAX_FILES_PER_MESSAGE, load_file
from file_drop import FileDropTarget
from session_handoff import handoff_context
from agent_tools import TOOL_SCHEMAS, TOOL_REGISTRY
from write_scope import task_write_scope, preview_backup, restore_backup
from workspace_tasks import create_task
from task_storage import migrate_legacy_adhoc_tasks
from workspace_permissions import (SessionPermissions, bind_permission_tools,
                                   apply_approved_permissions, permission_proposal, PERMISSION_SCHEMA, CREATE_TASK_SCHEMA, DELETE_FILE_SCHEMA)
from workspace_dialogs import PermissionDialog, show_orchestration_guide
from context_budget import ContextAssembler, DEFAULT_INPUT_BUDGET, EVIDENCE_SCHEMA, validate_budget
from context_router import prompt_context
from agent_tools import tool_route_task_context
from studio_bridge import bind_studio
from repo_map import get_repo_map
from markdown_view import render_markdown, parse_flowchart
from image_input import (IMAGE_FILE_TYPES, MAX_IMAGES_PER_MESSAGE, MAX_TOTAL_IMAGE_BYTES,
                         ClipboardBusyError, ImageInputError, format_size, load_image_file,
                         prepare_image, read_clipboard)

# 默认模型（工程师可在界面切换）
_DEFAULT_MODEL = DEFAULT_MODEL   # 'gpt-6.1-sol'
_PROTOCOL_LABELS = {
    PROTOCOL_CHAT_COMPLETIONS: 'Chat Completions（默认）',
    PROTOCOL_RESPONSES: 'Responses API',
}
_PROTOCOL_VALUES = {label: protocol for protocol, label in _PROTOCOL_LABELS.items()}
# 思考强度下拉：显示文字 → 请求值；"默认"不发送任何思考参数
_EFFORT_LABELS = {'': '默认', **{effort: {'low': '低', 'medium': '中', 'high': '高'}.get(effort, effort)
                               for effort in REASONING_EFFORTS}}
_EFFORT_VALUES = {label: effort for effort, label in _EFFORT_LABELS.items()}
_FIRST_CONFIG_HINT = ('尚未配置模型服务：填写API基础URL、Key和模型ID后点"应用设置"；'
                      '也可点"导入CC Switch"读取本机配置，再点"获取模型"选择服务端模型。')

# 系统提示词前缀（详细的 Public Studio 上下文由 _build_system_prompt 注入）
_PUBLIC_INTRO = (
    '你是 EthanQuay/ETHANQUAY/PublicTarget Studio 内置的 AI 工程助手，协助工程师调查、实施与验证；关键决策和最终验收由工程师负责。\n'
    '当前仓库由用户在Studio中选择，可以是任意软件项目、语言和构建系统。先读取项目实际文件与规则，再按该项目适用的协作约束工作。\n\n'
    '## 工作方法论（每次接到需求必须按此流程）\n\n'
    '1. 无任务也可直接调查；已关联任务时read_task_record确认范围。临时问题提示点击新建随机任务。\n'
    '2. read_file / search_code —— 读相关文件，理解现有实现，确认影响范围\n'
    '3. 提出具体方案（改哪里、改成什么）\n'
    '4. 写入缺权限时request_permissions申请write_project，填写具体文件、方案和验证条件；批准后write_file。外部读取申请read_external。删除使用delete_file(path, reason)，会打开同一权限窗口逐文件确认，delete_project仅一次有效；写入批准不含删除。\n'
    '用户要求编排时给出可执行任务、依赖、验证、回退和工程师操作，获得创建要求后用create_task生成记录；已有流程用studio_workflow。\n'
    '用户提出EthanQuay/ETHANQUAY车型、车型初始化、车型部署或探头安装参数等专用需求时，才使用对应车型流程和门禁；普通软件项目不得套用不存在的车型约束。\n'
    '5. run_public_check("check_code") —— 验证改动符合代码规范\n'
    '6. 总结：做什么 / 为何 / 在哪看效果 / 想改哪里\n\n'
    '## Studio 页面工具调用规则\n\n'
    '- 先studio_capabilities发现动作参数，再inspect→operate→inspect闭环；详细规则从Public Studio每次加载如下。\n'
    '- 不猜测动作、变量或单位；accepted只是受理，必须核对终态和证据；失败不得宣称完成。\n\n'
    '## 核心约束\n\n'
    '- 只在任务 allow_modifications 范围内修改文件；范围外须说明并等工程师确认\n'
    '- 固件源码、生成文件、凭据和本机状态按实际项目规则评估风险，不假定任意仓库都具有相同目录约定\n'
    '- 每次修改必须先读原文件，不能盲改\n'
    '- 不提交、不推送、不安装未批准的依赖、不连接硬件\n'
    '- check_code 失败时自我修正，不要交给工程师去手动改\n'
    '- context_compacted 表示工具正文已压缩；依赖正文细节时须调用read_tool_evidence按引用取回，预览不能作为完整证据\n'
)


from project_context import workspace
_STUDIO_RULES_PATH = workspace() / 'metadata/prompts/Studio工具调用.md'


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _load_studio_rules。
def _load_studio_rules() -> str:
    """读取本次请求的Public Studio页面规则；缺失/超长明确失败，禁止静默截掉关键约束。"""
    text = _STUDIO_RULES_PATH.read_text(encoding='utf-8-sig')
    if not text.strip() or len(text) > 6000:
        raise ValueError('Studio工具调用规则为空或超过6000字符，请修复Public Studio规则文件')
    return text


# 阙华庭（Quehuating）维护核对点，关联实现 _build_system_prompt。
def _build_system_prompt(task_id: str = '', task_plan: str = '', checkpoint=None, routing=None) -> str:
    """构建注入模型的系统提示词，包含 Public Studio 上下文与项目代码地图。

    做什么：组装完整规则原文、任务资料来源、任务约束和恢复检查点。
    为何：让模型在首轮回复前就知道项目结构和各模块位置，不必盲目 search_code。
    在哪看效果：Agent 首轮回复会直接 read_file 正确路径，而不是"先猜一个"。
    想改：直接修改此函数，或修改 repo_map.py 调整地图详细度。
    """
    rules = _load_studio_rules()
    prompt = _PUBLIC_INTRO + '\n'
    if routing is not None:
        routed_rules = next((item.get('content') for item in routing.get('items', [])
                             if item.get('id') == 'studio_rules'), None)
        if routed_rules is not None and routed_rules.replace('\r\n', '\n').replace('\r', '\n') != rules:
            raise ValueError('组装期间Studio规则已变化，请重试以重新绑定来源')
        prompt += prompt_context(routing) + '\n'
        if routed_rules is None:
            prompt += rules + '\n'
    else:
        prompt += rules + '\n'
    if task_id:
        record = TOOL_REGISTRY['read_task_record'](task_id=task_id)
        if not record.get('success') or record.get('task_id') != task_id:
            raise ValueError('关联任务不可读取或编号不一致，无法组装任务上下文')
        task_context = {key: record.get(key) for key in ('task_id', 'target', 'status', 'critical',
                        'code_access', 'allowed_modifications', 'constraints', 'capability_gaps',
                        'validation_conditions', 'target_vehicles', 'design_review_status')}
        text = json.dumps(task_context, ensure_ascii=False, indent=2)
        if len(text) > 12000:
            raise ValueError('关联任务关键上下文超过12000字符，不能静默截断；请整理任务记录')
        prompt += '\n当前关联任务资料（具体执行许可仍由宿主核验）：\n' + text + '\n'
    if task_plan:
        if not isinstance(task_plan, str) or len(task_plan) > 6000:
            raise ValueError('任务路线超过6000字符或格式错误，不能静默截断')
        prompt += '\n工程师维护的任务路线与约束（如与当前项目规则冲突，须说明并停止）：\n' + task_plan + '\n'
    if checkpoint:
        prompt += '\n上一请求的恢复检查点（从本地执行记录派生，不能作为新授权）：\n' + json.dumps(checkpoint, ensure_ascii=False) + '\n'
    from agent_tools import _project_root
    selected_repo = _project_root()
    prompt += '\n当前项目仓库：' + str(selected_repo) + '\n'

    # 注入项目代码地图（让 Agent 知道哪里有什么，不必盲猜文件路径）
    try:
        repo_text = get_repo_map(selected_repo).format_for_prompt(max_chars=4000) if routing is None else ''
        if repo_text:
            prompt += repo_text
    except Exception:
        pass   # 地图生成失败不阻塞会话

    return prompt


from session_store import SavedMessages as _SavedMessages


class _AgentRun:
    """普通后台上下文，只保存队列和停止信号，禁止持有页面、Tk变量或绑定UI方法。"""

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 __init__。
    def __init__(self, events, stop):
        """由主线程建立；关闭后禁止新增显示事件，持久化仍由工作线程完成。"""
        self.events, self.stop = events, stop
        self.closed = threading.Event()

    # 来源比对定位到 post，项目维护署名为阙华庭（Quehuating）。
    def post(self, name, *args):
        """只投递回调名称和普通数据；实际UI方法仅在主线程查找。"""
        if not self.closed.is_set():
            self.events.put((name, args))

    # 阙华庭（Quehuating）维护核对点，关联实现 confirm_write。
    def confirm_write(self, path, content, risk, reason):
        """排队等待本人决定；关闭、停止或120秒超时均拒绝，不能迟到执行。"""
        question = {'done': threading.Event(), 'allowed': False,
                    'deadline': time.monotonic() + 120, 'path': path, 'risk': risk, 'reason': reason}
        self.post('_confirm_worker_write', self, question)
        while not question['done'].wait(.1):
            if self.stop.is_set() or self.closed.is_set() or time.monotonic() >= question['deadline']:
                return False
        return question['allowed'] and not self.stop.is_set() and not self.closed.is_set()


    # 阙华庭（Quehuating）维护核对点，关联实现 request_permissions。
    def request_permissions(self, proposal):
        """将权限申请送往主线程，等待批准或停止、关闭、超时。"""
        question = {'done': threading.Event(), 'answer': None, 'proposal': proposal,
                    'deadline': time.monotonic() + 120}
        self.post('_confirm_worker_permissions', self, question)
        while not question['done'].wait(.1):
            if self.stop.is_set() or self.closed.is_set() or time.monotonic() >= question['deadline']:
                return None
        if self.stop.is_set() or self.closed.is_set() or time.monotonic() >= question['deadline']:
            return None
        return question['answer']


class AiWorkspacePage(ttk.Frame):
    """00 AI协作工作区页面。

    做什么：会话制 AI 对话界面，包含会话列表、对话区、输入框。
    被 engineering_ui.py 中的 add_ai_workspace_page() 调用后插入 Studio notebook 第 0 位。
    """

    # 阙华庭（Quehuating）维护核对点，关联实现 __init__。
    def __init__(self, parent, studio=None, **kwargs):
        """
        Args:
            parent: Studio 的 debug_notebook
            studio: Workbench 实例，用于读取仓库路径、任务等上下文
        """
        super().__init__(parent, **kwargs)
        self._studio     = studio
        self._studio_bridge = bind_studio(studio)
        self._store      = SessionStore()
        self._session: Session | None = None
        self._project_id = None   # None=全部，空字符串=未分组
        self._projects = []
        self._project_choices = []
        self._client: RelayClient | None = None
        self._model      = tk.StringVar(master=self, value=_DEFAULT_MODEL)
        self._protocol = tk.StringVar(master=self, value=os.environ.get('EQ_RELAY_PROTOCOL', DEFAULT_PROTOCOL))
        self._available_models = []
        self._config_dialog = None
        self._config_test_client = None
        self._models_fetch_client = None   # 设置窗"获取模型"后台请求的客户端；关闭设置窗时中断
        self._config_models = []           # 设置窗当前下拉候选（CC Switch 目录 + 服务端列表，去重）
        # 思考模式：勾选后本次请求改用思考模型，并按强度发送思考参数（"默认"不发送）
        self._thinking_model = tk.StringVar(master=self, value='')
        self._thinking_enabled = tk.BooleanVar(master=self, value=False)
        self._effort_label = tk.StringVar(master=self, value=_EFFORT_LABELS[''])
        self._pending_images: list[dict] = []   # 待发送图片：{'name','mime','data','size'}
        self._draft_generation = 0
        self._imports_pending = 0
        self._file_drop_target = None
        self._image_tag_count = 0
        self._round_budget = tk.StringVar(master=self, value=str(DEFAULT_AGENT_ROUNDS))
        self._last_run = None
        self._view_mode = tk.StringVar(master=self, value="Markdown预览")
        self._rich_widgets = []
        self._tool_result_details = {}
        self._tool_result_count = 0
        self._tool_result_window = None
        self._first_config_prompted = False
        self._first_config_job = None
        self._stop_flag  = threading.Event()
        self._streaming  = False
        self._pending_save = None
        self._worker_run = None
        self._worker_thread = None
        self._ui_events = queue.Queue()
        self._background_run = _AgentRun(self._ui_events, threading.Event())
        self._closed = False
        self._file_drop_install_job = None
        self._permission_states = {}
        self._permission_busy = None
        self._orchestration_window = None
        self._workflow_service = None
        self._workflow_window = None
        self._project_workspace_window = None
        self._project_workspace_reader = None
        self._ui_poll = self.winfo_toplevel().after(50, self._drain_ui_events)

        self._build_ui()
        self._file_drop_install_job = self.after_idle(self._install_file_drop)
        migration_notice = None
        try:
            migrated = migrate_legacy_adhoc_tasks(workspace())
            if migrated['count']:
                migration_notice = ('system', f"已将 {migrated['count']} 条Studio临时任务及其证据迁入本机Git忽略目录，任务编号和会话关联保持不变。")
        except (OSError, ValueError) as exc:
            migration_notice = ('error', '旧Studio临时任务迁移未完成，原文件保留，请先核对：' + str(exc))
        self._refresh_session_list()
        if migration_notice:
            self._append_chat(*migration_notice)
        self._try_init_client()
        # 页面真正显示（Studio 切到 00 页或窗口首次出现）时检查是否需要首次配置浮窗
        self.bind('<Map>', self._on_page_mapped, add='+')

    # ------------------------------------------------------------------ #
    # UI 构建                                                              #
    # ------------------------------------------------------------------ #

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _build_ui。
    def _build_ui(self):
        """搭建整体布局：上下文条 + 左右分栏（会话列表 | 对话区 + 输入框）。

        做什么：用 PanedWindow 分割左侧会话列表与右侧对话区。
        为何：左侧固定宽度，右侧随窗口伸缩；符合 Claude Code / Harness 对话窗口风格。
        """
        # ---- 顶部上下文条 ----
        ctx_bar = ttk.Frame(self, padding=(8, 4))
        ctx_bar.pack(side='top', fill='x')

        ttk.Label(ctx_bar, text=APP_NAME, font=('Microsoft YaHei UI', 9, 'bold')).pack(side='left', padx=(0, 12))

        # 模型选择
        ttk.Label(ctx_bar, text='模型：').pack(side='left')
        model_combo = ttk.Combobox(
            ctx_bar, textvariable=self._model, width=18,
            values=[], state='normal',
        )
        model_combo.pack(side='left', padx=(0, 12))
        self._model_combo = model_combo

        # 任务关联提示
        self._task_label = ttk.Label(ctx_bar, text='未关联任务', foreground='gray')
        self._task_label.pack(side='left', padx=(0, 12))
        ttk.Button(ctx_bar, text='关联任务', command=self._associate_task).pack(side='left', padx=(0, 8))
        ttk.Button(ctx_bar, text='任务路线', command=self._edit_task_plan).pack(side='left', padx=(0, 8))
        ttk.Button(ctx_bar, text='恢复备份', command=self._restore_backup).pack(side='left', padx=(0, 8))

        actions = ttk.Frame(self, padding=(8, 4))
        actions.pack(side='top', fill='x')
        for label, command in [('新建随机任务', self._new_random_task),
                               ('权限申请 / 升级', self._show_permissions),
                               ('撤销会话权限', self._revoke_permissions),
                               ('任务编排指引', self._show_orchestration_guide)]:
            ttk.Button(actions, text=label, command=command).pack(side='left', padx=(0, 8))

        # 宪法维护状态（Claude Code）
        ttk.Label(ctx_bar, text='宪法维护：Claude Code', foreground='#2563eb').pack(side='right', padx=8)

        # Key 状态指示
        self._key_status = ttk.Label(ctx_bar, text='⚠ 未配置中转站Key', foreground='orange')
        self._key_status.pack(side='right', padx=8)

        # 一键导入 CC Switch 配置按钮
        ttk.Button(ctx_bar, text='导入CC Switch', command=self._import_cc_switch).pack(side='right', padx=8)
        ttk.Button(ctx_bar, text='模型设置', command=self._open_model_settings).pack(side='right', padx=8)

        ttk.Separator(self, orient='horizontal').pack(fill='x')

        # ---- 主体：左右分栏 ----
        paned = ttk.PanedWindow(self, orient='horizontal')
        paned.pack(fill='both', expand=True, padx=4, pady=4)

        # 左侧：会话列表
        left = ttk.Frame(paned, width=260)
        left.pack_propagate(False)
        paned.add(left, weight=0)
        self._build_session_list(left)

        # 右侧：对话区 + 输入框
        right = ttk.Frame(paned)
        paned.add(right, weight=1)
        self._build_chat_area(right)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _build_session_list。
    def _build_session_list(self, parent):
        """左侧会话列表区域。

        做什么：显示项目筛选与历史会话，提供项目管理、会话删除及右键移动入口。
        在哪看效果：00 页左侧面板。
        """
        btn_bar = ttk.Frame(parent)
        btn_bar.pack(fill='x', padx=4, pady=(4, 2))
        ttk.Label(btn_bar, text='项目').pack(anchor='w')
        self._project_combo = ttk.Combobox(btn_bar, state='readonly')
        self._project_combo.pack(fill='x', pady=(2, 4))
        self._project_combo.bind('<<ComboboxSelected>>', self._on_project_select)
        project_buttons = ttk.Frame(btn_bar)
        project_buttons.pack(fill='x')
        ttk.Button(project_buttons, text='新建项目', width=8, command=self._new_project).pack(side='left')
        ttk.Button(project_buttons, text='重命名', width=6, command=self._rename_project).pack(side='left')
        ttk.Button(project_buttons, text='删除', width=5, command=self._delete_project).pack(side='left')
        ttk.Button(btn_bar, text='+ 新建会话', command=self._new_session).pack(fill='x', pady=(8, 0))
        ttk.Button(btn_bar, text='从选中会话续跑', command=self._new_handoff_session).pack(fill='x', pady=(4, 0))
        actions = ttk.Frame(btn_bar)
        actions.pack(fill='x', pady=(4, 0))
        ttk.Button(actions, text='重命名会话', command=self._on_session_rename).pack(side='left')
        self._delete_session_btn = ttk.Button(actions, text='删除会话', command=self._delete_session)
        self._delete_session_btn.pack(side='right')
        ttk.Label(btn_bar, text='右键会话可移动到项目', foreground='gray').pack(anchor='w', pady=(4, 0))
        ttk.Button(btn_bar, text='交付报告', command=self._show_delivery_report_menu).pack(fill='x', pady=(6, 0))
        ttk.Button(btn_bar, text='Skill目录', command=self._show_skill_catalog).pack(fill='x', pady=(4, 0))
        ttk.Button(btn_bar, text='流程 / 巡检 / 日报', command=self._show_workflow_window).pack(fill='x', pady=(4, 0))
        ttk.Button(btn_bar, text='项目总览', command=self._show_project_workspace).pack(fill='x', pady=(4, 0))

        ttk.Separator(parent, orient='horizontal').pack(fill='x', pady=2)

        list_frame = ttk.Frame(parent)
        list_frame.pack(fill='both', expand=True)

        scrollbar = ttk.Scrollbar(list_frame, orient='vertical')
        scrollbar.pack(side='right', fill='y')

        self._session_listbox = tk.Listbox(
            list_frame,
            yscrollcommand=scrollbar.set,
            selectmode='single',
            exportselection=False,
            activestyle='none',
            font=('Microsoft YaHei UI', 9),
            relief='flat',
            borderwidth=0,
            highlightthickness=0,
        )
        self._session_listbox.pack(side='left', fill='both', expand=True)
        scrollbar.configure(command=self._session_listbox.yview)
        self._session_listbox.bind('<<ListboxSelect>>', self._on_session_select)
        self._session_listbox.bind('<Double-Button-1>', self._on_session_rename)
        self._session_listbox.bind('<Button-3>', self._session_context_menu)
        self._session_listbox.bind('<Delete>', self._delete_session)

        self._session_items: list[Session] = []  # 与 listbox 行一一对应

    # 来源比对定位到 _build_chat_area，项目维护署名为阙华庭（Quehuating）。
    def _build_chat_area(self, parent):
        """右侧对话区 + 底部输入框。

        做什么：对话历史展示（只读 Text）+ 输入框 + 发送/停止按钮。
        在哪看效果：00 页右侧主体区域。
        """
        # 对话区（只读，可滚动）
        chat_frame = ttk.Frame(parent)
        chat_frame.pack(fill='both', expand=True, pady=(0, 4))

        chat_scroll = ttk.Scrollbar(chat_frame, orient='vertical')
        chat_scroll.pack(side='right', fill='y')

        self._chat_text = tk.Text(
            chat_frame,
            yscrollcommand=chat_scroll.set,
            state='disabled',
            wrap='word',
            font=('Microsoft YaHei UI', 10),
            relief='flat',
            padx=12, pady=8,
            spacing1=4, spacing3=4,
        )
        self._chat_text.pack(side='left', fill='both', expand=True)
        chat_scroll.configure(command=self._chat_text.yview)

        # 文字样式——CLI纯文本风格，无气泡色块
        # 用户消息：正常字号，深色文字
        self._chat_text.tag_configure(
            'user_prefix',
            foreground='#2563eb',
            font=('Microsoft YaHei UI', 10, 'bold'),
            spacing1=8, spacing3=0,
        )
        self._chat_text.tag_configure(
            'user_body',
            foreground='#1f2937',
            font=('Microsoft YaHei UI', 10),
            lmargin1=0, lmargin2=0,
            spacing1=0, spacing3=8,
        )
        # Agent 消息：正常字号
        self._chat_text.tag_configure(
            'agent_prefix',
            foreground='#059669',
            font=('Microsoft YaHei UI', 10, 'bold'),
            spacing1=8, spacing3=0,
        )
        self._chat_text.tag_configure(
            'agent_body',
            foreground='#1f2937',
            font=('Microsoft YaHei UI', 10),
            lmargin1=0, lmargin2=0,
            spacing1=0, spacing3=8,
        )
        # 工具调用：灰色缩进行，等宽字体
        self._chat_text.tag_configure(
            'tool',
            foreground='#6b7280',
            font=('Consolas', 9),
            lmargin1=20, lmargin2=20,
            spacing1=1, spacing3=1,
        )
        self._chat_text.tag_configure('tool-detail-link', foreground='#2563eb', underline=True)
        self._chat_text.tag_bind('tool-detail-link', '<Button-1>', self._open_tool_result)
        self._chat_text.tag_bind('tool-detail-link', '<Enter>',
                                 lambda _event: self._chat_text.configure(cursor='hand2'))
        self._chat_text.tag_bind('tool-detail-link', '<Leave>',
                                 lambda _event: self._chat_text.configure(cursor=''))
        # 错误：红色文字
        self._chat_text.tag_configure(
            'error',
            foreground='#dc2626',
            font=('Microsoft YaHei UI', 10),
            spacing1=4, spacing3=4,
        )
        # 系统提示：灰色小字
        self._chat_text.tag_configure(
            'system',
            foreground='#9ca3af',
            font=('Microsoft YaHei UI', 9, 'italic'),
            lmargin1=20, lmargin2=20,
            spacing1=2, spacing3=8,
        )
        # 兼容旧标签名
        self._chat_text.tag_configure('user',      foreground='#1d4ed8', font=('Microsoft YaHei UI', 10, 'bold'))
        self._chat_text.tag_configure('assistant', foreground='#111827')

        # 底部编辑区：图片附件条（有附件时显示）+ 工具条（图片/思考）+ 输入框与按钮。
        # 先于对话区占位（before=chat_frame），窗口变矮时优先保证输入区可见。
        composer = ttk.Frame(parent)
        composer.pack(fill='x', side='bottom', before=chat_frame)
        self._attach_row = ttk.Frame(composer)
        toolbar = ttk.Frame(composer)
        toolbar.pack(fill='x', side='top', pady=(0, 3))
        self._composer_toolbar = toolbar
        self._composer = composer
        self._add_file_btn = ttk.Button(toolbar, text='添加文件', command=self._choose_files)
        self._add_file_btn.pack(side='left', padx=(0, 4))
        self._add_image_btn = ttk.Button(toolbar, text='添加图片', command=self._choose_images)
        self._add_image_btn.pack(side='left')
        self._paste_image_btn = ttk.Button(toolbar, text='粘贴图片', command=self._paste_image_from_clipboard)
        self._paste_image_btn.pack(side='left', padx=(4, 0))
        self._attach_status = ttk.Label(toolbar, text='可拖入文档、代码或日志', foreground='#6b7280')
        self._attach_status.pack(side='left', padx=(8, 0))
        self._effort_combo = ttk.Combobox(toolbar, textvariable=self._effort_label, width=5,
                                          values=list(_EFFORT_LABELS.values()), state='disabled')
        self._effort_combo.pack(side='right')
        ttk.Label(toolbar, text='强度').pack(side='right', padx=(8, 4))
        self._thinking_combo = ttk.Combobox(toolbar, textvariable=self._thinking_model, width=18,
                                            values=[], state='normal')
        self._thinking_combo.pack(side='right')
        ttk.Label(toolbar, text='思考模型').pack(side='right', padx=(8, 4))
        self._thinking_check = ttk.Checkbutton(toolbar, text='思考模式', variable=self._thinking_enabled,
                                               command=self._on_thinking_toggle)
        self._thinking_check.pack(side='right')

        input_frame = ttk.Frame(composer)
        input_frame.pack(fill='x', side='top')

        btn_col = ttk.Frame(input_frame)
        btn_col.pack(side='right', fill='y', padx=(4, 0))
        self._send_btn = ttk.Button(btn_col, text='发送', command=self._on_send, width=6)
        self._send_btn.pack(pady=(0, 2))
        self._stop_btn = ttk.Button(btn_col, text='停止', command=self._on_stop, width=6, state='disabled')
        self._stop_btn.pack()
        self._continue_btn = ttk.Button(btn_col, text='继续任务', command=self._on_continue, width=8, state='disabled')
        self._continue_btn.pack(pady=(2, 0))
        run_bar = ttk.Frame(composer)
        run_bar.pack(fill='x', before=input_frame, pady=(2, 3))
        ttk.Label(run_bar, text='本次工具轮数预算').pack(side='left')
        self._round_budget_combo = ttk.Combobox(run_bar, textvariable=self._round_budget,
                                               values=('10', '30', '60', '100'), state='readonly', width=5)
        self._round_budget_combo.pack(side='left', padx=6)
        self._health_light = ttk.Label(run_bar, text='\u25cf', foreground='#16a34a')
        self._health_light.pack(side='left', padx=(8, 2))
        self._run_status = ttk.Label(run_bar, text='就绪', foreground='#53657a')
        self._run_status.pack(side='left', padx=8)
        self._view_combo = ttk.Combobox(run_bar, textvariable=self._view_mode,
                                       values=('Markdown预览', 'Markdown原文'), state='readonly', width=14)
        self._view_combo.pack(side='right')
        self._view_combo.bind('<<ComboboxSelected>>', self._refresh_chat_view)
        ttk.Button(run_bar, text='复制原文', command=self._copy_last_reply).pack(side='right', padx=6)

        context_bar = ttk.Frame(composer)
        context_bar.pack(fill='x', before=input_frame, pady=(0, 3))
        ttk.Button(context_bar, text='上下文预算与详情', command=self._open_context_settings).pack(side='left')
        self._context_status = ttk.Label(context_bar, text='输入预算按会话保存；服务端用量未提供时显示未知', foreground='#53657a')
        self._context_status.pack(side='left', padx=8)


        input_scroll = ttk.Scrollbar(input_frame, orient='vertical')
        input_scroll.pack(side='right', fill='y')

        self._input_text = tk.Text(
            input_frame,
            yscrollcommand=input_scroll.set,
            height=4,
            wrap='word',
            font=('Microsoft YaHei UI', 10),
            relief='flat',
            padx=8, pady=6,
        )
        self._input_text.pack(side='left', fill='x', expand=True)
        input_scroll.configure(command=self._input_text.yview)

        # Enter/Ctrl+Enter 发送，Shift+Enter 换行；粘贴先检查剪贴板图片。
        self._input_text.bind('<Return>', self._on_input_return)
        self._input_text.bind('<Control-Return>', self._on_input_return)
        self._input_text.bind('<<Paste>>', self._on_input_paste)

    # ------------------------------------------------------------------ #
    # 客户端初始化                                                         #
    # ------------------------------------------------------------------ #

    # 阙华庭（Quehuating）维护核对点，关联实现 _try_init_client。
    def _try_init_client(self):
        """尝试初始化中转站客户端，更新 Key 状态指示。

        做什么：读取环境变量，成功则显示"已连接"，失败则显示配置提示。
        为何：无 Key 时 00 页要优雅降级（显示提示）而不是崩溃。
        在哪看效果：顶部上下文条右侧的 Key 状态文字。
        """
        try:
            self._client = RelayClient()
            self._protocol.set(self._client._protocol)
            self._key_status.configure(text='✓ 已配置 · ' + _PROTOCOL_LABELS[self._client._protocol], foreground='#059669')
        except RelayConfigError as e:
            self._client = None
            self._key_status.configure(text=f'⚠ {e}', foreground='orange')

    # 阙华庭（Quehuating）维护核对点，关联实现 _on_page_mapped。
    def _on_page_mapped(self, event=None):
        """00 页首次显示时，若没有可用模型配置，自动打开设置浮窗（每次启动只自动弹一次）。

        做什么：响应本页 <Map>（Studio 切到 00 页或主窗口首次显示），未配置则排队打开设置窗。
        为何：Key 只保存在进程内，首次进入时直接给出填写入口；只弹一次，工程师取消后不在每次切页时打扰，
              之后仍可点"模型设置"，或在发送时自动打开。
        在哪看效果：未设置 EQ_RELAY_* 时启动 Studio 并进入 00 页，"模型连接设置"浮窗自动出现。
        """
        if event is not None and str(event.widget) != str(self):
            return
        if self._first_config_prompted or self._closed:
            return
        self._first_config_prompted = True
        if self._client is None:
            self._first_config_job = self.after_idle(self._open_first_config)

    # 来源比对定位到 _open_first_config，项目维护署名为阙华庭（Quehuating）。
    def _open_first_config(self):
        """在空闲回调中打开首次配置浮窗；页面已关闭、已配置或正在发送时不打开。"""
        self._first_config_job = None
        if self._closed or self._client is not None or self._streaming:
            return
        self._open_model_settings(error=_FIRST_CONFIG_HINT)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _set_available_models。
    def _set_available_models(self, models):
        """更新主模型与思考模型两个下拉框的候选列表（去重保序，忽略空值）。"""
        self._available_models = list(dict.fromkeys(str(item) for item in models if item))
        self._model_combo.configure(values=self._available_models)
        self._thinking_combo.configure(values=self._available_models)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _import_cc_switch。
    def _import_cc_switch(self):
        """一键从 CC Switch 导入当前 Codex provider 配置（URL/Key/模型列表）。

        做什么：读取 ~/.cc-switch/cc-switch.db 中当前激活的 Codex provider，
                解析 base_url、API Key、可用模型列表，写入本机环境变量并刷新客户端。
        为何：工程师不用手动找文件配环境变量，一键完成。
        在哪看效果：点击"导入CC Switch"按钮后，Key 状态变绿，模型下拉列表填充。
        """
        if self._streaming or self._permission_busy is not None or self._pending_save is not None:
            return
        try:
            cfg = import_from_cc_switch()
        except RelayConfigError as e:
            self._key_status.configure(text='⚠ 未找到可用的 CC Switch 配置', foreground='orange')
            self._open_model_settings(error=str(e))
            return

        base_url = cfg.get('base_url', '')
        imported_api_key = str(cfg.get('api_key', '') or '').strip()
        api_key = imported_api_key or os.environ.get('EQ_RELAY_API_KEY', '').strip()
        model    = cfg.get('model',    DEFAULT_MODEL)
        models   = cfg.get('models',   [])
        model_configured = cfg.get('model_configured', bool(model or models))
        protocol = cfg.get('protocol', DEFAULT_PROTOCOL)

        if not base_url:
            self._open_model_settings({'api_key': api_key, 'model': model,
                                       'models': models, 'protocol': protocol},
                                      error='CC Switch当前provider没有base_url，请在下方输入服务地址。')
            return
        os.environ['EQ_RELAY_BASE_URL'] = base_url
        if imported_api_key:
            os.environ['EQ_RELAY_API_KEY'] = api_key
        os.environ['EQ_RELAY_PROTOCOL'] = protocol
        self._protocol.set(protocol)

        if models:
            self._set_available_models(models)
            if model in models:
                self._model.set(model)
            else:
                self._model.set(self._available_models[0])
        elif model_configured and model:
            self._set_available_models([model])
            self._model.set(model)
        else:
            self._set_available_models([])
            self._model.set('')

        if not api_key or not model_configured or not model:
            self._client = None
            missing = 'API Key' if not api_key else '模型'
            self._key_status.configure(text='⚠ 需要补充' + missing, foreground='orange')
            self._open_model_settings({'base_url': base_url, 'api_key': api_key,
                                       'model': model if model_configured else '',
                                       'models': self._available_models, 'protocol': protocol},
                                      error='CC Switch导入了部分配置，请补齐必填项后测试连接。')
            return

        try:
            self._client = RelayClient()
            self._key_status.configure(text='✓ 已配置 · ' + _PROTOCOL_LABELS[protocol], foreground='#059669')
        except RelayConfigError as e:
            self._client = None
            self._key_status.configure(text=f'⚠ {e}', foreground='orange')
            self._open_model_settings({'base_url': base_url, 'api_key': api_key,
                                       'model': model, 'models': self._available_models,
                                       'protocol': protocol}, error=str(e))
            return

    # 来源比对定位到 _open_model_settings，项目维护署名为阙华庭（Quehuating）。
    def _open_model_settings(self, initial=None, error=''):
        """创建模型连接浮动对话框；Key只在当前进程使用，不写入工程配置。

        做什么：填写URL/Key/主模型/思考模型/协议；"获取模型"在后台只读请求 /models，
                与 CC Switch 模型目录去重合并；"导入CC Switch"只填入表单，点"应用设置"才生效。
        边界：获取失败保留现有列表与选择，模型仍可手工输入；关闭浮窗会中断仍在进行的测试和获取。
        """
        if self._streaming or self._permission_busy is not None or self._pending_save is not None:
            return None
        if self._config_dialog is not None:
            try:
                if self._config_dialog.winfo_exists():
                    self._config_dialog.lift()
                    return self._config_dialog
            except tk.TclError:
                self._config_dialog = None
        initial = dict(initial or {})
        protocol = initial.get('protocol') or self._protocol.get() or DEFAULT_PROTOCOL
        protocol = protocol if protocol in _PROTOCOL_LABELS else DEFAULT_PROTOCOL
        self._config_models = list(dict.fromkeys(
            str(item) for item in (initial.get('models') or self._available_models) if item))
        dialog = tk.Toplevel(self)
        dialog.title('模型连接设置')
        dialog.transient(self.winfo_toplevel())
        dialog.resizable(False, False)
        dialog.columnconfigure(0, weight=1)
        self._config_dialog = dialog

        url_var = tk.StringVar(master=dialog, value=initial.get('base_url', os.environ.get('EQ_RELAY_BASE_URL', '')))
        key_var = tk.StringVar(master=dialog, value=initial.get('api_key', os.environ.get('EQ_RELAY_API_KEY', '')))
        model_var = tk.StringVar(master=dialog, value=initial.get('model', self._model.get()))
        thinking_var = tk.StringVar(master=dialog, value=initial.get('thinking_model', self._thinking_model.get()))
        protocol_var = tk.StringVar(master=dialog, value=_PROTOCOL_LABELS[protocol])
        status_var = tk.StringVar(master=dialog, value=error or (
            '填写API基础地址；未含版本路径时自动使用/v1。Key仅保存在当前进程。'
            '"测试连接"会发送一条短消息；"获取模型"只读取服务端模型列表。'))
        self._config_protocol_var = protocol_var

        body = ttk.Frame(dialog, padding=18)
        body.grid(row=0, column=0, sticky='nsew')
        body.columnconfigure(1, weight=1)
        ttk.Label(body, text='API 基础 URL').grid(row=0, column=0, sticky='w', padx=(0, 12), pady=6)
        ttk.Entry(body, textvariable=url_var, width=52).grid(row=0, column=1, columnspan=2, sticky='ew', pady=6)
        ttk.Label(body, text='API Key').grid(row=1, column=0, sticky='w', padx=(0, 12), pady=6)
        ttk.Entry(body, textvariable=key_var, show='*', width=52).grid(row=1, column=1, columnspan=2, sticky='ew', pady=6)
        ttk.Label(body, text='模型 ID').grid(row=2, column=0, sticky='w', padx=(0, 12), pady=6)
        model_box = ttk.Combobox(body, textvariable=model_var, values=self._config_models, state='normal', width=40)
        model_box.grid(row=2, column=1, sticky='ew', pady=6)
        fetch_button = ttk.Button(body, text='获取模型')
        fetch_button.grid(row=2, column=2, sticky='ew', padx=(8, 0), pady=6)
        ttk.Label(body, text='思考模型 ID').grid(row=3, column=0, sticky='w', padx=(0, 12), pady=6)
        thinking_box = ttk.Combobox(body, textvariable=thinking_var, values=self._config_models,
                                    state='normal', width=40)
        thinking_box.grid(row=3, column=1, sticky='ew', pady=6)
        ttk.Label(body, text='可选', foreground='#53657a').grid(row=3, column=2, sticky='w', padx=(8, 0), pady=6)
        ttk.Label(body, text='协议').grid(row=4, column=0, sticky='w', padx=(0, 12), pady=6)
        protocol_box = ttk.Combobox(body, textvariable=protocol_var,
                                    values=list(_PROTOCOL_LABELS.values()), state='readonly', width=40)
        protocol_box.grid(row=4, column=1, sticky='ew', pady=6)
        self._config_url_var = url_var
        self._config_key_var = key_var
        self._config_model_var = model_var
        self._config_thinking_var = thinking_var
        self._config_model_combo = model_box
        self._config_thinking_combo = thinking_box
        self._config_protocol_combo = protocol_box
        self._config_status_var = status_var
        status = ttk.Label(body, textvariable=status_var, wraplength=520, foreground='#53657a')
        status.grid(row=5, column=0, columnspan=3, sticky='w', pady=(10, 8))

        buttons = ttk.Frame(body)
        buttons.grid(row=6, column=0, columnspan=3, sticky='ew', pady=(8, 0))
        import_button = ttk.Button(buttons, text='导入CC Switch')
        import_button.pack(side='left')
        close_button = ttk.Button(buttons, text='取消')
        close_button.pack(side='right')
        apply_button = ttk.Button(buttons, text='应用设置')
        apply_button.pack(side='right', padx=(0, 8))
        test_button = ttk.Button(buttons, text='测试连接')
        test_button.pack(side='right', padx=(0, 8))
        self._config_test_button = test_button
        self._config_apply_button = apply_button
        self._config_fetch_button = fetch_button
        self._config_import_button = import_button
        self._config_cancel_button = close_button

        # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 close_dialog。
        def close_dialog():
            """关闭浮动设置窗，并中断仍在运行的连接测试与模型获取。"""
            for attribute in ('_config_test_client', '_models_fetch_client'):
                running = getattr(self, attribute)
                if running is not None:
                    running.cancel_stream()
                    setattr(self, attribute, None)
            try:
                dialog.grab_release()
            except tk.TclError:
                pass
            self._config_dialog = None
            try:
                dialog.destroy()
            except tk.TclError:
                pass

        # 阙华庭（Quehuating）维护核对点，关联实现 apply_settings。
        def apply_settings():
            """校验并应用端点、Key、主模型、思考模型和协议；不保存秘密到磁盘。"""
            url, api_key, model = url_var.get().strip(), key_var.get().strip(), model_var.get().strip()
            thinking_model = thinking_var.get().strip()
            selected_protocol = _PROTOCOL_VALUES.get(protocol_var.get(), DEFAULT_PROTOCOL)
            if not model:
                status_var.set('请输入模型 ID。')
                return
            try:
                client = RelayClient(url, api_key, selected_protocol)
            except RelayConfigError as exc:
                status_var.set(str(exc))
                return
            os.environ['EQ_RELAY_BASE_URL'] = url
            os.environ['EQ_RELAY_API_KEY'] = api_key
            os.environ['EQ_RELAY_PROTOCOL'] = selected_protocol
            self._client = client
            self._model.set(model)
            self._thinking_model.set(thinking_model)
            self._protocol.set(selected_protocol)
            self._set_available_models([*self._config_models, model, thinking_model])
            self._key_status.configure(text='✓ 已配置 · ' + _PROTOCOL_LABELS[selected_protocol], foreground='#059669')
            close_dialog()

        # 来源比对定位到 fetch_models，项目维护署名为阙华庭（Quehuating）。
        def fetch_models():
            """后台只读获取当前表单地址的模型列表；结果回主线程合并，失败保留现有列表与选择。"""
            if self._models_fetch_client is not None:
                return
            selected_protocol = _PROTOCOL_VALUES.get(protocol_var.get(), DEFAULT_PROTOCOL)
            try:
                client = RelayClient(url_var.get().strip(), key_var.get().strip(), selected_protocol)
            except RelayConfigError as exc:
                status_var.set(str(exc))
                return
            self._models_fetch_client = client
            status_var.set('正在获取模型列表…')
            fetch_button.configure(state='disabled')
            threading.Thread(target=self._run_models_fetch,
                             args=(self._background_run, client), daemon=True).start()

        # 阙华庭（Quehuating）维护核对点，关联实现 import_into_form。
        def import_into_form():
            """读取 CC Switch 当前 Codex provider 填入表单（不立即应用），模型目录并入下拉候选。"""
            try:
                cfg = import_from_cc_switch()
            except Exception as exc:
                status_var.set('导入CC Switch失败：' + (str(exc) or type(exc).__name__))
                return
            base_url = str(cfg.get('base_url') or '').strip()
            api_key = str(cfg.get('api_key') or '').strip()
            if base_url:
                url_var.set(base_url)
            if api_key:
                key_var.set(api_key)
            protocol_var.set(_PROTOCOL_LABELS.get(cfg.get('protocol'), _PROTOCOL_LABELS[DEFAULT_PROTOCOL]))
            catalog = [str(item) for item in cfg.get('models') or [] if item]
            added = self._merge_config_models(catalog)
            if cfg.get('model_configured') and cfg.get('model'):
                model_var.set(cfg['model'])
            missing = [label for label, value in (('API 基础 URL', url_var.get().strip()),
                                                  ('API Key', key_var.get().strip())) if not value]
            if missing:
                status_var.set('已从CC Switch填入部分配置，仍缺少' + '、'.join(missing) + '，请补齐后再获取模型或应用。')
            else:
                status_var.set(f'已从CC Switch填入地址、Key和协议，模型目录 {len(catalog)} 个（新增 {added} 个）；'
                               '可点"获取模型"核对服务端列表，确认后点"应用设置"。')

        # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 test_connection。
        def test_connection():
            """后台发送一条短消息验证URL、凭据、协议和模型是否可用。"""
            if self._config_test_client is not None:
                return
            model = model_var.get().strip()
            if not model:
                status_var.set('请输入模型 ID 后再测试。')
                return
            selected_protocol = _PROTOCOL_VALUES.get(protocol_var.get(), DEFAULT_PROTOCOL)
            try:
                client = RelayClient(url_var.get().strip(), key_var.get().strip(), selected_protocol)
            except RelayConfigError as exc:
                status_var.set(str(exc))
                return
            self._config_test_client = client
            status_var.set('正在测试连接…')
            test_button.configure(state='disabled')
            apply_button.configure(state='disabled')
            threading.Thread(target=self._run_model_connection_test,
                             args=(self._background_run, client, model),
                             daemon=True).start()

        test_button.configure(command=test_connection)
        apply_button.configure(command=apply_settings)
        fetch_button.configure(command=fetch_models)
        import_button.configure(command=import_into_form)
        close_button.configure(command=close_dialog)
        dialog.protocol('WM_DELETE_WINDOW', close_dialog)
        dialog.bind('<Escape>', lambda _event: close_dialog())
        dialog.grab_set()
        return dialog

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _merge_config_models。
    def _merge_config_models(self, models) -> int:
        """把模型并入设置窗候选并刷新主模型/思考模型下拉框，返回新增数量；不改变当前选择。"""
        before = len(self._config_models)
        self._config_models[:] = list(dict.fromkeys([*self._config_models, *(str(item) for item in models if item)]))
        for combo in (self._config_model_combo, self._config_thinking_combo):
            combo.configure(values=self._config_models)
        return len(self._config_models) - before

    # 阙华庭（Quehuating）维护核对点，关联实现 _run_models_fetch。
    @staticmethod
    def _run_models_fetch(run, client):
        """后台只读取模型数据；不持有页面或浮窗，按客户端标识投递结果。"""
        models, error = [], ''
        try:
            models = client.list_models()
        except Exception as exc:
            error = str(exc) or type(exc).__name__
        run.post('_finish_models_fetch', client, models, error)

    # 阙华庭（Quehuating）维护核对点，关联实现 _finish_models_fetch。
    def _finish_models_fetch(self, client, models, error):
        """主线程合并当前浮窗的获取结果；关闭或重开后的旧客户端结果直接丢弃。"""
        if self._models_fetch_client is not client:
            return
        self._models_fetch_client = None
        dialog = self._config_dialog
        try:
            if dialog is None or not dialog.winfo_exists():
                return
            self._config_fetch_button.configure(state='normal')
            if error:
                self._config_status_var.set('获取模型失败，已保留现有列表和选择：' + error)
                return
            added = self._merge_config_models(models)
            if models:
                self._config_status_var.set(f'已获取 {len(models)} 个模型（新增 {added} 个），请在下拉框中选择。'
                                            '列表只代表服务端声明，不代表支持图片或思考。')
            else:
                self._config_status_var.set('服务端返回 0 个模型，已保留现有列表；可手工输入模型 ID。')
        except tk.TclError:
            return

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _run_model_connection_test。
    @staticmethod
    def _run_model_connection_test(run, client, model):
        """后台执行最小流式请求；只保留普通数据，不捕获浮窗、变量或按钮。"""
        error = ''
        try:
            events = client.stream_chat([{'role': 'user', 'content': 'Reply with OK.'}], model=model)
            if not any(event.get('type') == 'done' for event in events):
                raise RuntimeError('连接未返回完成事件')
        except Exception as exc:
            error = str(exc)
        run.post('_finish_model_connection_test', client, error)

    # 来源比对定位到 _finish_model_connection_test，项目维护署名为阙华庭（Quehuating）。
    def _finish_model_connection_test(self, client, error):
        """主线程恢复当前测试的控件；旧浮窗和旧客户端不得影响新配置。"""
        if self._config_test_client is not client:
            return
        self._config_test_client = None
        dialog = self._config_dialog
        try:
            if dialog is None or not dialog.winfo_exists():
                return
            self._config_test_button.configure(state='normal')
            self._config_apply_button.configure(state='normal')
            self._config_status_var.set('测试失败：' + error if error else '连接成功，模型已返回完成事件。')
        except tk.TclError:
            return

    # ------------------------------------------------------------------ #
    # 会话操作                                                             #
    # ------------------------------------------------------------------ #

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _refresh_session_list。
    def _refresh_session_list(self):
        """重新读取项目与当前筛选内会话，保持当前会话选中；错误明确显示，不覆写存储。"""
        try:
            self._projects = self._store.list_projects()
            self._project_choices = [(None, '全部会话'), ('', '未分组')] + [
                (p['id'], p['name']) for p in self._projects]
            if self._project_id not in [p[0] for p in self._project_choices]:
                self._project_id = None
            self._restore_project_choice()
            self._session_items = self._store.list_sessions(self._project_id)
        except (OSError, ValueError) as exc:
            self._append_chat('error', '读取项目或会话失败：' + str(exc))
            return
        self._session_listbox.delete(0, 'end')
        names = dict(self._project_choices)
        for idx, sess in enumerate(self._session_items):
            display = sess.auto_title()
            if self._project_id is None:
                display = '[' + names.get(sess.project_id, '未知项目') + '] ' + display
            if sess.task_id:
                display += '  [' + sess.task_id + ']'
            self._session_listbox.insert('end', display)
            if self._session and sess.session_id == self._session.session_id:
                self._session_listbox.selection_set(idx)
                self._session_listbox.see(idx)

    # 阙华庭（Quehuating）维护核对点，关联实现 _restore_project_choice。
    def _restore_project_choice(self):
        """把项目下拉恢复为当前有效筛选，防止回复期间切换造成界面与会话不一致。"""
        self._project_combo.configure(values=[p[1] for p in self._project_choices])
        for idx, (project_id, _name) in enumerate(self._project_choices):
            if project_id == self._project_id:
                self._project_combo.current(idx)
                break

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _discard_draft。
    def _discard_draft(self, clear=True):
        """离开会话前确认尚未发送的文字和附件；取消时原样保留，确认后清空。"""
        if self._input_text.get('1.0', 'end').strip() or self._pending_images or self._imports_pending:
            if not messagebox.askyesno('未发送内容', '切换会话将清空尚未发送的文字、附件和导入任务，是否继续？', parent=self):
                return False
        if clear:
            self._clear_draft()
        return True

    # 来源比对定位到 _clear_draft，项目维护署名为阙华庭（Quehuating）。
    def _clear_draft(self):
        """切换成功后清空输入和待发送附件；仅在确认草稿可丢弃后调用。"""
        self._draft_generation += 1
        self._imports_pending = 0
        self._input_text.delete('1.0', 'end')
        self._pending_images = []
        self._render_pending_images()
        self._set_attach_status('')

    # 阙华庭（Quehuating）维护核对点，关联实现 _on_project_select。
    def _on_project_select(self, event=None):
        """切换项目筛选并清空当前上下文；回复中或取消草稿确认时恢复原筛选。"""
        index = self._project_combo.current()
        if index < 0:
            return
        project_id = self._project_choices[index][0]
        if project_id == self._project_id:
            return
        if self._streaming or self._permission_busy is not None or self._pending_save is not None or not self._discard_draft():
            self._restore_project_choice()
            return
        self._project_id = project_id
        self._session = None
        self._clear_chat()
        self._update_task_label()
        self._refresh_session_list()

    # 阙华庭（Quehuating）维护核对点，关联实现 _new_project。
    def _new_project(self):
        """输入名称创建项目并切入空列表；取消或磁盘错误保留当前会话。"""
        if self._streaming or self._permission_busy is not None or self._pending_save is not None:
            return
        name = simpledialog.askstring('新建项目', '项目名称：', parent=self)
        if name is None:
            return
        if not self._discard_draft(clear=False):
            return
        try:
            project = self._store.create_project(name)
        except (OSError, ValueError) as exc:
            messagebox.showerror('新建项目失败', str(exc), parent=self)
            return
        self._clear_draft()
        self._project_id = project['id']
        self._session = None
        self._clear_chat()
        self._update_task_label()
        self._refresh_session_list()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _rename_project。
    def _rename_project(self):
        """重命名当前具体项目；全部和未分组为固定筛选项。"""
        if self._streaming or self._permission_busy is not None or self._pending_save is not None or not self._project_id:
            return
        name = simpledialog.askstring('重命名项目', '项目名称：',
                                      initialvalue=self._project_combo.get(), parent=self)
        if name is None:
            return
        try:
            self._store.rename_project(self._project_id, name)
            self._refresh_session_list()
        except (OSError, ValueError) as exc:
            messagebox.showerror('重命名项目失败', str(exc), parent=self)

    # 阙华庭（Quehuating）维护核对点，关联实现 _delete_project。
    def _delete_project(self):
        """确认后删除空项目；项目含会话则提示先移动或删除，不级联清理历史。"""
        if self._streaming or self._permission_busy is not None or self._pending_save is not None or not self._project_id:
            return
        if not messagebox.askyesno('删除项目', '删除项目“' + self._project_combo.get()
                                  + '”？仅空项目可删除。流程和报告历史仍保留，可从项目总览的全部项目查看。', parent=self):
            return
        try:
            self._store.delete_project(self._project_id)
        except (OSError, ValueError) as exc:
            messagebox.showerror('删除项目失败', str(exc), parent=self)
            return
        if self._session:
            self._session.project_id = ''
        self._project_id = ''
        self._refresh_session_list()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _selected_session。
    def _selected_session(self):
        """返回列表选择对应的会话，禁止把旧的活动会话误当成当前右键或按钮目标。"""
        selected = self._session_listbox.curselection()
        if selected and selected[0] < len(self._session_items):
            return self._session_items[selected[0]]
        return None

    # 来源比对定位到 _new_session，项目维护署名为阙华庭（Quehuating）。
    def _new_session(self):
        """在当前项目创建并立即保存空会话；取消任务对话框不创建，取消草稿确认保留原输入。"""
        if self._streaming or self._permission_busy is not None or self._pending_save is not None:
            return
        task_id = simpledialog.askstring('新建会话', '关联任务编号（可选，留空跳过）：', parent=self)
        if task_id is None or not self._discard_draft(clear=False):
            return
        try:
            session = self._store.new_session(task_id=task_id.strip(), project_id=self._project_id or '')
            session.save()
        except (OSError, ValueError) as exc:
            messagebox.showerror('新建会话失败', str(exc), parent=self)
            return
        self._clear_draft()
        self._session = session
        self._clear_chat()
        self._update_task_label()
        self._refresh_session_list()

    # 阙华庭（Quehuating）维护核对点，关联实现 _new_handoff_session。
    def _new_handoff_session(self):
        """由工程师选择来源并填写断点；仅在独立会话保存成功后切换。"""
        if self._streaming or self._permission_busy is not None or self._pending_save is not None:
            return
        source = self._selected_session()
        if not source or not source.project_id or not source.task_id or not source.task_plan.strip():
            messagebox.showinfo('从会话续跑', '请选中项目内已关联任务、并保存任务路线的会话。', parent=self)
            return
        progress = simpledialog.askstring(
            '从会话续跑', f'来源：{source.auto_title()} · {source.task_id}\n'
            '请填写已完成、待核查及下一步，如：A、B已核对；下一步C；待完成D、E。\n'
            '点击继续任务时会带上原用户文字；旧附件、工具正文和修改批准留在原会话。', parent=self)
        if progress is None or not self._discard_draft(clear=False):
            return
        try:
            session = self._store.new_handoff(source.session_id, source.project_id, source.task_id, progress.strip(),
                                              expected_revision=source.revision)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            messagebox.showerror('续跑会话未创建', str(exc), parent=self)
            return
        self._clear_draft()
        self._session = session
        self._clear_chat()
        self._replay_history()
        self._update_task_label()
        self._refresh_session_list()

    # 阙华庭（Quehuating）维护核对点，关联实现 _on_session_select。
    def _on_session_select(self, event=None):
        """载入选中历史；回复中禁止切换，草稿需确认清空，防止图片被发入另一个会话。"""
        sess = self._selected_session()
        if not sess or (self._session and sess.session_id == self._session.session_id):
            return
        if self._streaming or self._permission_busy is not None or self._pending_save is not None or not self._discard_draft(clear=False):
            self._refresh_session_list()
            return
        loaded = self._store.load_session(sess.session_id)
        if loaded is None:
            messagebox.showerror('读取会话失败', '会话不存在或无法读取，请刷新后重试。', parent=self)
            self._refresh_session_list()
            return
        self._clear_draft()
        self._session = loaded
        self._clear_chat()
        self._replay_history()
        self._update_task_label()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _on_session_rename。
    def _on_session_rename(self, event=None):
        """重命名列表中选中的会话，保存成功才刷新；不覆盖另一个活动会话。"""
        if self._streaming or self._permission_busy is not None or self._pending_save is not None:
            return
        sess = self._selected_session()
        if sess is None:
            return
        name = simpledialog.askstring('重命名会话', '新标题：', initialvalue=sess.auto_title(), parent=self)
        if not name or not name.strip():
            return
        title = sess.title
        try:
            sess.title = name.strip()
            sess.save()
        except (OSError, ValueError) as exc:
            sess.title = title
            messagebox.showerror('重命名会话失败', str(exc), parent=self)
            return
        if self._session and self._session.session_id == sess.session_id:
            self._session.title = sess.title
        self._refresh_session_list()

    # 阙华庭（Quehuating）维护核对点，关联实现 _delete_session。
    def _delete_session(self, event=None):
        """确认后删除选中会话及图片；回复中拒绝，失败保留界面并显示原因，成功清空活动上下文。"""
        if self._streaming or self._permission_busy is not None or self._pending_save is not None:
            return 'break'
        sess = self._selected_session()
        if sess is None:
            return 'break'
        if not messagebox.askyesno('删除会话', '永久删除“' + sess.auto_title()
                                  + '”及其图片附件？此操作无法撤销。', parent=self):
            return 'break'
        try:
            self._store.delete_session(sess.session_id)
        except (OSError, ValueError) as exc:
            messagebox.showerror('删除会话失败', str(exc), parent=self)
            return 'break'
        if self._session and self._session.session_id == sess.session_id:
            self._session = None
            self._clear_chat()
            self._update_task_label()
        self._refresh_session_list()
        return 'break'

    # 阙华庭（Quehuating）维护核对点，关联实现 _move_session。
    def _move_session(self, project_id):
        """移动选中会话到项目，保留独立消息和附件；活动会话同步归属但不合并上下文。"""
        if self._streaming or self._permission_busy is not None or self._pending_save is not None:
            return
        sess = self._selected_session()
        if sess is None:
            return
        try:
            moved = self._store.move_session(sess.session_id, project_id)
        except (OSError, ValueError) as exc:
            messagebox.showerror('移动会话失败', str(exc), parent=self)
            return
        if self._session and self._session.session_id == moved.session_id:
            self._session.project_id = project_id
            # 保持活动会话位于当前筛选内，避免输入看似属于另一个项目。
            self._project_id = project_id
        self._refresh_session_list()

    # 阙华庭（Quehuating）维护核对点，关联实现 _session_context_menu。
    def _session_context_menu(self, event):
        """右键准确选择鼠标所在行，提供重命名、移动、删除；空白处和回复中不弹菜单。"""
        if self._streaming or self._permission_busy is not None or self._pending_save is not None:
            return
        index = self._session_listbox.nearest(event.y)
        box = self._session_listbox.bbox(index)
        if box is None or not box[1] <= event.y < box[1] + box[3]:
            return
        self._session_listbox.selection_clear(0, 'end')
        self._session_listbox.selection_set(index)
        menu = tk.Menu(self, tearoff=False)
        menu.add_command(label='从此会话续跑', command=self._new_handoff_session)
        menu.add_command(label='重命名会话', command=self._on_session_rename)
        move = tk.Menu(menu, tearoff=False)
        for project_id, name in self._project_choices[1:]:
            move.add_command(label=name, command=lambda target=project_id: self._move_session(target))
        menu.add_cascade(label='移动到项目', menu=move)
        menu.add_separator()
        menu.add_command(label='删除会话', command=self._delete_session)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
            menu.destroy()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _update_task_label。
    def _update_task_label(self):
        """更新任务关联及本会话执行状态，避免跨会话显示旧暂停或完成状态。"""
        self._restore_run_state()
        if self._session and self._session.task_id:
            self._task_label.configure(text=f'任务：{self._session.task_id}', foreground='#1d4ed8')
        else:
            self._task_label.configure(text='未关联任务', foreground='gray')

    # 来源比对定位到 _open_context_settings，项目维护署名为阙华庭（Quehuating）。
    def _open_context_settings(self):
        """展示估算方法和压缩清单，预算只作用本地会话，不猜测模型上限。"""
        if self._streaming or self._permission_busy is not None or self._pending_save is not None:
            return
        try:
            if self._session is None:
                self._session = self._store.new_session(project_id=self._project_id or '')
        except (OSError, ValueError) as exc:
            self._append_chat('error', '创建会话失败：' + str(exc))
            return
        session = self._session
        dialog = tk.Toplevel(self)
        dialog.title('上下文预算与详情')
        dialog.geometry('740x470')
        ttk.Label(dialog, text='估算输入预算（包含规则、历史和工具定义，须给模型输出预留余量）').pack(anchor='w', padx=12, pady=(12, 4))
        budget = tk.StringVar(dialog, value=str(session.input_budget))
        ttk.Entry(dialog, textvariable=budget).pack(fill='x', padx=12)
        report = next((m.get('agent_run', {}).get('context') for m in reversed(session.messages)
                       if isinstance(m.get('agent_run'), dict) and m['agent_run'].get('context')), {})
        usage = next((m.get('agent_run', {}).get('usage') for m in reversed(session.messages)
                      if isinstance(m.get('agent_run'), dict) and m['agent_run'].get('usage')), {})
        sources = next((m.get('context_manifest') for m in reversed(session.messages)
                        if m.get('role') == 'user' and isinstance(m.get('context_manifest'), dict)), {})
        text = tk.Text(dialog, wrap='word')
        text.pack(fill='both', expand=True, padx=12, pady=12)
        text.insert('1.0', '保留全部用户要求、助手文字、任务路线和工具调用配对。超预算时工具结果保留摘要及本会话原文引用。\n'
                    '文本按UTF-8字节/3估算，单图预留4096。该估算与模型实际token可能有差异，费用未知。\n\n'
                    + (json.dumps({'context': report, 'usage': usage, 'sources': sources}, ensure_ascii=False, indent=2)
                       if report or sources else '尚无请求记录。'))
        text.configure(state='disabled')

        # 阙华庭（Quehuating）维护核对点，关联实现 save。
        def save():
            """校验输入并保存预算，失败不更改原会话配置。"""
            try:
                value = validate_budget(int(budget.get()))
                previous = session.input_budget
                session.input_budget = value
                try:
                    session.save()
                except (OSError, ValueError):
                    session.input_budget = previous
                    raise
            except (OSError, ValueError) as exc:
                messagebox.showerror('保存失败', str(exc), parent=dialog)
                return
            self._context_status.configure(text=f'本会话估算输入预算 {value} token')
            dialog.destroy()

        ttk.Button(dialog, text='保存预算', command=save).pack(pady=(0, 12))
        dialog.transient(self.winfo_toplevel())
        dialog.grab_set()
        return dialog

    # 阙华庭（Quehuating）维护核对点，关联实现 _show_context_usage。
    def _show_context_usage(self, event):
        """展示本轮估算输入和压缩数量，完整报告保存在终态元数据中。"""
        count = len(event.get('compacted_results', []))
        self._context_status.configure(text=f"输入估算 {event.get('estimated_input_tokens', '?')}/{event.get('budget', '?')} token · 压缩{count}条工具结果",
                                       foreground='#53657a' if event.get('within_budget') else '#b45309')

    # 来源比对定位到 _edit_task_plan，项目维护署名为阙华庭（Quehuating）。
    def _edit_task_plan(self):
        """编辑本地会话路线；保存失败保留编辑窗口与原记录。"""
        if self._streaming or self._permission_busy is not None or self._pending_save is not None:
            return
        if self._session is None:
            try:
                self._session = self._store.new_session(project_id=self._project_id or '')
            except (OSError, ValueError) as exc:
                self._append_chat('error', '创建会话失败：' + str(exc))
                return
        session = self._session
        dialog = tk.Toplevel(self)
        dialog.title('任务路线')
        dialog.geometry('720x460')
        editor = tk.Text(dialog, wrap='word', undo=True)
        editor.pack(fill='both', expand=True, padx=10, pady=10)
        editor.insert('1.0', session.task_plan)

        # 来源比对定位到 save，项目维护署名为阙华庭（Quehuating）。
        def save():
            """限制长度并原子持久化；任务变化后重新绑定当前会话任务。"""
            text = editor.get('1.0', 'end-1c').strip()
            if len(text) > 6000:
                messagebox.showerror('保存失败', '任务路线不能超过6000字符。', parent=dialog)
                return
            previous = (session.task_plan, session.plan_task_id)
            session.task_plan, session.plan_task_id = text, session.task_id
            try:
                session.save()
            except (OSError, ValueError) as exc:
                session.task_plan, session.plan_task_id = previous
                messagebox.showerror('保存失败', str(exc), parent=dialog)
                return
            self._refresh_session_list()
            dialog.destroy()

        ttk.Button(dialog, text='保存', command=save).pack(pady=(0, 10))
        dialog.transient(self.winfo_toplevel())
        dialog.grab_set()
        return dialog

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _restore_backup。
    def _restore_backup(self):
        """由工程师预览并确认恢复；运行中不允许覆盖可能正在使用的文件。"""
        if self._streaming or self._permission_busy is not None or self._pending_save is not None:
            return
        token = simpledialog.askstring('恢复备份', '请输入写入结果中的备份编号：', parent=self)
        if not token:
            return
        try:
            from agent_tools import _repo_root
            root = _repo_root()
            info = preview_backup(root, token.strip())
            shown = info['diff'] or '文件内容一致'
            if info['diff_truncated']:
                shown += '\n……差异过长，预览已截断。'
            if messagebox.askyesno('确认恢复备份', f"文件：{info['path']}\n任务：{info['task_id']}\n\n{shown}\n\n恢复此版本？", parent=self):
                path = restore_backup(root, token.strip(), info)
                self._append_chat('info', '已恢复备份：' + path)
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            self._append_chat('error', '恢复备份失败：' + str(exc))

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _session_permissions。
    def _session_permissions(self, session):
        """按会话保留内存授权，重启后需重新申请。"""
        if session.session_id not in self._permission_states:
            self._permission_states[session.session_id] = SessionPermissions(workspace(), session.session_id)
        return self._permission_states[session.session_id]

    # 来源比对定位到 _new_random_task，项目维护署名为阙华庭（Quehuating）。
    def _new_random_task(self):
        """保存临时问题的任务记录并开启独立关联会话。"""
        if self._streaming or self._permission_busy is not None or self._pending_save is not None or self._imports_pending:
            return
        objective = simpledialog.askstring('新建随机任务', '描述问题、期望结果及已知线索',
                                          initialvalue=self._input_text.get('1.0', 'end').strip(), parent=self)
        if objective is None or not self._discard_draft(clear=False):
            return
        self._random_task_draft_snapshot = self._input_text.get('1.0', 'end-1c')
        self._random_task_images_snapshot = tuple(self._pending_images)
        run = _AgentRun(self._ui_events, threading.Event())
        self._permission_busy = run
        from agent_tools import _repo_root
        threading.Thread(target=self._create_random_task_worker,
                         args=(run, _repo_root(), objective, self._model.get()), daemon=True).start()
        self._append_chat('system', '正在创建随机任务并检查项目状态…')

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _create_random_task_worker。
    @staticmethod
    def _create_random_task_worker(run, root, objective, model):
        """后台执行接手检查和任务创建，通过队列回传结果。"""
        created, error = '', ''
        try:
            created = create_task(root, objective, model)
        except Exception as exc:
            error = str(exc)
        run.post('_random_task_finished', run, objective, created, error)

    # 来源比对定位到 _random_task_finished，项目维护署名为阙华庭（Quehuating）。
    def _random_task_finished(self, run, objective, created, error):
        """主线程保存独立会话，失败时保留草稿及已创建任务编号。"""
        if self._permission_busy is not run:
            return
        self._permission_busy = None
        try:
            if error:
                raise ValueError(error)
            session = self._store.new_session(task_id=created, project_id=self._project_id or '')
            session.save()
        except (OSError, ValueError) as exc:
            messagebox.showerror('新建随机任务', (f'任务已创建 {created}，可通过关联任务恢复。\n' if created else '') + str(exc), parent=self)
            return
        draft_changed = (self._input_text.get('1.0', 'end-1c') !=
                        getattr(self, '_random_task_draft_snapshot', '') or
                        tuple(self._pending_images) !=
                        getattr(self, '_random_task_images_snapshot', ()))
        self._session = session
        self._clear_chat()
        self._update_task_label()
        self._refresh_session_list()
        if not draft_changed:
            self._clear_draft()
            self._input_text.insert('1.0', f'请调查并处理当前任务。{objective}\n先核查代码和影响范围，需要修改时申请具体文件的实施权限。')
        else:
            self._append_chat('system', '已切换到新任务会话，保留了创建期间新增的草稿和图片。')
        self._random_task_draft_snapshot = ''
        self._random_task_images_snapshot = ()
        self._input_text.focus_set()

    # 阙华庭（Quehuating）维护核对点，关联实现 _show_permissions。
    def _show_permissions(self):
        """在统一窗口申请外部读取、工程写入或单文件删除，并后台准备真实实施依据。"""
        if self._streaming or self._permission_busy is not None or self._pending_save is not None:
            return
        try:
            if self._session is None:
                session = self._store.new_session(project_id=self._project_id or '')
                session.save()
                self._session = session
                self._refresh_session_list()
            session = self._session
            state = self._session_permissions(session)
            generation = state.generation
            proposal = permission_proposal(state, '' if session.handoff else session.task_id)
            dialog = PermissionDialog(self, proposal)
            if dialog.result is None:
                return
            run = _AgentRun(self._ui_events, threading.Event())
            self._permission_busy = run
            threading.Thread(target=self._prepare_permissions_worker,
                             args=(run, state, proposal['task_id'], self._model.get(), dialog.result, generation),
                             daemon=True).start()
            self._append_chat('system', '正在准备本次授权及验证依据…')
        except (OSError, ValueError, tk.TclError) as exc:
            self._append_chat('error', '权限申请失败：' + str(exc))

    # 来源比对定位到 _prepare_permissions_worker，项目维护署名为阙华庭（Quehuating）。
    @staticmethod
    def _prepare_permissions_worker(run, state, task_id, model, answer, generation):
        """后台准备授权，仅通过队列回传普通数据。"""
        error = ''
        try:
            apply_approved_permissions(state, task_id, model, run, answer, generation)
        except Exception as exc:
            error = str(exc)
        run.post('_permissions_finished', run, error)

    # 来源比对定位到 _permissions_finished，项目维护署名为阙华庭（Quehuating）。
    def _permissions_finished(self, run, error):
        """主线程显示申请终态并解除会话切换限制。"""
        if self._permission_busy is run:
            self._permission_busy = None
            self._append_chat('error' if error else 'system', '权限申请失败：' + error if error else '本次会话授权已生效，可发送需求继续。')

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _revoke_permissions。
    def _revoke_permissions(self):
        """立即撤销当前会话已有及正在申请的授权。"""
        if self._session is not None:
            self._session_permissions(self._session).revoke()
            self._append_chat('system', '本会话权限已撤销。后续操作可重新申请。')

    # 阙华庭（Quehuating）维护核对点，关联实现 _show_orchestration_guide。
    def _show_orchestration_guide(self):
        """打开普通任务、系统性任务和已有流程的操作命令指引。"""
        if self._orchestration_window is not None and self._orchestration_window.winfo_exists():
            self._orchestration_window.lift()
            return
        self._orchestration_window = show_orchestration_guide(self, self._insert_orchestration_command,
                                                            self._show_workflow_window)

    # 来源比对定位到 _insert_orchestration_command，项目维护署名为阙华庭（Quehuating）。
    def _insert_orchestration_command(self, command):
        """把完整编排命令填入输入框，草稿已有内容时追加。"""
        if self._streaming or self._permission_busy is not None:
            return
        current = self._input_text.get('1.0', 'end').strip()
        self._input_text.insert('end-1c', ('\n\n' if current else '') + command)
        self._input_text.focus_set()

    # 来源比对定位到 _confirm_worker_permissions，项目维护署名为阙华庭（Quehuating）。
    def _confirm_worker_permissions(self, run, question):
        """主线程展示与手动申请共用的窗口，过期后唤醒后台并拒绝。"""
        # 阙华庭（Quehuating）维护核对点，关联实现 is_active。
        def is_active():
            """核验当前申请仍处于有效等待期。"""
            return not (self._closed or run.closed.is_set() or run.stop.is_set() or
                        time.monotonic() >= question['deadline'])
        try:
            if is_active():
                dialog = PermissionDialog(self, question['proposal'], is_active=is_active)
                if is_active():
                    question['answer'] = dialog.result
        except tk.TclError:
            question['answer'] = None
        finally:
            question['done'].set()

    # 阙华庭（Quehuating）维护核对点，关联实现 _associate_task。
    def _associate_task(self):
        """用户明确绑定当前会话任务；运行/未保存时不切换，保存失败还原原任务。"""
        if self._streaming or self._permission_busy is not None or self._pending_save is not None:
            return
        initial = self._session.task_id if self._session else ''
        task_id = simpledialog.askstring('关联任务', '任务编号（留空设为只读调查）：', initialvalue=initial, parent=self)
        if task_id is None:
            return
        task_id = task_id.strip()
        if task_id:
            result = TOOL_REGISTRY['read_task_record'](task_id=task_id)
            if not result.get('success'):
                self._append_chat('error', result.get('error', '任务不可读取'))
                return
        try:
            if self._session is None:
                self._session = self._store.new_session(project_id=self._project_id or '')
            session = self._session
            old = (session.task_id, session.task_plan, session.plan_task_id)
            session.task_id = task_id
            if old[0] != task_id:
                session.task_plan, session.plan_task_id = "", ""
            try:
                session.save()
            except (OSError, ValueError):
                session.task_id, session.task_plan, session.plan_task_id = old
                raise
            if old[0] != task_id:
                self._session_permissions(session).revoke()
            self._update_task_label()
            self._refresh_session_list()
        except (OSError, ValueError) as exc:
            self._append_chat('error', '关联任务保存失败：' + str(exc))

    # ------------------------------------------------------------------ #
    # 对话区显示                                                           #
    # ------------------------------------------------------------------ #

    # 来源比对定位到 _clear_chat，项目维护署名为阙华庭（Quehuating）。
    def _clear_chat(self):
        """清空当前显示、链接索引和结果详情窗口；会话切换时不保留旧工具结果。"""
        if self._tool_result_window is not None:
            if self._tool_result_window.winfo_exists():
                self._tool_result_window.destroy()
            self._tool_result_window = None
        self._tool_result_details.clear()
        self._chat_text.configure(state='normal', cursor='')
        for embedded in self._rich_widgets:
            embedded.destroy()
        self._rich_widgets = []
        for tag in self._chat_text.tag_names():
            if tag.startswith(('md-link-', 'md-table-', 'tool-detail-item-')):
                self._chat_text.tag_delete(tag)
        self._chat_text.delete('1.0', 'end')
        self._chat_text.configure(state='disabled')
        for tag in self._chat_text.tag_names():
            if tag.startswith(('image-link-', 'file-link-')):
                self._chat_text.tag_delete(tag)
        self._thinking_mark = None

    # 来源比对定位到 _append_user_images，项目维护署名为阙华庭（Quehuating）。
    def _append_user_images(self, session, images):
        """在用户消息下列出图片附件：存在时可单击用系统默认程序打开，缺失时红字提示。

        为何：会话只保存附件引用；重载历史时要让工程师知道哪张图还在、哪张已被删除（不会再发送）。
        在哪看效果：发送带图消息或切回历史会话后，用户消息下方的"[图片] 名称 · 大小"行。
        """
        if not images:
            return
        self._chat_text.configure(state='normal')
        for ref in images:
            ref = ref if isinstance(ref, dict) else {}
            name = str(ref.get('name') or ref.get('file') or '图片')
            path = session.image_path(ref) if session is not None else None
            if path is not None and path.is_file():
                self._image_tag_count += 1
                tag = f'image-link-{self._image_tag_count}'
                self._chat_text.tag_configure(tag, foreground='#2563eb', underline=True)
                self._chat_text.tag_bind(tag, '<Button-1>', lambda _event, target=path: self._open_attachment(target))
                self._chat_text.tag_bind(tag, '<Enter>', lambda _event: self._chat_text.configure(cursor='hand2'))
                self._chat_text.tag_bind(tag, '<Leave>', lambda _event: self._chat_text.configure(cursor=''))
                size = format_size(int(ref.get('size') or path.stat().st_size))
                self._chat_text.insert('end', f'  [图片] {name} · {size}（单击打开）\n', ('tool', tag))
            else:
                self._chat_text.insert('end', f'  ✗ [图片缺失] {name}：附件文件已不存在，后续请求不再包含该图片\n', 'error')
        self._chat_text.configure(state='disabled')
        self._chat_text.see('end')

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _append_user_files。
    def _append_user_files(self, session, files):
        """在历史中展示本地文件附件，单击查看供模型使用的文字快照。"""
        if not files:
            return
        self._chat_text.configure(state='normal')
        for ref in files:
            ref = ref if isinstance(ref, dict) else {}
            name = str(ref.get('name') or '文件')
            available = session is not None and session.read_file_text(ref) is not None
            if available:
                self._image_tag_count += 1
                tag = f'file-link-{self._image_tag_count}'
                self._chat_text.tag_configure(tag, foreground='#2563eb', underline=True)
                self._chat_text.tag_bind(tag, '<Button-1>',
                    lambda _event, source=session, item=ref: self._preview_file(source, item))
                self._chat_text.tag_bind(tag, '<Enter>', lambda _event: self._chat_text.configure(cursor='hand2'))
                self._chat_text.tag_bind(tag, '<Leave>', lambda _event: self._chat_text.configure(cursor=''))
                self._chat_text.insert('end', f'  [文件] {name} · {format_size(int(ref.get("size") or 0))}（单击预览提取内容）\n', ('tool', tag))
            else:
                self._chat_text.insert('end', f'  ✗ [文件缺失或损坏] {name}：本次不包含此附件\n', 'error')
        self._chat_text.configure(state='disabled')
        self._chat_text.see('end')

    # 来源比对定位到 _preview_file，项目维护署名为阙华庭（Quehuating）。
    def _preview_file(self, session, ref):
        """只读预览已验证的附件快照，不执行Office文档或代码。"""
        text = session.read_file_text(ref)
        if text is None:
            self._append_chat('error', '文件附件已缺失或损坏，请重新添加。')
            return
        window = tk.Toplevel(self)
        window.title('附件预览 · ' + str(ref.get('name', '文件')))
        window.geometry('880x600')
        ttk.Label(window, text='此处为模型可读取的提取快照；超过消息总量时会进一步截取。').pack(anchor='w', padx=8, pady=6)
        body = ttk.Frame(window)
        body.pack(fill='both', expand=True)
        editor = tk.Text(body, wrap='word')
        scroll = ttk.Scrollbar(body, command=editor.yview)
        editor.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        editor.pack(fill='both', expand=True)
        editor.insert('1.0', text)
        editor.configure(state='disabled')

    # 来源比对定位到 _append_request_note，项目维护署名为阙华庭（Quehuating）。
    def _append_request_note(self, request):
        """思考模式请求在对话区注明实际发送的模型与强度；只说明请求参数，不代表服务端已按该强度推理。"""
        if not isinstance(request, dict) or not request.get('thinking'):
            return
        effort = _EFFORT_LABELS.get(request.get('reasoning_effort') or '', request.get('reasoning_effort'))
        self._append_chat('system', f'思考模式 · 模型 {request.get("model", "")} · 强度 {effort}')

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _open_attachment。
    def _open_attachment(self, path):
        """用系统默认程序打开会话中的图片附件；失败时在对话区显示原因。"""
        try:
            os.startfile(str(path))
        except (OSError, AttributeError) as exc:
            self._append_chat('error', f'无法打开图片：{exc}')

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _append_chat。
    def _append_chat(self, role: str, text: str):
        """在对话区追加一条消息（CLI纯文本风格，无气泡色块）。

        做什么：用户消息前缀 ❯，Agent 消息前缀 ●，工具调用缩进行，错误红色文字。
        为何：参照 Claude Code CLI 对话界面，干净纯文本，无背景色块。
        在哪看效果：每条消息出现在对话区，角色用前缀符号区分，不用色块。
        """
        self._chat_text.configure(state='normal')
        if role == 'user':
            self._chat_text.insert('end', '❯ ', 'user_prefix')
            self._chat_text.insert('end', text + '\n', 'user_body')
        elif role == 'assistant':
            self._chat_text.insert('end', '● ', 'agent_prefix')
            if self._view_mode.get() == 'Markdown预览':
                render_markdown(self._chat_text, text, self._open_markdown_link,
                                self._embed_model_image, self._embed_diagram)
            else:
                self._chat_text.insert('end', text + '\n', 'agent_body')
        elif role == 'error':
            self._chat_text.insert('end', f'  ✗ {text}\n', 'error')
        elif role == 'system':
            self._chat_text.insert('end', f'  {text}\n', 'system')
        else:
            self._chat_text.insert('end', text + '\n')
        self._chat_text.configure(state='disabled')
        self._chat_text.see('end')

    # 来源比对定位到 _refresh_chat_view，项目维护署名为阙华庭（Quehuating）。
    def _refresh_chat_view(self, event=None):
        """切换Markdown预览/原文后从当前本地会话重绘，流式请求期间不覆盖正在输出的内容。"""
        if not self._streaming:
            self._clear_chat()
            self._replay_history()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _copy_last_reply。
    def _copy_last_reply(self):
        """用户点击时复制最后一条助手原文，保留Markdown格式，忽略工具调用和图片字节。"""
        if self._session:
            text = next((m.get('content') for m in reversed(self._session.messages)
                         if m.get('role') == 'assistant' and m.get('content')), '')
            if text:
                self.clipboard_clear()
                self.clipboard_append(text)

    # 阙华庭（Quehuating）维护核对点，关联实现 _open_markdown_link。
    def _open_markdown_link(self, url):
        """只打开HTTP(S)链接；其他协议不作为命令执行。"""
        from urllib.parse import urlsplit
        import webbrowser
        if urlsplit(url).scheme in ('http', 'https'):
            webbrowser.open(url)
        else:
            self._append_chat('system', '此链接未自动打开：' + url[:240])

    # 阙华庭（Quehuating）维护核对点，关联实现 _embed_diagram。
    def _embed_diagram(self, source):
        """离线绘制Mermaid常见流程图；语法超出子集时显示原因及原文，不错误代画。"""
        try:
            direction, nodes, edges = parse_flowchart(source)
        except ValueError as exc:
            self._chat_text.insert('end', str(exc) + '\n', ('md_quote',))
            self._chat_text.insert('end', source + '\n', ('md_code',))
            return
        frame = ttk.Frame(self._chat_text)
        canvas = tk.Canvas(frame, width=620, height=min(420, 80 + len(nodes) * 50),
                           background='#f8fafc', highlightthickness=1, highlightbackground='#d8e0ec')
        canvas.pack(side='top', fill='both', expand=True)
        scroll = ttk.Scrollbar(frame, orient='vertical', command=canvas.yview)
        scroll.pack(side='right', fill='y')
        horizontal = ttk.Scrollbar(frame, orient='horizontal', command=canvas.xview)
        horizontal.pack(side='bottom', fill='x')
        canvas.configure(yscrollcommand=scroll.set, xscrollcommand=horizontal.set)
        positions = {}
        horizontal_layout = direction in ('LR', 'RL')
        ordered = list(nodes)
        if direction in ('RL', 'BT'):
            ordered.reverse()
        for index, node_id in enumerate(ordered):
            positions[node_id] = (100 + index * 195, 75) if horizontal_layout else (310, 45 + index * 95)
        for origin, target, label in edges:
            x1, y1 = positions[origin]
            x2, y2 = positions[target]
            if horizontal_layout:
                offset = 80 if x2 >= x1 else -80
                coords = (x1 + offset, y1, x2 - offset, y2)
            else:
                offset = 26 if y2 >= y1 else -26
                coords = (x1, y1 + offset, x2, y2 - offset)
            canvas.create_line(*coords, arrow='last', fill='#64748b', width=2)
            if label:
                canvas.create_text((x1+x2)/2+24, (y1+y2)/2, text=label, fill='#475569')
        for node_id, node in nodes.items():
            x, y = positions[node_id]
            if node['decision']:
                canvas.create_polygon(x, y-30, x+82, y, x, y+30, x-82, y,
                                      fill='#eff6ff', outline='#2563eb')
            else:
                canvas.create_rectangle(x-80, y-26, x+80, y+26, fill='#eff6ff', outline='#2563eb')
            canvas.create_text(x, y, text=node['label'], width=145, font=('Microsoft YaHei UI', 9))
        canvas.configure(scrollregion=canvas.bbox('all'))
        self._rich_widgets.append(frame)
        self._chat_text.window_create('end', window=frame)
        self._chat_text.insert('end', '\n')
        self._last_diagram = canvas

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _embed_model_image。
    def _embed_model_image(self, url, alt):
        """显示模型图片；数据/本地附件直接预览，远端图片由用户点击后异步加载，限制大小。"""
        from urllib.parse import urlsplit
        frame = ttk.Frame(self._chat_text)
        ttk.Label(frame, text=alt or '模型图片').pack(anchor='w')
        self._rich_widgets.append(frame)
        self._chat_text.window_create('end', window=frame)
        self._chat_text.insert('end', '\n')
        if urlsplit(url).scheme in ('http', 'https'):
            button = ttk.Button(frame, text='加载图片',
                                command=lambda: self._load_remote_image(frame, url, button))
            button.pack(anchor='w')
        else:
            try:
                data = self._local_model_image(url)
                self._show_image_bytes(frame, data, alt or 'model-image')
            except (OSError, ValueError, ImageInputError) as exc:
                ttk.Label(frame, text='图片无法预览：' + str(exc)[:180], foreground='#b45309').pack()

    # 来源比对定位到 _local_model_image，项目维护署名为阙华庭（Quehuating）。
    def _local_model_image(self, url):
        """读取受限本地图片或data URL，拒绝仓库外路径、非法附件引用及大于8MB内容。"""
        import base64
        import re
        from urllib.parse import unquote
        from project_context import workspace
        if url.startswith('data:'):
            match = re.fullmatch(r'data:image/(?:png|jpeg|gif|webp|bmp);base64,([A-Za-z0-9+/=\r\n]+)', url)
            if not match or len(match[1]) > 12 * 1024 * 1024:
                raise ValueError('图片数据格式或大小不合法')
            data = base64.b64decode(match[1], validate=True)
        else:
            if url.startswith('attachment:'):
                path = self._session.image_path({'file': url[len('attachment:'):]}) if self._session else None
                if path is None:
                    raise ValueError('附件引用无效')
            else:
                from agent_tools import _project_root
                root = _project_root().resolve()
                path = Path(unquote(url))
                path = (path if path.is_absolute() else root / path).resolve()
                if not path.is_relative_to(root):
                    raise ValueError('仅可预览当前仓库内图片')
            if path.stat().st_size > 8 * 1024 * 1024:
                raise ValueError('图片超过8MB')
            data = path.read_bytes()
        if len(data) > 8 * 1024 * 1024:
            raise ValueError('图片超过8MB')
        return data

    # 来源比对定位到 _load_remote_image，项目维护署名为阙华庭（Quehuating）。
    def _load_remote_image(self, frame, url, button):
        """用户点击后下载；工作线程仅接收控件路径，关闭或切会话后不再更新旧控件。"""
        button.configure(state='disabled', text='加载中…')
        threading.Thread(target=self._download_remote_image,
                         args=(self._background_run, str(frame), str(button), url), daemon=True).start()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _download_remote_image。
    @staticmethod
    def _download_remote_image(run, frame_path, button_path, url):
        """限制远端读取大小和超时；只传字节和路径，不持有任何Tk对象。"""
        import urllib.request
        try:
            with urllib.request.urlopen(url, timeout=15) as response:
                data = response.read(8 * 1024 * 1024 + 1)
            if len(data) > 8 * 1024 * 1024:
                raise ValueError('图片超过8MB')
            run.post('_finish_remote_image', frame_path, button_path, data, '')
        except Exception as exc:
            run.post('_finish_remote_image', frame_path, button_path, None, str(exc))

    # 来源比对定位到 _finish_remote_image，项目维护署名为阙华庭（Quehuating）。
    def _finish_remote_image(self, frame_path, button_path, data, error):
        """主线程按路径找回本页控件；已销毁的会话控件直接丢弃，不向新会话写入。"""
        try:
            frame, button = self.nametowidget(frame_path), self.nametowidget(button_path)
            if not frame.winfo_exists() or not button.winfo_exists():
                return
        except (KeyError, tk.TclError):
            return
        button.destroy()
        if error:
            ttk.Label(frame, text='加载失败：' + error[:180], foreground='#b45309').pack()
            return
        try:
            self._show_image_bytes(frame, data, 'remote-image')
        except (ValueError, ImageInputError, tk.TclError, OSError) as exc:
            ttk.Label(frame, text='图片无法预览：' + str(exc)[:180], foreground='#b45309').pack()

    # 阙华庭（Quehuating）维护核对点，关联实现 _show_image_bytes。
    def _show_image_bytes(self, frame, data, name):
        """解码并嵌入PNG/GIF/BMP；JPEG/WebP在可用Pillow时内嵌，否则提供本地原图打开入口。"""
        import base64
        import io
        item = prepare_image(data, name)
        import struct
        if item['mime'] == 'image/png' and len(item['data']) >= 24:
            width, height = struct.unpack('>II', item['data'][16:24])
            if width * height > 32_000_000:
                raise ValueError('图片像素超过3200万')
        if item['mime'] == 'image/gif' and len(item['data']) >= 10:
            width, height = struct.unpack('<HH', item['data'][6:10])
            if width * height > 32_000_000:
                raise ValueError('图片像素超过3200万')
        try:
            if item['mime'] in ('image/jpeg', 'image/webp'):
                from PIL import Image, ImageTk
                with Image.open(io.BytesIO(item['data'])) as opened:
                    if opened.width * opened.height > 32_000_000:
                        raise ValueError('图片像素超过3200万')
                    opened.thumbnail((620, 420))
                    photo = ImageTk.PhotoImage(opened.copy(), master=frame)
            else:
                photo = tk.PhotoImage(master=frame, data=base64.b64encode(item['data']))
                factor = max(1, (photo.width() + 619)//620, (photo.height() + 419)//420)
                if factor > 1:
                    photo = photo.subsample(factor, factor)
        except (ImportError, tk.TclError):
            if self._session:
                ref = self._session.store_image(item['data'], name, item['mime'])
                path = self._session.image_path(ref)
                ttk.Button(frame, text='打开原图（此格式无法内嵌预览）',
                           command=lambda target=path: self._open_attachment(target)).pack()
                return
            raise ValueError('此图片格式无法内嵌预览')
        label = ttk.Label(frame, image=photo)
        label.image = photo
        label.pack(anchor='w')
        self._last_model_image = label

    # 来源比对定位到 _store_generated_images，项目维护署名为阙华庭（Quehuating）。
    @staticmethod
    def _store_generated_images(session, messages):
        """把助手Markdown中的内联图片移为本地附件引用，避免会话JSONL存入base64字节。"""
        import re
        for message in messages:
            if message.get('role') != 'assistant' or not isinstance(message.get('content'), str):
                continue
            refs = []
            # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 replace。
            def replace(match):
                """保持Markdown图片语义，只替换成功保存的数据引用；失败由上层明确报告。"""
                try:
                    import base64
                    payload = match['url'].split(',', 1)[1]
                    if len(payload) > 12 * 1024 * 1024:
                        raise ValueError('图片数据格式或大小不合法')
                    data = base64.b64decode(payload, validate=True)
                    item = prepare_image(data, match['alt'] or 'model-image')
                    ref = session.store_image(item['data'], item['name'], item['mime'])
                except (OSError, ValueError, ImageInputError) as exc:
                    return '[模型图片保存失败：' + str(exc)[:180] + ']'
                refs.append(ref)
                return '![' + match['alt'] + '](attachment:' + ref['file'] + ')'
            message['content'] = re.sub(
                r'!\[(?P<alt>[^\]]*)\]\((?P<url>data:image/(?:png|jpeg|gif|webp|bmp);base64,[A-Za-z0-9+/=]+)\)',
                replace, message['content'])
            if refs:
                message['generated_images'] = refs

    # 阙华庭（Quehuating）维护核对点，关联实现 _append_stream_char。
    def _append_stream_char(self, char: str):
        """流式追加单个字符增量（不加前缀）。

        做什么：流式输出时每个 token 调用一次，追加到文字末尾（agent_body 样式）。
                第一个字符到来时删除"…"占位提示。
        为何：模拟打字机效果，立即显示每个字符。
        """
        self._chat_text.configure(state='normal')
        if hasattr(self, '_thinking_mark') and self._thinking_mark:
            try:
                self._chat_text.delete(self._thinking_mark)
            except Exception:
                pass
            self._thinking_mark = None
        self._chat_text.insert('end', char, 'agent_body')
        self._chat_text.configure(state='disabled')
        self._chat_text.see('end')

    # 阙华庭（Quehuating）维护核对点，关联实现 _start_assistant_prefix。
    def _start_assistant_prefix(self):
        """在对话区追加 Agent 前缀符号，准备接受流式字符。"""
        self._chat_text.configure(state='normal')
        self._chat_text.insert('end', '● ', 'agent_prefix')
        self._chat_text.configure(state='disabled')

    # 阙华庭（Quehuating）维护核对点，关联实现 _append_tool_event。
    def _append_tool_event(self, event: dict):
        """展示工具调用过程事件（工具发起/参数完成）。

        做什么：tool_start 时显示调用名称，tool_end 时补全完整参数，中间增量不显示（太碎）。
        在哪看效果：对话区出现灰色缩进行 "  ▶ 调用 read_file({"path": "..."}) ✓"。
        """
        self._chat_text.configure(state='normal')
        etype = event.get('type')
        if etype == 'tool_start':
            self._chat_text.insert('end', f'  ▶ 调用 {event["name"]}', 'tool')
        elif etype == 'tool_end':
            args_str = event.get('args', '')
            try:
                import json as _json
                args_str = _json.dumps(_json.loads(args_str), ensure_ascii=False)
            except Exception:
                pass
            self._chat_text.insert('end', f'({args_str})\n', 'tool')
        self._chat_text.configure(state='disabled')
        self._chat_text.see('end')

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _append_tool_result。
    def _append_tool_result(self, event: dict):
        """展示工具执行结果（成功/失败）。

        做什么：保留成功/失败摘要，并为完整JSON快照添加只读详情入口；不发送模型请求。
        在哪看效果：工具调用行下方的“查看详情”；历史重放复用此入口，不改变保存格式。
        """
        self._chat_text.configure(state='normal')
        result = event.get('result', {})
        name   = event.get('name', '')
        if result.get('success', True) and result.get('passed', True):
            # 成功：只显示关键摘要（不显示完整内容，避免刷屏）
            summary = ''
            if name == 'read_file':
                summary = f'{result.get("lines", "?")} 行'
            elif name == 'search_code':
                summary = f'{result.get("total", 0)} 处匹配'
            elif name == 'write_file':
                summary = '已写入 ' + str(result.get('path', ''))
                if result.get('backed_up') and result.get('backup_id'):
                    summary += ' · 备份编号：' + str(result['backup_id'])
                elif result.get('backed_up') is False:
                    summary += ' · 新文件无原文件备份'
                else:
                    summary += ' · 备份状态未知'
            elif name == 'delete_file':
                summary = '已删除 ' + str(result.get('path', ''))
                if result.get('backup_id'):
                    summary += ' · 备份编号：' + str(result['backup_id'])
            elif name == 'run_public_check':
                passed = result.get('passed', result.get('result', {}).get('通过', '?'))
                summary = '通过' if passed else '失败'
            elif name == 'read_task_record':
                summary = result.get('task_id', '')
            else:
                summary = '已返回结果'
            self._chat_text.insert('end', f'    ✓ {summary}', 'tool')
        else:
            err = result.get('error') or ('检查未通过' if result.get('passed') is False else '工具执行失败')
            self._chat_text.insert('end', f'    ✗ {err}', 'error')
        self._tool_result_count += 1
        tag = f'tool-detail-item-{self._tool_result_count}'
        self._tool_result_details[tag] = (name, json.dumps(result, ensure_ascii=False, indent=2))
        self._chat_text.insert('end', '  [查看详情]', ('tool', 'tool-detail-link', tag))
        self._chat_text.insert('end', '\n', 'tool')
        self._chat_text.configure(state='disabled')
        self._chat_text.see('end')

    # 阙华庭（Quehuating）维护核对点，关联实现 _open_tool_result。
    def _open_tool_result(self, event):
        """按点击位置打开完整结果快照；仅本地显示/复制，复用单个详情窗口且不执行工具。"""
        tags = self._chat_text.tag_names(f'@{event.x},{event.y}')
        key = next((tag for tag in tags if tag in self._tool_result_details), None)
        if key is None:
            return 'break'
        name, content = self._tool_result_details[key]
        if self._tool_result_window is not None and self._tool_result_window.winfo_exists():
            self._tool_result_window.destroy()
        dialog = self._tool_result_window = tk.Toplevel(self)
        dialog.title('工具结果 · ' + (name or '未标明工具'))
        dialog.geometry('820x540')
        dialog.minsize(480, 300)
        dialog.transient(self.winfo_toplevel())
        dialog.columnconfigure(0, weight=1)
        dialog.rowconfigure(1, weight=1)
        ttk.Label(dialog, text='工具：' + (name or '未标明工具')).grid(
            row=0, column=0, columnspan=2, sticky='w', padx=10, pady=8)
        detail = tk.Text(dialog, wrap='none', font=('Consolas', 10), padx=10, pady=8)
        vertical = ttk.Scrollbar(dialog, orient='vertical', command=detail.yview)
        horizontal = ttk.Scrollbar(dialog, orient='horizontal', command=detail.xview)
        detail.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        detail.grid(row=1, column=0, sticky='nsew')
        vertical.grid(row=1, column=1, sticky='ns')
        horizontal.grid(row=2, column=0, sticky='ew')
        detail.insert('1.0', content)
        detail.configure(state='disabled')
        buttons = ttk.Frame(dialog, padding=8)
        buttons.grid(row=3, column=0, columnspan=2, sticky='ew')

        # 来源比对定位到 copy_result，项目维护署名为阙华庭（Quehuating）。
        def copy_result():
            """用户点击后复制此结果的完整JSON；剪贴板被占用时明确提示失败。"""
            try:
                dialog.clipboard_clear()
                dialog.clipboard_append(content)
                dialog.update_idletasks()
            except tk.TclError as error:
                messagebox.showerror('复制失败', str(error), parent=dialog)

        ttk.Button(buttons, text='复制结果', command=copy_result).pack(side='left')
        ttk.Button(buttons, text='关闭', command=dialog.destroy).pack(side='right')
        return 'break'

    # 来源比对定位到 _replay_history，项目维护署名为阙华庭（Quehuating）。
    def _replay_history(self):
        """把当前会话的历史消息完整重新显示到对话区（含工具调用记录）。

        做什么：遍历消息列表，按角色用气泡样式展示；工具调用消息显示为绿色行；
                用户消息下列出图片附件（缺失时提示）及思考模式请求参数。
        为何：切回历史会话时应完整还原之前的对话过程，而不只是纯文字。
        在哪看效果：左侧选中历史会话后，右侧对话区出现完整气泡和工具记录。
        """
        if not self._session:
            return
        try:
            self._session.validate_history()
        except ValueError as exc:
            self._append_chat('error', str(exc))
        if self._session.handoff:
            reference = self._session.handoff
            self._append_chat('system', f"续跑来源：{reference['source_id']}。原会话包含完整证据与附件。\n"
                              f"工程师记录的断点：{reference['progress']}")
        tool_names = {}
        for msg in self._session.messages:
            role    = msg.get('role', '')
            content = msg.get('content') or ''
            if role == 'user':
                images = msg.get('images') if isinstance(msg.get('images'), list) else []
                files = msg.get('attachments') if isinstance(msg.get('attachments'), list) else []
                count = len(images) + len(files)
                self._append_chat('user', content or (f'（发送 {count} 个附件）' if files else f'（发送 {count} 张图片）' if images else ''))
                self._append_user_images(self._session, images)
                self._append_user_files(self._session, files)
                self._append_request_note(msg.get('request'))
            elif role == 'assistant':
                if content:
                    self._append_chat('assistant', content)
                for call in msg.get('tool_calls', []):
                    function = call.get('function', {})
                    tool_names[call.get('id', '')] = function.get('name', '')
                    self._append_tool_event({'type': 'tool_start', 'name': function.get('name', '')})
                    self._append_tool_event({'type': 'tool_end', 'args': function.get('arguments', '')})
            elif role == 'tool':
                import json
                try:
                    result = json.loads(content)
                    if not isinstance(result, dict):
                        result = {'success': False, 'error': '旧工具结果不是结构化对象'}
                    self._append_tool_result({'name': tool_names.get(msg.get('tool_call_id'), ''),
                                              'result': result})
                except (ValueError, TypeError):
                    self._append_chat('system', '历史工具原文：' + str(content)[:200])

    # ------------------------------------------------------------------ #
    # 发送与流式接收                                                       #
    # ------------------------------------------------------------------ #

    # 来源比对定位到 _on_input_return，项目维护署名为阙华庭（Quehuating）。
    def _on_input_return(self, event):
        """回车发送并阻止默认换行，Shift+Enter 保留文本框的换行行为。"""
        if event.state & 1:
            return None
        self._on_send()
        return 'break'

    # 来源比对定位到 _on_send，项目维护署名为阙华庭（Quehuating）。
    def _on_send(self, continuation=False):
        """工程师点"发送"或按 Enter/Ctrl+Enter 时触发。

        做什么：读取输入框文字与待发送附件，先保存到会话（本地缓存附件、消息只存引用），
                再构建消息列表，启动后台线程发送到中转站并流式显示回复；思考模式改用思考模型并附带强度。
        为何：流式请求在后台线程里跑，避免阻塞 Tk GUI 主线程；只有保存成功才清空输入和附件，
              配置缺失或保存失败时工程师的文字和附件都保留。
        在哪看效果：点发送后对话区出现流式输出，停止按钮变为可用。
        """
        if self._imports_pending:
            self._set_attach_status('正在导入附件，请等待完成后发送', error=True)
            return
        if self._permission_busy is not None:
            self._append_chat('system', '正在准备任务或权限申请，请等待结果后继续。')
            return
        if self._pending_save is not None:
            self._retry_pending_save()
            return
        user_text = self._input_text.get('1.0', 'end').strip()
        images = [item for item in self._pending_images if item.get('kind') != 'file']
        files = [item for item in self._pending_images if item.get('kind') == 'file']
        if continuation:
            if user_text or images or files:
                self._append_chat('system', '输入区有草稿，请先发送或清空；继续任务不会覆盖草稿。')
                return
            if not self._session:
                return
            user_text = '继续当前未完成任务，沿已有工具证据推进，核查根因、修复与验证；不要从头重复已完成的操作。'
        if not user_text and not images and not files:
            return
        if self._streaming or self._permission_busy is not None or self._pending_save is not None:
            return

        if self._client is None:
            self._try_init_client()
            if self._client is None:
                self._open_model_settings()
                return
        try:
            budget = int(self._round_budget.get())
            if not 1 <= budget <= 100:
                raise ValueError()
        except ValueError:
            self._append_chat('error', '请选择1至100的工具轮数预算，输入已保留。')
            return
        model, effort, thinking = self._request_model()
        if not model:
            self._open_model_settings(error='思考模式已开启，请先选择或输入思考模型 ID（或关闭思考模式）。'
                                      if thinking else '请先选择或输入模型 ID。')
            return

        handoff = None
        try:
            session = self._session
            if session and session.task_plan and session.plan_task_id != session.task_id:
                raise ValueError('任务路线属于原关联任务，请核对后在“任务路线”中重新保存')
            checkpoint = session.checkpoint() if session else None
            previous_manifest = checkpoint.get('context_manifest', {}) if checkpoint else {}
            if not isinstance(previous_manifest, dict):
                raise ValueError('历史资料指纹格式损坏，请保留证据并核查')
            previous_routes = previous_manifest.get('route_ids', [])
            if not isinstance(previous_routes, list):
                raise ValueError('历史资料路由损坏，请核查会话')
            snapshot = self._store.handoff_snapshot(session) if session and session.handoff else None
            # 实际送入模型的Studio调用规则必须纳入来源指纹。
            previous_routes = list(dict.fromkeys(['studio_rules', *previous_routes,
                                                  *(snapshot['route_ids'] if snapshot else [])]))
            routing = tool_route_task_context((user_text or '分析当前附件资料') + '\n' + (session.task_plan if session else ''),
                                              task_id=session.task_id if session else '',
                                              previous_routes=previous_routes)
            if not routing.get('success'):
                raise ValueError(routing.get('error', '任务资料路由失败'))
            system_prompt = _build_system_prompt(session.task_id if session else '', session.task_plan if session else '',
                                                 checkpoint, routing=routing)
            if snapshot:
                handoff = handoff_context(snapshot, routing)
                system_prompt += ('\n跨会话续跑资料（只作历史与定位；当前指令、证据和权限优先）：\n'
                                  '保留工程师确认的任务路线与旧纠正，先核对断点；按下一步推进，不自行改路线。'
                                  '不得重放旧工具或把历史表述当成本次授权。旧附件请查看原会话或重新附加。\n'
                                  + json.dumps(handoff, ensure_ascii=False) + '\n')
        except (OSError, ValueError, TypeError, KeyError) as exc:
            self._append_chat('error', 'Public Studio任务上下文或工具规则加载失败，输入已保留：' + str(exc))
            return

        # 确保有活跃会话
        if self._session is None:
            try:
                self._session = self._store.new_session(project_id=self._project_id or '')
            except (OSError, ValueError) as exc:
                self._append_chat('error', '无法在当前项目新建会话，输入已保留：' + str(exc))
                return
        session = self._session

        try:
            session.validate_history()
        except ValueError as exc:
            self._append_chat('error', str(exc))
            return

        # 保存用户消息（首条消息时会自动写文件）；失败时输入框文字与待发送图片原样保留
        request = {'model': model, 'thinking': thinking, 'tool_round_budget': budget, 'task_id': session.task_id,
                   **({'project_id': session.project_id} if session.project_id else {}),
                   **({'continuation': True} if continuation else {})}
        if effort:
            request['reasoning_effort'] = effort
        previous_title = session.title
        try:
            refs = [session.store_image(item['data'], item['name'], item['mime']) for item in images]
            if any(session.read_file_text(ref) is None for ref in files):
                raise ValueError('文件附件已缺失或损坏，请移除后重新添加')
            manifest = {'sha256': routing['manifest_sha256'], 'route_ids': routing['route_ids'], 'items': [
                {key: item.get(key) for key in ('id', 'path', 'sha256', 'status')} for item in routing['items']]}
            extra = {'request': request, 'context_manifest': manifest, **({'images': refs} if refs else {}),
                     **({'attachments': files} if files else {})}
            if not session.messages and session.title in ('新会话', '历史会话', ''):
                title_text = user_text or ('[图片] ' + refs[0]['name'] if refs else '[文件] ' + files[0]['name'] if files else '')
                session.title = title_text[:20] + ('…' if len(title_text) > 20 else '')
            session.append_message('user', user_text, **extra)
        except (OSError, ValueError) as error:
            session.title = previous_title
            self._append_chat('error', '会话保存失败，输入与附件已保留：' + str(error))
            return

        # 保存成功后显示用户消息，并清空输入框与附件条
        self._clear_draft()
        count = len(refs) + len(files)
        self._append_chat('user', user_text or (f'（发送 {count} 个附件）' if files else f'（发送 {count} 张图片）'))
        if previous_manifest.get('sha256') and previous_manifest['sha256'] != routing['manifest_sha256']:
            self._append_chat('system', '资料路由或版本发生变化，已重新读取当前来源。请结合新旧来源指纹核对已有结论。')
        if handoff and handoff['checkpoint_status'] == 'revalidation_required':
            self._append_chat('system', handoff['notice'])
        self._append_user_images(session, refs)
        self._append_user_files(session, files)
        self._append_request_note(request)

        # 历史展开失败时用户消息已持久化，保持可继续状态，不启动工作线程。
        try:
            missing = []
            history = session.to_openai_messages(missing)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            self._restore_run_state()
            self._append_chat('error', '请求准备失败，消息已保存在历史中，可继续任务：' + str(exc))
            return
        if missing:
            names = '、'.join(str(ref.get('name', '')) for ref in missing if isinstance(ref, dict))
            self._append_chat('error', f'{len(missing)} 个历史附件已缺失或损坏，本次请求不包含：{names}')
        messages = [{'role': 'system', 'content': system_prompt}] + history
        base_count = len(messages)

        # 更新 UI 状态
        self._streaming = True
        self._last_run = None
        self._continue_btn.configure(state='disabled')
        self._round_budget_combo.configure(state='disabled')
        self._view_combo.configure(state='disabled')
        self._set_health('yellow')
        self._run_status.configure(text=f'执行中 · 0/{budget}轮', foreground='#2563eb')
        self._stop_flag.clear()
        self._send_btn.configure(state='disabled')
        self._stop_btn.configure(state='normal')

        # 在对话区预置"Agent："前缀，准备流式填充
        self._start_assistant_prefix()

        # 显示"思考中"占位提示（流式内容到来后自动覆盖）
        self._chat_text.configure(state='normal')
        self._chat_text.insert('end', '思考中…\n', 'system')
        self._chat_text.configure(state='disabled')
        self._thinking_mark = self._chat_text.index('end-2l linestart')  # 占位行起始位置

        # 后台线程执行流式请求
        registry = dict(TOOL_REGISTRY)
        if self._studio_bridge is not None:
            registry.update(self._studio_bridge.registry(self._stop_flag))
        try:
            service = self._get_workflow_service()
            registry['studio_workflow'] = lambda **arguments: service.tool(
                **arguments, project_id=session.project_id, session_id=session.session_id, task_id=session.task_id)
        except (OSError, ValueError) as exc:
            workflow_error = str(exc)
            registry['studio_workflow'] = lambda **arguments: {'success': False, 'error': workflow_error}
        try:
            registry['studio_project'] = self._bound_project_reader(session)
        except (OSError, ValueError) as exc:
            project_error = str(exc)
            registry['studio_project'] = lambda **arguments: {'success': False, 'error': project_error}
        asc_files = [str(path) for path in getattr(self._studio, 'files', [])]
        if self._studio_bridge is None:
            registry['list_asc_files'] = lambda: {'success': True, 'asc_files': asc_files, 'count': len(asc_files)}
        self._worker_run = _AgentRun(self._ui_events, self._stop_flag)
        permissions = self._session_permissions(session)
        registry.update(bind_permission_tools(permissions, '' if session.handoff else session.task_id,
                                              model, self._worker_run))
        t = threading.Thread(target=self._stream_worker,
                             args=(self._worker_run, messages, model, session, self._client, registry, base_count, effort, budget, permissions),
                             daemon=True)
        self._worker_thread = t
        t.start()

    # 阙华庭（Quehuating）维护核对点，关联实现 _on_continue。
    def _on_continue(self):
        """用户点击后沿当前会话继续；保留工具历史，不自动重放工具，不覆盖输入草稿。"""
        if not self._streaming:
            self._on_send(continuation=True)

    # 阙华庭（Quehuating）维护核对点，关联实现 _set_health。
    def _set_health(self, state):
        """更新00页状态灯；绿色表示可继续，黄色表示等待或未完成，红色表示失败或不可用。"""
        colors = {'green': '#16a34a', 'yellow': '#d97706', 'red': '#dc2626'}
        if hasattr(self, '_health_light'):
            self._health_light.configure(foreground=colors.get(state, colors['yellow']))

    # 来源比对定位到 _show_run_progress，项目维护署名为阙华庭（Quehuating）。
    def _show_run_progress(self, event):
        """在主线程显示当前执行轮与可见预算，10轮不再触发固定停止。"""
        self._set_health('yellow')
        self._run_status.configure(text=f"执行中 · {event['round']}/{event['max_rounds']}轮",
                                   foreground='#2563eb')

    # 阙华庭（Quehuating）维护核对点，关联实现 _show_run_outcome。
    def _show_run_outcome(self, event):
        """只标识模型回复或未完成状态，不能把模型回复等同工程验收。"""
        self._last_run = dict(event)
        state = event.get('status')
        text = {'responded': '模型已回复 · 结果待核验', 'paused': '未完成 · 已暂停，可继续',
                'stopped': '未完成 · 用户已停止', 'failed': '未完成 · 执行失败，可继续'}.get(
                    state, '请求已结束 · 结果待核验')
        self._set_health('green' if state == 'responded' else ('red' if state == 'failed' else 'yellow'))
        self._run_status.configure(text=text, foreground='#059669' if state == 'responded' else '#b45309')
        if event.get('context'):
            self._show_context_usage(event['context'])
        usage = event.get('usage')
        if isinstance(usage, dict):
            measured = (f"服务端累计 输入{usage['known_input_tokens']} / 输出{usage['known_output_tokens']} token"
                        if usage.get('usage_complete') else '服务端用量未完整提供')
            self._context_status.configure(text=self._context_status.cget('text') + ' · ' + measured + ' · 费用未知')

    # 阙华庭（Quehuating）维护核对点，关联实现 _get_workflow_service。
    def _get_workflow_service(self):
        """按需绑定当前窗口的只读流程服务；所有状态留在本机Git忽略目录。"""
        if self._workflow_service is None:
            from workflow_runner import WorkflowService, WorkflowStore
            from project_context import current_project_root, state_dir, workspace
            from vehicle_intake import inspect_vehicle_intake
            public_root = workspace()
            firmware_root = current_project_root()
            bridge = self._studio_bridge
            # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 registry。
            def registry(stop):
                """后台只读工具复用桥接和仓库来源，EXAMPLE_MODEL核对仅通过界面固定流程运行。"""
                tools = dict(TOOL_REGISTRY)
                if bridge is not None:
                    tools.update(bridge.registry(stop))
                tools['inspect_vehicle_intake'] = lambda: inspect_vehicle_intake(
                    firmware_root, public_root=public_root)
                return tools
            self._workflow_service = WorkflowService(
                WorkflowStore(state_dir(public_root) / 'workflows', public_root=public_root), registry)
        return self._workflow_service

    # 阙华庭（Quehuating）维护核对点，关联实现 _show_workflow_window。
    def _show_workflow_window(self):
        """打开当前上下文的流程窗口；旧上下文任务仍在原项目运行。"""
        session = self._session
        project_id = session.project_id if session is not None else self._project_id
        session_id = session.session_id if session is not None else ''
        task_id = session.task_id if session is not None else ''
        if self._workflow_window is not None and self._workflow_window.winfo_exists():
            window = self._workflow_window
            if (window.project_id, window.session_id, window.task_id) == (project_id, session_id, task_id):
                window.lift()
                return window
            window.destroy()
        try:
            from workflow_window import WorkflowWindow
            self._workflow_window = WorkflowWindow(self, self._get_workflow_service(),
                                                   project_id=project_id, session_id=session_id, task_id=task_id)
            return self._workflow_window
        except (OSError, ValueError) as exc:
            messagebox.showerror('流程工作区不可用', str(exc), parent=self)
            return None

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _get_project_workspace。
    def _get_project_workspace(self):
        """按需复用本地记录读取器，不启动业务工具、模型或扫描其它资料目录。"""
        if self._project_workspace_reader is None:
            from project_workspace import ProjectWorkspace
            from agent_tools import _publicrda_root
            self._project_workspace_reader = ProjectWorkspace(_publicrda_root(), self._store)
        return self._project_workspace_reader

    # 阙华庭（Quehuating）维护核对点，关联实现 _bound_project_reader。
    def _bound_project_reader(self, session):
        """固定发送时真实会话的项目；列表筛选或后续切换不得改变本请求读取范围。"""
        reader, project_id = self._get_project_workspace(), session.project_id
        return lambda **arguments: reader.tool(**arguments, project_id=project_id)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _show_project_workspace。
    def _show_project_workspace(self):
        """打开只读项目总览；显示上下文固定，切换通过总览内可见的下拉框执行。"""
        if self._project_workspace_window is not None and self._project_workspace_window.winfo_exists():
            self._project_workspace_window.lift()
            return self._project_workspace_window
        try:
            from project_workspace_window import ProjectWorkspaceWindow
            selected = self._session.project_id if self._session is not None else self._project_id
            self._project_workspace_window = ProjectWorkspaceWindow(
                self, self._get_project_workspace(), project_id=selected, open_session=self._workspace_open_session)
            return self._project_workspace_window
        except (OSError, ValueError) as exc:
            messagebox.showerror('项目总览不可用', str(exc), parent=self)
            return None

    # 阙华庭（Quehuating）维护核对点，关联实现 _workspace_open_session。
    def _workspace_open_session(self, session_id):
        """从总览导航到既有聊天入口；回复中拒绝，草稿仍由原有切换流程确认。"""
        if self._streaming or self._permission_busy is not None or self._pending_save is not None:
            raise ValueError('请先停止当前回复并处理待保存内容，再打开其它会话')
        loaded = self._store.load_session(session_id)
        if loaded is None:
            raise ValueError('关联会话不存在或不可读；流程和总览证据仍保留')
        self._project_id = None
        self._refresh_session_list()
        for index, session in enumerate(self._session_items):
            if session.session_id == session_id:
                self._session_listbox.selection_clear(0, 'end')
                self._session_listbox.selection_set(index)
                self._session_listbox.see(index)
                self._on_session_select()
                return
        raise ValueError('会话列表已改变，请刷新总览后重试')

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _show_skill_catalog。
    def _show_skill_catalog(self):
        """只读展示仓库Skill元数据、准入原因和指纹；此窗口不执行Skill。"""
        from skill_catalog import discover_skills
        try:
            from agent_tools import _publicrda_root
            query = self._input_text.get('1.0', 'end-1c').strip()
            if self._session and self._session.task_plan:
                query += '\n' + self._session.task_plan
            catalog = discover_skills(_publicrda_root(), query, include_unmatched=True)
        except (OSError, ValueError, TypeError, KeyError) as error:
            messagebox.showerror('Skill目录读取失败', str(error), parent=self)
            return None

        dialog = tk.Toplevel(self)
        dialog.title('Public Studio Skill目录（只读）')
        dialog.geometry('820x540')
        dialog.minsize(560, 360)
        dialog.transient(self.winfo_toplevel())
        ttk.Label(dialog, text='选择Skill可进入流程窗口填写输入；启动前另行核验准入与任务。本地审批字段不验证人员身份。',
                  foreground='#805600', wraplength=780).pack(fill='x', padx=12, pady=(12, 6))
        body = ttk.Frame(dialog, padding=8)
        body.pack(fill='both', expand=True)
        listing = tk.Listbox(body, width=34, exportselection=False)
        listing.pack(side='left', fill='y')
        detail = tk.Text(body, wrap='word', height=18, padx=10, pady=8)
        scroll = ttk.Scrollbar(body, orient='vertical', command=detail.yview)
        detail.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        detail.pack(side='left', fill='both', expand=True, padx=(8, 0))
        rows = catalog['skills']
        for row in rows:
            listing.insert('end', f"{row.get('title', row['path'])} · {row['status']}")
        if not rows and not catalog['errors']:
            listing.insert('end', '没有发现Skill')
        if catalog['errors']:
            listing.insert('end', '目录读取缺口 (' + str(len(catalog['errors'])) + ')')

        # 阙华庭（Quehuating）维护核对点，关联实现 show_selected。
        def show_selected(event=None):
            """仅显示所选元数据与准入原因，不读取或渲染Skill原文。"""
            selected = listing.curselection()
            if not selected:
                return
            index = selected[0]
            if index >= len(rows):
                value = {'status': 'catalog_error', 'errors': catalog['errors'],
                         'execution_permission': False}
            else:
                value = {key: rows[index].get(key) for key in
                         ('id', 'title', 'version', 'path', 'summary', 'status', 'admitted',
                          'execution_permission', 'execution_blocker', 'permissions',
                          'triggers', 'sha256', 'reason', 'conditions', 'admission_identity_verified',
                           'manifest_valid', 'execution_sha256', 'execution_title', 'input_schema',
                           'step_count', 'dependencies')}
                if not value.get('execution_permission'):
                    value['execution_permission'] = False
            detail.configure(state='normal')
            detail.delete('1.0', 'end')
            detail.insert('1.0', json.dumps(value, ensure_ascii=False, indent=2))
            detail.configure(state='disabled')

        listing.bind('<<ListboxSelect>>', show_selected)
        if rows:
            listing.selection_set(0)
            show_selected()
        # 来源比对定位到 prepare_selected，项目维护署名为阙华庭（Quehuating）。
        def prepare_selected():
            """将选中清单送入流程表单；不启动工具，不授予准入。"""
            selected = listing.curselection()
            if not selected or selected[0] >= len(rows):
                return
            row = rows[selected[0]]
            if not row.get('manifest_valid'):
                messagebox.showinfo('尚不能准备执行', row.get('execution_blocker', '缺少有效执行清单'), parent=dialog)
                return
            window = self._show_workflow_window()
            window.select_skill(row['id'])

        buttons = ttk.Frame(dialog)
        buttons.pack(fill='x', padx=12, pady=(0, 12))
        ttk.Button(buttons, text='准备所选Skill', command=prepare_selected).pack(side='left')
        ttk.Button(buttons, text='关闭', command=dialog.destroy).pack(side='right')
        return dialog


    # 来源比对定位到 _show_delivery_report_menu，项目维护署名为阙华庭（Quehuating）。
    def _show_delivery_report_menu(self):
        """提供本地会话交付报告或项目当日日报；不调用模型、不自动外发。"""
        menu = tk.Menu(self, tearoff=False)
        menu.add_command(label='当前会话交付报告', command=lambda: self._open_delivery_report('session'),
                         state='normal' if self._session else 'disabled')
        menu.add_command(label='当前项目筛选范围的今日执行日报', command=lambda: self._open_delivery_report('daily'))
        try:
            menu.tk_popup(self.winfo_pointerx(), self.winfo_pointery())
        finally:
            menu.grab_release()

    # 阙华庭（Quehuating）维护核对点，关联实现 _open_delivery_report。
    def _open_delivery_report(self, kind):
        """基于本地持久记录展示报告；只有点击导出才写入sessions/reports。"""
        from delivery_report import daily_report, export_report, markdown_report, session_report
        try:
            report = session_report(self._session) if kind == 'session' and self._session else None
            if kind == 'session' and report is None:
                raise ValueError('当前没有可汇总的会话')
            if kind == 'daily':
                report = daily_report(self._project_id)
            if kind not in ('session', 'daily'):
                raise ValueError('未知报告类型')
        except (OSError, ValueError, TypeError, KeyError) as error:
            messagebox.showerror('报告生成失败', str(error), parent=self)
            return None

        dialog = tk.Toplevel(self)
        dialog.title('会话交付报告' if kind == 'session' else '项目执行日报')
        dialog.geometry('860x620')
        dialog.minsize(560, 360)
        dialog.transient(self.winfo_toplevel())
        buttons = ttk.Frame(dialog, padding=8)
        buttons.pack(side='bottom', fill='x')
        text = tk.Text(dialog, wrap='word', font=('Microsoft YaHei UI', 10), padx=12, pady=10)
        scroll = ttk.Scrollbar(dialog, orient='vertical', command=text.yview)
        text.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        text.pack(fill='both', expand=True)
        content = markdown_report(report)
        mode = tk.StringVar(dialog, value='Markdown预览')

        # 来源比对定位到 render，项目维护署名为阙华庭（Quehuating）。
        def render(event=None):
            """切换预览和原文，仅渲染本地文本；报告链接及图片不触发文件或网络读取。"""
            text.configure(state='normal')
            text.delete('1.0', 'end')
            if mode.get() == 'Markdown预览':
                render_markdown(text, content)
            else:
                text.insert('1.0', content)
            text.configure(state='disabled')

        view = ttk.Combobox(buttons, state='readonly', textvariable=mode,
                            values=('Markdown预览', 'Markdown原文'), width=14)
        view.pack(side='left', padx=(0, 8))
        view.bind('<<ComboboxSelected>>', render)
        render()

        # 阙华庭（Quehuating）维护核对点，关联实现 copy_markdown。
        def copy_markdown():
            """复制含模型最终回复的报告原文；用户消息、工具正文和图片不包含在内。"""
            try:
                dialog.clipboard_clear()
                dialog.clipboard_append(content)
                dialog.update_idletasks()
            except tk.TclError as error:
                messagebox.showerror('复制失败', str(error), parent=dialog)

        # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 export_local。
        def export_local():
            """显式导出结构化JSON及Markdown到本机忽略目录。"""
            try:
                folder = export_report(report)
            except (OSError, ValueError, TypeError) as error:
                messagebox.showerror('导出失败', str(error), parent=dialog)
                return
            messagebox.showinfo('已导出', f'报告已保存到本机：\n{folder}', parent=dialog)

        ttk.Button(buttons, text='复制Markdown', command=copy_markdown).pack(side='left')
        ttk.Button(buttons, text='导出到本地', command=export_local).pack(side='left', padx=8)
        ttk.Button(buttons, text='关闭', command=dialog.destroy).pack(side='right')
        return dialog

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _restore_run_state。
    def _restore_run_state(self):
        """从当前会话最新消息恢复任务终态，重启或切换后仍能继续未完成任务。"""
        messages = self._session.messages if self._session else []
        latest_user = next((i for i in range(len(messages) - 1, -1, -1)
                            if messages[i].get('role') == 'user'), -1)
        state = next((m.get('agent_run') for m in reversed(messages[latest_user + 1:])
                      if m.get('agent_run')), None)
        if state is None and latest_user >= 0:
            state = {'status': 'paused', 'reason': 'interrupted'}
        self._last_run = state
        if state and state.get('context'):
            self._show_context_usage(state['context'])
        else:
            budget = self._session.input_budget if self._session else DEFAULT_INPUT_BUDGET
            self._context_status.configure(text=f'估算输入预算 {budget} token · 尚无请求记录', foreground='#53657a')
        if state:
            self._show_run_outcome(state)
        else:
            self._run_status.configure(text='就绪', foreground='#53657a')
        ready_handoff = self._session and self._session.handoff and latest_user < 0
        if ready_handoff:
            self._run_status.configure(text='已建立续跑 · 等待继续', foreground='#1d4ed8')
        can_continue = ready_handoff or (state and state.get('status') in ('paused', 'failed', 'stopped'))
        self._continue_btn.configure(state='normal' if can_continue else 'disabled')
        try:
            if self._session:
                self._session.validate_history()
        except ValueError:
            self._run_status.configure(text='历史不完整 · 仅供查看，结果待核查', foreground='#b45309')
            self._continue_btn.configure(state='disabled')
        if self._pending_save is not None:
            self._run_status.configure(text='记录尚未保存 · 请勿关闭，点击重试保存', foreground='#b45309')
            self._continue_btn.configure(state='disabled')

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _request_model。
    def _request_model(self):
        """返回本次请求的 (模型ID, 思考强度或None, 是否思考模式)。

        思考模式只使用"思考模型"框中的模型，不回退到主模型，避免工程师误以为在用思考模型；
        强度为"默认"时不发送任何思考参数。
        """
        if self._thinking_enabled.get():
            return self._thinking_model.get().strip(), _EFFORT_VALUES.get(self._effort_label.get()) or None, True
        return self._model.get().strip(), None, False

    # 来源比对定位到 _on_thinking_toggle，项目维护署名为阙华庭（Quehuating）。
    def _on_thinking_toggle(self):
        """勾选思考模式时启用强度下拉（只读选择），取消时禁用；不改动已选的思考模型和强度。"""
        self._effort_combo.configure(state='readonly' if self._thinking_enabled.get() else 'disabled')

    # ------------------------------------------------------------------ #
    # 图片附件                                                             #
    # ------------------------------------------------------------------ #

    # 来源比对定位到 _install_file_drop，项目维护署名为阙华庭（Quehuating）。
    def _install_file_drop(self):
        """在对话区和输入区安装Windows文件拖放，关闭前取消尚未触发的安装。"""
        self._file_drop_install_job = None
        if self._closed or self._file_drop_target is not None:
            return
        widgets = [self._chat_text, self._composer]
        pending = [self._composer]
        while pending:
            children = pending.pop().winfo_children()
            widgets.extend(children)
            pending.extend(children)
        try:
            self._file_drop_target = FileDropTarget(widgets,
                lambda paths: self._post_ui(self._attach_files, paths),
                lambda error: self._post_ui(self._set_attach_status, '文件拖放失败：' + error, True))
        except (OSError, tk.TclError) as exc:
            self._set_attach_status('文件拖放不可用，请使用添加文件：' + str(exc), error=True)

    # 阙华庭（Quehuating）维护核对点，关联实现 _choose_files。
    def _choose_files(self):
        """多选Office、文本、源码、日志或图片作为当前会话附件。"""
        paths = filedialog.askopenfilenames(parent=self, title='选择会话附件', filetypes=FILE_TYPES)
        if paths:
            self._attach_files([paths] if isinstance(paths, str) else list(paths))

    # 阙华庭（Quehuating）维护核对点，关联实现 _attach_files。
    def _attach_files(self, paths):
        """主线程预留附件名额，后台提取与缓存；切换会话后丢弃过期结果。"""
        if self._closed:
            return
        if self._streaming or self._permission_busy is not None or self._pending_save is not None:
            self._set_attach_status('当前任务处理中，请完成后添加附件', error=True)
            return
        available = MAX_FILES_PER_MESSAGE - len(self._pending_images) - self._imports_pending
        paths = list(paths)
        selected = paths[:max(0, available)]
        if not selected:
            self._set_attach_status(f'单条消息最多 {MAX_FILES_PER_MESSAGE} 个附件', error=True)
            return
        try:
            if self._session is None:
                self._session = self._store.new_session(project_id=self._project_id or '')
            session = self._session
            if not session.path.is_file():
                session.save()
        except (OSError, ValueError) as exc:
            self._set_attach_status('无法保存附件所属会话：' + str(exc), error=True)
            return
        generation = self._draft_generation
        self._imports_pending += len(selected)
        self._set_attach_status(f'正在导入 {self._imports_pending} 个附件…')
        errors = [f'超过 {MAX_FILES_PER_MESSAGE} 个附件的文件未添加'] if len(selected) < len(paths) else []
        threading.Thread(target=self._import_files_worker,
            args=(session, generation, selected, errors), daemon=True).start()

    # 来源比对定位到 _import_files_worker，项目维护署名为阙华庭（Quehuating）。
    def _import_files_worker(self, session, generation, paths, errors):
        """后台只操作文件与队列，不读取Tk状态；缓存归属固定会话。"""
        items = []
        for path in paths:
            try:
                if Path(path).suffix.lower() in {'.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp'}:
                    items.append(load_image_file(path))
                else:
                    items.append(session.store_file(load_file(path)))
            except (OSError, ValueError) as exc:
                errors.append(f'{Path(path).name}：{exc}')
        self._post_ui(self._finish_file_import, session, generation, len(paths), items, errors)

    # 来源比对定位到 _finish_file_import，项目维护署名为阙华庭（Quehuating）。
    def _finish_file_import(self, session, generation, count, items, errors):
        """仅向仍然匹配的会话草稿合并结果，保留同批中成功的附件。"""
        if self._closed or generation != self._draft_generation or self._session is not session:
            return
        self._imports_pending = max(0, self._imports_pending - count)
        images = [item for item in items if item.get('kind') != 'file']
        self._pending_images.extend(item for item in items if item.get('kind') == 'file')
        added = self._add_pending_images(images, errors)
        if self._imports_pending:
            self._set_attach_status(f'正在导入 {self._imports_pending} 个附件…')
        elif not errors and added == len(images):
            self._set_attach_status(f'{len(self._pending_images)} 个附件待发送；文档只发送提取文字，大文件会截取')

    # 阙华庭（Quehuating）维护核对点，关联实现 _choose_images。
    def _choose_images(self):
        """"添加图片"按钮：多选本地图片加入待发送列表；取消选择时不改变已有附件。"""
        paths = filedialog.askopenfilenames(parent=self, title='选择要发送的图片', filetypes=IMAGE_FILE_TYPES)
        if paths:
            self._attach_paths([paths] if isinstance(paths, str) else list(paths))

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _attach_paths。
    def _attach_paths(self, paths):
        """校验本地图片路径并加入待发送列表；逐个报告不支持或超限的文件，其余照常加入。"""
        items, errors = [], []
        for path in paths:
            try:
                items.append(load_image_file(path))
            except ImageInputError as exc:
                errors.append(str(exc))
        self._add_pending_images(items, errors)

    # 阙华庭（Quehuating）维护核对点，关联实现 _add_pending_images。
    def _add_pending_images(self, items, errors=None):
        """按张数与合计大小上限加入图片，刷新附件条并显示结果；返回实际加入的张数。"""
        errors = list(errors or [])
        added = 0
        for item in items:
            image_count = sum(image.get('kind') != 'file' for image in self._pending_images)
            if image_count >= MAX_IMAGES_PER_MESSAGE or len(self._pending_images) + self._imports_pending >= MAX_FILES_PER_MESSAGE:
                errors.append(f'单条消息最多 {MAX_IMAGES_PER_MESSAGE} 张图片')
                break
            total = sum(image['size'] for image in self._pending_images if image.get('kind') != 'file') + item['size']
            if total > MAX_TOTAL_IMAGE_BYTES:
                errors.append(f'{item["name"]}：加入后合计 {format_size(total)}，'
                              f'超过单条消息上限 {format_size(MAX_TOTAL_IMAGE_BYTES)}')
                continue
            self._pending_images.append(item)
            added += 1
        self._render_pending_images()
        if errors:
            self._set_attach_status('；'.join(errors), error=True)
        elif added:
            self._set_attach_status(f'已添加 {added} 张图片，共 {len(self._pending_images)} 张待发送')
        return added

    # 来源比对定位到 _remove_pending_image，项目维护署名为阙华庭（Quehuating）。
    def _remove_pending_image(self, index):
        """移除一个待发送附件并刷新附件条。"""
        if 0 <= index < len(self._pending_images):
            removed = self._pending_images.pop(index)
            self._render_pending_images()
            self._set_attach_status(f'已移除 {removed["name"]}')

    # 来源比对定位到 _render_pending_images，项目维护署名为阙华庭（Quehuating）。
    def _render_pending_images(self):
        """重建附件条：每个附件显示类型、名称和大小和移除按钮；没有附件时隐藏整行。"""
        for child in self._attach_row.winfo_children():
            child.destroy()
        if not self._pending_images:
            self._attach_row.pack_forget()
            return
        for index, item in enumerate(self._pending_images):
            chip = ttk.Frame(self._attach_row)
            chip.grid(row=index // 3, column=index % 3, sticky='w', padx=(0, 8), pady=2)
            name = item['name'] if len(item['name']) <= 24 else item['name'][:21] + '…'
            label = '文件' if item.get('kind') == 'file' else '图'
            ttk.Label(chip, text=f'[{label}] {name} · {format_size(item["size"])}').pack(side='left')
            ttk.Button(chip, text='✕', width=2,
                       command=lambda position=index: self._remove_pending_image(position)).pack(side='left', padx=(2, 0))
        if not self._attach_row.winfo_manager():
            self._attach_row.pack(fill='x', side='top', before=self._composer_toolbar, pady=(0, 3))

    # 阙华庭（Quehuating）维护核对点，关联实现 _set_attach_status。
    def _set_attach_status(self, text, error=False):
        """更新工具条上的附件提示；错误用红色。"""
        self._attach_status.configure(text=text, foreground='#dc2626' if error else '#6b7280')

    # 阙华庭（Quehuating）维护核对点，关联实现 _paste_image_from_clipboard。
    def _paste_image_from_clipboard(self):
        """"粘贴图片"按钮：忽略剪贴板文字，只取截图或复制的图片文件。"""
        self._attach_clipboard(prefer_image=True)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _on_input_paste。
    def _on_input_paste(self, event=None):
        """输入框 <<Paste>>：有文字时交给 Tk 默认粘贴；只有图片或复制的文件时作为附件并阻止默认粘贴。"""
        return self._attach_clipboard(prefer_image=False)

    # 阙华庭（Quehuating）维护核对点，关联实现 _attach_clipboard。
    def _attach_clipboard(self, prefer_image):
        """读取剪贴板并加入图片附件。

        返回：'break' 表示已处理（阻止 Tk 默认粘贴）；None 表示剪贴板是文字或为空，交给默认处理。
        边界：只在工程师粘贴时读取剪贴板，不读取文字内容，不清空或改写剪贴板；
              Ctrl+V 时剪贴板被其他程序短暂占用，则交还 Tk 默认粘贴，不阻断文字粘贴。
        """
        try:
            clip = read_clipboard(prefer_image=prefer_image)
        except ClipboardBusyError as exc:
            if not prefer_image:
                return None
            self._set_attach_status(str(exc), error=True)
            return 'break'
        except ImageInputError as exc:
            self._set_attach_status(str(exc), error=True)
            return 'break'
        kind = clip.get('kind')
        if kind == 'image':
            try:
                item = prepare_image(clip['data'], f'粘贴图片-{time.strftime("%H%M%S")}.png')
            except ImageInputError as exc:
                self._set_attach_status(str(exc), error=True)
                return 'break'
            self._add_pending_images([item])
            return 'break'
        if kind == 'files':
            (self._attach_paths if prefer_image else self._attach_files)(clip['paths'])
            return 'break'
        if prefer_image:
            self._set_attach_status('剪贴板中没有图片：可先截图，或在资源管理器中复制图片文件', error=True)
            return 'break'
        return None

    # 阙华庭（Quehuating）维护核对点，关联实现 _drain_ui_events。
    def _drain_ui_events(self):
        """主线程消费后台事件；关闭后停止轮询，后台线程不直接调用Tk。"""
        if self._closed:
            return
        for _ in range(200):
            try:
                callback, args = self._ui_events.get_nowait()
            except queue.Empty:
                break
            if isinstance(callback, str):
                callback = getattr(self, callback)
            callback(*args)
        self._ui_poll = self.winfo_toplevel().after(50, self._drain_ui_events)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _post_ui。
    def _post_ui(self, callback, *args):
        """将后台结果投递到主线程队列；页面关闭后丢弃界面事件。"""
        if not self._closed:
            self._ui_events.put((callback, args))

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _confirm_worker_write。
    def _confirm_worker_write(self, run, question):
        """主线程展示写入确认；过期或已关页的请求直接拒绝并唤醒后台。"""
        try:
            if self._closed or run.closed.is_set() or run.stop.is_set() or time.monotonic() >= question['deadline']:
                return
            question['allowed'] = messagebox.askyesno('写文件确认',
                f"文件：{question['path']}\n风险：{question['risk']}\n原因：{question['reason']}\n是否允许写入？", parent=self)
        except tk.TclError:
            question['answer'] = None
        finally:
            question['done'].set()

    # 来源比对定位到 _stream_worker，项目维护署名为阙华庭（Quehuating）。
    @staticmethod
    def _stream_worker(run, messages: list, model: str, session, client, registry,
                       base_count: int, reasoning_effort: str | None = None, max_rounds: int = DEFAULT_AGENT_ROUNDS, permissions=None):
        """后台只持有运行上下文和数据；逐条落盘，关页后仍保存终态，不引用Tk页面。"""
        messages = _SavedMessages(messages, lambda message: AiWorkspacePage._save_worker_message(session, message))
        context = ContextAssembler(session.input_budget)
        registry = dict(registry, read_tool_evidence=context.read)
        callbacks = {'content': '_append_stream_char', 'tool_start': '_append_tool_event',
                     'tool_end': '_append_tool_event', 'tool_result': '_append_tool_result',
                     'loop_progress': '_show_run_progress', 'loop_done': '_show_run_outcome',
                     'context_usage': '_show_context_usage'}
        # 阙华庭（Quehuating）维护核对点，关联实现 on_event。
        def on_event(event: dict):
            """传递普通事件；回调名称由固定映射产生，不从模型输出取任意方法名。"""
            kind = event.get('type')
            if kind in callbacks:
                run.post(callbacks[kind], event['text'] if kind == 'content' else event)

        error = ''
        try:
            # 续跑只复用任务资料；源会话的工程文件写入资格不随之复用。
            with task_write_scope(workspace(), '' if session.handoff else session.task_id, permissions):
                client.run_agent_loop(messages=messages, model=model, tools=[*TOOL_SCHEMAS, EVIDENCE_SCHEMA, PERMISSION_SCHEMA, CREATE_TASK_SCHEMA, DELETE_FILE_SCHEMA],
                                      tool_registry=registry, on_event=on_event,
                                      stop_flag=run.stop, confirm_write=run.confirm_write, max_rounds=max_rounds,
                                      reasoning_effort=reasoning_effort, context_assembler=context)
        except Exception as exc:
            error = str(exc)
            if not run.stop.is_set():
                run.post('_show_run_outcome', {'status': 'failed', 'reason': error})
        finally:
            pending = messages[messages.saved_count:]
            run.post('_on_stream_done', session, [], error, (session, list(pending)) if pending else None)

    # 来源比对定位到 _save_worker_message，项目维护署名为阙华庭（Quehuating）。
    @staticmethod
    def _save_worker_message(session, message):
        """纯文件持久化：图片转本地引用，失败上抛；不引用页面、Tk或网络。"""
        import copy
        stored = copy.deepcopy(message)
        AiWorkspacePage._store_generated_images(session, [stored])
        session.append_message(**stored)

    # 来源比对定位到 _retry_pending_save，项目维护署名为阙华庭（Quehuating）。
    def _retry_pending_save(self):
        """只重试未落盘消息，不发模型请求、不再次执行工具；失败继续保留窗口数据。"""
        session, pending = self._pending_save
        try:
            while pending:
                self._save_worker_message(session, pending[0])
                pending.pop(0)
            self._pending_save = None
            self._clear_chat()
            self._replay_history()
            self._append_chat('system', '记录已保存；未重新调用模型或执行工具。')
            self._refresh_session_list()
        except (OSError, ValueError, TypeError) as exc:
            self._append_chat('error', '会话保存失败，记录保留在本窗口，请勿关闭：' + str(exc))
        finally:
            self._reset_send_state()

    # 阙华庭（Quehuating）维护核对点，关联实现 _on_stream_done。
    def _on_stream_done(self, session, new_messages: list, error: str = '', pending_save=None):
        """把本轮工具与回复消息追加到原会话并保存；用户消息（含图片引用）已在发送时落盘。

        失败显示原因，再恢复按钮状态。
        """
        if pending_save is not None:
            self._pending_save = pending_save
        try:
            for message in new_messages:
                self._save_worker_message(session, message)
            self._clear_chat()
            self._replay_history()
            if error:
                self._append_chat('error', error)
            if self._pending_save is not None:
                self._append_chat('error', '会话保存失败；未保存记录保留在本窗口，请勿关闭。恢复磁盘后点击“重试保存”，不会重跑工具。')
            if self._stop_flag.is_set():
                self._append_chat('system', '已停止本次请求')
            self._chat_text.configure(state='normal')
            self._chat_text.insert('end', '\n')
            self._chat_text.configure(state='disabled')
            self._refresh_session_list()
        except (OSError, ValueError, ImageInputError) as exc:
            self._append_chat('error', '会话保存失败：' + str(exc))
        finally:
            self._reset_send_state()

    # 来源比对定位到 destroy，项目维护署名为阙华庭（Quehuating）。
    def destroy(self):
        """关闭页面时停止请求和轮询，在主线程释放Tcl变量供后台记录安全完成。"""
        if self._closed:
            return
        self._closed = True
        self._draft_generation += 1
        if self._file_drop_install_job is not None:
            try:
                self.after_cancel(self._file_drop_install_job)
            except tk.TclError:
                pass
            self._file_drop_install_job = None
        if self._file_drop_target is not None:
            self._file_drop_target.close()
            self._file_drop_target = None
        for state in self._permission_states.values():
            state.revoke()
        if self._permission_busy is not None:
            self._permission_busy.closed.set()
            self._permission_busy.stop.set()
        if self._orchestration_window is not None and self._orchestration_window.winfo_exists():
            self._orchestration_window.destroy()
        self._background_run.closed.set()
        if self._worker_run is not None:
            self._worker_run.closed.set()
        # 已排队的旧式绑定回调也会持有整个页面，必须在主线程丢弃。
        while True:
            try:
                self._ui_events.get_nowait()
            except queue.Empty:
                break
        if self._workflow_service is not None:
            self._workflow_service.close()
        if self._workflow_window is not None and self._workflow_window.winfo_exists():
            self._workflow_window.destroy()
        if self._project_workspace_window is not None and self._project_workspace_window.winfo_exists():
            self._project_workspace_window.destroy()
        if self._studio_bridge is not None:
            self._studio_bridge.close()
        self._stop_flag.set()
        cancel = getattr(self._client, 'cancel_stream', None)
        if cancel:
            cancel()
        if self._config_test_client is not None:
            self._config_test_client.cancel_stream()
            self._config_test_client = None
        if self._models_fetch_client is not None:
            self._models_fetch_client.cancel_stream()
            self._models_fetch_client = None
        if self._first_config_job is not None:
            try:
                self.after_cancel(self._first_config_job)
            except tk.TclError:
                pass
            self._first_config_job = None
        if self._config_dialog is not None:
            try:
                self._config_dialog.grab_release()
                self._config_dialog.destroy()
            except tk.TclError:
                pass
            self._config_dialog = None
        if self._ui_poll:
            try:
                self.winfo_toplevel().after_cancel(self._ui_poll)
            except tk.TclError:
                pass
            self._ui_poll = None
        super().destroy()
        # 删除页面持有的变量引用，让其在主线程自然释放；不手动调用析构或改写Tcl私有指针。
        for name, value in tuple(vars(self).items()):
            if isinstance(value, tk.Variable):
                setattr(self, name, None)

    # 来源比对定位到 _reset_send_state，项目维护署名为阙华庭（Quehuating）。
    def _reset_send_state(self):
        """恢复发送按钮状态。"""
        self._streaming = False
        self._send_btn.configure(state='normal', text='重试保存' if self._pending_save is not None else '发送')
        self._stop_btn.configure(state='disabled')
        self._round_budget_combo.configure(state='readonly')
        self._view_combo.configure(state='readonly')
        self._restore_run_state()

    # 阙华庭（Quehuating）维护核对点，关联实现 _on_stop。
    def _on_stop(self):
        """工程师点"停止"时触发，中断当前流式请求。

        做什么：设置停止标志，后台线程检测到后停止 yield。
        为何：让工程师可以随时叫停 AI 输出。
        """
        self._stop_flag.set()
        if self._workflow_service is not None:
            self._workflow_service.cancel_active()
        cancel = getattr(self._client, 'cancel_stream', None)
        if cancel:
            cancel()


# 来源比对定位到 add_ai_workspace_page，项目维护署名为阙华庭（Quehuating）。
def add_ai_workspace_page(studio) -> AiWorkspacePage:
    """挂载 00 AI协作工作区页到 Studio notebook 的第 0 位。

    做什么：创建 AiWorkspacePage，用 insert(0, ...) 插入到 notebook 最前，
            同时在 studio 对象上设置 studio.ai_workspace 引用。
    为何：00 页必须是 notebook index=0，才能与左侧导航 names[0] 一一对应。
    在哪看效果：Studio 启动后 notebook 第一个页签即为"00 AI协作工作区"。
    想改：页面标题改 text 参数；初始化逻辑改 AiWorkspacePage.__init__。

    Args:
        studio: Workbench 实例（有 debug_notebook 属性）

    Returns:
        AiWorkspacePage 实例
    """
    page = AiWorkspacePage(studio.debug_notebook, studio=studio)
    studio.debug_notebook.insert(0, page, text='AI协作工作区')
    studio.ai_workspace = page
    return page
