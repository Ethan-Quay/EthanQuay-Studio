"""EthanQuay/ETHANQUAY/PublicTarget Studio M3a — 中转站 OpenAI 兼容端点客户端（纯 Python，零第三方依赖）。

读取本机环境变量 EQ_RELAY_BASE_URL 与 EQ_RELAY_API_KEY，向中转站发送流式 Chat 请求，
以生成器逐块 yield 文本增量。切换模型只改 model 参数；切换中转站只改环境变量，无需改代码。

使用：
    client = RelayClient()
    for delta in client.stream_chat(messages, model='gpt-6.1-sol', tools=None):
        print(delta, end='', flush=True)

做什么：向中转站发 POST /chat/completions（OpenAI兼容格式），以 SSE 流解析增量文本。
为何这样：只依赖 stdlib（http.client/json/os），Studio venv 无需安装额外依赖。
在哪看效果：00 AI协作工作区对话区的流式输出。
想改什么：中转站地址改环境变量 EQ_RELAY_BASE_URL；API Key 改 EQ_RELAY_API_KEY；
          添加新模型只在调用处传 model 参数即可。
          模型列表获取改 RelayClient.list_models()/_parse_model_ids()；思考强度可选值改 REASONING_EFFORTS；
          图片在两种协议间的字段转换改 _responses_content()。
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: agent/relay_client.py
import http.client
import json
import os
import socket
import threading
import re
import sqlite3
import ssl
import time
import urllib.parse
from pathlib import Path
from context_budget import ContextLimitError


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _token_usage。
def _token_usage(value):
    """只接收服务端明确返回的非负整数计量，兼容两种字段名。"""
    if not isinstance(value, dict):
        return None
    public_result = {}
    for key, fallback in (('input_tokens', 'prompt_tokens'), ('output_tokens', 'completion_tokens')):
        public_count = value.get(key, value.get(fallback))
        if type(public_count) is not int or public_count < 0:
            return None
        public_result[key] = public_count
    return public_result


# 阙华庭（Quehuating）维护核对点，关联实现 _record_usage。
def _record_usage(metrics, usage, started):
    """记录一次实际发出的请求；未知计量不填零代替，金额保持未知。"""
    metrics['requests'] += 1
    metrics['request_seconds'] += time.monotonic() - started
    if usage is not None:
        metrics['usage_reports'] += 1
        metrics['known_input_tokens'] += usage['input_tokens']
        metrics['known_output_tokens'] += usage['output_tokens']
    metrics['usage_complete'] = metrics['usage_reports'] == metrics['requests']

# 环境变量名常量——本机配置，不入 Git
_ENV_BASE_URL = 'EQ_RELAY_BASE_URL'
_ENV_API_KEY  = 'EQ_RELAY_API_KEY'
_ENV_PROTOCOL = 'EQ_RELAY_PROTOCOL'

# CC Switch 数据库与配置路径（Windows 本机）
_CC_SWITCH_DIR = Path.home() / '.cc-switch'
_CC_SWITCH_DB  = _CC_SWITCH_DIR / 'cc-switch.db'

# 默认模型（工程师可在 00 页切换）
DEFAULT_MODEL = 'gpt-6.1-sol'
DEFAULT_AGENT_ROUNDS = 30
PROTOCOL_CHAT_COMPLETIONS = 'chat/completions'
PROTOCOL_RESPONSES = 'responses'
DEFAULT_PROTOCOL = PROTOCOL_CHAT_COMPLETIONS
SUPPORTED_PROTOCOLS = (PROTOCOL_CHAT_COMPLETIONS, PROTOCOL_RESPONSES)
# 思考强度：界面"默认"表示不发送参数；其余值按协议写入 reasoning_effort（Chat）或 reasoning.effort（Responses）。
# 只列多数推理模型共同支持的三档；服务端不支持时返回的错误原样显示，不做静默降级。
REASONING_EFFORTS = ('low', 'medium', 'high')
_MODELS_TIMEOUT = 15.0                 # 获取模型列表的连接/读取超时（秒）
_MODELS_MAX_BYTES = 4 * 1024 * 1024    # 模型列表响应读取上限


class RelayConfigError(Exception):
    """中转站配置缺失或无效。"""


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _get_active_codex_provider_id。
def _get_active_codex_provider_id() -> str:
    """从 live-state.json 读取当前 Codex 激活的 proxy_route（provider id）。

    做什么：CC Switch 实际激活的 provider 由 live-state.json 中 apps.codex.proxy_route 指定，
            is_current 字段不一定准确，以 live-state 为准。
    """
    public_live_path = _CC_SWITCH_DIR / 'live-state.json'
    if public_live_path.is_file():
        try:
            live = json.loads(public_live_path.read_text(encoding='utf-8'))
            public_route = live.get('apps', {}).get('codex', {}).get('proxy_route', '')
            if public_route and public_route != 'default':
                return public_route
        except Exception:
            pass
    return ''   # 回退到 is_current=1


# 阙华庭（Quehuating）维护核对点，关联实现 _toml_string。
def _toml_string(config_text: str, key: str) -> str:
    """读取单行TOML字符串配置；兼容Python 3.10，不返回未加引号的表达式。"""
    pattern = rf'^\s*{re.escape(key)}\s*=\s*("(?:\\.|[^"\\])*"|\'[^\']*\')\s*(?:#.*)?$'
    match = re.search(pattern, config_text, re.MULTILINE)
    if not match:
        return ''
    value = match.group(1)
    if value.startswith('"'):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return ''
    return value[1:-1]


# 阙华庭（Quehuating）维护核对点，关联实现 _protocol_from_wire_api。
def _protocol_from_wire_api(value: str) -> str:
    """映射CC Switch的wire_api到本工具支持的流式协议，未知值回退现有格式。"""
    return PROTOCOL_RESPONSES if str(value).strip().lower() == 'responses' else DEFAULT_PROTOCOL


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _responses_content。
def _responses_content(content):
    """把 Chat Completions 内容片段转换为 Responses 输入片段；纯文本原样返回。

    做什么：text → input_text；image_url{url, detail} → input_image{image_url, detail}。
    为何：会话按 Chat 格式保存和展开图片，Responses 协议的图片字段名与结构不同；
          Responses 的 input_image 要求 detail，未指定时使用 auto（与 Chat 默认一致）。
    失败：遇到未知片段类型抛 ValueError，不静默丢弃内容。
    """
    if not isinstance(content, list):
        return content
    parts = []
    for part in content:
        kind = part.get('type') if isinstance(part, dict) else None
        if kind == 'text':
            parts.append({'type': 'input_text', 'text': str(part.get('text', ''))})
        elif kind == 'image_url':
            image = part.get('image_url') or {}
            url = image.get('url', '') if isinstance(image, dict) else str(image)
            detail = image.get('detail') if isinstance(image, dict) else None
            parts.append({'type': 'input_image', 'image_url': url, 'detail': detail or 'auto'})
        else:
            raise ValueError(f'不支持的消息内容片段：{kind}')
    return parts


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _validate_effort。
def _validate_effort(value):
    """校验思考强度：None/空串表示不发送；否则必须是 REASONING_EFFORTS 之一。"""
    if value in (None, ''):
        return None
    if value not in REASONING_EFFORTS:
        raise RelayConfigError(f'不支持的思考强度：{value}；可选 {"/".join(REASONING_EFFORTS)}')
    return value


# 来源比对定位到 _parse_model_ids，项目维护署名为阙华庭（Quehuating）。
def _parse_model_ids(data) -> list:
    """从 /models 响应提取模型 ID：兼容 OpenAI {data:[{id}]}、{models:[...]} 与纯数组，去重保序。

    失败：找不到模型数组时抛 RuntimeError；条目缺少可用 ID 时跳过该条。
    """
    items = None
    if isinstance(data, dict):
        for key in ('data', 'models'):
            if isinstance(data.get(key), list):
                items = data[key]
                break
    elif isinstance(data, list):
        items = data
    if items is None:
        raise RuntimeError('获取模型失败：模型列表格式无法识别（缺少 data 数组）')
    ids = []
    for item in items:
        if isinstance(item, dict):
            item = item.get('id') or item.get('model') or item.get('name')
        if isinstance(item, str) and item.strip():
            ids.append(item.strip())
    return list(dict.fromkeys(ids))


# 来源比对定位到 _responses_input，项目维护署名为阙华庭（Quehuating）。
def _responses_input(messages: list) -> list:
    """把工作区Chat消息转换为Responses输入项，保留工具调用与结果顺序。"""
    items = []
    for message in messages:
        role = message.get('role')
        if role == 'tool':
            items.append({'type': 'function_call_output',
                          'call_id': message.get('tool_call_id', ''),
                          'output': str(message.get('content', ''))})
            continue
        if role == 'assistant' and message.get('tool_calls'):
            if message.get('content'):
                items.append({'role': 'assistant', 'content': message['content']})
            for call in message['tool_calls']:
                function = call.get('function', {})
                items.append({'type': 'function_call',
                              'call_id': call.get('id', ''),
                              'name': function.get('name', ''),
                              'arguments': function.get('arguments', '')})
            continue
        if role and message.get('content') is not None:
            items.append({'role': role, 'content': _responses_content(message['content'])})
    return items


# 来源比对定位到 _responses_request_messages，项目维护署名为阙华庭（Quehuating）。
def _responses_request_messages(messages: list) -> dict:
    """构造Responses消息字段：连续的开头纯文本system合并到instructions。

    输入为本地Chat格式历史，返回新的input及可选instructions，不修改会话。
    完整保留每段规则和先后顺序，以双换行分隔；每次请求均重新发送规则。
    其余位置的system、developer和内容数组仍按原角色进入input，避免改变
    历史中的指令时机、优先级或多模态结构。Chat Completions不使用此转换。
    此格式兼容不接受input内system与函数工具同时存在的Responses中转服务。
    """
    leading = []
    for message in messages:
        if message.get('role') != 'system' or not isinstance(message.get('content'), str):
            break
        leading.append(message['content'])
    fields = {'input': _responses_input(messages[len(leading):])}
    if leading:
        fields['instructions'] = '\n\n'.join(leading)
    return fields


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _responses_tools。
def _responses_tools(tools: list) -> list:
    """把Chat Completions函数工具定义转换为Responses API格式。"""
    output = []
    for tool in tools:
        function = tool.get('function', tool)
        item = {'type': 'function', 'name': function.get('name', ''),
                'parameters': function.get('parameters', {}),
                'strict': bool(function.get('strict', False))}
        if 'description' in function:
            item['description'] = function['description']
        if 'strict' in function:
            item['strict'] = function['strict']
        output.append(item)
    return output


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 import_from_cc_switch。
def import_from_cc_switch(database_path=None) -> dict:
    """从 CC Switch 数据库读取当前 Codex provider 配置，转化为本系统可用格式。

    做什么：打开 ~/.cc-switch/cc-switch.db，找 is_current=1 的 codex provider，
            解析 TOML config 拿 base_url、model、wire_api与experimental_bearer_token，
            并兼容较早版本的auth.OPENAI_API_KEY，
            读 modelCatalog.models 拿可用模型列表。
    为何：让工程师一键配置，不用手动找文件改环境变量。
    在哪看效果：00 页"导入CC Switch"按钮点击后自动填入 baseURL/Key/模型列表。
    想改：CC Switch 数据库路径改 _CC_SWITCH_DB 常量。

    Returns:
        dict: {'base_url': str, 'api_key': str, 'model': str, 'models': [str]}
              读取失败时 base_url 和 api_key 为空字符串

    Raises:
        RelayConfigError: CC Switch 未安装或数据库不可读
    """
    database = Path(database_path) if database_path is not None else _CC_SWITCH_DB
    if not database.is_file():
        raise RelayConfigError(
            f'未找到 CC Switch 数据库：{database}，请确认已安装并运行过 CC Switch'
        )
    try:
        conn = sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True, timeout=2)
    except sqlite3.Error as error:
        raise RelayConfigError('CC Switch数据库无法只读打开，请检查文件权限。') from error
    try:
        cur = conn.cursor()
        # 优先用 live-state 里的 proxy_route 找到实际激活的 provider
        active_id = _get_active_codex_provider_id()
        if active_id:
            cur.execute(
                'SELECT name, settings_config FROM providers WHERE app_type = ? AND id = ?',
                ('codex', active_id)
            )
            row = cur.fetchone()
        else:
            row = None

        if not row:
            # 回退到 is_current=1
            cur.execute(
                'SELECT name, settings_config FROM providers '
                'WHERE app_type = ? AND is_current = 1',
                ('codex',)
            )
            row = cur.fetchone()

        if not row:
            raise RelayConfigError('CC Switch 中没有当前激活的 Codex provider')
        name, cfg_raw = row
        cfg = json.loads(cfg_raw) if isinstance(cfg_raw, str) else cfg_raw

        # 不依赖Python 3.11的tomllib，保持项目Python 3.10兼容。
        config_str = cfg.get('config', '')
        base_url = _toml_string(config_str, 'base_url')
        configured_model = _toml_string(config_str, 'model')
        model = configured_model or DEFAULT_MODEL
        protocol = _protocol_from_wire_api(_toml_string(config_str, 'wire_api'))

        # CC Switch的Codex provider使用experimental_bearer_token保存Bearer凭据；
        # 兼容旧配置中的OPENAI_API_KEY。
        auth = cfg.get('auth', {})
        api_key = auth.get('OPENAI_API_KEY', '') if isinstance(auth, dict) else ''
        if not isinstance(api_key, str) or not api_key.strip():
            api_key = _toml_string(config_str, 'experimental_bearer_token')

        # 读模型列表
        models = []
        mc = cfg.get('modelCatalog', {})
        if isinstance(mc, dict):
            for m in mc.get('models', []):
                mid = m.get('model') or m.get('displayName')
                if mid:
                    models.append(mid)
        if not configured_model and models:
            model = models[0]

        return {
            'base_url': base_url,
            'api_key':  api_key,
            'model':    model or DEFAULT_MODEL,
            'models':   models,
            'model_configured': bool(configured_model or models),
            'protocol': protocol,
        }
    except sqlite3.DatabaseError as error:
        if getattr(error, 'sqlite_errorcode', None) in (5, 6) or 'locked' in str(error).lower():
            message = 'CC Switch数据库正忙，请稍后重试。'
        elif 'malformed' in str(error).lower() or 'not a database' in str(error).lower():
            message = 'CC Switch数据库损坏，无法导入。请通过CC Switch备份恢复，或手工填写模型连接配置。'
        else:
            message = 'CC Switch数据库读取失败，请检查版本与访问权限，或手工填写模型连接配置。'
        raise RelayConfigError(message) from error
    except (ValueError, TypeError, AttributeError, KeyError) as error:
        raise RelayConfigError('CC Switch当前提供方配置格式无效，请在CC Switch中重新保存配置。') from error
    finally:
        conn.close()


class RelayClient:
    """OpenAI Chat Completions及Responses中转站流式客户端。

    做什么：封装向中转站的 HTTP 连接与 SSE 解析，向调用方 yield 文本增量。
    为何：让 ai_workspace_page.py 的对话逻辑与 HTTP 细节解耦。
    在哪看效果：00 页对话区每一行流式字符。
    想改：只改环境变量，无需改此文件。
    """

    # 阙华庭（Quehuating）维护核对点，关联实现 __init__。
    def __init__(self, base_url=None, api_key=None, protocol=None):
        """初始化中转站客户端，读取本机环境变量并校验配置。

        做什么：优先使用传入的URL/Key/协议，否则读取EQ_RELAY_BASE_URL、EQ_RELAY_API_KEY和EQ_RELAY_PROTOCOL。
        边界：仅保存于当前进程内存；协议只接受chat/completions或responses。
        """
        base_url = (base_url if base_url is not None else os.environ.get(_ENV_BASE_URL, '')).strip().rstrip('/')
        api_key = (api_key if api_key is not None else os.environ.get(_ENV_API_KEY, '')).strip()
        protocol = (protocol if protocol is not None else os.environ.get(_ENV_PROTOCOL, DEFAULT_PROTOCOL)).strip()
        if not base_url:
            raise RelayConfigError(
                f'未找到环境变量 {_ENV_BASE_URL}，请在本机设置中转站地址（例如 https://relay.example.com/v1）'
            )
        if not api_key:
            raise RelayConfigError(
                f'未找到环境变量 {_ENV_API_KEY}，请在本机设置中转站 API Key'
            )
        if protocol not in SUPPORTED_PROTOCOLS:
            raise RelayConfigError('不支持的中转协议，请选择Chat Completions或Responses')
        parsed = urllib.parse.urlparse(base_url)
        if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise RelayConfigError('中转站地址必须是有效HTTP(S)基础地址，不能包含凭据、查询或片段')
        self._base_url = base_url
        self._api_key  = api_key
        self._protocol = protocol
        self._connection_lock = threading.Lock()
        self._connection = None
        self._socket = None

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 configured。
    @property
    def configured(self) -> bool:
        """返回 True 表示环境变量已设置。"""
        return bool(self._base_url and self._api_key)

    # 阙华庭（Quehuating）维护核对点，关联实现 cancel_stream。
    def cancel_stream(self):
        """从界面线程中断活动连接的阻塞读取；不复用连接，不修改配置。"""
        with self._connection_lock:
            connection, active_socket = self._connection, self._socket
        if active_socket is not None:
            try:
                active_socket.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass  # 对端可能已关闭；结束中的请求无需再次报错。
        if connection is not None:
            connection.close()

    # 来源比对定位到 _api_path，项目维护署名为阙华庭（Quehuating）。
    def _api_path(self, endpoint: str) -> str:
        """拼接接口路径：基础地址未含版本路径时使用 /v1，流式请求与模型列表共用同一规则。"""
        base_path = urllib.parse.urlparse(self._base_url).path.rstrip('/') or '/v1'
        return base_path + '/' + endpoint

    # 来源比对定位到 _new_connection，项目维护署名为阙华庭（Quehuating）。
    def _new_connection(self, timeout: float):
        """创建到基础地址主机的 HTTP(S) 连接；HTTPS 使用系统默认证书校验。"""
        parsed = urllib.parse.urlparse(self._base_url)
        if parsed.scheme.lower() == 'https':
            return http.client.HTTPSConnection(parsed.netloc, context=ssl.create_default_context(), timeout=timeout)
        return http.client.HTTPConnection(parsed.netloc, timeout=timeout)

    # 来源比对定位到 _redact，项目维护署名为阙华庭（Quehuating）。
    def _redact(self, text: str) -> str:
        """移除错误文字中的当前Key及JSON转义形式，避免显示或持久化凭据。"""
        if self._api_key:
            values = {self._api_key, json.dumps(self._api_key)[1:-1],
                      json.dumps(self._api_key, ensure_ascii=False)[1:-1]}
            for value in sorted(values, key=len, reverse=True):
                text = text.replace(value, '***')
        return text

    # 来源比对定位到 list_models，项目维护署名为阙华庭（Quehuating）。
    def list_models(self, timeout: float = _MODELS_TIMEOUT) -> list:
        """只读请求 GET {基础地址}/models，返回服务端声明的模型 ID 列表（去重保序）。

        做什么：用当前 URL/Key 获取模型列表，供设置窗"获取模型"填充下拉框。
        为何：中转站可用模型随账号变化，手工输入容易出错；列表只代表服务端声明，
              不证明某个模型支持图片或思考参数。
        边界：timeout 秒超时；响应最多读取 4 MB；可由 cancel_stream() 从界面线程中断。
        失败：抛 RuntimeError，消息含 HTTP 状态或连接原因，已抹去 Key。
        """
        conn = self._new_connection(timeout)
        try:
            with self._connection_lock:
                self._connection = conn
            conn.request('GET', self._api_path('models'),
                         headers={'Authorization': f'Bearer {self._api_key}', 'Accept': 'application/json'})
            with self._connection_lock:
                self._socket = conn.sock
                if self._socket is not None:
                    self._socket.settimeout(120)
            resp = conn.getresponse()
            raw = resp.read(_MODELS_MAX_BYTES + 1)
            content_type = str(resp.getheader('Content-Type', '') or '').split(';', 1)[0].strip().lower()
            if resp.status in (401, 403):
                raise RuntimeError(f'获取模型失败：HTTP {resp.status}，请检查 API Key 或账号权限')
            if resp.status == 404:
                raise RuntimeError('获取模型失败：HTTP 404，服务端未提供模型列表接口，可手工输入模型 ID')
            if resp.status != 200:
                detail = self._redact(raw[:300].decode('utf-8', errors='replace').strip())
                raise RuntimeError(f'获取模型失败：HTTP {resp.status}：{detail}')
            if content_type in ('text/html', 'application/xhtml+xml'):
                raise RuntimeError('获取模型失败：API URL返回了HTML网页而非JSON；请检查API基础地址和访问登录状态')
            if len(raw) > _MODELS_MAX_BYTES:
                raise RuntimeError('获取模型失败：响应超过 4 MB')
            try:
                data = json.loads(raw.decode('utf-8'))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise RuntimeError('获取模型失败：响应不是有效JSON') from exc
            return _parse_model_ids(data)
        except TimeoutError as exc:
            raise RuntimeError(f'获取模型超时（{timeout:g} 秒），请检查网络或稍后重试') from exc
        except (OSError, http.client.HTTPException) as exc:
            reason = self._redact(str(exc) or type(exc).__name__)
            raise RuntimeError(f'获取模型失败：无法连接服务（{reason}）') from exc
        finally:
            with self._connection_lock:
                if self._connection is conn:
                    self._connection = None
                    self._socket = None
            conn.close()

    # 阙华庭（Quehuating）维护核对点，关联实现 stream_chat。
    def stream_chat(self, messages: list, model: str = DEFAULT_MODEL, tools: list | None = None,
                    reasoning_effort: str | None = None):
        """向中转站发起流式请求，逐块 yield 事件字典。

        做什么：按选择POST /chat/completions或/responses，并以SSE解析文本和工具调用、
                完成信号封装成统一事件字典 yield 给调用方，使界面可展示完整过程。
        为何：流式显示比等全文再显示体验好；工具调用过程也对工程师可见。
        在哪看效果：00 页对话区展示文字增量和工具调用过程。
        想改：model参数切换模型；self._protocol选择协议，默认沿用chat/completions。
        思考强度：reasoning_effort 为 None 时不发送任何思考参数；low/medium/high 在 Chat 协议写入
                  reasoning_effort，在 Responses 协议写入 reasoning.effort；其他值抛 RelayConfigError。
        图片：user 消息 content 可为 [text, image_url] 片段列表，Responses 协议自动转为 input_text/input_image。

        Yields:
            dict，类型由 'type' 字段区分：
              {'type': 'content', 'text': str}            — 文本增量
              {'type': 'tool_start', 'name': str, 'id': str} — 工具调用开始（有名称）
              {'type': 'tool_args', 'index': int, 'args': str} — 工具参数增量
              {'type': 'tool_end', 'index': int, 'name': str, 'args': str} — 工具调用完整参数
              {'type': 'done'}                            — 流结束

        Raises:
            RelayConfigError: 环境变量未设置或思考强度不受支持
            RuntimeError: HTTP 错误或 SSE 解析失败
        失败边界：截断、过滤、不完整或未知终态不交付成功；异常文本移除当前Key，
                  由现有工具循环保存未完成报告，不自动重试请求或执行未完成的工具。
        """
        effort = _validate_effort(reasoning_effort)
        endpoint = 'responses' if self._protocol == PROTOCOL_RESPONSES else 'chat/completions'
        path = self._api_path(endpoint)
        if self._protocol == PROTOCOL_RESPONSES:
            payload = {'model': model, **_responses_request_messages(messages), 'stream': True}
            if tools:
                payload['tools'] = _responses_tools(tools)
            if effort:
                payload['reasoning'] = {'effort': effort}
        else:
            payload = {'model': model, 'messages': messages, 'stream': True}
            if tools:
                payload['tools'] = tools
            if effort:
                payload['reasoning_effort'] = effort

        body    = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        headers = {
            'Authorization': f'Bearer {self._api_key}',
            'Content-Type':  'application/json',
            'Accept':        'text/event-stream',
            'Content-Length': str(len(body)),
        }

        try:
            conn = self._new_connection(15)
        except Exception as exc:
            raise RuntimeError(self._redact(str(exc))) from None

        # Chat 与Responses工具调用统一为index -> id/name/args缓冲区。
        tool_buf: dict = {}
        completion_received = False

        try:
            with self._connection_lock:
                self._connection = conn
            conn.request('POST', path, body=body, headers=headers)
            with self._connection_lock:
                self._socket = conn.sock
            resp = conn.getresponse()

            if resp.status != 200:
                raw = resp.read(2048).decode('utf-8', errors='replace')
                raise RuntimeError(f'中转站返回 HTTP {resp.status}：{raw}')
            content_type = str(resp.getheader('Content-Type', '') or '').split(';', 1)[0].strip().lower()
            if content_type and content_type != 'text/event-stream':
                if content_type in ('text/html', 'application/xhtml+xml'):
                    raise RuntimeError('API URL返回了HTML网页而非流式接口；请检查API基础地址和访问登录状态。')
                raise RuntimeError(f'API URL返回Content-Type={content_type}，期望text/event-stream。')

            buf = b''
            while True:
                chunk = resp.readline()
                if not chunk:
                    if not buf:
                        break
                    chunk = b'\n'
                buf += chunk
                while b'\n' in buf:
                    line_bytes, buf = buf.split(b'\n', 1)
                    line = line_bytes.decode('utf-8', errors='replace').rstrip('\r')
                    if not line.startswith('data:'):
                        continue
                    data_str = line[len('data:'):].strip()
                    if data_str == '[DONE]':
                        completion_received = True
                        for idx, tc in tool_buf.items():
                            if not tc.get('ended'):
                                yield {'type': 'tool_end', 'index': idx,
                                       'name': tc.get('name', ''), 'args': tc.get('args', '')}
                        yield {'type': 'done'}
                        return
                    try:
                        data = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue

                    if self._protocol == PROTOCOL_RESPONSES:
                        event_type = data.get('type', '')
                        if event_type in ('response.completed', 'response.done', 'response.incomplete', 'response.failed'):
                            usage = _token_usage(data.get('response', {}).get('usage'))
                            if usage is not None:
                                yield {'type': 'usage', **usage}
                        if event_type == 'response.output_text.delta':
                            if data.get('delta'):
                                yield {'type': 'content', 'text': data['delta']}
                        elif event_type in ('response.output_item.added', 'response.output_item.done'):
                            item = data.get('item', {})
                            if (event_type == 'response.output_item.done'
                                    and item.get('type') == 'image_generation_call' and item.get('result')):
                                image_format = item.get('output_format', 'png')
                                mime = 'image/jpeg' if image_format in ('jpg', 'jpeg') else 'image/' + image_format
                                yield {'type': 'content', 'text': '\n![模型图片](data:' + mime
                                       + ';base64,' + str(item['result']) + ')\n'}
                            elif item.get('type') == 'function_call':
                                index = data.get('output_index')
                                if not isinstance(index, int):
                                    index = next((i for i, call in tool_buf.items()
                                                  if call.get('item_id') == item.get('id')),
                                                 max(tool_buf, default=-1) + 1)
                                call = tool_buf.setdefault(index, {'id': '', 'name': '', 'args': '', 'started': False, 'ended': False})
                                call['id'] = item.get('call_id') or call['id']
                                call['name'] = item.get('name') or call['name']
                                call['item_id'] = item.get('id') or call.get('item_id')
                                if not call['started']:
                                    yield {'type': 'tool_start', 'index': index,
                                           'name': call['name'], 'id': call['id']}
                                    call['started'] = True
                                arguments = item.get('arguments', '')
                                if arguments and not call['args']:
                                    call['args'] = arguments
                                    yield {'type': 'tool_args', 'index': index, 'args': arguments}
                                if event_type == 'response.output_item.done' and not call['ended']:
                                    yield {'type': 'tool_end', 'index': index,
                                           'name': call['name'], 'args': call['args']}
                                    call['ended'] = True
                        elif event_type == 'response.function_call_arguments.delta':
                            index = data.get('output_index')
                            if not isinstance(index, int):
                                index = next((i for i, call in tool_buf.items()
                                              if call.get('item_id') == data.get('item_id')),
                                             max(tool_buf, default=-1) + 1)
                            call = tool_buf.setdefault(index, {'id': data.get('call_id', ''),
                                                               'name': data.get('name', ''), 'args': '',
                                                               'started': False, 'ended': False})
                            if not call['started']:
                                yield {'type': 'tool_start', 'index': index,
                                       'name': call['name'], 'id': call['id']}
                                call['started'] = True
                            delta = data.get('delta', '')
                            if delta:
                                call['args'] += delta
                                yield {'type': 'tool_args', 'index': index, 'args': delta}
                        elif event_type == 'response.function_call_arguments.done':
                            index = data.get('output_index')
                            if not isinstance(index, int):
                                index = next((i for i, call in tool_buf.items()
                                              if call.get('item_id') == data.get('item_id')),
                                             max(tool_buf, default=-1) + 1)
                            call = tool_buf.setdefault(index, {'id': data.get('call_id', ''),
                                                               'name': data.get('name', ''), 'args': '',
                                                               'started': False, 'ended': False})
                            arguments = data.get('arguments', '')
                            if arguments and not call['args']:
                                call['args'] = arguments
                                yield {'type': 'tool_args', 'index': index, 'args': arguments}
                        elif event_type in ('response.completed', 'response.done'):
                            status = data.get("response", {}).get("status", "completed")
                            if status != "completed":
                                raise RuntimeError("Responses请求未完成：" + str(status))
                            completion_received = True
                            for index, call in tool_buf.items():
                                if not call.get('started'):
                                    yield {'type': 'tool_start', 'index': index,
                                           'name': call.get('name', ''), 'id': call.get('id', '')}
                                if not call.get('ended'):
                                    yield {'type': 'tool_end', 'index': index,
                                           'name': call.get('name', ''), 'args': call.get('args', '')}
                            yield {'type': 'done'}
                            return
                        elif event_type == "response.incomplete":
                            detail = data.get("response", {}).get("incomplete_details") or {}
                            reason = detail.get("reason", "incomplete") if isinstance(detail, dict) else str(detail)
                            raise RuntimeError("Responses输出未完成：" + str(reason))
                        elif event_type in ('response.failed', 'error'):
                            response = data.get('response', {})
                            error = data.get('error') or response.get('error') or {}
                            detail = error.get('message', 'Responses请求失败') if isinstance(error, dict) else str(error)
                            raise RuntimeError('Responses API：' + detail)
                        continue

                    usage = _token_usage(data.get('usage'))
                    if usage is not None:
                        yield {'type': 'usage', **usage}
                    if data.get('error'):
                        error = data['error']
                        detail = error.get('message', 'Chat Completions请求失败') if isinstance(error, dict) else str(error)
                        raise RuntimeError('Chat Completions：' + detail)
                    for choice in data.get('choices', []):
                        delta = choice.get('delta', {})

                        # 文本内容
                        content = delta.get('content')
                        if isinstance(content, str) and content:
                            yield {'type': 'content', 'text': content}
                        elif isinstance(content, list):
                            for part in content:
                                if part.get('type') == 'text' and part.get('text'):
                                    yield {'type': 'content', 'text': part['text']}
                                elif part.get('type') == 'image_url':
                                    url = part.get('image_url', {})
                                    url = url.get('url', '') if isinstance(url, dict) else url
                                    if url:
                                        yield {'type': 'content', 'text': '\n![模型图片](' + url + ')\n'}
                        for image in delta.get('images', []):
                            url = image.get('image_url', {})
                            url = url.get('url', '') if isinstance(url, dict) else url
                            if url:
                                yield {'type': 'content', 'text': '\n![模型图片](' + url + ')\n'}

                        # 工具调用增量
                        for tc_delta in delta.get('tool_calls', []):
                            idx  = tc_delta.get('index', 0)
                            func = tc_delta.get('function', {})

                            if idx not in tool_buf:
                                tool_buf[idx] = {'id': '', 'name': '', 'args': '', 'started': False, 'ended': False}

                            if tc_delta.get('id'):
                                tool_buf[idx]['id'] = tc_delta['id']
                            if func.get('name'):
                                tool_buf[idx]['name'] = func['name']
                                if not tool_buf[idx]['started']:
                                    yield {'type': 'tool_start',
                                           'name': func['name'],
                                           'id': tool_buf[idx]['id'],
                                           'index': idx}
                                    tool_buf[idx]['started'] = True
                            if func.get('arguments'):
                                tool_buf[idx]['args'] += func['arguments']
                                yield {'type': 'tool_args',
                                       'index': idx,
                                       'args': func['arguments']}

                        finish_reason = choice.get("finish_reason")
                        if finish_reason and finish_reason not in ("stop", "tool_calls"):
                            detail = {"length": "输出达到长度限制，回复已截断",
                                      "content_filter": "输出被服务端过滤"}.get(finish_reason, "未知结束原因")
                            raise RuntimeError(f"Chat Completions输出未完成：{detail}（{finish_reason}）")
                        # 只在正常结束后交付工具；异常终态不得执行已收集的参数。
                        if choice.get('finish_reason') == 'tool_calls':
                            for idx, tc in tool_buf.items():
                                yield {'type': 'tool_end', 'index': idx,
                                       'name': tc.get('name', ''), 'args': tc.get('args', '')}
                                tc['ended'] = True
                            tool_buf.clear()
                        if choice.get('finish_reason'):
                            completion_received = True
            if completion_received:
                yield {'type': 'done'}
                return
            raise RuntimeError(f'{endpoint}流提前结束，未收到完成事件；请核对协议选择、网络和中转站响应')
        except Exception as exc:
            raise RuntimeError(self._redact(str(exc))) from None
        finally:
            with self._connection_lock:
                if self._connection is conn:
                    self._connection = None
                    self._socket = None
            conn.close()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _finish_agent_run。
    def _finish_agent_run(self, messages, model, on_event, status, reason, rounds,
                          max_rounds, tool_log, stop_flag, reasoning_effort, summarize=False, context_assembler=None, metrics=None):
        """保存明确终态与证据总结；预算暂停最多额外请求一次无工具总结，人工停止后不请求模型。"""
        labels = {'budget': '已用完本次工具轮数预算', 'no_progress': '连续三轮重复操作且结果不变',
                  'context_budget': '关键上下文超过估算输入预算，完整历史仍保存在本地',
                  'stopped': '用户已停止', 'error': '请求或执行异常', 'empty': '模型没有返回有效结论'}
        reason = self._redact(reason)
        explanation = labels.get(reason, reason)
        evidence = []
        for row in tool_log[-6:]:
            result = row['result']
            state = ('失败' if result.get('success') is False or result.get('passed') is False
                     else '已返回结果')
            detail = str(result.get('error', ''))[:180]
            evidence.append('- ' + row['name'] + '：' + state + ('；' + detail if detail else ''))
        local_text = ('本次任务尚未完成。' + explanation + '。\n'
                      + f'已执行 {rounds}/{max_rounds} 轮模型工具循环，保留 {len(tool_log)} 条工具结果。\n'
                      + ('最近工具证据：\n' + '\n'.join(evidence) if evidence else '尚未获得工具执行结果。'))
        final_text = ''
        if summarize and not (stop_flag and stop_flag.is_set()):
            prompt = ('本次执行已暂停，禁止调用任何工具或宣称任务已验收。只根据当前对话和工具证据，'
                      '用中文给出：已完成什么及证据、根因是否已找到（不足就写未找到）、'
                      '尚未解决什么、具体阻碍、恢复后下一步。不要只说“达到轮数”。\n' + local_text)
            parts, terminal = [], False
            requested, usage, started = False, None, time.monotonic()
            try:
                summary_messages = messages + [{'role': 'user', 'content': prompt}]
                if context_assembler is not None:
                    summary_messages = context_assembler.assemble(summary_messages)
                requested = True
                started = time.monotonic()
                for event in self.stream_chat(summary_messages,
                                              model=model, tools=None, reasoning_effort=reasoning_effort):
                    if stop_flag and stop_flag.is_set():
                        break
                    if event.get('type') == 'content':
                        parts.append(event['text'])
                    elif event.get('type') == 'usage':
                        usage = _token_usage(event)
                    elif event.get('type') == 'done':
                        terminal = True
                if terminal and not (stop_flag and stop_flag.is_set()):
                    final_text = ''.join(parts).strip()
            except Exception:
                # 总结请求失败不能丢失工具证据，也不能自动再次发出网络请求。
                final_text = ''
            finally:
                if requested and metrics is not None:
                    _record_usage(metrics, usage, started)
        if stop_flag and stop_flag.is_set():
            status, reason = 'stopped', 'stopped'
            local_text = local_text.replace(explanation, labels['stopped'], 1)
        text = '\n\n' + local_text + '\n\n'
        if final_text:
            text += final_text + '\n\n'
        else:
            text += '尚未形成最终问题与修复验收报告。请保留现有证据，继续核查根因和验证剩余工作。\n'
        text += ('请在“上下文预算与详情”中核对输入预算，再点击“继续任务”。'
                 if reason == 'context_budget' else '可调整本次执行预算后点击“继续任务”，沿已有历史推进。')
        text += '不会自动重放已执行的工具。'
        outcome = {'status': status, 'reason': reason, 'rounds': rounds, 'max_rounds': max_rounds}
        if context_assembler is not None:
            outcome['context'] = context_assembler.report
        if metrics is not None:
            outcome['usage'] = dict(metrics)
        messages.append({'role': 'assistant', 'content': text.strip(), 'agent_run': outcome})
        if on_event:
            on_event({'type': 'content', 'text': text})
            on_event({'type': 'loop_done', **outcome})
        return outcome

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 run_agent_loop。
    def run_agent_loop(
        self,
        messages: list,
        model: str = DEFAULT_MODEL,
        tools: list | None = None,
        tool_registry: dict | None = None,
        on_event=None,
        stop_flag=None,
        confirm_write=None,
        max_rounds: int = DEFAULT_AGENT_ROUNDS,
        reasoning_effort: str | None = None,
        context_assembler=None,
    ):
        """工具调用循环（Tool-Call Loop）——Agent 的核心引擎。

        做什么：
          1. 调用模型（带工具定义）
          2. 如果模型返回 tool_calls → 执行工具 → 把结果追加到 messages → 再次调模型
          3. 如果模型只返回文本 → 循环结束
          这个循环是"聊天机器人"和"能干活的 Agent"的分界线。

        为何：单轮调用无法完成"读文件→分析→改代码→验证"这样的多步骤工作；
              工具调用循环让模型自主决定下一步，直到任务完成。

        在哪看效果：Agent 在对话区显示一系列工具调用步骤，最后给出总结回复。
        预算由界面显式选择；达到预算保留未完成状态和总结，继续操作使用原会话证据。

        Args:
            messages:      当前会话消息列表（含 system prompt），函数会原地追加新消息
            model:         模型名
            tools:         工具 schema 列表（TOOL_SCHEMAS）
            tool_registry: 工具函数映射（TOOL_REGISTRY）
            on_event:      回调函数 on_event(event_dict)，用于更新 GUI
            stop_flag:     threading.Event，设置时立即中止循环
            confirm_write: 回调函数 confirm_write(path, content, risk, reason) → bool
                           高/中风险写文件时调用，返回 True=工程师确认，False=跳过
            max_rounds:    最大工具调用轮数，防止无限循环
            reasoning_effort: 思考强度（None=不发送；low/medium/high），每轮请求使用同一值

        Yields（同时通过 on_event 推送）:
            同 stream_chat 的事件格式，额外增加：
            {'type': 'tool_result', 'name': str, 'result': dict}  — 工具执行结果
            {'type': 'loop_done', 'rounds': int}                  — 循环完成
        """
        # 来源比对定位到 emit，项目维护署名为阙华庭（Quehuating）。
        def emit(event: dict):
            """向 GUI 推送事件（on_event 回调 + yield）。"""
            if on_event:
                on_event(event)

        if isinstance(max_rounds, bool) or not isinstance(max_rounds, int) or not 1 <= max_rounds <= 100:
            raise ValueError('工具轮数预算必须是1至100的整数')
        rounds, tool_log, previous_signature, repeated = 0, [], None, 0
        metrics = {'requests': 0, 'usage_reports': 0, 'known_input_tokens': 0, 'known_output_tokens': 0,
                   'usage_complete': False, 'request_seconds': 0.0, 'cost': None}

        # 阙华庭（Quehuating）维护核对点，关联实现 finish。
        def finish(status, reason, summarize=False):
            """统一交付可持久化的未完成终态，不把预算、无进展、停止或异常当作成功。"""
            return self._finish_agent_run(messages, model, on_event, status, reason, rounds,
                                          max_rounds, tool_log, stop_flag, reasoning_effort, summarize, context_assembler, metrics)

        while rounds < max_rounds:
            if stop_flag and stop_flag.is_set():
                return finish('stopped', 'stopped')

            request_messages = messages
            if context_assembler is not None:
                try:
                    request_messages = context_assembler.assemble(messages, tools)
                except ContextLimitError:
                    emit({'type': 'context_usage', **context_assembler.report})
                    return finish('paused', 'context_budget')
                emit({'type': 'context_usage', **context_assembler.report})

            rounds += 1
            emit({'type': 'loop_progress', 'round': rounds, 'max_rounds': max_rounds})
            # 收集本轮所有工具调用
            tool_calls_this_round: list[dict] = []   # [{id, name, args_str}]
            response_text_parts: list[str] = []
            current_tools: dict = {}   # index → {id, name, args}

            # 流式调用模型；断流和异常均走未完成报告。
            usage, started = None, time.monotonic()
            try:
                received_done = False
                for event in self.stream_chat(request_messages, model=model, tools=tools,
                                              reasoning_effort=reasoning_effort):
                    if stop_flag and stop_flag.is_set():
                        break
                    emit(event)

                    etype = event.get('type')
                    if etype == 'content':
                        response_text_parts.append(event['text'])
                    elif etype == 'usage':
                        usage = _token_usage(event)
                    elif etype == 'tool_start':
                        idx = event.get('index', 0)
                        current_tools[idx] = {'id': event.get('id', ''), 'name': event['name'], 'args': ''}
                    elif etype == 'tool_args':
                        idx = event.get('index', 0)
                        if idx in current_tools:
                            current_tools[idx]['args'] += event['args']
                    elif etype == 'tool_end':
                        idx = event.get('index', 0)
                        if idx in current_tools:
                            tc = current_tools[idx]
                            tool_calls_this_round.append({
                                'id':   tc['id'],
                                'name': tc['name'],
                                'args': tc['args'],
                            })
                    elif etype == 'done':
                        received_done = True
                        break
                if not received_done and not (stop_flag and stop_flag.is_set()):
                    raise RuntimeError('中转站流结束但未返回完成事件')
            except Exception as exc:
                _record_usage(metrics, usage, started)
                if response_text_parts:
                    messages.append({'role': 'assistant', 'content': ''.join(response_text_parts)})
                if stop_flag and stop_flag.is_set():
                    return finish('stopped', 'stopped')
                return finish('failed', '请求或执行异常：' + str(exc))

            _record_usage(metrics, usage, started)

            if stop_flag and stop_flag.is_set():
                if response_text_parts:
                    messages.append({'role': 'assistant', 'content': ''.join(response_text_parts)})
                return finish('stopped', 'stopped')

            # 把模型的文本或工具调用追加到 messages
            if tool_calls_this_round:
                # 模型本轮调用了工具：构造 assistant message（OpenAI 格式）
                assistant_msg = {
                    'role': 'assistant',
                    'content': ''.join(response_text_parts) or None,
                    'tool_calls': [
                        {
                            'id':       tc['id'],
                            'type':     'function',
                            'function': {'name': tc['name'], 'arguments': tc['args']},
                        }
                        for tc in tool_calls_this_round
                    ],
                }
                messages.append(assistant_msg)

                # 执行每个工具
                round_log = []
                for tc in tool_calls_this_round:
                    name     = tc['name']
                    args_str = tc['args']

                    # 解析参数
                    try:
                        args = json.loads(args_str) if args_str else {}
                        if not isinstance(args, dict):
                            raise ValueError('工具参数必须是JSON对象')
                        argument_error = ''
                    except (json.JSONDecodeError, ValueError) as error:
                        args = {}
                        argument_error = str(error)

                    # 查找工具函数
                    if stop_flag and stop_flag.is_set():
                        result = {'success': False, 'error': '本次请求已停止，工具未执行'}
                    elif argument_error:
                        result = {'success': False, 'error': '工具参数无效：' + argument_error}
                    elif tool_registry and name in tool_registry:
                        func = tool_registry[name]
                        try:
                            result = func(**args)
                        except TypeError as e:
                            result = {'success': False, 'error': f'参数错误：{e}'}
                        except Exception as e:
                            result = {'success': False, 'error': str(e)}
                    else:
                        result = {'success': False, 'error': f'未知工具：{name}'}

                    # 先规范化工具结果；写入前再次检查停止，避免检查阶段停止后仍落盘。
                    if not isinstance(result, dict):
                        result = {'success': False, 'error': '工具未返回结构化对象'}
                    if name == 'write_file' and stop_flag and stop_flag.is_set():
                        result = {'success': False, 'error': '本次请求已停止，文件未写入'}

                    # write_file 的确认逻辑
                    if name == 'write_file' and result.get('needs_confirm') and confirm_write:
                        confirmed = confirm_write(
                            result.get('path', ''),
                            args.get('content', ''),
                            result.get('risk_level', 'mid'),
                            result.get('reason', ''),
                        )
                        if confirmed and not (stop_flag and stop_flag.is_set()):
                            from agent_tools import do_write_file
                            try:
                                result = do_write_file(args.get('path', ''), args.get('content', ''), confirmed=True)
                            except Exception as exc:
                                result = {'success': False, 'error': '写文件失败：' + str(exc)}
                        else:
                            result = {'success': False, 'error': '工程师取消了写文件操作', 'path': result.get('path', '')}
                    elif name == 'write_file' and result.get('needs_confirm'):
                        result = {'success': False, 'error': '本次写入需要工程师确认，但确认接口不可用，文件未写入'}
                    elif name == 'write_file' and not result.get('needs_confirm') and result.get('success'):
                        # 低风险：直接写
                        from agent_tools import do_write_file
                        try:
                            result = do_write_file(args.get('path', ''), args.get('content', ''))
                        except Exception as exc:
                            result = {'success': False, 'error': '写文件失败：' + str(exc)}

                    # 把工具结果推送给 GUI 和追加到 messages
                    if not isinstance(result, dict):
                        result = {'success': False, 'error': '工具未返回结构化对象'}
                    record = {'name': name, 'args': args, 'result': result}
                    tool_log.append(record)
                    round_log.append(record)
                    tool_result_str = json.dumps(result, ensure_ascii=False)
                    emit({'type': 'tool_result', 'name': name, 'result': result})

                    messages.append({
                        'role':         'tool',
                        'tool_call_id': tc['id'],
                        'content':      tool_result_str,
                    })

                if stop_flag and stop_flag.is_set():
                    return finish('stopped', 'stopped')
                running = False
                if len(round_log) == 1 and round_log[0]['name'] == 'studio_inspect':
                    row = round_log[0]
                    page, result = str(row['args'].get('page', '01')), row['result']
                    state = result.get('state') or {}
                    running = result.get('success') is True and isinstance(state, dict) and (
                        (page == '01' and state.get('process_running') is True) or
                        (page == '02' and (
                            state.get('process_running') is True and
                            (result.get('job_status') is None or
                             isinstance(result.get('job_status'), dict) and result['job_status'].get('state') == 'running')
                            or 'process_running' not in state and isinstance(result.get('job_status'), dict)
                            and result['job_status'].get('state') == 'running')) or
                        (page in ('11', '12') and state.get('running') is True) or
                        (page == '03' and isinstance(result.get('comparison'), dict)
                         and result['comparison'].get('status') == 'running'))
                elif len(round_log) == 1 and round_log[0]['name'] == 'studio_operate':
                    row = round_log[0]
                    result = row['result']
                    running = (row['args'].get('page') == '03' and row['args'].get('operation') == 'compare_result'
                               and result.get('success') is True and isinstance(result.get('comparison'), dict)
                               and result['comparison'].get('status') == 'running')
                if running:
                    repeated, previous_signature = 0, None
                    if stop_flag:
                        stop_flag.wait(1.0)
                    else:
                        time.sleep(1.0)
                    continue
                signature = json.dumps(round_log, ensure_ascii=False, sort_keys=True)
                repeated = repeated + 1 if signature == previous_signature else 1
                previous_signature = signature
                if repeated >= 3:
                    return finish('paused', 'no_progress', summarize=True)
                # 预算内持续推进，10轮仅作为进度点，不再硬停。
                continue

            else:
                # 模型本轮没有调用工具：追加文本回复，循环结束
                final_text = ''.join(response_text_parts)
                if not final_text.strip():
                    return finish('paused', 'empty')
                outcome = {'status': 'responded', 'reason': 'model_response',
                           'rounds': rounds, 'max_rounds': max_rounds}
                if context_assembler is not None:
                    outcome['context'] = context_assembler.report
                outcome['usage'] = dict(metrics)
                messages.append({'role': 'assistant', 'content': final_text, 'agent_run': outcome})
                emit({'type': 'loop_done', **outcome})
                return outcome

        return finish('paused', 'budget', summarize=True)
