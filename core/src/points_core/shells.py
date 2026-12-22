"""Lift 2b: building shells: walls, roof faces and the outline (DESIGN §6; contract v4).

For each building found on the airborne scan's roofs (buildings.py), the points around it are read and:

1. **Walls seen** (ground-based scan): points 3–8 ft above the ground are gridded at 0.25 ft; straight
   runs are found with a line search, kept if they are thin and stand the full height (a wall, not a
   hedge), squared to the building's main directions, and joined where they are one wall broken by
   windows.
2. **Roof as gable wings**: ridges are lines higher than the roof a few feet to either side. Each is
   fitted as a gable (two planes meeting at the ridge; the sides may differ) to every point near it,
   from both scans: the airborne scan's last returns reach roofs under trees, and points well above
   the fitted roof (branches) are set aside. Each wing is trimmed to where it matches, and roof left
   unexplained gets its own wing, or a single plane (flat or one slope).
3. **Outline**: inside a building the ground-based scan sees no ground, so the empty area that seen
   walls surround on most sides is the footprint, its edges snapped to the walls. Where walls weren't
   seen enough, the roof's outline less the overhang (measured where a wall was seen, else 1.5 ft),
   pushed out to any seen wall just beyond it.
4. **Roof faces**: each wing's two sides and each plane, where it is the highest roof, within the
   outline plus the overhang; nothing left as a hole (a gap takes the nearest face).
5. **Walls**: the outline's edges, counter-clockwise (the building on the left), from the ground to
   the roof above them (`top_z` the eaves, `peak_z` a gable end's peak), with how much of each the
   scan saw.

Everything is in the CRS's units; settings are in metres (round feet) and converted.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

import numpy as np

from . import rasterops as ro
from .grids import GridSpec
from .units import US_SURVEY_FOOT_M, CrsUnits

FT = US_SURVEY_FOOT_M


@dataclass(frozen=True)
class ShellSettings:
    """Lengths in metres (defaults are round feet); used in the CRS's units."""

    margin_m: float = 25 * FT  # points read this far around a building's roof
    wall_band_m: tuple = (3 * FT, 8 * FT)  # walls are looked for at these heights above the ground
    wall_cell_m: float = 0.25 * FT
    line_tol_m: float = 0.3 * FT  # a wall's points lie this close to its line
    min_wall_m: float = 4 * FT  # shortest wall run kept
    wall_gap_m: float = 3 * FT  # a run is broken by a gap longer than this
    wall_thin: float = 0.6  # share of a run's points within line_tol of it (a wall is thin)
    wall_cover: float = 0.35  # share of 1 ft × 1 ft squares from 1 to 8 ft up with points (full height)
    snap_deg: float = 4.0  # walls within this of a main direction are squared to it
    roof_min_m: float = 6 * FT  # roof points are at least this high above the ground
    ridge_rise_m: float = 0.8 * FT  # a ridge is this much higher than the roof ...
    ridge_off_m: float = 4 * FT  # ... this far to either side
    min_ridge_m: float = 8 * FT
    fit_tol_m: float = 0.5 * FT  # a point fits a roof plane within this
    explain_tol_m: float = 1.0 * FT  # the roof is explained where the model is within this
    min_patch_m2: float = 50 * FT * FT  # unexplained roof smaller than this is left to its neighbours
    overhang_m: float = 1.5 * FT  # used where no wall was seen to measure it
    max_overhang_m: float = 4 * FT
    wall_push_m: float = 8 * FT  # a seen wall this far outside a roof-based outline moves it out
    thickness_m: float = 0.5 * FT  # wall thickness where it couldn't be measured
    state_weight: float = 8.0  # a state point counts as this many ground-scan points in roof fits

    def as_dict(self) -> dict:
        """For the run's record."""
        return asdict(self)


@dataclass
class Shell:
    """One building's shell, in the CRS's coordinates and vertical units."""

    building_id: int
    outline: list  # [(x, y), ...] closed, counter-clockwise
    outline_from: str  # "walls" or "roof"
    overhang: float
    walls: list = field(
        default_factory=list
    )  # dicts: p, q, base_z, top_z, peak_z, thickness, measured, seen, confidence
    roofs: list = field(default_factory=list)  # dicts: ring [(x, y, z)], kind, slope, aspect, confidence
    roof_outline: list = field(default_factory=list)
    eave_z: float | None = None
    roof_z: float | None = None
    confidence: float = 0.0
    notes: list = field(default_factory=list)
    steps: list = field(default_factory=list)  # vertical faces between roof levels: [[x, y, z] × 4]

    def as_dict(self) -> dict:
        """JSON-friendly (for the run's cache)."""
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> Shell:
        """Back from the cache."""
        return cls(**d)


# ---------------------------------------------------------------------------------------- small helpers


class _Ras:
    """A small grid in local coordinates, row 0 at the south (y up)."""

    def __init__(self, x0, y0, cell, w, h):
        self.x0, self.y0, self.cell, self.w, self.h = float(x0), float(y0), float(cell), int(w), int(h)
        jj, ii = np.mgrid[0 : self.h, 0 : self.w]
        self.X = self.x0 + (ii + 0.5) * self.cell
        self.Y = self.y0 + (jj + 0.5) * self.cell

    @classmethod
    def around(cls, xy, cell, pad):
        lo = np.floor((xy.min(0) - pad) / cell) * cell
        hi = np.ceil((xy.max(0) + pad) / cell) * cell
        w, h = ((hi - lo) / cell).astype(int) + 1
        return cls(lo[0], lo[1], cell, w, h)

    def index(self, x, y):
        i = np.floor((np.asarray(x) - self.x0) / self.cell).astype(np.int64)
        j = np.floor((np.asarray(y) - self.y0) / self.cell).astype(np.int64)
        ok = (i >= 0) & (i < self.w) & (j >= 0) & (j < self.h)
        return j, i, ok

    def count(self, x, y):
        out = np.zeros((self.h, self.w))
        j, i, ok = self.index(x, y)
        np.add.at(out, (j[ok], i[ok]), 1)
        return out

    def top(self, x, y, z):
        out = np.full((self.h, self.w), np.nan)
        j, i, ok = self.index(x, y)
        np.fmax.at(out, (j[ok], i[ok]), z[ok])
        return out

    def spec(self):
        return GridSpec(self.x0, self.y0, self.cell, self.w, self.h)

    def polygons(self, labels, simplify=0.0):
        """{label: OGR geometry} (labels are south-up here; GridSpec rasters are north-up)."""
        from osgeo import ogr

        return {k: ogr.CreateGeometryFromWkb(v) for k, v in ro.polygons(labels[::-1], self.spec(), simplify).items()}


def _median(a, r):
    """(2r+1)² median filter ignoring empty cells."""
    stack = [ro.shifted(a, dr, dc, np.nan) for dr in range(-r, r + 1) for dc in range(-r, r + 1)]
    with np.errstate(all="ignore"):
        import warnings

        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            return np.where(np.isfinite(a), np.nanmedian(np.stack(stack), axis=0), np.nan)


def _fill_holes(mask):
    lab, n = ro.label(~mask, eight=False)
    if n == 0:
        return mask.copy()
    edge = np.unique(np.r_[lab[0], lab[-1], lab[:, 0], lab[:, -1]])
    hole = ~np.isin(lab, edge) & (lab > 0)
    return mask | hole


def _open(mask, k=1):
    return ro.dilate(ro.erode(mask, k), k)


def _close(mask, k=1):
    return ro.erode(ro.dilate(mask, k), k)


def _keep_big(mask, min_cells):
    lab, n = ro.label(mask)
    if n == 0:
        return mask
    sizes = ro.per_label(lab, n, np.ones(mask.shape), "count")
    return (lab > 0) & (sizes[lab] >= min_cells)


def _nearest_fill(lab, mask, steps=200):
    """Labels spread into the unlabelled cells of `mask` (each takes a neighbour's), so no hole stays."""
    out = lab.copy()
    for _ in range(steps):
        todo = mask & (out == 0)
        if not todo.any():
            break
        grown = np.zeros_like(out)
        for dr, dc in ro.N8:
            sh = ro.shifted(out, dr, dc, 0)
            grown = np.where((grown == 0) & (sh > 0), sh, grown)
        new = todo & (grown > 0)
        if not new.any():
            break
        out = np.where(new, grown, out)
    return out


def _signed_area(r):
    r = np.asarray(r, dtype=float)
    if r.ndim != 2 or len(r) < 3:  # a ring collapsed to a point or a line has no area (Farmhouse, 261213)
        return 0.0
    x, y = r[:, 0], r[:, 1]
    return 0.5 * float((x * np.roll(y, -1) - np.roll(x, -1) * y).sum())


def _open_ring(r):
    r = np.asarray(r, float)
    if len(r) > 1 and np.allclose(r[0], r[-1]):
        r = r[:-1]
    keep = [p for k, p in enumerate(r) if np.linalg.norm(p - r[k - 1]) > 1e-6]
    return np.array(keep)


def _poly(pts):
    from osgeo import ogr

    r = _open_ring(pts)
    ring = ogr.Geometry(ogr.wkbLinearRing)
    for p in r:
        ring.AddPoint_2D(float(p[0]), float(p[1]))
    ring.AddPoint_2D(float(r[0][0]), float(r[0][1]))
    g = ogr.Geometry(ogr.wkbPolygon)
    g.AddGeometry(ring)
    return g


def _rings(g):
    """Outer rings (open, N×2) of a polygon or multipolygon."""
    if g is None or g.IsEmpty():
        return []
    name = g.GetGeometryName()
    parts = [g] if name == "POLYGON" else [g.GetGeometryRef(i) for i in range(g.GetGeometryCount())]
    return [
        _open_ring(np.array(p.GetGeometryRef(0).GetPoints())[:, :2])
        for p in parts
        if p.GetGeometryName() == "POLYGON"
    ]


def _offset_ring(ring, o):
    """A ring offset outward by o (inward when negative), corners kept sharp."""
    r = _open_ring(ring)
    if _signed_area(r) < 0:
        r = r[::-1]
    lines = []
    for k in range(len(r)):
        p, q = r[k], r[(k + 1) % len(r)]
        d = (q - p) / np.linalg.norm(q - p)
        lines.append((d, p + np.array([d[1], -d[0]]) * o))
    out = []
    for k in range(len(lines)):
        (d1, p1), (d2, p2) = lines[k - 1], lines[k]
        a = np.array([d1, -d2]).T
        if abs(np.linalg.det(a)) < 1e-6:
            out.append(p2)
            continue
        s = np.linalg.solve(a, p2 - p1)
        out.append(p1 + d1 * s[0])
    return np.array(out)


def _dir(theta):
    a = np.radians(theta)
    u = np.array([np.cos(a), np.sin(a)])
    return u, np.array([-u[1], u[0]])


def _angdiff(a, b, period=180.0):
    return abs((a - b + period / 2) % period - period / 2)


# ------------------------------------------------------------------------------------------------ walls


TRACE = None  # a list to collect what the wall search did (for development)


def _sharpest(pts, w, tol):
    """The direction (degrees, 0–90) across which the points stack up most sharply (walls)."""

    def score(th):
        u, n = _dir(th)
        out = 0.0
        for v in (pts @ u, pts @ n):
            hist, _ = np.histogram(v, np.arange(v.min() - tol, v.max() + 2 * tol, tol), weights=w)
            out += float((hist**2).sum())
        return out

    best = max(np.arange(0, 90, 0.5), key=score)
    return float(max(np.arange(best - 0.5, best + 0.51, 0.05), key=score) % 90)


def wall_lines(x, y, h, s, rng=None):
    """Straight wall runs seen in the ground-based scan: [{c, d, t0, t1, w}] (local coordinates)."""
    lo, hi = s["band"]
    m = (h > lo) & (h < hi)
    if m.sum() < 50:
        return []
    xy = np.c_[x[m], y[m]]
    cell = s["wall_cell"]
    org = xy.min(0)
    ij = np.floor((xy - org) / cell).astype(np.int64)
    key = ij[:, 0] * 10_000_000 + ij[:, 1]
    k, cnt = np.unique(key, return_counts=True)
    floor = max(3.0, float(np.median(cnt)))  # dense cells: a wall's face (scans differ in density)
    keep = cnt >= floor
    i, j = k[keep] // 10_000_000, k[keep] % 10_000_000
    pts = np.c_[org[0] + (i + 0.5) * cell, org[1] + (j + 0.5) * cell]
    w = cnt[keep].astype(float)
    tol, gap, min_len = s["line_tol"], s["wall_gap"], s["min_wall"]
    segs = []
    alive = np.ones(len(pts), bool)
    min_cells = 0.5 * min_len / cell
    done = []
    # Walls run in a few directions: the sharpest one (its walls stack up when the points are
    # projected across it), every line across it and at right angles to it, then the next family.
    for _family in range(2):
        idx = np.flatnonzero(alive)
        if len(idx) < 2 * min_cells:
            break
        th = _sharpest(pts[idx], w[idx], tol)
        if TRACE is not None:
            TRACE.append(("family", th, len(idx), len(pts)))
        if any(_angdiff(th, d0, 90) < 5 for d0 in done):
            break
        done.append(th)
        for ang in (th, th + 90):
            u, n = _dir(ang)
            idx = np.flatnonzero(alive)
            if len(idx) < min_cells:
                break
            o_all = pts[idx] @ n
            bins = np.arange(o_all.min() - tol, o_all.max() + 2 * tol, tol)
            hist, edges = np.histogram(o_all, bins, weights=w[idx])
            pair = hist[:-1] + hist[1:]
            for _ in range(len(pair)):  # lines across this direction, strongest first
                k = int(np.argmax(pair))
                if pair[k] < min_cells * floor:
                    break
                pair[max(0, k - 1) : k + 2] = 0
                sel = alive[idx] & (np.abs(o_all - edges[k + 1]) < tol)
                if sel.sum() < min_cells:
                    continue
                peak = float(np.average(o_all[sel], weights=w[idx][sel]))
                sel = alive[idx] & (np.abs(o_all - peak) < tol)
                t = pts[idx][sel] @ u
                order = np.argsort(t)
                t, ii = t[order], idx[sel][order]
                for run in np.split(np.arange(len(t)), np.flatnonzero(np.diff(t) > gap) + 1):
                    if t[run[-1]] - t[run[0]] >= min_len and len(run) >= min_cells:
                        segs.append(
                            {
                                "c": n * peak,
                                "d": u,
                                "t0": float(t[run[0]]),
                                "t1": float(t[run[-1]]),
                                "w": float(w[ii[run]].sum()),
                            }
                        )
                        alive[ii[run]] = False  # only a wall's own points are used up
    if TRACE is not None:
        TRACE.append(("runs", [dict(g) for g in segs]))
    # a wall is thin and stands the full height (a hedge or a shrub isn't, and isn't thin)
    walls = []
    mh = (h > 0.15 * hi) & (h < 1.5 * hi)
    hx, hy, hh = x[mh], y[mh], h[mh]
    bucket = 4 * min_len  # a coarse index so each run only looks at the points near it
    bk = np.floor(hx / bucket).astype(np.int64) * 1_000_003 + np.floor(hy / bucket).astype(np.int64)
    order = np.argsort(bk, kind="stable")
    bk_sorted = bk[order]
    for sg in segs:
        n = np.array([-sg["d"][1], sg["d"][0]])
        ends = np.array([sg["c"] + sg["d"] * sg["t0"], sg["c"] + sg["d"] * sg["t1"]])
        lo_b = np.floor((ends.min(0) - bucket) / bucket).astype(np.int64)
        hi_b = np.floor((ends.max(0) + bucket) / bucket).astype(np.int64)
        idx = []
        for bx in range(lo_b[0], hi_b[0] + 1):
            for by in range(lo_b[1], hi_b[1] + 1):
                key_ = bx * 1_000_003 + by
                a_, b_ = np.searchsorted(bk_sorted, [key_, key_ + 1])
                idx.append(order[a_:b_])
        idx = np.concatenate(idx) if idx else np.zeros(0, np.int64)
        rel = np.c_[hx[idx], hy[idx]] - sg["c"]
        t, o = rel @ sg["d"], rel @ n
        h_ = hh[idx]
        near = (t > sg["t0"]) & (t < sg["t1"]) & (np.abs(o) < 5 * tol)
        if near.sum() < 20:
            continue
        on = np.abs(o[near]) < tol
        thin = on.mean()
        unit = hi / 8.0  # 1 ft in the CRS's units
        ti = ((t[near][on] - sg["t0"]) // unit).astype(int)
        hi_ = (h_[near][on] // unit).astype(int)
        ok = (hi_ >= 1) & (hi_ < 8)
        cover = len(set(zip(ti[ok].tolist(), hi_[ok].tolist()))) / (max((sg["t1"] - sg["t0"]) / unit, 1) * 7)
        if thin > s["thin"] and cover > s["cover"]:
            walls.append(sg)
    return walls


def main_directions(segs, fallback=None):
    """The building's main directions (degrees, 0–90), strongest first, from the wall runs' lengths."""
    if not segs:
        return [fallback % 90] if fallback is not None else [0.0]
    ang = np.array([np.degrees(np.arctan2(s["d"][1], s["d"][0])) % 90 for s in segs])
    L = np.array([s["t1"] - s["t0"] for s in segs])
    out, left, first = [], np.ones(len(ang), bool), 0.0
    while left.any():
        best, bw = 0.0, 0.0
        for b in np.arange(0, 90, 0.5):
            wsum = (L * (_angdiff(ang, b, 90) < 3) * left).sum()
            if wsum > bw:
                best, bw = b, wsum
        if bw <= 0 or (out and bw < 0.2 * first):
            break
        first = first or bw
        sel = left & (_angdiff(ang, best, 90) < 3)
        off = ((ang[sel] - best + 45) % 90) - 45
        out.append(float((best + np.average(off, weights=L[sel])) % 90))
        left &= ~sel
    return out or ([fallback % 90] if fallback is not None else [0.0])


def join_walls(segs, dirs, snap, tol):
    """Wall runs squared to the main directions and joined where they lie on one line."""
    lines = []
    for sg in segs:
        a = np.degrees(np.arctan2(sg["d"][1], sg["d"][0]))
        for m in dirs:
            hit = [m + 90 * k for k in range(4) if _angdiff(a, m + 90 * k, 360) < snap]
            if hit:
                a = hit[0]
                break
        mid = sg["c"] + sg["d"] * (sg["t0"] + sg["t1"]) / 2
        lines.append((a % 180, mid, sg["t1"] - sg["t0"]))
    lines.sort(key=lambda v: -v[2])
    out = []
    for a, mid, L in lines:
        u, n = _dir(a)
        for g in out:
            if _angdiff(a, g["a"]) < 0.5 and abs((mid - g["p"]) @ g["n"]) < tol:
                t = (mid - g["p"]) @ g["d"]
                g["parts"].append((t - L / 2, t + L / 2))
                break
        else:
            out.append({"a": a, "d": u, "n": n, "p": mid, "parts": [(-L / 2, L / 2)]})
    for g in out:
        g["t"] = (min(p[0] for p in g["parts"]), max(p[1] for p in g["parts"]))
    return out


# ------------------------------------------------------------------------------------------------ roofs


def gable_fit(xyz, w, theta, r0, along, half, tol, iters=5, search=2.0, step=0.1, init=None, reach=None):
    """Fit z = h − k1·max(d−r, 0) − k2·max(r−d, 0) to points near a ridge at angle theta.

    Points far above the fit (branches) and below it (walls, the inside) are set aside as it settles.
    Returns the wing, or None."""
    u, n = _dir(theta)
    t = xyz[:, :2] @ u
    d = xyz[:, :2] @ n
    if reach is None:  # past the ridge's ends: 3 ft for a first fit; a refit from a good start may look further
        reach = 6 * tol if init is None else half / 2
    sel = (np.abs(d - r0) < half) & (t > along[0] - reach) & (t < along[1] + reach)
    if sel.sum() < 30:
        return None
    tt, dd, zz, ww = t[sel], d[sel], xyz[sel, 2], w[sel]
    keep = np.ones(len(zz), bool)
    r = r0
    if init is not None:  # refining a fit: start from it, so walls and the inside don't pull it down
        dr0 = dd - r
        m0 = init[0] - init[1] * np.maximum(dr0, 0) - init[2] * np.maximum(-dr0, 0)
        keep = np.abs(zz - m0) < 4 * tol
        search, step = 0.6, 0.05
    coef = None
    for k, cut in enumerate(np.geomspace(4 * tol, tol, iters)):
        best = None
        for rr in np.arange(r - search, r + search + 1e-9, step):
            dk = dd[keep] - rr
            m = np.c_[np.ones(keep.sum()), -np.maximum(dk, 0), -np.maximum(-dk, 0)]
            sw = np.sqrt(ww[keep])
            c_, *_ = np.linalg.lstsq(m * sw[:, None], zz[keep] * sw, rcond=None)
            e = float((((m @ c_) - zz[keep]) ** 2 * ww[keep]).sum())
            if best is None or e < best[0]:
                best = (e, rr, c_)
        _, r, coef = best
        dr = dd - r
        model = coef[0] - coef[1] * np.maximum(dr, 0) - coef[2] * np.maximum(-dr, 0)
        keep = np.abs(zz - model) < cut
        if keep.sum() < 30:
            return None
        search, step = (0.6, 0.05) if k == 0 else (0.3, 0.05)
    h, k1, k2 = (float(v) for v in coef)
    if min(k1, k2) < 0.08:
        return None
    dr = dd - r
    model = h - k1 * np.maximum(dr, 0) - k2 * np.maximum(-dr, 0)
    inl = np.abs(zz - model) < tol
    if inl.sum() < 30:
        return None
    t_ext = (float(np.percentile(tt[inl], 0.5)), float(np.percentile(tt[inl], 99.5)))
    if init is not None:  # the longest stretch along the ridge where the roof's points continue (gaps up to 5 ft)
        unit = 2 * tol
        ti = tt[inl]
        f = np.floor((ti - ti.min()) / unit).astype(int)
        run = np.flatnonzero(np.bincount(f) >= 3)
        if len(run):
            piece = max(np.split(run, np.flatnonzero(np.diff(run) > 5) + 1), key=len)
            t_ext = (float(ti.min() + piece[0] * unit), float(ti.min() + (piece[-1] + 1) * unit))
            inl &= (tt >= t_ext[0]) & (tt <= t_ext[1])
    return {
        "kind": "gable",
        "theta": float(theta % 180),
        "r": float(r),
        "h": h,
        "k1": k1,
        "k2": k2,
        "t": t_ext,
        "e": (float(np.percentile(dr[inl], 1)), float(np.percentile(dr[inl], 99))),
        "rms": float(np.sqrt(((zz - model)[inl] ** 2).mean())),
        "n": int(inl.sum()),
    }


def wing_z(wg, X, Y, pad_t=0.0, e_pad=None):
    """A wing's roof height over a grid (NaN outside its box)."""
    if wg["kind"] == "plane":
        z = wg["a"] + wg["b"] * X + wg["c"] * Y
        return np.where(wg["mask_fn"](X, Y), z, np.nan)
    u, n = _dir(wg["theta"])
    t = X * u[0] + Y * u[1]
    d = X * n[0] + Y * n[1] - wg["r"]
    z = wg["h"] - wg["k1"] * np.maximum(d, 0) - wg["k2"] * np.maximum(-d, 0)
    inside = (t >= wg["t"][0] - pad_t) & (t <= wg["t"][1] + pad_t)
    if e_pad is not None:
        inside &= (d >= wg["e"][0] - e_pad) & (d <= wg["e"][1] + e_pad)
    return np.where(inside, z, np.nan)


def roof_direction(top, ras):
    """The main direction (degrees, 0–90) of the sloping roof on a top surface: the way its faces
    point, weighted by slope; None when nothing slopes."""
    z = _median(top, 1)
    gy, gx = np.gradient(z, ras.cell)
    slope = np.degrees(np.arctan(np.hypot(gx, gy)))
    ok = np.isfinite(slope) & (slope > 10) & (slope < 60)
    if ok.sum() < 30:
        return None
    ang = np.degrees(np.arctan2(gy[ok], gx[ok])) % 90
    hist = [(b, (np.cos(np.radians(4 * (ang - b))) ** 8).sum()) for b in np.arange(0, 90, 0.5)]
    return float(max(hist, key=lambda v: v[1])[0])


def find_ridges(top, ras, dirs, s):
    """Ridge lines on the top surface: (theta, r, (t0, t1))."""
    filled = top.copy()
    for _ in range(2):  # small holes (a sparse scan) filled from their neighbours
        with np.errstate(all="ignore"):
            import warnings

            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)
                nb = np.nanmean(np.stack([ro.shifted(filled, dr, dc, np.nan) for dr, dc in ro.N8]), axis=0)
        filled = np.where(np.isnan(filled), nb, filled)
    zs = _median(filled, 2)
    valid = np.isfinite(zs)
    off = s["ridge_off"] / ras.cell
    found = []
    for m in dirs:
        for th in (m, m + 90):
            u, n = _dir(th)

            def at(dx, dy):
                return ro.shifted(zs, int(round(dy)), int(round(dx)), np.nan)

            left, right = at(*(n * off)), at(*(-n * off))
            with np.errstate(invalid="ignore"):
                ridge = valid & (zs - left > s["ridge_rise"]) & (zs - right > s["ridge_rise"])
                ridge &= np.abs((zs - left) - (zs - right)) < 0.6 * np.fmax(zs - left, zs - right)
            ridge &= np.isfinite(left) & np.isfinite(right)
            if ridge.sum() < 5:
                continue
            px = np.c_[ras.X[ridge], ras.Y[ridge]]
            r, t = px @ n, px @ u
            unit = s["ridge_off"] / 4  # 1 ft
            bins = np.arange(r.min() - unit, r.max() + 2 * unit, unit)
            hist, edges = np.histogram(r, bins)
            for _ in range(10):
                k = int(np.argmax(hist))
                if hist[k] < 0.6 * s["min_ridge"] / ras.cell:
                    break
                r0 = (edges[k] + edges[k + 1]) / 2
                sel = np.abs(r - r0) < 1.5 * unit
                tr = np.sort(t[sel])
                for run in np.split(tr, np.flatnonzero(np.diff(tr) > 4 * unit) + 1):
                    if run[-1] - run[0] >= s["min_ridge"]:
                        found.append((th % 180, float(np.median(r[sel])), (float(run[0]), float(run[-1]))))
                hist[max(0, k - 2) : k + 3] = 0
    return found


def _same_ridge(a, b, s):
    return (
        _angdiff(a["theta"], b["theta"]) < 1
        and abs(a["r"] - b["r"]) < 5 * s["ridge_off"] / 4
        and a["t"][0] < b["t"][1] + 3 * s["ridge_off"] / 4
        and a["t"][1] > b["t"][0] - 3 * s["ridge_off"] / 4
    )


dbg_fits = None


def roof_wings(top, ras, pts, w, dirs, s):
    """Gable wings: ridges found on the top surface, fitted to every point near them, merged."""
    half = 25 * s["ridge_off"] / 4
    ok = np.isfinite(top)
    surf = np.c_[ras.X[ok], ras.Y[ok], top[ok]]  # the top surface: fitted first
    sw = np.ones(len(surf))

    def fit(th, r0, al):
        g = gable_fit(surf, sw, th, r0, al, half, s["fit_tol"])
        if g is None:
            return None
        g2 = gable_fit(pts, w, th, g["r"], g["t"], half, s["fit_tol"], init=(g["h"], g["k1"], g["k2"]))
        g = (
            g2
            if g2 is not None and g2["rms"] < 1.2 * s["fit_tol"]
            else (g if g["rms"] < 1.4 * s["fit_tol"] else None)
        )
        if g is None:
            return None
        # a roof is smooth: most of the top surface inside its box lies on it (a tree's crown doesn't)
        z = wing_z(g, surf[:, 0], surf[:, 1], e_pad=0.0)
        inside = np.isfinite(z)
        if inside.sum() < 20:
            return None
        g["smooth"] = float((np.abs(surf[inside, 2] - z[inside]) < 2 * s["fit_tol"]).mean())
        if dbg_fits is not None:
            dbg_fits.append(dict(g))
        return g if g["smooth"] >= 0.45 else None

    wings = []
    for th, r0, al in sorted(find_ridges(top, ras, dirs, s), key=lambda v: -(v[2][1] - v[2][0])):
        g = fit(th, r0, al)
        if g is None:
            continue
        wings.append(g)
    merged = True
    while merged:
        merged = False
        for i in range(len(wings)):
            for j in range(i + 1, len(wings)):
                a, b = wings[i], wings[j]
                if _same_ridge(a, b, s):
                    g = fit(a["theta"], (a["r"] + b["r"]) / 2, (min(a["t"][0], b["t"][0]), max(a["t"][1], b["t"][1])))
                    keep = g if g is not None else max(a, b, key=lambda v: v["n"])
                    wings = [v for k, v in enumerate(wings) if k not in (i, j)] + [keep]
                    merged = True
                    break
            if merged:
                break
    return wings


def explain(wings, meas, region, ras, dirs, s, rounds=8):
    """Trim each wing to where it matches the measured roof; fit what's left (new wings or planes)."""
    tol = s["explain_tol"]
    unit = s["ridge_off"] / 4

    def trim(wg):
        z = wing_z(wg, ras.X, ras.Y, e_pad=unit)
        ok = region & np.isfinite(z) & np.isfinite(meas) & (np.abs(meas - z) < tol)
        if ok.sum() < 30:
            return None
        u, _ = _dir(wg["theta"])
        tt = (ras.X * u[0] + ras.Y * u[1])[ok]
        f = np.floor((tt - tt.min()) / unit).astype(int)
        cnt = np.bincount(f)
        need = max(3, int(0.15 * (wg["e"][1] - wg["e"][0]) / unit))
        run = np.flatnonzero(cnt >= need)
        if len(run) == 0:
            return None
        pieces = np.split(run, np.flatnonzero(np.diff(run) > 2) + 1)
        piece = max(pieces, key=len)
        if len(piece) < 6:
            return None
        out = dict(wg)
        out["t"] = (float(tt.min() + piece[0] * unit), float(tt.min() + (piece[-1] + 1) * unit))
        return out

    wings = [v for v in (trim(wg) for wg in wings) if v]
    planes = []
    region = region.copy()
    min_cells = s["min_patch"] / ras.cell**2
    for _ in range(rounds):
        m = np.full(meas.shape, np.nan)
        for wg in wings + planes:
            m = np.fmax(m, wing_z(wg, ras.X, ras.Y, e_pad=unit))
        with np.errstate(invalid="ignore"):
            bad = region & np.isfinite(meas) & (np.isnan(m) | (np.abs(meas - m) > tol))
        bad = _open(bad, 1)
        lab, n = ro.label(bad)
        if n == 0:
            break
        sizes = ro.per_label(lab, n, np.ones(bad.shape), "count")
        k = int(np.argmax(sizes[1:])) + 1
        if sizes[k] < min_cells:
            break
        comp = lab == k
        new = _fit_patch(ras, meas, comp, dirs, s)
        if new is None:
            region &= ~comp  # can't be explained (a tree over the roof, a chimney): left to its neighbours
            continue
        if new["kind"] == "plane":
            planes.append(new)
        else:
            for i, o in enumerate(wings):  # a wing reaching over this lower roof is cut back
                oz = wing_z(o, ras.X, ras.Y, e_pad=unit)
                with np.errstate(invalid="ignore"):
                    clash = comp & np.isfinite(oz) & (oz - meas > tol)
                if clash.sum() > 10:
                    u, _ = _dir(o["theta"])
                    tc = (ras.X * u[0] + ras.Y * u[1])[clash]
                    if np.median(tc) > np.mean(o["t"]):
                        wings[i] = dict(o, t=(o["t"][0], min(o["t"][1], float(tc.min()))))
                    else:
                        wings[i] = dict(o, t=(max(o["t"][0], float(tc.max())), o["t"][1]))
            wings.append(new)
    return wings, planes


def _fit_patch(ras, meas, comp, dirs, s):
    """The best gable (any main direction, any ridge position) for a patch of roof; else one plane."""
    X, Y, Z = ras.X[comp], ras.Y[comp], meas[comp]
    tol = s["explain_tol"]
    best = None
    for th in sorted({(m + 90 * k) % 180 for m in dirs for k in (0, 1)}):
        u, n = _dir(th)
        t, d = X * u[0] + Y * u[1], X * n[0] + Y * n[1]
        for r in np.arange(np.percentile(d, 10), np.percentile(d, 90), ras.cell / 2):
            dr = d - r
            m = np.c_[np.ones(len(Z)), -np.maximum(dr, 0), -np.maximum(-dr, 0)]
            keep = np.ones(len(Z), bool)
            for _ in range(2):
                c_, *_ = np.linalg.lstsq(m[keep], Z[keep], rcond=None)
                res = Z - m @ c_
                keep = np.abs(res) < tol
            if keep.sum() < 0.6 * len(Z) or c_[1] < 0.08 or c_[2] < 0.08:
                continue
            rms = float(np.sqrt((res[keep] ** 2).mean()))
            if best is None or rms < best[0]:
                best = (
                    rms,
                    {
                        "kind": "gable",
                        "theta": float(th),
                        "r": float(r),
                        "h": float(c_[0]),
                        "k1": float(c_[1]),
                        "k2": float(c_[2]),
                        "t": (float(t.min()), float(t.max() + ras.cell)),
                        "e": (float(dr.min()), float(dr.max() + ras.cell)),
                        "rms": rms,
                        "n": int(keep.sum()),
                    },
                )
    if best and best[0] < 1.2 * s["fit_tol"]:
        return best[1]
    m = np.c_[np.ones(len(Z)), X, Y]
    keep = np.ones(len(Z), bool)
    for _ in range(3):
        c_, *_ = np.linalg.lstsq(m[keep], Z[keep], rcond=None)
        res = Z - m @ c_
        keep = np.abs(res) < tol
    if keep.sum() < 0.6 * len(Z) or np.sqrt((res[keep] ** 2).mean()) > 1.2 * s["fit_tol"]:
        return None
    j, i = np.nonzero(comp)
    cells = set(zip(j.tolist(), i.tolist()))

    def mask_fn(XX, YY, cells=cells, ras=ras):
        jj, ii, ok = ras.index(XX, YY)
        out = np.zeros(np.shape(XX), bool)
        flat = [(a, b) in cells for a, b in zip(jj.ravel().tolist(), ii.ravel().tolist())]
        out.ravel()[:] = np.array(flat) & ok.ravel()
        return out

    return {
        "kind": "plane",
        "a": float(c_[0]),
        "b": float(c_[1]),
        "c": float(c_[2]),
        "mask_fn": mask_fn,
        "n": int(keep.sum()),
    }


# --------------------------------------------------------------------------------------------- outline


def enclosed_empty(x, y, h, walls, ras, s):
    """Where the ground-based scan sees no ground and seen walls surround it on most sides."""
    unit = s["ridge_off"] / 4
    gm = np.abs(h) < 0.4 * unit
    g = ras.count(x[gm], y[gm])
    wall = np.zeros(g.shape, bool)
    for wl in walls:
        parts = sorted(wl["parts"])
        joined = [list(parts[0])]
        for t0, t1 in parts[1:]:  # windows and doors don't open the enclosure
            if t0 - joined[-1][1] < 8 * unit:
                joined[-1][1] = max(joined[-1][1], t1)
            else:
                joined.append([t0, t1])
        for t0, t1 in joined:
            tt = np.arange(t0, t1, ras.cell / 2)
            pp = wl["p"] + np.outer(tt, wl["d"])
            j, i, ok = ras.index(pp[:, 0], pp[:, 1])
            wall[j[ok], i[ok]] = True
    empty = (ro.smooth3(g) < 0.7) & ~wall
    jj, ii = np.nonzero(empty)
    hits = np.zeros(len(jj))
    reach = int(80 * unit / ras.cell)
    for k in range(16):
        a = 2 * np.pi * k / 16
        dx, dy = np.cos(a) * 0.5, np.sin(a) * 0.5
        xx, yy = ii + 0.5, jj + 0.5
        hit = np.zeros(len(jj), bool)
        for _ in range(2 * reach):
            xx, yy = xx + dx, yy + dy
            xi, yi = xx.astype(int), yy.astype(int)
            ok = (xi >= 0) & (xi < ras.w) & (yi >= 0) & (yi < ras.h)
            hh = np.zeros(len(jj), bool)
            hh[ok] = wall[yi[ok], xi[ok]]
            hit |= hh
        hits += hit
    enc = np.zeros(g.shape)
    enc[jj, ii] = hits / 16
    inside = empty & (enc >= 0.75)
    inside = _close(inside, 2)  # its edge stays just inside the walls, so it snaps onto them
    inside = _open(_fill_holes(inside), 2)
    return _keep_big(inside, 300 * unit**2 / ras.cell**2)


def regularise_ring(
    ring, dirs, walls, tol, snap_dist, join=None, min_edge=None, square=True, dirs_at=None, min_unseen=None
):
    """A ring simplified, every edge squared to the building's directions (square=False: only edges
    within 20° of one), moved onto a seen wall nearby, and small jogs removed (edges shorter than
    min_edge; parallel neighbours within `join` of each other become one edge). dirs_at(midpoint), if
    given, says which directions apply there (a wing turned another way only near its own walls); an
    edge not on a seen wall is removed when shorter than min_unseen.
    Returns (ring (closed), share of its length on seen walls)."""
    from osgeo import ogr

    join = tol if join is None else join
    min_edge = 2 * join if min_edge is None else min_edge
    g = ogr.Geometry(ogr.wkbLineString)
    for p in ring:
        g.AddPoint_2D(float(p[0]), float(p[1]))
    g.AddPoint_2D(float(ring[0][0]), float(ring[0][1]))
    simple = _open_ring(np.array(g.SimplifyPreserveTopology(tol).GetPoints())[:, :2])
    if len(simple) < 3:
        return None, 0.0
    edges = []
    for k in range(len(simple)):
        p, q = simple[k], simple[(k + 1) % len(simple)]
        d = q - p
        L = float(np.hypot(*d))
        if L < 1e-6:
            continue
        a = np.degrees(np.arctan2(d[1], d[0]))
        here = dirs_at((p + q) / 2) if dirs_at is not None else dirs
        cands = [(m + 90 * j, _angdiff(a, m + 90 * j, 360)) for m in here for j in range(4)]
        tgt, dd = min(cands, key=lambda c: c[1])
        if square or dd < 20:
            a = tgt
        u, n = _dir(a)
        off = float(((p + q) / 2) @ n)
        snapped = False
        for wl in walls:
            if _angdiff(a, wl["a"]) < 1.0:
                wo = float(wl["p"] @ n)
                tt = np.array([(p - wl["p"]) @ wl["d"], (q - wl["p"]) @ wl["d"]])
                overlap = min(tt.max(), wl["t"][1]) - max(tt.min(), wl["t"][0])
                if abs(wo - off) < snap_dist and overlap > 0.3 * L:
                    off, snapped = wo, True
                    break
        edges.append({"u": u, "n": n, "off": off, "L": L, "a": a % 360, "snapped": snapped, "mid": (p + q) / 2})

    def merge_parallel(edges):
        changed = True
        while changed and len(edges) > 3:
            changed = False
            for k in range(len(edges)):
                e, f = edges[k], edges[(k + 1) % len(edges)]
                limit = join if (e["snapped"] and f["snapped"]) or min_unseen is None else max(join, min_unseen)
                if _angdiff(e["a"], f["a"], 360) < 1 and abs(e["off"] - f["off"]) < limit:
                    if e["snapped"] != f["snapped"]:
                        off = e["off"] if e["snapped"] else f["off"]
                    else:
                        off = (e["off"] * e["L"] + f["off"] * f["L"]) / (e["L"] + f["L"])
                    mid = (e["mid"] * e["L"] + f["mid"] * f["L"]) / (e["L"] + f["L"])
                    edges[k] = dict(e, off=off, L=e["L"] + f["L"], mid=mid, snapped=e["snapped"] or f["snapped"])
                    del edges[(k + 1) % len(edges)]
                    changed = True
                    break
                if _angdiff(e["a"], f["a"] + 180, 360) < 1:  # a spike: drop the shorter
                    del edges[k if e["L"] < f["L"] else (k + 1) % len(edges)]
                    changed = True
                    break
        return edges

    def corners(edges):
        """Each edge's (start, end), jogs inserted between parallel neighbours."""
        ends = []
        for k in range(len(edges)):
            e, f = edges[k], edges[(k + 1) % len(edges)]
            a = np.array([e["n"], f["n"]])
            if abs(np.linalg.det(a)) < 1e-3:
                m = (e["mid"] + f["mid"]) / 2
                ends.append((m - e["n"] * (m @ e["n"] - e["off"]), m - f["n"] * (m @ f["n"] - f["off"])))
            else:
                v = np.linalg.solve(a, np.array([e["off"], f["off"]]))
                ends.append((v, v))
        return ends

    edges = merge_parallel(edges)
    for _ in range(4 * len(edges) + 10):
        if len(edges) <= 4:
            break
        ends = corners(edges)
        lens = [float(np.linalg.norm(ends[k][0] - ends[k - 1][1])) for k in range(len(edges))]
        short = [
            (ln, k)
            for k, ln in enumerate(lens)
            if ln < min_edge or (min_unseen is not None and not edges[k]["snapped"] and ln < min_unseen)
        ]
        if not short:
            break
        k = min(short)[1]
        del edges[k]
        edges = merge_parallel(edges)
    pts = []
    for start, end in corners(edges):
        pts.append(start)
        if np.linalg.norm(end - start) > 1e-9:
            pts.append(end)
    pts = _open_ring(np.array(pts))
    if len(pts) < 3:
        return None, 0.0
    poly = _poly(pts)
    if not poly.IsValid():  # a squared ring that crosses itself: keep its largest valid part
        fixed = poly.Buffer(0)
        rs = _rings(fixed)
        if not rs:
            return None, 0.0
        pts = max(rs, key=lambda r: abs(_signed_area(r)))
    share = sum(e["L"] for e in edges if e["snapped"]) / max(sum(e["L"] for e in edges), 1e-9)
    return np.vstack([pts, pts[:1]]), float(share)


def push_to_walls(ring, walls, reach):
    """Edges of a roof-based outline moved out to a seen wall just beyond them (walls are the truth)."""
    r = _open_ring(ring)
    if _signed_area(r) < 0:
        r = r[::-1]
    lines = []
    for k in range(len(r)):
        p, q = r[k], r[(k + 1) % len(r)]
        d = (q - p) / np.linalg.norm(q - p)
        nout = np.array([d[1], -d[0]])
        off = float(p @ nout)
        L = float(np.linalg.norm(q - p))
        for wl in walls:
            if abs(abs(wl["d"] @ d) - 1) < 1e-3 and wl["t"][1] - wl["t"][0] > 0.3 * L:
                wo = float(wl["p"] @ nout)
                tt = np.array([(p - wl["p"]) @ wl["d"], (q - wl["p"]) @ wl["d"]])
                overlap = min(tt.max(), wl["t"][1]) - max(tt.min(), wl["t"][0])
                if 0 < wo - off < reach and overlap > 0.3 * L:
                    off = max(off, wo)
        lines.append((d, nout * off))
    out = []
    for k in range(len(lines)):
        (d1, p1), (d2, p2) = lines[k - 1], lines[k]
        a = np.array([d1, -d2]).T
        if abs(np.linalg.det(a)) < 1e-6:
            out.append(p2)
            continue
        sol = np.linalg.solve(a, p2 - p1)
        out.append(p1 + d1 * sol[0])
    out = np.array(out)
    return np.vstack([out, out[:1]])


# --------------------------------------------------------------------------------------------- the lot


def find_shell(
    building_id: int,
    seed_wkb: bytes | None,
    scan: dict | None,
    state: dict | None,
    ground,
    units: CrsUnits,
    settings: ShellSettings | None = None,
    seed: int = 1,
    debug: dict | None = None,
) -> Shell | None:
    """One building's shell from the points around it. scan: {X, Y, Z, HeightAboveGround}; state: the
    same plus ReturnNumber and NumberOfReturns. ground(x, y) -> elevation. None when there is too
    little to go on (the building keeps its roof outline from buildings.py)."""
    from osgeo import ogr

    st = settings or ShellSettings()
    H = units.z_to_crs
    L = units.to_crs
    s = {
        "band": (H(st.wall_band_m[0]), H(st.wall_band_m[1])),
        "wall_cell": L(st.wall_cell_m),
        "line_tol": L(st.line_tol_m),
        "min_wall": L(st.min_wall_m),
        "wall_gap": L(st.wall_gap_m),
        "thin": st.wall_thin,
        "cover": st.wall_cover,
        "ridge_rise": H(st.ridge_rise_m),
        "ridge_off": L(st.ridge_off_m),
        "min_ridge": L(st.min_ridge_m),
        "fit_tol": H(st.fit_tol_m),
        "explain_tol": H(st.explain_tol_m),
        "min_patch": L(L(st.min_patch_m2)),
    }
    unit = L(FT)  # 1 ft in the CRS's units
    rng = np.random.default_rng(seed)
    notes = []
    seed_geom = ogr.CreateGeometryFromWkb(seed_wkb) if seed_wkb else None
    # local coordinates (small numbers)
    if seed_geom is not None:
        c = seed_geom.Centroid()
        org = np.array([round(c.GetX(), -1), round(c.GetY(), -1)])
    else:
        src = scan if scan is not None else state
        org = np.round(np.array([np.mean(src["X"]), np.mean(src["Y"])]), -1)

    def loc(d):
        return None if d is None or len(d["X"]) == 0 else {**d, "x": d["X"] - org[0], "y": d["Y"] - org[1]}

    scan, state = loc(scan), loc(state)
    hag = "HeightAboveGround"
    # 1. walls seen
    segs = wall_lines(scan["x"], scan["y"], scan[hag], s, rng) if scan is not None else []
    fallback = None
    if seed_geom is not None:
        ring = _rings(seed_geom)
        if ring:
            r0 = max(ring, key=lambda r: abs(_signed_area(r)))
            e = np.diff(np.vstack([r0, r0[:1]]), axis=0)
            ang = np.degrees(np.arctan2(e[:, 1], e[:, 0])) % 90
            ln = np.hypot(e[:, 0], e[:, 1])
            hist = [(b, (ln * (_angdiff(ang, b, 90) < 5)).sum()) for b in np.arange(0, 90, 1.0)]
            fallback = max(hist, key=lambda v: v[1])[0]
    dirs = main_directions(segs, fallback) if segs else None
    # 2. roof points: the ground-based scan's and the airborne scan's last returns, absolute elevations
    parts, wts, tops = [], [], []
    rmin = H(st.roof_min_m)
    if scan is not None:
        m = scan[hag] > rmin
        idx = np.flatnonzero(m)
        if len(idx) > 300_000:
            idx = rng.choice(idx, 300_000, replace=False)
        parts.append(np.c_[scan["x"][idx], scan["y"][idx], scan["Z"][idx]])
        wts.append(np.ones(len(idx)))
        tops.append(np.c_[scan["x"][m], scan["y"][m], scan["Z"][m]])
    if state is not None:
        last = state["ReturnNumber"] == state["NumberOfReturns"]
        m = (state[hag] > rmin) & last
        parts.append(np.c_[state["x"][m], state["y"][m], state["Z"][m]])
        wts.append(np.full(m.sum(), st.state_weight))
        mt = (state[hag] > rmin) & (state["NumberOfReturns"] <= 1) | m
        tops.append(np.c_[state["x"][mt], state["y"][mt], state["Z"][mt]])
    if not parts or sum(len(p) for p in parts) < 50:
        return None
    pts, w = np.vstack(parts), np.concatenate(wts)
    top_pts = np.vstack(tops)
    ras = _Ras.around(top_pts[:, :2], unit, 3 * unit)
    top = ras.top(top_pts[:, 0], top_pts[:, 1], top_pts[:, 2])
    if dirs is None:  # no walls seen: the way the roof's slopes face gives the building's direction
        d_roof = roof_direction(top, ras)
        if d_roof is not None:  # refined: the direction in which the ridges come out longest
            ok_ = np.isfinite(top)
            surf_ = np.c_[ras.X[ok_], ras.Y[ok_], top[ok_]]

            def fits(th):  # roof cells that the best gable at this angle explains
                best = 0
                for t_, r0, al in find_ridges(top, ras, [th], s):
                    g = gable_fit(surf_, np.ones(len(surf_)), t_, r0, al, 25 * s["ridge_off"] / 4, s["fit_tol"])
                    if g is not None:
                        best = max(best, g["n"])
                return best

            starts = [d_roof] + ([fallback] if fallback is not None else [])
            cands = np.unique(np.concatenate([np.arange(a - 8, a + 8.01, 1.0) for a in starts]) % 90)
            d_roof = max(cands, key=fits)
            d_roof = max(np.arange(d_roof - 0.8, d_roof + 0.81, 0.2), key=fits) % 90
        dirs = [d_roof] if d_roof is not None else main_directions([], fallback)
    walls = join_walls(segs, dirs, st.snap_deg, 2 * s["line_tol"])
    wings = roof_wings(top, ras, pts, w, dirs, s)
    if debug is not None:
        debug.update(segs=segs, dirs=dirs, walls=walls, wings0=[dict(v) for v in wings], top=top, ras=ras)
    # 3. the walls' outline (where the scan sees no ground inside seen walls)
    union = None
    for wg in wings:
        g = _poly(_wing_rect(wg))
        union = g if union is None else union.Union(g)
    walls_ring = None
    if scan is not None and walls:
        allw = np.array([wl["p"] + wl["d"] * t for wl in walls for t in wl["t"]])
        eras = _Ras.around(allw, unit, 20 * unit)
        inside = enclosed_empty(scan["x"], scan["y"], scan[hag], walls, eras, s)
        if inside.any():
            rings = [r for g in eras.polygons(inside.astype(np.int32)).values() for r in _rings(g)]
            if union is not None:
                rings = [r for r in rings if _poly(r).Intersects(union)]
            if rings:
                big = max(rings, key=lambda r: abs(_signed_area(r)))
                rr, share = regularise_ring(big, dirs, walls, 1.5 * unit, 2.5 * unit, join=unit)
                if debug is not None:
                    debug.update(encl_ring=rr, share=share)
                if rr is not None and share >= 0.3:
                    walls_ring = _open_ring(rr)
    # overhang: seen walls against the eaves of the wings parallel to them
    ohs = []
    for wg in wings:
        _, n = _dir(wg["theta"])
        for e in wg["e"]:
            for wl in walls:
                if _angdiff(wl["a"], wg["theta"]) < 2:
                    off = abs(float(wl["p"] @ n) - (wg["r"] + e))
                    if off < L(st.max_overhang_m):
                        ohs.append(off)
    over = float(np.median(ohs)) if ohs else L(st.overhang_m)
    # 4. the roof: explained within the wings' boxes and the walls' outline (plus the overhang)
    parts = []
    if union is not None:
        parts.append(union.Buffer(2 * unit))
    if walls_ring is not None:
        parts.append(_poly(_offset_ring(walls_ring, over)))
    seed_local = None
    if seed_geom is not None and _rings(seed_geom):
        seed_local = max(_rings(seed_geom), key=lambda r: abs(_signed_area(r))) - org
    if not parts and seed_local is not None:
        parts.append(_poly(seed_local))
    if not parts:
        return None
    region0 = parts[0]
    for g in parts[1:]:
        region0 = region0.Union(g)
    region0 = region0.Buffer(0)
    fras = _Ras.around(np.vstack(_rings(region0)), unit, 2 * unit)
    region = _region_mask(region0, fras)
    meas = fras.top(pts[:, 0], pts[:, 1], pts[:, 2])
    wings, planes = explain(wings, meas, region, fras, dirs, s)
    roof_ring = None  # the trimmed wings' boxes together: the roof's outline
    roof_u = None
    for wg in wings:
        g = _poly(_wing_rect(wg))
        roof_u = g if roof_u is None else roof_u.Union(g)
    if roof_u is not None:
        rs = _rings(roof_u.Buffer(0))
        if rs:
            roof_ring = max(rs, key=lambda r: abs(_signed_area(r)))
    # 5. the outline: the walls' outline and the roof less its overhang, together
    shapes = []
    if roof_ring is not None:
        shapes.append(_poly(_open_ring(push_to_walls(_offset_ring(roof_ring, -over), walls, L(st.wall_push_m)))))
    if walls_ring is not None:  # kept when there is roof over it (not an empty yard ringed by walls)
        wp = _poly(walls_ring)
        under = _region_mask(wp, fras)
        if under.any() and np.isfinite(meas[under]).mean() >= 0.7:
            shapes.append(wp)
        else:
            walls_ring = None
    if not shapes:  # neither walls seen nor a roof shape: the building keeps its roof outline
        return None
    both = shapes[0]
    for g in shapes[1:]:
        both = both.Union(g)
    both = both.Buffer(0)
    big = max(_rings(both), key=lambda r: abs(_signed_area(r)))
    outline, _ = regularise_ring(big, dirs, walls, 0.5 * unit, 2.5 * unit, join=unit)
    if outline is None:
        return None
    ring = _open_ring(outline)
    if _signed_area(ring) < 0:
        ring = ring[::-1]
    area = abs(_signed_area(ring))
    outline_from = "walls" if walls_ring is not None and abs(_signed_area(walls_ring)) >= 0.6 * area else "roof"
    region_geom = _poly(_offset_ring(ring, over)).Buffer(0)
    hras = _Ras.around(np.vstack(_rings(region_geom)), unit / 2, 2 * unit)
    faces = _faces(wings, planes, _region_mask(region_geom, hras), hras, unit, dirs)
    if debug is not None:
        debug.update(
            wings=wings,
            planes=planes,
            faces=faces,
            region=region,
            fras=fras,
            meas=meas,
            roof_ring=roof_ring,
            walls_ring=walls_ring,
        )
    if not faces:
        notes.append("The roof's faces couldn't be worked out; walls and outline only.")
    # 5. walls along the outline
    out_walls = []
    band = None
    if scan is not None:
        lo, hi = s["band"]
        mb = (scan[hag] > lo * 0.6) & (scan[hag] < hi * 1.1)
        band = np.c_[scan["x"][mb], scan["y"][mb]]
    for k in range(len(ring)):
        p, q = ring[k], ring[(k + 1) % len(ring)]
        ln = float(np.linalg.norm(q - p))
        if ln < 0.5 * unit:
            continue
        d = (q - p) / ln
        nout = np.array([d[1], -d[0]])
        ts = np.linspace(0, ln, max(3, int(ln / unit) + 1))
        inner = p + np.outer(ts, d) - nout * 0.2 * unit
        rz = _roof_at(faces, inner, fras)
        gz = ground((p + np.outer(ts, d) + nout * unit) + org)
        gz = gz[np.isfinite(gz)]
        seen = 0.0
        if band is not None and len(band):
            rel = band - p
            al, ac = rel @ d, rel @ nout
            on = (al > 0) & (al < ln) & (np.abs(ac) < 0.6 * unit)
            seen = min(1.0, len(np.unique(np.floor(al[on] / unit))) / max(ln / unit, 1))
        rzf = rz[np.isfinite(rz)]
        out_walls.append(
            {
                "p": (float(p[0] + org[0]), float(p[1] + org[1])),
                "q": (float(q[0] + org[0]), float(q[1] + org[1])),
                "base_z": float(gz.min()) if len(gz) else None,
                "top_z": float(rzf.min()) if len(rzf) else None,
                "peak_z": float(rzf.max()) if len(rzf) else None,
                "thickness": float(L(st.thickness_m)),
                "measured": 0,
                "seen": round(float(seen), 3),
                "confidence": round(0.4 + 0.6 * float(seen), 3),
            }
        )
    roofs = []
    for f in faces:
        for r in f["rings"]:
            z = f["z"](r[:, 0], r[:, 1])
            roofs.append(
                {
                    "ring": [(float(x + org[0]), float(y + org[1]), float(zz)) for (x, y), zz in zip(r, z)],
                    "kind": f["kind"],
                    "slope": round(f["slope"], 1),
                    "aspect": round(f["aspect"], 1),
                    "confidence": f["confidence"],
                }
            )
    tops_ = [w_["top_z"] for w_ in out_walls if w_["top_z"] is not None]
    zs = [v[2] for r in roofs for v in r["ring"]]
    seen_all = (
        np.average(
            [w_["seen"] for w_ in out_walls],
            weights=[np.hypot(w_["q"][0] - w_["p"][0], w_["q"][1] - w_["p"][1]) for w_ in out_walls],
        )
        if out_walls
        else 0.0
    )
    fit_share = faces[0]["explained"] if faces else 0.0
    conf = round(float(0.5 * fit_share + 0.3 * seen_all + (0.2 if outline_from == "walls" else 0.1)), 3)
    return Shell(
        building_id=building_id,
        outline=[(float(x + org[0]), float(y + org[1])) for x, y in np.vstack([ring, ring[:1]])],
        outline_from=outline_from,
        overhang=round(float(over), 3),
        walls=out_walls,
        roofs=roofs,
        roof_outline=[(float(x + org[0]), float(y + org[1])) for x, y in _rings(region_geom)[0]],
        eave_z=round(float(np.median(tops_)), 2) if tops_ else None,
        roof_z=round(float(max(zs)), 2) if zs else None,
        confidence=conf,
        notes=notes,
    )


def _wing_rect(wg):
    u, n = _dir(wg["theta"])
    return np.array(
        [
            u * t + n * (wg["r"] + e)
            for t, e in (
                (wg["t"][0], wg["e"][0]),
                (wg["t"][1], wg["e"][0]),
                (wg["t"][1], wg["e"][1]),
                (wg["t"][0], wg["e"][1]),
            )
        ]
    )


def _region_mask(geom, ras):
    """Cells whose centres are inside the geometry (GDAL rasterises it)."""
    from osgeo import gdal, ogr

    from .grids import gdal_errors

    with gdal_errors():
        ds = gdal.GetDriverByName("MEM").Create("", ras.w, ras.h, 1, gdal.GDT_Byte)
        ds.SetGeoTransform((ras.x0, ras.cell, 0, ras.y0 + ras.h * ras.cell, 0, -ras.cell))
        vds = ogr.GetDriverByName("Memory").CreateDataSource("r")
        lyr = vds.CreateLayer("r")
        f = ogr.Feature(lyr.GetLayerDefn())
        f.SetGeometry(geom)
        lyr.CreateFeature(f)
        gdal.RasterizeLayer(ds, [1], lyr, burn_values=[1])
        out = ds.GetRasterBand(1).ReadAsArray()[::-1].astype(bool)
    del ds, vds
    return out


def _faces(wings, planes, region, ras, unit, dirs):
    """Roof faces: on each cell of the region, the highest of the faces that cover it; gaps take the
    nearest face. Each face: rings (local), z(x, y), kind, slope, aspect."""
    comps = []
    for wg in wings:
        u, n = _dir(wg["theta"])
        for side, k in ((1, wg["k1"]), (-1, wg["k2"])):

            def z(X, Y, wg=wg, n=n, side=side, k=k):
                return wg["h"] - k * side * ((X * n[0] + Y * n[1]) - wg["r"])

            def cover(X, Y, wg=wg, u=u, n=n, side=side):
                t = X * u[0] + Y * u[1]
                d = (X * n[0] + Y * n[1] - wg["r"]) * side
                return (t >= wg["t"][0] - 2 * unit) & (t <= wg["t"][1] + 2 * unit) & (d >= 0) & (d <= 30 * unit)

            asp = np.degrees(np.arctan2(side * n[0], side * n[1])) % 360
            comps.append(
                {
                    "z": z,
                    "cover": cover,
                    "kind": "pitched",
                    "slope": float(np.degrees(np.arctan(k))),
                    "aspect": float(asp),
                }
            )
    for p in planes:

        def zp(X, Y, p=p):
            return p["a"] + p["b"] * X + p["c"] * Y

        slope = float(np.degrees(np.arctan(np.hypot(p["b"], p["c"]))))
        comps.append(
            {
                "z": zp,
                "cover": p["mask_fn"],
                "kind": "flat" if slope < 5 else "pitched",
                "slope": slope,
                "aspect": float(np.degrees(np.arctan2(-p["b"], -p["c"])) % 360),
            }
        )
    if not comps:
        return []
    best = np.full(region.shape, -np.inf)
    lab = np.zeros(region.shape, np.int32)
    for i, c in enumerate(comps):
        z = c["z"](ras.X, ras.Y)
        ok = region & c["cover"](ras.X, ras.Y) & (z > best)
        best = np.where(ok, z, best)
        lab = np.where(ok, i + 1, lab)
    covered = (lab > 0).sum() / max(region.sum(), 1)
    lab = _nearest_fill(lab, region)
    polys = ras.polygons(lab)
    out = []
    for i, c in enumerate(comps):
        g = polys.get(i + 1)
        if g is None:
            continue
        rings = []
        for r in _rings(g):
            if abs(_signed_area(r)) <= 4 * unit * unit:
                continue
            rr, _ = regularise_ring(r, dirs, [], 0.75 * unit, 0, join=0.5 * unit, min_edge=unit, square=False)
            if rr is not None and abs(_signed_area(_open_ring(rr))) > 4 * unit * unit:
                rings.append(_open_ring(rr))
        if rings:
            out.append(dict(c, rings=rings, confidence=round(float(covered), 3), explained=float(covered)))
    return out


def _roof_at(faces, xy, ras):
    """Roof height at points (the face whose cell they fall in)."""
    out = np.full(len(xy), np.nan)
    if not faces:
        return out
    from osgeo import ogr

    for f in faces:
        geoms = [_poly(r).Buffer(0.05 * ras.cell) for r in f["rings"]]
        z = f["z"](xy[:, 0], xy[:, 1])
        for k, (x, y) in enumerate(xy):
            pt = ogr.Geometry(ogr.wkbPoint)
            pt.AddPoint_2D(float(x), float(y))
            if any(g.Contains(pt) for g in geoms):
                out[k] = z[k] if np.isnan(out[k]) else max(out[k], z[k])
    return out


def apply(bld, shells: list, units: CrsUnits) -> list:
    """Put found shells into the buildings: outline, heights, confidence; the ID raster takes the roof's
    outline. Two seeds that found the same building keep the surer one. Returns notes."""
    from osgeo import gdal, ogr

    from .grids import gdal_errors

    notes = []
    kept = []
    for sh in sorted([s_ for s_ in shells if s_ is not None], key=lambda v: -v.confidence):
        g = _poly(np.array(sh.outline))
        if any(g.Intersection(k[1]).GetArea() > 0.5 * min(g.GetArea(), k[1].GetArea()) for k in kept):
            notes.append(f"Building {sh.building_id} is the same building as another one found; left out.")
            continue
        kept.append((sh, g))
    by_id = {sh.building_id: (sh, g) for sh, g in kept}
    dropped = {s_.building_id for s_ in shells if s_ is not None} - set(by_id)
    bld.records = [r for r in bld.records if r["building_id"] not in dropped]
    for rec in bld.records:
        if rec["building_id"] not in by_id:
            rec.setdefault("footprint_from", "roof")
            continue
        sh, g = by_id[rec["building_id"]]
        rec.update(
            geometry=bytes(g.ExportToWkb()),
            footprint_from=sh.outline_from,
            roof_z=sh.roof_z,
            eave_z=sh.eave_z,
            area=round(g.GetArea(), 2),
            overhang=sh.overhang,
            confidence=sh.confidence,
        )
    bld.shells = [sh for sh, _ in kept]
    # the ID raster: each found building's roof outline (eaves included)
    spec = bld.ids.spec
    ids = bld.ids.values.copy()
    for d in dropped:
        ids[ids == d] = 0
    with gdal_errors():
        ds = gdal.GetDriverByName("MEM").Create("", spec.width, spec.height, 1, gdal.GDT_Int32)
        ds.SetGeoTransform(spec.geotransform)
        ds.GetRasterBand(1).WriteArray(np.zeros(spec.shape, np.int32))
        vds = ogr.GetDriverByName("Memory").CreateDataSource("b")
        lyr = vds.CreateLayer("b")
        lyr.CreateField(ogr.FieldDefn("id", ogr.OFTInteger))
        for sh in bld.shells:
            ids[ids == sh.building_id] = 0
            f = ogr.Feature(lyr.GetLayerDefn())
            f.SetField("id", int(sh.building_id))
            f.SetGeometry(_poly(np.array(sh.roof_outline)))
            lyr.CreateFeature(f)
        gdal.RasterizeLayer(ds, [1], lyr, options=["ATTRIBUTE=id"])
        burnt = ds.GetRasterBand(1).ReadAsArray()
    del ds, vds
    bld.ids.values[:] = np.where(burnt > 0, burnt, ids)
    return notes


# ------------------------------------------------------------------------------------------- basic rules
def _face_planes(roofs):
    """Each roof face as (ring xy, plane a, b, c with z = a·x + b·y + c)."""
    out = []
    for r in roofs:
        pts = np.asarray([v[:3] for v in r["ring"]], float)
        if len(pts) < 3:
            continue
        A = np.c_[pts[:, 0], pts[:, 1], np.ones(len(pts))]
        coef, *_ = np.linalg.lstsq(A, pts[:, 2], rcond=None)
        out.append((pts[:, :2], coef))
    return out


def _inside_ring(ring, x, y) -> bool:
    inside = False
    n = len(ring)
    for i in range(n):
        (x1, y1), (x2, y2) = ring[i], ring[(i + 1) % n]
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def _wall_top_at(w, t):
    top = w.get("top") or []
    if len(top) >= 2:
        ts, zs = np.array([p[0] for p in top]), np.array([p[1] for p in top])
        return float(np.interp(t, ts, zs)) if ts[0] <= t <= ts[-1] else None
    return w.get("top_z")


def rules_broken(shell: Shell, tol: float, inward: float, samples: int = 9) -> list:
    """Fen's two basic rules for a building (261216), in plain words, one line per wall that breaks one:
    1. no wall goes above the building's highest roof;
    2. each wall's top meets the underside of the roof above it (the roof's height just inside the wall).
    tol and inward in the CRS's units. A building without roof faces is checked against its roof_z for rule 1
    only."""
    faces = _face_planes(shell.roofs)
    zs = [v[2] for r in shell.roofs for v in r["ring"]]
    highest = max(zs) if zs else shell.roof_z
    out = []
    for k, w in enumerate(shell.walls, start=1):
        p, q = np.asarray(w["p"], float), np.asarray(w["q"], float)
        L = float(np.linalg.norm(q - p))
        if L <= 0:
            continue
        d = (q - p) / L
        n = np.array([-d[1], d[0]])  # the building is on the left of p -> q
        tops = [_wall_top_at(w, t) for t in np.linspace(0, L, samples)]
        top_max = max((z for z in tops if z is not None), default=None)
        if highest is not None and top_max is not None and top_max > highest + tol:
            out.append(f"wall {k} goes {top_max - highest:.1f} above the highest roof")
        if not faces:
            continue
        gaps = []
        for t, z in zip(np.linspace(0, L, samples)[1:-1], tops[1:-1], strict=True):
            if z is None:
                continue
            x, y = p + d * t + n * inward
            under = [c[0] * x + c[1] * y + c[2] for ring, c in faces if _inside_ring(ring, x, y)]
            if under:
                gaps.append(z - min(under))
        if gaps and max(abs(g) for g in gaps) > tol:
            g = max(gaps, key=abs)
            where = "above" if g > 0 else "below"
            out.append(f"wall {k}'s top is {abs(g):.1f} {where} the roof over it")
    return out


def fit_walls_to_roof(shell: Shell, inward: float, step: float, tol: float) -> int:
    """Every wall's top made to meet the underside of the roof over it, and no higher than the highest roof (Fen's
    two rules, 261216). Where a roof face covers the spot just inside the wall, the top is that face's height
    there; elsewhere the wall keeps its top, capped at the highest roof. Returns how many walls changed."""
    faces = _face_planes(shell.roofs)
    zs = [v[2] for r in shell.roofs for v in r["ring"]]
    highest = max(zs) if zs else shell.roof_z
    changed = 0
    for w in shell.walls:
        p, q = np.asarray(w["p"], float), np.asarray(w["q"], float)
        L = float(np.linalg.norm(q - p))
        if L <= 0:
            continue
        d = (q - p) / L
        n = np.array([-d[1], d[0]])
        ts = np.unique(np.r_[np.arange(0.0, L, step), L])
        prof = []
        for t in ts:
            z = _wall_top_at(w, t)
            x, y = p + d * min(max(t, step / 4), L - step / 4) + n * inward
            under = [c[0] * x + c[1] * y + c[2] for ring, c in faces if _inside_ring(ring, x, y)]
            if under:
                z = min(under)
            if z is not None and highest is not None:
                z = min(z, highest)
            prof.append([float(t), None if z is None else float(z)])
        if any(z is None for _t, z in prof):
            continue  # a wall without a known top keeps what it had
        # a step between roof levels over the wall: the top jumps straight up or down there (not a slope across it)
        stepped = [prof[0]]
        for (t0, z0), (t1, z1) in zip(prof[:-1], prof[1:], strict=True):
            if abs(z1 - z0) > tol:
                tm = (t0 + t1) / 2
                stepped += [[tm, z0, True], [tm, z1, True]]
            stepped.append([t1, z1])
        # simplified: a point is kept only where the top bends or jumps
        keep = [stepped[0][:2]]
        for i in range(1, len(stepped) - 1):
            if len(stepped[i]) == 3 or len(stepped[i + 1]) == 3 and stepped[i + 1][0] == stepped[i][0]:
                keep.append(stepped[i][:2])
                continue
            (t0, z0), (t1, z1), (t2, z2) = keep[-1], stepped[i][:2], stepped[i + 1][:2]
            if t2 - t0 <= 1e-9 or abs(z0 + (z2 - z0) * (t1 - t0) / (t2 - t0) - z1) > tol / 4:
                keep.append(stepped[i][:2])
        keep.append(stepped[-1][:2])
        old = w.get("top") or []
        if [[round(a, 3), round(b, 3)] for a, b in old] != [[round(a, 3), round(b, 3)] for a, b in keep]:
            w["top"] = keep
            w["top_z"] = float(min(z for _t, z in keep))
            w["peak_z"] = float(max(z for _t, z in keep))
            changed += 1
    return changed
