#!/usr/bin/env python3
"""Stage 4, coloured point cloud.

1. Every lidar point is placed with the trajectory pose at its OWN capture time (per-point
   de-skew); points nearer than --min-range (the operator) or beyond --max-range are dropped;
   the cloud is thinned to one point per --voxel cube. Each point gets a surface normal, turned
   to face the lidar that measured it (the side the lidar saw is the side that exists).
2. Each camera frame (every --stride-th) is placed with the pose at its timestamp (+ a measured
   time offset) and the lidar->camera calibration (+ a measured small rotation, see refine.py).
   A colour sample is accepted only if the point is:
     - inside the image and the mask;
     - the nearest surface in its patch of the image (occlusion; "in view" is not "visible");
     - not at a depth edge (a neighbouring patch much further away or empty: roof lines,
       wires and treetops against the sky, where a small error picks up sky colour);
     - seen from its front side and not edge-on (angle to the normal < --max-angle);
     - not sky: a neutral, near-white pixel (points_engine/scan/sky.py; the sky clips to ~237).
3. Each point keeps up to --views samples from the nearest accepted views; its colour is their
   median, which outvotes anything seen in only a few frames (the operator's arm, cars).
   Points with no accepted sample are left out rather than coloured wrongly.
4. Optional colour correction (--colour-correct, off by default): grey-world white balance +
   contrast stretch. Grey-world fails on vegetation-heavy scenes (whites turn pink).

Reads ingest/, masks/, trajectory/poses.tum, georeference/transform.json, refine/refine.json
(if present). Writes <work>/cloud/: cloud_local.ply (metres, E/N/up, relative to the local
origin, for Blender), cloud.las (output CRS, default EPSG:3586), topview.png, report.json.
Usage: python -m points_engine.scan.colorize --work <work> [--stride 2] [--limit-frames N]
"""
from __future__ import annotations

import argparse
import csv
import json
import time
from pathlib import Path

import numpy as np
from PIL import Image
from pyproj import CRS, Transformer
from scipy.spatial import cKDTree
from scipy.spatial.transform import Rotation, Slerp

from .common import Stage
from .sky import is_sky

ZCELL = 16  # occlusion patch, full-resolution pixels


TIMES = "seen_s.npy"  # beside cloud_local.ply: when each of its points was seen (seconds since the walk began)


def point_times(work: Path, stage: str):
    """When each point of a scan's cloud was seen (seconds since its walk began), for the "asmeasured" or "clean"
    cloud, or None when it isn't known (a plain cloud, or a scan built before 0.8.9.6)."""
    try:
        t = np.load(work / "cloud" / TIMES)
        return t[np.load(work / stage / "kept.npy")]
    except (OSError, ValueError, IndexError):
        return None


def load_poses(path):
    d = np.loadtxt(path, comments="#")
    return d[:, 0], d[:, 1:4], Rotation.from_quat(d[:, 4:8])


class PoseTrack:
    def __init__(self, t, xyz, rot):
        self.t, self.xyz, self.slerp = t, xyz, Slerp(t, rot)

    def at(self, tq):
        tq = np.clip(tq, self.t[0], self.t[-1])
        p = np.c_[[np.interp(tq, self.t, self.xyz[:, k]) for k in range(3)]].T
        return self.slerp(tq), p


def build_cloud(lidar, track, min_r, max_r, voxel, chunk=2_000_000, leave_out=(), with_time=False):
    """De-skewed, thinned cloud in the map frame, with each point's sensor position. leave_out:
    stretches of time (t0, t1) whose lidar is not used (cut_drift: a doubled second pass). with_time: each
    point's time too, last."""
    xyz, t, inten = lidar["xyz"], lidar["t"], lidar["intensity"]
    r = np.linalg.norm(xyz, axis=1)
    ok = (r >= min_r) & (r <= max_r)
    for a, b in leave_out:
        ok &= ~((t >= a) & (t <= b))
    keep = np.flatnonzero(ok)
    pts, its, sen = [], [], []
    for a in range(0, len(keep), chunk):
        k = keep[a:a + chunk]
        R, p = track.at(t[k])
        pts.append(R.apply(xyz[k].astype(np.float64)) + p)
        its.append(inten[k])
        sen.append(p)
    pts, its, sen = np.vstack(pts), np.concatenate(its), np.vstack(sen)
    key = np.floor(pts / voxel).astype(np.int64)
    _, first = np.unique(key, axis=0, return_index=True)
    out = (pts[first], its[first], sen[first], int(len(keep)))
    return (*out, t[keep][first]) if with_time else out


def estimate_normals(pts, sensor, radius=0.2, max_nn=24):
    import open3d as o3d
    pc = o3d.geometry.PointCloud(o3d.utility.Vector3dVector(pts))
    pc.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=radius, max_nn=max_nn))
    n = np.asarray(pc.normals)
    flip = np.einsum("ij,ij->i", n, sensor - pts) < 0
    n[flip] *= -1
    return n


def project_kb(pc, K, k):
    x, y, z = pc.T
    rxy = np.hypot(x, y)
    th = np.arctan2(rxy, z)
    t2 = th * th
    thd = th * (1 + k[0] * t2 + k[1] * t2 ** 2 + k[2] * t2 ** 3 + k[3] * t2 ** 4)
    s = np.where(rxy > 1e-9, thd / np.maximum(rxy, 1e-9), 0.0)
    return K[0, 0] * x * s + K[0, 2], K[1, 1] * y * s + K[1, 2], th


class Colourer:
    """Which points a frame can colour, and with what. Shared by colorize and refine."""

    def __init__(self, work, pts, normals, track, radius=20.0, max_angle=75.0, down=2,
                 time_offset=0.0, cam_rot=None):
        ing = work / "ingest"
        self.ing, self.pts, self.normals, self.track = ing, pts, normals, track
        self.tree = cKDTree(pts)
        self.radius, self.cos_max = radius, np.cos(np.radians(max_angle))
        self.down, self.time_offset = down, time_offset
        calib = json.loads((ing / "calibration.json").read_text())["cameras"]
        self.cams, self.masks = {}, {}
        for c, cal in calib.items():
            T_cl = np.array(cal["T_cam_lidar"])
            if cam_rot and c in cam_rot:  # small measured correction, camera frame rotvec
                dR = np.eye(4)
                dR[:3, :3] = Rotation.from_rotvec(cam_rot[c]).as_matrix()
                T_cl = dR @ T_cl
            self.cams[c] = (np.array(cal["K"]), np.array(cal["dist"]), np.linalg.inv(T_cl),
                            cal["width"], cal["height"])
            m = Image.open(work / "masks" / f"{c}.png")
            self.masks[c] = np.asarray(m.reduce(down)) > 0

    cache = None  # set to {} to keep decoded frames in memory (refine evaluates many times)

    def image(self, f, W, H):
        if self.cache is not None and f["file"] in self.cache:
            return self.cache[f["file"]]
        arr = self._load(f, W, H)
        if self.cache is not None:
            self.cache[f["file"]] = arr
        return arr

    def _load(self, f, W, H):
        img = Image.open(self.ing / f["file"])
        size = (W // self.down, H // self.down)
        img.draft("RGB", size)
        img = img.convert("RGB")
        if img.size != size:
            img = img.resize(size)
        return np.asarray(img)

    def samples(self, f, subset=None):
        """Accepted samples for frame f: (point indices, rgb uint8 [n,3], distance)."""
        c = f["camera"]
        K, kd, T_lc, W, H = self.cams[c]
        R_ml, p_ml = self.track.at(np.array([float(f["stamp"]) + self.time_offset]))
        T_ml = np.eye(4)
        T_ml[:3, :3], T_ml[:3, 3] = R_ml.as_matrix()[0], p_ml[0]
        T_mc = T_ml @ T_lc
        cam = T_mc[:3, 3]
        if subset is None:
            idx = np.asarray(self.tree.query_ball_point(cam, self.radius), dtype=np.int64)
        else:
            idx = subset[np.linalg.norm(self.pts[subset] - cam, axis=1) < self.radius]
        if idx.size == 0:
            return idx, np.zeros((0, 3), np.uint8), np.zeros(0, np.float32)
        T_cm = np.linalg.inv(T_mc)
        pc = self.pts[idx] @ T_cm[:3, :3].T + T_cm[:3, 3]
        u, v, th = project_kb(pc, K, kd)
        ok = (th < np.radians(95)) & (u >= 0) & (u < W) & (v >= 0) & (v < H)
        # front-facing, not edge-on
        to_cam = cam - self.pts[idx]
        d_all = np.linalg.norm(to_cam, axis=1)
        cosang = np.einsum("ij,ij->i", self.normals[idx], to_cam) / np.maximum(d_all, 1e-9)
        ok &= cosang > self.cos_max
        sel = np.flatnonzero(ok)
        ui, vi = (u[sel] / self.down).astype(int), (v[sel] / self.down).astype(int)
        m = self.masks[c][vi, ui]
        sel, ui, vi = sel[m], ui[m], vi[m]
        d = d_all[sel]
        # occlusion + depth edges on a patch grid
        gw, gh = W // ZCELL + 1, H // ZCELL + 1
        gx, gy = (u[sel] // ZCELL).astype(int), (v[sel] // ZCELL).astype(int)
        zb = np.full((gh + 2, gw + 2), np.inf)
        np.minimum.at(zb, (gy + 1, gx + 1), d)
        nb = np.max(np.stack([zb[1 + dy:gh + 1 + dy, 1 + dx:gw + 1 + dx]
                              for dy in (-1, 0, 1) for dx in (-1, 0, 1)]), axis=0)
        front = zb[gy + 1, gx + 1]
        vis = d <= front * 1.05 + 0.05
        edge = nb[gy, gx] > d * 1.5 + 0.5  # a neighbouring patch far behind, or empty (sky)
        keep = vis & ~edge
        sel, ui, vi, d = sel[keep], ui[keep], vi[keep], d[keep]
        if sel.size == 0:
            return sel, np.zeros((0, 3), np.uint8), np.zeros(0, np.float32)
        rgb = self.image(f, W, H)[vi, ui]
        notblown = ~is_sky(rgb)  # sky clips to a neutral white near 237, not 255
        return idx[sel[notblown]], rgb[notblown], d[notblown].astype(np.float32)


def frames_to_use(ing, stride, limit=0):
    frames = list(csv.DictReader(open(ing / "frames.csv")))
    use = []
    for c in sorted({f["camera"] for f in frames}):
        use += [f for f in frames if f["camera"] == c][::stride]
    use.sort(key=lambda f: float(f["stamp"]))
    return use[:limit] if limit else use


def colour_correct(rgb):
    """Grey-world white balance + 0.5-99.5 percentile contrast stretch. Returns rgb, info."""
    f = rgb.astype(np.float64)
    ok = f.max(axis=1) < 250
    means = f[ok].mean(axis=0)
    gains = means.mean() / means
    f = f * gains
    lum = f.mean(axis=1)
    lo, hi = np.percentile(lum, [0.5, 99.5])
    f = (f - lo) / max(hi - lo, 1) * 255
    return np.clip(f, 0, 255).astype(np.uint8), {"gains_rgb": np.round(gains, 3).tolist(),
                                                 "stretch_lo_hi": [round(lo, 1), round(hi, 1)]}


def main():
    ap = argparse.ArgumentParser(description="Stage 4: coloured point cloud")
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--min-range", type=float, default=1.0)
    ap.add_argument("--max-range", type=float, default=40.0)
    ap.add_argument("--voxel", type=float, default=0.02, help="thinning cube, m")
    ap.add_argument("--stride", type=int, default=2, help="use every n-th frame per camera")
    ap.add_argument("--radius", type=float, default=20.0, help="colour points within this, m")
    ap.add_argument("--views", type=int, default=6, help="colour samples kept per point")
    ap.add_argument("--max-angle", type=float, default=75.0, help="deg from the normal")
    ap.add_argument("--colour-correct", action="store_true",
                    help="grey-world balance + stretch. Off by default: on the Courtyard scan "
                         "(mostly green vegetation) grey-world turned whites pink, 2026-12-02")
    ap.add_argument("--keep-uncoloured", action="store_true",
                    help="keep points no photo coloured (by default they are dropped: 22 %% on "
                         "Courtyard, mostly distant surfaces); they take the colour of the "
                         "nearest coloured point")
    ap.add_argument("--keep-uncoloured-beyond", type=float, default=0.0, metavar="M",
                    help="with --keep-uncoloured: keep only uncoloured points measured more "
                         "than M metres from the scanner (near it, a point no photo saw is often "
                         "spray: Courtyard 2026-12-04)")
    ap.add_argument("--limit-frames", type=int, default=0, help="for timing tests")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    stage = Stage(args.work, "cloud")
    if stage.done() and not args.force:
        print(f"cloud already done: {stage.marker.read_text()}")
        return
    out = stage.start()
    t0 = time.time()
    geo = json.loads((args.work / "georeference" / "transform.json").read_text())
    refine_path = args.work / "refine" / "refine.json"
    refine = json.loads(refine_path.read_text()) if refine_path.exists() else {}
    track = PoseTrack(*load_poses(args.work / "trajectory" / "poses.tum"))
    lidar = np.load(args.work / "ingest" / "lidar.npz")

    from .cut_drift import read_ranges
    cut = read_ranges(args.work)
    if cut:
        print(f"leaving out {len(cut)} stretch(es) of the walk, {sum(b - a for a, b in cut) / 60:.1f} min "
              "(a doubled second pass: cut/ranges.json)", flush=True)
    pts, inten, sensor, n_in, seen_at = build_cloud(lidar, track, args.min_range, args.max_range,
                                                    args.voxel, leave_out=cut, with_time=True)
    normals = estimate_normals(pts, sensor)
    print(f"cloud: {n_in} points in range -> {len(pts)} after {args.voxel} m thinning, "
          f"normals done ({time.time() - t0:.0f} s); refine: {refine or 'none'}", flush=True)
    col = Colourer(args.work, pts, normals, track, args.radius, args.max_angle,
                   time_offset=refine.get("time_offset_s", 0.0), cam_rot=refine.get("cam_rotvec"))
    N, V = len(pts), args.views
    best_d = np.full((N, V), np.inf, dtype=np.float32)
    cols = np.zeros((N, V, 3), dtype=np.uint8)
    use = frames_to_use(args.work / "ingest", args.stride, args.limit_frames)
    use = [f for f in use if not any(a <= float(f["stamp"]) <= b for a, b in cut)]  # nor its photos
    t1 = time.time()
    for n, f in enumerate(use):
        gi, rgb, d = col.samples(f)
        if gi.size == 0:
            continue
        slot = np.argmax(best_d[gi], axis=1)
        better = d < best_d[gi, slot]
        gi, slot = gi[better], slot[better]
        best_d[gi, slot] = d[better]
        cols[gi, slot] = rgb[better]
        if n % 100 == 0:
            el = time.time() - t1
            print(f"  frame {n + 1}/{len(use)}  {el:.0f} s, ~"
                  f"{el / (n + 1) * (len(use) - n - 1):.0f} s left", flush=True)
    t_colour = time.time() - t1

    seen = np.isfinite(best_d)
    nview = seen.sum(1)
    colored = nview > 0
    cf = cols.astype(np.float32)
    cf[~seen] = np.nan
    rgb = np.nan_to_num(np.nanmedian(cf[colored], axis=1)).astype(np.uint8)
    cc = {}
    if args.colour_correct:
        rgb, cc = colour_correct(rgb)
    seen_by_photo = colored.copy()
    if args.keep_uncoloured and (~colored).any():
        add = ~colored
        if args.keep_uncoloured_beyond > 0:
            add &= np.linalg.norm(pts - sensor, axis=1) > args.keep_uncoloured_beyond
        _, nn = cKDTree(pts[colored]).query(pts[add], workers=-1)
        full = np.zeros((N, 3), np.uint8)
        full[colored], full[add] = rgb, rgb[nn]
        colored = colored | add
        rgb = full[colored]  # rgb holds kept points only, like the default path
    P, I = pts[colored], inten[colored]

    T = np.array(geo["T_utm_map"])
    utm = P @ T[:3, :3].T + T[:3, 3]
    origin = np.array(geo["local_origin_utm"])
    write_ply(out / "cloud_local.ply", (utm - origin).astype(np.float32), rgb,
              (normals[colored] @ T[:3, :3].T).astype(np.float32))
    # when each point was seen, in seconds since the walk began (Fen 261222: clouds coloured by time of walk)
    np.save(out / TIMES, (seen_at[colored] - float(lidar["sweep_stamp"][0])).astype(np.float32))
    if geo["utm_epsg"]:  # no GNSS: no map position, so no georeferenced LAS
        write_las(out / "cloud.las", utm, rgb, I, geo["utm_epsg"], geo["out_epsg"])
    topview(utm - origin, rgb, out / "topview.png")
    report = {"points_in_range": n_in, "points_thinned": int(N),
              "points_coloured": int(seen_by_photo.sum()),
              "coloured_fraction": round(float(seen_by_photo.mean()), 3),
              "points_kept": int(colored.sum()),
              "views_per_coloured_point_median": float(np.median(nview[seen_by_photo])),
              "frames_used": len(use), "colour_seconds": round(t_colour, 1),
              "refine": refine, "colour_correction": cc or "off",
              "settings": {k: getattr(args, k) for k in ("min_range", "max_range", "voxel",
                                                         "stride", "radius", "views",
                                                         "max_angle", "keep_uncoloured",
                                                         "keep_uncoloured_beyond")},
              "local_origin_utm": origin.tolist(), "las_crs": geo["out_epsg"]}
    print(json.dumps(stage.finish(report), indent=1))


def write_ply(path, xyz, rgb, normals=None):
    n = len(xyz)
    fields = [("x", "<f4"), ("y", "<f4"), ("z", "<f4")]
    if normals is not None:
        fields += [("nx", "<f4"), ("ny", "<f4"), ("nz", "<f4")]
    fields += [("red", "u1"), ("green", "u1"), ("blue", "u1")]
    rec = np.empty(n, dtype=fields)
    rec["x"], rec["y"], rec["z"] = xyz.T
    if normals is not None:
        rec["nx"], rec["ny"], rec["nz"] = normals.T
    rec["red"], rec["green"], rec["blue"] = rgb.T
    props = "".join(f"property {'float' if t == '<f4' else 'uchar'} {nm}\n" for nm, t in fields)
    head = f"ply\nformat binary_little_endian 1.0\nelement vertex {n}\n{props}end_header\n"
    with open(path, "wb") as f:
        f.write(head.encode())
        f.write(rec.tobytes())


def read_ply(path):
    """Reader for the PLYs this pipeline writes. Returns a numpy structured array."""
    types = {"float": "<f4", "uchar": "u1", "double": "<f8", "int": "<i4"}
    with open(path, "rb") as f:
        n, fields = 0, []
        while (line := f.readline().decode().strip()) != "end_header":
            p = line.split()
            if p[:2] == ["element", "vertex"]:
                n = int(p[2])
            elif p[0] == "property":
                fields.append((p[2], types[p[1]]))
        return np.frombuffer(f.read(n * np.dtype(fields).itemsize), dtype=fields, count=n)


def write_las(path, utm, rgb, inten, utm_epsg, out_epsg):
    import laspy
    crs = CRS.from_epsg(out_epsg)
    tr = Transformer.from_crs(f"EPSG:{utm_epsg}", crs, always_xy=True)
    x, y = tr.transform(utm[:, 0], utm[:, 1])
    unit = crs.axis_info[0].unit_conversion_factor  # metres per CRS unit
    z = utm[:, 2] / unit
    # Point format 7 (LAS 1.4 with colour): its CRS is written as WKT, which is what LAS 1.4
    # readers expect. Format 3 stored it as GeoTIFF keys, which Ridge Points could not read
    # (0.8.0: none of 23 exported files showed a CRS to it).
    hdr = laspy.LasHeader(point_format=7, version="1.4")
    hdr.offsets = [np.floor(x.min()), np.floor(y.min()), np.floor(z.min())]
    hdr.scales = [0.001, 0.001, 0.001]
    hdr.add_crs(crs)
    las = laspy.LasData(hdr)
    las.x, las.y, las.z = x, y, z
    las.red, las.green, las.blue = (rgb.astype(np.uint16) * 257).T
    las.intensity = np.clip(inten, 0, 65535).astype(np.uint16)
    las.write(path)


def topview(xyz, rgb, path, px=0.05):
    lo = xyz[:, :2].min(0)
    ij = ((xyz[:, :2] - lo) / px).astype(int)
    w, h = ij.max(0) + 1
    order = np.argsort(xyz[:, 2])  # highest point wins
    img = np.full((h, w, 3), 255, np.uint8)
    img[h - 1 - ij[order, 1], ij[order, 0]] = rgb[order]
    Image.fromarray(img).save(path)


if __name__ == "__main__":
    main()
