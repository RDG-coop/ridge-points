"""Crowns grown in 3D from their trunks, where the ground-based scan covers the trees well; the
airborne scan's trees (the canopy method, trees.py) everywhere else (Fen 2026-12-06).

1. A traced tree is kept where the scan sees the ground around its trunk fully and its trunk traced
   cleanly (confidence = coverage × how many good rings, out of 8); less sure stems are kept as
   their own trees where the scan covers them. Elsewhere, even inside the scan, the airborne scan's
   tree stands.
2. An airborne-scan tree steps aside where a kept trunk stands in its crown, or where its top, walked
   down through the points (each step to the lowest point near it: down the wood, as in Wang et al.
   2021's graph pathing), lands on a kept trunk, or within a short path through the points of one.
3. Crowns grow together through the points (1 ft cubes, each joined to its 26 neighbours), each
   point going to the nearest seed along the points: a traced tree from its rings, a airborne-scan tree
   from its top. No crown reaches further from its trunk than its size allows (8 ft + 1.1 ft per
   inch of DBH, at most 45 ft), and low down a crown keeps close to its trunk (it spreads with
   height), so brush near a trunk isn't added to it.

Every length in the CRS's units (the rules are in feet, converted).
"""

from __future__ import annotations

import numpy as np

from .pipelines import FT

RULES = 10  # bumped whenever the crown rules change, so earlier runs grow their crowns again (cache keys)


def keep_traced(trees: list, weight, min_rings: int = 5) -> tuple:
    """(kept, dropped): traced trees with their coverage and confidence set.

    A traced tree is judged by its own trunk: kept when its stems show min_rings good round slices
    or more (or it passed as a less sure stem). Until 0.7.6 it was judged by how much the ground-based
    scan shaped the ground under it, and Fen's review round 2 (2026-12-09) showed why that was wrong:
    under thick forest the scan sees little ground but the trunks plainly (23 to 35 slices), and 9 of
    the 14 traced trunks he marked had been dropped, their area handed to airborne-scan trees that
    lump several trees together. The ground's share still lowers the confidence shown."""
    kept, dropped = [], []
    for t in trees:
        w = _at(weight, t["x"], t["y"]) if weight is not None else 0.0
        t["cover"] = round(w, 2)
        t["conf"] = round(min(1.0, t["usable_rings"] / 8) * (0.6 + 0.4 * w), 2)
        (kept if t["usable_rings"] >= min_rings or t["loose"] else dropped).append(t)
    return kept, dropped


def _at(grid, x, y) -> float:
    r, c = grid.spec.index(np.atleast_1d(x), np.atleast_1d(y))
    if r[0] < 0:
        return 0.0
    v = grid.values[r[0], c[0]]
    return float(v) if np.isfinite(v) else 0.0


def taken_state_trees(kept: list, chains: list, crown_ids) -> dict:
    """{state tree: [traced trees]}: the airborne-scan trees with a kept trunk in their crown, at any
    height it was traced at (their tops then seed those trunks' crowns)."""
    out: dict = {}
    if not kept or crown_ids is None:
        return out
    for t in kept:
        xy = np.vstack([np.asarray(chains[m])[:, 1:3] for m in t["members"]])
        r, c = crown_ids.spec.index(xy[:, 0], xy[:, 1])
        ok = r >= 0
        for sid in set(np.nan_to_num(crown_ids.values[r[ok], c[ok]]).astype(int).tolist()) - {0}:
            out.setdefault(sid, []).append(t)
    return out


class _Voxels:
    """The points as 1 ft cubes (a set of filled cubes), in a window."""

    def __init__(self, X, Y, H, units):
        self.f, self.fz = units.to_crs(FT), units.z_to_crs(FT)
        self.x0, self.y0 = float(X.min()) if len(X) else 0.0, float(Y.min()) if len(Y) else 0.0
        self.cells = set(zip(*self.index(X, Y, H)))

    def index(self, X, Y, H):
        ix = np.floor((np.asarray(X) - self.x0) / self.f).astype(int).tolist()
        iy = np.floor((np.asarray(Y) - self.y0) / self.f).astype(int).tolist()
        iz = np.floor(np.maximum(np.asarray(H), 0) / self.fz).astype(int).tolist()
        return ix, iy, iz

    def walk_down(self, start, reach: int = 2, bridge: int = 3) -> list:
        """From a cube, step to the lowest filled cube within `reach` cubes across and 3 down (the nearest
        of those); where nothing is below, the nearest filled cube lower down within `bridge` cubes
        across (a gap in the points). Ends where nothing is lower. Returns the cubes walked."""
        S, p, path = self.cells, start, [start]
        while True:
            a, b, c = p
            best = None
            for dz in (-3, -2, -1):
                for dx in range(-reach, reach + 1):
                    for dy in range(-reach, reach + 1):
                        q = (a + dx, b + dy, c + dz)
                        if q in S:
                            k = (q[2], dx * dx + dy * dy)
                            if best is None or k < best[0]:
                                best = (k, q)
            if best is None:
                for dz in range(-1, -8, -1):
                    cand = [
                        (dx * dx + dy * dy, (a + dx, b + dy, c + dz))
                        for dx in range(-bridge, bridge + 1)
                        for dy in range(-bridge, bridge + 1)
                        if (a + dx, b + dy, c + dz) in S
                    ]
                    if cand:
                        best = (None, min(cand)[1])
                        break
                if best is None or best[1][2] < 0:
                    return path
            p = best[1]
            path.append(p)

    def path_to(self, start, goals: set, limit: int) -> int | None:
        """Steps (cubes) along the filled cubes from start to the nearest goal cube, or None beyond limit."""
        if start in goals:
            return 0
        seen, front = {start}, [start]
        for step in range(1, limit + 1):
            nxt = []
            for a, b, c in front:
                for dz in (-1, 0, 1):
                    for dx in (-1, 0, 1):
                        for dy in (-1, 0, 1):
                            q = (a + dx, b + dy, c + dz)
                            if q in self.cells and q not in seen:
                                if q in goals:
                                    return step
                                seen.add(q)
                                nxt.append(q)
            front = nxt
            if not front:
                return None
        return None


def tops_on_trunks(records: list, kept: list, chains: list, X, Y, H, units, low_ft=8.0, join_ft=12.0) -> dict:
    """{airborne tree: [traced tree]}: airborne-scan trees whose top, walked down through the points, lands
    on a kept trunk (Fen 2026-12-06: the big tree's two leaders each came out as their own tree above one
    trunk). The walk must end low (under low_ft) and on the trunk, or within join_ft along the points of
    it (a limb that comes down before it joins the trunk). A top that walks down anywhere else keeps its
    tree."""
    out: dict = {}
    if not kept or not len(X):
        return out
    f, fz = units.to_crs(FT), units.z_to_crs(FT)
    lows = []  # (x, y, level, r, tree) of every kept tree's rings up to 15 ft
    for t in kept:
        for m in t["members"]:
            for r in chains[m]:
                if r[0] <= 15 * fz:
                    lows.append((r[1], r[2], r[0], r[3], t))
    if not lows:
        return out
    L = np.array([q[:4] for q in lows])
    for rec in records:
        if not rec.get("height"):
            continue
        reachable = [
            t for t in kept if np.hypot(t["x"] - rec["x"], t["y"] - rec["y"]) <= reach_of(t["dbh_in"], units)
        ]
        if not reachable:
            continue
        w = 50 * f
        m = (np.abs(X - rec["x"]) < w) & (np.abs(Y - rec["y"]) < w)
        near = m & (np.hypot(X - rec["x"], Y - rec["y"]) < 4 * f) & (H >= 0.85 * rec["height"])
        if not near.any():
            continue
        vx = _Voxels(X[m], Y[m], H[m], units)
        q = np.flatnonzero(near)[np.argmax(H[near])]
        top = tuple(v[0] for v in vx.index([X[q]], [Y[q]], [H[q]]))
        end = vx.walk_down(top)[-1]
        if end[2] * fz > low_ft * fz:
            continue  # ended high: under a gap, not on a trunk
        ex, ey = vx.x0 + (end[0] + 0.5) * f, vx.y0 + (end[1] + 0.5) * f
        d = np.hypot(L[:, 0] - ex, L[:, 1] - ey)
        close = np.flatnonzero(d <= L[:, 3] + join_ft * f)
        if not len(close):
            continue
        best = None
        for i in close:
            t = lows[i][4]
            if t not in reachable:
                continue
            if d[i] <= L[i, 3] + 1.5 * f and abs(L[i, 2] - end[2] * fz) <= 4 * fz:
                steps = 0  # landed on the trunk
            else:
                gx, gy, gz = vx.index([L[i, 0]], [L[i, 1]], [L[i, 2]])
                rr = int(np.ceil(L[i, 3] / f)) + 1
                goals = {
                    (gx[0] + a, gy[0] + b, gz[0] + c)
                    for a in range(-rr, rr + 1)
                    for b in range(-rr, rr + 1)
                    for c in (-1, 0, 1)
                }
                steps = vx.path_to(end, goals, int(join_ft))
            if steps is not None and (best is None or steps < best[0]):
                best = (steps, t)
        if best:
            out[rec["tree_id"]] = [best[1]]
    return out


def canopy_over(X, Y, H, units):
    """A function (x, y) -> how high the canopy stands there: the upper quartile of the tops of the 4 ft cells within
    8 ft."""
    from scipy.spatial import cKDTree

    if not len(X):
        return lambda x, y: 0.0
    c = units.to_crs(4 * FT)
    cells, inv = np.unique(np.floor(np.c_[X, Y] / c).astype(np.int64), axis=0, return_inverse=True)
    top = np.zeros(len(cells))
    np.maximum.at(top, inv.ravel(), H)
    tree = cKDTree((cells + 0.5) * c)

    def over(x, y) -> float:
        j = tree.query_ball_point([x, y], 2 * c)
        return float(np.percentile(top[j], 75)) if j else 0.0

    return over


AXIS_COST = 0.5  # a foot up a trunk carried on counts as this much of a foot along the points
AXIS_NEAR = 2.0  # feet from a trunk carried on to the points it takes hold of
HOP_COST = 1.5  # a foot across a gap counts as this much


def carried_on(chain, dbh_in: float, canopy: float, units) -> list:
    """A traced trunk carried on above where it could be followed, [(x, y, level)] each foot: along its lean near
    the top (10 degrees at most), up to what the canopy over it and its thickness allow. (Fen's round 7: 12 of
    18 traced trees had lost crown. Trunks are followed to 40 ft at most, and where the points thin out above, the
    crown went to whichever neighbour's points still joined it: a 14 in trunk "ended" at 27 ft under an 84 ft
    canopy.)"""
    f, fz = units.to_crs(FT), units.z_to_crs(FT)
    r = np.asarray(chain, float)
    top = r[:, 0].max()
    end = min(0.85 * canopy, 85 * dbh_in / 12 * fz)
    if end <= top + fz:
        return []
    near = r[r[:, 0] >= top - 12 * fz]
    lean = np.zeros(2)
    if len(near) >= 3 and np.ptp(near[:, 0]) >= 5 * fz:
        lean = np.polyfit(near[:, 0], near[:, 1:3], 1)[0]
        most = np.tan(np.radians(10)) * f / fz
        lean *= min(1.0, most / max(np.hypot(*lean), 1e-9))
    at = near[np.argmax(near[:, 0]), 1:3]
    return [(*(at + lean * (h - top)), h) for h in np.arange(top, end, fz)]


def grow(X, Y, H, seeds: np.ndarray, reach: dict, units, extent, progress=None, axes=None, hops=(2, 3)) -> np.ndarray:
    """Label each point (X, Y, height above ground H) with the seed it is nearest to along the
    points (seeds: rows x, y, h, label); then points beyond their tree's reach set to 0.
    reach: {label: (max distance, (n × 2) trunk axis points, low-spread: bool)}. extent: (x0, y0, x1, y1)
    where crowns are grown (the ground-based scan's area). axes: [(label, carried_on's points)]: each is a way
    up for its own tree alone. hops: gaps of this many feet can be crossed, at a cost.
    (Weighing paths by trunk size, Tao et al. 2015, was tried on three sites and left more trees short: 261219.)"""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import dijkstra

    f = units.to_crs(FT)
    vox, tile, marg, maxpath = 1.0 * f, 160 * f, 45 * f, 70 * f
    vz = units.z_to_crs(FT)
    lab = np.zeros(len(X), np.int64)
    x0, y0, x1, y1 = extent
    tiles = [(tx, ty) for tx in np.arange(x0, x1, tile) for ty in np.arange(y0, y1, tile)]
    for ti, (tx, ty) in enumerate(tiles):
        if progress:
            progress(ti / max(1, len(tiles)), f"Growing crowns: part {ti + 1} of {len(tiles)}")
        m = (X >= tx - marg) & (X < tx + tile + marg) & (Y >= ty - marg) & (Y < ty + tile + marg)
        sm = (seeds[:, 0] >= tx - marg) & (seeds[:, 0] < tx + tile + marg)
        sm &= (seeds[:, 1] >= ty - marg) & (seeds[:, 1] < ty + tile + marg)
        if m.sum() == 0 or sm.sum() == 0:
            continue
        idx = np.flatnonzero(m)
        x, y, h = X[idx], Y[idx], H[idx]
        ix = np.floor((x - (tx - marg)) / vox).astype(np.int64)
        iy = np.floor((y - (ty - marg)) / vox).astype(np.int64)
        iz = np.floor(np.maximum(h, 0) / vz).astype(np.int64)
        W, Hd = ix.max() + 2, iy.max() + 2
        key = (iz * Hd + iy) * W + ix
        ukey, inv = np.unique(key, return_inverse=True)
        n = len(ukey)
        vzz, vy, vx = ukey // (Hd * W), (ukey // W) % Hd, ukey % W
        rows, cols, dd = [], [], []
        for dz in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    if (dz, dy, dx) <= (0, 0, 0):
                        continue
                    nk = ((vzz + dz) * Hd + (vy + dy)) * W + (vx + dx)
                    j = np.clip(np.searchsorted(ukey, nk), 0, n - 1)
                    hit = ukey[j] == nk
                    rows.append(np.flatnonzero(hit))
                    cols.append(j[hit])
                    dd.append(np.full(hit.sum(), vox * np.sqrt(dx * dx + dy * dy + dz * dz)))
        for k in hops:
            for dz in (-k, 0, k):
                for dy in (-k, 0, k):
                    for dx in (-k, 0, k):
                        if (dz, dy, dx) <= (0, 0, 0):
                            continue
                        nk = ((vzz + dz) * Hd + (vy + dy)) * W + (vx + dx)
                        ok_ = (vx + dx >= 0) & (vx + dx < W) & (vy + dy >= 0) & (vy + dy < Hd)
                        j = np.clip(np.searchsorted(ukey, nk), 0, n - 1)
                        hit = ok_ & (ukey[j] == nk)
                        rows.append(np.flatnonzero(hit))
                        cols.append(j[hit])
                        dd.append(np.full(hit.sum(), HOP_COST * vox * np.sqrt(dx * dx + dy * dy + dz * dz)))
        # both ways between points; from a trunk carried on only outward, so no other tree climbs it
        fr, to, wt = [np.concatenate(v) for v in (rows, cols, dd)]
        fr, to, wt = np.r_[fr, to], np.r_[to, fr], np.r_[wt, wt]
        N, starts = n, []
        more = [[], [], []]
        tree = None
        for tid, pts in axes or ():
            P = np.asarray(pts, float)
            if not len(P) or not (
                tx - marg <= P[0, 0] < tx + tile + marg and ty - marg <= P[0, 1] < ty + tile + marg
            ):
                continue
            if tree is None:
                from scipy.spatial import cKDTree

                tree = cKDTree(np.c_[vx + 0.5, vy + 0.5, vzz + 0.5])
            ids = np.arange(N, N + len(P))
            N += len(P)
            starts.append((ids[0], tid))
            more[0].append(ids[:-1]), more[1].append(ids[1:]), more[2].append(np.full(len(P) - 1, AXIS_COST * vox))
            q = np.c_[(P[:, 0] - (tx - marg)) / vox, (P[:, 1] - (ty - marg)) / vox, P[:, 2] / vz]
            for i, near in zip(ids, tree.query_ball_point(q, AXIS_NEAR)):
                if near:
                    d = np.linalg.norm(tree.data[near] - q[i - ids[0]], axis=1)
                    more[0].append(np.full(len(near), i)), more[1].append(np.array(near)), more[2].append(d * vox)
        if starts:
            fr, to, wt = (np.concatenate([a, *b]) for a, b in zip((fr, to, wt), more))
        g = coo_matrix((np.maximum(wt, 1e-6), (fr, to)), shape=(N, N)).tocsr()
        S = seeds[sm]
        sk = (
            np.floor(np.maximum(S[:, 2], 0) / vz).astype(np.int64) * Hd
            + np.floor((S[:, 1] - (ty - marg)) / vox).astype(np.int64)
        ) * W + np.floor((S[:, 0] - (tx - marg)) / vox).astype(np.int64)
        j = np.clip(np.searchsorted(ukey, sk), 0, n - 1)
        ok = ukey[j] == sk
        sv, slab = j[ok], S[ok, 3].astype(np.int64)
        sv, first = np.unique(sv, return_index=True)
        slab = slab[first]
        if starts:
            sv, slab = np.r_[sv, [a for a, _t in starts]], np.r_[slab, [t for _a, t in starts]].astype(np.int64)
        if len(sv) == 0:
            continue
        order = np.argsort(sv)
        sv, slab = sv[order], slab[order]
        dist, _p, src = dijkstra(g, directed=True, indices=sv, min_only=True, return_predecessors=True, limit=maxpath)
        dist, src = dist[:n], src[:n]
        vl = np.zeros(n, np.int64)
        good = np.isfinite(dist)
        vl[good] = slab[np.searchsorted(sv, src[good])]
        core = (x >= tx) & (x < tx + tile) & (y >= ty) & (y < ty + tile)
        lab[idx[core]] = vl[inv][core]
    # no crown reaches further than its tree allows
    for tid in np.unique(lab[lab > 0]):
        m = np.flatnonzero(lab == tid)
        rmax, axis, low_spread = reach[int(tid)]
        if len(axis) < 400:
            d = np.min(np.hypot(X[m][:, None] - axis[None, :, 0], Y[m][:, None] - axis[None, :, 1]), axis=1)
        else:
            d = np.hypot(X[m] - axis[:, 0].mean(), Y[m] - axis[:, 1].mean())
        lim = np.full(len(m), rmax)
        if low_spread and len(m) > 50:  # a crown spreads with height: low down, only what is close to the trunk
            top = np.percentile(H[m], 99)
            lim = np.maximum(3 * f, rmax * np.clip(H[m] / (0.35 * top), 0.15, 1.0))
        lab[m[d > lim]] = 0
    if progress:
        progress(1.0, "Crowns grown")
    return lab


def fill_unlabelled(
    X, Y, H, lab, units, crown_of=None, taken=(), floor_ft: float = 3.0, reach_ft: float = 5.0, rounds: int = 3
) -> int:
    """Points of a crown the growing left out (Fen's first run: half the crown points had no tree): each
    point over floor_ft takes the tree of its nearest labelled point within reach_ft (in 3D), a few rounds
    over; what is still left over takes the airborne scan's crown it stands in (crown_of: per point; not
    one that stepped aside for a traced tree). Low growth near the ground stays without a tree. Returns
    how many points were given a tree."""
    from scipy.spatial import cKDTree

    floor, reach = units.z_to_crs(floor_ft * FT), units.to_crs(reach_ft * FT)
    k = units.to_crs(FT) / units.z_to_crs(FT)
    given = 0
    for _ in range(rounds):
        todo = np.flatnonzero((lab == 0) & (H >= floor))
        have = np.flatnonzero(lab > 0)
        if not len(todo) or not len(have):
            break
        tree = cKDTree(np.c_[X[have], Y[have], H[have] * k])
        d, j = tree.query(np.c_[X[todo], Y[todo], H[todo] * k], distance_upper_bound=reach)
        ok = np.isfinite(d)
        if not ok.any():
            break
        lab[todo[ok]] = lab[have[j[ok]]]
        given += int(ok.sum())
    if crown_of is not None:
        left = (lab == 0) & (H >= floor) & (crown_of > 0)
        if taken:
            left &= ~np.isin(crown_of, list(taken))
        lab[left] = crown_of[left]
        given += int(left.sum())
    return given


# A crown touching others round more of its edge than this stands in closed canopy. (Of 0.35 to 0.7, 0.7 leaves alone
# most of the crowns Fen judged right in round 8: two or three trees touching aren't a forest.)
TOUCH = 0.7
CIRCLE_MOST = 2.0  # a crown reaches no further than this many of its circle's radius


def circle_ft(dbh_in: float) -> float:
    """The radius (ft) of the circle a trunk's crown is sized by in closed canopy."""
    return min(35.0, 3.0 + 0.6 * dbh_in)


def in_closed_canopy(X, Y, H, lab, tids, units) -> set:
    """Which of these trees stand in closed canopy: seen from above, other trees touch more than TOUCH of the edge of
    their crown (or they have next to none)."""
    from scipy import ndimage as ndi

    f, fz = units.to_crs(FT), units.z_to_crs(FT)
    m = np.flatnonzero((lab > 0) & (H > 10 * fz))
    if not len(m):
        return set(tids)
    c, r = (
        np.floor((X[m] - X[m].min()) / f).astype(np.int64) + 3,
        np.floor((Y[m] - Y[m].min()) / f).astype(np.int64) + 3,
    )
    w, h = int(c.max()) + 4, int(r.max()) + 4
    cell = r * w + c
    pair, n = np.unique(np.c_[cell, lab[m]], axis=0, return_counts=True)
    order = np.lexsort((n, pair[:, 0]))
    last = np.r_[pair[order, 0][1:] != pair[order, 0][:-1], True]
    held = np.zeros(h * w, np.int64)
    held[pair[order, 0][last]] = pair[order, 1][last]
    held = held.reshape(h, w)
    boxes = ndi.find_objects(held)
    out = set()
    for t in tids:
        box = boxes[t - 1] if t - 1 < len(boxes) else None
        if box is None:
            out.add(t)
            continue
        part = held[tuple(slice(b.start - 3, b.stop + 3) for b in box)]
        own = part == t
        ring = ndi.binary_dilation(own, iterations=2) & ~own
        if own.sum() < 30 or (part[ring] > 0).mean() > TOUCH:
            out.add(t)
    return out


def share_by_trunks(X, Y, H, lab, trunks: list, units) -> int:
    """Closed canopy shared out round the trunks, in proportion to their size (Fen, 261219: "imagine drawing a circle
    around each trunk and weighting its size based on the trunk DBH ... then you can use those spheres to pull in the
    canopy above"): whose branch is whose can't be told there, but the trunks can. trunks: [(tree, DBH in inches, its
    way up: (x, y, level) lowest first)]. Each point over 10 ft that one of these trees holds, or none does, goes to
    the trunk it is nearest to for the size of its circle, at that height; a trunk reaches no higher than one of its
    size grows. Points by a trunk's own stem stay with it. Returns how many points changed hands."""
    if not trunks:
        return 0
    f, fz = units.to_crs(FT), units.z_to_crs(FT)
    ids = np.array([t for t, _d, _w in trunks])
    pool = np.flatnonzero(((lab == 0) | np.isin(lab, ids)) & (H > 10 * fz))
    if not len(pool):
        return 0
    x, y, h, was = X[pool], Y[pool], H[pool], lab[pool]
    order = np.argsort(x, kind="stable")
    xs = x[order]
    near, new = np.full(len(pool), np.inf), np.zeros(len(pool), np.int64)
    for tid, dbh, way in trunks:
        w = np.asarray(way, float)
        w = w[np.argsort(w[:, 2], kind="stable")]
        size = circle_ft(dbh) * f
        most = CIRCLE_MOST * size
        a, b = np.searchsorted(xs, [w[:, 0].min() - most, w[:, 0].max() + most])
        j = order[a:b]
        j = j[(y[j] >= w[:, 1].min() - most) & (y[j] <= w[:, 1].max() + most) & (h[j] <= 100 * dbh / 12 * fz)]
        if not len(j):
            continue
        d = np.hypot(x[j] - np.interp(h[j], w[:, 2], w[:, 0]), y[j] - np.interp(h[j], w[:, 2], w[:, 1]))
        e = d / size
        e[(was[j] == tid) & (d < (dbh / 24 + 1.0) * f)] = -1.0  # its own stem
        closer = (e <= CIRCLE_MOST) & (e < near[j])
        near[j[closer]], new[j[closer]] = e[closer], tid
    lab[pool] = new
    return int((new != was).sum())


def wires(X, Y, H, lab, records: list, units) -> set:
    """The airborne trees (no trunk known) that are stretches of power line: at least eight times as long as they are
    wide seen from above, with next to nothing under them. (Fen's rounds 7 and 8: "power line, feel like I id this
    last time"; that one was 25 times as long as wide, where trees are about one and a half.)"""
    f, fz = units.to_crs(FT), units.z_to_crs(FT)
    out = set()
    for rec in records:
        own = np.flatnonzero(lab == rec["tree_id"])
        if len(own) < 15 or (rec.get("height") or 0) < 12 * fz:
            continue
        p = np.c_[X[own], Y[own]]
        low, high = np.linalg.eigvalsh(np.cov((p - p.mean(0)).T))
        if low > (high / 64):
            continue
        near = (np.hypot(X - rec["x"], Y - rec["y"]) < 6 * f) & (H > 4 * fz)
        if np.mean(H[near] < rec["height"] - 6 * fz) < 0.2:
            out.add(rec["tree_id"])
    return out


STRUNG, STRUNG_CUBES = 0.45, 100  # wires: this share of a crown's 3 ft cubes are lines, of at least this many cubes


def strung(X, Y, H, lab, tids, units) -> set:
    """The traced trees whose "crown" is mostly wires: a power pole with its lines (Fen's rounds 8 and 9: "the
    system continues to mistake power poles and lines as trees"). In 3 ft cubes above 8 ft, the share whose points
    lie along a line: the Farmhouse pole 0.54 of 208 cubes; on three sites, no other traced tree of 100 cubes or
    more over 0.28."""
    c, fz = units.to_crs(3 * FT), units.z_to_crs(FT)
    up = (H > 8 * fz) & np.isin(lab, list(tids))
    if not up.any():
        return set()
    order = np.argsort(lab[up], kind="stable")
    L, P = lab[up][order], np.c_[X[up], Y[up], H[up] / fz * units.to_crs(FT)][order]
    out = set()
    ids, at, cnt = np.unique(L, return_index=True, return_counts=True)
    for tid, a, n in zip(ids.tolist(), at, cnt):
        q = P[a : a + n]
        k = np.floor(q / c).astype(np.int64)
        _keys, inv, per = np.unique(k, axis=0, return_inverse=True, return_counts=True)
        inv = inv.ravel()
        o = np.argsort(inv, kind="stable")
        starts = np.r_[0, np.cumsum(per)]
        lines = cubes = 0
        for i in np.flatnonzero(per >= 6):
            s = q[o[starts[i] : starts[i + 1]]]
            ev = np.sort(np.linalg.eigvalsh(np.cov((s - s.mean(0)).T)))[::-1]
            cubes += 1
            lines += (ev[0] - ev[1]) / max(ev[0], 1e-12) > 0.8
        if cubes >= STRUNG_CUBES and lines / cubes >= STRUNG:
            out.add(tid)
    return out


STUB_OVER_FT = 15.0  # with less than this over it in the airborne scan, a short thick "trunk" is a stub or boulder
SHORT_FT, SHORT_SURE = 20.0, 0.3  # a traced tree shorter than this and less sure than this isn't counted
IN_BUILDING_SURE = 0.5  # a trunk standing in a building, and less sure than this, isn't counted


def not_trees(kept: list, chains: list, state_top, buildings, units) -> dict:
    """{place in kept: why}: traced "trees" that aren't trees (Fen's round 9, where five things marked "not a tree"
    in round 8 were still there):
    - a trunk traced less than 8.5 times as high as it is thick, with less than STUB_OVER_FT over it in the airborne
      scan: a stub, a boulder or brush (Woodland: a "36 in trunk" in brush 6 ft high, its crown shared out from the
      trees round it). Where the airborne scan has no points it isn't judged;
    - shorter than SHORT_FT, as far as the trunk and the airborne scan show, and less sure than SHORT_SURE (Woodland:
      9 and 10 ft, confidence 0);
    - a less sure trunk standing in a building (Farmhouse: the edge of a house).
    state_top: the airborne scan's highest points above the ground (a grid), or None; buildings: the building ids."""
    f, fz = units.to_crs(FT), units.z_to_crs(FT)
    out = {}
    for i, t in enumerate(kept):
        stems = t.get("ground_stems") or t.get("members") or []
        top = max([float(chains[m][-1][0]) for m in stems] or [0.0]) / fz
        over = _most_near(state_top, t["x"], t["y"], 5 * f) if state_top is not None else None
        over = None if over is None else over / fz
        conf = float(t.get("conf") or 0.0)
        if over is not None and over < STUB_OVER_FT and top < 8.5 * (t.get("dbh_in") or 0) / 12:
            out[i] = "a stub, boulder or brush: its trunk is short for its thickness, with nothing over it"
        elif max(top, over or 0.0) < SHORT_FT and conf < SHORT_SURE:
            out[i] = "short and unsure"
        elif buildings is not None and conf < IN_BUILDING_SURE and _at(buildings, t["x"], t["y"]) > 0:
            out[i] = "it stands in a building"
    return out


def _most_near(grid, x, y, radius) -> float | None:
    """The highest value of a grid within radius of (x, y), or None where it has no values there."""
    s = grid.spec
    r, c = s.index(np.atleast_1d(x), np.atleast_1d(y))
    if r[0] < 0:
        return None
    n = max(1, int(np.ceil(radius / s.cell)))
    v = grid.values[max(r[0] - n, 0) : r[0] + n + 1, max(c[0] - n, 0) : c[0] + n + 1].astype(float)
    v = v[np.isfinite(v) & (v > -1000)]
    return float(v.max()) if len(v) else None


LOW_FT = 8.0  # below this a tree is its trunk and what stands close by it
LOW_NEAR_FT = 3.0


def low_by_the_trunk(X, Y, H, lab, trunks: dict, units, others=()) -> int:
    """Points under LOW_FT belong to a traced tree only within LOW_NEAR_FT of its trunk's bark there; under an
    airborne scan's tree (others: no trunk is known) never. (Fen's round 7: "you included two cars on the ground.
    Points far away on the ground from a clear trunk should not be included".) trunks: {tree: rings (level, x, y,
    radius)}. Returns how many points were let go."""
    f, fz = units.to_crs(FT), units.z_to_crs(FT)
    low = np.flatnonzero((H < LOW_FT * fz) & (lab > 0))
    if not len(low):
        return 0
    gone = np.zeros(len(low), bool)
    of = lab[low]
    order = np.argsort(of, kind="stable")
    ids, at, n = np.unique(of[order], return_index=True, return_counts=True)
    others = set(others)
    for tid, a, k in zip(ids.tolist(), at, n):
        j = order[a : a + k]
        if tid in others:
            gone[j] = True
        elif tid in trunks:
            r = np.asarray(trunks[tid], float)
            r = r[r[:, 0] <= max((LOW_FT + 2) * fz, r[:, 0].min() + 2 * fz)]
            q = low[j]
            d = np.min(np.hypot(X[q][:, None] - r[None, :, 1], Y[q][:, None] - r[None, :, 2]) - r[None, :, 3], axis=1)
            gone[j] = d > LOW_NEAR_FT * f
    lab[low[gone]] = 0
    return int(gone.sum())


def whole_trees(X, Y, H, lab, units, axes=()) -> dict:
    """`one_body`, with each trunk carried on (axes) counting as part of its tree, so that a crown across a gap in the
    points is still its tree's."""
    P = [(np.asarray(pts, float), tid) for tid, pts in axes or () if len(pts)]
    if not P:
        return one_body(X, Y, H, lab, units)
    A = np.vstack([a for a, _t in P])
    ids = np.concatenate([np.full(len(a), t, np.int64) for a, t in P])
    both = np.r_[lab, ids]
    said = one_body(np.r_[X, A[:, 0]], np.r_[Y, A[:, 1]], np.r_[H, A[:, 2]], both, units)
    lab[:] = both[: len(lab)]
    return said


def one_body(X, Y, H, lab, units, cube_ft: float = 2.0) -> dict:
    """Fen's review, round 1 (trees 709, 187, 179, 193): a tree came out in pieces, a crown here and a
    blob 20 ft away. A tree is one body: its points, as cubes of cube_ft touching face, edge or corner,
    are one piece. Each tree keeps its largest piece; any other piece goes to the neighbouring tree it
    touches most. A piece touching no other tree stays (the points between may simply be missing).
    Changes lab in place; returns {moved: points, pieces: pieces moved, kept_apart: pieces left}."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    f, fz = units.to_crs(cube_ft * FT), units.z_to_crs(cube_ft * FT)
    idx = np.flatnonzero(lab > 0)
    if not len(idx):
        return dict(moved=0, pieces=0, kept_apart=0)
    ijk = (
        np.c_[
            np.floor((X[idx] - X[idx].min()) / f), np.floor((Y[idx] - Y[idx].min()) / f), np.floor(H[idx] / fz)
        ].astype(np.int64)
        + 1
    )
    BX, BZ = 1 << 14, 1 << 10  # cubes across (16,384) and up (1,024): packed into one whole number
    if ijk[:, :2].max() >= BX - 1 or ijk[:, 2].max() >= BZ - 1:
        return dict(moved=0, pieces=0, kept_apart=0, skipped="the area is too large to check in one go")
    vkey = (ijk[:, 0] * BX + ijk[:, 1]) * BZ + ijk[:, 2]
    key = vkey * (1 << 22) + lab[idx]  # a cube of one tree
    uk, inv, cnt = np.unique(key, return_inverse=True, return_counts=True)
    ulab = uk % (1 << 22)
    uv = uk // (1 << 22)
    offs = [(a, b, c) for a in (-1, 0, 1) for b in (-1, 0, 1) for c in (-1, 0, 1) if (a, b, c) > (0, 0, 0)]
    # same tree, touching: one piece
    eu, ev = [], []
    for a, b, c in offs:
        q = (uv + (a * BX + b) * BZ + c) * (1 << 22) + ulab
        pos = np.clip(np.searchsorted(uk, q), 0, len(uk) - 1)
        hit = uk[pos] == q
        eu.append(np.flatnonzero(hit)), ev.append(pos[hit])
    eu, ev = np.concatenate(eu), np.concatenate(ev)
    n = len(uk)
    _, comp = connected_components(coo_matrix((np.ones(len(eu)), (eu, ev)), shape=(n, n)), directed=False)
    # each tree's largest piece (by points)
    size = np.bincount(comp, weights=cnt)
    comp_lab = np.zeros(len(size), np.int64)
    comp_lab[comp] = ulab
    order = np.lexsort((-size, comp_lab))
    main = np.zeros(len(size), bool)
    first = np.r_[True, comp_lab[order][1:] != comp_lab[order][:-1]]
    main[order[first]] = True
    # cubes of other trees touching each stray piece
    vsorted = np.argsort(uv, kind="stable")
    uvs = uv[vsorted]
    contact: dict = {}
    stray = ~main[comp]
    for a in range(-1, 2):
        for b in range(-1, 2):
            for c in range(-1, 2):
                if (a, b, c) == (0, 0, 0):
                    continue
                q = uv[stray] + (a * BX + b) * BZ + c
                lo = np.searchsorted(uvs, q, "left")
                hi = np.searchsorted(uvs, q, "right")
                for s_i, l0, h0 in zip(np.flatnonzero(stray), lo, hi):
                    for t in vsorted[l0:h0]:
                        if ulab[t] != ulab[s_i]:
                            d = contact.setdefault(comp[s_i], {})
                            d[ulab[t]] = d.get(ulab[t], 0) + 1
    new = comp_lab.copy()
    moved_pieces = kept = 0
    for c in np.flatnonzero(~main):
        d = contact.get(c)
        if d:
            new[c] = max(d, key=d.get)
            moved_pieces += 1
        else:
            kept += 1
    point_comp = comp[inv]
    before = lab[idx].copy()
    lab[idx] = new[point_comp]
    return dict(moved=int((lab[idx] != before).sum()), pieces=moved_pieces, kept_apart=kept)


def reach_of(dbh_in: float, units) -> float:
    """How far a traced tree's crown may reach from its trunk."""
    return units.to_crs(min(45.0, 8 + 1.1 * dbh_in) * FT)


def measure(X, Y, H, units) -> dict:
    """Height, crown widths and crown base of one tree's points (NULL where too few points)."""
    if len(X) < 20:
        return dict(height=None, canopy_width=None, canopy_width_max=None, canopy_width_min=None, crown_base=None)
    xy = np.c_[X, Y] - [X.mean(), Y.mean()]
    _, _, vt = np.linalg.svd(xy, full_matrices=False)
    q = xy @ vt.T
    w_max = float(np.percentile(q[:, 0], 99) - np.percentile(q[:, 0], 1))
    w_min = float(np.percentile(q[:, 1], 99) - np.percentile(q[:, 1], 1))
    return dict(
        height=round(float(np.percentile(H, 99.5)), 2),
        canopy_width=round((w_max + w_min) / 2, 2),
        canopy_width_max=round(w_max, 2),
        canopy_width_min=round(w_min, 2),
        crown_base=None,
    )


def outline_of(X, Y, units):
    """The crown's outline (WKB): its points on a 1 ft grid, small gaps closed."""
    from . import rasterops as ro
    from .grids import GridSpec

    if len(X) < 3:
        return None
    cell = units.to_crs(FT)
    x0, y0 = np.floor(X.min()) - 3 * cell, np.floor(Y.min()) - 3 * cell
    w, h = int((X.max() - x0) / cell) + 4, int((Y.max() - y0) / cell) + 4
    spec = GridSpec(float(x0), float(y0), cell, w, h)
    m = np.zeros((h, w), bool)
    r, c = spec.index(X, Y)
    ok = r >= 0
    m[r[ok], c[ok]] = True
    m = ro.erode(ro.dilate(m, 1), 1)
    polys = ro.polygons(m.astype(np.int32), spec, simplify=cell / 2)
    return polys.get(1)


def labels_in(spec, slabs_, step: float, X, Y, H, lab) -> np.ndarray:
    """The tree each point gets in the labelled clouds: its slab's, where the slabs reach; lab elsewhere."""
    r, c = spec.index(X, Y)
    on = r >= 0
    k = np.clip(np.floor(np.maximum(H, 0) / step).astype(np.int64), 0, slabs_.shape[0] - 1)
    out = np.array(lab, dtype=np.int64)
    out[on] = slabs_[k[on], r[on], c[on]]
    return out


def redraw(records: list, X, Y, H, lab, extent, crown_ids, chm, units) -> dict:
    """The airborne scan's trees measured again on the points they ended up with: {tree_id: (outline WKB or None,
    fields)}. Their first outline is the crown seen from above; where crowns were grown in 3D (extent), neighbours
    then took and gave points, and the outline, height and widths stayed behind (Fen's picture, 261219: a crown's
    outline beside its tree). Inside extent a tree is its points; outside it, its crown on the canopy (crown_ids,
    chm). A tree the 3D growing didn't touch isn't in the answer; one left with under 20 points has the
    outline None."""
    x0, y0, x1, y1 = extent
    spec = chm.spec
    ids = np.nan_to_num(crown_ids.values).astype(np.int64)
    r, c = np.nonzero(ids > 0)
    cx, cy = spec.xmin + (c + 0.5) * spec.cell, spec.ymax - (r + 0.5) * spec.cell
    cell_in = (cx >= x0) & (cx <= x1) & (cy >= y0) & (cy <= y1)
    cid, ch = ids[r, c], chm.values[r, c]
    pin = (lab > 0) & (X >= x0) & (X <= x1) & (Y >= y0) & (Y <= y1)
    px, py, ph, pl = X[pin], Y[pin], H[pin], lab[pin]
    touched = set(np.unique(cid[cell_in]).tolist()) | set(np.unique(pl).tolist())
    out = {}
    for rec in records:
        tid = rec["tree_id"]
        if tid not in touched:
            continue
        m, k = pl == tid, (cid == tid) & ~cell_in & np.isfinite(ch)
        x, y, h = np.r_[px[m], cx[k]], np.r_[py[m], cy[k]], np.r_[ph[m], ch[k]]
        if len(x) < 20:
            out[tid] = (None, {})
            continue
        got = {f: v for f, v in measure(x, y, h, units).items() if f != "crown_base" and v is not None}
        old = rec.get("height")
        if old and len(h) and h.max() >= old - units.z_to_crs(FT):
            got.pop("height", None)  # its top is still its own: the height stands
        out[tid] = (outline_of(x, y, units), got)
    return out


def slabs(spec, X, Y, H, lab, base_ids, region, units, step_ft: float = 3.0) -> tuple:
    """The TreeID slabs for labelling the clouds in 3D: (array bands × rows × cols, step, bands).
    Inside `region` (boolean grid: where crowns were grown) each cell of each slab takes the label most
    of its points carry; outside it every slab takes base_ids (the airborne scan's trees, 2D)."""
    step = units.z_to_crs(step_ft * FT)
    top = float(np.nanmax(H)) if len(H) else step
    bands = max(1, int(np.ceil(top / step)) + 1)
    out = np.zeros((bands, *spec.shape), np.uint32)
    out[:] = np.where(region, 0, np.nan_to_num(base_ids).astype(np.uint32))[None]
    r, c = spec.index(X, Y)
    k = np.clip(np.floor(np.maximum(H, 0) / step).astype(np.int64), 0, bands - 1)
    ok = (r >= 0) & (lab > 0)
    r, c, k, lb = r[ok], c[ok], k[ok], lab[ok]
    inside = region[r, c]
    r, c, k, lb = r[inside], c[inside], k[inside], lb[inside]
    if len(lb) == 0:  # no tree points here at all
        return out, step, bands
    # the label most points of each cell of each slab carry
    cell = (k * spec.shape[0] + r) * spec.shape[1] + c
    order = np.lexsort((lb, cell))
    cell, lb = cell[order], lb[order]
    pair = np.r_[True, (cell[1:] != cell[:-1]) | (lb[1:] != lb[:-1])]
    starts = np.flatnonzero(pair)
    counts = np.diff(np.r_[starts, len(cell)])
    pc, pl = cell[starts], lb[starts]
    best = np.lexsort((-counts, pc))
    pc, pl = pc[best], pl[best]
    first = np.r_[True, pc[1:] != pc[:-1]]
    flat = out.reshape(-1)
    flat[pc[first]] = pl[first].astype(np.uint32)
    fill_gaps_in_slabs(out, region, int(round(units.to_crs(3 * FT) / spec.cell)))
    return out, step, bands


def fill_gaps_in_slabs(out, region, reach_cells: int):
    """Crowns were grown on a sample of the points, so many cells of a crown hold no sampled point and
    would label nothing (Fen's first run: 97% of the tree points had no TreeID). Each empty cell inside
    the region takes the label of the nearest labelled cell in its slab within reach_cells, or else of
    the slab above or below it."""
    from scipy import ndimage as ndi

    bands = out.shape[0]
    for k in range(bands):
        a = out[k]
        empty = (a == 0) & region
        if not empty.any() or not (a > 0).any():
            continue
        d, (ri, ci) = ndi.distance_transform_edt(a == 0, return_indices=True)
        take = empty & (d <= reach_cells)
        a[take] = a[ri[take], ci[take]]
    for k in range(min(3, bands), bands):  # still empty: the slab above or below (not near the ground: cars, shrubs)
        a = out[k]
        empty = (a == 0) & region
        for j in (k - 1, k + 1):
            if 0 <= j < bands and empty.any():
                take = empty & (out[j] > 0)
                a[take] = out[j][take]
                empty &= ~take


def write_slabs(path, spec, arr) -> list:
    """The slabs as one single-band GeoTIFF per slab (path_00.tif, path_01.tif ...); returns their paths.
    (One file per slab: PDAL's colorization reads only the first band of a multi-band file, whatever band
    it is asked for: found with PDAL 2.10 on Fen's first run, where almost no point got its TreeID.)"""
    from pathlib import Path

    from osgeo import gdal

    from .grids import gdal_errors

    base = Path(path)
    for old in base.parent.glob(base.stem + "_*.tif"):
        old.unlink()
    out = []
    with gdal_errors():
        for k in range(arr.shape[0]):
            p = base.parent / f"{base.stem}_{k:02d}.tif"
            ds = gdal.GetDriverByName("GTiff").Create(
                str(p), spec.width, spec.height, 1, gdal.GDT_UInt32, ["COMPRESS=DEFLATE", "TILED=YES"]
            )
            ds.SetGeoTransform(spec.geotransform)
            if spec.wkt:
                ds.SetProjection(spec.wkt)
            ds.GetRasterBand(1).WriteArray(arr[k])
            ds.FlushCache()
            ds = None
            out.append(str(p))
    return out
