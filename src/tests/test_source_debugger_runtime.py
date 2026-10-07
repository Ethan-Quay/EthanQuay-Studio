"""验证源码调试的失败状态、控制仲裁和有界停止行为。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_source_debugger_runtime.py

import hashlib
import io
import json
import os
import subprocess
import queue
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import process_tree
from source_debugger import _atomic_json

from source_debugger import (
    GdbMiSession,
    GdbCommandError,
    _resume_source,
    _select_interrupted_thread,
    send_source_debug_command,
    SourceDebugError,
    _debugger_python,
    _terminate_gdb_process,
    _terminate_inferior_process,
    run_source_debugger,
)
from source_debugger_ui import SourceDebuggerWindow
from sim_app import Workbench, worker
from current_build import CONTRACT
from current_runtime import active_build


class SourceDebuggerRuntimeTests(unittest.TestCase):
    """覆盖源码调试管理器启动与控制通道的关键运行状态。"""

    def setUp(self):
        """准备当前快照源码和最小构建绑定供管理器使用。"""
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.job = self.root / 'job'
        self.job.mkdir()
        self.source = self.root / 'module.c'
        self.source.write_text('void tick(void) { }\n', encoding='utf-8')
        source_hash = hashlib.sha256(self.source.read_bytes()).hexdigest()
        self.status = self.job / 'source-debugger-status.json'
        self.command = self.job / 'source-debugger-control.json'
        self.replay_control = self.job / 'control.json'
        self.catalog = {
            'repo': str(self.root),
            'manifest_path': str(self.root / 'manifest.json'),
            'manifest_sha256': 'manifest-hash',
            'source_digest': 'source-digest',
            'dll_path': str(self.root / 'host.dll'),
            'dll_sha256': 'dll-hash',
            'global_variables_sha256': 'globals-hash',
            'compiler_path': str(self.root / 'gcc.exe'),
            'files': {
                'module.c': {
                    'relative': 'module.c',
                    'path': str(self.source),
                    'sha256': source_hash,
                    'line_count': 1,
                },
            },
            'globals': {'global_value': {'name': 'global_value', 'scope': 'global'}},
        }
        self.source_settings = {
            'repo': str(self.root),
            'manifest_sha256': 'manifest-hash',
            'source_digest': 'source-digest',
            'dll_sha256': 'dll-hash',
            'global_variables_sha256': 'globals-hash',
            'breakpoints': [{
                'source': 'module.c',
                'line': 1,
                'sha256': source_hash,
            }],
            'watchpoints': [],
            'status_path': str(self.status),
            'command_path': str(self.command),
        }

    def tearDown(self):
        """清除测试使用的临时任务目录。"""
        self.temporary.cleanup()

    def _spec(self):
        """创建源码调试任务规格，绑定临时回灌控制文件。"""
        return {
            'repo': str(self.root),
            'home': str(self.root),
            'timeout': 10,
            'control': str(self.replay_control),
            'source_debug': dict(self.source_settings),
        }

    def _start_fixture(self, condition=''):
        """创建仅供启动边界测试使用的Workbench字段与日志输入。"""
        asc = self.root / 'start.asc'
        asc.write_text('synthetic input', encoding='utf-8')
        app = SimpleNamespace(
            process=None,
            repo=SimpleNamespace(get=lambda: str(self.root)),
            run_mode=SimpleNamespace(get=lambda: 'debug'),
            verification=SimpleNamespace(get=lambda: 'live'),
            profile=SimpleNamespace(get=lambda: 'strict'),
            board_console=None,
            files=[asc],
            _outputs=lambda: ['trace'],
            output=SimpleNamespace(get=lambda: str(self.root / 'results')),
            export_vars={'kpi': SimpleNamespace(get=lambda: False)},
            _save=lambda: None,
            debug_condition=SimpleNamespace(get=lambda: condition),
            debug_condition_key=SimpleNamespace(get=lambda: ''),
            debug_condition_value=SimpleNamespace(get=lambda: ''),
            timeout=SimpleNamespace(get=lambda: 900),
            tool_home=self.root,
            gcc=SimpleNamespace(get=lambda: 'gcc.exe'),
            git=SimpleNamespace(get=lambda: ''),
            log_root=SimpleNamespace(get=lambda: ''),
            sync_python=SimpleNamespace(get=lambda: ''),
            dbc=SimpleNamespace(get=lambda: ''),
            require_wave_mode=SimpleNamespace(get=lambda: False),
            _kpi_options=lambda: {},
            _speed_value=lambda: 1.0,
            _update_breakpoint_status=Mock(),
            debug_status=Mock(),
            state=Mock(),
            progress=Mock(),
            source_debug_configs={},
            source_debug_control_path=None,
            source_debug_status_path=None,
            source_debug_sequence=0,
            _source_debug_last_stamp=None,
            job=None,
        )
        app._publish_source_debug_start_failure = lambda *arguments: Workbench._publish_source_debug_start_failure(app, *arguments)
        if condition:
            app._current_condition = lambda **_options: None
        return app

    @staticmethod
    def _fake_debugger(events):
        """创建具有给定MI事件序列的有限调试器替身。"""
        class FakeDebugger:
            """提供测试所需的GDB/MI事件和命令回执。"""

            def __init__(self, *_arguments):
                """准备有限事件流并保留进程存活状态。"""
                self.process = SimpleNamespace(poll=lambda: None)
                self.events = list(events)
                self.closed = False

            def command(self, command, **_options):
                """为宿主初始化断点返回MI编号，其余操作返回成功。"""
                if command == '-break-insert -f -t HostV2_Init':
                    return '1^done,bkpt={number="1"}'
                return '1^done'

            def next_event(self, timeout=0.1):
                """按顺序向管理器提供预置MI事件。"""
                return self.events.pop(0) if self.events else None

            def close(self):
                """记录管理器已进入有界资源回收路径。"""
                self.closed = True

        return FakeDebugger

    def _run_controls(self, steps, rejected=None, depth='2', replay_state='running', bootstrap=True, breakpoint_installer=None, responses=None):
        """串行驱动真实管理器的命令文件和MI事件，收集每轮状态及已发MI命令。"""
        snapshots = []
        commands = []
        rejected = rejected or {}
        steps = iter(([(self._stop_event('breakpoint-hit', 'HostV2_Init'), None)] if bootstrap else []) + steps +
                     [('*stopped,reason="exited-normally",exit-code="0"', None)])
        debugger = Mock()
        debugger.process.poll.return_value = None

        def execute(command, **_options):
            """模拟MI明确拒绝和栈深度查询，其余命令返回成功。"""
            commands.append(command)
            if responses and command in responses:
                return responses[command]
            if command in rejected:
                raise rejected[command]
            if command == '-stack-info-depth 2':
                return '1^done,depth="' + depth + '"'
            if command == '-break-insert -f -t HostV2_Init':
                return '1^done,bkpt={number="1"}'
            return '1^done'

        def next_event(timeout=0.1):
            """先保存上一轮发布状态，再通过产品接口发送下一条命令。"""
            if self.status.exists():
                snapshots.append(json.loads(self.status.read_text(encoding='utf-8')))
            event, command = next(steps)
            if command:
                if isinstance(command, dict):
                    send_source_debug_command(self.job, **command)
                else:
                    send_source_debug_command(self.job, command)
            return event

        debugger.command.side_effect = execute
        debugger.next_event.side_effect = next_event
        with patch('source_debugger.load_source_catalog', return_value=self.catalog), \
                patch('source_debugger._gdb_path', return_value=self.root / 'gdb.exe'), \
                patch('source_debugger.GdbMiSession', return_value=debugger), \
                patch('source_debugger._install_user_breakpoints', new=breakpoint_installer or Mock(return_value=([], []))), \
                patch('control_channel.read_control_state', return_value={'state': replay_state}), \
                patch('control_channel.send_control_command') as timeline:
            result = run_source_debugger(self._spec(), self.job)
        snapshots.append(json.loads(self.status.read_text(encoding='utf-8')))
        return result, snapshots, commands, timeline, debugger

    @staticmethod
    def _stop_event(reason, function='tick'):
        """生成带线程号的停驻事件，用于验证恢复时保留正确执行线程。"""
        return '*stopped,reason="' + reason + '",thread-id="1",frame={func="' + function + '",line="1"}'

    def test_stopped_context_refreshes_and_clears_on_resume_and_exit(self):
        """断点与单步停驻刷新栈和变量，同一停驻保留快照，运行及退出清空所有停驻数据。"""
        responses = {
            '-stack-list-frames --thread 1':
                '1^done,stack=[frame={level="0",func="tick",file="module.c",line="1"},'
                'frame={level="1",func="main",file="driver.c",line="9"}]',
            '-stack-list-variables --thread 1 --frame 0 --simple-values':
                '1^done,variables=[{name="count",type="int",value="3"}]',
        }
        result, states, commands, _timeline, _debugger = self._run_controls([
            (self._stop_event('breakpoint-hit'), None),
            (None, 'pause'),
            (None, 'next'),
            (self._stop_event('end-stepping-range'), None),
            (None, 'continue'),
        ], responses=responses)
        self.assertEqual(result, 0)
        for state in states:
            if state['state'] in ('breakpoint_hit', 'paused'):
                self.assertEqual([row['function'] for row in state['call_stack']], ['tick', 'main'])
                self.assertEqual(state['locals'][0]['value'], '3')
                self.assertEqual(state['locals_frame_id'], 0)
                self.assertEqual(state['inspection_errors'], [])
            else:
                self.assertEqual(state['call_stack'], [])
                self.assertEqual(state['locals'], [])
                self.assertIsNone(state['locals_frame_id'])
        self.assertEqual(commands.count('-stack-list-frames --thread 1'), 2)

    def test_stopped_context_query_rejection_keeps_resume_available(self):
        """栈查询被GDB拒绝后发布友好读取错误，continue仍执行且worker正常完成。"""
        result, states, commands, _timeline, _debugger = self._run_controls([
            (self._stop_event('watchpoint-trigger'), None),
            (None, 'continue'),
        ], rejected={'-stack-list-frames --thread 1': GdbCommandError('No stack')},
           responses={'-stack-list-variables --thread 1 --frame 0 --simple-values':
                      '1^done,variables=[]'})
        stopped = next(state for state in states if state['state'] == 'watchpoint_hit')
        self.assertEqual(stopped['call_stack'], [])
        self.assertEqual(stopped['inspection_errors'][0]['message'], 'No stack')
        self.assertIsNone(stopped['command_error'])
        self.assertGreaterEqual(commands.count('-exec-continue'), 2)
        self.assertEqual(result, 0)
        self.assertEqual(states[-1]['inspection_errors'], [])

    def test_locals_rejection_preserves_step_next_and_finish(self):
        """局部变量读取拒绝后源码step、next和finish仍可恢复且运行状态不携带旧查询错误。"""
        for command in ('step', 'next', 'finish'):
            with self.subTest(command=command):
                self.command.unlink(missing_ok=True)
                self.status.unlink(missing_ok=True)
                result, states, commands, _timeline, _debugger = self._run_controls([
                    (self._stop_event('breakpoint-hit'), None),
                    (None, command),
                ], rejected={'-stack-list-variables --thread 1 --frame 0 --simple-values':
                             GdbCommandError('No symbols')},
                   responses={'-stack-list-frames --thread 1':
                              '1^done,stack=[frame={level="0",func="tick"}]'})
                stopped = next(state for state in states if state['state'] == 'breakpoint_hit')
                self.assertEqual(stopped['call_stack'][0]['function'], 'tick')
                self.assertEqual(stopped['locals'], [])
                self.assertEqual(stopped['inspection_errors'][0]['message'], 'No symbols')
                self.assertIsNone(stopped['command_error'])
                operation = {'step': '-exec-step', 'next': '-exec-next', 'finish': '-exec-finish'}[command]
                self.assertTrue(any(item.startswith(operation) for item in commands))
                self.assertEqual(result, 0)
                self.assertEqual(states[-1]['inspection_errors'], [])

    def test_dynamic_breakpoint_insert_and_delete_sync_gdb_ids_and_status(self):
        """停驻时动态插入函数断点并删除行断点，GDB确认后状态精确同步。"""
        installed = []

        def install(_debugger, selected, _catalog):
            """为启动和运行期断点分配独立模拟GDB编号。"""
            numbers = []
            for item in selected['breakpoints']:
                number = str(len(installed) + 1)
                installed.append(number)
                item['debugger_ids'] = [number]
                item['locations'] = [{'source': item.get('source', 'module.c'),
                                      'line': item.get('line', 1),
                                      'function': item.get('function', 'tick'),
                                      'address': '0x1234'}]
                numbers.append(number)
            return numbers, []

        line = dict(self.source_settings['breakpoints'][0])
        function = {'kind': 'function', 'function': 'tick'}
        result, states, commands, _, _ = self._run_controls([
            (self._stop_event('breakpoint-hit'), {'command': 'insert_breakpoint', 'breakpoint': function}),
            (None, {'command': 'delete_breakpoint', 'breakpoint': function}),
            (None, {'command': 'delete_breakpoint', 'breakpoint': line}),
        ], breakpoint_installer=install)
        self.assertEqual(result, 0)
        self.assertIn('-break-delete 2', commands)
        dynamic_states = [item for item in states if item.get('last_command') in
                          ('insert_breakpoint', 'delete_breakpoint')
                          and item.get('state') != 'completed']
        self.assertEqual(sorted({item['last_command_sequence'] for item in dynamic_states}), [1, 2, 3])
        self.assertTrue(all(item['inferior_stopped'] for item in dynamic_states))
        inserted = next(item for item in dynamic_states if item['last_command'] == 'insert_breakpoint')
        function_item = next(item for item in inserted['breakpoints'] if item.get('kind') == 'function')
        self.assertEqual(function_item['debugger_ids'], ['2'])
        after_function_delete = next(item for item in dynamic_states
                                     if item['last_command_sequence'] == 2)
        self.assertEqual(len(after_function_delete['breakpoints']), 1)
        final = [item for item in dynamic_states if item['last_command_sequence'] == 3][-1]
        self.assertEqual(final['breakpoints'], [])

    def test_dynamic_breakpoint_requires_real_source_pause_and_allows_watchpoint_stop(self):
        """running和replay_paused状态拒绝断点命令，watchpoint_hit是有效源码停驻。"""
        function = {'kind': 'function', 'function': 'tick'}
        for replay_state in ('running', 'paused'):
            with self.subTest(replay_state=replay_state):
                _, states, commands, _, _ = self._run_controls([
                    (None, {'command': 'insert_breakpoint', 'breakpoint': function}),
                ], replay_state=replay_state)
                rejected = next(item for item in states if item.get('command_error')
                                and item.get('last_command_sequence') == 1)
                self.assertEqual(rejected['command_error']['code'], 'target_not_stopped')
                self.assertFalse(any(command.startswith('-break-insert "')
                                     and command != '-break-insert -f -t HostV2_Init'
                                     for command in commands))

        def install_watchpoint_breakpoint(_debugger, selected, _catalog):
            """模拟GDB解析运行期断点并写回解析位置与编号。"""
            selected['breakpoints'][0]['debugger_ids'] = ['2']
            selected['breakpoints'][0]['locations'] = [{'source': 'module.c', 'line': 1}]
            return ['2'], []

        _, states, commands, _, _ = self._run_controls([
            (self._stop_event('watchpoint-trigger'),
             {'command': 'insert_breakpoint', 'breakpoint': function}),
        ], breakpoint_installer=install_watchpoint_breakpoint)
        inserted = next(item for item in states if item.get('last_command') == 'insert_breakpoint'
                        and item.get('state') == 'watchpoint_hit')
        self.assertIsNone(inserted['command_error'])
        self.assertEqual(inserted['breakpoints'][-1]['debugger_ids'], ['2'])
        self.assertEqual(commands.count('-break-insert -f -t HostV2_Init'), 1)

    def test_dynamic_breakpoint_validation_duplicate_and_gdb_failure_preserve_state(self):
        """动态插入校验过期源码和重复请求，GDB失败时保留暂停和既有断点。"""
        function = {'kind': 'function', 'function': 'tick'}
        stale_line = dict(self.source_settings['breakpoints'][0], sha256='stale')
        installed = []

        def install_valid_breakpoint(_debugger, selected, _catalog):
            """仅把合法断点添加到已安装集合并更新回执状态。"""
            item = selected['breakpoints'][0]
            if any(current.get('function') == item.get('function') for current in installed):
                raise SourceDebugError('duplicate GDB breakpoint')
            installed.append(dict(item))
            item['debugger_ids'] = [str(1 + len(installed))]
            item['locations'] = [{'source': 'module.c', 'line': 1}]
            return item['debugger_ids'], []

        _, states, commands, _, _ = self._run_controls([
            (self._stop_event('breakpoint-hit'),
             {'command': 'insert_breakpoint', 'breakpoint': stale_line}),
            (None, {'command': 'insert_breakpoint', 'breakpoint': function}),
            (None, {'command': 'insert_breakpoint', 'breakpoint': function}),
        ], breakpoint_installer=install_valid_breakpoint)
        errors_by_sequence = {}
        for item in states:
            sequence = item.get('last_command_sequence')
            if item.get('command_error') and sequence in (1, 3):
                errors_by_sequence[sequence] = item
        errors = [errors_by_sequence[sequence] for sequence in (1, 3)]
        self.assertEqual(len(errors_by_sequence), 2)
        self.assertTrue(all(item['command_error']['code'] == 'breakpoint_insert_rejected'
                            for item in errors))
        self.assertEqual(len(errors[0]['breakpoints']), 1)
        self.assertEqual(len(errors[1]['breakpoints']), 2)
        self.assertFalse(any(command.startswith('-break-insert "')
                             and command != '-break-insert -f -t HostV2_Init'
                             for command in commands))


    def test_dynamic_breakpoint_delete_failure_keeps_current_gdb_id(self):
        """GDB拒绝动态删除时保留断点和ID，并确认该命令错误。"""
        original = dict(self.source_settings['breakpoints'][0])
        debugger_rejection = GdbCommandError('breakpoint is not deletable')

        def install_initial(_debugger, selected, _catalog):
            """给初始断点记录与其GDB对应的ID。"""
            selected['breakpoints'][0]['debugger_ids'] = ['2']
            selected['breakpoints'][0]['locations'] = [{'source': 'module.c', 'line': 1}]
            return ['2'], []

        _, states, commands, _, _ = self._run_controls([
            (self._stop_event('breakpoint-hit'),
             {'command': 'delete_breakpoint', 'breakpoint': original}),
        ], rejected={'-break-delete 2': debugger_rejection},
           breakpoint_installer=install_initial)
        rejected = next(item for item in states if item.get('command_error')
                        and item.get('last_command_sequence') == 1)
        self.assertEqual(rejected['command_error']['code'], 'breakpoint_delete_rejected')
        self.assertEqual(rejected['breakpoints'][0]['debugger_ids'], ['2'])
        self.assertTrue(rejected['inferior_stopped'])
        self.assertIn('-break-delete 2', commands)

    def test_pause_interrupts_gdb_with_replay_channel_and_recovers(self):
        """有时间轴控制文件时也真实打断C，确认停驻后可step、next、continue恢复。"""
        result, states, commands, timeline, debugger = self._run_controls([
            (None, 'pause'),
            ('*stopped,reason="signal-received",signal-name="SIGINT",thread-id="1",frame={func="tick",line="1"}', None),
            (None, 'step'),
            (self._stop_event('end-stepping-range'), 'next'),
            (self._stop_event('end-stepping-range'), 'continue'),
        ])
        self.assertEqual(result, 0)
        self.assertIn('-gdb-set mi-async on', commands)
        self.assertIn('-exec-interrupt --all', commands)
        for command in ('-exec-step', '-exec-next', '-exec-continue'):
            self.assertTrue(any(value == command or value.startswith(command + ' --thread ') for value in commands))
        pausing = next(item for item in states if item['state'] == 'pausing')
        self.assertFalse(pausing['inferior_stopped'])
        self.assertTrue(pausing['interrupt_pending'])
        paused = next(item for item in states if item['state'] == 'paused')
        self.assertTrue(paused['inferior_stopped'])
        self.assertFalse(paused['interrupt_pending'])
        self.assertEqual(paused['last_command_sequence'], 1)
        self.assertEqual(paused['thread_id'], '1')
        timeline.assert_not_called()
        debugger.close.assert_called_once()

    def test_pause_pending_is_not_overwritten_by_replay_paused(self):
        """帧边界暂停状态不能覆盖等待真实GDB停驻的pausing确认。"""
        _, states, _, _, _ = self._run_controls([
            (None, 'pause'),
            ('*stopped,reason="signal-received",signal-name="SIGINT",frame={func="tick",line="1"}', None),
        ], replay_state='paused')
        self.assertEqual(states[2]['state'], 'pausing')
        self.assertTrue(states[2]['interrupt_pending'])

    def test_resume_waits_for_interrupt_confirmation(self):
        """暂停未确认时拒绝恢复，保留中断待确认状态且不向时间轴写入操作。"""
        _, states, commands, timeline, _ = self._run_controls([
            (None, 'pause'), (None, 'continue'),
            ('*stopped,reason="signal-received",signal-name="SIGINT",thread-id="1",frame={func="tick",line="1"}', None),
        ])
        rejected = next(item for item in states if item.get('command_error'))
        self.assertEqual(rejected['command_error']['code'], 'interrupt_pending')
        self.assertTrue(rejected['interrupt_pending'])
        self.assertEqual(commands.count('-exec-continue'), 1)
        timeline.assert_not_called()

    def test_startup_pause_accepts_source_step_next_finish_before_bootstrap(self):
        """初始化前真实暂停可连续源码单步和跳出，随后仍安装断点并正常退出。"""
        result, states, commands, _, _ = self._run_controls([
            (None, 'pause'),
            ('*stopped,reason="signal-received",signal-name="SIGINT",thread-id="1",frame={func="entry",line="1"}', 'step'),
            (self._stop_event('end-stepping-range', 'entry'), 'next'),
            (self._stop_event('end-stepping-range', 'entry'), 'finish'),
            (self._stop_event('function-finished', 'caller'), None),
            (None, 'continue'),
            (self._stop_event('breakpoint-hit', 'HostV2_Init'), None),
        ], bootstrap=False)
        self.assertEqual(result, 0)
        self.assertIn('-exec-step --thread 1', commands)
        self.assertIn('-exec-next --thread 1', commands)
        self.assertIn('-exec-finish --thread 1', commands)
        self.assertTrue(any(item.get('reason') == 'function-finished' for item in states))

    def test_timeline_resume_waits_for_interrupt_confirmation(self):
        """时间轴run不能绕过源码暂停待确认状态，命令被明确确认并拒绝。"""
        _, states, commands, timeline, _ = self._run_controls([
            (None, 'pause'),
            (None, {'command': 'replay_control', 'replay_command': 'run'}),
            ('*stopped,reason="signal-received",signal-name="SIGINT",thread-id="1",frame={func="tick",line="1"}', None),
        ])
        rejected = next(item for item in states if item.get('command_error'))
        self.assertEqual(rejected['command_error']['code'], 'interrupt_pending')
        self.assertEqual(rejected['last_command_sequence'], 2)
        self.assertEqual(commands.count('-exec-continue'), 1)
        timeline.assert_not_called()

    def test_timeline_configuration_ack_preserves_pending_pause(self):
        """待确认暂停期间更新时间轴配置能确认序号，同时保持pausing及中断标志。"""
        _, states, _, timeline, _ = self._run_controls([
            (None, 'pause'),
            (None, {'command': 'replay_control', 'replay_command': 'configure',
                    'options': {'playback_speed': 2.0}}),
            ('*stopped,reason="signal-received",signal-name="SIGINT",thread-id="1",frame={func="tick",line="1"}', None),
        ])
        configured = next(item for item in states if item.get('last_command_sequence') == 2)
        self.assertEqual(configured['state'], 'pausing')
        self.assertTrue(configured['interrupt_pending'])
        timeline.assert_called_once_with(str(self.replay_control), 'configure', playback_speed=2.0)

    def test_pause_confirmation_timeout_closes_session(self):
        """GDB确认请求却未产生停驻事件时有界失败并回收会话，禁止永久pausing。"""
        import itertools
        self.command.write_text(json.dumps({'sequence': 1, 'command': 'pause'}), encoding='utf-8')
        debugger = self._fake_debugger([
            self._stop_event('breakpoint-hit', 'HostV2_Init'),
        ])()
        with patch('source_debugger.load_source_catalog', return_value=self.catalog), \
                patch('source_debugger._gdb_path', return_value=self.root / 'gdb.exe'), \
                patch('source_debugger.GdbMiSession', return_value=debugger), \
                patch('source_debugger._install_user_breakpoints', return_value=([], [])), \
                patch('source_debugger.time.monotonic', side_effect=itertools.count()), \
                patch('control_channel.read_control_state', return_value={}):
            with self.assertRaisesRegex(SourceDebugError, '未确认目标停驻'):
                run_source_debugger(self._spec(), self.job)
        self.assertTrue(debugger.closed)
        self.assertEqual(json.loads(self.status.read_text(encoding='utf-8'))['state'], 'failed')

    def test_status_read_retries_transient_permission_error(self):
        """Windows状态文件原子替换的短暂占用只作有界重读，永久失败仍明确上报。"""
        from source_debugger import read_source_debug_status
        with patch('pathlib.Path.read_text', side_effect=[PermissionError('busy'), '{"state":"paused"}']), \
                patch('source_debugger.time.sleep') as wait:
            self.assertEqual(read_source_debug_status(self.job)['state'], 'paused')
        wait.assert_called_once_with(0.01)
        with patch('pathlib.Path.read_text', side_effect=PermissionError('busy')), \
                patch('source_debugger.time.sleep') as wait:
            with self.assertRaisesRegex(SourceDebugError, 'busy'):
                read_source_debug_status(self.job)
        self.assertEqual(wait.call_count, 3)

    def test_pause_while_stopped_is_idempotent(self):
        """目标已经停驻时重复pause只确认命令，不重复发送中断。"""
        _, states, commands, _, _ = self._run_controls([
            (self._stop_event('breakpoint-hit'), 'pause'),
        ])
        self.assertNotIn('-exec-interrupt --all', commands)
        self.assertEqual(states[-2]['state'], 'breakpoint_hit')
        self.assertTrue(states[-2]['inferior_stopped'])

    def test_pause_rejection_is_recoverable(self):
        """GDB明确拒绝暂停时发布命令错误，后续worker仍能正常退出。"""
        result, states, _, _, _ = self._run_controls([(None, 'pause')],
            rejected={'-exec-interrupt --all': GdbCommandError('interrupt unavailable')})
        self.assertEqual(result, 0)
        rejected = next(item for item in states if item.get('command_error'))
        self.assertEqual(rejected['command_error']['code'], 'interrupt_rejected')
        self.assertFalse(rejected['inferior_stopped'])

    def test_finish_executes_and_publishes_function_finished_pause(self):
        """停驻函数可finish，真实返回事件发布paused并能继续执行。"""
        result, states, commands, _, _ = self._run_controls([
            (self._stop_event('breakpoint-hit'), 'finish'),
            (self._stop_event('function-finished', 'caller'), None),
            (None, 'continue'),
        ])
        self.assertEqual(result, 0)
        self.assertIn('-exec-finish --thread 1', commands)
        self.assertTrue(any(item['state'] == 'stepping' and item['last_command'] == 'finish' for item in states))
        finished = next(item for item in states if item.get('reason') == 'function-finished')
        self.assertEqual(finished['state'], 'paused')
        self.assertEqual(finished['location']['function'], 'caller')

    def test_finish_root_frame_preserves_worker_and_stop_context(self):
        """根帧finish被保护，保持断点上下文并可继续执行，命令序号正常确认。"""
        result, states, commands, _, _ = self._run_controls([
            (self._stop_event('breakpoint-hit'), 'finish'), (None, 'continue'),
        ], depth='1')
        self.assertEqual(result, 0)
        self.assertNotIn('-exec-finish', commands)
        rejected = next(item for item in states if item.get('command_error'))
        self.assertEqual(rejected['command_error']['code'], 'finish_unavailable')
        self.assertEqual(rejected['state'], 'breakpoint_hit')
        self.assertEqual(rejected['location']['function'], 'tick')
        self.assertTrue(rejected['inferior_stopped'])
        self.assertEqual(rejected['last_command_sequence'], 1)
        self.assertIsNone(states[-1]['command_error'])

    def test_finish_gdb_rejection_preserves_session(self):
        """真实GDB根帧或展开失败回执被转换为可恢复提示，后续step仍成功。"""
        result, states, commands, _, _ = self._run_controls([
            (self._stop_event('breakpoint-hit'), 'finish'), (None, 'step'),
        ], rejected={'-exec-finish --thread 1': GdbCommandError('Cannot finish from root frame')})
        self.assertEqual(result, 0)
        rejected = next(item for item in states if item.get('command_error'))
        self.assertIn('Cannot finish from root frame', rejected['command_error']['message'])
        self.assertIn('-exec-step --thread 1', commands)

    def test_finish_while_running_requires_real_stop(self):
        """运行或仅帧边界暂停时拒绝finish，禁止降格成回灌单帧命令。"""
        result, states, commands, timeline, _ = self._run_controls([(None, 'finish')])
        self.assertEqual(result, 0)
        self.assertNotIn('-exec-finish', commands)
        self.assertNotIn('-stack-info-depth 2', commands)
        timeline.assert_not_called()
        rejected = next(item for item in states if item.get('command_error'))
        self.assertEqual(rejected['command_error']['code'], 'target_not_stopped')

    def test_finish_unknown_depth_is_rejected(self):
        """栈边界查询无有效深度时保留停驻，禁止猜测可以跳出。"""
        debugger = Mock()
        debugger.command.return_value = '1^done'
        with self.assertRaisesRegex(GdbCommandError, '无法确认调用栈边界'):
            _resume_source(debugger, 'finish')
        debugger.command.assert_called_once_with('-stack-info-depth 2')

    def test_interrupt_selects_original_windows_thread(self):
        """Windows辅助中断线程被切换回先前执行线程，单步定位保持真实源码帧。"""
        debugger = Mock()
        debugger.command.side_effect = [
            '1^done,threads=[{id="1",state="stopped"},{id="3",state="stopped"}]',
            '2^done,new-thread-id="1",frame={func="tick",line="7"}',
        ]
        thread, location = _select_interrupted_thread(debugger, {'thread-id': '3'}, '1')
        self.assertEqual(thread, '1')
        self.assertEqual(location['line'], 7)
        self.assertEqual(debugger.command.call_args_list, [call('-thread-info'), call('-thread-select 1')])

    def test_catalog_failure_publishes_failed_status(self):
        """构建读取失败后状态文件从starting收敛到failed。"""
        with patch('source_debugger.load_source_catalog', side_effect=SourceDebugError('stale build')):
            with self.assertRaisesRegex(SourceDebugError, 'stale build'):
                run_source_debugger(self._spec(), self.job)

        state = json.loads(self.status.read_text(encoding='utf-8'))
        self.assertEqual(state['state'], 'failed')
        self.assertIn('stale build', state['error'])

    def test_legacy_window_creates_manifest_bound_settings(self):
        """旧Tk入口的新配置包含manifest指纹，保留历史行断点兼容能力。"""
        settings = SourceDebuggerWindow._empty_settings(self.catalog)
        self.assertEqual(settings['manifest_sha256'], self.catalog['manifest_sha256'])
        settings['breakpoints'] = self.source_settings['breakpoints']
        from source_debugger import validate_source_debug_settings
        self.assertEqual(validate_source_debug_settings(settings, self.catalog)['breakpoints'][0]['line'], 1)

    def test_virtual_environment_debugger_uses_base_python_and_package_paths(self):
        """虚拟环境调试器用基础Python启动，并保留当前依赖搜索路径。"""
        executable, package_paths = _debugger_python()

        self.assertEqual(executable, Path(sys._base_executable))
        self.assertTrue(package_paths)
        self.assertTrue(all(Path(path).is_dir() for path in package_paths))
        self.assertTrue(any('site-packages' in path.casefold() for path in package_paths))

    def test_debugger_close_aborts_inferior_before_exiting_gdb(self):
        """GDB异常关闭先中止inferior，避免遗留仍在回放的Python进程。"""
        session = object.__new__(GdbMiSession)
        session.process = Mock()
        session.process.poll.return_value = None
        session.command = Mock(return_value='1^done')
        session._inferior_groups = {}
        session._inferior_lock = threading.Lock()

        session.close()

        self.assertEqual(session.command.call_args_list, [
            call('-exec-abort', timeout=3),
            call('-gdb-exit', timeout=3),
        ])
        session.process.wait.assert_called_once_with(timeout=3)

    def test_gdb_discovery_failure_publishes_failed_status(self):
        """缺少GDB时管理器发布明确失败，而不是保持启动中。"""
        with patch('source_debugger.load_source_catalog', return_value=self.catalog), \
                patch('source_debugger._gdb_path', side_effect=SourceDebugError('gdb missing')):
            with self.assertRaisesRegex(SourceDebugError, 'gdb missing'):
                run_source_debugger(self._spec(), self.job)

        self.assertEqual(json.loads(self.status.read_text(encoding='utf-8'))['state'], 'failed')

    def test_debugger_close_failure_publishes_failed_instead_of_success(self):
        """GDB关闭失败时不得保留completed成功终态。"""
        debugger_type = self._fake_debugger([
            '*stopped,reason="breakpoint-hit",frame={func="HostV2_Init",line="1"}',
            '*stopped,reason="exited-normally",exit-code="0"',
        ])

        def make_debugger(*arguments):
            """创建关闭操作失败的调试器替身。"""
            debugger = debugger_type(*arguments)
            debugger.close = Mock(side_effect=SourceDebugError('GDB close failed'))
            return debugger

        with patch('source_debugger.load_source_catalog', return_value=self.catalog), \
                patch('source_debugger._gdb_path', return_value=self.root / 'gdb.exe'), \
                patch('source_debugger.GdbMiSession', make_debugger), \
                patch('source_debugger._install_user_breakpoints', return_value=([], [])):
            with self.assertRaisesRegex(SourceDebugError, 'GDB close failed'):
                run_source_debugger(self._spec(), self.job)

        status = json.loads(self.status.read_text(encoding='utf-8'))
        self.assertEqual(status['state'], 'failed')
        self.assertIn('GDB close failed', status['error'])

        """03时间轴请求写入回灌控制文件时只有GDB管理器作为写者。"""
        self.command.write_text(json.dumps({
            'sequence': 1,
            'command': 'replay_control',
            'replay_command': 'run_all',
            'options': {},
        }), encoding='utf-8')
        debugger_type = self._fake_debugger([
            '*stopped,reason="breakpoint-hit",frame={func="HostV2_Init",line="1"}',
            '*stopped,reason="exited-normally",exit-code="0"',
        ])
        with patch('source_debugger.load_source_catalog', return_value=self.catalog), \
                patch('source_debugger._gdb_path', return_value=self.root / 'gdb.exe'), \
                patch('source_debugger.GdbMiSession', debugger_type), \
                patch('source_debugger._install_user_breakpoints', return_value=([], [])), \
                patch('control_channel.send_control_command') as send_control:
            self.assertEqual(run_source_debugger(self._spec(), self.job), 0)

        send_control.assert_called_once_with(str(self.replay_control), 'run_all')
        self.assertEqual(json.loads(self.status.read_text(encoding='utf-8'))['state'], 'completed')

    def test_stop_write_failure_publishes_failed_and_closes_debugger(self):
        """停止命令写入失败后快速失败并关闭GDB会话，不无限等待。"""
        self.command.write_text(json.dumps({'sequence': 1, 'command': 'stop'}), encoding='utf-8')
        debugger_type = self._fake_debugger([
            '*stopped,reason="breakpoint-hit",frame={func="HostV2_Init",line="1"}',
        ])
        debugger_instances = []

        def make_debugger(*arguments):
            """记录管理器创建的调试会话以检查失败后的回收。"""
            debugger = debugger_type(*arguments)
            debugger_instances.append(debugger)
            return debugger

        with patch('source_debugger.load_source_catalog', return_value=self.catalog), \
                patch('source_debugger._gdb_path', return_value=self.root / 'gdb.exe'), \
                patch('source_debugger.GdbMiSession', side_effect=make_debugger), \
                patch('source_debugger._install_user_breakpoints', return_value=([], [])), \
                patch('control_channel.send_control_command', side_effect=OSError('control locked')):
            with self.assertRaisesRegex(SourceDebugError, '有界退出'):
                run_source_debugger(self._spec(), self.job)

        state = json.loads(self.status.read_text(encoding='utf-8'))
        self.assertEqual(state['state'], 'failed')
        self.assertIn('control locked', state['error'])
        self.assertTrue(debugger_instances[0].closed)

    def test_source_breakpoint_edits_are_locked_during_active_debug(self):
        """活动调试期间源码断点增删入口都拒绝修改持久配置。"""
        window = object.__new__(SourceDebuggerWindow)
        window.app = SimpleNamespace(process=object(), source_debug_control_path='commands.json')
        window._configuration_widgets = []
        window._configuration_locked = None
        window.status_text = SimpleNamespace(set=lambda _message: None)
        window.current_source = 'module.c'
        window.catalog = self.catalog
        window.settings = {
            'breakpoints': [{'source': 'module.c', 'line': 1, 'sha256': 'source-hash'}],
            'watchpoints': [{'expression': 'global_value'}],
        }
        original_settings = json.loads(json.dumps(window.settings))
        window._save_settings = lambda: self.fail('活动调试期间不应保存断点配置')

        self.assertEqual(window._toggle_line_breakpoint(SimpleNamespace(y=1)), 'break')
        window._remove_breakpoint()
        window._add_watchpoint()
        window._remove_watchpoint()
        window._clear_breakpoints()
        self.assertTrue(window._configuration_locked)
        self.assertEqual(window.settings, original_settings)

    def test_expected_build_ignores_a_changed_active_pointer(self):
        """源码调试worker按启动时manifest加载，即使active指针随后变化。"""
        state = self.root / '.public-studio'
        output = state / 'current-host' / 'builds' / 'pinned'
        output.mkdir(parents=True)
        snapshot = output / 'snapshot'
        snapshot.mkdir()
        dll = output / 'PUBLIC_TARGET_HostSim_v2.dll'
        dll.write_bytes(b'pinned host')
        manifest_path = output / 'manifest.json'
        manifest = {
            'repo': str(self.root),
            'snapshot': str(snapshot),
            'contract': CONTRACT,
            'build_exit_code': 0,
            'source_digest': 'pinned-source',
            'dll_sha256': hashlib.sha256(dll.read_bytes()).hexdigest(),
            'host_files': {},
            'files': [],
        }
        manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
        (state / 'current-host').mkdir(exist_ok=True)
        (state / 'current-host' / 'active.json').write_text('{invalid}', encoding='utf-8')
        expected = {
            'repo': str(self.root),
            'manifest_path': str(manifest_path),
            'manifest_sha256': hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
            'dll_path': str(dll),
            'dll_sha256': manifest['dll_sha256'],
            'source_digest': manifest['source_digest'],
        }

        with patch('current_runtime.workspace', side_effect=lambda value: Path(value)), \
                patch('current_runtime.state_dir', return_value=state), \
                patch('sim_runtime.home', return_value=self.root):
            loaded_path, loaded_manifest = active_build(self.root, expected_build=expected)

        self.assertEqual(loaded_path.resolve(), dll.resolve())
        self.assertEqual(loaded_manifest['source_digest'], 'pinned-source')

    def test_source_window_recovers_the_pinned_build_after_reopen(self):
        """活动调试重新打开窗口后可恢复本次固定构建供只读浏览。"""
        expected = {
            'repo': str(self.root),
            'manifest_path': str(self.root / 'manifest.json'),
            'manifest_sha256': 'manifest-hash',
            'dll_path': str(self.root / 'host.dll'),
            'dll_sha256': 'dll-hash',
            'source_digest': 'source-digest',
        }
        inferior_job = self.job / 'source_debug_inferior' / 'job.json'
        inferior_job.parent.mkdir()
        inferior_job.write_text(json.dumps({'expected_build': expected}), encoding='utf-8')
        window = object.__new__(SourceDebuggerWindow)
        window.app = SimpleNamespace(
            job=self.job,
            process=object(),
            source_debug_control_path='commands.json',
            repo=SimpleNamespace(get=lambda: str(self.root)),
            source_debug_configs={},
        )
        window._configuration_widgets = []
        window._configuration_locked = None
        window._stale_settings = None
        window.catalog = None
        window.status_text = SimpleNamespace(set=lambda _message: None)
        window.build_text = SimpleNamespace(set=lambda _message: None)

        class FakeTree:
            """模拟源码文件树的目录插入和选择接口。"""

            def __init__(self):
                """初始化空的树项目集合。"""
                self.items = []

            def delete(self, *_items):
                """清除当前所有模拟树项目。"""
                self.items.clear()

            def get_children(self):
                """返回已创建的模拟树项目标识。"""
                return list(self.items)

            def insert(self, _parent, _position, **_options):
                """分配并记录一个模拟树项目标识。"""
                item_id = str(len(self.items))
                self.items.append(item_id)
                return item_id

            def selection_set(self, _item):
                """接受源码文件选择操作。"""
                return None

            def focus(self, _item):
                """接受源码文件焦点操作。"""
                return None

        class FakeList:
            """模拟断点和watchpoint列表显示。"""

            def delete(self, *_items):
                """接受列表清空操作。"""
                return None

            def insert(self, *_items):
                """接受列表项目插入操作。"""
                return None

        window.file_tree = FakeTree()
        window.global_box = SimpleNamespace(configure=lambda **_options: None)
        window.breakpoint_list = FakeList()
        window.watchpoint_list = FakeList()
        window._load_source = lambda _relative: None

        with patch('source_debugger_ui.load_source_catalog', return_value=self.catalog) as load_catalog:
            window.reload_catalog()

        self.assertTrue(window._configuration_locked)
        self.assertIs(window.catalog, self.catalog)
        load_catalog.assert_called_once_with(str(self.root), expected_build=expected)

    def test_reloading_selected_source_preserves_the_stopped_line(self):
        """Treeview延迟选择事件重载同一源码时保留GDB停止行标记。"""
        self.source.write_text('void tick(void) { }\n', encoding='utf-8')
        window = object.__new__(SourceDebuggerWindow)
        window.catalog = {'files': {'module.c': {'path': str(self.source)}}}
        window.current_source = 'module.c'
        window.current_line = 1
        window.settings = None
        window.status_text = SimpleNamespace(set=lambda _message: None)

        class FakeText:
            """记录源码文本控件的高亮操作。"""

            def __init__(self):
                """初始化模拟标签记录。"""
                self.tags = []

            def configure(self, **_options):
                """接受只读状态配置。"""
                return None

            def delete(self, *_arguments):
                """接受文本清空操作。"""
                return None

            def insert(self, *_arguments):
                """接受源码文本插入操作。"""
                return None

            def tag_remove(self, *_arguments):
                """接受旧行高亮清除操作。"""
                return None

            def tag_add(self, tag, *_arguments):
                """记录新源码行高亮标签。"""
                self.tags.append(tag)

            def see(self, *_arguments):
                """接受滚动到停止行的操作。"""
                return None

        window.code = FakeText()
        window.gutter = FakeText()
        window._has_breakpoint = lambda _relative, _line: False

        window._load_source('module.c')

        self.assertEqual(window.current_line, 1)
        self.assertIn('current-line', window.code.tags)
        self.assertIn('current-line', window.gutter.tags)

    def test_invalid_replay_condition_publishes_failed_source_status(self):
        """时间轴条件校验早退会写failed状态，不遗留starting。"""
        app = self._start_fixture('invalid condition')
        source_debug = {'source_digest': 'source-digest', 'dll_sha256': 'dll-hash'}

        with patch('sim_app.require_current_host'), \
                patch('sim_app.state_dir', return_value=self.root / '.public-studio'), \
                patch('engineering_paths.check_export_path', side_effect=lambda path, _repo: Path(path)), \
                patch('sim_app._spawn_owned_process_tree') as start_process, \
                patch('sim_app.messagebox.showerror'):
            Workbench._start(app, 'run', source_debug=source_debug)

        start_process.assert_not_called()
        state = json.loads(Path(app.source_debug_status_path).read_text(encoding='utf-8'))
        self.assertEqual(state['state'], 'failed')
        self.assertIn('条件校验失败', state['error'])
        self.assertEqual(state['source_digest'], 'source-digest')
        self.assertEqual(json.loads((app.job / 'status.json').read_text(encoding='utf-8'))['state'], 'failed')

    def test_worker_spawn_failure_publishes_failed_source_status(self):
        """Popen失败会绑定失败状态路径，状态文件不再停在starting。"""
        app = self._start_fixture()
        source_debug = {'source_digest': 'source-digest', 'dll_sha256': 'dll-hash'}

        with patch('sim_app.require_current_host'), \
                patch('sim_app.state_dir', return_value=self.root / '.public-studio'), \
                patch('engineering_paths.check_export_path', side_effect=lambda path, _repo: Path(path)), \
                patch('sim_app.worker_command', return_value=['python.exe', 'worker.py']), \
                patch('sim_app._spawn_owned_process_tree', side_effect=OSError('worker unavailable')), \
                patch('sim_app.messagebox.showerror'):
            Workbench._start(app, 'run', source_debug=source_debug)

        state = json.loads(Path(app.source_debug_status_path).read_text(encoding='utf-8'))
        self.assertEqual(state['state'], 'failed')
        self.assertIn('worker unavailable', state['error'])
        self.assertEqual(state['dll_sha256'], 'dll-hash')
        self.assertEqual(json.loads((app.job / 'status.json').read_text(encoding='utf-8'))['state'], 'failed')

    def test_failed_source_stop_write_can_escalate_to_confirmed_process_tree_kill(self):
        """GUI停止命令写失败后，取消路径可确认并回收自有任务进程树。"""
        process = SimpleNamespace(pid=1234)
        self.command.write_text('{}', encoding='utf-8')
        self.replay_control.write_text('{}', encoding='utf-8')
        self.status.write_text(json.dumps({
            'state': 'running', 'source_digest': 'source-digest', 'dll_sha256': 'dll-hash',
        }), encoding='utf-8')
        app = SimpleNamespace(
            process=process,
            debug_control_path=str(self.replay_control),
            source_debug_control_path=str(self.command),
            source_debug_status_path=str(self.status),
            job=self.job,
            debug_control_state='running',
            debug_status=Mock(),
            state=Mock(),
            progress=Mock(),
            _source_debug_command=lambda *_arguments, **_options: False,
        )
        app._debug_stop_replay = lambda: Workbench._debug_stop_replay(app)

        with patch('sim_app.messagebox.askyesno', return_value=True) as confirm, \
                patch('sim_app._terminate_owned_process_tree', return_value=True) as terminate:
            Workbench._cancel(app)

        confirm.assert_called_once()
        terminate.assert_called_once_with(process)
        self.assertIsNone(app.process)
        final_status = json.loads(self.status.read_text(encoding='utf-8'))
        self.assertEqual(final_status['state'], 'cancelled')
        self.assertEqual(final_status['source_digest'], 'source-digest')
        self.assertEqual(final_status['dll_sha256'], 'dll-hash')

    def test_confirmed_main_window_close_uses_process_tree_cleanup_and_publishes_source_terminal_state(self):
        """右上角关闭确认取消时走统一进程树回收并写入源码调试终态。"""
        process = SimpleNamespace(pid=1234)
        self.status.write_text(json.dumps({
            'state': 'stopping', 'source_digest': 'source-digest', 'dll_sha256': 'dll-hash',
        }), encoding='utf-8')
        app = SimpleNamespace(
            process=process,
            board_console=None,
            a2l_page=None,
            debug_control_path=str(self.replay_control),
            source_debug_control_path=str(self.command),
            source_debug_status_path=str(self.status),
            source_debug_sequence=0,
            source_debug_configs={},
            job=self.job,
            debug_control_state='stopping',
            debug_status=Mock(),
            state=Mock(),
            progress=Mock(),
            destroy=Mock(),
            _save=Mock(),
        )
        app._cancel = lambda **options: Workbench._cancel(app, **options)

        with patch('sim_app.messagebox.askyesno', return_value=True) as confirm, \
                patch('sim_app._terminate_owned_process_tree', return_value=True) as terminate:
            Workbench._close(app)

        confirm.assert_called_once_with('任务正在执行', '退出并取消当前任务？', parent=app)
        terminate.assert_called_once_with(process)
        app.destroy.assert_called_once_with()
        self.assertIsNone(app.process)
        status = json.loads(self.status.read_text(encoding='utf-8'))
        self.assertEqual(status['state'], 'cancelled')
        self.assertEqual(status['source_digest'], 'source-digest')
        self.assertEqual(status['dll_sha256'], 'dll-hash')

    def test_main_window_remains_open_when_confirmed_process_tree_kill_is_unverified(self):
        """右上角关闭无法确认回收任务树时保留窗口，不误报已经取消。"""
        process = SimpleNamespace(pid=1234)
        app = SimpleNamespace(
            process=process,
            board_console=None,
            a2l_page=None,
            debug_control_path=None,
            source_debug_control_path=None,
            source_debug_status_path=None,
            source_debug_sequence=0,
            source_debug_configs={},
            job=self.job,
            debug_control_state='running',
            debug_status=Mock(),
            state=Mock(),
            progress=Mock(),
            destroy=Mock(),
        )
        app._cancel = lambda **options: Workbench._cancel(app, **options)

        with patch('sim_app.messagebox.askyesno', return_value=True), \
                patch('sim_app._terminate_owned_process_tree', return_value=False) as terminate:
            Workbench._close(app)

        terminate.assert_called_once_with(process)
        self.assertIs(app.process, process)
        app.destroy.assert_not_called()

    def test_source_window_stop_uses_confirmed_fallback_when_command_fails(self):
        """源码窗口的停止按钮在控制写失败时转入有确认的强制终止。"""
        fallback = Mock()
        window = object.__new__(SourceDebuggerWindow)
        window.app = SimpleNamespace(
            process=object(),
            _debug_stop_replay=lambda: False,
            _cancel=fallback,
        )
        window.status_text = Mock()

        window.stop_debug()

        fallback.assert_called_once_with(retry_control=False)

    def test_gdb_reader_tracks_and_clears_inferior_process_handles(self):
        """MI线程组通知绑定inferior进程对象并在退出后释放句柄。"""
        output = [
            '=thread-group-started,id="i1",pid="4321"\n',
            '=thread-group-exited,id="i1"\n',
        ]
        process_record = {'pid': 4321, 'handle': 8765}
        session = object.__new__(GdbMiSession)
        session.process = SimpleNamespace(stdout=iter(output))
        session._inferior_groups = {}
        session._inferior_lock = threading.Lock()
        session._reader_error = None
        session._lines = SimpleNamespace(put=lambda _line: None)

        with patch('source_debugger._open_inferior_process', return_value=process_record) as open_process, \
                patch('source_debugger._close_inferior_process_handle') as close_handle, \
                patch('source_debugger._windows_kernel32') as kernel:
            kernel.return_value.WaitForSingleObject.return_value = 0
            session._read_output()

        open_process.assert_called_once_with('4321')
        close_handle.assert_called_once_with(process_record)
        self.assertEqual(session._inferior_groups, {})
        self.assertIsNone(session._reader_error)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows进程退出确认')
    def test_gdb_exit_notice_retains_handle_until_os_exit_confirmed(self):
        """GDB退出通知不能替代Windows对象退出，超时保留句柄交最终回收。"""
        process_record = {'pid': 4321, 'handle': 8765}
        session = object.__new__(GdbMiSession)
        session.process = SimpleNamespace(stdout=iter(['=thread-group-exited,id="i1"\n']))
        session._inferior_groups = {'i1': process_record}
        session._inferior_lock = threading.Lock()
        session._reader_error = None
        session._lines = queue.Queue()
        with patch('source_debugger._windows_kernel32') as kernel, \
                patch('source_debugger._close_inferior_process_handle') as close:
            kernel.return_value.WaitForSingleObject.return_value = 0x102
            session._read_output()
        kernel.return_value.WaitForSingleObject.assert_called_once_with(8765, 5000)
        close.assert_not_called()
        self.assertEqual(session._inferior_groups, {'i1': process_record})
        self.assertIn('退出尚未确认', str(session._reader_error))

    def test_gdb_reader_reports_inferior_binding_failure(self):
        """MI线程无法绑定inferior句柄时将明确错误返回控制命令。"""
        output = ['=thread-group-started,id="i1",pid="4321"\n']
        session = object.__new__(GdbMiSession)
        session.process = SimpleNamespace(stdout=iter(output), stdin=io.StringIO())
        session._inferior_groups = {}
        session._inferior_lock = threading.Lock()
        session._reader_error = None
        session._token = 0
        session._lines = queue.Queue()

        with patch('source_debugger._open_inferior_process', side_effect=SourceDebugError('权限不足')):
            session._read_output()

        with self.assertRaisesRegex(SourceDebugError, 'inferior生命周期跟踪失败.*权限不足'):
            session.command('-gdb-exit')

    def test_gdb_close_falls_back_to_process_tree_and_inferior_cleanup(self):
        """GDB关闭命令失败时强制回收GDB树并按绑定句柄清理inferior。"""
        process_record = {'pid': 4321, 'handle': 8765}
        session = object.__new__(GdbMiSession)
        session.process = Mock()
        session.process.poll.return_value = None
        session.command = Mock(side_effect=SourceDebugError('MI close failed'))
        session._reader = Mock()
        session._reader.is_alive.return_value = False
        session._inferior_groups = {'i1': process_record}
        session._inferior_lock = threading.Lock()

        with patch('source_debugger._terminate_gdb_process') as terminate_gdb, \
                patch('source_debugger._terminate_inferior_process') as terminate_inferior, \
                patch('source_debugger._close_inferior_process_handle') as close_handle:
            session.close()

        terminate_gdb.assert_called_once_with(session.process)
        terminate_inferior.assert_called_once_with(process_record)
        close_handle.assert_called_once_with(process_record)
        self.assertEqual(session._inferior_groups, {})
        session._reader.join.assert_called_once_with(timeout=5)

    def test_gdb_cleanup_retains_failed_handle_and_continues_other_groups(self):
        """单个inferior回收失败时保留其句柄并继续处理其它线程组。"""
        failed_record = {'pid': 4321, 'handle': 8765}
        completed_record = {'pid': 4322, 'handle': 8766}
        session = object.__new__(GdbMiSession)
        session._reader = Mock()
        session._reader.is_alive.return_value = False
        session._inferior_groups = {'i1': failed_record, 'i2': completed_record}
        session._inferior_lock = threading.Lock()

        with patch('source_debugger._terminate_inferior_process', side_effect=[
                SourceDebugError('termination failed'), None]) as terminate, \
                patch('source_debugger._close_inferior_process_handle') as close_handle, \
                self.assertRaisesRegex(SourceDebugError, 'inferior进程回收未全部确认'):
            session._terminate_remaining_inferiors()

        self.assertEqual(terminate.call_args_list, [call(failed_record), call(completed_record)])
        close_handle.assert_called_once_with(completed_record)
        self.assertEqual(session._inferior_groups, {'i1': failed_record})

    def test_gdb_cleanup_rejects_reader_timeout_before_snapshot(self):
        """MI输出线程未退出时不快照记录或宣称inferior已回收。"""
        process_record = {'pid': 4321, 'handle': 8765}
        session = object.__new__(GdbMiSession)
        session._reader = Mock()
        session._reader.is_alive.return_value = True
        session._inferior_groups = {'i1': process_record}
        session._inferior_lock = threading.Lock()

        with patch('source_debugger._terminate_inferior_process') as terminate, \
                self.assertRaisesRegex(SourceDebugError, '输出线程未退出'):
            session._terminate_remaining_inferiors()

        session._reader.join.assert_called_once_with(timeout=5)
        terminate.assert_not_called()
        self.assertEqual(session._inferior_groups, {'i1': process_record})

    def test_windows_gdb_termination_uses_bound_process_handle(self):
        """Windows异常关闭通过Popen持有的进程句柄终止GDB。"""
        class FakeProcess:
            """模拟由Popen启动并持有句柄的GDB进程。"""

            def __init__(self):
                """初始化为仍在运行的GDB进程。"""
                self.pid = 4321
                self.exit_code = None
                self.kill_calls = 0

            def poll(self):
                """返回模拟进程的退出码。"""
                return self.exit_code

            def wait(self, timeout=None):
                """记录GDB进程已退出并由Popen回收。"""
                self.exit_code = 0
                return 0

            def kill(self):
                """模拟通过Popen进程句柄终止GDB。"""
                self.kill_calls += 1

        process = FakeProcess()
        with patch('source_debugger.os.name', 'nt'), \
                patch('source_debugger.subprocess.run') as external_process_lookup:
            _terminate_gdb_process(process)

        self.assertEqual(process.kill_calls, 1)
        external_process_lookup.assert_not_called()
        self.assertEqual(process.poll(), 0)

    def test_windows_gdb_termination_accepts_exit_race_on_bound_handle(self):
        """GDB在终止调用前退出时不按可能复用的PID查找其他进程。"""
        process = Mock()
        process.poll.side_effect = [None, 0, 0]
        process.kill.side_effect = OSError('process exited')

        with patch('source_debugger.os.name', 'nt'):
            _terminate_gdb_process(process)

        process.kill.assert_called_once_with()
        process.wait.assert_called_once_with(timeout=5)

    def test_windows_gdb_termination_reports_bound_handle_failure(self):
        """已绑定GDB句柄终止失败且进程仍运行时保留明确错误。"""
        process = Mock()
        process.poll.side_effect = [None, None]
        process.kill.side_effect = OSError('access denied')

        with patch('source_debugger.os.name', 'nt'), \
                self.assertRaisesRegex(SourceDebugError, '已绑定进程句柄终止GDB.*access denied'):
            _terminate_gdb_process(process)

        process.wait.assert_not_called()

    def test_windows_inferior_termination_uses_bound_process_handle(self):
        """Windows inferior回收只作用于启动时绑定的进程对象句柄。"""
        process_record = {'pid': 4321, 'handle': 8765}
        kernel32 = SimpleNamespace(
            WaitForSingleObject=Mock(side_effect=[0x102, 0]),
            TerminateProcess=Mock(return_value=1),
        )
        with patch('source_debugger.os.name', 'nt'), \
                patch('source_debugger._windows_kernel32', return_value=kernel32):
            _terminate_inferior_process(process_record)

        kernel32.TerminateProcess.assert_called_once_with(8765, 0xC000013A)
        self.assertEqual(kernel32.WaitForSingleObject.call_args_list, [call(8765, 0), call(8765, 5000)])

    def test_windows_inferior_termination_accepts_process_exit_race(self):
        """TerminateProcess失败但同一句柄在等待期内退出时按成功处理。"""
        process_record = {'pid': 4321, 'handle': 8765}
        kernel32 = SimpleNamespace(
            WaitForSingleObject=Mock(side_effect=[0x102, 0]),
            TerminateProcess=Mock(return_value=0),
        )
        with patch('source_debugger.os.name', 'nt'), \
                patch('source_debugger._windows_kernel32', return_value=kernel32):
            _terminate_inferior_process(process_record)

        kernel32.TerminateProcess.assert_called_once_with(8765, 0xC000013A)
        self.assertEqual(kernel32.WaitForSingleObject.call_args_list, [call(8765, 0), call(8765, 5000)])

    def test_windows_inferior_termination_keeps_handle_when_termination_fails(self):
        """Windows inferior终止失败时保留对象句柄并返回失败。"""
        process_record = {'pid': 4321, 'handle': 8765}
        kernel32 = SimpleNamespace(
            WaitForSingleObject=Mock(side_effect=[0x102, 0x102]),
            TerminateProcess=Mock(return_value=0),
        )
        with patch('source_debugger.os.name', 'nt'), \
                patch('source_debugger._windows_kernel32', return_value=kernel32), \
                self.assertRaisesRegex(SourceDebugError, '无法终止绑定的inferior进程4321'):
            _terminate_inferior_process(process_record)

        self.assertEqual(process_record['handle'], 8765)

    def test_source_debug_worker_skips_active_pointer_preflight(self):
        """源码调试状态管理器能处理活动清单变化并发布自身失败状态。"""
        spec_path = self.job / 'job.json'
        spec_path.write_text(json.dumps({
            'operation': 'run',
            'home': str(self.root),
            'repo': str(self.root),
            'gcc': 'gcc',
            'git': '',
            'verification': 'live',
            'source_debug': {'status_path': str(self.status), 'command_path': str(self.command)},
        }), encoding='utf-8')

        def fail_with_source_status(spec, job_directory):
            """模拟源码调试管理器失败并发布对应状态文件。"""
            Path(spec['source_debug']['status_path']).write_text(json.dumps({
                'state': 'failed', 'error': 'stale build',
            }), encoding='utf-8')
            return 1

        with patch('sim_app.require_current_host', side_effect=AssertionError('stale active pointer preflight ran')), \
                patch('source_debugger.run_source_debugger', side_effect=fail_with_source_status):
            result = worker(spec_path)

        self.assertEqual(result, 1)
        self.assertEqual(json.loads(self.status.read_text(encoding='utf-8'))['state'], 'failed')
        self.assertEqual(json.loads((self.job / 'status.json').read_text(encoding='utf-8'))['state'], 'failed')

    def test_timeline_toolbar_controls_use_the_source_manager_channel(self):
        """03工具栏的运行与倍率命令进入管理器通道，不直接写回灌控制文件。"""
        requests = []
        app = SimpleNamespace(
            process=object(),
            debug_control_path='control.json',
            source_debug_control_path='source-commands.json',
            debug_status=SimpleNamespace(set=lambda _message: None),
            _update_breakpoint_status=lambda _state: None,
            _debug_set_follow=lambda _enabled: None,
            _source_debug_command=lambda command, **fields: requests.append((command, fields)) or True,
            _speed_value=lambda: 2.5,
        )

        with patch('sim_app.send_control_command') as direct_write:
            self.assertTrue(Workbench._debug_control(app, 'run_all'))
            Workbench._debug_set_speed(app)

        direct_write.assert_not_called()
        self.assertEqual(requests[0], ('replay_control', {'replay_command': 'run_all', 'options': {}}))
        self.assertEqual(requests[1], ('replay_control', {
            'replay_command': None,
            'options': {'playback_speed': 2.5},
        }))




class AtomicSourceDebugJsonTests(unittest.TestCase):
    """覆盖控制文件发布重试、并发临时文件隔离及失败后的原目标保护。"""

    def setUp(self):
        """创建独立控制文件，失败时应保留原JSON。"""
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.target = Path(self.temporary.name) / 'control.json'
        self.target.write_text('{"sequence": 7}\n', encoding='utf-8')

    def test_transient_conflicts_retry_then_publish(self):
        """短时共享冲突按5和10ms重试，最终完整替换原文件。"""
        replace = os.replace
        calls = []

        def replace_after_conflict(source, target):
            """前两次模拟共享冲突，最后一次执行真实原子替换。"""
            calls.append(source)
            if len(calls) < 3:
                raise PermissionError('busy')
            return replace(source, target)

        with patch('source_debugger.os.replace', side_effect=replace_after_conflict), \
                patch('source_debugger.time.sleep') as sleep:
            _atomic_json(self.target, {'sequence': 8, 'command': 'pause'})
        self.assertEqual(sleep.call_args_list, [call(0.005), call(0.01)])
        self.assertEqual(json.loads(self.target.read_text())['sequence'], 8)
        self.assertEqual(list(self.target.parent.glob('*.tmp')), [])

    def test_exhausted_retries_preserve_old_file_and_remove_temporary(self):
        """三次退避后仍占用则抛错，旧命令及其序号保持完整。"""
        with patch('source_debugger.os.replace', side_effect=PermissionError('busy')) as replace, \
                patch('source_debugger.time.sleep') as sleep:
            with self.assertRaises(PermissionError):
                _atomic_json(self.target, {'sequence': 8})
        self.assertEqual(replace.call_count, 4)
        self.assertEqual(sleep.call_args_list, [call(0.005), call(0.01), call(0.015)])
        self.assertEqual(json.loads(self.target.read_text())['sequence'], 7)
        self.assertEqual(list(self.target.parent.glob('*.tmp')), [])

    def test_windows_sharing_codes_are_retried(self):
        """WinError32/33即使映射为普通OSError，也按共享冲突处理并发布完整JSON。"""
        replace = os.replace
        for winerror in (32, 33):
            with self.subTest(winerror=winerror):
                error = OSError('sharing violation')
                error.winerror = winerror
                calls = []

                def transient_replace(source, target):
                    """首个回执携带Windows共享码，第二次调用执行真实替换。"""
                    calls.append(source)
                    if len(calls) == 1:
                        raise error
                    return replace(source, target)

                with patch('source_debugger.os.replace', side_effect=transient_replace), \
                        patch('source_debugger.time.sleep') as sleep:
                    _atomic_json(self.target, {'sequence': 8})
                sleep.assert_called_once_with(0.005)
                self.assertEqual(json.loads(self.target.read_text())['sequence'], 8)
                self.assertEqual(list(self.target.parent.glob('*.tmp')), [])

    def test_permanent_io_failure_is_not_retried(self):
        """磁盘等非共享错误立即传播，不消耗重试或损坏旧目标。"""
        with patch('source_debugger.os.replace', side_effect=OSError(28, 'disk full')) as replace, \
                patch('source_debugger.time.sleep') as sleep:
            with self.assertRaises(OSError):
                _atomic_json(self.target, {'sequence': 8})
        replace.assert_called_once()
        sleep.assert_not_called()
        self.assertEqual(json.loads(self.target.read_text())['sequence'], 7)
        self.assertEqual(list(self.target.parent.glob('*.tmp')), [])

    def test_partial_temporary_write_is_cleaned(self):
        """临时文件写入中途失败时同样清理自身文件并保留目标。"""
        write = Path.write_text

        def partial_write(path, *arguments, **keywords):
            """落下部分临时内容后模拟磁盘写入失败。"""
            write(path, '{', encoding='utf-8')
            raise OSError(28, 'disk full')

        with patch('source_debugger.Path.write_text', autospec=True, side_effect=partial_write):
            with self.assertRaises(OSError):
                _atomic_json(self.target, {'sequence': 8})
        self.assertEqual(json.loads(self.target.read_text())['sequence'], 7)
        self.assertEqual(list(self.target.parent.glob('*.tmp')), [])

    def test_same_process_writers_have_distinct_temporary_files(self):
        """同时发布不同状态时临时文件独立，目标始终为完整JSON。"""
        barrier = threading.Barrier(2)
        replace = os.replace
        sources, errors = [], []

        def synchronized_replace(source, target):
            """让两个发布者同时持有临时文件后再原子替换。"""
            if source not in sources:
                sources.append(source)
                barrier.wait(timeout=5)
            return replace(source, target)

        def publish(sequence):
            """收集子线程异常，确保并发写入错误不会漏过断言。"""
            try:
                _atomic_json(self.target, {'sequence': sequence})
            except Exception as error:
                errors.append(error)

        with patch('source_debugger.os.replace', side_effect=synchronized_replace):
            threads = [threading.Thread(target=publish, args=(value,)) for value in (8, 9)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=10)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(errors, [])
        self.assertEqual(len(set(sources)), 2)
        self.assertIn(json.loads(self.target.read_text())['sequence'], (8, 9))
        self.assertEqual(list(self.target.parent.glob('*.tmp')), [])


class ProcessTreeOwnershipTests(unittest.TestCase):
    """隔离模拟Windows API故障与生命周期，测试不终止运行测试的宿主。"""

    def test_job_is_kill_on_close_and_not_inheritable(self):
        """Job创建时设置关闭回收和句柄不可继承。"""
        kernel = Mock()
        kernel.CreateJobObjectW.return_value = 123
        self.assertEqual(process_tree._create_kill_on_close_job(kernel), 123)
        information = kernel.SetInformationJobObject.call_args.args[2]._obj
        self.assertEqual(information.BasicLimitInformation.LimitFlags, 0x2000)
        kernel.SmaintainerdleInformation.assert_called_once_with(123, 1, 0)
        kernel.CloseHandle.assert_not_called()

    def test_job_configuration_failure_closes_handle(self):
        """限制或句柄配置失败时关闭新Job且向上报告。"""
        for method in ('SetInformationJobObject', 'SmaintainerdleInformation'):
            with self.subTest(method=method):
                kernel = Mock()
                kernel.CreateJobObjectW.return_value = 123
                getattr(kernel, method).return_value = False
                with patch('process_tree.C.get_last_error', return_value=5, create=True):
                    with self.assertRaises(OSError):
                        process_tree._create_kill_on_close_job(kernel)
                kernel.CloseHandle.assert_called_once_with(123)

    def test_worker_job_is_singleton_across_threads(self):
        """多个会话并发初始化时仅创建和分配一次worker Job。"""
        kernel, handles = Mock(), []
        kernel.GetCurrentProcess.return_value = -1
        with patch('process_tree.os.name', 'nt'), \
                patch('process_tree._process_job_handle', None), \
                patch('process_tree._process_job_api', return_value=kernel), \
                patch('process_tree._create_kill_on_close_job', return_value=123) as create:
            threads = [threading.Thread(target=lambda: handles.append(process_tree.ensure_process_job()))
                       for _ in range(6)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=5)
            self.assertFalse(any(thread.is_alive() for thread in threads))
            self.assertEqual(handles, [123] * 6)
            create.assert_called_once_with(kernel)
            kernel.AssignProcessToJobObject.assert_called_once_with(123, -1)
            kernel.CloseHandle.assert_not_called()

    def test_worker_assignment_failure_closes_job_and_keeps_singleton_empty(self):
        """加入worker失败时释放Job，不缓存无效句柄。"""
        kernel = Mock()
        kernel.AssignProcessToJobObject.return_value = False
        with patch('process_tree.os.name', 'nt'), \
                patch('process_tree._process_job_handle', None), \
                patch('process_tree._process_job_api', return_value=kernel), \
                patch('process_tree._create_kill_on_close_job', return_value=123), \
                patch('process_tree.C.get_last_error', return_value=5, create=True):
            with self.assertRaises(OSError):
                process_tree.ensure_process_job()
            self.assertIsNone(process_tree._process_job_handle)
        kernel.CloseHandle.assert_called_once_with(123)

    def test_job_failure_prevents_gdb_launch(self):
        """进程保护失败时GDB尚未创建，由调试器错误边界发布原因。"""
        with patch('source_debugger.ensure_process_job', side_effect=OSError(5, 'job failed')), \
                patch('source_debugger.subprocess.Popen') as launch:
            with self.assertRaisesRegex(SourceDebugError, '进程树保护建立失败'):
                GdbMiSession('gdb', '.', {})
        launch.assert_not_called()

    def test_gdb_close_keeps_worker_job_alive(self):
        """正常会话关闭后保留进程级Job，worker仍能写终态或启动下一会话。"""
        process = Mock()
        process.stdout = io.StringIO('')
        process.stdin = io.StringIO()
        process.poll.return_value = 0
        with patch('source_debugger.ensure_process_job', return_value=123) as ensure, \
                patch('source_debugger.subprocess.Popen', return_value=process), \
                patch('process_tree._process_job_api') as job_api:
            session = GdbMiSession('gdb', '.', {})
            session.close()
        ensure.assert_called_once()
        job_api.assert_not_called()
        self.assertFalse(session._reader.is_alive())
        self.assertTrue(process.stdout.closed)
        self.assertTrue(process.stdin.closed)

    def test_spawn_assignment_failure_kills_suspended_child(self):
        """新worker尚未执行时分配Job失败，确认终止该进程并回收Job。"""
        kernel, process = Mock(), Mock()
        kernel.AssignProcessToJobObject.return_value = False
        with patch('process_tree.os.name', 'nt'), \
                patch('process_tree._process_job_api', return_value=kernel), \
                patch('process_tree._create_kill_on_close_job', return_value=123), \
                patch('process_tree._job_active_process_count', return_value=0), \
                patch('process_tree.C.get_last_error', return_value=5, create=True), \
                patch('process_tree.subprocess.Popen', return_value=process) as launch, \
                patch('process_tree._resume_suspended_process') as resume:
            with self.assertRaises(OSError):
                process_tree.spawn_owned_process_tree(['worker'], {}, '.', creationflags=0x08000000)
        self.assertEqual(launch.call_args.kwargs['creationflags'], 0x08000004)
        process.kill.assert_called_once()
        process.wait.assert_called_once_with(timeout=5)
        resume.assert_not_called()
        kernel.CloseHandle.assert_called_once_with(123)

    def test_spawn_creation_failure_closes_job(self):
        """Popen失败时回收已创建但尚无成员的Job。"""
        kernel = Mock()
        with patch('process_tree.os.name', 'nt'), \
                patch('process_tree._process_job_api', return_value=kernel), \
                patch('process_tree._create_kill_on_close_job', return_value=123), \
                patch('process_tree._job_active_process_count', return_value=0), \
                patch('process_tree.subprocess.Popen', side_effect=OSError('launch failed')):
            with self.assertRaises(OSError):
                process_tree.spawn_owned_process_tree(['worker'], {}, '.')
        kernel.CloseHandle.assert_called_once_with(123)

    def test_empty_nested_job_closes_without_waiting_for_job_signal(self):
        """嵌套Job成员归零后可关闭，Job句柄未置位不能误报仍有活动进程。"""
        kernel, process = Mock(), Mock()
        process._public_job_handle = 123
        process.poll.return_value = 0
        with patch('process_tree._process_job_api', return_value=kernel), \
                patch('process_tree._job_active_process_count', return_value=0):
            self.assertTrue(process_tree._terminate_windows_job_process_tree(process, 1))
        self.assertIsNone(process._public_job_handle)
        kernel.TerminateJobObject.assert_not_called()
        kernel.WaitForSingleObject.assert_not_called()
        kernel.CloseHandle.assert_called_once_with(123)
        process.wait.assert_called_once()

    def test_termination_waits_for_all_job_members(self):
        """终止Job后活动计数尚未归零时有界轮询，全部退出后释放句柄。"""
        kernel, process = Mock(), Mock()
        process._public_job_handle = 123
        process.poll.return_value = 0
        with patch('process_tree._process_job_api', return_value=kernel), \
                patch('process_tree._job_active_process_count', side_effect=[3, 2, 0]), \
                patch('process_tree.time.sleep') as sleep:
            self.assertTrue(process_tree._terminate_windows_job_process_tree(process, 1))
        kernel.TerminateJobObject.assert_called_once_with(123, 0xC000013A)
        sleep.assert_called_once()
        kernel.CloseHandle.assert_called_once_with(123)
        self.assertIsNone(process._public_job_handle)

    def test_job_timeout_keeps_handle_for_retry(self):
        """限定时间后仍有活动成员则返回失败并保留Job供再次清理。"""
        kernel, process = Mock(), Mock()
        process._public_job_handle = 123
        with patch('process_tree._process_job_api', return_value=kernel), \
                patch('process_tree._job_active_process_count', return_value=1), \
                patch('process_tree.time.monotonic', side_effect=[0.0, 2.0]):
            self.assertFalse(process_tree._terminate_windows_job_process_tree(process, 1))
        self.assertEqual(process._public_job_handle, 123)
        kernel.CloseHandle.assert_not_called()
        process.wait.assert_not_called()

    def test_spawn_resumes_only_after_assignment(self):
        """成功创建时先加入Job再恢复初始线程，保持调用方环境和窗口参数。"""
        kernel, process, order = Mock(), Mock(), []
        kernel.AssignProcessToJobObject.side_effect = lambda *args: order.append('assign') or True
        with patch('process_tree.os.name', 'nt'), \
                patch('process_tree._process_job_api', return_value=kernel), \
                patch('process_tree._create_kill_on_close_job', return_value=123), \
                patch('process_tree.subprocess.Popen', return_value=process), \
                patch('process_tree._resume_suspended_process', side_effect=lambda *args: order.append('resume')):
            result = process_tree.spawn_owned_process_tree(['worker'], {'A': 'B'}, '.')
        self.assertIs(result, process)
        self.assertEqual(order, ['assign', 'resume'])
        self.assertEqual(process._public_job_handle, 123)


if __name__ == '__main__':
    unittest.main()
