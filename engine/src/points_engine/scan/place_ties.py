#!/usr/bin/env python3
"""Place a scan without GNSS on the map from Fen's transform points (S/D pairs), 2026-12-09.

Fen's practice: a point layer (shapefile or GeoPackage) with a text field `Type` = S1, D1, S2,
D2, ...: S points picked on the scan, D points the same spots in a map coordinate system (the
file's own CRS, e.g. NAD83(2011) / Vermont ftUS for Woodland). Two pairs fix heading and position
(the scan is already level and its scale is the lidar's); more pairs are checked against each
other.

S points can be picked on these kinds of file (`--s-frame`):
  raystudio  RayStudio's own processing of this scan (Fen's October 2026 picks were made on it),
             in feet. Our path and RayStudio's come from the same recording, so RayStudio's frame
             is tied to ours by fitting its path (recalculate_trj.txt) onto ours by timestamp:
             a rigid fit with outlier trimming (RayStudio's BarnField path has runaway parts).
  raystudio-cloud  the same RayStudio frame, linked by matching RayStudio's exported cloud
             (tmp/smooth.las, or --rs-cloud) to ours AROUND EACH S POINT (when its path is
             broken; one rigid fit of the whole cloud fails where the two drift apart).
  local      our own local-feet file of the scan (gis/<scan>_local_ft.laz).
Heights: the D points carry no height (z = 0), so the scan keeps its own relative heights; the
report says so (3DEP ground can supply elevations later, as align3dep does).

Writes <work>/ties/: placement.json (read by common.placement: source "ties"), DONE.json with the
pair residuals, the S-S vs D-D distance check (equal if the pairs are consistent) and the
RayStudio-to-ours path fit.
Usage: python -m points_engine.scan.place_ties --work <work> --raw <scan folder> --points <shp|gpkg>
       [--s-frame raystudio|local] [--out-epsg N]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
from pyproj import CRS, Transformer

from .common import Stage

FT = 1 / 0.3048


MAX_PATH_MISFIT_M = 1.5  # RayStudio's path against ours: more than this and it can't carry a point over


def path_problem(fit: dict) -> str:
    """Why RayStudio's path can't be used to carry the S points over ("" when it can). Fen 261219 (Woodland): the
    barn's path runs off (272 m from ours); it was used all the same, and the scan came out turned 50 degrees."""
    off = fit["residual_m_median"]
    if off <= MAX_PATH_MISFIT_M:
        return ""
    return (f"RayStudio's path of this scan is {off:,.0f} m from ours in the middle, so points picked on its export "
            "can't be carried over. If the S points were picked on Ridge Points' own local-feet file, say so when "
            "giving the transform points; if not, pick them again on that file.")


def read_points_ogrinfo(path: Path):
    """{'S1': (x, y), 'D1': ...} and the layer's CRS, from a shapefile or GeoPackage, using
    GDAL's command-line tools (installed; the Python bindings are not)."""
    import subprocess
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        gj = Path(d) / "p.geojson"
        subprocess.run(["ogr2ogr", "-f", "GeoJSON", str(gj), str(path)], check=True,
                       capture_output=True)
        fc = json.loads(gj.read_text())
        wkt = subprocess.run(["gdalsrsinfo", "-o", "wkt", str(path)], capture_output=True,
                             text=True).stdout.strip()
    pts = {}
    for f in fc["features"]:
        typ = str(f["properties"].get("Type") or f["properties"].get("type") or "").strip()
        if typ and f["geometry"]:
            pts[typ.upper()] = np.array(f["geometry"]["coordinates"][:2], float)
    return pts, CRS.from_wkt(wkt) if wkt else None


def rigid_fit(A, B):
    """Rotation + translation (3D) moving A onto B (Kabsch)."""
    ca, cb = A.mean(0), B.mean(0)
    U, _, Vt = np.linalg.svd((A - ca).T @ (B - cb))
    d = np.sign(np.linalg.det(Vt.T @ U.T))
    R = Vt.T @ np.diag([1, 1, d]) @ U.T
    T = np.eye(4)
    T[:3, :3] = R
    T[:3, 3] = cb - R @ ca
    return T


def rs_to_local(work: Path, raw: Path, skip_s=30.0):
    """4x4 from RayStudio's frame (metres) to this scan's local metres, by fitting RayStudio's
    path onto ours at the same times; trims outliers (3 x median, three rounds)."""
    rs = np.loadtxt(raw / "recalculate_trj.txt", comments="#")
    geo = json.loads((work / "georeference" / "transform.json").read_text())
    T = np.array(geo["T_utm_map"])
    d = np.loadtxt(work / "trajectory" / "poses.tum", comments="#")
    ours = d[:, 1:4] @ T[:3, :3].T + T[:3, 3] - np.array(geo["local_origin_utm"])
    t = rs[:, 0]
    m = (t >= d[0, 0] + skip_s) & (t <= d[-1, 0])
    t = t[m][:: max(1, m.sum() // 20000)]
    A = rs[m][:: max(1, m.sum() // 20000), 1:4]
    B = np.c_[[np.interp(t, d[:, 0], ours[:, k]) for k in range(3)]].T
    keep = np.ones(len(A), bool)
    for _ in range(3):
        F = rigid_fit(A[keep], B[keep])
        r = np.linalg.norm(A @ F[:3, :3].T + F[:3, 3] - B, axis=1)
        keep = r < max(3 * np.median(r[keep]), 0.05)
    return F, {"pairs": int(len(A)), "kept": int(keep.sum()),
               "residual_m_median": round(float(np.median(r[keep])), 3),
               "residual_m_p90": round(float(np.percentile(r[keep], 90)), 3),
               "trimmed_share": round(float(1 - keep.mean()), 3)}


def rs_cloud_to_local(work: Path, raw: Path, cloud: Path | None = None):
    """4x4 from RayStudio's frame (metres) to this scan's local metres, by matching RayStudio's
    exported cloud (tmp/smooth.las) to our cleaned cloud of the same scan: when RayStudio's
    path is unusable (its BarnField path runs off by kilometres) its cloud can still be fine.
    Uses the merge's fitting (walls top view, flat-walls fallback, level fine fit)."""
    import laspy
    import open3d as o3d
    from . import merge_scans as M
    from .colorize import read_ply
    las = laspy.read(cloud or raw / "tmp" / "smooth.las")
    R = np.c_[las.x, las.y, las.z].astype(np.float64)
    pc = o3d.geometry.PointCloud(o3d.utility.Vector3dVector(R)).voxel_down_sample(0.03)
    pc.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=0.15, max_nn=30))
    R, RN = np.asarray(pc.points), np.asarray(pc.normals).astype(np.float32)
    o = read_ply(work / "clean" / "cloud_clean_local.ply")
    P = np.c_[o["x"], o["y"], o["z"]].astype(np.float64)
    PN = np.c_[o["nx"], o["ny"], o["nz"]].astype(np.float32)
    LR, _, _ = M.level_by_walls(R, RN)  # both levelled by walls, then a level fit
    LP, _, _ = M.level_by_walls(P, PN)
    R2, RN2 = M.apply(LR, R), (RN @ LR[:3, :3].T).astype(np.float32)
    P2, PN2 = M.apply(LP, P), (PN @ LP[:3, :3].T).astype(np.float32)
    level = {"rs": {"matrix": np.eye(4)}}
    ok, share, T, info = M.place_one("rs", (R2, None, RN2), P2, PN2,
                                     P2[np.abs(PN2[:, 2]) < 0.3][:, :2], ["ours"], None, level,
                                     "ours", None)
    if not ok:
        raise SystemExit(f"RayStudio's cloud could not be matched to ours: {info}")
    F = np.linalg.inv(LP) @ T @ LR  # RayStudio metres -> our (unlevelled) local metres
    return F, {"method": info.get("method"), "overlap_within_10cm": info.get(
        "overlap_within_10cm"), "median_distance_common_cm": info.get(
        "median_distance_common_cm")}


def rs_points_to_local(work: Path, raw: Path, S_rs, cloud: Path | None = None, radius=15.0):
    """Carry points from RayStudio's frame (metres) into this scan's local metres by matching
    RayStudio's cloud to ours AROUND EACH POINT: one rough placement for the whole scan (the
    merge's step 1), then a level fine fit of the RayStudio points within `radius` of the point
    onto ours. Why (2026-12-09): RayStudio's WoodlandHouse cloud and ours drift apart differently
    over the walk, so one rigid fit matched only 20 % of the points (25 cm median); near each
    tie point the two agree. Returns (points, per-point fit report)."""
    import laspy
    import open3d as o3d
    from . import merge_scans as M
    from .colorize import read_ply
    las = laspy.read(cloud or raw / "tmp" / "smooth.las")
    R = np.c_[las.x, las.y, las.z].astype(np.float64)
    pc = o3d.geometry.PointCloud(o3d.utility.Vector3dVector(R)).voxel_down_sample(0.03)
    pc.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=0.15, max_nn=30))
    R, RN = np.asarray(pc.points), np.asarray(pc.normals).astype(np.float32)
    o = read_ply(work / "clean" / "cloud_clean_local.ply")
    P = np.c_[o["x"], o["y"], o["z"]].astype(np.float64)
    PN = np.c_[o["nx"], o["ny"], o["nz"]].astype(np.float32)
    T0, ratio, yaw = M.coarse(R[np.abs(RN[:, 2]) < 0.3][:, :2], P[np.abs(PN[:, 2]) < 0.3][:, :2])
    T0[2, 3] = M.ground_dz(M.apply(T0, R), RN, P, PN)
    out, rep = [], []
    for s in np.atleast_2d(S_rs):
        near_r = np.hypot(*(R[:, :2] - s[:2]).T) < radius
        guess = M.apply(T0, s[None])[0]
        near_p = np.hypot(*(P[:, :2] - guess[:2]).T) < radius + 10
        T = M.icp(R[near_r], P[near_p], T0)
        share, med, n = M.overlap_stats(M.apply(T, R[near_r]), P[near_p])
        out.append(M.apply(T, s[None])[0])
        rep.append({"coarse_ratio": round(ratio, 2), "local_overlap_within_10cm": round(share, 3),
                    "local_median_cm": None if med is None else round(med, 1),
                    "moved_from_rough_m": round(float(np.linalg.norm(out[-1] - guess)), 2),
                    "ok": bool(share >= 0.4 and med is not None and med <= 10)})
    return np.array(out), rep


def main():
    ap = argparse.ArgumentParser(description="Place a scan on the map from S/D transform points")
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--raw", type=Path, help="scan folder (RayStudio's path, for --s-frame "
                                              "raystudio)")
    ap.add_argument("--points", type=Path, required=True, help="shapefile or GeoPackage")
    ap.add_argument("--s-frame", choices=["raystudio", "raystudio-cloud", "local"],
                    default="raystudio", help="raystudio: link RayStudio's frame to ours by "
                    "its path; raystudio-cloud: by its cloud (tmp/smooth.las); local: S picked "
                    "on our own local-feet file")
    ap.add_argument("--out-epsg", type=int, help="output CRS (default: the points' CRS)")
    ap.add_argument("--tie-radius", type=float, default=15.0,
                    help="m around each S point for the local fit (raystudio-cloud)")
    ap.add_argument("--rs-cloud", type=Path, help="RayStudio's exported cloud (LAS/LAZ/COPC) "
                    "for --s-frame raystudio-cloud; default <raw>/tmp/smooth.las")
    args = ap.parse_args()
    stage = Stage(args.work, "ties")
    out = stage.start()
    # a new attempt replaces the old placement: if it fails, no stale one is left behind for the
    # export to use (BarnField, 2026-12-09: a refused attempt left the broken-path placement)
    for old in ("placement.json", "DONE.json", "rs_to_local.npy"):
        (out / old).unlink(missing_ok=True)
    pts, crs = read_points_ogrinfo(args.points)
    pairs = sorted(k[1:] for k in pts if k.startswith("S") and "D" + k[1:] in pts)
    if len(pairs) < 2:
        raise SystemExit(f"{args.points}: need at least two S/D pairs, found {sorted(pts)}")
    if crs is None:
        raise SystemExit(f"{args.points}: no coordinate system (.prj) found")
    out_epsg = args.out_epsg or crs.to_epsg() or 6590
    S_ft = np.array([pts["S" + k] for k in pairs])
    D_map = np.array([pts["D" + k] for k in pairs])
    report = {"points_file": str(args.points), "pairs": pairs, "s_frame": args.s_frame,
              "points_crs": crs.name}
    # S: file feet -> this scan's local metres
    if args.s_frame.startswith("raystudio"):
        if args.s_frame == "raystudio":
            F, fit = rs_to_local(args.work, args.raw)
            report["raystudio_path_fit"] = fit
            if path_problem(fit):
                raise SystemExit(path_problem(fit))
        else:
            S_loc, fit = rs_points_to_local(args.work, args.raw,
                                            np.c_[S_ft / FT, np.zeros(len(S_ft))], args.rs_cloud,
                                            radius=args.tie_radius)
            report["raystudio_local_fits"] = fit
            if not all(f["ok"] for f in fit):
                raise SystemExit(f"a tie point could not be carried over reliably: {fit}")
            F = None
        if F is not None:
            S3 = np.c_[S_ft / FT, np.zeros(len(S_ft))]
            S_loc = S3 @ F[:3, :3].T + F[:3, 3]
            np.save(out / "rs_to_local.npy", F)
    else:
        S_loc = np.c_[S_ft / FT, np.zeros(len(S_ft))]
    # D: map CRS -> UTM metres (the pipeline's map working frame)
    lon, lat = Transformer.from_crs(crs, "EPSG:4326", always_xy=True).transform(D_map[:, 0],
                                                                               D_map[:, 1])
    utm = (32600 if np.mean(lat) >= 0 else 32700) + int((np.mean(lon) + 180) // 6) + 1
    e, n = Transformer.from_crs(crs, f"EPSG:{utm}", always_xy=True).transform(D_map[:, 0],
                                                                            D_map[:, 1])
    D_utm = np.c_[e, n]
    # heading + shift (2D): local xy -> UTM; origin chosen so local + origin is near UTM
    geo = json.loads((args.work / "georeference" / "transform.json").read_text())
    cs, cd = S_loc[:, :2].mean(0), D_utm.mean(0)
    a, b = S_loc[:, :2] - cs, D_utm - cd
    yaw = np.arctan2((a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]).sum(), (a * b).sum())
    c, s = np.cos(yaw), np.sin(yaw)
    R = np.array([[c, -s], [s, c]])
    origin = np.r_[np.round(cd, -1), 0.0]  # local_origin_utm for this placement
    # local_to_utm: U = C @ (local + origin); choose C so that local xy -> R (xy - cs) + cd
    C = np.eye(4)
    C[:2, :2] = R
    C[:2, 3] = cd - R @ (cs + origin[:2])
    res = np.linalg.norm((S_loc[:, :2] - cs) @ R.T + cd - D_utm, axis=1)
    dS = np.linalg.norm(np.diff(S_loc[:, :2], axis=0), axis=1)
    dD = np.linalg.norm(np.diff(D_utm, axis=0), axis=1)
    placement = {"source": "ties", "correction_utm": C.tolist(),
                 "local_origin_utm": origin.tolist(), "utm_epsg": utm, "out_epsg": out_epsg,
                 "why": f"Fen's transform points ({len(pairs)} pairs) from {args.points.name}",
                 "heights": "relative (the transform points carry no height)"}
    (out / "placement.json").write_text(json.dumps(placement, indent=1))
    report.update({"heading_deg": round(float(np.degrees(yaw)), 2), "utm_epsg": utm,
                   "out_epsg": out_epsg,
                   "pair_residual_m": np.round(res, 3).tolist(),
                   "distance_check_S_vs_D_m": [np.round(dS, 3).tolist(), np.round(dD, 3).tolist()],
                   "note": "with two pairs the residuals only show whether the two distances "
                           "agree; three or more pairs give a real check"})
    print(json.dumps(stage.finish(report), indent=1))


if __name__ == "__main__":
    main()
