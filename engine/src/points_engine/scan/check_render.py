#!/usr/bin/env python3
"""Check for stage 4: render the coloured cloud from a camera's pose, beside the real photo.

If trajectory, timing and calibration are right, edges in the render line up with edges in the
photo. A consistent shift means a time offset or calibration error; colour from the wrong
surface means the occlusion test leaked.

Usage: python -m points_engine.scan.check_render --work <work> --frames 100 500 900 [--camera left]
Writes <work>/cloud/check_render_<camera>_<frame>.jpg
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

import numpy as np
from PIL import Image

from .colorize import PoseTrack, load_poses, project_kb
from .colorize import read_ply as read_ply_rec

SCALE = 4  # render at 750x1000


def read_ply(path):
    rec = read_ply_rec(path)
    return (np.c_[rec["x"], rec["y"], rec["z"]].astype(np.float64),
            np.c_[rec["red"], rec["green"], rec["blue"]])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--camera", default="left")
    ap.add_argument("--frames", type=int, nargs="+", default=[100, 500, 900])
    args = ap.parse_args()
    ing = args.work / "ingest"
    cal = json.loads((ing / "calibration.json").read_text())["cameras"][args.camera]
    geo = json.loads((args.work / "georeference" / "transform.json").read_text())
    K, kd = np.array(cal["K"]), np.array(cal["dist"])
    T_lc = np.linalg.inv(np.array(cal["T_cam_lidar"]))
    T_local_map = np.array(geo["T_utm_map"])
    T_local_map[:3, 3] -= np.array(geo["local_origin_utm"])
    track = PoseTrack(*load_poses(args.work / "trajectory" / "poses.tum"))
    pts, rgb = read_ply(args.work / "cloud" / "cloud_local.ply")
    frames = [f for f in csv.DictReader(open(ing / "frames.csv")) if f["camera"] == args.camera]
    W, H = cal["width"] // SCALE, cal["height"] // SCALE
    for fi in args.frames:
        f = frames[fi]
        R, p = track.at(np.array([float(f["stamp"])]))
        T_ml = np.eye(4)
        T_ml[:3, :3], T_ml[:3, 3] = R.as_matrix()[0], p[0]
        T_cl = np.linalg.inv(T_local_map @ T_ml @ T_lc)  # local -> camera
        pc = pts @ T_cl[:3, :3].T + T_cl[:3, 3]
        near = np.linalg.norm(pc, axis=1) < 40
        pc, col = pc[near], rgb[near]
        u, v, th = project_kb(pc, K, kd)
        ok = (th < np.radians(95)) & (u >= 0) & (u < cal["width"]) & (v >= 0) & (v < cal["height"])
        ui, vi = (u[ok] / SCALE).astype(int), (v[ok] / SCALE).astype(int)
        d, c = np.linalg.norm(pc[ok], axis=1), col[ok]
        img = np.zeros((H, W, 3), np.uint8)
        order = np.argsort(-d)  # far first, near overwrite
        for du in (0, 1):  # 2x2 splat to close small gaps
            for dv in (0, 1):
                img[np.clip(vi[order] + dv, 0, H - 1), np.clip(ui[order] + du, 0, W - 1)] = c[order]
        photo = Image.open(ing / f["file"])
        photo.draft("RGB", (W, H))
        sheet = Image.new("RGB", (2 * W, H))
        sheet.paste(photo.convert("RGB").resize((W, H)), (0, 0))
        sheet.paste(Image.fromarray(img), (W, 0))
        path = args.work / "cloud" / f"check_render_{args.camera}_{fi:04d}.jpg"
        sheet.save(path, quality=88)
        print(path)


if __name__ == "__main__":
    main()
