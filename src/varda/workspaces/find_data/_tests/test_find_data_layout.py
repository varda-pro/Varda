"""At laptop sizes, nothing in the Find Data workspace is cut off: panels
wrap, elide (with the full text in a tooltip) or scroll instead."""

import geopandas as gpd
import pytest
import shapely
from PyQt6.QtCore import Qt

from varda.catalogs import registry
from varda.catalogs.catalog import Catalog, Collection, Product
from varda.catalogs.footprints import FootprintFileCatalog
from varda.catalogs.sources import sourceKey
from varda.common.layout_audit import assertNothingClipped
from varda.workspaces.find_data.find_data_workspace import FindDataWorkspace
from varda.workspaces.find_data.layers import SearchLayer

TITLE = "Lunar Orbiter Laser Altimeter (LOLA) Shot Observations (USGS Astrogeology)"


class LongCatalog(Catalog):
    catalogId = "long"
    name = "STAC catalogs"
    description = (
        "Any STAC API: USGS Astrogeology (Mars, the Moon, Europa, …) and Earth "
        "Search (Sentinel-2, Landsat, …) by default; add others with the STAC "
        "APIs… button."
    )

    def collections(self):
        return [Collection("lola", TITLE, "Moon")]

    def search(self, query, progress):
        raise NotImplementedError

    def files(self, product: Product):
        return []


@pytest.fixture
def workspace(qtbot, monkeypatch):
    monkeypatch.setattr(registry, "catalogRegistry", [LongCatalog])
    widget = FindDataWorkspace([])
    qtbot.addWidget(widget)
    qtbot.waitUntil(lambda: widget.source() is not None, timeout=5000)
    return widget


# a 1440×900 and a 1280×800 laptop screen, less the menu bar and tabs
@pytest.mark.parametrize("size", [(1440, 800), (1280, 700)])
def test_nothing_is_cut_off(workspace, qtbot, size):
    workspace.resize(*size)
    workspace.show()
    qtbot.waitExposed(workspace)
    qtbot.wait(50)
    assertNothingClipped(workspace)


def test_a_selected_product_fits_the_preview(workspace, qtbot):
    workspace.resize(1280, 700)
    workspace.show()
    qtbot.waitExposed(workspace)
    product = Product("p", "P", "lola", shapely.box(0, 0, 1, 1))
    workspace.layers.append(SearchLayer("LOLA", "#38c8ff", products=[product]))
    workspace._layersChanged()
    workspace.selectProducts(["p"])
    qtbot.wait(50)
    assertNothingClipped(workspace)


def test_the_map_panel_fits_at_1280_by_800(workspace, qtbot):
    """The map's bar (body, projection, basemap, names, Go to, overlays)
    wraps, and the imagery credit wraps under the map."""
    workspace.resize(1280, 800)
    workspace.show()
    qtbot.waitExposed(workspace)
    qtbot.wait(50)
    assert workspace.basemapBox.currentData() is not None  # the Moon's imagery
    assert workspace.map.credit.isVisible()
    assertNothingClipped(workspace.mapPanel)


# What a 1024×700 window leaves the workspace beside the Image List
SMALL = (760, 620)


def test_the_map_keeps_room_on_a_small_screen(workspace, qtbot):
    """Release QA 0.12.2: at 1024×700 the map's settings wrapped onto five
    rows and left the map a strip about 60 pixels tall."""
    workspace.resize(*SMALL)
    workspace.show()
    qtbot.waitExposed(workspace)
    qtbot.wait(100)
    assert workspace.map.plot.height() >= 180
    assertNothingClipped(workspace.mapPanel)


def test_the_map_settings_fold_away_and_open_on_request(workspace, qtbot):
    workspace.resize(*SMALL)
    workspace.show()
    qtbot.waitExposed(workspace)
    qtbot.wait(100)
    section = workspace.mapSettings
    assert not section.isExpanded()  # folded: the panel is short
    qtbot.mouseClick(section.header, Qt.MouseButton.LeftButton)
    qtbot.wait(100)  # the user opened it: it stays open
    workspace.resize(SMALL[0], SMALL[1] - 20)
    qtbot.wait(100)
    assert section.isExpanded()
    assert workspace.previewBox.isVisible()  # Map preview, in the section


def test_the_map_settings_are_open_on_a_large_screen(workspace, qtbot):
    workspace.resize(1440, 800)
    workspace.show()
    qtbot.waitExposed(workspace)
    qtbot.wait(100)
    assert workspace.mapSettings.isExpanded()


def _whole(widget) -> bool:
    """The widget is shown in full, not cut by its parents."""
    return widget.isVisible() and widget.visibleRegion().boundingRect().size() == (
        widget.size()
    )


@pytest.mark.parametrize("size", [(1000, 700), SMALL])
def test_open_map_settings_show_every_setting_in_a_narrow_panel(workspace, qtbot, size):
    """Release QA 0.13.0: the open section kept one row's height, so in a
    narrow panel only Projection showed; Basemap, Names and Map preview,
    wrapped onto the next rows, were cut off."""
    workspace.resize(*size)
    workspace.show()
    qtbot.waitExposed(workspace)
    qtbot.wait(100)
    section = workspace.mapSettings
    if not section.isExpanded():
        qtbot.mouseClick(section.header, Qt.MouseButton.LeftButton)
        qtbot.wait(100)
    for widget in (
        workspace.projectionBox,
        workspace.basemapBox,
        workspace.namesCheck,
        workspace.previewBox,
    ):
        assert _whole(widget), widget


def test_a_footprint_files_filters_fit_a_narrow_search_panel(
    qtbot, monkeypatch, tmp_path
):
    """Release QA 0.14.0: at 1024×700, a footprint file's filters (Product ID
    contains, Body: label and field side by side) made the Search panel wider
    than its dock, cutting off its fields on the right."""
    path = tmp_path / "ctx_footprints_of_jezero.gpkg"
    gpd.GeoDataFrame(
        {"PRODUCT_ID": ["A"]},
        geometry=[shapely.box(77, 18, 77.5, 18.5)],
        crs="+proj=longlat +R=3396190",
    ).to_file(path, driver="GPKG")
    monkeypatch.setattr(FootprintFileCatalog, "paths", [str(path)])
    monkeypatch.setattr(registry, "catalogRegistry", [FootprintFileCatalog])
    workspace = FindDataWorkspace([])
    qtbot.addWidget(workspace)
    qtbot.waitUntil(lambda: len(workspace.finder.sources) == 1, timeout=5000)
    assert workspace.finder.choose(sourceKey(FootprintFileCatalog.catalogId, str(path)))
    workspace.resize(*SMALL)
    workspace.show()
    qtbot.waitExposed(workspace)
    qtbot.wait(100)
    assertNothingClipped(workspace)  # its scroll area cuts it, not the panel
