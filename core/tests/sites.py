"""Made-up sites for the tests: a sloping airborne scan and a dense ground-based scan of part of it.

EPSG:6590 (Vermont, US survey feet) like RDG's sites. Classes are the truth (2 ground, 5 tree),
so the PDAL stand-in can use them.
"""

from __future__ import annotations

import laspy
import numpy as np
from osgeo import osr

FT_PER_M = 1.0 / 0.3048


def wkt_6590(vertical_epsg: int | None = None) -> str:
    """WKT for EPSG:6590, optionally compound with a vertical CRS."""
    s = osr.SpatialReference()
    s.ImportFromEPSG(6590)
    if vertical_epsg is None:
        return s.ExportToWkt()
    v = osr.SpatialReference()
    v.ImportFromEPSG(vertical_epsg)
    c = osr.SpatialReference()
    c.SetCompoundCS("test compound", s, v)
    return c.ExportToWkt()


X0, Y0 = 1_600_000.0, 500_000.0  # a round, made-up place: no real site


def terrain(x, y):
    """Ground: 950 ft, sloping 5% east and 2% north, with a gentle bump."""
    return 950.0 + 0.05 * (x - X0) + 0.02 * (y - Y0) + 3.0 * np.sin((x - X0) / 40.0)


TREES = ((80.0, 80.0, 70.0, 20.0), (200.0, 150.0, 60.0, 18.0), (120.0, 230.0, 50.0, 16.0))  # x, y, height, radius
HOUSE = (230.0, 40.0, 270.0, 70.0)  # x0, y0, x1, y1 (offsets from X0, Y0); eaves 10 ft, ridge 18 ft
TRUNK = (200.0, 150.0, 1.0)  # under the second tree: x, y, radius (ft)
UNDERSTORY = (150.0, 120.0, 0.3, 8.0)  # x, y, trunk radius, height


def write_cloud(path, x, y, z, cls, wkt=None, returns=None):
    """A LAS 1.4 file (point format 6) with a CRS."""
    header = laspy.LasHeader(point_format=6, version="1.4")
    header.offsets = [float(np.min(x)), float(np.min(y)), float(np.min(z))]
    header.scales = [0.01, 0.01, 0.01]
    if wkt is not False:
        header.add_crs(_crs(wkt or wkt_6590()))
    las = laspy.LasData(header)
    las.x, las.y, las.z = x, y, z
    las.classification = cls.astype(np.uint8)
    nr = np.ones(len(x), np.uint8) if returns is None else returns.astype(np.uint8)
    las.number_of_returns = nr
    las.return_number = np.ones(len(x), np.uint8)
    las.write(str(path))
    return str(path)


def _crs(wkt):
    import pyproj

    return pyproj.CRS.from_wkt(wkt)


def state_scan(path, size=300.0, density=1.0, z_scale=1.0, seed=1, wkt=None, trees=True, outliers=0, house=True):
    """Sparse airborne-like scan over size × size ft: ground, dome-shaped crowns (several returns per
    pulse) and a gable-roofed house (one return)."""
    rng = np.random.default_rng(seed)
    n = int(size * size * density)
    x = X0 + rng.uniform(0, size, n)
    y = Y0 + rng.uniform(0, size, n)
    z = terrain(x, y) + rng.normal(0, 0.1, n)
    cls = np.full(n, 2)
    ret = np.ones(n)
    if trees:
        for tx, ty, th, tr in TREES:
            d = np.hypot(x - X0 - tx, y - Y0 - ty)
            hit = (d < tr) & (rng.random(n) < 0.7)  # some pulses reach the ground under crowns
            z[hit] += th * np.sqrt(1 - (d[hit] / tr) ** 2) * rng.uniform(0.9, 1.0, hit.sum())
            cls[hit] = 5
            ret[hit] = rng.integers(2, 5, hit.sum())
    if house:
        x0, y0, x1, y1 = HOUSE
        inside = (x - X0 >= x0) & (x - X0 < x1) & (y - Y0 >= y0) & (y - Y0 < y1)
        mid = (y0 + y1) / 2
        roof = 10 + 8 * (1 - np.abs(y[inside] - Y0 - mid) / ((y1 - y0) / 2))
        base = terrain(np.full(inside.sum(), X0 + x0 - 3), y[inside])  # house sits level with its uphill side
        z[inside] = base + roof
        cls[inside] = 6
    if outliers:
        idx = rng.choice(n, outliers, replace=False)
        z[idx] += 1000.0
    return write_cloud(path, x, y, z * z_scale, cls, wkt, ret)


def _cylinder(rng, cx, cy, r, top, density=300):
    """Points on one side of a trunk (as a scanner sees it), from the ground to `top` ft."""
    n = int(top * density)
    a = np.radians(rng.uniform(-100, 100, n))
    rr = r + rng.normal(0, 0.01, n)
    return X0 + cx + rr * np.cos(a), Y0 + cy + rr * np.sin(a), rng.uniform(0.3, top, n)


def ground_scan(
    path,
    center=(150.0, 150.0),
    radius=70.0,
    density=12.0,
    z_offset=0.0,
    z_scale=1.0,
    seed=2,
    wkt=None,
    outliers=0,
    trunks=True,
):
    """Dense ground-based scan: points thin out toward its edge (as a scanner's do); trunks seen."""
    rng = np.random.default_rng(seed)
    n = int(np.pi * radius**2 * density)
    r = radius * np.sqrt(rng.random(n))
    keep = rng.random(n) < np.clip(1.4 - r / radius, 0, 1) ** 2  # thins to nothing at the edge
    t = rng.uniform(0, 2 * np.pi, n)
    x = X0 + center[0] + r * np.cos(t)
    y = Y0 + center[1] + r * np.sin(t)
    x, y = x[keep], y[keep]
    z = terrain(x, y) + rng.normal(0, 0.05, x.size) + z_offset
    cls = np.full(x.size, 2)
    if trunks:
        parts = [(x, y, z, cls)]
        for cx, cy, tr, top in ((TRUNK[0], TRUNK[1], TRUNK[2], 20.0), UNDERSTORY):
            tx, ty, th = _cylinder(rng, cx, cy, tr, top)
            parts.append((tx, ty, terrain(tx, ty) + th + z_offset, np.ones(tx.size)))
        # the understory tree's small crown
        cx, cy, _r, top = UNDERSTORY
        k = 800
        ang, rad = rng.uniform(0, 2 * np.pi, k), 4 * np.sqrt(rng.random(k))
        tx, ty = X0 + cx + rad * np.cos(ang), Y0 + cy + rad * np.sin(ang)
        parts.append((tx, ty, terrain(tx, ty) + top - rad * 0.5 + z_offset, np.ones(k)))
        x, y, z, cls = (np.concatenate([p[i] for p in parts]) for i in range(4))
    if outliers:
        idx = rng.choice(x.size, outliers, replace=False)
        z[idx] -= 1000.0
    return write_cloud(path, x, y, z * z_scale, cls, wkt)
