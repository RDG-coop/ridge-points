"""A stand-in for the plugin's PDAL pipelines, for testing where PDAL isn't installed.

Same methods as `points_core.runner.PdalRunner`. It does NOT find ground: it keeps the classes already
in the file (made-up test clouds carry their true classes; anything not ground is reset to 1), and
marks points far above or below the rest as noise. Everything else follows what the real pipelines
ask PDAL to do: ranges, gridding (a point counts in every cell whose centre is within `radius`),
heights above a ground raster, sampling ID rasters, and the labelling rules (filters.assign
expressions, evaluated here with numpy).
"""

from __future__ import annotations

import re

import laspy
import numpy as np
from laspy.vlrs.vlrlist import VLRList

from points_core.grids import Grid, GridSpec

_LASPY = {
    "X": "x",
    "Y": "y",
    "Z": "z",
    "Classification": "classification",
    "NumberOfReturns": "number_of_returns",
    "ReturnNumber": "return_number",
}


def _dim(las, name) -> np.ndarray:
    return np.asarray(las[_LASPY.get(name, name)], dtype=np.float64)


def _range(las, cond: str) -> np.ndarray:
    m = re.fullmatch(r"(\w+)(!?)\[([^:\]]*):([^\]]*)\]", cond)
    if not m:
        raise ValueError(f"fakepdal can't read the range {cond!r}")
    v = _dim(las, m.group(1))
    lo = float(m.group(3)) if m.group(3) else -np.inf
    hi = float(m.group(4)) if m.group(4) else np.inf
    inside = (v >= lo) & (v <= hi)
    return ~inside if m.group(2) == "!" else inside


def _conditions(las, conditions) -> np.ndarray:
    if isinstance(conditions, str):
        conditions = [conditions]
    keep = np.ones(len(las.points), bool)
    for c in conditions:
        if c:
            keep &= _range(las, c)
    return keep


def _write(las, dst, extra: dict | None = None):
    """Write as plain LAS/LAZ (laspy can't write COPC's index), adding extra dims {name: (dtype, values)}."""
    las.header.vlrs = VLRList([v for v in las.header.vlrs if v.user_id != "copc"])
    if getattr(las, "evlrs", None) is not None:
        las.evlrs = VLRList([v for v in las.evlrs if v.user_id != "copc"])
    for name, (dtype, values) in (extra or {}).items():
        if name not in las.point_format.dimension_names:
            las.add_extra_dim(laspy.ExtraBytesParams(name=name, type=dtype))
        las[name] = values.astype(dtype)
    las.write(str(dst))


def _inside(crop: str, las) -> np.ndarray:
    """The points inside a polygon (WKT)."""
    from osgeo import ogr

    g = ogr.CreateGeometryFromWkt(crop)
    e = g.GetEnvelope()
    xs, ys = np.asarray(las.x), np.asarray(las.y)
    near = np.flatnonzero((xs >= e[0]) & (xs <= e[1]) & (ys >= e[2]) & (ys <= e[3]))
    pt = ogr.Geometry(ogr.wkbPoint)
    keep = []
    for i in near:
        pt.Empty()
        pt.AddPoint_2D(float(xs[i]), float(ys[i]))
        if g.Contains(pt):
            keep.append(i)
    return np.array(keep, dtype=int)


def _assign(las, values: dict, expr: str):
    """Apply one filters.assign expression: "Dim = value WHERE a == 1 && b < 2 || ..."."""
    target, _, rest = expr.partition("=")
    value, _, where = rest.partition("WHERE")
    target, value = target.strip(), float(value)
    env = {k: v for k, v in values.items()}
    py = where.strip()
    for name in sorted(env, key=len, reverse=True):
        py = re.sub(rf"\b{name}\b", f"env['{name}']", py)
    parts = re.split(r"(&&|\|\|)", py)
    py = "".join({"&&": " & ", "||": " | "}.get(p, f"({p.strip()})") for p in parts)
    mask = eval(py, {"env": env}) if where.strip() else np.ones(len(las.points), bool)  # noqa: S307 (test code)
    values[target] = np.where(mask, value, values[target])


class FakeRunner:
    """The PdalRunner methods, with laspy and numpy."""

    def __init__(self):
        self.calls = []

    def describe(self) -> str:
        """Says it is the stand-in."""
        return "the test stand-in for PDAL (fakepdal)"

    def prepare(self, src, dst, units, smrf, clean, keep_ground=False, crop=None) -> dict:
        """Keep ground (2) from the file, everything else 1; far-off points noise (7). (With
        keep_ground the real pipeline does the same; without, SMRF finds the ground.)"""
        self.calls.append(("prepare", src, keep_ground))
        las = laspy.read(src)
        if crop:
            las.points = las.points[_inside(crop, las)]
            if len(las.points) == 0:
                _write(las, dst)
                return {}
        z = np.asarray(las.z)
        lo, hi = np.percentile(z, [0.5, 99.5])
        cls = np.where(np.asarray(las.classification) == 2, 2, 1).astype(np.uint8)
        cls[(z < lo - 50) | (z > hi + 50)] = 7
        las.classification = cls
        _write(las, dst)
        u, n = np.unique(cls, return_counts=True)
        return {int(a): int(b) for a, b in zip(u, n)}

    def grid(self, src, spec: GridSpec, outputs: dict, conditions, dimension: str = "Z"):
        """mean / count / max / min of `dimension` for points meeting the conditions, per cell."""
        self.calls.append(("grid", src, tuple(outputs)))
        las = laspy.read(src)
        keep = _conditions(las, conditions)
        x, y = (np.asarray(a)[keep] for a in (las.x, las.y))
        z = _dim(las, dimension)[keep]
        radius = spec.cell * 0.7072
        n = np.zeros(spec.shape)
        s = np.zeros(spec.shape)
        mx = np.full(spec.shape, -np.inf)
        mn = np.full(spec.shape, np.inf)
        row, col = spec.index(x, y)
        ok = row >= 0
        x, y, z, row, col = x[ok], y[ok], z[ok], row[ok], col[ok]
        for dr in (-1, 0, 1):
            for dc in (-1, 0, 1):
                r, c = row + dr, col + dc
                inside = (r >= 0) & (r < spec.height) & (c >= 0) & (c < spec.width)
                cx = spec.xmin + (c + 0.5) * spec.cell
                cy = spec.ymax - (r + 0.5) * spec.cell
                near = inside & ((x - cx) ** 2 + (y - cy) ** 2 <= radius**2)
                np.add.at(n, (r[near], c[near]), 1)
                np.add.at(s, (r[near], c[near]), z[near])
                np.maximum.at(mx, (r[near], c[near]), z[near])
                np.minimum.at(mn, (r[near], c[near]), z[near])
        with np.errstate(invalid="ignore", divide="ignore"):
            values = {
                "mean": np.where(n > 0, s / n, np.nan),
                "count": np.where(n > 0, n, np.nan),
                "max": np.where(n > 0, mx, np.nan),
                "min": np.where(n > 0, mn, np.nan),
            }
        for kind, path in outputs.items():
            Grid(spec, values[kind]).write(path)

    def hag(self, src, dst, ground_tif):
        """HeightAboveGround = Z minus the ground raster at each point (0 where there is none)."""
        self.calls.append(("hag", src))
        las = laspy.read(src)
        g = Grid.read(ground_tif)
        row, col = g.spec.index(np.asarray(las.x), np.asarray(las.y))
        gz = np.full(row.shape, np.nan)
        ok = row >= 0
        gz[ok] = g.values[row[ok], col[ok]]
        h = np.where(np.isfinite(gz), np.asarray(las.z) - gz, 0.0)
        _write(las, dst, {"HeightAboveGround": (np.float64, h)})

    def transform(self, src, dst, matrix):
        """Every point moved by the 4 × 4 matrix (rows)."""
        self.calls.append(("transform", src))
        las = laspy.read(src)
        x, y, z = np.asarray(las.x), np.asarray(las.y), np.asarray(las.z)
        m = np.asarray(matrix, dtype=float)
        nx, ny, nz = (m[i, 0] * x + m[i, 1] * y + m[i, 2] * z + m[i, 3] for i in range(3))
        las.x, las.y, las.z = nx, ny, nz
        las.write(dst)

    def pulses(self, src) -> dict:
        """As PdalRunner.pulses."""
        las = laspy.read(src)
        out = {d: _dim(las, d) for d in ("X", "Y", "Z", "ReturnNumber")}
        out.update(GpsTime=_dim(las, "gps_time"), PointSourceId=_dim(las, "point_source_id"))
        names = list(las.point_format.dimension_names)
        out["ScanAngle"] = _dim(las, "scan_angle") * 0.006 if "scan_angle" in names else _dim(las, "scan_angle_rank")
        return out

    def merge(self, srcs, dst):
        """Several clouds into one file."""
        self.calls.append(("merge", tuple(srcs)))
        parts = [laspy.read(s) for s in srcs]
        out = parts[0]
        if len(parts) > 1:
            # Each file keeps its coordinates as whole numbers from its own offset: copy the stored numbers
            # straight across and the later files' points move (2026-12-07: the barn scan, 396 ft south).
            # So the merged file is filled through real coordinates, as PDAL does.
            out = laspy.LasData(
                laspy.LasHeader(point_format=parts[0].header.point_format, version=parts[0].header.version)
            )
            out.header.scales = parts[0].header.scales
            out.header.offsets = parts[0].header.offsets
            # (the point format brings the extra dimensions, HeightAboveGround and the like)
            n = sum(len(p.points) for p in parts)
            out.points = laspy.ScaleAwarePointRecord.zeros(n, header=out.header)
            for dim in parts[0].point_format.dimension_names:
                if dim not in ("X", "Y", "Z"):
                    out[dim] = np.concatenate([np.asarray(p[dim]) for p in parts])
            out.x = np.concatenate([np.asarray(p.x) for p in parts])
            out.y = np.concatenate([np.asarray(p.y) for p in parts])
            out.z = np.concatenate([np.asarray(p.z) for p in parts])
        _write(out, dst)

    def read(self, src, conditions, extra=(), step=1, crop=None) -> dict:
        """As PdalRunner.read: the core dimensions and the extra ones (crop: polygons, WKT)."""
        self.calls.append(("read", src))
        las = laspy.read(src)
        mask = _conditions(las, conditions)
        if crop:
            from osgeo import ogr

            xs, ys = np.asarray(las.x), np.asarray(las.y)
            inside = np.zeros(len(xs), bool)
            for w in crop:
                e = ogr.CreateGeometryFromWkt(w).GetEnvelope()  # (the envelope: enough for the tests)
                inside |= (xs >= e[0]) & (xs <= e[1]) & (ys >= e[2]) & (ys <= e[3])
            mask &= inside
        keep = np.flatnonzero(mask)[:: max(1, int(step))]
        dims = ("X", "Y", "Z", "ReturnNumber", "NumberOfReturns", "Classification", *extra)
        return {d: _dim(las, d)[keep] for d in dims}

    def points(self, src, conditions, dims) -> dict:
        """{dimension: array} of the points meeting the conditions."""
        self.calls.append(("points", src))
        las = laspy.read(src)
        keep = _conditions(las, conditions)
        return {d: _dim(las, d)[keep] for d in dims}

    def label(
        self,
        src,
        dst,
        id_rasters: dict,
        rules,
        tree_slabs=None,
        wall_cells=None,
        structures=None,
        roof_tops=None,
        crop=None,
        also=None,
    ) -> dict:
        """IDs from rasters, then the label pipeline's filters.assign rules."""
        from points_core import pipelines

        self.calls.append(("label", src))
        las = laspy.read(src)
        if crop:
            las.points = las.points[_inside(crop, las)]
        values = {
            "Classification": np.asarray(las.classification).astype(np.float64),
            "HeightAboveGround": _dim(las, "HeightAboveGround"),
        }
        sampled = dict(id_rasters)
        if wall_cells and "BuildingID" in id_rasters and rules.wall_min > 0:
            sampled[pipelines.WALL] = wall_cells
        if structures:
            sampled[pipelines.STRUCT] = structures
        if roof_tops and "BuildingID" in id_rasters:
            sampled[pipelines.ROOF] = roof_tops
        for dim, tif in sampled.items():
            g = Grid.read(tif)
            row, col = g.spec.index(np.asarray(las.x), np.asarray(las.y))
            v = np.zeros(row.shape)
            ok = row >= 0
            v[ok] = np.nan_to_num(g.values[row[ok], col[ok]])
            values[dim] = v
        if tree_slabs is not None:  # TreeID band by band, each for its slab of heights
            from osgeo import gdal

            files = tree_slabs.path if isinstance(tree_slabs.path, list | tuple) else None
            ds = gdal.Open(files[0] if files else tree_slabs.path)
            g = Grid.read(files[0] if files else tree_slabs.path)
            row, col = g.spec.index(np.asarray(las.x), np.asarray(las.y))
            h = values["HeightAboveGround"]
            k = np.clip(np.floor((h - tree_slabs.bottom) / tree_slabs.step), 0, tree_slabs.bands - 1).astype(int)
            k[h < tree_slabs.bottom] = -1
            v = values["TreeID"].copy() if "TreeID" in values else np.zeros(len(h))
            inwin = np.ones(len(h), bool)
            if tree_slabs.window is not None:
                x0, y0, x1, y1 = tree_slabs.window
                xs, ys = np.asarray(las.x), np.asarray(las.y)
                inwin = (xs >= x0) & (xs < x1) & (ys >= y0) & (ys < y1)
            for b in range(tree_slabs.bands):
                # (like PDAL: a multi-band file is read at its first band only)
                one = gdal.Open(files[b]) if files else ds  # (kept open while its band is read)
                arr = one.GetRasterBand(1).ReadAsArray()
                m = (k == b) & (row >= 0) & inwin
                v[m] = arr[row[m], col[m]]
            values["TreeID"] = v
            ds = None
        stages = pipelines.label(src, dst, id_rasters, rules, tree_slabs, wall_cells, structures, roof_tops)
        for expr in next(s for s in stages if s["type"] == "filters.assign")["value"]:
            _assign(las, values, expr)
        las.classification = values["Classification"].astype(np.uint8)
        extra = {d: (np.uint32, values[d]) for d in dict.fromkeys((*id_rasters, *(["TreeID"] if tree_slabs else [])))}
        _write(las, dst, extra)
        if also:
            other = laspy.read(also)
            other.points = other.points[np.isin(np.asarray(other.classification), pipelines.AT_A_BUILDING)]
            if len(other.points):
                part = f"{dst}.buildings.laz"
                if "TreeID" in las.point_format.dimension_names:
                    _write(other, part, {"TreeID": (np.uint32, np.zeros(len(other.points)))})
                else:
                    other.write(part)
                self.merge([dst, part], dst)
        u, n = np.unique(values["Classification"].astype(int), return_counts=True)
        return {int(a): int(b) for a, b in zip(u, n)}
