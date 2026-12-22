"""Fast UV layout by box projection: a deterministic alternative to xatlas for scan meshes.

1. Each triangle gets the one of six directions (+-x, +-y, +-z) its normal is closest to.
2. Triangles that share an edge and the same direction form a chart; the chart is laid flat by
   dropping that axis (orthographic projection), so walls and ground keep true proportions.
3. Charts are packed as rectangles into a square texture, tallest first, in shelves, at one
   uniform density (texels per metre) chosen so that everything fits.
Foliage can fold over itself inside a chart (two leaves projecting to the same spot); that
costs some texture accuracy there and nothing elsewhere. xatlas took over 40 minutes for 289k
triangles of this kind of mesh (2026-12-02); this takes seconds.
"""
from __future__ import annotations

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components


def triangle_charts(V, F):
    a, b, c = V[F[:, 0]], V[F[:, 1]], V[F[:, 2]]
    n = np.cross(b - a, c - a)
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
    axis = np.argmax(np.abs(n), axis=1)
    label = axis * 2 + (n[np.arange(len(n)), axis] < 0)  # 0..5
    # edge adjacency between triangles with the same label
    e = np.sort(np.stack([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]], axis=1).reshape(-1, 2), 1)
    tri = np.repeat(np.arange(len(F)), 3)
    key = e[:, 0].astype(np.int64) * (V.shape[0] + 1) + e[:, 1]
    order = np.argsort(key, kind="stable")
    ks, ts = key[order], tri[order]
    same = ks[1:] == ks[:-1]
    i, j = ts[:-1][same], ts[1:][same]
    keep = label[i] == label[j]
    g = coo_matrix((np.ones(keep.sum()), (i[keep], j[keep])), shape=(len(F), len(F)))
    _, comp = connected_components(g, directed=False)
    return label, axis, comp


def pack_shelves(w, h, side):
    """Positions for rectangles (w, h, in texels) in shelves of a side x side square.
    Returns (x, y) per rectangle, or None if they do not fit."""
    order = np.argsort(-h, kind="stable")
    x = np.zeros(len(w))
    y = np.zeros(len(w))
    cx = cy = shelf_h = 0.0
    for k in order:
        if cx + w[k] > side:
            cy += shelf_h
            cx, shelf_h = 0.0, 0.0
        if cy + h[k] > side or w[k] > side:
            return None
        x[k], y[k] = cx, cy
        cx += w[k]
        shelf_h = max(shelf_h, h[k])
    return x, y


def merge_small_charts(V, F, label, comp, min_tris, cell):
    """Charts with fewer than min_tris triangles (foliage crumbs) are regrouped: same facing
    direction and same `cell`-metre grid cell = one chart. Saves a bordered box per crumb."""
    counts = np.bincount(comp)
    small = counts[comp] < min_tris
    if not small.any():
        return comp
    cen = V[F[small]].mean(axis=1)
    key = np.floor(cen / cell).astype(np.int64)
    key = np.c_[label[small], key]
    _, regroup = np.unique(key, axis=0, return_inverse=True)
    out = comp.copy()
    out[small] = comp.max() + 1 + regroup.ravel()
    _, out = np.unique(out, return_inverse=True)
    return out.ravel()


def tile_charts(Q, comp, tile):
    """Cut each chart into tile x tile metre pieces (by triangle centre, in the chart's own
    plane), so the boxes hug irregular shapes (2026-12-02: triangles filled only 29% of
    their chart boxes)."""
    c = Q.mean(axis=1)
    key = np.c_[comp, np.floor(c / tile).astype(np.int64)]
    _, out = np.unique(key, axis=0, return_inverse=True)
    return out.ravel()


def box_atlas(V, F, side=8192, padding=2, fill=0.8, rotate=True, merge_below=50, cell=1.0,
              tile=4.0):
    """UVs per triangle corner (n, 3, 2) in [0, 1], and the texel density used (texels/m).
    rotate: lay every chart 'landscape' (swap its axes if taller than wide); shelves then
    waste less. Swapping mirrors the chart, which does not matter: each texel is coloured
    from its 3D point, not copied from an image."""
    label, axis, comp = triangle_charts(V, F)
    if merge_below:
        comp = merge_small_charts(V, F, label, comp, merge_below, cell)
    drop = np.array([[1, 2], [0, 2], [0, 1]])  # coordinates kept for each dominant axis
    P = V[F]  # (n, 3, 3)
    keep = drop[axis]  # (n, 2)
    Q = np.take_along_axis(P, keep[:, None, :].repeat(3, 1), axis=2)  # (n, 3, 2) metres
    if tile:
        comp = tile_charts(Q, comp, tile)
    nchart = comp.max() + 1
    lo = np.full((nchart, 2), np.inf)
    hi = np.full((nchart, 2), -np.inf)
    np.minimum.at(lo, comp, Q.min(axis=1))
    np.maximum.at(hi, comp, Q.max(axis=1))
    size_m = np.maximum(hi - lo, 1e-4)
    swap = (size_m[:, 1] > size_m[:, 0]) if rotate else np.zeros(nchart, bool)
    size_m[swap] = size_m[swap][:, ::-1]
    density = np.sqrt(fill * side * side / np.sum(size_m[:, 0] * size_m[:, 1]))
    while True:
        wh = np.ceil(size_m * density) + 2 * padding
        pos = pack_shelves(wh[:, 0], wh[:, 1], side)
        if pos is not None:
            break
        density *= 0.93  # shrink until the shelves fit
    x, y = pos
    off = np.c_[x, y] + padding
    local = Q - lo[comp][:, None, :]
    sw = swap[comp]
    local[sw] = local[sw][:, :, ::-1]
    uv = local * density + off[comp][:, None, :]
    uv /= side
    uv[..., 1] = 1.0 - uv[..., 1]  # image rows go down, texture v goes up
    return uv.astype(np.float32), float(density), int(nchart)
