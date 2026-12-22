#!/usr/bin/env python3
"""Compare our point cloud with a reference cloud of the same scan (e.g. RayStudio's export).

The reference is the goal to measure against, not ground truth: it shows what a good filter
leaves. Only exported files are compared (DECISIONS D1).

1. Align: the reference sits in its own placement, so it is brought into our local metres with
   ICP (Open3D, point-to-plane, coarse to fine). The result is saved and can be reused
   (--align); a reused alignment is checked again and refused if it no longer fits.
2. Measure, inside the region both clouds cover (points within --overlap of the other cloud):
     residue   our points with no reference point within --tol (what the reference filtered
               away and we kept): share, and at 2x and 4x the tolerance
     missing   reference points with none of ours within --tol (surfaces we lack)
     noise     cloud_quality on both (spacing, isolated, wall thickness)
     posts     optional: the same for points inside --box (e.g. the porch columns)
3. Pictures: top and two side views, ours coloured grey where the reference agrees and red where
   it has nothing (residue), reference-only points in blue.

Usage: python -m points_engine.scan.compare_reference --work <work> --out <folder>
       [--cloud clean/cloud_clean_local.ply] [--reference reference/Courtyard.las]
       [--align reference/rs_to_local_20261204.npy] [--box xmin ymin zmin xmax ymax zmax]
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.spatial import cKDTree

from .cloud_quality import measure


def load(path: Path):
    if path.suffix.lower() in (".las", ".laz"):
        import laspy
        las = laspy.read(path)
        return np.c_[las.x, las.y, las.z].astype(np.float64)
    from .colorize import read_ply
    r = read_ply(path)
    return np.c_[r["x"], r["y"], r["z"]].astype(np.float64)


def icp_align(ref, ours, init):
    import open3d as o3d
    src = o3d.geometry.PointCloud(o3d.utility.Vector3dVector(ref))
    dst = o3d.geometry.PointCloud(o3d.utility.Vector3dVector(ours))
    T = init
    for voxel, dist in ((0.4, 3.0), (0.15, 0.8), (0.05, 0.25), (0.03, 0.10)):
        s, d = src.voxel_down_sample(voxel), dst.voxel_down_sample(voxel)
        d.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=voxel * 3, max_nn=30))
        r = o3d.pipelines.registration.registration_icp(
            s, d, dist, T, o3d.pipelines.registration.TransformationEstimationPointToPlane(),
            o3d.pipelines.registration.ICPConvergenceCriteria(max_iteration=60))
        T = r.transformation
        print(f"  ICP voxel {voxel} m: fitness {r.fitness:.3f}, rmse {r.inlier_rmse * 100:.2f} cm",
              flush=True)
    return np.asarray(T), float(r.fitness), float(r.inlier_rmse)


def apply(T, P):
    return P @ T[:3, :3].T + T[:3, 3]


def refine_tiles(R, ours, tile=15.0, margin=5.0):
    """The two clouds come from different scanner paths (RayStudio's and ours differ by ~0.2 m
    median along a long walk), so one rigid alignment leaves some areas 5-13 cm apart. Refine it
    per tile: a small ICP of the reference's points in each tile (plus a margin) onto ours, then
    move only the tile's own points. Returns the adjusted reference and per-tile shifts (cm)."""
    import open3d as o3d
    out = R.copy()
    keys = np.floor(R[:, :2] / tile).astype(int)
    shifts = []
    t_ours = cKDTree(ours[:, :2])
    for key in np.unique(keys, axis=0):
        lo, hi = key * tile - margin, (key + 1) * tile + margin
        mr = np.all((R[:, :2] >= lo) & (R[:, :2] < hi), 1)
        io = t_ours.query_ball_point((lo + hi) / 2, r=float(np.hypot(*(hi - lo)) / 2))
        Q = ours[io]
        Q = Q[np.all((Q[:, :2] >= lo) & (Q[:, :2] < hi), 1)]
        own = np.all(keys == key, 1)
        if mr.sum() < 5000 or len(Q) < 5000:
            continue
        s = o3d.geometry.PointCloud(o3d.utility.Vector3dVector(R[mr])).voxel_down_sample(0.03)
        d = o3d.geometry.PointCloud(o3d.utility.Vector3dVector(Q)).voxel_down_sample(0.03)
        d.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=0.12, max_nn=30))
        T = np.eye(4)
        for dist in (0.3, 0.1, 0.05):
            T = np.asarray(o3d.pipelines.registration.registration_icp(
                s, d, dist, T,
                o3d.pipelines.registration.TransformationEstimationPointToPlane(),
                o3d.pipelines.registration.ICPConvergenceCriteria(max_iteration=50))
                .transformation)
        move = np.linalg.norm(apply(T, R[own]) - R[own], axis=1)
        if np.median(move) > 0.5:  # a tile ICP that ran off: keep the global alignment
            continue
        out[own] = apply(T, R[own])
        shifts.append(round(float(np.median(move)) * 100, 1))
    return out, shifts


def rasterise(views, P, colours, size=1400):
    """Orthographic pictures: views = list of (name, (axis_u, axis_v)), points painted far to
    near along the remaining axis so nearer points stay on top."""
    out = {}
    lo, hi = P.min(0), P.max(0)
    for name, (u, v) in views:
        w = 3 - u - v
        su, sv = hi[u] - lo[u], hi[v] - lo[v]
        s = size / max(su, sv)
        W, H = int(su * s) + 1, int(sv * s) + 1
        img = np.full((H, W, 3), 255, np.uint8)
        order = np.argsort(P[:, w])  # far first (lower values first)
        x = ((P[order, u] - lo[u]) * s).astype(int)
        y = (H - 1 - (P[order, v] - lo[v]) * s).astype(int)
        img[y, x] = colours[order]
        out[name] = Image.fromarray(img)
    return out


def main():
    ap = argparse.ArgumentParser(description="Compare our cloud with a reference cloud")
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--cloud", default="clean/cloud_clean_local.ply", help="relative to work")
    ap.add_argument("--reference", default="reference/Courtyard.las", help="relative to work")
    ap.add_argument("--align", help="saved reference->local 4x4 (.npy, relative to work); "
                                    "made and saved under reference/ if missing")
    ap.add_argument("--init", help="rough starting alignment for ICP (.npy, relative to work, "
                                   "applied to the reference minus the local origin)")
    ap.add_argument("--no-tiles", action="store_true", help="one rigid alignment only")
    ap.add_argument("--tol", type=float, default=0.05, help="agreement distance, m")
    ap.add_argument("--overlap", type=float, default=1.0, help="common region distance, m")
    ap.add_argument("--box", type=float, nargs=6, help="also measure inside this local box")
    ap.add_argument("--max-rigid-cm", type=float, default=5.0,
                    help="refuse if the one rigid alignment is further apart than this (median, "
                         "cm). Raise it only when the two scanner paths are known to differ in "
                         "shape (Garden 2026-12-06: paths 1 m apart, rigid 13.7 cm); the tiles "
                         "then do the local fitting and their moves show the shape difference")
    ap.add_argument("--diagnose", action="store_true",
                    help="measure and draw even when an alignment check fails (the report says "
                         "alignment_failed); to SEE where two clouds disagree, not to score them")
    args = ap.parse_args()
    failed = []
    t0 = time.time()
    w = args.work
    args.out.mkdir(parents=True, exist_ok=True)
    ours = load(w / args.cloud)
    ref = load(w / args.reference)
    print(f"ours {len(ours):,} points, reference {len(ref):,}", flush=True)

    origin = np.array(json.loads((w / "georeference" / "transform.json").read_text())
                      ["local_origin_utm"])
    ref = ref - origin  # still in the reference's own placement, now small numbers
    align_path = w / (args.align or "reference/rs_to_local_20261204.npy")
    if align_path.exists():
        T = np.load(align_path)
        print(f"alignment: {align_path}", flush=True)
        fresh = False
    else:
        print("aligning the reference to our cloud (ICP)...", flush=True)
        if args.init:  # a rough earlier alignment, applied to (reference - local origin)
            init = np.load(w / args.init)
        else:
            init = np.eye(4)
            init[:3, 3] = ours.mean(0) - ref.mean(0)
        T, fit, rmse = icp_align(ref, ours, init)
        fresh = True
    R = apply(T, ref)
    # check the one rigid alignment BEFORE the tiles: the tile step can hide a stale alignment
    # (2026-12-06: the 12-04 alignment after the trajectory fix was 7.2 cm off here, tiles moved
    # up to 49 cm, and the after-tiles check still passed; a good one is about 3 cm)
    d_pre, _ = cKDTree(R).query(ours[::10], workers=-1, distance_upper_bound=args.overlap)
    pre = float(np.median(d_pre[np.isfinite(d_pre)]))
    print(f"one rigid alignment: median distance {pre * 100:.1f} cm", flush=True)
    if pre > args.max_rigid_cm / 100 and args.diagnose:
        failed.append(f"rigid {pre * 100:.1f} cm > {args.max_rigid_cm:g} cm")
    elif pre > args.max_rigid_cm / 100:
        raise SystemExit(f"alignment does not fit before tile refinement: median distance "
                         f"{pre * 100:.1f} cm (limit {args.max_rigid_cm:g} cm, --max-rigid-cm). "
                         + ("Try --init with a rougher alignment." if fresh else
                            f"Pass a new --align file name to re-align (e.g. after the cloud "
                            f"or trajectory changed); {align_path.name} no longer fits."))
    tile_shifts = []
    if not args.no_tiles:
        print("refining the alignment per 15 m tile...", flush=True)
        R, tile_shifts = refine_tiles(R, ours)

    t_ours, t_ref = cKDTree(ours), cKDTree(R)
    d_ours, _ = t_ref.query(ours, workers=-1, distance_upper_bound=args.overlap)
    d_ref, _ = t_ours.query(R, workers=-1, distance_upper_bound=args.overlap)
    in_o, in_r = np.isfinite(d_ours), np.isfinite(d_ref)
    agree = float(np.median(d_ours[in_o]))
    if agree > 0.03 and args.diagnose:
        failed.append(f"after tiles {agree * 100:.1f} cm > 3 cm")
        print("DIAGNOSE: alignment checks failed (" + "; ".join(failed) + "); measuring anyway",
              flush=True)
    elif agree > 0.03:
        raise SystemExit(f"alignment does not fit: median distance {agree * 100:.1f} cm "
                         f"(expected under 3 cm). " + ("Try --init with a rougher alignment."
                                                       if fresh else
                                                       f"Delete {align_path} to re-align."))
    if fresh and not failed:  # never save an alignment that failed its checks
        np.save(align_path, T)
        print(f"saved {align_path}", flush=True)
    tol = args.tol
    rep = {
        "cloud": args.cloud, "reference": args.reference, "alignment": str(align_path),
        "alignment_new": fresh, "tile_refinement_cm_median_moves": sorted(tile_shifts),
        "tolerance_m": tol, "overlap_m": args.overlap,
        "median_distance_before_tiles_cm": round(pre * 100, 2),
        "max_rigid_cm": args.max_rigid_cm,
        "alignment_failed": failed or None,
        "median_distance_ours_to_reference_cm": round(agree * 100, 2),
        "ours_points": int(len(ours)), "reference_points": int(len(R)),
        "ours_outside_overlap_pct": round(float((~in_o).mean() * 100), 2),
        "reference_outside_overlap_pct": round(float((~in_r).mean() * 100), 2),
        "residue_pct": {f"{int(k * tol * 100)}cm": round(float((d_ours[in_o] > k * tol).mean()
                                                                * 100), 2) for k in (1, 2, 4)},
        "missing_pct": {f"{int(k * tol * 100)}cm": round(float((d_ref[in_r] > k * tol).mean()
                                                                * 100), 2) for k in (1, 2, 4)},
        "noise_ours": measure(ours[in_o]), "noise_reference": measure(R[in_r]),
    }
    if args.box:
        b = np.array(args.box)
        mo = np.all((ours >= b[:3]) & (ours <= b[3:]), 1)
        mr = np.all((R >= b[:3]) & (R <= b[3:]), 1)
        rep["box"] = {"box": args.box, "ours_points": int(mo.sum()), "reference_points":
                      int(mr.sum()),
                      "residue_pct": round(float((d_ours[mo] > tol).mean() * 100), 2),
                      "missing_pct": round(float((d_ref[mr] > tol).mean() * 100), 2),
                      "noise_ours": measure(ours[mo]) if mo.sum() > 100 else None,
                      "noise_reference": measure(R[mr]) if mr.sum() > 100 else None}

    # pictures, over the common region only
    grey, red, blue = np.array([150, 150, 150]), np.array([220, 30, 30]), np.array([40, 90, 230])
    Po, Pr = ours[in_o], R[in_r & (d_ref > tol)]
    col_o = np.where((d_ours[in_o] > tol)[:, None], red, grey).astype(np.uint8)
    P = np.r_[Pr, Po]
    C = np.r_[np.tile(blue, (len(Pr), 1)).astype(np.uint8), col_o]
    for name, img in rasterise([("top", (0, 1)), ("side_x", (0, 2)), ("side_y", (1, 2))],
                               P, C).items():
        img.save(args.out / f"{name}.png")
    if args.box:
        b = np.array(args.box)
        m = np.all((P >= b[:3]) & (P <= b[3:]), 1)
        if m.sum() > 100:
            for name, img in rasterise([("box_x", (0, 2)), ("box_y", (1, 2)),
                                        ("box_top", (0, 1))], P[m], C[m], 900).items():
                img.save(args.out / f"{name}.png")
    rep["seconds"] = round(time.time() - t0, 1)
    (args.out / "report.json").write_text(json.dumps(rep, indent=1))
    print(json.dumps(rep, indent=1))


if __name__ == "__main__":
    main()
