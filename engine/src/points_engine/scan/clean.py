#!/usr/bin/env python3
"""Stage 6, clean the cloud: remove stray points and smooth sensor noise.

1. Outliers: a point whose 4th-neighbour distance is more than --spray-ratio times its
   neighbours' is dropped (stray returns, spray; adapts to density, so distant sparse surfaces
   stay). The classic statistical filter (scan-wide mean + --std standard deviations of the
   --k neighbour distance) is available with --outliers global; it removed 10-37 % of real
   points 5-20 m from the path on Courtyard, so it is no longer the default.
2. Smoothing, two methods (--smoother):
   - pcl_mls (default when PCL's tools are installed): PCL's Moving Least Squares
     (pcl_mls_smoothing, BSD): fits a small curved surface (2nd-order polynomial) around each
     point within --mls-radius and moves the point onto it, so curved surfaces (cars, posts)
     lose their noise too. Strength presets (--strength): weak 6 cm, medium 12 cm, strong 18 cm.
     Chosen by measurement, 2026-12-03 (scan/DECISIONS.md D21): on a 25 m slice of Courtyard,
     12 cm took wall thickness from 3.4 to 0.9 cm (RayStudio's export: 0.5 cm), moved points
     ~1.4 cm (median), kept corners; MeshLab's RIMLS/APSS crashed, CloudCompare/PDAL have no
     point-moving smoother.
   - plane (fallback, our own): fit a plane to each point's neighbours and move the point onto
     it, at most --max-move. Flat surfaces only.
   Colours come from the nearest original point; normals are re-estimated on the result and
   kept on the original outward side.
3. Noise is measured before and after (cloud_quality: wall-patch thickness, spray, spacing),
   plus how far points moved, so the effect is a number, not an impression.

Reads <work>/cloud/cloud_local.ply, writes <work>/clean/cloud_clean_local.ply, report.json.
Usage: python -m points_engine.scan.clean --work <work> [--strength medium]
"""
from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

from .cloud_quality import measure
from .colorize import read_ply, write_ply
from .common import Stage

MLS_RADIUS = {"weak": 0.06, "medium": 0.12, "strong": 0.18}  # metres


def local_planes(P, tree, k, chunk=400_000, eig_out=None, dir_out=None):
    """Centroid, unit normal and point-to-plane distance for every point's k neighbourhood.
    Optionally fills eig_out (n,3: eigenvalues, ascending) and dir_out (n,3: main direction)."""
    cen = np.empty_like(P)
    nor = np.empty_like(P)
    dist = np.empty(len(P))
    for a in range(0, len(P), chunk):
        b = min(a + chunk, len(P))
        _, idx = tree.query(P[a:b], k=k, workers=-1)
        nb = P[idx]  # (n, k, 3)
        c = nb.mean(axis=1)
        X = nb - c[:, None, :]
        cov = np.einsum("nki,nkj->nij", X, X) / k
        _w, v = np.linalg.eigh(cov)
        n = v[:, :, 0]  # smallest eigenvalue = plane normal
        if eig_out is not None:
            eig_out[a:b] = _w
        if dir_out is not None:
            dir_out[a:b] = v[:, :, 2]  # largest eigenvalue = main direction
        cen[a:b], nor[a:b] = c, n
        dist[a:b] = np.einsum("ni,ni->n", P[a:b] - c, n)
    return cen, nor, dist


def stray_mask(P, spray_ratio=3.0):
    """True for the points to keep: those not much more isolated than their own neighbours
    (local-outlier-factor style). A fixed radius (fewer than 4 others within 10 cm) removed 18 %
    of real points 5-10 m from the path and 47 % at 10-20 m, where points are naturally sparser
    (2026-12-03); this test adapts to density, so a distant wall passes and a stray return next
    to a wall does not. Every number here is local to a point's 16 neighbours: nothing is
    worked out from the scan as a whole."""
    tree = cKDTree(P)
    d4, nb = tree.query(P, k=17, workers=-1)
    own = d4[:, 4]  # distance to the 4th neighbour
    local = np.median(own[nb[:, 1:]], axis=1)  # the same for its 16 neighbours
    return own <= spray_ratio * np.maximum(local, 1e-4)


def main():
    ap = argparse.ArgumentParser(description="Stage 6: clean the cloud")
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--k", type=int, default=16, help="neighbours for the outlier test")
    ap.add_argument("--std", type=float, default=2.0, help="outlier threshold, std devs")
    ap.add_argument("--k-smooth", type=int, default=24, help="neighbours for the plane fit")
    ap.add_argument("--max-move", type=float, default=0.03,
                    help="plane method: largest smoothing move, m")
    ap.add_argument("--outliers", choices=["adaptive", "global"], default="adaptive",
                    help="global adds the classic statistical filter (removes far points)")
    ap.add_argument("--spray-ratio", type=float, default=3.0,
                    help="drop a point whose 4th-neighbour distance is this many times its "
                         "neighbours' (isolated spray)")
    ap.add_argument("--smoother", choices=["auto", "pcl_mls", "plane"], default="auto",
                    help="auto = pcl_mls if PCL's tools are installed, else plane")
    ap.add_argument("--strength", choices=list(MLS_RADIUS), default="medium",
                    help="pcl_mls radius preset: weak 6 cm, medium 12 cm, strong 18 cm")
    ap.add_argument("--mls-radius", type=float, help="pcl_mls radius in m (overrides strength)")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    stage = Stage(args.work, "clean")
    if stage.done() and not args.force:
        print(f"clean already done: {stage.marker.read_text()}")
        return
    out = stage.start()

    rec = read_ply(args.work / "cloud" / "cloud_local.ply")
    P = np.c_[rec["x"], rec["y"], rec["z"]].astype(np.float64)
    rgb = np.c_[rec["red"], rec["green"], rec["blue"]]
    N0 = np.c_[rec["nx"], rec["ny"], rec["nz"]].astype(np.float64)
    n_in = len(P)

    # 1. statistical outlier removal: only with --outliers global. Measured 2026-12-03: its
    # scan-wide threshold removed 1 % of points within 5 m of the path, 10 % at 5-10 m and
    # 37 % at 10-20 m (real but naturally sparser surfaces), so the default is the adaptive
    # test below alone.
    n_stat = 0
    which = np.arange(n_in)  # which point of cloud/ each one is
    if args.outliers == "global":
        tree = cKDTree(P)
        d, _ = tree.query(P, k=args.k + 1, workers=-1)
        md = d[:, 1:].mean(axis=1)
        keep = md <= md.mean() + args.std * md.std()
        P, rgb, N0, which = P[keep], rgb[keep], N0[keep], which[keep]
        n_stat = n_in - len(P)
    keep = stray_mask(P, args.spray_ratio)
    P, rgb, N0, which = P[keep], rgb[keep], N0[keep], which[keep]
    print(f"outliers: {n_stat} statistical + {int((~keep).sum())} isolated, of {n_in}",
          flush=True)
    before = measure(P)

    # 2. smoothing
    method = args.smoother
    if method == "auto":
        method = "pcl_mls" if shutil.which("pcl_mls_smoothing") else "plane"
    if method == "pcl_mls":
        radius = args.mls_radius or MLS_RADIUS[args.strength]
        P2 = pcl_mls(P, radius, out)
    else:
        radius = None
        _c, nor_p, dist = local_planes(P, cKDTree(P), args.k_smooth)
        P2 = P - np.clip(dist, -args.max_move, args.max_move)[:, None] * nor_p
    moved, src = cKDTree(P).query(P2, k=1, workers=-1)
    rgb2, N02 = rgb[src], N0[src]
    _c, nor, _d = local_planes(P2, cKDTree(P2), args.k_smooth)
    flip = np.einsum("ij,ij->i", nor, N02) < 0  # keep the original outward side
    nor[flip] *= -1

    # 3. measure again on the smoothed cloud
    after = measure(P2)
    write_ply(out / "cloud_clean_local.ply", P2.astype(np.float32), rgb2, nor.astype(np.float32))
    np.save(out / "kept.npy", which[src].astype(np.int64))  # the point of cloud/ each was smoothed from
    print(json.dumps(stage.finish({
        "points_in": n_in, "outliers_removed": int(n_in - len(P)), "points_out": int(len(P2)),
        "smoother": method, "mls_radius_m": radius,
        "quality_before": before, "quality_after": after,
        "wall_thickness_cm_before_after": [before["wall_thickness_flattest_half_cm"],
                                           after["wall_thickness_flattest_half_cm"]],
        "moved_median_cm": round(float(np.median(moved)) * 100, 2),
        "moved_p95_cm": round(float(np.percentile(moved, 95)) * 100, 2),
        "settings": {k: getattr(args, k) for k in ("k", "std", "k_smooth", "max_move",
                                                   "outliers", "spray_ratio", "smoother",
                                                   "strength", "mls_radius")}}),
        indent=1))


def pcl_mls(P, radius, tmp: Path):
    """PCL Moving Least Squares via its command-line tool (pcl-tools package)."""
    import subprocess
    from .pcd import read_pcd, write_pcd
    off = np.floor(P.mean(0))
    src, dst = tmp / "mls_in.pcd", tmp / "mls_out.pcd"
    write_pcd(src, P - off)
    p = subprocess.run(["pcl_mls_smoothing", str(src), str(dst), "-radius", str(radius),
                        "-sqr_gauss_param", str(radius * radius), "-polynomial_order", "2"],
                       capture_output=True, text=True)
    if p.returncode != 0 or not dst.exists():
        raise SystemExit(f"pcl_mls_smoothing failed: {p.stdout[-500:]} {p.stderr[-500:]}")
    Q = read_pcd(dst) + off
    src.unlink()
    dst.unlink()
    return Q[np.isfinite(Q).all(1)]


if __name__ == "__main__":
    main()
