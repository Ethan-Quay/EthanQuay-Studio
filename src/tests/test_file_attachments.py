"""文件附件提取、缓存、真实Tk发送与Windows拖放验证。AI协作草稿，责任工程师待确认。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_file_attachments.py
import contextlib
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import struct
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
import zipfile

import file_input
import image_input
import session_store
from file_drop import FileDropTarget, WM_DROPFILES
from tests import test_agent_workspace as workspace_tests

_tiny_png = workspace_tests._tiny_png


def office_fixture(path, entries):
    """在隔离目录生成仅包含目标文本的Office测试文档。"""
    with zipfile.ZipFile(path, 'w') as archive:
        for name, text in entries.items():
            archive.writestr(name, text)
    return path


def excel_fixture(path, index='0'):
    """生成两个工作表，覆盖共享字符串、内联字符串和未缓存公式。"""
    return office_fixture(path, {
        'xl/workbook.xml': '<workbook xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="探头参数" r:id="r1"/><sheet name="车身参数" r:id="r2"/></sheets></workbook>',
        'xl/_rels/workbook.xml.rels': '<Relationships><Relationship Id="r1" Target="worksheets/sheet1.xml"/><Relationship Id="r2" Target="/xl/worksheets/sheet2.xml"/></Relationships>',
        'xl/sharedStrings.xml': '<sst><si><t>FLM高度</t></si></sst>',
        'xl/worksheets/sheet1.xml': f'<worksheet><sheetData><row><c r="A1" t="s"><v>{index}</v></c><c r="B1"><v>520</v></c></row></sheetData></worksheet>',
        'xl/worksheets/sheet2.xml': '<worksheet><sheetData><row><c r="A1" t="inlineStr"><is><t>轴距</t></is></c><c r="B1"><f>100+200</f></c></row></sheetData></worksheet>'})


class FileExtractionTests(unittest.TestCase):
    """覆盖中文路径、常见编码、Office多页以及损坏或超限输入。"""

    def setUp(self):
        """创建隔离的中文空格目录。"""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name) / '附件 测试'
        self.folder.mkdir()

    def test_text_encodings_and_source_types(self):
        """C/H、Markdown、ASC等文件按原始编码提取。"""
        for extension, encoding in [('.c', 'utf-8'), ('.h', 'gb18030'), ('.md', 'utf-16'), ('.asc', 'utf-8-sig'), ('.log', 'utf-8')]:
            with self.subTest(extension=extension):
                path = self.folder / ('中文 文件' + extension)
                path.write_text('探头高度 = 520;\n', encoding=encoding)
                item = file_input.load_file(path)
                self.assertIn('探头高度 = 520;', item['text'])
                self.assertEqual(item['sha256'], file_input.file_digest(path))

    def test_word_paragraphs_and_table(self):
        """Word正文和表格单元格都进入提取结果。"""
        path = office_fixture(self.folder / '说明.docx', {'word/document.xml': '<document><body><p><r><t>车型说明</t></r></p><tbl><tr><tc><p><r><t>探头表格</t></r></p></tc></tr></tbl></body></document>'})
        text = file_input.load_file(path)['text']
        self.assertIn('车型说明', text)
        self.assertIn('探头表格', text)

    def test_excel_reads_both_sheets_and_formula_notice(self):
        """两页安装参数都可见，公式缺缓存时明确提示。"""
        text = file_input.load_file(excel_fixture(self.folder / '安装.xlsx'))['text']
        for token in ('探头参数', '车身参数', 'A1=FLM高度', 'B1=520', 'A1=轴距', '[公式，无缓存值] =100+200'):
            self.assertIn(token, text)

    def test_excel_rejects_bad_shared_indices(self):
        """负数、越界和非数字索引应明确拒绝，禁止取错单元格。"""
        for index in ('-1', '1', 'abc', '', '１'):
            with self.subTest(index=index), self.assertRaises(file_input.FileInputError):
                file_input.load_file(excel_fixture(self.folder / '坏索引.xlsx', index))

    def test_slides_follow_presentation_order(self):
        """PPT按演示顺序提取所有页，不按ZIP成员或文件名排序。"""
        path = office_fixture(self.folder / '方案.pptx', {
            'ppt/presentation.xml': '<presentation xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sldIdLst><sldId r:id="r2"/><sldId r:id="r1"/></sldIdLst></presentation>',
            'ppt/_rels/presentation.xml.rels': '<Relationships><Relationship Id="r1" Target="slides/slide1.xml"/><Relationship Id="r2" Target="/ppt/slides/slide2.xml"/></Relationships>',
            'ppt/slides/slide1.xml': '<sld><p><r><t>后页内容</t></r></p></sld>',
            'ppt/slides/slide2.xml': '<sld><p><r><t>前页内容</t></r></p></sld>'})
        text = file_input.load_file(path)['text']
        self.assertLess(text.index('前页内容'), text.index('后页内容'))
        self.assertIn('[幻灯片 2]', text)

    def test_large_asc_is_bounded_and_reports_truncation(self):
        """大日志只提取前缀并明确说明未发送完整日志。"""
        path = self.folder / '实车.asc'
        path.write_text('0.01 1 123 Rx d 8 00 01 02 03 04 05 06 07\n' * 10000, encoding='utf-8')
        text = file_input.load_file(path)['text']
        self.assertLessEqual(len(text), file_input.MAX_TEXT_CHARS + 200)
        self.assertIn('后续内容未发送', text)

    def test_rejects_unsupported_directories_empty_and_binary(self):
        """不支持的文件、文件夹和二进制伪装文本都有明确错误。"""
        for name, data in [('旧文件.doc', b'legacy'), ('空.txt', b''), ('二进制.log', b'\x00\x01'), ('坏.docx', b'not zip')]:
            path = self.folder / name
            path.write_bytes(data)
            with self.subTest(name=name), self.assertRaises(file_input.FileInputError):
                file_input.load_file(path)
        with self.assertRaises(file_input.FileInputError):
            file_input.load_file(self.folder)

    def test_rejects_xml_entities_and_office_expansion(self):
        """Office实体和超出解压规模的文档均拒绝。"""
        for encoding in ('utf-8', 'utf-16'):
            path = office_fixture(self.folder / '实体.docx', {'word/document.xml': '<!DOCTYPE x [<!ENTITY a "内容">]><document><p><t>&a;</t></p></document>'.encode(encoding)})
            with self.subTest(encoding=encoding), self.assertRaises(file_input.FileInputError):
                file_input.load_file(path)
        path = office_fixture(self.folder / '过多.docx', {str(i): '' for i in range(10001)})
        with self.assertRaises(file_input.FileInputError):
            file_input.load_file(path)


class FileSessionTests(unittest.TestCase):
    """缓存持久化、完整性、消息预算和删除范围验证。"""

    def setUp(self):
        """隔离会话存储，不访问个人历史记录。"""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(session_store, 'state_dir', lambda: self.folder / 'state'))
        self.store = session_store.SessionStore()
        self.session = self.store.new_session()
        self.session.save()
        self.source = self.folder / '参数.h'
        self.source.write_text('const int height = 520; // 安装高度', encoding='utf-8')

    def test_cache_survives_source_deletion_and_restart(self):
        """原文件删除后历史仍能还原供模型读取的文本，标题和原文件一致。"""
        ref = self.session.store_file(file_input.load_file(self.source))
        self.session.append_message('user', '', attachments=[ref])
        self.source.unlink()
        restored = self.store.load_session(self.session.session_id)
        self.assertEqual(restored.auto_title(), '[文件] 参数.h')
        parts = restored.to_openai_messages()[0]['content']
        self.assertIn('height = 520', parts[0]['text'])
        self.assertNotIn('参数.h', str(restored.file_path(ref)))
        self.assertNotIn('height = 520', restored.path.read_text(encoding='utf-8'))
        self.assertEqual(restored.read_file_text(ref), 'const int height = 520; // 安装高度')

    def test_corrupt_and_missing_cache_fail_explicitly(self):
        """文本快照篡改、原文件缓存缺失和越界引用不会静默发送。"""
        ref = self.session.store_file(file_input.load_file(self.source))
        self.session.append_message('user', '', attachments=[ref])
        (self.session.attachments_dir / ref['text_file']).write_text('changed', encoding='utf-8')
        missing = []
        self.assertIn('文件附件缺失或损坏', self.session.to_openai_messages(missing)[0]['content'][0]['text'])
        self.assertEqual(missing, [ref])
        ref = self.session.store_file(file_input.load_file(self.source))
        self.session.file_path(ref).unlink()
        self.assertIsNone(self.session.read_file_text(ref))
        self.assertIsNone(self.session.file_path(dict(ref, file='../escape.bin')))

    def test_message_text_budget_and_mixed_image(self):
        """文件与图片混合发送，多个文件总字数超限时明确标注。"""
        self.source.write_text('x' * 48000, encoding='utf-8')
        ref = self.session.store_file(file_input.load_file(self.source))
        image = self.session.store_image(_tiny_png(), '现场.png', 'image/png')
        self.session.append_message('user', '分析', attachments=[ref] * 4, images=[image])
        parts = self.session.to_openai_messages()[0]['content']
        self.assertEqual(parts[1]['type'], 'image_url')
        text = '\n'.join(part.get('text', '') for part in parts)
        self.assertIn('消息附件总量限制', text)
        self.assertLess(len(text), file_input.MAX_MESSAGE_CHARS + 2000)

    def test_deleted_session_cannot_be_recreated_by_import(self):
        """会话删除后后台缓存写入不得让会话或附件复活。"""
        item = file_input.load_file(self.source)
        self.store.delete_session(self.session.session_id)
        with self.assertRaises(ValueError):
            self.session.store_file(item)
        self.assertFalse(self.session.path.exists())
        self.assertFalse(self.session.attachments_dir.exists())

    def test_changed_original_rejected_during_cache_copy(self):
        """解析后原文件变化时拒绝复制，避免快照与原件不一致。"""
        item = file_input.load_file(self.source)
        self.source.write_text('updated', encoding='utf-8')
        with self.assertRaises(ValueError):
            self.session.store_file(item)


class FileWorkspaceTests(unittest.TestCase):
    """真实Tk中验证选取、粘贴、发送、草稿隔离及原生拖放。"""

    setUp = workspace_tests.WorkspaceGuiTests.setUp
    wait = workspace_tests.WorkspaceGuiTests.wait

    def source_file(self, name='安装 参数.h'):
        """生成可用于导入的中文文件路径。"""
        path = Path(self.temp.name) / name
        path.write_text('FLM_HEIGHT = 520; // 中间探头', encoding='utf-8')
        return path

    def import_file(self, path):
        """导入文件并等待后台完成。"""
        self.page._attach_files([path])
        self.assertTrue(self.wait(lambda: self.page._imports_pending == 0))
        self.assertEqual(len(self.page._pending_images), 1)

    def test_choose_send_reload_preview_and_remove(self):
        """文件选择、无文字发送、模型可见内容、历史预览和移除完整闭环。"""
        page = self.page
        source = self.source_file()
        with patch('ai_workspace_page.filedialog.askopenfilenames', return_value=(str(source),)):
            page._add_file_btn.invoke()
        self.assertTrue(self.wait(lambda: page._imports_pending == 0))
        self.assertEqual(len(page._pending_images), 1)
        sent = []
        def run(messages, on_event, **kwargs):
            """捕获实际发送内容，使用离线回复避免模型费用。"""
            sent.extend(messages)
            messages.append({'role': 'assistant', 'content': '高度520'})
        page._client = Mock(run_agent_loop=run)
        with patch('ai_workspace_page._build_system_prompt', return_value='offline'):
            page._on_send()
            self.assertTrue(self.wait(lambda: not page._streaming))
        user = next(item for item in sent if item['role'] == 'user')
        self.assertIn('FLM_HEIGHT = 520', user['content'][0]['text'])
        self.assertEqual(page._pending_images, [])
        session = page._session
        self.assertEqual(session.auto_title(), '[文件] 安装 参数.h')
        source.unlink()
        page._clear_chat()
        page._replay_history()
        self.assertIn('[文件] 安装 参数.h', page._chat_text.get('1.0', 'end'))
        page._preview_file(session, session.messages[0]['attachments'][0])
        window = next(child for child in page.winfo_children() if child.winfo_class() == 'Toplevel')
        editor = next(child for body in window.winfo_children() for child in body.winfo_children() if child.winfo_class() == 'Text')
        self.assertIn('FLM_HEIGHT = 520', editor.get('1.0', 'end'))
        self.assertEqual(editor.cget('state'), 'disabled')
        window.destroy()
        self.import_file(self.source_file('第二.txt'))
        page._remove_pending_image(0)
        self.assertEqual(page._pending_images, [])
        self.assertEqual(self.errors, [])

    def test_file_image_mix_and_failed_append_keep_draft(self):
        """图片与文件混合时类型区分，保存失败保留输入及两种附件。"""
        self.import_file(self.source_file())
        page = self.page
        page._add_pending_images([image_input.prepare_image(_tiny_png(), '现场.png')])
        page._input_text.insert('1.0', '请检查')
        page._client = Mock()
        with patch('ai_workspace_page._build_system_prompt', return_value='offline'), patch.object(page._session, 'append_message', side_effect=OSError('写入失败')):
            page._on_send()
        self.assertEqual(len(page._pending_images), 2)
        self.assertEqual(page._input_text.get('1.0', 'end-1c'), '请检查')
        self.assertFalse(page._streaming)

    def test_import_inflight_send_guard_and_stale_switch(self):
        """导入时禁止发送，切换草稿后过期结果不能串会话。"""
        page = self.page
        entered, release = threading.Event(), threading.Event()
        real_load = file_input.load_file
        def slow_load(path):
            """用事件确定性模拟未完成导入。"""
            entered.set()
            release.wait(3)
            return real_load(path)
        try:
            with patch('ai_workspace_page.load_file', side_effect=slow_load):
                page._attach_files([self.source_file()])
                self.assertTrue(entered.wait(1))
                old = page._session
                page._on_send()
                self.assertIn('等待完成', page._attach_status.cget('text'))
                with patch('ai_workspace_page.messagebox.askyesno', return_value=True):
                    self.assertTrue(page._discard_draft())
                page._session = page._store.new_session()
                release.set()
                self.assertTrue(self.wait(lambda: not page._ui_events.empty() or old.attachments_dir.exists()))
                page._finish_file_import(old, page._draft_generation - 1, 1, [{'kind': 'file', 'name': 'old'}], [])
                self.assertEqual(page._pending_images, [])
                self.assertEqual(page._imports_pending, 0)
        finally:
            release.set()

    def test_attachment_slots_are_reserved_across_concurrent_imports(self):
        """并发导入预留名额，超限文件不能挤入当前消息。"""
        page = self.page
        with patch('ai_workspace_page.MAX_FILES_PER_MESSAGE', 2), patch('ai_workspace_page.threading.Thread') as worker:
            page._attach_files([self.source_file()])
            page._attach_files([self.source_file('第二.h'), self.source_file('第三.h')])
            self.assertEqual(page._imports_pending, 2)
            self.assertEqual(worker.call_count, 2)
            self.assertEqual(len(worker.call_args.kwargs['args'][2]), 1)
            page._attach_files([self.source_file('第四.h')])
            self.assertEqual(worker.call_count, 2)
            self.assertIn('最多 2', page._attach_status.cget('text'))
        page._clear_draft()

    def test_corrupt_file_blocks_send_and_keeps_attachment(self):
        """发送前缓存损坏应保留草稿并提示重新添加，不能发空附件。"""
        self.import_file(self.source_file())
        page = self.page
        ref = page._pending_images[0]
        (page._session.attachments_dir / ref['text_file']).write_text('损坏', encoding='utf-8')
        page._client = Mock()
        with patch('ai_workspace_page._build_system_prompt', return_value='offline'):
            page._on_send()
        self.assertEqual(len(page._pending_images), 1)
        self.assertFalse(page._streaming)
        self.assertIn('缺失或损坏', page._chat_text.get('1.0', 'end'))
        page._client.run_agent_loop.assert_not_called()

    def test_paste_files_routes_to_generic_import(self):
        """Ctrl+V复制文件走通用附件路径，保留专用粘贴图片按钮行为。"""
        with patch('ai_workspace_page.read_clipboard', return_value={'kind': 'files', 'paths': [str(self.source_file())]}):
            self.assertEqual(self.page._on_input_paste(), 'break')
        self.assertTrue(self.wait(lambda: self.page._imports_pending == 0))
        self.assertEqual(self.page._pending_images[0]['kind'], 'file')

    def test_mixed_batch_keeps_success_and_rejects_unsupported(self):
        """同批存在坏文件时，成功文件仍加入并展示失败原因。"""
        page = self.page
        bad = self.source_file('不支持.doc')
        page._attach_files([bad, self.source_file()])
        self.assertTrue(self.wait(lambda: page._imports_pending == 0))
        self.assertEqual(len(page._pending_images), 1)
        self.assertIn('旧版Office', page._attach_status.cget('text'))

    @unittest.skipUnless(os.name == 'nt', '仅Windows可投递原生拖放消息')
    def test_native_windows_drop_reaches_model_draft_and_cleanup(self):
        """投递真实WM_DROPFILES句柄，验证Unicode路径进入附件并清理钩子。"""
        page = self.page
        self.root.update_idletasks()
        target = page._file_drop_target
        self.assertIsNotNone(target)
        self.assertTrue(target.handles)
        path = self.source_file('原生 拖放.c')
        payload = struct.pack('<IiiII', 20, 0, 0, 0, 1) + (str(path) + '\0\0').encode('utf-16-le')
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        kernel.GlobalAlloc.restype = wintypes.HGLOBAL
        kernel.GlobalLock.argtypes = [wintypes.HGLOBAL]
        kernel.GlobalLock.restype = ctypes.c_void_p
        kernel.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
        handle = kernel.GlobalAlloc(0x42, len(payload))
        self.assertTrue(handle)
        address = kernel.GlobalLock(handle)
        ctypes.memmove(address, payload, len(payload))
        kernel.GlobalUnlock(handle)
        user = ctypes.WinDLL('user32', use_last_error=True)
        user.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
        user.SendMessageW.restype = ctypes.c_ssize_t
        user.SendMessageW(page._input_text.winfo_id(), WM_DROPFILES, handle, 0)
        self.assertTrue(self.wait(lambda: bool(page._pending_images)))
        self.assertEqual(page._pending_images[0]['name'], path.name)
        self.assertEqual(self.errors, [])
        page.destroy()
        self.assertEqual(target.handles, [])


if __name__ == '__main__':
    unittest.main()
