#!/usr/bin/env python3
"""Leave out the later pass where a walk doubles itself (Fen, 2026-12-10: "when correction fails,
remove the part that disagrees, not the whole scan").

Where a walk comes back to a place and the second pass puts the same wall somewhere else, the
cloud holds both. The doubled-area check (revisit_check) has measured every such return. This
takes the returns that are doubled by more than CUT_M and leaves out the lidar and the photos of
the SECOND pass around each (the first pass is kept: neither can be judged right from the scan
alone, and drift grows with time; said in the report). Stretches closer than JOIN_S are joined.

It removes data, so it is a person's choice (off unless asked for), and it refuses when it would
leave out more than MAX_SHARE of the walk: a walk that drifts everywhere needs path correction or
walking again, not cutting.

Writes a NEW work folder <out> that links the rest, with <out>/cut/ranges.json (the times left
out; colorize reads it) and <out>/cut/DONE.json. Then `run --keep-old` on <out> builds the
points again without those stretches.
Usage: python -m points_engine.scan.cut_drift --work <source work> --out <new work>
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
from pathlib import Path

import numpy as np

from .common import Stage

CUT_M = 0.45  # a return doubled by more than this (1.5 ft) is cut
HALF_S = 10.0  # the second pass is left out this long either side of the return
JOIN_S = 20.0
MAX_SHARE = 0.4
LINKS = ("ingest", "masks", "refine", "georeference", "trajectory", "ties", "3dep", "reference", "revisits")


def ranges_to_cut(rows, t, cut_m=CUT_M, half_s=HALF_S, join_s=JOIN_S):
    """The stretches of time to leave out: [(t0, t1)], from the doubled-area check's rows and the
    path's times. One stretch around the second pass of every measurable return doubled by more
    than cut_m; stretches closer than join_s become one."""
    spans = []
    for r in rows:
        if not r.get("measurable") or (r.get("offset_m") or 0) <= cut_m:
            continue
        tj = float(t[min(int(r["j"]), len(t) - 1)])
        spans.append([max(tj - half_s, float(t[0])), min(tj + half_s, float(t[-1]))])
    spans.sort()
    out = []
    for a, b in spans:
        if out and a - out[-1][1] <= join_s:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def in_ranges(t, ranges):
    """Which of the times fall in a stretch that is left out."""
    m = np.zeros(len(t), bool)
    for a, b in ranges:
        m |= (t >= a) & (t <= b)
    return m


def read_ranges(work: Path):
    """The stretches a work folder leaves out ([] when it has none)."""
    f = Path(work) / "cut" / "ranges.json"
    return [tuple(r) for r in json.loads(f.read_text())["leave_out_s"]] if f.exists() else []


def main():
    ap = argparse.ArgumentParser(description="Leave out the later pass where a walk doubles itself")
    ap.add_argument("--work", type=Path, required=True, help="source work folder (read only)")
    ap.add_argument("--out", type=Path, required=True, help="new work folder to create")
    ap.add_argument("--cut-ft", type=float, default=CUT_M / 0.3048,
                    help="a return doubled by more than this many feet is cut (Fen 261221: chosen in Post Processing)")
    args = ap.parse_args()
    src, out = args.work, args.out
    cut_m = args.cut_ft * 0.3048
    out.mkdir(parents=True, exist_ok=True)
    for name in LINKS:
        s = src / name
        if s.exists() and not (out / name).exists():
            os.symlink(s.resolve(), out / name)
    if (src / "config.json").exists() and not (out / "config.json").exists():
        shutil.copy(src / "config.json", out / "config.json")
    stage = Stage(out, "cut")
    folder = stage.start()
    rows = json.loads((src / "revisits" / "rows.json").read_text())
    t = np.loadtxt(src / "trajectory" / "poses.tum", comments="#")[:, 0]
    ranges = ranges_to_cut(rows, t, cut_m=cut_m)
    walk = float(t[-1] - t[0])
    cut_s = float(sum(b - a for a, b in ranges))
    doubled = [r for r in rows if r.get("measurable") and (r.get("offset_m") or 0) > cut_m]
    checks = {
        "something_to_cut": bool(ranges),
        "most_of_the_walk_is_kept": bool(walk > 0 and cut_s / walk <= MAX_SHARE),
    }
    accepted = all(checks.values())
    if not ranges:
        note = f"no return is doubled by more than {cut_m / 0.3048:.2g} ft, so nothing is left out"
    elif not accepted:
        note = (
            f"NOT cut: {cut_s / 60:.1f} of the walk's {walk / 60:.1f} minutes would be left out. A walk that "
            "doubles this widely needs path correction, or walking again in smaller loops"
        )
    else:
        note = (
            "the second pass is left out around each doubled return; the first pass is kept (which pass is "
            "right can't be told from the scan alone)"
        )
    (folder / "ranges.json").write_text(
        json.dumps(
            {
                "leave_out_s": [list(r) for r in ranges] if accepted else [],
                "minutes_from_start": [[round((a - t[0]) / 60, 2), round((b - t[0]) / 60, 2)] for a, b in ranges],
            },
            indent=1,
        )
    )
    print(
        json.dumps(
            stage.finish(
                {
                    "accepted": accepted,
                    "checks": checks,
                    "returns_doubled": len(doubled),
                    "worst_ft": round(max((r["offset_m"] for r in doubled), default=0) / 0.3048, 1),
                    "stretches": len(ranges),
                    "minutes_left_out": round(cut_s / 60, 2),
                    "walk_minutes": round(walk / 60, 2),
                    "share_left_out_pct": round(100 * cut_s / walk, 1) if walk > 0 else None,
                    "note": note,
                }
            ),
            indent=1,
        )
    )


if __name__ == "__main__":
    main()
