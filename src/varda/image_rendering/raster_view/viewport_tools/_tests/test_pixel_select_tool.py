"""Pixel Select: a plain click selects, a plain drag still pans (release QA #5)."""

import pytest
from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtWidgets import QGraphicsRectItem

from varda.common.keys import controlClick
from varda.image_rendering.image_renderer import ImageRenderer
from varda.image_rendering.raster_view.image_viewport import ImageViewport
from varda.image_rendering.raster_view.viewport_tools.pixel_select_tool import (
    PixelSelectTool,
)
from varda.utilities.debug import generate_random_image

LEFT = Qt.MouseButton.LeftButton
NONE = Qt.KeyboardModifier.NoModifier
CTRL = Qt.KeyboardModifier.ControlModifier


@pytest.fixture
def viewport(qtbot):
    viewport = ImageViewport(ImageRenderer(image=generate_random_image((40, 60, 10))))
    qtbot.addWidget(viewport)
    viewport.resize(600, 400)
    viewport.show()
    qtbot.waitExposed(viewport)
    return viewport


@pytest.fixture
def selected(viewport):
    tool = PixelSelectTool(viewport)
    picks = []
    tool.sigPixelSelected.connect(picks.append)
    yield picks
    tool.deactivate()


def _surface(viewport):
    widget = viewport._gv.viewport()
    return widget, widget.rect().center()


def test_a_plain_click_selects_the_pixel(qtbot, viewport, selected):
    widget, center = _surface(viewport)
    qtbot.mouseClick(widget, LEFT, NONE, center)
    qtbot.wait(20)
    assert len(selected) == 1


def test_a_control_click_still_selects(qtbot, viewport, selected):
    widget, center = _surface(viewport)
    qtbot.mouseClick(widget, LEFT, CTRL, center)
    qtbot.wait(20)
    assert len(selected) == 1


def test_a_plain_drag_pans_and_selects_nothing(qtbot, viewport, selected):
    widget, center = _surface(viewport)
    before = viewport._vb.viewRange()
    qtbot.mousePress(widget, LEFT, NONE, center)
    for step in range(1, 6):
        qtbot.mouseMove(widget, center + QPoint(10 * step, 5 * step))
        qtbot.wait(5)
    qtbot.mouseRelease(widget, LEFT, NONE, center + QPoint(50, 25))
    qtbot.wait(20)
    assert selected == []
    assert viewport._vb.viewRange() != before


def test_the_hint_names_a_plain_click_and_this_platforms_key():
    hint = PixelSelectTool.toolDescription
    assert hint.startswith("Click a pixel")
    assert controlClick("drag") in hint
    assert "Ctrl/" not in hint and "Cmd" not in hint


def test_turning_it_on_shows_how_to_use_it(viewport):
    tool = PixelSelectTool(viewport)
    assert tool._textOverlay is not None
    tool.deactivate()


def test_the_hint_goes_once_a_pixel_is_selected(qtbot, viewport):
    """Release QA 0.12.0: the hint stayed over the image after use."""
    tool = PixelSelectTool(viewport)
    widget, center = _surface(viewport)
    qtbot.mouseClick(widget, LEFT, NONE, center)
    qtbot.wait(20)
    assert tool._textOverlay is None
    tool.deactivate()


class _ClickTaker(QGraphicsRectItem):
    """Stands in for an ROI or line handle that takes its clicks."""

    def mouseClickEvent(self, event):
        event.accept()


def test_a_click_an_item_on_the_image_takes_selects_nothing(qtbot, viewport, selected):
    handle = _ClickTaker(0, 0, 60, 40)  # covers the whole image
    handle.setZValue(10)
    viewport._vb.addItem(handle)
    widget, center = _surface(viewport)
    qtbot.mouseClick(widget, LEFT, NONE, center)
    qtbot.wait(20)
    assert selected == []


def test_a_click_reports_where_and_the_keys_held(qtbot, viewport):
    """For selecting the ROI under the pointer (Shift adds to the selection)."""
    tool = PixelSelectTool(viewport)
    clicks = []
    tool.sigClicked.connect(lambda pos, keys: clicks.append((pos, keys)))
    widget, center = _surface(viewport)
    qtbot.mouseClick(widget, LEFT, Qt.KeyboardModifier.ShiftModifier, center)
    qtbot.wait(20)
    tool.deactivate()
    assert len(clicks) == 1
    assert clicks[0][1] & Qt.KeyboardModifier.ShiftModifier
