#!/usr/bin/env python3
"""Doubled-area check: where a walk returns to a place, do both passes agree? (Fen, 2026-12-09:
"it would be great if the system could either correct this, or flag it somehow").

Drift inside a walk shows where the walk comes back: the second pass puts the same fence or wall
somewhere else, and the cloud holds both (Longwalk's doubled fence, benches and buildings). For
every return (the path within RETURN_M of where it was more than MIN_GAP_S earlier) this builds
a small cloud from the lidar of each pass (+-WINDOW_S around each moment, de-skewed on our path)
and fits the second onto the first (point-to-plane ICP). What the fit has to move is how far the
two passes disagree there: zero for a perfect path.

Each return is judged before it is reported: the fit must overlap (FIT_MIN share of points
within 10 cm afterwards), or the return is "not measurable" (e.g. open field, too little in
common). The same list of returns, with their measured moves, is what the path correction
(planned) uses as ties.

Writes <work>/revisits/: revisits.gpkg (points at each return, in the export's map CRS, or local
feet without GNSS; attributes: minutes of both passes, gap, offset in feet and metres, its
horizontal and vertical parts, turn in degrees, fit overlap, flag), ties.npz (time pairs and the
relative moves, for the correction), DONE.json (summary), offsets.png (top view: path, returns
coloured by offset).
Usage: python -m points_engine.scan.revisit_check --work <work>
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from scipy.spatial import cKDTree

from .colorize import PoseTrack, build_cloud, load_poses
from .common import Stage

RETURN_M = 4.0
MIN_GAP_S = 60.0
WINDOW_S = 5.0
STEP_S = 10.0       # one candidate per 10 s of the first pass
FIT_MIN = 0.3
FLAG_M = 0.10
FT = 1 / 0.3048


def local_frame(work: Path):
    geo = json.loads((work / "georeference" / "transform.json").read_text())
    return np.array(geo["T_utm_map"]), np.array(geo["local_origin_utm"])


def find_returns(t, P, within=RETURN_M):
    """(i, j) sample indices: the path at j is within `within` metres of where it was at i, more than
    MIN_GAP_S later; one per STEP_S of the first pass and per separate later visit."""
    tree = cKDTree(P[:, :2])
    out = []
    step = max(1, int(np.searchsorted(t, t[0] + STEP_S)))
    for i in range(0, len(t), step):
        js = np.array(tree.query_ball_point(P[i, :2], within), int)
        js = js[t[js] > t[i] + MIN_GAP_S]
        if not len(js):
            continue
        js = np.sort(js)
        # separate later visits: split where consecutive candidates are > 20 s apart
        breaks = np.flatnonzero(np.diff(t[js]) > 20.0)
        for part in np.split(js, breaks + 1):
            j = part[np.argmin(np.linalg.norm(P[part, :2] - P[i, :2], axis=1))]
            out.append((i, int(j)))
    return out


def sub_cloud(lidar, starts, stamps, track, t0, T, origin):
    a = np.searchsorted(stamps, t0 - WINDOW_S)
    b = np.searchsorted(stamps, t0 + WINDOW_S)
    if b <= a:
        return None
    lo, hi = starts[a], starts[b] if b < len(starts) else len(lidar["t"])
    sl = {k: lidar[k][lo:hi] for k in ("xyz", "t", "intensity")}
    pts, _i, _s, _n = build_cloud(sl, track, 1.0, 30.0, 0.05)
    return pts @ T[:3, :3].T + T[:3, 3] - origin


def fit(A, B):
    """Move B onto A (point-to-plane ICP, 6 dof); returns T, overlap share, median after."""
    import open3d as o3d
    pa = o3d.geometry.PointCloud(o3d.utility.Vector3dVector(A))
    pb = o3d.geometry.PointCloud(o3d.utility.Vector3dVector(B))
    pa.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=0.3, max_nn=30))
    reg = o3d.pipelines.registration
    T = np.eye(4)
    for dist in (1.5, 0.5, 0.15):
        r = reg.registration_icp(pb, pa, dist, T, reg.TransformationEstimationPointToPlane(),
                                 reg.ICPConvergenceCriteria(max_iteration=40))
        T = r.transformation
    Bt = B @ T[:3, :3].T + T[:3, 3]
    d, _ = cKDTree(A).query(Bt, distance_upper_bound=0.5, workers=-1)
    common = np.isfinite(d)
    share = float((d < 0.10).mean())
    med = float(np.median(d[common])) if common.any() else None
    return np.asarray(T), share, med


def main():
    ap = argparse.ArgumentParser(description="Doubled-area check at every return of the walk")
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--limit", type=int, default=0, help="test: only the first N returns")
    args = ap.parse_args()
    stage = Stage(args.work, "revisits")
    out = stage.start()
    t_start = time.time()
    T, origin = local_frame(args.work)
    tt, xyz, rot = load_poses(args.work / "trajectory" / "poses.tum")
    track = PoseTrack(tt, xyz, rot)
    P = xyz @ T[:3, :3].T + T[:3, 3] - origin
    lidar = dict(np.load(args.work / "ingest" / "lidar.npz"))
    starts, stamps = np.asarray(lidar["sweep_start"]), np.asarray(lidar["sweep_stamp"])
    pairs = find_returns(tt, P)
    if args.limit:
        pairs = pairs[: args.limit]
    print(f"{len(pairs)} returns to check", flush=True)
    rows, ties = [], []
    for k, (i, j) in enumerate(pairs):
        A = sub_cloud(lidar, starts, stamps, track, tt[i], T, origin)
        B = sub_cloud(lidar, starts, stamps, track, tt[j], T, origin)
        if A is None or B is None or len(A) < 2000 or len(B) < 2000:
            continue
        M, share, med = fit(A, B)
        c = (P[i] + P[j]) / 2
        # the move of the second pass's position (what the fit does to it)
        move = (M[:3, :3] @ P[j] + M[:3, 3]) - P[j]
        turn = float(np.degrees(np.arccos(np.clip((np.trace(M[:3, :3]) - 1) / 2, -1, 1))))
        ok = share >= FIT_MIN
        rows.append({"i": i, "j": j, "x": c[0], "y": c[1], "z": c[2],
                     "min_first": round((tt[i] - tt[0]) / 60, 2),
                     "min_second": round((tt[j] - tt[0]) / 60, 2),
                     "gap_min": round((tt[j] - tt[i]) / 60, 2),
                     "offset_m": round(float(np.linalg.norm(move)), 3) if ok else None,
                     "offset_ft": round(float(np.linalg.norm(move)) * FT, 2) if ok else None,
                     "horizontal_m": round(float(np.linalg.norm(move[:2])), 3) if ok else None,
                     "vertical_m": round(float(move[2]), 3) if ok else None,
                     "turn_deg": round(turn, 2) if ok else None,
                     "fit_overlap": round(share, 3), "fit_median_cm": None if med is None
                     else round(med * 100, 1), "measurable": ok,
                     "flag": bool(ok and np.linalg.norm(move) > FLAG_M)})
        if ok:
            ties.append((tt[i], tt[j], M))
        if (k + 1) % 20 == 0:
            print(f"  {k + 1}/{len(pairs)}", flush=True)
    write_layers(args.work, out, rows)
    np.savez(out / "ties.npz", t_first=np.array([a for a, _b, _m in ties]),
             t_second=np.array([b for _a, b, _m in ties]),
             move=np.array([m for _a, _b, m in ties]).reshape(-1, 4, 4))
    picture(P, rows, out / "offsets.png")
    meas = [r for r in rows if r["measurable"]]
    off = np.array([r["offset_m"] for r in meas]) if meas else np.zeros(0)
    report = {"returns_found": len(pairs), "returns_checked": len(rows),
              "measurable": len(meas), "flagged_over_10cm": int(sum(r["flag"] for r in rows)),
              "offset_m_median": round(float(np.median(off)), 3) if len(off) else None,
              "offset_m_p90": round(float(np.percentile(off, 90)), 3) if len(off) else None,
              "offset_m_max": round(float(off.max()), 3) if len(off) else None,
              "worst": sorted(meas, key=lambda r: -r["offset_m"])[:10],
              "settings": {"return_m": RETURN_M, "min_gap_s": MIN_GAP_S, "window_s": WINDOW_S,
                           "step_s": STEP_S, "fit_min": FIT_MIN, "flag_m": FLAG_M},
              "wall_seconds": round(time.time() - t_start, 1)}
    (out / "rows.json").write_text(json.dumps(rows, indent=1, default=float))
    print(json.dumps(stage.finish(report), indent=1, default=float))


def write_layers(work, out, rows):
    """Points in the export's map CRS (or local feet without GNSS) as a GeoPackage."""
    from .common import placement, local_to_utm
    from . import gis_paths
    if not rows:
        return
    C = np.array([[r["x"], r["y"], r["z"]] for r in rows])
    place = placement(work)
    epsg = None
    if place.get("utm_epsg") and place.get("out_epsg"):
        from pyproj import CRS, Transformer
        U = local_to_utm(C, place)
        x, y = Transformer.from_crs(f"EPSG:{place['utm_epsg']}", CRS.from_epsg(place["out_epsg"]),
                                    always_xy=True).transform(U[:, 0], U[:, 1])
        XY, epsg = np.c_[x, y], place["out_epsg"]
    else:
        XY = C[:, :2] * FT
    feats = [{"type": "Feature",
              "properties": {k: v for k, v in r.items() if k not in ("i", "j", "x", "y", "z")},
              "geometry": {"type": "Point", "coordinates": [round(float(a), 3) for a in xy]}}
             for r, xy in zip(rows, XY)]
    gis_paths.write_layer(feats, out / "revisits.gpkg", epsg, layer="revisits")


def picture(P, rows, path, size=1600):
    lo, hi = P[:, :2].min(0) - 5, P[:, :2].max(0) + 5
    s = size / max(hi - lo)
    W, H = int((hi - lo)[0] * s) + 1, int((hi - lo)[1] * s) + 61
    im = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(im)
    uv = lambda x, y: ((x - lo[0]) * s, H - 60 - (y - lo[1]) * s)
    d.line([uv(x, y) for x, y in P[::10, :2]], fill=(170, 170, 170), width=2)
    for r in rows:
        x, y = uv(r["x"], r["y"])
        if not r["measurable"]:
            d.ellipse([x - 4, y - 4, x + 4, y + 4], outline=(120, 120, 120))
            continue
        o = r["offset_m"]
        col = (40, 160, 60) if o <= 0.05 else (240, 170, 0) if o <= FLAG_M else (220, 30, 30)
        rad = 5 + min(o, 2.0) * 8
        d.ellipse([x - rad, y - rad, x + rad, y + rad], fill=col)
    d.text((10, H - 50), "returns: green <= 5 cm apart, orange 5-10 cm, red > 10 cm (bigger = "
           "further apart), grey ring = not measurable", fill="black", font_size=20)
    im.save(path)


if __name__ == "__main__":
    main()
