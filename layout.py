from math import isfinite

from qgis.PyQt.QtCore import QPointF, QRectF
from qgis.PyQt.QtGui import QPainterPath, QPolygonF
from qgis.core import (
    Qgis, QgsCoordinateTransform, QgsFeatureRequest, QgsGeometry, QgsLayoutItemMap,
    QgsLayoutItemPage, QgsLayoutItemPolygon, QgsLayoutMeasurement, QgsLayoutPoint, QgsLayoutSize,
    QgsMapClippingRegion, QgsPrintLayout, QgsScaleCalculator, QgsVectorLayer,
)
from .clip_sync import remember_path


def validate_polygon(geometry):
    if (geometry.isEmpty() or geometry.type() != Qgis.GeometryType.Polygon
            or not geometry.boundingBox().isFinite() or not isfinite(geometry.area())
            or geometry.area() <= 0 or not geometry.isGeosValid()):
        raise ValueError("Нужен полигон с ненулевой площадью без самопересечений.")


def selected_geometry(layer, crs, project):
    if (not isinstance(layer, QgsVectorLayer)
            or layer.geometryType() != Qgis.GeometryType.Polygon
            or not layer.selectedFeatureCount()):
        raise ValueError("Выделите один или несколько полигонов на активном полигональном слое.")
    transform = None
    if layer.crs() != crs:
        if not (layer.crs().isValid() and crs.isValid()):
            raise ValueError("Задайте систему координат слоя и проекта.")
        transform = QgsCoordinateTransform(layer.crs(), crs, project)
    polygons = []
    for feature in layer.getSelectedFeatures(QgsFeatureRequest().setNoAttributes()):
        geometry = feature.geometry()
        geometry.convertToStraightSegment()
        if transform and geometry.transform(transform) != Qgis.GeometryOperationResult.Success:
            raise ValueError("Не удалось преобразовать координаты полигона.")
        geometry.removeDuplicateNodes()
        validate_polygon(geometry)
        polygons.append(geometry)
    if not polygons:
        raise ValueError("Не удалось прочитать выделенные полигоны.")
    return polygons[0] if len(polygons) == 1 else QgsGeometry.unaryUnion(polygons)


def _clip_nodes(map_item, geometry):
    # Qt rewinds separate rings into one fill polygon with doubled bridges.
    # This is a painter path, not a geometry for intersection operations.
    geometry = geometry.forcePolygonClockwise()
    parts = geometry.asMultiPolygon() if geometry.isMultipart() else [geometry.asPolygon()]
    path = QPainterPath()
    for part in parts:
        for ring in part:
            nodes = QPolygonF([
                map_item.mapToScene(map_item.mapToItemCoords(QPointF(p.x(), p.y())))
                for p in ring
            ])
            if len(parts) == 1 and len(part) == 1:
                return QPolygonF(list(nodes)[:-1])
            path.addPolygon(nodes)
    return path.toFillPolygon()


def next_layout_name(project):
    manager = project.layoutManager()
    number = 1
    while manager.layoutByName(f"Контур {number}") is not None:
        number += 1
    return f"Контур {number}"


def create_layout(project, geometry, crs, layers, name=None):
    manager = project.layoutManager()
    name = next_layout_name(project) if name is None else name.strip()
    if not name or manager.layoutByName(name) is not None:
        raise ValueError("Введите незанятое название макета.")
    layout = QgsPrintLayout(project)
    layout.initializeDefaults()
    layout.setName(name)
    extent = geometry.boundingBox()
    page = layout.pageCollection().page(0)
    page.setPageSize("A4", QgsLayoutItemPage.Landscape if extent.width() > extent.height()
                     else QgsLayoutItemPage.Portrait)
    frame = page.mapRectToScene(page.rect()).adjusted(10, 10, -10, -10)
    item = _add_map(layout, geometry, crs, layers, frame.topLeft(), frame.width(), frame.height())
    layout.setReferenceMap(item)
    layout.undoStack().stack().clear()
    if not manager.addLayout(layout):
        raise ValueError("QGIS не удалось добавить макет в проект.")
    return layout


def scale_at_one_mm(layout, crs, extent):
    # 25.4 dpi means one physical pixel per millimeter, as for layout maps.
    calculator = QgsScaleCalculator(25.4, crs.mapUnits())
    calculator.setMethod(layout.project().scaleMethod())
    return calculator.calculate(extent, 1.0)


def map_frame(layout, extent, origin, width_mm, corner=None):
    page = layout.pageCollection().pageAtPoint(origin)
    if page is None:
        raise ValueError("Укажите левый верхний угол карты внутри листа.")
    bounds = page.mapRectToScene(page.rect())
    available_w = bounds.right() - origin.x()
    available_h = bounds.bottom() - origin.y()
    if extent.isEmpty():
        raise ValueError("Контур пуст.")
    ratio = extent.width() / extent.height()
    width = (layout.convertToLayoutUnits(QgsLayoutMeasurement(width_mm))
             if width_mm else min(available_w, available_h * ratio))
    if corner is not None:
        # Either axis can drive the size. Keep the first corner fixed and
        # constrain both dimensions to the page and the contour's aspect ratio.
        delta = corner - origin
        width = min(width, max(delta.x(), delta.y() * ratio))
        if width <= 0:
            raise ValueError("Укажите вторую точку правее или ниже первой.")
    height = width / ratio
    if min(width, height) <= 0 or width > available_w + 1e-7 or height > available_h + 1e-7:
        raise ValueError("Карта не помещается на листе. Укажите точку выше или левее "
                         "либо уменьшите ширину.")
    return QRectF(origin.x(), origin.y(), width, height)


def insert_map(layout, geometry, crs, layers, origin, width_mm=0, corner=None):
    frame = map_frame(layout, geometry.boundingBox(), origin, width_mm, corner)
    return _add_map(layout, geometry, crs, layers, origin, frame.width(), frame.height())


def _add_map(layout, geometry, crs, layers, origin, width, height):
    validate_polygon(geometry)
    if not layers:
        raise ValueError("Включите видимость хотя бы одного слоя на карте.")
    reference = layout.referenceMap()
    number = 1
    suffix = ""
    while layout.itemById("Карта" + suffix) or layout.itemById("Граница отсечения" + suffix):
        number += 1
        suffix = f" {number}"
    map_item = QgsLayoutItemMap(layout)
    map_item.setId("Карта" + suffix)
    map_item.setCrs(crs)
    map_item.setLayers(layers)
    map_item.setKeepLayerSet(True)
    map_item.setBackgroundEnabled(False)
    map_item.setFrameEnabled(False)
    map_item.attemptResize(QgsLayoutSize(width, height, layout.units()))
    map_item.attemptMove(QgsLayoutPoint(origin.x(), origin.y(), layout.units()))
    map_item.zoomToExtent(geometry.boundingBox())

    mask = QgsLayoutItemPolygon(_clip_nodes(map_item, geometry), layout)
    mask.setId("Граница отсечения" + suffix)
    mask.setLocked(True)
    remember_path(map_item, mask)
    clip = map_item.itemClippingSettings()
    clip.setSourceItem(mask)
    clip.setFeatureClippingType(QgsMapClippingRegion.FeatureClippingType.ClipPainterOnly)
    clip.setForceLabelsInsideClipPath(True)
    clip.setEnabled(True)
    # Redo restores items in insertion order. The map needs its source by UUID.
    layout.undoStack().beginMacro("Вставить карту по контуру")
    try:
        layout.addLayoutItem(mask)
        layout.addLayoutItem(map_item)
        if reference is not None and layout.referenceMap() != reference:
            layout.setReferenceMap(reference)
    finally:
        layout.undoStack().endMacro()
    return map_item
