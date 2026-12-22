#!/usr/bin/env python3
"""Stage 6b, planes: find the flat surfaces (walls, ground, roofs) and snap them flat.

Walls and sloped roofs are snapped to planes; near-horizontal surfaces (the ground, which
slopes and dips) are not, because several planes would leave steps; they get a wide local
smoothing instead (--ground-k neighbours, bounded by --dist).

1. On a 5 cm thinned copy of the cleaned cloud, repeatedly take the largest plane (RANSAC,
   --dist tolerance), keep only inliers whose own normal agrees with the plane (a tree canopy
   crossing a plane is not part of it), and split the inliers into connected patches (DBSCAN):
   one infinite plane can hold several separate walls.
2. Every point of the full cleaned cloud that lies within --dist of a patch's plane, agrees in
   normal and is near that patch's area is moved onto the plane (never more than --dist), and
   its normal set to the plane's.
3. Flatness is measured: RMS distance of the patch's points from its plane, before and after.

Writes <work>/planes/cloud_planar_local.ply (same points, snapped), planes.json (each patch:
normal, offset, point count, centre, size), patches.png (top view, one colour per patch),
report.json. The mesh stage uses cloud_planar_local.ply and planes.json when present.
Usage: python -m points_engine.scan.planes --work <work>
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.spatial import cKDTree

from .colorize import read_ply, write_ply
from .common import Stage


def find_walls(P, N, dist, min_points, max_planes, normal_cos, eps,
               az_bin_deg=1.0, d_bin=0.04):
    """Vertical planes by voting. Each sideways-facing point votes for (facing direction,
    distance from origin); a pile of votes is a wall. Plain RANSAC picked level 'slices'
    through all walls instead (2026-12-02 trace), because it does not know walls are vertical.
    """
    import open3d as o3d
    origin = P[:, :2].mean(0)  # positions measured from the scene centre, not a far origin
    XY = P[:, :2] - origin
    nh = N[:, :2] / np.maximum(np.linalg.norm(N[:, :2], axis=1, keepdims=True), 1e-9)
    az = np.degrees(np.arctan2(nh[:, 1], nh[:, 0])) % 180.0  # east- and west-facing: one plane
    # Each point votes for a fan of directions around its own (its normal is noisy by a few
    # degrees), with the wall position worked out for each. The true direction gets a sharp
    # pile; using the point's own noisy direction smeared each wall over metres (2026-12-02).
    fan = np.arange(-6, 6 + az_bin_deg, az_bin_deg)
    a_edges = np.arange(0, 180 + az_bin_deg, az_bin_deg)
    rmax = np.linalg.norm(XY, axis=1).max()
    d_edges = np.arange(-rmax - d_bin, rmax + 2 * d_bin, d_bin)
    alive = np.ones(len(P), bool)
    patches = []
    for _ in range(max_planes):
        H = np.zeros((len(a_edges) - 1, len(d_edges) - 1))
        xa, aa = XY[alive], az[alive]
        for off in fan:
            ak = (np.floor(aa / az_bin_deg) * az_bin_deg + off) % 180.0 + az_bin_deg / 2
            r = np.radians(ak)
            dk = xa[:, 0] * np.cos(r) + xa[:, 1] * np.sin(r)
            h, _, _ = np.histogram2d(ak, dk, bins=[a_edges, d_edges])
            H += h
        i, j = np.unravel_index(np.argmax(H), H.shape)
        if H[i, j] < min_points / 4:
            break
        a0 = np.radians(a_edges[i] + az_bin_deg / 2)
        d0 = d_edges[j] + d_bin / 2
        n0 = np.array([np.cos(a0), np.sin(a0)])
        seed = alive & (np.abs(XY @ n0 - d0) < 2 * d_bin) & (np.abs(nh @ n0) > normal_cos)
        alive &= ~seed  # always retire the seed, so the next round finds something else
        if seed.sum() < 20:
            continue
        # refit a vertical plane to the seed points: line fit in plan view
        c = XY[seed].mean(0)
        _u, _s, vt = np.linalg.svd(XY[seed] - c, full_matrices=False)
        n2 = vt[1]
        n3 = np.array([n2[0], n2[1], 0.0])
        inl = (alive | seed) & (np.abs((XY - c) @ n2) <= dist) & (np.abs(N @ n3) > normal_cos)
        idx = np.flatnonzero(inl)
        alive[idx] = False
        if len(idx) < min_points:
            continue
        c = c + origin
        alive[idx] = False
        lab = np.asarray(o3d.geometry.PointCloud(o3d.utility.Vector3dVector(P[idx]))
                         .cluster_dbscan(eps=eps, min_points=10))
        for L in range(lab.max() + 1):
            m = idx[lab == L]
            if len(m) >= min_points:
                cen = np.r_[c, P[m, 2].mean()]
                patches.append({"normal": n3, "centre": cen, "points": m})
    return patches


def find_patches(P, N, dist, min_points, max_planes, normal_cos, eps):
    import open3d as o3d
    rest = np.arange(len(P))
    patches = []
    for _ in range(max_planes):
        if len(rest) < min_points:
            break
        pc = o3d.geometry.PointCloud(o3d.utility.Vector3dVector(P[rest]))
        (a, b, c, d), inl = pc.segment_plane(dist, 3, 3000)
        if len(inl) < min_points:
            break
        n = np.array([a, b, c])
        n /= np.linalg.norm(n)
        idx = rest[np.asarray(inl)]
        agree = np.abs(N[idx] @ n) > normal_cos
        idx = idx[agree]
        removed = idx
        if len(idx) >= min_points:
            sub = o3d.geometry.PointCloud(o3d.utility.Vector3dVector(P[idx]))
            lab = np.asarray(sub.cluster_dbscan(eps=eps, min_points=10))
            for L in range(lab.max() + 1):
                m = idx[lab == L]
                if len(m) >= min_points:
                    # refit the plane to this patch alone (least squares)
                    cen = P[m].mean(0)
                    _u, _s, vt = np.linalg.svd(P[m] - cen, full_matrices=False)
                    pn = vt[2] if vt[2] @ n > 0 else -vt[2]
                    patches.append({"normal": pn, "centre": cen, "points": m})
        # remove ALL of the plane's inliers, so the next round finds a different plane
        # (removing only the normal-agreeing ones made RANSAC find the same plane again)
        rest = np.setdiff1d(rest, rest[np.asarray(inl)])
    return patches


def main():
    ap = argparse.ArgumentParser(description="Stage 6b: planar surfaces")
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--dist", type=float, default=0.04, help="plane tolerance and max snap, m")
    ap.add_argument("--min-points", type=int, default=1500, help="smallest patch (at 5 cm)")
    ap.add_argument("--max-planes", type=int, default=80)
    ap.add_argument("--normal-deg", type=float, default=25.0,
                    help="point normal must be within this of the plane normal")
    ap.add_argument("--footprint", type=float, default=0.15,
                    help="a full-res point must be this close to a patch point, m")
    ap.add_argument("--ground-k", type=int, default=96,
                    help="neighbours for ground smoothing (~0.4 m at this density)")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    stage = Stage(args.work, "planes")
    if stage.done() and not args.force:
        print(f"planes already done: {stage.marker.read_text()}")
        return
    out = stage.start()
    import open3d as o3d
    rec = read_ply(args.work / "clean" / "cloud_clean_local.ply")
    P = np.c_[rec["x"], rec["y"], rec["z"]].astype(np.float64)
    N = np.c_[rec["nx"], rec["ny"], rec["nz"]].astype(np.float64)
    rgb = np.c_[rec["red"], rec["green"], rec["blue"]]

    pc = o3d.geometry.PointCloud(o3d.utility.Vector3dVector(P))
    pc.normals = o3d.utility.Vector3dVector(N)
    pc = pc.voxel_down_sample(0.05)
    Ps, Ns = np.asarray(pc.points), np.asarray(pc.normals)
    Ns /= np.maximum(np.linalg.norm(Ns, axis=1, keepdims=True), 1e-9)
    cos_n = np.cos(np.radians(args.normal_deg))
    # Search walls only among points that face sideways, and sloped roofs only among points
    # facing at an angle. Searched over everything, RANSAC kept choosing horizontal "slices"
    # (a level plane catches a 4 cm slice of every wall and tree; 2026-12-02 trace).
    # Near-horizontal surfaces are not snapped at all: the ground slopes and dips, and
    # several planes would leave steps where they meet. It is smoothed instead (below).
    ok_n = np.isfinite(Ns).all(axis=1)
    nz = np.abs(Ns[:, 2])
    # Sloped roofs: not searched. The 2026-12-02 trace showed the 'sloped' candidates are almost
    # all vegetation; a handheld scanner rarely sees a roof surface.
    sub = np.flatnonzero(ok_n & (nz < 0.3))
    patches = find_walls(Ps[sub], Ns[sub], args.dist, args.min_points, args.max_planes, cos_n,
                         eps=0.25)
    for g in patches:
        g["points"] = sub[g["points"]]
    print(f"walls: {len(sub)} candidate points -> {len(patches)} patches", flush=True)

    # assign full-resolution points: nearest patch whose plane, normal and footprint agree
    owner = np.full(len(P), -1)
    best = np.full(len(P), np.inf)
    rms_before, rms_after, info = [], [], []
    for i, pt in enumerate(patches):
        n, c = pt["normal"], pt["centre"]
        ptree = cKDTree(Ps[pt["points"]])
        lo, hi = Ps[pt["points"]].min(0) - args.footprint, Ps[pt["points"]].max(0) + args.footprint
        cand = np.flatnonzero(np.all((P >= lo) & (P <= hi), axis=1))
        d = (P[cand] - c) @ n
        ok = (np.abs(d) <= args.dist) & (np.abs(N[cand] @ n) > cos_n)
        cand, d = cand[ok], d[ok]
        near = ptree.query(P[cand], k=1, distance_upper_bound=args.footprint)[0] < np.inf
        cand, d = cand[near], d[near]
        better = np.abs(d) < best[cand]
        owner[cand[better]], best[cand[better]] = i, np.abs(d[better])
    for i, pt in enumerate(patches):
        m = owner == i
        n, c = pt["normal"], pt["centre"]
        d = (P[m] - c) @ n
        rms_before.append(float(np.sqrt(np.mean(d ** 2))) if m.any() else 0.0)
        P[m] -= d[:, None] * n
        flip = N[m] @ n < 0
        N[m] = np.where(flip[:, None], -n, n)
        rms_after.append(float(np.sqrt(np.mean(((P[m] - c) @ n) ** 2))) if m.any() else 0.0)
        ext = P[m].max(0) - P[m].min(0) if m.any() else np.zeros(3)
        kind = "ground/roof" if abs(n[2]) > 0.9 else ("wall" if abs(n[2]) < 0.3 else "sloped")
        info.append({"id": i, "kind": kind, "normal": np.round(n, 4).tolist(),
                     "offset": round(float(n @ c), 4), "centre": np.round(c, 3).tolist(),
                     "extent_m": np.round(ext, 2).tolist(), "points": int(m.sum()),
                     "rms_before_m": round(rms_before[-1], 4)})

    # Ground and other near-horizontal surfaces: wide smoothing that follows the slope.
    # Fit a plane to the --ground-k nearest near-horizontal points and move onto it, bounded.
    horiz = (owner < 0) & (np.abs(N[:, 2]) > 0.9)
    hidx = np.flatnonzero(horiz)
    ground_before = ground_after = None
    if len(hidx) > args.ground_k:
        from .clean import local_planes
        H = P[hidx]
        htree = cKDTree(H)
        _c, hn, hd = local_planes(H, htree, args.ground_k)
        ground_before = float(np.median(np.abs(hd)))
        mv = np.clip(hd, -args.dist, args.dist)
        P[hidx] = H - mv[:, None] * hn
        hn[hn[:, 2] < 0] *= -1
        N[hidx] = hn
        _c2, _n2, hd2 = local_planes(P[hidx], cKDTree(P[hidx]), args.ground_k)
        ground_after = float(np.median(np.abs(hd2)))
    write_ply(out / "cloud_planar_local.ply", P.astype(np.float32), rgb, N.astype(np.float32))
    (out / "planes.json").write_text(json.dumps(info, indent=1))
    np.save(out / "owner.npy", owner.astype(np.int32))  # patch id per point of the planar cloud
    # check picture: top view, planar points coloured by patch, others grey
    px = 0.05
    lo = P[:, :2].min(0)
    ij = ((P[:, :2] - lo) / px).astype(int)
    w, h = ij.max(0) + 1
    img = np.full((h, w, 3), 255, np.uint8)
    rng = np.random.default_rng(1)
    pal = rng.integers(40, 230, (len(patches) + 1, 3)).astype(np.uint8)
    pal[-1] = (200, 200, 200)
    col = pal[np.where(owner >= 0, owner, len(patches))]
    order = np.argsort(P[:, 2])
    img[h - 1 - ij[order, 1], ij[order, 0]] = col[order]
    Image.fromarray(img).save(out / "patches.png")
    planar = owner >= 0
    w_ = np.array([x["points"] for x in info], float)
    print(json.dumps(stage.finish({
        "patches": len(patches), "points": int(len(P)), "planar_points": int(planar.sum()),
        "planar_fraction": round(float(planar.mean()), 3),
        "kinds": {k: sum(1 for x in info if x["kind"] == k) for k in
                  ("wall", "ground/roof", "sloped")},
        "rms_before_m_weighted": round(float(np.average(rms_before, weights=w_)), 4)
        if len(w_) else None,
        "rms_after_m": round(max(rms_after), 6) if rms_after else None,
        "ground_points_smoothed": int(len(hidx)),
        "ground_noise_median_m_before": None if ground_before is None else round(ground_before, 4),
        "ground_noise_median_m_after": None if ground_after is None else round(ground_after, 4),
        "settings": {k: getattr(args, k) for k in ("dist", "min_points", "max_planes",
                                                   "normal_deg", "footprint", "ground_k")}}),
        indent=1))


if __name__ == "__main__":
    main()
