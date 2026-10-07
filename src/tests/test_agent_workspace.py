"""AI工作区离线闭环验证：会话、工具、流协议及真实Tk；AI协作草稿，责任工程师待确认。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_agent_workspace.py
import base64
import contextlib
import io
import json
import os
from pathlib import Path
import sqlite3
import struct
import sys
import tempfile
import threading
import time
import tkinter as tk
import unittest
from unittest.mock import Mock, patch
import zlib

import agent_tools
import image_input
import relay_client
import session_store


def _png_rows(data):
    """解析测试用PNG，返回 (宽, 高, 颜色类型, 自上而下的像素行)；只接受本模块生成的过滤类型0。"""
    assert data.startswith(b'\x89PNG\r\n\x1a\n')
    position, idat, header = 8, b'', None
    while position < len(data):
        length = struct.unpack_from('>I', data, position)[0]
        tag = data[position + 4:position + 8]
        payload = data[position + 8:position + 8 + length]
        if tag == b'IHDR':
            header = struct.unpack('>IIBBBBB', payload)
        elif tag == b'IDAT':
            idat += payload
        position += 12 + length
    width, height, _, color_type = header[:4]
    stride = 1 + width * (4 if color_type == 6 else 3)
    raw = zlib.decompress(idat)
    assert all(raw[y * stride] == 0 for y in range(height))
    return width, height, color_type, [raw[y * stride + 1:(y + 1) * stride] for y in range(height)]


def _dib(width, height, bits, rows, compression=0, header_size=40, masks=None, alpha_mask=0):
    """按存储顺序构造测试DIB（负高度=自上而下），自动补4字节行对齐；masks给出时写入位域掩码。"""
    stride = (width * bits + 31) // 32 * 4
    pixels = b''.join(row + b'\x00' * (stride - len(row)) for row in rows)
    header = struct.pack('<IiiHHIIiiII', header_size, width, height, 1, bits, compression, len(pixels), 0, 0, 0, 0)
    if header_size > 40:
        extra = bytearray(header_size - 40)
        if masks:
            struct.pack_into('<IIII', extra, 0, *masks, alpha_mask)
        return header + bytes(extra) + pixels
    return header + (struct.pack('<III', *masks) if masks else b'') + pixels


def _tiny_png(rgb=(255, 0, 0), size=4):
    """生成纯色RGB测试PNG，不依赖第三方库。"""
    return image_input._encode_png(size, size, 2, b''.join(b'\x00' + bytes(rgb) * size for _ in range(size)))


class FakeClipboard:
    """按格式编号返回预置数据的剪贴板替身；记录读取和关闭次数，测试不触碰真实剪贴板。"""

    PNG = 49999

    def __init__(self, formats, files=None, lock=False):
        """formats 为 {格式编号: 字节}；files 模拟资源管理器复制的文件；lock 模拟被其他程序占用。"""
        self.formats, self.files, self.lock = formats, list(files or []), lock
        self.closed, self.reads = 0, []

    def open(self):
        """模拟 OpenClipboard。"""
        return not self.lock

    def close(self):
        """模拟 CloseClipboard，并计数。"""
        self.closed += 1

    def available(self, fmt):
        """模拟 IsClipboardFormatAvailable。"""
        return fmt in self.formats or (fmt == 15 and bool(self.files))

    def png_format(self):
        """模拟注册的 "PNG" 格式编号。"""
        return self.PNG

    def get_bytes(self, fmt):
        """返回预置字节，并记录被读取的格式。"""
        self.reads.append(fmt)
        return self.formats.get(fmt)

    def get_files(self):
        """返回预置的文件路径列表。"""
        return list(self.files)


class SessionTests(unittest.TestCase):
    """用隔离目录模拟旧版本迁移、首次写入与重启，不访问真实会话内容。"""

    def setUp(self):
        """为每个测试分配独立应用及状态目录，结束清理测试目录。"""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(session_store, 'state_dir', lambda: self.folder / 'state'))
        self.stack.enter_context(patch.object(session_store, 'home', lambda: self.folder / 'app'))
        self.store = session_store.SessionStore()

    def test_first_message_and_tool_context_survive_restart(self):
        """首条消息必须带元数据落盘；工具调用、结果和回复重载后完整一致。"""
        session = self.store.new_session('TASK-TEST')
        session.append_message('user', '检查工具')
        session.append_message('assistant', None, tool_calls=[{'id': 'call-1', 'function': {'name': 'read_file', 'arguments': '{}'}}])
        session.append_message('tool', '{"success":true}', tool_call_id='call-1')
        session.append_message('assistant', '完成')
        restored = self.store.load_session(session.session_id)
        self.assertEqual(restored.messages, session.messages)
        self.assertEqual(restored.task_id, 'TASK-TEST')
        self.assertEqual(json.loads(session.path.read_text(encoding='utf-8').splitlines()[0])['_type'], 'header')

    def test_legacy_headerless_migration_deletion_is_permanent(self):
        """旧文件只迁移一次；删除迁移后的会话不能在下次列举时复活。"""
        legacy = self.folder / 'app/sessions'
        legacy.mkdir(parents=True)
        source = legacy / 'legacy.jsonl'
        source.write_text(json.dumps({'role': 'user', 'content': '首条历史消息'}) + '\n', encoding='utf-8')
        sessions = self.store.list_sessions()
        self.assertEqual(sessions[0].messages[0]['content'], '首条历史消息')
        self.assertTrue(self.store.delete_session('legacy'))
        self.assertEqual(self.store.list_sessions(), [])
        self.assertTrue(source.exists())

    def test_custom_title_and_corrupt_tail(self):
        """人工标题优先，坏尾行不吞掉可读的历史消息。"""
        session = self.store.new_session()
        session.append_message('user', '第一条消息')
        session.title = '人工命名'
        session.save()
        with session.path.open('a', encoding='utf-8') as stream:
            stream.write('{bad\n')
        restored = self.store.load_session(session.session_id)
        self.assertEqual(restored.auto_title(), '人工命名')
        self.assertEqual(len(restored.messages), 1)

    def test_ids_reject_path_escape(self):
        """读取和删除均拒绝路径形式的会话编号。"""
        for value in ('../other', 'a/b', '<public-path>', ''):
            with self.assertRaises(ValueError):
                self.store.load_session(value)
            with self.assertRaises(ValueError):
                self.store.delete_session(value)


    def test_project_roundtrip_filters_and_legacy_compatibility(self):
        """旧会话归未分组，项目及会话重启后仍可筛选，重命名不改变归属。"""
        legacy = self.store.new_session()
        legacy.append_message('user', '旧历史')
        lines = legacy.path.read_text(encoding='utf-8').splitlines()
        header = json.loads(lines[0])
        header.pop('project_id')
        legacy.path.write_text(json.dumps(header) + '\n' + '\n'.join(lines[1:]) + '\n', encoding='utf-8')
        project = self.store.create_project('EXAMPLE_MODEL_A调试')
        session = self.store.new_session('TASK-TEST', project['id'])
        session.append_message('user', '项目历史')
        restarted = session_store.SessionStore()
        self.assertEqual([s.session_id for s in restarted.list_sessions('')], [legacy.session_id])
        self.assertEqual([s.session_id for s in restarted.list_sessions(project['id'])], [session.session_id])
        self.assertEqual(len(restarted.list_sessions()), 2)
        restarted.rename_project(project['id'], 'EXAMPLE_MODEL_A回归')
        self.assertEqual(restarted.list_projects()[0]['name'], 'EXAMPLE_MODEL_A回归')
        self.assertEqual(restarted.load_session(session.session_id).project_id, project['id'])

    def test_move_preserves_messages_task_and_images_and_empty_project_deletion(self):
        """移动仅改变header归属，删除非空项目拒绝，移出后才允许删除。"""
        project = self.store.create_project('A')
        session = self.store.new_session('TASK-TEST', project['id'])
        ref = session.store_image(_tiny_png(), 'test.png', 'image/png')
        session.append_message('user', '带图历史', images=[ref])
        before = session.messages.copy()
        with self.assertRaises(ValueError):
            self.store.delete_project(project['id'])
        moved = self.store.move_session(session.session_id, '')
        self.assertEqual(moved.messages, before)
        self.assertEqual(moved.task_id, 'TASK-TEST')
        self.assertEqual(moved.read_image(ref), _tiny_png())
        self.store.delete_project(project['id'])
        self.assertEqual(self.store.list_projects(), [])
        self.assertTrue(self.store.load_session(session.session_id).path.is_file())

    def test_project_validation_and_corrupt_catalog_is_not_overwritten(self):
        """非法、重名和保留名称拒绝；项目清单损坏时不能用空清单覆盖。"""
        self.store.create_project('A')
        for name in ('', ' ', 'a', '全部会话', '未分组', 'x' * 81, '换\n行'):
            with self.assertRaises(ValueError):
                self.store.create_project(name)
        with self.assertRaises(ValueError):
            self.store.new_session(project_id='unknown')
        path = session_store._sessions_dir() / 'projects.json'
        path.write_text('{bad', encoding='utf-8')
        with self.assertRaises(ValueError):
            self.store.create_project('B')
        self.assertEqual(path.read_text(encoding='utf-8'), '{bad')

    def test_project_save_failure_preserves_old_catalog(self):
        """原子替换失败不破坏原项目表，临时文件被清理。"""
        self.store.create_project('A')
        path = session_store._sessions_dir() / 'projects.json'
        before = path.read_bytes()
        with patch('session_store.os.replace', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                self.store.create_project('B')
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse(list(path.parent.glob('projects.*.tmp')))

    def test_delete_attachment_failure_keeps_session_for_retry(self):
        """附件清理失败时保留会话文件，不把失败当作成功；重试只删除目标会话。"""
        session = self.store.new_session()
        other = self.store.new_session()
        other.append_message('user', '保留')
        ref = session.store_image(_tiny_png(), 'test.png', 'image/png')
        session.append_message('user', '删除', images=[ref])
        with patch('session_store.shutil.rmtree', side_effect=OSError('locked')):
            with self.assertRaises(OSError):
                self.store.delete_session(session.session_id)
        self.assertTrue(session.path.is_file())
        self.assertTrue(self.store.delete_session(session.session_id))
        self.assertFalse(session.attachments_dir.exists())
        self.assertTrue(other.path.is_file())
        self.assertFalse(self.store.delete_session(session.session_id))

    def test_delete_refuses_linked_attachment_directory(self):
        """附件目录被链接到其他位置时拒绝递归删除，外部文件与会话均保留。"""
        session = self.store.new_session()
        session.append_message('user', '不要越界')
        external = self.folder / 'external'
        external.mkdir()
        sentinel = external / 'keep.txt'
        sentinel.write_text('keep', encoding='utf-8')
        session.attachments_dir.parent.mkdir(parents=True, exist_ok=True)
        try:
            if os.name == 'nt':
                import _winapi
                _winapi.CreateJunction(str(external), str(session.attachments_dir))
            else:
                session.attachments_dir.symlink_to(external, target_is_directory=True)
        except OSError as exc:
            self.skipTest('当前账户无法创建测试目录联接/符号链接：' + str(exc))
        with self.assertRaises(ValueError):
            self.store.delete_session(session.session_id)
        self.assertTrue(sentinel.exists())
        self.assertTrue(session.path.exists())


    def test_header_id_mismatch_cannot_redirect_list_actions(self):
        """伪造header不能把列表中的删除或移动操作指向另一份有效会话文件。"""
        good = self.store.new_session()
        good.append_message('user', '保留')
        bad = session_store._sessions_dir() / 'bad.jsonl'
        bad.write_bytes(good.path.read_bytes())
        self.assertIsNone(self.store.load_session('bad'))
        self.assertEqual([s.session_id for s in self.store.list_sessions()], [good.session_id])
        self.assertTrue(good.path.exists())


class ToolTests(unittest.TestCase):
    """核对工具定位真实仓库，检查器参数与本地调用契约一致。"""

    def test_repo_root_is_the_independent_product_root(self):
        """独立产品根目录提供自身规则、CLI和Studio源码。"""
        root = agent_tools._repo_root()
        self.assertTrue((root / 'PUBLIC_PROTOCOL.md').is_file())
        self.assertTrue((root / 'start.py').is_file())
        with patch('agent_tools._project_root', return_value=root):
            self.assertTrue(agent_tools.tool_read_file('PUBLIC_PROTOCOL.md')['success'])

    def test_check_code_and_task_use_required_flags(self):
        """传入修改范围与任务记录参数；不启动真实检查进程。"""
        result = Mock(returncode=0, stdout=b'{"ok":true}', stderr=b'')
        with patch('agent_tools.subprocess.run', return_value=result) as run:
            self.assertTrue(agent_tools.tool_run_public_check('check_code', ['PUBLIC_PROTOCOL.md'])['passed'])
            self.assertIn('--files', run.call_args.args[0])
            self.assertTrue(agent_tools.tool_run_public_check('check_task', ['docs/TASK-TEST.json'])['passed'])
            self.assertIn('--record', run.call_args.args[0])
        self.assertFalse(agent_tools.tool_run_public_check('check_code')['success'])
        self.assertFalse(agent_tools.tool_run_public_check('startup')['success'])
        self.assertFalse(agent_tools.tool_run_public_check('check_task', ['../outside.json'])['success'])

    def test_large_text_can_be_read_in_explicit_range(self):
        """大源码允许明确分段读取，完整读取仍受大小限制。"""
        with tempfile.TemporaryDirectory() as folder, patch('agent_tools._project_root', return_value=Path(folder)):
            path = Path(folder) / 'large.c'
            path.write_text('x' * 100 + '\n' + 'line2\n' + 'z' * 210000, encoding='utf-8')
            self.assertFalse(agent_tools.tool_read_file('large.c')['success'])
            self.assertEqual(agent_tools.tool_read_file('large.c', 2, 2)['content'], 'line2')

    def test_task_id_and_risk_case(self):
        """任务号不接受越界路径，规范文件风险关键词大小写一致。"""
        self.assertFalse(agent_tools.tool_read_task_record('../../AGENTS')['success'])
        self.assertEqual(agent_tools._assess_write_risk('tooling/cli/check_task.py', 'x'), 'mid')


class RelayTests(unittest.TestCase):
    """仅使用离线HTTP响应对象验证协议，不读取用户凭据、不访问外部服务。"""

    def setUp(self):
        """明确提供虚构端点和凭据，禁止继承用户中转站配置。"""
        self.env = patch.dict(os.environ, {
            'EQ_RELAY_BASE_URL': 'http://127.0.0.1:1/v1',
            'EQ_RELAY_API_KEY': 'offline-test', 'EQ_RELAY_PROTOCOL': 'chat/completions',
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        self.client = relay_client.RelayClient()

    def response(self, lines):
        """构造只能逐行读取的流，防止恢复到等待1024字节的实现。"""
        response = Mock(status=200)
        response.readline = Mock(side_effect=lines)
        response.read = Mock(side_effect=AssertionError('SSE must stream by line'))
        response.getheader = Mock(return_value='text/event-stream')
        connection = Mock()
        connection.getresponse.return_value = response
        return connection

    def test_cc_switch_import_reads_codex_bearer_token(self):
        """读取当前Codex provider的experimental_bearer_token，不依赖auth字段。"""
        with tempfile.TemporaryDirectory() as folder:
            database = Path(folder) / 'cc-switch.db'
            config = {
                'auth': {},
                'config': '\n'.join((
                    'model = "fixture-model"',
                    'base_url = "https://relay.example.test/v1"',
                    'wire_api = "responses"',
                    'experimental_bearer_token = "fixture-bearer-token"',
                )),
                'modelCatalog': {'models': [{'model': 'fixture-model'}]},
            }
            connection = sqlite3.connect(database)
            try:
                connection.execute(
                    'CREATE TABLE providers (id TEXT, app_type TEXT, name TEXT, '
                    'settings_config TEXT, is_current INTEGER)'
                )
                connection.execute(
                    'INSERT INTO providers VALUES (?, ?, ?, ?, ?)',
                    ('provider-1', 'codex', 'Fixture', json.dumps(config), 1),
                )
                connection.commit()
            finally:
                connection.close()
            with patch.object(relay_client, '_CC_SWITCH_DB', database), \
                    patch.object(relay_client, '_get_active_codex_provider_id', return_value='provider-1'):
                imported = relay_client.import_from_cc_switch()
        self.assertEqual(imported['base_url'], 'https://relay.example.test/v1')
        self.assertEqual(imported['api_key'], 'fixture-bearer-token')
        self.assertEqual(imported['model'], 'fixture-model')
        self.assertEqual(imported['protocol'], 'responses')
        self.assertTrue(imported['model_configured'])

    def test_responses_api_stream_converts_tool_history_and_parses_events(self):
        """Responses流式文本和函数调用转换回统一Agent事件，消息与工具请求格式正确。"""
        client = relay_client.RelayClient(
            'https://relay.example.test', 'offline-test', relay_client.PROTOCOL_RESPONSES)
        events = [
            {'type': 'response.output_text.delta', 'delta': '已找到'},
            {'type': 'response.output_item.added', 'output_index': 0, 'item': {
                'type': 'function_call', 'id': 'fc-1', 'call_id': 'call-1',
                'name': 'read_file', 'arguments': ''}},
            {'type': 'response.function_call_arguments.delta', 'output_index': 0,
             'item_id': 'fc-1', 'delta': '{"path":'},
            {'type': 'response.function_call_arguments.delta', 'output_index': 0,
             'item_id': 'fc-1', 'delta': '"x"}'},
            {'type': 'response.function_call_arguments.done', 'output_index': 0,
             'item_id': 'fc-1', 'arguments': '{"path":"x"}'},
            {'type': 'response.output_item.done', 'output_index': 0, 'item': {
                'type': 'function_call', 'id': 'fc-1', 'call_id': 'call-1',
                'name': 'read_file', 'arguments': '{"path":"x"}'}},
            {'type': 'response.completed', 'response': {'status': 'completed'}},
        ]
        connection = self.response([('data: ' + json.dumps(item) + '\n').encode() for item in events])
        messages = [
            {'role': 'system', 'content': 'rules'},
            {'role': 'user', 'content': 'read x'},
            {'role': 'assistant', 'content': None, 'tool_calls': [{
                'id': 'previous', 'type': 'function',
                'function': {'name': 'read_file', 'arguments': '{"path":"old"}'}}]},
            {'role': 'tool', 'tool_call_id': 'previous', 'content': '{"success":true}'},
        ]
        tools = [{'type': 'function', 'function': {
            'name': 'read_file', 'description': 'Read a file',
            'parameters': {'type': 'object', 'properties': {'path': {'type': 'string'}}}}}]
        with patch('relay_client.http.client.HTTPSConnection', return_value=connection):
            result = list(client.stream_chat(messages, model='fixture-model', tools=tools))
        self.assertEqual(result[0], {'type': 'content', 'text': '已找到'})
        self.assertEqual([item['type'] for item in result].count('tool_start'), 1)
        self.assertEqual([item['type'] for item in result].count('tool_end'), 1)
        self.assertEqual(result[-1], {'type': 'done'})
        args = connection.request.call_args.args
        self.assertEqual(args[1], '/v1/responses')
        payload = json.loads(connection.request.call_args.kwargs['body'])
        self.assertEqual(payload['instructions'], 'rules')
        self.assertEqual(payload['input'][1]['type'], 'function_call')
        self.assertEqual(payload['input'][2]['type'], 'function_call_output')
        self.assertEqual(payload['tools'][0]['name'], 'read_file')
        self.assertFalse(payload['tools'][0]['strict'])

    def test_responses_leading_rules_are_complete_in_each_request(self):
        """多段开头规则完整合并；工具续轮重复携带规则且不改变会话历史。"""
        import copy
        messages = [{'role': 'system', 'content': '项目约束\n保留所有规则'},
                    {'role': 'system', 'content': '路由证据'},
                    {'role': 'user', 'content': '读取03页'}]
        original = copy.deepcopy(messages)
        client = relay_client.RelayClient(
            'https://relay.example.test', 'offline-test', relay_client.PROTOCOL_RESPONSES)
        connections = [self.response([
            b'data: {"type":"response.completed","response":{"status":"completed"}}\n'])
            for _ in range(2)]
        with patch('relay_client.http.client.HTTPSConnection', side_effect=connections):
            list(client.stream_chat(messages))
            list(client.stream_chat(messages + [
                {'role': 'assistant', 'content': None, 'tool_calls': [{
                    'id': 'c1', 'function': {'name': 'studio_inspect', 'arguments': '{}'}}]},
                {'role': 'tool', 'tool_call_id': 'c1', 'content': 'result'}]))
        bodies = [json.loads(conn.request.call_args.kwargs['body']) for conn in connections]
        self.assertEqual([p['instructions'] for p in bodies],
                         ['项目约束\n保留所有规则\n\n路由证据'] * 2)
        self.assertEqual(bodies[0]['input'], [original[2]])
        self.assertEqual(bodies[1]['input'][-1]['call_id'], 'c1')
        self.assertEqual(messages, original)

    def test_responses_later_roles_and_content_arrays_keep_their_position(self):
        """非开头指令与数组保持原角色和时机，空规则也不丢失。"""
        messages = [{'role': 'system', 'content': ''},
                    {'role': 'developer', 'content': '开发者约束'},
                    {'role': 'system', 'content': '后续约束'},
                    {'role': 'user', 'content': 'x'}]
        fields = relay_client._responses_request_messages(messages)
        self.assertEqual(fields['instructions'], '')
        self.assertEqual(fields['input'], messages[1:])
        array = [{'role': 'system', 'content': [{'type': 'text', 'text': '数组规则'}]},
                 {'role': 'system', 'content': '保留后续'}, {'role': 'user', 'content': 'x'}]
        fields = relay_client._responses_request_messages(array)
        self.assertNotIn('instructions', fields)
        self.assertEqual(fields['input'][0]['content'],
                         [{'type': 'input_text', 'text': '数组规则'}])
        self.assertEqual(fields['input'][1:], array[1:])
        self.assertEqual(relay_client._responses_request_messages([]), {'input': []})

    def test_chat_completion_finish_reason_is_a_valid_terminal_event(self):
        """兼容省略[DONE]但已返回finish_reason的Chat Completions代理。"""
        connection = self.response([
            b'data: {"choices":[{"delta":{"content":"OK"},"finish_reason":"stop"}]}\n',
            b'',
        ])
        with patch('relay_client.http.client.HTTPConnection', return_value=connection):
            result = list(self.client.stream_chat([{'role': 'user', 'content': 'ping'}]))
        self.assertEqual(result, [{'type': 'content', 'text': 'OK'}, {'type': 'done'}])

    def test_responses_completion_without_trailing_newline_is_processed(self):
        """读取没有换行符的最后一个SSE事件，Responses正常以完成事件结束。"""
        client = relay_client.RelayClient(
            'https://relay.example.test/v1', 'offline-test', relay_client.PROTOCOL_RESPONSES)
        connection = self.response([
            b'data: {"type":"response.completed","response":{"status":"completed"}}', b'',
        ])
        with patch('relay_client.http.client.HTTPSConnection', return_value=connection):
            self.assertEqual(list(client.stream_chat([{'role': 'user', 'content': 'ping'}])),
                             [{'type': 'done'}])

    def test_html_response_is_reported_as_endpoint_misconfiguration(self):
        """HTTP 200网页不可误报为流式连接成功，错误提示URL或登录状态检查。"""
        connection = self.response([b''])
        connection.getresponse.return_value.getheader.return_value = 'text/html; charset=utf-8'
        with patch('relay_client.http.client.HTTPConnection', return_value=connection):
            with self.assertRaisesRegex(RuntimeError, 'HTML网页'):
                list(self.client.stream_chat([{'role': 'user', 'content': 'ping'}]))

    def test_short_sse_event_arrives_before_next_line(self):
        """首个短事件立即显示；中文、CRLF及完成标记均可解析。"""
        connection = self.response(['data: {"choices":[{"delta":{"content":"中文"}}]}\r\n'.encode(), b'data: [DONE]\n'])
        with patch('relay_client.http.client.HTTPConnection', return_value=connection):
            stream = self.client.stream_chat([{'role': 'user', 'content': 'test'}])
            self.assertEqual(next(stream), {'type': 'content', 'text': '中文'})
            self.assertEqual(connection.getresponse.return_value.readline.call_count, 1)
            self.assertEqual(list(stream), [{'type': 'done'}])
        connection.close.assert_called_once()

    def test_incomplete_stream_and_http_failure_are_errors(self):
        """断流和HTTP失败必须报告错误，不能产生成功完成事件。"""
        connection = self.response([b''])
        with patch('relay_client.http.client.HTTPConnection', return_value=connection):
            with self.assertRaisesRegex(RuntimeError, '提前结束'):
                list(self.client.stream_chat([]))
        connection.getresponse.return_value.status = 503
        connection.getresponse.return_value.read = Mock(return_value=b'unavailable')
        with patch('relay_client.http.client.HTTPConnection', return_value=connection):
            with self.assertRaisesRegex(RuntimeError, '503'):
                list(self.client.stream_chat([]))

    def test_invalid_endpoint_is_rejected(self):
        """错误协议、内嵌凭据及查询均不能构造客户端。"""
        for url in ('file://public.example/key', 'https://user:pass@example.test', 'https://example.test?q=1'):
            with patch.dict(os.environ, {'EQ_RELAY_BASE_URL': url}), self.assertRaises(relay_client.RelayConfigError):
                relay_client.RelayClient()

    def test_tool_loop_retains_context_and_rejects_bad_arguments(self):
        """模型收到工具结果后继续，坏参数不执行工具，完整历史可持久化。"""
        first = [{'type': 'tool_start', 'index': 0, 'id': 'call-1', 'name': 'read_file'},
                 {'type': 'tool_args', 'index': 0, 'args': '{"path":"x"}'},
                 {'type': 'tool_end', 'index': 0}, {'type': 'done'}]
        second = [{'type': 'content', 'text': '已检查'}, {'type': 'done'}]
        messages = [{'role': 'user', 'content': '检查'}]
        tool = Mock(return_value={'success': True, 'content': 'result'})
        with patch.object(self.client, 'stream_chat', side_effect=[iter(first), iter(second)]):
            self.client.run_agent_loop(messages, tool_registry={'read_file': tool})
        tool.assert_called_once_with(path='x')
        self.assertEqual([m['role'] for m in messages], ['user', 'assistant', 'tool', 'assistant'])
        self.assertEqual(messages[-2]['tool_call_id'], 'call-1')
        first[1]['args'] = 'not-json'
        tool.reset_mock()
        with patch.object(self.client, 'stream_chat', side_effect=[iter(first), iter(second)]):
            self.client.run_agent_loop([], tool_registry={'read_file': tool})
        tool.assert_not_called()

    def test_stop_does_not_execute_queued_tool(self):
        """停止后即使收到完整工具事件也不能执行它。"""
        stopped = threading.Event()
        def events(*args, **kwargs):
            """模拟工具参数接收过程中按下停止按钮。"""
            yield {'type': 'tool_start', 'index': 0, 'id': 'call-1', 'name': 'write_file'}
            stopped.set()
            yield {'type': 'tool_end', 'index': 0}
        tool = Mock()
        with patch.object(self.client, 'stream_chat', side_effect=events):
            self.client.run_agent_loop([], tool_registry={'write_file': tool}, stop_flag=stopped)
        tool.assert_not_called()


class ImageInputTests(unittest.TestCase):
    """图片校验、位图转PNG与剪贴板取用顺序；只用内存数据和剪贴板替身，不读取真实剪贴板。"""

    def test_detects_supported_types_by_header(self):
        """按文件头识别PNG/JPEG/GIF/WEBP，空数据与非图片明确报错。"""
        cases = {_tiny_png(): 'image/png', b'\xff\xd8\xff\xe0' + b'0' * 8: 'image/jpeg',
                 b'GIF89a' + b'0' * 8: 'image/gif', b'RIFF0000WEBPVP8 ': 'image/webp'}
        for data, mime in cases.items():
            self.assertEqual(image_input.detect_image_mime(data), mime)
            self.assertEqual(image_input.prepare_image(data, 'x')['mime'], mime)
        for bad in (b'', b'hello world', b'%PDF-1.7'):
            with self.assertRaises(image_input.ImageInputError):
                image_input.prepare_image(bad, 'bad.bin')

    def test_32bit_bottom_up_dib_ignores_unused_alpha_byte(self):
        """BI_RGB 32位的第4字节按约定未使用（常为0），输出不透明RGB，行序由自下而上翻正。"""
        bottom = b'\x00\x00\xff\x00' + b'\x00\xff\x00\x00'   # 红、绿（B,G,R,X）
        top = b'\xff\x00\x00\x00' + b'\xff\xff\xff\x00'      # 蓝、白
        width, height, color, rows = _png_rows(image_input.dib_to_png(_dib(2, 2, 32, [bottom, top])))
        self.assertEqual((width, height, color), (2, 2, 2))
        self.assertEqual(rows, [b'\x00\x00\xff\xff\xff\xff', b'\xff\x00\x00\x00\xff\x00'])

    def test_24bit_top_down_dib_with_row_padding(self):
        """24位行按4字节对齐补齐；负高度表示自上而下存储。"""
        _, height, color, rows = _png_rows(image_input.dib_to_png(
            _dib(3, -2, 24, [b'\x00\x00\xff' * 3, b'\xff\x00\x00' * 3])))
        self.assertEqual((height, color), (2, 2))
        self.assertEqual(rows, [b'\xff\x00\x00' * 3, b'\x00\x00\xff' * 3])

    def test_v5_bitfields_alpha_is_preserved(self):
        """V5头声明alpha掩码、alpha既非全0也非全255时输出RGBA。"""
        dib = _dib(1, 2, 32, [b'\x00\x00\xff\x80', b'\x00\xff\x00\xff'], compression=3, header_size=124,
                   masks=(0x00FF0000, 0x0000FF00, 0x000000FF), alpha_mask=0xFF000000)
        _, _, color, rows = _png_rows(image_input.dib_to_png(dib))
        self.assertEqual(color, 6)
        self.assertEqual(rows, [b'\x00\xff\x00\xff', b'\xff\x00\x00\x80'])

    def test_bitfields_after_info_header_and_rejections(self):
        """INFOHEADER后的位域掩码被跳过；非标准掩码、8位、RLE与截断数据明确报错。"""
        masks = (0x00FF0000, 0x0000FF00, 0x000000FF)
        dib = _dib(1, 1, 32, [b'\x10\x20\x30\x00'], compression=3, masks=masks)
        self.assertEqual(_png_rows(image_input.dib_to_png(dib))[3], [b'\x30\x20\x10'])
        for data in (_dib(1, 1, 32, [b'\x00' * 4], compression=3, masks=(0xFF, 0xFF00, 0xFF0000)),
                     _dib(1, 1, 8, [b'\x00']), _dib(1, 1, 24, [b'\x00' * 3], compression=1),
                     _dib(4, 4, 24, [b'\x00' * 12]), b'\x28\x00'):
            with self.assertRaises(image_input.ImageInputError):
                image_input.dib_to_png(data)

    def test_bmp_file_converted_and_file_limits(self):
        """BMP文件转为PNG并改名；超过单张上限、空文件与不存在的文件均明确报错。"""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        dib = _dib(1, 1, 24, [b'\x00\x00\xff'])
        path = Path(folder.name) / '截图.bmp'
        path.write_bytes(b'BM' + struct.pack('<IHHI', 14 + len(dib), 0, 0, 54) + dib)
        item = image_input.load_image_file(path)
        self.assertEqual((item['name'], item['mime']), ('截图.png', 'image/png'))
        self.assertEqual(_png_rows(item['data'])[3], [b'\xff\x00\x00'])
        big = Path(folder.name) / 'big.png'
        big.write_bytes(_tiny_png() + b'\x00' * 64)
        with patch.object(image_input, 'MAX_IMAGE_BYTES', 32):
            with self.assertRaisesRegex(image_input.ImageInputError, '超过单张上限'):
                image_input.load_image_file(big)
        empty = Path(folder.name) / 'empty.png'
        empty.write_bytes(b'')
        for bad in (empty, Path(folder.name) / 'missing.png'):
            with self.assertRaises(image_input.ImageInputError):
                image_input.load_image_file(bad)

    def test_clipboard_text_first_and_image_sources(self):
        """Ctrl+V文字优先且不读取文字内容；强制取图时用位图；PNG格式优先于位图；文件列表单独返回。"""
        dib = _dib(1, 1, 24, [b'\x00\x00\xff'])
        png = _tiny_png()
        text_and_dib = FakeClipboard({13: b'', 8: dib})
        self.assertEqual(image_input.read_clipboard(clipboard=text_and_dib), {'kind': 'text'})
        self.assertEqual((text_and_dib.reads, text_and_dib.closed), ([], 1))
        forced = image_input.read_clipboard(prefer_image=True, clipboard=FakeClipboard({13: b'', 8: dib}))
        self.assertEqual(_png_rows(forced['data'])[3], [b'\xff\x00\x00'])
        both = image_input.read_clipboard(clipboard=FakeClipboard({FakeClipboard.PNG: png + b'\x00' * 32, 8: dib}))
        self.assertEqual(both, {'kind': 'image', 'data': png, 'mime': 'image/png'})
        files = image_input.read_clipboard(clipboard=FakeClipboard({}, files=['<public-path>']))
        self.assertEqual(files, {'kind': 'files', 'paths': ['<public-path>']})
        self.assertEqual(image_input.read_clipboard(clipboard=FakeClipboard({})), {'kind': 'none'})
        self.assertEqual(image_input.read_clipboard(prefer_image=True, clipboard=FakeClipboard({13: b''})),
                         {'kind': 'text'})

    def test_clipboard_lock_and_bad_bitmap_errors_close_clipboard(self):
        """剪贴板被占用时报错且不需关闭；位图损坏时先关闭剪贴板再报错。"""
        locked = FakeClipboard({8: b''}, lock=True)
        with self.assertRaisesRegex(image_input.ClipboardBusyError, '占用'):
            image_input.read_clipboard(clipboard=locked)
        self.assertEqual(locked.closed, 0)
        broken = FakeClipboard({8: b'\x28\x00\x00\x00' + b'\x00' * 8})
        with self.assertRaises(image_input.ImageInputError):
            image_input.read_clipboard(clipboard=broken)
        self.assertEqual(broken.closed, 1)

    @unittest.skipUnless(sys.platform == 'win32', 'Win32剪贴板函数签名仅在Windows检查')
    def test_win32_clipboard_signatures_load_without_reading(self):
        """只加载user32/kernel32/shell32函数签名并查询PNG格式编号，不打开、不读取真实剪贴板。"""
        self.assertGreater(image_input._WinClipboard().png_format(), 0)


class RelayModelTests(unittest.TestCase):
    """离线验证 /models：路径规则、响应形态、错误提示与Key脱敏，不访问外部服务。"""

    def connection(self, status=200, body=b'{}', content_type='application/json'):
        """构造一次性HTTP连接替身，返回指定状态、正文和Content-Type。"""
        response = Mock(status=status)
        response.read = Mock(return_value=body)
        response.getheader = Mock(return_value=content_type)
        connection = Mock()
        connection.getresponse.return_value = response
        return connection

    def test_paths_headers_timeout_and_dedupe(self):
        """根地址补/v1，已有版本路径原样追加/models；带Bearer、超时15秒，结果去重保序。"""
        body = json.dumps({'object': 'list', 'data': [{'id': 'b'}, {'id': 'a'}, {'id': 'b'}, {'object': 'model'}]}).encode()
        for base, path in (('https://relay.example.test', '/v1/models'),
                           ('https://relay.example.test/v1', '/v1/models'),
                           ('https://relay.example.test/api/v1/', '/api/v1/models')):
            connection = self.connection(body=body)
            client = relay_client.RelayClient(base, 'offline-key', relay_client.PROTOCOL_RESPONSES)
            with patch('relay_client.http.client.HTTPSConnection', return_value=connection) as factory:
                self.assertEqual(client.list_models(), ['b', 'a'])
            self.assertEqual(connection.request.call_args.args[:2], ('GET', path))
            self.assertEqual(connection.request.call_args.kwargs['headers']['Authorization'], 'Bearer offline-key')
            self.assertEqual(factory.call_args.kwargs['timeout'], 15.0)
            connection.close.assert_called_once()

    def test_alternate_response_shapes(self):
        """兼容 {models:[...]} 与纯数组，忽略无ID条目；缺少模型数组时报错。"""
        cases = [({'models': [{'name': 'x'}, 'y', {'model': 'z'}]}, ['x', 'y', 'z']),
                 (['p', 'p', ' q '], ['p', 'q']), ({'data': []}, [])]
        for payload, expected in cases:
            self.assertEqual(relay_client._parse_model_ids(payload), expected)
        with self.assertRaisesRegex(RuntimeError, '无法识别'):
            relay_client._parse_model_ids({'object': 'list'})

    def test_errors_are_readable_and_never_show_key(self):
        """401/404/500/HTML/坏JSON/超时/拒绝连接都给出可读原因，且错误文字不含Key。"""
        client = relay_client.RelayClient('http://127.0.0.1:1/v1', 'secret-key-123', relay_client.PROTOCOL_CHAT_COMPLETIONS)
        cases = [(dict(status=401, body=b'{"error":"bad"}'), '401.*API Key'),
                 (dict(status=404, body=b'not found'), '404.*手工输入'),
                 (dict(status=500, body=b'upstream rejected secret-key-123'), 'HTTP 500'),
                 (dict(body=b'<html></html>', content_type='text/html; charset=utf-8'), 'HTML'),
                 (dict(body=b'{bad json'), '有效JSON')]
        for kwargs, pattern in cases:
            with patch('relay_client.http.client.HTTPConnection', return_value=self.connection(**kwargs)):
                with self.assertRaisesRegex(RuntimeError, pattern) as caught:
                    client.list_models()
            self.assertNotIn('secret-key-123', str(caught.exception))
        for error, pattern in ((TimeoutError('timed out'), '超时'), (ConnectionRefusedError('refused'), '无法连接')):
            connection = self.connection()
            connection.request.side_effect = error
            with patch('relay_client.http.client.HTTPConnection', return_value=connection):
                with self.assertRaisesRegex(RuntimeError, pattern):
                    client.list_models()
            connection.close.assert_called_once()


class RelayPayloadTests(unittest.TestCase):
    """离线核对图片片段与思考强度在两种协议下的请求体，不访问外部服务。"""

    IMAGE = 'data:image/png;base64,AAAA'

    def stream(self, client, messages, **kwargs):
        """执行一次离线流式请求，返回 (事件列表, 请求体字典)。"""
        final = (b'data: [DONE]\n' if client._protocol == relay_client.PROTOCOL_CHAT_COMPLETIONS
                 else b'data: {"type":"response.completed"}\n')
        response = Mock(status=200)
        response.readline = Mock(side_effect=[final])
        response.getheader = Mock(return_value='text/event-stream')
        connection = Mock()
        connection.getresponse.return_value = response
        with patch('relay_client.http.client.HTTPSConnection', return_value=connection):
            events = list(client.stream_chat(messages, model='vision-model', **kwargs))
        return events, json.loads(connection.request.call_args.kwargs['body'])

    def user_with_images(self, count):
        """构造一条文字加 count 张图片的Chat格式用户消息。"""
        return {'role': 'user', 'content': [{'type': 'text', 'text': '看图'}]
                + [{'type': 'image_url', 'image_url': {'url': self.IMAGE}} for _ in range(count)]}

    def test_chat_completions_keeps_image_parts_and_effort(self):
        """Chat协议原样发送图片片段，强度写入reasoning_effort；默认不发送任何思考参数。"""
        client = relay_client.RelayClient('https://relay.example.test/v1', 'offline-test', relay_client.PROTOCOL_CHAT_COMPLETIONS)
        events, payload = self.stream(client, [self.user_with_images(2)], reasoning_effort='high')
        self.assertEqual(events, [{'type': 'done'}])
        self.assertEqual(len(payload['messages'][0]['content']), 3)
        self.assertEqual(payload['messages'][0]['content'][2], {'type': 'image_url', 'image_url': {'url': self.IMAGE}})
        self.assertEqual(payload['reasoning_effort'], 'high')
        self.assertNotIn('reasoning', payload)
        _, default = self.stream(client, [{'role': 'user', 'content': 'hi'}])
        self.assertNotIn('reasoning_effort', default)
        self.assertNotIn('reasoning', default)

    def test_responses_converts_images_tool_history_and_effort(self):
        """Responses协议转为input_text/input_image（补detail），工具历史顺序不变，强度写入reasoning.effort。"""
        client = relay_client.RelayClient('https://relay.example.test', 'offline-test', relay_client.PROTOCOL_RESPONSES)
        messages = [
            {'role': 'system', 'content': 'rules'},
            self.user_with_images(1),
            {'role': 'assistant', 'content': None, 'tool_calls': [{
                'id': 'c1', 'type': 'function', 'function': {'name': 'read_file', 'arguments': '{}'}}]},
            {'role': 'tool', 'tool_call_id': 'c1', 'content': '{"success":true}'},
            {'role': 'user', 'content': [{'type': 'image_url', 'image_url': {'url': self.IMAGE, 'detail': 'low'}}]},
        ]
        _, payload = self.stream(client, messages, reasoning_effort='low')
        items = payload['input']
        self.assertEqual(payload['instructions'], 'rules')
        self.assertEqual(items[0]['content'], [{'type': 'input_text', 'text': '看图'},
                                               {'type': 'input_image', 'image_url': self.IMAGE, 'detail': 'auto'}])
        self.assertEqual([item.get('type') for item in items[1:3]], ['function_call', 'function_call_output'])
        self.assertEqual(items[3]['content'], [{'type': 'input_image', 'image_url': self.IMAGE, 'detail': 'low'}])
        self.assertEqual(payload['reasoning'], {'effort': 'low'})
        self.assertNotIn('reasoning_effort', payload)

    def test_unknown_effort_and_content_part_fail_before_request(self):
        """未知强度与未知内容片段在建立连接前报错，不发出请求。"""
        client = relay_client.RelayClient('https://relay.example.test/v1', 'offline-test', relay_client.PROTOCOL_RESPONSES)
        with patch('relay_client.http.client.HTTPSConnection') as factory:
            with self.assertRaisesRegex(relay_client.RelayConfigError, '思考强度'):
                list(client.stream_chat([{'role': 'user', 'content': 'x'}], reasoning_effort='max'))
            with self.assertRaisesRegex(ValueError, '内容片段'):
                list(client.stream_chat([{'role': 'user', 'content': [{'type': 'audio'}]}]))
        factory.assert_not_called()

    def test_agent_loop_forwards_effort_every_round(self):
        """工具循环每一轮请求都使用同一思考强度。"""
        client = relay_client.RelayClient('https://relay.example.test/v1', 'offline-test', relay_client.PROTOCOL_CHAT_COMPLETIONS)
        first = [{'type': 'tool_start', 'index': 0, 'id': 'c1', 'name': 'read_file'},
                 {'type': 'tool_args', 'index': 0, 'args': '{}'}, {'type': 'tool_end', 'index': 0}, {'type': 'done'}]
        second = [{'type': 'content', 'text': 'ok'}, {'type': 'done'}]
        with patch.object(client, 'stream_chat', side_effect=[iter(first), iter(second)]) as stream:
            client.run_agent_loop([], tool_registry={'read_file': Mock(return_value={'success': True})},
                                  reasoning_effort='medium')
        self.assertEqual([call.kwargs['reasoning_effort'] for call in stream.call_args_list], ['medium', 'medium'])


class SessionImageTests(unittest.TestCase):
    """图片附件只存引用：落盘位置、请求展开、缺失/篡改/越界引用提示与删除清理。"""

    def setUp(self):
        """为每个测试分配独立状态目录，不访问真实会话。"""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(session_store, 'state_dir', lambda: self.folder / 'state'))
        self.stack.enter_context(patch.object(session_store, 'home', lambda: self.folder / 'app'))
        self.store = session_store.SessionStore()
        self.png = _tiny_png()

    def test_reference_saved_without_inline_data_and_expanded_for_request(self):
        """附件按内容命名只存一份；JSONL无base64；重载后请求展开为data URL，内部字段不外发。"""
        session = self.store.new_session()
        ref = session.store_image(self.png, '截图.png', 'image/png')
        self.assertEqual(session.store_image(self.png, '同图.png', 'image/png')['file'], ref['file'])
        session.append_message('user', '看图', images=[ref], request={'model': 'm', 'thinking': False})
        stored = self.folder / 'state/sessions/attachments' / session.session_id / ref['file']
        self.assertEqual(stored.read_bytes(), self.png)
        self.assertEqual(len(list(stored.parent.iterdir())), 1)
        encoded = base64.b64encode(self.png).decode()
        text = session.path.read_text(encoding='utf-8')
        self.assertNotIn(encoded, text)
        self.assertIn(ref['file'], text)
        missing = []
        message = self.store.load_session(session.session_id).to_openai_messages(missing)[0]
        self.assertEqual(missing, [])
        self.assertEqual(set(message), {'role', 'content'})
        self.assertEqual(message['content'][0], {'type': 'text', 'text': '看图'})
        self.assertEqual(message['content'][1]['image_url']['url'], 'data:image/png;base64,' + encoded)

    def test_missing_tampered_and_escaping_references_become_placeholders(self):
        """缺失、内容被替换和越界引用都改为文字占位，并逐个报告给调用方。"""
        session = self.store.new_session()
        good = session.store_image(self.png, 'a.png', 'image/png')
        other = session.store_image(_tiny_png((0, 255, 0)), 'b.png', 'image/png')
        escape = {'file': '../../../evil.png', 'name': 'evil.png', 'mime': 'image/png'}
        session.append_message('user', '', images=[good, other, escape])
        session.image_path(good).unlink()
        session.image_path(other).write_bytes(self.png)
        missing = []
        parts = session.to_openai_messages(missing)[0]['content']
        self.assertEqual([part['type'] for part in parts], ['text', 'text', 'text'])
        self.assertTrue(all('图片缺失' in part['text'] for part in parts))
        self.assertEqual([ref['name'] for ref in missing], ['a.png', 'b.png', 'evil.png'])
        self.assertIsNone(session.image_path(escape))

    def test_delete_session_removes_attachments_and_image_only_title(self):
        """纯图片消息用"[图片] 文件名"作标题；删除会话同时删除附件目录；不支持的类型拒绝保存。"""
        session = self.store.new_session()
        ref = session.store_image(self.png, '现场截图.png', 'image/png')
        session.append_message('user', '', images=[ref])
        self.assertEqual(session.auto_title(), '[图片] 现场截图.png')
        self.assertTrue(session.attachments_dir.is_dir())
        self.assertTrue(self.store.delete_session(session.session_id))
        self.assertFalse(session.attachments_dir.exists())
        self.assertEqual(self.store.list_sessions(), [])
        with self.assertRaises(ValueError):
            session.store_image(b'BM', 'x.bmp', 'image/bmp')


def _close_workspace_fixture(case):
    """在主线程关闭测试解释器并回收Mock调用记录和控件形成的引用环。"""
    import gc
    try:
        case.root.destroy()
    finally:
        case.page = None
        case.root = None
        gc.collect()


class WorkspaceGuiTests(unittest.TestCase):
    """真实Tk加离线客户端，验证线程返回、页面操作与重启历史。"""

    def setUp(self):
        """用独立会话目录创建窗口，销毁时关闭后台请求。"""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        folder = Path(self.temp.name)
        self.stack.enter_context(patch.object(session_store, 'state_dir', lambda: folder / 'state'))
        self.stack.enter_context(patch.object(session_store, 'home', lambda: folder / 'app'))
        self.stack.enter_context(patch.dict(os.environ, {'EQ_RELAY_BASE_URL': '', 'EQ_RELAY_API_KEY': ''}))
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.update_idletasks()
        self.addCleanup(_close_workspace_fixture, self)
        from ai_workspace_page import AiWorkspacePage
        self.page = AiWorkspacePage(self.root)
        self.errors = []
        errors = self.errors
        self.root.report_callback_exception = lambda *args: errors.append(args)

    def test_input_return_sends_and_shift_return_inserts_newline(self):
        """真实键盘事件验证回车发送、兼容组合键与换行时的草稿保留。"""
        self.page.pack(fill='both', expand=True)
        self.root.deiconify()
        self.root.update()
        editor = self.page._input_text
        editor.focus_force()
        self.root.update()
        with patch.object(self.page, '_on_send') as send:
            for sequence in ('<Return>', '<Control-Return>'):
                with self.subTest(sequence=sequence):
                    editor.delete('1.0', 'end')
                    editor.insert('1.0', '待发送内容')
                    send.reset_mock()
                    editor.event_generate(sequence)
                    self.root.update()
                    send.assert_called_once_with()
                    self.assertEqual(editor.get('1.0', 'end-1c'), '待发送内容')
            editor.delete('1.0', 'end')
            editor.insert('1.0', '第一行')
            send.reset_mock()
            editor.event_generate('<Shift-Return>')
            self.root.update()
            send.assert_not_called()
            self.assertEqual(editor.get('1.0', 'end-1c'), '第一行\n')
        self.assertEqual(self.errors, [])

    def test_task_association_persists_and_failed_save_restores(self):
        """任务关联可持久化，保存失败恢复原关联。"""
        page = self.page
        page._session = page._store.new_session()
        with patch('ai_workspace_page.simpledialog.askstring', return_value='TASK-EXAMPLE'), \
             patch.dict('ai_workspace_page.TOOL_REGISTRY', {'read_task_record': lambda **kwargs: {'success': True}}):
            page._associate_task()
        self.assertEqual(page._store.load_session(page._session.session_id).task_id, 'TASK-EXAMPLE')
        with patch('ai_workspace_page.simpledialog.askstring', return_value='TASK-OTHER'), \
             patch.dict('ai_workspace_page.TOOL_REGISTRY', {'read_task_record': lambda **kwargs: {'success': True}}), \
             patch.object(page._session, 'save', side_effect=OSError('disk unavailable')):
            page._associate_task()
        self.assertEqual(page._session.task_id, 'TASK-EXAMPLE')
        self.assertIn('关联任务保存失败', page._chat_text.get('1.0', 'end'))
        self.assertEqual(self.errors, [])

    def test_task_context_includes_constraints_and_refuses_missing_or_oversized(self):
        """请求包含关键约束，损坏或过长时不截断继续。"""
        from ai_workspace_page import _build_system_prompt
        record = {'success': True, 'task_id': 'TASK-TEST', 'target': '先做A再做B',
                  'constraints': ['禁止跳过A'], 'validation_conditions': [{'名称': '回归'}]}
        with patch.dict('ai_workspace_page.TOOL_REGISTRY', {'read_task_record': lambda **kwargs: record}), \
             patch('ai_workspace_page.get_repo_map', side_effect=ValueError('no map')):
            text = _build_system_prompt('TASK-TEST')
            self.assertIn('禁止跳过A', text)
            self.assertIn('先做A再做B', text)
            record['constraints'] = ['x' * 12001]
            with self.assertRaisesRegex(ValueError, '不能静默截断'):
                _build_system_prompt('TASK-TEST')
            record['success'] = False
            with self.assertRaisesRegex(ValueError, '不可读取'):
                _build_system_prompt('TASK-TEST')

    def test_restore_backup_gui_requires_confirmation(self):
        """界面预览后必须确认才执行恢复。"""
        page = self.page
        info = {'path': 'notes/example.txt', 'task_id': 'TASK-TEST', 'diff': '-new\n+old\n',
                'diff_truncated': False}
        with patch('ai_workspace_page.simpledialog.askstring', return_value='a' * 32), \
             patch('ai_workspace_page.preview_backup', return_value=info), \
             patch('ai_workspace_page.restore_backup', return_value='notes/example.txt') as restore, \
             patch('ai_workspace_page.messagebox.askyesno', return_value=False):
            page._restore_backup()
            restore.assert_not_called()
        with patch('ai_workspace_page.simpledialog.askstring', return_value='a' * 32), \
             patch('ai_workspace_page.preview_backup', return_value=info), \
             patch('ai_workspace_page.restore_backup', return_value='notes/example.txt') as restore, \
             patch('ai_workspace_page.messagebox.askyesno', return_value=True):
            page._restore_backup()
            restore.assert_called_once()
        self.assertIn('已恢复备份', page._chat_text.get('1.0', 'end'))
        self.assertEqual(self.errors, [])

    def test_write_result_displays_backup_id(self):
        """写入后的备份编号在界面可见，避免恢复功能无法使用。"""
        self.page._append_tool_result({'name': 'write_file', 'result': {
            'success': True, 'path': 'notes/example.txt', 'backed_up': True, 'backup_id': 'a' * 32}})
        text = self.page._chat_text.get('1.0', 'end')
        self.assertIn('notes/example.txt', text)
        self.assertIn('a' * 32, text)

    def test_history_expansion_failure_keeps_saved_message_and_allows_continue(self):
        """请求准备失败不会卡住执行状态，已保存消息可以继续。"""
        page = self.page
        page._session = page._store.new_session()
        page._client = Mock()
        page._input_text.insert('1.0', '检查工程')
        with patch('ai_workspace_page._build_system_prompt', return_value='offline'), \
             patch.object(page._session, 'to_openai_messages', side_effect=OSError('synthetic failure')):
            page._on_send()
        self.assertFalse(page._streaming)
        self.assertEqual(str(page._continue_btn['state']), 'normal')
        self.assertEqual(page._store.load_session(page._session.session_id).messages[-1]['content'], '检查工程')
        page._client.run_agent_loop.assert_not_called()
        self.assertIn('请求准备失败', page._chat_text.get('1.0', 'end'))

    def test_task_plan_survives_restart_and_rejects_wrong_task(self):
        """任务路线保存在本地会话并跨重启恢复；切换任务后须重新确认绑定。"""
        from ai_workspace_page import _build_system_prompt
        page = self.page
        page._session = page._store.new_session()
        dialog = page._edit_task_plan()
        editor = next(child for child in dialog.winfo_children() if isinstance(child, tk.Text))
        editor.insert('1.0', '先完成 A、B，再进行 C；禁止跳过验证。')
        next(child for child in dialog.winfo_children() if child.winfo_class() == 'TButton').invoke()
        restored = page._store.load_session(page._session.session_id)
        self.assertIn('禁止跳过验证', restored.task_plan)
        with patch('ai_workspace_page.get_repo_map', side_effect=ValueError('no map')):
            self.assertIn(restored.task_plan, _build_system_prompt('', restored.task_plan))
        page._session = restored
        page._session.task_id = 'TASK-OTHER'
        page._client = Mock()
        page._input_text.insert('1.0', '继续')
        page._on_send()
        self.assertIn('属于原关联任务', page._chat_text.get('1.0', 'end'))
        self.assertFalse(page._streaming)

    def test_restored_task_plan_is_sent_to_model(self):
        """重载会话后向客户端请求携带原任务路线，历史和路线仍存本地。"""
        page = self.page
        session = page._store.new_session()
        session.task_plan = '先执行 A，再执行 B；完成验证后才进入 C。'
        session.plan_task_id = ''
        session.save()
        page._session = page._store.load_session(session.session_id)
        page._client = Mock()
        page._client.run_agent_loop.side_effect = lambda **kwargs: kwargs['messages'].append(
            {'role': 'assistant', 'content': '已记录路线'})
        page._input_text.insert('1.0', '继续当前任务')
        with patch('ai_workspace_page.get_repo_map', side_effect=ValueError('no map')):
            page._on_send()
            deadline = time.monotonic() + 10
            while page._streaming and time.monotonic() < deadline:
                self.root.update()
                time.sleep(.01)
        self.assertFalse(page._streaming)
        sent = page._client.run_agent_loop.call_args.kwargs['messages']
        self.assertIn('先执行 A，再执行 B', sent[0]['content'])

    def test_send_tool_history_rename_and_restart(self):
        """离线回复包含工具调用；发送期间不能换会话，历史重放接受空文本。"""
        page = self.page
        release = threading.Event()
        def run(messages, on_event, **kwargs):
            """模拟中转站先执行只读工具，再返回回复。"""
            release.wait(3)
            messages.extend([{'role': 'assistant', 'content': None, 'tool_calls': [{'id': 'one', 'function': {'name': 'read_file', 'arguments': '{}'}}]},
                             {'role': 'tool', 'tool_call_id': 'one', 'content': '{"success":true}'},
                             {'role': 'assistant', 'content': '检查完成'}])
            on_event({'type': 'content', 'text': '检查完成'})
        page._client = Mock(run_agent_loop=run)
        page._input_text.insert('1.0', '检查工程')
        with patch('ai_workspace_page._build_system_prompt', return_value='offline'):
            page._on_send()
        original = page._session
        with patch('ai_workspace_page.simpledialog.askstring') as ask:
            page._new_session()
            ask.assert_not_called()
        self.assertIs(page._session, original)
        release.set()
        deadline = time.monotonic() + 5
        while page._streaming and time.monotonic() < deadline:
            self.root.update()
            time.sleep(.01)
        self.assertFalse(page._streaming)
        loaded = page._store.load_session(original.session_id)
        self.assertEqual([m['role'] for m in loaded.messages], ['user', 'assistant', 'tool', 'assistant'])
        self.assertEqual(loaded.messages[0]['content'], '检查工程')
        page._session = loaded
        page._clear_chat()
        page._replay_history()
        self.assertIn('read_file', page._chat_text.get('1.0', 'end'))
        self.assertEqual(self.errors, [])

    def _select_project(self, project_id):
        """通过真实下拉框事件处理切换项目，测试不绕过界面筛选逻辑。"""
        index = [item[0] for item in self.page._project_choices].index(project_id)
        self.page._project_combo.current(index)
        self.page._on_project_select()

    def test_project_create_new_session_move_restart_and_delete(self):
        """项目创建到空会话、移动、重启、删除的界面闭环，不调用真实模型。"""
        page = self.page
        with patch('ai_workspace_page.simpledialog.askstring', return_value='EXAMPLE_MODEL_A'):
            page._new_project()
        project_id = page._project_id
        with patch('ai_workspace_page.simpledialog.askstring', return_value='TASK-TEST'):
            page._new_session()
        session = page._session
        self.assertTrue(session.path.is_file())
        self.assertEqual(session.project_id, project_id)
        self.assertEqual(page._session_listbox.size(), 1)
        ref = session.store_image(_tiny_png(), 'image.png', 'image/png')
        session.append_message('user', '项目对话', images=[ref])
        page._refresh_session_list()
        page._move_session('')
        self.assertEqual(page._project_id, '')
        self.assertEqual(page._session.project_id, '')
        self.assertEqual(page._store.load_session(session.session_id).messages, session.messages)
        page.destroy()
        from ai_workspace_page import AiWorkspacePage
        self.page = page = AiWorkspacePage(self.root)
        self._select_project(project_id)
        self.assertIsNone(page._session)
        self.assertEqual(page._session_listbox.size(), 0)
        self._select_project('')
        page._session_listbox.selection_set(0)
        page._on_session_select()
        self.assertIn('项目对话', page._chat_text.get('1.0', 'end'))
        with patch('ai_workspace_page.messagebox.askyesno', return_value=False):
            page._delete_session_btn.invoke()
        self.assertTrue(session.path.exists())
        with patch('ai_workspace_page.messagebox.askyesno', return_value=True):
            page._delete_session_btn.invoke()
        self.assertFalse(session.path.exists())
        self.assertFalse(session.attachments_dir.exists())
        self.assertIsNone(page._session)
        self.assertEqual(page._session_listbox.size(), 0)
        self.assertNotIn('项目对话', page._chat_text.get('1.0', 'end'))
        page._refresh_session_list()
        self.assertEqual(page._session_items, [])
        self._select_project(project_id)
        with patch('ai_workspace_page.messagebox.askyesno', return_value=True):
            page._delete_project()
        self.assertEqual(page._store.list_projects(), [])
        self.assertEqual(self.errors, [])

    def test_delete_failure_preserves_active_history_and_input(self):
        """删除失败明确报错，活动上下文、列表和草稿保持，防止误认为已删除。"""
        page = self.page
        session = page._store.new_session()
        session.append_message('user', '仍然存在')
        page._session = session
        page._refresh_session_list()
        page._input_text.insert('1.0', '未发送')
        with patch('ai_workspace_page.messagebox.askyesno', return_value=True), \
                patch.object(page._store, 'delete_session', side_effect=OSError('locked')), \
                patch('ai_workspace_page.messagebox.showerror') as error:
            page._delete_session()
        error.assert_called_once()
        self.assertIs(page._session, session)
        self.assertTrue(session.path.is_file())
        self.assertEqual(page._session_listbox.size(), 1)
        self.assertIn('未发送', page._input_text.get('1.0', 'end'))

    def test_streaming_blocks_project_and_session_management(self):
        """回复期间新建、删除、重命名、移动和筛选均不改变会话或项目。"""
        page = self.page
        project = page._store.create_project('A')
        session = page._store.new_session(project_id=project['id'])
        session.append_message('user', '进行中')
        page._session = session
        page._project_id = project['id']
        page._refresh_session_list()
        page._streaming = True
        with patch('ai_workspace_page.messagebox.askyesno') as confirm, \
                patch('ai_workspace_page.simpledialog.askstring') as ask:
            page._new_project()
            page._rename_project()
            page._delete_project()
            page._new_session()
            page._on_session_rename()
            page._delete_session()
            page._move_session('')
            self._select_project('')
        confirm.assert_not_called()
        ask.assert_not_called()
        self.assertEqual(page._project_id, project['id'])
        self.assertEqual(page._project_combo.get(), 'A')
        self.assertTrue(session.path.exists())
        self.assertEqual(page._store.load_session(session.session_id).project_id, project['id'])
        page._streaming = False

    def test_project_switch_draft_cancel_and_confirm(self):
        """带草稿切项目需确认，取消保留输入图片及筛选，确认后清空且不带入新会话。"""
        page = self.page
        project = page._store.create_project('A')
        page._refresh_session_list()
        page._input_text.insert('1.0', '草稿')
        page._pending_images = [{'name': 'pending.png', 'size': 5}]
        with patch('ai_workspace_page.messagebox.askyesno', return_value=False):
            self._select_project(project['id'])
        self.assertIsNone(page._project_id)
        self.assertIn('草稿', page._input_text.get('1.0', 'end'))
        self.assertEqual(len(page._pending_images), 1)
        with patch('ai_workspace_page.messagebox.askyesno', return_value=True):
            self._select_project(project['id'])
        self.assertEqual(page._input_text.get('1.0', 'end').strip(), '')
        self.assertEqual(page._pending_images, [])
        self.assertIsNone(page._session)
        self.assertEqual(page._project_id, project['id'])

    def test_create_failure_preserves_draft_and_cancel_does_not_create(self):
        """保存失败或用户取消新建会话，不丢草稿且不产生幽灵会话。"""
        page = self.page
        page._input_text.insert('1.0', '保留草稿')
        with patch('ai_workspace_page.simpledialog.askstring', return_value=None):
            page._new_session()
        self.assertEqual(page._store.list_sessions(), [])
        with patch('ai_workspace_page.simpledialog.askstring', return_value=''), \
                patch('ai_workspace_page.messagebox.askyesno', return_value=True), \
                patch('session_store.os.replace', side_effect=OSError('disk full')), \
                patch('ai_workspace_page.messagebox.showerror') as error:
            page._new_session()
        error.assert_called_once()
        self.assertIsNone(page._session)
        self.assertIn('保留草稿', page._input_text.get('1.0', 'end'))
        self.assertEqual(page._store.list_sessions(), [])

    def test_rename_targets_selected_session_not_another_active_session(self):
        """列表选择与活动会话不同时，重命名按钮只更新选择对象。"""
        page = self.page
        active = page._store.new_session()
        active.append_message('user', '活动')
        target = page._store.new_session()
        target.append_message('user', '目标')
        page._session = active
        page._refresh_session_list()
        index = [s.session_id for s in page._session_items].index(target.session_id)
        page._session_listbox.selection_clear(0, 'end')
        page._session_listbox.selection_set(index)
        with patch('ai_workspace_page.simpledialog.askstring', return_value='重命名目标'):
            page._on_session_rename()
        self.assertEqual(page._store.load_session(target.session_id).title, '重命名目标')
        self.assertEqual(page._store.load_session(active.session_id).title, '新会话')

    def test_new_send_in_selected_project_uses_only_its_session_history(self):
        """直接在项目下发送生成有归属的新会话；模型请求不包含另一个项目的历史。"""
        page = self.page
        project = page._store.create_project('A')
        other = page._store.new_session()
        other.append_message('user', '绝不能混入的历史')
        page._refresh_session_list()
        self._select_project(project['id'])
        captured = []
        def run(messages, **kwargs):
            """离线收集请求并返回固定回复，不访问模型或仓库工具。"""
            captured.extend(messages.copy())
            messages.append({'role': 'assistant', 'content': '项目回复'})
        page._client = Mock(run_agent_loop=run)
        page._input_text.insert('1.0', '项目新消息')
        with patch('ai_workspace_page._build_system_prompt', return_value='offline'):
            page._on_send()
        deadline = time.monotonic() + 3
        while page._streaming and time.monotonic() < deadline:
            self.root.update()
            time.sleep(.01)
        self.assertFalse(page._streaming)
        self.assertEqual(page._session.project_id, project['id'])
        self.assertNotIn('绝不能混入的历史', str(captured))
        self.assertIn('项目新消息', str(captured))
        self.assertEqual(len(page._store.list_sessions(project['id'])), 1)

    def test_unknown_project_send_preserves_input_and_does_not_start_worker(self):
        """项目在外部被删除后发送不会抛Tk异常或丢输入，需用户重新选择有效项目。"""
        page = self.page
        page._project_id = 'missing'
        page._client = Mock()
        page._input_text.insert('1.0', '保留输入')
        page._on_send()
        self.assertIn('保留输入', page._input_text.get('1.0', 'end'))
        self.assertIn('输入已保留', page._chat_text.get('1.0', 'end'))
        self.assertFalse(page._streaming)
        page._client.run_agent_loop.assert_not_called()

    def test_missing_key_preserves_input(self):
        """未配置服务时可进入页面，发送失败保留输入且不伪造助手回复。"""
        self.page._input_text.insert('1.0', '保留此输入')
        with patch.object(self.page, '_open_model_settings') as open_settings:
            self.page._on_send()
        open_settings.assert_called_once()
        self.assertIn('保留此输入', self.page._input_text.get('1.0', 'end'))
        self.assertFalse(self.page._streaming)
        self.assertIsNone(self.page._session)

    def test_model_settings_protocol_dropdown_defaults_to_chat_completions(self):
        """浮动设置窗默认现有Chat协议，协议选项使用只读下拉菜单。"""
        dialog = self.page._open_model_settings()
        self.assertEqual(self.page._config_protocol_var.get(), 'Chat Completions（默认）')
        self.assertEqual(str(self.page._config_protocol_combo.cget('state')), 'readonly')
        self.assertIn('Responses API', self.page._config_protocol_combo.cget('values'))
        dialog.destroy()
        self.page._config_dialog = None

    def test_model_settings_apply_protocol_and_connection_test(self):
        """浮动菜单可应用Responses协议，且连接测试在线程中返回状态。"""
        self.page._open_model_settings()
        self.page._config_url_var.set('https://relay.example.test/v1')
        self.page._config_key_var.set('offline-test')
        self.page._config_model_var.set('fixture-model')
        self.page._config_protocol_var.set('Responses API')
        with patch('ai_workspace_page.RelayClient.stream_chat',
                   return_value=iter([{'type': 'content', 'text': 'OK'}, {'type': 'done'}])):
            self.page._config_test_button.invoke()
            deadline = time.monotonic() + 3
            while '连接成功' not in self.page._config_status_var.get() and time.monotonic() < deadline:
                self.root.update()
                time.sleep(.01)
        self.assertIn('连接成功', self.page._config_status_var.get())
        self.page._config_apply_button.invoke()
        self.assertEqual(self.page._client._protocol, 'responses')
        self.assertEqual(self.page._model.get(), 'fixture-model')

    def test_cc_switch_without_key_keeps_environment_fallback(self):
        """provider未存Key时保留EQ_RELAY_API_KEY，并用环境凭据初始化客户端。"""
        provider = {
            'base_url': 'https://relay.example.test/v1', 'api_key': '',
            'model': 'fixture-model', 'models': ['fixture-model'],
        }
        with patch.dict(os.environ, {'EQ_RELAY_API_KEY': 'offline-test'}), \
                patch('ai_workspace_page.import_from_cc_switch', return_value=provider), \
                patch('ai_workspace_page.messagebox.showwarning') as warning, \
                patch('ai_workspace_page.messagebox.showinfo'):
            self.page._import_cc_switch()
            self.assertEqual(os.environ['EQ_RELAY_API_KEY'], 'offline-test')
            self.assertIsNotNone(self.page._client)
            warning.assert_not_called()

    def test_cc_switch_without_any_key_opens_settings(self):
        """没有任何凭据时打开设置窗补齐信息，不重复触发错误弹窗。"""
        provider = {
            'base_url': 'https://relay.example.test/v1', 'api_key': '',
            'model': 'fixture-model', 'models': ['fixture-model'],
        }
        with patch.dict(os.environ, {'EQ_RELAY_API_KEY': ''}), \
                patch('ai_workspace_page.import_from_cc_switch', return_value=provider), \
                patch.object(self.page, '_open_model_settings') as open_settings:
            self.page._import_cc_switch()
            self.assertEqual(os.environ['EQ_RELAY_BASE_URL'], provider['base_url'])
            self.assertIsNone(self.page._client)
            open_settings.assert_called_once()

    def wait(self, condition, seconds=3):
        """推进Tk事件循环直到条件成立或超时，返回条件最终结果。"""
        deadline = time.monotonic() + seconds
        while not condition() and time.monotonic() < deadline:
            self.root.update()
            time.sleep(.01)
        return condition()

    def pump(self, seconds):
        """推进Tk事件循环固定时长，用于确认"不应发生"的界面变化。"""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.root.update()
            time.sleep(.01)

    def show_page(self):
        """把页面放进真实窗口并显示，触发与Studio切到00页相同的<Map>事件。"""
        self.page.pack(fill='both', expand=True)
        self.root.deiconify()
        self.addCleanup(self.root.withdraw)

    def test_unconfigured_page_opens_settings_once_when_shown(self):
        """未配置时00页首次显示自动弹出设置窗并给出提示；取消后再次显示不重复弹出。"""
        self.show_page()
        self.assertTrue(self.wait(lambda: self.page._config_dialog is not None))
        self.assertIn('尚未配置模型服务', self.page._config_status_var.get())
        self.page._config_cancel_button.invoke()
        self.page.pack_forget()
        self.root.update()
        self.page.pack(fill='both', expand=True)
        self.pump(.3)
        self.assertIsNone(self.page._config_dialog)
        self.assertEqual(self.errors, [])

    def test_run_health_light_tracks_progress_outcome(self):
        """00页状态灯区分执行中、成功待核验和失败。"""
        page = self.page
        page._show_run_progress({'round': 1, 'max_rounds': 10})
        self.assertEqual(str(page._health_light.cget('foreground')), '#d97706')
        page._show_run_outcome({'status': 'responded', 'rounds': 1})
        self.assertEqual(str(page._health_light.cget('foreground')), '#16a34a')
        page._show_run_outcome({'status': 'failed', 'reason': 'fixture'})
        self.assertEqual(str(page._health_light.cget('foreground')), '#dc2626')

    def test_configured_page_does_not_auto_open_settings(self):
        """已有可用客户端时显示00页不弹设置窗。"""
        self.page._client = Mock()
        self.show_page()
        self.pump(.3)
        self.assertTrue(self.page._first_config_prompted)
        self.assertIsNone(self.page._config_dialog)

    def test_fetch_models_merges_and_failure_keeps_selection(self):
        """获取模型与CC Switch目录去重合并；失败保留列表与已选模型；应用后两个下拉框同步。"""
        self.page._open_model_settings({'models': ['cc-model'], 'model': 'cc-model'})
        self.page._config_url_var.set('https://relay.example.test/v1')
        self.page._config_key_var.set('offline-test')
        with patch('ai_workspace_page.RelayClient.list_models', return_value=['srv-model', 'cc-model']):
            self.page._config_fetch_button.invoke()
            self.assertTrue(self.wait(lambda: '已获取' in self.page._config_status_var.get()))
        self.assertIn('新增 1 个', self.page._config_status_var.get())
        for combo in (self.page._config_model_combo, self.page._config_thinking_combo):
            self.assertEqual(list(combo.cget('values')), ['cc-model', 'srv-model'])
        self.assertEqual(str(self.page._config_fetch_button.cget('state')), 'normal')
        with patch('ai_workspace_page.RelayClient.list_models',
                   side_effect=RuntimeError('获取模型失败：HTTP 404，服务端未提供模型列表接口')):
            self.page._config_fetch_button.invoke()
            self.assertTrue(self.wait(lambda: '获取模型失败' in self.page._config_status_var.get()))
        self.assertIn('HTTP 404', self.page._config_status_var.get())
        self.assertEqual(list(self.page._config_model_combo.cget('values')), ['cc-model', 'srv-model'])
        self.assertEqual(self.page._config_model_var.get(), 'cc-model')
        self.page._config_thinking_var.set('srv-model')
        self.page._config_apply_button.invoke()
        self.assertEqual((self.page._model.get(), self.page._thinking_model.get()), ('cc-model', 'srv-model'))
        self.assertEqual(list(self.page._thinking_combo.cget('values')), ['cc-model', 'srv-model'])
        self.assertEqual(self.errors, [])

    def test_closing_settings_during_fetch_discards_late_result(self):
        """获取进行中关闭设置窗会中断请求，迟到结果被丢弃且不访问已销毁控件。"""
        release = threading.Event()

        def slow(*_args, **_kwargs):
            """模拟慢速服务端，直到测试放行才返回。"""
            release.wait(3)
            return ['late-model']

        self.page._open_model_settings()
        self.page._config_url_var.set('https://relay.example.test/v1')
        self.page._config_key_var.set('offline-test')
        with patch('ai_workspace_page.RelayClient.list_models', side_effect=slow), \
                patch('ai_workspace_page.RelayClient.cancel_stream') as cancel:
            self.page._config_fetch_button.invoke()
            self.assertIsNotNone(self.page._models_fetch_client)
            self.page._config_cancel_button.invoke()
            cancel.assert_called()
            self.assertIsNone(self.page._models_fetch_client)
            release.set()
            self.pump(.5)
        self.assertIsNone(self.page._config_dialog)
        self.assertNotIn('late-model', self.page._available_models)
        self.assertEqual(self.errors, [])

    def test_reopened_settings_ignore_old_fetch_and_connection_results(self):
        """旧浮窗两类请求晚回时，新窗表单、提示和按钮状态保持原样。"""
        release, entered = threading.Event(), threading.Event()
        original_thread = threading.Thread
        threads = []

        def record_thread(*args, **kwargs):
            """保留实际线程供返回结果后同步完成。"""
            thread = original_thread(*args, **kwargs)
            threads.append(thread)
            return thread

        def slow_models(*_args, **_kwargs):
            """阻塞旧模型列表，直至新窗已经建立。"""
            entered.set()
            release.wait(5)
            return ['old-window-model']

        def slow_connection(*_args, **_kwargs):
            """阻塞旧连接测试，同样仅返回数据事件。"""
            entered.set()
            release.wait(5)
            return iter([{'type': 'done'}])

        page = self.page
        page._open_model_settings()
        page._config_url_var.set('https://offline.example.test/v1')
        page._config_key_var.set('fixture-only')
        page._config_model_var.set('old-model')
        with patch('ai_workspace_page.RelayClient.list_models', side_effect=slow_models), \
                patch('ai_workspace_page.RelayClient.stream_chat', side_effect=slow_connection), \
                patch('ai_workspace_page.threading.Thread', side_effect=record_thread):
            try:
                page._config_fetch_button.invoke()
                self.assertTrue(entered.wait(4))
                entered.clear()
                page._config_test_button.invoke()
                self.assertTrue(entered.wait(4))
                page._config_cancel_button.invoke()
                page._open_model_settings()
                page._config_model_var.set('new-model')
                page._config_status_var.set('new-window-status')
            finally:
                release.set()
                for thread in threads:
                    thread.join(4)
                    self.assertFalse(thread.is_alive())
            self.pump(.2)
        self.assertEqual(page._config_status_var.get(), 'new-window-status')
        self.assertEqual(page._config_model_var.get(), 'new-model')
        self.assertNotIn('old-window-model', list(page._config_model_combo.cget('values')))
        self.assertEqual(str(page._config_test_button.cget('state')), 'normal')
        self.assertEqual(self.errors, [])

    def test_import_cc_switch_inside_settings_fills_form_without_applying(self):
        """设置窗内导入CC Switch只填表单并合并模型目录，点"应用设置"前不改变当前客户端。"""
        provider = {'base_url': 'https://relay.example.test/v1', 'api_key': 'offline-test', 'model': 'cc-b',
                    'models': ['cc-a', 'cc-b'], 'model_configured': True, 'protocol': 'responses'}
        self.page._open_model_settings({'models': ['old']})
        with patch('ai_workspace_page.import_from_cc_switch', return_value=provider):
            self.page._config_import_button.invoke()
        self.assertEqual(self.page._config_url_var.get(), provider['base_url'])
        self.assertEqual(self.page._config_model_var.get(), 'cc-b')
        self.assertEqual(self.page._config_protocol_var.get(), 'Responses API')
        self.assertEqual(list(self.page._config_model_combo.cget('values')), ['old', 'cc-a', 'cc-b'])
        self.assertIn('新增 2 个', self.page._config_status_var.get())
        self.assertIsNone(self.page._client)
        with patch('ai_workspace_page.import_from_cc_switch', side_effect=relay_client.RelayConfigError('未找到 CC Switch 数据库')):
            self.page._config_import_button.invoke()
        self.assertIn('导入CC Switch失败', self.page._config_status_var.get())
        self.page._config_cancel_button.invoke()

    def test_thinking_mode_sends_thinking_model_and_effort(self):
        """思考模式改用思考模型并转发强度；关闭后用主模型且不发送强度；请求参数写入会话并显示。"""
        calls = []

        def run(messages, on_event, **kwargs):
            """记录每次请求的模型与强度，并返回一条离线回复。"""
            calls.append(kwargs)
            messages.append({'role': 'assistant', 'content': '好的'})
            on_event({'type': 'content', 'text': '好的'})

        page = self.page
        page._client = Mock(run_agent_loop=run)
        page._model.set('main-model')
        page._thinking_model.set('deep-model')
        page._thinking_check.invoke()
        self.assertEqual(str(page._effort_combo.cget('state')), 'readonly')
        page._effort_label.set('高')
        with patch('ai_workspace_page._build_system_prompt', return_value='offline'):
            page._input_text.insert('1.0', '分析这个问题')
            page._on_send()
            self.assertTrue(self.wait(lambda: not page._streaming))
            page._thinking_check.invoke()
            self.assertEqual(str(page._effort_combo.cget('state')), 'disabled')
            page._input_text.insert('1.0', '普通问题')
            page._on_send()
            self.assertTrue(self.wait(lambda: not page._streaming))
        self.assertEqual([(c['model'], c['reasoning_effort']) for c in calls],
                         [('deep-model', 'high'), ('main-model', None)])
        self.assertIn('思考模式 · 模型 deep-model · 强度 高', page._chat_text.get('1.0', 'end'))
        saved = page._store.load_session(page._session.session_id)
        self.assertEqual([m['role'] for m in saved.messages], ['user', 'assistant', 'user', 'assistant'])
        self.assertEqual(saved.messages[0]['request'], {'model': 'deep-model', 'thinking': True, 'reasoning_effort': 'high', 'tool_round_budget': 30, 'task_id': ''})
        self.assertEqual(saved.messages[2]['request'], {'model': 'main-model', 'thinking': False, 'tool_round_budget': 30, 'task_id': ''})
        self.assertEqual(self.errors, [])

    def test_thinking_mode_without_thinking_model_keeps_input(self):
        """思考模式未选思考模型时不回退主模型：打开设置窗提示，输入保留，不发请求。"""
        self.page._client = Mock()
        self.page._model.set('main-model')
        self.page._thinking_check.invoke()
        self.page._input_text.insert('1.0', '保留此输入')
        with patch.object(self.page, '_open_model_settings') as open_settings:
            self.page._on_send()
        self.assertIn('思考模型', open_settings.call_args.kwargs['error'])
        self.assertIn('保留此输入', self.page._input_text.get('1.0', 'end'))
        self.assertIsNone(self.page._session)
        self.page._client.run_agent_loop.assert_not_called()

    def test_image_attach_remove_send_and_history(self):
        """选择图片→拒绝非图片→移除→取消选择→纯图片发送：请求含data URL，会话只存引用，删附件后历史提示缺失。"""
        folder = Path(self.temp.name)
        image = folder / '现场截图.png'
        image.write_bytes(_tiny_png())
        note = folder / '说明.txt'
        note.write_text('not image', encoding='utf-8')
        page = self.page
        with patch('ai_workspace_page.filedialog.askopenfilenames', return_value=(str(image), str(note))):
            page._add_image_btn.invoke()
        self.assertEqual(len(page._pending_images), 1)
        self.assertIn('不是支持的图片', page._attach_status.cget('text'))
        self.assertEqual(page._attach_row.winfo_manager(), 'pack')
        page._remove_pending_image(0)
        self.assertEqual(page._attach_row.winfo_manager(), '')
        with patch('ai_workspace_page.filedialog.askopenfilenames', return_value=''):
            page._add_image_btn.invoke()
        self.assertEqual(page._pending_images, [])
        page._attach_paths([image])
        sent = []

        def run(messages, on_event, **kwargs):
            """记录发给模型的最后一条用户消息，并返回离线回复。"""
            sent.append(messages[-1])
            messages.append({'role': 'assistant', 'content': '红色'})

        page._client = Mock(run_agent_loop=run)
        with patch('ai_workspace_page._build_system_prompt', return_value='offline'):
            page._on_send()
            self.assertTrue(self.wait(lambda: not page._streaming))
        self.assertEqual(sent[0]['content'][0]['type'], 'image_url')
        self.assertTrue(sent[0]['content'][0]['image_url']['url'].startswith('data:image/png;base64,'))
        self.assertEqual(page._pending_images, [])
        session = page._session
        self.assertNotIn('base64', session.path.read_text(encoding='utf-8'))
        ref = session.messages[0]['images'][0]
        self.assertEqual(ref['name'], '现场截图.png')
        self.assertEqual(session.auto_title(), '[图片] 现场截图.png')
        page._clear_chat()
        page._replay_history()
        self.assertIn('[图片] 现场截图.png', page._chat_text.get('1.0', 'end'))
        session.image_path(ref).unlink()
        page._clear_chat()
        page._replay_history()
        self.assertIn('[图片缺失] 现场截图.png', page._chat_text.get('1.0', 'end'))
        self.assertEqual(self.errors, [])

    def test_paste_routes_clipboard_images_and_keeps_text_paste(self):
        """<<Paste>>：剪贴板是图片时作为附件并阻止默认粘贴；是文字时交给Tk；读取失败与无图给出提示。"""
        page = self.page
        page._client = Mock()   # 已配置，避免首次显示时弹出设置窗
        self.show_page()        # Tk 只向可见控件投递生成的虚拟事件
        self.root.update()
        # 去掉 Text 类绑定后再生成事件：只验证控件自身的 <<Paste>> 绑定，杜绝测试走到 Tk 默认粘贴去读真实剪贴板
        tags = page._input_text.bindtags()
        page._input_text.bindtags(tuple(tag for tag in tags if tag != 'Text'))
        try:
            with patch('ai_workspace_page.read_clipboard',
                       return_value={'kind': 'image', 'data': _tiny_png(), 'mime': 'image/png'}):
                page._input_text.event_generate('<<Paste>>')
                self.root.update()
        finally:
            page._input_text.bindtags(tags)
        self.assertEqual(len(page._pending_images), 1)
        self.assertTrue(page._pending_images[0]['name'].startswith('粘贴图片-'))
        self.assertEqual(page._input_text.get('1.0', 'end').strip(), '')
        with patch('ai_workspace_page.read_clipboard', return_value={'kind': 'text'}) as reader:
            self.assertIsNone(page._on_input_paste())
        reader.assert_called_once_with(prefer_image=False)
        busy = image_input.ClipboardBusyError('剪贴板正被其他程序占用，请稍后重试')
        with patch('ai_workspace_page.read_clipboard', side_effect=busy):
            self.assertIsNone(page._on_input_paste())   # Ctrl+V：交还Tk默认粘贴，不阻断文字粘贴
            page._paste_image_btn.invoke()               # "粘贴图片"按钮：明确提示占用
        self.assertIn('占用', page._attach_status.cget('text'))
        with patch('ai_workspace_page.read_clipboard',
                   side_effect=image_input.ImageInputError('不支持 8 位位图，仅支持 24/32 位')):
            self.assertEqual(page._on_input_paste(), 'break')
        self.assertIn('不支持 8 位', page._attach_status.cget('text'))
        with patch('ai_workspace_page.read_clipboard', return_value={'kind': 'text'}) as reader:
            page._paste_image_btn.invoke()
        reader.assert_called_once_with(prefer_image=True)
        self.assertIn('没有图片', page._attach_status.cget('text'))
        self.assertEqual(len(page._pending_images), 1)
        self.assertEqual(self.errors, [])

    def test_attachment_count_and_total_size_limits(self):
        """超过张数或合计大小上限的图片不加入，并说明原因。"""
        item = image_input.prepare_image(_tiny_png(), 'a.png')
        with patch('ai_workspace_page.MAX_IMAGES_PER_MESSAGE', 2):
            self.assertEqual(self.page._add_pending_images([item, dict(item), dict(item)]), 2)
        self.assertIn('最多 2 张', self.page._attach_status.cget('text'))
        self.page._pending_images = []
        with patch('ai_workspace_page.MAX_TOTAL_IMAGE_BYTES', item['size'] + 1):
            self.assertEqual(self.page._add_pending_images([item, dict(item)]), 1)
        self.assertIn('超过单条消息上限', self.page._attach_status.cget('text'))

    def test_failed_send_without_client_keeps_images(self):
        """未配置服务时发送纯图片消息：打开设置窗，图片仍在待发送列表，不创建会话。"""
        self.page._add_pending_images([image_input.prepare_image(_tiny_png(), 'a.png')])
        with patch.object(self.page, '_open_model_settings') as open_settings:
            self.page._on_send()
        open_settings.assert_called_once()
        self.assertEqual(len(self.page._pending_images), 1)
        self.assertIsNone(self.page._session)


if __name__ == '__main__':
    unittest.main(verbosity=2)
