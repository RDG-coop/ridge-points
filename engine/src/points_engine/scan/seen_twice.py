#!/usr/bin/env python3
"""Surfaces seen twice: does a wall, or the ground, come out in one place each time the walk saw it?

Why (Fen 261222, Farmhouse: "I'm getting the double wall again"): the return check (revisit_check) compares passes only
where the path comes back within 4 m of itself. A wall seen from 10 m away on one pass and from 3 m on another is never
compared, so a path correction could make every return agree and still double the walls between them. It did.

How: the walk is cut into CHUNK_S pieces. In each, the flat places are found: walls (standing) and level ground. For
every two pieces at least GAP_S apart, each flat point of one looks along its own normal for the same surface in the
other, up to REACH_M away; how far it has to look is how far apart the two sightings are.

The score is a count, not only a distance: a wall doubled by more than REACH_M finds nothing and would drop out of an
average, so `agree` is how many points (one per 8 cm) have their second sighting within AGREE_M. More is better.

Writes <work>/seen_twice/DONE.json.
Usage: python -m points_engine.scan.seen_twice --work <work> [--frame <work whose placement to use>]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

from .colorize import PoseTrack, build_cloud, load_poses
from .common import Stage
from .revisit_check import local_frame

CHUNK_S = 10.0
GAP_S = 30.0
REACH_M = 0.7
AGREE_M = 0.075  # 3 in
APART_M = 0.15   # 6 in
KINDS = ("walls", "ground")


def flat_places(P):
    """(points, normals, tree) of the walls and of the level ground in one piece of the walk; None where too few."""
    import open3d as o3d
    c = o3d.geometry.PointCloud(o3d.utility.Vector3dVector(P)).voxel_down_sample(0.08)
    c.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=0.3, max_nn=30))
    P, N = np.asarray(c.points), np.asarray(c.normals)
    if len(P) < 50:
        return [None, None]
    _d, i = cKDTree(P).query(P, k=12, workers=-1)
    q = P[i] - P[i].mean(1, keepdims=True)
    flat = np.abs(np.einsum("nki,ni->nk", q, N)).max(1) < 0.05
    out = []
    for m in (flat & (np.abs(N[:, 2]) < 0.15), flat & (np.abs(N[:, 2]) > 0.95)):
        out.append((P[m], N[m], cKDTree(P[m])) if m.sum() > 150 else None)
    return out


def apart(A, B):
    """For each flat point of A that has the same surface in B: how far away it is, along A's normal (m)."""
    P, N, _t = A
    Q, M, tree = B
    d, i = tree.query(P, k=60, distance_upper_bound=REACH_M, workers=-1)
    ok = np.isfinite(d)
    i = np.where(ok, i, 0)
    v = Q[i] - P[:, None]
    n = np.einsum("nki,ni->nk", v, N)
    beside = (v ** 2).sum(2) - n ** 2
    ok &= (beside < 0.25 ** 2) & (np.abs(np.einsum("nki,ni->nk", M[i], N)) > 0.95)
    n = np.where(ok, np.abs(n), np.inf).min(1)
    return n[np.isfinite(n)]


def measure(pieces):
    """pieces: a list (in time order, CHUNK_S each) of point arrays or None. Returns the report's numbers."""
    F = [flat_places(p) if p is not None and len(p) > 2000 else [None, None] for p in pieces]
    out = {}
    for k, kind in enumerate(KINDS):
        got = []
        for a in range(len(F)):
            for b in range(a + int(GAP_S / CHUNK_S), len(F)):
                if F[a][k] and F[b][k] and _near(F[a][k][0], F[b][k][0]):
                    got.append(apart(F[a][k], F[b][k]))
        d = np.concatenate(got) if got else np.zeros(0)
        out[kind] = {"points_seen_twice": int(len(d)), "agree": int((d <= AGREE_M).sum()),
                     "apart_in_median": round(float(np.median(d)) / 0.0254, 1) if len(d) else None,
                     "apart_in_p90": round(float(np.percentile(d, 90)) / 0.0254, 1) if len(d) else None,
                     "over_6in_share": round(float((d > APART_M).mean()), 3) if len(d) else None}
    return out


def _near(P, Q):
    return bool((P.min(0) - REACH_M < Q.max(0)).all() and (Q.min(0) - REACH_M < P.max(0)).all())


def pieces_of(work: Path, frame: Path | None = None):
    """The walk's points in CHUNK_S pieces, levelled, built from its lidar on its own path."""
    T, origin = local_frame(frame or work)
    t, xyz, rot = load_poses(work / "trajectory" / "poses.tum")
    track = PoseTrack(t, xyz, rot)
    lidar = dict(np.load(work / "ingest" / "lidar.npz"))
    starts, stamps = np.asarray(lidar["sweep_start"]), np.asarray(lidar["sweep_stamp"])
    out = []
    for a in np.arange(t[0], t[-1], CHUNK_S):
        i, j = np.searchsorted(stamps, [a, a + CHUNK_S])
        if j <= i:
            out.append(None)
            continue
        lo, hi = starts[i], starts[j] if j < len(starts) else len(lidar["t"])
        P, *_ = build_cloud({k: lidar[k][lo:hi] for k in ("xyz", "t", "intensity")}, track, 1.0, 30.0, 0.05)
        out.append(P @ T[:3, :3].T + T[:3, 3] - origin)
    return out


def main():
    ap = argparse.ArgumentParser(description="Surfaces seen twice along a walk: do they agree?")
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--frame", type=Path, help="use this work folder's placement (default: its own)")
    args = ap.parse_args()
    stage = Stage(args.work, "seen_twice")
    stage.start()
    print(json.dumps(stage.finish(measure(pieces_of(args.work, args.frame))), indent=1))


if __name__ == "__main__":
    main()
