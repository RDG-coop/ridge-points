"""Lift 1: trees (DESIGN §5).

1. **Canopy height model**: the highest point above the blended ground in each cell, from both
   scans (the airborne scan sees tops, the ground-based scan sees low crowns), with buildings masked.
2. **Treetops**: high points of the (lightly smoothed) model, each the highest within a window that
   grows with height (crown width from height after Popescu & Wynne 2004), times a "split" factor:
   smaller splits merged crowns more readily.
3. **Crowns** grown outward from each top, highest cells first, while a cell is at least
   `seed_ratio` of the top's height and within reach (after Dalponte & Coomes 2016).
4. **Measurements** per crown from the model: height, widths, crown base, and a confidence score.
5. **Trees at the ground** from the ground-based scan (`stems.find_stems`): trunk *bases* fitted
   about 2 ft up, and trunks at 4.5 ft (DBH). A base is one tree, and the stems at DBH that rise from
   it are its stems (several = a multi-stem tree, equivalent DBH). Stems without a base are grouped
   as before (closer than 6 ft = one tree). Only trees thick enough for the canopy above them count.
6. **Bottom-up crowns** where the dense scan sees the ground: a crown piece with no tree at the
   ground under it, and empty ground near its top, is part of the neighbouring crown whose tree it
   grows from, and joins it. Then a crown over two or more trees at the ground is split between them.
   A tree at the ground with no crown is an understory tree.
7. **IDs** kept from the previous run for trees found again within a few feet.
8. **Edits** a person made (merge trees, reassess a tree) re-applied, by location.

Records are always built from a grid of crown numbers (`build_trees`), so a run and an edit give
the same measurements.
"""

from __future__ import annotations

import heapq
from dataclasses import asdict, dataclass, field, replace

import numpy as np

from . import rasterops as ro
from .grids import Grid, fill_gaps
from .units import US_SURVEY_FOOT_M, CrsUnits

FT = US_SURVEY_FOOT_M


@dataclass(frozen=True)
class TreeSettings:
    """Lengths in metres here (defaults are round feet); used in the CRS's units."""

    min_height_m: float = 10 * FT  # shorter tops aren't trees
    min_crown_height_m: float = 6 * FT  # crown cells are at least this high
    seed_ratio: float = 0.45  # crown cells are at least this share of their top's height
    max_crown_radius_m: float = 40 * FT
    split: float = 1.0  # window size factor: smaller splits merged crowns more readily
    smoothing: int = 1  # 3×3 smoothing passes before finding tops
    crown_base_floor_m: float = 5 * FT  # lowest point above this in a cell counts toward crown base
    same_tree_m: float = 5 * FT  # a tree within this of last run's keeps its ID
    understory_min_m: float = 5 * FT  # a lone trunk shorter than this isn't recorded as a tree
    # A trunk can hold up its own part of a crown only if it is thick enough for the canopy above it:
    # height / DBH at most this (slender forest trees reach about 100–120). Thinner stems under a crown
    # (saplings, low branches, shrub stems) don't split it. From Fen's report of one big tree cut in four.
    max_slenderness: float = 120.0
    min_trunk_fit: float = 0.3  # trunks fitted worse than this don't split crowns either
    stem_group_m: float = 6 * FT  # trunks closer than this are stems of one tree
    # Bottom-up, where the ground-based scan sees the ground (Fen, 2026-12-05: "if a tree starts as one
    # trunk at the ground, its whole canopy is one tree"):
    base_height_m: float = 2 * FT  # trunk bases are measured this high (below where stems divide)
    base_band_m: float = 1 * FT  # ... using points within this of it
    base_link_m: float = 3 * FT  # stems at DBH within this of a base's edge rise from that base
    join_radius_m: float = 6 * FT  # look this far around a trunkless crown piece's top ...
    join_seen: float = 0.8  # ... where the scan sees the ground in at least this share ...
    join_empty: float = 0.05  # ... and at most this share has anything 1–3 ft high (no hidden trunk)
    occupied_points: int = 5  # a cell "has something 1–3 ft high" with at least this many points in it
    base_to_dbh: float = 0.8  # with only a base measured, its DBH is taken as this share (bases flare)
    # Fen (2026-12-06): trunk circles 1–3 ft up fit poorly in many places (shrubs, flare, clutter);
    # DBH is safer. Bases are off unless switched on (experimental).
    use_bases: bool = False
    # How crowns are found (Fen: B by default, the others to explore):
    #   B: treetops, then bottom-up from the trunks (crowns over several trunks split, trunkless pieces
    #      over clearly seen empty ground joined); A: treetops only, trunks only measured;
    #   C: every trunk grows its crown over the canopy (treetops only where no trunk is seen).
    method: str = "B"
    min_share_of_thickest: float = 1 / 3  # to split a crown, a trunk is at least this share as thick as its thickest

    def as_dict(self) -> dict:
        """For the run's record."""
        return asdict(self)


def window_radius_m(h_m: np.ndarray, split: float) -> np.ndarray:
    """Search radius for a top of height h (metres): half the crown width expected from height
    (Popescu & Wynne 2004: 2.51503 + 0.00901·h²), times split, kept within 1–8 m."""
    return np.clip(0.5 * (2.51503 + 0.00901 * np.square(h_m)) * split, 1.0, 8.0)


def canopy(tops: list, buildings: Grid | None, margin: float = 0.0) -> Grid:
    """Highest of the given canopy grids per cell, with buildings and `margin` (CRS units) around
    them empty (roof edges just outside a footprint would otherwise look like treetops)."""
    spec = tops[0].spec
    vals = np.full(spec.shape, np.nan)
    for g in tops:
        if g is not None:
            vals = np.fmax(vals, g.values)
    if buildings is not None:
        steps = max(1, int(np.ceil(margin / spec.cell)))
        vals[ro.dilate(buildings.values > 0, steps)] = np.nan
    return Grid(spec, vals)


def find_tops(chm: Grid, units: CrsUnits, st: TreeSettings) -> tuple:
    """(rows, cols, smoothed model) of treetops."""
    spec = chm.spec
    s = fill_gaps(chm, 2 * spec.cell).values
    for _ in range(st.smoothing):
        s = ro.smooth3(s)
    hmin = units.z_to_crs(st.min_height_m)
    valid = np.nan_to_num(s, nan=0.0) >= hmin
    if not valid.any():
        return np.zeros(0, int), np.zeros(0, int), s
    h_m = np.nan_to_num(s, nan=0.0) * units.vertical.metres
    rcells = np.ceil(units.to_crs(window_radius_m(h_m, st.split)) / spec.cell).astype(int)
    rcells = np.clip(rcells, 1, 60)
    m = np.nan_to_num(s, nan=-np.inf)
    is_top = np.zeros(spec.shape, bool)
    for k in range(1, int(rcells[valid].max()) + 1):
        m = ro.max3(m)
        sel = valid & (rcells == k)
        if sel.any():
            is_top |= sel & (s >= m)
    rows, cols = np.nonzero(is_top)
    # Flat tops give several equal neighbours (a top is the highest in its window, so two tops
    # inside each other's window are equal): keep the first.
    order = np.argsort(-s[rows, cols], kind="stable")
    rows, cols = rows[order], cols[order]
    keep_r, keep_c, keep_rad = [], [], []
    for r, c in zip(rows, cols):
        rad = rcells[r, c]
        if keep_r:
            kr, kc = np.asarray(keep_r), np.asarray(keep_c)
            if (np.hypot(kr - r, kc - c) <= np.maximum(np.asarray(keep_rad), rad)).any():
                continue
        keep_r.append(r)
        keep_c.append(c)
        keep_rad.append(rad)
    return np.asarray(keep_r, int), np.asarray(keep_c, int), s


def grow_crowns(s: np.ndarray, rows, cols, spec, units: CrsUnits, st: TreeSettings) -> np.ndarray:
    """Crown labels (1..n, in the order of the tops; 0 = no crown), grown highest cells first."""
    h, w = s.shape
    lab = np.zeros((h, w), np.int64)
    vals = np.nan_to_num(s, nan=-np.inf)
    floor = units.z_to_crs(st.min_crown_height_m)
    top_h = vals[rows, cols]
    reach_m = np.minimum(st.max_crown_radius_m, 0.7 * top_h * units.vertical.metres)
    reach = (units.to_crs(reach_m) / spec.cell) ** 2
    heap = []
    for i, (r, c) in enumerate(zip(rows, cols), start=1):
        lab[r, c] = i
        heapq.heappush(heap, (-vals[r, c], int(r), int(c), i))
    flat_lab = lab
    while heap:
        _negv, r, c, i = heapq.heappop(heap)
        th = top_h[i - 1]
        lo = max(floor, st.seed_ratio * th)
        hi = th * 1.05
        tr, tc = rows[i - 1], cols[i - 1]
        for dr, dc in ro.N4:
            rr, cc = r + dr, c + dc
            if rr < 0 or cc < 0 or rr >= h or cc >= w or flat_lab[rr, cc]:
                continue
            v = vals[rr, cc]
            if v < lo or v > hi or (rr - tr) ** 2 + (cc - tc) ** 2 > reach[i - 1]:
                continue
            flat_lab[rr, cc] = i
            heapq.heappush(heap, (-v, rr, cc, i))
    return lab


def crown_measures(lab: np.ndarray, n: int, chm: Grid, state_top: Grid | None, low: Grid | None, units, st) -> dict:
    """Per crown (arrays indexed 1..n): top cell, height, widths, crown base, confidence."""
    spec = chm.spec
    raw = chm.values
    ones = np.ones(spec.shape)
    cells = ro.per_label(lab, n, ones, "count")
    area = cells * spec.cell_area
    height = ro.per_label(lab, n, raw, "max")
    # top cell: highest raw value in each crown
    flat_l, flat_v = lab.ravel(), np.nan_to_num(raw.ravel(), nan=-np.inf)
    order = np.lexsort((flat_v, flat_l))
    last = np.searchsorted(flat_l[order], np.arange(n + 1), "right") - 1
    top_idx = np.where(last >= 0, order[np.clip(last, 0, None)], 0)
    top_r, top_c = np.divmod(top_idx, spec.width)
    # widths: equal-area circle, and longest/shortest from the crown's spread (principal axes)
    yy, xx = np.mgrid[0 : spec.height, 0 : spec.width].astype(np.float64) * spec.cell
    mx, my = ro.per_label(lab, n, xx, "mean"), ro.per_label(lab, n, yy, "mean")
    sxx = ro.per_label(lab, n, xx * xx, "mean") - mx**2
    syy = ro.per_label(lab, n, yy * yy, "mean") - my**2
    sxy = ro.per_label(lab, n, xx * yy, "mean") - mx * my
    tr, det = sxx + syy, sxx * syy - sxy**2
    disc = np.sqrt(np.clip(tr**2 / 4 - det, 0, None))
    lmax, lmin = tr / 2 + disc, np.clip(tr / 2 - disc, 0, None)
    width = 2 * np.sqrt(area / np.pi)
    wmax = 4 * np.sqrt(lmax) + spec.cell  # uniform ellipse: full width = 4·sqrt(variance)
    wmin = 4 * np.sqrt(lmin) + spec.cell
    # crown base: median over the crown of the lowest point above the floor in each cell
    base = np.full(n + 1, np.nan)
    if low is not None:
        lowv = np.where(lab > 0, low.values, np.nan)
        med = ro.per_label(lab, n, lowv, "median")
        cnt = ro.per_label(lab, n, np.where(np.isfinite(lowv), 1.0, np.nan), "count")
        base = np.where((cnt >= 10) & (med < 0.95 * height), med, np.nan)
    # confidence parts
    edges = np.zeros(n + 1)
    shared = np.zeros(n + 1)
    for dr, dc in ro.N4:
        nb = ro.shifted(lab, dr, dc, 0)
        boundary = (lab > 0) & (nb != lab)
        edges += np.bincount(lab[boundary], minlength=n + 1)
        shared += np.bincount(lab[boundary & (nb > 0)], minlength=n + 1)
    perim = np.maximum(edges, 1) * spec.cell
    compact = np.clip((4 * np.pi * area / perim**2) / (np.pi / 4), 0, 1)
    isolation = 1 - shared / np.maximum(edges, 1)
    support = (
        ro.per_label(lab, n, np.isfinite(state_top.values).astype(float), "mean")
        if state_top is not None
        else np.full(n + 1, 0.5)
    )
    h_m = np.nan_to_num(height) * units.vertical.metres
    expect = np.pi * units.to_crs(window_radius_m(h_m, 1.0)) ** 2
    size = np.clip(area / np.maximum(expect, 1e-9), 0, 1)
    conf = 0.35 * isolation + 0.25 * compact + 0.25 * support + 0.15 * size
    return {
        "top_r": top_r,
        "top_c": top_c,
        "height": height,
        "width": width,
        "wmax": wmax,
        "wmin": wmin,
        "base": base,
        "confidence": conf,
        "area": area,
    }


NARROW, NARROW_NEAR_FT = 0.22, 12.0


def join_narrow(trs, units) -> int:
    """An airborne tree much narrower than it is tall (under NARROW of its height) with another tree's top within
    NARROW_NEAR_FT joins that tree, the widest near it (Fen's round 9, Farmhouse: five "trees" 59 ft tall and 9 to 11
    ft wide, all within 10 ft: one tree cut into five; trees there are 0.4 times as wide as tall, the narrowest tenth
    0.17). A person's edits are kept. Returns how many joined."""
    from osgeo import ogr

    near = units.to_crs(NARROW_NEAR_FT * FT)
    recs = {r["tree_id"]: r for r in trs.records if r.get("method", "canopy") == "canopy" and not r.get("understory")}
    joined = 0
    for r in sorted(recs.values(), key=lambda r: r.get("canopy_width") or 0):
        h, w = r.get("height") or 0, r.get("canopy_width") or 0
        if r.get("edited") or not w or w >= NARROW * h:
            continue
        others = [o for o in recs.values() if o is not r and np.hypot(o["x"] - r["x"], o["y"] - r["y"]) <= near]
        if not others:
            continue
        to = max(others, key=lambda o: (o.get("canopy_width") or 0, o.get("height") or 0))
        for g in (trs.ids, trs.crown_ids):
            if g is not None:
                g.values[g.values == r["tree_id"]] = to["tree_id"]
        a, b = trs.crowns.pop(r["tree_id"], None), trs.crowns.get(to["tree_id"])
        if a is not None and b is not None:
            u = ogr.CreateGeometryFromWkb(bytes(b)).Union(ogr.CreateGeometryFromWkb(bytes(a)))
            trs.crowns[to["tree_id"]] = bytes(u.ExportToWkb())
            x0, x1, y0, y1 = u.GetEnvelope()
            to.update(
                canopy_width=round(2 * np.sqrt(u.GetArea() / np.pi), 2),
                canopy_width_max=round(max(x1 - x0, y1 - y0), 2),
                canopy_width_min=round(min(x1 - x0, y1 - y0), 2),
            )
        to["height"] = max(to.get("height") or 0, h)
        recs.pop(r["tree_id"])
        joined += 1
    trs.records = [r for r in trs.records if r.get("method", "canopy") != "canopy" or r["tree_id"] in recs
                   or r.get("understory")]  # fmt: skip
    return joined


def assign_ids(xy: np.ndarray, previous: list, tol: float) -> tuple:
    """IDs for trees at xy (n×2): a tree within tol of a previous one (x, y, id) takes its ID (the
    closest pairs first, each used once); the rest get new numbers. Returns (ids, kept count)."""
    n = len(xy)
    ids = np.zeros(n, np.int64)
    kept = 0
    if previous and n:
        p = np.asarray([(a, b) for a, b, _ in previous], dtype=np.float64)
        pid = np.asarray([i for _, _, i in previous], dtype=np.int64)
        pairs = []
        for i in range(n):
            d = np.hypot(p[:, 0] - xy[i, 0], p[:, 1] - xy[i, 1])
            for j in np.nonzero(d <= tol)[0]:
                pairs.append((d[j], i, j))
        used_new, used_old = set(), set()
        for _d, i, j in sorted(pairs):
            if i in used_new or j in used_old:
                continue
            ids[i] = pid[j]
            used_new.add(i)
            used_old.add(j)
            kept += 1
    nxt = max([int(i) for _, _, i in previous] + [0]) + 1
    for i in range(n):
        if ids[i] == 0:
            ids[i] = nxt
            nxt += 1
    return ids, kept


@dataclass
class Trees:
    """The result: tree records, crown shapes, all trunks and bases found, the ID rasters, and notes."""

    records: list
    crowns: dict  # tree_id -> WKB polygon
    stems: list  # every trunk and base found, with its role and tree_id
    ids: Grid  # crowns and small discs for understory trees: the TreeID raster for labelling clouds
    crown_ids: Grid  # crowns only (what edits work on)
    notes: list = field(default_factory=list)
    counts: dict = field(default_factory=dict)
    outside: list = field(default_factory=list)  # crowns reaching in from trees outside the boundary (WKB polygons)


@dataclass
class Around:
    """The canopy past the boundary's line, so a crown cut by the line isn't taken for a tree of its own (Fen's
    picture, 261219: a row of trees on the line). chm covers the run's grid and `pad` cells more on every side."""

    chm: Grid
    pad: int
    inside: np.ndarray  # the run's grid: cells the boundary touches


@dataclass
class TreeContext:
    """What measuring trees needs besides the crown grid."""

    chm: Grid
    ground: Grid
    units: CrsUnits
    settings: TreeSettings
    state_top: Grid | None = None
    low: Grid | None = None
    sources: str = ""
    dbh_height: float | None = None
    base_height: float | None = None

    @property
    def spec(self):
        """The grid."""
        return self.chm.spec


# ---------------------------------------------------------------------------- segmentation


def segment(chm: Grid, units: CrsUnits, st: TreeSettings) -> tuple:
    """(labels 1..n, n): crowns grown from treetops, without crowns that have no real points or
    whose real top is below the minimum tree height."""
    spec = chm.spec
    rows, cols, smooth = find_tops(chm, units, st)
    if not len(rows):
        return np.zeros(spec.shape, np.int64), 0
    lab = grow_crowns(smooth, rows, cols, spec, units, st)
    n = len(rows)
    height = ro.per_label(lab, n, chm.values, "max")
    good = np.isfinite(height) & (np.nan_to_num(height) >= units.z_to_crs(st.min_height_m))
    good[0] = False
    new = np.zeros(n + 1, np.int64)
    new[good] = np.arange(1, good.sum() + 1)
    return new[lab], int(good.sum())


def cell_of(spec, x: float, y: float) -> tuple:
    """(row, col) of a point, or (-1, -1) outside the grid."""
    r, c = spec.index(np.array([x]), np.array([y]))
    return int(r[0]), int(c[0])


def drop_stems_at_buildings(stems: list, buildings: Grid | None, units: CrsUnits) -> int:
    """Mark trunk-like shapes within 2 ft of a building ("at building"): posts, columns, downspouts."""
    if buildings is None:
        return 0
    spec = buildings.spec
    near = ro.dilate(buildings.values > 0, max(1, int(np.ceil(units.to_crs(2 * FT) / spec.cell))))
    n = 0
    for s in stems:
        r, c = cell_of(spec, s["x"], s["y"])
        if r >= 0 and near[r, c]:
            s["role"] = "at building"
            n += 1
    return n


def _union_groups(items: list, same) -> list:
    """Groups (lists of indices) of items joined by same(a, b)."""
    parent = list(range(len(items)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            if same(items[i], items[j]):
                parent[root(i)] = root(j)
    groups: dict = {}
    for i in range(len(items)):
        groups.setdefault(root(i), []).append(i)
    return list(groups.values())


def group_stems(stems: list, units: CrsUnits, st: TreeSettings) -> list:
    """Groups (lists of indices) of trunks belonging to one tree: overlapping circles (one trunk seen
    twice) or closer than stem_group_m (stems of a multi-stem tree)."""
    gap = units.to_crs(st.stem_group_m)

    def same(a, b):
        d = np.hypot(a["x"] - b["x"], a["y"] - b["y"])
        return d < (a["dbh"] + b["dbh"]) / 2 or d < gap

    return _union_groups(stems, same)


def ground_trees(stems: list, units: CrsUnits, st: TreeSettings) -> list:
    """Trees as the ground-based scan sees them at the ground: each trunk base (fused bases are one),
    with the stems at DBH that rise from it; then stems with no base, grouped as before.

    Each is {x, y, base, stems, thick, fit}: x, y at the base (else the thickest stem); thick = the
    stems' equivalent DBH (else base_to_dbh × the base's diameter) for the "thick enough for the
    canopy" rule."""
    usable = [s for s in stems if s.get("role") != "at building"]
    bases = [s for s in usable if s.get("kind") == "base"]
    dbhs = [s for s in usable if s.get("kind") != "base"]
    tol = units.to_crs(0.5 * FT)
    fused = _union_groups(
        bases, lambda a, b: np.hypot(a["x"] - b["x"], a["y"] - b["y"]) < (a["dbh"] + b["dbh"]) / 2 + tol
    )
    gts = []
    for g in fused:
        main = max((bases[k] for k in g), key=lambda b: b["dbh"])
        gts.append({"x": main["x"], "y": main["y"], "base": main, "bases": [bases[k] for k in g], "stems": []})
    link = units.to_crs(st.base_link_m)
    loose = []
    for s in dbhs:
        best, best_d = None, np.inf
        for gt in gts:
            d = np.hypot(s["x"] - gt["x"], s["y"] - gt["y"])
            if d <= gt["base"]["dbh"] / 2 + link and d < best_d:
                best, best_d = gt, d
        if best is not None:
            best["stems"].append(s)
        else:
            loose.append(s)
    for g in group_stems(loose, units, st):
        members = [loose[k] for k in g]
        main = max(members, key=lambda t: t["dbh"])
        gts.append({"x": main["x"], "y": main["y"], "base": None, "bases": [], "stems": members})
    for gt in gts:
        if gt["stems"]:  # measured at breast height: the canopy rule uses the (equivalent) DBH
            gt["thick"] = float(np.sqrt(sum(t["dbh"] ** 2 for t in gt["stems"])))
            gt["fit"] = max(gt["stems"], key=lambda t: t["dbh"])["dbh_fit"]
            if gt["base"] is not None:
                gt["fit"] = max(gt["fit"], gt["base"]["dbh_fit"])
        else:  # only the base: it flares, so take its DBH as a share of it
            gt["thick"] = gt["base"]["dbh"] * st.base_to_dbh
            gt["fit"] = gt["base"]["dbh_fit"]
    return gts


def holds_canopy(gt: dict, canopy_height: float, st: TreeSettings) -> bool:
    """True when a tree at the ground is thick and round enough to hold up canopy this tall
    (height / diameter at most max_slenderness)."""
    if not np.isfinite(canopy_height) or gt.get("fit", 0) < st.min_trunk_fit:
        return False
    return gt["thick"] * st.max_slenderness >= canopy_height


def _gts_by_crown(lab: np.ndarray, gts: list, spec) -> dict:
    out: dict = {}
    for gt in gts:
        r, c = cell_of(spec, gt["x"], gt["y"])
        crown = int(lab[r, c]) if r >= 0 else 0
        if crown:
            out.setdefault(crown, []).append(gt)
    return out


def segment_past(around: Around, shape: tuple, units: CrsUnits, st: TreeSettings) -> tuple:
    """As `segment`, on the canopy past the boundary too, then cut to the run's grid: (labels, n, {labels whose
    treetop is outside the boundary})."""
    big, n = segment(around.chm, units, st)
    h, w = shape
    k = around.pad
    lab = np.where(around.inside, big[k : k + h, k : k + w], 0)
    if not n:
        return lab, 0, set()
    r, c = tops_of(big, n, around.chm.values)
    r, c = r - k, c - k
    on = (r >= 0) & (r < h) & (c >= 0) & (c < w)
    on[on] = around.inside[r[on], c[on]]
    present = np.unique(lab[lab > 0])
    new = np.zeros(n + 1, np.int64)
    new[present] = np.arange(1, len(present) + 1)
    return new[lab], len(present), {int(new[i]) for i in present if not on[i]}


def tops_of(lab: np.ndarray, n: int, values: np.ndarray) -> tuple:
    """(rows, cols) of the highest cell of each label 1..n (index 0 unused)."""
    w = lab.shape[1]
    flat_l, flat_v = lab.ravel(), np.nan_to_num(values.ravel(), nan=-np.inf)
    order = np.lexsort((flat_v, flat_l))
    last = np.searchsorted(flat_l[order], np.arange(n + 1), "right") - 1
    idx = np.where(last >= 0, order[np.clip(last, 0, None)], 0)
    return np.divmod(idx, w)


def nearest_split(mask: np.ndarray, spec, seeds: list) -> np.ndarray:
    """Labels 1..len(seeds) over mask: each cell to its nearest seed; a seed is a list of (x, y)."""
    rr, cc = np.nonzero(mask)
    x = spec.xmin + (cc + 0.5) * spec.cell
    y = spec.ymax - (rr + 0.5) * spec.cell
    best = np.full(rr.shape, np.inf)
    lab = np.zeros(rr.shape, np.int64)
    for k, pts in enumerate(seeds, start=1):
        for px, py in pts:
            d = (x - px) ** 2 + (y - py) ** 2
            better = d < best
            best[better] = d[better]
            lab[better] = k
    out = np.zeros(mask.shape, np.int64)
    out[rr, cc] = lab
    return out


def join_trunkless(lab: np.ndarray, n: int, gts: list, chm: Grid, seen, occupied, units: CrsUnits, st) -> tuple:
    """Bottom-up, where the dense scan sees the ground (Fen: one trunk at the ground, one tree).

    A crown piece *grows from* a tree at the ground when that tree stands in it, holds up canopy that
    tall, and is within reach of the piece's top. A piece that grows from none, where the scan sees the
    ground and nothing 1–3 ft high stands near its top (so no trunk can be hiding; trunks already
    found don't count), joins the touching crown whose tree is nearest its top, within that tree's
    reach. Repeated, so pieces join through each other. Returns (labels, joined count)."""
    if seen is None or occupied is None or n == 0:
        return lab, 0
    spec = chm.spec
    height = ro.per_label(lab, n, chm.values, "max")
    tr, tc = tops_of(lab, n, chm.values)
    top_xy = {
        c: (spec.xmin + (tc[c] + 0.5) * spec.cell, spec.ymax - (tr[c] + 0.5) * spec.cell) for c in range(1, n + 1)
    }

    def reach(h):
        return units.to_crs(min(st.max_crown_radius_m, 0.7 * h * units.vertical.metres))

    owner = {}
    for c, members in _gts_by_crown(lab, gts, spec).items():
        tx, ty = top_xy[c]
        ok = [
            g
            for g in members
            if holds_canopy(g, height[c], st) and np.hypot(g["x"] - tx, g["y"] - ty) <= reach(height[c])
        ]
        if ok:
            owner[c] = max(ok, key=lambda g: g["thick"])
    if not owner:
        return lab, 0
    # what stands 1–3 ft high, without the trunks already found (they aren't hiding anything)
    occ = occupied.copy()
    for g in gts:
        for part in [{"x": g["x"], "y": g["y"], "dbh": g["thick"]}] + g["stems"] + g["bases"]:
            r0, c0 = cell_of(spec, part["x"], part["y"])
            if r0 < 0:
                continue
            k0 = int(np.ceil((part["dbh"] / 2 + units.to_crs(2 * FT)) / spec.cell))
            occ[max(0, r0 - k0) : r0 + k0 + 1, max(0, c0 - k0) : c0 + k0 + 1] = False
    k = max(1, int(round(units.to_crs(st.join_radius_m) / spec.cell)))
    yy, xx = np.mgrid[-k : k + 1, -k : k + 1]
    disc = (xx * xx + yy * yy) <= k * k
    candidates = []
    for c in range(1, n + 1):
        if c in owner:
            continue
        r0, c0 = tr[c], tc[c]
        if r0 - k < 0 or c0 - k < 0 or r0 + k >= spec.height or c0 + k >= spec.width:
            continue
        sl = (slice(r0 - k, r0 + k + 1), slice(c0 - k, c0 + k + 1))
        if (seen[sl] & disc).sum() < st.join_seen * disc.sum():
            continue
        if (occ[sl] & disc).sum() > st.join_empty * disc.sum():
            continue
        candidates.append(c)
    if not candidates:
        return lab, 0
    touch: dict = {}
    for dr, dc in ro.N4:
        nb = ro.shifted(lab, dr, dc, 0)
        edge = (lab > 0) & (nb > 0) & (nb != lab)
        for a, b in set(zip(lab[edge].tolist(), nb[edge].tolist())):
            touch.setdefault(a, set()).add(b)
    parent = {c: c for c in range(1, n + 1)}

    def root(c):
        while parent[c] != c:
            c = parent[c]
        return c

    joined, changed = 0, True
    while changed:
        changed = False
        for c in candidates:
            if root(c) != c:
                continue
            tx, ty = top_xy[c]
            best, best_d = None, np.inf
            for nb in touch.get(c, ()):
                o = root(nb)
                if o not in owner or o == c:
                    continue
                g = owner[o]
                d = np.hypot(g["x"] - tx, g["y"] - ty)
                if d <= reach(max(height[o], height[c])) and d < best_d:
                    best, best_d = o, d
            if best is not None:
                parent[c] = best
                touch.setdefault(best, set()).update(touch.get(c, set()))
                joined += 1
                changed = True
    mapping = np.arange(n + 1)
    for c in range(1, n + 1):
        mapping[c] = root(c)
    return mapping[lab], joined


def split_by_trunks(lab: np.ndarray, n: int, gts: list, chm: Grid, units: CrsUnits, st: TreeSettings) -> tuple:
    """Crowns over two or more trees at the ground (each thick enough for the canopy) are split
    between them: each part grows from its trunk over the canopy (no straight lines). Returns
    (labels, count, crowns split)."""
    spec = chm.spec
    height = ro.per_label(lab, n, chm.values, "max") if n else np.zeros(1)
    split = 0
    for crown, members in _gts_by_crown(lab, gts, spec).items():
        owners = [g for g in members if holds_canopy(g, height[crown], st)]
        if owners:  # saplings under a big tree don't reach its canopy; trees of similar size share it
            top = max(g["thick"] for g in owners)
            owners = [g for g in owners if g["thick"] >= st.min_share_of_thickest * top]
        if len(owners) < 2:
            continue
        mask = lab == crown
        seeds = [[(g["x"], g["y"])] + [(t["x"], t["y"]) for t in g["stems"]] for g in owners]
        parts = grow_from_seeds(mask, chm, seeds)
        for j in range(2, len(owners) + 1):
            n += 1
            lab[parts == j] = n
        split += 1
    return lab, n, split


def fill_nearest(lab: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """Unlabelled cells of mask take the label of the nearest labelled cell (grown a cell at a time)."""
    lab = lab.copy()
    for _ in range(max(lab.shape)):
        todo = mask & (lab == 0)
        if not todo.any():
            break
        grow = np.zeros_like(lab)
        for dr, dc in ro.N8:
            sh = ro.shifted(lab, dr, dc, 0)
            grow = np.where((grow == 0) & (sh > 0), sh, grow)
        if not (todo & (grow > 0)).any():
            break
        lab = np.where(todo, grow, lab)
    return lab


def grow_from_seeds(mask: np.ndarray, chm: Grid, seeds: list) -> np.ndarray:
    """Labels 1..len(seeds) over mask: each seed (a list of (x, y) points) grows over the canopy,
    highest cells first, so neighbouring parts meet in the gap between their crowns rather than on
    a straight line (Fen, 2026-12-06: "trees split down the middle"). Cells no seed reaches take the
    nearest part."""
    spec = chm.spec
    from .grids import fill_gaps

    vals = np.nan_to_num(
        ro.smooth3(fill_gaps(Grid(spec, np.where(mask, chm.values, np.nan)), 2 * spec.cell).values), nan=-np.inf
    )
    h, w = mask.shape
    lab = np.zeros((h, w), np.int64)
    heap = []
    rr_all, cc_all = np.nonzero(mask)
    for k, pts in enumerate(seeds, start=1):
        for x, y in pts:
            r, c = cell_of(spec, x, y)
            if r < 0 or not mask[r, c]:  # a trunk just outside the crown: its nearest crown cell
                if not len(rr_all):
                    continue
                cx = spec.xmin + (cc_all + 0.5) * spec.cell
                cy = spec.ymax - (rr_all + 0.5) * spec.cell
                j = int(np.argmin((cx - x) ** 2 + (cy - y) ** 2))
                r, c = int(rr_all[j]), int(cc_all[j])
            if not lab[r, c]:
                lab[r, c] = k
                heapq.heappush(heap, (-vals[r, c], r, c, k))
    while heap:
        _v, r, c, k = heapq.heappop(heap)
        for dr, dc in ro.N4:
            r2, c2 = r + dr, c + dc
            if 0 <= r2 < h and 0 <= c2 < w and mask[r2, c2] and not lab[r2, c2]:
                lab[r2, c2] = k
                heapq.heappush(heap, (-vals[r2, c2], r2, c2, k))
    return fill_nearest(lab, mask)


def seeded_crowns(chm: Grid, gts: list, seen, occupied, units: CrsUnits, st: TreeSettings) -> tuple:
    """Method C: every trunk thick enough for the canopy around it (and not beside a trunk three
    times thicker) grows its crown over the canopy; treetops seed crowns only where no trunk stands in
    them and the ground isn't clearly seen empty. Returns (labels 1..n, n)."""
    spec = chm.spec
    from .grids import fill_gaps

    smooth = ro.smooth3(fill_gaps(chm, 2 * spec.cell).values)
    canopy_mask = np.nan_to_num(smooth, nan=0.0) >= units.z_to_crs(st.min_crown_height_m)
    seeds = []
    near = max(1, int(round(units.to_crs(10 * FT) / spec.cell)))
    for g in gts:
        r, c = cell_of(spec, g["x"], g["y"])
        if r < 0:
            continue
        win = chm.values[max(0, r - near) : r + near + 1, max(0, c - near) : c + near + 1]
        h = float(np.nanmax(win)) if np.isfinite(win).any() else np.nan
        if not holds_canopy(g, h, st):
            continue
        if any(
            o is not g
            and o["thick"] >= 3 * g["thick"]
            and np.hypot(o["x"] - g["x"], o["y"] - g["y"]) < units.to_crs(15 * FT)
            for o in gts
        ):
            continue
        seeds.append([(g["x"], g["y"])])
    tops_lab, n = segment(chm, units, st)
    tr, tc = tops_of(tops_lab, n, chm.values) if n else (np.zeros(1, int), np.zeros(1, int))
    has = set()
    for pts in seeds:
        r, c = cell_of(spec, *pts[0])
        if r >= 0 and tops_lab[r, c]:
            has.add(int(tops_lab[r, c]))
    k = max(1, int(round(units.to_crs(st.join_radius_m) / spec.cell)))
    for i in range(1, n + 1):
        if i in has:
            continue
        r0, c0 = tr[i], tc[i]
        if seen is not None and occupied is not None:
            sl = (slice(max(0, r0 - k), r0 + k + 1), slice(max(0, c0 - k), c0 + k + 1))
            if seen[sl].mean() >= st.join_seen and occupied[sl].mean() <= st.join_empty:
                continue  # in clear view with nothing there: a piece of a neighbour, not a tree
        seeds.append([(spec.xmin + (c0 + 0.5) * spec.cell, spec.ymax - (r0 + 0.5) * spec.cell)])
    lab = (
        grow_from_seeds(canopy_mask & (tops_lab > 0 if n else canopy_mask), chm, seeds)
        if seeds
        else np.zeros(spec.shape, np.int64)
    )
    height = ro.per_label(lab, len(seeds), chm.values, "max") if seeds else np.zeros(1)
    good = np.isfinite(height) & (np.nan_to_num(height) >= units.z_to_crs(st.min_height_m))
    good[0] = False
    new = np.zeros(len(seeds) + 1, np.int64)
    new[good] = np.arange(1, good.sum() + 1)
    return new[lab], int(good.sum())


def split_crown(mask: np.ndarray, ctx: TreeContext, gts: list, parts: int | None = None, seeds: list | None = None):
    """Labels 1..k (k ≥ 2) splitting one crown, or None when no split could be found.

    With seeds (points a person placed), each cell goes to its nearest point. Otherwise, bottom-up:
    separate trees at the ground under it (each thick enough for the canopy), when there are two or
    more (and as many as `parts`, if given); failing that, treetops looked for inside the crown with
    smaller and smaller windows until there are at least `parts` (or 2)."""
    spec, units, st = ctx.spec, ctx.units, ctx.settings
    if seeds and len(seeds) >= 2:
        return grow_from_seeds(mask, ctx.chm, [[tuple(p)] for p in seeds])
    height = float(np.nanmax(np.where(mask, ctx.chm.values, np.nan))) if mask.any() else float("nan")
    found = []
    for g in gts:
        r, c = cell_of(spec, g["x"], g["y"])
        if r >= 0 and mask[r, c] and holds_canopy(g, height, st):
            found.append(g)
    if len(found) >= 2 and (not parts or parts == len(found)):
        return grow_from_seeds(
            mask, ctx.chm, [[(g["x"], g["y"])] + [(t["x"], t["y"]) for t in g["stems"]] for g in found]
        )
    want = max(2, parts or 2)
    inside = Grid(spec, np.where(mask, ctx.chm.values, np.nan))
    for factor in (0.7, 0.5, 0.35, 0.25):
        st2 = replace(st, split=st.split * factor)
        rows, cols, smooth = find_tops(inside, units, st2)
        keep = mask[rows, cols] if len(rows) else np.zeros(0, bool)
        rows, cols = rows[keep], cols[keep]
        if len(rows) >= want:
            if parts:
                rows, cols = rows[:parts], cols[:parts]
            lab = grow_crowns(np.where(mask, smooth, np.nan), rows, cols, spec, units, st2)
            return fill_nearest(np.where(mask, lab, 0), mask)
    return None


# ---------------------------------------------------------------------------- edits


def tree_at(grid: np.ndarray, understory: dict, spec, x: float, y: float, tol: float) -> int:
    """The tree at a point: the crown it falls in, else an understory tree within tol, else 0."""
    r, c = cell_of(spec, x, y)
    if r >= 0 and grid[r, c] > 0:
        return int(grid[r, c])
    best, best_d = 0, tol
    for tid, s in understory.items():
        d = np.hypot(s["x"] - x, s["y"] - y)
        if d <= best_d:
            best, best_d = tid, d
    return best


def apply_edits(grid: np.ndarray, understory: dict, edits: list, ctx: TreeContext, gts: list, next_id: int) -> tuple:
    """Apply a person's edits in order. Each edit names its trees by where they were (so it still
    applies when a re-run renumbers or reshapes them). Returns (grid, understory, edited, notes):
    edited is {tree_id: "merged" | "split"}."""
    spec, units = ctx.spec, ctx.units
    tol = units.to_crs(ctx.settings.same_tree_m)
    edited: dict = {}
    done, failed = 0, []
    grid = grid.copy()
    understory = dict(understory)
    disc = max(1, int(round(units.to_crs(2 * FT) / spec.cell)))
    for e in edits:
        ids = []
        for x, y in e.get("points", []):
            tid = tree_at(grid, understory, spec, x, y, tol)
            if tid and tid not in ids:
                ids.append(tid)
        if e["kind"] == "merge":
            if len(ids) < 2:
                failed.append("a merge (its trees are already one, or weren't found where they were)")
                continue
            crowns = [t for t in ids if t not in understory]
            target = min(crowns) if crowns else min(ids)
            for t in ids:
                if t == target:
                    continue
                if t in understory:
                    s = understory.pop(t)
                    r, c = cell_of(spec, s["x"], s["y"])
                    if r >= 0:
                        sl = (slice(max(0, r - disc), r + disc + 1), slice(max(0, c - disc), c + disc + 1))
                        grid[sl] = np.where(grid[sl] == 0, target, grid[sl])
                else:
                    grid[grid == t] = target
            if target in understory:  # merging only understory trees: give them a crown disc
                s = understory.pop(target)
                r, c = cell_of(spec, s["x"], s["y"])
                sl = (slice(max(0, r - disc), r + disc + 1), slice(max(0, c - disc), c + disc + 1))
                grid[sl] = np.where(grid[sl] == 0, target, grid[sl])
            for t in ids:
                edited.pop(t, None)
            edited[target] = "merged"
            done += 1
        elif e["kind"] == "split":
            if not ids or ids[0] in understory:
                failed.append("a reassess (no crown found where the tree was)")
                continue
            tid = ids[0]
            mask = grid == tid
            parts = split_crown(mask, ctx, gts, e.get("parts"), e.get("seeds"))
            if parts is None or parts.max() < 2:
                failed.append(f"a reassess of tree {tid} (no separate trees could be found in its crown)")
                continue
            px, py = e["points"][0]
            r, c = cell_of(spec, px, py)
            keep_k = int(parts[r, c]) if r >= 0 and parts[r, c] > 0 else 1
            for k in range(1, int(parts.max()) + 1):
                cells = parts == k
                if not cells.any():
                    continue
                new = tid if k == keep_k else next_id
                if k != keep_k:
                    next_id += 1
                grid[cells] = new
                edited[new] = "split"
            done += 1
    notes = []
    if done:
        notes.append(f"{done} of your tree edits applied.")
    for f in failed:
        notes.append(f"Couldn't apply {f}.")
    return grid, understory, edited, notes


# ---------------------------------------------------------------------------- records


# ---------------------------------------------------------------------------- records


def understory_height(chm: Grid, x: float, y: float, units: CrsUnits) -> float:
    """Highest canopy within 1.5 m of a lone trunk."""
    spec = chm.spec
    rad = max(1, int(round(units.to_crs(1.5) / spec.cell)))
    r, c = cell_of(spec, x, y)
    if r < 0:
        return float("nan")
    win = chm.values[max(0, r - rad) : r + rad + 1, max(0, c - rad) : c + rad + 1]
    return float(np.nanmax(win)) if np.isfinite(win).any() else float("nan")


def _set_roles(gt: dict, role: str, tid: int):
    for b in gt["bases"]:
        b["role"], b["tree_id"] = ("base" if role == "trunk" else role), tid
    for s in gt["stems"]:
        s["role"], s["tree_id"] = role, tid


def build_trees(grid: np.ndarray, understory: dict, ctx: TreeContext, gts: list, edited: dict | None = None) -> Trees:
    """Tree records from a grid of crowns (values = tree IDs), the trees at the ground, and the
    understory trees {id: tree at the ground}."""
    spec, units, st = ctx.spec, ctx.units, ctx.settings
    edited = edited or {}
    grid = grid.astype(np.int64)
    nmax = int(max(grid.max(initial=0), max(understory, default=0)))
    present = np.unique(grid[grid > 0])
    m = crown_measures(grid, nmax, ctx.chm, ctx.state_top, ctx.low, units, st) if len(present) else None
    under_ids = {id(g) for g in understory.values()}
    owners: dict = {}
    for gt in gts:
        if id(gt) in under_ids:
            continue
        r, c = cell_of(spec, gt["x"], gt["y"])
        tid = int(grid[r, c]) if r >= 0 else 0
        if tid and holds_canopy(gt, m["height"][tid], st):
            owners.setdefault(tid, []).append(gt)
            _set_roles(gt, "trunk", tid)
        elif tid:
            _set_roles(gt, "under crown", tid)
        else:
            for part in gt["bases"] + gt["stems"]:
                part["tree_id"] = 0
                if part.get("role") not in ("too short", "at building"):
                    part["role"] = "not under a tree"
    records = []

    def trunk_fields(group: list) -> dict:
        main = max(group, key=lambda g: g["thick"])
        stems_all = [t for g in group for t in g["stems"]]
        base = main["base"]
        dbh = float(np.sqrt(sum(t["dbh"] ** 2 for t in stems_all))) if stems_all else None
        best = max(stems_all, key=lambda t: t["dbh"]) if stems_all else None
        return {
            "x": main["x"],
            "y": main["y"],
            "dbh": _r(dbh, 3) if dbh else None,
            "dbh_height": _r(ctx.dbh_height) if stems_all else None,
            "dbh_fit": best["dbh_fit"] if best else None,
            "base_diameter": _r(base["dbh"], 3) if base else None,
            "base_height": _r(ctx.base_height) if base else None,
            "trunk_count": max(len(stems_all), len(group)),
            "trunk_found": "stem",
        }

    for tid in present:
        tid = int(tid)
        group = owners.get(tid, [])
        if group:
            tf = trunk_fields(group)
        else:
            tf = {
                "x": spec.xmin + (m["top_c"][tid] + 0.5) * spec.cell,
                "y": spec.ymax - (m["top_r"][tid] + 0.5) * spec.cell,
                "dbh": None,
                "dbh_height": None,
                "dbh_fit": None,
                "base_diameter": None,
                "base_height": None,
                "trunk_count": 0,
                "trunk_found": "under_top",
            }
        conf = 1.0 if tid in edited else float(m["confidence"][tid])
        records.append(
            {
                "tree_id": tid,
                **tf,
                "height": _r(m["height"][tid]),
                "canopy_width": _r(m["width"][tid]),
                "canopy_width_max": _r(m["wmax"][tid]),
                "canopy_width_min": _r(m["wmin"][tid]),
                "crown_base": _r(m["base"][tid]),
                "confidence": round(float(np.clip(conf, 0, 1)), 2),
                "understory": 0,
                "edited": edited.get(tid),
                "source": ctx.sources,
            }
        )
    idgrid = grid.astype(float)
    disc = max(1, int(round(units.to_crs(2 * FT) / spec.cell)))
    for tid, gt in sorted(understory.items()):
        hgt = understory_height(ctx.chm, gt["x"], gt["y"], units)
        _set_roles(gt, "understory tree", tid)
        tf = trunk_fields([gt])
        records.append(
            {
                "tree_id": tid,
                **tf,
                "height": _r(hgt),
                "canopy_width": None,
                "canopy_width_max": None,
                "canopy_width_min": None,
                "crown_base": None,
                "confidence": 1.0 if tid in edited else round(0.5 * gt["fit"], 2),
                "understory": 1,
                "edited": edited.get(tid),
                "source": ctx.sources,
            }
        )
        r, c = cell_of(spec, gt["x"], gt["y"])
        if r >= 0:
            sl = (slice(max(0, r - disc), r + disc + 1), slice(max(0, c - disc), c + disc + 1))
            idgrid[sl] = np.where(idgrid[sl] == 0, tid, idgrid[sl])
    for rec in records:
        rec["ground_z"] = _sample(ctx.ground, rec["x"], rec["y"])
    shapes = ro.polygons(grid, spec, simplify=spec.cell * 0.5) if len(present) else {}
    parts = [p for g in gts for p in g["bases"] + g["stems"]]
    counts = {
        "trees": len(records),
        "with_trunk": sum(1 for r in records if r["trunk_found"] == "stem"),
        "with_base": sum(1 for r in records if r["base_diameter"] is not None),
        "multi_stem": sum(1 for r in records if r["trunk_count"] > 1),
        "understory": sum(1 for r in records if r["understory"]),
        "low_confidence": sum(1 for r in records if r["confidence"] < 0.5),
        "under_crown": sum(1 for g in gts if g["stems"] and g["stems"][0].get("role") == "under crown")
        + sum(1 for g in gts if not g["stems"] and g["bases"] and g["bases"][0].get("role") == "under crown"),
    }
    return Trees(records, shapes, parts, Grid(spec, idgrid), Grid(spec, grid.astype(float)), [], counts)


# ---------------------------------------------------------------------------- the whole lift


def find_trees(
    chm: Grid,
    ground: Grid,
    units: CrsUnits,
    settings: TreeSettings | None = None,
    state_top: Grid | None = None,
    low: Grid | None = None,
    stems: list | None = None,
    previous: list | None = None,
    sources: str = "",
    dbh_height: float | None = None,
    buildings: Grid | None = None,
    edits: list | None = None,
    seen: np.ndarray | None = None,
    occupied: np.ndarray | None = None,
    base_height: float | None = None,
    around: Around | None = None,
) -> Trees:
    """Trees on the canopy model, with the trees at the ground (bases and trunks from
    `stems.find_stems`) matched to crowns bottom-up, IDs kept from the previous run, and a person's
    edits re-applied. seen: where the dense scan sees the ground; occupied: where it has points
    1–3 ft above the ground (both boolean grids; without them crowns aren't joined). around: the canopy past a
    boundary's line; a crown whose top is out there, with no trunk inside, is drawn but isn't a tree."""
    st = settings or TreeSettings()
    spec = chm.spec
    ctx = TreeContext(chm, ground, units, st, state_top, low, sources, dbh_height, base_height)
    notes: list = []
    stems = [dict(s) for s in (stems or [])]
    for s in stems:
        s.pop("role", None)
        s.pop("tree_id", None)
    if not st.use_bases:
        stems = [s for s in stems if s.get("kind") != "base"]
    method = (st.method or "B").upper()
    if method not in ("A", "B", "C"):
        raise ValueError(f"Unknown tree method {st.method!r}: use A, B or C.")
    from_outside = np.zeros(spec.shape, bool)
    if around is not None and method != "C":
        lab, n, beyond = segment_past(around, spec.shape, units, st)
        from_outside = np.isin(lab, list(beyond))
    else:
        lab, n = segment(chm, units, st)
    at_b = drop_stems_at_buildings(stems, buildings, units)
    if at_b:
        notes.append(
            f"{at_b} trunk-like shapes at or next to buildings were left out (posts, columns or downspouts?)."
        )
    gts = ground_trees(stems, units, st)
    if method == "C":
        lab, n = seeded_crowns(chm, gts, seen, occupied, units, st)
        notes.append("Tree method C: every trunk grows its own crown over the canopy.")
        joined = 0
    elif method == "A":
        notes.append("Tree method A: crowns from treetops only (trunks measured, not used to shape crowns).")
        joined = 0
    else:
        lab, joined = join_trunkless(lab, n, gts, chm, seen, occupied, units, st)
    if joined:
        notes.append(
            f"{joined} crown pieces with no trunk under them, where the ground-based scan sees the ground clearly, "
            "joined the neighbouring crown whose trunk they grow from (one trunk at the ground, one tree)."
        )
    if joined:  # renumber 1..n
        uniq = np.unique(lab[lab > 0])
        remap = np.zeros(int(lab.max()) + 1, np.int64)
        remap[uniq] = np.arange(1, len(uniq) + 1)
        lab, n = remap[lab], len(uniq)
    split = 0
    if method == "B":
        lab, n, split = split_by_trunks(lab, n, gts, chm, units, st)
    if split:
        notes.append(
            f"{split} crowns stood over two or more separate trees at the ground (each thick enough for the "
            "canopy); each was split between them."
        )
    # Where each crown's tree stands (for keeping IDs): its thickest tree at the ground, else under its top.
    height = ro.per_label(lab, n, chm.values, "max") if n else np.zeros(1)
    tr, tc = tops_of(lab, n, chm.values) if n else (np.zeros(1, int), np.zeros(1, int))
    thickest: dict = {}
    for crown, members in _gts_by_crown(lab, gts, spec).items():
        hold = [g for g in members if holds_canopy(g, height[crown], st)]
        if hold:
            thickest[crown] = max(hold, key=lambda g: g["thick"])
    outside = []
    if from_outside.any():  # crowns of trees that stand outside the boundary: drawn, not counted (Fen 261219)
        share = np.bincount(lab.ravel(), from_outside.ravel().astype(float), n + 1) / np.maximum(
            np.bincount(lab.ravel(), minlength=n + 1), 1
        )
        drop = {i for i in range(1, n + 1) if share[i] > 0.5 and i not in thickest}
        shapes = ro.polygons(np.where(np.isin(lab, list(drop)), lab, 0), spec, simplify=spec.cell * 0.5)
        sizes = np.bincount(lab.ravel(), minlength=n + 1)
        least = units.to_crs(3 * FT) ** 2 / spec.cell**2  # a sliver under 3 × 3 ft isn't drawn
        outside = [shapes[i] for i in sorted(drop) if i in shapes and sizes[i] >= least]
        stay = [0] + [i for i in range(1, n + 1) if i not in drop]
        new = np.zeros(n + 1, np.int64)
        new[stay] = np.arange(len(stay))
        lab, n = new[lab], len(stay) - 1
        height, tr, tc = height[stay], tr[stay], tc[stay]
        thickest = {int(new[i]): g for i, g in thickest.items()}
        if outside:
            notes.append(
                f"{len(outside)} crowns reach in from trees standing outside the boundary: drawn in their own layer "
                "(crowns_outside), not counted as trees."
            )
    xy = []
    for i in range(1, n + 1):
        if i in thickest:
            xy.append((thickest[i]["x"], thickest[i]["y"]))
        else:
            xy.append((spec.xmin + (tc[i] + 0.5) * spec.cell, spec.ymax - (tr[i] + 0.5) * spec.cell))
    # Understory: trees at the ground with no crown above them, and something above them.
    lone, short = [], 0
    hmin_u = units.z_to_crs(st.understory_min_m)
    for gt in gts:
        r, c = cell_of(spec, gt["x"], gt["y"])
        if r >= 0 and lab[r, c] == 0:
            h = understory_height(chm, gt["x"], gt["y"], units)
            if np.isfinite(h) and h >= hmin_u:
                lone.append(gt)
            else:
                for part in gt["bases"] + gt["stems"]:
                    part["role"] = "too short"
                short += 1
    if short:
        notes.append(
            f"{short} trunk-like shapes with nothing above them taller than {hmin_u:.0f} {units.vertical.short} "
            "were not recorded as trees (posts, stumps, or poles?)."
        )
    xy += [(g["x"], g["y"]) for g in lone]
    ids, kept = assign_ids(
        np.asarray(xy, dtype=np.float64).reshape(-1, 2), previous or [], units.to_crs(st.same_tree_m)
    )
    if previous:
        notes.append(f"{kept} trees kept their numbers from the last run; {len(ids) - kept} are new.")
    crown_to_id = np.zeros(n + 1, np.int64)
    crown_to_id[1:] = ids[:n]
    grid = crown_to_id[lab]
    understory = {int(t): g for t, g in zip(ids[n:], lone)}
    edited: dict = {}
    if edits:
        next_id = int(max([int(ids.max(initial=0))] + [i for _, _, i in (previous or [])])) + 1
        grid, understory, edited, enotes = apply_edits(grid, understory, edits, ctx, gts, next_id)
        notes += enotes
    trees = build_trees(grid, understory, ctx, gts, edited)
    trees.notes = notes
    trees.outside = outside
    if trees.counts["under_crown"]:
        trees.notes.append(
            f"{trees.counts['under_crown']} thin stems stand under bigger trees' crowns (saplings, low branches or "
            "shrub stems): they are in the stems layer, not counted as trees."
        )
    return trees


def _r(v, nd: int = 2):
    return None if v is None or not np.isfinite(v) else round(float(v), nd)


def _sample(g: Grid, x: float, y: float):
    r, c = g.spec.index(np.array([x]), np.array([y]))
    if r[0] < 0:
        return None
    return _r(g.values[r[0], c[0]])
