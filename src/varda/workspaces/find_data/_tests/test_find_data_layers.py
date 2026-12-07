"""Search layers in the Find Data workspace: every search stays on the map,
in its own color, with its footprints selectable, while other collections
are searched (CTX over CRISM MTRDRs, say). The Layers tab shows, hides and
removes them."""

import numpy as np
import pytest
import shapely
from PyQt6.QtCore import Qt

from varda.catalogs import registry
from varda.catalogs.catalog import Catalog, Collection, Product, SearchPage
from varda.catalogs.sources import sourceKey
from varda.common.layout_audit import assertNothingClipped
from varda.workspaces.find_data.find_data_workspace import FindDataWorkspace
from varda.workspaces.find_data.map_view import REPLACE
from varda.workspaces.find_data.projection import MapProjection

MTRDR = [Product("m1", "FRT0000A", "mtrdr", shapely.box(77.0, 18.0, 77.5, 18.5))]
CTX = [
    Product("c1", "CTX over it", "ctx", shapely.box(77.2, 18.2, 77.8, 18.8)),
    Product("c2", "CTX elsewhere", "ctx", shapely.box(80.0, 20.0, 80.5, 20.5)),
]
ONLY_MTRDR = shapely.Point(77.1, 18.1)  # inside the MTRDR, outside every CTX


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
        if query.collection == "mtrdr":
            return SearchPage(tuple(MTRDR), total=1)
        if query.page is None:
            return SearchPage(tuple(CTX[:1]), nextPage=1, total=2)
        return SearchPage(tuple(CTX[1:]), total=2)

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


def drawn(workspace):
    """Each drawn layer's x coordinates (NaN between footprints)."""
    return [item.getData()[0] for item in workspace.map.layerItems]


@pytest.fixture
def both(workspace, qtbot):
    """MTRDRs searched, then CTX (both pages)."""
    search(workspace, qtbot, "mtrdr")
    search(workspace, qtbot, "ctx")
    workspace.more()
    qtbot.waitUntil(lambda: len(results(workspace)) == 3, timeout=5000)
    return workspace


def test_each_search_adds_a_layer_that_stays_on_the_map(workspace, qtbot):
    search(workspace, qtbot, "mtrdr")
    search(workspace, qtbot, "ctx")
    assert [layer.title for layer in workspace.layers] == ["CRISM MTRDR", "CTX EDR"]
    # both are listed, and drawn in their own colors
    assert results(workspace) == ["m1", "c1"]
    mtrdr, ctx = drawn(workspace)
    assert np.nanmin(mtrdr) == pytest.approx(77.0)
    assert np.nanmin(ctx) == pytest.approx(77.2)
    assert workspace.map.legendNames() == ["CRISM MTRDR (1)", "CTX EDR (1 of 2)"]
    assert workspace.layersList.count() == 2


def test_every_layers_footprints_can_be_selected(both):
    assert both.map.productsIn(ONLY_MTRDR) == ["m1"]
    both.map.sigSelect.emit(both.map.productsIn(ONLY_MTRDR), REPLACE)
    assert [p.id for p in both.selectedProducts()] == ["m1"]


def test_more_results_continue_the_latest_search(both):
    assert results(both) == ["m1", "c1", "c2"]
    assert [p.id for p in both.layers[1].products] == ["c1", "c2"]
    assert not both.moreButton.isEnabled()


def test_searching_a_collection_again_replaces_its_layer(both, qtbot):
    color = both.layers[1].color
    search(both, qtbot, "ctx")
    assert [layer.title for layer in both.layers] == ["CRISM MTRDR", "CTX EDR"]
    assert both.layers[1].color == color
    assert results(both) == ["m1", "c1"]


def test_a_hidden_layer_leaves_the_map_and_the_results(both):
    both.selectProducts(["m1", "c1"])
    item = both.layersList.item(0)
    item.setCheckState(Qt.CheckState.Unchecked)
    assert results(both) == ["c1", "c2"] and len(drawn(both)) == 1
    assert both.map.productsIn(ONLY_MTRDR) == []
    # the other layer's selection stays
    assert [p.id for p in both.selectedProducts()] == ["c1"]
    item.setCheckState(Qt.CheckState.Checked)
    assert results(both) == ["m1", "c1", "c2"] and len(drawn(both)) == 2


def test_select_overlapping_picks_the_layers_products_over_the_others(both):
    both.layersList.setCurrentRow(1)  # CTX
    both.overlapButton.click()
    assert [p.id for p in both.selectedProducts()] == ["c1"]


def test_a_layer_can_be_removed(both):
    both.layersList.setCurrentRow(0)
    both.removeLayerButton.click()
    assert [layer.title for layer in both.layers] == ["CTX EDR"]
    assert results(both) == ["c1", "c2"] and len(drawn(both)) == 1
    assert both.layersList.count() == 1


def test_downloads_go_to_each_products_catalog(both, monkeypatch):
    added = []
    monkeypatch.setattr(
        both.downloads, "add", lambda catalog, products: added.append(products)
    )
    both.results.setChecked(["m1", "c2"])
    both.addToDownloads()
    assert [[p.id for p in products] for products in added] == [["m1"], ["c2"]]


def test_the_results_name_each_products_layer_without_thumbnails(both):
    model = both.results
    assert model.headers[:4] == ["", "Product", "Layer", "Start"]
    assert model.data(model.index(0, 2)) == "CRISM MTRDR"
    assert model.data(model.index(0, 1), Qt.ItemDataRole.DecorationRole) is None


def test_layers_follow_the_projection(both):
    box = both.projectionBox
    box.setCurrentIndex(box.findData(MapProjection.NORTH_POLAR))
    assert len(drawn(both)) == 2 and all(np.isfinite(x).any() for x in drawn(both))


def test_another_body_drops_the_layers(both):
    both._showBody("Moon")
    assert both.layers == [] and drawn(both) == [] and results(both) == []


def test_the_layers_panel_fits_a_laptop(both, qtbot):
    both.resize(1280, 700)
    both.show()
    both.layersDock.toggleView(True)
    both.layersDock.raise_()
    qtbot.waitExposed(both)
    qtbot.wait(50)
    assertNothingClipped(both)
