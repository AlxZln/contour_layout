import traceback

from qgis.PyQt import sip
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import QAction
from qgis.core import Qgis, QgsMessageLog
from qgis.gui import QgsLayoutViewTool

from .legend import insert_legends
from .legend_dialog import LEGEND_TITLE


class LegendTool(QgsLayoutViewTool):
    def __init__(self, designer, map_item, entries, gap):
        view = designer.view()
        super().__init__(view, LEGEND_TITLE)
        self.setCursor(Qt.CrossCursor)
        self.designer = designer
        self.print_layout = designer.masterLayout()
        self.map_item = map_item
        self.entries = entries
        self.gap = gap
        self.previous = view.tool()
        self.notice = None

    def activate(self):
        super().activate()
        bar = self.designer.messageBar()
        self.notice = bar.createMessage(
            "Щёлкните на листе в левом верхнем углу будущей легенды. "
            "Правая кнопка или Esc — отменить."
        )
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
        if (sip.isdeleted(self.map_item) or sip.isdeleted(self.print_layout)
                or self.print_layout.itemByUuid(self.map_item.uuid()) is None):
            self.stop()
            bar.pushWarning(LEGEND_TITLE, "Выбранная карта удалена.")
            return
        try:
            legends = insert_legends(self.map_item, self.entries, point, self.gap)
        except ValueError as exc:
            if self.view().tool() != self:
                self.view().setTool(self)
            bar.pushWarning(LEGEND_TITLE, str(exc))
            return
        except Exception as exc:
            self.stop()
            QgsMessageLog.logMessage(traceback.format_exc(), LEGEND_TITLE, Qgis.Critical)
            bar.pushCritical(LEGEND_TITLE, str(exc))
            return
        self.stop()
        view = self.view()
        # QGIS 3.44 has no designer.activateTool enum for selection.
        select = self.designer.window().findChild(QAction, "mActionSelectMoveItem")
        if select is not None:
            select.trigger()
        view.deselectAll()
        view.ensureVisible(legends[0])
        bar.pushSuccess("Добавлено легенд", str(len(legends)))
