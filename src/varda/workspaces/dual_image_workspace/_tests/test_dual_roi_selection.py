"""ROIs in the dual workspace: a click selects one, Zoom to moves both views,
and Undo works from anywhere in the workspace."""

import pytest
from PyQt6.QtCore import QRectF, Qt
from shapely.geometry import box

from varda.common.entities import Color, ROIMode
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


@pytest.mark.parametrize("side", [0, 1])
def test_a_click_on_either_view_selects_the_roi(qtbot, workspace, side):
    workspace.resize(1200, 800)
    workspace.show()
    qtbot.waitExposed(workspace)
    fid = workspace.roiCollection.addROI(box(0, 0, 60, 40), "a", RED, ROIMode.POLYGON)
    widget = workspace._allViewports()[side]._gv.viewport()
    qtbot.mouseClick(widget, Qt.MouseButton.LeftButton, pos=widget.rect().center())
    qtbot.wait(20)
    assert workspace.roiManagerWidget.selectedFids() == [fid]


def test_zoom_to_moves_both_views(workspace):
    fid = workspace.roiCollection.addROI(box(40, 20, 44, 24), "a", RED, ROIMode.POLYGON)
    workspace.roiManagerWidget.zoomTo([fid])
    for viewport in workspace._allViewports():
        assert viewport.viewRect().contains(QRectF(40, 20, 4, 4))
        assert viewport.viewRect().width() < 30


def test_undo_is_offered_to_the_whole_workspace(workspace):
    assert workspace.roiManagerWidget.undoAction in workspace.actions()
