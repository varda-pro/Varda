"""Table view for ROICollection with color delegate."""

import logging

from PyQt6.QtCore import pyqtSignal, Qt, QSize, QEvent, QPoint
from PyQt6.QtGui import QColor, QPen, QBrush, QCursor, QAction, QKeyEvent
from PyQt6.QtWidgets import (
    QTableView,
    QStyledItemDelegate,
    QColorDialog,
    QMenu,
    QInputDialog,
    QMessageBox,
)

from varda.rois.roi_table_model import ROITableModel

logger = logging.getLogger(__name__)


class ROITableView(QTableView):
    roiSelected = pyqtSignal(int)  # emit fid
    sigPlotSpectrumRequested = pyqtSignal(int)
    sigPlotRatioRequested = pyqtSignal(int)
    sigDenominatorSetRequested = pyqtSignal(int)
    sigDenominatorClearRequested = pyqtSignal()
    sigTemplateSetRequested = pyqtSignal(int)
    sigTemplateClearRequested = pyqtSignal()
    # each with the fids to act on: the selected rows
    sigZoomRequested = pyqtSignal(list)
    sigPanRequested = pyqtSignal(list)
    sigDeleteRequested = pyqtSignal(list)

    def __init__(self, model: ROITableModel, parent=None):
        super().__init__(parent)
        self._roiModel = model
        self.setModel(model)
        self.setSelectionBehavior(self.SelectionBehavior.SelectRows)
        self.setItemDelegateForColumn(2, ColorDelegate(self))
        self.doubleClicked.connect(self._onDoubleClick)

        header = self.horizontalHeader()
        if header is not None:
            header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            header.customContextMenuRequested.connect(self._onHeaderContextMenu)
            # Click a header to sort by it, again to reverse, a third time to
            # go back to FID order (the order they were added in)
            header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
            header.setSortIndicatorClearable(True)
        self.setSortingEnabled(True)

        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._onRowContextMenu)

    def _onDoubleClick(self, index):
        fid = self._roiModel.fidForRow(index.row())
        if fid is not None:
            self.roiSelected.emit(fid)

    def selectedFids(self) -> list[int]:
        """The fids of every selected row, in table order."""
        selection = self.selectionModel()
        if selection is None:
            return []
        rows = sorted(index.row() for index in selection.selectedRows())
        fids = [self._roiModel.fidForRow(row) for row in rows]
        return [fid for fid in fids if fid is not None]

    def keyPressEvent(self, e: QKeyEvent | None) -> None:
        """Delete or Backspace deletes the selected rows (Undo brings them back)."""
        if (
            e is not None
            and e.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace)
            and self.state() != self.State.EditingState
            and self.selectedFids()
        ):
            self.sigDeleteRequested.emit(self.selectedFids())
            e.accept()
            return
        super().keyPressEvent(e)

    def _onRowContextMenu(self, pos: QPoint) -> None:
        index = self.indexAt(pos)
        if not index.isValid():
            return
        fid = self._roiModel.fidForRow(index.row())
        if fid is None:
            return
        if fid not in self.selectedFids():
            self.selectRow(index.row())  # the menu acts on what's selected
        self._buildRowMenu(fid).popup(QCursor.pos())

    def _buildRowMenu(self, fid: int) -> QMenu:
        """The menu for the row of ``fid``: what applies to several ROIs acts
        on every selected row when ``fid``'s is one of them."""
        menu = QMenu(self)
        selected = self.selectedFids()
        fids = selected if fid in selected else [fid]
        many = len(fids) > 1
        rois = f"{len(fids)} ROIs" if many else "ROI"

        def add(text: str, slot, enabled: bool = True) -> None:
            action = QAction(text, menu)
            action.triggered.connect(slot)
            action.setEnabled(enabled)
            menu.addAction(action)

        add(f"Zoom to {rois}", lambda: self.sigZoomRequested.emit(fids))
        add(f"Pan to {rois}", lambda: self.sigPanRequested.emit(fids))
        menu.addSeparator()

        add(
            f"Plot {len(fids)} Spectra" if many else "Plot Spectrum",
            lambda: [self.sigPlotSpectrumRequested.emit(f) for f in fids],
        )
        add("Plot Ratio Spectrum", lambda: self.sigPlotRatioRequested.emit(fid))

        menu.addSeparator()
        collection = self._roiModel.collection
        add(
            f"Show Only These {len(fids)} ROIs" if many else "Show Only This ROI",
            lambda: collection.showOnlyFids(fids),
        )
        add(f"Show {rois}", lambda: collection.setVisibleFids(fids, True))
        add(f"Hide {rois}", lambda: collection.setVisibleFids(fids, False))
        add(
            "Show All ROIs",
            lambda: collection.setAllVisible(True),
            enabled=bool(collection.hiddenFids()),
        )

        menu.addSeparator()

        setDenomAction = QAction("Set as Denominator", menu)
        setDenomAction.setEnabled(fid != self._roiModel.denominatorFid)
        setDenomAction.triggered.connect(
            lambda: self.sigDenominatorSetRequested.emit(fid)
        )
        menu.addAction(setDenomAction)

        clearDenomAction = QAction("Clear Denominator", menu)
        clearDenomAction.setEnabled(self._roiModel.denominatorFid is not None)
        clearDenomAction.triggered.connect(
            lambda: self.sigDenominatorClearRequested.emit()
        )
        menu.addAction(clearDenomAction)

        menu.addSeparator()

        setTemplateAction = QAction("Set as Template", menu)
        setTemplateAction.setEnabled(fid != self._roiModel.templateFid)
        setTemplateAction.triggered.connect(
            lambda: self.sigTemplateSetRequested.emit(fid)
        )
        menu.addAction(setTemplateAction)

        clearTemplateAction = QAction("Clear Template", menu)
        clearTemplateAction.setEnabled(self._roiModel.templateFid is not None)
        clearTemplateAction.triggered.connect(
            lambda: self.sigTemplateClearRequested.emit()
        )
        menu.addAction(clearTemplateAction)

        menu.addSeparator()
        add(f"Delete {rois}", lambda: self.sigDeleteRequested.emit(fids))
        return menu

    def _onHeaderContextMenu(self, pos: QPoint) -> None:
        header = self.horizontalHeader()
        if header is None:
            return
        section = header.logicalIndexAt(pos)
        columnName = self._roiModel.userColumnAt(section)
        if columnName is None:
            return  # not a user-added column

        menu = QMenu(self)
        renameAction = QAction("Rename Column...", menu)
        deleteAction = QAction("Delete Column", menu)
        renameAction.triggered.connect(lambda: self._renameColumn(columnName))
        deleteAction.triggered.connect(lambda: self._deleteColumn(columnName))
        menu.addAction(renameAction)
        menu.addAction(deleteAction)
        menu.popup(QCursor.pos())

    def _renameColumn(self, columnName: str) -> None:
        newName, ok = QInputDialog.getText(
            self, "Rename Column", "New name:", text=columnName
        )
        if not ok:
            return
        try:
            self._roiModel.collection.renameColumn(columnName, newName)
        except (ValueError, KeyError) as e:
            QMessageBox.warning(self, "Cannot Rename Column", str(e))

    def _deleteColumn(self, columnName: str) -> None:
        reply = QMessageBox.question(
            self,
            "Delete Column",
            f"Delete column '{columnName}' and all of its values?",
        )
        if reply == QMessageBox.StandardButton.Yes:
            self._roiModel.collection.removeColumn(columnName)


class ColorDelegate(QStyledItemDelegate):
    def createEditor(self, parent, option, index):
        return None

    def editorEvent(self, event, model, option, index):
        if event.type() == QEvent.Type.MouseButtonDblClick:
            currentColor = index.data(Qt.ItemDataRole.DecorationRole)
            if not isinstance(currentColor, QColor):
                currentColor = QColor(255, 0, 0, 128)
            newColor = QColorDialog.getColor(initial=currentColor, parent=option.widget)
            if newColor.isValid():
                model.setData(index, newColor, Qt.ItemDataRole.EditRole)
            return True
        return super().editorEvent(event, model, option, index)

    def paint(self, painter, option, index):
        super().paint(painter, option, index)

        color = index.data(Qt.ItemDataRole.DecorationRole)
        if not isinstance(color, QColor):
            return

        c = QColor(color)
        c.setAlpha(255)

        r = option.rect.adjusted(4, 4, -4, -4)

        painter.save()
        painter.setPen(QPen(Qt.GlobalColor.black, 1))
        painter.setBrush(QBrush(c))
        painter.drawRect(r)
        painter.restore()

    def sizeHint(self, option, index):
        base = super().sizeHint(option, index)
        return QSize(base.width(), max(base.height(), 24))
