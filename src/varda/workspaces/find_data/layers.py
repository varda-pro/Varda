"""Search layers on the Find Data map: each search's products, drawn in their
own color, listed and selectable while other collections are searched (CTX
over CRISM MTRDRs, say). No Qt."""

from __future__ import annotations

from collections.abc import Sequence

import attrs
import shapely

from varda.catalogs.catalog import Catalog, Product, SearchQuery

# the first is the single search's cyan; none of them the selection's
# yellow, the focused white or the search box's magenta
LAYER_COLORS = ("#38c8ff", "#ff8c42", "#b388ff", "#5ce65c", "#ff6f91", "#d2b48c")


@attrs.define(eq=False)
class SearchLayer:
    title: str  # the collection searched
    color: str
    catalog: Catalog | None = None  # fetches its files and browse images
    query: SearchQuery | None = None  # More Results continues it
    products: list[Product] = attrs.field(factory=list)
    nextPage: object | None = None
    total: int | None = None  # found, as the catalog counted them
    visible: bool = True

    def holds(self, catalog: Catalog, query: SearchQuery) -> bool:
        """Whether a search of ``query``'s collection in ``catalog`` belongs
        in this layer (a new search there replaces its products)."""
        return (
            self.catalog is catalog
            and self.query is not None
            and self.query.collection == query.collection
        )

    @property
    def label(self) -> str:
        """Its title, and how many of the products found it lists (of how
        many, while there are more)."""
        shown = len(self.products)
        total = f" of {self.total}" if self.total not in (None, shown) else ""
        return f"{self.title} ({shown}{total})"


def nextColor(layers: Sequence[SearchLayer]) -> str:
    """The first color no layer has (the first again once all are taken)."""
    used = {layer.color for layer in layers}
    return next((c for c in LAYER_COLORS if c not in used), LAYER_COLORS[0])


def overlapping(
    products: Sequence[Product], layers: Sequence[SearchLayer]
) -> list[str]:
    """The ids of the ``products`` whose footprints touch a footprint of a
    visible layer (in longitude and latitude)."""
    shapes = [p.footprint for layer in layers if layer.visible for p in layer.products]
    if not shapes:
        return []
    tree = shapely.STRtree(shapes)
    return [
        p.id for p in products if len(tree.query(p.footprint, predicate="intersects"))
    ]
