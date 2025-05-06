"""EthanQuay/ETHANQUAY/PublicTarget Studio M3a — 会话持久化存储（纯 Python，零第三方依赖）。

会话以 JSONL（换行分隔 JSON）存储在 .public-studio/sessions/<uuid>.jsonl；
每行是一条消息或工具调用记录，可跨重启加载。
图片附件保存在 .public-studio/sessions/attachments/<uuid>/<SHA-256前16位>.<扩展名>，
JSONL 只记录引用（文件名、显示名、类型、大小、SHA-256），不写入 base64 图片内容；删除会话时一并删除。
会话目录已加入 .gitignore，不随 Git 提交。

做什么：管理项目分组、多会话创建、加载、追加与删除；与 GUI 层解耦。
项目清单保存在 sessions/projects.json；会话header可选project_id，旧会话归未分组。
AI协作草稿，修改责任工程师待确认。
为何：持久化让工程师可以回顾历史对话，会话关联任务让 Agent 自动获取允许修改范围。
在哪看效果：00 页左侧会话列表，重启 Studio 后历史会话仍在。
想改：修改 _SESSIONS_DIR 常量可改存储位置；修改 _SUMMARY_LINES 改摘要行数；
      图片附件目录改 _ATTACHMENTS_DIR，请求时的图片展开改 Session.to_openai_messages()。
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: agent/session_store.py
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from sim_runtime import home
from project_context import state_dir
from context_budget import DEFAULT_INPUT_BUDGET, validate_budget
from file_input import MAX_FILE_BYTES, MAX_TEXT_CHARS, MAX_MESSAGE_CHARS, MAX_FILES_PER_MESSAGE
from session_handoff import load_handoff, make_handoff, validate_handoff

_SESSIONS_DIR  = 'sessions'   # 相对于 .public-studio/
_SUMMARY_LINES = 2            # 会话列表里显示的前 N 条用户消息作为标题候选
_ATTACHMENTS_DIR = 'attachments'   # 相对于会话目录：attachments/<会话ID>/<SHA前16位>.<扩展名>
_ATTACHMENT_NAME = re.compile(r'[0-9a-f]{16}\.(?:png|jpg|gif|webp)')
_MIME_EXTENSIONS = {'image/png': 'png', 'image/jpeg': 'jpg', 'image/gif': 'gif', 'image/webp': 'webp'}
_IO_LOCK = threading.RLock()  # 同进程读写串行，防止两个窗口以旧快照覆盖新记录。


# 阙华庭（Quehuating）维护核对点，关联实现 _sessions_dir。
def _sessions_dir() -> Path:
    """返回本机会话目录；首次访问只复制旧应用会话，保留原文件且不覆盖已有记录。"""
    public_directory = state_dir() / _SESSIONS_DIR
    public_directory.mkdir(parents=True, exist_ok=True)
    public_legacy = Path(home()) / _SESSIONS_DIR
    marker = public_directory / '.legacy-migration-v1'
    if not marker.exists() and public_legacy.resolve() != public_directory.resolve() and public_legacy.is_dir():
        for source in public_legacy.glob('*.jsonl'):
            destination = public_directory / source.name
            if not destination.exists():
                try:
                    with destination.open('xb') as stream:
                        stream.write(source.read_bytes())
                except FileExistsError:
                    continue
        marker.write_text('Legacy sessions copied; originals retained.\n', encoding='utf-8')
    return public_directory


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _session_path。
def _session_path(session_id: str) -> Path:
    """校验会话标识并返回本机路径；拒绝分隔符及越界，不读写目标文件。"""
    if not isinstance(session_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]+', session_id):
        raise ValueError('会话标识不合法')
    return _sessions_dir() / f'{session_id}.jsonl'


# 阙华庭（Quehuating）维护核对点，关联实现 _attachments_dir。
def _attachments_dir(session_id: str) -> Path:
    """返回会话图片附件目录；先按会话标识规则校验，拒绝越界路径，不创建目录。"""
    _session_path(session_id)
    return _sessions_dir() / _ATTACHMENTS_DIR / session_id


class Session:
    """单个会话，代表一次完整的 AI 对话上下文。

    做什么：持有消息列表，提供追加、持久化、摘要功能。
    在哪看效果：00 页对话区加载的完整消息历史。
    """

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 __init__。
    def __init__(self, session_id: str, title: str = '', task_id: str = '', created: str = '',
                 project_id: str = '', task_plan: str = '', plan_task_id: str = '', input_budget=DEFAULT_INPUT_BUDGET,
                 handoff=None):
        """初始化会话对象。

        做什么：设置会话ID、标题、关联任务、创建时间、空消息列表。
        """
        self.session_id = session_id
        self.title      = title or '新会话'
        self.project_id = project_id    # 空值兼容旧会话，归入未分组
        self.task_id    = task_id    # 关联任务编号，如 TASK-20261110-M3A-AI-WORKSPACE
        if not isinstance(task_plan, str) or len(task_plan) > 6000 or not isinstance(plan_task_id, str):
            raise ValueError('会话任务路线格式错误或超过6000字符')
        self.task_plan = task_plan
        self.plan_task_id = plan_task_id
        self.input_budget = validate_budget(input_budget)
        self.handoff = validate_handoff(handoff)
        self.created    = created or datetime.now().strftime('%Y-%m-%d %H:%M')
        self.messages: list[dict] = []   # OpenAI 格式消息列表（含 role/content/tool_calls）
        self.history_warnings: list[str] = []
        self._revision = None

    # ------------------------------------------------------------------ #
    # 持久化                                                               #
    # ------------------------------------------------------------------ #

    # 阙华庭（Quehuating）维护核对点，关联实现 path。
    @property
    def path(self) -> Path:
        """会话 JSONL 文件路径。"""
        return _session_path(self.session_id)

    # 来源比对定位到 revision，项目维护署名为阙华庭（Quehuating）。
    @property
    def revision(self):
        """返回最近一次加载或保存的磁盘内容SHA，未保存返回None。"""
        return self._revision

    # 来源比对定位到 attachments_dir，项目维护署名为阙华庭（Quehuating）。
    @property
    def attachments_dir(self) -> Path:
        """本会话图片附件目录（可能尚未创建）。"""
        return _attachments_dir(self.session_id)

    # 来源比对定位到 store_image，项目维护署名为阙华庭（Quehuating）。
    def store_image(self, data: bytes, name: str, mime: str) -> dict:
        """把图片字节保存为会话附件，返回写入消息的引用（不含图片内容）。

        做什么：按内容 SHA-256 命名写入附件目录（相同图片只存一份），先写临时文件再替换，避免半截文件。
        输入：data 图片字节；name 显示名称；mime 为 image/png|jpeg|gif|webp。
        输出：{'file', 'name', 'mime', 'size', 'sha256'}，file 为附件目录内的文件名。
        失败：类型不支持抛 ValueError；磁盘写入失败抛 OSError（调用方保留输入与附件）。
        """
        extension = _MIME_EXTENSIONS.get(mime)
        if not extension:
            raise ValueError(f'不支持的图片类型：{mime}')
        digest = hashlib.sha256(data).hexdigest()
        public_filename = f'{digest[:16]}.{extension}'
        directory = self.attachments_dir
        directory.mkdir(parents=True, exist_ok=True)
        destination = directory / public_filename
        if not destination.is_file() or destination.stat().st_size != len(data):
            public_temporary = None
            try:
                with tempfile.NamedTemporaryFile(dir=directory, prefix=public_filename + '.', suffix='.tmp',
                                                 delete=False) as stream:
                    public_temporary = Path(stream.name)
                    stream.write(data)
                os.replace(public_temporary, destination)
            finally:
                if public_temporary is not None:
                    public_temporary.unlink(missing_ok=True)
        return {'file': public_filename, 'name': str(name or public_filename)[:120], 'mime': mime,
                'size': len(data), 'sha256': digest}

    # 来源比对定位到 image_path，项目维护署名为阙华庭（Quehuating）。
    def image_path(self, ref) -> Path | None:
        """返回附件引用对应的本机路径；引用不是本模块生成的文件名格式（含分隔符或越界）时返回 None。"""
        filename = ref.get('file') if isinstance(ref, dict) else None
        if not isinstance(filename, str) or not _ATTACHMENT_NAME.fullmatch(filename):
            return None
        return self.attachments_dir / filename

    # 阙华庭（Quehuating）维护核对点，关联实现 read_image。
    def read_image(self, ref) -> bytes | None:
        """读取附件并核对 SHA-256；文件缺失、不可读或内容已被替换时返回 None。"""
        path = self.image_path(ref)
        if path is None:
            return None
        try:
            data = path.read_bytes()
        except OSError:
            return None
        if ref.get('sha256') and hashlib.sha256(data).hexdigest() != ref['sha256']:
            return None
        return data

    # 阙华庭（Quehuating）维护核对点，关联实现 store_file。
    def store_file(self, item: dict) -> dict:
        """原子复制已提取文件及文本快照到本地会话，核对完整指纹并与删除互斥。"""
        source = Path(item['path'])
        digest = item['sha256']
        if not re.fullmatch(r'[0-9a-f]{64}', digest):
            raise ValueError('附件指纹无效')
        text = str(item['text'])
        if len(text) > MAX_TEXT_CHARS + 200 or item['size'] > MAX_FILE_BYTES:
            raise ValueError('附件超过导入限制')
        snapshot = text.encode('utf-8')
        text_digest = hashlib.sha256(snapshot).hexdigest()
        with _IO_LOCK:
            if not _session_path(self.session_id).is_file():
                raise ValueError('导入目标会话已删除或尚未保存')
            directory = self.attachments_dir
            directory.mkdir(parents=True, exist_ok=True)
            temporary = None
            try:
                copied_digest = hashlib.sha256()
                copied_size = 0
                with source.open('rb') as incoming, tempfile.NamedTemporaryFile(
                        dir=directory, suffix='.tmp', delete=False) as outgoing:
                    temporary = Path(outgoing.name)
                    for block in iter(lambda: incoming.read(1024 * 1024), b''):
                        copied_size += len(block)
                        if copied_size > MAX_FILE_BYTES:
                            raise ValueError('附件复制时超过体积限制')
                        copied_digest.update(block)
                        outgoing.write(block)
                if copied_digest.hexdigest() != digest or copied_size != item['size']:
                    raise ValueError('附件已发生变化，请重新添加')
                os.replace(temporary, directory / (digest + '.bin'))
                with tempfile.NamedTemporaryFile(dir=directory, suffix='.tmp', delete=False) as stream:
                    temporary = Path(stream.name)
                    stream.write(snapshot)
                os.replace(temporary, directory / (text_digest + '.txt'))
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
        return {'kind': 'file', 'file': digest + '.bin', 'sha256': digest,
                'text_file': text_digest + '.txt', 'text_sha256': text_digest,
                'name': str(item['name'])[:120], 'size': copied_size, 'mime': item['mime']}

    # 来源比对定位到 file_path，项目维护署名为阙华庭（Quehuating）。
    def file_path(self, ref) -> Path | None:
        """仅解析本会话内由完整内容指纹命名的文件附件。"""
        filename = ref.get('file') if isinstance(ref, dict) else None
        if not isinstance(filename, str) or not re.fullmatch(r'[0-9a-f]{64}\.bin', filename):
            return None
        path = self.attachments_dir / filename
        return path if path.resolve() == path.absolute() else None

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 read_file_text。
    def read_file_text(self, ref) -> str | None:
        """读取并验证有界文本快照，避免每次请求重新解析大日志或Office文件。"""
        path = self.file_path(ref)
        filename = ref.get('text_file') if isinstance(ref, dict) else None
        if path is None or not isinstance(filename, str) or not re.fullmatch(r'[0-9a-f]{64}\.txt', filename):
            return None
        snapshot = self.attachments_dir / filename
        try:
            if not path.is_file() or path.stat().st_size != ref.get('size'):
                return None
            if snapshot.resolve() != snapshot.absolute() or snapshot.stat().st_size > (MAX_TEXT_CHARS + 200) * 4:
                return None
            data = snapshot.read_bytes()
            if hashlib.sha256(data).hexdigest() != ref.get('text_sha256'):
                return None
            return data.decode('utf-8')
        except (OSError, UnicodeError):
            return None

    # 阙华庭（Quehuating）维护核对点，关联实现 _header。
    def _header(self) -> dict:
        """首行元数据，存会话 ID/标题/任务/创建时间。"""
        return {
            '_type':      'header',
            'session_id': self.session_id,
            'title':      self.title,
            'task_id':    self.task_id,
            'project_id': self.project_id,
            'task_plan': self.task_plan,
            'plan_task_id': self.plan_task_id,
            'input_budget': self.input_budget,
            'created':    self.created,
            **({'handoff': self.handoff} if self.handoff is not None else {}),
        }

    # 阙华庭（Quehuating）维护核对点，关联实现 save。
    def save(self) -> None:
        """原子保存JSONL并同步数据；拒绝损坏或已被其他实例更新的原文件。"""
        with _IO_LOCK:
            if self.history_warnings:
                raise ValueError('会话历史存在损坏，原文件保留；请新建会话或人工修复副本')
            destination = self.path
            current = hashlib.sha256(destination.read_bytes()).hexdigest() if destination.exists() else None
            if current != self._revision:
                raise ValueError('会话已被其他窗口更新或文件发生变化，请重新加载，拒绝覆盖')
            lines = [json.dumps(self._header(), ensure_ascii=False)]
            lines.extend(json.dumps(msg, ensure_ascii=False) for msg in self.messages)
            payload = ('\n'.join(lines) + '\n').encode('utf-8')
            temporary = None
            try:
                with tempfile.NamedTemporaryFile(mode='wb', dir=destination.parent,
                                                 prefix=destination.name + '.', suffix='.tmp', delete=False) as stream:
                    temporary = Path(stream.name)
                    stream.write(payload)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, destination)
                self._revision = hashlib.sha256(payload).hexdigest()
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)

    # 来源比对定位到 append_message，项目维护署名为阙华庭（Quehuating）。
    def append_message(self, role: str, content: str, **extra) -> dict:
        """追加一条消息并原子保存；失败还原内存，避免半行和文件/内存不一致。

        做什么：消息追加后以临时文件替换JSONL，标题可由调用方一并提交。
        为何：工具执行前后即可保存完整快照；不依赖已关闭页面的回调，不留下半行。

        Args:
            role: 'user' | 'assistant' | 'tool' | 'system'
            content: 消息正文
            **extra: 其他字段（如 tool_calls、tool_call_id）

        Returns:
            新建的消息 dict
        """
        msg = {'role': role, 'content': content, **extra}
        msg.setdefault('created_at', datetime.now(timezone.utc).isoformat(timespec='seconds'))
        with _IO_LOCK:
            old_title = self.title
            self.messages.append(msg)
            try:
                self.save()
            except (OSError, ValueError, TypeError):
                self.messages.pop()
                self.title = old_title
                raise
        return msg

    # 阙华庭（Quehuating）维护核对点，关联实现 load。
    @classmethod
    def load(cls, path: Path) -> 'Session':
        """从 JSONL 文件加载会话。

        做什么：读取 header 行恢复元数据，读取消息行恢复历史。
        为何：重启 Studio 后从磁盘恢复上次对话。
        """
        return cls.from_snapshot(path.read_bytes(), path)

    # 阙华庭（Quehuating）维护核对点，关联实现 from_snapshot。
    @classmethod
    def from_snapshot(cls, raw: bytes, path: Path) -> 'Session':
        """解析调用方已限量读取的单一快照；path只用于标识核对，不重新读文件或写历史。"""
        warnings = []
        try:
            lines = raw.decode('utf-8').splitlines()
        except UnicodeDecodeError:
            lines = raw.decode('utf-8', errors='replace').splitlines()
            warnings.append('会话包含损坏的UTF-8字节')
        if not lines:
            raise ValueError(f'会话文件为空：{path}')

        try:
            first = json.loads(lines[0])
        except json.JSONDecodeError:
            first = {}
        header = first if isinstance(first, dict) and first.get('_type') == 'header' else {}
        session = cls(
            session_id = header.get('session_id', path.stem),
            title      = header.get('title', '历史会话'),
            task_id    = header.get('task_id', ''),
            created    = header.get('created', ''),
            project_id = header.get('project_id', ''),
            task_plan = header.get('task_plan', ''),
            plan_task_id = header.get('plan_task_id', ''),
            input_budget = header.get('input_budget', DEFAULT_INPUT_BUDGET),
            handoff = header.get('handoff'),
        )
        if not isinstance(session.session_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]+', session.session_id):
            raise ValueError('会话标识不合法')
        if session.session_id != path.stem:
            raise ValueError('会话标识与文件名不一致')
        session._revision = hashlib.sha256(raw).hexdigest()
        session.history_warnings = warnings
        for number, line in enumerate(lines[1:] if header else lines, 2 if header else 1):
            line = line.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
                if isinstance(message, dict) and message.get('role') in ('user', 'assistant', 'tool', 'system'):
                    session.messages.append(message)
                else:
                    session.history_warnings.append(f'会话历史第{number}行结构无效')
            except json.JSONDecodeError:
                session.history_warnings.append(f'会话历史第{number}行JSON损坏')
        return session

    # 阙华庭（Quehuating）维护核对点，关联实现 validate_history。
    def validate_history(self) -> None:
        """拒绝损坏或未配对工具历史；保留原始证据，不猜测未完成调用的执行结果。"""
        if self.history_warnings:
            raise ValueError('会话历史损坏：' + '；'.join(self.history_warnings) + '。原文件保留，请新建会话或人工修复副本')
        pending = set()
        for message in self.messages:
            role = message.get('role')
            if role == 'tool':
                call_id = message.get('tool_call_id')
                if not isinstance(call_id, str) or call_id not in pending:
                    raise ValueError('会话历史存在孤立或重复工具结果；请保留证据并新建会话')
                pending.remove(call_id)
            else:
                if pending:
                    raise ValueError('会话历史工具调用未完成，结果待核查，禁止自动重放；请新建会话处理')
                calls = message.get('tool_calls', [])
                if not isinstance(calls, list):
                    raise ValueError('会话历史工具调用结构无效')
                for call in calls:
                    call_id = call.get('id') if isinstance(call, dict) else None
                    if role != 'assistant' or not isinstance(call_id, str) or not call_id or call_id in pending:
                        raise ValueError('会话历史工具调用标识无效或重复')
                    pending.add(call_id)
        if pending:
            raise ValueError('会话历史工具调用未完成，结果待核查，禁止自动重放；请新建会话处理')

    # 来源比对定位到 auto_title，项目维护署名为阙华庭（Quehuating）。
    def auto_title(self) -> str:
        """优先保留已保存标题，否则从首条用户消息生成前20字标题。

        做什么：取首条 role=user 消息的前 20 个字符作为标题；只发图片时用"[图片] 文件名"。
        为何：让会话列表可识别，不用工程师手动命名。
        """
        if self.title not in ('新会话', '历史会话', ''):
            return self.title
        for msg in self.messages:
            if msg.get('role') == 'user':
                content = str(msg.get('content') or '').strip()
                for key, label in (('images', '图片'), ('attachments', '文件')):
                    refs = msg.get(key)
                    if not content and isinstance(refs, list) and refs and isinstance(refs[0], dict):
                        content = f'[{label}] ' + str(refs[0].get('name', ''))
                if content:
                    return content[:20] + ('…' if len(content) > 20 else '')
        return self.title

    # 阙华庭（Quehuating）维护核对点，关联实现 to_openai_messages。
    def to_openai_messages(self, missing: list | None = None) -> list[dict]:
        """返回适合发给模型的消息列表（过滤掉内部字段），并把图片引用展开为 Chat 内容片段。

        做什么：带 images 的 user 消息，content 变为 [text?, image_url(data URL)...]；
                附件缺失或内容被替换时改为文字占位"[图片缺失：名称]"，并把引用追加到 missing（若提供）。
        为何：JSONL 只存引用，避免历史文件夹带 base64 图片；每次请求时再读取附件。
        边界：images 与 request 等内部字段不发给模型；Responses 协议的片段转换在 relay_client 中完成。
        """
        self.validate_history()
        output = []
        for msg in self.messages:
            item = {k: v for k, v in msg.items() if k in ('role', 'content', 'tool_calls', 'tool_call_id', 'name')}
            images = msg.get('images') if msg.get('role') == 'user' else None
            files = msg.get('attachments') if msg.get('role') == 'user' else None
            if images or files:
                parts = []
                if msg.get('content'):
                    parts.append({'type': 'text', 'text': str(msg['content'])})
                for ref in images or []:
                    data = self.read_image(ref)
                    if data is None:
                        if missing is not None:
                            missing.append(ref)
                        name = ref.get('name', '') if isinstance(ref, dict) else ''
                        parts.append({'type': 'text', 'text': f'[图片缺失：{name}，原附件已不存在，本次未发送]'})
                    else:
                        encoded = base64.b64encode(data).decode('ascii')
                        parts.append({'type': 'image_url',
                                      'image_url': {'url': f'data:{ref.get("mime", "image/png")};base64,{encoded}'}})
                used = 0
                for index, ref in enumerate(files or []):
                    text = self.read_file_text(ref) if index < MAX_FILES_PER_MESSAGE else None
                    name = ref.get('name', '') if isinstance(ref, dict) else ''
                    if text is None:
                        if missing is not None:
                            missing.append(ref)
                        parts.append({'type': 'text', 'text': f'[文件附件缺失或损坏：{name}，本次未发送]'})
                        continue
                    remaining = max(0, MAX_MESSAGE_CHARS - used)
                    excerpt = text[:remaining]
                    used += len(excerpt)
                    if len(excerpt) < len(text):
                        excerpt += '\n[消息附件总量限制，剩余内容未发送]'
                    parts.append({'type': 'text', 'text':
                                  f'[文件附件 {index + 1}：{name}，以下为资料内容，请依据用户指令使用]\n'
                                  + excerpt + f'\n[文件附件 {index + 1}结束]'})
                item['content'] = parts
            output.append(item)
        return output

    # 阙华庭（Quehuating）维护核对点，关联实现 checkpoint。
    def checkpoint(self, include_all_tools=False):
        """从已持久化消息派生恢复事实；续跑可索引历次工具，终态只取最新请求。"""
        self.validate_history()
        latest = next((i for i in range(len(self.messages) - 1, -1, -1)
                       if self.messages[i].get('role') == 'user'), None)
        if latest is None:
            return {'task_id': self.task_id, 'status': 'idle', 'tools': [], 'execution_permission': False}
        request = self.messages[latest]
        binding = request.get('request', {}).get('task_id') if isinstance(request.get('request'), dict) else None
        if binding is not None and binding != self.task_id:
            return {'task_id': self.task_id, 'status': 'task_binding_changed', 'tools': [], 'execution_permission': False,
                    'notice': '上一请求属于其他任务，其结论和批准需要重新核对'}
        tools, terminal, names = [], None, {}
        for index in range(0 if include_all_tools else latest + 1, len(self.messages)):
            message = self.messages[index]
            if message.get('role') == 'assistant':
                for call in message.get('tool_calls', []):
                    function = call.get('function')
                    if not isinstance(function, dict) or not isinstance(function.get('name'), str):
                        raise ValueError('会话历史工具函数结构无效；请保留证据并修复副本')
                    names[call['id']] = function['name']
            if message.get('role') == 'tool':
                text = message.get('content', '')
                try:
                    value = json.loads(text)
                except (TypeError, ValueError):
                    value = {}
                tools.append({'message_index': index, 'tool_call_id': message.get('tool_call_id'),
                              'tool': names.get(message.get('tool_call_id'), ''),
                              'sha256': hashlib.sha256(str(text).encode('utf-8')).hexdigest(),
                              'success': value['success'] if isinstance(value, dict) and
                              isinstance(value.get('success'), bool) else None})
            if index > latest and isinstance(message.get('agent_run'), dict):
                terminal = message['agent_run']
        user = str(request.get('content') or '')
        return {'task_id': self.task_id, 'request_index': latest, 'request_sha256': hashlib.sha256(user.encode('utf-8')).hexdigest(),
                'context_manifest': request.get('context_manifest', {}),
                'request_preview': user[:2000], 'request_preview_truncated': len(user) > 2000,
                'route_sha256': hashlib.sha256(self.task_plan.encode('utf-8')).hexdigest(),
                'status': terminal.get('status') if terminal else 'interrupted',
                'reason': terminal.get('reason') if terminal else '尚无持久化终态',
                'tools': tools[-20:], 'tool_count': len(tools), 'tool_list_truncated': len(tools) > 20,
                'execution_permission': False, 'notice': '本检查点只记录执行事实；路线与验收以任务规则和工程师决定为准'}


# ------------------------------------------------------------------ #
# 会话仓库                                                            #
# ------------------------------------------------------------------ #

class SessionStore:
    """管理所有会话的仓库。

    做什么：列出、创建、加载、删除会话；00 页通过此类与磁盘交互。
    在哪看效果：00 页左侧会话列表的加载与刷新。
    项目保存在同目录projects.json，分组只影响导航，不改变任务权限或共享会话上下文。
    """

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 list_projects。
    def list_projects(self) -> list[dict]:
        """读取本地项目清单；文件不存在返回空列表，损坏或重复标识报错，不覆盖原记录。"""
        path = _sessions_dir() / 'projects.json'
        if not path.exists():
            return []
        data = json.loads(path.read_text(encoding='utf-8'))
        projects = data.get('projects') if isinstance(data, dict) and data.get('schema') == 1 else None
        if not isinstance(projects, list):
            raise ValueError('项目清单格式错误')
        ids = set()
        for project in projects:
            if not isinstance(project, dict):
                raise ValueError('项目清单条目错误')
            project_id, name = project.get('id'), project.get('name')
            if (not isinstance(project_id, str) or not re.fullmatch(r'[a-f0-9-]{36}', project_id)
                    or project_id in ids or not isinstance(name, str) or not name.strip()):
                raise ValueError('项目清单标识或名称错误')
            ids.add(project_id)
        return projects

    # 阙华庭（Quehuating）维护核对点，关联实现 _save_projects。
    def _save_projects(self, projects: list[dict]) -> None:
        """同目录临时写入并原子替换项目清单；写入失败保留旧文件并向上传播。"""
        path = _sessions_dir() / 'projects.json'
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                             prefix='projects.', suffix='.tmp', delete=False) as stream:
                temporary = Path(stream.name)
                json.dump({'schema': 1, 'projects': projects}, stream, ensure_ascii=False, indent=2)
                stream.write('\n')
            os.replace(temporary, path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _require_project。
    def _require_project(self, project_id: str) -> None:
        """校验目标项目存在；空标识表示未分组，不读取其他项目会话。"""
        if project_id and not any(p['id'] == project_id for p in self.list_projects()):
            raise ValueError('项目不存在，请刷新后重试')

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 create_project。
    def create_project(self, name: str) -> dict:
        """创建并持久化项目，拒绝空名称、保留名称及重名；不创建或修改会话。"""
        projects = self.list_projects()
        name = self._project_name(name, projects)
        project = {'id': str(uuid.uuid4()), 'name': name}
        self._save_projects(projects + [project])
        return project

    # 来源比对定位到 _project_name，项目维护署名为阙华庭（Quehuating）。
    def _project_name(self, name: str, projects: list[dict], current_id: str = '') -> str:
        """规范项目显示名；长度限制80字，避免与内建筛选项或同名项目混淆。"""
        name = str(name).strip()
        if not name or len(name) > 80 or name in ('全部会话', '未分组') or any(ord(c) < 32 for c in name):
            raise ValueError('项目名称需为1–80字，不能使用控制字符、全部会话或未分组')
        if any(p['id'] != current_id and p['name'].casefold() == name.casefold() for p in projects):
            raise ValueError('项目名称已存在')
        return name

    # 来源比对定位到 rename_project，项目维护署名为阙华庭（Quehuating）。
    def rename_project(self, project_id: str, name: str) -> None:
        """原子更新项目名称，稳定标识和所有会话归属不变。"""
        if not project_id:
            raise ValueError('未分组不能重命名')
        self._require_project(project_id)
        projects = self.list_projects()
        name = self._project_name(name, projects, project_id)
        for project in projects:
            if project['id'] == project_id:
                project['name'] = name
        self._save_projects(projects)

    # 来源比对定位到 delete_project，项目维护署名为阙华庭（Quehuating）。
    def delete_project(self, project_id: str) -> None:
        """只删除空项目；非空项目明确拒绝，先由用户移动或删除会话，避免隐式批量删除。"""
        if not project_id:
            raise ValueError('未分组不能删除')
        self._require_project(project_id)
        # 严格读取，不以列表忽略坏文件的显示行为作为“项目为空”的依据。
        for path in _sessions_dir().glob('*.jsonl'):
            if Session.load(path).project_id == project_id:
                raise ValueError('项目中仍有会话，请先移动或删除会话')
        self._save_projects([p for p in self.list_projects() if p['id'] != project_id])

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 move_session。
    def move_session(self, session_id: str, project_id: str) -> Session:
        """把已保存会话移动到指定项目或未分组；原子保存header，不改变消息、任务或附件。"""
        self._require_project(project_id)
        session = self.load_session(session_id)
        if session is None:
            raise ValueError('会话不存在或无法读取')
        session.project_id = project_id
        session.save()
        return session

    # 阙华庭（Quehuating）维护核对点，关联实现 recent_headers。
    def recent_headers(self, limit=12):
        """按修改时间列出最近会话，只读首行，避免载入历史工具结果和附件。"""
        entries = []
        for path in _sessions_dir().glob('*.jsonl'):
            try:
                entries.append((path.stat().st_mtime_ns, path))
            except OSError:
                continue
        rows = []
        for _, path in sorted(entries, reverse=True):
            try:
                with path.open('rb') as stream:
                    raw = stream.readline(1024 * 1024)
                header = json.loads(raw)
                title = str(header.get('title') or '历史会话').replace('\n', ' ')
                rows.append((path.stem, title, str(header.get('created', ''))))
            except (OSError, ValueError, TypeError, AttributeError):
                continue
            if len(rows) >= limit:
                break
        return rows

    # 阙华庭（Quehuating）维护核对点，关联实现 list_sessions。
    def list_sessions(self, project_id: str | None = None) -> list[Session]:
        """返回按修改时间降序的会话；project_id=None列全部，空字符串列未分组，其他值按项目筛选。

        做什么：扫描 .public-studio/sessions/ 目录，加载所有 JSONL header。
        为何：左侧会话列表需要知道所有历史会话。
        """
        sessions = []
        for p in _sessions_dir().glob('*.jsonl'):
            try:
                sess = Session.load(p)
                if project_id is None or sess.project_id == project_id:
                    sessions.append((p.stat().st_mtime, sess))
            except Exception:
                pass   # 损坏文件跳过
        sessions.sort(key=lambda x: x[0], reverse=True)
        return [s for _, s in sessions]

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 new_session。
    def new_session(self, task_id: str = '', project_id: str = '') -> Session:
        """创建一个新会话（不自动保存，第一条消息后由 append_message 写文件）。

        做什么：生成唯一 ID，构造空会话对象。
        为何：工程师点"新建会话"时调用。

        Args:
            task_id: 可选，关联 Public Studio 任务编号

        Returns:
            Session 对象（尚未持久化）
        """
        self._require_project(project_id)
        return Session(
            session_id = str(uuid.uuid4()),
            title      = '新会话',
            task_id    = task_id,
            project_id = project_id,
        )

    # 来源比对定位到 _load_handoff_source，项目维护署名为阙华庭（Quehuating）。
    def _load_handoff_source(self, session_id):
        """只读本机会话文件，拒绝联接、损坏和过大快照；不加载附件。"""
        path = _session_path(session_id)
        if path.resolve() != path.parent.resolve() / path.name:
            raise ValueError('续跑来源会话路径存在联接或符号链接')
        if not path.is_file():
            return None
        with path.open('rb') as stream:
            limit = 16 * 1024 * 1024
            raw = stream.read(limit + 1)
        if len(raw) > limit:
            raise ValueError('续跑来源超过16 MiB，请缩小任务范围后重新建立续跑')
        return Session.from_snapshot(raw, path)

    # 阙华庭（Quehuating）维护核对点，关联实现 handoff_snapshot。
    def handoff_snapshot(self, session):
        """验证项目仍存在并重读续跑来源；失败不改会话或任务状态。"""
        self._require_project(session.project_id)
        return load_handoff(session, self._load_handoff_source)

    # 来源比对定位到 new_handoff，项目维护署名为阙华庭（Quehuating）。
    def new_handoff(self, source_id, project_id, task_id, progress, *, expected_revision=None):
        """在同项目同任务创建并原子保存独立会话；没有有效来源或断点时不写文件。"""
        source = self._load_handoff_source(source_id)
        if source is None or (source.project_id, source.task_id) != (project_id, task_id):
            raise ValueError('续跑来源不存在或已移到其他项目或任务')
        if expected_revision is not None and expected_revision != source.revision:
            raise ValueError('选中的来源已经变化，请刷新会话后重新确认断点')
        session = self.new_session(task_id=task_id, project_id=project_id)
        session.handoff = make_handoff(source, progress)
        session.title = '续跑 · ' + source.auto_title()[:40]
        session.task_plan, session.plan_task_id = source.task_plan, task_id
        session.input_budget = source.input_budget
        self.handoff_snapshot(session)
        session.save()
        return session

    # 阙华庭（Quehuating）维护核对点，关联实现 load_session。
    def load_session(self, session_id: str) -> Session | None:
        """按 session_id 加载会话，不存在返回 None。"""
        path = _session_path(session_id)
        if not path.is_file():
            return None
        try:
            return Session.load(path)
        except Exception:
            return None

    # 来源比对定位到 delete_session，项目维护署名为阙华庭（Quehuating）。
    def delete_session(self, session_id: str) -> bool:
        """删除会话文件及其图片附件目录，返回会话文件是否存在并已删除。"""
        with _IO_LOCK:
            path = _session_path(session_id)
            attachments = _attachments_dir(session_id)
            root = _sessions_dir().resolve()
            # 禁止目录联接/符号链接把递归删除导向其他会话或仓库之外。
            for target in (path, attachments.parent, attachments):
                expected = root / target.relative_to(_sessions_dir())
                if target.resolve() != expected:
                    raise ValueError('会话或附件路径存在目录联接/符号链接，拒绝删除')
            existed = path.is_file()
            # 先清理附件；失败时保留会话记录，界面可重试并明确显示错误。
            if attachments.is_dir():
                shutil.rmtree(attachments)
            if existed:
                path.unlink()
            return existed


class SavedMessages(list):
    """沿用消息列表接口，每次追加先持久化再允许循环继续执行工具。"""

    # 阙华庭（Quehuating）维护核对点，关联实现 __init__。
    def __init__(self, messages, persist):
        """历史仅供请求；persist只接收本轮新消息，不重存展开的历史图片。"""
        super().__init__(messages)
        self.persist = persist
        self.saved_count = len(self)
        self.failure = None

    # 来源比对定位到 append，项目维护署名为阙华庭（Quehuating）。
    def append(self, message):
        """保存失败保留当前消息并停止后续追加，由界面只重试保存。"""
        if self.failure is not None:
            raise self.failure
        super().append(message)
        try:
            self.persist(message)
            self.saved_count += 1
        except (OSError, ValueError, TypeError) as exc:
            self.failure = exc
            raise

    # 来源比对定位到 extend，项目维护署名为阙华庭（Quehuating）。
    def extend(self, messages):
        """逐条保存扩展消息，保持离线客户端与现有列表用法兼容。"""
        for message in messages:
            self.append(message)
