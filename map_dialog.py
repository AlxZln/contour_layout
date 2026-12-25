from dataclasses import dataclass
from math import ceil, isfinite
from typing import Optional

from qgis.PyQt import sip
from qgis.PyQt.QtCore import QEvent, QPoint, QPointF, Qt
from qgis.PyQt.QtGui import QColor, QPainter, QPen, QTransform
from qgis.PyQt.QtWidgets import (
    QComboBox, QDialogButtonBox, QFormLayout, QLabel, QLineEdit, QRadioButton,
    QVBoxLayout, QWidget,
)
from qgis.core import Qgis, QgsPrintLayout
from qgis.gui import QgsScaleWidget

from .layout import insert_map, map_frame, next_layout_name, scale_at_one_mm
from .placement import PlacementTool, PositionDialog, millimeters


@dataclass(frozen=True)
class Destination:
    name: str
    layout: Optional[QgsPrintLayout] = None
    point: Optional[QPointF] = None
    width_mm: float = 0
    scale: float = 0
    manual: bool = False


class MapDialog(PositionDialog):
    AUTO, MOUSE, WIDTH, SCALE = range(4)

    def __init__(self, project, parent, selected_count, draw, canvas_scale=10000):
        super().__init__(parent)
        self.setWindowTitle("Карта по контуру")
        self.setMinimumWidth(440)
        self.manager = project.layoutManager()
        box = QVBoxLayout(self)
        source = QFormLayout()
        self.source = QComboBox()
        self.source.addItems([f"Выделенные полигоны ({selected_count})", "Нарисовать на карте"])
        self.source.model().item(0).setEnabled(bool(selected_count))
        self.source.setCurrentIndex(1 if draw or not selected_count else 0)
        source.addRow("Контур", self.source)
        box.addLayout(source)

        self.new = QRadioButton("Создать новый макет")
        self.new.setChecked(True)
        box.addWidget(self.new)
        self.name = QLineEdit(next_layout_name(project))
        self.name.setPlaceholderText("Название макета")
        self.name.selectAll()
        box.addWidget(self.name)
        self.existing = QRadioButton("Вставить карту в существующий макет")
        box.addWidget(self.existing)
        self.options = QWidget()
        options = QVBoxLayout(self.options)
        options.setContentsMargins(0, 0, 0, 0)
        fields = QFormLayout()
        options.addLayout(fields)
        self.layouts = QComboBox()
        self._layouts = sorted(self.manager.printLayouts(), key=lambda l: l.name().casefold())
        self.layouts.addItems([layout.name() for layout in self._layouts])
        self.existing.setEnabled(bool(self._layouts))
        fields.addRow("Макет", self.layouts)
        self.sizing = QComboBox()
        self.sizing.addItems(["Авто — вписать в лист", "Задать мышью по двум точкам",
                              "По ширине в миллиметрах", "По масштабу карты"])
        fields.addRow("Размер карты", self.sizing)
        self.width_mm = millimeters(100, 100000)
        self.width_mm.setMinimum(0.01)
        self.width_label = QLabel("Ширина")
        fields.addRow(self.width_label, self.width_mm)
        self.scale = QgsScaleWidget()
        self.scale.setScale(canvas_scale if canvas_scale > 0 else 10000)
        self.scale_label = QLabel("Масштаб")
        fields.addRow(self.scale_label, self.scale)
        self.add_position(fields, options)
        box.addWidget(self.options)
        self.note = QLabel()
        self.note.setWordWrap(True)
        box.addWidget(self.note)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok = buttons.button(QDialogButtonBox.Ok)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        box.addWidget(buttons)
        self.layouts.currentIndexChanged.connect(self.load_pages)
        self.existing.toggled.connect(self.update_form)
        self.sizing.currentIndexChanged.connect(self.update_form)
        self.mode.currentIndexChanged.connect(self.update_form)
        self.source.currentIndexChanged.connect(self.update_form)
        self.name.textChanged.connect(self.update_form)
        self.load_pages()
        self.name.setFocus()

    def selected_layout(self):
        index = self.layouts.currentIndex()
        return self._layouts[index] if index >= 0 else None

    def load_pages(self):
        self.page.clear()
        layout = self.selected_layout()
        if layout is not None:
            self.page.addItems([str(i + 1) for i in range(layout.pageCollection().pageCount())])
        self.update_form()

    def update_form(self):
        existing = self.existing.isChecked()
        self.name.setEnabled(not existing)
        self.options.setEnabled(existing)
        sizing = self.sizing.currentIndex()
        for label, field, mode in [(self.width_label, self.width_mm, self.WIDTH),
                                   (self.scale_label, self.scale, self.SCALE)]:
            label.setVisible(sizing == mode)
            field.setVisible(sizing == mode)
        error = ""
        if existing:
            if sizing == self.MOUSE:
                hint = ("Укажите левый верхний угол. Двигайте мышь вправо или вниз "
                        "и щёлкните для подтверждения. Пропорции сохранятся.")
            elif sizing == self.SCALE:
                hint = "Введите масштаб 1:N. Размер рамки определится по контуру и масштабу."
            else:
                hint = ("Точка вставки задаёт левый верхний угол рамки. "
                        "Карта займёт место справа и ниже с сохранением пропорций контура.")
            if not self.page.count():
                error = "В выбранном макете нет листов."
        else:
            hint = "Карта будет вписана в лист A4 с полями 10 мм."
            name = self.name.text().strip()
            if not name:
                error = "Введите название макета."
            elif self.manager.layoutByName(name) is not None:
                error = "Макет с таким названием уже есть. Измените имя или выберите существующий макет."
        if self.source.currentIndex() == 1:
            action = "Нарисовать контур"
        elif existing:
            action = ("Задать размер" if sizing == self.MOUSE else
                      "Указать точку" if self.mode.currentIndex() == 0 else "Вставить")
        else:
            action = "Создать"
        self.ok.setText(action)
        self.ok.setEnabled(not error)
        self.note.setText(error or hint)

    def accept(self):
        if self.existing.isChecked():
            try:
                point = self.coordinates()
            except ValueError as exc:
                self.note.setText(str(exc))
                return
            layout = self.selected_layout()
            sizing = self.sizing.currentIndex()
            if sizing == self.SCALE and not (isfinite(self.scale.scale()) and self.scale.scale() > 0):
                self.note.setText("Введите положительный масштаб карты.")
                return
            self.destination = Destination(
                layout.name(), layout, point,
                width_mm=self.width_mm.value() if sizing == self.WIDTH else 0,
                scale=self.scale.scale() if sizing == self.SCALE else 0,
                manual=sizing == self.MOUSE,
            )
        else:
            self.destination = Destination(self.name.text().strip())
        super().accept()


class ContourPreview(QWidget):
    """Paint only on the editor viewport. Never add a preview to the layout."""

    def __init__(self, view, geometry, manual):
        super().__init__(view.viewport())
        self.hide()
        self.manual = manual
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        # Map north is up, page Y increases down. Cache the unit-size outline
        # so moving the cursor requires no new geometry or layer rendering.
        extent = geometry.boundingBox()
        normalize = QTransform()
        normalize.scale(1 / extent.width(), -1 / extent.height())
        normalize.translate(-extent.xMinimum(), -extent.yMaximum())
        self.outline = normalize.map(geometry.constGet().asQPainterPath())
        self.outline.setFillRule(Qt.OddEvenFill)
        view.viewport().installEventFilter(self)
        view.zoomLevelChanged.connect(self.hide)

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Leave, QEvent.Hide, QEvent.WindowDeactivate,
                             QEvent.Resize, QEvent.Wheel):
            self.hide()
        return False

    def show_frame(self, rect):
        bounds = rect.toAlignedRect().adjusted(-3, -3, 3, 3).intersected(self.parentWidget().rect())
        if bounds.isEmpty():
            self.hide()
            return
        self.target = rect.translated(-bounds.x(), -bounds.y())
        self.setGeometry(bounds)
        self.show()
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        if self.manual:
            painter.setPen(QPen(QColor("#007768"), 1, Qt.DashLine))
            painter.drawRect(self.target)
        painter.translate(self.target.topLeft())
        painter.scale(self.target.width(), self.target.height())
        for color, width in [(QColor(255, 255, 255, 210), 3.5), (QColor("#007768"), 1.6)]:
            pen = QPen(color)
            pen.setWidthF(width)
            pen.setCosmetic(True)
            pen.setJoinStyle(Qt.RoundJoin)
            painter.setPen(pen)
            painter.drawPath(self.outline)
        painter.end()


class MapPlacement(PlacementTool):
    def __init__(self, designer, geometry, crs, layers, destination, sync):
        self.manual = destination.manual
        self.anchor = destination.point if self.manual else None
        self.press_pos = None
        if self.manual:
            prompt = ("Укажите левый верхний угол, затем задайте размер вторым щелчком."
                      if self.anchor is None else "Задайте размер карты мышью и щёлкните на листе.")
        else:
            prompt = "Укажите на листе левый верхний угол рамки карты."
        super().__init__(designer, "Карта по контуру", prompt)
        self.geometry = geometry
        self.crs = crs
        self.layers = layers
        self.sync = sync
        self.extent = geometry.boundingBox()
        self.unit_scale = scale_at_one_mm(self.print_layout, crs, self.extent)
        self.fixed_scale = destination.scale
        self.width_mm = (self.unit_scale / destination.scale
                         if destination.scale else destination.width_mm)
        self.preview = None

    @property
    def preview_visible(self):
        return (self.preview is not None and not sip.isdeleted(self.preview)
                and not self.preview.isHidden())

    def clear_preview(self):
        if self.preview_visible:
            self.preview.hide()
        if self.manual:
            self.view().pushStatusMessage("")

    def layoutPressEvent(self, event):
        event.accept()
        if self.manual and self.anchor is None and event.button() == Qt.LeftButton:
            point = event.layoutPoint()
            if self.print_layout.pageCollection().pageAtPoint(point) is None:
                self.designer.messageBar().pushWarning(self.title, "Укажите первую точку на листе.")
                return
            self.anchor = point
            self.press_pos = QPoint(event.pos())

    def layoutReleaseEvent(self, event):
        if self.manual and event.button() == Qt.LeftButton:
            event.accept()
            if self.anchor is None:
                return
            start, self.press_pos = self.press_pos, None
            if start is not None and not self.isClickAndDrag(start, event.pos()):
                return
        super().layoutReleaseEvent(event)

    def layoutMoveEvent(self, event):
        if self.manual and self.anchor is None:
            return
        point = event.layoutPoint()
        try:
            frame = map_frame(self.print_layout, self.extent,
                              self.anchor if self.manual else point, self.width_mm,
                              point if self.manual else None)
        except ValueError:
            self.clear_preview()
            return
        if self.preview is None or sip.isdeleted(self.preview):
            self.preview = ContourPreview(self.view(), self.geometry, self.manual)
        self.preview.show_frame(self.view().viewportTransform().mapRect(frame))
        if self.manual:
            size = self.print_layout.convertFromLayoutUnits(frame.size(), Qgis.LayoutUnit.Millimeters)
            self.view().pushStatusMessage(
                f"{size.width():.1f} × {size.height():.1f} мм    1:{self.unit_scale / size.width():.0f}")

    def deactivate(self):
        if self.preview is not None and not sip.isdeleted(self.preview):
            self.clear_preview()
            self.preview.deleteLater()
        self.preview = None
        super().deactivate()

    def insert(self, point):
        self.clear_preview()
        layers = [layer for layer in self.layers if not sip.isdeleted(layer)]
        if self.fixed_scale:
            frame = map_frame(self.print_layout, self.extent, point, 0)
            maximum = self.print_layout.convertFromLayoutUnits(
                frame.width(), Qgis.LayoutUnit.Millimeters).length()
            if self.width_mm > maximum + 1e-7:
                minimum = ceil(self.unit_scale / maximum)
                raise ValueError(f"В этой точке карта поместится при масштабе 1:{minimum} "
                                 "или мельче. Укажите точку выше или левее либо нажмите Esc.")
        item = insert_map(self.print_layout, self.geometry, self.crs, layers,
                          self.anchor if self.manual else point, self.width_mm,
                          point if self.manual else None)
        self.sync.attach(self.print_layout)
        return item, f"Добавлен элемент «{item.id()}»."
