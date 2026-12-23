#!/usr/bin/env python3
"""Height drift along the walk, corrected against the airborne ground (2026-12-10).

Why: a handheld scan holds its shape in plan, but its height wanders slowly with distance
walked (the Woodland barn scan: 4 ft high at the start of the walk, 2 ft low at the end, against
the airborne ground). It is not a tilt of the whole scan: tilting the barn scan to fit the
ground would have leaned its walls by 0.75 deg. The drift is in the path, so it is taken out of
the path, and the points are built again from the corrected path.

How:
  1. every second of the walk (a keyframe): where the scanner was, and how high it was above its
     OWN ground, measured from the lidar around it (so kneeling, or holding the scanner high,
     makes no difference);
  2. the airborne scan's ground (class 2) under that spot, at the scan's placement;
  3. the difference, minus its middle value (the one height offset stays the placement's job),
     is the height error at that moment;
  4. the error is smoothed over time: a running median over +-MEDIAN_S (a porch, a floor, a
     ditch the airborne scan missed don't count) and then a soft average over SMOOTH_S, so only
     slow drift is followed, never a local feature (which may be real change since the airborne
     scan: the ground-based scan is the newer survey);
  5. each pose is moved straight up or down by that much. **Nothing is turned**: every pose
     keeps its tilt and heading, so walls stay as plumb as they were.

Judged, not trusted. Half the walk (alternate BLOCK_S blocks) is held out: the correction is
worked out from the other half and must improve the held-out half too. ACCEPTED only if enough
of the walk has airborne ground under it and the held-out spread improves by HELD_OUT_GAIN.

Reads <work>/trajectory, ingest, georeference, the placement, the airborne scan(s) in
<work>/3dep. Writes a NEW work folder <out> that links the source's ingest, masks, refine,
georeference, ties and 3dep, with the corrected trajectory/poses.tum, and <out>/pathheight/
(DONE.json, correction.csv, before_after.png). Then run the rest on <out> with
`run --keep-old --until export`.
Usage: python -m points_engine.scan.path_height --work <source work> --out <new work>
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
from scipy.spatial.transform import Rotation, Slerp

from .reference import ground as reference_ground
from .common import Stage, local_to_utm, placement
from .georeference import load_tum
from .path_correct import WIDE_M, scanner_height
from .revisit_check import find_returns

KEY_S = 1.0
MEDIAN_S = 15.0  # running median half-width, seconds
SMOOTH_S = 15.0  # then a Gaussian of this sigma, seconds
SMOOTHINGS = (15.0, 8.0, 5.0, 3.0)  # tried; the one that does best on held-out seconds is used (Farmhouse, 261216)
CHOOSE_BLOCK_S = 6.0  # held out in blocks this long (alternate blocks fit, the others judged)
BLOCK_S = 30.0  # held-out blocks
MIN_COVERED = 0.4  # share of the walk that must have airborne ground under it
HELD_OUT_GAIN = 0.8  # held-out spread after / before must be at most this
NEEDED_M = 0.45  # a tier, not a habit: only a walk whose height wanders by more than this (1.5 ft,
#                  10th to 90th percentile) is corrected; a good scan is left exactly as it is
RETURN_WINDOW_S = 4  # +- seconds around each return kept at one correction (the return check's clouds are +-5 s)
SMOOTH_W = 30.0  # how strongly the kept-together correction stays smooth (second differences, per keyframe)
LINKS = ("ingest", "masks", "refine", "georeference", "ties", "3dep", "reference", "cut")


def smooth_error(t, e, median_s=MEDIAN_S, smooth_s=SMOOTH_S, key_s=KEY_S):
    """The slow part of e(t): running median, gaps filled across, then a soft average. NaN
    where e is unknown counts as a gap. Returns an array like e (no NaN), or None if all gaps."""
    ok = np.isfinite(e)
    if ok.sum() < 5:
        return None
    half = max(1, int(round(median_s / key_s)))
    med = np.full(len(e), np.nan)
    for i in range(len(e)):
        w = e[max(0, i - half): i + half + 1]
        w = w[np.isfinite(w)]
        if len(w) >= max(3, half // 3):
            med[i] = np.median(w)
    k = np.isfinite(med)
    if k.sum() < 2:
        return None
    filled = np.interp(t, t[k], med[k])  # across gaps; held level beyond the ends
    return ndimage.gaussian_filter1d(filled, max(smooth_s / key_s, 1e-6), mode="nearest")


def keep_returns(dz, pairs, window=RETURN_WINDOW_S):
    """The correction made the same at both moments of each return, so the two passes over one place move up or
    down together and stay as one (Fen 261221, Farmhouse: a correction that followed each pass on its own pulled two
    passes 1 ft apart that the path correction had brought within 0.3 ft). Least squares: close to dz, smooth, and
    equal at the returns (each +-window keyframes). Returns (the new correction, the worst difference at a return
    before and after, in metres)."""
    n = len(dz)
    if not pairs or n < 3:
        return dz, 0.0, 0.0
    rows, rhs, w = [], [], []
    eye = np.eye(n)
    for k in range(n):  # stay near the correction the ground asked for
        rows.append(eye[k]), rhs.append(dz[k]), w.append(1.0)
    for k in range(1, n - 1):  # and smooth
        rows.append(eye[k - 1] - 2 * eye[k] + eye[k + 1]), rhs.append(0.0), w.append(SMOOTH_W)
    gaps = []
    for i, j in pairs:
        for o in range(-window, window + 1):
            a, b = i + o, j + o
            if 0 <= a < n and 0 <= b < n:
                rows.append(eye[b] - eye[a]), rhs.append(0.0), w.append(100.0)
                gaps.append((a, b))
    A, y, W = np.array(rows), np.array(rhs), np.array(w)[:, None]
    new = np.linalg.lstsq(A * W, y * W[:, 0], rcond=None)[0]
    worst = lambda v: float(max(abs(v[b] - v[a]) for a, b in gaps)) if gaps else 0.0  # noqa: E731
    return new, worst(dz), worst(new)


def spread(e):
    """10th to 90th percentile width of the known values."""
    e = e[np.isfinite(e)]
    return float(np.subtract(*np.percentile(e, [90, 10]))) if len(e) >= 5 else float("nan")


def link_work(src: Path, out: Path):
    out.mkdir(parents=True, exist_ok=True)
    for name in LINKS:
        s = src / name
        if s.exists() and not (out / name).exists():
            os.symlink(s.resolve(), out / name)
    if (src / "config.json").exists() and not (out / "config.json").exists():
        shutil.copy(src / "config.json", out / "config.json")


def main():
    ap = argparse.ArgumentParser(description="Height drift along the walk, against airborne ground")
    ap.add_argument("--work", type=Path, required=True, help="source work folder (read only)")
    ap.add_argument("--out", type=Path, required=True, help="new work folder to create")
    args = ap.parse_args()
    src, out = args.work, args.out
    link_work(src, out)
    stage = Stage(out, "pathheight")
    pc = stage.start()

    t_pose, P = load_tum(src / "trajectory" / "poses.tum")
    geo = json.loads((src / "georeference" / "transform.json").read_text())
    T = np.array(geo["T_utm_map"])
    TF = T.copy()
    TF[:3, 3] -= np.array(geo["local_origin_utm"])
    X = np.einsum("ij,njk->nik", TF, P)  # the path in the scan's levelled local frame
    lidar = dict(np.load(src / "ingest" / "lidar.npz"))
    starts, stamps = np.asarray(lidar["sweep_start"]), np.asarray(lidar["sweep_stamp"])

    kt = np.arange(t_pose[0], t_pose[-1], KEY_S)
    pk = np.c_[[np.interp(kt, t_pose, X[:, k, 3]) for k in range(3)]].T
    level = np.tile(np.eye(3), (len(kt), 1, 1))  # the frame is already level: no extra tilt
    h = scanner_height(lidar, starts, stamps, t_pose, level, kt, X[:, :3, :3])

    place = placement(src)
    if not place.get("utm_epsg"):
        raise SystemExit("this scan has no place on the map yet: place it first (GPS, or "
                         "transform points), then correct its height drift")
    own = pk.copy()
    own[:, 2] -= np.nan_to_num(h)  # the scan's own ground under the scanner
    U = local_to_utm(own, place)
    G, ref = reference_ground(src, U[:, :2].min(0) - 5, U[:, :2].max(0) + 5, place["utm_epsg"])
    if len(G) < 1000:
        raise SystemExit("the airborne scan has almost no ground under this walk")
    d, j = cKDTree(G[:, :2]).query(U[:, :2], k=8, distance_upper_bound=2.0, workers=-1)
    under = np.isfinite(d).all(1) & np.isfinite(h)
    zg = np.median(G[np.where(under[:, None], j, 0), 2], axis=1)
    e = np.where(under, U[:, 2] - zg, np.nan)
    e -= np.nanmedian(e)  # the one offset is the placement's, not ours
    covered = float(under.mean())

    # how closely to follow the error: the smoothing that does best on seconds it wasn't fitted to (Farmhouse,
    # 261216: 15 s left 2.3 ft of wander and two passes over one lawn 2 ft apart; 5 s left 1.1 ft)
    def held_out(med, sm, block_s):
        block = ((kt - kt[0]) // block_s).astype(int) % 2
        res = []
        for b in (0, 1):
            fit = smooth_error(kt, np.where(block == b, e, np.nan), median_s=med, smooth_s=sm)
            test = block != b
            if fit is not None:
                res.append((spread(e[test]), spread((e - fit)[test])))
        return (float(np.mean([v[0] for v in res])), float(np.mean([v[1] for v in res]))) if res else (np.nan, np.nan)

    tried = {s_: held_out(s_, s_, CHOOSE_BLOCK_S)[1] for s_ in SMOOTHINGS}
    ok_ = {k: v for k, v in tried.items() if np.isfinite(v)}
    chosen = min(ok_, key=ok_.get) if ok_ else MEDIAN_S
    before_ho, after_ho = held_out(chosen, chosen, CHOOSE_BLOCK_S)

    slow = smooth_error(kt, e, median_s=chosen, smooth_s=chosen)
    checks = {"drift_large_enough_to_matter": bool(spread(e) > NEEDED_M),
              "enough_of_the_walk_over_airborne_ground": covered >= MIN_COVERED,
              "could_be_smoothed": slow is not None,
              "held_out_half_improves": bool(np.isfinite(after_ho) and after_ho <= HELD_OUT_GAIN * before_ho)}
    accepted = all(checks.values())
    dz_k = -slow if slow is not None else np.zeros(len(kt))
    pairs = find_returns(kt, pk, WIDE_M)  # (passes within 12 m see the same ground: they move together)
    dz_k, apart_before, apart_after = keep_returns(dz_k, pairs)
    report = {
        "accepted": accepted, "checks": checks,
        "keyframes": int(len(kt)), "over_airborne_ground": round(covered, 3), "reference": ref,
        "error_spread_ft_before": round(spread(e) / 0.3048, 2),
        "error_spread_ft_after": round(spread(e + dz_k) / 0.3048, 2),
        "held_out_spread_ft_before_after": [round(before_ho / 0.3048, 2), round(after_ho / 0.3048, 2)],
        "returns_kept_together": {"places": len(pairs),
                                  "worst_apart_ft_before_after": [round(apart_before / 0.3048, 2),
                                                                  round(apart_after / 0.3048, 2)]},
        "correction_ft_min_max": [round(float(dz_k.min()) / 0.3048, 2), round(float(dz_k.max()) / 0.3048, 2)],
        "scanner_height_above_its_ground_ft_p5_p50_p95": [
            round(float(v) / 0.3048, 2) for v in np.nanpercentile(h, [5, 50, 95])],
        "settings": {"median_s": chosen, "smooth_s": chosen, "held_out_block_s": CHOOSE_BLOCK_S},
        "held_out_ft_by_smoothing_s": {str(k): round(v / 0.3048, 2) for k, v in tried.items()},
        "note": ("each pose moved straight up or down by the slow part of its height error; "
                 "nothing turned, so walls keep their plumb" if accepted else
                 "not needed: the walk's height holds against the airborne ground; the path is unchanged"
                 if not checks["drift_large_enough_to_matter"] else
                 "NOT accepted: the path is written unchanged"),
    }
    if not accepted:
        dz_k = np.zeros(len(kt))
    np.savetxt(pc / "correction.csv", np.c_[kt, pk, h, e, dz_k], delimiter=",", fmt="%.4f",
               header="t,x,y,z,scanner_height_m,height_error_m,correction_m", comments="")
    # apply: straight up in the levelled frame = this direction in the path's own (map) frame
    up_map = T[:3, :3].T @ np.array([0.0, 0.0, 1.0])
    dz = np.interp(t_pose, kt, dz_k)
    Pn = P.copy()
    Pn[:, :3, 3] += dz[:, None] * up_map[None, :]
    (out / "trajectory").mkdir(exist_ok=True)
    q = Rotation.from_matrix(Pn[:, :3, :3]).as_quat()
    np.savetxt(out / "trajectory" / "poses.tum", np.c_[t_pose, Pn[:, :3, 3], q], fmt="%.6f",
               header="t x y z qx qy qz qw")
    old = json.loads((src / "trajectory" / "DONE.json").read_text())
    (out / "trajectory" / "DONE.json").write_text(json.dumps(
        {**old, "height_corrected_from": str(src), "height_correction_accepted": accepted}, indent=1))
    picture(pc / "before_after.png", kt, e, e + dz_k, dz_k)
    print(json.dumps(stage.finish(report), indent=1))


def picture(path, t, before, after, dz, size=(1400, 520), margin=60):
    """Height error along the walk, before (red) and after (blue), and the correction (grey)."""
    from PIL import Image, ImageDraw
    img = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(img)
    ft = 1 / 0.3048
    vals = np.r_[before[np.isfinite(before)], after[np.isfinite(after)], dz] * ft
    lo, hi = float(vals.min()) - 0.5, float(vals.max()) + 0.5
    x = lambda tt: margin + (tt - t[0]) / max(t[-1] - t[0], 1) * (size[0] - 2 * margin)
    y = lambda v: size[1] - margin - (v * ft - lo) / (hi - lo) * (size[1] - 2 * margin)
    d.line([(margin, y(0)), (size[0] - margin, y(0))], fill=(160, 160, 160))
    for v in range(int(np.ceil(lo)), int(hi) + 1):
        d.text((8, y(v / ft) - 8), f"{v:+d} ft", fill="black", font_size=14)
    for series, colour in ((dz, (150, 150, 150)), (before, (220, 40, 40)), (after, (30, 80, 220))):
        pts = [(x(tt), y(v)) for tt, v in zip(t, series) if np.isfinite(v)]
        if len(pts) > 1:
            d.line(pts, fill=colour, width=2)
    d.text((margin, 8), "the scan's ground under the scanner minus the airborne ground, along the walk "
           f"({(t[-1] - t[0]) / 60:.0f} min). red = before, blue = after, grey = the correction applied",
           fill="black", font_size=16)
    img.save(path)


if __name__ == "__main__":
    main()
