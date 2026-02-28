"""Read the PE image layout without loading code or requiring a third-party runtime."""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: build/native_pe.py
from __future__ import annotations
import struct
from pathlib import Path

class PEImage:
    def __init__(self, path):
        self.path = Path(path)
        self.data = self.path.read_bytes()
        data = self.data
        if data[:2] != b'MZ':
            raise ValueError('全局变量目录需要有效PE DLL')
        pe = struct.unpack_from('<I', data, 0x3c)[0]
        if data[pe:pe+4] != b'PE\0\0':
            raise ValueError('无效PE签名')
        machine, count, _, symbols, n_symbols, optional_size, _ = struct.unpack_from('<HHIIIHH', data, pe+4)
        optional = pe + 24
        magic = struct.unpack_from('<H', data, optional)[0]
        if magic == 0x20b:
            self.address_size = 8
            self.image_base = struct.unpack_from('<Q', data, optional+24)[0]
        elif magic == 0x10b:
            self.address_size = 4
            self.image_base = struct.unpack_from('<I', data, optional+28)[0]
        else:
            raise ValueError('不支持的PE位数')
        self.machine = {0x8664: 'x64', 0x14c: 'x86'}.get(machine, str(machine))
        strings = symbols + n_symbols * 18
        string_size = struct.unpack_from('<I', data, strings)[0] if symbols and strings+4 <= len(data) else 0
        self.sections = []
        for index in range(count):
            at = optional + optional_size + index * 40
            raw_name = data[at:at+8].rstrip(b'\0')
            if raw_name.startswith(b'/'):
                try:
                    offset = strings + int(raw_name[1:])
                    if not strings+4 <= offset < strings+string_size:
                        raise ValueError('PE长节名称越界')
                    end = data.index(0, offset, min(len(data), strings+string_size))
                    name = data[offset:end].decode('ascii')
                except (ValueError, UnicodeError):
                    name = raw_name.decode('ascii', 'replace')
            else:
                name = raw_name.decode('ascii', 'replace')
            size, rva, raw_size, raw_offset = struct.unpack_from('<IIII', data, at+8)
            characteristics = struct.unpack_from('<I', data, at+36)[0]
            self.sections.append({'name': name, 'rva': rva, 'size': size or raw_size,
                                  'raw_size': raw_size, 'raw_offset': raw_offset,
                                  'readable': bool(characteristics & 0x40000000),
                                  'executable': bool(characteristics & 0x20000000)})

    def section_data(self, name):
        section = next((item for item in self.sections if item['name'] == name), None)
        if section is None:
            return None
        start, size = section['raw_offset'], min(section['raw_size'], section['size'])
        if start+size > len(self.data):
            raise ValueError('PE调试节越界')
        return self.data[start:start+size]
