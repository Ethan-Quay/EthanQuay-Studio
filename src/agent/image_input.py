"""EthanQuay/ETHANQUAY/PublicTarget Studio M3a — 00 页图片输入：文件校验、剪贴板读取与 PNG 转换（纯标准库）。

做什么：
  - 校验本地图片文件与剪贴板图片的类型和大小，统一成 {'name', 'mime', 'data', 'size'}；
  - 只读 Windows 剪贴板：截图（"PNG"注册格式或 CF_DIB 位图）与资源管理器复制的文件（CF_HDROP）；
  - 把 24/32 位 DIB/BMP 转成 PNG，供 Chat Completions / Responses 以 data URL 发送。
为何：Studio venv 与发行包均未安装 Pillow、pywin32；ctypes/zlib/struct 属于 CPython 标准库，
      不新增依赖即可覆盖截图粘贴与常见图片文件。剪贴板只在工程师按 Ctrl+V 或"粘贴图片"时读取。
在哪看效果：00 页输入框上方"添加图片""粘贴图片"按钮，以及输入框内 Ctrl+V。
想改什么：
  - 单张/单条消息上限：MAX_IMAGE_BYTES、MAX_TOTAL_IMAGE_BYTES、MAX_IMAGES_PER_MESSAGE
  - 支持的类型：detect_image_mime() 与 IMAGE_FILE_TYPES
  - Ctrl+V 的文字优先规则：read_clipboard() 的 prefer_image 参数
AI协作草稿，责任工程师待确认。
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: agent/image_input.py
from __future__ import annotations

import base64
import struct
import sys
import time
import zlib
from pathlib import Path

# 上限是保守的界面约束，不是服务端能力结论：base64 后体积约为原图 4/3，且每轮工具调用都会重发历史图片。
# 服务端更严格的限制以其返回的错误为准。
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_TOTAL_IMAGE_BYTES = 20 * 1024 * 1024
MAX_IMAGES_PER_MESSAGE = 8
_MAX_BMP_FILE_BYTES = 64 * 1024 * 1024    # BMP 未压缩；转 PNG 后再按 MAX_IMAGE_BYTES 检查
_MAX_CLIPBOARD_BYTES = 256 * 1024 * 1024  # 剪贴板单个格式的读取上限，防止异常数据耗尽内存
_MAX_DIMENSION = 16384                    # 位图宽高上限（像素）

IMAGE_FILE_TYPES = [('图片', '*.png *.jpg *.jpeg *.gif *.webp *.bmp'), ('所有文件', '*.*')]

_CF_DIB = 8
_CF_UNICODETEXT = 13
_CF_HDROP = 15
_BI_RGB = 0
_BI_BITFIELDS = 3
_BI_ALPHABITFIELDS = 6
_STANDARD_MASKS = (0x00FF0000, 0x0000FF00, 0x000000FF)
_PNG_SIGNATURE = b'\x89PNG\r\n\x1a\n'
_PNG_IEND = b'\x00\x00\x00\x00IEND\xaeB`\x82'


class ImageInputError(ValueError):
    """图片不可用：类型不支持、超出上限、数据损坏或剪贴板暂不可读；消息可直接显示给工程师。"""


class ClipboardBusyError(ImageInputError):
    """剪贴板被其他程序短暂占用；Ctrl+V 遇到时交还 Tk 默认粘贴，不阻断文字粘贴。"""


# 来源比对定位到 format_size，项目维护署名为阙华庭（Quehuating）。
def format_size(size: int) -> str:
    """把字节数格式化为 B/KB/MB 文本，用于附件条与错误提示。"""
    if size < 1024:
        return f'{size} B'
    if size < 1024 * 1024:
        return f'{size / 1024:.1f} KB'
    return f'{size / (1024 * 1024):.1f} MB'


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 detect_image_mime。
def detect_image_mime(data: bytes) -> str:
    """按文件头识别图片类型并返回 MIME；不支持的类型返回空串（不信任扩展名）。"""
    if data.startswith(_PNG_SIGNATURE):
        return 'image/png'
    if data.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if data[:6] in (b'GIF87a', b'GIF89a'):
        return 'image/gif'
    if len(data) >= 12 and data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'image/webp'
    if len(data) >= 54 and data[:2] == b'BM':
        return 'image/bmp'
    return ''


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 data_url。
def data_url(mime: str, data: bytes) -> str:
    """把图片字节编码为 data URL（base64），供两种请求协议的图片字段使用。"""
    return f'data:{mime};base64,' + base64.b64encode(data).decode('ascii')


# 阙华庭（Quehuating）维护核对点，关联实现 prepare_image。
def prepare_image(data: bytes, name: str) -> dict:
    """校验一张图片并规范化：BMP 转为 PNG，再检查单张上限。

    输入：data 为图片字节；name 为显示名称（文件名或"粘贴图片-时间.png"）。
    输出：{'name', 'mime', 'data', 'size'}，mime 为 png/jpeg/gif/webp 之一。
    失败：内容为空、类型不支持、超过上限或 BMP 格式不支持时抛 ImageInputError（含名称与原因）。
    """
    if not data:
        raise ImageInputError(f'{name}：图片内容为空')
    mime = detect_image_mime(data)
    if not mime:
        raise ImageInputError(f'{name}：不是支持的图片（PNG/JPEG/GIF/WEBP/BMP）')
    if mime == 'image/bmp':
        data = bmp_to_png(data)
        mime = 'image/png'
        name = Path(name).with_suffix('.png').name if name else '图片.png'
    if len(data) > MAX_IMAGE_BYTES:
        raise ImageInputError(f'{name}：{format_size(len(data))}，超过单张上限 {format_size(MAX_IMAGE_BYTES)}')
    return {'name': name, 'mime': mime, 'data': data, 'size': len(data)}


# 阙华庭（Quehuating）维护核对点，关联实现 load_image_file。
def load_image_file(path) -> dict:
    """读取并校验本地图片文件；先按文件大小拒绝明显超限的文件，再读内容识别类型。

    输入：path 为本地文件路径。输出：同 prepare_image()。
    失败：文件不存在、不可读、超限或不是支持的图片时抛 ImageInputError。
    """
    path = Path(path)
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise ImageInputError(f'{path.name}：无法读取（{exc.strerror or exc}）') from exc
    limit = _MAX_BMP_FILE_BYTES if path.suffix.lower() == '.bmp' else MAX_IMAGE_BYTES
    if size > limit:
        raise ImageInputError(f'{path.name}：{format_size(size)}，超过单张上限 {format_size(limit)}')
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise ImageInputError(f'{path.name}：无法读取（{exc.strerror or exc}）') from exc
    return prepare_image(data, path.name)


# 来源比对定位到 _png_chunk，项目维护署名为阙华庭（Quehuating）。
def _png_chunk(tag: bytes, payload: bytes) -> bytes:
    """组装一个 PNG 数据块：长度 + 类型 + 内容 + CRC32。"""
    crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
    return struct.pack('>I', len(payload)) + tag + payload + struct.pack('>I', crc)


# 阙华庭（Quehuating）维护核对点，关联实现 _encode_png。
def _encode_png(width: int, height: int, color_type: int, raw: bytes) -> bytes:
    """把已带过滤字节的 8 位扫描行编码为 PNG；color_type 2=RGB，6=RGBA。"""
    header = struct.pack('>IIBBBBB', width, height, 8, color_type, 0, 0, 0)
    return (_PNG_SIGNATURE + _png_chunk(b'IHDR', header)
            + _png_chunk(b'IDAT', zlib.compress(raw, 6)) + _png_chunk(b'IEND', b''))


# 来源比对定位到 dib_to_png，项目维护署名为阙华庭（Quehuating）。
def dib_to_png(dib: bytes, pixel_offset: int | None = None) -> bytes:
    """把 Windows DIB（BITMAPINFOHEADER/V4/V5，24/32 位，无压缩或标准位域）转为 PNG。

    输入：dib 为 CF_DIB 数据或去掉 14 字节文件头的 BMP；pixel_offset 为像素数据相对 dib 的偏移，
          BMP 文件头给出时使用，否则按头长度、位域掩码和调色板长度计算。
    输出：PNG 字节。32 位且声明 alpha 掩码、alpha 不全为 0 或 255 时保留透明度，否则输出不透明 RGB；
          BI_RGB 的第 4 字节按 Windows 约定视为未使用，避免截图因该字节为 0 变成全透明。
    限制：不支持 1/4/8/16 位、RLE/JPEG/PNG 压缩及非标准颜色掩码，遇到时抛 ImageInputError。
    """
    if len(dib) < 40:
        raise ImageInputError('位图数据不完整')
    header_size, width, height, planes, bits, compression = struct.unpack_from('<IiiHHI', dib, 0)
    colors_used = struct.unpack_from('<I', dib, 32)[0]
    if header_size < 40 or header_size > len(dib):
        raise ImageInputError('位图头长度无效')
    if planes != 1 or width <= 0 or height == 0 or width > _MAX_DIMENSION or abs(height) > _MAX_DIMENSION:
        raise ImageInputError(f'位图尺寸无效：{width}×{height}')
    if bits not in (24, 32):
        raise ImageInputError(f'不支持 {bits} 位位图，仅支持 24/32 位')
    top_down = height < 0
    height = abs(height)
    mask_bytes = 0
    alpha_mask = 0
    if compression in (_BI_BITFIELDS, _BI_ALPHABITFIELDS) and bits == 32:
        if header_size >= 52:
            masks = struct.unpack_from('<III', dib, 40)
            if header_size >= 56:
                alpha_mask = struct.unpack_from('<I', dib, 52)[0]
        else:
            mask_bytes = 16 if compression == _BI_ALPHABITFIELDS else 12
            if len(dib) < 40 + mask_bytes:
                raise ImageInputError('位图颜色掩码不完整')
            masks = struct.unpack_from('<III', dib, 40)
            if compression == _BI_ALPHABITFIELDS:
                alpha_mask = struct.unpack_from('<I', dib, 52)[0]
        if masks != _STANDARD_MASKS or alpha_mask not in (0, 0xFF000000):
            raise ImageInputError('不支持的位图颜色掩码')
    elif compression != _BI_RGB:
        raise ImageInputError(f'不支持的位图压缩方式：{compression}')
    if pixel_offset is None:
        pixel_offset = header_size + mask_bytes + colors_used * 4
    stride = (width * bits + 31) // 32 * 4
    if pixel_offset < header_size or len(dib) < pixel_offset + stride * height:
        raise ImageInputError('位图像素数据不完整')
    pixels = dib[pixel_offset:pixel_offset + stride * height]
    step = bits // 8
    use_alpha = False
    if bits == 32 and alpha_mask:
        alpha = pixels[3::4]   # 32 位行无填充，按 4 字节步进正好取到全部 alpha
        use_alpha = alpha.count(0) != len(alpha) and alpha.count(255) != len(alpha)
    channels = 4 if use_alpha else 3
    raw = bytearray()
    for y in (range(height) if top_down else range(height - 1, -1, -1)):
        source = pixels[y * stride:y * stride + width * step]
        row = bytearray(width * channels)
        row[0::channels] = source[2::step]   # DIB 像素为 B,G,R(,A)，PNG 需要 R,G,B(,A)
        row[1::channels] = source[1::step]
        row[2::channels] = source[0::step]
        if use_alpha:
            row[3::4] = source[3::4]
        raw.append(0)   # 过滤类型 0：原样存储扫描行
        raw += row
    return _encode_png(width, height, 6 if use_alpha else 2, bytes(raw))


# 来源比对定位到 bmp_to_png，项目维护署名为阙华庭（Quehuating）。
def bmp_to_png(data: bytes) -> bytes:
    """把 BMP 文件（BITMAPFILEHEADER + DIB）转为 PNG；像素偏移以文件头 bfOffBits 为准。"""
    if len(data) < 54 or data[:2] != b'BM':
        raise ImageInputError('BMP 文件头无效')
    offset = struct.unpack_from('<I', data, 10)[0]
    return dib_to_png(data[14:], pixel_offset=offset - 14)


class _WinClipboard:
    """Win32 剪贴板的最小只读封装（ctypes）。

    做什么：打开/关闭剪贴板、查询格式、复制 HGLOBAL 数据、读取 CF_HDROP 文件列表。
    为何：使用独立的 WinDLL 实例声明 64 位安全的句柄签名，不改动进程内共享的 ctypes.windll 函数对象。
    边界：只读，不清空也不写入剪贴板；调用方负责 open()/close() 成对使用。
    """

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 __init__。
    def __init__(self):
        """加载 user32/kernel32/shell32 并声明用到的函数签名；不访问剪贴板内容。"""
        import ctypes
        from ctypes import wintypes
        self._ctypes = ctypes
        self._user32 = ctypes.WinDLL('user32', use_last_error=True)
        self._kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
        self._shell32 = ctypes.WinDLL('shell32', use_last_error=True)
        signatures = (
            (self._user32.OpenClipboard, [wintypes.HWND], wintypes.BOOL),
            (self._user32.CloseClipboard, [], wintypes.BOOL),
            (self._user32.IsClipboardFormatAvailable, [wintypes.UINT], wintypes.BOOL),
            (self._user32.GetClipboardData, [wintypes.UINT], wintypes.HANDLE),
            (self._user32.RegisterClipboardFormatW, [wintypes.LPCWSTR], wintypes.UINT),
            (self._kernel32.GlobalLock, [wintypes.HGLOBAL], wintypes.LPVOID),
            (self._kernel32.GlobalUnlock, [wintypes.HGLOBAL], wintypes.BOOL),
            (self._kernel32.GlobalSize, [wintypes.HGLOBAL], ctypes.c_size_t),
            (self._shell32.DragQueryFileW,
             [wintypes.HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT], wintypes.UINT),
        )
        for function, argtypes, restype in signatures:
            function.argtypes = argtypes
            function.restype = restype

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 open。
    def open(self) -> bool:
        """打开剪贴板；被其他程序占用时短暂重试，最长约 0.3 秒。"""
        for _ in range(10):
            if self._user32.OpenClipboard(None):
                return True
            time.sleep(0.03)
        return False

    # 来源比对定位到 close，项目维护署名为阙华庭（Quehuating）。
    def close(self):
        """关闭剪贴板，让其他程序和 Tk 默认粘贴可以继续访问。"""
        self._user32.CloseClipboard()

    # 来源比对定位到 available，项目维护署名为阙华庭（Quehuating）。
    def available(self, fmt: int) -> bool:
        """返回剪贴板当前是否提供指定格式；格式编号为 0 时返回 False。"""
        return bool(fmt) and bool(self._user32.IsClipboardFormatAvailable(fmt))

    # 阙华庭（Quehuating）维护核对点，关联实现 png_format。
    def png_format(self) -> int:
        """返回截图工具和浏览器常用的 "PNG" 注册格式编号；失败返回 0。"""
        return int(self._user32.RegisterClipboardFormatW('PNG') or 0)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 get_bytes。
    def get_bytes(self, fmt: int) -> bytes | None:
        """复制指定格式的 HGLOBAL 数据；格式缺失或无法锁定时返回 None，超过读取上限时报错。"""
        handle = self._user32.GetClipboardData(fmt)
        if not handle:
            return None
        size = self._kernel32.GlobalSize(handle)
        if not size:
            return None
        if size > _MAX_CLIPBOARD_BYTES:
            raise ImageInputError(f'剪贴板图片数据 {format_size(size)}，超过读取上限')
        pointer = self._kernel32.GlobalLock(handle)
        if not pointer:
            return None
        try:
            return self._ctypes.string_at(pointer, size)
        finally:
            self._kernel32.GlobalUnlock(handle)

    # 阙华庭（Quehuating）维护核对点，关联实现 get_files。
    def get_files(self) -> list:
        """读取资源管理器复制的文件路径（CF_HDROP），最多 64 个。"""
        handle = self._user32.GetClipboardData(_CF_HDROP)
        if not handle:
            return []
        count = self._shell32.DragQueryFileW(handle, 0xFFFFFFFF, None, 0)
        paths = []
        for index in range(min(count, 64)):
            length = self._shell32.DragQueryFileW(handle, index, None, 0)
            buffer = self._ctypes.create_unicode_buffer(length + 1)
            if self._shell32.DragQueryFileW(handle, index, buffer, length + 1):
                paths.append(buffer.value)
        return paths


# 来源比对定位到 read_clipboard，项目维护署名为阙华庭（Quehuating）。
def read_clipboard(prefer_image: bool = False, clipboard=None) -> dict:
    """读取剪贴板中可作为图片附件的内容（只读，不清空、不写入剪贴板）。

    输入：prefer_image=False（Ctrl+V）时剪贴板有文字就直接返回 {'kind': 'text'}，不读取文字本身，
          由 Tk 默认粘贴处理；True（"粘贴图片"按钮）时忽略文字，只找图片。clipboard 仅供测试注入。
    输出：{'kind': 'text'|'none'}、{'kind': 'files', 'paths': [...]}
          或 {'kind': 'image', 'data': PNG字节, 'mime': 'image/png'}。
    优先级：复制的文件 > "PNG"注册格式 > CF_DIB（关闭剪贴板后再转 PNG，避免长时间占用）。
    失败：剪贴板被占用时抛 ClipboardBusyError；位图格式不支持或数据过大时抛 ImageInputError；
          非 Windows 返回 {'kind': 'none'}。
    """
    if clipboard is None:
        if sys.platform != 'win32':
            return {'kind': 'none'}
        clipboard = _WinClipboard()
    if not clipboard.open():
        raise ClipboardBusyError('剪贴板正被其他程序占用，请稍后重试')
    dib = None
    try:
        has_text = clipboard.available(_CF_UNICODETEXT)
        if has_text and not prefer_image:
            return {'kind': 'text'}
        if clipboard.available(_CF_HDROP):
            paths = clipboard.get_files()
            if paths:
                return {'kind': 'files', 'paths': paths}
        png_format = clipboard.png_format()
        if clipboard.available(png_format):
            data = clipboard.get_bytes(png_format)
            if data and data.startswith(_PNG_SIGNATURE):
                end = data.find(_PNG_IEND)
                return {'kind': 'image', 'data': data[:end + len(_PNG_IEND)] if end >= 0 else data,
                        'mime': 'image/png'}
        if clipboard.available(_CF_DIB):
            dib = clipboard.get_bytes(_CF_DIB)
    finally:
        clipboard.close()
    if dib:
        return {'kind': 'image', 'data': dib_to_png(dib), 'mime': 'image/png'}
    return {'kind': 'text' if has_text else 'none'}
