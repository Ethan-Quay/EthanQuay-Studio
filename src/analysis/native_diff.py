# -*- coding: utf-8 -*-
"""以历史快照的实际读取范围筛选待解码变量，不过滤任何未证明相同的值。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: analysis/native_diff.py
from __future__ import annotations


class NativeComparisonPlan:
    """同一变量目录的读取计划；按小范围比较字节，不访问当前进程或DLL。"""

    def __init__(self, catalog, keys):
        """编译字段读取宽度和指针路径；不支持的布局保留为逐字段比较。"""
        self.fallback = []
        groups = {}
        for key in keys:
            entry = catalog.entries[key]
            root = entry['root']
            if 'constant' in root and not entry['ops'] and not entry.get('error'):
                # NaN等常量并不等于自身，仍交给正常比较器判断。
                self.fallback.append(key)
                continue
            _, node = catalog.actual(entry['type'])
            width = self._width(node, entry.get('bit'))
            if entry.get('error') or root['rva'] is None or width is None:
                self.fallback.append(key)
                continue
            offset, path = root['rva'], []
            for operation, count in entry['ops']:
                if operation == 'offset':
                    offset += count
                else:
                    path.append((offset, count))
                    offset = 0
            path = tuple(path)
            group = groups.setdefault((path, offset // 512), [offset, offset + width, []])
            group[0] = min(group[0], offset)
            group[1] = max(group[1], offset + width)
            group[2].append(key)
        self.groups = [(path, start, end - start, members)
                       for (path, _), (start, end, members) in groups.items()]

    @staticmethod
    def _width(node, bit):
        """返回与原生解码器一致的读取宽度，未知/非法类型不采用快速路径。"""
        kind, size = node['kind'], node.get('size', 0)
        if kind in ('struct', 'union', 'array'):
            return 1
        if kind not in ('base', 'enum', 'pointer') or not 0 < size <= 16:
            return None
        if bit:
            shift, width = bit
            if shift < 0 or not 0 < width <= size * 8 or shift + width > size * 8:
                return None
            return (shift + width + 7) // 8
        return size

    @staticmethod
    def _resolve(snapshot, path, cache):
        """按历史读取顺序解析指针；NULL或不可读时回退，不猜测指向内容。"""
        if path not in cache:
            address = snapshot.base
            try:
                for offset, width in path:
                    address = int.from_bytes(snapshot.read(address + offset, width), 'little')
                    if address == 0:
                        raise ValueError('空指针')
                cache[path] = address
            except (ValueError, OverflowError):
                cache[path] = None
        return cache[path]

    @staticmethod
    def _span(snapshot, address, size):
        """证明整段与各字段读取一致；较早重叠块可能遮蔽字段时不跳过解码。"""
        end = address + size
        for index, (start, data) in enumerate(snapshot.blocks):
            if start <= address and end <= start + len(data):
                for earlier_start, earlier_data in snapshot.blocks[:index]:
                    if earlier_start < end and address < earlier_start + len(earlier_data):
                        return None
                return data[address - start:end - start]
        return None

    def candidates(self, left, right):
        """返回仍需比较的原生字段；仅双侧可读且字节相同的组可省略。"""
        left_native, right_native = getattr(left, 'native', None), getattr(right, 'native', None)
        if left_native is None or right_native is None:
            return [*self.fallback, *(key for *_, members in self.groups for key in members)]
        a, b = left_native.snapshot, right_native.snapshot
        a_cache, b_cache = {}, {}
        pending = list(self.fallback)
        for path, offset, width, members in self.groups:
            a_start = self._resolve(a, path, a_cache)
            b_start = self._resolve(b, path, b_cache)
            if a_start is not None and b_start is not None:
                old = self._span(a, a_start + offset, width)
                new = self._span(b, b_start + offset, width)
                if old is not None and old == new:
                    continue
            pending.extend(members)
        return pending
