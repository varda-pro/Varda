"""Footprint layers kept on the Find Data map: one search's products, drawn
in their own color while other collections are searched (CTX over CRISM
MTRDRs, say). No Qt."""

from __future__ import annotations

from collections.abc import Sequence

import attrs
import shapely

from varda.catalogs.catalog import Catalog, Product, SearchQuery

# none of them the results' cyan, the selection's yellow, the focused white
# or the search box's magenta
KEPT_COLORS = ("#ff8c42", "#b388ff", "#5ce65c", "#ff6f91", "#d2b48c")


@attrs.define(eq=False)
class KeptLayer:
    title: str  # the collection searched
    products: list[Product]
    color: str
    # as the search left them, for when the layer goes back to the results
    # (its catalog fetches the files; More Results continues the query)
    catalog: Catalog | None = None
    query: SearchQuery | None = None
    nextPage: object | None = None
    visible: bool = True


def nextColor(layers: Sequence[KeptLayer]) -> str:
    """The first color no layer has (the first again once all are taken)."""
    used = {layer.color for layer in layers}
    return next((c for c in KEPT_COLORS if c not in used), KEPT_COLORS[0])


def overlapping(products: Sequence[Product], layers: Sequence[KeptLayer]) -> list[str]:
    """The ids of the ``products`` whose footprints touch a footprint of a
    visible layer (in longitude and latitude)."""
    shapes = [p.footprint for layer in layers if layer.visible for p in layer.products]
    if not shapes:
        return []
    tree = shapely.STRtree(shapes)
    return [
        p.id for p in products if len(tree.query(p.footprint, predicate="intersects"))
    ]
