#!/usr/bin/env python3
"""The cloud "as measured": stray points removed, nothing moved (docs/ARCHITECTURE.md §5.4).

This is the cloud classification reads. Tracing a tree's trunk needs every point where the
scanner measured it, so nothing here is smoothed, thinned or shifted: a point is either kept
exactly as it is, or dropped as a stray. The smoothed cloud (`clean`) is for the look of
buildings, later.

A stray is a point much more isolated than its own neighbours (its 4th-neighbour distance is
more than --spray-ratio times theirs). The test adapts to density, so a distant, naturally
sparse surface stays and a stray return beside a wall goes. It is the same test `clean` uses.

Reads <work>/cloud/cloud_local.ply; writes <work>/asmeasured/cloud_asmeasured_local.ply (same
fields, the kept points in their original order) and DONE.json (how many were removed).
Usage: python -m points_engine.scan.asmeasured --work <work>
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from .clean import stray_mask
from .colorize import read_ply, write_ply
from .common import Stage


def main():
    ap = argparse.ArgumentParser(description="The cloud as measured: strays removed, nothing moved")
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--spray-ratio", type=float, default=3.0,
                    help="drop a point whose 4th-neighbour distance is this many times its "
                         "neighbours' (isolated spray)")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    stage = Stage(args.work, "asmeasured")
    if stage.done() and not args.force:
        print(f"asmeasured already done: {stage.marker.read_text()}")
        return
    out = stage.start()
    rec = read_ply(args.work / "cloud" / "cloud_local.ply")
    P = np.c_[rec["x"], rec["y"], rec["z"]].astype(np.float64)
    keep = stray_mask(P, args.spray_ratio)
    kept = rec[keep]
    write_ply(out / "cloud_asmeasured_local.ply", np.c_[kept["x"], kept["y"], kept["z"]],
              np.c_[kept["red"], kept["green"], kept["blue"]],
              np.c_[kept["nx"], kept["ny"], kept["nz"]])
    np.save(out / "kept.npy", np.flatnonzero(keep).astype(np.int64))  # which points of cloud/
    print(json.dumps(stage.finish({
        "points_in": int(len(P)), "strays_removed": int((~keep).sum()),
        "points_out": int(keep.sum()), "moved": 0,
        "why_removed": "more isolated than its neighbours (stray returns, spray)",
        "settings": {"spray_ratio": args.spray_ratio}}), indent=1))


if __name__ == "__main__":
    main()
