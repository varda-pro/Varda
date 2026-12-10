"""ROI manager widget: table + controls, owning ROI plotting + denominator state."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

import numpy as np
import pyqtgraph as pg
from PyQt6.QtCore import QItemSelection, QItemSelectionModel, QPointF, QRectF, Qt
from PyQt6.QtCore import pyqtSignal
from PyQt6.QtGui import QAction, QKeySequence
from PyQt6.QtWidgets import (
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QLabel,
    QWidget,
    QVBoxLayout,
    QCheckBox,
    QPushButton,
    QMessageBox,
)

from shapely.geometry import Polygon

from varda.common.keys import shortcutText
from varda.common.parameter_widgets import connectWhileAlive
from varda.geo.vector_files import EXPORT_FILE_FILTER
from varda.image_loading.crism_geometry import (
    ColumnGeometry,
    columnGeometryFor,
    COLUMNS,
    computeColumnLockedTranslation,
    geometryOverride,
    looksLikeCrism,
    wholePixels,
)
from varda.image_loading.crism_geometry_chooser import chooseGeometryButton
from varda.common.ui import FlowLayout
from varda.plotting.plot import Curve, VardaPlotWidget
from varda.rois.add_column_dialog import AddColumnDialog
from varda.rois.roi_calculations import AreaTask, CalculatedColumns
from varda.rois.mask_roi_dialog import NewClassFromMaskDialog
from varda.rois.roi_collection import ROICollection
from varda.rois.roi_drawing_state import ROIDrawingState
from varda.rois.roi_drawing_widgets import ROIClassPicker, ROIShapePicker
from varda.rois.roi_table_model import ROITableModel
from varda.rois.roi_table_view import ROITableView
from varda.spectral_libraries.spectrum import SpectrumOrigin
from varda.utilities.background import runInBackground
from varda.vector_import import ImportPlan, Target, addToROIs
from varda.vector_import_dialog import VectorImporter

if TYPE_CHECKING:
    from varda.common.entities import VardaRaster

logger = logging.getLogger(__name__)


class ROIManagerWidget(QWidget):
    """Table + controls for ROIs. Owns spectral plotting and denominator state.

    The workspace supplies the spectral ``image`` and the ``plotWidget`` to draw
    into; this widget computes mean and ratio spectra and plots them directly, so
    the plotting logic is not duplicated across workspaces.
    """

    sigSelectionChanged = pyqtSignal(list)  # the selected fids, in table order
    # Zoom to / Pan to: the selected ROIs' bounds, in image pixels
    sigZoomRequested = pyqtSignal(QRectF)
    sigPanRequested = pyqtSignal(QRectF)
    sigDenominatorChanged = pyqtSignal(object)  # emits fid (int) or None
    sigTemplateChanged = pyqtSignal(object)  # emits fid (int) or None

    def __init__(
        self,
        collection: ROICollection,
        image: VardaRaster,
        plotWidget: VardaPlotWidget,
        parent: QWidget | None = None,
        drawingState: ROIDrawingState | None = None,
        images: Sequence[VardaRaster] = (),
    ) -> None:
        """``images``: the project's images, offered (when on the same pixel
        grid as ``image``) for zonal-statistic columns."""
        super().__init__(parent)
        self._collection = collection
        self._image = image
        self._plotWidget = plotWidget
        self._denominatorFid: int | None = None
        self._templateFid: int | None = None
        # the curves plotted for each ROI, to select with it
        self._curves: dict[int, list[Curve]] = {}
        self._syncingPlot = False

        # Model / View
        self._images = images
        # pixel areas for area-weighted columns are computed in the background
        self.calculatedColumns = CalculatedColumns(
            collection, runner=self._computeInBackground
        )
        self._model = ROITableModel(
            collection, parent=self, calculated=self.calculatedColumns
        )
        self._table = ROITableView(self._model, parent=self)

        # Buttons
        self.selectAllButton = QPushButton("Select All")
        self.selectAllButton.clicked.connect(lambda: self._table.selectAll())
        self.deselectButton = QPushButton("Deselect")
        self.deselectButton.clicked.connect(lambda: self._table.clearSelection())

        # Hide All while any ROI is shown, Show All once they are all hidden
        self.visibilityButton = QPushButton()
        self.visibilityButton.setToolTip(
            "Hide or show every ROI on the image; untick one in the table to hide it"
        )
        self.visibilityButton.clicked.connect(self._toggleAllVisible)
        collection.sigVisibilityChanged.connect(
            lambda _: self._updateVisibilityButton()
        )
        collection.sigCollectionChanged.connect(self._updateVisibilityButton)
        self._updateVisibilityButton()

        self.showSelectedButton = QPushButton("Show Selected")
        self.showSelectedButton.setToolTip("Show the selected ROIs on the image")
        self.showSelectedButton.clicked.connect(lambda: self._setSelectedVisible(True))
        self.hideSelectedButton = QPushButton("Hide Selected")
        self.hideSelectedButton.setToolTip("Hide the selected ROIs on the image")
        self.hideSelectedButton.clicked.connect(lambda: self._setSelectedVisible(False))

        self.deleteButton = QPushButton("Delete Selected")
        self.deleteButton.setToolTip(
            "Remove the selected ROIs from Varda (Delete key). A file they "
            f"were imported from is never changed; {shortcutText('Ctrl+Z')} "
            "brings them back."
        )
        self.deleteButton.clicked.connect(self._deleteSelected)

        # Undo / Redo of adding and deleting ROIs (the collection's history)
        self.undoAction = QAction("Undo", self)
        self.undoAction.setShortcuts(QKeySequence.StandardKey.Undo)
        self.undoAction.triggered.connect(self.undo)
        self.redoAction = QAction("Redo", self)
        self.redoAction.setShortcuts(QKeySequence.StandardKey.Redo)
        self.redoAction.triggered.connect(self.redo)
        for action in self.historyActions:
            action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            self.addAction(action)
        self.undoButton = QPushButton("Undo")
        self.undoButton.clicked.connect(self.undo)
        collection.sigHistoryChanged.connect(self._updateHistory)
        # what was just deleted or undone, and that files are never changed
        self.statusLabel = QLabel()
        self.statusLabel.setWordWrap(True)
        self.statusLabel.setVisible(False)

        self.fromMaskButton = QPushButton("From Threshold or Mask…")
        self.fromMaskButton.setToolTip(
            "New ROI class from where a band is inside a range, or a mask is set"
        )
        self.fromMaskButton.clicked.connect(self._newClassFromMask)

        self._addColumnBtn = QPushButton("Add Column...")
        self._addColumnBtn.clicked.connect(self._addColumn)

        self._exportBtn = QPushButton("Export...")
        self._exportBtn.clicked.connect(self._exportCollection)
        self.importer = VectorImporter(Target.ROIS, image, self._addImported, self)
        self.importButton = QPushButton("Import…")
        self.importButton.setToolTip(
            "Add polygons from a vector file (shapefile, GeoPackage, GeoJSON, "
            "KML, …) as ROIs"
        )
        self.importButton.clicked.connect(self.importer.chooseFile)

        self.plotButton = QPushButton("Plot Spectrum")
        self.plotButton.setToolTip("Plot the mean spectrum of every selected ROI")
        self.plotButton.clicked.connect(self._plotSelected)

        # "Lock to sensor column" toggle for template placement, enabled only
        # when the image's CRISM detector columns are known; where they
        # aren't, the geometry file can be chosen by hand.
        self._lockColumnCheck = QCheckBox("Lock to sensor column")
        self.chooseGeometryButton = chooseGeometryButton(image, parent=self)
        self._refreshColumnLock()
        # the image outlives this widget
        connectWhileAlive(image.sigMetadataChanged, self._refreshColumnLock, self)

        # Layout
        btnRow = FlowLayout()  # wraps in a narrow dock
        for widget in (
            self.selectAllButton,
            self.deselectButton,
            self.visibilityButton,
            self.showSelectedButton,
            self.hideSelectedButton,
            self.deleteButton,
            self.undoButton,
            self.fromMaskButton,
            self._addColumnBtn,
            self.importButton,
            self._exportBtn,
            self.plotButton,
            self._lockColumnCheck,
            self.chooseGeometryButton,
        ):
            btnRow.addWidget(widget)

        layout = QVBoxLayout(self)
        if drawingState is not None:
            layout.addWidget(self._drawingBox(drawingState))
        layout.addLayout(btnRow)
        layout.addWidget(self.statusLabel)
        # a few rows at least: in a short dock the panel scrolls instead
        self._table.setMinimumHeight(140)
        layout.addWidget(self._table)

        # Forward table selection changes as fids. The model resets (losing
        # the selection) on every change, so follow the reset too.
        selModel = self._table.selectionModel()
        if selModel is not None:
            selModel.selectionChanged.connect(self._onSelectionChanged)
        self._model.modelReset.connect(self._onSelectionChanged)
        self._onSelectionChanged()
        self._updateHistory()
        # a curve clicked in the plot selects its ROI
        plotWidget.sigSelectedCurveChanged.connect(self._onCurveSelected)

        # Wire row context-menu actions
        self._table.sigPlotSpectrumRequested.connect(self.plotSpectrum)
        self._table.sigPlotRatioRequested.connect(self.plotRatioSpectrum)
        self._table.sigDenominatorSetRequested.connect(self.setDenominator)
        self._table.sigDenominatorClearRequested.connect(
            lambda: self.setDenominator(None)
        )
        self._table.sigTemplateSetRequested.connect(self.setTemplate)
        self._table.sigTemplateClearRequested.connect(lambda: self.setTemplate(None))
        self._table.sigZoomRequested.connect(self.zoomTo)
        self._table.sigPanRequested.connect(self.panTo)
        self._table.sigDeleteRequested.connect(self.deleteROIs)

        # Keep denominator state consistent if its ROI is deleted
        collection.sigROIRemoved.connect(self._onROIRemoved)

    @staticmethod
    def _drawingBox(state: ROIDrawingState) -> QGroupBox:
        box = QGroupBox("Draw")
        hint = QLabel(
            "Turn on <b>Draw ROI</b> under a view and draw. Shapes join the "
            "selected class until you start a new one."
        )
        hint.setWordWrap(True)
        # the hint above the form, not a row of it: a form layout can keep the
        # height it worked out for a wider dock, cutting the hint to one line
        form = QFormLayout()
        form.addRow("Shape:", ROIShapePicker(state))
        form.addRow(ROIClassPicker(state))
        layout = QVBoxLayout(box)
        layout.addWidget(hint)
        layout.addLayout(form)
        return box

    def _computeInBackground(
        self, task: AreaTask, onDone: Callable[[np.ndarray | None], None]
    ) -> None:
        """The calculated columns' runner: a failure counts as no areas."""

        def failed(_error: Exception) -> None:
            onDone(None)

        runInBackground(
            task, onDone, failed, description="Computing pixel areas", owner=self
        )

    @property
    def table(self) -> ROITableView:
        return self._table

    @property
    def model(self) -> ROITableModel:
        return self._model

    @property
    def denominatorFid(self) -> int | None:
        return self._denominatorFid

    @property
    def historyActions(self) -> tuple[QAction, QAction]:
        """Undo and Redo, for the workspace to add to itself as well, so
        their shortcuts work wherever in it the focus is."""
        return self.undoAction, self.redoAction

    def selectedFids(self) -> list[int]:
        """The fids of every selected row, in table order."""
        return self._table.selectedFids()

    def selectedFid(self) -> int | None:
        """Return the fid of the first selected row, or None."""
        fids = self.selectedFids()
        return fids[0] if fids else None

    # --- Selection ---

    def selectFids(self, fids: Sequence[int]) -> None:
        """Select exactly the rows of ``fids`` and scroll to the first."""
        selection = QItemSelection()
        rows = [self._model.rowForFid(fid) for fid in fids]
        rows = [row for row in rows if row is not None]
        last = self._model.columnCount() - 1
        for row in rows:
            selection.select(self._model.index(row, 0), self._model.index(row, last))
        selModel = self._table.selectionModel()
        if selModel is None:
            return
        flags = QItemSelectionModel.SelectionFlag
        selModel.select(selection, flags.ClearAndSelect | flags.Rows)
        if rows:
            current = self._model.index(rows[-1], 0)
            selModel.setCurrentIndex(current, flags.NoUpdate)
            self._table.scrollTo(self._model.index(rows[0], 0))

    def selectAt(self, imagePos: QPointF, modifiers: Qt.KeyboardModifier) -> None:
        """Select the ROI under a click on the image (``imagePos`` in image
        pixels): the smallest visible one, or, when that one alone is
        selected already, the next one beneath it, so clicking again steps
        through overlapping ROIs. With Shift, add it to the selection or take
        it out. A click on no ROI leaves the selection as it is."""
        under = self._collection.fidsAt(imagePos.x(), imagePos.y())
        if not under:
            return
        selected = self.selectedFids()
        if modifiers & Qt.KeyboardModifier.ShiftModifier:
            fid = under[0]
            self.selectFids(
                [f for f in selected if f != fid]
                if fid in selected
                else [*selected, fid]
            )
            return
        if len(selected) == 1 and selected[0] in under:
            self.selectFids([under[(under.index(selected[0]) + 1) % len(under)]])
        else:
            self.selectFids([under[0]])

    # --- Zoom to / Pan to ---

    def _bounds(self, fids: Sequence[int]) -> QRectF | None:
        bounds = self._collection.pixelBounds(fids)
        if bounds is None:
            return None
        left, top, right, bottom = bounds
        return QRectF(left, top, right - left, bottom - top)

    def zoomTo(self, fids: Sequence[int]) -> None:
        """Ask the workspace to show these ROIs close up in the main view."""
        bounds = self._bounds(fids)
        if bounds is not None:
            self.sigZoomRequested.emit(bounds)

    def panTo(self, fids: Sequence[int]) -> None:
        """Ask the workspace to center the main view on these ROIs, at the
        zoom it has."""
        bounds = self._bounds(fids)
        if bounds is not None:
            self.sigPanRequested.emit(bounds)

    def zoomToSelected(self) -> None:
        self.zoomTo(self.selectedFids())

    def panToSelected(self) -> None:
        self.panTo(self.selectedFids())

    # --- Deleting and Undo ---

    def deleteROIs(self, fids: Sequence[int]) -> None:
        """Delete ROIs from Varda; Undo brings them back. Files they came
        from are never changed (the ROIs were read from them)."""
        if not fids:
            return
        self._collection.removeROIs(fids)
        count, them = (
            (f"{len(fids)} ROIs", "them") if len(fids) > 1 else ("1 ROI", "it")
        )
        self._showStatus(
            f"Deleted {count} in Varda; files are never changed. "
            f"{shortcutText('Ctrl+Z')} brings {them} back."
        )

    def undo(self) -> None:
        self._stepHistory(self._collection.undo, "Undid")

    def redo(self) -> None:
        self._stepHistory(self._collection.redo, "Redid")

    def _stepHistory(self, step: Callable[[], str | None], verb: str) -> None:
        """Undo or redo, then select the ROIs that came back."""
        before = set(self._collection.fids)
        done = step()
        if done is None:
            return
        self._showStatus(f"{verb}: {done}.")
        back = [fid for fid in self._collection.fids if fid not in before]
        if back:
            self.selectFids(back)

    def _showStatus(self, text: str) -> None:
        self.statusLabel.setText(text)
        self.statusLabel.setVisible(True)

    def _updateHistory(self) -> None:
        undo, redo = self._collection.undoText(), self._collection.redoText()
        self.undoAction.setEnabled(undo is not None)
        self.redoAction.setEnabled(redo is not None)
        self.undoAction.setText(f"Undo {undo}" if undo else "Undo")
        self.redoAction.setText(f"Redo {redo}" if redo else "Redo")
        self.undoButton.setEnabled(undo is not None)
        keys = shortcutText("Ctrl+Z")
        self.undoButton.setToolTip(
            f"Undo {undo} ({keys}; Redo: {shortcutText('Ctrl+Shift+Z')})"
            if undo
            else f"Undo adding or deleting ROIs ({keys})"
        )

    # --- Plot link ---

    def _rememberCurve(self, fid: int, curve: Curve | None) -> None:
        if curve is not None:
            self._curves.setdefault(fid, []).append(curve)

    def _plottedCurves(self, fid: int) -> list[Curve]:
        """The curves of ``fid`` still on the plot."""
        shown = [c for c in self._curves.get(fid, []) if c in self._plotWidget.plots]
        self._curves[fid] = shown
        return shown

    def _selectCurveOf(self, fid: int) -> None:
        curves = self._plottedCurves(fid)
        if not curves or self._plotWidget.selectedCurve in curves:
            return
        self._syncingPlot = True
        try:
            self._plotWidget.selectPlot(curves[-1])
        finally:
            self._syncingPlot = False

    def _onCurveSelected(self, curve: Curve | None) -> None:
        if curve is None or self._syncingPlot:
            return
        for fid, curves in self._curves.items():
            if curve in curves and fid in self._collection.fids:
                if self.selectedFids() != [fid]:
                    self.selectFids([fid])
                return

    # --- Plotting / ratio ---

    def setDenominator(self, fid: int | None) -> None:
        """Set (or clear, with None) the ratio reference ROI."""
        if fid == self._denominatorFid:
            return
        self._denominatorFid = fid
        self._model.setDenominatorFid(fid)
        self.sigDenominatorChanged.emit(fid)

    @property
    def templateFid(self) -> int | None:
        return self._templateFid

    def _refreshColumnLock(self) -> None:
        """Enable the column lock when the detector columns are known; offer
        to choose the geometry file when they aren't, or one was chosen."""
        geometry = self._columnGeometry()
        crism = looksLikeCrism(self._image)
        self._lockColumnCheck.setEnabled(geometry is not None)
        if geometry is None:
            self._lockColumnCheck.setChecked(False)
            self._lockColumnCheck.setToolTip(
                "No CRISM detector columns for this image: no geometry file "
                "with an IR Sample band beside it or its source, and it is "
                "not an unprojected CRISM image. Choose the IN file by hand."
                if crism
                else "No sensor detector columns for this image (column lock "
                "is for CRISM images)"
            )
        else:
            self._lockColumnCheck.setToolTip(
                f"Detector columns from {geometry.source} ({geometry.route})"
            )
        # offered only where it can help: a CRISM image without columns, or
        # one whose file was chosen by hand (to change it)
        self.chooseGeometryButton.setVisible(
            (geometry is None and crism) or bool(geometryOverride(self._image, COLUMNS))
        )

    @property
    def lockColumn(self) -> bool:
        """Whether template placement should snap to the same sensor column."""
        return self._lockColumnCheck.isChecked()

    def setTemplate(self, fid: int | None) -> None:
        """Set (or clear, with None) the ROI used as a placement template."""
        if fid == self._templateFid:
            return
        self._templateFid = fid
        self._model.setTemplateFid(fid)
        self.sigTemplateChanged.emit(fid)

    def placeTemplate(self, clickRow: int, clickCol: int) -> None:
        """Stamp a copy of the template ROI centered on the clicked pixel.

        When ``self.lockColumn`` is set and a CRISM DDR resolves, the horizontal
        shift is chosen so the copy sits on the template's detector column;
        otherwise a plain centroid-to-click translation is used.
        """
        if self._templateFid is None:
            QMessageBox.information(
                self,
                "No template set",
                "Right-click an ROI and choose 'Set as Template' first, then "
                "right-click the image to place a copy.",
            )
            return

        template = self._collection.getROI(self._templateFid)
        pixelCoords = self._collection.getPixelCoordinates(
            self._templateFid
        )  # (N,2) col,row
        # Polygon coordinates are pixel corners, so center the copy on the
        # clicked pixel's center (c + 0.5), not its top-left corner. Use the
        # true centroid (the stored ring repeats its first vertex, which would
        # bias a vertex mean) and shift by whole pixels so the copy is an exact
        # pixel-set translate of the template.
        centroid = Polygon(pixelCoords).centroid
        dx = wholePixels((float(clickCol) + 0.5) - centroid.x)
        dy = wholePixels((float(clickRow) + 0.5) - centroid.y)

        if self.lockColumn:
            colGeom = self._columnGeometry()
            if colGeom is not None:
                locked = computeColumnLockedTranslation(
                    pixelCoords, clickRow=clickRow, clickCol=clickCol, geometry=colGeom
                )
                if locked is not None:
                    dx, dy = locked

        newPixels = pixelCoords + np.array([dx, dy])
        if self._image.hasGeospatialData:
            geometry = Polygon(self._image.imageToGeo(newPixels))
        else:
            geometry = Polygon(newPixels)

        self._collection.addROI(
            geometry=geometry,
            name=f"{template.name} copy",
            color=template.color,
            roiType=template.roiType,
        )

    def plotSpectrum(self, fid: int) -> None:
        """Plot the mean spectrum of an ROI, shaded with a +/- std-dev band."""
        stats = self._collection.getROIStatistics(fid, self._image)
        if stats["pixel_count"] == 0:
            logger.warning("ROI fid=%d has no pixels", fid)
            return
        mean = np.asarray(stats["mean"])
        std = np.asarray(stats["std"])
        wavelengths = self._plotWidget.xValuesFor(self._image, len(mean))
        roi = self._collection.getROI(fid)

        fillColor = roi.color.toQColor()
        fillColor.setAlpha(50)
        curve = self._plotWidget.plotWithFill(
            wavelengths,
            mean,
            yLower=mean - std,
            yUpper=mean + std,
            fillBrush=pg.mkBrush(fillColor),
            color=roi.color,
            name=roi.name,
            std=std,
            count=np.asarray(stats["valid_count"]),
        )
        curve.origin = SpectrumOrigin(
            self._image.name,
            self._image.filePath or "",
            f"ROI “{roi.name}”",
            int(np.asarray(stats["pixel_count"])),
        )
        self._rememberCurve(fid, curve)

    def plotRatioSpectrum(self, fid: int) -> None:
        """Plot an ROI's mean spectrum divided by the denominator's mean."""
        if self._denominatorFid is None:
            QMessageBox.information(
                self,
                "No denominator set",
                "Right-click an ROI and choose 'Set as Denominator' first, "
                "then plot a ratio spectrum.",
            )
            return
        ratio = self._collection.getRatioSpectrum(
            fid, self._denominatorFid, self._image
        )
        numerator = self._collection.getROI(fid)
        denominator = self._collection.getROI(self._denominatorFid)
        wavelengths = VardaPlotWidget.getPlottableWavelengths(
            self._image, len(ratio.values)
        )
        curve = self._plotWidget.plot(
            wavelengths,
            ratio.values,
            color=numerator.color,
            name=f"{numerator.name} / {denominator.name}",
        )
        self._rememberCurve(fid, curve)

    # --- Internal handlers ---

    def _onSelectionChanged(self, *_args) -> None:
        fids = self.selectedFids()
        for button in (
            self.plotButton,
            self.showSelectedButton,
            self.hideSelectedButton,
            self.deleteButton,
        ):
            button.setEnabled(bool(fids))
        self.sigSelectionChanged.emit(fids)
        # the ROI just clicked (the current row), or the last selected
        current = self._model.fidForRow(self._table.currentIndex().row())
        fid = current if current in fids else (fids[-1] if fids else None)
        if fid is not None:
            self._selectCurveOf(fid)

    def _onROIRemoved(self, fid: int) -> None:
        if fid == self._denominatorFid:
            self.setDenominator(None)
        if fid == self._templateFid:
            self.setTemplate(None)

    def _columnGeometry(self) -> ColumnGeometry | None:
        """The image's detector columns (backplane or unprojected CRISM grid)."""
        image = self._image
        geometry = columnGeometryFor(image)
        if geometry is None or geometry.ir_sample.shape != (image.height, image.width):
            return None
        return geometry

    def _plotSelected(self) -> None:
        for fid in self.selectedFids():
            self.plotSpectrum(fid)

    def _setSelectedVisible(self, visible: bool) -> None:
        self._collection.setVisibleFids(self.selectedFids(), visible)

    def _anyVisible(self) -> bool:
        return any(self._collection.isVisible(fid) for fid in self._collection.fids)

    def _toggleAllVisible(self) -> None:
        self._collection.setAllVisible(not self._anyVisible())

    def _updateVisibilityButton(self) -> None:
        anyShown = self._anyVisible() or len(self._collection) == 0
        self.visibilityButton.setText("Hide All" if anyShown else "Show All")
        self.visibilityButton.setEnabled(len(self._collection) > 0)

    def _deleteSelected(self) -> None:
        self.deleteROIs(self.selectedFids())

    def _newClassFromMask(self) -> None:
        NewClassFromMaskDialog(
            self._collection, self._image, [self._image, *self._images], parent=self
        ).exec()

    def _addColumn(self) -> None:
        images = [self._image, *self._images]
        AddColumnDialog(self.calculatedColumns, images, parent=self).exec()

    def _addImported(self, plan: ImportPlan) -> None:
        addToROIs(self._collection, plan)

    def _exportCollection(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Export ROIs", "rois.geojson", EXPORT_FILE_FILTER
        )
        if not path:
            return
        try:
            self._collection.toFile(path)
        except (OSError, ValueError) as error:
            logger.exception("Exporting ROIs failed")
            QMessageBox.warning(self, "Export ROIs", str(error))
