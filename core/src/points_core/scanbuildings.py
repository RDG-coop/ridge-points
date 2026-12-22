"""Buildings found from the ground-based scan's walls, where the airborne scan has no roof (Fen 261213: "a new
house was categorised as trees ... it was newly constructed and the roofs weren't in the airborne lidar").

Buildings are found from roofs in the airborne scan (buildings.py, roofs.py). A building put up after that
scan has no roof there, so its walls, which the ground-based scan sees plainly, came out as trees. Here:

1. **Columns that are full**: the ground-based scan's points 1 to 8 ft above the ground, in half-foot
   columns; a column with points in at least 6 of its seven one-foot slices stands the full height (a wall,
   or a trunk, or a dense shrub; not grass, not a crown). (Telling walls by the points' own flatness doesn't
   work at these scans' spacing: buildings.wall_cells.)
2. **Groups**: full columns near each other, away from the buildings already found from roofs.
3. **Walls**: in each group, straight runs that stand the full height (shells.wall_lines), with a looser
   thinness than the shells use: a house going up shows its framing from both sides, so its walls are bands
   two feet wide (Newbuild's new house).
4. **A building** is a group whose walls meet at a corner and add up to at least 30 ft. Its outline is the
   walls and the space they enclose (inside a building the scan sees no ground), squared to the walls'
   directions; where the walls don't enclose anything (two walls seen), the box the walls span.
5. **Heights**: the eaves are the top of the walls; the roof is the scan's own points above the eaves, when
   it saw enough of the roof (from the ground a roof is often hidden: then `roof_from` says "not seen" and
   the roof height is the walls' top, never a guess).
6. **Upright structures that aren't buildings** (a fence, a freestanding wall): a lone straight run that is
   thin (the strict test) and stands the full height. Their points are never part of a tree.

Everything is in the CRS's units; settings are in metres (round feet) and converted.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

import numpy as np

from . import rasterops as ro
from . import shells as S
from .units import US_SURVEY_FOOT_M

FT = US_SURVEY_FOOT_M
RULES = 8  # bump when the rules change (not only the settings): runs made with older rules are redone


@dataclass(frozen=True)
class ScanBuildingSettings:
    """Lengths in metres (defaults are round feet); used in the CRS's units."""

    column_cell_m: float = 0.5 * FT
    full_slices: int = 6  # of the seven one-foot slices from 1 to 8 ft
    group_gap_m: float = 1.0 * FT  # full columns this close are one group
    min_group_m: float = 14 * FT  # a group smaller than this across isn't a building
    wall_band_m: tuple = (2 * FT, 7 * FT)
    wall_cell_m: float = 0.25 * FT
    line_tol_m: float = 0.3 * FT
    min_wall_m: float = 4 * FT
    wall_gap_m: float = 3 * FT
    wall_thin: float = 0.4  # looser than the shells' 0.6: framing seen from both sides
    wall_cover: float = 0.2
    min_walls_m: float = 30 * FT  # a building's walls add up to at least this ...
    longest_wall_m: float = 14 * FT  # ... and one is at least this long (in woods, runs through shrubs are short:
    # at Woodland the longest was 11.5 ft; every building seen so far had one of 20 ft or more)
    box_seen_share: float = 0.5  # a box outline (walls that enclose nothing) needs this share on seen walls
    wall_full_share: float = 0.4  # a wall's slice counts while points cover this share of its length
    corner_deg: float = 15.0  # two walls this close to square make a corner
    close_m: float = 8 * FT  # gaps between walls up to this are closed (doors, hidden stretches)
    min_area_m2: float = 250 * FT * FT  # (Fen's rounds 2 to 4: the 110 and 206 sq ft ones weren't; a 650 one was)
    join_m: float = 2 * FT  # parallel edges closer than this become one (small jogs the points don't show)
    min_edge_m: float = 4.5 * FT  # shorter outline edges are removed (round 1, Newbuild: 3 ft jogs were notches)
    min_unseen_m: float = 4 * FT  # ... and edges on no seen wall shorter than this
    roof_seen_share: float = 0.3  # the scan saw the roof over at least this share of the footprint
    near_found_m: float = 3 * FT  # groups this near a building found from roofs belong to it
    structure_thin: float = 0.6  # a structure (fence, wall) must be thin: the strict test
    structure_cover: float = 0.35
    min_structure_m: float = 8 * FT

    def as_dict(self) -> dict:
        """For the run's record."""
        return asdict(self)


@dataclass
class Found:
    """What was found: buildings ([dict]: ring, walls, ground_z, eave_z, roof_z, roof_from, seen, confidence,
    notes) and structures ([(p, q, top)]: lone upright runs that aren't buildings)."""

    buildings: list
    structures: list
    notes: list
    groups: int = 0
    not_buildings: list = field(default_factory=list)  # airborne "roofs" the scan saw all round with no wall


def full_columns(x, y, h, units, st: ScanBuildingSettings):
    """The full columns: (mask, x0, y0, cell) on a grid over the points."""
    ft = units.z_to_crs(FT)
    m = (h >= ft) & (h < 8 * ft)
    cell = units.to_crs(st.column_cell_m)
    if not m.any():
        return np.zeros((1, 1), bool), 0.0, 0.0, cell
    x0, y0 = float(x[m].min()), float(y[m].min())
    i = ((x[m] - x0) / cell).astype(np.int64)
    j = ((y[m] - y0) / cell).astype(np.int64)
    k = np.clip((h[m] / ft).astype(np.int64) - 1, 0, 6)
    bits = np.zeros((int(j.max()) + 1, int(i.max()) + 1), np.int64)
    np.bitwise_or.at(bits, (j, i), np.left_shift(1, k))
    n = np.zeros(bits.shape, np.int64)
    for q in range(7):
        n += (bits >> q) & 1
    return n >= st.full_slices, x0, y0, cell


def _s(units, st: ScanBuildingSettings, thin, cover):
    L, H = units.to_crs, units.z_to_crs
    return {
        "band": (H(st.wall_band_m[0]), H(st.wall_band_m[1])),
        "wall_cell": L(st.wall_cell_m),
        "line_tol": L(st.line_tol_m),
        "min_wall": L(st.min_wall_m),
        "wall_gap": L(st.wall_gap_m),
        "thin": thin,
        "cover": cover,
    }


def _ends(w):
    return w["c"] + w["d"] * w["t0"], w["c"] + w["d"] * w["t1"]


def _has_corner(walls, deg) -> bool:
    ang = [np.degrees(np.arctan2(w["d"][1], w["d"][0])) % 180 for w in walls]
    return any(abs(S._angdiff(a, b) - 90) < deg for i, a in enumerate(ang) for b in ang[i + 1 :])


def _outline(walls, dirs, units, st, interior_out=None):
    """The footprint: the walls and the space they enclose, as a ring (closed), and how it was made.
    interior_out: a list that gets a function telling whether a point lies well inside (3 ft in)."""
    from osgeo import ogr

    cell = units.to_crs(0.5 * FT)
    pts = np.vstack([np.vstack(_ends(w)) for w in walls])
    pad = units.to_crs(st.close_m) + 4 * cell
    x0, y0 = pts.min(0) - pad
    x1, y1 = pts.max(0) + pad
    w_, h_ = int((x1 - x0) / cell) + 1, int((y1 - y0) / cell) + 1
    mask = np.zeros((h_, w_), bool)
    for w in walls:  # each wall burnt as a band 1.5 ft wide
        p, q = _ends(w)
        n = int(np.linalg.norm(q - p) / (cell / 2)) + 2
        for t in np.linspace(0, 1, n):
            c_ = p + (q - p) * t
            ci, cj = int((c_[0] - x0) / cell), int((y1 - c_[1]) / cell)
            mask[max(0, cj - 1) : cj + 2, max(0, ci - 1) : ci + 2] = True
    k = max(1, int(units.to_crs(st.close_m) / cell / 2))
    closed = ro.erode(ro.dilate(mask, k), k)
    filled = S._fill_holes(closed)
    how = "walls"
    if filled.sum() < 1.5 * mask.sum():  # the walls enclose nothing (no more than the walls): the box they span
        how = "walls_box"
        th = dirs[0] if dirs else 0.0
        u, nrm = S._dir(th)
        a, b = pts @ u, pts @ nrm
        corners = [
            u * a.min() + nrm * b.min(),
            u * a.max() + nrm * b.min(),
            u * a.max() + nrm * b.max(),
            u * a.min() + nrm * b.max(),
        ]
        ring = np.array(corners + [corners[0]])
        return ring, how
    if interior_out is not None:
        deep = ro.erode(filled, max(1, int(units.to_crs(3 * FT) / cell)))

        def well_inside(pt, deep=deep):
            ci, cj = int((pt[0] - x0) / cell), int((y1 - pt[1]) / cell)
            return 0 <= cj < h_ and 0 <= ci < w_ and bool(deep[cj, ci])

        interior_out.append(well_inside)
    lab, n = ro.label(filled)
    if n == 0:
        return None, how
    big = np.argmax(np.bincount(lab.ravel())[1:]) + 1
    from .grids import GridSpec

    spec = GridSpec(x0, y1 - h_ * cell, cell, w_, h_)  # (its lower-left corner; rows run down from y1)
    shapes = ro.polygons((lab == big).astype(np.int64), spec, simplify=cell)
    g = shapes.get(1)
    if g is None:
        return None, how
    geom = ogr.CreateGeometryFromWkb(g)
    rings = S._rings(geom)
    if not rings:
        return None, how
    r0 = max(rings, key=lambda r: abs(S._signed_area(r)))
    return np.vstack([r0, r0[:1]]), how


def find(P: dict, ground, found_ids, units, st: ScanBuildingSettings | None = None) -> Found:
    """Buildings and upright structures in the ground-based scan's points P (X, Y, Z, HeightAboveGround),
    away from the buildings already found (found_ids: the building raster, or None)."""
    st = st or ScanBuildingSettings()
    from .pipelines import HAG

    x, y, z, h = P["X"], P["Y"], P["Z"], P[HAG]
    notes = []
    not_buildings = _without_walls(x, y, h, found_ids, units, st, notes) if found_ids is not None else []
    full, x0, y0, cell = full_columns(x, y, h, units, st)
    if not full.any():
        return Found([], [], ["The ground-based scan has no columns that stand the full height (no walls)."])
    # away from the buildings already found (their walls are theirs)
    if found_ids is not None:
        rr, cc = np.nonzero(full)
        xs, ys = x0 + (cc + 0.5) * cell, y0 + (rr + 0.5) * cell
        b = found_ids.spec
        r, c = b.index(xs, ys)
        near = np.zeros(len(xs), bool)
        ok = r >= 0
        grown = ro.dilate(np.nan_to_num(found_ids.values) > 0, max(1, int(units.to_crs(st.near_found_m) / b.cell)))
        near[ok] = grown[r[ok], c[ok]]
        full[rr[near], cc[near]] = False
    gap = max(1, int(round(units.to_crs(st.group_gap_m) / cell)))
    lab, n = ro.label(ro.dilate(full, gap))
    lab = np.where(full, lab, 0)
    loose = _s(units, st, st.wall_thin, st.wall_cover)
    strict = _s(units, st, st.structure_thin, st.structure_cover)
    min_group, margin = units.to_crs(st.min_group_m), units.to_crs(3 * FT)
    buildings, structures, looked = [], [], 0
    order = np.argsort(x)
    xs_sorted = x[order]
    for L in range(1, n + 1):
        rr, cc = np.nonzero(lab == L)
        if len(rr) < 20:
            continue
        bx0, bx1 = x0 + cc.min() * cell - margin, x0 + (cc.max() + 1) * cell + margin
        by0, by1 = y0 + rr.min() * cell - margin, y0 + (rr.max() + 1) * cell + margin
        lo, hi = np.searchsorted(xs_sorted, [bx0, bx1])
        idx = order[lo:hi]
        idx = idx[(y[idx] > by0) & (y[idx] < by1)]
        if len(idx) < 100:
            continue
        span = max(bx1 - bx0, by1 - by0) - 2 * margin
        looked += 1
        X, Y, Z, Hh = x[idx], y[idx], z[idx], h[idx]
        walls = S.wall_lines(X, Y, Hh, loose) if span >= min_group else []
        total = sum(w["t1"] - w["t0"] for w in walls)
        longest = max((w["t1"] - w["t0"] for w in walls), default=0.0)
        if (
            walls
            and total >= units.to_crs(st.min_walls_m)
            and longest >= units.to_crs(st.longest_wall_m)
            and _has_corner(walls, st.corner_deg)
        ):
            b = _building(walls, X, Y, Z, Hh, ground, units, st)
            if b is not None:
                buildings.append(b)
                continue
        for w in S.wall_lines(X, Y, Hh, strict):  # a lone wall or fence: never part of a tree
            if w["t1"] - w["t0"] >= units.to_crs(st.min_structure_m):
                p, q = _ends(w)
                near = np.abs((np.c_[X, Y] - w["c"]) @ np.array([-w["d"][1], w["d"][0]])) < loose["line_tol"] * 2
                top = float(np.percentile(Hh[near], 98)) if near.sum() > 20 else units.z_to_crs(8 * FT)
                structures.append((p.tolist(), q.tolist(), top))
    if buildings:
        notes.append(
            f"{len(buildings)} building(s) found from the ground-based scan's walls where the airborne scan has no "
            "roof (newer than the airborne scan, or hidden under trees)."
        )
    if structures:
        notes.append(
            f"{len(structures)} upright structure(s) that aren't buildings (fences, freestanding walls): their "
            "points are never part of a tree."
        )
    return Found(buildings, structures, notes, looked, not_buildings)


def _without_walls(x, y, h, found_ids, units, st, notes) -> list:
    """The airborne scan's "roofs" the ground-based scan saw all round and found no wall under (Fen's round 1:
    a hedge and a clump of trees at Farmhouse taken for buildings): their ids. A building's edge has a wall standing
    under it (thin and flat: a hedge or a tree is neither); where the scan saw most of the edge between 2 and 7 ft
    up and less than a sixth of it is wall, it isn't a building."""
    b = found_ids.spec
    ids = np.nan_to_num(found_ids.values).astype(np.int64)
    if not ids.any():
        return []
    lo, hi = units.z_to_crs(st.wall_band_m[0]), units.z_to_crs(st.wall_band_m[1])
    m = (h >= lo) & (h < hi)
    r, c = b.index(x[m], y[m])
    ok = r >= 0
    seen = np.zeros(ids.shape, bool)
    seen[r[ok], c[ok]] = True
    reach = max(1, int(round(units.to_crs(2 * FT) / b.cell)))  # walls stand under the eaves, up to ~2 ft in
    loose = _s(units, st, st.wall_thin, st.wall_cover)
    xm, ym, hm = x[m], y[m], h[m]
    out = []
    for bid in np.unique(ids[ids > 0]):
        mask = ids == bid
        band = ro.dilate(mask, reach) & ~ro.erode(mask, reach)
        n = int(band.sum())
        if n < 20:
            continue
        share_seen = float((seen & band).sum()) / n
        if share_seen < 0.6:
            continue  # not seen well enough all round to say
        rr, cc = np.nonzero(band)
        x0_, x1_ = b.xmin + cc.min() * b.cell, b.xmin + (cc.max() + 1) * b.cell
        ytop = b.ymin + b.height * b.cell
        y1_, y0_ = ytop - rr.min() * b.cell, ytop - (rr.max() + 1) * b.cell
        k = (xm >= x0_) & (xm < x1_) & (ym >= y0_) & (ym < y1_)
        if k.sum() < 100:
            continue
        pr, pc = b.index(xm[k], ym[k])
        inb = (pr >= 0) & band[np.clip(pr, 0, None), np.clip(pc, 0, None)]
        X, Y, Hh = xm[k][inb], ym[k][inb], hm[k][inb]
        walls = S.wall_lines(X, Y, Hh, loose) if len(X) >= 100 else []
        wall_len = sum(w["t1"] - w["t0"] for w in walls)
        edge = n * b.cell / (2 * reach)  # the band's length along the edge
        if wall_len < edge / 6:
            out.append(int(bid))
    if out:
        notes.append(
            f"{len(out)} of the airborne scan's roofs left out: the ground-based scan saw round them and found no "
            f"wall under them (a hedge or trees, not a building): building {', '.join(map(str, out))}."
        )
    return out


def _shadowed(walls, units, reach_ft=5.0, overlap=0.7):
    """The walls without the shorter runs just outside a longer parallel wall and alongside it (Newbuild, round 1:
    a 19 ft run of lumber or a rail 3 ft off the north wall made a bump in the outline)."""
    mid = np.mean([np.mean(np.vstack(_ends(w)), axis=0) for w in walls], axis=0)
    keep = []
    for w in walls:
        L = w["t1"] - w["t0"]
        a, b = _ends(w)
        drop = False
        for v in walls:
            if v is w or v["t1"] - v["t0"] <= L or abs(abs(v["d"] @ w["d"]) - 1) > 0.02:
                continue
            n = np.array([-v["d"][1], v["d"][0]])
            off = ((a + b) / 2 - v["c"]) @ n
            side_mid = (mid - v["c"]) @ n
            if abs(off) > units.to_crs(reach_ft * FT) or off * side_mid > 0:
                continue  # too far, or on the building's side of it (an inner wall: handled elsewhere)
            ta, tb = sorted(((a - v["c"]) @ v["d"], (b - v["c"]) @ v["d"]))
            if (min(tb, v["t1"]) - max(ta, v["t0"])) >= overlap * L:
                drop = True
                break
        if not drop:
            keep.append(w)
    return keep if len(keep) >= 2 else walls


def _dense(walls, X, Y, Hh, units, share=0.2):
    """The walls without the sparse ones: a house wall is dense with points over its face; a line through a
    few objects (Newbuild, round 1: things stacked 4-5 ft off the wall) has a fraction of its neighbours' points."""
    tol = units.to_crs(0.3 * FT)
    band = (Hh > units.z_to_crs(2 * FT)) & (Hh < units.z_to_crs(7 * FT))
    Xb, Yb = X[band], Y[band]
    dens = []
    for w in walls:
        rel = np.c_[Xb, Yb] - w["c"]
        t, o = rel @ w["d"], rel @ np.array([-w["d"][1], w["d"][0]])
        n = ((t > w["t0"]) & (t < w["t1"]) & (np.abs(o) < tol)).sum()
        dens.append(n / max(w["t1"] - w["t0"], 1e-6))
    if not dens:
        return walls
    ref = float(np.median(dens))
    keep = [w for w, d in zip(walls, dens, strict=True) if d >= share * ref]
    return keep if len(keep) >= 2 else walls


def _building(walls, X, Y, Z, Hh, ground, units, st):
    """One building from its walls and the points around it."""
    walls = _shadowed(_dense(walls, X, Y, Hh, units), units)
    dirs = S.main_directions(walls)
    inner = []
    ring, how = _outline(walls, dirs, units, st, inner)
    if inner:  # walls well inside the building (inner walls, a parallel second pass) don't shape the outline
        outer = [w for w in walls if not inner[0]((_ends(w)[0] + _ends(w)[1]) / 2)]
        if len(outer) >= 2 and len(outer) < len(walls):
            ring2, how2 = _outline(outer, dirs, units, st)
            same = (
                ring is not None
                and ring2 is not None
                and abs(S._signed_area(ring2)) >= 0.9 * abs(S._signed_area(ring))
            )
            if same and how2 == how:  # only if they still enclose (nearly) all of it
                walls, ring, how = outer, ring2, how2
    if ring is None:
        return None
    wl = []
    for w in walls:
        p, q = _ends(w)
        Lw = float(np.linalg.norm(q - p))
        wl.append(
            {"a": float(np.degrees(np.arctan2(*(q - p)[::-1])) % 180), "p": p, "d": (q - p) / Lw, "t": (0.0, Lw)}
        )
    rr, seen_share = S.regularise_ring(
        S._open_ring(ring),
        dirs,
        wl,
        units.to_crs(0.5 * FT),
        units.to_crs(2.5 * FT),
        join=units.to_crs(st.join_m),
        min_edge=units.to_crs(st.min_edge_m),
        min_unseen=units.to_crs(st.min_unseen_m),
    )
    if rr is None:
        return None
    rr = _squared(rr, dirs)  # (Fen's round 1, Newbuild: "notches in incorrect places")
    # the walls' outer face: the walls were found along the middle of their band of points
    half = []
    for w in walls:
        rel = np.c_[X, Y] - w["c"]
        t, o = rel @ w["d"], rel @ np.array([-w["d"][1], w["d"][0]])
        near = (t > w["t0"]) & (t < w["t1"]) & (np.abs(o) < units.to_crs(1.5 * FT)) & (Hh > units.z_to_crs(2 * FT))
        if near.sum() > 50:
            half.append((np.percentile(o[near], 95) - np.percentile(o[near], 5)) / 2)
    out_by = float(min(np.median(half), units.to_crs(FT))) if half else 0.0
    ring_o = S._offset_ring(S._open_ring(rr), out_by) if out_by > 0 else S._open_ring(rr)
    poly = S._poly(ring_o)
    if poly is None or poly.GetArea() < units.to_crs(units.to_crs(st.min_area_m2)):
        return None
    from osgeo import ogr

    if how == "walls_box" and seen_share < st.box_seen_share:  # a box the walls don't stand on (Farmhouse, 261213)
        return None
    # its own outline stands on a long wall (Woodland, 261213: a big group of woods had one long run far from where
    # the outline ended up, among short runs through shrubs)
    edge = poly.GetGeometryRef(0)
    longest_on = 0.0
    for w in walls:
        a, b = _ends(w)
        mid = ogr.Geometry(ogr.wkbPoint)
        mid.AddPoint_2D(float((a[0] + b[0]) / 2), float((a[1] + b[1]) / 2))
        if edge.Distance(mid) < units.to_crs(3 * FT):
            longest_on = max(longest_on, w["t1"] - w["t0"])
    if longest_on < units.to_crs(st.longest_wall_m):
        return None
    inside = _inside(poly, X, Y)
    g_at = _sample(ground, X, Y)
    gz = float(np.nanmedian(g_at[~inside & np.isfinite(g_at)])) if np.isfinite(g_at[~inside]).any() else None
    wall_top = _wall_top(walls, X, Y, Hh, units, st)
    # (Fen's round 1, Newbuild: "walls too high ... the roof doesn't have the actual roof pitch"): the gable ends
    # rise above the eaves, so the eaves are the lower walls' top, and the gables' top is the ridge
    tops = [(w, _wall_top([w], X, Y, Hh, units, st)) for w in walls]
    tops = [(w, t) for w, t in tops if t is not None]
    ridge_top = None
    if len(tops) >= 2:
        ts = np.array([t for _w, t in tops])
        ls = np.array([w["t1"] - w["t0"] for w, _t in tops])
        order = np.argsort(ts)
        cum = np.cumsum(ls[order]) / ls.sum()
        low = float(ts[order][np.searchsorted(cum, 0.3)])
        if float(ts.max()) > low + units.z_to_crs(2 * FT):  # some walls rise well above the rest: gables
            ridge_top = float(ts.max())
            wall_top = low
    eave_z = None if gz is None or wall_top is None else gz + wall_top
    roof_from, roof_z = "not seen", eave_z
    if wall_top is not None:
        cell = units.to_crs(FT)
        inner = poly.Buffer(-units.to_crs(FT))
        if inner is not None and not inner.IsEmpty():
            # the roof sits on the walls: points just above them (not a crown 40 ft up over the building)
            reach = max(units.z_to_crs(4 * FT), 0.6 * np.sqrt(poly.GetArea()))
            above = _inside(inner, X, Y) & (Hh > wall_top - units.z_to_crs(FT)) & (Hh < wall_top + reach)
            cells = set(zip((X[above] // cell).astype(int).tolist(), (Y[above] // cell).astype(int).tolist()))
            share = len(cells) * cell * cell / max(inner.GetArea(), 1e-9)
            if share >= st.roof_seen_share:
                roof_from, roof_z = "scan", float(np.percentile(Z[above], 98))
    ring_out = np.array(S._rings(poly)[0])
    walls_out = []
    for k in range(len(ring_out)):
        p, q = ring_out[k], ring_out[(k + 1) % len(ring_out)]
        if np.linalg.norm(q - p) < 1e-6:
            continue
        walls_out.append(
            dict(
                p=[float(p[0]), float(p[1])],
                q=[float(q[0]), float(q[1])],
                base_z=gz,
                top=[],
                top_z=eave_z,
                peak_z=eave_z,
                seen=0.0,
                missing=0.0,
            )
        )
    for wo in walls_out:  # seen: a found wall lies along this edge
        p, q = np.array(wo["p"]), np.array(wo["q"])
        d = (q - p) / np.linalg.norm(q - p)
        nn = np.array([-d[1], d[0]])
        for w in walls:
            a, b_ = _ends(w)
            if abs(abs(w["d"] @ d) - 1) < 0.02 and abs((a - p) @ nn) < units.to_crs(2.5 * FT):
                wo["seen"] = 1.0
    roofs = []
    if ridge_top is not None and gz is not None and len(walls_out) == 4:
        roofs, ridge_z = _gable(walls_out, walls, tops, gz, eave_z, units, (X, Y, Hh))
        if roofs and roof_from == "not seen":
            roof_from, roof_z = "walls", ridge_z
    conf = round(float(seen_share) * (1.0 if how == "walls" else 0.6), 2)
    how_said = "they enclose it" if how == "walls" else "they enclose nothing: the box they span"
    notes = [f"found from {len(walls)} walls the ground-based scan saw ({how_said})"]
    if roof_from == "not seen":
        notes.append("its roof wasn't seen from the ground: the roof height given is the walls' top")
    elif roof_from == "walls":
        notes.append("its roof is pitched from its gable walls' peaks (the roof itself wasn't seen)")
    _ = ogr  # (imported for the geometry helpers above)
    return dict(
        ring=[[float(a), float(b)] for a, b in S._open_ring(ring_out)],
        walls=walls_out,
        ground_z=gz,
        eave_z=eave_z,
        roof_z=roof_z,
        roof_from=roof_from,
        roofs=roofs,
        outline_from="scan_walls",
        seen=round(float(seen_share), 2),
        confidence=conf,
        notes=notes,
    )


def _peak(w, pts, units, low, half):
    """A gable wall's peak: where its points end at the top (not the walls' full-length top), no steeper
    than 45° from the eaves."""
    X, Y, Hh = pts
    rel = np.c_[X, Y] - w["c"]
    t, o = rel @ w["d"], rel @ np.array([-w["d"][1], w["d"][0]])
    on = (t > w["t0"]) & (t < w["t1"]) & (np.abs(o) < units.to_crs(0.5 * FT)) & (Hh < low + half)
    return float(np.percentile(Hh[on], 99.5)) if on.sum() > 50 else None


def _squared(ring, dirs, share=0.88):
    """A ring that nearly fills its box along the building's main direction becomes that box: small notches
    and steps the walls' gaps left are taken out. An L or a T fills much less and keeps its shape."""
    r = np.asarray(ring, float)
    if len(r) <= 4 or not dirs:
        return ring
    a = np.radians(dirs[0])
    d = np.array([np.cos(a), np.sin(a)])
    n = np.array([-d[1], d[0]])
    u, v = r @ d, r @ n
    box = (u.max() - u.min()) * (v.max() - v.min())
    if box <= 0 or abs(S._signed_area(r)) / box < share:
        return ring
    corners = [(u.min(), v.min()), (u.max(), v.min()), (u.max(), v.max()), (u.min(), v.max())]
    return [list(map(float, cu * d + cv * n)) for cu, cv in corners]


def _gable(walls_out, walls, tops, gz, eave_z, units, pts):
    """A gabled roof on a four-sided outline whose two opposite sides had walls rising to a peak: two faces
    from the eaves to a ridge joining the gables' middles. Returns (roof faces as in shells, ridge z) or
    ([], None) when the gables can't be told."""
    edges = [(np.array(w["p"]), np.array(w["q"])) for w in walls_out]
    peak_of = []
    for p, q in edges:  # the highest wall found along this edge
        d = (q - p) / np.linalg.norm(q - p)
        nn = np.array([-d[1], d[0]])
        best = None
        for w, t in tops:
            a, _b = _ends(w)
            if abs(abs(w["d"] @ d) - 1) < 0.05 and abs((a - p) @ nn) < units.to_crs(3 * FT):
                best = t if best is None else max(best, t)
        peak_of.append(best)
    rise = units.z_to_crs(2 * FT)
    low = eave_z - gz
    for i in (0, 1):  # gables on edges i and i + 2 (opposite)
        a, b = peak_of[i], peak_of[i + 2]
        if (a is not None and a > low + rise) or (b is not None and b > low + rise):
            if (peak_of[i + 1] or 0) > low + rise or (peak_of[(i + 3) % 4] or 0) > low + rise:
                return [], None  # rising on all four sides: not a plain gable
            A, B = edges[i]
            C, D = edges[i + 2]
            half_w = np.linalg.norm(B - A) / 2
            peaks = []
            for p, q in (edges[i], edges[i + 2]):
                d = (q - p) / np.linalg.norm(q - p)
                nn = np.array([-d[1], d[0]])
                for w, _t in tops:
                    a_, _b = _ends(w)
                    if abs(abs(w["d"] @ d) - 1) < 0.05 and abs((a_ - p) @ nn) < units.to_crs(3 * FT):
                        pk = _peak(w, pts, units, low, half_w)
                        if pk is not None:
                            peaks.append(pk)
            ridge_z = gz + (max(peaks) if peaks else max(x for x in (a, b) if x is not None))
            m1, m2 = (A + B) / 2, (C + D) / 2
            slope = float(np.degrees(np.arctan2(ridge_z - eave_z, max(half_w, 1e-6))))

            def face(corners, zs, slope=slope):
                return {
                    "ring": [(float(x), float(y), float(z)) for (x, y), z in zip(corners, zs, strict=True)],
                    "kind": "pitched",
                    "slope": round(slope, 1),
                    "aspect": 0.0,
                    "confidence": 0.5,
                }

            # A-B is a gable: A, m1 (ridge), m2 (ridge), D is one face; m1, B, C, m2 the other
            f1 = face([A, m1, m2, D], [eave_z, ridge_z, ridge_z, eave_z])
            f2 = face([m1, B, C, m2], [ridge_z, eave_z, eave_z, ridge_z])
            for e_, (p, q) in ((i, edges[i]), (i + 2, edges[i + 2])):  # the gable walls: up to the ridge
                L = float(np.linalg.norm(q - p))
                walls_out[e_]["top"] = [[0.0, eave_z], [L / 2, ridge_z], [L, eave_z]]
                walls_out[e_]["peak_z"] = ridge_z
            for f in (f1, f2):
                dx, dy = f["ring"][0][0] - f["ring"][1][0], f["ring"][0][1] - f["ring"][1][1]
                f["aspect"] = round(float(np.degrees(np.arctan2(dx, dy)) % 360), 1)  # downhill from the ridge
            return [f1, f2], ridge_z
    return [], None


def _wall_top(walls, X, Y, Hh, units, st):
    """The walls' top: going up a foot at a time, the last slice in which the walls' points still cover most
    of their length (above it are the roof's edge, or branches over the building). None if not seen."""
    ft = units.z_to_crs(FT)
    tol = units.to_crs(st.line_tol_m) * 3
    cover = {}
    total = 0.0
    hs = []
    for w in walls:
        rel = np.c_[X, Y] - w["c"]
        t, o = rel @ w["d"], rel @ np.array([-w["d"][1], w["d"][0]])
        on = (t > w["t0"]) & (t < w["t1"]) & (np.abs(o) < tol)
        L = w["t1"] - w["t0"]
        total += L
        k = (Hh[on] // ft).astype(int)
        hs.append(Hh[on])
        tb = ((t[on] - w["t0"]) // ft).astype(int)
        for kk in np.unique(k):
            cover[kk] = cover.get(kk, 0.0) + len(np.unique(tb[k == kk])) * ft
    if total <= 0:
        return None
    top, gaps = None, 0
    for kk in range(2, 200):
        if cover.get(kk, 0.0) / total >= st.wall_full_share:
            top, gaps = (kk + 1) * ft, 0
        elif top is not None:
            gaps += 1
            if gaps > 1:  # (one empty slice allowed: a window head, a shadow)
                break
    if top is not None:  # within the top slice: where the wall's points end, not the slice's upper edge
        h = np.concatenate(hs)
        h = h[(h < top) & (h >= top - 2 * ft)]
        if len(h) > 20:
            top = float(np.percentile(h, 98))
    return top


def _inside(poly, X, Y) -> np.ndarray:
    """Which points lie inside a polygon (by rasterising it at a fine cell)."""
    from osgeo import ogr

    e = poly.GetEnvelope()
    out = np.zeros(len(X), bool)
    cand = (X >= e[0]) & (X <= e[1]) & (Y >= e[2]) & (Y <= e[3])
    if not cand.any():
        return out
    xs, ys = X[cand], Y[cand]
    inside = np.zeros(len(xs), bool)
    name = poly.GetGeometryName()
    parts = [poly] if name == "POLYGON" else [poly.GetGeometryRef(i) for i in range(poly.GetGeometryCount())]
    for part in parts:  # every ring of every part, holes included: the even-odd rule sorts them out
        for k in range(part.GetGeometryCount()):
            ring = np.array(part.GetGeometryRef(k).GetPoints())[:, :2]
            for i in range(len(ring) - 1):
                (x1, y1), (x2, y2) = ring[i], ring[i + 1]
                dy = np.where(y2 == y1, 1e-12, y2 - y1)
                inside ^= ((y1 > ys) != (y2 > ys)) & (xs < (x2 - x1) * (ys - y1) / dy + x1)
    out[cand] = inside
    _ = ogr
    return out


def _sample(grid, X, Y) -> np.ndarray:
    r, c = grid.spec.index(X, Y)
    out = np.full(len(X), np.nan)
    ok = r >= 0
    out[ok] = grid.values[r[ok], c[ok]]
    return out
