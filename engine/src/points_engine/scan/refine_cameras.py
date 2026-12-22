#!/usr/bin/env python3
"""Refine the photo camera positions with COLMAP (BSD), starting from the lidar's.

Why: splat sharpness is limited by camera positions. Brush on RayStudio's refined positions
scored 23.1 dB on held-out photos against 20.1 dB on ours (2026-12-03, scan/DECISIONS.md D27).

COLMAP's documented recipe for known poses, on the splat dataset's forward ("center") views:
  1. feature_extractor: SIFT features per photo, ignoring masked pixels (fisheye border,
     operator); one shared PINHOLE camera (the views are synthetic pinhole crops).
  2. sequential_matcher: match each photo with its neighbours in time. Photos are named
     <time>_<camera>, so left and right interleave and both cameras are matched together.
  3. point_triangulator: build 3D points from the matches with OUR camera positions held fixed.
  4. bundle_adjuster: refine camera positions and points together (lens values fixed).
  5. Put the refined cameras back in the lidar frame (one similarity transform fitted to the
     camera centres, so scale and placement stay the lidar's), report how far cameras moved
     and the reprojection error before and after, and write a new splat dataset with the
     refined positions; each downward view gets its forward view's correction.
The result is judged: the report gives the reprojection error before/after and the camera
moves; the real test is a splat trained on the new dataset (held-out PSNR vs the old one).

Writes <work>/colmap/ (workspace, logs, report) and <work>/<--out-name, default splat_D>/
(images and masks hard-linked from the source dataset, refined sparse/0/).
Each step is skipped if already done, so the stage can be stopped and resumed.
Usage: python -m points_engine.scan.refine_cameras --work <work> [--dataset splat_C]
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import time
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation as Rot

from .common import Stage


def read_images_txt(path: Path) -> dict:
    """name -> (image_id, R world->cam, t, camera_id) from a COLMAP images.txt."""
    out = {}
    lines = [l for l in path.read_text().splitlines() if not l.startswith("#")]
    i = 0
    while i < len(lines):
        p = lines[i].split()
        if len(p) >= 10:
            q = [float(v) for v in p[1:5]]
            R = Rot.from_quat([q[1], q[2], q[3], q[0]]).as_matrix()
            out[p[9]] = (int(p[0]), R, np.array([float(v) for v in p[5:8]]), int(p[8]))
            i += 2
        else:
            i += 1
    return out


def quat_line(R):
    x, y, z, w = Rot.from_matrix(R).as_quat()
    return f"{w:.9f} {x:.9f} {y:.9f} {z:.9f}"


def run(cmd, log: Path):
    t = time.time()
    with open(log, "w") as fh:
        p = subprocess.run(cmd, stdout=fh, stderr=subprocess.STDOUT)
    if p.returncode != 0:
        raise SystemExit(f"{cmd[1]} failed (exit {p.returncode}); see {log}")
    return round(time.time() - t, 1)


def umeyama(X, Y):
    """Similarity (s, R, t) with Y ~ s R X + t."""
    mx, my = X.mean(0), Y.mean(0)
    Xc, Yc = X - mx, Y - my
    U, S, Vt = np.linalg.svd(Yc.T @ Xc / len(X))
    D = np.eye(3)
    D[2, 2] = np.sign(np.linalg.det(U @ Vt))
    R = U @ D @ Vt
    s = np.trace(np.diag(S) @ D) / (Xc ** 2).sum(1).mean()
    return s, R, my - s * R @ mx


def mean_error(points3d_txt: Path):
    e = [float(l.split()[7]) for l in points3d_txt.read_text().splitlines()
         if l and not l.startswith("#")]
    return (round(float(np.mean(e)), 3), len(e)) if e else (None, 0)


def main():
    ap = argparse.ArgumentParser(description="Refine camera positions with COLMAP")
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--dataset", default="splat_C", help="source splat dataset (in work)")
    ap.add_argument("--out-name", default="splat_D")
    ap.add_argument("--overlap", type=int, default=20, help="neighbours matched per photo")
    ap.add_argument("--ba-iterations", type=int, default=300,
                    help="bundle adjustment iteration cap (COLMAP's default 100 stopped short "
                         "on Courtyard: 'No convergence', still improving)")
    ap.add_argument("--redo-adjust", action="store_true",
                    help="run bundle adjustment again (keeps features, matches, triangulation)")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    if not shutil.which("colmap"):
        raise SystemExit("COLMAP not found (Ubuntu: apt install colmap libposelib)")
    stage = Stage(args.work, "colmap")
    if stage.done() and not args.force and not args.redo_adjust:
        print(f"colmap already done: {stage.marker.read_text()}")
        return
    ws = stage.start()
    src = args.work / args.dataset
    old = read_images_txt(src / "sparse" / "0" / "images.txt")
    cam_line = [l for l in (src / "sparse/0/cameras.txt").read_text().splitlines()
                if l and not l.startswith("#")][0].split()
    w, h, params = int(cam_line[2]), int(cam_line[3]), cam_line[4:8]
    times = {}

    # 0. workspace: forward views only, renamed <time>_<camera> so the cameras interleave
    img_dir, mask_dir = ws / "images", ws / "masks"
    img_dir.mkdir(exist_ok=True)
    mask_dir.mkdir(exist_ok=True)
    rename = {}
    for name in old:
        if "_center_" not in name:
            continue
        cam, stamp = name.split("_center_")
        new = f"{stamp[:-4]}_{cam}.jpg"
        rename[new] = name
        for d, target, link in ((img_dir, src / "images" / name, new),
                                (mask_dir, src / "masks" / (name[:-4] + ".png"), new + ".png")):
            if target.exists() and not (d / link).exists():
                os.symlink(target, d / link)
    db = ws / "database.db"
    print(f"{len(rename)} forward views; COLMAP workspace {ws}", flush=True)

    # 1. features
    if not (ws / ".done_extract").exists():
        if db.exists():
            db.unlink()
        times["extract_s"] = run(
            ["colmap", "feature_extractor", "--database_path", str(db),
             "--image_path", str(img_dir), "--ImageReader.mask_path", str(mask_dir),
             "--ImageReader.single_camera", "1", "--ImageReader.camera_model", "PINHOLE",
             "--ImageReader.camera_params", ",".join(params),
             "--SiftExtraction.use_gpu", "0", "--SiftExtraction.max_image_size", str(max(w, h))],
            ws / "log_extract.txt")
        (ws / ".done_extract").write_text(json.dumps(times))
        print(f"features: {times['extract_s']} s", flush=True)

    # 2. matching
    if not (ws / ".done_match").exists():
        times["match_s"] = run(
            ["colmap", "sequential_matcher", "--database_path", str(db),
             "--SiftMatching.use_gpu", "0",
             "--SequentialMatching.overlap", str(args.overlap)],
            ws / "log_match.txt")
        (ws / ".done_match").write_text(json.dumps(times))
        print(f"matching: {times['match_s']} s", flush=True)

    # 3. known-pose model with COLMAP's own image and camera ids
    known = ws / "known"
    known.mkdir(exist_ok=True)
    con = sqlite3.connect(db)
    rows = con.execute("SELECT image_id, name, camera_id FROM images").fetchall()
    cams = con.execute("SELECT camera_id FROM cameras").fetchall()
    con.close()
    (known / "cameras.txt").write_text(
        "".join(f"{c[0]} PINHOLE {w} {h} {' '.join(params)}\n" for c in cams))
    with open(known / "images.txt", "w") as fh:
        for image_id, name, camera_id in rows:
            _i, R, t, _c = old[rename[name]]
            fh.write(f"{image_id} {quat_line(R)} {t[0]:.6f} {t[1]:.6f} {t[2]:.6f} "
                     f"{camera_id} {name}\n\n")
    (known / "points3D.txt").write_text("")
    tri, ba = ws / "triangulated", ws / "adjusted"
    for d in (tri, ba):
        d.mkdir(exist_ok=True)
    if not (ws / ".done_triangulate").exists():
        times["triangulate_s"] = run(
            ["colmap", "point_triangulator", "--database_path", str(db),
             "--image_path", str(img_dir), "--input_path", str(known), "--output_path", str(tri),
             "--Mapper.ba_refine_focal_length", "0", "--Mapper.ba_refine_principal_point", "0",
             "--Mapper.ba_refine_extra_params", "0"],
            ws / "log_triangulate.txt")
        (ws / ".done_triangulate").write_text(json.dumps(times))
        print(f"triangulation: {times['triangulate_s']} s", flush=True)

    # 4. bundle adjustment
    if not (ws / ".done_adjust").exists() or args.redo_adjust:
        times["adjust_s"] = run(
            ["colmap", "bundle_adjuster", "--input_path", str(tri), "--output_path", str(ba),
             "--BundleAdjustment.refine_focal_length", "0",
             "--BundleAdjustment.refine_principal_point", "0",
             "--BundleAdjustment.refine_extra_params", "0",
             "--BundleAdjustment.max_num_iterations", str(args.ba_iterations)],
            ws / "log_adjust.txt")
        (ws / ".done_adjust").write_text(json.dumps(times))
        print(f"bundle adjustment: {times['adjust_s']} s", flush=True)
    for d in (tri, ba):
        txt = d.parent / (d.name + "_txt")
        txt.mkdir(exist_ok=True)
        run(["colmap", "model_converter", "--input_path", str(d), "--output_path", str(txt),
             "--output_type", "TXT"], ws / f"log_convert_{d.name}.txt")

    # 5. back into the lidar frame; report; new dataset
    refined = read_images_txt(ws / "adjusted_txt" / "images.txt")
    names = [n for n in refined if n in rename]
    C_old = np.array([-old[rename[n]][1].T @ old[rename[n]][2] for n in names])
    C_ba = np.array([-refined[n][1].T @ refined[n][2] for n in names])
    s, Rg, tg = umeyama(C_ba, C_old)
    new_pose = {}
    moves, turns = [], []
    for n, c_ba in zip(names, C_ba):
        R_new = refined[n][1] @ Rg.T
        C_new = s * Rg @ c_ba + tg
        _i, R_o, t_o, _c = old[rename[n]]
        C_o = -R_o.T @ t_o
        new_pose[rename[n]] = (R_new, C_new, R_o, C_o)
        moves.append(np.linalg.norm(C_new - C_o))
        turns.append(np.degrees(Rot.from_matrix(R_new @ R_o.T).magnitude()))
    # the error before/after comes from COLMAP's own bundle adjustment report: the per-point
    # error in points3D.txt is not recomputed by bundle_adjuster (it read 1.664 px before and
    # after on Courtyard while the report said 1.00 -> 0.37)
    ba_log = (ws / "log_adjust.txt").read_text()

    def field(name):
        import re
        m = re.findall(rf"{name}\s*:\s*([^\n]+)", ba_log)
        return m[-1].strip() if m else None
    ba_report = {"initial_cost_px": field("Initial cost"), "final_cost_px": field("Final cost"),
                 "iterations": field("Iterations"), "termination": field("Termination")}
    _e, n_points = mean_error(ws / "adjusted_txt" / "points3D.txt")

    out = args.work / args.out_name
    for sub in ("images", "masks", "sparse/0"):
        (out / sub).mkdir(parents=True, exist_ok=True)
    for f in (src / "images").iterdir():
        if not (out / "images" / f.name).exists():
            os.link(f, out / "images" / f.name)  # hard link: a real file for Brush on Windows
    for f in (src / "masks").iterdir():
        if not (out / "masks" / f.name).exists():
            os.link(f, out / "masks" / f.name)
    shutil.copy(src / "sparse/0/cameras.txt", out / "sparse/0/cameras.txt")
    shutil.copy(src / "sparse/0/points3D.txt", out / "sparse/0/points3D.txt")  # lidar seeds
    lines = ["# refined by points_engine.scan.refine_cameras (COLMAP bundle adjustment)\n"]
    kept = 0
    for name, (image_id, R_o, t_o, cam_id) in sorted(old.items(), key=lambda kv: kv[1][0]):
        fwd = name.replace("_down_", "_center_")
        if fwd in new_pose:
            R_fn, C_fn, R_fo, C_fo = new_pose[fwd]
            Q = R_o @ R_fo.T  # this view relative to its forward view (identity for forward)
            R = Q @ R_fn
            C = (-R_o.T @ t_o) + (C_fn - C_fo)
            t = -R @ C
            kept += 1
        else:
            R, t = R_o, t_o
        lines.append(f"{image_id} {quat_line(R)} {t[0]:.6f} {t[1]:.6f} {t[2]:.6f} {cam_id} "
                     f"{name}\n\n")
    (out / "sparse/0/images.txt").write_text("".join(lines))
    report = {**times, "forward_views": len(rename), "refined_forward_views": len(names),
              "views_written_refined": kept, "views_total": len(old),
              "bundle_adjustment": ba_report,
              "points_triangulated": n_points,
              "similarity_back_to_lidar_scale": round(float(s), 5),
              "camera_move_cm_median_p90": [round(float(np.median(moves)) * 100, 1),
                                            round(float(np.percentile(moves, 90)) * 100, 1)],
              "camera_turn_deg_median_p90": [round(float(np.median(turns)), 3),
                                             round(float(np.percentile(turns, 90)), 3)],
              "dataset": str(out)}
    print(json.dumps(stage.finish(report), indent=1))


if __name__ == "__main__":
    main()
