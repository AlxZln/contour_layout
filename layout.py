from math import isfinite

from qgis.PyQt.QtCore import QPointF
from qgis.PyQt.QtGui import QPainterPath, QPolygonF
from qgis.core import (
    Qgis, QgsCoordinateTransform, QgsFeatureRequest, QgsGeometry, QgsLayoutItemMap,
    QgsLayoutItemPage, QgsLayoutItemPolygon, QgsLayoutPoint, QgsLayoutSize,
    QgsMapClippingRegion, QgsPrintLayout, QgsVectorLayer,
)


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


def create_layout(project, geometry, crs, layers):
    validate_polygon(geometry)
    if not layers:
        raise ValueError("Включите видимость хотя бы одного слоя на карте.")
    manager = project.layoutManager()
    number = 1
    while manager.layoutByName(f"Контур {number}") is not None:
        number += 1
    layout = QgsPrintLayout(project)
    layout.initializeDefaults()
    layout.setName(f"Контур {number}")
    extent = geometry.boundingBox()
    page = layout.pageCollection().page(0)
    page.setPageSize("A4", QgsLayoutItemPage.Landscape if extent.width() > extent.height()
                     else QgsLayoutItemPage.Portrait)
    size = page.pageSize()
    margin = 10
    map_item = QgsLayoutItemMap(layout)
    layout.addLayoutItem(map_item)
    map_item.setId("Карта")
    map_item.setCrs(crs)
    map_item.setLayers(layers)
    map_item.setKeepLayerSet(True)
    map_item.setBackgroundEnabled(False)
    map_item.setFrameEnabled(False)
    map_item.attemptResize(QgsLayoutSize(size.width() - 2 * margin, size.height() - 2 * margin))
    map_item.attemptMove(QgsLayoutPoint(margin, margin))
    map_item.zoomToExtent(extent)
    layout.setReferenceMap(map_item)

    mask = QgsLayoutItemPolygon(_clip_nodes(map_item, geometry), layout)
    layout.addLayoutItem(mask)
    mask.setId("Граница отсечения")
    mask.setLocked(True)
    clip = map_item.itemClippingSettings()
    clip.setSourceItem(mask)
    clip.setFeatureClippingType(QgsMapClippingRegion.FeatureClippingType.ClipPainterOnly)
    clip.setForceLabelsInsideClipPath(True)
    clip.setEnabled(True)
    layout.undoStack().stack().clear()
    if not manager.addLayout(layout):
        raise ValueError("QGIS не удалось добавить макет в проект.")
    return layout
