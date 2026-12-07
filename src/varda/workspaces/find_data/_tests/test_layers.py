"""Search layers: their colors, which search they hold, and which products
overlap them."""

import shapely

from varda.catalogs.catalog import Catalog, Product, SearchPage, SearchQuery
from varda.workspaces.find_data.layers import (
    LAYER_COLORS,
    SearchLayer,
    nextColor,
    overlapping,
)


class Empty(Catalog):
    catalogId = "empty"
    name = "Empty"

    def collections(self):
        return []

    def search(self, query, progress):
        return SearchPage(())

    def files(self, product):
        return []


def product(name, *box):
    return Product(name, name, "c", shapely.box(*box))


def test_each_new_layer_takes_a_color_no_layer_has():
    first = SearchLayer("A", nextColor([]))
    second = SearchLayer("B", nextColor([first]))
    assert first.color == LAYER_COLORS[0] and second.color == LAYER_COLORS[1]
    # a removed layer's color is free again
    assert nextColor([second]) == LAYER_COLORS[0]


def test_with_every_color_taken_they_repeat():
    layers = [SearchLayer(str(i), color) for i, color in enumerate(LAYER_COLORS)]
    assert nextColor(layers) == LAYER_COLORS[0]


def test_a_layer_holds_one_catalogs_collection():
    catalog, other = Empty(), Empty()
    layer = SearchLayer("CTX", "#fff", catalog, SearchQuery("ctx"))
    assert layer.holds(catalog, SearchQuery("ctx", bbox=(0, 0, 1, 1)))
    assert not layer.holds(catalog, SearchQuery("mtrdr"))
    assert not layer.holds(other, SearchQuery("ctx"))


def test_the_label_counts_what_is_listed_of_what_was_found():
    layer = SearchLayer("CTX", "#fff", products=[product("a", 0, 0, 1, 1)])
    assert layer.label == "CTX (1)"
    layer.total = 40
    assert layer.label == "CTX (1 of 40)"


def test_products_overlapping_a_visible_layer_are_found():
    mtrdr = SearchLayer("MTRDR", LAYER_COLORS[0], products=[product("m1", 0, 0, 1, 1)])
    found = [
        product("touches", 0.5, 0.5, 2, 2),
        product("inside", 0.2, 0.2, 0.4, 0.4),
        product("away", 5, 5, 6, 6),
    ]
    assert overlapping(found, [mtrdr]) == ["touches", "inside"]
    mtrdr.visible = False
    assert overlapping(found, [mtrdr]) == []
    assert overlapping(found, []) == []
