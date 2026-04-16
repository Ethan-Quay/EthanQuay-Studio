# -*- coding: utf-8 -*-
"""零额外依赖高分屏 QPainter 专业工业示波器：支持独立分轨(每变量独立X/Y轴)与同图多Y轴叠加；AI协作草稿，责任工程师待确认。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: qt_ui/waveform_widget.py
from __future__ import annotations

import math
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from .theme import get_palette


# 与右侧变量监视表 1:1 对应的 6 路高辨识度示波器通道色。
CHANNEL_COLORS: tuple[str, ...] = (
    '#2563EB',  # 钴蓝
    '#D97706',  # 琥珀
    '#7C3AED',  # 紫罗兰
    '#0D9488',  # 翡翠青
    '#E11D48',  # 猩红
    '#0284C7',  # 天蓝
)

_NICE_TIME_STEPS: tuple[int, ...] = (
    1, 2, 5, 10, 20, 50, 100, 200, 500,
    1000, 2000, 5000, 10000, 20000, 30000, 60000, 120000, 300000,
)


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _format_number。
def _format_number(value: object) -> str:
    """将任意采样值安全格式化为紧凑文本，兼容字符串/NaN/Inf/结构体说明，绝不抛异常。"""
    if value is None:
        return '—'
    if isinstance(value, bool):
        return '1' if value else '0'
    if isinstance(value, (int, float)):
        fval = float(value)
        if not math.isfinite(fval):
            return str(value)
        if abs(fval - round(fval)) < 1e-6 and abs(fval) < 1e9:
            return str(int(round(fval)))
        if abs(fval) >= 1000:
            return f'{fval:.1f}'
        if abs(fval) >= 10:
            return f'{fval:.2f}'.rstrip('0').rstrip('.')
        return f'{fval:.3f}'.rstrip('0').rstrip('.')
    text = str(value).strip()
    return (text[:28] + '…') if len(text) > 29 else (text or '—')


# 来源比对定位到 _format_time_tick，项目维护署名为阙华庭（Quehuating）。
def _format_time_tick(ms: int, span_ms: int) -> str:
    """按窗口跨度将毫秒时间刻度格式化为清晰易读的 ms 或 s 标签。"""
    if span_ms >= 4000:
        sec = ms / 1000.0
        if span_ms >= 20000:
            return f'{sec:.1f}s' if abs(sec - round(sec)) > 1e-4 else f'{int(round(sec))}s'
        return f'{sec:.2f}s'.rstrip('0').rstrip('.') + ('s' if not f'{sec:.2f}'.rstrip('0').endswith('.') else '')
    return f'{int(ms)}ms'


# 阙华庭（Quehuating）维护核对点，关联实现 _nice_numeric_ticks。
def _nice_numeric_ticks(lo: float, hi: float, target_count: int = 4, *, is_flag: bool = False) -> tuple[float, float, list[float]]:
    """为单条变量纵轴计算整洁物理刻度（1/2/2.5/5×10^n），返回 (axis_lo, axis_hi, ticks)。"""
    if is_flag:
        return (-0.15, 1.15, [0.0, 1.0])
    if not (math.isfinite(lo) and math.isfinite(hi)):
        return (0.0, 1.0, [0.0, 0.5, 1.0])
    if hi < lo:
        lo, hi = hi, lo
    span = hi - lo
    if span < 1e-9:
        pad = max(1.0, abs(lo) * 0.2)
        lo, hi = lo - pad, hi + pad
        span = hi - lo

    raw_step = span / max(2, target_count)
    exp = math.floor(math.log10(raw_step))
    mag = 10.0 ** exp
    norm = raw_step / mag
    if norm <= 1.0:
        step = 1.0 * mag
    elif norm <= 2.0:
        step = 2.0 * mag
    elif norm <= 2.5:
        step = 2.5 * mag
    elif norm <= 5.0:
        step = 5.0 * mag
    else:
        step = 10.0 * mag

    axis_lo = math.floor(lo / step) * step
    axis_hi = math.ceil(hi / step) * step
    if abs(axis_hi - axis_lo) < step * 0.5:
        axis_hi = axis_lo + step

    ticks: list[float] = []
    cur = axis_lo
    guard = 0
    while cur <= axis_hi + step * 1e-6 and guard < 12:
        val = 0.0 if abs(cur) < step * 1e-9 else cur
        ticks.append(val)
        cur += step
        guard += 1
    return (axis_lo, axis_hi, ticks or [axis_lo, axis_hi])


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _nice_time_ticks。
def _nice_time_ticks(lo_ms: int, hi_ms: int, max_ticks: int = 6) -> list[int]:
    """为横轴时间窗口生成整洁时间刻度列表（ms），彻底避免非整怪数。"""
    span = max(1, hi_ms - lo_ms)
    raw = span / max(2, max_ticks)
    step = _NICE_TIME_STEPS[-1]
    for candidate in _NICE_TIME_STEPS:
        if candidate >= raw:
            step = candidate
            break
    else:
        step = max(60000, int(math.ceil(raw / 60000.0)) * 60000)

    first = int(math.ceil(lo_ms / step) * step)
    ticks: list[int] = []
    cur = first
    guard = 0
    while cur <= hi_ms and guard < 16:
        ticks.append(cur)
        cur += step
        guard += 1
    if len(ticks) < 2:
        return [lo_ms, hi_ms]
    return ticks


class WaveformCanvas(QWidget):
    """工业级抗锯齿多轨示波器：默认每变量独立分轨与独立纵轴，支持独立/同步横轴及同图多 Y 轴叠加。"""

    cursor_moved = Signal(int)
    window_changed = Signal(int, int)

    # 来源比对定位到 __init__，项目维护署名为阙华庭（Quehuating）。
    def __init__(self, parent=None, theme_mode: str = 'light'):
        """初始化示波器模式（默认 stacked 独立分轨 + 同步横轴）与交互状态。"""
        super().__init__(parent)
        self._theme_mode = theme_mode
        self._series: list[dict] = []
        self._full_range: tuple[int, int] = (0, 1000)
        self._view_range: tuple[int, int] = (0, 1000)
        self._track_ranges: dict[str, tuple[int, int]] = {}
        self._public_y_ranges: dict[str, tuple[float, float]] = {}
        self._layout_mode: str = 'stacked'  # 'stacked' 独立分轨 | 'overlay' 同图多Y轴
        self._sync_x: bool = True
        self._cursor_ms: int | None = None
        self._anchor_ms: int | None = None
        self._hover_ms: int | None = None
        self._hover_track_idx: int | None = None
        self._dragging_cursor = False
        self._panning = False
        self._pan_track_key: str | None = None
        self._pan_start_x = 0.0
        self._pan_start_range = (0, 1000)
        self._lane_plot_rects: list[tuple[str, QRectF]] = []
        self.setMouseTracking(True)
        self.setMinimumHeight(210)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 set_theme。
    def set_theme(self, mode: str) -> None:
        """同步示波器浅色工业白与深色科技主题。"""
        self._theme_mode = mode
        self.update()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 set_layout_mode。
    def set_layout_mode(self, mode: str) -> None:
        """切换视图布局模式：'stacked'（每变量独立分轨）或 'overlay'（同图多 Y 轴叠加）。"""
        if mode not in ('stacked', 'overlay'):
            raise ValueError(f'不支持的示波器布局模式：{mode}')
        self._layout_mode = mode
        self.update()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 layout_mode。
    def layout_mode(self) -> str:
        """返回当前布局模式标识。"""
        return self._layout_mode

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 set_sync_x。
    def set_sync_x(self, enabled: bool) -> None:
        """设置是否同步全部轨道横轴；开启同步时统一对齐到当前全局时间窗口。"""
        self._sync_x = bool(enabled)
        if self._sync_x:
            self._track_ranges.clear()
        else:
            for track in self._series:
                key = track['key']
                if key not in self._track_ranges:
                    self._track_ranges[key] = self._track_full_range(track)
        self.update()

    # 来源比对定位到 sync_x，项目维护署名为阙华庭（Quehuating）。
    def sync_x(self) -> bool:
        """返回当前横轴是否处于多轨同步锁定状态。"""
        return self._sync_x

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 set_normalize。
    def set_normalize(self, enabled: bool) -> None:
        """兼容旧接口：True 切至同图多 Y 轴叠加，False 切回独立分轨。"""
        self.set_layout_mode('overlay' if enabled else 'stacked')

    # 来源比对定位到 set_series，项目维护署名为阙华庭（Quehuating）。
    def set_series(self, series: list[dict], full_range: tuple[int, int] | None = None,
                   reset_view: bool = False) -> None:
        """更新待绘制的多通道真实曲线序列、物理单位元信息与总时间跨度。"""
        self._series = list(series)
        if full_range is not None:
            start = int(full_range[0])
            end = max(start + 1, int(full_range[1]))
            self._full_range = (start, end)
            if reset_view or self._view_range[1] <= self._view_range[0]:
                self._view_range = (start, end)
        elif reset_view:
            self.fit_view()

        active_keys = {track['key'] for track in self._series}
        for stale in [k for k in self._track_ranges if k not in active_keys]:
            del self._track_ranges[stale]
        if reset_view:
            self._track_ranges.clear()
        if not self._sync_x:
            for track in self._series:
                key = track['key']
                if key not in self._track_ranges:
                    self._track_ranges[key] = self._track_full_range(track)
        self.update()

    # 阙华庭（Quehuating）维护核对点，关联实现 set_cursor_ms。
    def set_cursor_ms(self, time_ms: int | None, emit: bool = False) -> None:
        """同步当前时间游标位置（可选发射信号刷新右侧变量表）。"""
        self._cursor_ms = None if time_ms is None else int(time_ms)
        self.update()
        if emit and self._cursor_ms is not None:
            self.cursor_moved.emit(self._cursor_ms)

    # 阙华庭（Quehuating）维护核对点，关联实现 set_breakpoint_anchor_ms。
    def set_breakpoint_anchor_ms(self, time_ms: int | None) -> None:
        """在断点命中或回灌暂停时刻钉住垂直参考锚线。"""
        self._anchor_ms = None if time_ms is None else int(time_ms)
        self.update()

    def public_set_y_range(self, public_key, public_minimum=None, public_maximum=None):
        '设置单条变量的显示纵轴；取消范围后恢复自动量程，原始数据保持不变。'
        if public_minimum is None and public_maximum is None:
            self._public_y_ranges.pop(public_key, None)
        elif (public_minimum is None or public_maximum is None or
              not math.isfinite(public_minimum) or not math.isfinite(public_maximum) or public_minimum >= public_maximum):
            raise ValueError('纵轴下限必须小于上限，且均为有限数值')
        else:
            self._public_y_ranges[public_key] = (float(public_minimum), float(public_maximum))
        self.update()

    # 来源比对定位到 fit_view，项目维护署名为阙华庭（Quehuating）。
    def fit_view(self) -> None:
        """还原全部轨道至完整时间范围。"""
        self._view_range = self._full_range
        self._track_ranges.clear()
        if not self._sync_x:
            for track in self._series:
                self._track_ranges[track['key']] = self._track_full_range(track)
        self.window_changed.emit(self._view_range[0], self._view_range[1])
        self.update()

    # 来源比对定位到 view_range，项目维护署名为阙华庭（Quehuating）。
    def view_range(self) -> tuple[int, int]:
        """返回当前全局时间窗口 (first_ms, last_ms)；独立横轴模式下返回所有轨道的并集范围。"""
        if self._sync_x or not self._track_ranges:
            return self._view_range
        lo = min(r[0] for r in self._track_ranges.values())
        hi = max(r[1] for r in self._track_ranges.values())
        return (lo, max(lo + 1, hi))

    # 来源比对定位到 track_view_range，项目维护署名为阙华庭（Quehuating）。
    def track_view_range(self, key: str) -> tuple[int, int]:
        """返回指定变量轨道当前的横轴时间窗口。"""
        if not self._sync_x and key in self._track_ranges:
            return self._track_ranges[key]
        return self._view_range

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _track_full_range。
    def _track_full_range(self, track: dict) -> tuple[int, int]:
        """计算单条变量自身有效数据点的时间跨度（允许每个变量拥有独立时间范围）。"""
        pts = track.get('points') or ()
        valid_t = [int(t) for t, v in pts if isinstance(v, (int, float)) and math.isfinite(float(v))]
        if len(valid_t) >= 2:
            lo, hi = min(valid_t), max(valid_t)
            return (lo, max(lo + 1, hi))
        return self._full_range

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _hit_lane。
    def _hit_lane(self, pos: QPointF) -> tuple[int | None, str | None, QRectF | None]:
        """根据鼠标坐标定位命中的泳道索引、变量键名与绘图区矩形。"""
        for idx, (key, rect) in enumerate(self._lane_plot_rects):
            if rect.contains(pos):
                return idx, key, rect
        return None, None, None

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _x_to_ms。
    def _x_to_ms(self, x: float, rect: QRectF, rng: tuple[int, int]) -> int:
        """将绘图区局部像素 X 映射为毫秒时间戳。"""
        if rect.width() <= 1:
            return rng[0]
        ratio = max(0.0, min(1.0, (x - rect.left()) / rect.width()))
        return int(round(rng[0] + ratio * max(1, rng[1] - rng[0])))

    # 来源比对定位到 _ms_to_x，项目维护署名为阙华庭（Quehuating）。
    def _ms_to_x(self, time_ms: float, rect: QRectF, rng: tuple[int, int]) -> float:
        """将毫秒时间戳映射为绘图区像素 X。"""
        span = max(1.0, float(rng[1] - rng[0]))
        return rect.left() + ((time_ms - rng[0]) / span) * rect.width()

    # 阙华庭（Quehuating）维护核对点，关联实现 wheelEvent。
    def wheelEvent(self, event) -> None:
        """滚轮以鼠标所在时刻为中心缩放横轴；独立横轴模式下仅缩放当前悬停轨道。"""
        if not self._series:
            return
        idx, key, rect = self._hit_lane(event.position())
        if rect is None or rect.width() <= 1:
            return
        delta = event.angleDelta().y()
        if delta == 0:
            return
        factor = 0.78 if delta > 0 else 1.28
        use_per_track = (self._layout_mode == 'stacked' and not self._sync_x and key is not None)
        cur_lo, cur_hi = self.track_view_range(key) if use_per_track else self._view_range
        full_lo, full_hi = self._full_range
        center = self._x_to_ms(event.position().x(), rect, (cur_lo, cur_hi))
        new_span = max(40.0, min(float(full_hi - full_lo), (cur_hi - cur_lo) * factor))
        ratio = (center - cur_lo) / max(1.0, float(cur_hi - cur_lo))
        lo = int(round(center - new_span * ratio))
        hi = int(round(lo + new_span))
        if lo < full_lo:
            lo = full_lo
            hi = min(full_hi, int(round(lo + new_span)))
        if hi > full_hi:
            hi = full_hi
            lo = max(full_lo, int(round(hi - new_span)))
        new_range = (lo, max(lo + 1, hi))
        if use_per_track and key is not None:
            self._track_ranges[key] = new_range
        else:
            self._view_range = new_range
        u_lo, u_hi = self.view_range()
        self.window_changed.emit(u_lo, u_hi)
        self.update()

    # 阙华庭（Quehuating）维护核对点，关联实现 mousePressEvent。
    def mousePressEvent(self, event) -> None:
        """左键定位时间游标；右键或 Shift+左键拖动平移当前轨道或全局时间窗口。"""
        idx, key, rect = self._hit_lane(event.position())
        if rect is None:
            super().mousePressEvent(event)
            return
        shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        use_per_track = (self._layout_mode == 'stacked' and not self._sync_x and key is not None)
        rng = self.track_view_range(key) if use_per_track else self._view_range
        if event.button() == Qt.MouseButton.RightButton or (event.button() == Qt.MouseButton.LeftButton and shift):
            self._panning = True
            self._pan_track_key = key if use_per_track else None
            self._pan_start_x = event.position().x()
            self._pan_start_range = rng
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        elif event.button() == Qt.MouseButton.LeftButton:
            self._dragging_cursor = True
            self.set_cursor_ms(self._x_to_ms(event.position().x(), rect, rng), emit=True)
        super().mousePressEvent(event)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 mouseMoveEvent。
    def mouseMoveEvent(self, event) -> None:
        """实时更新悬停读数、活动时间游标或平移时间窗。"""
        idx, key, rect = self._hit_lane(event.position())
        if self._panning and self._lane_plot_rects:
            ref_rect = rect or self._lane_plot_rects[0][1]
            if ref_rect.width() > 1:
                dx = event.position().x() - self._pan_start_x
                lo0, hi0 = self._pan_start_range
                span = max(1, hi0 - lo0)
                shift_ms = int(round(-(dx / ref_rect.width()) * span))
                full_lo, full_hi = self._full_range
                lo = max(full_lo, min(full_hi - span, lo0 + shift_ms))
                moved_range = (lo, lo + span)
                if self._pan_track_key is not None:
                    self._track_ranges[self._pan_track_key] = moved_range
                else:
                    self._view_range = moved_range
                u_lo, u_hi = self.view_range()
                self.window_changed.emit(u_lo, u_hi)
                self.update()
            return
        if rect is not None:
            use_per_track = (self._layout_mode == 'stacked' and not self._sync_x and key is not None)
            rng = self.track_view_range(key) if use_per_track else self._view_range
            t_ms = self._x_to_ms(event.position().x(), rect, rng)
            self._hover_ms = t_ms
            self._hover_track_idx = idx
            if self._dragging_cursor:
                self.set_cursor_ms(t_ms, emit=True)
            else:
                self.update()
        elif self._hover_ms is not None:
            self._hover_ms = None
            self._hover_track_idx = None
            self.update()
        super().mouseMoveEvent(event)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 mouseReleaseEvent。
    def mouseReleaseEvent(self, event) -> None:
        """结束拖动游标或平移状态并恢复默认光标。"""
        self._dragging_cursor = False
        if self._panning:
            self._panning = False
            self._pan_track_key = None
            self.setCursor(Qt.CursorShape.ArrowCursor)
        super().mouseReleaseEvent(event)

    # 阙华庭（Quehuating）维护核对点，关联实现 mouseDoubleClickEvent。
    def mouseDoubleClickEvent(self, event) -> None:
        """双击示波器快速恢复全部轨道全时段视野。"""
        self.fit_view()
        super().mouseDoubleClickEvent(event)

    # 阙华庭（Quehuating）维护核对点，关联实现 leaveEvent。
    def leaveEvent(self, event) -> None:
        """鼠标离开示波器时清除悬停准星。"""
        if self._hover_ms is not None:
            self._hover_ms = None
            self._hover_track_idx = None
            self.update()
        super().leaveEvent(event)

    # 来源比对定位到 _track_y_axis，项目维护署名为阙华庭（Quehuating）。
    def _track_y_axis(self, track: dict, x_range: tuple[int, int]) -> tuple[float, float, list[float], bool]:
        """针对单条变量在可视时间窗内计算专属纵轴量程与整洁刻度，绝不与其他变量共用。"""
        lo_ms, hi_ms = x_range
        nums: list[float] = []
        for t_ms, val in track.get('points') or ():
            if lo_ms <= t_ms <= hi_ms and isinstance(val, (int, float)) and math.isfinite(float(val)):
                nums.append(float(val))
        if not nums:
            nums = [
                float(val) for _t, val in (track.get('points') or ())
                if isinstance(val, (int, float)) and math.isfinite(float(val))
            ]
        is_flag = (track.get('kind') == 'flag') or (bool(nums) and set(nums).issubset({0.0, 1.0}))
        public_manual = self._public_y_ranges.get(track.get('key'))
        if public_manual is not None:
            public_low, public_high = public_manual
            return (public_low, public_high, [public_low, (public_low + public_high) / 2, public_high], is_flag)
        if not nums:
            return (0.0, 1.0, [0.0, 1.0], False)
        axis_lo, axis_hi, ticks = _nice_numeric_ticks(min(nums), max(nums), target_count=3, is_flag=is_flag)
        return (axis_lo, axis_hi, ticks, is_flag)

    # 来源比对定位到 _value_at，项目维护署名为阙华庭（Quehuating）。
    def _value_at(self, points: list[tuple[int, object]], target_ms: int) -> object:
        """二分查找不晚于目标时刻的最近真实采样值，绝不取未来值。"""
        if not points:
            return None
        lo, hi = 0, len(points) - 1
        best = -1
        while lo <= hi:
            mid = (lo + hi) // 2
            if points[mid][0] <= target_ms:
                best = mid
                lo = mid + 1
            else:
                hi = mid - 1
        return points[best][1] if best >= 0 else None

    # 来源比对定位到 paintEvent，项目维护署名为阙华庭（Quehuating）。
    def paintEvent(self, event) -> None:
        """按当前模式绘制独立分轨示波器或同图独立多 Y 轴示波器；全链路 try/finally 保护 QPainter。"""
        if self.width() < 24 or self.height() < 24:
            return
        p = get_palette(self._theme_mode)
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
            bg = QPainterPath()
            bg.addRoundedRect(rect, 10, 10)
            painter.fillPath(bg, QColor(p.surface))
            painter.setPen(QPen(QColor(p.border), 1.0))
            painter.drawPath(bg)
            self._lane_plot_rects.clear()

            if not self._series:
                painter.setPen(QColor(p.text_muted))
                painter.setFont(QFont('Microsoft YaHei UI', 9))
                painter.drawText(
                    rect,
                    Qt.AlignmentFlag.AlignCenter,
                    '尚未勾选曲线变量或未加载诊断记录' + chr(10)
                    + '在右侧变量表勾选「曲线」开关，每个变量将拥有独立的纵轴刻度与物理单位',
                )
                return

            if self._layout_mode == 'overlay':
                self._paint_overlay_multi_y(painter, rect, p)
            else:
                self._paint_stacked_tracks(painter, rect, p)
        finally:
            painter.end()

    # 阙华庭（Quehuating）维护核对点，关联实现 _paint_stacked_tracks。
    def _paint_stacked_tracks(self, painter: QPainter, rect: QRectF, p) -> None:
        """绘制独立分轨示波器：每个变量独占泳道、专属整洁 Y 轴、物理单位标题与清晰时间 X 轴。"""
        count = len(self._series)
        outer_pad = 8.0
        gap = 6.0 if count > 1 else 0.0
        avail_h = max(60.0, rect.height() - outer_pad * 2 - gap * (count - 1))
        lane_h = avail_h / count
        y_axis_w = 64.0
        right_pad = 12.0

        for idx, track in enumerate(self._series):
            lane_top = rect.top() + outer_pad + idx * (lane_h + gap)
            lane_rect = QRectF(rect.left() + outer_pad, lane_top, rect.width() - outer_pad * 2, lane_h)
            header_h = 21.0
            show_x_axis = (not self._sync_x) or (idx == count - 1)
            x_axis_h = 19.0 if show_x_axis else 4.0

            # 柔和泳道卡片底色
            lane_bg = QPainterPath()
            lane_bg.addRoundedRect(lane_rect, 7, 7)
            painter.fillPath(lane_bg, QColor(p.code_bg if self._theme_mode == 'light' else p.surface_alt))
            painter.setPen(QPen(QColor(p.border), 1.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(lane_bg)

            plot_rect = QRectF(
                lane_rect.left() + y_axis_w,
                lane_rect.top() + header_h + 2.0,
                max(40.0, lane_rect.width() - y_axis_w - right_pad),
                max(24.0, lane_rect.height() - header_h - x_axis_h - 4.0),
            )
            self._lane_plot_rects.append((track['key'], plot_rect))

            x_range = self.track_view_range(track['key'])
            y_lo, y_hi, y_ticks, is_flag = self._track_y_axis(track, x_range)
            color = QColor(track.get('color', CHANNEL_COLORS[idx % len(CHANNEL_COLORS)]))

            self._draw_lane_header(painter, lane_rect, header_h, track, color, x_range, p)
            self._draw_lane_grid_and_axes(painter, plot_rect, y_lo, y_hi, y_ticks, x_range, color, show_x_axis, p)
            self._draw_single_curve(painter, plot_rect, track, x_range, y_lo, y_hi, color, is_flag)
            self._draw_lane_markers(painter, plot_rect, x_range, p)

    # 阙华庭（Quehuating）维护核对点，关联实现 _draw_lane_header。
    def _draw_lane_header(self, painter: QPainter, lane_rect: QRectF, header_h: float,
                          track: dict, color: QColor, x_range: tuple[int, int], p) -> None:
        """绘制单轨顶部色标、变量中文/符号名、物理单位及当前游标精确读数。"""
        bar_rect = QRectF(lane_rect.left() + 8, lane_rect.top() + 5, 3.5, header_h - 8)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawRoundedRect(bar_rect, 1.5, 1.5)

        unit = str(track.get('unit') or '').strip()
        label = str(track.get('label') or track['key'])
        title = f'{label}  ({unit})' if unit else label
        if track['key'] in self._public_y_ranges:
            title += '  · 固定纵轴（超出范围的值贴边显示）'

        title_font = QFont('Microsoft YaHei UI', 8)
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.setPen(QColor(p.text_primary))
        painter.drawText(
            QRectF(lane_rect.left() + 16, lane_rect.top() + 1, lane_rect.width() * 0.56, header_h),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            title,
        )

        inspect_ms = self._hover_ms if self._hover_ms is not None else self._cursor_ms
        if inspect_ms is not None:
            val = self._value_at(track.get('points') or (), inspect_ms)
            val_str = _format_number(val)
            suffix = f' {unit}' if unit and val_str != '—' else ''
            readout = f't={inspect_ms}ms · {val_str}{suffix}'
        else:
            readout = f'{_format_time_tick(x_range[0], x_range[1] - x_range[0])} ~ {_format_time_tick(x_range[1], x_range[1] - x_range[0])}'

        val_font = QFont('Consolas', 8)
        val_font.setBold(True)
        painter.setFont(val_font)
        painter.setPen(color)
        painter.drawText(
            QRectF(lane_rect.left() + lane_rect.width() * 0.50, lane_rect.top() + 1, lane_rect.width() * 0.50 - 10, header_h),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            readout,
        )

    # 阙华庭（Quehuating）维护核对点，关联实现 _draw_lane_grid_and_axes。
    def _draw_lane_grid_and_axes(self, painter: QPainter, plot_rect: QRectF,
                                 y_lo: float, y_hi: float, y_ticks: list[float],
                                 x_range: tuple[int, int], color: QColor, show_x_axis: bool, p) -> None:
        """为单条泳道绘制专属 Y 轴、淡灰水平/垂直参考线及整洁时间 X 轴刻度。"""
        grid_color = QColor(p.border)
        grid_color.setAlpha(140 if self._theme_mode == 'light' else 105)
        tick_font = QFont('Consolas', 8)
        painter.setFont(tick_font)

        # 专属 Y 轴基线（带柔和通道色）
        axis_pen_color = QColor(color)
        axis_pen_color.setAlpha(150)
        painter.setPen(QPen(axis_pen_color, 1.2))
        painter.drawLine(QPointF(plot_rect.left(), plot_rect.top()), QPointF(plot_rect.left(), plot_rect.bottom()))

        span_y = max(1e-9, y_hi - y_lo)
        for tick in y_ticks:
            ratio = (tick - y_lo) / span_y
            if ratio < -0.02 or ratio > 1.02:
                continue
            y = plot_rect.bottom() - max(0.0, min(1.0, ratio)) * plot_rect.height()
            painter.setPen(QPen(grid_color, 1.0))
            painter.drawLine(QPointF(plot_rect.left(), y), QPointF(plot_rect.right(), y))
            painter.setPen(QColor(p.text_secondary))
            painter.drawText(
                QRectF(plot_rect.left() - 60, y - 8, 54, 16),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                _format_number(tick),
            )

        # 整洁时间 X 轴刻度
        lo_ms, hi_ms = x_range
        x_ticks = _nice_time_ticks(lo_ms, hi_ms, max_ticks=6)
        span_ms = max(1, hi_ms - lo_ms)
        painter.setPen(QPen(grid_color, 1.0))
        painter.drawLine(QPointF(plot_rect.left(), plot_rect.bottom()), QPointF(plot_rect.right(), plot_rect.bottom()))
        for t_ms in x_ticks:
            x = self._ms_to_x(float(t_ms), plot_rect, x_range)
            painter.setPen(QPen(grid_color, 1.0, Qt.PenStyle.DotLine))
            painter.drawLine(QPointF(x, plot_rect.top()), QPointF(x, plot_rect.bottom()))
            if show_x_axis:
                painter.setPen(QColor(p.text_muted))
                painter.drawText(
                    QRectF(x - 36, plot_rect.bottom() + 2, 72, 16),
                    Qt.AlignmentFlag.AlignCenter,
                    _format_time_tick(t_ms, span_ms),
                )

    # 来源比对定位到 _draw_single_curve，项目维护署名为阙华庭（Quehuating）。
    def _draw_single_curve(self, painter: QPainter, plot_rect: QRectF, track: dict,
                           x_range: tuple[int, int], y_lo: float, y_hi: float,
                           color: QColor, is_flag: bool) -> None:
        """在专属坐标系内绘制抗锯齿折线（标志位自动采用阶梯保持波形），缺失值断线不伪造。"""
        points = track.get('points') or ()
        if not points:
            return
        span_y = max(1e-9, y_hi - y_lo)
        painter.save()
        painter.setClipRect(plot_rect.adjusted(-1, -2, 1, 2))
        path = QPainterPath()
        started = False
        prev_y = 0.0
        for t_ms, val in points:
            if not isinstance(val, (int, float)) or not math.isfinite(float(val)):
                started = False
                continue
            x = self._ms_to_x(float(t_ms), plot_rect, x_range)
            norm = (float(val) - y_lo) / span_y
            y = plot_rect.bottom() - max(0.0, min(1.0, norm)) * plot_rect.height()
            if not started:
                path.moveTo(x, y)
                started = True
            else:
                if is_flag:
                    path.lineTo(x, prev_y)
                path.lineTo(x, y)
            prev_y = y
        painter.setPen(QPen(color, 1.75))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)

        # 在活动游标或悬停处点亮对应采样圆点
        inspect_ms = self._hover_ms if self._hover_ms is not None else self._cursor_ms
        if inspect_ms is not None and x_range[0] <= inspect_ms <= x_range[1]:
            val = self._value_at(points, inspect_ms)
            if isinstance(val, (int, float)) and math.isfinite(float(val)):
                ix = self._ms_to_x(float(inspect_ms), plot_rect, x_range)
                norm = (float(val) - y_lo) / span_y
                iy = plot_rect.bottom() - max(0.0, min(1.0, norm)) * plot_rect.height()
                painter.setPen(QPen(QColor('#FFFFFF'), 1.5))
                painter.setBrush(color)
                painter.drawEllipse(QPointF(ix, iy), 3.6, 3.6)
        painter.restore()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _draw_lane_markers。
    def _draw_lane_markers(self, painter: QPainter, plot_rect: QRectF, x_range: tuple[int, int], p) -> None:
        """绘制断点中断时刻锚线（琥珀虚线）、当前时间游标（钴蓝实线）与悬停准星。"""
        lo_ms, hi_ms = x_range
        if self._anchor_ms is not None and lo_ms <= self._anchor_ms <= hi_ms:
            ax = self._ms_to_x(float(self._anchor_ms), plot_rect, x_range)
            painter.setPen(QPen(QColor('#D97706'), 1.4, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(ax, plot_rect.top()), QPointF(ax, plot_rect.bottom()))

        if self._cursor_ms is not None and lo_ms <= self._cursor_ms <= hi_ms:
            cx = self._ms_to_x(float(self._cursor_ms), plot_rect, x_range)
            painter.setPen(QPen(QColor(p.accent), 1.4))
            painter.drawLine(QPointF(cx, plot_rect.top()), QPointF(cx, plot_rect.bottom()))

        if self._hover_ms is not None and lo_ms <= self._hover_ms <= hi_ms:
            hx = self._ms_to_x(float(self._hover_ms), plot_rect, x_range)
            painter.setPen(QPen(QColor(p.text_muted), 1.0, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(hx, plot_rect.top()), QPointF(hx, plot_rect.bottom()))

    # 阙华庭（Quehuating）维护核对点，关联实现 _paint_overlay_multi_y。
    def _paint_overlay_multi_y(self, painter: QPainter, rect: QRectF, p) -> None:
        """同图叠加模式：左侧为每个变量并排绘制同色独立 Y 轴，彻底消除竖轴不对应问题。"""
        count = len(self._series)
        axis_col_w = 52.0
        left_margin = 10.0 + count * axis_col_w
        plot_rect = QRectF(
            rect.left() + left_margin,
            rect.top() + 26.0,
            max(60.0, rect.width() - left_margin - 14.0),
            max(50.0, rect.height() - 52.0),
        )
        self._lane_plot_rects.append((self._series[0]['key'], plot_rect))
        x_range = self._view_range

        # 画布背景网格（仅按时间 X 轴与柔和 4 等分水平参考线）
        grid_color = QColor(p.border)
        grid_color.setAlpha(130 if self._theme_mode == 'light' else 100)
        painter.setFont(QFont('Consolas', 8))
        for i in range(5):
            y = plot_rect.bottom() - (i / 4.0) * plot_rect.height()
            painter.setPen(QPen(grid_color, 1.0))
            painter.drawLine(QPointF(plot_rect.left(), y), QPointF(plot_rect.right(), y))

        x_ticks = _nice_time_ticks(x_range[0], x_range[1], max_ticks=6)
        span_ms = max(1, x_range[1] - x_range[0])
        for t_ms in x_ticks:
            x = self._ms_to_x(float(t_ms), plot_rect, x_range)
            painter.setPen(QPen(grid_color, 1.0, Qt.PenStyle.DotLine))
            painter.drawLine(QPointF(x, plot_rect.top()), QPointF(x, plot_rect.bottom()))
            painter.setPen(QColor(p.text_muted))
            painter.drawText(QRectF(x - 36, plot_rect.bottom() + 4, 72, 16),
                             Qt.AlignmentFlag.AlignCenter, _format_time_tick(t_ms, span_ms))

        # 为每个变量在左侧各自绘制一根同色独立 Y 轴 + 对应折线
        for idx, track in enumerate(self._series):
            color = QColor(track.get('color', CHANNEL_COLORS[idx % len(CHANNEL_COLORS)]))
            y_lo, y_hi, y_ticks, is_flag = self._track_y_axis(track, x_range)
            axis_x = rect.left() + 10.0 + (idx + 1) * axis_col_w - 6.0

            painter.setPen(QPen(color, 1.4))
            painter.drawLine(QPointF(axis_x, plot_rect.top()), QPointF(axis_x, plot_rect.bottom()))
            unit = str(track.get('unit') or track.get('label') or '')[:8]
            painter.setFont(QFont('Microsoft YaHei UI', 7))
            painter.drawText(QRectF(axis_x - axis_col_w + 4, rect.top() + 6, axis_col_w - 4, 16),
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, unit)

            painter.setFont(QFont('Consolas', 7))
            span_y = max(1e-9, y_hi - y_lo)
            for tick in y_ticks:
                ratio = (tick - y_lo) / span_y
                if ratio < -0.02 or ratio > 1.02:
                    continue
                y = plot_rect.bottom() - max(0.0, min(1.0, ratio)) * plot_rect.height()
                painter.setPen(QPen(color, 1.0))
                painter.drawLine(QPointF(axis_x - 3, y), QPointF(axis_x, y))
                painter.drawText(QRectF(axis_x - axis_col_w + 2, y - 7, axis_col_w - 7, 14),
                                 Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                                 _format_number(tick))

            self._draw_single_curve(painter, plot_rect, track, x_range, y_lo, y_hi, color, is_flag)

        self._draw_lane_markers(painter, plot_rect, x_range, p)
        self._draw_overlay_hover_card(painter, plot_rect, x_range, p)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _draw_overlay_hover_card。
    def _draw_overlay_hover_card(self, painter: QPainter, plot_rect: QRectF, x_range: tuple[int, int], p) -> None:
        """在叠加多 Y 轴模式下显示悬停/游标时刻各变量的真实物理读数与单位。"""
        inspect_ms = self._hover_ms if self._hover_ms is not None else self._cursor_ms
        if inspect_ms is None or not (x_range[0] <= inspect_ms <= x_range[1]):
            return
        rows = [f't = {inspect_ms} ms']
        colors: list[str | None] = [None]
        for idx, track in enumerate(self._series):
            val = self._value_at(track.get('points') or (), inspect_ms)
            unit = str(track.get('unit') or '').strip()
            suffix = f' {unit}' if unit else ''
            rows.append(f"{track.get('label', track['key'])}: {_format_number(val)}{suffix}")
            colors.append(track.get('color', CHANNEL_COLORS[idx % len(CHANNEL_COLORS)]))

        painter.setFont(QFont('Consolas', 8))
        fm = painter.fontMetrics()
        width = max(fm.horizontalAdvance(r) for r in rows) + 28
        line_h = fm.height() + 4
        height = len(rows) * line_h + 10
        anchor_x = self._ms_to_x(float(inspect_ms), plot_rect, x_range)
        box_x = anchor_x + 12
        if box_x + width > plot_rect.right():
            box_x = anchor_x - width - 12
        box_x = max(plot_rect.left() + 4, box_x)
        box_y = plot_rect.top() + 6
        card = QRectF(box_x, box_y, width, height)

        bg = QColor(p.surface)
        bg.setAlpha(240)
        path = QPainterPath()
        path.addRoundedRect(card, 8, 8)
        painter.fillPath(path, bg)
        painter.setPen(QPen(QColor(p.border_strong), 1.0))
        painter.drawPath(path)

        for idx, (text, color) in enumerate(zip(rows, colors)):
            y = box_y + 6 + idx * line_h
            if color is not None:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(color))
                painter.drawEllipse(QPointF(box_x + 11, y + line_h / 2.0 - 2), 3.3, 3.3)
            painter.setPen(QColor(p.text_primary if idx == 0 else p.text_secondary))
            painter.drawText(QRectF(box_x + (18 if color else 10), y, width - 22, line_h),
                             Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)
