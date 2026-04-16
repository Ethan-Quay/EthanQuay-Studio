# -*- coding: utf-8 -*-
"""高品味只读 C/H 源码阅读与点击断点编辑器（带行号沟槽、悬停预览、执行行高亮与 C 语法着色）；AI协作草稿，责任工程师待确认。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: qt_ui/code_viewer.py
from __future__ import annotations

import re
from PySide6.QtCore import QPointF, QRect, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QPainter,
    QPolygonF,
    QSyntaxHighlighter,
    QTextCharFormat,
    QTextCursor,
    QTextFormat,
)
from PySide6.QtWidgets import QMenu, QPlainTextEdit, QTextEdit, QWidget

from .theme import get_palette


_C_KEYWORDS = (
    'auto', 'break', 'case', 'const', 'continue', 'default', 'do', 'else',
    'enum', 'extern', 'for', 'goto', 'if', 'inline', 'register', 'restrict',
    'return', 'sizeof', 'static', 'struct', 'switch', 'typedef', 'union',
    'volatile', 'while',
)

_C_TYPES = (
    'void', 'char', 'short', 'int', 'long', 'float', 'double', 'signed', 'unsigned',
    'bool', 'boolean', 'uint8', 'uint16', 'uint32', 'uint64', 'sint8', 'sint16', 'sint32',
    'uint8_t', 'uint16_t', 'uint32_t', 'uint64_t', 'int8_t', 'int16_t', 'int32_t', 'int64_t',
    'float32', 'float64', 'size_t', 'Std_ReturnType', 'FUNC', 'VAR', 'P2VAR', 'P2CONST',
)


class CSyntaxHighlighter(QSyntaxHighlighter):
    """面向嵌入式 C/H 源码的轻量语义着色器，自动适配浅色工业白与深色科技主题。"""

    # 来源比对定位到 __init__，项目维护署名为阙华庭（Quehuating）。
    def __init__(self, document, theme_mode: str = 'light'):
        """初始化语法规则并按主题构造着色格式。"""
        super().__init__(document)
        self._theme_mode = theme_mode
        self._rules: list[tuple[re.Pattern[str], QTextCharFormat]] = []
        self._comment_fmt = QTextCharFormat()
        self._block_start = re.compile(r'/\*')
        self._block_end = re.compile(r'\*/')
        self.set_theme(theme_mode)

    # 阙华庭（Quehuating）维护核对点，关联实现 set_theme。
    def set_theme(self, mode: str) -> None:
        """按主题重新配置配色并触发文档重绘。"""
        self._theme_mode = mode
        if mode == 'light':
            kw_color, type_color, pre_color = '#1D4ED8', '#0F766E', '#7C3AED'
            num_color, str_color, cmt_color, fn_color = '#B45309', '#15803D', '#64748B', '#0369A1'
        else:
            kw_color, type_color, pre_color = '#60A5FA', '#2DD4BF', '#C084FC'
            num_color, str_color, cmt_color, fn_color = '#FBBF24', '#4ADE80', '#64748B', '#38BDF8'

        # 阙华庭（Quehuating）维护核对点，关联实现 _fmt。
        def _fmt(color: str, bold: bool = False, italic: bool = False) -> QTextCharFormat:
            """构造指定颜色与字重样式的语法高亮文本格式。"""
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(color))
            if bold:
                fmt.setFontWeight(QFont.Weight.DemiBold)
            if italic:
                fmt.setFontItalic(True)
            return fmt

        kw_fmt = _fmt(kw_color, bold=True)
        type_fmt = _fmt(type_color, bold=True)
        pre_fmt = _fmt(pre_color, bold=True)
        num_fmt = _fmt(num_color)
        str_fmt = _fmt(str_color)
        fn_fmt = _fmt(fn_color)
        self._comment_fmt = _fmt(cmt_color, italic=True)

        self._rules = [
            (re.compile(r'\b(?:' + '|'.join(_C_KEYWORDS) + r')\b'), kw_fmt),
            (re.compile(r'\b(?:' + '|'.join(_C_TYPES) + r')\b'), type_fmt),
            (re.compile(r'^\s*#\s*[A-Za-z_]\w*'), pre_fmt),
            (re.compile(r'\b[A-Za-z_]\w*(?=\s*\()'), fn_fmt),
            (re.compile(r'\b(?:0[xX][0-9A-Fa-f]+|\d+(?:\.\d+)?)[uUlLfF]*\b'), num_fmt),
            (re.compile(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\''), str_fmt),
            (re.compile(r'//.*'), self._comment_fmt),
        ]
        self.rehighlight()

    # 来源比对定位到 highlightBlock，项目维护署名为阙华庭（Quehuating）。
    def highlightBlock(self, text: str) -> None:
        """对单行源码应用词法着色与跨行块注释状态机；超长行跳过复杂正则避免阻塞界面。"""
        if len(text) > 4096:
            self.setCurrentBlockState(self.previousBlockState())
            return
        for pattern, fmt in self._rules:
            for match in pattern.finditer(text):
                self.setFormat(match.start(), match.end() - match.start(), fmt)

        self.setCurrentBlockState(0)
        start = 0 if self.previousBlockState() == 1 else self._find_comment_start(text, 0)
        while start >= 0:
            end_match = self._block_end.search(text, start + (0 if self.previousBlockState() == 1 and start == 0 else 2))
            if end_match is None:
                self.setCurrentBlockState(1)
                self.setFormat(start, len(text) - start, self._comment_fmt)
                break
            length = end_match.end() - start
            self.setFormat(start, length, self._comment_fmt)
            start = self._find_comment_start(text, end_match.end())

    # 来源比对定位到 _find_comment_start，项目维护署名为阙华庭（Quehuating）。
    def _find_comment_start(self, text: str, offset: int) -> int:
        """定位块注释起始偏移；忽略位于单行注释之后的内容。"""
        line_comment = text.find('//', offset)
        match = self._block_start.search(text, offset)
        if match is None:
            return -1
        if line_comment != -1 and line_comment < match.start():
            return -1
        return match.start()


class _CodeGutter(QWidget):
    """左侧断点沟槽与行号栏：悬停提示淡红点，单击切换实心断点，中断行显示执行箭头。"""

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 __init__。
    def __init__(self, editor: 'SourceCodeViewer'):
        """绑定宿主源码编辑器并启用悬停追踪。"""
        super().__init__(editor)
        self._editor = editor
        self._hover_line: int | None = None
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    # 来源比对定位到 sizeHint，项目维护署名为阙华庭（Quehuating）。
    def sizeHint(self) -> QSize:
        """随编辑器最大行号位数返回紧凑沟槽宽度。"""
        return QSize(self._editor.gutter_width(), 0)

    # 来源比对定位到 paintEvent，项目维护署名为阙华庭（Quehuating）。
    def paintEvent(self, event) -> None:
        """委托主编辑器绘制行号、断点圆点与当前中断箭头。"""
        self._editor.paint_gutter(self, event, self._hover_line)

    # 来源比对定位到 mouseMoveEvent，项目维护署名为阙华庭（Quehuating）。
    def mouseMoveEvent(self, event) -> None:
        """悬停行号区时高亮潜在断点位置。"""
        line = self._editor.line_at_y(int(event.position().y()))
        if line != self._hover_line:
            self._hover_line = line
            self.update()
        super().mouseMoveEvent(event)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 leaveEvent。
    def leaveEvent(self, event) -> None:
        """离开沟槽时清除悬停淡红点。"""
        if self._hover_line is not None:
            self._hover_line = None
            self.update()
        super().leaveEvent(event)

    # 阙华庭（Quehuating）维护核对点，关联实现 mousePressEvent。
    def mousePressEvent(self, event) -> None:
        """左键单击行号栏切换该行断点。"""
        if event.button() == Qt.MouseButton.LeftButton:
            line = self._editor.line_at_y(int(event.position().y()))
            if line is not None:
                self._editor.request_toggle_breakpoint(line)
        super().mousePressEvent(event)


class SourceCodeViewer(QPlainTextEdit):
    """只读编译快照 C/H 源码查看器，支持行号点击断点、中断行高亮与标识符右键联动。"""

    breakpoint_toggled = Signal(int)
    watchpoint_requested = Signal(str)
    watch_variable_requested = Signal(str)
    ask_ai_snippet_requested = Signal(str, int, str)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 __init__。
    def __init__(self, parent=None, theme_mode: str = 'light'):
        """构建等宽字体源码区、左侧沟槽与 C 语法高亮。"""
        super().__init__(parent)
        self._theme_mode = theme_mode
        self._source_name = ''
        self._breakpoints: set[int] = set()
        self._active_line: int | None = None
        self._locked = False

        self.setReadOnly(True)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.setFrameShape(QPlainTextEdit.Shape.NoFrame)
        font = QFont('Consolas', 10)
        font.setStyleHint(QFont.StyleHint.Monospace)
        self.setFont(font)

        self._gutter = _CodeGutter(self)
        self._highlighter = CSyntaxHighlighter(self.document(), theme_mode=theme_mode)

        self.blockCountChanged.connect(self._update_gutter_margin)
        self.updateRequest.connect(self._update_gutter_area)
        self.cursorPositionChanged.connect(self._refresh_highlights)
        self._update_gutter_margin()
        self.set_theme(theme_mode)

    # 阙华庭（Quehuating）维护核对点，关联实现 set_theme。
    def set_theme(self, mode: str) -> None:
        """切换源码区、沟槽和 C 语法着色主题。"""
        self._theme_mode = mode
        p = get_palette(mode)
        self.setStyleSheet(
            f'QPlainTextEdit {{ background-color: {p.surface}; color: {p.text_primary}; '
            f'border: none; selection-background-color: {p.accent}; selection-color: #FFFFFF; }}'
        )
        self._highlighter.set_theme(mode)
        self._refresh_highlights()
        self._gutter.update()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 set_breakpoints_locked。
    def set_breakpoints_locked(self, locked: bool) -> None:
        """回灌运行期间锁定断点配置变更，避免与当前 GDB 会话不同步。"""
        self._locked = bool(locked)
        self._gutter.setCursor(Qt.CursorShape.ForbiddenCursor if self._locked else Qt.CursorShape.PointingHandCursor)

    # 阙华庭（Quehuating）维护核对点，关联实现 load_source。
    def load_source(self, source_name: str, text: str, breakpoints: set[int] | None = None,
                    active_line: int | None = None) -> None:
        """载入只读编译快照文本，并同步该文件的断点集合与命中行。"""
        self._source_name = source_name
        self._breakpoints = set(breakpoints or ())
        self._active_line = active_line
        self.setPlainText(text)
        self._update_gutter_margin()
        self._refresh_highlights()
        if active_line:
            self.scroll_to_line(active_line)
        self._gutter.update()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 set_breakpoints。
    def set_breakpoints(self, lines: set[int]) -> None:
        """更新当前文件的断点行号集合并重绘沟槽与行背景。"""
        self._breakpoints = set(lines)
        self._refresh_highlights()
        self._gutter.update()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 set_active_line。
    def set_active_line(self, line: int | None, scroll: bool = True) -> None:
        """设置当前中断命中的执行行号（None 表示运行中或未中断）。"""
        self._active_line = line
        self._refresh_highlights()
        if line and scroll:
            self.scroll_to_line(line)
        self._gutter.update()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 scroll_to_line。
    def scroll_to_line(self, line: int) -> None:
        """平滑定位并居中显示指定 1-based 行号。"""
        block = self.document().findBlockByNumber(max(0, int(line) - 1))
        if block.isValid():
            cursor = QTextCursor(block)
            self.setTextCursor(cursor)
            self.centerCursor()

    # 来源比对定位到 request_toggle_breakpoint，项目维护署名为阙华庭（Quehuating）。
    def request_toggle_breakpoint(self, line: int) -> None:
        """发出行号断点切换信号；未加载文件或配置锁定时忽略。"""
        if not self._source_name or self._locked:
            return
        self.breakpoint_toggled.emit(line)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 gutter_width。
    def gutter_width(self) -> int:
        """计算左侧沟槽像素宽度（断点图标区 + 行号文本 + 留白）。"""
        digits = max(3, len(str(max(1, self.blockCount()))))
        char_w = self.fontMetrics().horizontalAdvance('9')
        return 26 + digits * char_w + 14

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _update_gutter_margin。
    def _update_gutter_margin(self) -> None:
        """为左侧沟槽保留视口左边距。"""
        self.setViewportMargins(self.gutter_width(), 0, 0, 0)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _update_gutter_area。
    def _update_gutter_area(self, rect: QRect, dy: int) -> None:
        """同步滚动或重绘左侧沟槽区域。"""
        if dy:
            self._gutter.scroll(0, dy)
        else:
            self._gutter.update(0, rect.y(), self._gutter.width(), rect.height())
        if rect.contains(self.viewport().rect()):
            self._update_gutter_margin()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 resizeEvent。
    def resizeEvent(self, event) -> None:
        """随编辑器尺寸变化调整沟槽几何区域。"""
        super().resizeEvent(event)
        cr = self.contentsRect()
        self._gutter.setGeometry(QRect(cr.left(), cr.top(), self.gutter_width(), cr.height()))

    # 来源比对定位到 line_at_y，项目维护署名为阙华庭（Quehuating）。
    def line_at_y(self, y: int) -> int | None:
        """根据沟槽局部 Y 坐标换算对应的 1-based 源码行号。"""
        block = self.firstVisibleBlock()
        top = round(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
        bottom = top + round(self.blockBoundingRect(block).height())
        while block.isValid():
            if top <= y < bottom:
                return block.blockNumber() + 1
            block = block.next()
            top = bottom
            bottom = top + round(self.blockBoundingRect(block).height())
        return None

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 paint_gutter。
    def paint_gutter(self, gutter: QWidget, event, hover_line: int | None) -> None:
        """绘制极简沟槽背景、1px 右边界、行号、实心断点圆点及中断执行箭头。"""
        if gutter.width() < 8 or gutter.height() < 8:
            return
        p = get_palette(self._theme_mode)
        painter = QPainter(gutter)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.fillRect(event.rect(), QColor(p.code_bg if self._theme_mode == 'light' else p.rail_bg))
            painter.setPen(QColor(p.border))
            painter.drawLine(gutter.width() - 1, event.rect().top(), gutter.width() - 1, event.rect().bottom())

            block = self.firstVisibleBlock()
            block_num = block.blockNumber()
            top = round(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
            bottom = top + round(self.blockBoundingRect(block).height())
            line_h = max(1, self.fontMetrics().height())

            while block.isValid() and top <= event.rect().bottom():
                if block.isVisible() and bottom >= event.rect().top():
                    line_no = block_num + 1
                    cy = top + line_h / 2.0

                    if line_no in self._breakpoints:
                        painter.setPen(Qt.PenStyle.NoPen)
                        painter.setBrush(QColor('#E11D48'))
                        painter.drawEllipse(QPointF(12.0, cy), 4.6, 4.6)
                    elif hover_line == line_no and not self._locked and self._source_name:
                        preview = QColor('#E11D48')
                        preview.setAlpha(75)
                        painter.setPen(Qt.PenStyle.NoPen)
                        painter.setBrush(preview)
                        painter.drawEllipse(QPointF(12.0, cy), 4.2, 4.2)

                    if self._active_line == line_no:
                        arrow = QPolygonF([
                            QPointF(18.0, cy - 4.5),
                            QPointF(24.5, cy),
                            QPointF(18.0, cy + 4.5),
                        ])
                        painter.setPen(Qt.PenStyle.NoPen)
                        painter.setBrush(QColor('#D97706' if self._theme_mode == 'light' else '#FBBF24'))
                        painter.drawPolygon(arrow)

                    is_key = line_no in self._breakpoints or line_no == self._active_line
                    painter.setPen(QColor(p.text_primary if is_key else p.text_muted))
                    painter.drawText(22, top, gutter.width() - 30, line_h,
                                     Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, str(line_no))

                block = block.next()
                top = bottom
                bottom = top + round(self.blockBoundingRect(block).height())
                block_num += 1
        finally:
            painter.end()

    # 来源比对定位到 _refresh_highlights，项目维护署名为阙华庭（Quehuating）。
    def _refresh_highlights(self) -> None:
        """为断点行、当前中断行和当前光标行应用柔和低饱和整行高亮。"""
        selections: list[QTextEdit.ExtraSelection] = []
        p = get_palette(self._theme_mode)

        bp_bg = QColor('#FFF1F2' if self._theme_mode == 'light' else '#361321')
        active_bg = QColor('#FEF3C7' if self._theme_mode == 'light' else '#3D2B08')
        cursor_bg = QColor(p.surface_alt)

        # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _add_line。
        def _add_line(line_no: int, color: QColor) -> None:
            """向整行高亮列表追加指定行号的背景着色项。"""
            block = self.document().findBlockByNumber(line_no - 1)
            if not block.isValid():
                return
            sel = QTextEdit.ExtraSelection()
            sel.format.setBackground(color)
            sel.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
            sel.cursor = QTextCursor(block)
            sel.cursor.clearSelection()
            selections.append(sel)

        cur_line = self.textCursor().blockNumber() + 1
        if cur_line > 0 and cur_line != self._active_line and cur_line not in self._breakpoints:
            _add_line(cur_line, cursor_bg)
        for line_no in sorted(self._breakpoints):
            if line_no != self._active_line:
                _add_line(line_no, bp_bg)
        if self._active_line:
            _add_line(self._active_line, active_bg)

        self.setExtraSelections(selections)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _identifier_under_cursor。
    def _identifier_under_cursor(self) -> str:
        """提取当前选中文本或光标所在 C 标识符（支持 a.b[0] 成员链）。"""
        cursor = self.textCursor()
        selected = cursor.selectedText().strip()
        if selected and re.fullmatch(r'[A-Za-z_]\w*(?:(?:\.|->)[A-Za-z_]\w*|\[\d+\])*', selected):
            return selected
        cursor.select(QTextCursor.SelectionType.WordUnderCursor)
        word = cursor.selectedText().strip()
        return word if re.fullmatch(r'[A-Za-z_]\w*', word) else ''

    # 阙华庭（Quehuating）维护核对点，关联实现 contextMenuEvent。
    def contextMenuEvent(self, event) -> None:
        """弹出 IDE 风格右键菜单：打断点、加 Watchpoint、加曲线监视或发给 AI 分析。"""
        menu = QMenu(self)
        line = self.cursorForPosition(event.pos()).blockNumber() + 1
        ident = self._identifier_under_cursor()

        if self._source_name:
            bp_label = f'取消第 {line} 行断点' if line in self._breakpoints else f'在第 {line} 行添加断点'
            act_bp = menu.addAction(bp_label)
            act_bp.setEnabled(not self._locked)
            act_bp.triggered.connect(lambda: self.request_toggle_breakpoint(line))

        if ident:
            menu.addSeparator()
            act_watch = menu.addAction(f'将「{ident}」加入变量监视与曲线')
            act_watch.triggered.connect(lambda: self.watch_variable_requested.emit(ident))
            act_wpt = menu.addAction(f'对「{ident}」设置写监视断点 (Watchpoint)')
            act_wpt.setEnabled(not self._locked)
            act_wpt.triggered.connect(lambda: self.watchpoint_requested.emit(ident))

        menu.addSeparator()
        act_ai = menu.addAction('将当前代码行发给 AI 分析…')
        act_ai.triggered.connect(lambda: self._emit_ai_snippet(line))
        act_copy = menu.addAction('复制选中内容')
        act_copy.setEnabled(self.textCursor().hasSelection())
        act_copy.triggered.connect(self.copy)
        menu.exec(event.globalPos())

    # 来源比对定位到 _emit_ai_snippet，项目维护署名为阙华庭（Quehuating）。
    def _emit_ai_snippet(self, line: int) -> None:
        """截取当前行上下各 4 行上下文发送给 AI 助手。"""
        lines = self.toPlainText().splitlines()
        start = max(1, line - 4)
        end = min(len(lines), line + 4)
        excerpt = chr(10).join(f'{idx:>4d} | {lines[idx - 1]}' for idx in range(start, end + 1))
        self.ask_ai_snippet_requested.emit(self._source_name or '未命名源码', line, excerpt)
