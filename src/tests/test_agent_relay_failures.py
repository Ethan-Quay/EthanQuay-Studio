"""模型请求异常闭环回归；只用虚构端点/凭据、临时会话和离线响应。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_agent_relay_failures.py
import json
import time
import unittest
from unittest.mock import Mock, patch

import relay_client
from tests import test_agent_workspace as fixtures


def connection_for(events=(), status=200, body=b""):
    """把结构化事件转为离线SSE响应；不创建真实网络连接。"""
    lines = [("data: " + json.dumps(event) + "\n").encode() for event in events]
    connection = fixtures.RelayTests().response(lines + [b""])
    connection.getresponse.return_value.status = status
    connection.getresponse.return_value.read = Mock(return_value=body)
    return connection


class FailureProtocolTests(unittest.TestCase):
    """核对错误不报成功、不执行截断工具、不重试和凭据不泄露。"""

    def test_chat_abnormal_finish_never_executes_tools(self):
        """截断/过滤/未知结束原因必须保留未完成状态，禁止执行已收集的工具。"""
        for reason in ("length", "content_filter", "unexpected-finish"):
            with self.subTest(reason=reason):
                client = relay_client.RelayClient("https://offline.example.test/v1", "fixture-secret")
                event = {"choices": [{"delta": {"content": "partial", "tool_calls": [{"index": 0, "id": "one", "function": {"name": "probe", "arguments": "{}"}}]}, "finish_reason": reason}]}
                connection = connection_for([event])
                messages, tool = [], Mock()
                with patch.object(client, "_new_connection", return_value=connection) as network:
                    outcome = client.run_agent_loop(messages, tool_registry={"probe": tool})
                self.assertEqual(outcome["status"], "failed")
                self.assertIn(reason, outcome["reason"])
                self.assertIn("partial", messages[0]["content"])
                self.assertIn("尚未完成", messages[-1]["content"])
                tool.assert_not_called()
                network.assert_called_once()
                connection.close.assert_called_once()

    def test_responses_abnormal_terminal_is_not_success(self):
        """不完整事件和携带失败状态的done均不能被当作正常完成。"""
        cases = [("response.incomplete", "incomplete"), ("response.done", "incomplete"), ("response.completed", "failed")]
        for event_type, status in cases:
            with self.subTest(event=event_type, status=status):
                client = relay_client.RelayClient("https://offline.example.test/v1", "fixture-secret", relay_client.PROTOCOL_RESPONSES)
                events = [{"type": "response.output_text.delta", "delta": "partial"}, {"type": event_type, "response": {"status": status, "incomplete_details": {"reason": "max_output_tokens"}}}]
                with patch.object(client, "_new_connection", return_value=connection_for(events)) as network:
                    messages = []
                    outcome = client.run_agent_loop(messages)
                self.assertEqual(outcome["status"], "failed")
                self.assertIn("尚未完成", messages[-1]["content"])
                network.assert_called_once()

    def test_http_errors_redact_key_and_do_not_retry(self):
        """各HTTP错误经流、终态和历史交付时脱敏，且仅发送一次请求。"""
        for status in (401, 403, 404, 429, 500):
            with self.subTest(status=status):
                client = relay_client.RelayClient("https://offline.example.test/v1", "fixture-secret")
                connection = connection_for(status=status, body=b"echo fixture-secret")
                messages, events = [], []
                with patch.object(client, "_new_connection", return_value=connection) as network:
                    outcome = client.run_agent_loop(messages, on_event=events.append)
                combined = json.dumps([messages, events, outcome])
                self.assertNotIn("fixture-secret", combined)
                self.assertIn(str(status), combined)
                self.assertEqual(outcome["status"], "failed")
                network.assert_called_once()

    def test_sse_and_transport_errors_redact_key(self):
        """两协议SSE错误和连接异常直接交给设置窗时也不得包含凭据。"""
        cases = [(relay_client.PROTOCOL_CHAT_COMPLETIONS, {"error": {"message": "echo fixture-secret"}}), (relay_client.PROTOCOL_RESPONSES, {"type": "response.failed", "response": {"error": {"message": "echo fixture-secret"}}})]
        for protocol, event in cases:
            with self.subTest(protocol=protocol):
                client = relay_client.RelayClient("https://offline.example.test/v1", "fixture-secret", protocol)
                with patch.object(client, "_new_connection", return_value=connection_for([event])), self.assertRaises(RuntimeError) as error:
                    list(client.stream_chat([]))
                self.assertNotIn("fixture-secret", str(error.exception))
        client = relay_client.RelayClient("https://offline.example.test/v1", "fixture-secret")
        connection = connection_for()
        connection.request.side_effect = OSError("request echo fixture-secret")
        with patch.object(client, "_new_connection", return_value=connection), self.assertRaises(RuntimeError) as error:
            list(client.stream_chat([]))
        self.assertNotIn("fixture-secret", str(error.exception))
        with patch.object(client, "_new_connection", side_effect=OSError("connect fixture-secret")), self.assertRaises(RuntimeError) as error:
            list(client.stream_chat([]))
        self.assertNotIn("fixture-secret", str(error.exception))

    def test_json_escaped_key_is_redacted_in_http_error(self):
        """HTTP原始JSON回显中的引号和非ASCII转义仍需脱敏。"""
        key = "fixture-\"钥匙"
        client = relay_client.RelayClient("https://offline.example.test/v1", key)
        connection = connection_for(status=401, body=json.dumps({"error": key}).encode())
        with patch.object(client, "_new_connection", return_value=connection), self.assertRaises(RuntimeError) as error:
            list(client.stream_chat([]))
        self.assertNotIn(json.dumps(key)[1:-1], str(error.exception))


class FailureGuiTests(unittest.TestCase):
    """真实Tk验证异常、历史持久化与工程师手动重试。"""

    def setUp(self):
        """复用临时目录窗口夹具，不访问真实会话或模型。"""
        fixtures.WorkspaceGuiTests.setUp(self)

    def pump(self):
        """主线程消费离线工作线程事件，超时明确失败。"""
        deadline = time.monotonic() + 5
        while self.page._streaming and time.monotonic() < deadline:
            self.root.update()
            time.sleep(.01)
        self.assertFalse(self.page._streaming)

    def test_error_saved_safely_and_manual_continue_recovers(self):
        """失败后显示未完成、恢复按钮可用，历史无Key，手动继续才发送下一请求。"""
        page = self.page
        client = relay_client.RelayClient("https://offline.example.test/v1", "fixture-secret")
        page._client = client
        page._input_text.insert("1.0", "offline request")
        connection = connection_for(status=401, body=b"echo fixture-secret")
        with patch.object(client, "_new_connection", return_value=connection) as network, patch("ai_workspace_page._build_system_prompt", return_value="offline"):
            page._on_send()
            self.pump()
        network.assert_called_once()
        saved = page._store.load_session(page._session.session_id)
        self.assertEqual(saved.messages[-1]["agent_run"]["status"], "failed")
        self.assertNotIn("fixture-secret", saved.path.read_text(encoding="utf-8"))
        self.assertNotIn("fixture-secret", page._chat_text.get("1.0", "end"))
        self.assertIn("未完成", page._run_status.cget("text"))
        self.assertEqual(str(page._send_btn.cget("state")), "normal")
        self.assertEqual(str(page._continue_btn.cget("state")), "normal")
        connection = connection_for([{"choices": [{"delta": {"content": "recovered"}, "finish_reason": "stop"}]}])
        with patch.object(client, "_new_connection", return_value=connection) as network, patch("ai_workspace_page._build_system_prompt", return_value="offline"):
            page._continue_btn.invoke()
            self.pump()
        network.assert_called_once()
        saved = page._store.load_session(page._session.session_id)
        self.assertEqual(saved.messages[-1]["content"], "recovered")
        self.assertEqual(saved.messages[-1]["agent_run"]["status"], "responded")
        self.assertEqual(self.errors, [])
