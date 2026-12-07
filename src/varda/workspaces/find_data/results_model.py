"""The shown layers' products as one table: a check (to download), the
product ID, its layer (in the layer's color), its start time and the
catalogs' properties (the most common ones as columns)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence

from PyQt6.QtCore import QAbstractTableModel, QModelIndex, Qt, pyqtSignal
from PyQt6.QtGui import QColor

from varda.catalogs.catalog import Product
from varda.workspaces.find_data.layers import SearchLayer

MAX_PROPERTY_COLUMNS = 8
SORT_ROLE = Qt.ItemDataRole.UserRole + 1
FIXED_COLUMNS = 4  # the check, product, layer and start


class ResultsModel(QAbstractTableModel):
    sigChecksChanged = pyqtSignal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.rows: list[tuple[SearchLayer, Product]] = []
        self.checked: set[str] = set()
        self.properties: list[str] = []

    @property
    def headers(self) -> list[str]:
        return ["", "Product", "Layer", "Start", *self.properties]

    @property
    def products(self) -> list[Product]:
        return [product for _, product in self.rows]

    def setLayers(self, layers: Sequence[SearchLayer]) -> None:
        """List the visible layers' products, in layer order."""
        self.beginResetModel()
        self.rows = [
            (layer, product)
            for layer in layers
            if layer.visible
            for product in layer.products
        ]
        self.checked &= {p.id for p in self.products}
        counts = Counter(key for p in self.products for key in p.properties)
        self.properties = [key for key, _ in counts.most_common(MAX_PROPERTY_COLUMNS)]
        self.endResetModel()
        self.sigChecksChanged.emit()

    def checkedProducts(self) -> list[Product]:
        return [p for p in self.products if p.id in self.checked]

    def setChecked(self, ids: Sequence[str], checked: bool = True) -> None:
        self.checked = self.checked | set(ids) if checked else self.checked - set(ids)
        if self.rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.rows) - 1, 0))
        self.sigChecksChanged.emit()

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.headers)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if (
            role == Qt.ItemDataRole.DisplayRole
            and orientation == Qt.Orientation.Horizontal
        ):
            return self.headers[section]
        return None

    def flags(self, index):
        flags = super().flags(index)
        return flags | Qt.ItemFlag.ItemIsUserCheckable if index.column() == 0 else flags

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        layer, product = self.rows[index.row()]
        column = index.column()
        if column == 0:
            if role == Qt.ItemDataRole.CheckStateRole:
                return (
                    Qt.CheckState.Checked
                    if product.id in self.checked
                    else Qt.CheckState.Unchecked
                )
            if role == SORT_ROLE:
                return int(product.id in self.checked)
            return None
        if column == 2 and role == Qt.ItemDataRole.DecorationRole:
            return QColor(layer.color)
        if column == 1:
            value = product.id
        elif column == 2:
            value = layer.title
        elif column == 3:
            value = product.start.strftime("%Y-%m-%d %H:%M") if product.start else ""
        else:
            value = product.properties.get(self.properties[column - FIXED_COLUMNS], "")
        if role == SORT_ROLE:
            return value if isinstance(value, (int, float)) else str(value)
        if role == Qt.ItemDataRole.DisplayRole:
            return f"{value:g}" if isinstance(value, float) else str(value)
        if role == Qt.ItemDataRole.ToolTipRole and column == 1:
            return product.title
        return None

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole) -> bool:
        if index.column() == 0 and role == Qt.ItemDataRole.CheckStateRole:
            _, product = self.rows[index.row()]
            self.setChecked(
                [product.id],
                value == Qt.CheckState.Checked.value or value == Qt.CheckState.Checked,
            )
            return True
        return False
