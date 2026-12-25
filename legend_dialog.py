from dataclasses import replace

from qgis.PyQt.QtCore import QSignalBlocker, Qt
from qgis.PyQt.QtGui import QIcon, QPixmap
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QComboBox, QDialogButtonBox, QFormLayout,
    QHBoxLayout, QLabel, QPushButton, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout,
)
from qgis.core import QgsLayoutItemMap

from .legend import map_entries
from .placement import PositionDialog, millimeters


LEGEND_TITLE = "Добавить отдельные легенды"


class LegendDialog(PositionDialog):
    def __init__(self, project, parent, current=None):
        super().__init__(parent)
        self.setWindowTitle(LEGEND_TITLE)
        self.resize(485, 540)
        box = QVBoxLayout(self)
        form = QFormLayout()
        box.addLayout(form)
        self.layouts = QComboBox()
        self.maps = QComboBox()
        form.addRow("Макет", self.layouts)
        form.addRow("Карта", self.maps)
        # A QVariant round trip can turn a QgsPrintLayout into QGraphicsScene
        # once the original Python wrapper is collected. Keep typed references.
        self._layouts = sorted(project.layoutManager().printLayouts(), key=lambda l: l.name())
        self._maps = []
        for layout in self._layouts:
            self.layouts.addItem(layout.name())
            if current is not None and layout.name() == current.name():
                self.layouts.setCurrentIndex(self.layouts.count() - 1)

        row = QHBoxLayout()
        box.addLayout(row)
        self.count = QLabel()
        row.addWidget(self.count, 1)
        for name, state in [("Выбрать все", Qt.Checked), ("Снять все", Qt.Unchecked)]:
            button = QPushButton(name)
            button.clicked.connect(lambda checked=False, s=state: self.check_all(s))
            row.addWidget(button)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setUniformRowHeights(True)
        self.tree.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        self.labels = {}
        box.addWidget(self.tree, 1)
        box.addWidget(QLabel("Дважды щёлкните по подписи знака, чтобы изменить её."))

        options = QFormLayout()
        box.addLayout(options)
        self.gap = millimeters(2, 100)
        options.addRow("Интервал", self.gap)
        self.add_position(options, box)
        note = QLabel("Первый знак начнётся в указанной точке. Остальные разместятся "
                      "ниже, с переносом в следующий столбец справа.")
        note.setWordWrap(True)
        box.addWidget(note)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok = buttons.button(QDialogButtonBox.Ok)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        box.addWidget(buttons)
        self.layouts.currentIndexChanged.connect(self.load_maps)
        self.maps.currentIndexChanged.connect(self.load_signs)
        self.tree.itemChanged.connect(self.row_changed)
        self.mode.currentIndexChanged.connect(self.update_mode)
        self.update_mode()
        self.load_maps()

    def update_mode(self):
        manual = self.mode.currentIndex() == 1
        self.ok.setText("Вставить" if manual else "Указать точку")

    def selected_layout(self):
        index = self.layouts.currentIndex()
        return self._layouts[index] if index >= 0 else None

    def selected_map(self):
        index = self.maps.currentIndex()
        return self._maps[index] if index >= 0 else None

    def load_maps(self):
        layout = self.selected_layout()
        self.maps.blockSignals(True)
        self.maps.clear()
        self._maps.clear()
        self.page.clear()
        if layout is not None:
            for i in range(layout.pageCollection().pageCount()):
                self.page.addItem(str(i + 1))
            maps = [item for item in layout.items() if isinstance(item, QgsLayoutItemMap)]
            for item in sorted(maps, key=lambda it: (it.page(), it.displayName())):
                self._maps.append(item)
                self.maps.addItem(f"{item.displayName()}  ·  лист {item.page() + 1}")
                if item == layout.referenceMap():
                    self.maps.setCurrentIndex(self.maps.count() - 1)
        self.maps.blockSignals(False)
        self.load_signs()

    def load_signs(self):
        self.tree.blockSignals(True)
        self.tree.clear()
        self.rows = []
        item = self.selected_map()
        if item is not None:
            self.page.setCurrentIndex(max(0, item.page()))
            for name, entries in map_entries(item):
                parent = self.tree
                if len(entries) > 1 or name != entries[0][0].label:
                    parent = QTreeWidgetItem(self.tree, [name])
                    parent.setFlags(parent.flags() | Qt.ItemIsAutoTristate | Qt.ItemIsUserCheckable)
                    parent.setExpanded(True)
                for entry, enabled, preview in entries:
                    label = self.labels.get((item.uuid(), entry), entry.label)
                    row = QTreeWidgetItem(parent, [label])
                    row.setFlags(row.flags() | Qt.ItemIsEditable)
                    row.setData(0, Qt.UserRole, entry)
                    if isinstance(preview, QPixmap):
                        row.setIcon(0, QIcon(preview))
                    row.setCheckState(0, Qt.Checked if enabled else Qt.Unchecked)
                    self.rows.append((row, entry))
        self.tree.blockSignals(False)
        self.update_count()

    def row_changed(self, row, column):
        entry = row.data(0, Qt.UserRole)
        if entry is not None:
            label = row.text(0).strip() or entry.label
            if label != row.text(0):
                with QSignalBlocker(self.tree):
                    row.setText(0, label)
            self.labels[(self.selected_map().uuid(), entry)] = label
        self.update_count()

    def check_all(self, state):
        self.tree.blockSignals(True)
        for row, _ in self.rows:
            row.setCheckState(0, state)
        self.tree.blockSignals(False)
        self.update_count()

    def selected_entries(self):
        return [replace(entry, label=row.text(0)) for row, entry in self.rows
                if row.checkState(0) == Qt.Checked]

    def update_count(self):
        count = sum(row.checkState(0) == Qt.Checked for row, _ in self.rows)
        if self.maps.count() == 0:
            text = "В макете нет карты"
        elif not self.rows:
            text = "У карты нет условных знаков"
        else:
            text = f"Выбрано знаков: {count} из {len(self.rows)}"
        self.count.setText(text)
        self.ok.setEnabled(count > 0 and self.page.count() > 0)

