# -*- coding: utf-8 -*-
"""2D 俯视车辆与 12 探头超声波拓扑视图（QPainter 高清抗锯齿）；AI协作草稿，责任工程师待确认。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: qt_ui/vehicle_canvas.py
from __future__ import annotations

from dataclasses import dataclass
import math
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from .theme import get_palette


@dataclass(frozen=True)
class SensorSpec:
    """单颗超声波探头的相对布局定义（归一化车身坐标系，仅作拓扑示意）。"""

    code: str
    label: str
    zone: str
    nx: float  # 横向相对车宽（-0.5 ~ 0.5）
    ny: float  # 纵向相对车长（-0.5 车头 ~ 0.5 车尾）
    angle_deg: float  # 法线朝向（0=向上车头，90=向右，180=向下车尾，270=向左）
    fov_deg: float = 54.0
    reach: float = 1.0  # 相对包络半径倍率


# 12 路超声波标准布局：前 6（FLS/FL/FML/FMR/FR/FRS）+ 后 6（RLS/RL/RML/RMR/RR/RRS）。
SENSORS_12: tuple[SensorSpec, ...] = (
    SensorSpec('FLS', '前左侧探头', '前侧/SDW', -0.49, -0.35, 290.0, 48.0, 0.78),
    SensorSpec('FL', '前左角探头', '前左区', -0.38, -0.48, 332.0, 52.0, 0.92),
    SensorSpec('FML', '前左中探头', '前中左区', -0.14, -0.50, 355.0, 54.0, 1.00),
    SensorSpec('FMR', '前右中探头', '前中右区', 0.14, -0.50, 5.0, 54.0, 1.00),
    SensorSpec('FR', '前右角探头', '前右区', 0.38, -0.48, 28.0, 52.0, 0.92),
    SensorSpec('FRS', '前右侧探头', '前侧/SDW', 0.49, -0.35, 70.0, 48.0, 0.78),
    SensorSpec('RLS', '后左侧探头', '后侧/SDW', -0.49, 0.35, 250.0, 48.0, 0.78),
    SensorSpec('RL', '后左角探头', '后左区', -0.38, 0.48, 208.0, 52.0, 0.92),
    SensorSpec('RML', '后左中探头', '后中左区', -0.14, 0.50, 185.0, 54.0, 1.00),
    SensorSpec('RMR', '后右中探头', '后中右区', 0.14, 0.50, 175.0, 54.0, 1.00),
    SensorSpec('RR', '后右角探头', '后右区', 0.38, 0.48, 152.0, 52.0, 0.92),
    SensorSpec('RRS', '后右侧探头', '后侧/SDW', 0.49, 0.35, 110.0, 48.0, 0.78),
)


class VehicleSensorCanvas(QWidget):
    """高分屏抗锯齿 2D 车辆与 12 路超声波包络画布；未载入实车记录时仅展示拓扑结构，不伪造距离数值。"""

    sensor_clicked = Signal(str, str)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 __init__。
    def __init__(self, parent=None, theme_mode: str = 'light'):
        """初始化画布状态并启用鼠标悬停探测。"""
        super().__init__(parent)
        self._theme_mode = theme_mode
        self._vehicle_label = '多车型拓扑参考'
        self._data_source = '静态拓扑示意 · 未载入回放记录'
        self._hovered_code: str | None = None
        self._selected_code: str | None = None
        self._sensor_positions: dict[str, QPointF] = {}
        self.setMouseTracking(True)
        self.setMinimumHeight(255)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 set_theme。
    def set_theme(self, mode: str) -> None:
        """切换画布深浅主题并重绘。"""
        self._theme_mode = mode
        self.update()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 set_vehicle_context。
    def set_vehicle_context(self, vehicle_label: str, data_source: str = '') -> None:
        """更新顶部车型标注与数据来源说明，严禁将未载入记录标为实测有效值。"""
        self._vehicle_label = vehicle_label or '多车型拓扑参考'
        if data_source:
            self._data_source = data_source
        self.update()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 mouseMoveEvent。
    def mouseMoveEvent(self, event) -> None:
        """响应鼠标悬停，高亮距离最近的探头并切换手型光标。"""
        pos = event.position()
        closest = None
        best_dist = 18.0
        for code, pt in self._sensor_positions.items():
            dist = math.hypot(pos.x() - pt.x(), pos.y() - pt.y())
            if dist < best_dist:
                best_dist = dist
                closest = code
        if closest != self._hovered_code:
            self._hovered_code = closest
            self.setCursor(Qt.CursorShape.PointingHandCursor if closest else Qt.CursorShape.ArrowCursor)
            self.update()
        super().mouseMoveEvent(event)

    # 阙华庭（Quehuating）维护核对点，关联实现 mousePressEvent。
    def mousePressEvent(self, event) -> None:
        """点击探头节点时选中该通道并向工程台发射信号。"""
        if event.button() == Qt.MouseButton.LeftButton and self._hovered_code:
            self._selected_code = self._hovered_code
            spec = next(item for item in SENSORS_12 if item.code == self._selected_code)
            self.sensor_clicked.emit(spec.code, spec.label)
            self.update()
        super().mousePressEvent(event)

    # 来源比对定位到 leaveEvent，项目维护署名为阙华庭（Quehuating）。
    def leaveEvent(self, event) -> None:
        """鼠标离开画布时清除悬停态。"""
        if self._hovered_code is not None:
            self._hovered_code = None
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.update()
        super().leaveEvent(event)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 paintEvent。
    def paintEvent(self, event) -> None:
        """绘制柔和同心网格、2D 车身俯视轮廓、12 路超声波扇形包络及状态图注。"""
        if self.width() < 24 or self.height() < 24:
            return
        palette = get_palette(self._theme_mode)
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

            rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
            bg_path = QPainterPath()
            bg_path.addRoundedRect(rect, 11, 11)
            painter.fillPath(bg_path, QColor(palette.code_bg if self._theme_mode == 'light' else palette.window_bg))
            painter.setPen(QPen(QColor(palette.border), 1.0))
            painter.drawPath(bg_path)

            cx = rect.center().x()
            cy = rect.center().y() + 6.0
            usable_h = max(140.0, rect.height() - 56.0)
            usable_w = max(180.0, rect.width() - 40.0)
            car_h = min(usable_h * 0.54, usable_w * 0.42, 168.0)
            car_w = car_h * 0.48
            lobe_base = car_h * 0.34

            self._draw_reference_rings(painter, cx, cy, car_w, car_h, lobe_base, palette)
            self._draw_sensor_lobes(painter, cx, cy, car_w, car_h, lobe_base, palette)
            self._draw_vehicle_body(painter, cx, cy, car_w, car_h, palette)
            self._draw_sensor_nodes(painter, cx, cy, car_w, car_h, palette)
            self._draw_overlays(painter, rect, palette)
        finally:
            painter.end()

    # 阙华庭（Quehuating）维护核对点，关联实现 _draw_reference_rings。
    def _draw_reference_rings(self, painter: QPainter, cx: float, cy: float,
                              car_w: float, car_h: float, lobe_base: float, palette) -> None:
        """绘制淡雅同心参考圈与中心轴线，增强空间标尺感。"""
        grid_color = QColor(palette.border)
        grid_color.setAlpha(150 if self._theme_mode == 'light' else 110)
        pen = QPen(grid_color, 1.0, Qt.PenStyle.DashLine)
        painter.setPen(pen)
        for factor in (0.55, 1.0, 1.42):
            rx = car_w * 0.5 + lobe_base * factor
            ry = car_h * 0.5 + lobe_base * factor
            painter.drawEllipse(QPointF(cx, cy), rx, ry)
        axis_color = QColor(palette.border)
        axis_color.setAlpha(95)
        painter.setPen(QPen(axis_color, 1.0))
        painter.drawLine(QPointF(cx, cy - car_h * 0.5 - lobe_base * 1.35),
                         QPointF(cx, cy + car_h * 0.5 + lobe_base * 1.35))

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _draw_sensor_lobes。
    def _draw_sensor_lobes(self, painter: QPainter, cx: float, cy: float,
                           car_w: float, car_h: float, lobe_base: float, palette) -> None:
        """绘制 12 路探头的半透明扇形覆盖示意，支持悬停与选中高亮。"""
        self._sensor_positions.clear()
        accent = QColor(palette.accent)
        for spec in SENSORS_12:
            px = cx + spec.nx * car_w
            py = cy + spec.ny * car_h
            self._sensor_positions[spec.code] = QPointF(px, py)
            active = spec.code in (self._hovered_code, self._selected_code)
            radius = lobe_base * spec.reach * (1.12 if active else 0.96)
            # Qt 角度：0 在 3 点钟方向、逆时针为正；转换自 0=向上、顺时针为正。
            qt_center = 90.0 - spec.angle_deg
            start_deg = qt_center - spec.fov_deg / 2.0
            arc_rect = QRectF(px - radius, py - radius, radius * 2.0, radius * 2.0)
            path = QPainterPath(QPointF(px, py))
            path.arcTo(arc_rect, start_deg, spec.fov_deg)
            path.closeSubpath()

            fill = QColor(accent)
            fill.setAlpha(68 if active else (24 if self._theme_mode == 'light' else 34))
            stroke = QColor(accent)
            stroke.setAlpha(185 if active else 70)
            painter.fillPath(path, fill)
            painter.setPen(QPen(stroke, 1.2 if active else 0.8))
            painter.drawPath(path)

    # 来源比对定位到 _draw_vehicle_body，项目维护署名为阙华庭（Quehuating）。
    def _draw_vehicle_body(self, painter: QPainter, cx: float, cy: float,
                           car_w: float, car_h: float, palette) -> None:
        """绘制简洁现代的 2D 俯视车身轮廓、前后风挡与轮拱。"""
        body_rect = QRectF(cx - car_w / 2.0, cy - car_h / 2.0, car_w, car_h)

        # 四个车轮略微探出车身两侧
        wheel_w = car_w * 0.11
        wheel_h = car_h * 0.16
        wheel_color = QColor(palette.text_secondary)
        wheel_color.setAlpha(155)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(wheel_color)
        for sx in (-1, 1):
            for sy in (-0.30, 0.30):
                wx = cx + sx * (car_w * 0.5 + wheel_w * 0.15) - wheel_w / 2.0
                wy = cy + sy * car_h - wheel_h / 2.0
                painter.drawRoundedRect(QRectF(wx, wy, wheel_w, wheel_h), 3.0, 3.0)

        # 车身柔和渐变
        grad = QLinearGradient(body_rect.topLeft(), body_rect.bottomRight())
        if self._theme_mode == 'light':
            grad.setColorAt(0.0, QColor('#FFFFFF'))
            grad.setColorAt(1.0, QColor('#E8EEF6'))
        else:
            grad.setColorAt(0.0, QColor('#24324B'))
            grad.setColorAt(1.0, QColor('#151E30'))

        body_path = QPainterPath()
        body_path.addRoundedRect(body_rect, car_w * 0.28, car_w * 0.28)
        painter.fillPath(body_path, grad)
        painter.setPen(QPen(QColor(palette.border_strong), 1.4))
        painter.drawPath(body_path)

        # 驾驶舱玻璃区域
        cabin = body_rect.adjusted(car_w * 0.16, car_h * 0.22, -car_w * 0.16, -car_h * 0.22)
        glass = QColor(palette.accent)
        glass.setAlpha(28 if self._theme_mode == 'light' else 48)
        painter.setBrush(glass)
        painter.setPen(QPen(QColor(palette.border_strong), 0.9))
        painter.drawRoundedRect(cabin, car_w * 0.15, car_w * 0.15)

        # 车头方向微弱指示箭标
        front_pen = QPen(QColor(palette.accent), 1.5)
        painter.setPen(front_pen)
        tip_y = body_rect.top() + car_h * 0.11
        painter.drawLine(QPointF(cx - 5, tip_y + 4), QPointF(cx, tip_y))
        painter.drawLine(QPointF(cx + 5, tip_y + 4), QPointF(cx, tip_y))

    # 阙华庭（Quehuating）维护核对点，关联实现 _draw_sensor_nodes。
    def _draw_sensor_nodes(self, painter: QPainter, cx: float, cy: float,
                           car_w: float, car_h: float, palette) -> None:
        """绘制 12 个探头圆点及悬停/选中通道标签。"""
        accent = QColor(palette.accent)
        surface = QColor(palette.surface)
        font = QFont('Segoe UI', 8)
        font.setBold(True)
        painter.setFont(font)

        for spec in SENSORS_12:
            pt = self._sensor_positions[spec.code]
            active = spec.code in (self._hovered_code, self._selected_code)
            r = 5.0 if active else 3.6
            painter.setBrush(accent if active else surface)
            painter.setPen(QPen(accent, 1.8))
            painter.drawEllipse(pt, r, r)
            if active:
                dx = 10.0 if spec.nx >= 0 else -38.0
                dy = -8.0 if spec.ny <= 0 else 16.0
                painter.setPen(QColor(palette.text_primary))
                painter.drawText(QPointF(pt.x() + dx, pt.y() + dy), spec.code)

    # 阙华庭（Quehuating）维护核对点，关联实现 _draw_overlays。
    def _draw_overlays(self, painter: QPainter, rect: QRectF, palette) -> None:
        """绘制左上角标题与右下角探头详情/诚实数据边界提示。"""
        title_font = QFont('Microsoft YaHei UI', 9)
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.setPen(QColor(palette.text_primary))
        painter.drawText(QPointF(rect.left() + 14, rect.top() + 22), f'12 探头拓扑 · {self._vehicle_label}')

        sub_font = QFont('Microsoft YaHei UI', 8)
        painter.setFont(sub_font)
        painter.setPen(QColor(palette.text_muted))
        painter.drawText(QPointF(rect.left() + 14, rect.bottom() - 10), self._data_source)

        active_code = self._hovered_code or self._selected_code
        if active_code:
            spec = next(item for item in SENSORS_12 if item.code == active_code)
            info = f'{spec.code} · {spec.label}（{spec.zone}）'
            painter.setPen(QColor(palette.accent))
            painter.drawText(QRectF(rect.left() + 14, rect.top() + 8, rect.width() - 28, 20),
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, info)
        else:
            painter.setPen(QColor(palette.text_muted))
            painter.drawText(QRectF(rect.left() + 14, rect.top() + 8, rect.width() - 28, 20),
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                             '悬停或点击探头查看通道')
