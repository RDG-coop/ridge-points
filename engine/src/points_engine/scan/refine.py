#!/usr/bin/env python3
"""Stage 4a, refine: measure the camera time offset and small calibration rotations.

If a camera's pose is slightly wrong in time or angle, the same surface point gets different
colours from different frames. So the right values are those that make the photos agree:
for a sample of points, the spread (standard deviation) of brightness across all the views
that see it, averaged over points. Lower = better agreement.

Searched, in order:
  1. a time offset added to every frame's timestamp (both cameras share one trigger), which
     also absorbs where in the sweep the lidar pose really sits;
  2. a small rotation per camera (camera-frame rotation vector), by coordinate descent.
The search grid and every score are written down, so the result can be judged (a minimum
at the edge of the grid, or a flat curve, means "not measured").

Writes <work>/refine/refine.json {time_offset_s, cam_rotvec{camera: [rx, ry, rz]}, scores}.
CPU, ~10-20 min. Usage: python -m points_engine.scan.refine --work <work>
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np

from .colorize import Colourer, PoseTrack, build_cloud, estimate_normals, frames_to_use, load_poses
from .common import Stage


class Scorer:
    def __init__(self, work, n_points, stride, seed=0):
        track = PoseTrack(*load_poses(work / "trajectory" / "poses.tum"))
        lidar = np.load(work / "ingest" / "lidar.npz")
        pts, _i, sensor, _n = build_cloud(lidar, track, 1.0, 25.0, 0.05)
        normals = estimate_normals(pts, sensor)
        rng = np.random.default_rng(seed)
        self.subset = np.sort(rng.choice(len(pts), min(n_points, len(pts)), replace=False))
        self.work, self.pts, self.normals, self.track = work, pts, normals, track
        self.frames = frames_to_use(work / "ingest", stride)
        self.cache = {}

    def score(self, time_offset, cam_rot, cameras=None):
        col = Colourer(self.work, self.pts, self.normals, self.track, radius=15.0, down=4,
                       time_offset=time_offset, cam_rot=cam_rot)
        col.cache = self.cache
        n = len(self.pts)
        s1, s2, cnt = np.zeros(n), np.zeros(n), np.zeros(n)
        for f in self.frames:
            if cameras and f["camera"] not in cameras:
                continue
            gi, rgb, _d = col.samples(f, subset=self.subset)
            lum = rgb.astype(np.float64).mean(axis=1)
            np.add.at(s1, gi, lum)
            np.add.at(s2, gi, lum * lum)
            np.add.at(cnt, gi, 1)
        ok = cnt >= 3
        var = s2[ok] / cnt[ok] - (s1[ok] / cnt[ok]) ** 2
        return float(np.sqrt(np.maximum(var, 0)).mean()), int(ok.sum())


def main():
    ap = argparse.ArgumentParser(description="Stage 4a: refine time offset and calibration")
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--points", type=int, default=300_000)
    ap.add_argument("--stride", type=int, default=6)
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    stage = Stage(args.work, "refine")
    if stage.done() and not args.force:
        print(f"refine already done: {stage.marker.read_text()}")
        return
    out = stage.start()
    t0 = time.time()
    sc = Scorer(args.work, args.points, args.stride)
    print(f"setup {time.time() - t0:.0f} s, {len(sc.frames)} frames", flush=True)
    log = {"time": [], "rotation": []}

    # 1. time offset: coarse grid, then fine around the best
    offsets = list(np.round(np.arange(-0.20, 0.201, 0.05), 4))
    res = {}
    for o in offsets:
        res[o] = sc.score(o, None)
        print(f"  offset {o:+.3f} s: spread {res[o][0]:.3f} ({res[o][1]} points)", flush=True)
    best = min(res, key=lambda k: res[k][0])
    for o in (best - 0.025, best + 0.025):
        o = round(float(o), 4)
        if o not in res:
            res[o] = sc.score(o, None)
            print(f"  offset {o:+.3f} s: spread {res[o][0]:.3f}", flush=True)
    best_t = min(res, key=lambda k: res[k][0])
    log["time"] = [[k, *res[k]] for k in sorted(res)]
    at_edge = best_t in (min(res), max(res))

    # 2. per-camera rotation, coordinate descent: keep stepping along an axis while it
    #    improves; repeat passes until a whole pass changes nothing; then halve the step.
    #    Limit +-3 degrees per axis (a larger correction means something else is wrong).
    rot = {"left": [0.0, 0.0, 0.0], "right": [0.0, 0.0, 0.0]}
    limit = np.radians(3.0)
    rot_at_limit = False
    for cam in rot:
        cur = sc.score(best_t, rot, cameras=[cam])[0]
        for step in np.radians([0.3, 0.15, 0.075]):
            changed = True
            while changed:
                changed = False
                for axis in range(3):
                    for sign in (1, -1):
                        moved = False
                        while True:
                            trial = {k: list(v) for k, v in rot.items()}
                            trial[cam][axis] += sign * step
                            if abs(trial[cam][axis]) > limit:
                                rot_at_limit = True
                                break
                            s = sc.score(best_t, trial, cameras=[cam])[0]
                            log["rotation"].append([cam, axis, float(np.degrees(
                                trial[cam][axis])), s])
                            if s < cur - 1e-3:
                                cur, rot, moved, changed = s, trial, True, True
                                print(f"  {cam} axis {axis}: {np.degrees(rot[cam][axis]):+.3f}"
                                      f" deg, spread {cur:.3f}", flush=True)
                            else:
                                break
                        if moved:
                            break
        print(f"  {cam}: rotation {np.round(np.degrees(rot[cam]), 3)} deg, spread {cur:.3f}",
              flush=True)

    # 3. time offset again, finely, with the rotations in place
    fine = {}
    for o in np.round(np.arange(best_t - 0.05, best_t + 0.0501, 0.0125), 4):
        fine[float(o)] = sc.score(float(o), rot)
        print(f"  offset {o:+.4f} s (rotated): spread {fine[float(o)][0]:.3f}", flush=True)
    best_t2 = min(fine, key=lambda k: fine[k][0])
    log["time_after_rotation"] = [[k, *fine[k]] for k in sorted(fine)]
    at_edge = at_edge or best_t2 in (min(fine), max(fine))
    best_t = best_t2

    final = sc.score(best_t, rot)
    result = {"time_offset_s": best_t, "time_offset_at_grid_edge": at_edge,
              "rotation_hit_3deg_limit": rot_at_limit,
              "cam_rotvec": rot, "cam_rot_deg": {k: np.round(np.degrees(v), 3).tolist()
                                                 for k, v in rot.items()},
              "spread_before": res[0.0][0], "spread_after": final[0], "scores": log}
    (out / "refine.json").write_text(json.dumps(result, indent=1))
    print(json.dumps(stage.finish({k: v for k, v in result.items() if k != "scores"}), indent=1))


if __name__ == "__main__":
    main()
