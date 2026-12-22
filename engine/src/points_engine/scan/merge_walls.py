#!/usr/bin/env python3
"""Merge tier "shared walls": place a scan that overlaps another only in a small part
(Fen, 2026-12-09: "only judge the fit based on what is shared").

Why: on Woodland, the barn-and-field scan sees the house only at one corner of its walk, and the
indoor house scans see the outside of the house only at their start (Fen starts every indoor
scan outside, showing the building corners, for this reason). The merge's tiers 1 and 2 score
the whole scan, so a small shared part that fits well still loses to the rest of the scan
(lawn, trees, rooms) that has nothing to match. This tier works from the few strong surfaces
both scans saw: the building walls.

  1. Walls: in each scan (levelled), the flat vertical surfaces are found as wall segments:
     dominant wall directions from the normals, then for each direction the planes (peaks of
     the offset histogram), split into pieces where they have gaps. Each segment has a
     direction, a line, a length and a height.
  2. Hypotheses by voting: a pair of non-parallel walls in one scan and a pair at the same angle
     in the other fix heading and shift (corner onto corner). Every such pairing votes; the
     right answer gets votes from many pairings (all the walls that agree), a wrong one from
     few.
  3. Scored on walls only: each top hypothesis is scored by the wall area the two scans then
     share (source wall points within 15 cm of the other's walls, in 0.5 m cells), and fitted
     (level-only ICP, the merge's icp_level) on the points near the shared walls only.
  4. Judged on the shared part only: in the region both saw, the share within 10 cm and the
     median distance (as the other tiers), plus: a minimum shared wall area, shared walls in
     two directions at least 30 deg apart (else the shift along a single wall is free), and a
     clear winner (the next answer landing elsewhere shares clearly less wall).
  Optionally the scan is first cut to the part seen from the start of its walk (`start_s`):
  tried automatically when the whole scan is not placed.
Refusing is fine: the next tier is Fen's transform points.
"""
from __future__ import annotations

import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree

from . import merge_scans as M

VOXEL = 0.10            # wall extraction, m
MIN_SEG_LEN = 2.0       # m along the wall
MIN_SEG_HEIGHT = 1.0    # m of vertical extent
MAX_SEGMENTS = 60       # strongest per scan
MIN_PAIR_ANGLE = 30.0   # deg between the two walls of a pair
ANGLE_TOL = 3.0         # deg, pair angle agreement
VOTE_YAW = 2.0          # deg bins
VOTE_XY = 0.5           # m bins
N_HYPOTHESES = 30
N_FIT = 6
WALL_TOL = 0.15         # m, a source wall point "on" a target wall
AREA_CELL = 0.5         # m, wall area counted in cells along x height
MIN_SHARED_WALL_M2 = 15.0
MIN_SHARED_DIRECTIONS_DEG = 30.0
CLEAR_WINNER = 1.5      # best net wall agreement / next answer elsewhere
MAX_CONFLICT = 0.25     # walls standing on the other's open ground / walls that agree
NEAR = 3.0              # m around the shared walls for the fine fit


def _down(P, N, v=VOXEL):
    key = np.floor(P / v).astype(np.int64)
    k = (key[:, 0] * 1_000_003 + key[:, 1]) * 1_000_033 + key[:, 2]
    _, first = np.unique(k, return_index=True)
    return P[first], N[first]


def wall_points(P, N, v=VOXEL, k=12, min_planarity=0.6):
    """Flat vertical-surface points (levelled scan): normal near horizontal, neighbourhood a
    plane. Returns points and unit horizontal normals."""
    m = np.abs(N[:, 2]) < 0.3
    W, WN = _down(P[m], N[m], v)
    if len(W) < k + 1:
        return W, WN[:, :2]
    _, j = cKDTree(W).query(W, k=k, workers=-1)
    Q = W[j] - W[j].mean(1, keepdims=True)
    ev = np.linalg.eigvalsh(np.einsum("nki,nkj->nij", Q, Q) / k)
    plan = (ev[:, 1] - ev[:, 0]) / np.maximum(ev[:, 2], 1e-12)
    keep = plan >= min_planarity
    n2 = WN[keep][:, :2]
    n2 = n2 / np.maximum(np.linalg.norm(n2, axis=1, keepdims=True), 1e-9)
    return W[keep], n2


def segments(W, n2, max_dirs=8, dir_tol=4.0, off_bin=0.05, gap=1.0):
    """Wall segments: list of dicts {theta (line direction, rad, mod pi), p0, p1 (2D ends),
    centre, length, height, n (points)}, strongest first (length x height)."""
    if len(W) < 50:
        return []
    phi = np.mod(np.arctan2(n2[:, 1], n2[:, 0]), np.pi)  # normal direction, mod 180
    hist, _ = np.histogram(phi, bins=180, range=(0, np.pi))
    hs = hist.astype(float)
    hs = hs + np.roll(hs, 1) + np.roll(hs, -1)
    used = np.zeros(len(W), bool)
    out = []
    for _ in range(max_dirs):
        b = int(hs.argmax())
        if hs[b] < 50:
            break
        ph = (b + 0.5) * np.pi / 180
        d = np.abs((phi - ph + np.pi / 2) % np.pi - np.pi / 2)
        sel = (d < np.radians(dir_tol)) & ~used
        for bb in range(b - 6, b + 7):
            hs[bb % 180] = 0
        if sel.sum() < 50:
            continue
        nrm = np.array([np.cos(ph), np.sin(ph)])
        along = np.array([-nrm[1], nrm[0]])
        Ws = W[sel]
        idx = np.flatnonzero(sel)
        s = Ws[:, :2] @ nrm
        lo = s.min()
        oh, _ = np.histogram(s, bins=max(1, int((s.max() - lo) / off_bin) + 1),
                             range=(lo, lo + (int((s.max() - lo) / off_bin) + 1) * off_bin))
        oh = oh.astype(float)
        sm = oh + np.roll(oh, 1) + np.roll(oh, -1)
        taken = np.zeros(len(Ws), bool)
        for _p in range(40):
            j = int(sm.argmax())
            if sm[j] < 30:
                break
            s0 = lo + (j + 0.5) * off_bin
            sm[max(0, j - 3):j + 4] = 0
            on = (np.abs(s - s0) < 0.12) & ~taken
            if on.sum() < 30:
                continue
            taken |= on
            used[idx[on]] = True
            Q = Ws[on]
            t = Q[:, :2] @ along
            o = np.argsort(t)
            t, Q = t[o], Q[o]
            cut = np.flatnonzero(np.diff(t) > gap)
            for a, bnd in zip(np.r_[0, cut + 1], np.r_[cut + 1, len(t)]):
                tt, QQ = t[a:bnd], Q[a:bnd]
                if len(tt) < 20:
                    continue
                L = tt[-1] - tt[0]
                H = np.percentile(QQ[:, 2], 95) - np.percentile(QQ[:, 2], 5)
                if L < MIN_SEG_LEN or H < MIN_SEG_HEIGHT:
                    continue
                c = QQ[:, :2].mean(0)
                # refine the line through its own points
                X = QQ[:, :2] - c
                w, v = np.linalg.eigh(X.T @ X)
                u = v[:, 1]
                tu = X @ u
                out.append({"theta": float(np.mod(np.arctan2(u[1], u[0]), np.pi)),
                            "centre": c, "p0": c + u * tu.min(), "p1": c + u * tu.max(),
                            "length": float(L), "height": float(H), "n": int(len(tt))})
    out.sort(key=lambda g: -g["length"] * g["height"])
    return out[:MAX_SEGMENTS]


def _intersect(c1, t1, c2, t2):
    """Intersection of lines (point, direction angle)."""
    u1 = np.array([np.cos(t1), np.sin(t1)])
    u2 = np.array([np.cos(t2), np.sin(t2)])
    A = np.c_[u1, -u2]
    det = np.linalg.det(A)
    if abs(det) < 1e-6:
        return None
    a = np.linalg.solve(A, c2 - c1)
    return c1 + a[0] * u1


def _pairs(segs, ordered, max_corner_m=30.0):
    """Non-parallel wall pairs: (i, j, theta_i, angle between, corner xy)."""
    out = []
    for i in range(len(segs)):
        for j in range(len(segs)):
            if i == j or (not ordered and j < i):
                continue
            a, b = segs[i], segs[j]
            dlt = np.degrees(np.mod(b["theta"] - a["theta"], np.pi))
            if min(dlt, 180 - dlt) < MIN_PAIR_ANGLE:
                continue
            X = _intersect(a["centre"], a["theta"], b["centre"], b["theta"])
            if X is None or _dist_to_seg(X, a) > max_corner_m or _dist_to_seg(X, b) > max_corner_m:
                continue
            out.append((i, j, a["theta"], dlt, X))
    return out


def _samples(segs, step=0.25):
    """Points every `step` along each segment, with its normal angle (mod pi)."""
    xy, ang = [], []
    for g in segs:
        L = np.linalg.norm(g["p1"] - g["p0"])
        t = np.arange(0, L + 1e-9, step) / max(L, 1e-9)
        xy.append(g["p0"] + np.outer(t, g["p1"] - g["p0"]))
        ang.append(np.full(len(t), np.mod(g["theta"] + np.pi / 2, np.pi)))
    return np.vstack(xy), np.concatenate(ang)


class _WallGrid:
    """Top view of one scan's walls: occupied cells per normal-direction bin (10 deg), grown
    by one cell, for fast scoring of many hypotheses."""

    def __init__(self, W, n2, cell=0.25, nbins=18, G=None, V=None):
        self.cell, self.nbins = cell, nbins
        allp = W[:, :2] if G is None or not len(G) else np.vstack([W[:, :2], G[:, :2]])
        self.lo = allp.min(0) - 1.0
        ij = np.floor((W[:, :2] - self.lo) / cell).astype(int)
        self.shape = tuple(np.floor((allp - self.lo) / cell).astype(int).max(0) + 3)
        phi = np.mod(np.arctan2(n2[:, 1], n2[:, 0]), np.pi)
        bn = (phi / np.pi * nbins).astype(int) % nbins
        g = np.zeros((nbins,) + self.shape, bool)
        g[bn, ij[:, 0], ij[:, 1]] = True
        g = ndimage.binary_dilation(g, structure=np.ones((1, 3, 3), bool))
        # neighbouring direction bins count too (a wall at a bin edge)
        self.g = g | np.roll(g, 1, axis=0) | np.roll(g, -1, axis=0)
        # free space: ground this scan saw (grown 0.5 m: the lidar's rings leave gaps), with no
        # vertical surface of any kind (walls, trees, posts: V) within 1 m. A wall of the other
        # scan standing there is a contradiction: this scan would have seen it.
        self.free = np.zeros(self.shape, bool)
        if G is not None and len(G):
            gij = np.floor((G[:, :2] - self.lo) / cell).astype(int)
            self.free[gij[:, 0], gij[:, 1]] = True
            self.free = ndimage.binary_dilation(self.free, iterations=2)
            occ = np.zeros(self.shape, bool)
            Vv = W if V is None or not len(V) else V
            vij = np.floor((Vv[:, :2] - self.lo) / cell).astype(int)
            ok = ((vij >= 0) & (vij < np.array(self.shape))).all(1)
            occ[vij[ok, 0], vij[ok, 1]] = True
            self.free &= ~ndimage.binary_dilation(occ, iterations=4)

    def score(self, xy, ang):
        """xy: (H, K, 2), ang: (H, K): per hypothesis, samples on a parallel wall (agree) and
        samples on this scan's open ground (conflict)."""
        ij = np.floor((xy - self.lo) / self.cell).astype(int)
        ok = ((ij[..., 0] >= 0) & (ij[..., 1] >= 0) & (ij[..., 0] < self.shape[0])
              & (ij[..., 1] < self.shape[1]))
        bn = (np.mod(ang, np.pi) / np.pi * self.nbins).astype(int) % self.nbins
        hit = np.zeros(ok.shape, bool)
        hit[ok] = self.g[bn[ok], ij[..., 0][ok], ij[..., 1][ok]]
        bad = np.zeros(ok.shape, bool)
        bad[ok] = self.free[ij[..., 0][ok], ij[..., 1][ok]]
        return hit.sum(1), bad.sum(1)


def vote(src, dst, grid=None, chunk=4000):
    """Heading + shift hypotheses from wall-pair correspondences: a pair of non-parallel walls
    in one scan matched to a pair at the same angle in the other fixes heading and shift
    (corner onto corner). EVERY such pairing is scored by how much of the source's walls then
    lands on the other's walls (top view, parallel), and the best distinct ones are returned:
    [(yaw rad, txy, score)]. (A first version kept only the most-voted bins: on Woodland the many
    right-angled buildings outvoted the true answer, which then never got scored.)"""
    ps, pd = _pairs(src, False), _pairs(dst, True)
    if not ps or not pd:
        return []
    ds = np.array([p[3] for p in ps])
    dd = np.array([p[3] for p in pd])
    diff = np.abs(((ds[:, None] - dd[None, :]) + 90) % 180 - 90)
    I, J = np.nonzero(diff < ANGLE_TOL)
    if not len(I):
        return []
    ta = np.array([p[2] for p in ps])[I]
    tc = np.array([p[2] for p in pd])[J]
    Xs = np.array([p[4] for p in ps])[I]
    Xd = np.array([p[4] for p in pd])[J]
    yaw = np.mod(np.r_[tc - ta, tc - ta + np.pi], 2 * np.pi)
    Xs, Xd = np.r_[Xs, Xs], np.r_[Xd, Xd]
    c, s_ = np.cos(yaw), np.sin(yaw)
    t = Xd - np.c_[c * Xs[:, 0] - s_ * Xs[:, 1], s_ * Xs[:, 0] + c * Xs[:, 1]]
    # one per (1 deg, 0.25 m) bin
    key = np.c_[np.floor(np.degrees(yaw)), np.floor(t / 0.25)].astype(np.int64)
    _, first = np.unique(key, axis=0, return_index=True)
    yaw, t = yaw[first], t[first]
    if grid is None:
        return [(float(y), tt, 0.0) for y, tt in zip(yaw[:N_HYPOTHESES], t[:N_HYPOTHESES])]
    sxy, sang = _samples(src)
    if len(sxy) > 3000:
        k = np.linspace(0, len(sxy) - 1, 3000).astype(int)
        sxy, sang = sxy[k], sang[k]
    sc = np.zeros(len(yaw))
    for a in range(0, len(yaw), chunk):
        y = yaw[a:a + chunk]
        cy, sy = np.cos(y)[:, None], np.sin(y)[:, None]
        X = np.stack([cy * sxy[:, 0] - sy * sxy[:, 1] + t[a:a + chunk, :1],
                      sy * sxy[:, 0] + cy * sxy[:, 1] + t[a:a + chunk, 1:]], -1)
        agree, conflict = grid.score(X, sang[None, :] + y[:, None])
        sc[a:a + chunk] = agree - 2 * conflict
    order = np.argsort(-sc)
    out = []
    for k in order:
        if any(abs((np.degrees(yaw[k] - o[0]) + 180) % 360 - 180) < 3
               and np.linalg.norm(t[k] - o[1]) < 1.5 for o in out):
            continue
        out.append((float(yaw[k]), t[k], float(sc[k])))
        if len(out) == N_HYPOTHESES:
            break
    return out


def _dist_to_seg(X, s):
    a, b = s["p0"], s["p1"]
    ab = b - a
    t = np.clip((X - a) @ ab / max(ab @ ab, 1e-9), 0, 1)
    return float(np.linalg.norm(X - (a + t * ab)))


def shared_walls(Ws, n2s, T, dst_tree, dst_n2):
    """Wall area the two scans share at T (m2), and the spread of the shared walls' directions
    (deg): source wall points within WALL_TOL of a destination wall point with a parallel
    normal, counted in AREA_CELL cells (along x height)."""
    P = M.apply(T, Ws)
    n = n2s @ T[:2, :2].T
    d, j = dst_tree.query(P, distance_upper_bound=WALL_TOL, workers=-1)
    ok = np.isfinite(d)
    if ok.sum() < 20:
        return 0.0, 0.0, int(ok.sum())
    par = np.abs(np.einsum("ij,ij->i", n[ok], dst_n2[j[ok]])) > 0.9
    Q, nq = P[ok][par], n[ok][par]
    if len(Q) < 20:
        return 0.0, 0.0, int(len(Q))
    cells = np.unique(np.floor(Q / AREA_CELL).astype(np.int64), axis=0)
    area = len(cells) * AREA_CELL * AREA_CELL
    # direction spread: dominant normal directions among the shared points
    phi = np.degrees(np.mod(np.arctan2(nq[:, 1], nq[:, 0]), np.pi))
    h, _ = np.histogram(phi, bins=36, range=(0, 180))
    strong = np.flatnonzero(h >= max(20, 0.1 * h.max())) * 5 + 2.5
    spread = 0.0
    for a in strong:
        for b in strong:
            dlt = abs(a - b) % 180
            spread = max(spread, min(dlt, 180 - dlt))
    return float(area), float(spread), int(len(Q))


def near_shared(P, other_tree, r=NEAR):
    d, _ = other_tree.query(P, distance_upper_bound=r, workers=-1)
    return np.isfinite(d)


def start_crop(P, path_xy, start_s=None, times=None, radius=12.0):
    """Points within `radius` (horizontal) of the path during its first start_s seconds. A
    stand-in for "seen during the first start_s seconds": the cleaned cloud keeps no per-point
    time, so inside a small house (all within a few metres of the start) it cannot separate the
    outdoor start from the rooms."""
    if path_xy is None or times is None or start_s is None:
        return np.ones(len(P), bool)
    m = times - times[0] <= start_s
    d, _ = cKDTree(path_xy[m]).query(P[:, :2], distance_upper_bound=radius, workers=-1)
    return np.isfinite(d)


def place(P, N, tP, tN, start_s=None, path=None, log=None):
    """Try to place P (levelled scan, local) onto tP (placed scans). Returns (ok, T, info).
    `path`: (times, xy) of the scan's walk in the same frame as P, for the start crop."""
    log = log or (lambda *a: None)
    keep = np.ones(len(P), bool)
    if start_s is not None and path is not None:
        keep = start_crop(P, path[1], start_s, path[0])
        if keep.mean() > 0.9:  # the start's surroundings are nearly the whole scan: no new try
            return False, None, {"method": "2b shared walls", "start_s": start_s, "placed": False,
                                 "why": f"the part near the first {start_s:.0f} s of the walk is "
                                        f"{keep.mean():.0%} of the scan: same as the whole"}
    Ps, Ns = P[keep], N[keep]
    Ws, n2s = wall_points(Ps, Ns)
    Wd, n2d = wall_points(tP, tN)
    info = {"method": "2b shared walls", "start_s": start_s,
            "wall_points": [int(len(Ws)), int(len(Wd))]}
    if len(Ws) < 200 or len(Wd) < 200:
        return False, None, {**info, "placed": False, "why": "too few wall points"}
    ss, sd = segments(Ws, n2s), segments(Wd, n2d)
    info["wall_segments"] = [len(ss), len(sd)]
    if len(ss) < 2 or len(sd) < 2:
        return False, None, {**info, "placed": False, "why": "fewer than two wall segments"}
    gs, gd = _ground_pts(Ps, Ns), _ground_pts(tP, tN)
    grid_d = _WallGrid(Wd, n2d, G=gd, V=_vertical_pts(tP, tN))
    grid_s = _WallGrid(Ws, n2s, G=gs, V=_vertical_pts(Ps, Ns))
    samp_s, samp_d = _samples(ss), _samples(sd)
    hyp = vote(ss, sd, grid_d)
    info["hypotheses"] = len(hyp)
    if not hyp:
        return False, None, {**info, "placed": False, "why": "no wall pairs to match"}

    def consistency(T):
        """Metres of wall (top view) each scan's walls agree with the other's, and metres that
        stand on the other's open ground, both ways."""
        yaw = np.arctan2(T[1, 0], T[0, 0])
        a1, c1 = grid_d.score(M.apply(T, np.c_[samp_s[0], np.zeros(len(samp_s[0]))])[None, :, :2],
                              samp_s[1][None] + yaw)
        Ti = np.linalg.inv(T)
        a2, c2 = grid_s.score(M.apply(Ti, np.c_[samp_d[0], np.zeros(len(samp_d[0]))])[None, :, :2],
                              samp_d[1][None] - yaw)
        step = 0.25
        return (float(a1[0] + a2[0]) * step, float(c1[0] + c2[0]) * step)

    dtree = cKDTree(Wd)
    scored = []
    for yaw, t, v in hyp:
        T = np.eye(4)
        T[:2, :2] = M.rot2(yaw)
        T[:2, 3] = t
        T[2, 3] = M.ground_dz(M.apply(T, Ps[:: max(1, len(Ps) // 300000)]),
                              Ns[:: max(1, len(Ps) // 300000)], tP, tN)
        agree, conflict = consistency(T)
        scored.append((agree - 2 * conflict, T, float(np.degrees(yaw)), v))
    scored.sort(key=lambda r: -r[0])
    log(f"  shared walls: {len(hyp)} hypotheses, best net wall agreement "
        f"{[round(s[0], 1) for s in scored[:6]]} m")
    # fine fit of the best few on the points near the shared walls
    tdown, tdownN = _down(tP, tN, 0.05)
    fits = []
    for net0, T0, hd, v in scored[:N_FIT]:
        if net0 <= 0:
            continue
        # source points within NEAR of the other scan's walls at this guess
        near_s = near_shared(M.apply(T0, Ps), dtree)
        sub, subN = _down(Ps[near_s], Ns[near_s], 0.05)
        if len(sub) < 500:
            continue
        near_t = near_shared(tdown, cKDTree(M.apply(T0, sub)))
        D, DN = tdown[near_t], tdownN[near_t]
        if len(D) < 500:
            continue
        T = T0.copy()
        for vx, dist in ((0.3, 1.0), (0.1, 0.4), (0.05, 0.12)):
            S1, _ = _down(sub, subN, vx)
            T = M.icp_level(S1, D, DN, T, dist)
        share, med, ncommon = wall_agreement(Ws, n2s, T, dtree, n2d)
        area, spread, nsh = shared_walls(Ws, n2s, T, dtree, n2d)
        agree, conflict = consistency(T)
        fits.append({"T": T, "T0": T0, "heading_deg": round(float(np.degrees(
            np.arctan2(T[1, 0], T[0, 0]))), 2), "start_score": round(net0, 1),
            "agree_m": round(agree, 1), "conflict_m": round(conflict, 1),
            "net_m": round(agree - 2 * conflict, 1),
            "shared_wall_m2": round(area, 1), "shared_directions_deg": round(spread, 1),
            "walls_within_10cm": round(share, 3),
            "walls_median_cm": None if med is None else round(med, 1),
            "wall_points_compared": ncommon})
    if not fits:
        return False, None, {**info, "placed": False, "why": "no hypothesis survived the fit"}
    fits.sort(key=lambda f: -f["net_m"])
    best = fits[0]
    T = best["T"]

    def elsewhere(Tb):
        dyaw = abs((np.degrees(np.arctan2(Tb[1, 0], Tb[0, 0]) - np.arctan2(T[1, 0], T[0, 0]))
                    + 180) % 360 - 180)
        return dyaw > 10 or np.linalg.norm(Tb[:2, 3] - T[:2, 3]) > 2.0
    second = max([f["net_m"] for f in fits[1:] if elsewhere(f["T"])], default=0.0)
    tilt = float(np.degrees(np.arccos(np.clip(T[2, 2], -1, 1))))
    checks = {
        "overlap": best["walls_within_10cm"] >= M.MIN_OVERLAP,
        "close": best["walls_median_cm"] is not None and best["walls_median_cm"] <= M.MAX_MEDIAN_CM,
        "shared_wall_area": best["shared_wall_m2"] >= MIN_SHARED_WALL_M2,
        "two_wall_directions": best["shared_directions_deg"] >= MIN_SHARED_DIRECTIONS_DEG,
        "free_space": best["conflict_m"] <= MAX_CONFLICT * best["agree_m"],
        "clear_winner": best["net_m"] >= CLEAR_WINNER * max(second, 0.0),
        "level": tilt <= M.MAX_TILT_DEG}
    info.update({"heading_deg": best["heading_deg"], "shared_wall_m2": best["shared_wall_m2"],
                 "shared_directions_deg": best["shared_directions_deg"],
                 "walls_within_10cm": best["walls_within_10cm"],
                 "walls_median_cm": best["walls_median_cm"],
                 "agree_m": best["agree_m"], "conflict_m": best["conflict_m"],
                 "net_m": best["net_m"], "next_elsewhere_net_m": round(second, 1),
                 "icp_moved_from_start_m": round(float(np.linalg.norm(T[:3, 3] - best["T0"][:3, 3])), 2),
                 "tilt_deg": round(tilt, 2), "checks": checks,
                 "fits": [{k: v for k, v in f.items() if k not in ("T", "T0")} for f in fits],
                 "placed": all(checks.values())})
    return all(checks.values()), T, info


def _vertical_pts(P, N, v=0.25):
    m = np.abs(N[:, 2]) < 0.5
    V, _ = _down(P[m], N[m], v)
    return V


def _ground_pts(P, N, v=0.25):
    m = np.abs(N[:, 2]) > 0.9
    G, _ = _down(P[m], N[m], v)
    return G


def wall_agreement(Ws, n2s, T, dst_tree, dst_n2, region=0.5, tol=0.10):
    """Judged on the shared walls only: source wall points within `region` of a parallel wall of
    the other scan; the share of them within `tol`, their median distance (cm), and how many."""
    P = M.apply(T, Ws)
    n = n2s @ T[:2, :2].T
    d, j = dst_tree.query(P, distance_upper_bound=region, workers=-1)
    ok = np.isfinite(d)
    if ok.sum() < 200:
        return 0.0, None, int(ok.sum())
    par = np.abs(np.einsum("ij,ij->i", n[ok], dst_n2[j[ok]])) > 0.9
    dd = d[ok][par]
    if len(dd) < 200:
        return 0.0, None, int(len(dd))
    return float((dd < tol).mean()), float(np.median(dd) * 100), int(len(dd))


def place_tiered(P, N, tP, tN, path=None, log=None, starts=(None, 90.0, 180.0)):
    """The whole scan first; if refused, the part seen from the start of the walk."""
    tried = []
    P, N = _down(P, np.asarray(N, np.float64), 0.05)
    tP, tN = _down(tP, np.asarray(tN, np.float64), 0.05)
    for s in starts:
        if s is not None and path is None:
            continue
        ok, T, info = place(P, N, tP, tN, start_s=s, path=path, log=log)
        if ok:
            return True, T, {**info, "tried_before": tried}
        tried.append(info)
    last = dict(tried[-1])
    last["tried_before"] = tried[:-1]
    return False, None, last


def walk(work, level_matrix=None):
    """The scan's walk (times, xy) in its local frame, levelled like the merge levels it."""
    import json
    geo = json.loads((work / "georeference" / "transform.json").read_text())
    f = work / "georeference" / "poses_utm.tum"
    if not f.exists():
        return None
    a = np.loadtxt(f, comments="#")
    xyz = a[:, 1:4] - np.array(geo["local_origin_utm"])
    if level_matrix is not None:
        xyz = M.apply(level_matrix, xyz)
    return a[:, 0], xyz[:, :2]
