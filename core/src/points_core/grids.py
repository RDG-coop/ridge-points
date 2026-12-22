"""Rasters on one shared grid: GeoTIFF read/write, gap filling and distance, through GDAL.

Every grid of a run shares a `GridSpec` (origin, cell size, size, CRS), so cells line up exactly
between scans. Gap filling and distance use GDAL's own FillNodata and ComputeProximity (working
principle 1). Empty cells are NaN in memory and -9999 in files.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .units import positions_and_heights

NODATA = -9999.0


def gdal_errors():
    """GDAL errors raised as exceptions inside a `with` block only (QGIS's global setting and
    other plugins are left alone)."""
    from contextlib import nullcontext

    from osgeo import gdal

    mgr = getattr(gdal, "ExceptionMgr", None)
    return mgr(useExceptions=True) if mgr else nullcontext()


@dataclass(frozen=True)
class GridSpec:
    """A grid: lower-left corner (xmin, ymin), square cell size, columns, rows and CRS (WKT)."""

    xmin: float
    ymin: float
    cell: float
    width: int
    height: int
    wkt: str = ""

    @classmethod
    def covering(cls, bounds_list, cell: float, wkt: str = "") -> GridSpec:
        """The grid that covers every (xmin, ymin, xmax, ymax), snapped to multiples of the cell."""
        xmin = min(b[0] for b in bounds_list)
        ymin = min(b[1] for b in bounds_list)
        xmax = max(b[2] for b in bounds_list)
        ymax = max(b[3] for b in bounds_list)
        x0 = math.floor(xmin / cell) * cell
        y0 = math.floor(ymin / cell) * cell
        w = max(1, int(math.ceil((xmax - x0) / cell)))
        h = max(1, int(math.ceil((ymax - y0) / cell)))
        return cls(x0, y0, cell, w, h, wkt)

    @property
    def ymax(self) -> float:
        """Top edge."""
        return self.ymin + self.height * self.cell

    @property
    def xmax(self) -> float:
        """Right edge."""
        return self.xmin + self.width * self.cell

    @property
    def shape(self) -> tuple:
        """(rows, columns), north row first, as in the GeoTIFF."""
        return (self.height, self.width)

    @property
    def geotransform(self) -> tuple:
        """GDAL geotransform (north up)."""
        return (self.xmin, self.cell, 0.0, self.ymax, 0.0, -self.cell)

    @property
    def cell_area(self) -> float:
        """Area of one cell."""
        return self.cell * self.cell

    def index(self, x, y):
        """(row, col) arrays for coordinates; cells outside are -1."""
        col = np.floor((np.asarray(x) - self.xmin) / self.cell).astype(np.int64)
        row = np.floor((self.ymax - np.asarray(y)) / self.cell).astype(np.int64)
        bad = (col < 0) | (col >= self.width) | (row < 0) | (row >= self.height)
        col[bad] = -1
        row[bad] = -1
        return row, col

    def matches(self, other: GridSpec, tol: float = 1e-6) -> bool:
        """True when two grids line up cell for cell."""
        return (
            self.width == other.width
            and self.height == other.height
            and abs(self.xmin - other.xmin) <= tol * max(1.0, self.cell)
            and abs(self.ymin - other.ymin) <= tol * max(1.0, self.cell)
            and abs(self.cell - other.cell) <= tol * self.cell
        )

    def key(self) -> str:
        """A short text that identifies this grid (for caching)."""
        return f"{self.xmin:.6f},{self.ymin:.6f},{self.cell:.6f},{self.width},{self.height}"


@dataclass
class Grid:
    """Values on a GridSpec (float, NaN = empty)."""

    spec: GridSpec
    values: np.ndarray

    @classmethod
    def empty(cls, spec: GridSpec) -> Grid:
        """All cells empty."""
        return cls(spec, np.full(spec.shape, np.nan, dtype=np.float64))

    @property
    def filled(self) -> np.ndarray:
        """True where a cell has a value."""
        return np.isfinite(self.values)

    def write(self, path, description: str = "", dtype: str = "Float32") -> str:
        """Write as a GeoTIFF (compressed), with the positions' CRS (the height system goes in the metadata, as
        HEIGHT_SYSTEM) and -9999 for empty cells."""

        from .inuse import replace

        # written beside it and swapped in: never half a file under the real name, and one that is open in QGIS on
        # Windows is said to be (GDAL's own words were "Deleting … failed: Permission denied")
        part = Path(f"{path}.part.tif")
        with gdal_errors():
            self._write(part, description, dtype)
        replace(part, path)
        Path(f"{path}.aux.xml").unlink(missing_ok=True)  # (QGIS's statistics of the last one)
        return str(path)

    def _write(self, path, description, dtype):
        from osgeo import gdal

        drv = gdal.GetDriverByName("GTiff")
        gtype = {
            "Float32": gdal.GDT_Float32,
            "Float64": gdal.GDT_Float64,
            "Byte": gdal.GDT_Byte,
            "UInt32": gdal.GDT_UInt32,
        }[dtype]
        ds = drv.Create(
            str(path), self.spec.width, self.spec.height, 1, gtype, options=["COMPRESS=DEFLATE", "TILED=YES"]
        )
        ds.SetGeoTransform(self.spec.geotransform)
        if self.spec.wkt:
            positions, heights, height_unit = positions_and_heights(self.spec.wkt)
            ds.SetProjection(positions)
            if heights:
                ds.SetMetadataItem("HEIGHT_SYSTEM", heights)
        band = ds.GetRasterBand(1)
        if self.spec.wkt and height_unit and dtype.startswith("Float"):  # (GDAL took it from the combined system)
            band.SetUnitType(height_unit)
        nod = {"Byte": 255, "UInt32": 0}.get(dtype, NODATA)
        if dtype != "UInt32":  # ID rasters: 0 means none, and is a real value for PDAL to sample
            band.SetNoDataValue(nod)
        if description:
            band.SetDescription(description)
            ds.SetMetadataItem("DESCRIPTION", description)
        band.WriteArray(np.where(np.isfinite(self.values), self.values, nod))
        ds.FlushCache()
        ds = None

    @classmethod
    def read(cls, path, expect: GridSpec | None = None) -> Grid:
        """Read band 1 of a GeoTIFF; with expect, check it lines up with that grid (and say so if not)."""
        from osgeo import gdal

        with gdal_errors():
            ds = gdal.Open(str(path))
        gt = ds.GetGeoTransform()
        cell = gt[1]
        spec = GridSpec(
            gt[0], gt[3] - ds.RasterYSize * cell, cell, ds.RasterXSize, ds.RasterYSize, ds.GetProjection()
        )
        band = ds.GetRasterBand(1)
        arr = band.ReadAsArray().astype(np.float64)
        nod = band.GetNoDataValue()
        if nod is not None:
            arr[arr == nod] = np.nan
        ds = None
        if expect is not None and not spec.matches(expect):
            raise ValueError(
                f"The grid in {path} doesn't line up with the run's grid "
                f"({spec.key()} instead of {expect.key()}); it may come from an older run."
            )
        return cls(expect or spec, arr)


def _mem(values: np.ndarray, spec: GridSpec, nodata: float):
    from osgeo import gdal

    ds = gdal.GetDriverByName("MEM").Create("", spec.width, spec.height, 1, gdal.GDT_Float64)
    ds.SetGeoTransform(spec.geotransform)
    b = ds.GetRasterBand(1)
    b.SetNoDataValue(nodata)
    b.WriteArray(values)
    return ds, b


def fill_gaps(grid: Grid, max_distance: float, smoothing: int = 0) -> Grid:
    """Empty cells filled from their neighbours up to max_distance (CRS units), with GDAL's
    FillNodata (inverse-distance from the edges of each gap). Gaps wider than that stay empty."""
    from osgeo import gdal

    if grid.filled.all() or not grid.filled.any():
        return Grid(grid.spec, grid.values.copy())
    vals = np.where(grid.filled, grid.values, NODATA)
    ds, band = _mem(vals, grid.spec, NODATA)
    cells = max(1, int(math.ceil(max_distance / grid.spec.cell)))
    with gdal_errors():
        gdal.FillNodata(band, None, cells, smoothing)
    out = band.ReadAsArray().astype(np.float64)
    out[out == NODATA] = np.nan
    del ds  # closes the GDAL dataset
    return Grid(grid.spec, out)


def distance_to(mask: np.ndarray, spec: GridSpec) -> np.ndarray:
    """Distance (CRS units) from each cell to the nearest cell where mask is True, with GDAL's
    ComputeProximity. Cells where mask is True are 0. Everything is far (inf) when mask is empty."""
    from osgeo import gdal

    if not mask.any():
        return np.full(spec.shape, np.inf)
    src, sband = _mem(mask.astype(np.float64), spec, -1.0)
    dst, dband = _mem(np.zeros(spec.shape), spec, -1.0)
    with gdal_errors():
        gdal.ComputeProximity(sband, dband, ["VALUES=1", "DISTUNITS=GEO"])
    out = dband.ReadAsArray().astype(np.float64)
    del src, dst  # closes the GDAL datasets
    return out


def smoothstep(t: np.ndarray) -> np.ndarray:
    """0 to 1 with no kink at either end (3t² − 2t³), t clipped to 0..1."""
    t = np.clip(t, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def sieve(mask: np.ndarray, spec: GridSpec, max_cells: int) -> np.ndarray:
    """The mask with patches smaller than max_cells (of either value) merged into what surrounds
    them, with GDAL's SieveFilter: small holes in an area are closed and small specks removed."""
    from osgeo import gdal

    if max_cells < 2:
        return mask.copy()
    ds = gdal.GetDriverByName("MEM").Create("", spec.width, spec.height, 1, gdal.GDT_Byte)
    ds.SetGeoTransform(spec.geotransform)
    band = ds.GetRasterBand(1)
    band.WriteArray(mask.astype(np.uint8))
    with gdal_errors():
        gdal.SieveFilter(band, None, band, int(max_cells), 4)
    out = band.ReadAsArray().astype(bool)
    ds = None
    return out
