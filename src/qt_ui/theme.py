# -*- coding: utf-8 -*-
"""Studio Qt6 设计令牌、浅色精致工业白/深色双主题 QSS 与矢量 SVG 图标工厂；AI协作草稿，责任工程师待确认。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: qt_ui/theme.py
from __future__ import annotations

from dataclasses import dataclass
from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer


@dataclass(frozen=True)
class ThemePalette:
    """单套主题的完整视觉令牌定义；只读数据对象，不持有 Qt 控件状态。"""

    name: str
    window_bg: str
    rail_bg: str
    surface: str
    surface_alt: str
    surface_hover: str
    border: str
    border_strong: str
    text_primary: str
    text_secondary: str
    text_muted: str
    accent: str
    accent_hover: str
    accent_pressed: str
    accent_soft: str
    accent_border: str
    success: str
    success_soft: str
    warning: str
    warning_soft: str
    danger: str
    danger_soft: str
    code_bg: str
    scrollbar: str
    scrollbar_hover: str


LIGHT_PALETTE = ThemePalette(
    name='light',
    window_bg='#F4F6F9',
    rail_bg='#FFFFFF',
    surface='#FFFFFF',
    surface_alt='#F0F3F8',
    surface_hover='#E7ECF4',
    border='#E2E8F0',
    border_strong='#CBD5E1',
    text_primary='#0F172A',
    text_secondary='#334155',
    text_muted='#64748B',
    accent='#2563EB',
    accent_hover='#1D4ED8',
    accent_pressed='#1EXAMPLE_MODELAF',
    accent_soft='#EFF6FF',
    accent_border='#BFDBFE',
    success='#0F766E',
    success_soft='#ECFDF5',
    warning='#B45309',
    warning_soft='#FFFBEB',
    danger='#BE123C',
    danger_soft='#FFF1F2',
    code_bg='#F8FAFC',
    scrollbar='#CBD5E1',
    scrollbar_hover='#94A3B8',
)

DARK_PALETTE = ThemePalette(
    name='dark',
    window_bg='#0B101B',
    rail_bg='#0F1624',
    surface='#141C2D',
    surface_alt='#1B253A',
    surface_hover='#24314B',
    border='#22304A',
    border_strong='#334566',
    text_primary='#F1F5F9',
    text_secondary='#CBD5E1',
    text_muted='#94A3B8',
    accent='#3B82F6',
    accent_hover='#2563EB',
    accent_pressed='#1D4ED8',
    accent_soft='#172554',
    accent_border='#1EXAMPLE_MODELAF',
    success='#34D399',
    success_soft='#064E3B',
    warning='#FBBF24',
    warning_soft='#451A03',
    danger='#FB7185',
    danger_soft='#4C0519',
    code_bg='#0F172A',
    scrollbar='#334155',
    scrollbar_hover='#475569',
)

PALETTES = {'light': LIGHT_PALETTE, 'dark': DARK_PALETTE}

# 极简线性矢量图标集（24x24 viewBox，stroke=1.8），避免位图发虚。
_ICON_PATHS: dict[str, str] = {
    'sparkles': (
        '<path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3z"/>'
        '<path d="M19 3v3M17.5 4.5h3M5 17v3M3.5 18.5h3"/>'
    ),
    'play': '<polygon points="6 4 20 12 6 20 6 4"/>',
    'radar': (
        '<path d="M19.07 4.93A10 10 0 0 0 6.99 3.34"/>'
        '<path d="M4 6h.01"/><path d="M2.29 9.62A10 10 0 1 0 21.31 8.35"/>'
        '<path d="M16.24 7.76A6 6 0 1 0 8.23 16.67"/>'
        '<path d="M12 18h.01"/><path d="M17.99 11.66A6 6 0 0 1 15.77 16.67"/>'
        '<circle cx="12" cy="12" r="2"/><path d="M13.41 10.59 19 5"/>'
    ),
    'clipboard': (
        '<rect x="8" y="2" width="8" height="4" rx="1" ry="1"/>'
        '<path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"/>'
        '<path d="M9 12h6M9 16h4"/>'
    ),
    'settings': (
        '<circle cx="12" cy="12" r="3"/>'
        '<path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06'
        'a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09'
        'a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83'
        'l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09'
        'a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83'
        'l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09'
        'a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83'
        'l-.06.06a1.65 1.65 0 0 0-.33 1.82V9c.26.6.85 1 1.51 1H21a2 2 0 1 1 0 4h-.09'
        'a1.65 1.65 0 0 0-1.51 1z"/>'
    ),
    'sun': (
        '<circle cx="12" cy="12" r="4"/>'
        '<path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41'
        'M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>'
    ),
    'moon': '<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/>',
    'search': '<circle cx="11" cy="11" r="7"/><path d="M21 21l-4.35-4.35"/>',
    'plus': '<path d="M12 5v14M5 12h14"/>',
    'history': '<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/><path d="M12 7v5l3 2"/>',
    'paperclip': '<path d="M21.44 11.05l-9.19 9.19a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48"/>',
    'brain': (
        '<path d="M9.5 3a3.5 3.5 0 0 0-3.2 4.9A3.5 3.5 0 0 0 5 14.5a3.5 3.5 0 0 0 3.5 3.5H11V3z"/>'
        '<path d="M14.5 3a3.5 3.5 0 0 1 3.2 4.9A3.5 3.5 0 0 1 19 14.5a3.5 3.5 0 0 1-3.5 3.5H13V3z"/>'
    ),
    'send': '<path d="M22 2L11 13"/><polygon points="22 2 15 22 11 13 2 9 22 2"/>',
    'stop': '<rect x="6" y="6" width="12" height="12" rx="2"/>',
    'panel_right': '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M15 3v18"/>',
    'maximize': '<path d="M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7"/>',
    'terminal': '<polyline points="4 17 10 11 4 5"/><line x1="12" y1="19" x2="20" y2="19"/>',
    'refresh': '<path d="M21 12a9 9 0 0 0-9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/><path d="M3 12a9 9 0 0 0 9 9 9.75 9.75 0 0 0 6.74-2.74L21 16"/><path d="M16 16h5v5"/>',
    'folder': '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
    'more': '<circle cx="5" cy="12" r="1.5"/><circle cx="12" cy="12" r="1.5"/><circle cx="19" cy="12" r="1.5"/>',
    'close': '<path d="M18 6L6 18M6 6l12 12"/>',
    'zap': '<polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/>',
    'pause': '<rect x="6" y="4" width="4" height="16" rx="1"/><rect x="14" y="4" width="4" height="16" rx="1"/>',
    'step_over': (
        '<path d="M4 14a7 7 0 0 1 13-3.5"/>'
        '<polyline points="17 5 17.5 10.8 11.8 10.5"/>'
        '<circle cx="11" cy="18" r="2"/>'
    ),
    'step_into': (
        '<line x1="12" y1="3" x2="12" y2="14"/>'
        '<polyline points="8 10 12 14 16 10"/>'
        '<circle cx="12" cy="19" r="2"/>'
    ),
    'step_out': (
        '<line x1="12" y1="14" x2="12" y2="3"/>'
        '<polyline points="8 7 12 3 16 7"/>'
        '<circle cx="12" cy="19" r="2"/>'
    ),
    'bug': (
        '<rect x="8" y="6" width="8" height="13" rx="4"/>'
        '<path d="M10 6V4a2 2 0 0 1 4 0v2"/>'
        '<path d="M4 10h4M16 10h4M3 14h5M16 14h5M5 18l3-2M19 18l-3-2"/>'
    ),
    'eye': (
        '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7z"/>'
        '<circle cx="12" cy="12" r="3"/>'
    ),
    'activity': '<polyline points="22 12 18 12 15 20 9 4 6 12 2 12"/>',
    'fit': '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>',
    'trash': '<polyline points="3 6 5 6 21 6"/><path d="M8 6V4h8v2M6 6l1 14h10l1-14"/>',
    'file_code': (
        '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/>'
        '<polyline points="14 2 14 8 20 8"/>'
        '<polyline points="10 13 8 15 10 17"/><polyline points="14 13 16 15 14 17"/>'
    ),
}


# 阙华庭（Quehuating）维护核对点，关联实现 get_palette。
def get_palette(mode: str = 'light') -> ThemePalette:
    """按模式名称返回主题令牌；未知模式明确抛 ValueError，不做静默回退。"""
    if mode not in PALETTES:
        raise ValueError(f'不支持的主题模式：{mode}')
    return PALETTES[mode]


from functools import lru_cache


# 本实现的项目维护标记归档于阙华庭（Quehuating），对应 svg_icon。
@lru_cache(maxsize=256)
def svg_icon(name: str, color: str, size: int = 18) -> QIcon:
    """将内置线性 SVG 渲染为高清 QIcon；支持任意前景色与逻辑像素尺寸。"""
    if name not in _ICON_PATHS:
        raise KeyError(f'未登记的矢量图标：{name}')
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" '
        f'viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.85" '
        f'stroke-linecap="round" stroke-linejoin="round">{_ICON_PATHS[name]}</svg>'
    )
    renderer = QSvgRenderer(QByteArray(svg.encode('utf-8')))
    scale = 2
    pixmap = QPixmap(size * scale, size * scale)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        renderer.render(painter)
    finally:
        painter.end()
    pixmap.setDevicePixelRatio(scale)
    return QIcon(pixmap)


# 来源比对定位到 build_stylesheet，项目维护署名为阙华庭（Quehuating）。
def build_stylesheet(mode: str = 'light') -> str:
    """根据主题令牌生成全局 QSS；统一圆角、1px 细边框、语义状态胶囊与现代扁平滚动条。"""
    p = get_palette(mode)
    return f"""
    * {{
        font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
        font-size: 13px;
        color: {p.text_primary};
        outline: none;
    }}
    QMainWindow, QDialog {{
        background-color: {p.window_bg};
    }}
    QWidget#TopBar {{
        background-color: {p.surface};
        border-bottom: 1px solid {p.border};
    }}
    QWidget#ActivityRail {{
        background-color: {p.rail_bg};
        border-right: 1px solid {p.border};
    }}
    QWidget#PaneContainer {{
        background-color: {p.window_bg};
    }}
    QWidget#PaneHeader {{
        background-color: {p.surface};
        border-bottom: 1px solid {p.border};
    }}
    QFrame#Card, QFrame#ComposerCard, QFrame#MessageCard, QFrame#ActionCard {{
        background-color: {p.surface};
        border: 1px solid {p.border};
        border-radius: 12px;
    }}
    QFrame#SubtleCard {{
        background-color: {p.surface_alt};
        border: 1px solid {p.border};
        border-radius: 10px;
    }}
    QFrame#UserBubble {{
        background-color: {p.accent_soft};
        border: 1px solid {p.accent_border};
        border-radius: 12px;
    }}
    QFrame#AssistantBubble {{
        background-color: {p.surface};
        border: 1px solid {p.border};
        border-radius: 12px;
    }}
    QFrame#TerminalDrawer {{
        background-color: {p.surface};
        border-top: 1px solid {p.border};
    }}
    QLabel#BrandBadge {{
        background-color: {p.accent};
        color: #FFFFFF;
        font-family: "Segoe UI", sans-serif;
        font-size: 13px;
        font-weight: 700;
        border-radius: 7px;
        padding: 2px 8px;
    }}
    QLabel#BrandTitle {{
        font-family: "Segoe UI", "Microsoft YaHei UI", sans-serif;
        font-size: 14px;
        font-weight: 700;
        color: {p.text_primary};
    }}
    QLabel#MutedLabel {{
        color: {p.text_muted};
        font-size: 12px;
    }}
    QLabel#SecondaryLabel {{
        color: {p.text_secondary};
        font-size: 12px;
    }}
    QLabel#SectionTitle {{
        font-size: 13px;
        font-weight: 600;
        color: {p.text_primary};
    }}
    QLabel#HeroTitle {{
        font-size: 20px;
        font-weight: 700;
        color: {p.text_primary};
    }}
    QLabel#MetricValue {{
        font-size: 16px;
        font-weight: 700;
        color: {p.text_primary};
    }}
    QPushButton {{
        background-color: {p.surface};
        color: {p.text_primary};
        border: 1px solid {p.border};
        border-radius: 8px;
        padding: 5px 12px;
        font-weight: 500;
    }}
    QPushButton:hover {{
        background-color: {p.surface_alt};
        border-color: {p.border_strong};
    }}
    QPushButton:pressed {{
        background-color: {p.surface_hover};
    }}
    QPushButton:disabled {{
        color: {p.text_muted};
        background-color: {p.surface_alt};
        border-color: {p.border};
    }}
    QPushButton#PrimaryButton {{
        background-color: {p.accent};
        color: #FFFFFF;
        border: 1px solid {p.accent};
        border-radius: 8px;
        padding: 6px 15px;
        font-weight: 600;
    }}
    QPushButton#PrimaryButton:hover {{
        background-color: {p.accent_hover};
        border-color: {p.accent_hover};
    }}
    QPushButton#PrimaryButton:pressed {{
        background-color: {p.accent_pressed};
    }}
    QPushButton#PrimaryButton:disabled {{
        background-color: {p.border_strong};
        border-color: {p.border_strong};
        color: {p.surface};
    }}
    QPushButton#GhostButton {{
        background-color: transparent;
        border: 1px solid transparent;
        border-radius: 8px;
        padding: 5px 9px;
        color: {p.text_secondary};
    }}
    QPushButton#GhostButton:hover {{
        background-color: {p.surface_alt};
        color: {p.text_primary};
    }}
    QPushButton#GhostButton:checked {{
        background-color: {p.accent_soft};
        color: {p.accent};
        border: 1px solid {p.accent_border};
    }}
    QPushButton#RailButton {{
        background-color: transparent;
        border: none;
        border-radius: 10px;
        padding: 8px;
    }}
    QPushButton#RailButton:hover {{
        background-color: {p.surface_alt};
    }}
    QPushButton#RailButton:checked {{
        background-color: {p.accent_soft};
    }}
    QPushButton#ProjectPill {{
        background-color: {p.surface_alt};
        border: 1px solid {p.border};
        border-radius: 14px;
        padding: 4px 12px;
        font-size: 12px;
        font-weight: 600;
        color: {p.text_primary};
    }}
    QPushButton#ProjectPill:hover {{
        background-color: {p.surface_hover};
        border-color: {p.border_strong};
    }}
    QPushButton#CommandTrigger {{
        background-color: {p.surface_alt};
        border: 1px solid {p.border};
        border-radius: 9px;
        padding: 4px 12px;
        text-align: left;
        color: {p.text_muted};
        font-size: 12px;
    }}
    QPushButton#CommandTrigger:hover {{
        border-color: {p.border_strong};
        color: {p.text_secondary};
    }}
    QPushButton#SegmentButton {{
        background-color: transparent;
        border: none;
        border-radius: 7px;
        padding: 4px 11px;
        font-size: 12px;
        font-weight: 500;
        color: {p.text_secondary};
    }}
    QPushButton#SegmentButton:hover {{
        background-color: {p.surface_hover};
        color: {p.text_primary};
    }}
    QPushButton#SegmentButton:checked {{
        background-color: {p.surface};
        color: {p.accent};
        font-weight: 600;
        border: 1px solid {p.border};
    }}
    QFrame#SegmentBar {{
        background-color: {p.surface_alt};
        border: 1px solid {p.border};
        border-radius: 9px;
        padding: 2px;
    }}
    QPushButton#IntentCard {{
        background-color: {p.surface};
        border: 1px solid {p.border};
        border-radius: 10px;
        padding: 12px 14px;
        text-align: left;
        color: {p.text_primary};
    }}
    QPushButton#IntentCard:hover {{
        background-color: {p.accent_soft};
        border-color: {p.accent_border};
    }}
    QPushButton#StatusPillOk {{
        background-color: {p.success_soft};
        color: {p.success};
        border: 1px solid transparent;
        border-radius: 11px;
        padding: 3px 10px;
        font-size: 11px;
        font-weight: 600;
    }}
    QPushButton#StatusPillWarn {{
        background-color: {p.warning_soft};
        color: {p.warning};
        border: 1px solid transparent;
        border-radius: 11px;
        padding: 3px 10px;
        font-size: 11px;
        font-weight: 600;
    }}
    QPushButton#StatusPillErr {{
        background-color: {p.danger_soft};
        color: {p.danger};
        border: 1px solid transparent;
        border-radius: 11px;
        padding: 3px 10px;
        font-size: 11px;
        font-weight: 600;
    }}
    QLineEdit, QPlainTextEdit, QTextEdit, QComboBox {{
        background-color: {p.surface};
        color: {p.text_primary};
        border: 1px solid {p.border};
        border-radius: 8px;
        padding: 5px 8px;
        selection-background-color: {p.accent};
        selection-color: #FFFFFF;
    }}
    QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus {{
        border: 1px solid {p.accent};
    }}
    QPlainTextEdit#ComposerInput {{
        background-color: transparent;
        border: none;
        padding: 6px 4px;
        font-size: 13px;
    }}
    QPlainTextEdit#TerminalView {{
        background-color: {p.code_bg};
        color: {p.text_secondary};
        border: none;
        font-family: "Consolas", "Cascadia Mono", monospace;
        font-size: 12px;
        padding: 8px;
    }}
    QComboBox::drop-down {{
        border: none;
        width: 22px;
    }}
    QComboBox QAbstractItemView {{
        background-color: {p.surface};
        border: 1px solid {p.border_strong};
        selection-background-color: {p.accent_soft};
        selection-color: {p.accent};
        padding: 4px;
    }}
    QListWidget, QTreeWidget, QTableWidget {{
        background-color: {p.surface};
        border: 1px solid {p.border};
        border-radius: 10px;
        padding: 4px;
        alternate-background-color: {p.surface_alt};
    }}
    QListWidget::item, QTreeWidget::item {{
        padding: 6px 8px;
        border-radius: 6px;
    }}
    QListWidget::item:selected, QTreeWidget::item:selected {{
        background-color: {p.accent_soft};
        color: {p.accent};
    }}
    QListWidget::item:hover, QTreeWidget::item:hover {{
        background-color: {p.surface_alt};
    }}
    QHeaderView::section {{
        background-color: {p.surface_alt};
        color: {p.text_secondary};
        border: none;
        border-bottom: 1px solid {p.border};
        padding: 6px 8px;
        font-size: 12px;
        font-weight: 600;
    }}
    QSplitter::handle {{
        background-color: {p.border};
        width: 1px;
        height: 1px;
    }}
    QSplitter::handle:hover {{
        background-color: {p.accent};
    }}
    QScrollArea {{
        background-color: transparent;
        border: none;
    }}
    QScrollBar:vertical {{
        background: transparent;
        width: 8px;
        margin: 2px;
    }}
    QScrollBar::handle:vertical {{
        background: {p.scrollbar};
        border-radius: 4px;
        min-height: 28px;
    }}
    QScrollBar::handle:vertical:hover {{
        background: {p.scrollbar_hover};
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
        height: 0px;
        width: 0px;
    }}
    QScrollBar:horizontal {{
        background: transparent;
        height: 8px;
        margin: 2px;
    }}
    QScrollBar::handle:horizontal {{
        background: {p.scrollbar};
        border-radius: 4px;
        min-width: 28px;
    }}
    QMenu {{
        background-color: {p.surface};
        border: 1px solid {p.border_strong};
        border-radius: 10px;
        padding: 6px;
    }}
    QMenu::item {{
        padding: 6px 18px 6px 12px;
        border-radius: 6px;
    }}
    QMenu::item:selected {{
        background-color: {p.accent_soft};
        color: {p.accent};
    }}
    QMenu::separator {{
        height: 1px;
        background: {p.border};
        margin: 4px 8px;
    }}
    QTabWidget::pane {{
        border: 1px solid {p.border};
        border-radius: 10px;
        background-color: {p.surface};
    }}
    QTabBar::tab {{
        background: transparent;
        color: {p.text_secondary};
        padding: 7px 14px;
        margin-right: 4px;
        border-radius: 8px;
    }}
    QTabBar::tab:selected {{
        background: {p.accent_soft};
        color: {p.accent};
        font-weight: 600;
    }}
    """
