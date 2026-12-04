"""Kept layers in the Find Data workspace: one search's footprints stay on the
map, in their own color, while another collection is searched (CTX over
CRISM MTRDRs, say)."""

import numpy as np
import pytest
import shapely
from PyQt6.QtCore import Qt

from varda.catalogs import registry
from varda.catalogs.catalog import Catalog, Collection, Product, SearchPage
from varda.catalogs.sources import sourceKey
from varda.common.layout_audit import assertNothingClipped
from varda.workspaces.find_data.find_data_workspace import FindDataWorkspace
from varda.workspaces.find_data.projection import MapProjection

MTRDR = [Product("m1", "FRT0000A", "mtrdr", shapely.box(77.0, 18.0, 77.5, 18.5))]
CTX = [
    Product("c1", "CTX over it", "ctx", shapely.box(77.2, 18.2, 77.8, 18.8)),
    Product("c2", "CTX elsewhere", "ctx", shapely.box(80.0, 20.0, 80.5, 20.5)),
]


class TwoCollections(Catalog):
    catalogId = "two"
    name = "Two collections"
    description = "CRISM MTRDRs and CTX images on Mars."

    def collections(self):
        return [
            Collection("mtrdr", "CRISM MTRDR", "Mars"),
            Collection("ctx", "CTX EDR", "Mars"),
        ]

    def search(self, query, progress):
        found = MTRDR if query.collection == "mtrdr" else CTX
        if query.collection == "ctx" and query.page is None:
            return SearchPage(tuple(found[:1]), nextPage=1, total=2)
        return SearchPage(tuple(found[1:] if query.page else found), total=len(found))

    def files(self, product):
        return []


@pytest.fixture
def workspace(qtbot, monkeypatch):
    monkeypatch.setattr(registry, "catalogRegistry", [TwoCollections])
    widget = FindDataWorkspace([])
    qtbot.addWidget(widget)
    qtbot.waitUntil(lambda: len(widget.finder.sources) == 2, timeout=5000)
    widget.map.zoomTo((76.0, 17.0, 81.0, 21.0), padding=0)
    return widget


def search(workspace, qtbot, collection):
    assert workspace.finder.choose(sourceKey("two", collection))
    workspace.searchButton.click()
    qtbot.waitUntil(lambda: workspace.searchButton.isEnabled(), timeout=5000)


def results(workspace):
    return [p.id for p in workspace.results.products]


def keptDrawn(workspace):
    """Each drawn kept layer's x coordinates (NaN between footprints)."""
    return [item.getData()[0] for item in workspace.map.keptItems]


@pytest.fixture
def mtrdrKept(workspace, qtbot):
    search(workspace, qtbot, "mtrdr")
    workspace.keepButton.click()
    search(workspace, qtbot, "ctx")
    workspace.more()
    qtbot.waitUntil(lambda: len(results(workspace)) == 2, timeout=5000)
    return workspace


def test_kept_results_stay_on_the_map_beside_a_new_search(workspace, qtbot):
    search(workspace, qtbot, "mtrdr")
    workspace.keepButton.click()
    # the results are now the layer: the table is free for the next search
    assert results(workspace) == []
    (layer,) = workspace.layers
    assert layer.title == "CRISM MTRDR" and [p.id for p in layer.products] == ["m1"]
    search(workspace, qtbot, "ctx")
    assert results(workspace) == ["c1"]
    (drawn,) = keptDrawn(workspace)
    assert np.nanmin(drawn) == pytest.approx(77.0)
    x, _ = workspace.map.footprints.getData()
    assert np.nanmin(x) == pytest.approx(77.2)
    # the legend says which color is which
    assert workspace.map.legendNames() == ["CTX EDR (results)", "CRISM MTRDR (1)"]


def test_select_overlapping_picks_the_results_over_kept_footprints(mtrdrKept):
    mtrdrKept.overlapButton.click()
    assert [p.id for p in mtrdrKept.selectedProducts()] == ["c1"]


def test_a_hidden_layer_is_neither_drawn_nor_overlapped(mtrdrKept):
    item = mtrdrKept.layersList.item(0)
    item.setCheckState(Qt.CheckState.Unchecked)
    assert keptDrawn(mtrdrKept) == []
    assert mtrdrKept.map.legendNames() == []
    mtrdrKept.overlapButton.click()
    assert mtrdrKept.selectedProducts() == []
    item.setCheckState(Qt.CheckState.Checked)
    assert len(keptDrawn(mtrdrKept)) == 1


def test_show_in_results_swaps_a_layer_and_the_results(mtrdrKept, qtbot):
    mtrdrKept.layersList.setCurrentRow(0)
    mtrdrKept.showInResultsButton.click()
    assert results(mtrdrKept) == ["m1"]
    # the CTX results were kept in its place, all of them
    (layer,) = mtrdrKept.layers
    assert layer.title == "CTX EDR" and [p.id for p in layer.products] == ["c1", "c2"]
    assert mtrdrKept.map.legendNames() == ["CRISM MTRDR (results)", "CTX EDR (2)"]
    # and back: More Results is as the CTX search left it (no more pages)
    mtrdrKept.layersList.setCurrentRow(0)
    mtrdrKept.showInResultsButton.click()
    assert results(mtrdrKept) == ["c1", "c2"]
    assert not mtrdrKept.moreButton.isEnabled()


def test_a_layer_can_be_removed(mtrdrKept):
    mtrdrKept.layersList.setCurrentRow(0)
    mtrdrKept.removeLayerButton.click()
    assert mtrdrKept.layers == [] and keptDrawn(mtrdrKept) == []
    assert mtrdrKept.layersList.count() == 0


def test_kept_layers_follow_the_projection(mtrdrKept):
    box = mtrdrKept.projectionBox
    box.setCurrentIndex(box.findData(MapProjection.NORTH_POLAR))
    (drawn,) = keptDrawn(mtrdrKept)
    assert np.isfinite(drawn).any()


def test_another_body_drops_the_kept_layers(mtrdrKept):
    mtrdrKept._showBody("Moon")
    assert mtrdrKept.layers == [] and keptDrawn(mtrdrKept) == []


def test_the_layers_panel_fits_a_laptop(mtrdrKept, qtbot):
    mtrdrKept.resize(1280, 700)
    mtrdrKept.show()
    mtrdrKept.layersDock.toggleView(True)
    mtrdrKept.layersDock.raise_()
    qtbot.waitExposed(mtrdrKept)
    qtbot.wait(50)
    assertNothingClipped(mtrdrKept)


def test_clicking_a_kept_footprint_names_it(mtrdrKept):
    named = []
    mtrdrKept.map.sigKeptClicked.connect(named.append)
    # inside the MTRDR, outside every CTX footprint
    assert mtrdrKept.map.productsIn(shapely.Point(77.1, 18.1)) == []
    assert mtrdrKept.map.keptAt(shapely.Point(77.1, 18.1)) == ["CRISM MTRDR: FRT0000A"]
    mtrdrKept._onKeptClicked(["CRISM MTRDR: FRT0000A"])
    assert "FRT0000A" in mtrdrKept.status.currentMessage()
