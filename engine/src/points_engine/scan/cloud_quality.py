#!/usr/bin/env python3
"""Point-cloud noise, measured on the cloud alone (no reference, no alignment needed), so any
two clouds of the same place can be compared, e.g. ours against RayStudio's export.

  spacing      median distance to the nearest other point (cm)
  isolated     share of points with no other point within 10 cm (spray, stray returns)
  wall patches random 0.25 m neighbourhoods that are walls (normal within 15 deg of
               horizontal) and plane-like at that scale; 'thickness' = the band holding half
               their points (IQR of distances to the patch's plane), cm, for the flattest half
               and for all such patches. Note: a noisy cloud has FEWER patches that count as
               plane-like, so its thickness is measured on its best surfaces (flatters it).

First use (Courtyard, 2026-12-03): RayStudio export 0.47 cm thickness (flattest half), 0.13 %
isolated, 0.93 cm spacing; ours cleaned 2.19 cm, 0.52 %, 2.08 cm; ours raw 3.36 cm, 2.66 %.
Usage: python -m points_engine.scan.cloud_quality <cloud.ply|.las|.laz> [more clouds ...]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree


def load_xyz(path: Path) -> np.ndarray:
    if path.suffix.lower() in (".las", ".laz"):
        import laspy
        las = laspy.read(path)
        P = np.c_[las.x, las.y, las.z]
    else:
        from .colorize import read_ply
        r = read_ply(path)
        P = np.c_[r["x"], r["y"], r["z"]].astype(float)
    return P - np.floor(P.mean(0))  # small numbers, precision kept


def measure(P: np.ndarray, seeds: int = 30000, radius: float = 0.25, seed: int = 0) -> dict:
    rng = np.random.default_rng(seed)
    tree = cKDTree(P)
    sample = P[rng.choice(len(P), min(50000, len(P)), replace=False)]
    d2, _ = tree.query(sample, k=2, workers=-1)
    th = []
    for idx in tree.query_ball_point(P[rng.choice(len(P), min(seeds, len(P)), replace=False)],
                                     r=radius, workers=-1):
        if len(idx) < 30:
            continue
        X = P[idx] - P[idx].mean(0)
        ev, evec = np.linalg.eigh(X.T @ X / len(idx))
        n = evec[:, 0]
        if abs(n[2]) > np.sin(np.radians(15)) or ev[0] > 0.1 * ev[1]:
            continue
        th.append(np.subtract(*np.percentile(X @ n, [75, 25])) * 100)
    th = np.sort(np.array(th)) if th else np.array([np.nan])
    return {"points": int(len(P)), "spacing_cm": round(float(np.median(d2[:, 1]) * 100), 2),
            "isolated_pct": round(float((d2[:, 1] > 0.10).mean() * 100), 2),
            "wall_patches": int(np.isfinite(th).sum()),
            "wall_thickness_flattest_half_cm": round(float(np.median(th[: max(1, len(th) // 2)])),
                                                     2),
            "wall_thickness_all_cm": round(float(np.median(th)), 2)}


def main():
    ap = argparse.ArgumentParser(description="Point-cloud noise, reference-free")
    ap.add_argument("clouds", type=Path, nargs="+")
    args = ap.parse_args()
    for c in args.clouds:
        print(json.dumps({"cloud": str(c), **measure(load_xyz(c))}), flush=True)


if __name__ == "__main__":
    main()
