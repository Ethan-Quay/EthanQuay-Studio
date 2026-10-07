"""源码调试构建绑定、watchpoint白名单和GDB/MI解析回归测试。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_source_debugger.py

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from source_debugger import (
    SourceDebugError,
    GdbCommandError,
    _read_stopped_context,
    parse_mi_fields,
    _install_user_breakpoints,
    _read_command,
    load_source_catalog,
    parse_mi_record,
    read_source_debug_status,
    send_source_debug_command,
    validate_source_debug_settings,
)


class SourceDebuggerTests(unittest.TestCase):
    """验证断点只能绑定当前构建快照，且MI暂停上下文可正确解析。"""

    def setUp(self):
        """准备带源码、全局符号和构建指纹的最小活动构建目录。"""
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.snapshot = self.root / 'source'
        self.snapshot.mkdir()
        self.source = self.snapshot / 'src' / 'module.c'
        self.source.parent.mkdir()
        self.source.write_text('int value;\nvoid tick(void) {\n    value++;\n}\n', encoding='utf-8')
        self.output = self.root / 'build'
        self.output.mkdir()
        self.dll = self.output / 'host.dll'
        self.dll.write_bytes(b'host-dll')
        self.symbols = self.output / 'global_variables.json'
        self.symbols.write_text(json.dumps({
            'dll_sha256': 'dll-hash',
            'roots': [{'scope': 'global', 'name': 'value', 'source': 'src/module.c', 'line': 1}],
        }), encoding='utf-8')
        self.manifest = {
            'snapshot': str(self.snapshot),
            'output': str(self.output),
            'source_digest': 'source-digest',
            'dll_sha256': 'dll-hash',
            'compiler': {'path': 'PUBLIC_ROOT/toolchain/bin/gcc.exe'},
            'global_variables': {'file': self.symbols.name, 'sha256': self._sha(self.symbols)},
            'files': [{'source': 'src/module.c', 'compile_sha256': self._sha(self.source)}],
        }
        self.manifest_path = self.output / 'manifest.json'
        self.manifest_path.write_text('{}\n', encoding='utf-8')
        self.catalog = {
            'repo': str(self.root),
            'manifest_path': str(self.manifest_path),
            'manifest_sha256': self._sha(self.manifest_path),
            'source_digest': 'source-digest',
            'dll_sha256': 'dll-hash',
            'global_variables_sha256': self.manifest['global_variables']['sha256'],
            'files': {
                'src/module.c': {
                    'relative': 'src/module.c',
                    'path': str(self.source),
                    'sha256': self._sha(self.source),
                    'line_count': 4,
                },
            },
            'globals': {'value': {'name': 'value', 'scope': 'global'}},
        }

    def tearDown(self):
        """删除本测试创建的临时构建夹具。"""
        self.temporary.cleanup()

    @staticmethod
    def _sha(path):
        """返回夹具文件的SHA-256。"""
        import hashlib
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()

    def test_load_catalog_accepts_only_manifest_sources_and_symbols(self):
        """目录加载只收录manifest源码并校验全局符号目录指纹。"""
        with patch('current_runtime.active_build', return_value=(self.dll, self.manifest)):
            catalog = load_source_catalog(self.root)

        self.assertEqual(list(catalog['files']), ['src/module.c'])
        self.assertEqual(catalog['globals']['value']['source'], 'src/module.c')
        self.assertEqual(catalog['source_digest'], 'source-digest')

    def test_line_breakpoint_and_global_member_watchpoint_are_accepted(self):
        """当前快照中的源码行和已登记全局成员可绑定到断点配置。"""
        settings = {
            **{key: self.catalog[key] for key in (
                'repo', 'manifest_sha256', 'source_digest', 'dll_sha256', 'global_variables_sha256')},
            'breakpoints': [{'source': 'src/module.c', 'line': 3, 'sha256': self._sha(self.source)}],
            'watchpoints': [{'expression': 'value'}],
        }

        normalized = validate_source_debug_settings(settings, self.catalog)

        self.assertEqual(normalized['breakpoints'][0]['line'], 3)
        self.assertEqual(normalized['watchpoints'][0]['expression'], 'value')

    def test_stale_build_or_source_hash_is_rejected(self):
        """DLL构建变化或源码快照变化时禁止复用历史断点。"""
        settings = {
            **{key: self.catalog[key] for key in (
                'repo', 'manifest_sha256', 'source_digest', 'dll_sha256', 'global_variables_sha256')},
            'breakpoints': [{'source': 'src/module.c', 'line': 3, 'sha256': 'old-hash'}],
            'watchpoints': [],
        }
        with self.assertRaisesRegex(SourceDebugError, '文件指纹已变化'):
            validate_source_debug_settings(settings, self.catalog)

        settings['breakpoints'][0]['sha256'] = self._sha(self.source)
        settings['source_digest'] = 'old-build'
        with self.assertRaisesRegex(SourceDebugError, 'source_digest'):
            validate_source_debug_settings(settings, self.catalog)

    def test_watchpoint_expression_rejects_unregistered_or_executable_text(self):
        """watchpoint表达式只允许登记的全局根符号及成员访问。"""
        settings = {
            **{key: self.catalog[key] for key in (
                'repo', 'manifest_sha256', 'source_digest', 'dll_sha256', 'global_variables_sha256')},
            'breakpoints': [],
            'watchpoints': [{'expression': 'other_global'}],
        }
        with self.assertRaisesRegex(SourceDebugError, '不在当前DLL全局目录'):
            validate_source_debug_settings(settings, self.catalog)

        settings['watchpoints'] = [{'expression': 'value + system("bad")'}]
        with self.assertRaisesRegex(SourceDebugError, '仅支持变量、成员和常量下标'):
            validate_source_debug_settings(settings, self.catalog)

    def test_mi_stop_records_preserve_nested_frame_and_watch_values(self):
        """MI解析器保留嵌套源码帧和watchpoint前后值。"""
        line = ('*stopped,reason="watchpoint-trigger",'
                'wpt={number="2",exp="value"},'
                'value={old="0",new="1"},'
                'frame={func="tick",file="src/module.c",line="3"}')

        record = parse_mi_record(line)

        self.assertEqual(record['type'], 'stopped')
        self.assertEqual(record['fields']['frame']['line'], '3')
        self.assertEqual(record['fields']['value'], {'old': '0', 'new': '1'})

    def test_function_breakpoints_validate_and_deduplicate(self):
        """函数名区分大小写并去重，同时保留未声明kind的历史行断点。"""
        settings = {**self.catalog, 'breakpoints': [
            {'kind': 'function', 'function': 'tick'},
            {'kind': 'function', 'function': 'tick'},
            {'source': 'src/module.c', 'line': 3, 'sha256': self._sha(self.source)},
        ]}
        normalized = validate_source_debug_settings(settings, self.catalog)
        self.assertEqual(len(normalized['breakpoints']), 2)
        self.assertEqual(normalized['breakpoints'][0], {'kind': 'function', 'function': 'tick'})
        self.assertEqual(normalized['breakpoints'][1]['line'], 3)
        for name in ('tick()', 'tick; quit', '-t tick', 'tick\nquit', 'téck', '', None):
            with self.subTest(name=name), self.assertRaisesRegex(SourceDebugError, 'ASCII C函数名'):
                validate_source_debug_settings({**self.catalog, 'breakpoints': [
                    {'kind': 'function', 'function': name},
                ]}, self.catalog)

    def test_missing_or_stale_manifest_binding_is_rejected(self):
        """旧配置未绑定manifest或manifest变更时拒绝启动，不能沿用相同DLL掩盖变化。"""
        for manifest in (None, 'old-manifest'):
            with self.subTest(manifest=manifest), self.assertRaisesRegex(SourceDebugError, 'manifest_sha256'):
                validate_source_debug_settings({
                    **self.catalog, 'manifest_sha256': manifest,
                    'breakpoints': [{'kind': 'function', 'function': 'tick'}],
                }, self.catalog)

    def test_breakpoint_installation_requires_current_snapshot_location(self):
        """真实解析回执可安装函数及行断点，pending与外部文件回执必须失败。"""
        settings = {'breakpoints': [{'kind': 'function', 'function': 'tick'}], 'watchpoints': []}
        location = {'number': '2', 'addr': '0x1234', 'func': 'tick',
                    'fullname': self.source.as_posix(), 'line': '3'}
        session = Mock()
        session.command.return_value = '2^done,bkpt={' + ','.join(
            key + '=' + json.dumps(value) for key, value in location.items()) + '}'
        self.assertEqual(_install_user_breakpoints(session, settings, self.catalog), (['2'], []))
        session.command.assert_called_once_with('-break-insert "tick"')
        self.assertEqual(settings['breakpoints'][0]['locations'][0]['source'], 'src/module.c')
        bad_records = [
            {'number': '2', 'addr': '<PENDING>', 'pending': 'tick'},
            {**location, 'fullname': str(self.root / 'other' / 'src' / 'module.c')},
            {**location, 'line': '99'},
            {**location, 'addr': '<PENDING>'},
            {'number': '2', 'addr': '0x1234'},
        ]
        for record in bad_records:
            with self.subTest(record=record), self.assertRaises(SourceDebugError):
                session.command.return_value = '2^done,bkpt={' + ','.join(
                    key + '=' + json.dumps(value) for key, value in record.items()) + '}'
                _install_user_breakpoints(session, settings, self.catalog)

    def test_stopped_context_parses_named_frames_and_preserves_variable_values(self):
        """调用栈具名列表保留父帧和未知位置，局部变量保留入参、复合及优化值语义。"""
        session = Mock()
        session.command.side_effect = [
            '1^done,stack=[frame={level="0",func="tick",fullname="PUBLIC_ROOT/src/module.c",line="3",addr="0x1"},'
            'frame={level="1",func="main",file="driver.c",line="8"},frame={level="2",func="??"}]',
            '2^done,variables=[{name="limit",arg="1",type="int",value="7"},'
            '{name="message",type="char *",value="a,b=2"},'
            '{name="state",type="struct State"},{name="gone",type="int",value="<optimized out>"},'
            '{name="missing",value="<unavailable>"}]',
            '3^done,value="123"',
        ]
        context = _read_stopped_context(session, '4')
        self.assertEqual([frame['frame_id'] for frame in context['call_stack']], [0, 1, 2])
        self.assertEqual(context['call_stack'][0]['file'], 'PUBLIC_ROOT/src/module.c')
        self.assertEqual(context['call_stack'][1]['function'], 'main')
        self.assertIsNone(context['call_stack'][2]['line'])
        self.assertEqual(context['locals_frame_id'], 0)
        self.assertEqual(context['locals'][0], {
            'name': 'limit', 'type': 'int', 'value': '7', 'is_argument': True, 'value_status': 'available',
        })
        self.assertEqual(context['locals'][1]['value'], 'a,b=2')
        self.assertEqual([row['value_status'] for row in context['locals'][2:]],
                         ['not_expanded', 'optimized_out', 'unavailable'])
        self.assertEqual(context['inspection_errors'], [])
        self.assertEqual(context['time_ms'], 123)
        self.assertEqual([item.kwargs for item in session.command.call_args_list],
                         [{'timeout': 3}, {'timeout': 3}, {'timeout': 1}])
        self.assertEqual(session.command.call_args_list[0].args[0], '-stack-list-frames --thread 4')
        self.assertEqual(session.command.call_args_list[1].args[0],
                         '-stack-list-variables --thread 4 --frame 0 --simple-values')
        self.assertEqual(session.command.call_args_list[2].args[0], '-data-evaluate-expression now_ms')

    def test_stopped_context_query_failures_preserve_other_query_and_transport_errors(self):
        """MI查询拒绝只影响对应列表并明确回显，传输异常仍进入已有会话失败路径。"""
        session = Mock()
        session.command.side_effect = [
            GdbCommandError('No stack'), '2^done,variables=[{name="value",value="3"}]',
        ]
        context = _read_stopped_context(session, '1')
        self.assertEqual(context['call_stack'], [])
        self.assertEqual(context['locals'][0]['value'], '3')
        self.assertEqual(context['inspection_errors'][0]['code'], 'inspection_unavailable')
        session.command.side_effect = ['1^done,stack=[]', GdbCommandError('No frame')]
        context = _read_stopped_context(session, None)
        self.assertEqual(context['locals'], [])
        self.assertEqual(len(context['inspection_errors']), 1)
        session.command.side_effect = SourceDebugError('MI timeout')
        with self.assertRaisesRegex(SourceDebugError, 'MI timeout'):
            _read_stopped_context(session, '1')

    def test_stopped_context_rejects_malformed_lists_and_supports_empty_values(self):
        """无栈、无变量为合法空列表，畸形回执和非法帧号需明确报告查询失败。"""
        for stack, variables in (
                ('1^done,stack=[]', '2^done,variables=[]'),
                ('1^done,stack=[frame={func="tick"}]', '2^done,variables=[{}]'),
                ('1^done', '2^done,variables="invalid"')):
            with self.subTest(stack=stack):
                session = Mock()
                session.command.side_effect = [stack, variables]
                context = _read_stopped_context(session, '1')
                self.assertEqual(context['call_stack'], [])
                self.assertEqual(context['locals'], [])
                self.assertEqual(len(context['inspection_errors']), 0 if 'stack=[]' in stack else 2)
        self.assertEqual(parse_mi_fields('stack=[frame={level="0"},frame={level="1"}]')['stack'],
                         [{'frame': {'level': '0'}}, {'frame': {'level': '1'}}])

    def test_line_breakpoint_reports_requested_and_resolved_line_offset(self):
        """保留用户请求行，实际决议为下一可执行行时明确发布偏移，函数断点无请求行。"""
        settings = {'breakpoints': [{'source': 'src/module.c', 'line': 2}], 'watchpoints': []}
        session = Mock()
        session.command.return_value = '2^done,bkpt={number="2",addr="0x1234",func="tick",fullname=' + \
            json.dumps(self.source.as_posix()) + ',line="3"}'
        _install_user_breakpoints(session, settings, self.catalog)
        location = settings['breakpoints'][0]['locations'][0]
        self.assertEqual(settings['breakpoints'][0]['line'], 2)
        self.assertEqual({key: location[key] for key in (
            'requested_line', 'resolved_line', 'line_offset', 'relocated')},
            {'requested_line': 2, 'resolved_line': 3, 'line_offset': 1, 'relocated': True})
        settings['breakpoints'] = [{'kind': 'function', 'function': 'tick'}]
        _install_user_breakpoints(session, settings, self.catalog)
        location = settings['breakpoints'][0]['locations'][0]
        self.assertIsNone(location['requested_line'])
        self.assertIsNone(location['line_offset'])
        self.assertFalse(location['relocated'])

    def test_debug_command_api_sequences_and_prevents_unacknowledged_overwrite(self):
        """后端命令入口生成单调序号并等待运行时确认后再发送下一条。"""
        with tempfile.TemporaryDirectory() as temporary:
            job = Path(temporary)
            self.assertIsNone(read_source_debug_status(job))
            self.assertEqual(send_source_debug_command(job, 'continue'), 1)
            with self.assertRaisesRegex(SourceDebugError, '尚未被运行时确认'):
                send_source_debug_command(job, 'step')

            (job / 'source-debugger-status.json').write_text(
                json.dumps({'state': 'running', 'last_command_sequence': 1}),
                encoding='utf-8',
            )
            self.assertEqual(send_source_debug_command(job, 'step'), 2)
            command = json.loads((job / 'source-debugger-control.json').read_text(encoding='utf-8'))
            self.assertEqual(command, {'command': 'step', 'sequence': 2})
            self.assertEqual(read_source_debug_status(job)['state'], 'running')

    def test_debug_command_api_rejects_unknown_and_invalid_replay_commands(self):
        """后端命令入口只接受已定义控制命令和时间轴参数。"""
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaisesRegex(SourceDebugError, '不支持的源码调试命令'):
                send_source_debug_command(temporary, 'execute')
            with self.assertRaisesRegex(SourceDebugError, '不支持的字段'):
                send_source_debug_command(
                    temporary, 'replay_control', 'configure', {'shell': 'unsafe'},
                )

    def test_dynamic_breakpoint_commands_preserve_payload_and_sequence(self):
        """动态断点请求通过现有序号IPC传递精确断点对象并等待确认。"""
        with tempfile.TemporaryDirectory() as temporary:
            job = Path(temporary)
            breakpoint = {'kind': 'function', 'function': 'tick'}
            self.assertEqual(send_source_debug_command(
                job, 'insert_breakpoint', breakpoint=breakpoint), 1)
            request = json.loads((job / 'source-debugger-control.json').read_text(encoding='utf-8'))
            self.assertEqual(request, {
                'command': 'insert_breakpoint', 'breakpoint': breakpoint, 'sequence': 1,
            })
            with self.assertRaisesRegex(SourceDebugError, '尚未被运行时确认'):
                send_source_debug_command(job, 'delete_breakpoint', breakpoint=breakpoint)
            (job / 'source-debugger-status.json').write_text(
                json.dumps({'state': 'breakpoint_hit', 'inferior_stopped': True,
                            'last_command_sequence': 1}), encoding='utf-8')
            self.assertEqual(send_source_debug_command(
                job, 'delete_breakpoint', breakpoint=breakpoint), 2)

    def test_dynamic_breakpoint_command_requires_a_breakpoint_object(self):
        """动态断点命令拒绝缺失、附带错误参数或普通命令携带断点对象。"""
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaisesRegex(SourceDebugError, '必须携带断点对象'):
                send_source_debug_command(temporary, 'insert_breakpoint')
            with self.assertRaisesRegex(SourceDebugError, '不能携带时间轴参数'):
                send_source_debug_command(temporary, 'delete_breakpoint', replay_command='step',
                                          breakpoint={'source': 'module.c', 'line': 1})
            with self.assertRaisesRegex(SourceDebugError, '不能携带时间轴或断点参数'):
                send_source_debug_command(temporary, 'continue',
                                          breakpoint={'source': 'module.c', 'line': 1})

    def test_command_reader_ignores_non_object_json(self):
        """原子命令通道遇到非对象JSON时不抛出属性错误或推进序号。"""
        with tempfile.TemporaryDirectory() as temporary:
            command_path = Path(temporary) / 'command.json'
            command_path.write_text('[]', encoding='utf-8')
            self.assertEqual(_read_command(command_path, 4), (4, None))


if __name__ == '__main__':
    unittest.main()
