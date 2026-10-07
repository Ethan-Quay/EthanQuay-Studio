"""用真实本机会话和Tk窗口验证跨会话断点、版本失效及写入隔离。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_session_handoff.py
import json
import time
import unittest
from unittest.mock import Mock, patch

import agent_tools
from context_router import ROUTES, route_context
from relay_client import RelayClient
from session_handoff import handoff_context
from tests import test_agent_workspace as fixtures
from tests import test_context_router as route_fixtures


_TASK = 'TASK-HANDOFF-FIXTURE'
_PLAN = 'A → B → C → D → E；只能使用本地样本；不得修改固件。'
_REQUEST = '按 A-B-C-D-E 调查；F 不是后续步骤。原文标记：换行和空格应被保留。\n 第二行'
_CORRECTION = '纠正：B 用新规则核对，C 必须验证完整时序。'
_PROGRESS = 'A、B 已核对；下一步 C；D、E 待办。'
_TOOL_BODY = 'fixture-only attachment and tool body must not be resent'


def seed(store, manifest):
    """以同项目绑定的两次用户原文、B证据和未完成终态构造本地来源。"""
    project = store.create_project('续跑验收')['id']
    source = store.new_session(task_id=_TASK, project_id=project)
    source.task_plan, source.plan_task_id = _PLAN, _TASK
    scope = {'task_id': _TASK, 'project_id': project}
    source.append_message('user', _REQUEST, request=scope, context_manifest=manifest)
    source.append_message('user', _CORRECTION, request=scope, context_manifest=manifest,
                          images=[{'name': 'old.png', 'mime': 'image/png'}])
    source.append_message('assistant', None, tool_calls=[{'id': 'checked-B', 'type': 'function',
                           'function': {'name': 'read_file', 'arguments': '{"path":"old-fixture.txt"}'}}])
    source.append_message('tool', json.dumps({'success': True, 'body': _TOOL_BODY}), tool_call_id='checked-B')
    source.append_message('assistant', '模型草稿不是批准', agent_run={'status': 'paused', 'reason': 'budget'})
    return source


class HandoffStoreTests(unittest.TestCase):
    """文件复制、越界或保存失败均不能伪造续跑断点。"""

    def setUp(self):
        """每次在不同临时会话目录做真实读写。"""
        fixtures.SessionTests.setUp(self)
        self.manifest = {'sha256': 'a' * 64, 'route_ids': ['studio_rules']}
        self.source = seed(self.store, self.manifest)

    def create(self, progress=_PROGRESS):
        """用当前选择建立续跑，不依赖模型生成断点。"""
        source = self.source
        return self.store.new_handoff(source.session_id, source.project_id, source.task_id, progress)

    def test_reopen_and_chain_preserve_order_and_original(self):
        """从C继续，重新分支后原纠正不丢；全部原文仍只保存在原会话。"""
        before = self.source.path.read_bytes()
        first = self.create()
        first = self.store.load_session(first.session_id)
        self.assertEqual(first.task_plan, _PLAN)
        self.assertEqual(first.messages, [])
        self.assertNotIn(_REQUEST.splitlines()[0].encode(), first.path.read_bytes())
        data = self.store.handoff_snapshot(first)
        self.assertEqual(data['steps'][0]['progress'], _PROGRESS)
        self.assertEqual([x['verbatim'] for x in data['steps'][0]['user_messages']], [_REQUEST, _CORRECTION])
        self.assertEqual(data['steps'][0]['tool_evidence'][0]['tool_call_id'], 'checked-B')
        self.assertNotIn(_TOOL_BODY, json.dumps(data))
        self.assertEqual(self.source.path.read_bytes(), before)
        first.append_message('user', 'C 用最新试例', context_manifest=self.manifest,
                             request={'task_id': _TASK, 'project_id': first.project_id})
        second = self.store.new_handoff(first.session_id, first.project_id, _TASK, '下一步 D')
        data = self.store.handoff_snapshot(second)
        self.assertEqual([step['source_id'] for step in data['steps']], [self.source.session_id, first.session_id])
        self.assertEqual(data['steps'][1]['user_messages'][0]['verbatim'], 'C 用最新试例')

    def test_binding_and_changed_or_deleted_source_block_send(self):
        """任务换绑、跨项目和旧来源变化均不可把历史提交给另一会话。"""
        another = self.store.create_project('另一个项目')['id']
        for project, task in ((another, _TASK), (self.source.project_id, 'TASK-OTHER')):
            with self.assertRaisesRegex(ValueError, '其他项目或任务'):
                self.store.new_handoff(self.source.session_id, project, task, _PROGRESS)
        session = self.create()
        session.task_id = 'TASK-OTHER'
        with self.assertRaisesRegex(ValueError, '不匹配'):
            self.store.handoff_snapshot(session)
        session.task_id = _TASK
        revision = self.source.revision
        self.source.title = '原会话改名'
        self.source.save()
        with self.assertRaisesRegex(ValueError, '来源已经变化'):
            self.store.new_handoff(self.source.session_id, self.source.project_id, _TASK, _PROGRESS,
                                   expected_revision=revision)
        with self.assertRaisesRegex(ValueError, '来源已改变'):
            self.store.handoff_snapshot(session)
        session = self.create()
        self.assertTrue(self.store.delete_session(self.source.session_id))
        with self.assertRaisesRegex(ValueError, '删除'):
            self.store.handoff_snapshot(session)

    def test_old_requests_from_other_scope_never_carried(self):
        """来源当前归属匹配时仍拒绝带有不同项目或任务标记的历史。"""
        for bound in ({'project_id': 'another', 'task_id': _TASK},
                      {'project_id': self.source.project_id, 'task_id': 'TASK-OTHER'}):
            with self.subTest(bound=bound):
                last = self.source.messages[0]['request']
                self.source.messages[0]['request'] = bound
                self.source.save()
                with self.assertRaisesRegex(ValueError, '其他项目|其他任务'):
                    self.create()
                self.source.messages[0]['request'] = last
                self.source.save()

    def test_changed_context_excludes_checkpoint_evidence_and_permission(self):
        """旧证据即使工具成功，也不能在资料变化后被当作当前有效。"""
        snapshot = self.store.handoff_snapshot(self.create())
        same = handoff_context(snapshot, {'manifest_sha256': self.manifest['sha256']})
        self.assertFalse(same['execution_permission'])
        self.assertEqual(same['checkpoint_status'], 'review_checkpoint')
        self.assertIn('tool_evidence', same['sources'][0])
        changed = handoff_context(snapshot, {'manifest_sha256': 'b' * 64})
        self.assertEqual(changed['checkpoint_status'], 'revalidation_required')
        self.assertNotIn('tool_evidence', changed['sources'][0])
        self.assertEqual(changed['sources'][0]['user_messages'][0]['verbatim'], _REQUEST)
        target = self.create()
        target.task_plan += 'C 需重新核对'
        changed_plan = handoff_context(self.store.handoff_snapshot(target), {'manifest_sha256': self.manifest['sha256']})
        self.assertEqual(changed_plan['checkpoint_status'], 'revalidation_required')

    def test_corrupt_file_and_atomic_failure_leave_source_unchanged(self):
        """目标未落盘时不留下空会话，损坏输入也不被覆盖。"""
        before = self.source.path.read_bytes()
        with patch('session_store.os.replace', side_effect=OSError('fixture disk full')):
            with self.assertRaisesRegex(OSError, 'disk full'):
                self.create()
        self.assertEqual(self.source.path.read_bytes(), before)
        self.assertEqual(len(self.store.list_sessions()), 1)
        self.assertEqual(list(self.source.path.parent.glob('*.tmp')), [])
        self.source.path.write_bytes(before + b'{corrupt\n')
        bad = self.source.path.read_bytes()
        with self.assertRaisesRegex(ValueError, '历史损坏'):
            self.create()
        self.assertEqual(self.source.path.read_bytes(), bad)

    def test_large_original_does_not_silently_shorten_user_text(self):
        """超过续跑上限给出错误，旧会话仍保留全文。"""
        text = '重要约束' * 6500
        self.source.append_message('user', text, request={'task_id': _TASK})
        with self.assertRaisesRegex(ValueError, '历史没有被截断'):
            self.create()
        self.assertEqual(self.store.load_session(self.source.session_id).messages[-1]['content'], text)


class HandoffGuiTests(unittest.TestCase):
    """Tk界面重开，沿当前任务规则装配真正发送的续跑请求。"""

    def setUp(self):
        """使用真实路由和独立Tk窗口，模型回复只走离线夹具。"""
        fixtures.WorkspaceGuiTests.setUp(self)
        self.routing = route_fixtures.RouterTests()
        self.routing.setUp()
        self.addCleanup(self.routing.doCleanups)
        task = {'编号': _TASK, '目标': '按A-B-C-D-E完成受限调查', '目标车型': ['EXAMPLE_MODEL_A'], '任务约束': ['本地样本']}
        self.routing.write(f'metadata/06_任务与交付/{_TASK}.json', json.dumps(task, ensure_ascii=False))
        self.rules_path = self.routing.root / ROUTES['studio_rules'][0]
        self.stack.enter_context(patch('ai_workspace_page._STUDIO_RULES_PATH', self.rules_path))
        self.stack.enter_context(patch.object(agent_tools, '_publicrda_root', return_value=self.routing.root))
        record = {'success': True, 'task_id': _TASK, 'target': task['目标'], 'constraints': task['任务约束']}
        self.stack.enter_context(patch.dict('ai_workspace_page.TOOL_REGISTRY', {'read_task_record': lambda **kw: record}))
        package = route_context(_REQUEST + '\n' + _PLAN, self.routing.root, task_id=_TASK, include_content=True,
                                previous_routes=['studio_rules'], task_root=self.routing.root)
        self.manifest = {'sha256': package['manifest_sha256'], 'route_ids': package['route_ids']}
        self.source = seed(self.page._store, self.manifest)
        self.page._project_id = self.source.project_id
        self.page._session = self.source
        self.page._refresh_session_list()

    def open_handoff(self):
        """从会话侧栏显式选用断点，不自动发起模型请求。"""
        with patch('ai_workspace_page.simpledialog.askstring', return_value=_PROGRESS):
            self.page._new_handoff_session()
        self.assertNotEqual(self.page._session.session_id, self.source.session_id)
        return self.page._session.session_id

    def test_tk_reopen_continues_from_c_and_does_not_replay_or_arm_source_writes(self):
        """A/B停住后的请求含C、路线和纠正，重开不重放旧工具。"""
        from ai_workspace_page import AiWorkspacePage
        sid = self.open_handoff()
        self.page.destroy()
        page = self.page = AiWorkspacePage(self.root)
        self.addCleanup(page.destroy)
        page._session = page._store.load_session(sid)
        page._replay_history()
        page._update_task_label()
        self.assertEqual(str(page._continue_btn.cget('state')), 'normal')
        self.assertIn('下一步 C', page._chat_text.get('1.0', 'end'))
        client = RelayClient('https://offline.example.test/v1', 'fixture-only')
        page._client = client
        requests = []

        def stream(messages, **kwargs):
            """在中转客户端边界检查请求后给出固定成功回复，无网络流量。"""
            requests.extend(messages)
            yield {'type': 'content', 'text': '从 C 核对完整时序，D、E 待办'}
            yield {'type': 'done'}

        with patch.object(client, 'stream_chat', side_effect=stream), \
             patch('ai_workspace_page.task_write_scope', autospec=True) as write_scope:
            page._on_continue()
            self.assertIsNotNone(page._worker_thread)
            page._worker_thread.join(5)
            deadline = time.monotonic() + 5
            while page._streaming and time.monotonic() < deadline:
                self.root.update()
                time.sleep(.01)
            self.assertFalse(page._streaming)
            self.assertEqual(write_scope.call_args.args[1], '')
        self.assertEqual([m['role'] for m in requests], ['system', 'user'])
        prompt = requests[0]['content']
        for text in (_PLAN, _PROGRESS, _CORRECTION, 'checked-B', 'review_checkpoint'):
            self.assertIn(text, prompt)
        self.assertIn(json.dumps(_REQUEST, ensure_ascii=False)[1:-1], prompt)
        for text in (_TOOL_BODY, 'old-fixture.txt', '模型草稿不是批准', 'old.png'):
            self.assertNotIn(text, prompt)
        restored = page._store.load_session(sid)
        self.assertIn('从 C 核对完整时序', restored.messages[-1]['content'])
        self.assertFalse(self.errors)

    def test_changed_rules_and_source_disappearance_are_visible(self):
        """当前规则变更会触发重验提示；来源消失时草稿仍保留，且不发请求。"""
        page = self.page
        self.open_handoff()
        self.rules_path.write_text('变更后规则原文', encoding='utf-8')
        page._client = Mock()
        with patch.object(page, '_stream_worker') as worker:
            page._on_continue()
            page._worker_thread.join(5)
            messages = worker.call_args.args[1]
            self.assertIn('revalidation_required', messages[0]['content'])
            self.assertNotIn('checked-B', messages[0]['content'])
            self.assertIn('先重验受影响步骤', page._chat_text.get('1.0', 'end'))
        page._streaming = False
        page._store.delete_session(self.source.session_id)
        page._input_text.insert('1.0', '不能丢失的补充草稿')
        with patch.object(page, '_stream_worker') as worker:
            page._on_send()
            worker.assert_not_called()
        self.assertIn('不能丢失的补充草稿', page._input_text.get('1.0', 'end'))
        self.assertIn('续跑来源已改变、删除或无法读取', page._chat_text.get('1.0', 'end'))
