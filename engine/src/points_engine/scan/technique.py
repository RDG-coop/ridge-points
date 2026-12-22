#!/usr/bin/env python3
"""How a recording was walked, against the field guide (docs/SCANNING-TECHNIQUE.md), before it is built.

Read from what the recording already holds, in seconds and without working out a path: the scanner's motion
sensor (turning, standing still), and a walking path when there is one (this scan's own, once built; else the one
RayStudio left in the folder; else GPS). Each thing the guide asks for and these can show is answered "good",
"differs" (with what to do next time) or "can't tell" (with why). It judges the walk, never the result: a walk that
differs may still build well.

Prints one JSON object: {"name", "path_from", "facts": {...}, "checks": [{"key", "verdict", "text", "advice"}]}.
Usage: python -m points_engine.scan.technique --raw <recording> [--work <its work folder>]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

FT = 0.3048
STILL_RAD_S = 0.20  # a scanner held by a standing person turns slower than this (half-second means)
STILL_S = 5.0  # the guide: stand still 5 to 10 seconds at the start
SPIN_DEG, SPIN_S, SPIN_M = 180.0, 6.0, 1.0  # half a turn, in this time, within this of one spot
FAST_DEG_S, FAST_SHARE = 90.0, 0.03  # turning faster than this for more than this share of the walk
LONG_MIN = 15.0  # minutes
CLOSE_M = 5.0  # ended where it started
BACK_M, BACK_GAP_S = 4.0, 60.0  # back at a place: this near, this much later (as revisit_check)
AWAY_MIN = 5.0  # minutes without coming back to anywhere
PACE_M_S = 1.1  # a slow walk is under this (2.5 mph)


def read_imu(raw: Path):
    """(t, turning rate xyz rad/s, acceleration xyz) from the lidar recording's motion sensor."""
    from rosbags.rosbag1 import Reader
    from rosbags.typesys import Stores, get_typestore
    store, rows = get_typestore(Stores.ROS1_NOETIC), []
    for bag in sorted(raw.glob("LIDAR*.bag")):
        with Reader(bag) as r:
            con = [c for c in r.connections if c.msgtype.endswith("Imu")]
            for c, t, data in r.messages(connections=con):
                m = store.deserialize_ros1(data, c.msgtype)
                g, a, s = m.angular_velocity, m.linear_acceleration, m.header.stamp
                rows.append((s.sec + s.nanosec * 1e-9, g.x, g.y, g.z, a.x, a.y, a.z))
    if not rows:
        raise SystemExit(f"{raw.name}: no motion sensor in the lidar recording")
    d = np.array(rows)
    d = d[np.argsort(d[:, 0])]
    return d[:, 0], d[:, 1:4], d[:, 4:7]


def read_path(raw: Path, work: Path | None):
    """(where it is from, t, xyz in metres) or (None, why, None). RayStudio's is left out when it turned over."""
    own = work / "trajectory" / "poses.tum" if work else None
    for kind, f in (("this scan as built", own), ("RayStudio", raw / "recalculate_trj.txt")):
        if f is None or not f.is_file():
            continue
        d = np.loadtxt(f, ndmin=2)
        if d.shape[0] < 100 or d.shape[1] < 8:
            continue
        at = np.arange(d[0, 0], d[-1, 0], 1.0)  # (by the second: between samples the path shivers)
        sec = np.stack([np.interp(at, d[:, 0], d[:, i]) for i in (1, 2, 3)], 1)
        if len(at) < 30 or np.linalg.norm(np.diff(sec, axis=0), axis=1).max() > 4.0:
            continue  # nobody walks that fast: the path broke
        return kind, d[:, 0], d[:, 1:4]
    gga, rows = raw / "gga.txt", []
    if gga.is_file():
        for line in gga.read_text(errors="replace").splitlines():
            f = line.split(",")
            if len(f) < 10 or not f[0].endswith("GGA") or f[6] in ("", "0") or f[7] in ("", "00"):
                continue
            try:
                t = int(f[1][:2]) * 3600 + int(f[1][2:4]) * 60 + float(f[1][4:])
                lat = int(f[2][:2]) + float(f[2][2:]) / 60
                lon = int(f[4][:3]) + float(f[4][3:]) / 60
                rows.append((t, lat * (1 if f[3] == "N" else -1), lon * (1 if f[5] == "E" else -1), float(f[9])))
            except ValueError:
                continue
    if len(rows) >= 60:
        d = np.array(rows)
        x = np.radians(d[:, 2] - d[0, 2]) * 6378137 * np.cos(np.radians(d[0, 1]))
        y = np.radians(d[:, 1] - d[0, 1]) * 6378137
        return "GPS", d[:, 0], np.c_[x, y, d[:, 3] * 0]
    return None, "no walking path in the recording yet (no GPS, and RayStudio's is missing or broken)", None


def smooth(v, n):
    k = np.ones(n) / n
    return np.stack([np.convolve(v[:, i], k, "same") for i in range(v.shape[1])], 1)


def still_at_start(t, gyro) -> float:
    """Seconds from the start before the scanner is first really moved."""
    n = max(1, int(0.5 / max(np.median(np.diff(t)), 1e-3)))
    rate = np.linalg.norm(smooth(gyro, n), axis=1)
    moved = np.flatnonzero(rate > STILL_RAD_S)
    return float(t[moved[0]] - t[0]) if len(moved) else float(t[-1] - t[0])


def up_axis(acc):
    """Which way is up for the scanner, sample by sample (gravity, from two-second means)."""
    n = min(400, max(1, len(acc) // 4))
    g = smooth(acc, n)
    return g / np.maximum(np.linalg.norm(g, axis=1, keepdims=True), 1e-6)


def spins(t, heading, pt, path) -> list:
    """[(seconds from the start, degrees turned)]: turns on the spot."""
    out, i = [], 0
    at = np.arange(t[0], t[-1] - SPIN_S, 1.0)
    h0, h1 = np.interp(at, t, heading), np.interp(at + SPIN_S, t, heading)
    while i < len(at):
        if abs(h1[i] - h0[i]) >= SPIN_DEG:
            k = (pt >= at[i]) & (pt <= at[i] + SPIN_S)
            if k.sum() > 2 and np.linalg.norm(np.ptp(path[k][:, :2], axis=0)) < 2 * SPIN_M:
                out.append((float(at[i] - t[0]), float(abs(h1[i] - h0[i]))))
                i += int(SPIN_S)
        i += 1
    return out


def resample(t, p, every=0.5):
    """The path a point each `every` metres walked, so standing still counts once: (t, p, metres walked)."""
    n = max(1, int(1.0 / max(np.median(np.diff(t)), 1e-3)))
    q = smooth(p, n)[n:-n] if len(p) > 4 * n else p
    tt = t[n:-n] if len(p) > 4 * n else t
    s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(q[:, :2], axis=0), axis=1))]
    g = np.arange(0, s[-1], every)
    return np.interp(g, s, tt), np.stack([np.interp(g, s, q[:, i]) for i in range(2)], 1), float(s[-1])


def returns(t, p):
    """For each place on the walk: is it within BACK_M of one passed more than BACK_GAP_S before?"""
    from scipy.spatial import cKDTree
    tree, back = cKDTree(p), np.zeros(len(p), bool)
    for i, near in enumerate(tree.query_ball_point(p, BACK_M)):
        back[i] = bool(np.any(t[near] < t[i] - BACK_GAP_S))
    return back


def judge(t, gyro, acc, kind, pt, path, why="") -> dict:
    """The facts and the checks (see the module's note)."""
    checks = []

    def say(key, verdict, text, advice=""):
        checks.append({"key": key, "verdict": verdict, "text": text, "advice": advice})

    minutes = (t[-1] - t[0]) / 60
    facts = {"minutes": round(minutes, 1)}
    still = still_at_start(t, gyro)
    facts["still_start_s"] = round(still, 1)
    if still >= STILL_S:
        say("still", "good", f"Stood still for {still:.0f} seconds at the start.")
    else:
        say("still", "differs", f"Moving {still:.0f} seconds after the start.",
            "Stand still 5 to 10 seconds at the start, next to a building or wall.")
    if minutes > LONG_MIN:
        say("length", "differs", f"A long walk: {minutes:.0f} minutes.",
            "Keep walks short (a few minutes): split the site into overlapping scans.")
    else:
        say("length", "good", f"{minutes:.0f} minutes: short enough to hold its shape.")
    up = up_axis(acc)
    yaw_rate = (gyro * up).sum(1)
    n = max(1, int(0.5 / max(np.median(np.diff(t)), 1e-3)))
    quick = np.abs(np.degrees(smooth(yaw_rate[:, None], n)[:, 0]))
    share = float((quick > FAST_DEG_S).mean())
    facts["fast_turning_share"] = round(share, 3)
    if share > FAST_SHARE:
        say("turns", "differs", f"Fast turning for {100 * share:.0f} % of the walk (over a quarter turn a second).",
            "Turn while walking, in smooth curves.")
    else:
        say("turns", "good", "Turned smoothly.")
    if path is None:
        for key in ("spin", "end", "returns", "pace"):
            say(key, "can't tell", why)
        return {"path_from": None, "facts": facts, "checks": checks}
    pt = pt - pt[0] + t[0] if kind == "GPS" or abs(pt[0] - t[0]) > 3600 else pt
    if kind == "GPS":
        say("spin", "can't tell", "Spinning on the spot can't be seen from GPS alone (it wanders more than a step).")
    else:
        heading = np.degrees(np.r_[0, np.cumsum(yaw_rate[1:] * np.diff(t))])
        found = spins(t, heading, pt, path)
        facts["spins"] = [(round(a), round(b)) for a, b in found]
        if found:
            when = ", ".join(f"{int(a // 60)}:{int(a % 60):02d}" for a, _b in found[:4])
            more = f" and {len(found) - 4} more" if len(found) > 4 else ""
            say("spin", "differs", f"Spun on the spot {len(found)} time{'s' if len(found) > 1 else ''} (at {when}{more}).",
                "Never spin on the spot: turn while walking, in a curve.")
        else:
            say("spin", "good", "No spinning on the spot.")
    rt, rp, walked = resample(pt, path)
    facts["walked_ft"] = round(walked / FT)
    gap = float(np.linalg.norm(path[-1, :2] - path[0, :2]))
    facts["end_from_start_ft"] = round(gap / FT, 1)
    back = returns(rt, rp)
    first = rp[: int(18 / 0.5)]  # the first 60 ft
    late = rp[rt > rt[0] + BACK_GAP_S]
    again = 0.0
    if len(late):
        d = np.linalg.norm(first[:, None] - late[None], axis=2).min(1)
        again = float((d < BACK_M).mean())
    facts["first_60ft_rewalked"] = round(again, 2)
    loose = CLOSE_M + (3.0 if kind == "GPS" else 0.0)
    if gap <= loose and again >= 0.5:
        say("end", "good", f"Ended {gap / FT:.0f} ft from the start, and walked the first stretch again.")
    elif gap <= loose or again >= 0.5:
        say("end", "good", f"Came back to the start (ended {gap / FT:.0f} ft from it).")
    else:
        say("end", "differs", f"Ended {gap / FT:,.0f} ft from where it started, without coming back over the first stretch.",
            "End where you started, and walk the first 30 to 60 ft again: the drift can then be measured and taken out.")
    away, longest, since = 0.0, 0.0, rt[0]
    for a, b in zip(rt, back):
        if b:
            since = a
        longest = max(longest, a - since)
    away = longest / 60
    facts["longest_without_return_min"] = round(away, 1)
    if away > AWAY_MIN:
        say("returns", "differs", f"{away:.0f} minutes without passing a place already scanned.",
            "On a longer walk, come back past places you have already scanned several times.")
    else:
        say("returns", "good", "Came back past places already scanned often enough.")
    pace = walked / max((rt[-1] - rt[0]), 1.0)
    facts["pace_mph"] = round(pace * 2.23694, 1)
    if pace > PACE_M_S:
        say("pace", "differs", f"Walked at {pace * 2.23694:.1f} mph on average.", "Walk at a slow, steady pace.")
    else:
        say("pace", "good", f"A slow pace ({pace * 2.23694:.1f} mph).")
    return {"path_from": kind, "facts": facts, "checks": checks}


def main():
    ap = argparse.ArgumentParser(description="How a recording was walked, against the field guide")
    ap.add_argument("--raw", type=Path, required=True)
    ap.add_argument("--work", type=Path)
    args = ap.parse_args()
    t, gyro, acc = read_imu(args.raw)
    kind, pt, path = read_path(args.raw, args.work)
    why = "" if path is not None else pt
    out = judge(t, gyro, acc, kind, None if path is None else pt, path, why)
    print(json.dumps({"name": args.raw.name, **out}))


if __name__ == "__main__":
    main()
