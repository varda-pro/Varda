"""One ROI selection across the image, the ROI Manager and the spectral plot;
showing or hiding the selected ROIs; Zoom to and Pan to; Undo."""

import numpy as np
from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QAction, QKeySequence
from shapely.geometry import box

from varda.common.entities import Color, ROIMode
from varda.image_rendering.image_renderer import ImageRenderer
from varda.image_rendering.raster_view.image_viewport import ImageViewport
from varda.image_rendering.raster_view.overlay_handles import PyqtgraphROIOverlay
from varda.image_rendering.raster_view.roi_display_controller import (
    ROIDisplayController,
)
from varda.plotting.plot import VardaPlotWidget
from varda.rois.roi_collection import ROICollection
from varda.rois.roi_manager_widget import ROIManagerWidget
from varda.utilities.debug import generate_random_image

RED = Color(1.0, 0.0, 0.0, 0.5)
NO_KEYS = Qt.KeyboardModifier.NoModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier


def _setup(qtbot, make_split_image):
    """Three ROIs: a big one, a small one inside it, one elsewhere."""
    collection = ROICollection()
    big = collection.addROI(box(0, 0, 20, 20), "big", RED, ROIMode.POLYGON)
    small = collection.addROI(box(5, 5, 10, 10), "small", RED, ROIMode.POLYGON)
    other = collection.addROI(box(30, 2, 36, 8), "other", RED, ROIMode.POLYGON)
    plot = VardaPlotWidget()
    qtbot.addWidget(plot)
    manager = ROIManagerWidget(collection, make_split_image(40, 20, 3, 8, 4), plot)
    qtbot.addWidget(manager)
    return collection, manager, plot, (big, small, other)


class TestClickingTheImage:
    def test_a_click_selects_the_smallest_roi_under_it(self, qtbot, make_split_image):
        _c, manager, _plot, (big, small, other) = _setup(qtbot, make_split_image)
        emitted: list[list[int]] = []
        manager.sigSelectionChanged.connect(emitted.append)
        manager.selectAt(QPointF(7, 7), NO_KEYS)
        assert manager.selectedFids() == [small]
        assert emitted[-1] == [small]

    def test_clicking_the_same_place_again_goes_to_the_roi_beneath(
        self, qtbot, make_split_image
    ):
        _c, manager, _plot, (big, small, _other) = _setup(qtbot, make_split_image)
        manager.selectAt(QPointF(7, 7), NO_KEYS)
        manager.selectAt(QPointF(7.2, 7.1), NO_KEYS)
        assert manager.selectedFids() == [big]
        manager.selectAt(QPointF(7, 7), NO_KEYS)
        assert manager.selectedFids() == [small]

    def test_shift_click_adds_or_removes_an_roi(self, qtbot, make_split_image):
        _c, manager, _plot, (_big, small, other) = _setup(qtbot, make_split_image)
        manager.selectAt(QPointF(7, 7), NO_KEYS)
        manager.selectAt(QPointF(33, 5), SHIFT)
        assert manager.selectedFids() == [small, other]
        manager.selectAt(QPointF(33, 5), SHIFT)
        assert manager.selectedFids() == [small]

    def test_a_click_outside_every_roi_keeps_the_selection(
        self, qtbot, make_split_image
    ):
        """Clicking pixels to read their spectra doesn't lose the ROIs chosen."""
        _c, manager, _plot, (_big, small, _other) = _setup(qtbot, make_split_image)
        manager.selectAt(QPointF(7, 7), NO_KEYS)
        manager.selectAt(QPointF(25, 15), NO_KEYS)
        assert manager.selectedFids() == [small]

    def test_a_hidden_roi_cannot_be_clicked(self, qtbot, make_split_image):
        collection, manager, _plot, (big, small, _o) = _setup(qtbot, make_split_image)
        collection.setVisible(small, False)
        manager.selectAt(QPointF(7, 7), NO_KEYS)
        assert manager.selectedFids() == [big]


class TestThePlot:
    def test_plot_spectrum_plots_every_selected_roi(self, qtbot, make_split_image):
        _c, manager, plot, (big, small, _other) = _setup(qtbot, make_split_image)
        manager.selectFids([big, small])
        manager.plotButton.click()
        assert [curve.plotDataItem.name() for curve in plot.plots] == ["big", "small"]

    def test_selecting_an_roi_selects_its_spectrum(self, qtbot, make_split_image):
        _c, manager, plot, (big, small, _other) = _setup(qtbot, make_split_image)
        manager.plotSpectrum(big)
        manager.plotSpectrum(small)
        manager.selectFids([big])
        assert plot.selectedCurve is plot.plots[0]
        manager.selectFids([small])
        assert plot.selectedCurve is plot.plots[1]

    def test_clicking_a_spectrum_selects_its_roi(self, qtbot, make_split_image):
        _c, manager, plot, (big, small, _other) = _setup(qtbot, make_split_image)
        manager.plotSpectrum(big)
        manager.plotSpectrum(small)
        plot.selectPlot(plot.plots[1])
        assert manager.selectedFids() == [small]

    def test_a_removed_spectrum_is_forgotten(self, qtbot, make_split_image):
        _c, manager, plot, (big, _small, _other) = _setup(qtbot, make_split_image)
        manager.plotSpectrum(big)
        plot.removePlot(plot.plots[0])
        manager.selectFids([big])  # no error, nothing to select
        assert plot.selectedCurve is None


class TestTheImageShowsTheSelection:
    def test_every_selected_roi_is_highlighted(self, qtbot, make_split_image):
        collection, manager, _plot, (big, small, other) = _setup(
            qtbot, make_split_image
        )
        viewport = ImageViewport(
            ImageRenderer(image=generate_random_image((40, 40, 10)))
        )
        qtbot.addWidget(viewport)
        display = ROIDisplayController(collection)
        display.registerViewport("v", viewport)
        manager.sigSelectionChanged.connect(display.highlightROIs)

        manager.selectFids([big, other])

        def highlighted(fid: int) -> bool:
            handle = display._items["v"][fid]
            assert isinstance(handle, PyqtgraphROIOverlay)
            return handle.isHighlighted

        assert highlighted(big) and highlighted(other) and not highlighted(small)


class TestShowHideSelected:
    def test_show_and_hide_selected(self, qtbot, make_split_image):
        collection, manager, _plot, (big, small, other) = _setup(
            qtbot, make_split_image
        )
        assert not manager.hideSelectedButton.isEnabled()
        manager.selectFids([big, other])
        manager.hideSelectedButton.click()
        assert collection.hiddenFids() == {big, other}
        manager.selectFids([big])
        manager.showSelectedButton.click()
        assert collection.hiddenFids() == {other}


class TestZoomAndPan:
    def test_zoom_and_pan_ask_for_the_selected_rois_bounds(
        self, qtbot, make_split_image
    ):
        _c, manager, _plot, (_big, small, other) = _setup(qtbot, make_split_image)
        zooms: list[QRectF] = []
        pans: list[QRectF] = []
        manager.sigZoomRequested.connect(zooms.append)
        manager.sigPanRequested.connect(pans.append)
        manager.selectFids([small, other])
        manager.zoomToSelected()
        manager.panToSelected()
        assert zooms == [QRectF(5, 2, 31, 8)]
        assert pans == [QRectF(5, 2, 31, 8)]

    def test_the_row_menu_offers_zoom_and_pan(self, qtbot, make_split_image):
        _c, manager, _plot, (_big, small, _other) = _setup(qtbot, make_split_image)
        zooms: list[QRectF] = []
        manager.sigZoomRequested.connect(zooms.append)
        menu = manager.table._buildRowMenu(small)
        texts = [action.text() for action in menu.actions()]
        assert "Pan to ROI" in texts
        next(a for a in menu.actions() if a.text() == "Zoom to ROI").trigger()
        assert zooms == [QRectF(5, 5, 5, 5)]

    def test_the_menu_acts_on_all_selected_rows_when_one_of_them_is_clicked(
        self, qtbot, make_split_image
    ):
        _c, manager, _plot, (big, small, other) = _setup(qtbot, make_split_image)
        manager.selectFids([small, other])
        menu = manager.table._buildRowMenu(other)
        texts = [action.text() for action in menu.actions()]
        assert "Zoom to 2 ROIs" in texts
        assert "Hide 2 ROIs" in texts


class TestUndo:
    def test_undo_and_redo_buttons_say_what_they_do(self, qtbot, make_split_image):
        collection, manager, _plot, (big, small, _other) = _setup(
            qtbot, make_split_image
        )
        collection.clearHistory()
        assert not manager.undoButton.isEnabled()
        manager.selectFids([big, small])
        manager.deleteButton.click()
        assert manager.undoButton.isEnabled()
        assert "Delete 2 ROIs" in manager.undoButton.toolTip()
        assert "never changed" in manager.statusLabel.text()

        manager.undoAction.trigger()
        assert set(collection.fids) >= {big, small}
        assert manager.selectedFids() == [big, small]  # back, and selected
        manager.redoAction.trigger()
        assert big not in collection.fids

    def test_the_undo_shortcuts_are_the_standard_ones(self, qtbot, make_split_image):
        _c, manager, _plot, _fids = _setup(qtbot, make_split_image)
        assert isinstance(manager.undoAction, QAction)
        undo, redo = QKeySequence.StandardKey.Undo, QKeySequence.StandardKey.Redo
        assert manager.undoAction.shortcuts() == QKeySequence.keyBindings(undo)
        assert manager.redoAction.shortcuts() == QKeySequence.keyBindings(redo)

    def test_delete_key_in_the_table_deletes_the_selected_rows(
        self, qtbot, make_split_image
    ):
        collection, manager, _plot, (big, _small, _other) = _setup(
            qtbot, make_split_image
        )
        manager.selectFids([big])
        manager.table.setFocus()
        qtbot.keyClick(manager.table, Qt.Key.Key_Delete)
        assert big not in collection.fids


def test_the_whole_selection_survives_many_rois(qtbot, make_split_image):
    """Selecting thousands of imported footprints at once stays usable."""
    collection = ROICollection()
    fids = collection.addROIs([])  # nothing
    assert fids == []
    rng = np.random.default_rng(0)
    for x, y in rng.integers(0, 30, size=(200, 2)):
        collection.addROI(box(x, y, x + 3, y + 3), "f", RED, ROIMode.POLYGON)
    plot = VardaPlotWidget()
    qtbot.addWidget(plot)
    manager = ROIManagerWidget(collection, make_split_image(40, 40, 3, 8, 4), plot)
    qtbot.addWidget(manager)
    manager.selectAllButton.click()
    assert len(manager.selectedFids()) == 200
