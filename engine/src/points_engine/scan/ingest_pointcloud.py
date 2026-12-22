#!/usr/bin/env python3
"""Front end for an existing point cloud (tripod lidar, a registered merge, another tool's
export): read it, crop and thin it, and hand it to the shared core (clean -> planes -> mesh).

Reads: .txt/.xyz (columns x y z [intensity], whitespace separated, read in chunks so a
multi-GB file fits in memory), .e57 (every scan, its stored pose applied), .ply, .las/.laz.
Without photos the colour is the scanner intensity as grey.

Normals are oriented with Open3D's consistent-tangent-plane method, which needs no scanner
positions (the Machu Picchu E57 scans are stored in their own frames without the transforms
that place them, so their positions cannot be used).

Writes <work>/cloud/cloud_local.ply (+ DONE.json, as the colour stage would) and
<work>/georeference/transform.json (local origin; CRS unknown unless --epsg is given).
Usage: python -m points_engine.scan.ingest_pointcloud --input <file> --work <work>
           [--crop XMIN XMAX YMIN YMAX] [--voxel 0.05] [--epsg N]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from .colorize import read_ply, write_ply
from .common import Stage


def thin(P, I, voxel):
    key = np.floor(P / voxel).astype(np.int64)
    _, first = np.unique(key, axis=0, return_index=True)
    return P[first], I[first]


def in_crop(P, crop):
    if crop is None:
        return np.ones(len(P), bool)
    x0, x1, y0, y1 = crop
    return (P[:, 0] >= x0) & (P[:, 0] <= x1) & (P[:, 1] >= y0) & (P[:, 1] <= y1)


def read_text(path, crop, voxel, cols, chunk_rows=5_000_000):
    Ps, Is = [], []
    with open(path, "rb") as f:
        while True:
            a = np.fromfile(f, sep=" ", count=chunk_rows * cols)
            if a.size == 0:
                break
            a = a[: a.size // cols * cols].reshape(-1, cols)
            P = a[:, :3]
            I = a[:, 3] if cols > 3 else np.full(len(a), 128.0)
            m = in_crop(P, crop)
            if m.any():
                p, i = thin(P[m], I[m], voxel)
                Ps.append(p)
                Is.append(i)
            if a.shape[0] < chunk_rows:
                break
    P, I = np.vstack(Ps), np.concatenate(Is)
    return thin(P, I, voxel)  # chunks can overlap in a voxel


def quat_matrix(q):
    """Rotation matrix from an E57 quaternion (w, x, y, z)."""
    w, x, y, z = np.asarray(q, float) / np.linalg.norm(q)
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


def read_e57(path, crop, voxel, scans=None, chunk=5_000_000, report=None):
    """Stream every scan (or the listed ones) in batches of `chunk` records: apply the scan's
    stored pose, drop empty grid cells (all-zero or non-finite coordinates, as structured
    scans store them), crop, thin to the voxel grid. Memory stays near one batch plus the
    thinned result, so a 39 GB file with 170-million-point scans is read in a few GB
    (Portara, 2026-12-03; the previous version read each scan whole)."""
    import pye57
    e = pye57.E57(str(path))
    Ps, Is = [], []
    for i in (scans if scans is not None else range(e.scan_count)):
        h = e.get_header(i)
        fields = [f for f in ("cartesianX", "cartesianY", "cartesianZ", "intensity",
                              "cartesianInvalidState") if f in h.point_fields]
        if not {"cartesianX", "cartesianY", "cartesianZ"} <= set(fields):
            raise SystemExit(f"scan {i}: no cartesian coordinates (spherical E57 not supported)")
        data, buffers = e.make_buffers(fields, chunk)
        reader = h.points.reader(buffers)
        R, t = quat_matrix(h.rotation), np.asarray(h.translation, float)
        sp, si, n_rec, n_valid = [], [], 0, 0
        while True:
            n = reader.read()
            if n == 0:
                break
            n_rec += n
            P = np.c_[data["cartesianX"][:n], data["cartesianY"][:n], data["cartesianZ"][:n]]
            ok = np.isfinite(P).all(1) & (np.abs(P).sum(1) > 0)
            if "cartesianInvalidState" in data:
                ok &= data["cartesianInvalidState"][:n] == 0
            I = (data["intensity"][:n].astype(float) if "intensity" in data
                 else np.full(n, 128.0))
            P = P[ok] @ R.T + t
            I = I[ok]
            n_valid += len(P)
            m = in_crop(P, crop)
            if m.any():
                p, ii = thin(P[m], I[m], voxel)
                sp.append(p)
                si.append(ii)
        reader.close()
        if sp:
            p, ii = thin(np.vstack(sp), np.concatenate(si), voxel)
            Ps.append(p)
            Is.append(ii)
        kept = len(Ps[-1]) if sp else 0
        print(f"  scan {i}: {n_rec:,} records, {n_valid:,} valid, {kept:,} after thinning",
              flush=True)
        if report is not None:
            report.append({"scan": i, "records": n_rec, "valid": n_valid, "kept": kept})
    if not Ps:
        raise SystemExit("no points inside the crop")
    return thin(np.vstack(Ps), np.concatenate(Is), voxel)


def main():
    import open3d as o3d
    ap = argparse.ArgumentParser(description="Front end: existing point cloud")
    ap.add_argument("--input", type=Path, required=True)
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--crop", type=float, nargs=4, metavar=("XMIN", "XMAX", "YMIN", "YMAX"))
    ap.add_argument("--voxel", type=float, default=0.05)
    ap.add_argument("--columns", type=int, default=4, help="text files: values per line")
    ap.add_argument("--epsg", type=int, help="the input's coordinate system, if known")
    ap.add_argument("--normal-k", type=int, default=15, help="neighbours for orientation")
    ap.add_argument("--scans", type=int, nargs="*", help="E57: read only these scan numbers")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    stage = Stage(args.work, "cloud")
    if stage.done() and not args.force:
        print(f"cloud already done: {stage.marker.read_text()}")
        return
    out = stage.start()
    suf = args.input.suffix.lower()
    if suf in (".txt", ".xyz", ".pts", ".asc"):
        P, I = read_text(args.input, args.crop, args.voxel, args.columns)
    elif suf == ".e57":
        scan_report = []
        P, I = read_e57(args.input, args.crop, args.voxel, args.scans, report=scan_report)
    elif suf == ".ply":
        r = read_ply(args.input)
        P = np.c_[r["x"], r["y"], r["z"]].astype(float)
        I = r["intensity"].astype(float) if "intensity" in r.dtype.names else np.full(len(P), 128.)
        m = in_crop(P, args.crop)
        P, I = thin(P[m], I[m], args.voxel)
    elif suf in (".las", ".laz"):
        import laspy
        las = laspy.read(args.input)
        P = np.c_[las.x, las.y, las.z]
        I = np.asarray(las.intensity, float)
        m = in_crop(P, args.crop)
        P, I = thin(P[m], I[m], args.voxel)
    else:
        raise SystemExit(f"unsupported input type: {suf}")
    print(f"{len(P)} points after crop and {args.voxel} m thinning", flush=True)

    origin = np.round(P.mean(0), -1)
    L = P - origin
    pc = o3d.geometry.PointCloud(o3d.utility.Vector3dVector(L))
    pc.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=6 * args.voxel, max_nn=30))
    pc.orient_normals_consistent_tangent_plane(args.normal_k)
    N = np.asarray(pc.normals)
    # the method picks one of two global orientations; choose the one where the ground faces up
    if np.median(N[np.abs(N[:, 2]) > 0.8, 2]) < 0:
        N = -N
    lo, hi = np.percentile(I, [1, 99])
    g = np.clip((I - lo) / max(hi - lo, 1e-9) * 255, 0, 255).astype(np.uint8)
    write_ply(out / "cloud_local.ply", L.astype(np.float32), np.c_[g, g, g], N.astype(np.float32))
    geo = args.work / "georeference"
    geo.mkdir(parents=True, exist_ok=True)
    (geo / "transform.json").write_text(json.dumps({
        "local_origin_utm": origin.tolist(), "utm_epsg": args.epsg, "out_epsg": args.epsg,
        "note": "from an existing point cloud; coordinates are the input's, shifted by the "
                "local origin. 'utm' in the key names is historical."}, indent=1))
    print(json.dumps(stage.finish({"input": str(args.input), "points": int(len(P)),
                                   "crop": args.crop, "voxel": args.voxel,
                                   "local_origin": origin.tolist(),
                                   "e57_scans": locals().get("scan_report")}), indent=1))


if __name__ == "__main__":
    main()
