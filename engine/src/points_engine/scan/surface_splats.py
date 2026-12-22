#!/usr/bin/env python3
"""Surface splats: a Gaussian-splat file made straight from the coloured point cloud, no training.

Fen's idea (2026-12-06): the coloured points look crisp; fill the gaps between them. Each point
becomes a flat disc (a Gaussian lying in the surface: two axes in the plane, sized to the local
point spacing, one very thin axis along the normal), in the point's own colour, nearly opaque.
This is classic surface splatting (surfels); written in the 3DGS PLY layout, so the same
viewers, `splat_render` and `compare_splats` read it like a trained splat.

What it cannot do (by design, to be measured): no sky (the lidar never hits it), holes where the
lidar did not reach, no view-dependent colour (SH degree 0), and colours are whatever the
colouring stage gave each point.

Reads <work>/<cloud> (default clean/cloud_clean_local.ply: x y z, normals, colours), writes
<out>/surface_splats.ply and <out>/report.json. CPU only, a few minutes.
Usage: python -m points_engine.scan.surface_splats --work <work> --out <folder>
       [--k 8] [--size 0.7] [--thin 0.05] [--opacity 0.95]
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

from .colorize import read_ply

SH_C0 = 0.28209479177387814


def quats_z_to(n):
    """Unit quaternions (w, x, y, z) rotating +z onto each unit normal n (N x 3)."""
    n = n / np.linalg.norm(n, axis=1, keepdims=True)
    w = 1.0 + n[:, 2]
    q = np.c_[w, -n[:, 1], n[:, 0], np.zeros(len(n))]  # axis z x n = (-ny, nx, 0)
    flip = w < 1e-6  # n = -z: any half turn about x
    q[flip] = (0.0, 1.0, 0.0, 0.0)
    return q / np.linalg.norm(q, axis=1, keepdims=True)


def quats_from_axes(e1, e2, n):
    """Unit quaternions (w, x, y, z) of the rotations whose columns are e1, e2, n (N x 3 each,
    orthonormal, right-handed): the splat's local x, y, z axes."""
    from scipy.spatial.transform import Rotation
    q = Rotation.from_matrix(np.stack([e1, e2, n], axis=2)).as_quat()  # x y z w
    return np.c_[q[:, 3], q[:, :3]]


def oval_axes(xyz, nrm, k_stripe=6, k_gap=40, chunk=400_000):
    """Disc axes and sizes that follow the lidar's stripes.

    Near the scanner the 16 rings leave stripes: points ~1 cm apart along a ring, ten or more
    times that between rings. Round discs sized from the nearest neighbours (all on the same
    ring) leave the gaps open. Here, per point:
      e1   the stripe direction: main axis of its k_stripe nearest neighbours, in the surface plane
      e2   across the stripe, in the plane (n x e1)
      along = mean distance to those neighbours, measured along e1
      gap   = distance across (along e2) to the nearest of k_gap neighbours that lies clearly off
              the stripe (|across| > 0.7 x along); where the cloud is even, gap ~ along
    Returns e1, e2, n (unit) and the along/gap lengths (m)."""
    n = nrm / np.linalg.norm(nrm, axis=1, keepdims=True)
    tree = cKDTree(xyz)
    N = len(xyz)
    e1 = np.empty((N, 3))
    along = np.empty(N)
    gap = np.empty(N)
    for a in range(0, N, chunk):
        b = min(N, a + chunk)
        _, idx = tree.query(xyz[a:b], k=k_gap + 1, workers=-1)
        off = xyz[idx[:, 1:]] - xyz[a:b, None, :]                       # (m, k_gap, 3)
        nn = n[a:b, None, :]
        off = off - (off * nn).sum(-1, keepdims=True) * nn              # into the plane
        near = off[:, :k_stripe]
        C = np.einsum("mki,mkj->mij", near, near)
        w, v = np.linalg.eigh(C)
        d1 = v[:, :, 2]                                                 # largest eigenvector
        d1 = d1 - (d1 * n[a:b]).sum(1, keepdims=True) * n[a:b]
        d1 /= np.maximum(np.linalg.norm(d1, axis=1, keepdims=True), 1e-12)
        d2 = np.cross(n[a:b], d1)
        al = np.abs((near * d1[:, None, :]).sum(-1)).mean(1)
        ac = np.abs((off * d2[:, None, :]).sum(-1))
        off_stripe = ac > 0.7 * al[:, None]
        ac = np.where(off_stripe, ac, np.inf).min(1)
        e1[a:b], along[a:b], gap[a:b] = d1, al, ac
    e2 = np.cross(n, e1)
    return e1, e2, n, along, gap


def write_splat_ply(path: Path, xyz, log_scale, quat, opacity_logit, rgb, sh_rest=45):
    """3DGS PLY in the layout Brush writes (x y z, f_dc_0-2, f_rest_0..44, opacity, scale_0-2,
    rot_0-3; no normals). Blender 5.3 reads a file without f_rest (and with normals) as a plain
    point cloud and shows it grey (Fen, 2026-12-06); f_rest is written as zeros (no view-
    dependent colour) so viewers see a degree-3 splat."""
    names = (["x", "y", "z", "f_dc_0", "f_dc_1", "f_dc_2"]
             + [f"f_rest_{i}" for i in range(sh_rest)]
             + ["opacity", "scale_0", "scale_1", "scale_2", "rot_0", "rot_1", "rot_2", "rot_3"])
    a = np.zeros((len(xyz), len(names)), "<f4")
    a[:, 0:3] = xyz
    a[:, 3:6] = (rgb - 0.5) / SH_C0
    o = 6 + sh_rest
    a[:, o] = opacity_logit
    a[:, o + 1:o + 4] = log_scale
    a[:, o + 4:o + 8] = quat
    head = ("ply\nformat binary_little_endian 1.0\n"
            f"element vertex {len(a)}\n"
            + "".join(f"property float {k}\n" for k in names) + "end_header\n")
    path.write_bytes(head.encode() + a.tobytes())


def main():
    ap = argparse.ArgumentParser(description="Gaussian splats straight from the coloured cloud")
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--cloud", default="clean/cloud_clean_local.ply", help="relative to work")
    ap.add_argument("--k", type=int, default=8, help="neighbours for the local spacing")
    ap.add_argument("--size", type=float, default=0.7,
                    help="disc sigma as a share of the local spacing (mean distance to the k "
                         "nearest neighbours); ~0.7 closes gaps without smearing")
    ap.add_argument("--thin", type=float, default=0.05, help="normal axis as a share of sigma")
    ap.add_argument("--opacity", type=float, default=0.95)
    ap.add_argument("--shape", choices=["oval", "round"], default="oval",
                    help="oval: discs stretched across the gaps between lidar stripes; round: "
                         "one size from the nearest neighbours (first version)")
    ap.add_argument("--max-stretch", type=float, default=8.0,
                    help="oval: longest axis at most this many times the shortest")
    ap.add_argument("--max-sigma", type=float, default=0.15,
                    help="m; caps discs in sparse areas (far surfaces) so they do not smear")
    args = ap.parse_args()
    t0 = time.time()
    rec = read_ply(args.work / args.cloud)
    xyz = np.c_[rec["x"], rec["y"], rec["z"]].astype(np.float64)
    nrm = np.c_[rec["nx"], rec["ny"], rec["nz"]].astype(np.float64)
    rgb = np.c_[rec["red"], rec["green"], rec["blue"]].astype(np.float32) / 255.0
    coloured = rgb.max(1) > 0  # the colouring stage leaves unseen points black
    ok = coloured & np.isfinite(nrm).all(1) & (np.linalg.norm(nrm, axis=1) > 0.5)
    xyz, nrm, rgb = xyz[ok], nrm[ok], rgb[ok]
    if args.shape == "round":
        d, _ = cKDTree(xyz).query(xyz, k=args.k + 1, workers=-1)
        spacing = d[:, 1:].mean(1)
        s1 = s2 = np.minimum(args.size * spacing, args.max_sigma)
        quat = quats_z_to(nrm)
    else:
        e1, e2, n, along, gap = oval_axes(xyz, nrm)
        spacing = along
        gap = np.where(np.isfinite(gap), gap, args.max_sigma / args.size)
        s1 = np.minimum(args.size * along, args.max_sigma)
        s2 = np.minimum(np.clip(args.size * gap, s1, s1 * args.max_stretch), args.max_sigma)
        quat = quats_from_axes(e1, e2, n)
    log_scale = np.log(np.c_[s1, s2, np.maximum(args.thin * np.minimum(s1, s2), 1e-4)])
    op = np.log(args.opacity / (1 - args.opacity))
    args.out.mkdir(parents=True, exist_ok=True)
    write_splat_ply(args.out / "surface_splats.ply", xyz, log_scale, quat,
                    np.full(len(xyz), op), rgb)
    rep = {"seconds": round(time.time() - t0, 1), "cloud": args.cloud,
           "points_in": int(len(ok)), "splats": int(ok.sum()),
           "dropped_uncoloured": int((~coloured).sum()),
           "spacing_cm": {k: round(float(np.percentile(spacing, p)) * 100, 2)
                          for k, p in (("p10", 10), ("median", 50), ("p90", 90))},
           "sigma_capped_share": round(float((np.maximum(s1, s2) >= args.max_sigma).mean()), 4),
           "stretch_median": round(float(np.median(np.maximum(s1, s2) / np.minimum(s1, s2))), 2),
           "settings": {k: getattr(args, k) for k in ("shape", "k", "size", "thin", "opacity",
                                                       "max_sigma", "max_stretch")}}
    (args.out / "report.json").write_text(json.dumps(rep, indent=1))
    print(json.dumps(rep, indent=1))


if __name__ == "__main__":
    main()
