#!/usr/bin/env python3
"""Level a scan by its walls (2026-12-12): a fix from the scan's own evidence.

A scan is levelled when it is built by the scanner's accelerometer, which can be off by half a
degree: over a 300 ft site that is 2.6 ft from one end to the other. Walls are built plumb, so
the scan's own upright surfaces say how it leans, with no GPS and no airborne scan. At Newbuild site
the walls said 0.48 deg toward 320 deg from north and 26 surveyed GPS points, on their own, said
0.47 deg toward 316. At the Woodland barn the walls did NOT agree with each other, and tilting that
scan to fit the ground would have leaned them: there this stage refuses.

The whole scan is turned as one rigid body about its middle (move and rotate only), so the walls
stand plumb. Judged, not trusted:
  - walls facing at least two directions, and enough of them;
  - the lean is worth removing (MIN_TILT_DEG or more) and not absurd (MAX_TILT_DEG or less);
  - each half of the scan leans the way the whole does (at least half as much along it, no more
    across it): a lean that differs from place to place is drift or a leaning building;
  - the walls must stand at least twice as straight afterwards (Woodland's second house scan, 261219: 2.18 deg
    before and 2.38 after, and it was accepted: its walk doubles itself, so it has two sets of walls);
  - where there is a reference ground under the scan, the scan's ground must not fit it worse
    afterwards.

Reads <work>/clean, cloud, asmeasured, georeference. Writes a NEW work folder <out> that links
the rest, with the three clouds and the georeference turned, and <out>/level/DONE.json. Then
`run --keep-old --until export` on <out>.
Usage: python -m points_engine.scan.level --work <source work> --out <new work>
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation

from .colorize import read_ply, write_ply
from .common import Stage
from .plumb import wall_tilt

MIN_TILT_DEG = 0.25
MAX_TILT_DEG = 3.0
MIN_WALL_POINTS = 5000
CLOUDS = ("cloud/cloud_local.ply", "asmeasured/cloud_asmeasured_local.ply", "clean/cloud_clean_local.ply")
LINKS = ("ingest", "masks", "refine", "trajectory", "ties", "3dep", "reference", "cut", "revisits", "pathheight")


def levelling_rotation(lean):
    """The rotation that takes out a lean: `lean` is the slope (x, y) a level floor shows in the
    scan, so the scan's true up is (-lean_x, -lean_y, 1); it is turned onto +z."""
    up = np.array([-lean[0], -lean[1], 1.0])
    up /= np.linalg.norm(up)
    r, _ = Rotation.align_vectors([[0.0, 0.0, 1.0]], [up])
    return r


def halves_agree(P, N, whole_lean):
    """Does each half of the scan (split east-west, then north-south) lean the way the whole does:
    at least half as much in the whole's direction, and no more across it than the whole leans?
    A lean that differs from place to place is drift, or one leaning building, not the scan's
    level. Returns (yes or no, [(along, across) in degrees for each half]).

    Seen 2026-12-12: Newbuild site's halves lean 0.35 to 0.73 deg along a 0.48 deg whole (and 26
    surveyed points agree with the whole); the Woodland barn's lean -0.07 to 0.44 along a 0.29 deg
    whole (and tilting it would have leaned its walls). The rule was set after seeing four scans:
    provisional until more are run."""
    from .plumb import _fit, wall_points

    Pw, Nw = wall_points(np.asarray(P, float), np.asarray(N, float))
    g = np.asarray(whole_lean, float)
    m = float(np.hypot(*g))
    if m <= 0:
        return False, []
    u = g / m
    out, ok = [], True
    for axis in (0, 1):
        med = np.median(Pw[:, axis])
        for half in (Pw[:, axis] < med, Pw[:, axis] >= med):
            if half.sum() < 1000:
                ok = False  # a half with no walls can't vouch for the lean
                continue
            h = _fit(Nw[half])
            along, across = float(h @ u), float(abs(h[0] * u[1] - h[1] * u[0]))
            out.append((round(float(np.degrees(along)), 2), round(float(np.degrees(across)), 2)))
            ok = ok and along >= 0.5 * m and across <= m
    return ok, out


def ground_spread(work: Path, P, place):
    """How widely the scan's ground differs from the reference ground (10th to 90th percentile,
    metres), or None when there is no reference under it."""
    from .common import local_to_utm
    from .reference import ground as reference_ground
    from .shear import CELL_M, scan_ground, spread
    from scipy.spatial import cKDTree

    if not (work / "3dep").exists() or not place.get("utm_epsg"):
        return None
    grid, x0, y0 = scan_ground(P)
    iy, ix = np.nonzero(np.isfinite(grid))
    if len(iy) < 200:
        return None
    C = np.c_[x0 + (ix + 0.5) * CELL_M, y0 + (iy + 0.5) * CELL_M, grid[iy, ix]]
    U = local_to_utm(C, place)
    G, _info = reference_ground(work, U[:, :2].min(0) - 5, U[:, :2].max(0) + 5, place["utm_epsg"])
    if len(G) < 1000:
        return None
    d, j = cKDTree(G[:, :2]).query(U[:, :2], k=8, distance_upper_bound=2.0, workers=-1)
    ok = np.isfinite(d).all(1)
    if ok.sum() < 200:
        return None
    return spread(U[ok, 2] - np.median(G[np.where(ok[:, None], j, 0), 2], axis=1)[ok])


def main():
    ap = argparse.ArgumentParser(description="Level a scan by its walls")
    ap.add_argument("--work", type=Path, required=True, help="source work folder (read only)")
    ap.add_argument("--out", type=Path, required=True, help="new work folder to create")
    ap.add_argument(
        "--trust-walls",
        action="store_true",
        help="level by the walls even if the ground then fits the reference worse (for a "
        "site regraded since the airborne scan, where the reference is the old ground)",
    )
    args = ap.parse_args()
    src, out = args.work, args.out
    out.mkdir(parents=True, exist_ok=True)
    for name in LINKS:
        s = src / name
        if s.exists() and not (out / name).exists():
            os.symlink(s.resolve(), out / name)
    if (src / "config.json").exists() and not (out / "config.json").exists():
        shutil.copy(src / "config.json", out / "config.json")
    stage = Stage(out, "level")
    stage.start()

    rec = read_ply(src / "clean" / "cloud_clean_local.ply")
    P = np.c_[rec["x"], rec["y"], rec["z"]].astype(np.float64)
    N = np.c_[rec["nx"], rec["ny"], rec["nz"]].astype(np.float64)
    w = wall_tilt(P, N)
    tilt, lean = w["tilt_deg"], w["lean"]
    agree, halves = (False, []) if tilt is None else halves_agree(P, N, lean)
    checks = {
        "enough_walls": bool(w["wall_points"] >= MIN_WALL_POINTS),
        "walls_face_two_ways": bool(w["directions"] >= 2),
        "lean_worth_removing": bool(tilt is not None and MIN_TILT_DEG <= tilt <= MAX_TILT_DEG),
        "halves_of_the_scan_agree": bool(agree),
    }
    report = {"walls": w, "halves_lean_along_and_across_deg": halves, "tilt_deg": tilt}
    centre = np.r_[P[:, :2].mean(0), np.percentile(P[:, 2], 5)]
    R = Rotation.identity()
    if all(checks.values()):
        R = levelling_rotation(lean)
        try:
            from .common import placement

            place = placement(src)
        except (OSError, KeyError, ValueError):
            place = {}
        from .reference import survey_misfit

        P2 = R.apply(P - centre) + centre
        left = wall_tilt(P2, R.apply(N))["tilt_deg"]
        report["walls_would_lean_deg"] = left
        checks["walls_stand_straighter"] = bool(left is not None and left <= 0.5 * tilt)
        rms = lambda v: float(np.sqrt(np.mean((v - np.median(v)) ** 2)))
        m0, _c = survey_misfit(src, P, place) if place else (None, 0)
        if m0 is not None:  # surveyed points are the better judge (a claim to reality above the airborne scan)
            m1, _c = survey_misfit(src, P2, place)
            before, after = rms(m0), rms(m1) if m1 is not None else float("inf")
            report["judged_by"] = f"{len(m0)} surveyed points"
        else:
            before = ground_spread(src, P, place)
            after = ground_spread(src, P2, place) if before is not None else None
            report["judged_by"] = "the reference ground" if before is not None else "the walls alone"
        report["ground_misfit_ft_before_after"] = (
            None if before is None else [round(before / 0.3048, 2), round(after / 0.3048, 2)]
        )
        checks["ground_fits_no_worse"] = bool(before is None or after <= before * 1.05 or args.trust_walls)
    accepted = all(checks.values())
    if not accepted:
        R = Rotation.identity()
    report.update(
        accepted=accepted,
        checks=checks,
        walls_after_deg=wall_tilt(R.apply(P - centre) + centre, R.apply(N))["tilt_deg"] if accepted else tilt,
        note=(
            "the whole scan turned as one body so its walls stand plumb; nothing bent"
            if accepted
            else "not levelled; it did not pass: "
            + "; ".join(k.replace("_", " ") for k, v in checks.items() if not v)
        ),
    )
    for rel in CLOUDS:
        s = src / rel
        if not s.exists():
            continue
        (out / rel).parent.mkdir(parents=True, exist_ok=True)
        r = read_ply(s)
        xyz = R.apply(np.c_[r["x"], r["y"], r["z"]].astype(np.float64) - centre) + centre
        nrm = R.apply(np.c_[r["nx"], r["ny"], r["nz"]].astype(np.float64))
        write_ply(out / rel, xyz.astype(np.float32), np.c_[r["red"], r["green"], r["blue"]], nrm.astype(np.float32))
        for extra in s.parent.iterdir():
            if extra.name != s.name and not (out / rel).parent.joinpath(extra.name).exists():
                os.symlink(extra.resolve(), (out / rel).parent / extra.name)
    # the walking path is placed through the georeference: turn that the same way
    (out / "georeference").mkdir(exist_ok=True)
    for f in (src / "georeference").iterdir():
        if f.name == "transform.json":
            geo = json.loads(f.read_text())
            T = np.array(geo["T_utm_map"], float)
            origin = np.array(geo["local_origin_utm"], float)
            M = np.eye(4)
            M[:3, :3] = R.as_matrix()
            M[:3, 3] = (centre + origin) - R.as_matrix() @ (centre + origin)
            geo["T_utm_map"] = (M @ T).tolist()
            geo["levelled_by_walls_deg"] = tilt if accepted else 0.0
            (out / "georeference" / f.name).write_text(json.dumps(geo, indent=1))
        elif not (out / "georeference" / f.name).exists():
            shutil.copy2(f, out / "georeference" / f.name)
    print(json.dumps(stage.finish(report), indent=1))


if __name__ == "__main__":
    main()
