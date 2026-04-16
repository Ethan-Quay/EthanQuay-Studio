"""Zone 平面编辑器。输入表格行和毫米坐标，输出一次手势的行变更，不接触标定文件。

复用 ZoneEditor 的定长和对称规则。AI协作草稿，责任工程师待确认。
"""
from __future__ import annotations

import math
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget


class ZoneCanvas(QWidget):
    """保持 X 向右和 Y 向上，拖动过程固定变换，释放时通知宿主一次。"""

    edited = Signal(object)  # 行号是整数，Qt 的 QVariantMap 会强制转换为字符串键。
    selected = Signal(int)
    coordinates = Signal(str)

    def __init__(self, public_parent=None):
        """在 GUI 线程初始化空画布，未载入时不提供坐标或写入。"""
        super().__init__(public_parent)
        self.setMinimumSize(245, 190)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._public_lines = {}
        self._public_probes = []
        self._public_body = None
        self._public_drag = self._public_pan = self._public_bounds = None
        self._public_selected = -1
        self._public_zoom = 1.0
        self._public_offset = QPointF()
        self.fixed_length = True
        self.symmetric = False

    def set_geometry(self, public_lines, public_probes, public_body):
        """接收行号到区域与四坐标的映射、探头及轮廓，单位 mm。新输入使旧手势失效。"""
        self._public_lines = public_lines.copy()
        self._public_probes, self._public_body = public_probes, public_body
        self._public_drag = None
        if self._public_bounds is None:
            self.fit()
        self.update()

    def select_row(self, public_row):
        """同步表格行选择，负数取消高亮，不更改几何。"""
        self._public_selected = public_row
        self.update()

    def fit(self):
        """按当前有效点和车身范围重设视图。空输入不沿用上次车型坐标。"""
        public_points = list(self._public_probes)
        for _, public_coords in self._public_lines.values():
            public_points.extend((public_coords[:2], public_coords[2:]))
        if self._public_body:
            public_front, public_rear, public_half = self._public_body
            public_points.extend(((public_front, public_half), (public_rear, -public_half)))
        self._public_bounds = None
        if public_points:
            public_x, public_y = zip(*public_points)
            self._public_bounds = (min(public_x) - 700, max(public_x) + 700, min(public_y) - 700, max(public_y) + 700)
        self._public_offset = QPointF()
        self._public_zoom = 1.0
        self.update()

    def _public_mapping(self):
        """复用 Tk 毫米与逻辑像素间的双向等比例映射，缩放以视图中心为原点。"""
        from zone_editor import _build_mapper_with_inverse
        public_width, public_height = self.width() * self._public_zoom, self.height() * self._public_zoom
        return _build_mapper_with_inverse(*self._public_bounds,
            (self.width() - public_width) / 2 + self._public_offset.x(),
            (self.height() - public_height) / 2 + self._public_offset.y(), public_width, public_height)[:2]

    def paintEvent(self, public_event):
        """按当前主题绘制车身、探头、中心线和手柄，绘制不改变输入坐标。"""
        public_painter = QPainter(self)
        public_painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        public_palette = self.palette()
        public_painter.fillRect(self.rect(), public_palette.base())
        public_painter.setPen(public_palette.text().color())
        if not self._public_bounds:
            public_painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, '导入车型后可编辑区域')
            return
        public_map, _ = self._public_mapping()
        public_center = public_map(0, 0)[1]
        public_painter.setPen(QPen(public_palette.mid().color(), 1, Qt.PenStyle.DashLine))
        public_painter.drawLine(QPointF(0, public_center), QPointF(self.width(), public_center))
        if self._public_body:
            public_front, public_rear, public_half = self._public_body
            public_box = QRectF(QPointF(*public_map(public_rear, public_half)), QPointF(*public_map(public_front, -public_half)))
            public_painter.setPen(QPen(public_palette.mid().color(), 1.5))
            public_painter.drawRoundedRect(public_box, 12, 12)
            public_painter.setPen(public_palette.text().color())
            public_painter.drawText(public_box, Qt.AlignmentFlag.AlignCenter, '车头 →')
        public_painter.setBrush(public_palette.text())
        for public_point in self._public_probes:
            public_painter.drawEllipse(QPointF(*public_map(*public_point)), 3, 3)
        for public_row, (public_group, public_coords) in self._public_lines.items():
            public_color = QColor('#168975' if public_group == 'FRONT' else '#5287df')
            public_active = self._public_selected == public_row
            public_painter.setPen(QPen(public_color, 4 if public_active else 2))
            public_a = QPointF(*public_map(*public_coords[:2]))
            public_b = QPointF(*public_map(*public_coords[2:]))
            public_painter.drawLine(public_a, public_b)
            public_painter.setBrush(public_color if public_active else public_palette.base())
            for public_point in (public_a, public_b):
                public_painter.drawEllipse(public_point, 4, 4)

    def _public_hit(self, public_pos):
        """按逻辑像素命中端点或线身，优先端点，再取最近距离。空白返回空值。"""
        public_map, _ = self._public_mapping()
        public_hits = []
        for public_row, (_, public_xy) in self._public_lines.items():
            public_a, public_b = QPointF(*public_map(*public_xy[:2])), QPointF(*public_map(*public_xy[2:]))
            public_v = public_b - public_a
            public_d = QPointF.dotProduct(public_v, public_v)
            public_t = min(1, max(0, QPointF.dotProduct(public_pos - public_a, public_v) / public_d)) if public_d else 0
            for public_idx, public_pt in enumerate((public_a, public_b, public_a + public_v * public_t)):
                public_delta = public_pt - public_pos
                public_distance = math.hypot(public_delta.x(), public_delta.y())
                if public_distance <= (9 if public_idx < 2 else 6):
                    public_hits.append((public_idx == 2, public_distance, public_row, public_idx))
        return min(public_hits)[2:] if public_hits else None

    def mousePressEvent(self, public_event):
        """左键记录原始坐标和选择行，中键或空白平移。点击本身不算编辑。"""
        if not self._public_bounds:
            return
        public_pos = public_event.position()
        public_hit = self._public_hit(public_pos)
        if public_event.button() == Qt.MouseButton.LeftButton and public_hit:
            public_row, public_part = public_hit
            self.selected.emit(public_row)
            self._public_drag = (public_row, public_part, public_pos, self._public_lines.copy(), self._public_mapping()[1])
        elif public_event.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton):
            self._public_pan = public_pos - self._public_offset

    def mouseMoveEvent(self, public_event):
        """手势中以起始快照求坐标，线身平移，定长端点绕对端旋转，镜像只改同组配对行。"""
        if not self._public_bounds:
            return
        public_pos = public_event.position()
        public_x, public_y = self._public_mapping()[1](public_pos.x(), public_pos.y())
        self.coordinates.emit(f'X {public_x:.1f}   Y {public_y:.1f} mm')
        if self._public_pan is not None:
            self._public_offset = public_pos - self._public_pan
            self.update()
        elif self._public_drag is not None:
            from zone_editor import ZoneEditor
            public_row, public_part, public_start, public_original, public_inverse = self._public_drag
            self._public_lines = public_original.copy()
            self.update()
            if (public_pos - public_start).manhattanLength() < 2:
                return
            public_group, public_values = public_original[public_row]
            public_values = list(public_values)
            public_x, public_y = public_inverse(public_pos.x(), public_pos.y())
            if public_part == 2:
                public_sx, public_sy = public_inverse(public_start.x(), public_start.y())
                public_values = [public_v + public_delta for public_v, public_delta in zip(public_values, (public_x-public_sx, public_y-public_sy)*2)]
            else:
                public_anchor = 2 - public_part * 2
                public_point = (public_x, public_y)
                if self.fixed_length:
                    public_point = ZoneEditor._fixed_length_point(public_x, public_y, *public_values[public_anchor:public_anchor+2])
                if public_point is None:
                    return
                public_values[public_part*2:public_part*2+2] = public_point
            self._public_lines[public_row] = (public_group, tuple(public_values))
            if self.symmetric:
                public_rows = [public_i for public_i, (public_name, _) in public_original.items() if public_name == public_group]
                public_index = public_rows.index(public_row)
                public_pair = len(public_rows) - 1 - public_index
                if public_pair != public_index:
                    public_a, public_b, public_c, public_d = public_values
                    self._public_lines[public_rows[public_pair]] = (public_group, (public_a, -public_b, public_c, -public_d))
        else:
            self.setCursor(Qt.CursorShape.OpenHandCursor if self._public_hit(public_pos) else Qt.CursorShape.CrossCursor)

    def mouseReleaseEvent(self, public_event):
        """释放时一次性提交变更，单击或回到原点不产生撤销记录。"""
        if self._public_drag is not None:
            self.mouseMoveEvent(public_event)
            public_original = self._public_drag[3]
            self._public_drag = None
            if self._public_lines != public_original:
                self.edited.emit(self._public_lines.copy())
        self._public_pan = None

    def wheelEvent(self, public_event):
        """以光标为中心缩放，限制视图倍率，拖动期间不改变手势变换。"""
        if not self._public_bounds or self._public_drag or not public_event.angleDelta().y():
            return
        public_zoom = min(20.0, max(0.2, self._public_zoom * (1.2 if public_event.angleDelta().y() > 0 else 1/1.2)))
        public_v = public_event.position() - QPointF(self.width()/2, self.height()/2)
        self._public_offset = public_v - (public_v - self._public_offset) * (public_zoom / self._public_zoom)
        self._public_zoom = public_zoom
        self.update()
