"""隔离验证逐文件删除授权、Windows真实执行及原始字节恢复。

AI协作草稿，责任工程师待确认。复用临时工程夹具，输出离线验证结果。
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_workspace_delete.py
from contextlib import nullcontext
import json
import os
from pathlib import Path
import threading
import unittest
from unittest.mock import patch

import workspace_delete as deletion
import workspace_permissions as permissions
import write_scope as scopes
from tests import test_workspace_permissions as fixtures


@unittest.skipUnless(os.name == 'nt', 'Windows句柄删除实现')
class DeleteTests(unittest.TestCase):
    """复用临时工程，所有删除操作仅作用于夹具文件。"""

    setUp = fixtures.PermissionTests.setUp

    def tools(self, callback=None):
        """绑定明确批准的宿主回调，并记录申请次数。"""
        self.requests = []

        def answer(proposal):
            """记录申请并由测试指定批准、拒绝或并发变化。"""
            self.requests.append(proposal)
            if callback is not None:
                return callback(proposal)
            return {**proposal, 'delete_confirmed': True}

        self.run.request_permissions = answer
        return permissions.bind_permission_tools(self.state, self.f.task_id, 'offline', self.run)

    def test_real_delete_and_restore_binary(self):
        """真实删除后从原始字节备份排他恢复，恢复不得覆盖同名文件。"""
        content = b'\x00\xfforiginal\r\n'
        self.f.target.write_bytes(content)
        result = self.tools()['delete_file']('notes/example.txt', '清理测试文件')
        self.assertTrue(result['success'], result)
        self.assertFalse(self.f.target.exists())
        token = result['backup_id']
        self.assertEqual((self.f.root / '.public-studio/undo' / (token + '.bin')).read_bytes(), content)
        preview = scopes.preview_backup(self.f.root, token)
        self.assertEqual(preview['restore_action'], 'create')
        self.f.target.write_bytes(b'new version')
        with self.assertRaises(ValueError):
            scopes.restore_backup(self.f.root, token, preview)
        self.assertEqual(self.f.target.read_bytes(), b'new version')
        self.f.target.unlink()
        preview = scopes.preview_backup(self.f.root, token)
        scopes.restore_backup(self.f.root, token, preview)
        self.assertEqual(self.f.target.read_bytes(), content)

    def test_denial_cached_for_current_turn(self):
        """工程师拒绝后本轮重复调用不会再次弹窗。"""
        tools = self.tools(lambda proposal: None)
        for _ in range(2):
            self.assertFalse(tools['delete_file']('notes/example.txt', '清理')['success'])
        self.assertEqual(len(self.requests), 1)
        self.assertTrue(self.f.target.exists())

    def test_explicit_confirmation_required(self):
        """返回申请数据仍须包含独立的明确删除确认。"""
        result = self.tools(lambda proposal: proposal)['delete_file']('notes/example.txt', '清理')
        self.assertFalse(result['success'])
        self.assertTrue(self.f.target.exists())

    def test_write_permission_cannot_delete(self):
        """已有工程写入批准仍触发删除申请，拒绝后文件保留。"""
        fixtures.PermissionTests.approve(self)
        result = self.tools(lambda proposal: None)['delete_file']('notes/example.txt', '清理')
        self.assertFalse(result['success'])
        self.assertEqual(self.requests[0]['mode'], 'delete_project')
        self.assertTrue(self.f.target.exists())

    def test_separate_request_consumed_once(self):
        """预先批准可执行一次，同名重建后再次申请。"""
        tools = self.tools()
        self.assertTrue(tools['request_permissions']('delete_project', ['notes/example.txt'], '清理')['success'])
        self.assertTrue(tools['delete_file']('notes/example.txt', '清理')['success'])
        self.assertFalse(self.state.deletions)
        self.f.target.write_bytes(b'old\n')
        self.assertTrue(tools['delete_file']('notes/example.txt', '清理')['success'])
        self.assertEqual(len(self.requests), 2)

    def test_changed_content_even_with_same_mtime(self):
        """同长度改写并恢复修改时间仍会使批准快照失效。"""
        def change(proposal):
            """批准期间模拟外部编辑。"""
            before = self.f.target.stat()
            self.f.target.write_bytes(b'NEW\n')
            os.utime(self.f.target, ns=(before.st_atime_ns, before.st_mtime_ns))
            return {**proposal, 'delete_confirmed': True}
        result = self.tools(change)['delete_file']('notes/example.txt', '清理')
        self.assertFalse(result['success'])
        self.assertEqual(self.f.target.read_bytes(), b'NEW\n')

    def test_same_name_replacement_rejected(self):
        """申请后以同内容替换文件不能继承原文件批准。"""
        def replace(proposal):
            """保留旧文件确保文件标识不会被立即复用。"""
            self.f.target.rename(self.f.target.with_suffix('.saved'))
            self.f.target.write_bytes(b'old\n')
            return {**proposal, 'delete_confirmed': True}
        self.assertFalse(self.tools(replace)['delete_file']('notes/example.txt', '清理')['success'])
        self.assertTrue(self.f.target.exists())

    def test_revoke_stop_close_during_approval(self):
        """撤销、停止和关闭均使迟到的批准无效。"""
        for event in ('revoke', 'stop', 'closed'):
            with self.subTest(event=event):
                self.run.stop.clear()
                self.run.closed.clear()
                def cancel(proposal):
                    """在窗口返回前触发取消。"""
                    if event == 'revoke':
                        self.state.revoke()
                    else:
                        getattr(self.run, event).set()
                    return {**proposal, 'delete_confirmed': True}
                self.assertFalse(self.tools(cancel)['delete_file']('notes/example.txt', '清理')['success'])
                self.assertTrue(self.f.target.exists())
                self.assertFalse(self.state.deletions)

    def test_revoke_during_backup_is_nonblocking(self):
        """备份期间撤销及时完成，并在最终提交点阻断删除。"""
        original = deletion._backup
        completed = threading.Event()
        def backup(*args):
            """备份钩子并发撤销以检测长时间持锁。"""
            worker = threading.Thread(target=lambda: (self.state.revoke(), completed.set()))
            worker.start()
            self.assertTrue(completed.wait(2), '备份期间撤销被会话锁阻塞')
            worker.join()
            return original(*args)
        with patch.object(deletion, '_backup', side_effect=backup):
            result = self.tools()['delete_file']('notes/example.txt', '清理')
        self.assertFalse(result['success'])
        self.assertTrue(self.f.target.exists())
        self.assertFalse(self.state.deletions)

    def test_stop_close_during_backup(self):
        """停止或关闭发生在备份之后时仍不得提交删除。"""
        original = deletion._backup
        for name in ('stop', 'closed'):
            with self.subTest(name=name):
                self.run.stop.clear()
                self.run.closed.clear()
                def backup(*args):
                    """保存备份后触发停止信号。"""
                    token = original(*args)
                    getattr(self.run, name).set()
                    return token
                with patch.object(deletion, '_backup', side_effect=backup):
                    self.assertFalse(self.tools()['delete_file']('notes/example.txt', '清理')['success'])
                self.assertTrue(self.f.target.exists())

    def test_backup_failure_consumes_approval(self):
        """备份失败保留文件并消耗批准，重试需要再次申请。"""
        tools = self.tools()
        with patch.object(deletion, '_backup', side_effect=OSError('备份失败')):
            self.assertFalse(tools['delete_file']('notes/example.txt', '清理')['success'])
        self.assertTrue(self.f.target.exists())
        self.assertFalse(self.state.deletions)
        self.assertTrue(tools['delete_file']('notes/example.txt', '清理')['success'])
        self.assertEqual(len(self.requests), 2)

    def test_open_writer_blocks_delete(self):
        """打开的写入句柄阻断删除，原文件保持完整。"""
        with self.f.target.open('r+b'):
            result = self.tools()['delete_file']('notes/example.txt', '清理')
        self.assertFalse(result['success'])
        self.assertTrue(self.f.target.exists())
        self.assertFalse(self.state.deletions)

    def test_open_reader_cannot_report_pending_delete_as_success(self):
        """已有读句柄时成功结果必须对应文件名真正移除。"""
        with self.f.target.open('rb'):
            result = self.tools()['delete_file']('notes/example.txt', '清理')
            if result['success']:
                self.assertFalse(self.f.target.exists())
            else:
                self.assertTrue(self.f.target.exists())

    def test_parent_rename_blocked_during_backup(self):
        """最终提交前父目录已锁定，其他线程无法替换目录。"""
        original = deletion._backup
        def backup(*args):
            """验证锁定后父目录移动失败。"""
            with self.assertRaises(OSError):
                self.f.target.parent.rename(self.f.root / 'moved')
            return original(*args)
        with patch.object(deletion, '_backup', side_effect=backup):
            self.assertTrue(self.tools()['delete_file']('notes/example.txt', '清理')['success'])

    def test_backup_is_protected_until_delete_commit(self):
        """删除提交期间备份目录和两个备份文件不可被并发替换或修改。"""
        original = deletion._backup

        def backup(*args):
            """验证备份在提交删除之前受到保护。"""
            token = original(*args)
            undo = self.f.root / '.public-studio' / 'undo'
            with self.assertRaises(OSError):
                undo.rename(undo.with_name('moved'))
            for suffix in ('.bin', '.json'):
                path = undo / (token + suffix)
                with self.assertRaises(OSError):
                    path.unlink()
                with self.assertRaises(OSError):
                    path.write_bytes(b'changed')
            return token

        with patch.object(deletion, '_backup', side_effect=backup):
            result = self.tools()['delete_file']('notes/example.txt', '清理')
        self.assertTrue(result['success'], result)

    def test_restore_files_and_directories_protected_until_publish(self):
        """发布恢复文件时，备份、临时文件和目标目录保持保护。"""
        result = self.tools()['delete_file']('notes/example.txt', '清理')
        self.assertTrue(result['success'], result)
        token = result['backup_id']
        preview = scopes.preview_backup(self.f.root, token)
        original_link = os.link

        def link(temporary, target):
            """验证恢复发布期间相关文件受到保护。"""
            undo = self.f.root / '.public-studio' / 'undo'
            for directory in (undo, self.f.target.parent):
                with self.assertRaises(OSError):
                    directory.rename(directory.with_name(directory.name + '-moved'))
            for path in (undo / (token + '.bin'), undo / (token + '.json'), Path(temporary)):
                with self.assertRaises(OSError):
                    path.unlink()
                with self.assertRaises(OSError):
                    path.write_bytes(b'changed')
            return original_link(temporary, target)

        with patch.object(scopes.os, 'link', side_effect=link):
            scopes.restore_backup(self.f.root, token, preview)
        self.assertTrue(self.f.target.exists())

    def test_protected_paths_and_hardlinks(self):
        """工程外、目录、私有路径、上级目录和硬链接在弹窗前拒绝。"""
        tools = self.tools()
        outside = self.f.root.parent / 'outside-file.txt'
        values = [str(outside), 'notes', '../outside-file.txt', '.git/config',
                  'PUBLIC_PROTOCOL.md', 'notes/example.txt:stream',
                  'src/agent/workspace_permissions.py']
        for value in values:
            with self.subTest(path=value):
                self.assertFalse(tools['delete_file'](value, '清理')['success'])
        link = self.f.target.with_suffix('.link')
        os.link(self.f.target, link)
        self.assertFalse(tools['delete_file']('notes/example.txt', '清理')['success'])
        self.assertFalse(self.requests)

    def test_batch_and_empty_reason_rejected(self):
        """批量授权和没有用途的申请均不得执行。"""
        tools = self.tools()
        self.assertFalse(tools['delete_file']('notes/example.txt', '')['success'])
        self.assertFalse(tools['request_permissions']('delete_project', ['notes/example.txt', 'other'], '清理')['success'])
        self.assertFalse(self.requests)

    def test_no_task_required_for_explicit_single_file_approval(self):
        """未关联任务时仍可由工程师逐文件确认删除。"""
        self.tools()
        tools = permissions.bind_permission_tools(self.state, '', 'offline', self.run)
        self.assertTrue(tools['delete_file']('notes/example.txt', '用户明确要求清理')['success'])


    def test_concurrent_calls_consume_one_approval(self):
        """并发调用竞争同一批准时只允许一次实际删除。"""
        tools = self.tools()
        self.assertTrue(tools['request_permissions']('delete_project', ['notes/example.txt'], '清理')['success'])
        snapshot = deletion.deletion_snapshot(self.f.root, 'notes/example.txt')
        barrier = threading.Barrier(2)
        original = deletion.delete_approved_file
        self.run.request_permissions = lambda proposal: None
        results = []
        def snap(*args):
            """使两次调用同时持有相同批准快照。"""
            barrier.wait(timeout=3)
            return snapshot
        def execute(*args):
            """按真实系统入口删除并记录执行次数。"""
            return original(*args)
        with patch.object(permissions, 'deletion_snapshot', side_effect=snap), \
             patch.object(permissions, 'permission_proposal', return_value={}), \
             patch.object(permissions, 'delete_approved_file', side_effect=execute) as action:
            workers = [threading.Thread(target=lambda: results.append(tools['delete_file']('notes/example.txt', '清理'))) for _ in range(2)]
            for worker in workers:
                worker.start()
            for worker in workers:
                worker.join(5)
                self.assertFalse(worker.is_alive())
        self.assertEqual(action.call_count, 1)
        self.assertEqual(sum(result['success'] for result in results), 1)
        self.assertFalse(self.f.target.exists())

    def test_system_failure_preserves_file_and_backup(self):
        """系统删除失败保留源文件与备份，同时消耗批准。"""
        original = deletion._windows_handle
        from contextlib import contextmanager
        @contextmanager
        def handle(path, directory=False):
            """仅替换最终系统删除调用以确定性触发错误。"""
            with original(path, directory) as (value, api):
                if not directory:
                    api.SetFileInformationByHandle = lambda *args: False
                yield value, api
        with patch.object(deletion, '_windows_handle', side_effect=handle):
            result = self.tools()['delete_file']('notes/example.txt', '清理')
        self.assertFalse(result['success'])
        self.assertTrue(self.f.target.exists())
        self.assertEqual(len(list((self.f.root / '.public-studio/undo').glob('*.json'))), 1)
        self.assertFalse(self.state.deletions)

    def test_directory_junction_is_rejected(self):
        """目录联接在申请前即被拒绝且目标文件保持原样。"""
        import subprocess
        junction = self.f.root / 'linked-notes'
        result = subprocess.run(['cmd', '/c', 'mklink', '/J', str(junction), str(self.f.target.parent)], capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        try:
            self.assertFalse(self.tools()['delete_file']('linked-notes/example.txt', '清理')['success'])
            self.assertFalse(self.requests)
            self.assertTrue(self.f.target.exists())
        finally:
            junction.rmdir()

    def test_model_schema_and_entry_point_expose_delete(self):
        """模型工具定义和工作台正常调用入口均包含删除工具。"""
        import inspect
        import ai_workspace_page
        schema = permissions.DELETE_FILE_SCHEMA['function']
        self.assertEqual(schema['name'], 'delete_file')
        self.assertEqual(schema['parameters']['required'], ['path', 'reason'])
        source = inspect.getsource(ai_workspace_page)
        self.assertIn('DELETE_FILE_SCHEMA', source)
        self.assertIn('delete_file', self.tools())


class DeleteDialogTests(unittest.TestCase):
    """通过真实Tk窗口验证显式确认、二次确认和文件变化。"""

    def setUp(self):
        """建立隔离工程与真实Tk根窗口。"""
        import tkinter as tk
        fixtures.PermissionTests.setUp(self)
        self.window = tk.Tk()
        self.window.withdraw()
        self.addCleanup(self.window.destroy)

    def test_system_grab_conflict_retries_then_acquires_modal_grab(self):
        """模拟另一个应用临时持有系统grab，释放后权限窗继续持有模态grab。"""
        import tkinter as tk
        import workspace_dialogs

        dialog = workspace_dialogs.PermissionDialog.__new__(workspace_dialogs.PermissionDialog)
        dialog._grab_retry = None
        dialog.winfo_exists = lambda: True
        scheduled = []
        dialog.after = lambda delay, callback: scheduled.append((delay, callback)) or "after#1"
        cancelled = []
        dialog.cancel = lambda: cancelled.append(True)
        attempts = []

        def acquire_grab(instance):
            """首次模拟系统竞争，第二次代表外部grab释放后成功。"""
            attempts.append(instance)
            if len(attempts) == 1:
                raise tk.TclError("grab failed: another application has grab")

        with patch.object(workspace_dialogs.simpledialog.Dialog, "grab_set",
                          autospec=True, side_effect=acquire_grab):
            self.assertIsNone(dialog.grab_set())
            self.assertEqual(dialog._grab_retry, "after#1")
            self.assertEqual(scheduled[0][0], 100)
            scheduled[0][1]()

        self.assertIsNone(dialog._grab_retry)
        self.assertEqual(len(attempts), 2)
        self.assertEqual(cancelled, [])

    def dialog(self, action):
        """等待真实模态窗口出现后驱动工程师操作。"""
        from workspace_dialogs import PermissionDialog
        snapshot = deletion.deletion_snapshot(self.f.root, 'notes/example.txt')
        proposal = {'root': str(self.f.root), 'mode': 'delete_project',
                    'paths': ['notes/example.txt'], 'reason': '清理测试文件', 'delete_snapshot': snapshot}
        errors = []
        def drive():
            """在模态事件循环中执行操作，失败也关闭窗口。"""
            for child in self.window.winfo_children():
                if isinstance(child, PermissionDialog):
                    try:
                        action(child)
                    except BaseException as exc:
                        errors.append(exc)
                        child.cancel()
                    return
            self.window.after(10, drive)
        self.window.after(10, drive)
        dialog = PermissionDialog(self.window, proposal)
        if errors:
            raise errors[0]
        return dialog

    def test_unchecked_confirmation_blocks_approval(self):
        """删除复选框默认关闭，直接批准将提示并保留窗口。"""
        def action(dialog):
            """模拟未勾选直接批准。"""
            self.assertFalse(dialog.delete_confirmed.get())
            with patch('workspace_dialogs.messagebox.showwarning') as warning:
                self.assertFalse(dialog.validate())
                warning.assert_called_once()
            dialog.cancel()
        self.assertIsNone(self.dialog(action).result)

    def test_confirmed_delete_returns_bound_snapshot(self):
        """勾选并通过默认拒绝的二次确认后返回绑定快照。"""
        def action(dialog):
            """模拟工程师确认具体路径。"""
            dialog.delete_confirmed.set(True)
            with patch('workspace_dialogs.messagebox.askyesno', return_value=True) as confirm:
                dialog.ok()
                self.assertEqual(confirm.call_args.kwargs['default'], 'no')
                self.assertIn('notes/example.txt', confirm.call_args.args[1])
        result = self.dialog(action).result
        self.assertTrue(result['delete_confirmed'])
        self.assertEqual(result['delete_snapshot']['path'], 'notes/example.txt')
        self.assertTrue(self.f.target.exists())

    def test_secondary_denial_and_cancel(self):
        """二次确认选择否时不会形成批准，随后可取消。"""
        def action(dialog):
            """拒绝二次确认。"""
            dialog.delete_confirmed.set(True)
            with patch('workspace_dialogs.messagebox.askyesno', return_value=False):
                self.assertFalse(dialog.validate())
            self.assertIsNone(dialog.result)
            dialog.cancel()
        self.assertIsNone(self.dialog(action).result)

    def test_change_while_dialog_open_blocks_confirmation(self):
        """窗口打开后文件内容变化会阻断批准。"""
        def action(dialog):
            """窗口等待期间模拟外部编辑。"""
            dialog.delete_confirmed.set(True)
            self.f.target.write_bytes(b'changed')
            with patch('workspace_dialogs.messagebox.showwarning') as warning, \
                 patch('workspace_dialogs.messagebox.askyesno') as confirm:
                self.assertFalse(dialog.validate())
                warning.assert_called_once()
                confirm.assert_not_called()
            dialog.cancel()
        self.assertIsNone(self.dialog(action).result)

    def test_mode_switch_clears_confirmation(self):
        """切换权限类别时清空既有删除勾选。"""
        def action(dialog):
            """模拟从删除切到写入再切回。"""
            dialog.delete_confirmed.set(True)
            dialog.mode.set('write_project')
            dialog._update_fields()
            dialog.mode.set('delete_project')
            dialog._update_fields()
            self.assertFalse(dialog.delete_confirmed.get())
            dialog.cancel()
        self.assertIsNone(self.dialog(action).result)


if __name__ == '__main__':
    unittest.main()
