#!/usr/bin/env python3
"""Stage 3b, GNSS post-processing (PPK) with a built-in test against the lidar path.

1. The scanner's raw satellite stream (RTK_*.bin: RTCM 3 MSM) is converted to RINEX with
   RTKLIB's convbin. Base data: every base source found is tried -
     - the correction stream the scanner recorded during the scan (diff_data.rtcm), and
     - any RINEX observation files placed in <work>/gnss-base/ (e.g. NOAA CORS, a state
       network's archive; downloading them automatically is a separate step).
2. Each base is processed with RTKLIB's rnx2rtkp: kinematic, forward + backward combined.
3. Every solution is scored against the lidar trajectory: one rigid fit (position + heading)
   to the solution's fixes, then the horizontal residuals. A PPK result is accepted only if
   it beats the plain DGPS placement already in georeference/ (lower median residual): a
   'fixed' label with few satellites can be confidently wrong (Courtyard, 2026-12-02: 43
   'fixed' epochs were 3 m off at the median, worse than DGPS).

Writes <work>/ppk/: RINEX files, one .pos per base, report.json (per source: epochs, fixed,
float, residuals, accepted or not), and best.pos (only if a source was accepted).
Needs RTKLIB (Ubuntu: apt install rtklib; macOS: build from source or Homebrew).
Usage: python -m points_engine.scan.ppk --work <work> --raw <scan folder> [--lever-arm X Y Z]
"""
from __future__ import annotations

import argparse
import calendar
import json
import shutil
import subprocess
import time
from pathlib import Path

import numpy as np
from pyproj import Transformer

from .common import Stage
from .georeference import fit_yaw_t, levelling_rotation, load_tum


def run(cmd, cwd):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)


def read_pos(path: Path):
    rows = [l.split() for l in path.read_text().splitlines() if l and not l.startswith("%")]
    if not rows:
        return None
    a = np.array([[float(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]),
                   int(r[5]), int(r[6])] for r in rows])
    t = 315964800 + a[:, 0] * 604800 + a[:, 1] - 18  # GPS week/seconds -> Unix UTC
    return {"t": t, "lat": a[:, 2], "lon": a[:, 3], "h": a[:, 4], "q": a[:, 5].astype(int),
            "ns": a[:, 6].astype(int)}


def score(sol, at, tp, utm_epsg):
    """Fit the lidar antenna track to the solution; residuals per quality class."""
    e, n = Transformer.from_crs("EPSG:4326", f"EPSG:{utm_epsg}", always_xy=True).transform(
        sol["lon"], sol["lat"])
    obs = np.c_[e, n, sol["h"]]
    ins = (sol["t"] >= tp[0]) & (sol["t"] <= tp[-1])
    track = np.c_[[np.interp(sol["t"], tp, at[:, k]) for k in range(3)]].T
    use = ins & (sol["q"] <= 2)  # fixed and float
    if use.sum() < 10:
        return {"epochs": int(ins.sum()), "note": "too few solutions"}, None
    keep = use.copy()
    for _ in range(2):  # one round of outlier rejection, as for DGPS
        R, t = fit_yaw_t(track[keep], obs[keep])
        res = obs - (track @ R.T + t)
        hres = np.hypot(res[:, 0], res[:, 1])
        keep = use & (hres < 3 * np.median(hres[use]))
    out = {"epochs": int(ins.sum()), "fixed": int((ins & (sol["q"] == 1)).sum()),
           "float": int((ins & (sol["q"] == 2)).sum()), "used": int(keep.sum()),
           "residual_horizontal_median_m": round(float(np.median(hres[keep])), 3),
           "residual_horizontal_p90_m": round(float(np.percentile(hres[keep], 90)), 3)}
    for q, name in ((1, "fixed"), (2, "float")):
        m = ins & (sol["q"] == q)
        if m.any():
            out[f"residual_{name}_median_m"] = round(float(np.median(hres[m])), 3)
    return out, (R, t)


def main():
    ap = argparse.ArgumentParser(description="Stage 3b: GNSS post-processing, tested")
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--raw", type=Path, required=True)
    ap.add_argument("--lever-arm", type=float, nargs=3, default=None)
    ap.add_argument("--elevation-mask", type=float, default=15.0)
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    stage = Stage(args.work, "ppk")
    if stage.done() and not args.force:
        print(f"ppk already done: {stage.marker.read_text()}")
        return
    if not shutil.which("convbin") or not shutil.which("rnx2rtkp"):
        raise SystemExit("RTKLIB (convbin, rnx2rtkp) not found: apt install rtklib")
    out = stage.start()
    t0 = time.time()
    lidar_t0 = float(np.load(args.work / "ingest" / "lidar.npz")["sweep_stamp"][0])
    day = time.strftime("%Y/%m/%d %H:%M:%S", time.gmtime(lidar_t0))
    rover_bin = next(args.raw.glob("RTK_*.bin"))
    run(["convbin", "-r", "rtcm3", "-tr", *day.split(), "-v", "3.04", "-od", "-os",
         "-o", "rover.obs", "-n", "rover.nav", str(rover_bin)], out)
    bases = {}
    rec = next(args.raw.glob("diff_data.rtcm"), None)
    if rec:
        run(["convbin", "-r", "rtcm3", "-tr", *day.split(), "-v", "3.04", "-od", "-os",
             "-o", "recorded_base.obs", "-n", "recorded_base.nav", str(rec)], out)
        bases["recorded stream (diff_data.rtcm)"] = out / "recorded_base.obs"
    for f in sorted((args.work / "gnss-base").glob("*")) if (args.work / "gnss-base").exists() else []:
        if f.suffix.lower() in (".obs", ".rnx", ".crx") or f.name[-1:].lower() == "o":
            bases[f"file {f.name}"] = f

    tp, poses = load_tum(args.work / "trajectory" / "poses.tum")
    imu = np.loadtxt(args.work / "ingest" / "imu.csv", delimiter=",", skiprows=1)
    R_level, _ = levelling_rotation(tp, poses, imu)
    lever = np.zeros(3) if args.lever_arm is None else np.array(args.lever_arm)
    ant = (np.einsum("nij,j->ni", poses[:, :3, :3], lever) + poses[:, :3, 3]) @ R_level.T
    geo = json.loads((args.work / "georeference" / "report.json").read_text()) \
        if (args.work / "georeference" / "report.json").exists() else \
        json.loads((args.work / "georeference" / "DONE.json").read_text())
    utm = geo["utm_epsg"]
    dgps_median = geo["residual_used_horizontal_m"]["median"]

    report = {"dgps_baseline_residual_median_m": dgps_median, "sources": {}}
    best = None
    navs = [str(out / "rover.nav")] + ([str(out / "recorded_base.nav")]
                                       if (out / "recorded_base.nav").exists() else [])
    for k, (name, base) in enumerate(bases.items()):
        pos = out / f"solution_{k}.pos"
        run(["rnx2rtkp", "-p", "2", "-f", "2", "-m", str(args.elevation_mask), "-c",
             "-o", str(pos), str(out / "rover.obs"), str(base), *navs], out)
        sol = read_pos(pos) if pos.exists() else None
        if sol is None:
            report["sources"][name] = {"note": "no solution"}
            continue
        s, fit = score(sol, ant, tp, utm)
        s["accepted"] = bool(fit is not None and
                             s["residual_horizontal_median_m"] < dgps_median)
        s["pos_file"] = pos.name
        report["sources"][name] = s
        if s["accepted"] and (best is None or s["residual_horizontal_median_m"] <
                              report["sources"][best]["residual_horizontal_median_m"]):
            best = name
    if best:
        shutil.copy(out / report["sources"][best]["pos_file"], out / "best.pos")
    report["accepted_source"] = best or "none: keep the DGPS placement"
    report["seconds"] = round(time.time() - t0, 1)
    print(json.dumps(stage.finish(report), indent=1))


if __name__ == "__main__":
    main()
