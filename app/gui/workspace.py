"""Presentation components for the native Qt workspaces."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup, QFrame, QGridLayout, QLabel, QPushButton, QScrollArea,
    QSizePolicy, QTabWidget, QVBoxLayout, QWidget,
)


def scrollable(widget: QWidget) -> QScrollArea:
    scroll = QScrollArea()
    scroll.setFrameStyle(QFrame.NoFrame)
    scroll.setWidgetResizable(True)
    scroll.setWidget(widget)
    return scroll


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

    def scroll_for(self, key: str) -> QScrollArea:
        return self.widget(self._indices[key])

    def current_key(self) -> str:
        return next((key for key, index in self._indices.items() if index == self.currentIndex()), "")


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
        label = QLabel("AutoGMX")
        label.setObjectName("NavigationBrand")
        self._layout.addWidget(label)
        self._layout.addSpacing(8)
        self._layout.addStretch()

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
