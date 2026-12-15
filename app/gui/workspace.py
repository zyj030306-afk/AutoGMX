"""Presentation components for the native Qt workspaces."""

from enum import Enum

from PySide6.QtCore import Qt
from PySide6.QtGui import QShortcut
from PySide6.QtWidgets import (
    QButtonGroup, QDialog, QFrame, QGridLayout, QLabel, QLineEdit, QListWidget, QPushButton, QScrollArea,
    QHBoxLayout, QSizePolicy, QTabWidget, QVBoxLayout, QWidget,
)


def scrollable(widget: QWidget) -> QScrollArea:
    scroll = QScrollArea()
    scroll.setFrameStyle(QFrame.NoFrame)
    scroll.setWidgetResizable(True)
    scroll.setWidget(widget)
    return scroll


class PageHeader(QWidget):
    """A page title with an optional task-oriented description."""

    def __init__(self, title: str, description: str = "") -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        heading = QLabel(title)
        heading.setObjectName("PageTitle")
        layout.addWidget(heading)
        if description:
            hint = QLabel(description)
            hint.setObjectName("Hint")
            hint.setWordWrap(True)
            layout.addWidget(hint)


class StepState(str, Enum):
    NOT_REQUIRED = "无需执行"
    NOT_STARTED = "尚未开始"
    IN_PROGRESS = "进行中"
    READY = "就绪"
    COMPLETED = "已完成"
    BLOCKED = "缺少条件"
    STALE = "需要重新验证"
    FAILED = "失败"


_STEP_MARK = {
    StepState.NOT_REQUIRED: "—", StepState.NOT_STARTED: "○",
    StepState.IN_PROGRESS: "›", StepState.READY: "●", StepState.COMPLETED: "✓",
    StepState.BLOCKED: "!", StepState.STALE: "↻", StepState.FAILED: "×",
}


class WorkflowNavigation(QFrame):
    """Select views on the existing tab widget without adding a second selector."""

    def __init__(self, workspaces, steps) -> None:
        super().__init__()
        self.setObjectName("WorkflowNavigation")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)
        self.steps = {}
        self._step_states = {}
        for index, (key, label) in enumerate(steps, 1):
            button = QPushButton(f"{index}  {label}")
            button.setObjectName("WorkflowStep")
            button.setAccessibleName(f"第 {index} 步 {label}")
            button.setCheckable(True)
            button.setFocusPolicy(Qt.StrongFocus)
            button.clicked.connect(lambda _checked, value=key: self._open(workspaces, value))
            button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            self.steps[key] = button
            layout.addWidget(button, 1)
        workspaces.tabBar().hide()
        workspaces.currentChanged.connect(lambda _index: self.select(workspaces.current_key()))
        self.select(workspaces.current_key())

    def set_step_state(self, key: str, state: StepState, title: str) -> None:
        if self._step_states.get(key) == (state, title):
            return
        self._step_states[key] = state, title
        button = self.steps[key]
        button.setText(f"{_STEP_MARK[state]} {title}")
        detail = f"{title} · {state.value}"
        button.setToolTip(detail)
        button.setAccessibleName(detail)


    def _open(self, workspaces, key: str) -> None:
        workspaces.open_workspace(key)
        self.select(workspaces.current_key())

    def select(self, key: str) -> None:
        for value, button in self.steps.items():
            button.setChecked(value == key)


class ActionGrid(QGridLayout):
    """Keep related actions in a bounded number of columns."""

    def __init__(self, *buttons, columns: int = 2) -> None:
        super().__init__()
        self.setHorizontalSpacing(8)
        self.setVerticalSpacing(6)
        for index, button in enumerate(buttons):
            self.addWidget(button, index // columns, index % columns)
        for column in range(columns):
            self.setColumnStretch(column, 1)


class WorkspaceTabs(QTabWidget):
    """Keep a single instance of each content view with an independent scroll."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("WorkspaceTabs")
        self.setDocumentMode(True)
        self._indices: dict[str, int] = {}

    def add_workspace(self, key: str, title: str) -> QVBoxLayout:
        panel = QWidget()
        panel.setObjectName("WorkspaceSurface")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)
        scroll = scrollable(panel)
        scroll.setAccessibleName(title)
        self._indices[key] = self.addTab(scroll, title)
        return layout

    def open_workspace(self, key: str) -> None:
        if key in self._indices:
            self.setCurrentIndex(self._indices[key])

    def available_views(self):
        for key, index in self._indices.items():
            if self.isTabEnabled(index) and self.isTabVisible(index):
                yield key, self.tabText(index)

    def scroll_for(self, key: str) -> QScrollArea:
        return self.widget(self._indices[key])

    def current_key(self) -> str:
        return next((key for key, index in self._indices.items() if index == self.currentIndex()), "")


class WorkspaceFinder(QDialog):
    """Search visible destinations without executing workflow actions."""

    def __init__(self, parent, destinations) -> None:
        super().__init__(parent)
        self.setWindowTitle("查找功能")
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.resize(500, 410)
        layout = QVBoxLayout(self)
        self.query = QLineEdit()
        self.query.setPlaceholderText("搜索功能，例如 NVT、对接盒、RMSD")
        self.query.setClearButtonEnabled(True)
        self.results = QListWidget()
        self.results.setObjectName("WorkspaceMatches")
        self.results.setAccessibleName("匹配的功能")
        self.empty = QLabel("没有匹配的功能，请换个关键词。")
        layout.addWidget(self.query)
        layout.addWidget(self.empty)
        layout.addWidget(self.results, 1)
        hint = QLabel("↑ ↓ 选择    Enter 打开    Esc 关闭")
        hint.setObjectName("Hint")
        layout.addWidget(hint)
        self._destinations = list(destinations)
        self._matches = []
        self.query.textChanged.connect(self._filter)
        self.query.returnPressed.connect(self._choose)
        self.results.itemActivated.connect(self._choose)
        self.results.itemClicked.connect(self._choose)
        for key, direction in (("Down", 1), ("Up", -1)):
            shortcut = QShortcut(key, self.query)
            shortcut.setContext(Qt.WidgetShortcut)
            shortcut.activated.connect(lambda delta=direction: self._move(delta))
        self._filter("")

    def _filter(self, text: str) -> None:
        terms = text.casefold().split()
        self.results.clear()
        self._matches.clear()
        for title, keywords, navigate in self._destinations:
            searchable = f"{title} {keywords}".casefold()
            if all(term in searchable for term in terms):
                self.results.addItem(title)
                self._matches.append(navigate)
        self.empty.setVisible(not self._matches)
        if self._matches:
            self.results.setCurrentRow(0)

    def _move(self, delta: int) -> None:
        if self._matches:
            self.results.setCurrentRow((self.results.currentRow() + delta) % len(self._matches))

    def _choose(self, *_args) -> None:
        row = self.results.currentRow()
        if row >= 0 and self.isVisible():
            navigate = self._matches[row]
            self.accept()
            navigate()


class WorkspaceNavigation(QFrame):
    """Display navigation while keeping QTabWidget as the page selector."""

    def __init__(self, on_activate) -> None:
        super().__init__()
        self.setObjectName("WorkspaceNavigation")
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Expanding)
        self._buttons = QButtonGroup(self)
        self._buttons.idClicked.connect(on_activate)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(8, 12, 8, 10)
        self._layout.setSpacing(4)
        self._layout.addStretch()

    def add_group(self, title: str) -> None:
        label = QLabel(title)
        label.setObjectName("NavigationGroup")
        self._layout.insertWidget(self._layout.count() - 1, label)

    def set_compact(self, compact: bool) -> None:
        self.setFixedWidth(142 if compact else 208)
        self._layout.setContentsMargins(6 if compact else 12, 8, 6 if compact else 12, 8)

    def add_entry(self, index: int, label: str) -> None:
        button = QPushButton(label)
        button.setObjectName("NavigationItem")
        button.setCheckable(True)
        button.setAccessibleName(label)
        self._buttons.addButton(button, index)
        self._layout.insertWidget(self._layout.count() - 1, button)

    def select(self, index: int) -> None:
        if button := self._buttons.button(index):
            button.setChecked(True)
