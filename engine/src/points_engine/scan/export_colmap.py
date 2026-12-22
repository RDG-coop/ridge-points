#!/usr/bin/env python3
"""Stage 5, splat dataset: a COLMAP text model built from our own poses (no SfM).

For every frame: the camera pose comes from the lidar trajectory, the georeference and the
(refined) lidar->camera calibration, in the same local metres as cloud_local.ply, so splats,
cloud and mesh line up in Blender. The fisheye frame is re-projected to an ordinary pinhole
image (most splat trainers, Brush included, expect pinhole), with a matching mask. Seed points
come from the coloured cloud (better than sparse SfM points).

Writes <work>/splat_dataset/:
  images/<camera>_<stamp>.jpg     pinhole frames
  masks/<camera>_<stamp>.png      255 = use, 0 = ignore (operator, outside the fisheye)
  sparse/0/cameras.txt, images.txt, points3D.txt   COLMAP text model
Usage: python -m points_engine.scan.export_colmap --work <work> [--width 1200] [--hfov 100]
"""
from __future__ import annotations

import argparse
import json
import os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.ndimage import map_coordinates
from scipy.spatial.transform import Rotation

from .colorize import PoseTrack, frames_to_use, load_poses, read_ply
from .common import Stage
from .sky import SKY_MIN_LEVEL, is_sky


VIEWS = {  # virtual pinhole views cut from each fisheye frame: (yaw, pitch) in degrees
    "center": (0.0, 0.0),
    "down": (0.0, 55.0),     # the ground near the scanner, which the lidar never sees
    "up": (0.0, -45.0),
    "left": (-55.0, 0.0),
    "right": (55.0, 0.0),
}


def view_rotation(yaw_deg, pitch_deg):
    """Rotation taking virtual-view directions into the fisheye camera frame
    (x right, y down, z forward): pitch > 0 looks down, yaw > 0 looks right."""
    return Rotation.from_euler("yx", [yaw_deg, -pitch_deg], degrees=True).as_matrix()


def pinhole_maps(cal, width, height, hfov_deg, R_fv=np.eye(3)):
    """Source fisheye pixel coordinates for each pixel of a (rotated) pinhole view."""
    f = (width / 2) / np.tan(np.radians(hfov_deg) / 2)
    K, k = np.array(cal["K"]), np.array(cal["dist"])
    v, u = np.mgrid[0:height, 0:width].astype(np.float64)
    d = np.stack([(u - width / 2 + 0.5) / f, (v - height / 2 + 0.5) / f, np.ones_like(u)], -1)
    d = d @ R_fv.T
    x, y, z = d[..., 0], d[..., 1], d[..., 2]
    r = np.hypot(x, y)
    th = np.arctan2(r, z)
    t2 = th * th
    thd = th * (1 + k[0] * t2 + k[1] * t2 ** 2 + k[2] * t2 ** 3 + k[3] * t2 ** 4)
    s = np.where(r > 1e-12, thd / np.maximum(r, 1e-12), 0.0)
    mu, mv = K[0, 0] * x * s + K[0, 2], K[1, 1] * y * s + K[1, 2]
    beyond = th > np.radians(95)  # outside the lens's usable circle
    mu[beyond], mv[beyond] = -1, -1
    return f, mu, mv


def _remap(job):
    src, mask_path, out_img, out_mask, mu, mv, sky_level = job
    a = np.asarray(Image.open(src).convert("RGB"), dtype=np.float32)
    coords = np.stack([mv, mu])
    out = np.stack([map_coordinates(a[..., c], coords, order=1, mode="constant")
                    for c in range(3)], axis=-1)
    out8 = np.clip(out, 0, 255).astype(np.uint8)
    Image.fromarray(out8).save(out_img, quality=92)
    m = np.asarray(Image.open(mask_path)) > 0
    mm = map_coordinates(m.astype(np.uint8), coords, order=0, mode="constant") > 0
    if sky_level:
        # sky (clipped to a neutral white) carries no colour; training on it grows sky blobs
        mm &= ~is_sky(out8, level=sky_level)
    Image.fromarray((mm * 255).astype(np.uint8)).save(out_mask)
    return out_img


def main():
    ap = argparse.ArgumentParser(description="Stage 5: COLMAP dataset for splat training")
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--width", type=int, default=1200)
    ap.add_argument("--height", type=int, default=1600)
    ap.add_argument("--hfov", type=float, default=100.0, help="horizontal field of view, deg")
    ap.add_argument("--stride", type=int, default=1)
    ap.add_argument("--views", default="center,down",
                    help=f"pinhole views per fisheye frame, from: {', '.join(VIEWS)}")
    ap.add_argument("--sky-level", type=int, default=SKY_MIN_LEVEL,
                    help="mask sky-like pixels: neutral, darkest channel >= this (0 = off)")
    ap.add_argument("--seed-points", type=int, default=500_000)
    ap.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    ap.add_argument("--out-name", default="splat_dataset",
                    help="dataset folder name (several variants can sit side by side)")
    ap.add_argument("--fixed-masks-only", action="store_true",
                    help="ignore per-frame person masks (for a baseline)")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    stage = Stage(args.work, args.out_name)
    if stage.done() and not args.force:
        print(f"splat_dataset already done: {stage.marker.read_text()}")
        return
    out = stage.start()
    for d in ("images", "masks", "sparse/0"):
        (out / d).mkdir(parents=True, exist_ok=True)
    ing = args.work / "ingest"
    calib = json.loads((ing / "calibration.json").read_text())["cameras"]
    geo = json.loads((args.work / "georeference" / "transform.json").read_text())
    rp = args.work / "refine" / "refine.json"
    refine = json.loads(rp.read_text()) if rp.exists() else {}
    t_off = refine.get("time_offset_s", 0.0)
    track = PoseTrack(*load_poses(args.work / "trajectory" / "poses.tum"))
    T_local_map = np.array(geo["T_utm_map"])
    T_local_map[:3, 3] -= np.array(geo["local_origin_utm"])

    views = [v.strip() for v in args.views.split(",") if v.strip()]
    for v in views:
        if v not in VIEWS:
            raise SystemExit(f"unknown view '{v}'; choose from {', '.join(VIEWS)}")
    cam_ids, maps, T_lc, R_v = {}, {}, {}, {}
    lines = ["# Camera list: CAMERA_ID, MODEL, WIDTH, HEIGHT, PARAMS[]"]
    cid = 0
    for name, cal in sorted(calib.items()):
        T = np.array(cal["T_cam_lidar"])
        if name in refine.get("cam_rotvec", {}):
            dR = np.eye(4)
            dR[:3, :3] = Rotation.from_rotvec(refine["cam_rotvec"][name]).as_matrix()
            T = dR @ T
        T_lc[name] = np.linalg.inv(T)
        for v in views:
            cid += 1
            R_fv = view_rotation(*VIEWS[v])
            f, mu, mv = pinhole_maps(cal, args.width, args.height, args.hfov, R_fv)
            cam_ids[(name, v)], maps[(name, v)] = cid, (mu, mv)
            R_v[v] = R_fv
            lines.append(f"{cid} PINHOLE {args.width} {args.height} {f:.6f} {f:.6f} "
                         f"{args.width / 2:.6f} {args.height / 2:.6f}")
    (out / "sparse/0/cameras.txt").write_text("\n".join(lines) + "\n")

    frames = frames_to_use(ing, args.stride)
    img_lines = ["# IMAGE_ID, QW, QX, QY, QZ, TX, TY, TZ, CAMERA_ID, NAME", "#   (empty)"]
    jobs = []
    i = 0
    for f in frames:
        c = f["camera"]
        R, p = track.at(np.array([float(f["stamp"]) + t_off]))
        T_ml = np.eye(4)
        T_ml[:3, :3], T_ml[:3, 3] = R.as_matrix()[0], p[0]
        # a per-frame mask (operator segmentation) is used when it exists, else the fixed one
        fmask = args.work / "masks" / "frames" / c / f"{f['stamp']}.png"
        mask_src = (fmask if fmask.exists() and not args.fixed_masks_only
                    else args.work / "masks" / f"{c}.png")
        for v in views:
            i += 1
            T_fv = np.eye(4)
            T_fv[:3, :3] = R_v[v]
            T_cw = np.linalg.inv(T_local_map @ T_ml @ T_lc[c] @ T_fv)  # local world -> view
            qx, qy, qz, qw = Rotation.from_matrix(T_cw[:3, :3]).as_quat()
            name = f"{c}_{v}_{f['stamp']}.jpg"
            img_lines += [f"{i} {qw:.9f} {qx:.9f} {qy:.9f} {qz:.9f} {T_cw[0, 3]:.6f} "
                          f"{T_cw[1, 3]:.6f} {T_cw[2, 3]:.6f} {cam_ids[(c, v)]} {name}", ""]
            if not (out / "images" / name).exists():
                jobs.append((ing / f["file"], mask_src, out / "images" / name,
                             out / "masks" / name.replace(".jpg", ".png"), *maps[(c, v)],
                             args.sky_level))
    (out / "sparse/0/images.txt").write_text("\n".join(img_lines) + "\n")
    with ProcessPoolExecutor(args.jobs) as pool:
        for n, _ in enumerate(pool.map(_remap, jobs, chunksize=4)):
            if n % 200 == 0:
                print(f"  image {n + 1}/{len(jobs)}", flush=True)

    rec = read_ply(args.work / "cloud" / "cloud_local.ply")
    rng = np.random.default_rng(0)
    pick = rng.choice(len(rec), min(args.seed_points, len(rec)), replace=False)
    with open(out / "sparse/0/points3D.txt", "w") as fh:
        fh.write("# POINT3D_ID, X, Y, Z, R, G, B, ERROR, TRACK[]\n")
        for j, k in enumerate(pick, start=1):
            r = rec[k]
            fh.write(f"{j} {r['x']:.4f} {r['y']:.4f} {r['z']:.4f} {r['red']} {r['green']} "
                     f"{r['blue']} 0\n")
    print(json.dumps(stage.finish({"frames": len(frames), "views": views, "images": i,
                                   "per_frame_masks": not args.fixed_masks_only,
                                   "sky_level": args.sky_level, "width": args.width,
                                   "height": args.height, "hfov": args.hfov,
                                   "seed_points": int(len(pick)), "time_offset_s": t_off,
                                   "refined_rotation": bool(refine.get("cam_rotvec"))}),
                     indent=1))


if __name__ == "__main__":
    main()
