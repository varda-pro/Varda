"""ROIs in the general workspace: a click on the image selects one, the
selection is highlighted, Zoom to and Pan to move the main view, and Undo
works from anywhere in the workspace."""

from PyQt6.QtCore import QRectF, Qt
from shapely.geometry import box

from varda.common.entities import Color, ROIMode
from varda.image_rendering.raster_view.viewport_tools.pixel_select_tool import (
    PixelSelectTool,
)
from varda.image_rendering.raster_view.viewport_tools.roi_tools import ROIDrawTool
from varda.utilities.debug import generate_random_image
from varda.workspaces.general_image_analysis import (
    GeneralImageAnalysisConfig,
    GeneralImageAnalysisWorkflow,
)

RED = Color(1.0, 0.0, 0.0, 0.5)


def _workflow(qtbot):
    workflow = GeneralImageAnalysisWorkflow(
        GeneralImageAnalysisConfig([generate_random_image((60, 80, 10))])
    )
    qtbot.addWidget(workflow)
    return workflow


def _clickMainView(qtbot, workflow) -> None:
    """A real mouse click in the middle of the main view."""
    widget = workflow.tripleRasterView.viewport2._gv.viewport()
    qtbot.mouseClick(widget, Qt.MouseButton.LeftButton, pos=widget.rect().center())
    qtbot.wait(20)


def _shown(qtbot, workflow):
    workflow.resize(1200, 800)
    workflow.show()
    qtbot.waitExposed(workflow)
    # an ROI over the whole image, so the middle of the main view is on it
    return workflow.roiCollection.addROI(box(0, 0, 80, 60), "a", RED, ROIMode.POLYGON)


def test_clicking_an_roi_with_no_tool_on_selects_and_highlights_it(qtbot):
    workflow = _workflow(qtbot)
    fid = _shown(qtbot, workflow)
    assert workflow.toolManager2.activeTool is None  # plain navigation
    _clickMainView(qtbot, workflow)
    assert workflow.roiManagerWidget.selectedFids() == [fid]
    handle = workflow.roiDisplayController._items["viewport2"][fid]
    assert handle.isHighlighted


def test_clicking_an_roi_with_pixel_select_on_selects_it_once(qtbot):
    workflow = _workflow(qtbot)
    fid = _shown(qtbot, workflow)
    workflow.roiCollection.addROI(box(0, 0, 80, 60), "b", RED, ROIMode.POLYGON)
    workflow.toolManager2.activateTool(PixelSelectTool)
    _clickMainView(qtbot, workflow)
    # one click picks one ROI (two would have cycled to the one beneath)
    assert len(workflow.roiManagerWidget.selectedFids()) == 1
    assert fid in workflow.roiCollection.fidsAt(40, 30)


def test_a_click_that_draws_an_roi_selects_nothing(qtbot):
    workflow = _workflow(qtbot)
    _shown(qtbot, workflow)
    workflow.toolManager2.activateTool(ROIDrawTool)
    _clickMainView(qtbot, workflow)
    assert workflow.roiManagerWidget.selectedFids() == []


def test_zoom_to_and_pan_to_move_the_main_view(qtbot):
    workflow = _workflow(qtbot)
    fid = workflow.roiCollection.addROI(box(60, 40, 64, 44), "a", RED, ROIMode.POLYGON)
    main = workflow.tripleRasterView.mainController
    workflow.roiManagerWidget.zoomTo([fid])
    rows, cols = main.imageWindow(60, 80)
    assert cols.start <= 60 and cols.stop >= 64
    assert rows.start <= 40 and rows.stop >= 44
    size = main.displayROI.size()

    other = workflow.roiCollection.addROI(box(5, 5, 7, 7), "b", RED, ROIMode.POLYGON)
    workflow.roiManagerWidget.panTo([other])
    assert main.displayROI.size() == size
    rows, cols = main.imageWindow(60, 80)
    assert cols.start <= 5 and rows.start <= 5


def test_undo_is_offered_to_the_whole_workspace(qtbot):
    workflow = _workflow(qtbot)
    assert workflow.roiManagerWidget.undoAction in workflow.actions()
    fid = workflow.roiCollection.addROI(box(1, 1, 5, 5), "a", RED, ROIMode.POLYGON)
    workflow.roiManagerWidget.deleteROIs([fid])
    workflow.roiManagerWidget.undoAction.trigger()
    assert workflow.roiCollection.fids == [fid]


def test_zoom_requests_carry_image_pixels(qtbot):
    workflow = _workflow(qtbot)
    fid = workflow.roiCollection.addROI(box(2, 3, 6, 9), "a", RED, ROIMode.POLYGON)
    zooms: list[QRectF] = []
    workflow.roiManagerWidget.sigZoomRequested.connect(zooms.append)
    workflow.roiManagerWidget.zoomTo([fid])
    assert zooms == [QRectF(2, 3, 4, 6)]
