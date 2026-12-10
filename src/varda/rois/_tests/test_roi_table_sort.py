"""Sorting the ROI table by a column (clicking its header)."""

import numpy as np
from PyQt6.QtCore import QPoint, Qt
from shapely.geometry import box

from varda.common.entities import Color, ROIMode
from varda.rois.roi_collection import ROICollection
from varda.rois.roi_table_model import ROITableModel
from varda.rois.roi_table_view import ROITableView

RED = Color(1.0, 0.0, 0.0, 0.5)
ASC = Qt.SortOrder.AscendingOrder
DESC = Qt.SortOrder.DescendingOrder


def _collection(names: list[str]) -> ROICollection:
    c = ROICollection()
    for i, name in enumerate(names):
        c.addROI(box(i, i, i + 1, i + 1), name, RED, ROIMode.RECTANGLE)
    return c


def _names(model: ROITableModel) -> list[str]:
    return [model.index(row, 1).data() for row in range(model.rowCount())]


def _column(model: ROITableModel, name: str) -> int:
    headers = [
        model.headerData(c, Qt.Orientation.Horizontal)
        for c in range(model.columnCount())
    ]
    return headers.index(name)


def test_class_sorts_in_natural_case_insensitive_order(qtbot):
    model = ROITableModel(_collection(["ROI 10", "roi 2", "Basalt", "ROI 1"]))
    model.sort(1, ASC)
    assert _names(model) == ["Basalt", "ROI 1", "roi 2", "ROI 10"]
    model.sort(1, DESC)
    assert _names(model) == ["ROI 10", "roi 2", "ROI 1", "Basalt"]


def test_numbers_sort_by_value_and_blanks_stay_last(qtbot):
    c = _collection(["a", "b", "c", "d"])
    c.addColumn("depth")
    for fid, depth in zip(c.fids, [10.0, np.nan, 9.5, 100.0]):
        c.setProperty(fid, "depth", depth)
    model = ROITableModel(c)
    depth = _column(model, "depth")
    model.sort(depth, ASC)
    assert _names(model) == ["c", "a", "d", "b"]
    model.sort(depth, DESC)
    assert _names(model) == ["d", "a", "c", "b"]  # the blank is still last


def test_fid_column_sorts_numerically(qtbot):
    model = ROITableModel(_collection([f"r{i}" for i in range(12)]))
    model.sort(0, DESC)
    fids = [model.fidForRow(row) for row in range(model.rowCount())]
    assert fids == sorted(fids, reverse=True)


def test_the_sort_holds_when_rois_are_added(qtbot):
    c = _collection(["b", "d"])
    model = ROITableModel(c)
    model.sort(1, ASC)
    c.addROI(box(0, 0, 1, 1), "a", RED, ROIMode.RECTANGLE)
    c.addROI(box(0, 0, 1, 1), "c", RED, ROIMode.RECTANGLE)
    assert _names(model) == ["a", "b", "c", "d"]


def test_rows_and_fids_follow_the_sort(qtbot):
    c = _collection(["b", "a"])
    model = ROITableModel(c)
    model.sort(1, ASC)
    a, b = c.fids[1], c.fids[0]
    assert model.fidForRow(0) == a and model.rowForFid(a) == 0
    assert model.rowForFid(b) == 1


def test_clearing_the_sort_restores_fid_order(qtbot):
    c = _collection(["b", "a", "c"])
    model = ROITableModel(c)
    model.sort(1, ASC)
    model.sort(-1, ASC)
    assert _names(model) == ["b", "a", "c"]


def test_header_clicks_sort_reverse_then_go_back_to_fid_order(qtbot):
    model = ROITableModel(_collection(["b", "c", "a"]))
    view = ROITableView(model)
    qtbot.addWidget(view)
    view.resize(500, 300)
    view.show()
    qtbot.waitExposed(view)
    assert _names(model) == ["b", "c", "a"]  # FID order until a header is clicked
    header = view.horizontalHeader()
    assert header is not None
    where = QPoint(header.sectionViewportPosition(1) + 10, header.height() // 2)

    def click() -> None:
        qtbot.mouseClick(header.viewport(), Qt.MouseButton.LeftButton, pos=where)

    click()
    assert _names(model) == ["a", "b", "c"]
    click()
    assert _names(model) == ["c", "b", "a"]
    click()
    assert _names(model) == ["b", "c", "a"]


def test_sorting_keeps_the_selection(qtbot):
    c = _collection(["b", "c", "a"])
    model = ROITableModel(c)
    view = ROITableView(model)
    qtbot.addWidget(view)
    view.selectRow(0)  # "b"
    chosen = view.selectedFids()
    view.sortByColumn(1, DESC)
    assert view.selectedFids() == chosen
    assert view.currentIndex().row() == model.rowForFid(chosen[0])
