"""Separate native QGIS legend items, one per selected legend node."""
from dataclasses import dataclass

from qgis.PyQt.QtCore import Qt
from qgis.core import (
    Qgis, QgsLayerTree, QgsLayoutItemLegend, QgsLayoutMeasurement, QgsLayoutPoint,
    QgsLayoutSize, QgsLayoutUtils, QgsLegendModel, QgsLegendRenderer,
    QgsMapLayerLegendUtils, QgsSymbolLegendNode,
)


@dataclass(frozen=True)
class Entry:
    layer_id: str
    index: int
    label: str
    rule: str


def _overrides(map_item):
    if map_item.followVisibilityPreset():
        themes = map_item.layout().project().mapThemeCollection()
        return themes.mapThemeStyleOverrides(map_item.followVisibilityPresetName())
    return map_item.layerStyleOverrides()


def map_entries(map_item):
    """Use a private tree so the project's visibility and legend stay untouched."""
    root = QgsLayerTree()
    model = QgsLegendModel(root)
    model.setLayerStyleOverrides(_overrides(map_item))
    for layer in map_item.layersToRender():
        node = root.addLayer(layer)
        entries = []
        for index, symbol in enumerate(model.layerOriginalLegendNodes(node)):
            label = str(symbol.data(Qt.DisplayRole) or layer.name())
            rule = str(symbol.data(symbol.RuleKeyRole) or "")
            entry = Entry(layer.id(), index, label, rule)
            enabled = symbol.data(Qt.CheckStateRole) != Qt.Unchecked
            preview = symbol.data(Qt.DecorationRole) if isinstance(symbol, QgsSymbolLegendNode) else None
            entries.append((entry, enabled, preview))
        if entries:
            yield layer.name(), entries


def _make_legend(map_item, layer, entry, overrides):
    layout = map_item.layout()
    legend = QgsLayoutItemLegend(layout)
    legend.setLinkedMap(map_item)
    legend.setAutoUpdateModel(False)
    legend.setBackgroundEnabled(False)
    legend.setTitle("")
    legend.setBoxSpace(0.5)
    legend.setId("Легенда — " + entry.label)

    model = legend.model()
    root = model.rootGroup()
    root.removeAllChildren()
    model.setLayerStyleOverrides(overrides)
    node = root.addLayer(layer)
    symbols = model.layerOriginalLegendNodes(node)
    if entry.index >= len(symbols):
        raise ValueError("Состав легенды изменился. Выберите знаки заново.")
    symbol = symbols[entry.index]
    if str(symbol.data(symbol.RuleKeyRole) or "") != entry.rule:
        raise ValueError("Стиль слоя изменился. Выберите знаки заново.")
    original_label = symbol.data(Qt.DisplayRole)
    if original_label or isinstance(symbol, QgsSymbolLegendNode):
        QgsLegendRenderer.setNodeLegendStyle(node, Qgis.LegendComponent.Hidden)
        if entry.label != original_label:
            QgsMapLayerLegendUtils.setLegendNodeUserLabel(node, entry.index, entry.label)
    elif entry.label != layer.name():
        # A continuous ramp uses the layer heading, not a symbol label.
        node.setCustomProperty("legend/title-label", entry.label)
    QgsMapLayerLegendUtils.setLegendNodeOrder(node, [entry.index])
    model.refreshLayerLegend(node)

    # adjustBoxSize() needs a previous paint. Measure before inserting so that
    # the undo command records the final position and size of each new item.
    context = QgsLayoutUtils.createRenderContextForMap(map_item, None, layout.renderContext().dpi())
    context.setExpressionContext(legend.createExpressionContext())
    renderer = QgsLegendRenderer(model, legend.legendSettings())
    # Text metrics in the designer preview and at export DPI differ slightly.
    size = renderer.minimumSize(context).expandedTo(renderer.minimumSize())
    legend.attemptResize(QgsLayoutSize(size))
    return legend


def insert_legends(map_item, entries, origin, gap_mm):
    layout = map_item.layout()
    page = layout.pageCollection().pageAtPoint(origin)
    if page is None:
        raise ValueError("Выберите точку внутри листа.")
    if not entries:
        raise ValueError("Отметьте хотя бы один условный знак.")
    layers = {layer.id(): layer for layer in map_item.layersToRender()}
    overrides = _overrides(map_item)
    gap = layout.convertToLayoutUnits(QgsLayoutMeasurement(gap_mm))
    bounds = page.mapRectToScene(page.rect())
    x, y = origin.x(), origin.y()
    column_width = 0
    legends = []
    for entry in entries:
        layer = layers.get(entry.layer_id)
        if layer is None:
            raise ValueError("Состав карты изменился. Выберите знаки заново.")
        legend = _make_legend(map_item, layer, entry, overrides)
        width, height = legend.rect().width(), legend.rect().height()
        if y + height > bounds.bottom() and column_width:
            x += column_width + gap
            y = origin.y()
            column_width = 0
        if x + width > bounds.right() or y + height > bounds.bottom():
            raise ValueError("Недостаточно места. Укажите точку выше или левее "
                             "либо выберите меньше знаков.")
        legend.attemptMove(QgsLayoutPoint(x, y, layout.units()), False)
        legends.append(legend)
        y += height + gap
        column_width = max(column_width, width)

    layout.undoStack().beginMacro("Добавить отдельные легенды")
    try:
        for legend in legends:
            layout.addLayoutItem(legend)
    finally:
        layout.undoStack().endMacro()
    return legends
