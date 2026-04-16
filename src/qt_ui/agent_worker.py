"""Qt研发任务执行线程，复用既有Agent循环、上下文预算和写入授权；AI协作草稿，责任工程师待确认。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: qt_ui/agent_worker.py
from __future__ import annotations

import copy
import threading
import time
from PySide6.QtCore import QThread, Signal


class AgentWorker(QThread):
    """执行一轮用户任务，保存完整工具历史并合并流式显示事件。"""

    chunk_received = Signal(str)
    completed = Signal(str)
    failed = Signal(str)
    event_received = Signal(dict)
    question_requested = Signal(object)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 __init__。
    def __init__(self, client, messages, model, reasoning_effort='', session=None,
                 permissions=None, registry_factory=None, max_rounds=20, attachments=(), project_root=None):
        """固定消息、会话和工具快照，UI对象仅由主线程信号访问。"""
        super().__init__()
        self._client, self._messages, self._model = client, messages, model
        self._reasoning_effort = reasoning_effort
        self._session, self._permissions = session, permissions
        self._registry_factory = registry_factory
        self._max_rounds = max_rounds
        self._attachments = tuple(attachments)
        self._project_root = project_root
        self.stop = threading.Event()
        self.closed = threading.Event()
        self._stop_event = self.stop
        self._chunks = []
        self._last_flush = 0.0
        self.pending_messages = []
        self.persistence_error = ''
        self.retry_draft = False

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 associate_task。
    def associate_task(self, task_id):
        """保存本轮新任务关联，失败恢复原关联，成功后再允许申请实施。"""
        if self._session is None or self._session.handoff:
            raise ValueError('当前会话无法关联实施任务')
        public_previous = self._session.task_id
        try:
            self._session.task_id = task_id
            self._session.save()
        except Exception:
            self._session.task_id = public_previous
            raise

    # 来源比对定位到 request_stop，项目维护署名为阙华庭（Quehuating）。
    def request_stop(self):
        """取消Agent循环及网络读取，后台工具沿用各自的取消契约。"""
        self.stop.set()
        self._client.cancel_stream()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _question。
    def _question(self, kind, proposal):
        """向主线程申请真实用户决定，停止和超时使在途申请失效。"""
        public_question = {'kind': kind, 'proposal': proposal, 'done': threading.Event(),
                    'answer': None, 'deadline': time.monotonic() + 120}
        self.question_requested.emit(public_question)
        while not public_question['done'].wait(.05):
            if self.stop.is_set() or self.closed.is_set() or time.monotonic() >= public_question['deadline']:
                return None
        if self.stop.is_set() or self.closed.is_set() or time.monotonic() >= public_question['deadline']:
            return None
        return public_question['answer']

    # 阙华庭（Quehuating）维护核对点，关联实现 request_permissions。
    def request_permissions(self, proposal):
        """转交现有权限工具提出的文件范围与验证条件。"""
        return self._question('permissions', proposal)

    # 阙华庭（Quehuating）维护核对点，关联实现 confirm_write。
    def confirm_write(self, path, content, risk, reason):
        """将完整差异确认交给主线程，确认后仍由WriteScope核验。"""
        return bool(self._question('write', {'path': path, 'content': content, 'risk': risk, 'reason': reason}))

    # 来源比对定位到 _persist，项目维护署名为阙华庭（Quehuating）。
    def _persist(self, message):
        """逐条保存用户、工具、模型及终态消息，存储失败中止工具循环。"""
        if self._session is not None:
            self._session.append_message(**copy.deepcopy(message))

    # 来源比对定位到 _flush，项目维护署名为阙华庭（Quehuating）。
    def _flush(self):
        """合并文本信号，避免每个token都触发主线程重排。"""
        if self._chunks:
            self.chunk_received.emit(''.join(self._chunks))
            self._chunks.clear()
            self._last_flush = time.monotonic()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _event。
    def _event(self, event):
        """文本最多每50ms发布一次，工具和终态保持原始结构。"""
        if event.get('type') == 'content':
            self._chunks.append(event.get('text', ''))
            if time.monotonic() - self._last_flush >= .05:
                self._flush()
        elif event.get('type') in ('tool_start', 'tool_result', 'loop_progress', 'loop_done', 'context_usage'):
            self.event_received.emit(event)

    # 阙华庭（Quehuating）维护核对点，关联实现 run。
    def run(self):
        """在本线程绑定写入范围和上下文，复用Agent工具循环完成任务。"""
        from .studio_bridge import JOB_SCHEMA
        from agent_tools import TOOL_REGISTRY, TOOL_SCHEMAS
        from context_budget import ContextAssembler, EVIDENCE_SCHEMA
        from session_store import SavedMessages
        from write_scope import task_write_scope
        from workspace_permissions import bind_permission_tools, PERMISSION_SCHEMA, CREATE_TASK_SCHEMA, DELETE_FILE_SCHEMA
        from project_context import workspace, project_request

        history = self._messages[:-1]
        messages = SavedMessages(history, self._persist)
        prepared = False
        try:
            message = copy.deepcopy(self._messages[-1])
            if self._attachments:
                from pathlib import Path
                from file_input import load_file, MAX_FILES_PER_MESSAGE
                from image_input import load_image_file, MAX_IMAGES_PER_MESSAGE
                if len(self._attachments) > MAX_FILES_PER_MESSAGE:
                    raise ValueError('附件数量超过单条消息上限')
                images, files = [], []
                for raw in self._attachments:
                    path = Path(raw)
                    if self.stop.is_set():
                        raise ValueError('附件读取已取消')
                    if path.suffix.lower() in ('.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp'):
                        image = load_image_file(path)
                        if self._session is None:
                            raise ValueError('图片附件需要可用会话存储')
                        images.append(self._session.store_image(image['data'], image['name'], image['mime']))
                    else:
                        item = load_file(path)
                        if self._session is None:
                            raise ValueError('文件附件需要可用会话存储')
                        files.append(self._session.store_file(item))
                if len(images) > MAX_IMAGES_PER_MESSAGE:
                    raise ValueError('图片数量超过单条消息上限')
                if images:
                    message['images'] = images
                if files:
                    message['attachments'] = files
            prepared = True
            messages.append(message)
            if self._attachments and self._session is not None:
                messages[-1] = self._session.to_openai_messages()[-1]
            context = ContextAssembler(self._session.input_budget) if self._session is not None else ContextAssembler()
            registry = dict(TOOL_REGISTRY, read_tool_evidence=context.read)
            if self._registry_factory is not None:
                registry.update(self._registry_factory(self.stop))
            task_id = self._session.task_id if self._session is not None else ''
            if self._session is not None and self._session.handoff:
                task_id = ''
            if self._permissions is not None:
                registry.update(bind_permission_tools(self._permissions, task_id, self._model, self))
            selected = self._project_root or getattr(self._permissions, 'project_root', None) or workspace()
            with project_request(selected), task_write_scope(workspace(), task_id, self._permissions):
                outcome = self._client.run_agent_loop(
                    messages=messages, model=self._model,
                    tools=[*TOOL_SCHEMAS, JOB_SCHEMA, EVIDENCE_SCHEMA, PERMISSION_SCHEMA, CREATE_TASK_SCHEMA, DELETE_FILE_SCHEMA],
                    tool_registry=registry, on_event=self._event, stop_flag=self.stop,
                    confirm_write=self.confirm_write, max_rounds=self._max_rounds,
                    reasoning_effort=self._reasoning_effort or None, context_assembler=context)
            self._flush()
            self._messages[:] = list(messages)
            if outcome.get('status') == 'failed':
                self.failed.emit(str(outcome.get('reason', '任务执行失败')))
            else:
                final = next((row.get('content') for row in reversed(messages)
                              if row.get('role') == 'assistant' and row.get('content')), '')
                self.completed.emit(final or '任务已结束，请查看执行结果。')
        except Exception as error:
            self._flush()
            self.failed.emit(str(error))

        finally:
            self.retry_draft = not prepared
            self._messages[:] = list(messages)
            if messages.failure is not None:
                self.pending_messages = copy.deepcopy(messages[messages.saved_count:])
                self.persistence_error = str(messages.failure)
