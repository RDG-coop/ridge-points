"""Lift 2: buildings, from the airborne scan (DESIGN §1).

Roofs are what is high, solid and flat:
* high: at least `min_height` above the blended ground (default 8 ft);
* solid: the laser can't pass through a roof, so roof cells average close to one return per pulse,
  while branches give two or three. This is the main test when the scan records several returns
  (state lidar does). It works in two levels (Fen's barn, 2026-12-06): *clear* roof (≤ 1.4 returns,
  smooth, in patches of at least 100 sq ft) is grown into neighbouring *probable* roof (≤ 1.9
  returns: roof edges where branches overhang) by up to 10 ft;
* flat: on a lightly smoothed surface (state lidar is too sparse and noisy for a strict test at
  1 ft). For scans with one return per pulse only, flatness is the test, strictly (as before).

Neighbouring roof cells are joined (ridges and small gaps closed), areas smaller than `min_area`
are dropped, and each area becomes a footprint polygon (the roof's outline, eaves included) with
ground_z (the ground just outside it), roof_z (its peak: the 95th percentile of the clear roof's
elevation) and eave_z (its eaves: the 10th percentile), all elevations in the CRS's vertical units.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from . import rasterops as ro
from .grids import Grid, fill_gaps, sieve
from .units import US_SURVEY_FOOT_M, CrsUnits

FT = US_SURVEY_FOOT_M


@dataclass(frozen=True)
class BuildingSettings:
    """Lengths in metres here (defaults are round feet); used in the CRS's units."""

    min_height_m: float = 8 * FT
    min_area_m2: float = 200 * FT * FT
    flatness_m: float = 0.5 * FT  # max RMS from a plane over 3×3 cells (single-return scans)
    max_mean_returns: float = 1.6  # (kept for older runs' settings; see core/edge below)
    core_returns: float = 1.4  # clear roof: at most this many returns per pulse ...
    core_roughness_m: float = 1.5 * FT  # ... and this smooth (smoothed surface) ...
    core_min_area_m2: float = 100 * FT * FT  # ... in patches at least this big
    edge_returns: float = 1.9  # probable roof (edges under overhanging branches)
    edge_grow_m: float = 10 * FT  # how far clear roof grows into probable roof

    def as_dict(self) -> dict:
        """For the run's record."""
        return asdict(self)


@dataclass
class Buildings:
    """The result: an ID raster (0 = none) and one record per building."""

    ids: Grid
    records: list
    notes: list
    shells: list = field(default_factory=list)  # shells.Shell, one per building whose walls and roof were found


def find_buildings(
    chm: Grid, returns: Grid | None, ground: Grid, units: CrsUnits, settings: BuildingSettings | None = None
) -> Buildings:
    """Find buildings on the canopy height model (height above ground of the highest point per cell)."""
    st = settings or BuildingSettings()
    spec = chm.spec
    notes = []
    h_min = units.z_to_crs(st.min_height_m)
    flat = units.z_to_crs(st.flatness_m)
    area_cells = units.to_crs(units.to_crs(st.min_area_m2)) / spec.cell_area
    surf = fill_gaps(chm, 2 * spec.cell).values
    high = np.nan_to_num(surf, nan=0.0) >= h_min
    multi = False
    if returns is not None and np.isfinite(returns.values[high]).any():
        r = returns.values
        multi = np.nanmedian(r[high]) > 1.05 or np.nanmax(r[high]) > 1.5
    if multi:
        # Solid first: one return per pulse, in two levels (clear roof grown into probable roof).
        rs = np.nan_to_num(ro.smooth3(fill_gaps(returns, 2 * spec.cell).values), nan=99.0)
        rough = np.nan_to_num(ro.plane_rms(ro.smooth3(surf)), nan=np.inf)
        core = high & (rs <= st.core_returns) & (rough <= units.z_to_crs(st.core_roughness_m))
        clear = high & (rs <= st.core_returns)  # roof seen with nothing over it: heights come from here
        core = sieve(core, spec, max(2, int(units.to_crs(units.to_crs(st.core_min_area_m2)) / spec.cell_area)))
        allowed = high & (rs <= st.edge_returns)
        roof = core.copy()
        for _ in range(max(1, int(round(units.to_crs(st.edge_grow_m) / spec.cell)))):
            roof = roof | (ro.dilate(roof, 1) & allowed)
        roof = ro.erode(ro.dilate(roof, 2), 2) & high
        roof = ~sieve(~roof, spec, max(2, int(area_cells / 3)))  # close holes (skylights, gaps in the data)
    else:
        if returns is not None:
            notes.append("The scan has one return per pulse, so roofs were told from trees by flatness alone.")
        rms = ro.plane_rms(surf)
        roof = high & (np.nan_to_num(rms, nan=np.inf) <= flat)
        clear = roof
        # Join a roof's faces across ridges and small gaps.
        roof = ro.erode(ro.dilate(roof, 1), 1) & high
    roof = sieve(roof, spec, max(2, int(area_cells / 4)))
    lab, n = ro.label(roof)
    if n == 0:
        return Buildings(Grid(spec, np.zeros(spec.shape)), [], notes)
    cells = ro.per_label(lab, n, np.ones(spec.shape), "count")
    keep = np.zeros(n + 1, bool)
    keep[1:] = cells[1:] >= area_cells
    small = int((~keep[1:]).sum())
    if small:
        notes.append(f"{small} flat high patches smaller than the minimum building area were left out.")
    new_id = np.zeros(n + 1, np.int64)
    new_id[keep] = np.arange(1, keep.sum() + 1)
    ids = new_id[lab]
    k = int(keep.sum())
    dsm = surf + ground.values
    mask_all = ids > 0
    outside = ro.dilate(mask_all, 3) & ~ro.dilate(mask_all, 1)
    # the ring just outside each footprint, labelled by the nearest footprint
    near = ids.copy()
    for _ in range(3):
        grow = ro.dilate(near > 0, 1) & (near == 0)
        if not grow.any():
            break
        best = np.zeros_like(near)
        for dr, dc in ro.N8:
            sh = ro.shifted(near, dr, dc, 0)
            best = np.where((best == 0) & (sh > 0), sh, best)
        near = np.where(grow, best, near)
    ring_out = np.where(outside, near, 0)
    # Heights from the clear roof only (branches overhanging a roof edge aren't the roof); a building
    # with too little clear roof uses all of it.
    seen = mask_all & ro.dilate(clear, 1)
    n_seen = ro.per_label(np.where(seen, ids, 0), k, np.ones(spec.shape), "count")
    use = np.where(n_seen[ids] >= 20, seen, mask_all)
    ground_z = ro.per_label(ring_out, k, ground.values, "median")
    ground_in = ro.per_label(ids, k, ground.values, "median")
    # Elevations of the clear roof itself (so a sloping site doesn't matter): the peak as their 95th
    # percentile (a stray branch or a vent isn't the ridge), the eaves as their 10th (the lowest part).
    roof_z = ro.per_label(np.where(use, ids, 0), k, dsm, "p95")
    eave_z = ro.per_label(np.where(use, ids, 0), k, dsm, "p10")
    area = ro.per_label(ids, k, np.ones(spec.shape), "count") * spec.cell_area
    shapes = ro.polygons(ids, spec, simplify=spec.cell)
    records = []
    for i in range(1, k + 1):
        gz = ground_z[i] if np.isfinite(ground_z[i]) else ground_in[i]
        gz = float(gz) if np.isfinite(gz) else None
        records.append(
            {
                "building_id": i,
                "footprint_from": "roof",
                "geometry": shapes.get(i),
                "ground_z": _r(gz),
                "roof_z": _r(roof_z[i]),
                "eave_z": _r(eave_z[i]),
                "area": _r(area[i]),
            }
        )
    return Buildings(Grid(spec, ids.astype(float)), records, notes)


GROWN_M = 2 * FT  # walls and gutters stand a little outside a roof's outline
OVER_ROOF_M = 2 * FT  # points this far above a roof are branches over it


def grown(ids: Grid, units) -> Grid:
    """The building raster with each building a little wider, for labelling points (the nearest building wins)."""
    from scipy import ndimage as ndi

    v = np.nan_to_num(ids.values)
    if not (v > 0).any():
        return Grid(ids.spec, v)
    d, (r, c) = ndi.distance_transform_edt(v == 0, return_indices=True)
    return Grid(ids.spec, np.where(d * ids.spec.cell <= units.to_crs(GROWN_M), v[r, c], 0))


def roof_tops(shells: list, ids: Grid, ground: Grid, units) -> Grid:
    """Per cell of the (grown) building raster, how high above the ground a point can be and still be building:
    the roof over it and OVER_ROOF_M more; 0 where no roof was found. (Fen's round 3: overhanging trees
    marked building.)"""
    from scipy import ndimage as ndi

    spec = ids.spec
    top = np.full(spec.shape, np.nan)
    for sh in shells:
        for face in sh.roofs:
            ring = np.asarray([v[:3] for v in face["ring"]], float)
            if len(ring) < 3:
                continue
            at = ring[:, :2].mean(0)
            coef, *_ = np.linalg.lstsq(np.c_[ring[:, :2] - at, np.ones(len(ring))], ring[:, 2], rcond=None)
            wkt = "POLYGON ((" + ", ".join(f"{x} {y}" for x, y, _z in [*ring, ring[0]]) + "))"
            r, c = np.nonzero(ro.inside(wkt, spec))
            x, y = spec.xmin + (c + 0.5) * spec.cell - at[0], spec.ymax - (r + 0.5) * spec.cell - at[1]
            z = np.clip(coef[0] * x + coef[1] * y + coef[2], ring[:, 2].min(), ring[:, 2].max())
            top[r, c] = np.fmax(top[r, c], z)
    if not np.isfinite(top).any():
        return Grid(spec, np.zeros(spec.shape))
    n = 2 * max(1, int(np.ceil(units.to_crs(GROWN_M) / spec.cell))) + 1  # (a steep roof's cell, and the grown rim)
    high = ndi.maximum_filter(np.nan_to_num(top, nan=-np.inf), size=n)
    v = high + units.z_to_crs(OVER_ROOF_M) - ground.values
    return Grid(spec, np.where((ids.values > 0) & np.isfinite(v), v, 0.0))


def _r(v, nd: int = 2):
    return None if v is None or not np.isfinite(v) else round(float(v), nd)


WALL_CELL_M = 0.15  # a wall is thin: its cells are half a foot
WALL_BIN_M = 0.3  # a wall's column is looked at in one-foot slices
WALL_TOP_M = 2.4  # ... from the ground up to 8 ft (a wall reaches the eave; a shrub against it does not)
WALL_GAPS = 1  # slices of a wall's column that may be empty (a window sill, a shadow)


def wall_cells(runner, src_hag: str, ids, units, path) -> tuple:
    """Where walls stand in a ground-based scan: the cells, inside a building's footprint, whose
    column of points runs unbroken from the ground up to 8 ft. Written as a raster (1 = wall);
    returns (its path or None, how many cells).

    Why: in the labelled cloud a footprint's points are building only above half the least building
    height, since below that there may be plants under the eave. That left the foot of every wall
    classed as vegetation (the Woodland barn, 261211). A wall's column is full all the way up; a
    shrub's stops at the shrub. (Telling them apart by the points' own flatness was tried and does
    not work: at the spacing of these scans the noise is as large as the neighbourhood.)"""
    from .grids import Grid, GridSpec

    rows, cols = np.nonzero(np.nan_to_num(ids.values) > 0)
    if len(rows) == 0:
        return None, 0
    b = ids.spec
    x0, x1 = b.xmin + cols.min() * b.cell, b.xmin + (cols.max() + 1) * b.cell
    y1, y0 = b.ymax - rows.min() * b.cell, b.ymax - (rows.max() + 1) * b.cell
    cell = units.to_crs(WALL_CELL_M)
    spec = GridSpec.covering([(x0, y0, x1, y1)], cell, b.wkt)
    step, top = units.z_to_crs(WALL_BIN_M), units.z_to_crs(WALL_TOP_M)
    n_bins = int(round(top / step)) - 1  # the lowest slice is left out: ground and grass fill it everywhere
    filled = np.zeros(spec.shape, dtype=np.int32)
    work = Path(path).parent
    for k in range(n_bins):
        lo, hi = round(step * (k + 1), 4), round(step * (k + 2), 4)
        tif = work / f"wall_slice_{k}.tif"
        runner.grid(src_hag, spec, {"count": str(tif)}, [f"HeightAboveGround[{lo}:{hi}]"], "Z")
        filled += np.nan_to_num(Grid.read(tif).values) > 0
        tif.unlink(missing_ok=True)
    walls = filled >= n_bins - WALL_GAPS
    # only inside a footprint: sample the building raster at each wall cell's centre
    wr, wc = np.nonzero(walls)
    xs, ys = spec.xmin + (wc + 0.5) * cell, spec.ymax - (wr + 0.5) * cell
    r, c = b.index(xs, ys)
    inside = r >= 0
    inside[inside] = np.nan_to_num(ids.values[r[inside], c[inside]]) > 0
    walls[wr[~inside], wc[~inside]] = False
    if not walls.any():
        return None, 0
    Grid(spec, walls.astype(np.float64)).write(path, "Wall cells", dtype="Byte")
    return str(path), int(walls.sum())


def structure_cells(structures, units, path):
    """Upright structures that aren't buildings (scanbuildings: fences, freestanding walls) as a raster of
    half-foot cells (1 = a structure stands here), a band a foot and a half wide along each. Returns its path,
    or None."""
    from .grids import Grid, GridSpec

    if not structures:
        return None
    pts = np.array([pt for p_, q_, _t in structures for pt in (p_, q_)], dtype=float)
    pad = units.to_crs(2 * 0.3048006)
    cell = units.to_crs(WALL_CELL_M)
    spec = GridSpec.covering(
        [(pts[:, 0].min() - pad, pts[:, 1].min() - pad, pts[:, 0].max() + pad, pts[:, 1].max() + pad)], cell
    )
    mask = np.zeros(spec.shape, bool)
    half = units.to_crs(0.75 * 0.3048006)
    rr, cc = np.mgrid[0 : spec.height, 0 : spec.width]
    xs, ys = spec.xmin + (cc + 0.5) * cell, spec.ymax - (rr + 0.5) * cell
    for p_, q_, _top in structures:
        p_, q_ = np.asarray(p_), np.asarray(q_)
        d = q_ - p_
        L = float(np.linalg.norm(d))
        if L <= 0:
            continue
        d = d / L
        t = (xs - p_[0]) * d[0] + (ys - p_[1]) * d[1]
        o = -(xs - p_[0]) * d[1] + (ys - p_[1]) * d[0]
        mask |= (t >= 0) & (t <= L) & (np.abs(o) <= half)
    Grid(spec, mask.astype(np.float64)).write(path, "Structure cells", dtype="Byte")
    return str(path)
