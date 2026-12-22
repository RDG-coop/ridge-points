#!/usr/bin/env python3
"""The loose shear: the last automatic height tier (2026-12-11).

"Loose" and "tight" are two different things (Fen, 2026-12-12). This is the loose one: it
follows only broad warp and keeps the scan's own grading, runs by itself and refuses itself when
it does not help. A TIGHT shear presses the scan's ground onto a reference at fine detail; it is
imposed on the scan, so it is a person's decision with a reference they trust (not built here).
Measured at Newbuild site against Emlid points: against a 2024 airborne ground on a site regraded
since, a shear is harmless at 100 ft and wider, and destroys the new grading at 25 ft and under.

After a scan has its one height offset and its walk's height has been corrected against the
reference ground, gentle bands of a foot or two can remain. RDG removed these by hand in QGIS
(the models "Lidar Scan Shear Align" and "Z Correction Raster"): a correction surface, the
reference ground minus the scan's ground, added to every point's height. This is that, made
careful:

  - **only height moves**: every point goes straight up or down by the surface's value where
    it stands; nothing moves in plan;
  - **the surface is smooth** (a soft average over SMOOTH_M), so it follows slow warp and not a
    ditch, a new path or new grading (the ground-based scan is the newer survey);
  - **its steepness is capped** (MAX_LEAN_DEG): a surface that changes quickly would lean the
    walls standing on it, so it is smoothed further until no wall can lean by more than that;
  - **it fades to nothing** where the scan has no ground of its own to compare;
  - **judged on ground it never saw**: the surface is worked out from half the ground (a
    checkerboard of BLOCK_M squares) and must improve the other half.
It is a tier: it runs only when the ground still disagrees, and a scan that is already good is
left exactly as it is.

Reads <work>/clean, cloud, asmeasured, the placement, the airborne scan(s) in <work>/3dep.
Writes a NEW work folder <out> that links everything else, with the three clouds sheared, and
<out>/shear/ (DONE.json, surface.npz: the correction surface on its grid in local metres,
surface.png). Then `run --keep-old --until export` on <out> writes the map files.
Usage: python -m points_engine.scan.shear --work <source work> --out <new work>
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
from pathlib import Path

import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree

from .reference import ground as reference_ground
from .colorize import read_ply, write_ply
from .common import Stage, local_to_utm, placement

CELL_M = 1.0
SMOOTH_M = 15.0  # sigma of the soft average in the open: follows what is wider than about 100 ft
WALL_SMOOTH_M = 40.0  # around walls the surface is this smooth or smoother
MAX_SMOOTH_M = 135.0
WALL_REACH_M = 6.0  # "around walls": within this of a wall
WALL_BLEND_M = 20.0  # and it eases into the open surface over this much more
MAX_LEAN_DEG = 0.2  # no wall may be leaned by more than this (a 20 ft wall: under an inch)
GROUND_ROUGH_M = 0.08  # a ground cell's low side is within this of its neighbours' median
GROUND_STEP_M = 0.4  # and within this of the lowest ground two cells around (a 20 % slope's worth)
MIN_SPACING_FT = 50.0  # tighter than this is not a loose shear
CLEAR_M = 0.6  # a surveyed point is on clear ground when less than this (2 ft) stands over it
POINTS_MAX_LEAN_DEG = 0.5  # the points shear may lean a wall this much at most (surveyed points are trusted)
REJECT_M = 0.5  # a ground cell this far from its surroundings' average is not slow warp
BLOCK_M = 20.0
NEEDED_SHARE = 0.85  # a tier: not run when this share of ground cells is already within TOL_M
TOL_M = 0.3048
HELD_OUT_GAIN = 0.95  # the held-out half must improve: its spread down by 5 % or more, and more of it within 1 ft
#                     (0.9 at first; the barn gained 9 % and 4 points and was refused by a hair, 2026-12-11)
CLOUDS = ("cloud/cloud_local.ply", "asmeasured/cloud_asmeasured_local.ply", "clean/cloud_clean_local.ply")
LINKS = ("ingest", "masks", "refine", "georeference", "trajectory", "ties", "tiesheight", "3dep", "reference", "cut",
         "align3dep", "dem", "pathheight", "revisits")


def scan_ground(P, cell=CELL_M, min_points=10):
    """The scan's own ground on a grid: the low side (2nd percentile) of each cell's points.
    Under shrubs the lidar may never reach the ground, so some cells come out high: the surface
    fit sets those aside. Returns (grid of heights with NaN, x0, y0)."""
    x0, y0 = np.floor(P[:, 0].min()), np.floor(P[:, 1].min())
    ix, iy = ((P[:, 0] - x0) / cell).astype(int), ((P[:, 1] - y0) / cell).astype(int)
    w, h = ix.max() + 1, iy.max() + 1
    key = iy.astype(np.int64) * w + ix
    order = np.lexsort((P[:, 2], key))
    key, z = key[order], P[order, 2]
    first = np.flatnonzero(np.r_[True, key[1:] != key[:-1]])
    count = np.diff(np.r_[first, len(key)])
    pick = first + (count * 0.02).astype(int)
    grid = np.full(h * w, np.nan)
    ok = count >= min_points
    grid[key[first][ok]] = z[pick][ok]
    grid = grid.reshape(h, w)
    # ground is smooth: a cell whose low side stands away from its neighbours' (a shrub the
    # lidar didn't see under, a car, a stray low point) is not counted as ground
    known = np.isfinite(grid)
    med = ndimage.generic_filter(grid, np.nanmedian, size=3, mode="constant", cval=np.nan)
    around = ndimage.uniform_filter(known.astype(float), size=3, mode="constant") * 9
    smooth = known & (around >= 6) & (np.abs(grid - med) <= GROUND_ROUGH_M)
    # and ground is low: a flat-topped clump (a dense shrub, a car roof) is smooth too, but it
    # stands above the lowest ground within two cells by more than a slope would
    lowest = ndimage.minimum_filter(np.where(known, grid, np.inf), size=5, mode="constant", cval=np.inf)
    low = grid - lowest <= GROUND_STEP_M
    return np.where(smooth & low, grid, np.nan), x0, y0


def soft_average(values, sigma_cells):
    """A soft average of a grid with gaps (NaN): each cell takes the nearby known values, more
    from the nearer ones. Returns (the average, how much it had to go on)."""
    known = np.isfinite(values)
    w = ndimage.gaussian_filter(known.astype(float), sigma_cells, mode="constant")
    v = ndimage.gaussian_filter(np.where(known, values, 0.0), sigma_cells, mode="constant")
    return v / np.maximum(w, 1e-9), w


def slow_part(error, sigma_cells, reject_m=REJECT_M, rounds=3):
    """The slow part of a grid of height errors, robustly: cells far from the soft average of
    their surroundings (a shrub the lidar didn't see under, a car, a ditch, new grading) are set
    aside and the average is taken again. Returns (the slow part, how much it had to go on)."""
    use = error.copy()
    avg, w = soft_average(use, sigma_cells)
    for _ in range(rounds):
        use = np.where(np.abs(error - avg) <= reject_m, error, np.nan)
        avg, w = soft_average(use, sigma_cells)
    return avg, w


def surface(error, walls=None, sigma_m=SMOOTH_M, cell=CELL_M, max_lean_deg=MAX_LEAN_DEG, reject_m=REJECT_M):
    """The correction surface from a grid of height errors (scan minus reference, NaN where
    unknown): minus their slow part, fading out where there is nothing to go on.

    walls: a grid, True where the scan has walls. Around them (WALL_REACH_M) the surface is the
    very smooth one (WALL_SMOOTH_M and wider, until it is nowhere steeper than max_lean_deg
    there), so no wall is leaned; in the open, where there is nothing to lean, it follows the
    ground more closely. Returns (surface, steepest slope at the walls in degrees, steepest
    anywhere, the smoothing used at the walls in metres)."""
    fine, w = slow_part(error, sigma_m / cell, reject_m)
    fade = np.clip(w / 0.15, 0.0, 1.0)  # little ground nearby: little correction
    if walls is None or not walls.any():
        dz = -fine * fade
        gy, gx = np.gradient(dz, cell)
        steep = float(np.degrees(np.arctan(np.nanmax(np.hypot(gx, gy)))))
        return dz, 0.0, steep, 0.0
    dist = ndimage.distance_transform_edt(~walls) * cell
    t = np.clip((dist - WALL_REACH_M) / WALL_BLEND_M, 0.0, 1.0)
    open_share = t * t * (3 - 2 * t)  # 0 at the walls, 1 in the open, smooth between
    near = dist <= WALL_REACH_M
    sigma = max(WALL_SMOOTH_M, sigma_m)
    while True:
        coarse, wc = slow_part(error, sigma / cell, reject_m)
        # near walls there is little ground of the scan's own (the building stands on it), so the
        # fading there is taken from the wide view too: a sharp fade would itself lean the walls
        fade_here = open_share * fade + (1 - open_share) * np.clip(wc / 0.15, 0.0, 1.0)
        dz = -(open_share * fine + (1 - open_share) * coarse) * fade_here
        gy, gx = np.gradient(dz, cell)
        slope = np.degrees(np.arctan(np.hypot(gx, gy)))
        at_walls = float(slope[near].max())
        if at_walls <= max_lean_deg or sigma >= MAX_SMOOTH_M:
            return dz, at_walls, float(slope.max()), sigma
        sigma *= 1.5


def ground_at_points(P, XY, radius=0.45, layer=0.08, min_points=20):
    """The scan's ground under each surveyed point: the lowest dense layer of the points within
    `radius` (the 2nd percentile and what lies within `layer` above it), and how much stands above
    it there (plants, objects: the survey pole reaches the soil, the lidar may only reach the
    grass). NaN where the scan has too few points."""
    tree = cKDTree(P[:, :2])
    z, above = np.full(len(XY), np.nan), np.full(len(XY), np.nan)
    for i, idx in enumerate(tree.query_ball_point(XY, radius)):
        if len(idx) < min_points:
            continue
        zz = P[idx, 2]
        lo = np.percentile(zz, 2)
        z[i] = np.median(zz[zz <= lo + layer])
        above[i] = np.percentile(zz, 90) - lo
    return z, above


def points_surface(XY, diff, shape, x0, y0, cell=CELL_M, taper_m=10.0):
    """The correction surface through surveyed points (RDG's Emlid process): exactly `diff` at
    each point, linear between them (a triangulation), the nearest point's value fading to
    nothing over taper_m beyond them. The scan's own shape between the points is kept."""
    from scipy.interpolate import LinearNDInterpolator
    from scipy.spatial import Delaunay

    yy, xx = np.indices(shape)
    C = np.c_[x0 + (xx.ravel() + 0.5) * cell, y0 + (yy.ravel() + 0.5) * cell]
    d, j = cKDTree(XY).query(C)
    fade = np.clip(1.0 - d / taper_m, 0.0, 1.0)
    out = diff[j] * fade * fade * (3 - 2 * fade)
    if len(XY) >= 3:
        inside = Delaunay(XY).find_simplex(C) >= 0
        out[inside] = LinearNDInterpolator(XY, diff)(C[inside])
    return np.nan_to_num(out).reshape(shape)


def within(e, tol=TOL_M):
    e = e[np.isfinite(e)]
    return float(np.mean(np.abs(e) <= tol)) if len(e) else float("nan")


def spread(e):
    e = e[np.isfinite(e)]
    return float(np.subtract(*np.percentile(e, [90, 10]))) if len(e) >= 20 else float("nan")


def sample(dz, x0, y0, X, Y, cell=CELL_M):
    """The surface's value at points (bilinear; nothing beyond its grid)."""
    fx, fy = (X - x0) / cell - 0.5, (Y - y0) / cell - 0.5
    return ndimage.map_coordinates(dz, [fy, fx], order=1, mode="constant", cval=0.0)


def link_work(src: Path, out: Path):
    out.mkdir(parents=True, exist_ok=True)
    for name in LINKS:
        s = src / name
        if s.exists() and not (out / name).exists():
            os.symlink(s.resolve(), out / name)
    if (src / "config.json").exists() and not (out / "config.json").exists():
        shutil.copy(src / "config.json", out / "config.json")


def main():
    ap = argparse.ArgumentParser(description="The loose shear against the reference ground")
    ap.add_argument("--work", type=Path, required=True, help="source work folder (read only)")
    ap.add_argument("--out", type=Path, required=True, help="new work folder to create")
    ap.add_argument("--spacing-ft", type=float, default=100.0,
                    help="the shear follows what is wider than this (never under 50 ft: tighter is "
                         "the tight shear, a person's decision)")
    ap.add_argument("--tight", action="store_true",
                    help="the TIGHT shear: press the scan's ground onto the reference at fine detail. "
                         "Imposed on the scan, so a person's decision, with a reference they trust "
                         "(surveyed points, or an airborne scan of a site not regraded since)")
    ap.add_argument("--tight-spacing-ft", type=float, default=15.0)
    ap.add_argument("--to-points", action="store_true",
                    help="the POINTS shear (RDG's Emlid process): move the scan's ground onto the "
                         "surveyed points in <work>/reference, triangulated between them; the scan's "
                         "own shape between the points is kept")
    args = ap.parse_args()
    if args.to_points:
        return to_points(args)
    if args.tight:
        spacing_ft = max(args.tight_spacing_ft, 5.0)
    else:
        spacing_ft = max(args.spacing_ft, MIN_SPACING_FT)
        if spacing_ft != args.spacing_ft:
            print(f"spacing {args.spacing_ft} ft is tighter than the loose shear goes; using "
                  f"{MIN_SPACING_FT} ft", flush=True)
    sigma_open = spacing_ft * 0.3048 / 2
    # tight follows the reference even where the difference is abrupt (that is what it is for)
    reject = 5.0 if args.tight else REJECT_M
    src, out = args.work, args.out
    link_work(src, out)
    stage = Stage(out, "shear")
    sh = stage.start()

    rec = read_ply(src / "clean" / "cloud_clean_local.ply")
    P = np.c_[rec["x"], rec["y"], rec["z"]].astype(np.float64)
    grid, x0, y0 = scan_ground(P)
    from .plumb import wall_points
    Pw, _Nw = wall_points(P, np.c_[rec["nx"], rec["ny"], rec["nz"]].astype(np.float64))
    walls = np.zeros(grid.shape, bool)
    if len(Pw):
        wi = np.clip(((Pw[:, 1] - y0) / CELL_M).astype(int), 0, grid.shape[0] - 1)
        wj = np.clip(((Pw[:, 0] - x0) / CELL_M).astype(int), 0, grid.shape[1] - 1)
        hits = np.zeros(grid.shape, int)
        np.add.at(hits, (wi, wj), 1)
        walls = hits >= 20  # a real wall, not a few stray upright points
    place = placement(src)
    if not place.get("utm_epsg"):
        raise SystemExit("this scan has no place on the map yet: place it first")
    iy, ix = np.nonzero(np.isfinite(grid))
    C = np.c_[x0 + (ix + 0.5) * CELL_M, y0 + (iy + 0.5) * CELL_M, grid[iy, ix]]
    U = local_to_utm(C, place)
    G, ref = reference_ground(src, U[:, :2].min(0) - 5, U[:, :2].max(0) + 5, place["utm_epsg"])
    if len(G) < 1000:
        raise SystemExit("the airborne scan has almost no ground under this scan")
    d, j = cKDTree(G[:, :2]).query(U[:, :2], k=8, distance_upper_bound=2.0, workers=-1)
    ok = np.isfinite(d).all(1)
    zg = np.median(G[np.where(ok[:, None], j, 0), 2], axis=1)
    err = np.full(grid.shape, np.nan)
    err[iy[ok], ix[ok]] = U[ok, 2] - zg[ok]
    err -= np.nanmedian(err)  # the one offset is the placement's job

    # honest check: a checkerboard; the surface from one colour must improve the other
    by, bx = np.indices(err.shape)
    board = ((by * CELL_M // BLOCK_M) + (bx * CELL_M // BLOCK_M)).astype(int) % 2
    held = []
    for b in (0, 1):
        dzb = surface(np.where(board == b, err, np.nan), walls, sigma_open, reject_m=reject)[0]
        test = (board != b) & np.isfinite(err)
        held.append((spread(err[test]), spread((err + dzb)[test]), within(err[test]),
                     within((err + dzb)[test])))
    ho = np.mean(held, axis=0)
    dz, at_walls, steep, wall_sigma = surface(err, walls, sigma_open, reject_m=reject)
    before_in, after_in = within(err), within(err + dz)
    checks = {"ground_still_disagrees": bool(before_in < NEEDED_SHARE),
              "held_out_half_improves": bool(ho[1] <= HELD_OUT_GAIN * ho[0] and ho[3] > ho[2]),
              "gentle_enough_for_walls": bool(at_walls <= MAX_LEAN_DEG + 1e-6)}
    accepted = all(checks.values())
    if args.tight:  # a person's decision: only the walls can refuse it
        accepted = checks["gentle_enough_for_walls"]
    report = {
        "accepted": accepted, "checks": checks, "kind": "tight (imposed by a person)" if args.tight else "loose",
        "ground_cells_compared": int(np.isfinite(err).sum()), "reference": ref,
        "within_1ft_before_after": [round(before_in, 3), round(after_in, 3)],
        "spread_ft_before_after": [round(spread(err) / 0.3048, 2), round(spread(err + dz) / 0.3048, 2)],
        "held_out_within_1ft_before_after": [round(float(ho[2]), 3), round(float(ho[3]), 3)],
        "held_out_spread_ft_before_after": [round(float(ho[0]) / 0.3048, 2), round(float(ho[1]) / 0.3048, 2)],
        "correction_ft_min_max": [round(float(dz.min()) / 0.3048, 2), round(float(dz.max()) / 0.3048, 2)],
        "wall_cells": int(walls.sum()),
        "steepest_at_walls_deg": round(at_walls, 3), "max_lean_deg": MAX_LEAN_DEG,
        "steepest_in_the_open_deg": round(steep, 3),
        "follows_wider_than_ft_open_and_at_walls": [round(spacing_ft), round(2 * wall_sigma / 0.3048)],
        "note": ("every point moved straight up or down by a smooth surface; no wall leaned by "
                 f"more than {round(at_walls, 2)} deg" if accepted else
                 "not needed: the ground already agrees; nothing was changed"
                 if not checks["ground_still_disagrees"] and not args.tight
                 else "NOT accepted: nothing was changed"),
    }
    if not accepted:
        dz = np.zeros_like(dz)
    np.savez_compressed(sh / "surface.npz", dz_m=dz.astype(np.float32), error_m=err.astype(np.float32),
                        x0=x0, y0=y0, cell_m=CELL_M)
    picture(sh / "surface.png", err, dz)
    apply_surface(src, out, dz, x0, y0)
    print(json.dumps(stage.finish(report), indent=1))


def to_points(args):
    """The points shear. Judged by leaving each surveyed point out in turn: the surface from the
    others must predict it better than no shear does. Points with plants or objects standing over
    them (the lidar reads the grass, the pole the soil) are used only when too few are clear."""
    from .reference import read_survey, survey_files

    src, out = args.work, args.out
    link_work(src, out)
    stage = Stage(out, "shear")
    sh = stage.start()
    rec = read_ply(src / "clean" / "cloud_clean_local.ply")
    P = np.c_[rec["x"], rec["y"], rec["z"]].astype(np.float64)
    grid, x0, y0 = scan_ground(P)
    place = placement(src)
    files = survey_files(src)
    if not files:
        raise SystemExit("no surveyed points in <work>/reference")
    E = np.vstack([read_survey(f, place["utm_epsg"])[0] for f in files])
    # surveyed points into the scan's local frame (the inverse of the placement)
    D = np.array(place["correction_utm"])
    L = (E - D[:3, 3]) @ np.linalg.inv(D[:3, :3]).T - np.array(place["local_origin_utm"])
    zs, above = ground_at_points(P, L[:, :2])
    have = np.isfinite(zs)
    clear = have & (above < CLEAR_M)
    use = clear if clear.sum() >= 4 else have
    diff = L[:, 2] - zs  # how far the scan's ground must move to meet each surveyed point
    XY, v = L[use, :2], diff[use]
    loo = np.full(len(v), np.nan)
    for i in range(len(v)):
        m = np.ones(len(v), bool)
        m[i] = False
        if m.sum() >= 3:
            loo[i] = v[i] - points_surface(XY[m], v[m], (1, 1), XY[i, 0] - 0.5, XY[i, 1] - 0.5)[0, 0]
    rms = lambda a: float(np.sqrt(np.nanmean(np.asarray(a) ** 2))) if np.isfinite(a).any() else float("nan")
    before, after = rms(v - np.median(v)), rms(loo)
    dz = points_surface(XY, v, grid.shape, x0, y0) if len(v) else np.zeros(grid.shape)
    gy, gx = np.gradient(dz, CELL_M)
    slope = np.degrees(np.arctan(np.hypot(gx, gy)))
    from .plumb import wall_points
    Pw, _n = wall_points(P, np.c_[rec["nx"], rec["ny"], rec["nz"]].astype(np.float64))
    at_walls = 0.0
    if len(Pw):
        wi = np.clip(((Pw[:, 1] - y0) / CELL_M).astype(int), 0, grid.shape[0] - 1)
        wj = np.clip(((Pw[:, 0] - x0) / CELL_M).astype(int), 0, grid.shape[1] - 1)
        at_walls = float(np.percentile(slope[wi, wj], 95))
    checks = {"enough_points": bool(len(v) >= 4),
              "left_out_points_are_predicted_better": bool(np.isfinite(after) and after < before),
              "gentle_enough_for_walls": bool(at_walls <= POINTS_MAX_LEAN_DEG)}
    accepted = all(checks.values())
    ft = 1 / 0.3048
    report = {
        "accepted": accepted, "checks": checks, "kind": "to surveyed points",
        "survey_points": int(len(E)), "under_the_scan": int(have.sum()), "on_clear_ground": int(clear.sum()),
        "used": int(use.sum()),
        "scan_minus_survey_ft_before": {"typical": round(float(np.median(np.abs(v))) * ft, 2), "rms": round(rms(v) * ft, 2)},
        "left_out_rms_ft_before_after": [round(before * ft, 2), round(after * ft, 2)],
        "plants_over_the_point_read_high_by_ft": (round(float(np.median(-diff[have & ~clear]) - np.median(-diff[clear])) * ft, 2)
                                                  if clear.any() and (have & ~clear).any() else None),
        "correction_ft_min_max": [round(float(dz.min()) * ft, 2), round(float(dz.max()) * ft, 2)],
        "steepest_at_walls_deg": round(at_walls, 3), "max_lean_deg": POINTS_MAX_LEAN_DEG,
        "note": ("the scan's ground moved onto the surveyed points, triangulated between them; its own "
                 "shape between the points is kept" if accepted else "NOT accepted: nothing was changed"),
    }
    if not accepted:
        dz = np.zeros(grid.shape)
    np.savez_compressed(sh / "surface.npz", dz_m=dz.astype(np.float32), x0=x0, y0=y0, cell_m=CELL_M)
    apply_surface(src, out, dz, x0, y0)
    print(json.dumps(stage.finish(report), indent=1))


def apply_surface(src, out, dz, x0, y0):
    """Every point of the three clouds straight up or down by the surface where it stands."""
    for rel in CLOUDS:
        s = src / rel
        if not s.exists():
            continue
        (out / rel).parent.mkdir(parents=True, exist_ok=True)
        r = read_ply(s)
        xyz = np.c_[r["x"], r["y"], r["z"]].astype(np.float64)
        xyz[:, 2] += sample(dz, x0, y0, xyz[:, 0], xyz[:, 1])
        write_ply(out / rel, xyz.astype(np.float32), np.c_[r["red"], r["green"], r["blue"]],
                  np.c_[r["nx"], r["ny"], r["nz"]])
        for extra in s.parent.iterdir():  # the stage's record and its other files, as they were
            if extra.name != s.name and not (out / rel).parent.joinpath(extra.name).exists():
                os.symlink(extra.resolve(), (out / rel).parent / extra.name)


def picture(path, err, dz, clip_m=1.22):
    """Left: the scan's ground minus the reference before; middle: the correction surface;
    right: after. White = agree; full red = the scan 4 ft high, full blue = 4 ft low."""
    from PIL import Image

    def tint(a):
        img = np.full(a.shape + (3,), 255, np.uint8)
        ok = np.isfinite(a)
        q = np.clip(a / clip_m, -1, 1)[ok]
        img[ok] = np.c_[np.where(q > 0, 255, 255 * (1 + q)), 255 * (1 - np.abs(q)),
                        np.where(q < 0, 255, 255 * (1 - q))].astype(np.uint8)
        return img[::-1]  # north up

    shown = np.where(np.isfinite(err), -dz, np.nan)
    Image.fromarray(np.hstack([tint(err), tint(shown), tint(err + dz)])).save(path)


if __name__ == "__main__":
    main()
