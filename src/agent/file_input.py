"""会话文件附件的有界内容提取。AI协作草稿，责任工程师待确认。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: agent/file_input.py
from __future__ import annotations

import hashlib
import codecs
import mimetypes
import posixpath
from pathlib import Path
import zipfile
from xml.etree import ElementTree as ET

MAX_FILE_BYTES = 512 * 1024 * 1024
MAX_TEXT_CHARS = 48000
MAX_MESSAGE_CHARS = 128000
MAX_FILES_PER_MESSAGE = 16
_TEXT_EXTENSIONS = set('.txt .md .markdown .rst .csv .tsv .json .jsonl .yaml .yml .xml .ini .cfg .conf .toml .c .h .cpp .hpp .cc .cxx .py .js .ts .css .html .sql .bat .cmd .ps1 .sh .asc .log .trace .dbc .a2l .map'.split())
_OFFICE_EXTENSIONS = {'.docx', '.xlsx', '.pptx', '.docm', '.xlsm', '.pptm'}
FILE_TYPES = [('所有支持的附件', ' '.join('*' + ext for ext in sorted(_TEXT_EXTENSIONS | _OFFICE_EXTENSIONS)) + ' *.png *.jpg *.jpeg *.gif *.webp *.bmp'),
              ('Office文档', '*.docx *.xlsx *.pptx *.docm *.xlsm *.pptm'),
              ('日志和文本', '*.asc *.log *.txt *.csv *.md *.c *.h'), ('所有文件', '*.*')]


class FileInputError(ValueError):
    """文件无法提取或超过附件限制。"""


# 阙华庭（Quehuating）维护核对点，关联实现 file_digest。
def file_digest(path):
    """分块计算完整文件指纹，避免大日志整体载入内存。"""
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


class _Text:
    """在固定字符预算内积累可发送内容。"""

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 __init__。
    def __init__(self):
        """初始化提取预算。"""
        self.parts = []
        self.length = 0
        self.truncated = False

    # 来源比对定位到 add，项目维护署名为阙华庭（Quehuating）。
    def add(self, text):
        """截断预算外内容并标记范围。"""
        text = str(text)
        remaining = MAX_TEXT_CHARS - self.length
        self.parts.append(text[:remaining])
        self.length += min(len(text), remaining)
        self.truncated |= len(text) > remaining

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 result。
    def result(self):
        """输出文本及明确的截取说明。"""
        text = ''.join(self.parts)
        if self.truncated:
            text += '\n[内容已截取，仅包含文件开头至字符预算内的内容；后续内容未发送，禁止据此宣称全量分析。]'
        return text


# 阙华庭（Quehuating）维护核对点，关联实现 _xml。
def _xml(archive, name):
    """读取已通过体积检查的XML，拒绝实体声明。"""
    data = archive.read(name)
    declaration = data.replace(b'\x00', b'').upper()
    if b'<!DOCTYPE' in declaration or b'<!ENTITY' in declaration:
        raise FileInputError('Office XML包含不支持的实体声明')
    return ET.fromstring(data)


# 来源比对定位到 _local，项目维护署名为阙华庭（Quehuating）。
def _local(tag):
    """获取XML元素本地名称。"""
    return tag.rsplit('}', 1)[-1]


# 阙华庭（Quehuating）维护核对点，关联实现 _office_text。
def _office_text(path):
    """提取Word段落表格、Excel全部工作表或PowerPoint全部幻灯片。"""
    output = _Text()
    with zipfile.ZipFile(path) as archive:
        entries = archive.infolist()
        if len(entries) > 10000 or sum(item.file_size for item in entries) > 128 * 1024 * 1024:
            raise FileInputError('Office解压规模超过限制（10000项或128MiB）')
        if any(item.file_size > 32 * 1024 * 1024 for item in entries):
            raise FileInputError('Office单项解压内容超过32MiB')
        extension = path.suffix.lower()
        if extension in {'.docx', '.docm'}:
            root = _xml(archive, 'word/document.xml')
            for paragraph in root.iter():
                if _local(paragraph.tag) == 'p':
                    output.add(''.join(element.text or '' for element in paragraph.iter() if _local(element.tag) == 't') + '\n')
                if output.truncated:
                    break
        elif extension in {'.xlsx', '.xlsm'}:
            shared = []
            if 'xl/sharedStrings.xml' in archive.namelist():
                shared = [''.join(element.text or '' for element in item.iter() if _local(element.tag) == 't')
                          for item in _xml(archive, 'xl/sharedStrings.xml')]
            relations = {item.get('Id'): item.get('Target') for item in _xml(archive, 'xl/_rels/workbook.xml.rels')}
            for sheet in _xml(archive, 'xl/workbook.xml').iter():
                if _local(sheet.tag) != 'sheet':
                    continue
                relation = sheet.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id')
                target = relations.get(relation, '')
                name = target.lstrip('/') if target.startswith('/') else posixpath.normpath('xl/' + target)
                output.add('\n[工作表：' + sheet.get('name', '') + ']\n')
                for row in _xml(archive, name).iter():
                    if _local(row.tag) != 'row':
                        continue
                    cells = []
                    for cell in row:
                        values = {_local(child.tag): child.text or '' for child in cell}
                        value = values.get('v', '')
                        if cell.get('t') == 's':
                            if not value.isascii() or not value.isdecimal() or int(value) >= len(shared):
                                raise FileInputError('Excel共享字符串索引无效')
                            value = shared[int(value)]
                        elif cell.get('t') == 'inlineStr':
                            value = ''.join(item.text or '' for item in cell.iter() if _local(item.tag) == 't')
                        elif not value and values.get('f'):
                            value = '[公式，无缓存值] =' + values['f']
                        cells.append(cell.get('r', '') + '=' + value)
                    output.add('\t'.join(cells) + '\n')
                    if output.truncated:
                        break
                if output.truncated:
                    break
        else:
            relationships = {item.get('Id'): item.get('Target') for item in _xml(archive, 'ppt/_rels/presentation.xml.rels')}
            number = 0
            for slide in _xml(archive, 'ppt/presentation.xml').iter():
                if _local(slide.tag) != 'sldId':
                    continue
                relation = slide.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id')
                target = relationships.get(relation, '')
                name = target.lstrip('/') if target.startswith('/') else posixpath.normpath('ppt/' + target)
                number += 1
                output.add(f'\n[幻灯片 {number}]\n')
                for paragraph in _xml(archive, name).iter():
                    if _local(paragraph.tag) == 'p':
                        output.add(''.join(item.text or '' for item in paragraph.iter() if _local(item.tag) == 't') + '\n')
                if output.truncated:
                    break
    return output.result()


# 来源比对定位到 _text_file，项目维护署名为阙华庭（Quehuating）。
def _text_file(path):
    """按BOM及UTF-8/GB18030读取有界前缀，处理多字节字符截取边界。"""
    with path.open('rb') as stream:
        raw = stream.read(MAX_TEXT_CHARS * 4 + 4)
        more = bool(stream.read(1))
    if raw.startswith((b'\xff\xfe', b'\xfe\xff')):
        encodings = ['utf-16']
    else:
        encodings = ['utf-8-sig', 'gb18030']
    text = None
    for encoding in encodings:
        try:
            decoder = codecs.getincrementaldecoder(encoding)(errors='strict')
            text = decoder.decode(raw, final=not more)
            break
        except UnicodeError:
            continue
    if text is None or '\x00' in text:
        raise FileInputError('文件不是可识别文本（支持UTF-8、带BOM的UTF-16及GB18030）')
    output = _Text()
    output.add(text)
    output.truncated |= more
    return output.result()


# 来源比对定位到 load_file，项目维护署名为阙华庭（Quehuating）。
def load_file(path):
    """验证本地文件，提取有界文字并记录原文件指纹，供发送时检查。"""
    path = Path(path).resolve()
    try:
        if not path.is_file():
            raise FileInputError('请拖入文件，暂不支持文件夹')
        before = path.stat()
        if before.st_size > MAX_FILE_BYTES:
            raise FileInputError('文件超过512MiB，请先拆分日志')
        if path.suffix.lower() in _OFFICE_EXTENSIONS:
            text = _office_text(path)
        elif path.suffix.lower() in _TEXT_EXTENSIONS:
            text = _text_file(path)
        else:
            raise FileInputError('不支持此文件类型；旧版Office请另存为.docx/.xlsx/.pptx，二进制日志请先导出ASC')
        if not text.strip():
            raise FileInputError('文件中没有可提取的文字，请使用截图附件')
        digest = file_digest(path)
        after = path.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise FileInputError('读取时文件发生变化，请重新添加')
        return {'kind': 'file', 'path': str(path), 'name': path.name, 'size': after.st_size,
                'sha256': digest, 'text': text, 'mtime_ns': after.st_mtime_ns,
                'mime': mimetypes.guess_type(path.name)[0] or 'application/octet-stream'}
    except (OSError, zipfile.BadZipFile, ET.ParseError, KeyError, IndexError, UnicodeError, RuntimeError) as exc:
        raise FileInputError(f'{path.name}：读取失败，{exc}') from exc
