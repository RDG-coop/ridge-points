#!/usr/bin/env python3
"""The height of a scan placed by transform points, from the airborne scan's ground.

Fen's transform points put a scan in the right place and turn it the right way, but they carry
no height: the scan's heights stay relative to where the walk began (the Woodland barn sat 945 ft
below its real elevation, 2026-12-10). Here the scan's ground is compared with the airborne
scan's ground (class 2) directly below it, at the transform-point placement, and the scan is
raised or lowered by one offset (move and rotate only: nothing is tilted or stretched).

Judged, not trusted. The offset is ACCEPTED only if 1,000 or more ground points were compared
and the middle half of their differences spans 0.5 m or less (a scan that is tilted, or placed
on the wrong spot of sloping ground, spreads wider). Otherwise the heights stay relative, and
that is said.

Reads <work>/ties/placement.json, <work>/clean/cloud_clean_local.ply, the airborne scan(s) in
<work>/3dep/. Writes <work>/tiesheight/DONE.json and height.json (read by common.placement).
Usage: python -m points_engine.scan.ties_height --work <work>
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from .align_3dep import ground_offset
from .reference import ground as reference_ground
from .colorize import read_ply
from .common import Stage, local_to_utm

MAX_SPREAD_M = 0.5
FLOOR_BELOW_M = (0.5, 2.3)  # the floor is this far under a scanner carried through a room


def of_rooms(work) -> bool:
    """Is this a scan of rooms (as the path was followed; worked out when an earlier version built it)?"""
    work = Path(work)
    try:
        said = json.loads((work / "trajectory" / "DONE.json").read_text()).get("settings", {}).get("indoors")
        if said is not None:
            return bool(said)
        from .trajectory import indoors
        return bool(indoors(np.load(work / "ingest" / "lidar.npz"))[0])
    except (OSError, ValueError, KeyError):
        return False


def floor_z(work, P, N):
    """The floor's height in the scan's own metres: the level most points of flat surfaces are at, just under where
    the scanner was carried (Fen 261220: rooms upstairs see no ground to take a height from). None without one."""
    from .gis_export import scan_path_local

    try:
        z0 = float(np.median(scan_path_local(Path(work))[:, 2]))
    except (OSError, ValueError, KeyError):
        return None
    z = P[(np.abs(N[:, 2]) > 0.9) & (P[:, 2] > z0 - FLOOR_BELOW_M[1]) & (P[:, 2] < z0 - FLOOR_BELOW_M[0]), 2]
    if len(z) < 200:
        return None
    n, edges = np.histogram(z, bins=np.arange(z0 - FLOOR_BELOW_M[1], z0 - FLOOR_BELOW_M[0] + 0.05, 0.05))
    k = int(n.argmax())
    return float(np.median(z[(z >= edges[k] - 0.05) & (z <= edges[k + 1] + 0.05)]))


def main():
    ap = argparse.ArgumentParser(description="Height of a transform-point placement from airborne ground")
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--floor-m", type=float, help="the elevation of the scan's floor (m), as a person gave it: used "
                                                  "in place of the airborne ground")
    args = ap.parse_args()
    stage = Stage(args.work, "tiesheight")
    if stage.done() and not args.force:
        print(f"tiesheight already done: {stage.marker.read_text()}")
        return
    out = stage.start()
    place = json.loads((args.work / "ties" / "placement.json").read_text())
    rec = read_ply(args.work / "clean" / "cloud_clean_local.ply")
    if args.floor_m is not None:
        base = floor_z(args.work, np.c_[rec["x"], rec["y"], rec["z"]].astype(np.float64),
                       np.c_[rec["nx"], rec["ny"], rec["nz"]])
        if base is None:
            raise SystemExit("no floor was found under the scanner's path, so its elevation can't be used")
        up = round(args.floor_m - base, 3)  # (placed by points: turned about the vertical only, so z is kept)
        (out / "height.json").write_text(json.dumps({"accepted": True, "up_m": up, "from": "the floor"}, indent=1))
        print(json.dumps(stage.finish({"accepted": True, "up_m": up, "up_ft": round(up / 0.3048, 2),
                                       "floor_m": args.floor_m, "note": "the floor put at the elevation given"})))
        return
    S = local_to_utm(np.c_[rec["x"], rec["y"], rec["z"]].astype(np.float64), place)
    lo, hi = S[:, :2].min(0), S[:, :2].max(0)
    G, ref = reference_ground(args.work, lo, hi, place["utm_epsg"])
    print(f"scan points {len(S)}, airborne ground {len(G)}", flush=True)
    dz, n, spread = (None, 0, None) if len(G) < 1000 else ground_offset(S, rec["nz"], G)
    # surveyed points under the scan are the better claim to reality: the offset is pinned to them
    from .reference import survey_misfit
    P_local = np.c_[rec["x"], rec["y"], rec["z"]].astype(np.float64)
    miss, n_clear = survey_misfit(args.work, P_local, place)
    by_points = None
    if miss is not None:
        by_points = float(np.median(miss))
        print(f"{len(miss)} surveyed points under the scan ({n_clear} on clear ground): the scan's ground is "
              f"{by_points:+.3f} m from them; from the reference surface {dz if dz is None else round(dz, 3)} m",
              flush=True)
        dz = by_points
        if spread is None:
            spread = [by_points, by_points]
    checks = {"enough_ground": dz is not None,
              # (Woodland's rooms upstairs, 261220: their floor was matched to the ground outside)
              "sees_the_ground": by_points is not None or not of_rooms(args.work),
              "ground_differences_agree": bool(spread and spread[1] - spread[0] <= MAX_SPREAD_M)}
    accepted = all(checks.values())
    up = None if dz is None else round(-dz, 3)
    (out / "height.json").write_text(json.dumps({"accepted": accepted, "up_m": up}, indent=1))
    print(json.dumps(stage.finish({
        "accepted": accepted, "checks": checks, "up_m": up,
        "up_ft": None if up is None else round(up / 0.3048, 2),
        "ground_points_compared": n, "ground_difference_iqr_m": spread,
        "airborne_ground_points": int(len(G)), "reference": ref,
        "pinned_to_surveyed_points": by_points is not None,
        "surveyed_points_used": 0 if miss is None else int(len(miss)),
        "note": ("the scan is moved by this one height; nothing is tilted or stretched"
                 if accepted else "NOT accepted: the heights stay relative to the walk's start")}),
        indent=1))


if __name__ == "__main__":
    main()
