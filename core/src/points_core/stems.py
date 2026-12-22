"""Trunks and DBH from the ground-based scan (DESIGN §5).

The points in a band (4.5 ft ± 1 ft for DBH; 2 ft ± 1 ft for a trunk's base) are gathered into
clusters on a fine grid. A cluster is a trunk when:
* a circle fits most of its points (a robust fit: points far off the circle, such as a low branch
  or root flare, are set aside and the circle fitted again; at least 60% must lie on it);
* it is hollow: a trunk is solid, so the laser sees only its surface and almost no points fall
  inside the circle (a shrub clump is full of points);
* the points run up through the band (a trunk is vertical; a shrub's twigs are not);
* its size is a trunk's.
The circle's centre is the trunk's position and its diameter the DBH (or the base's diameter).

Our own small fit (numpy) rather than 3DFin/dendromatics: those don't install from a QGIS plugin
zip (working principle 1's exception). The method is the standard one they use too.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np

from . import rasterops as ro
from .units import US_SURVEY_FOOT_M, CrsUnits

FT = US_SURVEY_FOOT_M


@dataclass(frozen=True)
class StemSettings:
    """Lengths in metres here; used in the CRS's units."""

    dbh_height_m: float = 4.5 * FT  # US convention
    band_m: float = 1.0 * FT  # points within this of breast height
    cell_m: float = 0.1  # clustering grid
    min_points_cell: int = 3
    min_points: int = 15
    min_dbh_m: float = 2 * 0.0254  # 2 inches
    max_dbh_m: float = 6 * FT
    min_coverage: float = 0.25  # share of the circle's 36 ten-degree sectors with points (90°)
    min_inliers: float = 0.6  # share of a cluster's points that must lie on the circle
    max_inside: float = 0.1  # share allowed well inside the circle (a trunk is solid)

    def as_dict(self) -> dict:
        """For the run's record."""
        return asdict(self)


def fit_circle(x: np.ndarray, y: np.ndarray, iterations: int = 15):
    """Best-fitting circle (centre x, centre y, radius, RMS distance from it): an algebraic start
    refined by Gauss–Newton on the true distances. None when the points can't define one."""
    if len(x) < 3:
        return None
    mx, my = x.mean(), y.mean()
    u, v = x - mx, y - my
    a = np.column_stack([u, v, np.ones_like(u)])
    try:
        sol, *_ = np.linalg.lstsq(a, -(u * u + v * v), rcond=None)
    except np.linalg.LinAlgError:
        return None
    cx, cy = -sol[0] / 2, -sol[1] / 2
    r2 = cx * cx + cy * cy - sol[2]
    if not np.isfinite(r2) or r2 <= 0:
        return None
    r = np.sqrt(r2)
    for _ in range(iterations):
        d = np.hypot(u - cx, v - cy)
        d = np.where(d < 1e-9, 1e-9, d)
        jac = np.column_stack([-(u - cx) / d, -(v - cy) / d, -np.ones_like(d)])
        try:
            step, *_ = np.linalg.lstsq(jac, -(d - r), rcond=None)
        except np.linalg.LinAlgError:
            break
        cx, cy, r = cx + step[0], cy + step[1], r + step[2]
        if np.abs(step).max() < 1e-6:
            break
    if not np.isfinite(r) or r <= 0:
        return None
    rms = float(np.sqrt(np.mean((np.hypot(u - cx, v - cy) - r) ** 2)))
    return float(cx + mx), float(cy + my), float(r), rms


def robust_circle(x: np.ndarray, y: np.ndarray, units: CrsUnits, rounds: int = 3):
    """(cx, cy, r, rms of the points on it, mask of points on it): fit, set aside points far off the
    circle (more than 3 cm or a fifth of the radius), fit again. None when no circle fits."""
    fit = fit_circle(x, y)
    if fit is None:
        return None
    cx, cy, r, _rms = fit
    for _ in range(rounds):
        on = np.abs(np.hypot(x - cx, y - cy) - r) < max(units.to_crs(0.03), 0.2 * r)
        if on.sum() < 5:
            return None
        fit = fit_circle(x[on], y[on])
        if fit is None:
            return None
        cx, cy, r, _rms = fit
    d = np.abs(np.hypot(x - cx, y - cy) - r)
    on = d < max(units.to_crs(0.03), 0.2 * r)
    if on.sum() < 5:
        return None
    return cx, cy, r, float(np.sqrt(np.mean(d[on] ** 2))), on


def coverage(x, y, cx, cy) -> float:
    """Share of the 36 ten-degree sectors around the centre that have points."""
    ang = np.degrees(np.arctan2(y - cy, x - cx)) % 360.0
    return len(np.unique((ang // 10).astype(int))) / 36.0


def find_stems(x, y, hag, units: CrsUnits, settings: StemSettings | None = None) -> tuple:
    """(stems, counts): stems is a list of {x, y, dbh, dbh_fit, points}; counts says how many
    clusters were looked at and why the rest were not trunks."""
    st = settings or StemSettings()
    x, y, hag = (np.asarray(a, dtype=np.float64) for a in (x, y, hag))
    counts = {
        "clusters": 0,
        "trunks": 0,
        "too_few_points": 0,
        "wrong_size": 0,
        "not_vertical": 0,
        "poor_fit": 0,
        "filled": 0,
    }
    if x.size < st.min_points:
        return [], counts
    cell = units.to_crs(st.cell_m)
    band = units.z_to_crs(st.band_m)
    h0 = units.z_to_crs(st.dbh_height_m)
    x0, y0 = x.min(), y.min()
    col = ((x - x0) / cell).astype(np.int64)
    row = ((y - y0) / cell).astype(np.int64)
    w, h = int(col.max()) + 1, int(row.max()) + 1
    cnt = np.bincount(row * w + col, minlength=w * h).reshape(h, w)
    lab, n = ro.label(cnt >= st.min_points_cell)
    counts["clusters"] = n
    pl = lab[row, col]
    keep = pl > 0
    order = np.argsort(pl[keep], kind="stable")
    idx = np.nonzero(keep)[0][order]
    sorted_lab = pl[idx]
    starts = np.searchsorted(sorted_lab, np.arange(1, n + 1), "left")
    ends = np.searchsorted(sorted_lab, np.arange(1, n + 1), "right")
    rmin, rmax = units.to_crs(st.min_dbh_m) / 2, units.to_crs(st.max_dbh_m) / 2
    stems = []
    for i in range(n):
        pts = idx[starts[i] : ends[i]]
        if pts.size < st.min_points:
            counts["too_few_points"] += 1
            continue
        px, py, ph = x[pts], y[pts], hag[pts]
        if max(np.ptp(px), np.ptp(py)) > 2.2 * rmax:
            counts["wrong_size"] += 1
            continue
        slices = np.unique(np.clip(((ph - (h0 - band)) / (2 * band) * 4).astype(int), 0, 3))
        if np.ptp(ph) < 1.2 * band or slices.size < 3:
            counts["not_vertical"] += 1
            continue
        fit = robust_circle(px, py, units)
        if fit is None:
            counts["poor_fit"] += 1
            continue
        cx, cy, r, rms, on = fit
        if not (rmin <= r <= rmax):
            counts["wrong_size"] += 1
            continue
        inside = float(np.mean(np.hypot(px - cx, py - cy) < 0.7 * r))
        if inside > st.max_inside:
            counts["filled"] += 1
            continue
        cov = coverage(px[on], py[on], cx, cy)
        tol = max(units.to_crs(0.02), 0.15 * r)
        if rms > tol or cov < st.min_coverage or on.mean() < st.min_inliers:
            counts["poor_fit"] += 1
            continue
        quality = (1.0 - rms / tol) * 0.4 + min(1.0, cov / 0.5) * 0.3 + float(on.mean()) * 0.3
        stems.append(
            {
                "x": cx,
                "y": cy,
                "dbh": 2 * r,
                "dbh_fit": round(float(np.clip(quality, 0, 1)), 2),
                "points": int(on.sum()),
            }
        )
        counts["trunks"] += 1
    return _merge_close(stems, units), counts


def _merge_close(stems: list, units: CrsUnits) -> list:
    """One trunk seen as two clusters (a gap in the points) is kept once: the better fit wins when
    two centres are closer than the larger radius."""
    stems = sorted(stems, key=lambda s: -s["dbh_fit"])
    kept: list = []
    for s in stems:
        if all(np.hypot(s["x"] - k["x"], s["y"] - k["y"]) > max(s["dbh"], k["dbh"]) / 2 for k in kept):
            kept.append(s)
    return kept
