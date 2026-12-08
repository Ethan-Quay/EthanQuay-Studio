"""USS 日志协议解析和 Studio 全探头矩阵回归。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_uss_log_parser.py

from pathlib import Path
import sys
import tkinter as tk
from tkinter import ttk
import unittest


APPLICATION = Path(__file__).resolve().parents[1]
for folder in ('analysis', 'tools_pages', 'core'):
    sys.path.insert(0, str(APPLICATION / folder))

from uss_log_parser import (
    SENSOR_HEADERS,
    audit_print_cadence,
    decode_log_bytes,
    parse_log_line,
    parse_log_text,
    record_csv_text,
)
from uss_log_parser_page import USSLogParserPage


def make_frame(timestamp, values=None, p_value=3, a_value='000', status='0933', extra='0 008'):
    """构造兼容旧下划线帧的 USS 测试行。"""
    values = values or [511] * 16 + [100, 120]
    distance_text = ''.join(f'{value:03d}' for value in values)
    prefix = f'[{timestamp}] [info][pdc]:' if timestamp else '[info][pdc]:'
    return f'{prefix}[LH_USS]:D:{status} {distance_text} P:{p_value:03d} A:{a_value} {extra}'


def make_current_frame(timestamp, values=None, pdc=6, interference='005', wave=2, pdc_rlm=7, status='0933'):
    """构造自查工具定义的短横线帧，字段布局与HTML解析规则一致。"""
    values = values or [511] * 16 + [120, 130]
    distance_text = ''.join(f'{value:03d}' for value in values)
    prefix = f'[{timestamp}] [info][pdc]:' if timestamp else '[info][pdc]:'
    return f'{prefix}[LH-USS]:D:{status} {distance_text} P:{pdc} A:{interference} {wave} {pdc_rlm:03d}'


class USSParserTests(unittest.TestCase):
    """核对附件协议字段、无效数据和周期检查语义。"""

    def test_decodes_all_sensor_and_status_fields(self):
        """核对 D/P/A 字段、18 路距离、干扰位和协议枚举。"""
        values = list(range(18))
        values[16] = 120
        values[17] = 130
        line = make_frame('2026-12-02 15:20:00', values, p_value=99, a_value='0FC0')
        record = parse_log_line(line, 4)

        self.assertTrue(record.valid)
        self.assertEqual(record.line_number, 4)
        self.assertEqual(record.sns_task_status, 9)
        self.assertEqual(record.dsi_status, (3, 3))
        self.assertEqual(record.distances, tuple(values))
        self.assertEqual((record.pdc_code, record.fault_code, record.cover_code), (3, 2, 1))
        self.assertEqual(record.interference, tuple(SENSOR_HEADERS[6:12]))
        self.assertEqual(record.wave_mode, 0)
        self.assertEqual(record.extra, '0 008')
        self.assertEqual(record.issues, ())

    def test_parses_current_html_tool_frame_layout(self):
        """核对HTML自查工具的新帧标记、P/A字段、压缩回波和RLM距离。"""
        values = list(range(18))
        values[16] = 120
        values[17] = 130
        record = parse_log_line(
            make_current_frame('2026-12-02 15:20:00', values, pdc=9, interference='805',
                               wave=2, pdc_rlm=7),
            8,
        )

        self.assertTrue(record.valid)
        self.assertEqual(record.line_number, 8)
        self.assertEqual((record.sns_task_status, record.dsi_status), (9, (3, 3)))
        self.assertEqual(record.distance_raw, tuple(values))
        self.assertEqual(record.distances, tuple(values[:16]) + (120 * 255, 130 * 255))
        self.assertEqual((record.p_value, record.pdc_code), (9, 9))
        self.assertIsNone(record.fault_code)
        self.assertIsNone(record.cover_code)
        self.assertEqual(record.interference, ('FLS', 'FLM', 'RLS'))
        self.assertEqual((record.wave_mode, record.pdc_rlm_distance), (2, 7))
        self.assertTrue(record.is_trigger)
        self.assertEqual(record.issues, ())
        csv_text = record_csv_text((record,))
        self.assertIn('PDC算法RLM主发距离', csv_text)
        self.assertIn(',7,', csv_text)

    def test_current_frame_out_of_range_fields_are_reported(self):
        """核对新格式保留越界记录并分别报告距离、PDC、发波和RLM距离。"""
        values = [100] * 18
        values[0] = 512
        values[16] = 256
        record = parse_log_line(make_current_frame('', values, pdc=10, wave=4, pdc_rlm=512), 3)
        self.assertTrue(record.valid)
        self.assertEqual(len(record.issues), 5)
        self.assertTrue(any('FLS主发=512' in issue for issue in record.issues))
        self.assertTrue(any('FLM回波高度=256' in issue for issue in record.issues))
        self.assertTrue(any('PDC 状态 10' in issue for issue in record.issues))
        self.assertTrue(any('发波模式 4' in issue for issue in record.issues))
        self.assertTrue(any('距离=512' in issue for issue in record.issues))

    def test_malformed_and_out_of_range_frames_are_preserved(self):
        """核对畸形帧保留以及距离、P、A 的范围告警。"""
        malformed = parse_log_line('[LH_USS] bad frame', 2)
        self.assertFalse(malformed.valid)
        self.assertEqual(malformed.issues, ('帧结构不符合协议',))

        values = [100] * 18
        values[0] = 512
        values[16] = 256
        record = parse_log_line(
            make_frame('2026-12-02 15:20:00', values, p_value=256, a_value='10000'), 3
        )
        self.assertTrue(record.valid)
        self.assertEqual(len(record.issues), 4)
        self.assertTrue(any('FLS主发=512' in issue for issue in record.issues))
        self.assertTrue(any('FLM回波高度=256' in issue for issue in record.issues))
        self.assertTrue(any('P 字段 256' in issue for issue in record.issues))
        self.assertTrue(any('A 字段 10000' in issue for issue in record.issues))

    def test_parse_text_keeps_malformed_frames_and_counts_lines(self):
        """核对物理行号、USS 帧数量和畸形帧保留。"""
        text = 'header\r\n' + make_frame('2026-12-02 15:20:00') + '\r\n[LH_USS] invalid\r\n'
        parsed = parse_log_text(text, 'fixture.log')
        self.assertEqual(parsed.source_name, 'fixture.log')
        self.assertEqual(parsed.line_count, 3)
        self.assertEqual([record.line_number for record in parsed.records], [2, 3])
        self.assertFalse(parsed.records[1].valid)

    def test_cadence_audit_uses_only_adjacent_trigger_frames(self):
        """核对非触发帧会截断周期间隔序列。"""
        lines = [
            make_frame('2026-12-02 15:20:00', p_value=6),
            make_frame('2026-12-02 15:20:20', p_value=9),
            make_frame('2026-12-02 15:20:40', p_value=3),
            make_frame('2026-12-02 15:21:00', p_value=6),
            make_frame('2026-12-02 15:21:30', p_value=6),
        ]
        records = parse_log_text('\n'.join(lines)).records
        audit = audit_print_cadence(records)
        self.assertEqual(audit.status, 'warning')
        self.assertEqual((audit.trigger_count, audit.checked_count), (4, 2))
        self.assertEqual(len(audit.mismatches), 1)
        self.assertIn('30 秒', audit.mismatches[0])

    def test_cadence_without_triggers_is_not_claimed_as_passed(self):
        """核对没有 PDC 6/9 帧时周期状态保持未核验。"""
        records = parse_log_text(make_frame('2026-12-02 15:20:00', p_value=3)).records
        audit = audit_print_cadence(records)
        self.assertEqual(audit.status, 'info')
        self.assertEqual(audit.checked_count, 0)
        self.assertIn('未检测到', audit.message)

    def test_encoding_supports_bom_utf16_utf8_and_gb18030(self):
        """核对常见 UTF-8、GB18030 与带 BOM UTF-16 日志编码。"""
        text, encoding = decode_log_bytes('中文'.encode('utf-8'))
        self.assertEqual(text, '中文')
        self.assertEqual(encoding, 'utf-8-sig')
        text, encoding = decode_log_bytes('中文'.encode('gb18030'))
        self.assertEqual(text, '中文')
        self.assertEqual(encoding, 'gb18030')
        text, encoding = decode_log_bytes('中文'.encode('utf-16'))
        self.assertEqual(text, '中文')
        self.assertEqual(encoding, 'UTF-16')

    def test_csv_contains_all_sensor_columns_and_original_frame(self):
        """核对 CSV 导出保留首末探头、BOM 与原始日志行。"""
        record = parse_log_line(make_frame('2026-12-02 15:20:00'), 1)
        csv_text = record_csv_text((record,))
        self.assertTrue(csv_text.startswith('\ufeff'))
        self.assertIn('FLS主发', csv_text)
        self.assertIn('RLM回波高度', csv_text)
        self.assertIn(record.raw, csv_text)


class USSParserPageTests(unittest.TestCase):
    """验证主页面同时构造 18 路矩阵和全记录表格。"""

    def test_page_shows_all_sensors_without_sensor_selector(self):
        """核对页面固定呈现 18 路矩阵并默认定位最新有效记录。"""
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        page = USSLogParserPage(root)
        page.pack(fill='both', expand=True)
        page.load_text('\n'.join((
            make_frame('2026-12-02 15:20:00', p_value=3),
            make_current_frame('2026-12-02 15:20:20', pdc=6),
        )))
        root.update_idletasks()

        self.assertEqual(len(page.sensor_value_labels), 18)
        self.assertEqual(len([name for name in page.columns if name in SENSOR_HEADERS]), 18)
        self.assertEqual(len(page.tree.get_children()), 2)
        self.assertEqual(page.sensor_value_labels['FLS'].get(), '511')
        self.assertEqual(page.tree.heading('pdc_rlm', 'text'), 'PDC RLM距离')
        record_values = page.tree.item('2', 'values')
        self.assertEqual(record_values[page.columns.index('pdc_rlm')], '7')
        self.assertFalse(hasattr(page, 'sensor_selector'))
        page.tree.selection_set('2')
        page._select_record()
        self.assertEqual(page.snapshot_state.get(), '日志第 2 行  ·  2026-12-02 15:20:20')


    def test_engineering_entry_mounts_uss_page_at_navigation_index_12(self):
        """核对 USS 页面经工程工具入口装配并与第12号导航一致。"""
        from types import ModuleType, SimpleNamespace
        from unittest.mock import patch
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        outer = ttk.Frame(root)
        outer.pack(fill="both", expand=True)
        nav_list = ttk.Frame(outer)
        nav_list.pack(side="left")
        nav_canvas = tk.Canvas(nav_list)
        notebook = ttk.Notebook(outer)
        notebook.pack(side="left", fill="both", expand=True)
        base_pages = ("回灌任务", "运行日志", "变量/时间轴", "功能覆盖与来源", "工具链与配置", "输出文件设置", "障碍物KPI", "结果浏览")
        for name in base_pages:
            notebook.add(ttk.Frame(notebook), text=name)
        studio = SimpleNamespace(debug_notebook=notebook, studio_nav_canvas=nav_canvas, repo=tk.StringVar(root), dbc=tk.StringVar(root), files=[])

        class PlaceholderPage(ttk.Frame):
            """为不相关工程工具提供页面挂载测试替身。"""
            def __init__(self, parent, *args, **kwargs):
                """创建用于页面装配测试的空白Tk容器。"""
                super().__init__(parent)

        def add_ai_page(target):
            """模拟现有工作区入口在主页面列表首位插入页面。"""
            target.debug_notebook.insert(0, ttk.Frame(notebook), text="AI协作工作区")

        def add_capture_page(target):
            """模拟已有板载工具入口新增一个Notebook页面。"""
            target.debug_notebook.add(ttk.Frame(notebook), text="板载录制/回灌")

        modules = {}
        for name, attribute, value in (
            ("ai_workspace_page", "add_ai_workspace_page", add_ai_page),
            ("project_page", "ProjectHealth", PlaceholderPage),
            ("board_capture_page", "add_board_capture_page", add_capture_page),
            ("a2l_ui", "A2LGeneratorPage", PlaceholderPage),
        ):
            module = ModuleType(name)
            setattr(module, attribute, value)
            modules[name] = module
        with patch.dict(sys.modules, modules):
            import engineering_ui
            with patch.multiple(engineering_ui, ZoneEditor=PlaceholderPage, ProbeDistanceGui=PlaceholderPage, SDWCalculator=PlaceholderPage):
                engineering_ui.add_engineering_pages(studio)
        notebook.add(ttk.Frame(notebook), text="printf 输出")
        notebook.add(ttk.Frame(notebook), text="关于与版权")
        labels = [notebook.tab(tab, "text") for tab in notebook.tabs()]
        self.assertEqual(len(labels), 17)
        self.assertEqual(labels[12], "USS Log解析")
        self.assertIsInstance(studio.uss_log_parser_page, USSLogParserPage)
        self.assertEqual(labels[13], "生成A2L")
        self.assertEqual(labels[14], "SDW 参数计算")

if __name__ == '__main__':
    unittest.main()
