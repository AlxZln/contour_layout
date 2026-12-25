import os
import traceback

from qgis.PyQt import sip
from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor, QIcon
from qgis.PyQt.QtWidgets import QAction, QMenu, QToolButton
from qgis.core import (
    Qgis, QgsCsException, QgsGeometry, QgsMessageLog, QgsPointLocator,
    QgsPrintLayout, QgsProject, QgsVectorLayer,
)
from qgis.gui import QgsMapTool, QgsRubberBand, QgsSnapIndicator

from .layout import create_layout, selected_geometry, validate_polygon
from .legend_dialog import LEGEND_TITLE, LegendDialog
from .legend_tool import LegendTool


TITLE = "Макет по контуру"


class DrawContour(QgsMapTool):
    completed = pyqtSignal(QgsGeometry)
    canceled = pyqtSignal()

    def __init__(self, canvas):
        super().__init__(canvas)
        self.setCursor(Qt.CrossCursor)
        self.points = []
        self.band = QgsRubberBand(canvas, Qgis.GeometryType.Polygon)
        self.band.setStrokeColor(QColor("#007768"))
        self.band.setFillColor(QColor(0, 164, 138, 50))
        self.band.setWidth(2)
        self.indicator = QgsSnapIndicator(canvas)

    def deactivate(self):
        self.points.clear()
        self.band.reset(Qgis.GeometryType.Polygon)
        self.indicator.setMatch(QgsPointLocator.Match())
        self.messageDiscarded.emit()
        super().deactivate()

    def show_help(self):
        self.messageEmitted.emit(
            "Левая кнопка — добавить вершину, правая или Enter — завершить, "
            "Backspace — убрать вершину, Esc — отменить.", Qgis.Info
        )

    def canvasMoveEvent(self, event):
        point = event.snapPoint()
        self.indicator.setMatch(event.mapPointMatch())
        if self.points:
            self.band.movePoint(point)

    def canvasReleaseEvent(self, event):
        if event.button() == Qt.RightButton:
            self.finish()
        elif event.button() == Qt.LeftButton:
            point = event.snapPoint()
            if self.points and point == self.points[-1]:
                return
            self.points.append(point)
            self.redraw()

    def redraw(self):
        self.band.reset(Qgis.GeometryType.Polygon)
        for point in self.points:
            self.band.addPoint(point, False)
        if self.points:
            # Keep a trailing vertex for the moving cursor.
            self.band.addPoint(self.points[-1])

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.canceled.emit()
        elif event.key() in (Qt.Key_Backspace, Qt.Key_Delete):
            if self.points:
                self.points.pop()
                self.redraw()
        elif event.key() in (Qt.Key_Enter, Qt.Key_Return):
            self.finish()
        else:
            super().keyPressEvent(event)
            return
        event.accept()

    def finish(self):
        ring = list(self.points)
        if len(ring) < 3:
            self.messageEmitted.emit("Укажите хотя бы три вершины.", Qgis.Warning)
            return
        if ring[-1] != ring[0]:
            ring.append(ring[0])
        geometry = QgsGeometry.fromPolygonXY([ring])
        try:
            validate_polygon(geometry)
        except ValueError as exc:
            self.messageEmitted.emit(str(exc) + " Backspace — убрать вершину.", Qgis.Warning)
            return
        self.completed.emit(geometry)


class ContourLayout:
    def __init__(self, iface):
        self.iface = iface
        self.canvas = iface.mapCanvas()
        self.previous = None
        self.placement = None

    def initGui(self):
        self.tool = DrawContour(self.canvas)
        self.tool.completed.connect(self.from_drawing)
        self.tool.canceled.connect(self.stop_drawing)
        self.canvas.destinationCrsChanged.connect(self.stop_drawing)
        QgsProject.instance().cleared.connect(self.stop_drawing)
        icon = QIcon(os.path.join(os.path.dirname(__file__), "icon.svg"))
        self.button = QToolButton()
        self.button.setObjectName("ContourLayoutButton")
        self.button.setAccessibleName(TITLE)
        self.button.setAutoRaise(True)
        self.button.setIcon(icon)
        self.button.setToolTip(
            TITLE + " — использовать выделение активного слоя или нарисовать контур"
        )
        self.button.setPopupMode(QToolButton.MenuButtonPopup)
        self.button.clicked.connect(self.run)
        menu = QMenu(self.button)
        self.actions = []
        for label, slot in [
            ("Создать по выделенным полигонам", self.from_selection),
            ("Нарисовать контур на карте", self.start_drawing),
        ]:
            action = QAction(icon, label, self.button)
            action.triggered.connect(slot)
            menu.addAction(action)
            self.iface.addPluginToMenu(TITLE, action)
            self.actions.append(action)
        self.button.setMenu(menu)
        self.toolbar_action = self.iface.addToolBarWidget(self.button)
        self.legend_icon = QIcon(os.path.join(os.path.dirname(__file__), "legend.svg"))
        self.legend_action = QAction(self.legend_icon, LEGEND_TITLE, self.iface.mainWindow())
        self.legend_action.triggered.connect(lambda: self.show_legends())
        self.iface.addToolBarIcon(self.legend_action)
        self.iface.addPluginToMenu(TITLE, self.legend_action)
        self.iface.layoutDesignerOpened.connect(self.add_designer_action)
        for designer in self.iface.openLayoutDesigners():
            self.add_designer_action(designer)

    def add_designer_action(self, designer):
        if not isinstance(designer.masterLayout(), QgsPrintLayout):
            return
        toolbar = designer.layoutToolbar()
        action = toolbar.addAction(self.legend_icon, LEGEND_TITLE)
        action.setObjectName("ContourSeparateLegends")
        action.triggered.connect(lambda: self.show_legends(designer))

    def stop_placement(self):
        if self.placement is not None and not sip.isdeleted(self.placement):
            self.placement.stop()
            self.placement.deleteLater()
        self.placement = None

    def show_legends(self, current=None):
        self.stop_placement()
        self.stop_drawing()
        project = QgsProject.instance()
        if not project.layoutManager().printLayouts():
            self.iface.messageBar().pushWarning(LEGEND_TITLE, "Сначала создайте макет с картой.")
            return
        parent = current.window() if current else self.iface.mainWindow()
        dialog = LegendDialog(project, parent, current.masterLayout() if current else None)
        try:
            while dialog.exec_():
                try:
                    point = dialog.coordinates()
                except ValueError as exc:
                    dialog.count.setText(str(exc))
                    continue
                layout = dialog.selected_layout()
                designer = current
                if current is None or current.masterLayout().name() != layout.name():
                    designer = self.iface.openLayoutDesigner(layout)
                self.placement = LegendTool(designer, dialog.selected_map(),
                                            dialog.selected_entries(), dialog.gap.value())
                if point is None:
                    designer.view().setTool(self.placement)
                else:
                    self.placement.place(point)
                break
        finally:
            dialog.deleteLater()

    def unload(self):
        self.stop_placement()
        self.iface.layoutDesignerOpened.disconnect(self.add_designer_action)
        for designer in self.iface.openLayoutDesigners():
            toolbar = designer.layoutToolbar()
            for action in toolbar.actions():
                if action.objectName() == "ContourSeparateLegends":
                    toolbar.removeAction(action)
                    action.deleteLater()
        self.iface.removePluginMenu(TITLE, self.legend_action)
        self.iface.removeToolBarIcon(self.legend_action)
        self.legend_action.deleteLater()
        self.canvas.destinationCrsChanged.disconnect(self.stop_drawing)
        QgsProject.instance().cleared.disconnect(self.stop_drawing)
        self.stop_drawing()
        self.canvas.scene().removeItem(self.tool.band)
        self.tool.deleteLater()
        for action in self.actions:
            self.iface.removePluginMenu(TITLE, action)
        self.iface.removeToolBarIcon(self.toolbar_action)
        self.toolbar_action.deleteLater()

    def run(self):
        layer = self.iface.activeLayer()
        if (isinstance(layer, QgsVectorLayer)
                and layer.geometryType() == Qgis.GeometryType.Polygon
                and layer.selectedFeatureCount()):
            self.from_selection()
        else:
            self.start_drawing()

    def start_drawing(self):
        if self.canvas.mapTool() != self.tool:
            self.previous = self.canvas.mapTool()
            self.canvas.setMapTool(self.tool)
        self.tool.show_help()

    def stop_drawing(self):
        if self.canvas.mapTool() == self.tool:
            if self.previous is not None and not sip.isdeleted(self.previous):
                self.canvas.setMapTool(self.previous)
            else:
                self.canvas.unsetMapTool(self.tool)
            self.previous = None

    def from_drawing(self, geometry):
        self.stop_drawing()
        self.build(geometry)

    def from_selection(self):
        self.stop_drawing()
        self.build()

    def build(self, geometry=None):
        try:
            project = QgsProject.instance()
            crs = self.canvas.mapSettings().destinationCrs()
            if geometry is None:
                geometry = selected_geometry(self.iface.activeLayer(), crs, project)
            layout = create_layout(project, geometry, crs, self.canvas.layers())
            self.iface.openLayoutDesigner(layout)
        except (ValueError, QgsCsException) as exc:
            self.iface.messageBar().pushWarning(TITLE, str(exc))
        except Exception as exc:
            QgsMessageLog.logMessage(traceback.format_exc(), TITLE, Qgis.Critical)
            self.iface.messageBar().pushCritical(TITLE, f"Ошибка создания макета. {exc}")
