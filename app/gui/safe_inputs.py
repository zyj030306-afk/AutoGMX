"""Shared Qt input controls."""

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
from PySide6.QtWidgets import QComboBox, QDoubleSpinBox, QLineEdit, QSpinBox


class StructurePathEdit(QLineEdit):
    """Turn a file-manager drop into the same selection as a file dialog."""

    file_dropped = Signal(str)
    suffixes = (".pdb", ".gro", ".mol2", ".sdf")

    def __init__(self, suffixes: tuple[str, ...] | None = None) -> None:
        super().__init__()
        if suffixes is not None:
            self.suffixes = suffixes
        self.setAcceptDrops(True)

    def _structure_from_drag(self, event: QDropEvent) -> Path | None:
        if self.isReadOnly() or not (event.possibleActions() & Qt.CopyAction):
            return None
        urls = event.mimeData().urls()
        if len(urls) != 1 or not urls[0].isLocalFile():
            return None
        path = Path(urls[0].toLocalFile())
        if path.is_absolute() and path.name.lower().endswith(self.suffixes):
            return path
        return None

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        if not event.mimeData().hasUrls():
            super().dragEnterEvent(event)
        elif self._structure_from_drag(event) is not None:
            event.setDropAction(Qt.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            self.dragEnterEvent(event)
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        if not event.mimeData().hasUrls():
            super().dropEvent(event)
            return
        path = self._structure_from_drag(event)
        if path is None or not path.is_file():
            event.ignore()
            return
        event.setDropAction(Qt.CopyAction)
        event.accept()
        self.file_dropped.emit(str(path))


class WheelSafeSpinBox(QSpinBox):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def wheelEvent(self, event):
        event.ignore()


class WheelSafeDoubleSpinBox(QDoubleSpinBox):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def wheelEvent(self, event):
        event.ignore()


class WheelSafeComboBox(QComboBox):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def wheelEvent(self, event):
        event.ignore()
