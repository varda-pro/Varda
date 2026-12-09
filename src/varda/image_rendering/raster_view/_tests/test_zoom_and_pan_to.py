"""Zoom to and Pan to a region of the image: on a view that navigates itself,
and on the main view of the triple view, which a box on the overview drives."""

import numpy as np
import pytest
from PyQt6.QtCore import QRectF
from PyQt6.QtGui import QColor

from varda.common.entities import VardaRaster
from varda.image_loading.data_sources import ArrayDataSource
from varda.image_rendering.image_renderer import ImageRenderer
from varda.image_rendering.raster_view.image_viewport import ImageViewport
from varda.image_rendering.raster_view.region_controller import RegionController
from varda.rois.varda_roi import VardaROIItem


@pytest.fixture
def makeViewport(qtbot):
    def _make() -> ImageViewport:
        data = (np.random.default_rng(0).random((64, 128, 3)) * 255).astype(np.uint8)
        viewport = ImageViewport(
            ImageRenderer(VardaRaster.fromDataSource(ArrayDataSource(data)))
        )
        qtbot.addWidget(viewport)
        viewport.resize(300, 300)
        viewport.show()
        qtbot.wait(10)
        return viewport

    return _make


def _center(rect: QRectF) -> tuple[float, float]:
    return rect.center().x(), rect.center().y()


class TestOwnView:
    def test_zoom_to_shows_the_region_close_up(self, makeViewport):
        viewport = makeViewport()
        target = QRectF(40, 20, 8, 4)
        viewport.zoomTo(target)
        shown = viewport.viewRect()
        assert shown.contains(target)
        assert shown.width() < 30
        assert _center(shown) == pytest.approx(_center(target), abs=0.5)

    def test_pan_to_keeps_the_zoom_and_centers_the_region(self, makeViewport):
        viewport = makeViewport()
        viewport.zoomTo(QRectF(0, 0, 20, 20))
        before = viewport.viewRect()
        viewport.panTo(QRectF(90, 40, 4, 4))
        after = viewport.viewRect()
        assert after.width() == pytest.approx(before.width())
        assert after.height() == pytest.approx(before.height())
        assert _center(after) == pytest.approx((92, 42), abs=0.5)


class TestMainViewOfTheTripleView:
    @pytest.fixture
    def wired(self, makeViewport):
        source, target = makeViewport(), makeViewport()
        target.disableSelfUpdating()
        target.disableSelfNavigation()
        roi = VardaROIItem.rectROI((10, 10), (30, 20), -1, QColor(255, 0, 0, 0))
        return RegionController(source, target, roi), roi

    @staticmethod
    def _box(roi: VardaROIItem) -> QRectF:
        return QRectF(roi.pos().x(), roi.pos().y(), roi.size().x(), roi.size().y())

    def test_zoom_to_fits_the_box_around_the_region_keeping_its_shape(self, wired):
        controller, roi = wired
        controller.zoomTo(QRectF(60, 30, 10, 2))
        box = self._box(roi)
        assert box.contains(QRectF(60, 30, 10, 2))
        assert box.width() / box.height() == pytest.approx(30 / 20)
        assert box.width() < 30  # closer than before
        assert _center(box) == pytest.approx((65, 31), abs=0.5)

    def test_zoom_to_a_big_region_stays_on_the_image(self, wired):
        controller, roi = wired
        controller.zoomTo(QRectF(-50, -50, 400, 400))
        box = self._box(roi)
        assert QRectF(0, 0, 128, 64).contains(box)

    def test_pan_to_moves_the_box_without_resizing_it(self, wired):
        controller, roi = wired
        controller.panTo(QRectF(80, 30, 4, 4))
        box = self._box(roi)
        assert (box.width(), box.height()) == pytest.approx((30, 20))
        assert _center(box) == pytest.approx((82, 32), abs=0.5)

    def test_pan_to_an_edge_stops_at_the_image(self, wired):
        controller, roi = wired
        controller.panTo(QRectF(126, 62, 1, 1))
        box = self._box(roi)
        assert (box.right(), box.bottom()) == pytest.approx((128, 64))

    def test_the_main_view_follows(self, wired):
        controller, _roi = wired
        controller.zoomTo(QRectF(60, 30, 10, 2))
        window = controller.imageWindow(64, 128)
        assert window is not None
        rows, cols = window
        assert cols.start <= 60 and cols.stop >= 70
