"""Trees traced from the trunk up, in the ground-based scan (Fen 2026-12-06).

In elevation a trunk is obvious: a column of round slices rising from the ground. This follows it:

1. **Rings**: every 1 ft slice of the scan (1 to 40 ft up) is cut into small clusters; a round
   one is a trunk's cross-section (a circle fitted to it).
2. **Chains**: each trunk is followed upward slice by slice, predicting where it goes next from
   its lean (trees lean; up to 40°), never jumping sideways onto a neighbour; where vines or
   branches hide it, a circle of the trunk's own size is looked for where it is heading; pieces
   broken by foliage that line up are joined.
3. **Judging**: a trunk reaches down to the ground, rises at least 8 ft, leans no more than 40°,
   doesn't wander or get wider going up, and is at least the smallest DBH (2 in by default).
   Stems that are plainly from the ground but short, or wider going up (vines), are kept too,
   marked less sure, so a neighbour's crown can't swallow them.
4. **Trees**: one trunk at the ground is one tree. Two stems are one multi-stem tree only where the
   scan shows the trunk they grow from: a ring at or below their bases around both, no wider than
   the two together (a trunk going down is never wider than the stems above it added up; brush
   between two trees is not a trunk; Fen 2026-12-06). Stems starting higher up, at a trunk, are its
   forks.
5. **Widths**: each tree's stems are measured again as whole trunks, none wider than below (`taper.py`).

Plain functions on arrays; every length in the CRS's units (the settings are in feet and converted).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass

import numpy as np

from .pipelines import FT
from .stems import robust_circle

RULES = 8  # bumped whenever the tracing rules change, so runs from before trace again (cache keys)


@dataclass(frozen=True)
class TraceSettings:
    """Lengths in feet here (converted to the CRS's units when used)."""

    bottom_ft: float = 1.0  # the lowest slice
    top_ft: float = 40.0  # the highest slice
    slice_ft: float = 1.0  # between slices
    half_ft: float = 0.25  # each slice is this thick either side
    cell_ft: float = 0.1  # clusters are found on a grid this fine
    max_cluster_ft: float = 4.5  # a cluster wider than this isn't one trunk (a shrub, a wall, foliage)
    min_points: int = 12
    r_min_ft: float = 0.04
    r_max_ft: float = 2.5
    max_gap_ft: float = 4.0  # a trunk may be hidden this far between rings
    max_lean_deg: float = 40.0
    join_gap_ft: float = 10.0  # pieces of a trunk broken by foliage this far apart are joined
    min_span_ft: float = 8.0  # a trunk rises at least this far
    loose_span_ft: float = 5.0  # a less sure stem at least this far
    max_base_ft: float = 6.0  # a trunk reaches down to this near the ground
    min_dbh_in: float = 2.0  # thinner isn't a tree (Fen 2026-12-06: a setting)
    dbh_ft: float = 4.5
    low_fork_span_ft: float = 3.0  # a wide trunk that divides low still shows this much single trunk
    low_fork_base_ft: float = 2.5  # ... starting this near the ground
    low_fork_dbh_in: float = 8.0  # ... and at least this wide
    stack_gap_ft: float = 6.0  # pieces of a trunk seen between leaves are stacked across gaps this tall
    stack_min_rings: int = 5  # ... and a stack is judged as a trunk only with this many rings
    brief_min_rings: int = 3  # a small stem seen only briefly is kept with this many round slices,
    brief_max_base_ft: float = 8.0  # ... starting this near the ground,
    brief_dbh_in: tuple = (3.0, 12.0)  # ... and this thick (bigger rings this short were mostly not trunks)
    flare_ft: float = 3.0  # the root flare: rings this far above the lowest may be wider
    taper_jump: float = 1.25  # a ring wider than this times the narrowest below it is off the trunk
    taper_slack_in: float = 1.0  # plus this much across (inches), for noise

    def as_dict(self) -> dict:
        """For the run's record and cache keys."""
        return asdict(self)


def _usable(r) -> bool:
    """A ring round and complete enough to trust: most points on the circle, few inside, a good arc."""
    return r[4] >= 0.5 and r[6] <= 0.2 and r[5] >= 0.12


# ---------------------------------------------------------------------------- 1. rings


def find_rings(x, y, h, units, st: TraceSettings, progress=None) -> np.ndarray:
    """Rings in every slice: rows (level, cx, cy, r, on, arc, inside, extent, n). x, y in the CRS's
    units, h height above ground in its vertical units."""
    from scipy import ndimage as ndi

    f, fz = units.to_crs(FT), units.z_to_crs(FT)
    cell, big = st.cell_ft * f, st.max_cluster_ft * f
    rmin, rmax = st.r_min_ft * f, st.r_max_ft * f
    tile, pad = 200 * f, 6 * f
    levels = np.arange(st.bottom_ft, st.top_ft + 1e-6, st.slice_ft) * fz
    rings = []
    for k, lvl in enumerate(levels):
        if progress:
            progress(k / len(levels), f"slice {lvl / fz:.0f} ft of {levels[-1] / fz:.0f}")
        m = np.abs(h - lvl) <= st.half_ft * fz
        px, py = x[m], y[m]
        if len(px) < st.min_points:
            continue
        for tx in np.arange(px.min(), px.max() + 1e-9, tile):
            for ty in np.arange(py.min(), py.max() + 1e-9, tile):
                w = (px >= tx - pad) & (px < tx + tile + pad) & (py >= ty - pad) & (py < ty + tile + pad)
                if w.sum() < st.min_points:
                    continue
                qx, qy = px[w], py[w]
                i = ((qx - (tx - pad)) / cell).astype(np.int32)
                j = ((qy - (ty - pad)) / cell).astype(np.int32)
                occ = np.zeros((j.max() + 1, i.max() + 1), bool)
                occ[j, i] = True
                lab, n = ndi.label(ndi.binary_dilation(occ, iterations=1), structure=np.ones((3, 3)))
                pl = lab[j, i]
                order = np.argsort(pl)
                starts = np.searchsorted(pl[order], np.arange(1, n + 2))
                for kk, sl in enumerate(ndi.find_objects(lab), start=1):
                    if sl is None:
                        continue
                    ext = max(sl[0].stop - sl[0].start, sl[1].stop - sl[1].start) * cell
                    idx = order[starts[kk - 1] : starts[kk]]
                    if len(idx) < st.min_points or ext > big:
                        continue
                    fit = robust_circle(qx[idx], qy[idx], units)
                    if fit is None:
                        continue
                    cx, cy, rr = fit[0], fit[1], fit[2]
                    if not np.isfinite(rr) or rr > rmax or rr < rmin:
                        continue
                    if not (tx <= cx < tx + tile and ty <= cy < ty + tile):  # each ring once: in its own tile
                        continue
                    d = np.hypot(qx[idx] - cx, qy[idx] - cy)
                    on = np.abs(d - rr) < max(0.05 * f, 0.2 * rr)
                    ang = np.arctan2(qy[idx][on] - cy, qx[idx][on] - cx)
                    arc = len(np.unique(np.floor((ang + np.pi) / (np.pi / 12)))) / 24
                    rings.append((lvl, cx, cy, rr, on.mean(), arc, (d < 0.6 * rr).mean(), ext, len(idx)))
    return np.array(rings) if rings else np.zeros((0, 9))


# ---------------------------------------------------------------------------- 2. chains


class _Slices:
    """Each slice's points, indexed by 2 ft squares (for looking where a hidden trunk goes)."""

    def __init__(self, x, y, h, levels, half, sq):
        self.sq, self.by = sq, {}
        for lvl in levels:
            m = np.abs(h - lvl) <= half
            key = np.floor(x[m] / sq).astype(np.int64) * 1_000_003 + np.floor(y[m] / sq).astype(np.int64)
            o = np.argsort(key)
            self.by[lvl] = (x[m][o], y[m][o], key[o])

    def near(self, lvl, cx, cy, rad):
        x, y, key = self.by[lvl]
        out = []
        for bx in range(int(np.floor((cx - rad) / self.sq)), int(np.floor((cx + rad) / self.sq)) + 1):
            for by in range(int(np.floor((cy - rad) / self.sq)), int(np.floor((cy + rad) / self.sq)) + 1):
                k = bx * 1_000_003 + by
                a, b = np.searchsorted(key, [k, k + 1])
                out.append(np.arange(a, b))
        idx = np.concatenate(out) if out else np.zeros(0, int)
        d = np.hypot(x[idx] - cx, y[idx] - cy)
        idx = idx[d < rad]
        return x[idx], y[idx]


def _fit_line(rs):
    rs = np.asarray(rs)
    A = np.c_[np.ones(len(rs)), rs[:, 0]]
    cx, *_ = np.linalg.lstsq(A, rs[:, 1], rcond=None)
    cy, *_ = np.linalg.lstsq(A, rs[:, 2], rcond=None)
    return cx, cy


def follow(R: np.ndarray, x, y, h, units, st: TraceSettings, progress=None) -> list:
    """Chains of rings, each one trunk (or a piece of one) followed upward. Returns
    [[ring, ...], ...] with each ring (level, cx, cy, r, on, arc, inside, extent, n, guided)."""
    f, fz = units.to_crs(FT), units.z_to_crs(FT)
    k = f / fz  # horizontal units per vertical unit
    max_gap, join_gap = st.max_gap_ft * fz, st.join_gap_ft * fz
    max_lean = np.tan(np.radians(st.max_lean_deg)) * k
    levels = np.unique(R[:, 0]) if len(R) else []
    sl = _Slices(x, y, h, levels, st.half_ft * fz, 2 * f)

    def predict(rings, lvl):
        rs = np.array(rings[-6:])
        if len(rs) == 1:
            return rs[0, 1:3]
        cx, cy = _fit_line(rs)
        s = np.array([cx[1], cy[1]])
        n = np.hypot(*s)
        if n > max_lean:
            s = s / n * max_lean
        last = rs[-1]
        return np.array([last[1] + s[0] * (lvl - last[0]), last[2] + s[1] * (lvl - last[0])])

    def guided(lvl, p, rmed):
        gx, gy = sl.near(lvl, p[0], p[1], 1.6 * rmed + 0.3 * f)
        if len(gx) < 10:
            return None
        fit = robust_circle(gx, gy, units)
        if fit is None:
            return None
        cx, cy, r = fit[0], fit[1], fit[2]
        if not np.isfinite(r) or not (0.75 < r / rmed < 1.3):
            return None
        d = np.hypot(gx - cx, gy - cy)
        on = np.abs(d - r) < max(0.05 * f, 0.2 * r)
        if on.mean() < 0.5:
            return None
        ang = np.arctan2(gy[on] - cy, gx[on] - cx)
        arc = len(np.unique(np.floor((ang + np.pi) / (np.pi / 12)))) / 24
        return [lvl, cx, cy, r, float(on.mean()), arc, float((d < 0.6 * r).mean()), 2 * r, len(gx), 1.0]

    chains: list = []
    for li, lvl in enumerate(levels):
        if progress:
            progress(li / len(levels), f"Following trunks up: {lvl / fz:.0f} ft")
        idx = np.flatnonzero(R[:, 0] == lvl)
        act = [c for c in chains if lvl - c[-1][0] <= max_gap]
        pairs = []
        for ci, ch in enumerate(act):
            p = predict(ch, lvl)
            last = ch[-1]
            gap = lvl - last[0]
            rmed = float(np.median([r[3] for r in ch[-5:]]))
            d = np.hypot(R[idx, 1] - p[0], R[idx, 2] - p[1])
            tol = 0.25 * f + 0.6 * rmed + 0.12 * gap * k
            ratio = R[idx, 3] / rmed
            ok = (d < tol) & (ratio > 0.55) & (ratio < 1.6)
            if len(ch) >= 4:  # an established trunk doesn't jump sideways onto a neighbour
                sx, sy = _fit_line(ch[-6:])
                step = np.c_[(R[idx, 1] - last[1]) / gap, (R[idx, 2] - last[2]) / gap]
                ok &= np.hypot(step[:, 0] - sx[1], step[:, 1] - sy[1]) < 0.35 * k + 0.3 * rmed / gap
            for kk in np.flatnonzero(ok):
                pairs.append((d[kk] / tol, ci, idx[kk]))
        used_c, used_r = set(), set()
        for _score, ci, ri in sorted(pairs):
            if ri in used_r or ci in used_c:
                continue
            act[ci].append([*R[ri], 0.0])
            used_c.add(ci)
            used_r.add(ri)
        for ci, ch in enumerate(act):  # trunks with no ring here: look where they are heading
            if ci in used_c or len(ch) < 3:
                continue
            rmed = float(np.median([r[3] for r in ch[-5:]]))
            p = predict(ch, lvl)
            g = guided(lvl, p, rmed)
            if g is not None and np.hypot(g[1] - p[0], g[2] - p[1]) < 0.25 * f + 0.5 * rmed:
                ch.append(g)
        for ri in idx:
            if ri not in used_r:
                chains.append([[*R[ri], 0.0]])
    # pieces of one trunk broken by foliage, joined
    long_ = sorted([c for c in chains if len(c) >= 3], key=lambda c: c[0][0])
    dead = set()
    # each chain's bottom (level, x, y) and the median radius of its first rings, worked out once
    bots = np.array([[c[0][0], c[0][1], c[0][2], np.median([r[3] for r in c[:5]])] for c in long_]).reshape(-1, 4)
    alive = np.ones(len(long_), bool)
    joined = True
    while joined:
        joined = False
        for ai, a in enumerate(long_):
            if ai in dead:
                continue
            ra = np.array(a)
            top = ra[-1, 0]
            cxa, cya = _fit_line(a[-6:])
            rmed = np.median(ra[-5:, 3])
            gap = bots[:, 0] - top
            cand = alive & (gap > 0) & (gap <= join_gap)
            cand[ai] = False
            if not cand.any():
                continue
            bot = bots[:, 0]
            d = np.hypot(bots[:, 1] - (cxa[0] + cxa[1] * bot), bots[:, 2] - (cya[0] + cya[1] * bot))
            ratio = bots[:, 3] / rmed
            cand &= (d < 0.4 * f + 0.6 * rmed + 0.05 * gap * k) & (ratio > 0.5) & (ratio < 1.4)
            if cand.any():
                bi = int(np.flatnonzero(cand)[np.argmin(d[cand])])
                a += long_[bi]
                dead.add(bi)
                alive[bi] = False
                joined = True
    kept = [c for i, c in enumerate(long_) if i not in dead]
    return kept + [c for c in chains if len(c) < 3]


def trunk_part(rings) -> list:
    """The chain up to where it stops being one trunk (two rings in a row far from its size: it
    entered the crown or forked)."""
    out = list(rings[:3])
    bad = 0
    for r in rings[3:]:
        ref = float(np.median([q[3] for q in out[-6:]]))
        if 0.7 < r[3] / ref < 1.4:
            out.append(r)
            bad = 0
        else:
            bad += 1
            if bad >= 2:
                break
    return out


# ---------------------------------------------------------------------------- 3. judging


def taper_rings(rs: np.ndarray, units, st: TraceSettings) -> np.ndarray:
    """Which rings keep to the trunk's taper. A trunk narrows going up, or divides; a ring much wider
    than the narrowest ring below it has taken in brush, a branch or a neighbouring stem (Fen's
    reviews, rounds 4 to 6). The root flare (the first few feet) may be wider. Returns a mask."""
    f, fz = units.to_crs(FT), units.z_to_crs(FT)
    keep = np.ones(len(rs), bool)
    low = np.inf
    for i, r in enumerate(rs):
        above_flare = r[0] - rs[0, 0] > st.flare_ft * fz
        if above_flare and r[3] > low * st.taper_jump + st.taper_slack_in / 24 * f:
            keep[i] = False
        else:
            low = min(low, r[3])
    return keep


def judge(rings, units, st: TraceSettings) -> dict:
    """Is the chain a trunk from the ground? Returns its measures and trunk (bool), loose (bool:
    plainly a stem from the ground but short or wider going up) and why (when not)."""
    f, fz = units.to_crs(FT), units.z_to_crs(FT)
    k = f / fz
    rings = trunk_part(rings)
    rs = np.array(rings)
    us = np.array([_usable(r) for r in rs])
    span = rs[-1, 0] - rs[0, 0]
    out = dict(
        base_h=float(rs[0, 0]),
        top_h=float(rs[-1, 0]),
        span=float(span),
        n=len(rs),
        usable=int(us.sum()),
        guided=int(rs[:, 9].sum()),
        trunk=False,
        loose=False,
    )
    if len(rs) < 5 or us.sum() < 4:
        return dict(out, why="too few rings")
    cx, cy = _fit_line(rings)
    A = np.c_[np.ones(len(rs)), rs[:, 0]]
    res = np.hypot(rs[:, 1] - A @ cx, rs[:, 2] - A @ cy)
    lean = float(np.degrees(np.arctan(np.hypot(cx[1], cy[1]) / k)))
    ru = rs[us]
    tapers = taper_rings(ru, units, st)  # Fen, rounds 4-6: a trunk only narrows going up (or forks)
    if tapers.sum() >= 3:
        ru = ru[tapers]
    at = st.dbh_ft * fz
    near = ru[np.abs(ru[:, 0] - at) <= 1.5 * fz]
    Ar = np.c_[np.ones(len(ru)), ru[:, 0]]
    cr, *_ = np.linalg.lstsq(Ar, ru[:, 3], rcond=None)
    r45 = (
        float(np.median(near[:, 3]))
        if len(near) >= 2
        else float(np.clip(cr[0] + cr[1] * at, ru[:, 3].min(), ru[:, 3].max()))
    )
    dbh_in = 2 * r45 / f * 12
    wander = float(np.sqrt((res**2).mean()))
    out.update(
        x=float(rs[0, 1]),
        y=float(rs[0, 2]),
        lean=lean,
        wander=wander,
        dbh=2 * r45,
        dbh_in=dbh_in,
        dbh_estimated=bool(len(near) < 2),
        fit=float(np.mean(ru[:, 4])),
        wide_rings=int(len(tapers) - tapers.sum()),
    )
    wider = cr[1] * k > 0.02
    reason = None
    if span < st.min_span_ft * fz:
        reason = f"shorter than {st.min_span_ft:g} ft"
    elif rs[0, 0] > st.max_base_ft * fz:
        reason = "doesn't reach down to the ground"
    elif lean > st.max_lean_deg:
        reason = "leans too much"
    elif wander > 0.4 * f + 0.3 * r45:
        reason = "wanders (a branch or a shrub?)"
    elif wider:
        reason = "gets wider going up"
    elif dbh_in < st.min_dbh_in:
        reason = f"thinner than {st.min_dbh_in:g} in"
    if reason is None:
        return dict(out, trunk=True, why="")
    if (  # Fen 2026-12-06, the big tree: one wide trunk from the ground that divides a few feet up
        reason == f"shorter than {st.min_span_ft:g} ft"
        and span >= st.low_fork_span_ft * fz
        and rs[0, 0] <= st.low_fork_base_ft * fz
        and us.sum() >= 0.8 * len(rs)
        and dbh_in >= st.low_fork_dbh_in
        and lean <= 20
        and wander <= 0.4 * f + 0.3 * r45
    ):
        return dict(out, loose=True, low_fork=True, why="divides low (a short, wide trunk)")
    loose = (
        reason in (f"shorter than {st.min_span_ft:g} ft", "gets wider going up")
        and span >= st.loose_span_ft * fz
        and rs[0, 0] <= st.max_base_ft * fz
        and lean <= st.max_lean_deg
        and wander <= 0.5 * f + 0.3 * r45
        and dbh_in >= st.min_dbh_in
    )
    return dict(out, loose=bool(loose), why=reason)


# ---------------------------------------------------------------------------- 4. trees


def share_trunk_below(a, b, x, y, h, units) -> bool | None:
    """Traced down through the points (Fen: "scan up and down"; graph pathing walks each stem to its root
    the same way): from the lower of two stems' bases down to the ground, slice by slice, do both stems
    stand in one cluster of points that is no wider than the two stems together (plus a little bark and
    flare)? True: one trunk below them. False: they stay apart, or what joins them is wider (brush, a
    shrub, the ground). None: no points to tell. a, b: base rings (level, cx, cy, r)."""
    from scipy import ndimage as ndi

    f, fz = units.to_crs(FT), units.z_to_crs(FT)
    cell = 0.1 * f
    allowed = 1.2 * 2 * (a[3] + b[3]) + 1.0 * f
    mid = np.array([(a[1] + b[1]) / 2, (a[2] + b[2]) / 2])
    reach = np.hypot(a[1] - b[1], a[2] - b[2]) / 2 + max(a[3], b[3]) + 3 * f
    near = np.hypot(x - mid[0], y - mid[1]) < reach
    xs, ys, hs = x[near], y[near], h[near]
    seen = False
    lvl = min(a[0], b[0]) - 0.5 * fz
    while lvl >= 1.0 * fz:
        m = np.abs(hs - lvl) <= 0.25 * fz
        lvl -= 0.5 * fz
        if m.sum() < 10:
            continue
        px, py = xs[m], ys[m]
        x0, y0 = mid[0] - reach, mid[1] - reach
        i = ((px - x0) / cell).astype(int)
        j = ((py - y0) / cell).astype(int)
        n = int(2 * reach / cell) + 2
        ok = (i >= 0) & (j >= 0) & (i < n) & (j < n)
        occ = np.zeros((n, n), bool)
        occ[j[ok], i[ok]] = True
        lab, _k = ndi.label(ndi.binary_dilation(occ, iterations=1), structure=np.ones((3, 3)))

        def at(stem, x0=x0, y0=y0, lab=lab):
            ci, cj = int((stem[1] - x0) / cell), int((stem[2] - y0) / cell)
            rr = int(np.ceil((stem[3] + 0.3 * f) / cell))
            win = lab[max(0, cj - rr) : cj + rr + 1, max(0, ci - rr) : ci + rr + 1]
            vals = win[win > 0]
            return int(np.bincount(vals).argmax()) if len(vals) else 0

        la, lb = at(a), at(b)
        if not la or not lb:
            continue
        seen = True
        if la != lb:
            continue  # apart at this height: look lower
        rows, cols = np.nonzero(lab == la)
        width = max(np.ptp(rows), np.ptp(cols)) * cell
        return bool(width <= allowed)
    return False if seen else None


def group(chains: list, judged: list, R: np.ndarray, units, st: TraceSettings, pts=None) -> list:
    """Trees from the judged chains: [{members, ground_stems, forks, x, y, dbh, dbh_in, dbh_estimated,
    loose, fit}], one per trunk at the ground (or per stems sharing a trunk below them)."""
    f, fz = units.to_crs(FT), units.z_to_crs(FT)
    trunk_part_of = {i: np.array(trunk_part(c)) for i, c in enumerate(chains)}
    full = trunk_part_of  # (each chain up to where it stops being one trunk)
    J = dict(enumerate(judged))
    trunks = [i for i, j in J.items() if j["trunk"] or j["loose"]]
    TS = set(trunks)
    stems = [
        i
        for i, j in J.items()
        if i not in TS
        and len(full[i]) >= 5
        and sum(_usable(r) for r in full[i]) >= 4
        and full[i][-1, 0] - full[i][0, 0] >= 5 * fz
        and full[i][0, 0] > 3 * fz
        and j["why"] == "doesn't reach down to the ground"
    ]
    tree_of = {t: t for t in trunks}
    base = {t: trunk_part_of[t][0] for t in trunks}

    def shared_base(a, b):
        lo = min(a[0], b[0])
        m = (R[:, 0] <= max(a[0], b[0])) & (R[:, 0] >= lo - 3 * fz)
        for r in R[m]:
            if r[4] < 0.5:
                continue
            if (
                np.hypot(r[1] - a[1], r[2] - a[2]) < r[3]
                and np.hypot(r[1] - b[1], r[2] - b[2]) < r[3]
                and max(a[3], b[3]) <= r[3] <= 1.2 * (a[3] + b[3])
            ):
                return True
        return False

    for a in trunks:
        for b in trunks:
            if (
                a < b
                and abs(base[a][0] - base[b][0]) <= 2 * fz
                and np.hypot(base[a][1] - base[b][1], base[a][2] - base[b][2]) < base[a][3] + base[b][3] + 0.4 * f
                and shared_base(base[a], base[b])
            ):
                ra, rb = tree_of[a], tree_of[b]
                for kk, v in list(tree_of.items()):
                    if v == rb:
                        tree_of[kk] = ra
    # Traced down (Fen 2026-12-06: the big tree came out as four trunks): stems that each sit on the same
    # trunk below them are one tree, as long as that trunk is no wider than the stems on it together.
    claims = {}
    good = R[R[:, 4] >= 0.5] if len(R) else R
    for t in trunks:
        b = base[t]
        lv = good[:, 0]
        m = (lv < b[0] - 0.5 * fz) & (lv >= b[0] - 4 * fz)
        m &= np.hypot(good[:, 1] - b[1], good[:, 2] - b[2]) <= good[:, 3] + 0.5 * b[3] + 0.3 * f
        m &= good[:, 3] >= 0.9 * b[3]
        claims[t] = good[m]
    below_groups = {t: {t} for t in trunks}
    for i, a in enumerate(trunks):
        for b_ in trunks[i + 1 :]:
            ca, cb = claims[a], claims[b_]
            if not len(ca) or not len(cb):
                continue
            same = (np.abs(ca[:, None, 0] - cb[None, :, 0]) <= 1.5 * fz) & (
                np.hypot(ca[:, None, 1] - cb[None, :, 1], ca[:, None, 2] - cb[None, :, 2])
                <= 0.5 * np.maximum(ca[:, None, 3], cb[None, :, 3])
            )
            if same.any():
                g = below_groups[a] | below_groups[b_]
                for t in g:
                    below_groups[t] = g
    if pts is not None:  # traced down through the points themselves (a flare or a fork isn't round)
        from scipy.spatial import cKDTree

        px, py, ph = pts
        low = ph <= 8.5 * fz
        px, py, ph = px[low], py[low], ph[low]
        kd = cKDTree(np.c_[px, py]) if len(px) else None
        for i, a in enumerate(trunks):
            for b_ in trunks[i + 1 :]:
                A, B = base[a], base[b_]
                if np.hypot(A[1] - B[1], A[2] - B[2]) > A[3] + B[3] + 3 * f or below_groups[a] is below_groups[b_]:
                    continue
                if max(A[0], B[0]) > 8 * fz:
                    continue
                if kd is None:
                    continue
                reach = np.hypot(A[1] - B[1], A[2] - B[2]) / 2 + max(A[3], B[3]) + 3 * f
                idx = np.array(kd.query_ball_point([(A[1] + B[1]) / 2, (A[2] + B[2]) / 2], reach), int)
                if share_trunk_below(A, B, px[idx], py[idx], ph[idx], units):
                    g = below_groups[a] | below_groups[b_]
                    for t in g:
                        below_groups[t] = g
                        claims[t] = claims[t] if len(claims[t]) else np.array([[A[0], A[1], A[2], 0.0]])
    for g in {id(g): g for g in below_groups.values()}.values():
        if len(g) < 2:
            continue
        widest = max(float(claims[t][:, 3].max()) for t in g)
        if widest > 1.2 * sum(base[t][3] for t in g):  # wider than the stems together: not their trunk
            continue
        root = tree_of[min(g)]
        for t in g:
            rb = tree_of[t]
            for kk, v in list(tree_of.items()):
                if v == rb:
                    tree_of[kk] = root
    # Stems standing on a trunk that divides low are its forks, even when they reach down near the ground.
    on_low = set()
    for lo in [t for t in trunks if J[t].get("low_fork")]:
        top = full[lo][-1]
        for t in trunks:
            if t == lo or t in on_low or J[t].get("low_fork"):
                continue
            b = base[t]
            if -1 * fz <= b[0] - top[0] <= 3 * fz and np.hypot(b[1] - top[1], b[2] - top[2]) <= top[3] + b[3] + 1 * f:
                on_low.add(t)
                rb, root = tree_of[t], tree_of[lo]
                for kk, v in list(tree_of.items()):
                    if v == rb:
                        tree_of[kk] = root
    TS -= on_low
    pool = list(trunks)
    for s in sorted(stems, key=lambda i: full[i][0, 0]):  # forks: a stem starting at a trunk
        b0 = full[s][0]
        best = None
        for t in pool:
            rt = full[t]
            below = rt[(rt[:, 0] <= b0[0]) & (rt[:, 0] >= b0[0] - 4 * fz)]
            if len(below) == 0:
                continue
            r = below[-1]
            d = np.hypot(r[1] - b0[1], r[2] - b0[2])
            if d < r[3] + b0[3] + 1.0 * f and (best is None or d < best[0]):
                best = (d, t)
        if best:
            tree_of[s] = tree_of[best[1]]
            pool.append(s)
    trees: dict = {}
    for c, t in tree_of.items():
        trees.setdefault(t, []).append(c)
    out = []
    for _t, members in sorted(trees.items()):
        ground = [m for m in members if m in TS]
        dbhs = [J[m]["dbh"] for m in ground]
        out.append(
            dict(
                members=members,
                ground_stems=ground,
                forks=len(members) - len(ground),
                x=float(np.mean([trunk_part_of[m][0, 1] for m in ground])),
                y=float(np.mean([trunk_part_of[m][0, 2] for m in ground])),
                dbh=float(np.sqrt(sum(d * d for d in dbhs))),
                dbh_in=float(np.sqrt(sum(J[m]["dbh_in"] ** 2 for m in ground))),
                dbh_estimated=any(J[m]["dbh_estimated"] for m in ground),
                loose=all(not J[m]["trunk"] for m in ground),
                fit=float(np.mean([J[m]["fit"] for m in ground])),
                usable_rings=int(sum(sum(_usable(r) for r in full[m]) for m in members)),
            )
        )
    return out


def stack_pieces(chains: list, judged: list, units, st: TraceSettings) -> list:
    """Fen's review, round 1 (2026-12-07): small trunks in the understory he could plainly see had been
    found as scattered rings, one to three at a time between leaves and twigs, and each piece turned
    down as "too few rings"; the nearest traced tree's crown then grew over them. Here those pieces are
    stacked into columns, bottom up, across gaps (a ring joins the column whose top ring is below it,
    near enough across for the gap and about its size), as one would read a trunk through foliage.
    Rings of trunks already found, and rings beside them, are left out (their branches). Returns the
    stacks as chains, lowest ring first; each is judged like any chain."""
    f, fz = units.to_crs(FT), units.z_to_crs(FT)
    k = f / fz
    gap = st.stack_gap_ft * fz
    kept = [i for i, j in enumerate(judged) if j["trunk"] or j["loose"]]
    taken = np.array([r for i in kept for r in trunk_part(chains[i])]) if kept else np.zeros((0, 10))
    rings = [r for i, j in enumerate(judged) if not (j["trunk"] or j["loose"]) for r in chains[i]]
    if not rings:
        return []
    R = np.array(rings, float)
    R = R[np.argsort(R[:, 0], kind="stable")]
    if len(taken):  # beside a trunk already found: its own rings, or its branches
        from scipy.spatial import cKDTree

        kd = cKDTree(np.c_[taken[:, 1], taken[:, 2], taken[:, 0] * k])
        d, j = kd.query(np.c_[R[:, 1], R[:, 2], R[:, 0] * k], distance_upper_bound=2.5 * f)
        ok = ~np.isfinite(d)
        hit = np.flatnonzero(~ok)
        ok[hit] = (
            np.hypot(R[hit, 1] - taken[j[hit], 1], R[hit, 2] - taken[j[hit], 2])
            > taken[j[hit], 3] + R[hit, 3] + 1.0 * f
        )
        R = R[ok]
    tops: list = []  # per stack: its rings
    cell = 3.0 * f  # stacks' top rings, found by the grid cell they sit in (only nearby stacks are compared)
    where: dict = {}
    for r in R:
        cx, cy = int(np.floor(r[1] / cell)), int(np.floor(r[2] / cell))
        best = None
        for a in (cx - 1, cx, cx + 1):
            for b in (cy - 1, cy, cy + 1):
                for c in where.get((a, b), ()):
                    t = tops[c][-1]
                    dz = r[0] - t[0]
                    if dz <= 0.25 * fz or dz > gap:
                        continue
                    if not 0.5 < r[3] / t[3] < 2.0:
                        continue
                    d = np.hypot(r[1] - t[1], r[2] - t[2])
                    if d > 0.5 * f + 0.12 * dz * k + 0.3 * min(r[3], t[3]):
                        continue
                    if best is None or d < best[0]:
                        best = (d, c)
        if best is None:
            c = len(tops)
            tops.append([r])
        else:
            c = best[1]
            t = tops[c][-1]
            where[(int(np.floor(t[1] / cell)), int(np.floor(t[2] / cell)))].discard(c)
            tops[c].append(r)
        where.setdefault((cx, cy), set()).add(c)
    return [col for col in tops if len(col) >= st.stack_min_rings]


def brief_stems(chains: list, judged: list, units, st: TraceSettings) -> list:
    """Fen's review round 4 (2026-12-09, 72 pieces): of the short pieces the tracing turned down, the
    small ones were trunks and the big ones mostly not (rings drawn round two stems, or round a stem and
    the brush beside it). A piece with 3 or more steady round slices, starting within 8 ft of the ground,
    3 to 12 in thick and standing apart from any trunk already kept, is a small stem seen briefly: 8 of
    the 9 such pieces he judged were trunks, and none was a clear no. Pieces starting higher were mostly
    branches (2 of 20 were trees) and are left to the trunks they grow from. Returns their indices."""
    from scipy.spatial import cKDTree

    f, fz = units.to_crs(FT), units.z_to_crs(FT)
    kept = [trunk_part(chains[i])[0] for i, j in enumerate(judged) if j["trunk"] or j["loose"]]
    kd = cKDTree(np.array([[r[1], r[2]] for r in kept])) if kept else None
    lo, hi = st.brief_dbh_in
    out = []
    for i, (c, j) in enumerate(zip(chains, judged)):
        if j["trunk"] or j["loose"] or len(c) < st.brief_min_rings:
            continue
        a = np.array(c, float)
        r = float(np.median(a[:, 3]))
        dbh_in = 2 * r / f * 12
        if a[0, 0] > st.brief_max_base_ft * fz or not lo <= dbh_in <= hi:
            continue
        if np.std(a[:, 3]) > 0.35 * r + 0.03 * f:
            continue
        if kd is not None and kd.query(a[0, 1:3])[0] <= r + 2.0 * f:
            continue
        out.append(i)
    # one per stem: pieces of the same stem lie within 1.5 ft of each other
    chosen: list = []
    for i in sorted(out, key=lambda i: -len(chains[i])):
        b = chains[i][0]
        if all(np.hypot(b[1] - chains[k][0][1], b[2] - chains[k][0][2]) > 1.5 * f for k in chosen):
            chosen.append(i)
    return chosen


def _stems_above(judged, chains, x, y, h, units):
    """A trunk that divides low must carry something: wood and leaves above it (not a boulder, a stump
    or a post). Kept only with points 6 to 15 ft up within 4 ft of it."""
    f, fz = units.to_crs(FT), units.z_to_crs(FT)
    low = [i for i, j in enumerate(judged) if j.get("low_fork")]
    if not low:
        return
    up = (h >= 6 * fz) & (h <= 15 * fz)
    ux, uy = x[up], y[up]
    for i in low:
        b = np.array(trunk_part(chains[i]))[0]
        n = int((np.hypot(ux - b[1], uy - b[2]) <= b[3] + 4 * f).sum())
        if n < 50:
            judged[i].update(loose=False, low_fork=False, why="nothing above it (a stump, a rock or a post?)")


def narrow_upward(trees, chains, judged, x, y, h, units, st: TraceSettings) -> dict:
    """Every stem of the trees found, held to the rule that a trunk only narrows going up (`taper.py`): its rings,
    DBH and place set from the widths measured together. Which trees there are does not change; a stem that keeps
    swelling, or shows too little to be measured, is marked uneven (less sure). Changes chains, judged and trees in
    place; returns the counts."""
    from . import taper

    f, fz = units.to_crs(FT), units.z_to_crs(FT)
    n = dict(kept=0, measured=0, evened=0, swelling=0, left_out=0)
    members = sorted({m for t in trees for m in t["members"]})
    if not members:
        return n
    levels = np.unique([r[0] for m in members for r in chains[m]])
    near = _Slices(x, y, h, levels, st.half_ft * fz, 2 * f).near
    at = st.dbh_ft * fz
    for m in members:
        old, j = chains[m], judged[m]
        new, how = taper.hold(old, near, units)
        n[how] += 1
        n["left_out"] += len(old) - len(new)
        swelling = taper.swells(old)
        n["swelling"] += swelling
        chains[m] = [[float(v) for v in r] for r in new]
        if "dbh" not in j:  # (a fork: no DBH of its own)
            continue
        if how == "evened" or swelling:
            j["uneven"] = True
        r = taper.at_height(new, at)
        close = sum(abs(q[0] - at) <= 1.5 * fz for q in new)
        j.update(dbh=2 * r, dbh_in=2 * r / f * 12, dbh_estimated=bool(j["dbh_estimated"] or close < 2))
        if new[0][0] == old[0][0]:
            j.update(x=float(new[0][1]), y=float(new[0][2]))
    for t in trees:
        g = [judged[m] for m in t["ground_stems"]]
        t.update(
            x=float(np.mean([j["x"] for j in g])),
            y=float(np.mean([j["y"] for j in g])),
            dbh=float(np.sqrt(sum(j["dbh"] ** 2 for j in g))),
            dbh_in=float(np.sqrt(sum(j["dbh_in"] ** 2 for j in g))),
            dbh_estimated=any(j["dbh_estimated"] for j in g),
            uneven=all(j.get("uneven", False) for j in g),
        )
    return n


def trace(x, y, h, units, st: TraceSettings | None = None, progress=None) -> dict:
    """Everything above, on the ground-based scan's points (x, y, height above ground). Returns
    {rings, chains (trunk parts), judged, trees, counts}."""
    from .progress import Progress

    st = st or TraceSettings()
    p = Progress.of(progress)
    R = find_rings(x, y, h, units, st, p.part(0.0, 0.6))
    chains = follow(R, x, y, h, units, st, p.part(0.6, 0.95)) if len(R) else []
    judged = [judge(c, units, st) for c in chains]
    stacked = 0
    for col in stack_pieces(chains, judged, units, st):
        j = judge(col, units, st)
        if j["trunk"] or j["loose"]:  # a stack is never more than a less sure stem
            chains.append([list(r) for r in col])
            judged.append(dict(j, trunk=False, loose=True, stacked=True, why="pieced together between leaves"))
            stacked += 1
    brief = brief_stems(chains, judged, units, st)
    f_ = units.to_crs(FT)
    for i in brief:
        a = np.array(chains[i], float)
        r = float(np.median(a[:, 3]))
        judged[i] = dict(
            judged[i],
            x=float(a[0, 1]),
            y=float(a[0, 2]),
            lean=0.0,
            wander=0.0,
            dbh=2 * r,
            dbh_in=2 * r / f_ * 12,
            dbh_estimated=True,
            fit=float(np.mean(a[:, 4])),
            loose=True,
            brief=True,
            why="a small stem seen briefly",
        )
    _stems_above(judged, chains, x, y, h, units)
    trees = group(chains, judged, R, units, st, (x, y, h)) if chains else []
    chains = [trunk_part(c) for c in chains]
    widths = narrow_upward(trees, chains, judged, x, y, h, units, st)
    why = Counter(j["why"] for j in judged if not j["trunk"] and not j["loose"] and j["n"] >= 5)
    counts = dict(
        rings=len(R),
        chains=len(chains),
        trunks=sum(j["trunk"] for j in judged),
        loose=sum(j["loose"] for j in judged),
        trees=len(trees),
        multi_stem=sum(len(t["ground_stems"]) > 1 for t in trees),
        forks=sum(t["forks"] for t in trees),
        not_trunks=dict(why.most_common()),
        stacked=stacked,
        brief=len(brief),
        widths=widths,
    )
    p.done("Trunks traced")
    return dict(
        chains=[[[float(v) for v in r] for r in c] for c in chains],
        judged=judged,
        trees=trees,
        counts=counts,
    )
