#!/usr/bin/env python3
"""Stage 7, mesh: Poisson surface from the coloured cloud, trimmed to where data exists.

1. Thin clean/cloud_clean_local.ply (or cloud/cloud_local.ply) to --voxel (colours and normals averaged per cube).
2. Screened Poisson reconstruction (Open3D) at --depth. Depth 11 over this ~150 m scan is
   ~7 cm cells; each step up doubles detail and roughly quadruples memory.
3. Trim: Poisson closes every gap with invented surface. Remove vertices with low support
   (density below the --density-quantile) and vertices further than --max-dist from any real
   point; then drop tiny disconnected pieces.
4. Small holes left by the trim are filled (--hole-size); gentle Taubin smoothing.
5. Walls: if the planes stage ran, the mesh is built from its wall-snapped cloud and every
   vertex next to a found wall is moved onto that wall's plane (after smoothing, so smoothing
   cannot undo it), so walls come out exactly flat.
6. Quadric simplification to --target-triangles: flat areas lose triangles first; walls are
   snapped again afterwards.
7. Vertex colours come from the nearest real point.
Overhead cables (points_engine/scan/cables.py) are left out of the meshing input; the cloud keeps
them. --keep-cables turns this off.

Writes <work>/mesh/mesh_local.ply (local metres, like the cloud) and report.json.
Usage: python -m points_engine.scan.mesh --work <work> [--depth 11] [--voxel 0.04]
"""
from __future__ import annotations

import argparse
import json
import resource
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

from .colorize import read_ply
from .common import Stage


def main():
    import open3d as o3d
    ap = argparse.ArgumentParser(description="Stage 7: mesh")
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--voxel", type=float, default=0.04)
    ap.add_argument("--depth", type=int, default=11)
    ap.add_argument("--density-quantile", type=float, default=0.10)
    ap.add_argument("--max-dist", type=float, default=0.10, help="m from the nearest real point")
    ap.add_argument("--smooth", type=int, default=5,
                    help="Taubin smoothing iterations after trimming (does not shrink); 0 = off")
    ap.add_argument("--raw-cloud", action="store_true",
                    help="mesh cloud/cloud_local.ply even if clean/ exists")
    ap.add_argument("--min-triangles", type=int, default=500, help="drop smaller pieces")
    ap.add_argument("--keep-cables", action="store_true",
                    help="mesh overhead cables too (they become ribbons)")
    ap.add_argument("--hole-size", type=float, default=0.5,
                    help="fill holes up to this size (m, boundary length scale); 0 = off")
    ap.add_argument("--support", type=float, default=0.15,
                    help="final check: triangle centre/edge midpoints within this of a point, m")
    ap.add_argument("--target-triangles", type=int, default=0,
                    help="simplify to this many triangles (flat areas first); 0 = off (default: with vertex colours, simplifying made long thin triangles that smeared colour, 2026-12-02; the textured mesh simplifies its own copy)")
    ap.add_argument("--float-above", type=float, default=1.5,
                    help="drop pieces whose lowest point is this far above the ground (tree "
                         "canopies, roof scraps); 0 = keep them")
    ap.add_argument("--sliver-width", type=float, default=0.25,
                    help="drop long pieces thinner than this, m (cable remnants); 0 = keep")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    stage = Stage(args.work, "mesh")
    if stage.done() and not args.force:
        print(f"mesh already done: {stage.marker.read_text()}")
        return
    out = stage.start()

    planar = args.work / "planes" / "cloud_planar_local.ply"
    clean = args.work / "clean" / "cloud_clean_local.ply"
    if args.raw_cloud:
        src = args.work / "cloud" / "cloud_local.ply"
    else:
        src = next(p for p in (planar, clean, args.work / "cloud" / "cloud_local.ply")
                   if p.exists())
    print(f"meshing {src}", flush=True)
    rec = read_ply(src)
    XYZ = np.c_[rec["x"], rec["y"], rec["z"]].astype(float)
    cable_info = "off"
    if not args.keep_cables:
        # overhead cables are real (the cloud keeps them) but the mesher turns a cable bundle
        # into a ribbon hanging in the air; leave them out of the surface
        from .cables import find_cables
        cables, cable_info = find_cables(XYZ)
        rec, XYZ = rec[~cables], XYZ[~cables]
        print(f"cables left out of the mesh: {cable_info}", flush=True)
    pc = o3d.geometry.PointCloud()
    pc.points = o3d.utility.Vector3dVector(XYZ)
    pc.normals = o3d.utility.Vector3dVector(np.c_[rec["nx"], rec["ny"], rec["nz"]].astype(float))
    pc.colors = o3d.utility.Vector3dVector(
        np.c_[rec["red"], rec["green"], rec["blue"]].astype(float) / 255)
    pc = pc.voxel_down_sample(args.voxel)
    P = np.asarray(pc.points)
    print(f"{len(rec)} points -> {len(P)} after {args.voxel} m thinning", flush=True)

    mesh, dens = o3d.geometry.TriangleMesh.create_from_point_cloud_poisson(
        pc, depth=args.depth, scale=1.05, linear_fit=False)
    dens = np.asarray(dens)
    n0 = len(mesh.triangles)
    V = np.asarray(mesh.vertices)
    dist, nn = cKDTree(P).query(V, k=1, workers=-1)
    drop = (dens < np.quantile(dens, args.density_quantile)) | (dist > args.max_dist)
    mesh.remove_vertices_by_mask(drop)
    tri_clusters, cluster_n, _ = mesh.cluster_connected_triangles()
    tri_clusters, cluster_n = np.asarray(tri_clusters), np.asarray(cluster_n)
    mesh.remove_triangles_by_mask(cluster_n[tri_clusters] < args.min_triangles)
    mesh.remove_unreferenced_vertices()
    holes = fill_holes(mesh, args.hole_size)
    if args.smooth:
        mesh = mesh.filter_smooth_taubin(number_of_iterations=args.smooth)
    walls = load_walls(args.work) if src == planar else None
    flat_before = snap_to_walls(mesh, walls) if walls else None
    n_before_dec = len(mesh.triangles)
    if args.target_triangles and len(mesh.triangles) > args.target_triangles:
        # quadric decimation removes triangles where the surface is flat first
        mesh = mesh.simplify_quadric_decimation(args.target_triangles)
        if walls:
            snap_to_walls(mesh, walls)
    mesh.remove_degenerate_triangles()
    removed_unsupported = remove_unsupported(mesh, P, args.support)
    mesh.remove_unreferenced_vertices()
    pieces = drop_pieces(mesh, P, args.min_triangles, args.float_above, args.sliver_width)
    print(f"pieces removed: {pieces}", flush=True)
    V = np.asarray(mesh.vertices)
    _d, nn = cKDTree(P).query(V, k=1, workers=-1)
    mesh.vertex_colors = o3d.utility.Vector3dVector(np.asarray(pc.colors)[nn])
    mesh.compute_vertex_normals()
    o3d.io.write_triangle_mesh(str(out / "mesh_local.ply"), mesh, write_ascii=False,
                               compressed=False)
    peak_gb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024 ** 2
    print(json.dumps(stage.finish({
        "source": src.name, "cables": cable_info, "points_used": int(len(P)), "depth": args.depth,
        "triangles_poisson": int(n0), "holes_filled": holes,
        "triangles_before_simplify": int(n_before_dec),
        "triangles_removed_unsupported": removed_unsupported,
        "pieces_removed": pieces,
        "triangles_kept": int(len(mesh.triangles)), "vertices": int(len(V)),
        "bounding_box_m": np.round(np.ptp(V, axis=0), 2).tolist(),
        "wall_vertices_flatness_before_snap": flat_before,
        "peak_memory_gb": round(peak_gb, 2),
        "settings": {k: getattr(args, k) for k in ("voxel", "depth", "density_quantile", "smooth",
                                                   "max_dist", "min_triangles", "hole_size",
                                                   "target_triangles", "float_above",
                                                   "sliver_width")}}), indent=1))


def ground_below(xy, P, cell=2.0, reach=3.0, pct=5):
    """Ground height under each xy: the low (pct) height of the points in each cell, then the
    lowest such cell within `reach` m, so a tree canopy over unscanned ground still finds the
    ground beside it."""
    key = np.floor(P[:, :2] / cell).astype(np.int64)
    k1 = key[:, 0] * 1_000_003 + key[:, 1]
    order = np.argsort(k1)
    u, start = np.unique(k1[order], return_index=True)
    gz = np.array([np.percentile(z, pct) for z in np.split(P[order, 2], start[1:])])
    centres = np.floor(P[order][start, :2] / cell) * cell + cell / 2  # cell of its first point
    idx = cKDTree(centres).query_ball_point(xy, r=reach + cell)
    return np.array([gz[i].min() if i else np.nan for i in idx])


def drop_pieces(mesh, P, min_triangles, float_above, sliver_width, sliver_length=2.0):
    """Remove disconnected pieces that are not real standing surfaces, after all trimming:
      - small pieces (fewer than min_triangles; trimming after Poisson creates new ones);
      - floating pieces, whose lowest point is more than float_above m above the ground below
        them (tree canopies whose trunks are too thin to mesh, roof scraps seen alone, cable
        bundles); pieces that reach the ground (a distant garage, a fence) stay;
      - slivers: long thin pieces (second extent under sliver_width m, longest over
        sliver_length m), mostly cable remnants and edge-on wall strips.
    The largest piece is never removed. Returns a report per reason."""
    T = np.asarray(mesh.triangles)
    V = np.asarray(mesh.vertices)
    cl, cn, area = mesh.cluster_connected_triangles()
    cl, cn, area = np.asarray(cl), np.asarray(cn), np.asarray(area)
    main = int(cn.argmax())
    order = np.argsort(cl, kind="stable")
    groups = np.split(order, np.cumsum(np.bincount(cl, minlength=len(cn)))[:-1])
    reasons = np.full(len(cn), "", dtype=object)
    for k, tris in enumerate(groups):
        if k == main or len(tris) == 0:
            continue
        if cn[k] < min_triangles:
            reasons[k] = "small"
            continue
        Q = V[np.unique(T[tris])]
        if float_above:
            low = Q[np.argsort(Q[:, 2])[: max(1, len(Q) // 100)]]  # lowest 1 %
            g = np.nanmin(ground_below(low[:, :2], P)) if len(low) else np.nan
            if np.isfinite(g) and low[:, 2].mean() - g > float_above:
                reasons[k] = "floating"
                continue
        if sliver_width and len(Q) >= 4:
            ev = np.sqrt(np.maximum(np.linalg.eigvalsh(np.cov((Q - Q.mean(0)).T)), 0)) * 2
            if ev[1] < sliver_width and ev[2] > sliver_length:
                reasons[k] = "sliver"
    drop = reasons[cl] != ""
    mesh.remove_triangles_by_mask(drop)
    mesh.remove_unreferenced_vertices()
    return {r: {"pieces": int((reasons == r).sum()), "triangles": int(cn[reasons == r].sum()),
                "area_m2": round(float(area[reasons == r].sum()), 1)}
            for r in ("small", "floating", "sliver")}


def remove_unsupported(mesh, P, support):
    """Final check: every triangle's centre and edge midpoints must lie within `support` m of a
    real point. Removes simplification spikes (2026-12-02: vertices thrown to ~1e34 m) and hole
    fills that reached across real openings; keeps large flat triangles lying on real points."""
    V = np.asarray(mesh.vertices)
    T = np.asarray(mesh.triangles)
    finite = np.isfinite(V).all(axis=1)
    bad = ~finite[T].all(axis=1)
    a, b, c = V[T[:, 0]], V[T[:, 1]], V[T[:, 2]]
    tree = cKDTree(P)
    for q in ((a + b + c) / 3, (a + b) / 2, (b + c) / 2, (c + a) / 2):
        q = np.where(np.isfinite(q), q, 0.0)
        d, _ = tree.query(q, k=1, distance_upper_bound=support, workers=-1)
        bad |= ~np.isfinite(d)
    mesh.remove_triangles_by_mask(bad)
    return int(bad.sum())


def fill_holes(mesh, hole_size):
    """Close small holes left by trimming (Open3D tensor API). Returns triangles added or a note."""
    import open3d as o3d
    if not hole_size:
        return "off"
    n = len(mesh.triangles)
    try:
        t = o3d.t.geometry.TriangleMesh.from_legacy(mesh).fill_holes(hole_size=hole_size)
        filled = t.to_legacy()
    except Exception as exc:  # not available in every Open3D build
        return f"skipped: {exc}"
    mesh.vertices, mesh.triangles = filled.vertices, filled.triangles
    return int(len(mesh.triangles) - n)


def load_walls(work):
    """Wall points (with their patch) and plane equations from the planes stage."""
    from .colorize import read_ply as rp
    pl = work / "planes"
    if not (pl / "owner.npy").exists():
        return None
    owner = np.load(pl / "owner.npy")
    rec = rp(pl / "cloud_planar_local.ply")
    W = np.c_[rec["x"], rec["y"], rec["z"]].astype(float)[owner >= 0]
    info = json.loads((pl / "planes.json").read_text())
    normals = np.array([x["normal"] for x in info], float)
    offsets = np.array([x["offset"] for x in info], float)
    return {"tree": cKDTree(W), "patch": owner[owner >= 0], "n": normals, "d": offsets}


def snap_to_walls(mesh, walls, near=0.08, tol=0.06):
    """Move vertices next to a found wall onto its plane. Returns flatness before (RMS, m)."""
    import open3d as o3d
    V = np.asarray(mesh.vertices).copy()
    dist, idx = walls["tree"].query(V, k=1, distance_upper_bound=near, workers=-1)
    hit = np.isfinite(dist)
    p = walls["patch"][idx[hit]]
    n = walls["n"][p]
    d = np.einsum("ij,ij->i", V[hit], n) - walls["d"][p]
    ok = np.abs(d) <= tol
    rms = float(np.sqrt(np.mean(d[ok] ** 2))) if ok.any() else None
    sel = np.flatnonzero(hit)[ok]
    V[sel] -= d[ok][:, None] * n[ok]
    mesh.vertices = o3d.utility.Vector3dVector(V)
    return {"vertices_snapped": int(len(sel)), "rms_m": None if rms is None else round(rms, 4)}


if __name__ == "__main__":
    main()
