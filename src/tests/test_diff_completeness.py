"""差分完整性反例：大整数、超过一万事件、次数/顺序/详情及导出精度。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_diff_completeness.py
import json
import sqlite3
from contextlib import closing
from types import SimpleNamespace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from diagnostic_diff import compare_traces, _same, _delta
from trace_store import TraceWriter, Variable, ObservedValues


class CompletenessTests(unittest.TestCase):
    """用真实SQLite和Excel验证差分，不以摘要字段存在替代逐条数据。"""

    def make(self, root, name, value, events):
        """创建含一帧及指定事件序列的合成诊断记录。"""
        path = Path(root) / name
        with TraceWriter(path, [Variable('x', '数值', '', 'number', 'test')], {}) as writer:
            writer.append(0, 0, {'x': value})
            for note in events:
                writer.event(0, 0, 'state', variable='x', note=note)
        return path

    def test_integer_precision_and_tolerance(self):
        """uint64邻值保持差1，正容差才允许邻值相等。"""
        value = 2 ** 63
        self.assertFalse(_same(value, value + 1, 0))
        self.assertTrue(_same(value, value + 1, 1))
        self.assertEqual(_delta(value, value + 1), 1)
        self.assertFalse(_same(value + 1, float(value), 0))
        self.assertTrue(_same(value + 1, float(value), 1))
        self.assertEqual(_delta(value + 1, float(value)), -1)

    def test_more_than_ten_thousand_events_and_excel_precision(self):
        """10001条后的事件也比较，差异值和Excel原整数均未丢精度。"""
        from openpyxl import load_workbook
        with tempfile.TemporaryDirectory() as folder:
            value = 2 ** 63
            base = self.make(folder, 'base.sqlite3', value, ['same'] * 10001)
            cand = self.make(folder, 'cand.sqlite3', value + 1, ['same'] * 10000 + ['different'])
            out = Path(folder) / 'out'
            result = compare_traces(base, cand, out)
            self.assertEqual(result['different_cell_count'], 1)
            self.assertEqual(result['variables']['x']['max_abs_delta'], 1)
            self.assertEqual(result['event_difference_count'], 1)
            self.assertEqual(result['baseline_event_count'], 10001)
            wb = load_workbook(out / 'diff_summary.xlsx')
            try:
                self.assertEqual(wb['逐帧差异']['E2'].value, str(value))
                self.assertEqual(wb['逐帧差异']['F2'].value, str(value + 1))
            finally:
                wb.close()

    def test_order_duplicates_and_detail_are_compared(self):
        """事件顺序、重复次数及note变化都形成差异，明细截断不截断总数。"""
        with tempfile.TemporaryDirectory() as folder:
            base = self.make(folder, 'base.sqlite3', 1, ['A', 'B', 'B'])
            cand = self.make(folder, 'cand.sqlite3', 1, ['B', 'A'])
            result = compare_traces(base, cand, Path(folder) / 'out', max_rows=1)
            self.assertEqual(result['event_difference_count'], 3)
            self.assertEqual(result['event_rows_written'], 1)
            self.assertEqual(result['event_rows_truncated'], 2)

    def test_event_iterator_has_no_hidden_time_cutoff(self):
        """外部记录中的超范围事件也不能被全量差分静默遗漏。"""
        with tempfile.TemporaryDirectory() as folder:
            base = self.make(folder, 'base.sqlite3', 1, ['A'])
            cand = self.make(folder, 'cand.sqlite3', 1, ['B'])
            for path in (base, cand):
                with closing(sqlite3.connect(path)) as db:
                    db.execute('UPDATE events SET time_ms = ?', (0x100000000,))
                    db.commit()
            result = compare_traces(base, cand, Path(folder) / 'out')
            self.assertEqual(result['event_difference_count'], 1)
            self.assertEqual(result['baseline_event_count'], 1)

    def test_invalid_options_do_not_create_output(self):
        """非法容差/行数在创建输出前拒绝。"""
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / 'out'
            for kwargs in ({'tolerance': -1}, {'tolerance': float('nan')}, {'max_rows': 0}):
                with self.assertRaises(ValueError):
                    compare_traces('missing', 'missing', out, **kwargs)
                self.assertFalse(out.exists())

    def test_export_failure_does_not_publish_partial_results(self):
        """Excel导出失败时没有最终目录和残留临时目录。"""
        with tempfile.TemporaryDirectory() as folder:
            base = self.make(folder, 'base.sqlite3', 1, [])
            cand = self.make(folder, 'cand.sqlite3', 2, [])
            out = Path(folder) / 'out'
            with patch('diagnostic_diff._write_workbook', side_effect=OSError('synthetic failure')):
                with self.assertRaises(OSError):
                    compare_traces(base, cand, out)
            self.assertFalse(out.exists())
            self.assertEqual(list(Path(folder).glob('.public-diff-*')), [])

    def test_identical_native_snapshots_skip_only_native_values(self):
        """目录和快照相同时跳过原生解码，普通变量及不同原生快照仍需比较。"""
        class Native(dict):
            """记录原生变量实际读取次数的测试映射。"""
            def __init__(self, value, block):
                """保存值、快照字节及读取计数。"""
                super().__init__({'native.x': value})
                self.snapshot = SimpleNamespace(base=1, blocks=[(1, block)], errors={})
                self.reads = 0

            def __getitem__(self, key):
                """记录访问并返回对应测试值。"""
                self.reads += 1
                return super().__getitem__(key)

            def status(self, key):
                """原生测试值均为可读，状态信息采用空文本。"""
                return '' if key in self else 'missing'

        class Reader:
            """提供一帧和一个可控原生目录的离线读取器。"""
            def __init__(self, dense, native):
                """构造普通变量及原生快照。"""
                self.keys = ['x', 'native.x']
                self.key_indexes = {'x': 0, 'native.x': 1}
                self.dense_keys = ['x']
                entry = {'root': {'rva': 0}, 'type': 'byte', 'ops': ()}
                self.native_catalog = SimpleNamespace(
                    data={'id': 'same'},
                    entries={'native.x': entry},
                    actual=lambda key: ('byte', {'kind': 'base', 'size': 1}))
                self.values = ObservedValues({'x': dense}, native)

            def __enter__(self):
                """返回测试读取器。"""
                return self

            def __exit__(self, *args):
                """异常交由调用者处理。"""
                return False

            def metadata(self):
                """返回空测试元数据。"""
                return {}

            def iter_samples(self):
                """返回唯一的测试帧。"""
                return iter([{'seq': 0, 'time_ms': 0, 'values': self.values}])

            def iter_events(self):
                """返回空事件序列。"""
                return iter([])

        with tempfile.TemporaryDirectory() as folder:
            base, cand = Path(folder) / 'a', Path(folder) / 'b'
            base.touch(); cand.touch()
            first, second = Native(3, b'a'), Native(3, b'a')
            with patch('diagnostic_diff.TraceReader', side_effect=[Reader(1, first), Reader(2, second)]):
                result = compare_traces(base, cand, Path(folder) / 'same')
            self.assertEqual(result['different_cell_count'], 1)
            self.assertEqual(first.reads + second.reads, 0)
            first, second = Native(3, b'a'), Native(4, b'b')
            with patch('diagnostic_diff.TraceReader', side_effect=[Reader(1, first), Reader(1, second)]):
                result = compare_traces(base, cand, Path(folder) / 'changed')
            self.assertEqual(result['different_cell_count'], 1)
            self.assertGreater(first.reads + second.reads, 0)


if __name__ == '__main__':
    unittest.main()
