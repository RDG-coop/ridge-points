#!/usr/bin/env python3
"""Merge several scans of one site into one coloured point cloud (Fen, 2026-12-09).

Fen's field practice: several scans per site (the whole property; again without GNSS; a porch in
detail; inside a barn), to cover everything and keep each walk short. This stage places every
scan in the frame of one ANCHOR scan (normally the one with GNSS) by matching their overlap, and
combines them so each fills the others' holes.

Each scan has been through the pipeline on its own, up to `clean` (a scan without GNSS in its
levelled local frame, D32). All are levelled by gravity, so only heading, east, north and height
are unknown, as in align3dep:
  0. Level by walls (2026-12-09): the accelerometer levelling was found off by 0.6-0.7 deg on
     Coastal's Farmhouse and Porch (in opposite directions, so 1.3-1.6 deg between them). Building
     walls are vertical, so the direction perpendicular to all wall normals is "up"; every scan
     with enough walls (MIN_WALL_POINTS, and a clear answer) is turned so that is +Z. The turn is
     part of each scan's transform (the anchor's too).
  1. Coarse, no starting guess needed: top views of the vertical surfaces (walls, posts, trunks)
     at 20 cm cells; for every heading (2 deg steps, then 0.25) the best shift by FFT
     cross-correlation. The answer is judged: the next separate candidate (more than 2 m or 10
     deg away) should score clearly lower (ratio >= MIN_RATIO); a weaker ratio is accepted
     only when the fine fit then overlaps strongly (>= STRONG_OVERLAP within 10 cm), which a
     wrong coarse answer cannot give.
  2. Height from ground against ground (the most common difference, as align3dep).
  3. Fine: point-to-plane ICP at 30, 10 and 5 cm, turning only about the vertical and shifting
     (4 degrees of freedom), since step 0 levelled every scan: the first version let ICP tilt
     too (Open3D, 6 dof), and it leaned the Coastal porch scans 1.1-1.7 deg to fit bent lawn
     (Fen's QGIS profiles, 2026-12-09). FREE_TILT = True restores that; MAX_TILT_DEG then
     guards it.
  Scans are placed greedily: each round, every unplaced scan is tried against everything placed
  so far (so the barn interior can hang on a porch scan that sees its door), and the best one
  that passes the checks is added. A scan that never passes is reported, not forced in.
  The checks after ICP: overlap (share of its points within 10 cm of the others, in the region
  both saw) >= MIN_OVERLAP, and the median distance there <= MAX_MEDIAN_CM.
Then the merge: on a 3 cm grid, where several scans have points in one cell, only the scan with
the most points there is kept (it saw that spot closest or longest); colours are never averaged
across scans (light changes between them). Points are kept at their own spacing.
The doubled-wall check: in each pair's common region, wall points of one scan against the
other's, per 15 m tile. A rigid placement cannot remove drift INSIDE a scan; if it is there it
shows as tiles whose median grows well above the fine-ICP floor (a few cm).

Writes <out>/: cloud_merged_local.ply (anchor's local metres, levelled by walls),
cloud_merged.las (map, if the anchor is placed: its export placement), transform_<scan>.npy
(scan local -> merged frame, including the wall levelling; the anchor's is its levelling),
top_by_scan.png (colour = scan), top_colour.png, report.json (DONE.json).
Usage: python -m points_engine.scan.merge_scans --anchor <work> --scans <work> <work> ... --out <dir>
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage
from scipy.spatial import cKDTree

from .colorize import read_ply, write_las, write_ply, topview

CELL = 0.2          # top-view cell for the coarse search, m
MIN_RATIO = 1.25    # best / next separate candidate, coarse search
MIN_OVERLAP = 0.25  # after ICP, in the common region
MAX_MEDIAN_CM = 5.0
MAX_TILT_DEG = 2.5  # levelling of one scan is uncertain by ~0.5-1 deg (Coastal, 2026-12-09)
STRONG_OVERLAP = 0.5
FREE_TILT = False   # 2026-12-09: the fine fit keeps scans level (turn about vertical + shift)
MIN_WALL_POINTS = 50000
MAX_WALL_SPREAD = 0.1   # smallest/next eigenvalue of wall normals: small = a clear "up"
GRID = 0.03         # merge grid, m
FT = 1 / 0.3048
SCAN_COLOURS = [(230, 25, 75), (60, 180, 75), (0, 130, 200), (245, 130, 48), (145, 30, 180),
                (70, 240, 240), (240, 50, 230), (128, 128, 0)]


def load(work: Path):
    r = read_ply(work / "clean" / "cloud_clean_local.ply")
    P = np.c_[r["x"], r["y"], r["z"]].astype(np.float64)
    rgb = np.c_[r["red"], r["green"], r["blue"]].astype(np.uint8)
    N = np.c_[r["nx"], r["ny"], r["nz"]].astype(np.float32)
    return P, rgb, N


def level_by_walls(P, N):
    """The rotation (4x4, about the centroid) that makes this scan's walls vertical, its tilt
    in degrees, and whether it was used."""
    w = N[np.abs(N[:, 2]) < 0.3].astype(np.float64)
    if len(w) < MIN_WALL_POINTS:
        return np.eye(4), None, False
    w = w[:: max(1, len(w) // 500000)]
    ev, vec = np.linalg.eigh(w.T @ w / len(w))
    up = vec[:, 0] * np.sign(vec[2, 0])
    if ev[0] / ev[1] > MAX_WALL_SPREAD:
        return np.eye(4), None, False
    from scipy.spatial.transform import Rotation
    R, _ = Rotation.align_vectors([[0, 0, 1]], [up])
    T = np.eye(4)
    T[:3, :3] = R.as_matrix()
    c = P.mean(0)
    T[:3, 3] = c - T[:3, :3] @ c
    return T, float(np.degrees(np.arccos(np.clip(up[2], -1, 1)))), True


def raster(xy, lo, shape):
    ij = np.floor((xy - lo) / CELL).astype(int)
    ok = (ij[:, 0] >= 0) & (ij[:, 1] >= 0) & (ij[:, 0] < shape[1]) & (ij[:, 1] < shape[0])
    img = np.zeros(shape, np.float32)
    np.add.at(img, (ij[ok, 1], ij[ok, 0]), 1.0)
    return (img > 0).astype(np.float32)


def rot2(yaw):
    c, s = np.cos(yaw), np.sin(yaw)
    return np.array([[c, -s], [s, c]])


def coarse(src_walls, dst_walls, n_candidates=0):
    """Heading and shift of src onto dst from vertical-surface top views. Returns the best
    (yaw, shift xy about src centre) and the ratio to the next separate candidate."""
    cs = src_walls.mean(0)
    lo = dst_walls.min(0) - 40.0
    hi = dst_walls.max(0) + 40.0
    shape = (int((hi[1] - lo[1]) / CELL) + 1, int((hi[0] - lo[0]) / CELL) + 1)
    D = raster(dst_walls, lo, shape)
    FD = np.fft.rfft2(D)
    centre = (lo + hi) / 2

    def score(yaw):
        S = raster((src_walls - cs) @ rot2(yaw).T + centre, lo, shape)
        corr = np.fft.irfft2(FD * np.conj(np.fft.rfft2(S)), s=shape)
        k = np.unravel_index(int(corr.argmax()), shape)
        dy = k[0] if k[0] <= shape[0] // 2 else k[0] - shape[0]
        dx = k[1] if k[1] <= shape[1] // 2 else k[1] - shape[1]
        return float(corr.max()), np.array([dx, dy]) * CELL, corr

    results = []
    for yaw in np.radians(np.arange(0, 360, 2.0)):
        v, sh, _ = score(yaw)
        results.append((v, yaw, sh))
    results.sort(key=lambda r: -r[0])
    best = results[0]
    for yaw in best[1] + np.radians(np.arange(-2, 2.01, 0.25)):
        v, sh, _ = score(yaw)
        if v > best[0]:
            best = (v, yaw, sh)
    # the next separate candidate: another heading more than 10 deg away, or the same
    # heading's correlation away from its peak by more than 2 m
    other = [r[0] for r in results
             if abs((np.degrees(r[1] - best[1]) + 180) % 360 - 180) > 10]
    _, _, corr = score(best[1])
    k = np.unravel_index(int(corr.argmax()), corr.shape)
    yy, xx = np.ogrid[:corr.shape[0], :corr.shape[1]]
    dyy = np.minimum(np.abs(yy - k[0]), corr.shape[0] - np.abs(yy - k[0]))
    dxx = np.minimum(np.abs(xx - k[1]), corr.shape[1] - np.abs(xx - k[1]))
    far = np.hypot(dyy, dxx) * CELL > 2.0
    loc = (corr == ndimage.maximum_filter(corr, size=9)) & far
    other.append(float(corr[loc].max()) if loc.any() else 0.0)
    runner = max(other)
    yaw, shift = best[1], best[2]
    T = np.eye(4)
    T[:2, :2] = rot2(yaw)
    T[:2, 3] = centre + shift - rot2(yaw) @ cs
    if n_candidates:
        cands, seen = [], []
        for v, y, sh in results:  # best first; headings more than 10 deg apart
            if any(abs((np.degrees(y - z) + 180) % 360 - 180) <= 10 for z in seen):
                continue
            seen.append(y)
            C = np.eye(4)
            C[:2, :2] = rot2(y)
            C[:2, 3] = centre + sh - rot2(y) @ cs
            cands.append((C, float(np.degrees(y)), v))
            if len(cands) == n_candidates:
                break
        return cands
    return T, best[0] / max(runner, 1e-9), float(np.degrees(yaw))


def planar_walls(P, N, k=16, min_planarity=0.6, max_points=400000):
    """Top view of the FLAT vertical surfaces only (house walls, not trees): wall-facing points
    whose neighbourhood is a plane (planarity (l2 - l3) / l1 of the local spread)."""
    W = P[np.abs(N[:, 2]) < 0.3]
    W = W[:: max(1, len(W) // max_points)]
    _, j = cKDTree(W).query(W, k=k, workers=-1)
    Q = W[j] - W[j].mean(1, keepdims=True)
    ev = np.linalg.eigvalsh(np.einsum("nki,nkj->nij", Q, Q) / k)  # ascending l3 <= l2 <= l1
    plan = (ev[:, 1] - ev[:, 0]) / np.maximum(ev[:, 2], 1e-12)
    return W[plan >= min_planarity][:, :2]


def read_ties(path: Path):
    """S/D pairs (Fen's practice: S1, D1, S2, D2 ...). A point layer (shapefile or GeoPackage,
    text field Type = S1, D1, ...; Fen's way, 2026-12-09: "use QGIS points ... I dont like the CSV
    taking manual info"): S picked on the scan's own file, D on the anchor's file (its local feet,
    or the map in the layer's CRS). Or a CSV name,sx,sy,sz,dx,dy,dz. Returns (names, S, D) in
    feet; heights 0 when the layer has none (the fit then takes the height from the ground)."""
    if Path(path).suffix.lower() in (".shp", ".gpkg"):
        from .place_ties import read_points_ogrinfo
        pts, _crs = read_points_ogrinfo(Path(path))
        keys = sorted(k[1:] for k in pts if k.startswith("S") and "D" + k[1:] in pts)
        if len(keys) < 2:
            raise SystemExit(f"{path}: at least two S/D pairs are needed, found {sorted(pts)}")
        S = np.array([[*pts["S" + k], 0.0] for k in keys])
        D = np.array([[*pts["D" + k], 0.0] for k in keys])
        return keys, S, D
    import csv
    rows = list(csv.DictReader(open(path)))
    if len(rows) < 2:
        raise SystemExit(f"{path}: at least two S/D pairs are needed")
    S = np.array([[float(r[k]) for k in ("sx", "sy", "sz")] for r in rows])
    D = np.array([[float(r[k]) for k in ("dx", "dy", "dz")] for r in rows])
    return [r.get("name", str(i + 1)) for i, r in enumerate(rows)], S, D


def fit_level(S, D):
    """Heading + shift (the scans are level) that best moves points S onto D."""
    cs, cd = S.mean(0), D.mean(0)
    a, b = S[:, :2] - cs[:2], D[:, :2] - cd[:2]
    yaw = np.arctan2((a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]).sum(), (a * b).sum())
    T = np.eye(4)
    T[:2, :2] = rot2(yaw)
    T[:3, 3] = cd - T[:3, :3] @ cs
    return T


def ground_dz(Ps, Ns, Pd, Nd):
    """Height to add to src so its ground meets dst's ground (most common difference)."""
    us, ud = Ps[np.abs(Ns[:, 2]) > 0.95], Pd[np.abs(Nd[:, 2]) > 0.95]
    if len(us) < 500 or len(ud) < 500:
        return 0.0
    us = us[:: max(1, len(us) // 200000)]
    d, j = cKDTree(ud[:, :2]).query(us[:, :2], distance_upper_bound=0.3, workers=-1)
    ok = np.isfinite(d)
    if ok.sum() < 200:
        return 0.0
    dz = ud[j[ok], 2] - us[ok, 2]
    hist, edges = np.histogram(dz, bins=np.arange(dz.min(), dz.max() + 0.1, 0.05))
    mode = edges[hist.argmax()] + 0.025
    return float(np.median(dz[np.abs(dz - mode) < 0.3]))


def icp(Ps, Pd, T0):
    import open3d as o3d

    def pc(P, v):
        c = o3d.geometry.PointCloud(o3d.utility.Vector3dVector(P))
        c = c.voxel_down_sample(v)
        c.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=v * 3, max_nn=30))
        return c

    T = T0.copy()
    reg = o3d.pipelines.registration
    for v, dist in ((0.30, 1.5), (0.10, 0.4), (0.05, 0.12)):
        s, d = pc(Ps, v), pc(Pd, v)
        if not FREE_TILT:
            T = icp_level(np.asarray(s.points), np.asarray(d.points), np.asarray(d.normals),
                          T, dist)
            continue
        r = reg.registration_icp(s, d, dist, T, reg.TransformationEstimationPointToPlane(),
                                 reg.ICPConvergenceCriteria(max_iteration=60))
        T = r.transformation
    return np.asarray(T)


def icp_level(S, D, DN, T, dist, iters=40):
    """Point-to-plane ICP that only turns about the vertical and shifts (4 degrees of freedom):
    both scans are already levelled (by their walls), so a tilt can only come from bent ground
    or drift, and allowing it leaned the Coastal porch scans' walls 1.1-1.7 deg (Fen's profiles,
    2026-12-09)."""
    tree = cKDTree(D)
    T = T.copy()
    for _ in range(iters):
        P = apply(T, S)
        d, j = tree.query(P, distance_upper_bound=dist, workers=-1)
        ok = np.isfinite(d)
        if ok.sum() < 100:
            break
        p, q, n = P[ok], D[j[ok]], DN[j[ok]]
        c = p.mean(0)
        r = np.einsum("ij,ij->i", n, p - q)
        Jyaw = n[:, 0] * -(p[:, 1] - c[1]) + n[:, 1] * (p[:, 0] - c[0])  # n . (z x (p - c))
        J = np.c_[Jyaw, n]
        s = 1.4826 * np.median(np.abs(r)) + 1e-6
        w = np.where(np.abs(r) <= 1.345 * s, 1.0, 1.345 * s / np.abs(r))  # Huber
        A = J.T @ (J * w[:, None])
        x = np.linalg.solve(A + 1e-9 * np.eye(4), -(J.T @ (w * r)))
        dT = np.eye(4)
        dT[:2, :2] = rot2(x[0])
        dT[:3, 3] = c - dT[:3, :3] @ c + x[1:]
        T = dT @ T
        if abs(x[0]) < 1e-6 and np.linalg.norm(x[1:]) < 1e-5:
            break
    return T


def apply(T, P):
    return P @ T[:3, :3].T + T[:3, 3]


def overlap_stats(Ps, Pd, tol=0.10, region=1.0):
    """In the region both saw (src points within `region` of dst), the share within `tol` and
    the median distance."""
    sub = Ps[:: max(1, len(Ps) // 300000)]
    d, _ = cKDTree(Pd[:: max(1, len(Pd) // 2000000)]).query(sub, distance_upper_bound=region,
                                                           workers=-1)
    common = np.isfinite(d)
    if common.sum() < 1000:
        return 0.0, None, int(common.sum())
    return (float((d[common] < tol).mean()), float(np.median(d[common]) * 100),
            int(common.sum()))


def tile_check(Ps, Ns, Pd, Nd, tile=15.0):
    """Wall points of src against dst's walls in the common region, per tile: median cm."""
    ws, wd = Ps[np.abs(Ns[:, 2]) < 0.2], Pd[np.abs(Nd[:, 2]) < 0.2]
    if len(ws) < 1000 or len(wd) < 1000:
        return []
    ws = ws[:: max(1, len(ws) // 400000)]
    d, _ = cKDTree(wd).query(ws, distance_upper_bound=0.5, workers=-1)
    ok = np.isfinite(d)
    key = np.floor(ws[ok, :2] / tile).astype(int)
    out = []
    for k in np.unique(key, axis=0):
        m = (key == k).all(1)
        if m.sum() >= 500:
            out.append({"tile_xy_m": (k * tile).tolist(), "points": int(m.sum()),
                        "median_cm": round(float(np.median(d[ok][m]) * 100), 1),
                        "p90_cm": round(float(np.percentile(d[ok][m], 90) * 100), 1)})
    return sorted(out, key=lambda t: -t["median_cm"])


def combine(clouds):
    """clouds: list of (P, rgb, N) in the anchor frame. Per 3 cm cell, keep the scan with the
    most points there."""
    P = np.vstack([c[0] for c in clouds])
    rgb = np.vstack([c[1] for c in clouds])
    N = np.vstack([c[2] for c in clouds])
    sid = np.concatenate([np.full(len(c[0]), i, np.int16) for i, c in enumerate(clouds)])
    key = np.floor((P - P.min(0)) / GRID).astype(np.int64)
    k = (key[:, 0] * 1_000_003 + key[:, 1]) * 1_000_033 + key[:, 2]
    cell, inv = np.unique(k, return_inverse=True)
    n_scans = len(clouds)
    counts = np.zeros((len(cell), n_scans), np.int32)
    np.add.at(counts, (inv, sid), 1)
    winner = counts.argmax(1)
    keep = winner[inv] == sid
    shared = (counts > 0).sum(1) > 1
    return P[keep], rgb[keep], N[keep], sid[keep], {
        "cells": int(len(cell)), "cells_seen_by_several_scans": int(shared.sum()),
        "points_in": int(len(P)), "points_kept": int(keep.sum()),
        "kept_per_scan": [int((sid[keep] == i).sum()) for i in range(n_scans)]}


def top_by_scan(P, sid, names, path, px=0.05):
    lo = P[:, :2].min(0)
    ij = ((P[:, :2] - lo) / px).astype(int)
    w, h = ij.max(0) + 1
    img = np.full((h, w, 3), 255, np.uint8)
    order = np.argsort(P[:, 2])
    cols = np.array(SCAN_COLOURS, np.uint8)[sid[order] % len(SCAN_COLOURS)]
    img[h - 1 - ij[order, 1], ij[order, 0]] = cols
    im = Image.fromarray(img)
    if max(im.size) > 4000:
        im.thumbnail((4000, 4000))
    d = ImageDraw.Draw(im)
    for i, n in enumerate(names):
        d.rectangle([10, 10 + 30 * i, 34, 34 + 30 * i], fill=SCAN_COLOURS[i % len(SCAN_COLOURS)])
        d.text((44, 10 + 30 * i), n, fill="black", font_size=24)
    im.save(path)


def coarse_multi(src_walls, dst_walls, n_heading=12, per_heading=4, sep_m=3.0):
    """Many starting guesses: the best n_heading headings (2 deg steps, more than 10 deg apart),
    and for each the per_heading best shifts more than sep_m apart. For scans that overlap in one
    part only (Woodland: the house is a corner of BarnField), the right shift is often not the
    single best one: the rest of the scan outweighs it. Returns [(4x4, heading_deg)]."""
    cs = src_walls.mean(0)
    lo = dst_walls.min(0) - 40.0
    hi = dst_walls.max(0) + 40.0
    shape = (int((hi[1] - lo[1]) / CELL) + 1, int((hi[0] - lo[0]) / CELL) + 1)
    FD = np.fft.rfft2(raster(dst_walls, lo, shape))
    centre = (lo + hi) / 2
    scored = []
    for yaw in np.radians(np.arange(0, 360, 2.0)):
        S = raster((src_walls - cs) @ rot2(yaw).T + centre, lo, shape)
        corr = np.fft.irfft2(FD * np.conj(np.fft.rfft2(S)), s=shape)
        scored.append((float(corr.max()), yaw, corr))
    scored.sort(key=lambda r: -r[0])
    out, seen = [], []
    size = max(3, int(sep_m / CELL) | 1)
    for v, yaw, corr in scored:
        if any(abs((np.degrees(yaw - z) + 180) % 360 - 180) <= 10 for z in seen):
            continue
        seen.append(yaw)
        peaks = np.argwhere(corr == ndimage.maximum_filter(corr, size=size))
        vals = corr[peaks[:, 0], peaks[:, 1]]
        for k in np.argsort(-vals)[:per_heading]:
            ky, kx = peaks[k]
            dy = ky if ky <= shape[0] // 2 else ky - shape[0]
            dx = kx if kx <= shape[1] // 2 else kx - shape[1]
            C = np.eye(4)
            C[:2, :2] = rot2(yaw)
            C[:2, 3] = centre + np.array([dx, dy]) * CELL - rot2(yaw) @ cs
            out.append((C, float(np.degrees(yaw))))
        if len(seen) == n_heading:
            break
    return out


def screen(P, N, tP, tN, cands, keep=5, v=0.3):
    """Quick first pass over many guesses: a coarse level fit at `v` m, scored by the share of
    WALL points within v of the other scan's walls IN THE REGION BOTH SAW (so a partial overlap that fits
    well beats a large one that does not). Returns the `keep` best (4x4 start, heading, score)."""
    import open3d as o3d

    def ds(Q):
        c = o3d.geometry.PointCloud(o3d.utility.Vector3dVector(Q)).voxel_down_sample(v)
        c.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=v * 3, max_nn=30))
        return np.asarray(c.points), np.asarray(c.normals)
    S, SN = ds(P)
    D, DN = ds(tP)
    # scored on WALLS only (2026-12-09, Woodland): on open, gently sloping land the ground of two
    # scans is close almost anywhere, so a ground-inclusive score called every guess 70 % good
    Sw = S[np.abs(SN[:, 2]) < 0.3]
    Dw = D[np.abs(DN[:, 2]) < 0.3]
    wtree = cKDTree(Dw)
    res = []
    for C, hd in cands:
        T0 = C.copy()
        T0[2, 3] = ground_dz(apply(T0, P[:: max(1, len(P) // 500000)]),
                             N[:: max(1, len(P) // 500000)], tP, tN)
        T = icp_level(S, D, DN, T0, 1.5, iters=20)
        d, _ = wtree.query(apply(T, Sw), distance_upper_bound=1.0, workers=-1)
        common = np.isfinite(d)
        score = float((d[common] < v).mean()) if common.sum() >= 300 else 0.0
        res.append((T0, hd, score, int(common.sum())))
    res.sort(key=lambda r: -r[2])
    return res[:keep]


def attempt(P, N, tP, tN, T0, height=True):
    """Fine fit from a starting guess, measured. Returns (T, share, median_cm, n, tilt)."""
    T0 = T0.copy()
    if height:
        T0[2, 3] = ground_dz(apply(T0, P), N, tP, tN)
    T = icp(P, tP, T0)
    share, med, ncommon = overlap_stats(apply(T, P), tP)
    tilt = float(np.degrees(np.arccos(np.clip(T[2, 2], -1, 1))))
    return T, T0, share, med, ncommon, tilt


def judged(T, T0, share, med, ncommon, tilt, extra_checks, info):
    checks = {**extra_checks, "overlap": share >= MIN_OVERLAP,
              "close": med is not None and med <= MAX_MEDIAN_CM,
              "level": tilt <= MAX_TILT_DEG}
    info.update({"icp_moved_from_start_m": round(float(np.linalg.norm(T[:3, 3] - T0[:3, 3])), 2),
                 "overlap_within_10cm": round(share, 3),
                 "median_distance_common_cm": None if med is None else round(med, 1),
                 "common_points_sampled": ncommon, "tilt_deg": round(tilt, 2),
                 "checks": checks, "placed": all(checks.values())})
    return all(checks.values()), info


def place_one(n, d, tP, tN, tW, against, ties, level, anchor, frame_in, n_cand=8, path=None):
    """Fen's order (2026-12-09): 1. the Coastal method; 2. if it fails, a smarter first guess
    (flat walls only, the best N_CAND headings each fine-fitted, the clear winner kept);
    2b. if that fails, shared walls (merge_walls, D38): wall pairs matched corner onto corner,
    judged only on the walls both scans saw (the whole scan, then the part seen from the start
    of its walk, `path`); 3. if that fails and S/D tie points were given, start from them."""
    P, _, N = d
    tried = []
    # 1. the Coastal method
    W = P[np.abs(N[:, 2]) < 0.3][:, :2]
    T0, ratio, yaw = coarse(W, tW)
    T, T0, share, med, nc, tilt = attempt(P, N, tP, tN, T0)
    ok, info = judged(T, T0, share, med, nc, tilt,
                      {"coarse_unambiguous": ratio >= MIN_RATIO or share >= STRONG_OVERLAP},
                      {"method": "1 walls top view", "against": against,
                       "coarse_ratio": round(ratio, 2), "coarse_heading_deg": round(yaw, 2)})
    if ok:
        return True, share, T, info
    tried.append(info)
    # 2. flat walls only, many candidates (several headings x several shifts), screened by a
    # quick fit judged where the scans overlap, then the best few fitted properly
    cands = coarse_multi(planar_walls(P, N), planar_walls(tP, tN))
    short = screen(P, N, tP, tN, cands)
    fits = []
    for T0s, hd, sc, nc0 in short:
        r = attempt(P, N, tP, tN, T0s, height=False)
        fits.append((r, hd, sc))
    good = sorted([f for f in fits if f[0][3] is not None and f[0][3] <= MAX_MEDIAN_CM],
                  key=lambda f: -f[0][2])
    summary = [{"heading_deg": round(hd, 1), "screen_score": round(sc, 3),
                "overlap": round(r[2], 3), "median_cm": None if r[3] is None else round(r[3], 1)}
               for r, hd, sc in fits]
    if good:
        (T, T0, share, med, nc, tilt), hd, _sc = good[0]
        # the next best fit that lands somewhere else (more than 2 m or 10 deg away)
        def elsewhere(Tb):
            dyaw = abs((np.degrees(np.arctan2(Tb[1, 0], Tb[0, 0]) - np.arctan2(T[1, 0], T[0, 0]))
                        + 180) % 360 - 180)
            return dyaw > 10 or np.linalg.norm(Tb[:2, 3] - T[:2, 3]) > 2.0
        second = max([r[2] for r, _h, _s in fits if elsewhere(r[0])], default=0.0)
        ok, info = judged(T, T0, share, med, nc, tilt,
                          {"clear_winner": share >= 1.15 * second},
                          {"method": "2 flat walls, many candidates", "against": against,
                           "heading_deg": round(hd, 1), "next_best_overlap": round(second, 3),
                           "candidates_screened": len(cands), "candidates": summary})
        if ok:
            return True, share, T, {**info, "tried_before": tried}
        tried.append(info)
    else:
        tried.append({"method": "2 flat walls, many candidates", "placed": False,
                      "candidates_screened": len(cands), "candidates": summary,
                      "why": "no candidate fitted closely"})
    # 2b. shared walls (D38): for scans that share only a small part (Woodland)
    from . import merge_walls
    ok2, T2, info2 = merge_walls.place_tiered(P, N, tP, tN, path=path)
    info2 = {**info2, "against": against}
    if ok2:
        return True, info2["walls_within_10cm"], T2, {**info2, "tried_before": tried}
    tried.append(info2)
    # 3. tie points
    if ties is not None:
        names_, S, D = ties
        Sm = apply(level[n]["matrix"], S / FT)  # the scan's own file -> its levelled frame
        Dm = frame_in(D)                         # the anchor's file -> the merged frame
        no_height = not np.any(S[:, 2]) and not np.any(D[:, 2])
        T0 = fit_level(Sm, Dm)
        res0 = np.linalg.norm((apply(T0, Sm) - Dm)[:, :2], axis=1)
        T, T0, share, med, nc, tilt = attempt(P, N, tP, tN, T0, height=no_height)
        res = np.linalg.norm((apply(T, Sm) - Dm)[:, :2], axis=1)  # horizontal (picked in plan)
        ok, info = judged(T, T0, share, med, nc, tilt,
                          {"ties_agree_after_fit": float(res.max()) <= 0.5},
                          {"method": "3 tie points", "against": against, "pairs": len(S),
                           "tie_residual_m_before_fine_fit": np.round(res0, 2).tolist(),
                           "tie_residual_m_after": np.round(res, 2).tolist(),
                           "tie_names": names_})
        if ok:
            return True, share, T, {**info, "tried_before": tried}
        tried.append(info)
    last = dict(tried[-1])
    last["tried_before"] = tried[:-1]
    last["placed"] = False
    return False, 0.0, None, last


def map_matrix(place: dict) -> np.ndarray | None:
    """Local metres -> the map (UTM) as one 4 x 4, or None when the scan's height on the map isn't known."""
    if not place.get("utm_epsg"):
        return None
    if place.get("source") == "ties" and not place.get("heights_are_elevations"):
        return None
    shift = np.eye(4)
    shift[:3, 3] = place["local_origin_utm"]
    return np.array(place["correction_utm"], float) @ shift


def geoid_of(anchor: Path) -> float:
    """Metres from elevations up to the anchor's own heights: a scan placed by GPS keeps heights above the ellipsoid
    and one placed by transform points has elevations (the geoid is some 28 m below in New England)."""
    try:
        return float(json.loads((anchor / "export" / "placement.json").read_text()).get("geoid_separation_m") or 0.0)
    except (OSError, ValueError):
        return 0.0


def by_own_points(place_n: dict, place_anchor: dict, geoid_m: float = 0.0):
    """Scan -> the anchor's frame from a person's transform points alone: where both stand on the map. None unless the
    scan has transform points of its own and both heights are known (Fen 261219, Woodland: House and Barn each had
    points, but only the anchor's were used, and the other was left out when its walls didn't match)."""
    if place_n.get("source") != "ties" or place_n.get("utm_epsg") != place_anchor.get("utm_epsg"):
        return None
    Mn, Ma = map_matrix(place_n), map_matrix(place_anchor)
    if Mn is None or Ma is None:
        return None
    if place_anchor.get("source") != "ties":
        Mn = Mn.copy()
        Mn[2, 3] += geoid_m
    return np.linalg.inv(Ma) @ Mn


def place_by_own_points(T0, P, N, tP, tN):
    """(T, info): the scan where its transform points put it, nudged onto the others' walls only when that fit passes
    every check and stays within 1 m of the points."""
    info = {"method": "4 its own transform points", "placed": True, "fine_fit": False}
    try:
        T, T1, share, med, nc, tilt = attempt(P, N, tP, tN, T0, height=False)
        ok, fit = judged(T, T1, share, med, nc, tilt, {}, {})
        moved = float(np.linalg.norm((apply(T, P[::1000]) - apply(T0, P[::1000])), axis=1).max())
        if ok and moved <= 1.0:
            return T, {**fit, **info, "fine_fit": True, "moved_by_fit_m": round(moved, 2)}
    except (ValueError, IndexError, np.linalg.LinAlgError) as e:  # too little shared to fit: the points stand
        info["fit_error"] = str(e)
    return T0, info


def main():
    global MAX_MEDIAN_CM
    ap = argparse.ArgumentParser(description="Merge scans of one site")
    ap.add_argument("--anchor", type=Path, required=True, help="work folder of the anchor scan")
    ap.add_argument("--scans", type=Path, nargs="+", required=True, help="other work folders")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--max-median-cm", type=float, default=MAX_MEDIAN_CM,
                    help="closeness limit after the fit (looser for level-only fits)")
    ap.add_argument("--ties", nargs="*", default=[], metavar="SCAN=FILE",
                    help="S/D tie points for a scan: a point layer (.shp/.gpkg, Type = S1, D1, "
                         "...) or a CSV; S from the scan's own file, D from the anchor's file")
    ap.add_argument("--ties-dest", choices=["local", "map"], default="local",
                    help="D points read from the anchor's local-feet file or its map file")
    ap.add_argument("--keep", nargs="*", default=[], metavar="SCAN",
                    help="scans left where the last merge in --out put them")
    ap.add_argument("--by-points", nargs="*", metavar="SCAN",
                    help="scans put where their own transform points say; no other scan is tried")
    args = ap.parse_args()
    MAX_MEDIAN_CM = args.max_median_cm
    ties = {}
    for t in args.ties:
        k, v = t.split("=", 1)
        ties[k] = read_ties(Path(v))
    t0 = time.time()
    args.out.mkdir(parents=True, exist_ok=True)
    from . import runlog
    runlog.start(args.out, "merge")
    works = [args.anchor] + list(args.scans)
    names = [w.name for w in works]
    data, kept, before = {}, {}, {}
    if args.by_points is not None:
        try:
            before = json.loads((args.out / "DONE.json").read_text()).get("scans") or {}
        except (OSError, ValueError):
            pass
        kept = {n: np.load(args.out / f"transform_{n}.npy") for n in args.keep}
    wanted = names if args.by_points is None else [names[0], *args.keep, *args.by_points]
    for w in works:
        if w.name not in wanted:
            continue
        data[w.name] = load(w)
        print(f"loaded {w.name}: {len(data[w.name][0]):,} points", flush=True)
    level = {}
    for n in data:  # turn each scan so its walls are vertical (step 0)
        P, rgb, N = data[n]
        L, tilt, used = level_by_walls(P, N)
        level[n] = {"used": used, "tilt_corrected_deg": None if tilt is None else round(tilt, 2),
                    "matrix": L}
        if used:
            data[n] = (apply(L, P), rgb, (N @ L[:3, :3].T).astype(np.float32))
        print(f"{n}: levelled by walls: {level[n]['tilt_corrected_deg']} deg", flush=True)
    def frame_in(D):
        """D points (feet, from the anchor's file) -> merged frame (anchor levelled)."""
        if args.ties_dest == "map":
            from .gis_export import Frame
            Dl = Frame(args.anchor).to_local(D)
        else:
            Dl = D / FT
        return apply(level[names[0]]["matrix"], Dl)

    from .merge_walls import walk
    paths = {w.name: walk(w, level[w.name]["matrix"]) for w in works if w.name in data}  # for tier 2b
    placed = {names[0]: np.eye(4)}
    report = {"anchor": names[0], "scans": {}, "settings": {
        "cell_m": CELL, "min_ratio": MIN_RATIO, "min_overlap": MIN_OVERLAP,
        "max_median_cm": MAX_MEDIAN_CM, "max_tilt_deg": MAX_TILT_DEG, "grid_m": GRID}}
    own = {}
    if json.loads((args.anchor / "georeference" / "transform.json").read_text()).get("utm_epsg") or (
            args.anchor / "ties" / "placement.json").exists():
        from .common import placement as where
        own = {w.name: by_own_points(where(w), where(args.anchor), geoid_of(args.anchor)) for w in args.scans}
        # (used as they are on the levelled scans: each was levelled about its own middle, so it stays where its
        # points put it on the map. Carrying the anchor's levelling over tilts the whole site about the anchor:
        # tried 261220, Woodland's House came out 1 ft high)
    todo = names[1:]
    for n, T in kept.items():  # where the last merge put them: not worked out again
        placed[n] = T @ np.linalg.inv(level[n]["matrix"])
        report["scans"][n] = {**before.get(n, {}), "kept": True}
        np.save(args.out / f"transform_{n}.npy", T)
    if args.by_points is not None:  # a person located these, and has seen where they go (Fen 261220)
        for n in args.by_points:
            if own.get(n) is None:
                report["scans"][n] = {"method": "4 its own transform points", "placed": False,
                                      "why": "no transform points, or no height"}
                continue
            tP = np.vstack([apply(placed[k], data[k][0]) for k in placed])
            tN = np.vstack([data[k][2] @ placed[k][:3, :3].T.astype(np.float32) for k in placed])
            T, how = place_by_own_points(own[n], *[data[n][k] for k in (0, 2)], tP, tN)
            print(f"{n}: placed by its own transform points {json.dumps(how)}", flush=True)
            placed[n] = T
            report["scans"][n] = {**how, "round": len(placed) - 1}
            np.save(args.out / f"transform_{n}.npy", T @ level[n]["matrix"])
        todo = []
    while todo:
        tP = np.vstack([apply(placed[n], data[n][0]) for n in placed])
        tN = np.vstack([data[n][2] @ placed[n][:3, :3].T.astype(np.float32) for n in placed])
        tW = tP[np.abs(tN[:, 2]) < 0.3][:, :2]
        tries = []
        for n in todo:
            ok_, share, T, info = place_one(n, data[n], tP, tN, tW, sorted(placed),
                                            ties.get(n), level, names[0], frame_in,
                                            path=paths.get(n))
            print(n, json.dumps(info), flush=True)
            tries.append((ok_, share, n, T, info))
        ok = [t for t in tries if t[0]]
        if not ok:  # the last tier: a person's transform points for that scan itself
            for _, _, n, _, info in tries:
                if own.get(n) is not None:
                    T, how = place_by_own_points(own[n], *[data[n][k] for k in (0, 2)], tP, tN)
                    print(f"{n}: placed by its own transform points {json.dumps(how)}", flush=True)
                    ok = [(True, 0.0, n, T, {**how, "tried_before": [info]})]
                    break
        if not ok:
            for _, _, n, _, info in tries:
                report["scans"][n] = info
            break
        _, _, n, T, info = max(ok, key=lambda t: t[1])
        placed[n] = T
        report["scans"][n] = {**info, "round": len(placed) - 1}
        np.save(args.out / f"transform_{n}.npy", T @ level[n]["matrix"])
        todo.remove(n)
    # doubled-wall check, each placed scan against the anchor-and-others it overlaps
    for n in [m for m in placed if m != names[0]]:
        others = [m for m in placed if m != n]
        oP = np.vstack([apply(placed[m], data[m][0]) for m in others])
        oN = np.vstack([data[m][2] @ placed[m][:3, :3].T.astype(np.float32) for m in others])
        tiles = tile_check(apply(placed[n], data[n][0]),
                           data[n][2] @ placed[n][:3, :3].T.astype(np.float32), oP, oN)
        report["scans"][n]["wall_tiles_worst_first"] = tiles[:12]
        report["scans"][n]["wall_tile_median_cm_all"] = (
            round(float(np.median([t["median_cm"] for t in tiles])), 1) if tiles else None)
    np.save(args.out / f"transform_{names[0]}.npy", level[names[0]]["matrix"])
    for n in names:
        if n in report["scans"] and n in level:
            report["scans"][n]["levelled_by_walls_deg"] = level[n]["tilt_corrected_deg"]
    report["anchor_levelled_by_walls_deg"] = level[names[0]]["tilt_corrected_deg"]
    order = [m for m in names if m in placed]
    clouds = [(apply(placed[m], data[m][0]), data[m][1],
               (data[m][2] @ placed[m][:3, :3].T).astype(np.float32)) for m in order]
    P, rgb, N, sid, stats = combine(clouds)
    report["merge"] = {**stats, "scans_in_order": order,
                       "not_placed": [m for m in names if m not in placed]}
    write_ply(args.out / "cloud_merged_local.ply", P.astype(np.float32), rgb, N)
    top_by_scan(P, sid, order, args.out / "top_by_scan.png")
    topview(P, rgb, args.out / "top_colour.png")
    # the anchor's map placement (its export: 3DEP or GNSS), if it has one
    geo = json.loads((args.anchor / "georeference" / "transform.json").read_text())
    if geo.get("utm_epsg"):
        from .common import placement, local_to_utm
        place = placement(args.anchor)
        write_las(args.out / "cloud_merged.las", local_to_utm(P, place), rgb,
                  np.zeros(len(P)), place["utm_epsg"], place["out_epsg"])
        report["map"] = {"placement": place["source"], "crs": place["out_epsg"]}
    else:
        report["map"] = None
    report["seconds"] = round(time.time() - t0, 1)
    (args.out / "DONE.json").write_text(json.dumps(report, indent=1))
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
