# -*- coding: utf-8 -*-
"""Studio Qt6 辅助界面：Ctrl+K 命令面板、项目治理总览页与系统设置/版权页；AI协作草稿，责任工程师待确认。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: qt_ui/dialogs.py
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Callable
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QCheckBox,
    QComboBox,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

import app_identity as ident
from project_context import normalize_settings, state_dir, write_json


@dataclass(frozen=True)
class CommandItem:
    """单条命令面板可执行条目；只保存显示元数据与回调。"""

    title: str
    subtitle: str
    keywords: str
    action: Callable[[], None]


class CommandPaletteDialog(QDialog):
    """现代 IDE 风格的 Ctrl+K 全局命令面板，支持模糊过滤与键盘直达。"""

    # 阙华庭（Quehuating）维护核对点，关联实现 __init__。
    def __init__(self, commands: list[CommandItem], parent=None):
        """构建搜索框与命令列表并绑定键盘快捷导航。"""
        super().__init__(parent)
        self.setWindowTitle('快速命令面板')
        self.setMinimumWidth(520)
        self.setMinimumHeight(360)
        self._commands = list(commands)
        self._visible_commands: list[CommandItem] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        self._search = QLineEdit()
        self._search.setPlaceholderText('输入关键词筛选命令、视图或工具…（Enter 执行，Esc 关闭）')
        self._search.textChanged.connect(self._filter)
        self._search.returnPressed.connect(self._execute_selected)
        layout.addWidget(self._search)

        self._list = QListWidget()
        self._list.setAlternatingRowColors(True)
        self._list.itemActivated.connect(lambda _item: self._execute_selected())
        layout.addWidget(self._list, 1)

        hint = QLabel('提示：使用 ↑ / ↓ 切换命令，Enter 立即执行。')
        hint.setObjectName('MutedLabel')
        layout.addWidget(hint)

        self._filter('')
        self._search.setFocus()

    # 来源比对定位到 keyPressEvent，项目维护署名为阙华庭（Quehuating）。
    def keyPressEvent(self, event) -> None:
        """在搜索框聚焦时也支持方向键选择命令列表项。"""
        key = event.key()
        if key == Qt.Key.Key_Down and self._list.count() > 0:
            row = (self._list.currentRow() + 1) % self._list.count()
            self._list.setCurrentRow(row)
            return
        if key == Qt.Key.Key_Up and self._list.count() > 0:
            row = (self._list.currentRow() - 1) % self._list.count()
            self._list.setCurrentRow(row)
            return
        super().keyPressEvent(event)

    # 来源比对定位到 _filter，项目维护署名为阙华庭（Quehuating）。
    def _filter(self, text: str) -> None:
        """按标题、副标题与关键词过滤命令条目。"""
        query = text.strip().lower()
        self._list.clear()
        self._visible_commands = []
        for cmd in self._commands:
            haystack = f'{cmd.title} {cmd.subtitle} {cmd.keywords}'.lower()
            if not query or all(token in haystack for token in query.split()):
                self._visible_commands.append(cmd)
                item = QListWidgetItem(f'{cmd.title}  —  {cmd.subtitle}')
                self._list.addItem(item)
        if self._list.count() > 0:
            self._list.setCurrentRow(0)

    # 来源比对定位到 _execute_selected，项目维护署名为阙华庭（Quehuating）。
    def _execute_selected(self) -> None:
        """执行当前选中的命令并关闭面板。"""
        row = self._list.currentRow()
        if 0 <= row < len(self._visible_commands):
            action = self._visible_commands[row].action
            self.accept()
            action()


class GovernancePage(QWidget):
    """项目治理、Skill 准入目录与近期任务台账只读视图；不修改任何治理文件。"""

    ask_ai_requested = Signal(str)

    # 阙华庭（Quehuating）维护核对点，关联实现 __init__。
    def __init__(self, product_root: Path, parent=None):
        """初始化只读治理面板并载入项目状态、Skill 目录与任务清单。"""
        super().__init__(parent)
        self.setObjectName('PaneContainer')
        self._product_root = Path(product_root)
        self._build_ui()
        self.reload_data()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _build_ui。
    def _build_ui(self) -> None:
        """组装顶部标题栏、项目状态摘要卡及 Skill/任务双标签视图。"""
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        header = QWidget()
        header.setObjectName('PaneHeader')
        header.setFixedHeight(42)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(16, 0, 14, 0)
        hl.setSpacing(8)
        title = QLabel('项目治理 · 状态台账、Skill 准入与任务单')
        title.setObjectName('SectionTitle')
        hl.addWidget(title)
        hl.addStretch(1)
        ask_btn = QPushButton('让 AI 总结未关闭项')
        ask_btn.setObjectName('GhostButton')
        ask_btn.clicked.connect(self._ask_ai_summary)
        hl.addWidget(ask_btn)
        refresh_btn = QPushButton('刷新台账')
        refresh_btn.setObjectName('GhostButton')
        refresh_btn.clicked.connect(self.reload_data)
        hl.addWidget(refresh_btn)
        root.addWidget(header)

        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(18, 14, 18, 16)
        bl.setSpacing(12)

        status_card = QFrame()
        status_card.setObjectName('Card')
        sl = QVBoxLayout(status_card)
        sl.setContentsMargins(16, 12, 16, 12)
        sl.setSpacing(6)
        self._proj_title = QLabel('项目状态读取中…')
        self._proj_title.setObjectName('SectionTitle')
        self._proj_status = QLabel('')
        self._proj_status.setObjectName('SecondaryLabel')
        self._proj_status.setWordWrap(True)
        self._proj_next = QLabel('')
        self._proj_next.setObjectName('MutedLabel')
        self._proj_next.setWordWrap(True)
        sl.addWidget(self._proj_title)
        sl.addWidget(self._proj_status)
        sl.addWidget(self._proj_next)
        bl.addWidget(status_card)

        tabs = QTabWidget()
        self._skills_tree = QTreeWidget()
        self._skills_tree.setHeaderLabels(['编号', '能力/名称', '类型', '版本', '状态与边界'])
        self._skills_tree.setRootIsDecorated(False)
        self._skills_tree.setAlternatingRowColors(True)
        self._skills_tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self._skills_tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self._skills_tree.header().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self._skills_tree.header().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self._skills_tree.header().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        tabs.addTab(self._skills_tree, 'Skill 与能力准入清单')

        self._tasks_tree = QTreeWidget()
        self._tasks_tree.setHeaderLabels(['任务文件', '目标摘要'])
        self._tasks_tree.setRootIsDecorated(False)
        self._tasks_tree.setAlternatingRowColors(True)
        self._tasks_tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self._tasks_tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        tabs.addTab(self._tasks_tree, '近期任务单（只读）')
        bl.addWidget(tabs, 1)
        root.addWidget(body, 1)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 reload_data。
    def reload_data(self) -> None:
        """从仓库治理目录只读加载真实 JSON 台账；缺失或损坏时明确展示原因。"""
        status_path = self._product_root / 'metadata/01_项目定义/项目状态.json'
        if status_path.is_file():
            try:
                data = json.loads(status_path.read_text(encoding='utf-8-sig'))
                name = data.get('项目', '未命名项目')
                updated = data.get('更新时间', '未知')
                self._proj_title.setText(f'{name}  （更新：{updated}）')
                self._proj_status.setText(str(data.get('状态', '无状态记录')))
                self._proj_next.setText('下一步：' + str(data.get('下一步', '未填写')))
            except Exception as exc:
                self._proj_title.setText('项目状态读取失败')
                self._proj_status.setText(str(exc))
                self._proj_next.setText('')
        else:
            self._proj_title.setText('未找到项目状态台账')
            self._proj_status.setText(str(status_path))
            self._proj_next.setText('')

        self._skills_tree.clear()
        cap_path = self._product_root / 'docs/07_环境与接手/能力与依赖清单.json'
        if cap_path.is_file():
            try:
                cap = json.loads(cap_path.read_text(encoding='utf-8-sig'))
                for item in cap.get('清单', []):
                    row = QTreeWidgetItem([
                        str(item.get('编号', '')),
                        str(item.get('能力', '')),
                        str(item.get('类型', '')),
                        str(item.get('版本', '')),
                        str(item.get('安装状态', '')),
                    ])
                    self._skills_tree.addTopLevelItem(row)
            except Exception as exc:
                self._skills_tree.addTopLevelItem(QTreeWidgetItem(['ERROR', '读取能力清单失败', '', '', str(exc)]))

        self._tasks_tree.clear()
        tasks_dir = self._product_root / 'metadata/06_任务与交付'
        if tasks_dir.is_dir():
            files = sorted(tasks_dir.glob('TASK-*.json'), key=lambda p: p.stat().st_mtime, reverse=True)
            for path in files[:30]:
                summary = ''
                try:
                    rec = json.loads(path.read_text(encoding='utf-8-sig'))
                    summary = str(rec.get('目标', '') or rec.get('主题', '')).replace('\n', ' ')[:120]
                except Exception as exc:
                    summary = f'读取失败：{exc}'
                self._tasks_tree.addTopLevelItem(QTreeWidgetItem([path.name, summary]))

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _ask_ai_summary。
    def _ask_ai_summary(self) -> None:
        """将当前项目状态与下一步发给左侧 AI 助手进行梳理。"""
        self.ask_ai_requested.emit(
            f'请结合当前项目状态梳理优先行动项：\n{self._proj_title.text()}\n{self._proj_status.text()}\n{self._proj_next.text()}'
        )


class SettingsAboutPage(QWidget):
    """系统配置、环境诊断详情与产品版权关于页；沉底收纳低频配置。"""

    settings_saved = Signal(dict)
    diagnose_requested = Signal()
    tools_requested = Signal()

    # 阙华庭（Quehuating）维护核对点，关联实现 __init__。
    def __init__(self, tool_home: Path, parent=None):
        """构建配置表单、诊断报告与版权声明三标签页。"""
        super().__init__(parent)
        self.setObjectName('PaneContainer')
        self._tool_home = Path(tool_home)
        self._current_settings: dict = {}
        self._build_ui()

    # 来源比对定位到 _build_ui，项目维护署名为阙华庭（Quehuating）。
    def _build_ui(self) -> None:
        """装配头部与系统设置、环境诊断、关于版权三页。"""
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        header = QWidget()
        header.setObjectName('PaneHeader')
        header.setFixedHeight(42)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(16, 0, 14, 0)
        hl.setSpacing(8)
        title = QLabel('系统设置、工具链诊断与关于')
        title.setObjectName('SectionTitle')
        hl.addWidget(title)
        hl.addStretch(1)
        classic_btn = QPushButton('工程工具…')
        classic_btn.setObjectName('GhostButton')
        classic_btn.clicked.connect(self.tools_requested.emit)
        hl.addWidget(classic_btn)
        diag_btn = QPushButton('重新检测环境')
        diag_btn.setObjectName('GhostButton')
        diag_btn.clicked.connect(self.diagnose_requested.emit)
        hl.addWidget(diag_btn)
        root.addWidget(header)

        wrap = QWidget()
        wl = QVBoxLayout(wrap)
        wl.setContentsMargins(18, 14, 18, 16)
        tabs = QTabWidget()
        tabs.addTab(self._build_config_tab(), '工程与工具链配置')
        tabs.addTab(self._build_diag_tab(), '环境诊断详情')
        tabs.addTab(self._build_about_tab(), '关于与版权声明')
        wl.addWidget(tabs, 1)
        root.addWidget(wrap, 1)

    # 阙华庭（Quehuating）维护核对点，关联实现 _build_config_tab。
    def _build_config_tab(self) -> QWidget:
        """构建读写 .public-studio/gui_settings.json 的配置表单。"""
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)

        form = QFormLayout()
        form.setSpacing(10)
        self._fields: dict[str, QLineEdit] = {}
        specs = [
            ('repo', '工程根目录', 'dir', '包含 PUBLIC_PROTOCOL.md 或 PUBLIC_TARGET/EthanQuay_EXAMPLE_MODEL 的目录'),
            ('dbc', '回灌 DBC 文件', 'file', '显式选择当前日志所用 DBC（留空则按工程默认）'),
            ('output', '结果输出目录', 'dir', '回灌产物与 SQLite 诊断记录输出目录'),
            ('gcc', 'MinGW GCC 路径', 'file', '用于构建宿主 DLL 的 gcc.exe'),
            ('git', 'Git 可执行文件', 'file', '用于源码快照与分支读取'),
            ('sync_python', '同步构建 Python', 'file', '具备 pyelftools 的 Python 解释器'),
        ]
        for key, label, kind, placeholder in specs:
            row = QHBoxLayout()
            edit = QLineEdit()
            edit.setPlaceholderText(placeholder)
            browse = QPushButton('浏览…')
            browse.setFixedWidth(72)
            browse.clicked.connect(lambda _c=False, k=key, mode=kind: self._browse_path(k, mode))
            row.addWidget(edit, 1)
            row.addWidget(browse)
            form.addRow(label, row)
            self._fields[key] = edit
        layout.addLayout(form)

        actions = QHBoxLayout()
        self._save_hint = QLabel('配置保存在本机 .public-studio/gui_settings.json，不提交 Git。')
        self._save_hint.setObjectName('MutedLabel')
        actions.addWidget(self._save_hint, 1)
        save_btn = QPushButton('保存并刷新诊断')
        save_btn.setObjectName('PrimaryButton')
        save_btn.clicked.connect(self._save_settings)
        actions.addWidget(save_btn)
        layout.addLayout(actions)
        layout.addStretch(1)
        scroll.setWidget(page)
        return scroll

    # 阙华庭（Quehuating）维护核对点，关联实现 _build_diag_tab。
    def _build_diag_tab(self) -> QWidget:
        """构建只读诊断详情树，展示依赖版本、产物文件与宿主阻塞原因。"""
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        self._diag_tree = QTreeWidget()
        self._diag_tree.setHeaderLabels(['检查项', '状态', '详情'])
        self._diag_tree.setRootIsDecorated(False)
        self._diag_tree.setAlternatingRowColors(True)
        self._diag_tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self._diag_tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self._diag_tree.header().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self._diag_tree, 1)

        self._diag_limit = QLabel('环境诊断仅核对本机配置与文件存在性，不代表实车、硬件或人工验收。')
        self._diag_limit.setObjectName('MutedLabel')
        layout.addWidget(self._diag_limit)
        return page

    # 阙华庭（Quehuating）维护核对点，关联实现 _build_about_tab。
    def _build_about_tab(self) -> QWidget:
        """完整呈现产品身份、作者署名、授权边界与第三方组件声明。"""
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)

        head = QLabel(f'{ident.APP_NAME}（{ident.APP_NAME_CN}）')
        head.setObjectName('HeroTitle')
        sub = QLabel(f'{ident.AUTHOR_LINE} · {ident.COPYRIGHT}')
        sub.setObjectName('SecondaryLabel')
        layout.addWidget(head)
        layout.addWidget(sub)

        text = QPlainTextEdit()
        text.setReadOnly(True)
        text.setPlainText(ident.copyright_block())
        layout.addWidget(text, 1)
        return page

    # 阙华庭（Quehuating）维护核对点，关联实现 _browse_path。
    def _browse_path(self, key: str, mode: str) -> None:
        """为表单字段选择目录或文件。"""
        current = self._fields[key].text().strip()
        if mode == 'dir':
            picked = QFileDialog.getExistingDirectory(self, '选择目录', current)
        else:
            picked, _ = QFileDialog.getOpenFileName(self, '选择文件', current)
        if picked:
            self._fields[key].setText(picked)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 load_settings。
    def load_settings(self, settings: dict) -> None:
        """回填当前生效的 Studio 设置到表单输入框。"""
        self._current_settings = dict(settings)
        for key, edit in self._fields.items():
            edit.setText(str(settings.get(key, '') or ''))

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _save_settings。
    def _save_settings(self) -> None:
        """经由既有 normalize_settings 校验后原子落盘并通知主窗口刷新。"""
        candidate = dict(self._current_settings)
        for key, edit in self._fields.items():
            candidate[key] = edit.text().strip()
        try:
            normalized, warnings = normalize_settings(candidate, self._tool_home)
            write_json(state_dir() / 'gui_settings.json', normalized)
            self._current_settings = dict(normalized)
            self._save_hint.setText('已保存配置，正在刷新工程诊断…')
            self.settings_saved.emit(normalized)
            if warnings:
                QMessageBox.information(self, '配置校验提示', '\n'.join(warnings))
        except Exception as exc:
            QMessageBox.warning(self, '保存配置失败', str(exc))

    # 阙华庭（Quehuating）维护核对点，关联实现 apply_diagnosis。
    def apply_diagnosis(self, report: dict) -> None:
        """将真实 project_context.diagnose 报告展开到诊断详情表格。"""
        self._diag_tree.clear()
        rows = [
            ('Python 运行时', '就绪' if report.get('python_supported') else '版本不足',
             f"{report.get('python_version', '?')} · {report.get('platform', '')}"),
            ('当前工程宿主', '就绪' if report.get('host_ready') else '待同步/通用项目',
             '宿主源码、ABI 与 DLL 已核对' if report.get('host_ready') else '；'.join(report.get('host_blockers') or [])),
        ]
        for name, item in (report.get('dependencies') or {}).items():
            ok = item.get('available') and item.get('compatible')
            detail = f"当前 {item.get('version', '缺失')}（期望 {item.get('expected', '?')}）"
            if item.get('error'):
                detail += f" — {item['error']}"
            rows.append((f'依赖 · {name}', '匹配' if ok else '异常', detail))
        for kind, item in (report.get('artifacts') or {}).items():
            exists = bool(item.get('exists'))
            rows.append((f'产物 · {kind.upper()}', '存在' if exists else '缺失', str(item.get('path', ''))))
        for label, status, detail in rows:
            self._diag_tree.addTopLevelItem(QTreeWidgetItem([label, status, detail]))
        if report.get('limit'):
            self._diag_limit.setText(str(report['limit']))



class KpiOptionsDialog(QDialog):
    '选择当前批次的 KPI 规则、输入来源和覆盖情况。'

    def __init__(self, public_settings, parent=None):
        '从当前工程配置构造输入控件，覆盖确认每批重新填写。'
        super().__init__(parent)
        self.setWindowTitle('KPI 统计选项')
        self.resize(580, 360)
        public_layout = QVBoxLayout(self)
        public_form = QFormLayout()
        self._public_config = QLineEdit(str(public_settings.get('kpi_config') or ''))
        public_config_row = QHBoxLayout()
        public_config_row.addWidget(self._public_config, 1)
        public_browse = QPushButton('选择…')
        public_browse.clicked.connect(self._public_choose_config)
        public_config_row.addWidget(public_browse)
        public_form.addRow('KPI 规则配置', public_config_row)
        self._public_system = QComboBox()
        self._public_road = QComboBox()
        self._public_source = QComboBox()
        for public_box, public_values, public_key, public_default in (
            (self._public_system, ('自动', '前', '后', '前后'), 'kpi_system', '自动'),
            (self._public_road, ('自动', 'ALL', '柏油路', '环氧路', '水泥路'), 'kpi_road', '自动'),
            (self._public_source, ('实车录制', '已有仿真ASC', '未知来源ASC'), 'kpi_source', '未知来源ASC'),
        ):
            public_box.addItems(public_values)
            public_current = str(public_settings.get(public_key) or public_default)
            public_box.setCurrentText(public_current if public_current in public_values else public_default)
        public_form.addRow('系统', self._public_system)
        public_form.addRow('路面', self._public_road)
        public_form.addRow('ASC 来源', self._public_source)
        self._public_obstacle = QLineEdit(str(public_settings.get('kpi_obstacle') or ''))
        self._public_obstacle.setPlaceholderText('留空时按源路径识别')
        public_form.addRow('障碍物名称覆盖', self._public_obstacle)
        self._public_coverage = QCheckBox('本批高障碍物无报警场景已覆盖 KPI 测试区间')
        self._public_coverage.setChecked(bool(public_settings.get('kpi_coverage', False)))
        public_form.addRow(self._public_coverage)
        public_layout.addLayout(public_form)
        public_buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        public_buttons.accepted.connect(self.accept)
        public_buttons.rejected.connect(self.reject)
        public_layout.addWidget(public_buttons)

    def _public_choose_config(self):
        '选择现有规则文件，取消时保留当前设置。'
        public_path, _ = QFileDialog.getOpenFileName(self, '选择 KPI 配置', self._public_config.text(), '配置文件 (*.ini *.txt);;所有文件 (*)')
        if public_path:
            self._public_config.setText(public_path)

    def values(self):
        '返回后端识别的 KPI 参数，覆盖确认仅用于本批。'
        return {'kpi_config': self._public_config.text().strip(), 'kpi_system': self._public_system.currentText(),
                'kpi_road': self._public_road.currentText(), 'kpi_source': self._public_source.currentText(),
                'kpi_obstacle': self._public_obstacle.text().strip(), 'kpi_coverage': self._public_coverage.isChecked()}


class OutputOptionsDialog(QDialog):
    """复用原输出定义和预设，逐项选择新Qt回灌生成的真实文件。"""

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 __init__。
    def __init__(self, selected, parent=None, required=()):
        """展示完整导出目录，诊断模式保持必要的记录输出。"""
        super().__init__(parent)
        from output_options import OPTIONS, PRESETS, normalize
        self.setWindowTitle('回灌输出文件')
        self.resize(620, 600)
        self._required = set(required)
        self._checks = {}
        root = QVBoxLayout(self)
        self._preset = QComboBox()
        self._preset.addItems([*PRESETS, '自定义'])
        self._preset.setCurrentText('自定义')
        root.addWidget(self._preset)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        layout = QVBoxLayout(body)
        active = set(normalize(selected)) | self._required
        for key, (name, note) in OPTIONS.items():
            check = QCheckBox(name)
            check.setToolTip(note)
            check.setChecked(key in active)
            check.setEnabled(key not in self._required)
            check.toggled.connect(self._mark_custom)
            self._checks[key] = check
            layout.addWidget(check)
        layout.addStretch(1)
        scroll.setWidget(body)
        root.addWidget(scroll, 1)
        self._preset.currentTextChanged.connect(self._apply_preset)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    # 来源比对定位到 _mark_custom，项目维护署名为阙华庭（Quehuating）。
    def _mark_custom(self, checked):
        """单独勾选时保留用户选择并更新预设名称。"""
        self._preset.setCurrentText('自定义')

    # 阙华庭（Quehuating）维护核对点，关联实现 _apply_preset。
    def _apply_preset(self, title):
        """原有全部预设直接作用于相同输出键。"""
        from output_options import PRESETS
        if title not in PRESETS:
            return
        selected = set(PRESETS[title]) | self._required
        for key, check in self._checks.items():
            check.blockSignals(True)
            check.setChecked(key in selected)
            check.blockSignals(False)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 selected_outputs。
    def selected_outputs(self):
        """按原引擎定义顺序返回已选输出键。"""
        return [key for key, check in self._checks.items() if check.isChecked()]
