"""A plain click on the image is reported (where, and the keys held) whatever
tool is on, so a click on an ROI can select it; a tool that draws with
clicks takes them instead."""

import pytest
from PyQt6.QtCore import QPointF, Qt

from varda.image_rendering.image_renderer import ImageRenderer
from varda.image_rendering.raster_view.image_viewport import ImageViewport
from varda.image_rendering.raster_view.viewport_tools.pixel_select_tool import (
    PixelSelectTool,
)
from varda.image_rendering.raster_view.viewport_tools.roi_tools import ROIDrawTool
from varda.utilities.debug import generate_random_image

LEFT = Qt.MouseButton.LeftButton
SHIFT = Qt.KeyboardModifier.ShiftModifier
NONE = Qt.KeyboardModifier.NoModifier


@pytest.fixture
def viewport(qtbot):
    viewport = ImageViewport(ImageRenderer(image=generate_random_image((40, 60, 10))))
    qtbot.addWidget(viewport)
    viewport.resize(600, 400)
    viewport.show()
    qtbot.waitExposed(viewport)
    return viewport


@pytest.fixture
def clicks(viewport):
    seen: list[tuple[QPointF, Qt.KeyboardModifier]] = []
    viewport.sigClicked.connect(lambda pos, keys: seen.append((pos, keys)))
    return seen


def _click(qtbot, viewport, keys=NONE) -> None:
    widget = viewport._gv.viewport()
    qtbot.mouseClick(widget, LEFT, keys, widget.rect().center())
    qtbot.wait(20)


def test_a_click_with_no_tool_on_is_reported(qtbot, viewport, clicks):
    _click(qtbot, viewport, SHIFT)
    assert len(clicks) == 1
    pos, keys = clicks[0]
    assert 0 <= pos.x() <= 60 and 0 <= pos.y() <= 40  # image pixels
    assert keys & SHIFT


def test_a_click_with_pixel_select_on_is_reported(qtbot, viewport, clicks):
    tool = PixelSelectTool(viewport)
    _click(qtbot, viewport)
    tool.deactivate()
    assert len(clicks) == 1


def test_a_click_that_draws_is_not_reported(qtbot, viewport, clicks):
    tool = ROIDrawTool(viewport)
    tool.activate()
    _click(qtbot, viewport)
    tool.deactivate()
    assert clicks == []
