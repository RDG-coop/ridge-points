"""A trunk only narrows going up (Fen, rounds 4 to 6 and 261222: "tree trunks always get smaller as they get further
up off the ground, with the exception of when they're just splitting into two").

Each slice's circle is fitted on its own, so brush, a branch or a trunk seen from one side makes some too wide and
some too narrow. Here a trunk whose circles break the rule is measured again as one thing: at each height, how well
circles of many widths fit the points; then the widths, one a height, that fit best together and never grow going up.
A height where no bark shows at the width found is left out, never given a made-up width.
"""

from __future__ import annotations

import numpy as np

from .pipelines import FT

STEP = 1.05  # between the widths tried
MIN_ON, MIN_SHARE, MIN_ARC = 8, 0.35, 0.12  # a height counts with these: points on its circle, their share, arc
MAX_INSIDE = 0.35  # and no more than this share of its points well inside it (a trunk is solid)
PULL = 0.25  # how strongly the widths hold to the trunk's own usual ones, where its points don't say
SWELL = 1.25
LEAST = 3  # fewer rings than this say too little of a trunk
WAY_FT = 8.0  # a trunk's line at a height is judged from its circles this far up and down
MOST = 300  # points looked at in a slice (evenly taken)


def widens(rings) -> bool:
    """Is any ring wider than one below it? (rings: level, x, y, radius, ..., lowest first)"""
    r = np.asarray([q[3] for q in rings], float)
    return bool(len(r) > 1 and (r[1:] > np.minimum.accumulate(r)[:-1] * 1.0001).any())


def swells(rings) -> bool:
    """Do the rings go on getting wider up the trunk (the upper half's middle width a quarter over the lower half's)?
    Then they are likely drawn round several stems, or have climbed into a neighbour: no trunk does that."""
    r = np.asarray([q[3] for q in rings], float)
    return bool(len(r) >= 4 and np.median(r[len(r) // 2 :]) > SWELL * np.median(r[: len(r) // 2]))


def usual(rings) -> np.ndarray:
    """The widths nearest the rings' own that never grow going up: heights that break the rule share the middle one
    of theirs (so one ring blown out by brush pulls little)."""
    blocks: list = []
    for r in np.asarray([q[3] for q in rings], float):
        blocks.append([r])
        while len(blocks) > 1 and np.median(blocks[-1]) > np.median(blocks[-2]):
            blocks[-2:] = [blocks[-2] + blocks[-1]]
    return np.concatenate([np.full(len(b), np.median(b)) for b in blocks])


def at_height(rings, level) -> float:
    """The trunk's radius at a height, from its rings (between two, in proportion; past them, the nearest)."""
    R = np.asarray([q[:4] for q in rings], float)
    return float(np.interp(level, R[:, 0], R[:, 3]))


def hold(rings, near, units) -> tuple:
    """(the trunk's rings keeping to the rule, how: "kept" as they were, "measured" again, or "evened": too little
    bark shows to measure it as a whole, so its rings stay where they are at the widths nearest their own that never
    grow going up)."""
    if not widens(rings):
        return [list(q) for q in rings], "kept"
    new = measure_again(rings, near, units)
    if len(new) >= max(LEAST, min(5, len(rings) // 2)):
        return new, "measured"
    return [[*q[:3], float(r), *q[4:]] for q, r in zip(rings, usual(rings))], "evened"


def _scores(px, py, x, y, radii, wide, tol, step):
    """For each radius, the best circle within `wide` of (x, y): (score, cx, cy). The score is the points on it, less
    those inside it and just outside it, as a share of the points there."""
    s = np.arange(-wide, wide + 1e-9, step)
    gx, gy = np.meshgrid(s, s)
    off = np.hypot(gx, gy).ravel()
    m = off <= wide + 1e-9
    gx, gy, off = gx.ravel()[m] + x, gy.ravel()[m] + y, off[m]
    d = np.hypot(px[None] - gx[:, None], py[None] - gy[:, None])
    out = []
    for r in radii:
        e = d - r
        on = np.clip(1 - np.abs(e) / (2 * tol), 0, None).sum(1)
        inside = (e < -2 * tol).sum(1)
        score = (on - 0.75 * inside) / max(len(px), 1) - 0.1 * off / max(wide, 1e-9)
        i = int(np.argmax(score))
        out.append((float(score[i]), float(gx[i]), float(gy[i])))
    return out


def _line(levels, xy, sizes, at, reach):
    """Where the trunk's line passes at a height: a line through its circles' centres within reach, those far off it
    counting little, the ring at that height left out."""
    d = np.abs(levels - at)
    m = (d <= reach) & (d > 1e-9)
    if m.sum() < 3:
        m = np.argsort(d)[(d <= 1e-9).sum() :][:6]
    t, q, w = levels[m] - at, xy[m], np.ones(len(levels[m]))
    if len(t) < 3:
        return np.median(np.vstack([q, xy[d <= 1e-9]]), axis=0)
    past = max(t.min(), -t.max(), 0.0)  # how far past its end: a line is carried on only a little way
    flat = np.ptp(t) < 1e-9 or past > np.ptp(t) / 3
    A = np.c_[np.ones(len(t)), np.zeros(len(t)) if flat else t]
    for _ in range(6):
        c, *_ = np.linalg.lstsq(A * w[:, None], q * w[:, None], rcond=None)
        w = 1 / (1 + (np.hypot(*(q - A @ c).T) / (0.15 * sizes)) ** 2)
    return c[0]


def _moved(q, px, py, r, f):
    """Where a ring's centre goes when its radius becomes r: its bark stays, so the centre moves along the line from
    the bark to it (a ring seen all round stays put)."""
    d = np.hypot(px - q[1], py - q[2])
    on = np.abs(d - q[3]) < max(0.05 * f, 0.2 * q[3])
    if on.sum() < 3:
        return np.array(q[1:3])
    way = np.array([q[1] - px[on].mean(), q[2] - py[on].mean()]) / q[3]  # (long when seen from one side only)
    n = np.hypot(*way)
    return np.array(q[1:3]) + (r - q[3]) * way / max(n, 1e-9) * min(1.0, 2 * n)


def _measured(px, py, cx, cy, r, f):
    """(share on the circle, arc, share well inside, points on it), measured as trunks.find_rings does."""
    d = np.hypot(px - cx, py - cy)
    near = d <= 1.5 * r + 0.1 * f
    on = np.abs(d - r) < max(0.05 * f, 0.2 * r)
    ang = np.arctan2(py[on] - cy, px[on] - cx)
    arc = len(np.unique(np.floor((ang + np.pi) / (np.pi / 12)))) / 24
    n = max(int(near.sum()), 1)
    return float(on.sum() / n), arc, float((d < 0.6 * r).sum() / n), int(on.sum())


def measure_again(rings, near, units) -> list:
    """The trunk's rings (level, x, y, radius, on, arc, inside, extent, n, guided), measured together so that none is
    wider than one below it; heights showing no bark at that width left out. near(level, x, y, reach) -> points."""
    f = units.to_crs(FT)
    R = np.asarray(rings, float)
    lo, hi = 0.6 * R[:, 3].min(), 1.05 * R[:, 3].max()
    radii = lo * STEP ** np.arange(int(np.ceil(np.log(hi / lo) / np.log(STEP))) + 1)
    mid = float(np.median(R[:, 3]))
    tol = max(0.05 * f, 0.12 * mid)
    got, scores = [], []
    for q, own in zip(R, usual(R)):
        beside = R[np.abs(R[:, 0] - q[0]).argsort()[:5]]  # where the trunk is, from the rings round this one
        x, y = np.median(beside[:, 1]), np.median(beside[:, 2])
        x, y = (x + q[1]) / 2, (y + q[2]) / 2
        wide = 0.15 * f + 0.3 * mid + abs(q[3] - mid)
        px, py = near(q[0], x, y, wide + 1.3 * q[3] + 0.2 * f)
        if len(px) < MIN_ON:
            continue
        take = np.linspace(0, len(px) - 1, min(len(px), MOST)).astype(int)
        best = _scores(px[take], py[take], x, y, radii, wide, tol, max(0.04 * f, wide / 7))
        got.append((q, px, py, best))
        sure = min(1.0, len(px) / 40)
        scores.append([b[0] * sure - PULL * abs(np.log(r / own)) for b, r in zip(best, radii)])
    if not got:
        return []
    # from the top down, the best total with no width smaller than the one above it
    S = np.asarray(scores)
    total, back = S[-1].copy(), []
    for row in S[-2::-1]:
        best_to = np.maximum.accumulate(total)
        at = np.where(total >= best_to, np.arange(len(total)), 0)
        back.append(np.maximum.accumulate(at))
        total = row + best_to
    k = int(np.argmax(total))
    picks = [k]
    for b in back[::-1]:
        k = int(b[k])
        picks.append(k)
    out = []
    levels = np.array([g[0][0] for g in got])
    size = float(np.median(radii[picks]))
    xy = np.array([_moved(g[0], g[1], g[2], float(radii[k]), f) for g, k in zip(got, picks)])
    fits = np.array([g[3][k][1:] for g, k in zip(got, picks)])
    both, lv2 = (
        np.vstack([xy, fits]),
        np.r_[levels, levels],
    )  # its own places and the best fitting ones: a line of both
    ways = np.array([_line(lv2, both, size, lv, WAY_FT * units.z_to_crs(FT)) for lv in levels])
    for (q, px, py, _best), k, own, way in zip(got, picks, xy, ways):
        r = float(radii[k])
        x, y = own if np.hypot(*(own - way)) <= 0.1 * f + 0.25 * r else way  # its own place, unless off the trunk
        _s, cx, cy = _scores(px, py, x, y, [r], 0.1 * f + 0.17 * r, tol, max(0.015 * f, 0.025 * r))[0]
        on, arc, inside, n = _measured(px, py, cx, cy, r, f)
        if n >= MIN_ON and on >= MIN_SHARE and arc >= MIN_ARC and inside <= MAX_INSIDE:
            out.append([float(q[0]), cx, cy, r, on, arc, inside, 2 * r, n, float(q[9]) if len(q) > 9 else 0.0])
    return out
