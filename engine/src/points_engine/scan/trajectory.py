#!/usr/bin/env python3
"""Stage 2, lidar trajectory: KISS-ICP odometry over the de-skewed sweeps.

Reads <work>/ingest/lidar.npz, writes <work>/trajectory/:
  poses.tum        one pose per sweep: t x y z qx qy qz qw (lidar frame -> local map frame)
  report.json      path length, start-end gap, comparison with a reference trajectory
  topview.png      the path seen from above (ours; the reference too if given)

The pose time is the sweep's header stamp + half a sweep (0.05 s). Which instant within the
sweep KISS-ICP's de-skewed pose refers to is not documented in the bindings; the colouring stage
measures the effect (a time offset shows as misaligned colour) before we rely on it.

CPU only. Usage: python -m points_engine.scan.trajectory --work <work> [--reference trj.txt]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
from kiss_icp.config import load_config
from kiss_icp.kiss_icp import KissICP
from PIL import Image, ImageDraw
from scipy.spatial.transform import Rotation

from .common import Stage

SWEEP_S = 0.1
ICP_ROTATION_SHARE = 0.3  # measured on Courtyard 2026-12-06 (PIPELINE.md, "trajectory start")


def gyro_orientation(imu):
    """Integrate the gyro (rad/s, lidar frame) into an orientation track; returns a Slerp.

    The IMU reports in the lidar frame (frame_id vanjee_lidar); checked 2026-12-02: walls the
    lidar sees are within ~0.5 deg of vertical by the IMU's gravity, so no extra rotation.
    """
    from scipy.spatial.transform import Slerp
    t, w = imu[:, 0], imu[:, 1:4]
    dt = np.diff(t, prepend=t[0])
    steps = Rotation.from_rotvec(w * dt[:, None])
    rots = [Rotation.identity()]
    for k in range(1, len(t)):
        rots.append(rots[-1] * steps[k])
    return Slerp(t, Rotation.concatenate(rots))


def register_gyro_led(odo, frame, timestamps, icp_rotation_share):
    """KISS-ICP's register_frame, except that only a share of ICP's ROTATION correction is
    kept (translation is ICP's as usual): the gyro-predicted rotation leads.

    Why (2026-12-06): with this 16-ring, upward-looking lidar, ICP loses rotation when the
    operator turns on the spot with a sparse map: on Courtyard's first 25 s it measured 28.4 deg
    for a 33.5 deg turn, and the start of the path ended up 25 deg and 1.5 m off. The gyro over
    one 0.1 s sweep is nearly exact (33.4 deg); a share of ICP's correction cancels its slow drift
    (a complementary filter). Same steps as kiss_icp.KissICP.register_frame (MIT).
    """
    frame = odo.preprocessor.preprocess(frame, timestamps, odo.last_delta)
    source, frame_downsample = odo.voxelize(frame)
    sigma = odo.adaptive_threshold.get_threshold()
    guess = odo.last_pose @ odo.last_delta
    new = odo.registration.align_points_to_map(
        points=source, voxel_map=odo.local_map, initial_guess=guess,
        max_correspondance_distance=3 * sigma, kernel=sigma)
    if callable(icp_rotation_share):  # adaptive (2026-12-09): depends on walking speed
        icp_rotation_share = icp_rotation_share(
            float(np.linalg.norm((np.linalg.inv(odo.last_pose) @ new)[:3, 3])) / SWEEP_S)
    if icp_rotation_share < 1.0:
        corr = Rotation.from_matrix(guess[:3, :3].T @ new[:3, :3]).as_rotvec()
        new = new.copy()
        new[:3, :3] = guess[:3, :3] @ Rotation.from_rotvec(icp_rotation_share * corr).as_matrix()
    odo.adaptive_threshold.update_model_deviation(np.linalg.inv(guess) @ new)
    odo.local_map.update(frame_downsample, new)
    odo.last_delta = np.linalg.inv(odo.last_pose) @ new
    odo.last_pose = new


def speed_share(low=ICP_ROTATION_SHARE, slow=0.3, fast=0.6, start_s=45.0, ramp_s=45.0):
    """ICP's share of the rotation correction from walking speed (m/s): `low` while nearly
    standing (turning on the spot, the start: where ICP lost rotation on Courtyard, D29), full
    (1.0) once walking, a ramp between. Why (2026-12-09): with 30 % everywhere, Longwalk's 32 min
    walk tilted and bent (height drifting 25 ft against the DEM, GPS mismatch 3.5 m median);
    with 100 % everywhere it stayed within a few feet (1.7 m). Turn RATE does not separate the
    two cases (Courtyard's spin ran at 6 deg/s, normal walking wobbles at 20+). Speed alone was
    not enough either: Courtyard's spin happened while moving at 0.3-0.6 m/s, in the first 30 s,
    when the lidar's map is still sparse (D29's cause). So `low` also holds for the first
    `start_s` seconds of the walk, then ramps to full over `ramp_s`."""
    def share(speed, since_start=1e9):
        by_time = 1.0 if since_start >= start_s + ramp_s else (
            low if since_start <= start_s else low + (1.0 - low) * (since_start - start_s) / ramp_s)
        by_speed = 1.0 if speed >= fast else (
            low if speed <= slow else low + (1.0 - low) * (speed - slow) / (fast - slow))
        return min(by_time, by_speed)
    return share


def run_odometry(lidar, min_range, max_range, voxel, imu=None, icp_rotation_share=1.0):
    cfg = load_config(None)
    cfg.data.min_range, cfg.data.max_range, cfg.data.deskew = min_range, max_range, True
    cfg.mapping.voxel_size = voxel
    odo = KissICP(cfg)
    starts = list(lidar["sweep_start"]) + [len(lidar["t"])]
    stamps = lidar["sweep_stamp"]
    t_pose = stamps + SWEEP_S / 2
    orient = gyro_orientation(imu) if imu is not None else None
    poses = np.empty((len(stamps), 4, 4))
    for i in range(len(stamps)):
        a, b = starts[i], starts[i + 1]
        xyz = lidar["xyz"][a:b].astype(np.float64)
        rel = np.clip((lidar["t"][a:b] - stamps[i]) / SWEEP_S, 0.0, 1.0)
        if orient is not None and i > 0:
            # predicted motion since the last sweep: rotation from the gyro, translation from
            # the constant-velocity guess KISS-ICP would have used. It drives both the de-skew
            # and ICP's starting point.
            ta, tb = np.clip([t_pose[i - 1], t_pose[i]], orient.times[0], orient.times[-1])
            r = orient([ta, tb])
            pred = odo.last_delta.copy()
            pred[:3, :3] = (r[0].inv() * r[1]).as_matrix()
            odo.last_delta = pred
        if orient is not None and (callable(icp_rotation_share) or icp_rotation_share < 1.0):
            sh = icp_rotation_share
            if callable(sh):
                since = float(t_pose[i] - t_pose[0])
                sh = (lambda f, s0: (lambda v: f(v, s0)))(icp_rotation_share, since)
            register_gyro_led(odo, xyz, rel, sh)
        else:
            odo.register_frame(xyz, rel)
        poses[i] = odo.last_pose
        if i and i % 2000 == 0:
            print(f"  trajectory: {i:,} of {len(stamps):,} sweeps", flush=True)
    return t_pose, poses


INDOOR_M, INDOOR_SHARE = 8.0, 0.7  # indoors: walls within this, for this share of the walk
INDOOR, OUTDOOR = (0.2, 0.5), (0.5, 1.0)  # (map voxel, nearest range used), m


def indoors(lidar) -> tuple:
    """(is this a scan of rooms?, the share of the walk with nine points in ten within INDOOR_M), from every 97th
    point, 5 s of walk at a time.

    Why (261219, Woodland's house upstairs): with half-metre voxels and everything under 1 m left out (half its
    points), the path slipped at up to 6.7 m/s and the rooms came out doubled. With 0.2 m and 0.5 m it doesn't slip,
    and the same points fill 27 % fewer 10 cm cubes. Both upstairs scans measure 0.95 here; ten others, porches
    included, at most 0.48, and gain 1 to 5 % for two to three times the time, so they keep the coarser map."""
    k = np.arange(0, len(lidar["t"]), 97)
    r = np.linalg.norm(lidar["xyz"][k].astype(float), axis=1)
    k, r = k[r > 0.3], r[r > 0.3]
    part = np.searchsorted(np.asarray(lidar["sweep_start"]), k, "right") // 50
    far = [np.percentile(q, 90) for q in np.split(r, np.flatnonzero(np.diff(part)) + 1) if len(q) > 30]
    share = float(np.mean(np.array(far) < INDOOR_M)) if far else 0.0
    return share >= INDOOR_SHARE, round(share, 2)


def tilt_against_gravity(t_pose, poses, imu, window_s=10.0):
    """How far the path's "up" is from the accelerometer's, in degrees, every few seconds of the
    walk, measured against the path's own whole-walk average (so a constant lean of the frame
    doesn't count: only drift does). The number that says whether the tilt held."""
    orient = gyro_orientation(imu)
    Rm = Rotation.from_matrix(poses[:, :3, :3])
    idx = np.clip(np.searchsorted(t_pose, imu[:, 0]), 0, len(t_pose) - 1)
    ts = np.clip(imu[:, 0], orient.times[0], orient.times[-1])
    tp = np.clip(t_pose[idx], orient.times[0], orient.times[-1])
    a_map = (Rm[idx] * (orient(tp).inv() * orient(ts))).apply(imu[:, 4:7])
    ok = (imu[:, 0] >= t_pose[0]) & (imu[:, 0] <= t_pose[-1])
    a_map, t = a_map[ok], imu[ok, 0]
    mean_up = a_map.mean(axis=0)
    mean_up /= np.linalg.norm(mean_up)
    cs = np.vstack([np.zeros(3), np.cumsum(a_map, axis=0)])
    marks = np.arange(t[0] + window_s, t[-1] - window_s, 2.0)
    if len(marks) == 0:
        return None
    a, b = np.searchsorted(t, marks - window_s), np.searchsorted(t, marks + window_s)
    up = cs[b] - cs[a]
    up /= np.linalg.norm(up, axis=1, keepdims=True)
    deg = np.degrees(np.arccos(np.clip(up @ mean_up, -1, 1)))
    return {"median": round(float(np.median(deg)), 2), "p90": round(float(np.percentile(deg, 90)), 2),
            "max": round(float(deg.max()), 2)}


def to_tum(t, poses):
    q = Rotation.from_matrix(poses[:, :3, :3]).as_quat()  # x y z w
    return np.c_[t, poses[:, :3, 3], q]


def umeyama(src, dst):
    """Rigid (no scale) fit dst ~ R src + t. Returns R, t."""
    ms, md = src.mean(0), dst.mean(0)
    U, _, Vt = np.linalg.svd((dst - md).T @ (src - ms))
    D = np.diag([1, 1, np.sign(np.linalg.det(U @ Vt))])
    R = U @ D @ Vt
    return R, md - R @ ms


def compare(t, xyz, ref):
    """Fit the reference onto ours at common times; residual = shape difference."""
    rt, rxyz = ref[:, 0], ref[:, 1:4]
    m = (t >= rt[0]) & (t <= rt[-1])
    r_at = np.c_[[np.interp(t[m], rt, rxyz[:, k]) for k in range(3)]].T
    R, tr = umeyama(r_at, xyz[m])
    d = np.linalg.norm(xyz[m] - (r_at @ R.T + tr), axis=1)
    return {"n": int(m.sum()), "median_m": round(float(np.median(d)), 3),
            "p90_m": round(float(np.percentile(d, 90)), 3), "max_m": round(float(d.max()), 3)}, \
        r_at @ R.T + tr


def topview(paths, path_png, size=1200, margin=40):
    allxy = np.vstack([p[:, :2] for p, _c in paths])
    lo, hi = allxy.min(0), allxy.max(0)
    s = (size - 2 * margin) / max(hi - lo)
    img = Image.new("RGB", (size, size), "white")
    d = ImageDraw.Draw(img)
    for p, colour in paths:
        uv = [(margin + (x - lo[0]) * s, size - margin - (y - lo[1]) * s) for x, y in p[:, :2]]
        d.line(uv, fill=colour, width=3)
        d.ellipse([uv[0][0] - 8, uv[0][1] - 8, uv[0][0] + 8, uv[0][1] + 8], outline=colour, width=3)
    d.text((margin, 10), f"top view, {1 / s:.3f} m per pixel; circle = start. "
           "blue = ours, red = reference (fitted)", fill="black", font_size=22)
    img.save(path_png)


def main():
    ap = argparse.ArgumentParser(description="Stage 2: lidar trajectory")
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--reference", type=Path, help="reference trajectory (t x y z qx qy qz qw)")
    ap.add_argument("--min-range", type=float, default=None,
                    help="m; drops the operator's body (default: 1.0, indoors 0.5)")
    ap.add_argument("--max-range", type=float, default=60.0)
    ap.add_argument("--voxel", type=float, default=None,
                    help="map voxel size, m (default: 0.5, indoors 0.2)")
    ap.add_argument("--no-imu", action="store_true", help="lidar only (no gyro prediction)")
    ap.add_argument("--icp-rotation-share", default="speed",
                    help="\"speed\" (default since 2026-12-09: the gyro leads in the first minute and "
                         "when nearly standing, ICP otherwise), or a fixed share of ICP's rotation "
                         "correction kept each sweep; "
                         "(1 = plain KISS-ICP, as before 2026-12-06)")
    ap.add_argument("--force", action="store_true", help="redo even if done (overwrites)")
    args = ap.parse_args()
    stage = Stage(args.work, "trajectory")
    if stage.done() and not args.force:
        print(f"trajectory already done: {stage.marker.read_text()}")
        return
    out = stage.start()
    # load every array once: indexing an NpzFile re-reads the whole array from disk each time,
    # which made the per-sweep loop quadratic (Longwalk, 19k sweeps: over an hour, 2026-12-09)
    lidar = dict(np.load(args.work / "ingest" / "lidar.npz"))
    imu = None if args.no_imu else np.loadtxt(args.work / "ingest" / "imu.csv", delimiter=",",
                                              skiprows=1)
    share = (speed_share() if str(args.icp_rotation_share) == "speed"
             else float(args.icp_rotation_share))
    inside, share_near = indoors(lidar)
    voxel, nearest = INDOOR if inside else OUTDOOR
    args.voxel = voxel if args.voxel is None else args.voxel
    args.min_range = nearest if args.min_range is None else args.min_range
    if inside:
        print("a scan of rooms: the path is followed on a finer map", flush=True)
    t, poses = run_odometry(lidar, args.min_range, args.max_range, args.voxel, imu, share)
    tum = to_tum(t, poses)
    np.savetxt(out / "poses.tum", tum, fmt="%.6f", header="t x y z qx qy qz qw")
    xyz = poses[:, :3, 3]
    report = {"sweeps": len(t), "path_length_m": round(float(np.linalg.norm(
        np.diff(xyz, axis=0), axis=1).sum()), 2),
        "start_end_gap_m": round(float(np.linalg.norm(xyz[-1] - xyz[0])), 3),
        "settings": {"min_range": args.min_range, "max_range": args.max_range,
                     "voxel": args.voxel, "indoors": inside, "walls_near_share": share_near, "imu": imu is not None,
                     "icp_rotation_share": args.icp_rotation_share if imu is not None else 1.0}}
    if imu is not None:
        # how far the path's "up" wanders from the accelerometer's along the walk. A number to
        # watch, not to correct by: holding the tilt to the accelerometer was tried and made
        # scans worse (DECISIONS D40, 2026-12-11)
        report["tilt_against_accelerometer_deg"] = tilt_against_gravity(t, poses, imu)
    paths = [(xyz, (30, 80, 220))]
    if args.reference:
        ref = np.loadtxt(args.reference, comments="#")
        report["vs_reference"], fitted = compare(t, xyz, ref)
        report["reference_start_end_gap_m"] = round(float(np.linalg.norm(
            ref[-1, 1:4] - ref[0, 1:4])), 3)
        paths.append((fitted, (220, 40, 40)))
    topview(paths, out / "topview.png")
    print(json.dumps(stage.finish(report), indent=1))


if __name__ == "__main__":
    main()
