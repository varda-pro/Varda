"""roi_collection.py: GeoPandas-backed ROI collection for Varda."""

from __future__ import annotations

import logging
from collections.abc import Sequence

import attrs
import geopandas as gpd
import numpy as np
import numpy.typing as npt
import pandas as pd
import rasterio.features
import shapely
from affine import Affine
from psygnal import Signal
from pyproj import CRS
from shapely.geometry import mapping as shapely_mapping
from shapely.geometry.base import BaseGeometry

from varda.common.entities import ROIMode, Spectrum, VardaROI, VardaRaster, Color
from varda.geo.equivalence import canTransform
from varda.geo.transform import transformPoints
from varda.geo.vector_files import writeVectorFile
from varda.rois.ratio import computeRatioSpectrum
from varda.rois.region_statistics import computeRegionStatistics

logger = logging.getLogger(__name__)

# Core columns in the GeoDataFrame (besides the geometry column)
_CORE_COLUMNS = ("name", "color", "roi_type")
# Columns that users cannot add, remove, or rename.
_RESERVED_COLUMNS = frozenset({*_CORE_COLUMNS, "geometry"})


# How many changes Undo can go back
_HISTORY_LIMIT = 100


@attrs.frozen
class _Added:
    """ROIs that were added: undone by removing them."""

    fids: tuple[int, ...]
    verb: str = "Add"


@attrs.frozen(eq=False)
class _Removed:
    """ROIs that were removed, as they were: undone by putting them back."""

    rows: gpd.GeoDataFrame
    hidden: frozenset[int]
    verb: str = "Delete"


def _changeText(change: _Added | _Removed) -> str:
    """'Delete ROI', 'Add 3 ROIs', …"""
    count = len(change.fids) if isinstance(change, _Added) else len(change.rows)
    return f"{change.verb} ROI" if count == 1 else f"{change.verb} {count} ROIs"


@attrs.frozen
class NewROI:
    """An ROI to add with ``ROICollection.addROIs``."""

    geometry: BaseGeometry
    name: str
    color: Color
    roiType: ROIMode
    properties: dict = attrs.field(factory=dict)


class ROICollection:
    """A collection of ROIs backed by a GeoDataFrame.

    Each row is an ROI feature. Geometry is stored in CRS coordinates when the
    source image is georeferenced, or in pixel coordinates otherwise.

    Signals:
        sigROIAdded(int): emitted with fid after an ROI is added.
        sigROIsAdded(list): emitted with the fids after ``addROIs``.
        sigROIRemoved(int): emitted with fid after an ROI is removed.
        sigROIUpdated(int): emitted with fid after an ROI is updated.
        sigColumnsChanged(): emitted after a user column is added/removed/renamed.
        sigVisibilityChanged(int): emitted with fid after an ROI is hidden or shown.
        sigCollectionChanged(): emitted on any structural change.
        sigGeoreferenceChanged(): emitted after ``setGeoreference`` changed
            the CRS or transform (the ROIs stay on the same pixels).
        sigHistoryChanged(): emitted when what Undo or Redo would do changed.

    Undo and Redo (``undo``, ``redo``) cover adding and removing ROIs, each
    ``addROI``, ``addROIs`` or ``removeROIs`` call one step; edits of names,
    colors and values are not recorded. A removed ROI comes back with its fid,
    values and visibility. The ROIs live only here: removing one never changes
    a file it was imported from.
    """

    sigROIAdded = Signal(int)
    sigROIsAdded = Signal(list)
    sigROIRemoved = Signal(int)
    sigROIUpdated = Signal(int)
    sigColumnsChanged = Signal()
    sigVisibilityChanged = Signal(int)
    sigCollectionChanged = Signal()
    sigGeoreferenceChanged = Signal()
    sigHistoryChanged = Signal()

    def __init__(
        self,
        crs: CRS | None = None,
        transform: Affine = Affine.identity(),
    ) -> None:
        self._crs = crs
        self._transform = transform
        # the image whose CRS and transform this follows (``followImage``)
        self._image: VardaRaster | None = None
        self._nextFid: int = 0
        self._gdf = gpd.GeoDataFrame(
            columns=["name", "color", "roi_type", "geometry"],
            geometry="geometry",
        )
        self._gdf.index.name = "fid"
        # Hidden ROIs are display state: kept apart from the ROIs' data, so
        # they are never exported as a column
        self._hidden: set[int] = set()
        # Undo and Redo: the changes to reverse, most recent last
        self._undoStack: list[_Added | _Removed] = []
        self._redoStack: list[_Added | _Removed] = []
        if crs is not None:
            self._gdf = self._gdf.set_crs(crs)

    # --- Core CRUD ---

    def addROI(
        self,
        geometry: BaseGeometry,
        name: str,
        color: Color,
        roiType: ROIMode,
        **properties,
    ) -> int:
        """Add an ROI to the collection and return its fid."""
        fid = self._nextFid
        self._nextFid += 1

        row = {
            "name": name,
            "color": color,
            "roi_type": roiType,
            "geometry": geometry,
        }
        row.update(properties)
        # Backfill existing user columns so a new ROI gets an empty value
        # instead of NaN when a column was added before it.
        for column in self.userColumns:
            row.setdefault(column, "")

        new_row = gpd.GeoDataFrame(
            [row],
            index=pd.Index([fid], name="fid"),
            geometry="geometry",
            crs=self._crs,
        )
        self._gdf: pd.DataFrame = pd.concat([self._gdf, new_row])
        self._record(_Added((fid,)))

        self.sigROIAdded.emit(fid)
        self.sigCollectionChanged.emit()
        return fid

    def addROIs(self, rois: Sequence[NewROI]) -> list[int]:
        """Add many ROIs at once (an import): one concat, then one
        ``sigROIsAdded`` with their fids and one ``sigCollectionChanged``
        (no ``sigROIAdded`` for each). Returns their fids."""
        if not rois:
            return []
        fids = list(range(self._nextFid, self._nextFid + len(rois)))
        self._nextFid += len(rois)
        rows = []
        for roi in rois:
            row = {
                **{column: "" for column in self.userColumns},
                **roi.properties,
                "name": roi.name,
                "color": roi.color,
                "roi_type": roi.roiType,
                "geometry": roi.geometry,
            }
            rows.append(row)
        added = gpd.GeoDataFrame(
            rows,
            index=pd.Index(fids, name="fid"),
            geometry="geometry",
            crs=self._crs,
        )
        self._gdf = pd.concat([self._gdf, added])
        self._record(_Added(tuple(fids)))
        self.sigROIsAdded.emit(fids)
        self.sigCollectionChanged.emit()
        return fids

    def removeROI(self, fid: int) -> None:
        """Remove an ROI by fid."""
        self.removeROIs([fid])

    def removeROIs(self, fids: Sequence[int]) -> None:
        """Remove ROIs by fid, as one step for Undo; ``sigROIRemoved`` for
        each, then one ``sigCollectionChanged``."""
        missing = [fid for fid in fids if fid not in self._gdf.index]
        if missing:
            raise KeyError(f"No ROI with fid={missing[0]}")
        if fids:
            self._record(self._take(fids))

    def _take(self, fids: Sequence[int]) -> _Removed:
        """Remove ``fids`` and return them as they were (for Undo)."""
        removed = _Removed(
            self._gdf.loc[list(fids)].copy(),
            frozenset(self._hidden.intersection(fids)),
        )
        self._gdf = self._gdf.drop(index=list(fids))
        self._hidden.difference_update(fids)
        for fid in fids:
            self.sigROIRemoved.emit(fid)
        self.sigCollectionChanged.emit()
        return removed

    def _restore(self, removed: _Removed) -> _Added:
        """Put removed ROIs back, with their fids, in table order; the
        columns removed since are left out and the ones added since empty."""
        rows = removed.rows.reindex(columns=self._gdf.columns)
        for column in self.userColumns:
            rows[column] = rows[column].fillna("")
        self._gdf = pd.concat([self._gdf, rows]).sort_index()
        self._hidden.update(removed.hidden)
        fids = [int(fid) for fid in rows.index]
        self.sigROIsAdded.emit(fids)
        self.sigCollectionChanged.emit()
        return _Added(tuple(fids))

    # --- Undo / Redo ---

    def _record(self, change: _Added | _Removed) -> None:
        self._undoStack = [*self._undoStack, change][-_HISTORY_LIMIT:]
        self._redoStack = []
        self.sigHistoryChanged.emit()

    def _reverse(self, change: _Added | _Removed) -> _Added | _Removed:
        """Reverse ``change``; returns the change that reverses it again,
        under the same verb (so Redo says what it redoes)."""
        if isinstance(change, _Removed):
            return attrs.evolve(self._restore(change), verb=change.verb)
        return attrs.evolve(self._take(change.fids), verb=change.verb)

    def canUndo(self) -> bool:
        return bool(self._undoStack)

    def canRedo(self) -> bool:
        return bool(self._redoStack)

    def undoText(self) -> str | None:
        """What Undo would undo ('Delete 3 ROIs'), or None."""
        return _changeText(self._undoStack[-1]) if self._undoStack else None

    def redoText(self) -> str | None:
        return _changeText(self._redoStack[-1]) if self._redoStack else None

    def undo(self) -> str | None:
        """Undo the last add or removal; returns what was undone, or None."""
        if not self._undoStack:
            return None
        change = self._undoStack.pop()
        self._redoStack.append(self._reverse(change))
        self.sigHistoryChanged.emit()
        return _changeText(change)

    def redo(self) -> str | None:
        """Redo the last undone change; returns what was redone, or None."""
        if not self._redoStack:
            return None
        change = self._redoStack.pop()
        self._undoStack.append(self._reverse(change))
        self.sigHistoryChanged.emit()
        return _changeText(change)

    def clearHistory(self) -> None:
        """Forget what Undo and Redo could do (e.g. after a session is read)."""
        if self._undoStack or self._redoStack:
            self._undoStack, self._redoStack = [], []
            self.sigHistoryChanged.emit()

    def getROI(self, fid: int) -> VardaROI:
        """Return an immutable VardaROI snapshot for the given fid."""
        if fid not in self._gdf.index:
            raise KeyError(f"No ROI with fid={fid}")
        row = self._gdf.loc[fid]
        return self._rowToVardaROI(fid, row)

    def getAllROIs(self) -> list[VardaROI]:
        """Return all ROIs as a list of immutable snapshots."""
        return [self._rowToVardaROI(fid, row) for fid, row in self._gdf.iterrows()]

    def updateROI(self, fid: int, **kwargs) -> None:
        """Update core properties of an ROI (name, color, roi_type, geometry)."""
        if fid not in self._gdf.index:
            raise KeyError(f"No ROI with fid={fid}")
        for key, value in kwargs.items():
            if key not in _RESERVED_COLUMNS:
                raise ValueError(
                    f"'{key}' is not a core ROI property. "
                    "Use setProperty() for user columns."
                )
            self._gdf.at[fid, key] = value

        self.sigROIUpdated.emit(fid)
        self.sigCollectionChanged.emit()

    # --- Visibility ---

    def isVisible(self, fid: int) -> bool:
        return fid not in self._hidden

    def hiddenFids(self) -> set[int]:
        return set(self._hidden)

    def setVisible(self, fid: int, visible: bool) -> None:
        """Show or hide an ROI on the image; it stays in the collection."""
        if fid not in self._gdf.index:
            raise KeyError(f"No ROI with fid={fid}")
        if visible == self.isVisible(fid):
            return
        if visible:
            self._hidden.discard(fid)
        else:
            self._hidden.add(fid)
        self.sigVisibilityChanged.emit(fid)

    def setAllVisible(self, visible: bool) -> None:
        self.setVisibleFids(self.fids, visible)

    def setVisibleFids(self, fids: Sequence[int], visible: bool) -> None:
        """Show or hide each of ``fids``."""
        for fid in fids:
            self.setVisible(fid, visible)

    def showOnly(self, fid: int) -> None:
        """Show ``fid`` and hide every other ROI."""
        self.showOnlyFids([fid])

    def showOnlyFids(self, fids: Sequence[int]) -> None:
        """Show ``fids`` and hide every other ROI."""
        shown = set(fids)
        for other in self.fids:
            self.setVisible(other, other in shown)

    def __len__(self) -> int:
        return len(self._gdf)

    # --- User metadata columns ---

    @property
    def userColumns(self) -> list[str]:
        """Names of user-defined metadata columns"""
        return [c for c in self._gdf.columns if c not in _RESERVED_COLUMNS]

    def addColumn(self, name: str, default: str = "") -> None:
        """Add a user-defined metadata column to all ROIs."""
        name = name.strip().lower()
        if not name:
            raise ValueError("Column name cannot be empty")
        if name in _RESERVED_COLUMNS:
            raise ValueError(f"'{name}' is a reserved column name")
        if name in self._gdf.columns:
            raise ValueError(f"Column '{name}' already exists")
        self._gdf[name] = default
        self.sigColumnsChanged.emit()
        self.sigCollectionChanged.emit()

    def removeColumn(self, name: str) -> None:
        """Remove a user-defined metadata column and all its values."""
        if name in _RESERVED_COLUMNS:
            raise ValueError(f"'{name}' is a core column and cannot be removed")
        if name not in self._gdf.columns:
            raise KeyError(f"No column '{name}'")
        self._gdf = self._gdf.drop(columns=name)
        self.sigColumnsChanged.emit()
        self.sigCollectionChanged.emit()

    def renameColumn(self, oldName: str, newName: str) -> None:
        """Rename a user-defined metadata column, preserving its values."""
        newName = newName.strip()
        if oldName in _RESERVED_COLUMNS:
            raise ValueError(f"'{oldName}' is a core column and cannot be renamed")
        if oldName not in self._gdf.columns:
            raise KeyError(f"No column '{oldName}'")
        if not newName:
            raise ValueError("Column name cannot be empty")
        if newName in _RESERVED_COLUMNS:
            raise ValueError(f"'{newName}' is a reserved column name")
        if newName != oldName and newName in self._gdf.columns:
            raise ValueError(f"Column '{newName}' already exists")
        self._gdf = self._gdf.rename(columns={oldName: newName})
        self.sigColumnsChanged.emit()
        self.sigCollectionChanged.emit()

    def setProperty(self, fid: int, column: str, value) -> None:
        """Set a user-defined property on an ROI."""
        if fid not in self._gdf.index:
            raise KeyError(f"No ROI with fid={fid}")
        if column in _RESERVED_COLUMNS:
            raise ValueError(f"'{column}' is a core column. Use updateROI() instead.")
        self._gdf.at[fid, column] = value
        self.sigROIUpdated.emit(fid)
        self.sigCollectionChanged.emit()

    def getProperty(self, fid: int, column: str):
        """Get a user-defined property from an ROI."""
        if fid not in self._gdf.index:
            raise KeyError(f"No ROI with fid={fid}")
        if column not in self._gdf.columns:
            raise KeyError(f"No column '{column}'")
        return self._gdf.at[fid, column]

    # --- Properties ---

    @property
    def crs(self) -> CRS | None:
        return self._crs

    @property
    def transform(self) -> Affine:
        return self._transform

    @property
    def gdf(self) -> gpd.GeoDataFrame:
        """Direct access to the underlying GeoDataFrame (read-only intent)."""
        return self._gdf

    @property
    def fids(self) -> list[int]:
        """Return all feature IDs."""
        return list(self._gdf.index)

    # --- Coordinate conversion & masks ---

    def getPixelCoordinates(self, fid: int) -> np.ndarray:
        """Convert ROI geometry to pixel coordinates.

        If the collection is georeferenced (has a CRS), each vertex is converted
        from CRS coordinates to pixel space using the collection's own affine
        transform. Otherwise the geometry is already in pixel space.

        Args:
            fid: Feature ID.

        Returns:
            Nx2 array of (col, row) pixel coordinates.
        """
        if fid not in self._gdf.index:
            raise KeyError(f"No ROI with fid={fid}")
        geom = self._gdf.at[fid, "geometry"]
        coords = np.array(geom.exterior.coords)[:, :2]  # Nx2 (x, y)

        if self._crs is not None:
            geoToPixel = ~self._transform
            return np.array([geoToPixel * (x, y) for x, y in coords])
        else:
            # Already pixel coords: (col, row)
            return coords.astype(np.float64)

    def _toStored(self, col: float, row: float) -> tuple[float, float]:
        """A pixel position in the coordinates the geometry is stored in."""
        return self._transform * (col, row) if self._crs is not None else (col, row)

    def fidsAt(self, col: float, row: float) -> list[int]:
        """The visible ROIs that contain pixel position (col, row), smallest
        first (the one a click most likely means)."""
        if not len(self._gdf):
            return []
        point = shapely.Point(self._toStored(col, row))
        candidates = self._gdf.iloc[
            self._gdf.sindex.query(point, predicate="intersects")
        ]
        visible = candidates[~candidates.index.isin(list(self._hidden))]
        return [int(fid) for fid in visible.geometry.area.sort_values().index]

    def pixelBounds(
        self, fids: Sequence[int]
    ) -> tuple[float, float, float, float] | None:
        """(left, top, right, bottom) in pixels around every ROI in ``fids``,
        or None for none."""
        if not len(fids):
            return None
        x0, y0, x1, y1 = self._gdf.loc[list(fids)].total_bounds
        if self._crs is None:
            return float(x0), float(y0), float(x1), float(y1)
        toPixels = ~self._transform
        corners = np.array(
            [toPixels * corner for corner in ((x0, y0), (x0, y1), (x1, y0), (x1, y1))]
        )
        (left, top), (right, bottom) = corners.min(axis=0), corners.max(axis=0)
        return float(left), float(top), float(right), float(bottom)

    def getMask(self, fid: int, image: VardaRaster) -> np.ndarray:
        """Create a binary mask for an ROI in the image's pixel space.

        Uses ``rasterio.features.rasterize`` for robust polygon rasterization.

        Args:
            fid: Feature ID.
            image: A VardaRaster providing height, width, and coordinate transform.

        Returns:
            Boolean array of shape (height, width).
        """
        pixel_coords = self.getPixelCoordinates(fid)
        from shapely.geometry import Polygon as ShapelyPolygon

        pixel_polygon = ShapelyPolygon(pixel_coords)
        mask = rasterio.features.rasterize(
            [(shapely_mapping(pixel_polygon), 1)],
            out_shape=(image.height, image.width),
            fill=0,
            dtype=np.uint8,
        )
        return mask.astype(bool)

    # --- Classes: ROIs that share a name ---

    def classes(self) -> dict[str, list[int]]:
        """Class name -> its ROIs' fids, classes in the order first drawn."""
        groups: dict[str, list[int]] = {}
        for fid, name in self._gdf["name"].items():
            groups.setdefault(str(name), []).append(int(fid))
        return groups

    def classColor(self, name: str) -> Color | None:
        """The color of the class's first ROI, or None if it has none."""
        fids = self.classes().get(name)
        return self.getROI(fids[0]).color if fids else None

    def classMask(self, name: str, image: VardaRaster) -> np.ndarray:
        """The union of the class's ROI masks."""
        mask = np.zeros((image.height, image.width), dtype=bool)
        for fid in self.classes().get(name, []):
            mask |= self.getMask(fid, image)
        return mask

    # --- Spectral statistics ---

    def getMeanSpectrum(self, fid: int, image: VardaRaster) -> Spectrum:
        """Compute per-band mean spectrum for pixels within an ROI.

        Uses a bounding-box window read to avoid loading the full image.

        Args:
            fid: Feature ID.
            image: A VardaRaster.

        Returns:
            Spectrum with per-band mean values.
        """
        stats = self.getROIStatistics(fid, image)
        return Spectrum(
            values=stats["mean"],
            wavelengths=image.wavelengths,
        )

    def getRatioSpectrum(
        self, numeratorFid: int, denominatorFid: int, image: VardaRaster
    ) -> Spectrum:
        """Ratio of two ROIs' mean spectra (numerator / denominator).

        Bands where the denominator mean is zero, or where either mean is
        NaN, come out as NaN. See ``computeRatioSpectrum``.
        """
        numerator = np.asarray(self.getROIStatistics(numeratorFid, image)["mean"])
        denominator = np.asarray(self.getROIStatistics(denominatorFid, image)["mean"])
        return Spectrum(
            values=computeRatioSpectrum(numerator, denominator),
            wavelengths=image.wavelengths,
        )

    def getStdDeviation(self, fid: int, image: VardaRaster) -> np.ndarray:
        """Per-band standard deviation of pixels within an ROI."""
        stats = self.getROIStatistics(fid, image)
        return stats["std"]

    def getROIStatistics(
        self, fid: int, image: VardaRaster
    ) -> dict[str, npt.ArrayLike]:
        """Compute combined statistics for an ROI over an image.

        Returns:
            Dict with keys: mean, std, min, max, valid_count, pixel_count —
            all per-band numpy arrays except pixel_count (int). See
            ``computeRegionStatistics``.
        """
        return computeRegionStatistics(self.getPixelCoordinates(fid), image)

    # --- File I/O ---

    def toFile(self, path: str, driver: str | None = None) -> None:
        """Export the collection to a geospatial file.

        Driver is auto-detected from extension if not given.
        Supports: .geojson (GeoJSON), .gpkg (GeoPackage), .shp (Shapefile).
        """
        if len(self._gdf) == 0:
            logger.warning("No ROIs to export")
            return

        gdf = self._gdf.copy()

        # Serialize Color to hex strings for file compatibility
        gdf["color"] = gdf["color"].apply(lambda c: c.toHexString())

        # Serialize ROIMode enum to string
        gdf["roi_type"] = gdf["roi_type"].apply(lambda m: m.name)

        if self._crs is None:
            logger.warning(
                "Exporting ROIs without CRS — pixel-space geometries have no "
                "geospatial meaning in the output file."
            )
        writeVectorFile(gdf, path, driver)

    @classmethod
    def fromFile(
        cls,
        path: str,
        crs: CRS | None = None,
        transform: Affine | None = None,
    ) -> ROICollection:
        """Import ROIs from a geospatial file.

        Args:
            path: Path to .geojson, .gpkg, or .shp file.
            crs: Override CRS (if None, uses the file's CRS).
            transform: Affine transform for the collection.
        """
        gdf = gpd.read_file(path)

        file_crs = crs or (CRS(gdf.crs) if gdf.crs is not None else None)
        file_transform = transform or Affine.identity()
        collection = cls(crs=file_crs, transform=file_transform)

        for _, row in gdf.iterrows():
            # Deserialize color from hex string
            hex_color = row.get("color", "#ff000080")
            color = Color.fromHexString(hex_color)

            # Deserialize ROIMode from string
            roi_type_str = row.get("roi_type", "POLYGON")
            try:
                roi_type = ROIMode[roi_type_str]
            except (KeyError, TypeError):
                roi_type = ROIMode.POLYGON

            name = row.get("name", "Imported ROI")
            geometry = row["geometry"]

            # Collect extra properties
            skip = {"name", "color", "roi_type", "geometry"}
            extra = {k: row[k] for k in row.index if k not in skip}

            collection.addROI(geometry, name, color, roi_type, **extra)

        return collection

    # --- Cross-image ---

    def applyToImage(self, targetImage: VardaRaster) -> ROICollection:
        """Create a new collection with ROIs mapped to the target image.

        If both source and target have a CRS on one body, each vertex is
        moved to the same planetocentric place (``transformPoints``); if the
        CRSs are the same (``sameCrs``: names may differ), geometries
        transfer directly.

        Args:
            targetImage: A VardaRaster with crs and transform properties.

        Returns:
            A new ROICollection in the target image's CRS/transform.

        Raises:
            ValueError: If either the source or target lacks a CRS, or they
                are on different bodies (or bodies Varda can't tell apart);
                the message names both.
        """
        if self._crs is None:
            raise ValueError(
                "Cannot apply pixel-space ROIs to another image. "
                "Source collection has no CRS."
            )
        target_crs = targetImage.crs
        if target_crs is None:
            raise ValueError("Cannot apply ROIs to an image without a CRS.")

        reason = canTransform(self._crs, target_crs)
        if reason is not None:
            raise ValueError(reason)

        target_collection = ROICollection(
            crs=target_crs, transform=targetImage.transform
        )

        # Each vertex at the same planetocentric place (``transformPoints``;
        # unchanged when the CRSs are the same, names aside)
        source_crs = self._crs
        geometries = shapely.transform(
            self._gdf.geometry.to_numpy(),
            lambda xy: np.column_stack(
                transformPoints(source_crs, target_crs, xy[:, 0], xy[:, 1])
            ),
        )

        for (fid, row), geometry in zip(self._gdf.iterrows(), geometries):
            extra = {
                k: row[k] for k in row.index if k not in (*_CORE_COLUMNS, "geometry")
            }
            target_collection.addROI(
                geometry=geometry,
                name=row["name"],
                color=row["color"],
                roiType=row["roi_type"],
                **extra,
            )

        return target_collection

    # --- Factory ---

    @classmethod
    def fromImage(cls, image: VardaRaster) -> ROICollection:
        """Create an empty collection with CRS/transform from a VardaRaster,
        following later changes to them (``followImage``)."""
        collection = cls(crs=image.crs, transform=image.transform)
        collection.followImage(image)
        return collection

    def followImage(self, image: VardaRaster) -> None:
        """Keep this collection's CRS and transform those of ``image``: a
        coordinate system set, fixed or undone on the image later (Image
        Properties) reaches the ROIs, their exports and their measures. The
        image's signal holds this collection weakly."""
        self._image = image
        image.sigMetadataChanged.connect(self._onImageMetadataChanged)

    def _onImageMetadataChanged(self) -> None:
        if self._image is not None:
            self.setGeoreference(self._image.crs, self._image.transform)

    def setGeoreference(self, crs: CRS | None, transform: Affine) -> None:
        """Read the ROIs' map coordinates with ``crs`` and ``transform``,
        keeping every ROI on the same pixels: a changed CRS changes only how
        the same map numbers are read, while gaining or losing a CRS (or a
        new transform) re-expresses the geometry between pixel and map
        coordinates. Emits ``sigGeoreferenceChanged`` and
        ``sigCollectionChanged`` when anything changed."""
        if crs is self._crs and transform == self._transform:
            return
        toPixels = ~self._transform if self._crs is not None else Affine.identity()
        toStored = transform if crs is not None else Affine.identity()
        change = toStored * toPixels
        if not change.is_identity and len(self._gdf):
            self._gdf["geometry"] = shapely.transform(
                self._gdf.geometry.values,
                lambda xy: np.column_stack(change * (xy[:, 0], xy[:, 1])),
            )
        self._crs = crs
        self._transform = transform
        self._gdf = self._gdf.set_crs(crs, allow_override=True)
        # removed ROIs were kept in the old coordinates
        self.clearHistory()
        self.sigGeoreferenceChanged.emit()
        self.sigCollectionChanged.emit()

    # --- Internal helpers ---

    def _rowToVardaROI(self, fid: int, row: pd.Series) -> VardaROI:
        """Convert a GeoDataFrame row to an immutable VardaROI."""
        # Collect user-defined properties (non-core columns)
        props = {k: row[k] for k in row.index if k not in (*_CORE_COLUMNS, "geometry")}
        return VardaROI(
            fid=fid,
            name=row["name"],
            color=row["color"],
            geometry=row["geometry"],
            roiType=row["roi_type"],
            properties=props,
        )
