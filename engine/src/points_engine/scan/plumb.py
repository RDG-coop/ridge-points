#!/usr/bin/env python3
"""Are the walls plumb? An independent check on which way is up (2026-12-10).

Walls are built vertical. So the upright, flat surfaces of a scan say how the scan is tilted
without GPS, an accelerometer or an airborne scan: if the scan leans, every wall's normal picks
up the same small vertical part. Any step that places or corrects a scan must leave this number
no worse (Fen, 2026-12-10: "I'm worried about tilting the building walls into an odd angle").

`wall_tilt` fits that lean. It is a check, not a ruler: old buildings do lean, and a scan needs
walls facing at least two directions for the answer to mean anything; `halves_deg` (the same fit
on each half of the scan) says how far to trust it.

Usage: python -m points_engine.scan.plumb --work <work> [--cloud clean/cloud_clean_local.ply]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree


def wall_points(P, N, max_nz=0.12, agree=0.985, reach=0.35, sample=3_000_000, seed=0):
    """The points on upright, flat surfaces: a near-horizontal normal that the 12 nearest
    upright points share, within `reach` metres."""
    if len(P) > sample:
        idx = np.random.default_rng(seed).choice(len(P), sample, replace=False)
        P, N = P[idx], N[idx]
    m = np.abs(N[:, 2]) < max_nz
    Pw, Nw = P[m], N[m]
    if len(Pw) < 50:
        return Pw, Nw
    d, j = cKDTree(Pw).query(Pw, k=12, workers=-1)
    same = np.abs(np.einsum("nkj,nj->nk", Nw[j], Nw)).mean(1)
    k = (same > agree) & (d[:, -1] < reach)
    return Pw[k], Nw[k]


def _fit(Nw):
    A, b, w = Nw[:, :2], Nw[:, 2], np.ones(len(Nw))
    g = np.zeros(2)
    for _ in range(10):  # robust (Huber): a leaning shed doesn't decide it
        g, *_ = np.linalg.lstsq(A * w[:, None], b * w, rcond=None)
        res = b - A @ g
        s = max(1.4826 * np.median(np.abs(res)), 1e-6)
        w = np.where(np.abs(res) <= 1.5 * s, 1.0, 1.5 * s / np.abs(res))
    return g


def wall_tilt(P, N) -> dict:
    """How far the scan leans, from its walls: {"tilt_deg", "lean": the slope vector (x, y) a
    level floor would show, "wall_points", "directions": how many 10-degree facings hold 5 % or
    more of the walls, "halves_deg": the fit on each half of the scan}."""
    Pw, Nw = wall_points(np.asarray(P, float), np.asarray(N, float))
    out = {"wall_points": int(len(Pw)), "tilt_deg": None, "lean": None, "directions": 0, "halves_deg": []}
    if len(Pw) < 2000:
        out["note"] = "too few wall points to say"
        return out
    ang = np.degrees(np.arctan2(Nw[:, 1], Nw[:, 0])) % 180
    h, _ = np.histogram(ang, bins=18, range=(0, 180))
    out["directions"] = int((h / h.sum() >= 0.05).sum())
    g = _fit(Nw)
    out["tilt_deg"] = round(float(np.degrees(np.hypot(*g))), 3)
    out["lean"] = [round(float(v), 5) for v in g]
    for axis in (0, 1):
        med = np.median(Pw[:, axis])
        for half in (Pw[:, axis] < med, Pw[:, axis] >= med):
            if half.sum() >= 1000:
                out["halves_deg"].append(round(float(np.degrees(np.hypot(*_fit(Nw[half])))), 2))
    if out["directions"] < 2:
        out["note"] = "the walls face one way only: the lean across them can't be seen"
    return out


def main():
    from .colorize import read_ply
    ap = argparse.ArgumentParser(description="How plumb a scan's walls are")
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--cloud", default="clean/cloud_clean_local.ply")
    a = ap.parse_args()
    r = read_ply(a.work / a.cloud)
    print(json.dumps(wall_tilt(np.c_[r["x"], r["y"], r["z"]], np.c_[r["nx"], r["ny"], r["nz"]]), indent=1))


if __name__ == "__main__":
    main()
