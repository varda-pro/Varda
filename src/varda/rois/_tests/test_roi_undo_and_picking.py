"""ROICollection: undoing adds and deletes, finding the ROIs under a pixel,
their pixel bounds, and showing or hiding several at once."""

import pytest
from affine import Affine
from pyproj import CRS
from shapely.geometry import box

from varda.common.entities import Color, ROIMode
from varda.rois.roi_collection import NewROI, ROICollection
from varda.rois.roi_json import roisFromJson, roisToJson

RED = Color(1.0, 0.0, 0.0, 0.5)


def _add(collection: ROICollection, x0, y0, x1, y1, name="A", **properties) -> int:
    return collection.addROI(
        box(x0, y0, x1, y1), name, RED, ROIMode.POLYGON, **properties
    )


class TestUndo:
    def test_undoing_a_delete_brings_the_roi_back_with_its_fid_and_values(
        self,
    ) -> None:
        collection = ROICollection()
        _add(collection, 0, 0, 10, 10, name="first")
        fid = _add(collection, 20, 20, 30, 30, name="second", note="keep me")
        collection.removeROIs([fid])

        assert collection.undo() == "Delete ROI"
        assert collection.fids == [0, fid]
        roi = collection.getROI(fid)
        assert roi.name == "second"
        assert roi.properties["note"] == "keep me"

    def test_a_multi_row_delete_is_one_undo_step_and_keeps_table_order(
        self,
    ) -> None:
        collection = ROICollection()
        fids = [_add(collection, i, i, i + 5, i + 5) for i in range(4)]
        collection.removeROIs([fids[0], fids[2]])

        assert collection.undoText() == "Delete 2 ROIs"
        collection.undo()
        assert collection.fids == fids

    def test_a_restored_roi_keeps_being_hidden(self) -> None:
        collection = ROICollection()
        fid = _add(collection, 0, 0, 10, 10)
        collection.setVisible(fid, False)
        collection.removeROIs([fid])
        collection.undo()
        assert not collection.isVisible(fid)

    def test_undo_then_redo_deletes_again(self) -> None:
        collection = ROICollection()
        fid = _add(collection, 0, 0, 10, 10)
        collection.removeROIs([fid])
        collection.undo()
        assert collection.redoText() == "Delete ROI"
        collection.redo()
        assert collection.fids == []

    def test_undoing_an_add_removes_it_and_redo_brings_it_back(self) -> None:
        collection = ROICollection()
        fids = collection.addROIs(
            [NewROI(box(0, 0, 5, 5), "imported", RED, ROIMode.POLYGON)] * 3
        )
        assert collection.undoText() == "Add 3 ROIs"
        collection.undo()
        assert collection.fids == []
        collection.redo()
        assert collection.fids == fids

    def test_undo_follows_the_order_of_what_was_done(self) -> None:
        collection = ROICollection()
        kept = _add(collection, 0, 0, 10, 10)
        drawn = _add(collection, 20, 20, 30, 30)
        collection.removeROIs([kept])

        collection.undo()  # the delete
        assert set(collection.fids) == {kept, drawn}
        collection.undo()  # the second drawing
        assert collection.fids == [kept]

    def test_a_new_change_clears_redo(self) -> None:
        collection = ROICollection()
        fid = _add(collection, 0, 0, 10, 10)
        collection.removeROIs([fid])
        collection.undo()
        _add(collection, 5, 5, 6, 6)
        assert not collection.canRedo()

    def test_signals_tell_the_views_what_came_back(self) -> None:
        collection = ROICollection()
        fid = _add(collection, 0, 0, 10, 10)
        collection.removeROIs([fid])
        added: list[list[int]] = []
        history: list[None] = []
        collection.sigROIsAdded.connect(added.append)
        collection.sigHistoryChanged.connect(lambda: history.append(None))
        collection.undo()
        assert added == [[fid]]
        assert history

    def test_a_column_removed_after_a_delete_stays_removed_on_undo(self) -> None:
        collection = ROICollection()
        collection.addColumn("note")
        fid = _add(collection, 0, 0, 10, 10)
        collection.removeROIs([fid])
        collection.removeColumn("note")
        collection.undo()
        assert "note" not in collection.userColumns

    def test_nothing_to_undo_returns_none(self) -> None:
        collection = ROICollection()
        assert not collection.canUndo()
        assert collection.undo() is None
        assert collection.redo() is None

    def test_a_restored_session_starts_with_nothing_to_undo(self) -> None:
        source = ROICollection()
        _add(source, 0, 0, 10, 10)
        restored = ROICollection()
        roisFromJson(roisToJson(source), restored)
        assert len(restored) == 1
        assert not restored.canUndo()

    def test_a_new_georeference_clears_the_history(self) -> None:
        collection = ROICollection()
        fid = _add(collection, 0, 0, 10, 10)
        collection.removeROIs([fid])
        collection.setGeoreference(CRS.from_epsg(32612), Affine(2, 0, 100, 0, -2, 50))
        assert not collection.canUndo()


class TestPicking:
    def test_the_smallest_visible_roi_under_the_pixel_comes_first(self) -> None:
        collection = ROICollection()
        big = _add(collection, 0, 0, 100, 100)
        small = _add(collection, 10, 10, 20, 20)
        hidden = _add(collection, 12, 12, 14, 14)
        collection.setVisible(hidden, False)
        _add(collection, 50, 50, 60, 60)  # elsewhere

        assert collection.fidsAt(13, 13) == [small, big]
        assert collection.fidsAt(200, 200) == []

    def test_picking_reads_pixels_through_the_georeference(self) -> None:
        transform = Affine(2, 0, 1000, 0, -2, 500)  # 2 m pixels
        collection = ROICollection(crs=CRS.from_epsg(32612), transform=transform)
        # pixels (10..20, 10..20) in map coordinates
        x0, y0 = transform * (10, 20)
        x1, y1 = transform * (20, 10)
        fid = collection.addROI(box(x0, y0, x1, y1), "A", RED, ROIMode.POLYGON)
        assert collection.fidsAt(15, 15) == [fid]
        assert collection.fidsAt(5, 5) == []


class TestBoundsAndVisibility:
    def test_pixel_bounds_cover_every_roi_given(self) -> None:
        transform = Affine(2, 0, 1000, 0, -2, 500)
        collection = ROICollection(crs=CRS.from_epsg(32612), transform=transform)
        a = collection.addROI(
            box(*(transform * (10, 30)), *(transform * (20, 10))),
            "A",
            RED,
            ROIMode.POLYGON,
        )
        b = collection.addROI(
            box(*(transform * (40, 60)), *(transform * (50, 50))),
            "B",
            RED,
            ROIMode.POLYGON,
        )
        assert collection.pixelBounds([a]) == pytest.approx((10, 10, 20, 30))
        assert collection.pixelBounds([a, b]) == pytest.approx((10, 10, 50, 60))
        assert collection.pixelBounds([]) is None

    def test_show_and_hide_several(self) -> None:
        collection = ROICollection()
        fids = [_add(collection, i, i, i + 1, i + 1) for i in range(3)]
        changed: list[int] = []
        collection.sigVisibilityChanged.connect(changed.append)

        collection.setVisibleFids(fids[:2], False)
        assert collection.hiddenFids() == set(fids[:2])
        collection.setVisibleFids([fids[0]], True)
        assert collection.hiddenFids() == {fids[1]}
        assert changed == [fids[0], fids[1], fids[0]]

    def test_show_only_several(self) -> None:
        collection = ROICollection()
        fids = [_add(collection, i, i, i + 1, i + 1) for i in range(3)]
        collection.showOnlyFids([fids[0], fids[2]])
        assert collection.hiddenFids() == {fids[1]}
