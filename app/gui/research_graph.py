"""Connect existing scientific tasks through the shared workflow graph."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor, QPainter, QPen
from PySide6.QtWidgets import QGraphicsEllipseItem, QGraphicsView

from .workflow_graph import WorkflowGraphCanvas, WorkflowNodeItem


class _OutputPort(QGraphicsEllipseItem):
    def __init__(self, node):
        super().__init__(-6, -6, 12, 12, node)
        self.setPos(node.rect().right(), node.rect().center().y())
        self.setBrush(QBrush(QColor("#1976D2")))
        self.setPen(QPen(QColor("#ffffff"), 1.5))
        self.setCursor(Qt.CrossCursor)
        self.setToolTip("拖到另一个任务，选择要绑定的输入")
        self.setZValue(2)


class ResearchGraphView(QGraphicsView):
    connectionRequested = Signal(str, str)
    editRequested = Signal(str)

    def __init__(self, parent=None):
        canvas = WorkflowGraphCanvas()
        super().__init__(canvas, parent)
        self.canvas = canvas
        canvas.setParent(self)
        self.port = None
        self.guide = None
        self.setRenderHint(QPainter.Antialiasing)
        self.setMinimumHeight(340)
        self.setAccessibleName("科研任务依赖图")

    def load(self, definition):
        self._clear_drag()
        positions = {key: node.pos() for key, node in self.canvas.node_items.items()}
        selected = self.selected_node()
        if definition is None:
            self.canvas.clear()
            self.canvas.definition = None
            self.canvas.node_items = {}
            self.canvas.edge_items = []
            return
        self.canvas.load_definition(definition)
        for key, node in self.canvas.node_items.items():
            _OutputPort(node)
            if key in positions:
                node.setPos(positions[key])
            node.setSelected(key == selected)
        self.canvas.redraw_edges()
        self.canvas.setSceneRect(self.canvas.itemsBoundingRect().adjusted(-30, -30, 30, 30))

    def selected_node(self):
        return next((item.node_id for item in self.canvas.selectedItems() if isinstance(item, WorkflowNodeItem)), "")

    def _clear_drag(self):
        if self.guide is not None:
            self.canvas.removeItem(self.guide)
        self.port = self.guide = None

    def mousePressEvent(self, event):
        point = event.position().toPoint()
        item = self.itemAt(point)
        if event.button() == Qt.LeftButton and isinstance(item, _OutputPort):
            self.port = item
            start = self.port.scenePos()
            self.guide = self.canvas.addLine(start.x(), start.y(), start.x(), start.y(), QPen(QColor("#1976D2"), 2, Qt.DashLine))
            self.guide.setZValue(-1)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        item = self.itemAt(event.position().toPoint())
        while item is not None and not isinstance(item, WorkflowNodeItem):
            item = item.parentItem()
        if item is not None and event.button() == Qt.LeftButton:
            self.editRequested.emit(item.node_id)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event):
        if self.port is None:
            super().mouseMoveEvent(event)
            return
        start = self.port.scenePos()
        end = self.mapToScene(event.position().toPoint())
        self.guide.setLine(start.x(), start.y(), end.x(), end.y())
        event.accept()

    def mouseReleaseEvent(self, event):
        if self.port is None:
            super().mouseReleaseEvent(event)
            return
        source = self.port.parentItem().node_id
        self._clear_drag()
        node = self.itemAt(event.position().toPoint())
        while node is not None and not isinstance(node, WorkflowNodeItem):
            node = node.parentItem()
        if node is not None and node.node_id != source:
            self.connectionRequested.emit(source, node.node_id)
        event.accept()
