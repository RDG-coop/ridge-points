#!/usr/bin/env python3
"""Stage 8b, trim splats: remove the sky blobs and floaters a splat trainer leaves.

Brush represents the sky and anything it cannot place with very large, faint splats (on
Courtyard: 28k splats over 1 m, the largest 3.6 km), which read as fog inside the scene.
Removed:
  - splats whose largest axis exceeds --max-size;
  - splats outside the scanned area (the lidar cloud's 0.5-99.5% box plus --margin);
  - splats further than --max-dist from any lidar point. Generous on purpose: the photos
    rightly add ground next to the scanner, which the lidar never saw.
The file keeps every property in the same order (a 3DGS PLY that Blender 5.3 imports). The
trainer's 'Vertical axis' comment is dropped: the positions are in the pipeline's local frame,
Z up (checked against the cloud, 2026-12-02), whatever the comment says.

Writes <work>/splats/<name>_trimmed.ply and trim_report.json.
Usage: python -m points_engine.scan.trim_splats --work <work> [--splat splats/splat_30000.ply]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

from .colorize import read_ply


def write_ply_struct(path, rec, comment):
    props = "".join(f"property float {n}\n" for n in rec.dtype.names)
    head = (f"ply\nformat binary_little_endian 1.0\ncomment {comment}\n"
            f"element vertex {len(rec)}\n{props}end_header\n")
    with open(path, "wb") as f:
        f.write(head.encode())
        f.write(np.ascontiguousarray(rec).tobytes())


def main():
    ap = argparse.ArgumentParser(description="Stage 8b: trim splats")
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--splat", type=Path, help="default: newest splats/*.ply not yet trimmed")
    ap.add_argument("--max-size", type=float, default=1.0, help="largest splat axis kept, m")
    ap.add_argument("--margin", type=float, default=2.0, help="m beyond the scanned area")
    ap.add_argument("--max-dist", type=float, default=2.0, help="m from the nearest lidar point")
    args = ap.parse_args()
    sp = args.splat or max((p for p in (args.work / "splats").glob("*.ply")
                            if not p.stem.endswith("_trimmed")), key=lambda p: p.stat().st_mtime)
    rec = read_ply(sp)
    if any(rec.dtype[n] != np.dtype("<f4") for n in rec.dtype.names):
        raise SystemExit("expected an all-float 3DGS PLY")
    S = np.c_[rec["x"], rec["y"], rec["z"]].astype(float)
    size = np.exp(np.c_[rec["scale_0"], rec["scale_1"], rec["scale_2"]].astype(float)).max(1)
    c = read_ply(args.work / "cloud" / "cloud_local.ply")
    C = np.c_[c["x"], c["y"], c["z"]].astype(float)
    lo = np.percentile(C, 0.5, axis=0) - args.margin
    hi = np.percentile(C, 99.5, axis=0) + args.margin
    small = size <= args.max_size
    inside = np.all((S >= lo) & (S <= hi), axis=1)
    keep = small & inside
    d, _ = cKDTree(C[:: max(1, len(C) // 2_000_000)]).query(S[keep], k=1, workers=-1)
    near = np.zeros(len(S), bool)
    near[np.flatnonzero(keep)] = d <= args.max_dist
    keep &= near
    out = sp.with_name(sp.stem + "_trimmed.ply")
    write_ply_struct(out, rec[keep], f"trimmed by scan pipeline from {sp.name}")
    report = {"source": sp.name, "splats_in": int(len(S)), "kept": int(keep.sum()),
              "removed_too_big": int((~small).sum()),
              "removed_outside_area": int((small & ~inside).sum()),
              "removed_far_from_lidar": int((small & inside & ~near).sum()),
              "kept_size_p99_m": round(float(np.percentile(size[keep], 99)), 3),
              "output": out.name, "output_mb": round(out.stat().st_size / 1e6, 1),
              "settings": vars(args) | {"splat": str(sp)}}
    report["settings"]["work"] = str(args.work)
    (out.parent / "trim_report.json").write_text(json.dumps(report, indent=1, default=str))
    print(json.dumps(report, indent=1, default=str))


if __name__ == "__main__":
    main()
