# -*- coding: utf-8 -*-
"""用逐字段历史解码作参考，验证差分提速不会遗漏值或读取状态变化。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_native_diff.py
from __future__ import annotations

from copy import deepcopy
import json
import math
from pathlib import Path
import random
import struct
import tempfile
import unittest
from unittest.mock import patch

from diagnostic_diff import compare_traces, _same
from native_diff import NativeComparisonPlan
from native_symbols import CONTRACT, NativeCatalog, NativeSnapshot, NativeValues
from trace_store import ObservedValues, TraceWriter, Variable


def _catalog(*, array_count=4):
    """构造包含容器、指针、位域和不可读字段的历史目录，不依赖当前DLL。"""
    types = {
        'void': {'kind': 'void', 'name': 'void', 'size': 0},
        'u8': {'kind': 'base', 'name': 'uint8', 'size': 1, 'encoding': 8},
        'u32': {'kind': 'base', 'name': 'uint32', 'size': 4, 'encoding': 7},
        'u64': {'kind': 'base', 'name': 'uint64', 'size': 8, 'encoding': 7},
        'f32': {'kind': 'base', 'name': 'float', 'size': 4, 'encoding': 4},
        'large': {'kind': 'base', 'name': 'large', 'size': 17, 'encoding': 7},
        'alias': {'kind': 'alias', 'type': 'u64', 'name': 'alias'},
        'enum': {'kind': 'enum', 'name': 'Mode', 'size': 4, 'type': 'u32'},
        'bytes': {'kind': 'array', 'name': 'bytes', 'type': 'u8', 'count': array_count, 'size': array_count},
        'union': {'kind': 'union', 'name': 'Union', 'size': 4, 'members': [
            {'name': 'integer', 'type': 'u32', 'offset': 0},
            {'name': 'floating', 'type': 'f32', 'offset': 0}]},
        'record': {'kind': 'struct', 'name': 'Record', 'size': 64, 'members': [
            {'name': 'scalar', 'type': 'u32', 'offset': 0},
            {'name': 'packed', 'type': 'u32', 'offset': 8, 'bit_size': 3, 'data_bit_offset': 65},
            {'name': 'floating', 'type': 'f32', 'offset': 12},
            {'name': 'exact', 'type': 'alias', 'offset': 16},
            {'name': 'mode', 'type': 'enum', 'offset': 24},
            {'name': 'union', 'type': 'union', 'offset': 28},
            {'name': 'unsupported', 'type': 'large', 'offset': 32},
            {'name': 'bad_bit', 'type': 'u32', 'offset': 52, 'bit_size': 33, 'bit_offset': 0},
            {'name': 'unknown', 'type': 'u32', 'offset': None}]},
        'pointer': {'kind': 'pointer', 'name': 'Record*', 'size': 8, 'type': 'record'},
        'double_pointer': {'kind': 'pointer', 'name': 'Record**', 'size': 8, 'type': 'pointer'},
    }
    roots = []
    for name, kind, rva in [('record', 'record', 0x100), ('pointer', 'pointer', 0x200),
                            ('double_pointer', 'double_pointer', 0x208),
                            ('bytes', 'bytes', 0x3000), ('missing', 'u32', None),
                            ('constant', 'u32', None)]:
        roots.append({'key': 'global.'+name, 'name': name, 'type': kind, 'rva': rva,
                      'scope': 'global', 'source': 'fixture.c', 'line': 1})
    roots[-1]['constant'] = 19
    return NativeCatalog({'contract': CONTRACT, 'address_size': 8, 'types': types, 'roots': roots})


def _snapshot(*, base=0x100000, scalar=17, exact=2**63+3, floating=1.25):
    """提供两个解引用层级和足够的原生内存，供测试显式改变字节与缺口。"""
    image = bytearray(0x5000)
    struct.pack_into('<I', image, 0x100, scalar)
    image[0x108] = 6
    struct.pack_into('<fQ', image, 0x10c, floating, exact)
    struct.pack_into('<QQ', image, 0x200, 0x800000, 0x900000)
    record = bytes(image[0x100:0x140])
    return NativeSnapshot(base, [(base, bytes(image)), (0x800000, record),
                                 (0x900000, struct.pack('<Q', 0x800000))])


def _observed(catalog, snapshot):
    """包装正常历史解码器，比较计划不能读取测试的参考结果缓存。"""
    return ObservedValues({}, NativeValues(catalog, snapshot))


class NativePlanTests(unittest.TestCase):
    """所有实际变化都必须留给正常解码器，宁可保守回退也不能漏报。"""

    def _assert_covers_reference(self, catalog, left, right, tolerance=0.0):
        """逐字段计算真值，检查每个变化字段均包含在计划候选中。"""
        old, new = _observed(catalog, left), _observed(catalog, right)
        changed = {key for key in catalog.entries
                   if not _same(old.get(key), new.get(key), tolerance) or old.status(key) != new.status(key)}
        pending = NativeComparisonPlan(catalog, catalog.entries).candidates(
            _observed(catalog, left), _observed(catalog, right))
        self.assertEqual(len(pending), len(set(pending)))
        self.assertFalse(changed - set(pending), str(changed - set(pending)))
        return changed, set(pending)

    def test_scalars_packed_uint64_containers_and_float(self):
        """标量、位域、大整数相邻值和容器描述的正常解码变化不被吞掉。"""
        catalog = _catalog()
        left, right = _snapshot(), _snapshot(scalar=23, exact=2**63+4, floating=1.251)
        raw = bytearray(right.blocks[0][1]); raw[0x108] = 8; raw[0x3002] = 1
        right.blocks[0] = (right.base, bytes(raw))
        changed, _ = self._assert_covers_reference(catalog, left, right, tolerance=0.01)
        self.assertIn('global.record.scalar', changed)
        self.assertIn('global.record.exact', changed)
        self.assertIn('global.record.packed', changed)
        self.assertIn('global.bytes[2]', changed)
        self.assertNotIn('global.record.floating', changed)
        self.assertNotIn('global.record', changed)

    def test_relocation_pointer_contents_and_two_level_dereference(self):
        """不同基址和两层指针最终读取位置变化仍与逐字段结果一致。"""
        catalog = _catalog()
        left, right = _snapshot(), _snapshot(base=0x200000)
        self.assertEqual(self._assert_covers_reference(catalog, left, right)[0], set())
        data = bytearray(right.blocks[1][1]); struct.pack_into('<I', data, 0, 71)
        right.blocks[1] = (0x800000, bytes(data))
        changed, _ = self._assert_covers_reference(catalog, left, right)
        self.assertIn('global.pointer.deref.scalar', changed)
        self.assertIn('global.double_pointer.deref.deref.scalar', changed)
        self.assertNotIn('global.pointer', changed)

    def test_null_unreadable_pointer_and_status_only_difference(self):
        """NULL与未采集都返回None，但状态差异必须被保留。"""
        catalog = _catalog()
        left, right = _snapshot(), _snapshot()
        raw = bytearray(left.blocks[0][1]); struct.pack_into('<Q', raw, 0x200, 0)
        left.blocks[0] = (left.base, bytes(raw))
        right.blocks = [right.blocks[0], right.blocks[2]]
        changed, _ = self._assert_covers_reference(catalog, left, right)
        self.assertIn('global.pointer.deref.scalar', changed)
        a, b = _observed(catalog, left), _observed(catalog, right)
        self.assertIsNone(a['global.pointer.deref.scalar'])
        self.assertIsNone(b['global.pointer.deref.scalar'])
        self.assertNotEqual(a.status('global.pointer.deref.scalar'), b.status('global.pointer.deref.scalar'))
        left, right = NativeSnapshot(1, errors={'257': '读取失败A'}), NativeSnapshot(1, errors={'257': '读取失败B'})
        changed, _ = self._assert_covers_reference(catalog, left, right)
        self.assertIn('global.record', changed)

    def test_earlier_partial_block_preserves_read_priority(self):
        """先出现的小块遮蔽后面完整块的字段时不能只比较完整块。"""
        catalog = _catalog()
        left, right = _snapshot(), _snapshot()
        right.blocks.insert(0, (right.base+0x100, struct.pack('<I', 99)))
        changed, _ = self._assert_covers_reference(catalog, left, right)
        self.assertIn('global.record.scalar', changed)
        self.assertEqual(_observed(catalog, right)['global.record.scalar'], 99)

    def test_unknown_layout_and_missing_location_always_fall_back(self):
        """未知位置、宽度和位域不使用快路；目录常量保持正确。"""
        catalog = _catalog()
        _, pending = self._assert_covers_reference(catalog, _snapshot(), _snapshot())
        self.assertIn('global.missing', pending)
        self.assertIn('global.record.unknown', pending)
        self.assertIn('global.record.unsupported', pending)
        self.assertIn('global.record.bad_bit', pending)
        self.assertIn('global.constant', pending)

    def test_seeded_mutations_and_fragmented_blocks_match_reference(self):
        """以固定种子改变地址、内存碎片和位模式，覆盖非单一模板的读取边界。"""
        catalog, generator = _catalog(), random.Random(5182026)
        for trial in range(50):
            with self.subTest(trial=trial):
                left, right = _snapshot(), _snapshot(base=0x200000 if trial % 2 else 0x100000)
                block = generator.randrange(3)
                address, content = right.blocks[block]
                raw = bytearray(content)
                for _ in range(8):
                    position = generator.randrange(len(raw)); raw[position] ^= generator.randrange(1, 256)
                right.blocks[block] = (address, bytes(raw))
                if trial % 3 == 0:
                    right.blocks.insert(0, (right.base+0x10c, struct.pack('<I', 0x7fc00000)))
                if trial % 5 == 0:
                    right.blocks = right.blocks[1:]
                self._assert_covers_reference(catalog, left, right)


class NativeTraceDiffTests(unittest.TestCase):
    """通过实际SQLite与Excel导出验证快路和逐字段参考路径一致。"""

    def _write_trace(self, path, catalog, snapshots, values=None):
        """保存测试快照和基础字段，避免通过伪造Reader绕开读取契约。"""
        variables = [Variable('dense.value', '基础值', '', 'number', 'fixture')]
        with TraceWriter(path, variables, {'source': {'原Log_SHA256': 'fixture'}}, native_catalog=catalog) as writer:
            for index, snapshot in enumerate(snapshots):
                writer.append(index, index*10, {'dense.value': (values or [0]*len(snapshots))[index]}, native_snapshot=snapshot)
        return path

    def test_optimized_report_equals_forced_full_decode_and_exports_status(self):
        """比较值和状态真值一致，JSON、变量统计和Excel明细均保留错误原因。"""
        catalog = _catalog()
        left = [_snapshot(), _snapshot(), NativeSnapshot(1, errors={'257': '读取失败A'})]
        right = [_snapshot(base=0x200000), _snapshot(exact=2**63+4), NativeSnapshot(1, errors={'257': '读取失败B'})]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            base = self._write_trace(root/'base.sqlite3', catalog, left)
            cand = self._write_trace(root/'candidate.sqlite3', catalog, right, [1, 0, 0])
            fast = compare_traces(base, cand, root/'fast')
            with patch('diagnostic_diff.NativeComparisonPlan.candidates', side_effect=lambda a, b: list(catalog.entries)), \
                    patch('diagnostic_diff._identical_native_snapshots', return_value=False):
                reference = compare_traces(base, cand, root/'reference')
            fast.pop('created_at'); reference.pop('created_at')
            self.assertEqual(fast, reference)
            self.assertEqual(fast['variables']['global.record.exact']['max_abs_delta'], 1)
            status = fast['variables']['global.record.scalar']
            self.assertEqual(status['baseline_first_status'], '读取失败A')
            self.assertEqual(status['candidate_first_status'], '读取失败B')
            saved = json.loads((root/'fast/diff_summary.json').read_text(encoding='utf-8'))
            self.assertEqual(saved['variables']['global.record.scalar'], status)
            from openpyxl import load_workbook
            workbook = load_workbook(root/'fast/diff_summary.xlsx', read_only=True)
            try:
                rows = list(workbook['逐帧差异'].values)
                self.assertIn('基线状态', rows[0])
                row = next(row for row in rows[1:] if row[3] == 'global.record.scalar')
                self.assertEqual(row[4:6], (None, None))
                self.assertEqual(row[7:9], ('读取失败A', '读取失败B'))
            finally:
                workbook.close()

    def test_identical_native_regions_avoid_decode_while_dense_values_compare(self):
        """数千个相同原生字段不做解码，基础字段的真实变化仍被报告。"""
        catalog = _catalog(array_count=4096)
        # 去掉故意不可读的测试字段，以测量实际解码次数而不是候选数量。
        catalog = NativeCatalog({**catalog.data, 'roots': [catalog.roots['global.bytes']]})
        old, new = _snapshot(), _snapshot(base=0x200000)
        decoded, original = [], NativeValues.__getitem__
        def count_decode(values, key):
            """记录真实解码器调用，仅统计本目录内字段。"""
            if key in values.catalog.entries:
                decoded.append(key)
            return original(values, key)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            base = self._write_trace(root/'base.sqlite3', catalog, [old])
            cand = self._write_trace(root/'candidate.sqlite3', catalog, [new], [1])
            with patch.object(NativeValues, '__getitem__', count_decode):
                summary = compare_traces(base, cand, root/'result')
        self.assertEqual(set(summary['variables']), {'dense.value'})
        self.assertEqual(decoded, [])

    def test_nonreflexive_constant_is_compared_even_with_identical_snapshots(self):
        """NaN常量在全解码中会报告差异，快照相同或重定位时均不得静默省略。"""
        original = _catalog()
        data = deepcopy(original.data)
        data['roots'] = [data['roots'][-1]]
        data['roots'][0]['constant'] = float('nan')
        catalog = NativeCatalog(data)
        self.assertIn('global.constant', NativeComparisonPlan(catalog, catalog.entries).fallback)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            base = self._write_trace(root/'base.sqlite3', catalog, [_snapshot(), _snapshot()])
            cand = self._write_trace(root/'candidate.sqlite3', catalog, [_snapshot(), _snapshot(base=0x200000)])
            summary = compare_traces(base, cand, root/'result')
        self.assertEqual(summary['different_cell_count'], 2)
        self.assertTrue(math.isnan(summary['variables']['global.constant']['baseline_first']))

    def test_different_catalogs_compare_status_instead_of_using_fast_plan(self):
        """目录不同必须逐字段比较，即使快照相同也不可跳过错误语义变化。"""
        before = _catalog(); data = deepcopy(before.data)
        missing = next(root for root in data['roots'] if root['key'] == 'global.missing')
        missing['note'] = '位置尚未确认'
        after = NativeCatalog(data)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            base = self._write_trace(root/'base.sqlite3', before, [_snapshot()])
            cand = self._write_trace(root/'candidate.sqlite3', after, [_snapshot()])
            with patch('diagnostic_diff.NativeComparisonPlan', side_effect=AssertionError('目录不同时不能使用快路')):
                summary = compare_traces(base, cand, root/'result')
        self.assertEqual(set(summary['variables']), {'global.missing'})
        self.assertEqual(summary['variables']['global.missing']['candidate_first_status'], '位置尚未确认')


if __name__ == '__main__':
    unittest.main()
