"""Kept footprint layers: their colors, and which results overlap them."""

import shapely

from varda.catalogs.catalog import Product
from varda.workspaces.find_data.layers import (
    KEPT_COLORS,
    KeptLayer,
    nextColor,
    overlapping,
)


def product(name, *box):
    return Product(name, name, "c", shapely.box(*box))


def test_each_new_layer_takes_a_color_no_layer_has():
    first = KeptLayer("A", [], nextColor([]))
    second = KeptLayer("B", [], nextColor([first]))
    assert first.color == KEPT_COLORS[0] and second.color == KEPT_COLORS[1]
    # a removed layer's color is free again
    assert nextColor([second]) == KEPT_COLORS[0]


def test_with_every_color_taken_they_repeat():
    layers = [KeptLayer(str(i), [], color) for i, color in enumerate(KEPT_COLORS)]
    assert nextColor(layers) == KEPT_COLORS[0]


def test_results_overlapping_a_visible_layer_are_found():
    mtrdr = KeptLayer("MTRDR", [product("m1", 0, 0, 1, 1)], KEPT_COLORS[0])
    results = [
        product("touches", 0.5, 0.5, 2, 2),
        product("inside", 0.2, 0.2, 0.4, 0.4),
        product("away", 5, 5, 6, 6),
    ]
    assert overlapping(results, [mtrdr]) == ["touches", "inside"]
    mtrdr.visible = False
    assert overlapping(results, [mtrdr]) == []
    assert overlapping(results, []) == []
