"""Safe, exact native global observations and portable historical decoding.

The catalogue is bound to the DLL SHA256. ReadProcessMemory is used instead of
arbitrary ctypes dereferencing. History stores bytes observed at that tick;
opening an old trace never reads any currently running DLL.
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: build/native_symbols.py
from __future__ import annotations
from collections.abc import Mapping
from functools import lru_cache
import ctypes as C
import hashlib
import json
import math
from pathlib import Path
import struct
import zlib

CONTRACT = 'hostsim-native-globals-v1'
CATALOG_FILE = 'global_variables.json'
MAX_ENTRIES = 250000
MAX_NATIVE_BYTES = 4 * 1024 * 1024
MAX_POINTER_BYTES = 256 * 1024
MAX_POINTEE_BYTES = 64 * 1024
MAX_POINTER_DEPTH = 3

class NativeCatalog:
    def __init__(self, data):
        if data.get('contract') != CONTRACT or data.get('address_size') not in (4, 8):
            raise ValueError('不支持的全局变量目录契约')
        self.data = data
        self.types = data['types']
        self.roots = {item['key']: item for item in data['roots']}
        if len(self.roots) != len(data['roots']):
            raise ValueError('全局变量根名称重复')
        self.entries = {}
        self._variables = None
        for root in data['roots']:
            self._expand(root, root['key'], root['type'], (), (), 0)
        self._has_pointer_cache = {}

    def actual(self, type_key):
        seen = set()
        while self.types[type_key]['kind'] == 'alias':
            if type_key in seen:
                raise ValueError('无效类型别名循环')
            seen.add(type_key)
            type_key = self.types[type_key]['type']
        return type_key, self.types[type_key]

    def _expand(self, root, key, type_key, operations, ancestors, pointer_depth, bit=None):
        if len(self.entries) >= MAX_ENTRIES or len(key) > 512:
            raise ValueError('全局变量目录超过完整展开上限；不能静默遗漏变量')
        canonical, node = self.actual(type_key)
        self.entries[key] = {'root': root, 'type': canonical, 'ops': operations, 'bit': bit}
        if canonical in ancestors:
            return
        ancestors = (*ancestors, canonical)
        if node['kind'] in ('struct', 'union'):
            for member in node['members']:
                member_key = key+'.'+member['name']
                if member['offset'] is None:
                    self.entries[member_key] = {'root': root, 'type': member['type'], 'ops': operations,
                                                'bit': None, 'error': '不支持的成员位置表达式'}
                    continue
                offset = member['offset']
                bit_info = None
                if 'bit_size' in member:
                    if 'data_bit_offset' in member:
                        bit_start = member['data_bit_offset']
                        offset, shift = divmod(bit_start, 8)
                    else:
                        _, storage = self.actual(member['type'])
                        shift = storage.get('size', 0)*8-member.get('bit_offset', 0)-member['bit_size']
                    bit_info = (shift, member['bit_size'])
                self._expand(root, member_key, member['type'], (*operations, ('offset', offset)),
                             ancestors, pointer_depth, bit_info)
        elif node['kind'] == 'array':
            _, element = self.actual(node['type'])
            stride = element.get('size', 0)
            if stride:
                for index in range(node['count']):
                    self._expand(root, f'{key}[{index+node.get("lower", 0)}]', node['type'],
                                 (*operations, ('offset', index*stride)), ancestors, pointer_depth)
        elif node['kind'] == 'pointer' and pointer_depth < 2:
            _, target = self.actual(node['type'])
            if target['kind'] not in ('void', 'function', 'unsupported'):
                self._expand(root, key+'.deref', node['type'], (*operations, ('deref', node['size'])),
                             ancestors, pointer_depth+1)

    @property
    def variables(self):
        if self._variables is None:
            from trace_store import Variable, _variables
            values = []
            for key, entry in self.entries.items():
                root = entry['root']
                _, node = self.actual(entry['type'])
                kind = 'pointer' if node['kind'] == 'pointer' else 'enum' if node['kind'] == 'enum' else 'flag' if node.get('encoding') == 2 else 'number' if node['kind'] == 'base' else 'text'
                scope = {'global': '全局变量', 'static': '文件静态', 'local_static': '函数静态'}[root['scope']]
                if kind == 'pointer':
                    scope = '全局指针' if root['scope'] == 'global' else scope+'指针'
                label = scope+' '+key.split('.', 1)[1]
                note = root.get('note', '')
                if node['kind'] in ('struct', 'union', 'array'):
                    note += '；容器可搜索/选择其成员，布局为宿主DLL布局'
                if kind == 'pointer':
                    note += '；地址精确显示；.deref为当帧已安全采集的指向内容'
                note += '；自动展开指针两层/循环终止，采集目标深度三层且总额256KiB；未知/void/函数指针仅显示地址'
                values.append(Variable(key, label, '', kind,
                    f"{root['source']}:{root['line']}；C类型 {node['name']}", True, note.lstrip('；'), root['key']))
            self._variables = _variables(values)
        return self._variables

    def has_pointers(self, type_key, ancestors=()):
        canonical, node = self.actual(type_key)
        if canonical in self._has_pointer_cache:
            return self._has_pointer_cache[canonical]
        if canonical in ancestors:
            return False
        if node['kind'] == 'pointer':
            return True
        if node['kind'] == 'array':
            result = self.has_pointers(node['type'], (*ancestors, canonical))
        elif node['kind'] in ('struct', 'union'):
            result = any(self.has_pointers(member['type'], (*ancestors, canonical)) for member in node['members'])
        else:
            result = False
        self._has_pointer_cache[canonical] = result
        return result

@lru_cache(maxsize=4)
def catalog_from_json(text):
    if len(text) > 16*1024*1024:
        raise ValueError('变量目录过大')
    return NativeCatalog(json.loads(text))

def load_catalog(build_directory, *, required=True):
    directory = Path(build_directory)
    path = directory/CATALOG_FILE
    if not path.is_file():
        if not required:
            return None
        raise ValueError('缺少完整全局变量目录；请重新同步正式源码并构建')
    text = path.read_text(encoding='utf-8')
    catalog = catalog_from_json(text)
    dll = directory/'PUBLIC_TARGET_HostSim_v2.dll'
    digest = hashlib.sha256(dll.read_bytes()).hexdigest()
    if digest != catalog.data['dll_sha256']:
        raise ValueError('全局变量目录与DLL不匹配；请重新同步构建，不读取错误地址')
    manifest = json.loads((directory/'manifest.json').read_text(encoding='utf-8'))
    binding = manifest.get('global_variables', {})
    if binding.get('sha256') != hashlib.sha256(text.encode('utf-8')).hexdigest() or binding.get('dll_sha256') != digest:
        raise ValueError('全局变量目录清单校验失败；请重新同步构建')
    return catalog

class NativeSnapshot:
    def __init__(self, base, blocks=(), errors=None):
        self.base = int(base)
        self.blocks = list(blocks)
        self.errors = dict(errors or {})

    def read(self, address, size):
        if size < 0 or size > MAX_NATIVE_BYTES:
            raise ValueError('读取尺寸越界')
        for start, data in self.blocks:
            offset = address-start
            if 0 <= offset and offset+size <= len(data):
                return data[offset:offset+size]
        message = self.errors.get(str(address), '该地址内容未在此帧采集（无效地址、超出指针范围或采集上限）')
        raise ValueError(message)

    def to_blob(self):
        header = json.dumps({'base': self.base, 'blocks': [[start, len(data)] for start,data in self.blocks],
                             'errors': self.errors}, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        raw = struct.pack('<I', len(header))+header+b''.join(data for _,data in self.blocks)
        if len(raw) > MAX_NATIVE_BYTES:
            raise ValueError('原生变量快照超过大小上限')
        return zlib.compress(raw, 1)

    @classmethod
    def from_blob(cls, blob):
        inflater = zlib.decompressobj()
        raw = inflater.decompress(blob, MAX_NATIVE_BYTES+1)
        if len(raw) > MAX_NATIVE_BYTES or not inflater.eof or inflater.unused_data or inflater.unconsumed_tail or len(raw)<4:
            raise ValueError('原生变量快照损坏/超限')
        size = struct.unpack_from('<I', raw)[0]
        if size > len(raw)-4:
            raise ValueError('原生变量快照头越界')
        header = json.loads(raw[4:4+size])
        at, blocks = 4+size, []
        for start, count in header['blocks']:
            if type(start) is not int or type(count) is not int or start < 0 or count < 0 or at+count>len(raw):
                raise ValueError('原生变量快照块越界')
            blocks.append((start, raw[at:at+count])); at += count
        if at != len(raw):
            raise ValueError('原生变量快照尾不匹配')
        return cls(header['base'], blocks, header.get('errors'))

class NativeValues(Mapping):
    def __init__(self, catalog, snapshot):
        self.catalog, self.snapshot = catalog, snapshot
        self.cache, self.errors = {}, {}

    def __len__(self):
        return len(self.catalog.entries)

    def __iter__(self):
        return iter(self.catalog.entries)

    def __getitem__(self, key):
        if key not in self.catalog.entries:
            raise KeyError(key)
        if key in self.cache:
            return self.cache[key]
        entry = self.catalog.entries[key]
        root = entry['root']
        try:
            if entry.get('error'):
                raise ValueError(entry['error'])
            if 'constant' in root and not entry['ops']:
                result = root['constant']
            else:
                if root['rva'] is None:
                    raise ValueError(root.get('note') or '无可读存储位置')
                address = self.snapshot.base+root['rva']
                for operation, count in entry['ops']:
                    if operation == 'offset':
                        address += count
                    else:
                        address = int.from_bytes(self.snapshot.read(address, count), 'little')
                        if address == 0:
                            raise ValueError('空指针 NULL；未解引用')
                _, node = self.catalog.actual(entry['type'])
                result = self._value(node, address, entry.get('bit'))
            self.cache[key] = result
        except (ValueError, OverflowError, struct.error) as error:
            self.cache[key] = None
            self.errors[key] = str(error)
        return self.cache[key]

    def _value(self, node, address, bit):
        kind, size = node['kind'], node.get('size', 0)
        if kind in ('struct', 'union', 'array'):
            # Verify the object exists at this tick before describing its container.
            self.snapshot.read(address, max(1, min(size, 1)))
            return f"{'数组['+str(node['count'])+']' if kind=='array' else '联合体' if kind=='union' else '结构体'} · {size} 字节；选择成员查看值"
        if kind not in ('base', 'enum', 'pointer') or not size or size > 16:
            raise ValueError('类型暂不支持数值解码：'+node['name'])
        signed = node.get('encoding') in (5, 6)
        if kind == 'enum':
            _, base = self.catalog.actual(node.get('type', 'void'))
            signed = base.get('encoding', 5) in (5, 6)
        if bit:
            shift, width = bit
            if shift < 0 or not 0 < width <= size*8 or shift+width > size*8:
                raise ValueError('不支持的位域布局')
            # Packed bitfields may occupy fewer bytes than their declared int type.
            raw = self.snapshot.read(address, (shift+width+7)//8)
            value = (int.from_bytes(raw, 'little') >> shift) & ((1 << width)-1)
            return value-(1 << width) if signed and value & (1 << (width-1)) else value
        raw = self.snapshot.read(address, size)
        if node.get('encoding') == 4:
            if size not in (4, 8):
                raise ValueError('不支持的浮点宽度')
            value = struct.unpack('<f' if size==4 else '<d', raw)[0]
            if not math.isfinite(value):
                raise ValueError('浮点值为NaN/Inf')
            return value
        return int.from_bytes(raw, 'little', signed=signed)

    def status(self, key):
        self[key]
        return self.errors.get(key, '')

    def display(self, key):
        value = self[key]
        if value is None:
            return '不可读：'+self.status(key)
        _, node = self.catalog.actual(self.catalog.entries[key]['type'])
        if node['kind'] == 'pointer':
            return 'NULL (0x0)' if value==0 else f'0x{value:0{self.catalog.data["address_size"]*2}X}'
        if node['kind'] == 'enum':
            label = node.get('values', {}).get(str(value))
            return str(value)+(f' ({label})' if label else '')
        return f'{value:g}' if isinstance(value, float) else str(value)

class NativeSampler:
    def __init__(self, dll, catalog):
        self.catalog = catalog
        self.base = int(dll._handle)
        kernel = C.WinDLL('kernel32', use_last_error=True)
        self.rpm = kernel.ReadProcessMemory
        self.rpm.argtypes = [C.c_void_p, C.c_void_p, C.c_void_p, C.c_size_t, C.POINTER(C.c_size_t)]
        self.rpm.restype = C.c_int
        kernel.GetCurrentProcess.argtypes = []; kernel.GetCurrentProcess.restype = C.c_void_p
        self.process = kernel.GetCurrentProcess()

    def _read(self, address, size):
        if not 0 < address < (1 << (self.catalog.data['address_size']*8)) or not 0 < size <= MAX_NATIVE_BYTES:
            raise ValueError('地址/读取大小越界')
        target = C.create_string_buffer(size)
        copied = C.c_size_t()
        if not self.rpm(self.process, C.c_void_p(address), target, size, C.byref(copied)) or copied.value != size:
            raise ValueError(f'安全读取失败 WinError {C.get_last_error()}；未解引用无效内存')
        return target.raw

    def capture(self):
        snapshot = NativeSnapshot(self.base)
        for region in self.catalog.data['regions']:
            address = self.base+region['rva']
            try:
                snapshot.blocks.append((address, self._read(address, region['size'])))
            except ValueError as error:
                snapshot.errors[str(address)] = str(error)
        budget, visited = [0], set()

        def ensure(address, size):
            try:
                snapshot.read(address, size)
                return True
            except ValueError:
                pass
            if size <= 0:
                return False
            if size > MAX_POINTEE_BYTES or budget[0]+size > MAX_POINTER_BYTES:
                snapshot.errors[str(address)] = '指向内容超过单对象64KiB/每帧256KiB采集上限；地址值仍可查看'
                return False
            try:
                data = self._read(address, size)
                snapshot.blocks.append((address, data)); budget[0] += size
                return True
            except ValueError as error:
                snapshot.errors[str(address)] = str(error)
                return False

        def walk(address, type_key, depth):
            canonical, node = self.catalog.actual(type_key)
            identity = (address, canonical)
            if identity in visited:
                return
            visited.add(identity)
            if node['kind'] == 'pointer':
                try:
                    target_address = int.from_bytes(snapshot.read(address, node['size']), 'little')
                except ValueError:
                    return
                _, target = self.catalog.actual(node['type'])
                if not target_address or target['kind'] in ('void', 'function', 'unsupported'):
                    return
                if depth >= MAX_POINTER_DEPTH:
                    snapshot.errors.setdefault(str(target_address), '指针采集达到三层深度上限')
                    return
                if ensure(target_address, target.get('size', 0)):
                    walk(target_address, node['type'], depth+1)
            elif node['kind'] in ('struct', 'union'):
                for member in node['members']:
                    if member['offset'] is not None and self.catalog.has_pointers(member['type']):
                        walk(address+member['offset'], member['type'], depth)
            elif node['kind'] == 'array' and self.catalog.has_pointers(node['type']):
                _, element = self.catalog.actual(node['type'])
                for index in range(node['count']):
                    walk(address+index*element.get('size', 0), node['type'], depth)
        for root in self.catalog.data['roots']:
            if root['rva'] is not None and self.catalog.has_pointers(root['type']):
                walk(self.base+root['rva'], root['type'], 0)
        return snapshot
