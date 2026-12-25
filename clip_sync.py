"""Keep the layout clipping item registered to the map, in map coordinates."""
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QByteArray, QObject
from qgis.core import (
    Qgis, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsCsException,
    QgsGeometry, QgsLayoutItemMap, QgsLayoutItemPolygon, QgsMessageLog, QgsPrintLayout,
)


PATH_KEY = "contour_layout/map_path"
CRS_KEY = "contour_layout/map_crs"


def _map_path(item, mask):
    # Preserve the exact sequence of vertices, including doubled bridges for
    # holes and disjoint parts. This path is only used for drawing.
    transform = item.layoutToMapCoordsTransform()
    return transform.map(mask.mapToScene(mask.nodes()))


def remember_path(item, mask):
    path = QgsGeometry.fromQPolygonF(_map_path(item, mask))
    mask.setCustomProperty(PATH_KEY, bytes(path.asWkb().toBase64()).decode("ascii"))
    mask.setCustomProperty(CRS_KEY, item.crs().authid() or item.crs().toWkt())


class ClipLink(QObject):
    def __init__(self, item, mask):
        super().__init__(item)
        self.item = item
        self.mask = mask
        self.busy = False
        self.last_transform = None
        self.target_crs = None
        encoded = mask.customProperty(PATH_KEY)
        if encoded:
            path = QgsGeometry()
            path.fromWkb(QByteArray.fromBase64(encoded.encode("ascii")))
            self.original = path.asQPolygonF()
            self.source_crs = QgsCoordinateReferenceSystem(mask.customProperty(CRS_KEY))
        else:
            # Older versions stored only the visible page polygon. Capture it
            # before the first resize without editing the project on opening.
            self.original = _map_path(item, mask)
            self.source_crs = item.crs()
        self.signals = (item.extentChanged, item.sizePositionChanged, item.mapRotationChanged,
                        item.rotationChanged, item.crsChanged)
        for signal in self.signals:
            signal.connect(self.update_mask)
        if encoded:
            self.update_mask()

    def disconnect_map(self):
        for signal in self.signals:
            signal.disconnect(self.update_mask)
        self.deleteLater()

    def update_mask(self):
        if self.busy or sip.isdeleted(self.mask) or self.original.size() < 3:
            return
        item = self.item
        if item.rect().isEmpty() or item.extent().isEmpty():
            return
        clip = item.itemClippingSettings()
        if clip.sourceItem() != self.mask or not clip.enabled():
            return
        transform = item.layoutToMapCoordsTransform()
        crs = item.crs()
        if self.last_transform == transform and self.target_crs == crs:
            return
        inverse, ok = transform.inverted()
        if not ok:
            return
        if self.target_crs != crs:
            self.projected = self.original
            if self.source_crs != crs and self.source_crs.isValid() and crs.isValid():
                path = QgsGeometry.fromQPolygonF(self.original)
                try:
                    path.transform(QgsCoordinateTransform(self.source_crs, crs, item.layout().project()))
                except QgsCsException as exc:
                    QgsMessageLog.logMessage(str(exc), "Макет по контуру", Qgis.Warning)
                    return
                self.projected = path.asQPolygonF()
            self.target_crs = crs
        # setNodes uses the mask's local coordinates and emits extentChanged
        # on the linked map. Do not feed that notification back into setNodes.
        nodes = self.mask.mapFromScene(inverse.map(self.projected))
        self.busy = True
        try:
            if nodes != self.mask.nodes():
                self.mask.setNodes(nodes)
            self.last_transform = transform
        finally:
            self.busy = False


class ClipSync:
    def __init__(self, project):
        self.manager = project.layoutManager()
        self.links = {}
        self.undo_slots = {}
        self.manager.layoutAdded.connect(self.layout_added)
        for layout in self.manager.printLayouts():
            self.attach(layout)

    def layout_added(self, name):
        self.attach(self.manager.layoutByName(name))

    def attach(self, layout):
        if not isinstance(layout, QgsPrintLayout):
            return
        for item in layout.items():
            if not isinstance(item, QgsLayoutItemMap):
                continue
            mask = item.itemClippingSettings().sourceItem()
            if not isinstance(mask, QgsLayoutItemPolygon):
                continue
            if not mask.customProperty(PATH_KEY) and not (
                    item.id() == "Карта" and mask.id() == "Граница отсечения"):
                continue
            # Redo recreates the map and its clipping item. itemAdded fires
            # before QGIS restores the link, so wait for the full undo command.
            stack = layout.undoStack()
            if stack not in self.undo_slots:
                def restored(ids, target=layout):
                    if any(isinstance(target.itemByUuid(uid), QgsLayoutItemMap) for uid in ids):
                        self.attach(target)
                self.undo_slots[stack] = restored
                stack.undoRedoOccurredForItems.connect(restored)
                stack.destroyed.connect(lambda obj=None, key=stack: self.undo_slots.pop(key, None))
            link = self.links.get(item)
            if link is not None:
                if link.mask == mask:
                    continue
                link.disconnect_map()
            self.links[item] = ClipLink(item, mask)
            item.destroyed.connect(lambda obj=None, key=item: self.links.pop(key, None))

    def close(self):
        self.manager.layoutAdded.disconnect(self.layout_added)
        for stack, slot in self.undo_slots.items():
            if not sip.isdeleted(stack):
                stack.undoRedoOccurredForItems.disconnect(slot)
        self.undo_slots.clear()
        for link in self.links.values():
            if not sip.isdeleted(link):
                link.disconnect_map()
        self.links.clear()
