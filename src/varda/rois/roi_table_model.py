"""Table model backed by ROICollection."""

from __future__ import annotations

import re

import numpy as np
from PyQt6.QtCore import Qt, QAbstractTableModel, QModelIndex, QVariant
from PyQt6.QtGui import QColor, QFont

from varda.common.entities import VardaROI, Color
from varda.rois.roi_calculations import CalculatedColumns
from varda.rois.roi_collection import ROICollection


# Fixed columns shown for every collection
# "Class" is the ROI name: ROIs that share one form a class
_FIXED_COLUMNS = ["FID", "Class", "Color", "Type"]


def _formatValue(value) -> str:
    """Numbers to six significant figures; a missing (NaN) number is blank."""
    if isinstance(value, float | np.floating):
        return "" if np.isnan(value) else f"{value:.6g}"
    return str(value)


def _naturalKey(text: str) -> tuple:
    """Text compared case-insensitively, with runs of digits as numbers, so
    "ROI 2" comes before "ROI 10"."""
    parts = re.split(r"(\d+)", text.casefold())
    return tuple(int(part) if i % 2 else part for i, part in enumerate(parts))


def _sortKey(value) -> tuple | None:
    """How a cell sorts: numbers by value before text, text in natural order;
    None for a missing value (blank or NaN), which sorts last either way."""
    if _isNumber(value):
        number = float(value)
        return None if np.isnan(number) else (0, number)
    text = "" if value is None else str(value).strip()
    return (1, _naturalKey(text)) if text else None


def _isNumber(value) -> bool:
    return isinstance(value, int | float | np.integer | np.floating) and not isinstance(
        value, bool | np.bool_
    )


def _editText(value) -> str:
    """A cell's value as its editor shows it: numbers in full (``repr``, so
    an unchanged edit keeps them exactly), a missing (NaN) number empty."""
    if _isNumber(value):
        number = float(value)
        return (
            ""
            if np.isnan(number)
            else repr(int(value) if isinstance(value, int | np.integer) else number)
        )
    return "" if value is None else str(value)


def _parsedLike(old, text):
    """An edit of a number stays a number (empty is missing, NaN); text that
    isn't a number goes in as text, as it does in a text column."""
    if not _isNumber(old) or not isinstance(text, str):
        return text
    stripped = text.strip()
    if not stripped:
        return np.nan
    try:
        return float(stripped)
    except ValueError:
        return text


class ROITableModel(QAbstractTableModel):
    """Table model exposing ROIs from an ROICollection.

    Fixed columns: FID (read-only), Class (the name, editable), Color (editable
    via delegate, applies to the whole class), Type (read-only). Additional dynamic columns come from user-added metadata.
    """

    def __init__(
        self,
        collection: ROICollection,
        parent=None,
        calculated: CalculatedColumns | None = None,
    ) -> None:
        """``calculated``: the collection's calculated columns, shown read-only
        with their formula as the header tooltip."""
        super().__init__(parent)
        self._collection = collection
        self._calculated = calculated
        self._denominatorFid: int | None = None
        self._templateFid: int | None = None
        self._roiCache: list[VardaROI] = []
        self._rows: dict[int, int] = {}  # fid -> row
        # the column the rows are sorted by (-1: FID order) and in which order
        self._sortColumn = -1
        self._sortOrder = Qt.SortOrder.AscendingOrder
        self._refreshCache()

        collection.sigROIAdded.connect(self._onChanged)
        collection.sigROIsAdded.connect(self._onChanged)
        collection.sigROIRemoved.connect(self._onChanged)
        collection.sigROIUpdated.connect(self._onChanged)
        collection.sigColumnsChanged.connect(self._onChanged)
        collection.sigVisibilityChanged.connect(self._onVisibilityChanged)

    @property
    def collection(self) -> ROICollection:
        return self._collection

    @property
    def denominatorFid(self) -> int | None:
        return self._denominatorFid

    def setDenominatorFid(self, fid: int | None) -> None:
        """Mark the row with this fid as the ratio denominator (or clear)."""
        if fid == self._denominatorFid:
            return
        self._denominatorFid = fid
        if self.rowCount() > 0:
            top = self.index(0, 0)
            bottom = self.index(self.rowCount() - 1, self.columnCount() - 1)
            self.dataChanged.emit(top, bottom)

    @property
    def templateFid(self) -> int | None:
        return self._templateFid

    def setTemplateFid(self, fid: int | None) -> None:
        """Mark the row with this fid as the placement template (or clear)."""
        if fid == self._templateFid:
            return
        self._templateFid = fid
        if self.rowCount() > 0:
            top = self.index(0, 0)
            bottom = self.index(self.rowCount() - 1, self.columnCount() - 1)
            self.dataChanged.emit(top, bottom)

    # --- QAbstractTableModel interface ---

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return len(self._roiCache)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return len(_FIXED_COLUMNS) + len(self._dynamicColumns())

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return QVariant()

        row = index.row()
        if row >= len(self._roiCache):
            return QVariant()
        roi = self._roiCache[row]
        col = index.column()

        if role == Qt.ItemDataRole.DisplayRole:
            if col == 0:
                return roi.fid
            if col == 1:
                suffix = ""
                if roi.fid == self._denominatorFid:
                    suffix += "  ÷"
                if roi.fid == self._templateFid:
                    suffix += "  ⊞"
                return f"{roi.name}{suffix}"
            if col == 2:
                return None  # color shown via DecorationRole
            if col == 3:
                return roi.roiType.name
            # Dynamic columns
            dyn_col = self._dynamicColumns()
            if col - len(_FIXED_COLUMNS) < len(dyn_col):
                key = dyn_col[col - len(_FIXED_COLUMNS)]
                return _formatValue(roi.properties.get(key, ""))

        # The FID column carries a checkbox: is the ROI shown on the image?
        if role == Qt.ItemDataRole.CheckStateRole and col == 0:
            visible = self._collection.isVisible(roi.fid)
            return Qt.CheckState.Checked if visible else Qt.CheckState.Unchecked

        if role == Qt.ItemDataRole.DecorationRole and col == 2:
            return roi.color.toQColor()

        if role == Qt.ItemDataRole.FontRole and roi.fid in (
            self._denominatorFid,
            self._templateFid,
        ):
            font = QFont()
            font.setBold(True)
            return font

        # what an editor starts from: the value itself, so a double-click
        # edits it rather than starting from nothing
        if role == Qt.ItemDataRole.EditRole:
            if col == 1:
                return roi.name
            dyn_col = self._dynamicColumns()
            if col >= len(_FIXED_COLUMNS) and col - len(_FIXED_COLUMNS) < len(dyn_col):
                key = dyn_col[col - len(_FIXED_COLUMNS)]
                return _editText(roi.properties.get(key, ""))

        return QVariant()

    def headerData(
        self, section: int, orientation, role: int = Qt.ItemDataRole.DisplayRole
    ):
        if orientation == Qt.Orientation.Horizontal:
            all_cols = list(_FIXED_COLUMNS) + self._dynamicColumns()
            if section < len(all_cols):
                if role == Qt.ItemDataRole.DisplayRole:
                    return all_cols[section]
                if role == Qt.ItemDataRole.ToolTipRole and section == 0:
                    return "Untick an ROI to hide it on the image"
                if role == Qt.ItemDataRole.ToolTipRole and self._calculated:
                    formula = self._calculated.describe(all_cols[section])
                    if formula is not None:
                        return f"Calculated: {formula}"
        return super().headerData(section, orientation, role)

    def flags(self, index: QModelIndex):
        base = super().flags(index)
        if not index.isValid():
            return base
        col = index.column()
        if col == 0:
            return base | Qt.ItemFlag.ItemIsUserCheckable
        # Class and Color are editable, and user columns unless calculated
        if col == 1 or col == 2:
            return base | Qt.ItemFlag.ItemIsEditable
        if col >= len(_FIXED_COLUMNS):
            column = self._dynamicColumns()[col - len(_FIXED_COLUMNS)]
            if self._calculated is None or not self._calculated.isCalculated(column):
                return base | Qt.ItemFlag.ItemIsEditable
        return base

    def setData(
        self, index: QModelIndex, value, role: int = Qt.ItemDataRole.EditRole
    ) -> bool:
        if not index.isValid():
            return False

        row = index.row()
        if row >= len(self._roiCache):
            return False
        roi = self._roiCache[row]
        col = index.column()

        if col == 0 and role == Qt.ItemDataRole.CheckStateRole:
            checked = Qt.CheckState(value) == Qt.CheckState.Checked
            self._collection.setVisible(roi.fid, checked)
            return True
        if col == 1:  # Class: an existing class's ROIs share its color
            name = str(value)
            classColor = self._collection.classColor(name)
            if classColor is not None and name != roi.name:
                self._collection.updateROI(roi.fid, name=name, color=classColor)
            else:
                self._collection.updateROI(roi.fid, name=name)
        elif col == 2 and isinstance(value, QColor):  # Color, for the whole class
            color = Color.fromQColor(value)
            for fid in self._collection.classes().get(roi.name, [roi.fid]):
                self._collection.updateROI(fid, color=color)
        elif col >= len(_FIXED_COLUMNS):
            dyn_col = self._dynamicColumns()
            key = dyn_col[col - len(_FIXED_COLUMNS)]
            self._collection.setProperty(
                roi.fid, key, _parsedLike(roi.properties.get(key), value)
            )
        else:
            return False

        # Note: _onChanged will be called via the collection signal,
        # which refreshes the cache and resets the model.
        return True

    def sort(
        self, column: int, order: Qt.SortOrder = Qt.SortOrder.AscendingOrder
    ) -> None:
        """Sort the rows by a column (-1: back to FID order). The order holds
        as ROIs are added or edited; the selection stays on the same ROIs."""
        self._sortColumn, self._sortOrder = column, order
        self.layoutAboutToBeChanged.emit()
        persistent = self.persistentIndexList()
        fids = [self.fidForRow(index.row()) for index in persistent]
        self._refreshCache()
        self.changePersistentIndexList(
            persistent,
            [
                self.index(self._rows[fid], index.column())
                if fid in self._rows
                else QModelIndex()
                for fid, index in zip(fids, persistent)
            ],
        )
        self.layoutChanged.emit()

    def fidForRow(self, row: int) -> int | None:
        """Get the fid for a given row index."""
        if 0 <= row < len(self._roiCache):
            return self._roiCache[row].fid
        return None

    def rowForFid(self, fid: int) -> int | None:
        """The row showing the ROI with this fid, or None."""
        return self._rows.get(fid)

    def userColumnAt(self, section: int) -> str | None:
        """Return the user column name at a header section, or None if fixed."""
        userCols = self._dynamicColumns()
        idx = section - len(_FIXED_COLUMNS)
        if 0 <= idx < len(userCols):
            return userCols[idx]
        return None

    # --- Internal ---

    def _dynamicColumns(self) -> list[str]:
        """Return names of user-added columns"""
        return self._collection.userColumns

    def _refreshCache(self) -> None:
        self._roiCache = self._sorted(self._collection.getAllROIs())
        self._rows = {roi.fid: row for row, roi in enumerate(self._roiCache)}

    def _sorted(self, rois: list[VardaROI]) -> list[VardaROI]:
        """``rois`` (in FID order) in the sort order; ties keep FID order and
        missing values go last whichever way the column is sorted."""
        if not 0 <= self._sortColumn < self.columnCount():
            return rois
        keys = [(roi, self._sortValue(roi)) for roi in rois]
        present = [(roi, key) for roi, key in keys if key is not None]
        missing = [roi for roi, key in keys if key is None]
        present.sort(
            key=lambda pair: pair[1],
            reverse=self._sortOrder == Qt.SortOrder.DescendingOrder,
        )
        return [roi for roi, _ in present] + missing

    def _sortValue(self, roi: VardaROI) -> tuple | None:
        column = self._sortColumn
        if column == 0:
            return (0, roi.fid)
        if column == 1:
            return _sortKey(roi.name)
        if column == 2:  # colors group together, by hue
            hue, saturation, value, _ = roi.color.toQColor().getHsvF()
            return (0, (hue, saturation, value))
        if column == 3:
            return _sortKey(roi.roiType.name)
        return _sortKey(roi.properties.get(self.userColumnAt(column) or ""))

    def _onVisibilityChanged(self, fid: int) -> None:
        """Repaint just that ROI's checkbox (a reset would lose the selection)."""
        row = self._rows.get(fid)
        if row is not None:
            index = self.index(row, 0)
            self.dataChanged.emit(index, index, [Qt.ItemDataRole.CheckStateRole])

    def _onChanged(self, *args) -> None:
        self.beginResetModel()
        self._refreshCache()
        self.endResetModel()
