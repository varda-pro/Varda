"""ROIs in the dual workspace: a click selects one, Zoom to moves both views,
and Undo works from anywhere in the workspace."""

import pytest
from PyQt6.QtCore import QPointF, QRectF, Qt
from shapely.geometry import box

from varda.common.entities import Color, ROIMode
from varda.image_rendering.raster_view.viewport_tools.pixel_select_tool import (
    PixelSelectTool,
)
from varda.utilities.debug import generate_random_image
from varda.workspaces.dual_image_workspace.dual_image_workspace import (
    DualImageWorkspace,
    DualImageWorkspaceConfig,
)

RED = Color(1.0, 0.0, 0.0, 0.5)


@pytest.fixture
def workspace(qtbot):
    primary, secondary = (generate_random_image((40, 60, 10)) for _ in range(2))
    config = DualImageWorkspaceConfig([primary, secondary])
    config.image2Param.set(secondary)
    workspace = DualImageWorkspace(config)
    qtbot.addWidget(workspace)
    return workspace


def test_a_click_on_either_view_selects_the_roi(workspace):
    fid = workspace.roiCollection.addROI(box(5, 5, 15, 15), "a", RED, ROIMode.POLYGON)
    manager = workspace._drawingToolManagers[-1]
    manager.activateTool(PixelSelectTool)
    manager.activeTool.sigClicked.emit(QPointF(10, 10), Qt.KeyboardModifier.NoModifier)
    assert workspace.roiManagerWidget.selectedFids() == [fid]


def test_zoom_to_moves_both_views(workspace):
    fid = workspace.roiCollection.addROI(box(40, 20, 44, 24), "a", RED, ROIMode.POLYGON)
    workspace.roiManagerWidget.zoomTo([fid])
    for viewport in workspace._allViewports():
        assert viewport.viewRect().contains(QRectF(40, 20, 4, 4))
        assert viewport.viewRect().width() < 30


def test_undo_is_offered_to_the_whole_workspace(workspace):
    assert workspace.roiManagerWidget.undoAction in workspace.actions()
