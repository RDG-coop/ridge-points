"""Small raster calculations on numpy arrays (plain functions): neighbourhood max and mean,
growing and shrinking masks, how flat a surface is, labelling connected areas, and turning labelled
areas into polygons (GDAL's Polygonize).

numpy only (plus GDAL for polygons): both ship with QGIS, so nothing extra to install.
"""

from __future__ import annotations

import numpy as np

N8 = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]
N4 = [(-1, 0), (1, 0), (0, -1), (0, 1)]


def shifted(a: np.ndarray, dr: int, dc: int, fill) -> np.ndarray:
    """a moved by (dr, dc): out[r, c] = a[r + dr, c + dc], `fill` outside."""
    out = np.full_like(a, fill)
    h, w = a.shape
    r0, r1 = max(0, -dr), min(h, h - dr)
    c0, c1 = max(0, -dc), min(w, w - dc)
    out[r0:r1, c0:c1] = a[r0 + dr : r1 + dr, c0 + dc : c1 + dc]
    return out


def max3(a: np.ndarray) -> np.ndarray:
    """Highest value in each cell's 3×3 neighbourhood (NaN counts as lowest)."""
    b = np.nan_to_num(a, nan=-np.inf)
    out = b.copy()
    for dr, dc in N8:
        np.maximum(out, shifted(b, dr, dc, -np.inf), out=out)
    return out


def smooth3(a: np.ndarray) -> np.ndarray:
    """3×3 weighted mean (1-2-1 in each direction), ignoring empty cells; empty stays empty."""
    ok = np.isfinite(a)
    v = np.where(ok, a, 0.0)
    w = ok.astype(float)
    num, den = np.zeros_like(v), np.zeros_like(v)
    for dr in (-1, 0, 1):
        for dc in (-1, 0, 1):
            k = (2 - abs(dr)) * (2 - abs(dc))
            num += k * shifted(v, dr, dc, 0.0)
            den += k * shifted(w, dr, dc, 0.0)
    with np.errstate(invalid="ignore", divide="ignore"):
        out = num / den
    return np.where(ok, out, np.nan)


def dilate(mask: np.ndarray, steps: int = 1) -> np.ndarray:
    """Mask grown by `steps` cells (8-neighbours)."""
    m = mask.copy()
    for _ in range(steps):
        g = m.copy()
        for dr, dc in N8:
            g |= shifted(m, dr, dc, False)
        m = g
    return m


def erode(mask: np.ndarray, steps: int = 1) -> np.ndarray:
    """Mask shrunk by `steps` cells (8-neighbours); the grid's edge counts as outside."""
    return ~dilate(~mask, steps)


def plane_rms(a: np.ndarray) -> np.ndarray:
    """How far each 3×3 neighbourhood is from a flat (possibly sloping) plane: the RMS of the
    least-squares plane's residuals. Roofs are near 0; tree crowns are rough. NaN where any of the
    nine cells is empty."""
    v = np.nan_to_num(a, nan=0.0)
    ok = np.isfinite(a).astype(float)
    s = sx = sy = s2 = cnt = 0.0
    for dr in (-1, 0, 1):
        for dc in (-1, 0, 1):
            sh = shifted(v, dr, dc, 0.0)
            cnt = cnt + shifted(ok, dr, dc, 0.0)
            s = s + sh
            s2 = s2 + sh * sh
            sx = sx + dc * sh
            sy = sy + dr * sh
    # For a full 3×3 window: residual SS = Σv² − 9·mean² − 6·b² − 6·c², b = Σx·v/6, c = Σy·v/6.
    ss = s2 - s * s / 9.0 - sx * sx / 6.0 - sy * sy / 6.0
    out = np.sqrt(np.clip(ss, 0.0, None) / 9.0)
    return np.where(cnt == 9, out, np.nan)


def label(mask: np.ndarray, eight: bool = True) -> tuple:
    """Connected areas of a mask: (labels, count), labels 1..count, 0 outside. Min-label spreading
    with pointer jumping: a few dozen numpy passes even for large areas."""
    h, w = mask.shape
    idx = np.arange(h * w, dtype=np.int64).reshape(h, w)
    big = np.int64(h * w)
    lab = np.where(mask, idx, big)
    nbrs = N8 if eight else N4
    while True:
        new = lab.copy()
        for dr, dc in nbrs:
            np.minimum(new, np.where(mask, shifted(lab, dr, dc, big), big), out=new)
        flat = new.ravel()
        inside = flat < big
        # pointer jumping: follow each label to its own label until stable
        while True:
            nxt = flat.copy()
            nxt[inside] = flat[flat[inside]]
            if np.array_equal(nxt, flat):
                break
            flat = nxt
        new = flat.reshape(h, w)
        if np.array_equal(new, lab):
            break
        lab = new
    roots, inv = np.unique(lab[mask], return_inverse=True)
    out = np.zeros((h, w), dtype=np.int64)
    out[mask] = inv + 1
    return out, len(roots)


def per_label(labels: np.ndarray, n: int, values: np.ndarray, how: str) -> np.ndarray:
    """A statistic of `values` per label 1..n (index 0 unused): "sum", "count", "max", "min",
    "mean", "median" or a percentile such as "p95". NaN values are left out; labels with none give NaN."""
    lab = labels.ravel()
    v = values.ravel().astype(np.float64)
    ok = (lab > 0) & np.isfinite(v)
    lab, v = lab[ok], v[ok]
    out = np.full(n + 1, np.nan)
    if how in ("sum", "count", "mean"):
        cnt = np.bincount(lab, minlength=n + 1).astype(float)
        if how == "count":
            return cnt
        sm = np.bincount(lab, weights=v, minlength=n + 1)
        if how == "sum":
            return sm
        with np.errstate(invalid="ignore", divide="ignore"):
            return np.where(cnt > 0, sm / cnt, np.nan)
    if how in ("max", "min"):
        fill = -np.inf if how == "max" else np.inf
        acc = np.full(n + 1, fill)
        (np.maximum if how == "max" else np.minimum).at(acc, lab, v)
        return np.where(np.isfinite(acc), acc, np.nan)
    if how == "median" or how.startswith("p"):
        q = 50.0 if how == "median" else float(how[1:])
        order = np.lexsort((v, lab))
        lab, v = lab[order], v[order]
        starts = np.searchsorted(lab, np.arange(n + 1), "left")
        ends = np.searchsorted(lab, np.arange(n + 1), "right")
        for i in range(1, n + 1):
            if ends[i] > starts[i]:
                out[i] = float(np.percentile(v[starts[i] : ends[i]], q))
        return out
    raise ValueError(how)


def inside(polygon_wkt: str, spec) -> np.ndarray:
    """Cells a polygon (WKT, the grid's CRS) touches, as a boolean grid."""
    from osgeo import gdal, ogr, osr

    from .grids import gdal_errors

    with gdal_errors():
        ds = gdal.GetDriverByName("MEM").Create("", spec.width, spec.height, 1, gdal.GDT_Byte)
        ds.SetGeoTransform(spec.geotransform)
        srs = osr.SpatialReference()
        if spec.wkt:
            srs.ImportFromWkt(spec.wkt)
            ds.SetProjection(spec.wkt)
        vds = ogr.GetDriverByName("Memory").CreateDataSource("b")
        layer = vds.CreateLayer("b", srs if spec.wkt else None, ogr.wkbUnknown)
        f = ogr.Feature(layer.GetLayerDefn())
        f.SetGeometry(ogr.CreateGeometryFromWkt(polygon_wkt))
        layer.CreateFeature(f)
        gdal.RasterizeLayer(ds, [1], layer, burn_values=[1], options=["ALL_TOUCHED=TRUE"])
        out = ds.GetRasterBand(1).ReadAsArray() > 0
    del f, layer, vds, ds
    return out


def polygons(labels: np.ndarray, spec, simplify: float = 0.0) -> dict:
    """{label: WKB (bytes) of the (multi)polygon} of each labelled area, with GDAL's Polygonize;
    simplified by `simplify` (CRS units) keeping shapes valid. WKB rather than OGR objects, so no
    GDAL object outlives this call."""
    from osgeo import gdal, ogr, osr

    from .grids import gdal_errors

    h, w = labels.shape
    with gdal_errors():
        ds = gdal.GetDriverByName("MEM").Create("", w, h, 1, gdal.GDT_Int32)
        ds.SetGeoTransform(spec.geotransform)
        band = ds.GetRasterBand(1)
        band.WriteArray(labels.astype(np.int32))
        mds = gdal.GetDriverByName("MEM").Create("", w, h, 1, gdal.GDT_Byte)
        mband = mds.GetRasterBand(1)
        mband.WriteArray((labels > 0).astype(np.uint8))
        srs = osr.SpatialReference()
        if spec.wkt:
            srs.ImportFromWkt(spec.wkt)
        vds = ogr.GetDriverByName("Memory").CreateDataSource("p")
        layer = vds.CreateLayer("p", srs if spec.wkt else None, ogr.wkbPolygon)
        layer.CreateField(ogr.FieldDefn("id", ogr.OFTInteger))
        gdal.Polygonize(band, mband, layer, 0, [], callback=None)
    out: dict = {}
    for f in layer:
        i = f.GetField("id")
        g = f.GetGeometryRef().Clone()
        out[i] = g if i not in out else out[i].Union(g)
    result = {}
    for i, g in out.items():
        if simplify > 0:
            simple = g.SimplifyPreserveTopology(simplify)
            if simple is not None and not simple.IsEmpty():
                g = simple
        result[i] = bytes(g.ExportToWkb())
    del out, layer, vds, ds, mds
    return result
