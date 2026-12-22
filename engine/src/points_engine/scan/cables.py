"""Find overhead cables in a cloud, so the mesh can leave them out.

A cable bundle is real (the point cloud keeps it), but the surface mesher wraps it into a
flat ribbon hanging in the air (Courtyard: the 'white sheet', 2026-12-02). A point is taken
as cable when:
  - it is more than `min_height` above the local ground (5th percentile of z per 2 m cell);
  - its neighbourhood (k nearest) is line-like: (l1 - l2) / l1 > `min_linearity`, with the
    line's direction within ~50 degrees of horizontal (cables sag; poles are vertical);
  - its candidate neighbours join into a straight run longer than `min_length` (branches in a
    tree are short), at most `max_width` across;
  - it is alone: within `iso_radius`, at most `max_other` of the points are not candidates
    (a gutter or eave has a wall and roof next to it; a cable has air).
"""
from __future__ import annotations

import numpy as np
from scipy.spatial import cKDTree

from .clean import local_planes


def height_above_ground(P, cell=2.0, pct=5):
    key = np.floor(P[:, :2] / cell).astype(np.int64)
    k1 = key[:, 0] * 1_000_003 + key[:, 1]
    order = np.argsort(k1)
    ks, zs = k1[order], P[order, 2]
    u, start = np.unique(ks, return_index=True)
    ends = np.r_[start[1:], len(ks)]
    gz = np.array([np.percentile(zs[s:e], pct) for s, e in zip(start, ends)])
    return P[:, 2] - gz[np.searchsorted(u, k1)]


def find_cables(P, min_height=3.0, k=64, min_linearity=0.8, min_length=3.0, max_width=0.3,
                iso_radius=0.4, max_other=0.3):
    import open3d as o3d
    hag = height_above_ground(P)
    hi = np.flatnonzero(hag > min_height)
    mask = np.zeros(len(P), bool)
    if len(hi) < k:
        return mask, {"candidates": 0, "runs": 0, "points": 0}
    E = np.empty((len(hi), 3))
    D = np.empty((len(hi), 3))
    local_planes(P[hi], cKDTree(P[hi]), k, eig_out=E, dir_out=D)
    lin = (E[:, 2] - E[:, 1]) / np.maximum(E[:, 2], 1e-12)
    cand = hi[(lin > min_linearity) & (np.abs(D[:, 2]) < 0.75)]
    if len(cand) == 0:
        return mask, {"candidates": 0, "runs": 0, "points": 0}
    lab = np.asarray(o3d.geometry.PointCloud(o3d.utility.Vector3dVector(P[cand]))
                     .cluster_dbscan(eps=0.3, min_points=5))
    runs = 0
    is_cand = np.zeros(len(P), bool)
    is_cand[cand] = True
    tree = cKDTree(P)
    for L in range(lab.max() + 1 if len(lab) else 0):
        m = cand[lab == L]
        if len(m) < 20:
            continue
        X = P[m] - P[m].mean(0)
        _u, s, vt = np.linalg.svd(X, full_matrices=False)
        proj = X @ vt[0]
        length = proj.max() - proj.min()
        width = 2 * np.sqrt(np.mean((X @ vt[1]) ** 2)) * 2
        if length < min_length or width > max_width:
            continue
        # isolation: share of non-candidate points around the run
        sample = m[:: max(1, len(m) // 200)]
        nb = tree.query_ball_point(P[sample], iso_radius)
        other = np.mean([np.mean(~is_cand[np.asarray(n)]) for n in nb])
        if other > max_other:
            continue
        mask[m] = True
        runs += 1
    return mask, {"candidates": int(len(cand)), "runs": runs, "points": int(mask.sum())}
