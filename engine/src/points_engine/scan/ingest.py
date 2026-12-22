#!/usr/bin/env python3
"""Stage 0, ingest: read the bags once, write plain files every later stage uses.

Writes to <work>/ingest/:
  images/<camera>/<stamp>.jpg   upright 3000x4000 frames (bag frames rotated 90 deg anticlockwise)
  frames.csv                    camera, stamp (header time, UTC s), file
  lidar.npz                     all valid points of all sweeps, concatenated:
                                xyz (float32), intensity, ring, t (absolute UTC s, float64),
                                sweep_start (index of each sweep's first point), sweep_stamp
  imu.csv                       t, gyro xyz (rad/s), accel xyz (m/s^2), lidar frame
  gnss.csv                      every GGA in RTK_*.bin: t (UTC s), lat, lon, h_ell, quality,
                                nsat, hdop  (0-satellite rows kept here, flagged later)
  calibration.json              cleaned calibration (see common.load_calibration)

Read-only on the scan folder. Streams the bags; memory stays small.
Usage: python -m points_engine.scan.ingest --raw <scan folder> --work <work folder> [--jobs N]
"""
from __future__ import annotations

import argparse
import calendar
import csv
import io
import json
import os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image
from rosbags.highlevel import AnyReader
from rosbags.typesys import Stores, get_typestore

from .common import Stage, header_stamp, load_calibration, pointcloud2_array

JPEG_QUALITY = 95


def _rotate_and_save(args):
    data, path = args
    img = Image.open(io.BytesIO(data))
    img.transpose(Image.Transpose.ROTATE_90).save(path, quality=JPEG_QUALITY, subsampling=0)
    return path


def ingest_images(bag: Path, out: Path, jobs: int):
    rows = []
    ts = get_typestore(Stores.ROS1_NOETIC)
    with AnyReader([bag], default_typestore=ts) as r, ProcessPoolExecutor(jobs) as pool:
        conns = [c for c in r.connections if c.msgtype.endswith("CompressedImage")]
        pending = []
        for c, _t, raw in r.messages(connections=conns):
            msg = r.deserialize(raw, c.msgtype)
            cam = c.topic.strip("/").split("/")[0].removeprefix("camera_")
            stamp = header_stamp(msg)
            path = out / "images" / cam / f"{stamp:.6f}.jpg"
            path.parent.mkdir(parents=True, exist_ok=True)
            rows.append((cam, f"{stamp:.6f}", str(path.relative_to(out))))
            if not path.exists():  # resumable
                pending.append(pool.submit(_rotate_and_save, (bytes(msg.data), path)))
            if len(pending) >= 4 * jobs:  # keep memory bounded
                pending.pop(0).result()
        for p in pending:
            p.result()
    with open(out / "frames.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["camera", "stamp", "file"])
        w.writerows(rows)
    return {cam: sum(1 for r in rows if r[0] == cam) for cam in sorted({r[0] for r in rows})}


def ingest_lidar(bag: Path, out: Path):
    ts = get_typestore(Stores.ROS1_NOETIC)
    xyz, inten, ring, tt, starts, stamps = [], [], [], [], [], []
    n = 0
    imu_rows = []
    with AnyReader([bag], default_typestore=ts) as r:
        for c, _t, raw in r.messages():
            msg = r.deserialize(raw, c.msgtype)
            if c.msgtype.endswith("PointCloud2"):
                p = pointcloud2_array(msg)
                ok = np.isfinite(p["x"]) & np.isfinite(p["y"]) & np.isfinite(p["z"])
                p = p[ok]
                stamp = header_stamp(msg)
                starts.append(n)
                stamps.append(stamp)
                xyz.append(np.stack([p["x"], p["y"], p["z"]], 1).astype(np.float32))
                inten.append(p["intensity"].astype(np.float32))
                ring.append(p["ring"].astype(np.uint8))
                tt.append(stamp + p["timestamp"].astype(np.float64))
                n += len(p)
            elif c.msgtype.endswith("Imu"):
                g, a = msg.angular_velocity, msg.linear_acceleration
                imu_rows.append((header_stamp(msg), g.x, g.y, g.z, a.x, a.y, a.z))
    np.savez(out / "lidar.npz", xyz=np.vstack(xyz), intensity=np.concatenate(inten),
             ring=np.concatenate(ring), t=np.concatenate(tt),
             sweep_start=np.array(starts, dtype=np.int64), sweep_stamp=np.array(stamps))
    imu = np.array(imu_rows)
    imu = imu[np.argsort(imu[:, 0])]
    np.savetxt(out / "imu.csv", imu, delimiter=",", fmt="%.9f",
               header="t,gx,gy,gz,ax,ay,az", comments="")
    return {"sweeps": len(starts), "points": int(n), "imu": len(imu)}


def ingest_gnss(rtk_bin: Path, out: Path, date):
    rows = []
    for line in rtk_bin.read_bytes().split(b"\n"):
        i = line.find(b"GGA,")
        if i < 3:
            continue
        f = line[i - 3:].decode("ascii", "replace").split(",")
        try:
            hh, mm, ss = int(f[1][:2]), int(f[1][2:4]), float(f[1][4:])
            lat = (int(f[2][:2]) + float(f[2][2:]) / 60) * (-1 if f[3] == "S" else 1)
            lon = (int(f[4][:3]) + float(f[4][3:]) / 60) * (-1 if f[5] == "W" else 1)
            rows.append((calendar.timegm((*date, hh, mm, 0)) + ss, lat, lon,
                         float(f[9]) + float(f[11]), int(f[6]), int(f[7]), float(f[8])))
        except (ValueError, IndexError):
            continue
    with open(out / "gnss.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["t", "lat", "lon", "h_ell", "quality", "nsat", "hdop"])
        for r in rows:
            w.writerow([f"{r[0]:.2f}", f"{r[1]:.10f}", f"{r[2]:.10f}", f"{r[3]:.4f}", *r[4:]])
    return {"gga": len(rows), "zero_sat": sum(1 for r in rows if r[5] == 0)}


def main():
    ap = argparse.ArgumentParser(description="Stage 0: ingest RayStudio bags")
    ap.add_argument("--raw", type=Path, required=True)
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    args = ap.parse_args()
    stage = Stage(args.work, "ingest")
    if stage.done():
        print(f"ingest already done: {stage.marker.read_text()}")
        return
    out = stage.start()
    calib = load_calibration(args.raw)
    (out / "calibration.json").write_text(json.dumps(calib, indent=1))
    lidar = ingest_lidar(next(args.raw.glob("LIDAR_*.bag")), out)
    print("lidar:", lidar)
    # the scan date, for the GGA time-of-day: from the first lidar sweep (UTC)
    t0 = float(np.load(out / "lidar.npz")["sweep_stamp"][0])
    date = tuple(__import__("time").gmtime(t0)[:3])
    rtk = next(args.raw.glob("RTK_*.bin"), None)
    if rtk is None:  # a scan recorded without GNSS (2026-12-09: most Coastal and Woodland scans)
        (out / "gnss.csv").write_text("t,lat,lon,h_ell,quality,nsat,hdop\n")
        gnss = None
    else:
        gnss = ingest_gnss(rtk, out, date)
    print("gnss:", gnss)
    images = ingest_images(next(args.raw.glob("IMAGE_*.bag")), out, args.jobs)
    print("images:", images)
    print(stage.finish({"lidar": lidar, "gnss": gnss, "images": images, "scan_date": date}))


if __name__ == "__main__":
    main()
