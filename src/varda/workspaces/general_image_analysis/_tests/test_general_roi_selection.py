"""ROIs in the general workspace: a click on the image selects one, the
selection is highlighted, Zoom to and Pan to move the main view, and Undo
works from anywhere in the workspace."""

from PyQt6.QtCore import QPointF, QRectF, Qt
from shapely.geometry import box

from varda.common.entities import Color, ROIMode
from varda.image_rendering.raster_view.viewport_tools.pixel_select_tool import (
    PixelSelectTool,
)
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


def test_clicking_an_roi_on_the_main_view_selects_and_highlights_it(qtbot):
    workflow = _workflow(qtbot)
    fid = workflow.roiCollection.addROI(box(10, 10, 20, 20), "a", RED, ROIMode.POLYGON)
    workflow.toolManager2.activateTool(PixelSelectTool)
    tool = workflow.toolManager2.activeTool
    assert isinstance(tool, PixelSelectTool)
    tool.sigClicked.emit(QPointF(15, 15), Qt.KeyboardModifier.NoModifier)
    assert workflow.roiManagerWidget.selectedFids() == [fid]
    handle = workflow.roiDisplayController._items["viewport2"][fid]
    assert handle.isHighlighted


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
