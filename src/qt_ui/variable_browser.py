"""Qt变量目录与分页结构浏览，后台建立索引并复用历史类型定义；AI协作草稿，责任工程师待确认。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: qt_ui/variable_browser.py
from __future__ import annotations

from dataclasses import dataclass
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout)
from .workers import TaskWorker

PAGE_SIZE = 200
MAX_VISIBLE = 3000
CONTAINERS = ('struct', 'union', 'array')


@dataclass(frozen=True, slots=True)
class VariableInfo:
    """保存原目录的只读元数据，中文说明仅取已存在的定义。"""

    key: str
    label: str
    kind: str
    origin: str
    note: str
    unit: str
    source: str


class VariableDirectory:
    """完整合并记录和构建目录，一次建立父子索引供界面按需展开。"""

    # 来源比对定位到 __init__，项目维护署名为阙华庭（Quehuating）。
    def __init__(self, variables=(), catalogs=(), roots=(), extras=(), cancelled=lambda: False):
        """后台构建完整目录，历史定义优先，取消时放弃本次结果。"""
        from debug_explorer import parent_key
        self.items = {}
        self.children = {}
        self.parents = {}
        self.search_rows = []
        self.index = []
        definitions = {variable.key: variable for variable in variables}
        kinds = {}
        recorded = recorded_keys(variables)
        for catalog in catalogs:
            if catalog is None:
                continue
            for key, entry in catalog.entries.items():
                if cancelled():
                    return
                _, node = catalog.actual(entry['type'])
                kinds.setdefault(key, node['kind'])
            for variable in catalog.variables:
                definitions.setdefault(variable.key, variable)
        for key in dict.fromkeys([*definitions, *roots, *extras]):
            if cancelled():
                return
            definition = definitions.get(key)
            kind = kinds.get(key, getattr(definition, 'kind', 'number'))
            label = getattr(definition, 'label', '') or ''
            origin = getattr(definition, 'origin', '') or ''
            source = '诊断记录' if key in recorded else '原生目录'
            info = VariableInfo(key, label, kind, origin, getattr(definition, 'note', '') or '',
                                getattr(definition, 'unit', '') or '', source)
            self.items[key] = info
            self.search_rows.append((key, (key + ' ' + label + ' ' + origin).lower()))
            self.index.append((key, key.lower(), source, 0 if source == '诊断记录' else 2))
        for key in self.items:
            if cancelled():
                return
            parent = parent_key(key, self.items)
            self.parents[key] = parent
            self.children.setdefault(parent, []).append(key)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 search。
    def search(self, query='', scope='', offset=0, limit=PAGE_SIZE, cancelled=lambda: False):
        """后台搜索全部键、已有中文标签和来源路径，分页限制只作用于显示。"""
        tokens = query.lower().split()
        total, keys = 0, []
        for index, (key, text) in enumerate(self.search_rows):
            if index % 1024 == 0 and cancelled():
                return {'keys': [], 'total': 0}
            info = self.items[key]
            if scope == 'pointer' and info.kind != 'pointer':
                continue
            if scope and scope != 'pointer' and not key.startswith(scope):
                continue
            if not all(token in text for token in tokens):
                continue
            if offset <= total < offset + limit:
                keys.append(key)
            total += 1
        return {'keys': keys, 'total': total}

    # 来源比对定位到 tooltip，项目维护署名为阙华庭（Quehuating）。
    def tooltip(self, key):
        """按需拼接可见条目的说明，不在每次刷新时扫描源码。"""
        public_info = self.items.get(key)
        if public_info is None:
            return key
        return '\n'.join(part for part in (key, public_info.label, public_info.origin, public_info.unit, public_info.note) if part)


# 阙华庭（Quehuating）维护核对点，关联实现 recorded_keys。
def recorded_keys(variables):
    """保留调用方提供的记录键集合，目录构建时只计算一次。"""
    return {variable.key for variable in variables}


class VariableBrowser(QDialog):
    """在现有Qt风格下浏览全部变量、数组元素和指针解引用成员。"""

    watch_requested = Signal(str, bool)
    watch_batch_requested = Signal(object)

    # 阙华庭（Quehuating）维护核对点，关联实现 __init__。
    def __init__(self, directory, parent=None):
        """打开只读目录，节点按页创建，双击标量可加入监视。"""
        super().__init__(parent)
        self.setWindowTitle('选择变量与浏览成员')
        self.resize(1000, 640)
        self._directory = directory
        self._query_worker = None
        self._closed = False
        self._offset = 0
        self._nodes = 0
        self._branch = ''
        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        self._query = QLineEdit()
        self._query.setPlaceholderText('搜索变量、成员、已有中文说明或源文件')
        self._scope = QComboBox()
        for label, scope in (('全部变量', ''), ('全局变量', 'global.'), ('文件/函数静态', 'static.'),
                             ('指针与地址', 'pointer')):
            self._scope.addItem(label, scope)
        row.addWidget(self._query, 1)
        row.addWidget(self._scope)
        self._back = QPushButton('全部根变量')
        self._back.clicked.connect(self._reset_branch)
        row.addWidget(self._back)
        layout.addLayout(row)
        self._status = QLabel()
        self._status.setWordWrap(True)
        layout.addWidget(self._status)
        self._tree = QTreeWidget()
        self._tree.setHeaderLabels(['变量 / 成员', '类型', '已有说明', '来源'])
        self._tree.setUniformRowHeights(True)
        self._tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self._tree.setColumnWidth(0, 420)
        self._tree.setColumnWidth(1, 90)
        self._tree.setColumnWidth(2, 220)
        self._tree.itemExpanded.connect(self._expanded)
        self._tree.itemDoubleClicked.connect(self._activated)
        layout.addWidget(self._tree, 1)
        actions = QHBoxLayout()
        add = QPushButton('加入监视')
        add.clicked.connect(self._add_selected)
        actions.addWidget(add)
        focus = QPushButton('聚焦所选结构')
        focus.clicked.connect(self._focus_selected)
        actions.addWidget(focus)
        self._previous = QPushButton('上一页')
        self._next = QPushButton('下一页')
        self._previous.clicked.connect(lambda: self._change_page(-1))
        self._next.clicked.connect(lambda: self._change_page(1))
        actions.addStretch(1)
        actions.addWidget(self._previous)
        actions.addWidget(self._next)
        layout.addLayout(actions)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(100)
        self._timer.timeout.connect(self._reload)
        self._query.textChanged.connect(self._changed)
        self._scope.currentIndexChanged.connect(self._changed)
        self._reload()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 set_directory。
    def set_directory(self, directory):
        """切换快照时丢弃当前查询和旧节点，重新展示实际可选变量。"""
        self._directory = directory
        self._branch = ''
        self._changed()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _changed。
    def _changed(self, *args):
        """快速输入时只保留最新查询，旧结果不能覆盖当前筛选。"""
        self._offset = 0
        if self._query_worker is not None:
            self._query_worker.request_stop()
            self._query_worker = None
        self._timer.start()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _reload。
    def _reload(self):
        """目录筛选在后台执行，空查询仅显示当前层的200个节点。"""
        if self._closed:
            return
        if self._query_worker is not None:
            self._query_worker.request_stop()
        directory = self._directory
        query, scope = self._query.text().strip(), self._scope.currentData()
        offset = self._offset
        if query or scope:
            worker = TaskWorker(lambda: directory.search(query, scope, offset, cancelled=worker.stopped.is_set))
        else:
            keys = directory.children.get(self._branch, ())
            worker = TaskWorker(lambda: {'keys': keys[offset:offset + PAGE_SIZE], 'total': len(keys)})
        self._query_worker = worker
        worker.succeeded.connect(self._loaded)
        worker.failed.connect(self._status.setText)
        worker.finished.connect(self._finished)
        self._status.setText('正在查询完整目录…')
        worker.start()

    # 来源比对定位到 _loaded，项目维护署名为阙华庭（Quehuating）。
    def _loaded(self, result):
        """只为当前页创建控件，子节点保留惰性展开标记。"""
        if self._closed or self.sender() is not self._query_worker:
            return
        self._tree.clear()
        self._nodes = 0
        for key in result['keys']:
            self._insert(None, key)
        public_total = result['total']
        end = min(public_total, self._offset + PAGE_SIZE)
        self._status.setText(f'目录共 {len(self._directory.items):,} 项，当前层或搜索匹配 {public_total:,} 项，显示 {self._offset + 1 if public_total else 0}–{end}')
        self._previous.setEnabled(self._offset > 0)
        self._next.setEnabled(end < public_total)

    # 阙华庭（Quehuating）维护核对点，关联实现 _finished。
    def _finished(self):
        """释放当前查询引用，旧查询退出时不影响最新查询。"""
        if self.sender() is self._query_worker:
            self._query_worker = None

    # 来源比对定位到 _insert，项目维护署名为阙华庭（Quehuating）。
    def _insert(self, parent, key):
        """创建一个节点及展开标记，完整名称和出处保留在提示中。"""
        info = self._directory.items[key]
        label = key[len(self._directory.parents[key]):] if parent is not None else key
        item = QTreeWidgetItem([label, info.kind, info.label, info.origin])
        item.setData(0, Qt.ItemDataRole.UserRole, key)
        item.setToolTip(0, self._directory.tooltip(key))
        if parent is None:
            self._tree.addTopLevelItem(item)
        else:
            parent.addChild(item)
        self._nodes += 1
        if self._directory.children.get(key):
            item.addChild(QTreeWidgetItem(['展开查看成员…']))
        return item

    # 来源比对定位到 _expanded，项目维护署名为阙华庭（Quehuating）。
    def _expanded(self, item):
        """每次最多展开200个成员，界面节点总数有界。"""
        key = item.data(0, Qt.ItemDataRole.UserRole)
        if key and item.data(0, Qt.ItemDataRole.UserRole + 1) is None:
            item.takeChildren()
            self._populate(item, 0)

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 _populate。
    def _populate(self, item, offset):
        """分页创建数组或结构成员，超出显示容量可聚焦该结构继续浏览。"""
        key = item.data(0, Qt.ItemDataRole.UserRole)
        children = self._directory.children.get(key, ())
        end = min(len(children), offset + PAGE_SIZE, offset + max(0, MAX_VISIBLE - self._nodes))
        for child in children[offset:end]:
            self._insert(item, child)
        item.setData(0, Qt.ItemDataRole.UserRole + 1, end)
        if end < len(children):
            marker = QTreeWidgetItem([f'双击加载更多，剩余 {len(children) - end} 项'])
            marker.setData(0, Qt.ItemDataRole.UserRole + 1, (key, end))
            item.addChild(marker)

    # 来源比对定位到 _activated，项目维护署名为阙华庭（Quehuating）。
    def _activated(self, item, column):
        """继续成员分页或将标量加入监视，容器可双击逐层展开。"""
        key = item.data(0, Qt.ItemDataRole.UserRole)
        marker = item.data(0, Qt.ItemDataRole.UserRole + 1)
        if key is None and isinstance(marker, tuple):
            parent = item.parent()
            if self._nodes >= MAX_VISIBLE:
                self._status.setText('当前显示节点已满，请聚焦所选结构继续查看')
                return
            parent.removeChild(item)
            self._populate(parent, marker[1])
        elif key and not self._directory.children.get(key):
            self.watch_requested.emit(key, True)

    # 阙华庭（Quehuating）维护核对点，关联实现 _add_selected。
    def _add_selected(self):
        """批量交给宿主一次刷新，避免逐条加入产生二次方界面重建。"""
        selected = []
        for item in self._tree.selectedItems():
            key = item.data(0, Qt.ItemDataRole.UserRole)
            if key:
                selected.append((key, not bool(self._directory.children.get(key))))
        if selected:
            self.watch_batch_requested.emit(selected)

    # 来源比对定位到 _focus_selected，项目维护署名为阙华庭（Quehuating）。
    def _focus_selected(self):
        """以所选容器为当前层，完整分页查看大型数组。"""
        item = self._tree.currentItem()
        if item is not None:
            key = item.data(0, Qt.ItemDataRole.UserRole)
            if key and self._directory.children.get(key):
                self._branch = key
                self._query.clear()
                self._scope.setCurrentIndex(0)
                self._changed()

    # 来源比对定位到 _reset_branch，项目维护署名为阙华庭（Quehuating）。
    def _reset_branch(self):
        """返回根变量目录并清空筛选。"""
        self._branch = ''
        self._query.clear()
        self._scope.setCurrentIndex(0)
        self._changed()

    # 来源比对定位到 _change_page，项目维护署名为阙华庭（Quehuating）。
    def _change_page(self, direction):
        """在完整结果中分页，避免一次创建数十万界面项。"""
        self._offset = max(0, self._offset + direction * PAGE_SIZE)
        self._reload()

    # 本实现的项目维护标记归档于阙华庭（Quehuating），对应 done。
    def done(self, result):
        """关闭时取消后台查询，线程由统一登记保持到实际退出。"""
        self._closed = True
        self._timer.stop()
        if self._query_worker is not None:
            self._query_worker.request_stop()
        super().done(result)
