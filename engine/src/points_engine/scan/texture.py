#!/usr/bin/env python3
"""Stage 9, texture: project the photos onto the mesh as an image texture.

Vertex colours (one colour per vertex, ~4 cm apart) look soft. A texture carries the photos'
own detail. Steps, all CPU, memory about the size of the texture (laptop-safe):
1. A copy of the mesh simplified to --triangles (the detail now lives in the image).
2. UV layout by box projection (points_engine/scan/boxatlas.py): seconds, where xatlas took 40+ min
   and Open3D's UVAtlas crashed on this mesh (2026-12-02).
3. Every texel is mapped to its point and normal on the mesh (each triangle drawn into the
   texture by its UVs).
4. Photos (the splat dataset's straightened frames, our own poses) are used one at a time.
   A photo colours a texel only if the texel is in front of it, inside the image and the mask,
   not blown out, and actually visible: a ray from the camera to the texel must not hit the
   mesh first (Open3D/Embree ray casting). Each contribution is weighted (cos angle / distance)
   ** --sharpness, so the closest, most head-on view dominates without hard seams.
   Open3D's own projector needed 16 GB for 10 photos and averaged all views; not used.
5. Texels no photo sees take the point-cloud colour; chart borders are padded outward so the
   texture does not show seams.

Writes <work>/textured/mesh_textured.obj, .mtl, mesh_textured.png, report.json.
Usage: python -m points_engine.scan.texture --work <work> [--triangles 1000000] [--size 8192]
"""
from __future__ import annotations

import argparse
import json
import resource
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage
from scipy.spatial import cKDTree
from scipy.spatial.transform import Rotation

from .common import Stage
from .sky import is_sky


def read_colmap(ds: Path):
    cams = {}
    for line in (ds / "sparse/0/cameras.txt").read_text().splitlines():
        if line and not line.startswith("#"):
            p = line.split()
            fx, fy, cx, cy = map(float, p[4:8])
            cams[int(p[0])] = (np.array([[fx, 0, cx], [0, fy, cy], [0, 0, 1.0]]),
                               int(p[2]), int(p[3]))
    frames = []
    for l in (ds / "sparse/0/images.txt").read_text().splitlines():
        p = l.split()
        if not l or l.startswith("#") or len(p) < 10:
            continue
        qw, qx, qy, qz, tx, ty, tz = map(float, p[1:8])
        R = Rotation.from_quat([qx, qy, qz, qw]).as_matrix()
        K, W, H = cams[int(p[8])]
        frames.append({"name": p[9], "K": K, "R": R, "t": np.array([tx, ty, tz]), "W": W, "H": H})
    return frames


def rasterize_ids(uv, side):
    """Triangle id per texel (-1 = none): each triangle drawn into the texture by its UVs."""
    img = Image.new("I", (side, side), -1)
    d = ImageDraw.Draw(img)
    px = uv.copy()
    px[..., 0] *= side
    px[..., 1] = (1.0 - px[..., 1]) * side
    for i, tri in enumerate(px):
        d.polygon([tuple(tri[0]), tuple(tri[1]), tuple(tri[2])], fill=i)
    return np.asarray(img, dtype=np.int32)


def texel_points(ids, uv, V, F, side):
    """3D point and face normal for every covered texel (barycentric interpolation)."""
    rows, cols = np.nonzero(ids >= 0)
    t = ids[rows, cols]
    pu = (cols + 0.5) / side
    pv = 1.0 - (rows + 0.5) / side
    a, b, c = uv[t, 0], uv[t, 1], uv[t, 2]
    v0, v1 = b - a, c - a
    v2 = np.c_[pu, pv] - a
    den = v0[:, 0] * v1[:, 1] - v1[:, 0] * v0[:, 1]
    den = np.where(np.abs(den) < 1e-20, 1e-20, den)
    w1 = (v2[:, 0] * v1[:, 1] - v1[:, 0] * v2[:, 1]) / den
    w2 = (v0[:, 0] * v2[:, 1] - v2[:, 0] * v0[:, 1]) / den
    w1, w2 = np.clip(w1, 0, 1), np.clip(w2, 0, 1)
    w0 = np.clip(1 - w1 - w2, 0, 1)
    P = (w0[:, None] * V[F[t, 0]] + w1[:, None] * V[F[t, 1]] + w2[:, None] * V[F[t, 2]])
    n = np.cross(V[F[t, 1]] - V[F[t, 0]], V[F[t, 2]] - V[F[t, 0]])
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
    return rows, cols, P.astype(np.float32), n.astype(np.float32)


def write_obj(path, V, F, uv, png_name):
    mtl = path.with_suffix(".mtl")
    mtl.write_text(f"newmtl scan\nKa 1 1 1\nKd 1 1 1\nKs 0 0 0\nillum 1\nmap_Kd {png_name}\n")
    n = len(F)
    with open(path, "w") as f:
        f.write(f"mtllib {mtl.name}\nusemtl scan\n")
        np.savetxt(f, V, fmt="v %.4f %.4f %.4f")
        np.savetxt(f, uv.reshape(-1, 2), fmt="vt %.6f %.6f")
        vt = np.arange(3 * n).reshape(n, 3) + 1
        face = np.stack([F + 1, vt], axis=2).reshape(n, 6)
        np.savetxt(f, face, fmt="f %d/%d %d/%d %d/%d")


def main():
    import open3d as o3d
    from .boxatlas import box_atlas
    from .colorize import read_ply
    ap = argparse.ArgumentParser(description="Stage 9: texture the mesh from the photos")
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--triangles", type=int, default=1_000_000)
    ap.add_argument("--size", type=int, default=8192, help="texture side, pixels")
    ap.add_argument("--stride", type=int, default=2, help="use every n-th frame")
    ap.add_argument("--radius", type=float, default=25.0, help="use photos within this, m")
    ap.add_argument("--max-angle", type=float, default=75.0, help="deg from the surface normal")
    ap.add_argument("--sharpness", type=float, default=4.0,
                    help="weight exponent: higher favours the single best view")
    ap.add_argument("--limit-frames", type=int, default=0, help="for tests")
    ap.add_argument("--out-name", default="textured")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    stage = Stage(args.work, args.out_name)
    if stage.done() and not args.force:
        print(f"{args.out_name} already done: {stage.marker.read_text()}")
        return
    out = stage.start()
    t0 = time.time()
    mesh = o3d.io.read_triangle_mesh(str(args.work / "mesh" / "mesh_local.ply"))
    n_in = len(mesh.triangles)
    if n_in > args.triangles:
        mesh = mesh.simplify_quadric_decimation(args.triangles)
    mesh.remove_degenerate_triangles()
    mesh.remove_unreferenced_vertices()
    V = np.asarray(mesh.vertices, dtype=np.float64)
    F = np.asarray(mesh.triangles, dtype=np.int64)
    uv, density, charts = box_atlas(V, F, side=args.size)
    ids = rasterize_ids(uv, args.size)
    rows, cols, P, N = texel_points(ids, uv, V, F, args.size)
    del ids
    print(f"mesh {n_in} -> {len(F)} triangles, {charts} charts, {100 / density:.1f} cm/texel, "
          f"{len(P)} texels ({time.time() - t0:.0f} s)", flush=True)

    scene = o3d.t.geometry.RaycastingScene()
    scene.add_triangles(o3d.core.Tensor(V.astype(np.float32)), o3d.core.Tensor(F.astype(np.uint32)))
    tree = cKDTree(P)
    wsum = np.zeros(len(P), np.float32)
    csum = np.zeros((len(P), 3), np.float32)
    ds = args.work / "splat_dataset"
    frames = read_colmap(ds)[:: args.stride]
    if args.limit_frames:
        frames = frames[: args.limit_frames]
    cos_max = np.cos(np.radians(args.max_angle))
    t1 = time.time()
    for k, fr in enumerate(frames):
        C = -fr["R"].T @ fr["t"]  # camera centre in the world
        idx = np.asarray(tree.query_ball_point(C, args.radius), dtype=np.int64)
        if idx.size == 0:
            continue
        D = C - P[idx]
        dist = np.linalg.norm(D, axis=1)
        cosang = np.einsum("ij,ij->i", N[idx], D) / np.maximum(dist, 1e-9)
        # mesh faces are oriented outward from the scanned side; accept either side, but not
        # edge-on (the normal's sign is not trusted everywhere)
        cosang = np.abs(cosang)
        ok = cosang > cos_max
        idx, dist, cosang = idx[ok], dist[ok], cosang[ok]
        pc = P[idx] @ fr["R"].T + fr["t"]
        front = pc[:, 2] > 0.05
        idx, dist, cosang, pc = idx[front], dist[front], cosang[front], pc[front]
        u = fr["K"][0, 0] * pc[:, 0] / pc[:, 2] + fr["K"][0, 2]
        v = fr["K"][1, 1] * pc[:, 1] / pc[:, 2] + fr["K"][1, 2]
        inside = (u >= 0) & (u < fr["W"] - 1) & (v >= 0) & (v < fr["H"] - 1)
        idx, dist, cosang, u, v = idx[inside], dist[inside], cosang[inside], u[inside], v[inside]
        if idx.size == 0:
            continue
        mask = np.asarray(Image.open(ds / "masks" / fr["name"].replace(".jpg", ".png"))) > 0
        ui, vi = u.astype(int), v.astype(int)
        m = mask[vi, ui]
        idx, dist, cosang, u, v, ui, vi = (x[m] for x in (idx, dist, cosang, u, v, ui, vi))
        # visibility: ray from the camera towards the texel must not hit the mesh first
        dirs = (P[idx] - C) / dist[:, None]
        rays = np.c_[np.repeat(C[None], len(idx), 0), dirs].astype(np.float32)
        hit = scene.cast_rays(o3d.core.Tensor(rays))["t_hit"].numpy()
        vis = hit >= dist - np.maximum(0.03, 0.01 * dist)
        idx, dist, cosang, ui, vi = idx[vis], dist[vis], cosang[vis], ui[vis], vi[vis]
        img = np.asarray(Image.open(ds / "images" / fr["name"]).convert("RGB"))
        rgb = img[vi, ui].astype(np.float32)
        good = ~is_sky(rgb)  # sky carries no colour (clips to a neutral white near 237)
        idx, rgb = idx[good], rgb[good]
        w = ((cosang[good] / np.maximum(dist[good], 0.5)) ** args.sharpness).astype(np.float32)
        np.add.at(wsum, idx, w)
        np.add.at(csum, idx, rgb * w[:, None])
        if k % 50 == 0:
            el = time.time() - t1
            print(f"  frame {k + 1}/{len(frames)}  {el:.0f} s, ~"
                  f"{el / (k + 1) * (len(frames) - k - 1):.0f} s left", flush=True)

    seen = wsum > 0
    colour = np.zeros((len(P), 3), np.float32)
    colour[seen] = csum[seen] / wsum[seen, None]
    # unseen texels: the point cloud's colour
    cloud = read_ply(args.work / "cloud" / "cloud_local.ply")
    CP = np.c_[cloud["x"], cloud["y"], cloud["z"]].astype(np.float32)
    CC = np.c_[cloud["red"], cloud["green"], cloud["blue"]].astype(np.float32)
    _d, nn = cKDTree(CP).query(P[~seen], k=1, workers=-1)
    colour[~seen] = CC[nn]
    tex = np.zeros((args.size, args.size, 3), np.uint8)
    tex[rows, cols] = np.clip(colour, 0, 255).astype(np.uint8)
    covered = np.zeros((args.size, args.size), bool)
    covered[rows, cols] = True
    # pad chart borders outward (nearest covered texel), so filtering shows no seams
    _dist, (ri, ci) = ndimage.distance_transform_edt(~covered, return_indices=True)
    tex = tex[ri, ci]
    png = out / "mesh_textured.png"
    Image.fromarray(tex).save(png, optimize=False)
    write_obj(out / "mesh_textured.obj", V, F, uv, png.name)
    peak_gb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024 ** 2
    print(json.dumps(stage.finish({
        "triangles_in": n_in, "triangles": int(len(F)), "charts": charts,
        "texel_cm": round(100 / density, 2), "texels": int(len(P)),
        "texels_seen_by_photos": round(float(seen.mean()), 3), "frames": len(frames),
        "projection_seconds": round(time.time() - t1, 1), "peak_memory_gb": round(peak_gb, 2),
        "settings": {k: getattr(args, k) for k in ("triangles", "size", "stride", "radius",
                                                   "max_angle", "sharpness", "limit_frames")}}),
        indent=1))


if __name__ == "__main__":
    main()
