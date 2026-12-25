import traceback

from qgis.PyQt import sip
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (QAction, QComboBox, QDialog, QDoubleSpinBox, QHBoxLayout,
                                 QLabel, QWidget)
from qgis.core import Qgis, QgsLayoutItemMap, QgsLayoutPoint, QgsMessageLog
from qgis.gui import QgsLayoutViewTool


def millimeters(value, maximum):
    spin = QDoubleSpinBox()
    spin.setRange(0, maximum)
    spin.setDecimals(2)
    spin.setValue(value)
    spin.setSuffix(" мм")
    return spin


class PositionDialog(QDialog):
    def add_position(self, form, box):
        self.mode = QComboBox()
        self.mode.addItems(["Щелчком на листе", "Координатами от левого верхнего угла"])
        form.addRow("Точка вставки", self.mode)
        self.position = QWidget()
        coords = QHBoxLayout(self.position)
        coords.setContentsMargins(0, 0, 0, 0)
        self.page = QComboBox()
        self.x = millimeters(10, 100000)
        self.y = millimeters(10, 100000)
        for text, widget in [("Лист", self.page), ("X", self.x), ("Y", self.y)]:
            coords.addWidget(QLabel(text))
            coords.addWidget(widget, 1)
        box.addWidget(self.position)
        self.position.hide()
        self.mode.currentIndexChanged.connect(lambda index: self.position.setVisible(index == 1))

    def coordinates(self):
        if self.mode.currentIndex() == 0:
            return None
        pages = self.selected_layout().pageCollection()
        page = pages.page(self.page.currentIndex())
        point = pages.pagePositionToLayoutPosition(
            self.page.currentIndex(), QgsLayoutPoint(self.x.value(), self.y.value()))
        if pages.pageAtPoint(point) != page:
            raise ValueError("Координаты выходят за пределы выбранного листа.")
        return point


class PlacementTool(QgsLayoutViewTool):
    def __init__(self, designer, title, prompt):
        view = designer.view()
        super().__init__(view, title)
        self.title = title
        self.prompt = prompt
        self.setCursor(Qt.CrossCursor)
        self.designer = designer
        self.print_layout = designer.masterLayout()
        self.previous = view.tool()
        self.notice = None

    def activate(self):
        super().activate()
        bar = self.designer.messageBar()
        self.notice = bar.createMessage(self.prompt + " Правая кнопка или Esc — отменить.")
        bar.pushWidget(self.notice, Qgis.Info, 0)
        self.view().setFocus()

    def deactivate(self):
        if self.notice is not None and not sip.isdeleted(self.notice):
            self.designer.messageBar().popWidget(self.notice)
        self.notice = None
        super().deactivate()

    def stop(self):
        if self.view().tool() != self:
            return
        if self.previous is not None and not sip.isdeleted(self.previous):
            self.view().setTool(self.previous)
        else:
            self.view().unsetTool(self)

    def layoutPressEvent(self, event):
        event.accept()

    def layoutReleaseEvent(self, event):
        event.accept()
        if event.button() == Qt.RightButton:
            self.stop()
        elif event.button() == Qt.LeftButton:
            self.place(event.layoutPoint())

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.stop()
            event.accept()
        else:
            super().keyPressEvent(event)

    def place(self, point):
        bar = self.designer.messageBar()
        try:
            first, message = self.insert(point)
        except ValueError as exc:
            if self.view().tool() != self:
                self.view().setTool(self)
            bar.pushWarning(self.title, str(exc))
            return
        except Exception as exc:
            self.stop()
            QgsMessageLog.logMessage(traceback.format_exc(), self.title, Qgis.Critical)
            bar.pushCritical(self.title, str(exc))
            return
        self.stop()
        view = self.view()
        # QGIS 3.44 has no designer.activateTool enum for selection.
        select = self.designer.window().findChild(QAction, "mActionSelectMoveItem")
        if select is not None:
            select.trigger()
        view.deselectAll()
        if isinstance(first, QgsLayoutItemMap):
            self.designer.selectItems([first])
        view.ensureVisible(first)
        bar.pushSuccess(self.title, message)
