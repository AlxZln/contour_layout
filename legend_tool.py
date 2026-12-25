from qgis.PyQt import sip

from .legend import insert_legends
from .legend_dialog import LEGEND_TITLE
from .placement import PlacementTool


class LegendTool(PlacementTool):
    def __init__(self, designer, map_item, entries, gap):
        super().__init__(designer, LEGEND_TITLE,
                         "Щёлкните на листе в левом верхнем углу будущей легенды.")
        self.map_item = map_item
        self.entries = entries
        self.gap = gap

    def place(self, point):
        if (sip.isdeleted(self.map_item) or sip.isdeleted(self.print_layout)
                or self.print_layout.itemByUuid(self.map_item.uuid()) is None):
            self.stop()
            self.designer.messageBar().pushWarning(LEGEND_TITLE, "Выбранная карта удалена.")
            return
        super().place(point)

    def insert(self, point):
        legends = insert_legends(self.map_item, self.entries, point, self.gap)
        return legends[0], f"Добавлено легенд: {len(legends)}"
