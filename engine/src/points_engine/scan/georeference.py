#!/usr/bin/env python3
"""Stage 3, georeference: level the lidar trajectory with gravity, place it with GNSS.

1. Level: average the accelerometer, rotated into the map frame by each pose, over the whole
   scan. Motion averages out and what is left is gravity, so its direction is "up".
2. Place: fit heading + translation (4 degrees of freedom) of the levelled trajectory onto the
   GNSS fixes, in a metric projected CRS (UTM). GGA sentences reporting 0 satellites are
   dropped (findings: ~10 m off, 44% of all), then one round of outlier rejection.
   The GNSS antenna lever arm is applied if given (lidar frame, metres).
3. Write the transform map -> projected CRS, and residuals so the result can be judged.
Without GNSS (a scan recorded without it, or fewer than MIN_FIXES usable fixes) the scan is
only levelled: local metres with Z up, X/Y as the lidar path started, origin at the path's
middle; utm_epsg and out_epsg are null, and later stages skip what needs a map position
(ppk, align3dep, export) or place it from another scan (merging, 2026-12-09).

Reads <work>/ingest/{imu,gnss}.csv, <work>/trajectory/poses.tum. Writes <work>/georeference/:
  transform.json   T_utm_map (4x4), UTM EPSG, output EPSG, local origin for Blender
  poses_utm.tum    the trajectory in UTM
  residuals.csv, report.json, residuals.png

Usage: python -m points_engine.scan.georeference --work <work> [--out-epsg 3586]
       [--lever-arm x y z]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from pyproj import CRS, Transformer
from scipy.spatial.transform import Rotation, Slerp

from .common import Stage


MIN_FIXES = 10


def local_only(args, out, stage, t_pose, poses, R_level, g, lever, n_fixes):
    """No usable GNSS: level the path, keep its own heading, origin at its middle."""
    T = np.eye(4)
    T[:3, :3] = R_level
    traj = poses[:, :3, 3] @ R_level.T
    origin = np.round(traj.mean(0), 0)
    q = Rotation.from_matrix(np.einsum("ij,njk->nik", R_level, poses[:, :3, :3]))
    np.savetxt(out / "poses_utm.tum", np.c_[t_pose, traj, q.as_quat()], fmt="%.6f",
               header="t x y z qx qy qz qw  (LOCAL levelled frame, no GNSS)")
    (out / "transform.json").write_text(json.dumps(
        {"T_utm_map": T.tolist(), "utm_epsg": None, "out_epsg": None, "out_crs_name": None,
         "local_origin_utm": origin.tolist(), "lever_arm_lidar_m": lever.tolist(),
         "placed": False, "heights": "relative (no GNSS)",
         "note": "no GNSS: levelled local frame only; the 'utm' names are kept for the "
                 "stages that read this file, the numbers are local metres"}, indent=1))
    report = {"gravity_magnitude": round(g, 3), "utm_epsg": None, "placed": False,
              "gnss_fixes_usable": int(n_fixes), "used": 0,
              "residual_used_horizontal_m": None,
              "why": f"fewer than {MIN_FIXES} usable GNSS fixes: local frame only"}
    print(json.dumps(stage.finish(report), indent=1))


def load_tum(path):
    d = np.loadtxt(path, comments="#")
    T = np.tile(np.eye(4), (len(d), 1, 1))
    T[:, :3, :3] = Rotation.from_quat(d[:, 4:8]).as_matrix()
    T[:, :3, 3] = d[:, 1:4]
    return d[:, 0], T


def levelling_rotation(t_pose, poses, imu):
    m = (imu[:, 0] >= t_pose[0]) & (imu[:, 0] <= t_pose[-1])
    ti, acc = imu[m, 0], imu[m, 4:7]
    rots = Slerp(t_pose, Rotation.from_matrix(poses[:, :3, :3]))(ti)
    g_map = rots.apply(acc).mean(axis=0)  # accelerometer at rest reads +g, i.e. "up"
    up = g_map / np.linalg.norm(g_map)
    R, _ = Rotation.align_vectors([[0, 0, 1]], [up])
    return R.as_matrix(), float(np.linalg.norm(g_map))


def utm_epsg(lon, lat):
    return (32600 if lat >= 0 else 32700) + int((lon + 180) // 6) + 1


def fit_yaw_t(src, dst):
    cs, cd = src.mean(0), dst.mean(0)
    a, b = src[:, :2] - cs[:2], dst[:, :2] - cd[:2]
    yaw = np.arctan2((a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]).sum(), (a * b).sum())
    R = Rotation.from_euler("z", yaw).as_matrix()
    return R, cd - R @ cs


def stats(v):
    if len(v) == 0:  # e.g. no 0-satellite fixes at all (Garden, 2026-12-06)
        return None
    return {"median": round(float(np.median(v)), 3), "p90": round(float(np.percentile(v, 90)), 3),
            "max": round(float(np.max(v)), 3)}


def plot(res_h, keep, nsat, path):
    w, h, m = 1200, 500, 50
    img = Image.new("RGB", (w, h), "white")
    d = ImageDraw.Draw(img)
    ymax = max(5.0, float(np.percentile(res_h, 99)))
    for i, (r, k, n) in enumerate(zip(res_h, keep, nsat)):
        x = m + i * (w - 2 * m) / len(res_h)
        y = h - m - min(r, ymax) / ymax * (h - 2 * m)
        c = (30, 80, 220) if k else ((220, 40, 40) if n == 0 else (240, 160, 0))
        d.ellipse([x - 3, y - 3, x + 3, y + 3], fill=c)
    d.line([m, h - m, w - m, h - m], fill="black")
    d.text((m, 10), f"GNSS horizontal distance from the fitted lidar track (0 to {ymax:.1f} m), "
           "by epoch. blue = used, red = 0-satellite sentence, orange = outlier",
           fill="black", font_size=20)
    img.save(path)


def main():
    ap = argparse.ArgumentParser(description="Stage 3: georeference")
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--out-epsg", type=int, default=3586,
                    help="CRS for final outputs (default 3586, NAD83(NSRS2007) / MA Mainland ftUS)")
    ap.add_argument("--lever-arm", type=float, nargs=3, default=None, metavar=("X", "Y", "Z"),
                    help="GNSS antenna position in the lidar frame, metres")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    stage = Stage(args.work, "georeference")
    if stage.done() and not args.force:
        print(f"georeference already done: {stage.marker.read_text()}")
        return
    out = stage.start()

    t_pose, poses = load_tum(args.work / "trajectory" / "poses.tum")
    imu = np.loadtxt(args.work / "ingest" / "imu.csv", delimiter=",", skiprows=1)
    gnss = np.genfromtxt(args.work / "ingest" / "gnss.csv", delimiter=",", names=True,
                         ndmin=1)

    R_level, g = levelling_rotation(t_pose, poses, imu)
    lever = np.zeros(3) if args.lever_arm is None else np.array(args.lever_arm)
    n_fixes = 0 if gnss.size == 0 else int(((gnss["t"] >= t_pose[0]) & (gnss["t"] <= t_pose[-1])
                                            & (gnss["nsat"] > 0)).sum())
    if n_fixes < MIN_FIXES:
        return local_only(args, out, stage, t_pose, poses, R_level, g, lever, n_fixes)
    # antenna position in the levelled map frame, at every pose
    ant = np.einsum("nij,j->ni", poses[:, :3, :3], lever) + poses[:, :3, 3]
    ant = ant @ R_level.T

    epsg = utm_epsg(float(np.median(gnss["lon"])), float(np.median(gnss["lat"])))
    to_utm = Transformer.from_crs("EPSG:4326", f"EPSG:{epsg}", always_xy=True)
    e, n = to_utm.transform(gnss["lon"], gnss["lat"])
    obs = np.c_[e, n, gnss["h_ell"]]
    inside = (gnss["t"] >= t_pose[0]) & (gnss["t"] <= t_pose[-1])
    at = np.c_[[np.interp(gnss["t"], t_pose, ant[:, k]) for k in range(3)]].T

    keep = inside & (gnss["nsat"] > 0)
    for it in range(2):
        R, t = fit_yaw_t(at[keep], obs[keep])
        res = obs - (at @ R.T + t)
        res_h = np.hypot(res[:, 0], res[:, 1])
        if it == 0:
            keep = keep & (res_h < 3 * np.median(res_h[keep]))

    T_utm_map = np.eye(4)
    T_utm_map[:3, :3] = R @ R_level
    T_utm_map[:3, 3] = t
    # trajectory in UTM, and a local origin (rounded) so Blender gets small numbers
    traj_utm = poses[:, :3, 3] @ T_utm_map[:3, :3].T + T_utm_map[:3, 3]
    origin = np.round(traj_utm.mean(0), -1)
    q = Rotation.from_matrix(np.einsum("ij,njk->nik", T_utm_map[:3, :3], poses[:, :3, :3]))
    np.savetxt(out / "poses_utm.tum", np.c_[t_pose, traj_utm, q.as_quat()], fmt="%.6f",
               header=f"t x y z qx qy qz qw  (EPSG:{epsg}, ellipsoidal height)")
    np.savetxt(out / "residuals.csv", np.c_[gnss["t"], gnss["nsat"], keep, res], delimiter=",",
               fmt="%.4f", header="t,nsat,used,res_e,res_n,res_up", comments="")
    plot(res_h[inside], keep[inside], gnss["nsat"][inside], out / "residuals.png")
    transform = {"T_utm_map": T_utm_map.tolist(), "utm_epsg": epsg, "out_epsg": args.out_epsg,
                 "out_crs_name": CRS.from_epsg(args.out_epsg).name,
                 "local_origin_utm": origin.tolist(), "lever_arm_lidar_m": lever.tolist(),
                 "heights": "ellipsoidal (from GGA altitude + geoid separation)",
                 "note": "GGA positions treated as WGS84; with DGPS-level noise the "
                         "NAD83/WGS84 difference (~1-1.5 m) is not resolved. PPK will need it."}
    (out / "transform.json").write_text(json.dumps(transform, indent=1))
    report = {"gravity_magnitude": round(g, 3), "utm_epsg": epsg,
              "heading_deg": round(float(np.degrees(np.arctan2(R[1, 0], R[0, 0]))), 2),
              "gnss_epochs_in_scan": int(inside.sum()),
              "dropped_zero_satellite": int((inside & (gnss["nsat"] == 0)).sum()),
              "dropped_outliers": int((inside & (gnss["nsat"] > 0) & ~keep).sum()),
              "used": int(keep.sum()), "lever_arm_given": args.lever_arm is not None,
              "residual_used_horizontal_m": stats(res_h[keep]),
              "residual_used_vertical_m": stats(np.abs(res[keep, 2])),
              "mean_residual_used_enu_m": np.round(res[keep].mean(0), 3).tolist(),
              "residual_zero_sat_horizontal_m": stats(res_h[inside & (gnss["nsat"] == 0)])}
    print(json.dumps(stage.finish(report), indent=1))


if __name__ == "__main__":
    main()
