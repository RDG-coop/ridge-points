"""Following a known trunk on up, as high as the points show it (Fen 261219: "run the trunk from the ground up
as high as you can go, and place a ring around the trunk every 4-5 feet").

`trunks.follow` asks for a clean, nearly whole ring at every foot, so half the trunks ended at 16 ft. Once a trunk is
known, its thickness and its way up are too, and much less is enough to confirm it: some points on its bark where it
should be, few inside it (it is solid) and few just outside (it is not foliage)."""

from __future__ import annotations

import numpy as np

from .pipelines import FT

STEP_FT = 0.5  # between looks
HALF_FT = 0.4  # each look is this thick either side
BARK_FT = 0.08  # points this near the circle are on the bark (or a sixth of the radius)
GAP_FT = 10.0  # the trunk may be hidden this far
WAY_FT = 12.0  # the way up is judged from the rings over this length below
TAPER = 0.011  # a trunk narrows by about this share of its width a foot, where its own rings don't say
MIN_ON, MIN_ARC, MAX_INSIDE, MIN_CLEAR = 8, 0.17, 0.25, 0.5
SHRINK, GROW = 0.75, 1.15  # how far from the width expected there
RUN_FT, RUN_MIN = 4.0, 3  # a ring counts with this many others this near it up the trunk


def _look(px, py, cx, cy, r, f, wide):
    """The best circle of about radius r near (cx, cy): (score, x, y, r, on, arc, inside, clear) or None."""
    tol = max(BARK_FT * f, r / 6)
    best = None
    shifts = np.arange(-wide, wide + 1e-9, max(0.06 * f, wide / 6))
    gx, gy = np.meshgrid(shifts, shifts)
    m = np.hypot(gx, gy).ravel() <= wide * 1.001
    gx, gy = gx.ravel()[m] + cx, gy.ravel()[m] + cy
    d = np.hypot(px[None] - gx[:, None], py[None] - gy[:, None])
    for k in (0.8, 0.9, 1.0, 1.1):
        rr = r * k
        e = d - rr
        on, inside = (np.abs(e) <= tol).sum(1), (e < -tol).sum(1)
        out = ((e > tol) & (e <= 3 * tol)).sum(1)
        score = on - 1.5 * inside - 0.5 * out - 0.15 * on * np.hypot(gx - cx, gy - cy) / max(wide, 1e-9)
        i = int(np.argmax(score))
        if best is None or score[i] > best[0]:
            best = (float(score[i]), float(gx[i]), float(gy[i]), rr, int(on[i]), int(inside[i]), int(out[i]))
    s, x, y, rr, on, inside, out = best
    sel = np.abs(np.hypot(px - x, py - y) - rr) <= tol
    arc = len(np.unique(np.floor((np.arctan2(py[sel] - y, px[sel] - x) + np.pi) / (np.pi / 12)))) / 24
    return s, x, y, rr, on, arc, inside / max(1, on + inside), on / max(1, on + out)


def climb(rings, near, units, top_ft: float = 120.0) -> list:
    """Rings (level, x, y, radius, points, arc) above a trunk's own (rings: level, x, y, radius, lowest first), as
    high as its bark is seen. near(x, y, level, reach, half) -> the points (px, py) round there."""
    f, fz = units.to_crs(FT), units.z_to_crs(FT)
    own = np.asarray([r[:4] for r in rings], float)
    have = [tuple(r) for r in own]
    out, lvl = [], own[-1, 0] + STEP_FT * fz
    # its width going up: its own rings' taper where they say (a line fitted to them), else the usual
    r_low, base = float(np.median(own[-6:, 3])), float(own[-6:, 0].mean())
    share = TAPER
    if len(own) >= 8 and np.ptp(own[:, 0]) >= 8 * fz:
        share = float(np.clip(-np.polyfit(own[2:, 0], own[2:, 3], 1)[0] / r_low * fz, 0.004, 0.02))
    while lvl <= top_ft * fz and lvl - have[-1][0] <= GAP_FT * fz:
        H = np.array([h for h in have if h[0] >= have[-1][0] - WAY_FT * fz])
        if len(H) >= 4 and np.ptp(H[:, 0]) >= 4 * fz:
            px_, py_ = np.polyfit(H[:, 0], H[:, 1], 1), np.polyfit(H[:, 0], H[:, 2], 1)
            x, y = np.polyval(px_, lvl), np.polyval(py_, lvl)
            last = H[-1]  # (from the last ring, along that way)
            x = 0.5 * x + 0.5 * (last[1] + px_[0] * (lvl - last[0]))
            y = 0.5 * y + 0.5 * (last[2] + py_[0] * (lvl - last[0]))
        else:
            x, y = have[-1][1], have[-1][2]
        gap = (lvl - have[-1][0]) / fz
        want = max(0.1 * f, r_low * max(0.25, 1 - share * (lvl - base) / fz))
        most = min(GROW * want, have[-1][3])  # (a trunk only narrows going up)
        r = float(np.clip(np.median(H[-8:, 3]), min(SHRINK * want, most), most))
        wide = (0.15 + 0.05 * gap) * f + 0.25 * r
        px, py = near(x, y, lvl, 1.2 * r + wide + 0.5 * f, HALF_FT * fz)
        if len(px) >= MIN_ON:
            _s, cx, cy, rr, on, arc, inside, clear = _look(px, py, x, y, r, f, wide)
            if (
                on >= MIN_ON
                and arc >= MIN_ARC
                and inside <= MAX_INSIDE
                and clear >= MIN_CLEAR
                and SHRINK * want <= rr <= most * 1.0001
            ):
                have.append((lvl, cx, cy, rr))
                out.append((lvl, cx, cy, rr, on, arc))
        lvl += STEP_FT * fz
    while out:  # stray rings at the top: taken off
        last = out[-1][0]
        if sum(last - q[0] <= RUN_FT * fz for q in (*own.tolist(), *out)) > RUN_MIN:
            break
        out.pop()
    return out


LOOK_TO_FT = 15.0  # a second look is taken from LOOK_FROM_FT to here (or a little over its highest ring)
LOOK_FROM_FT = 1.5
LEAN_IN = 0.12  # pieces line up when they are this near across for each foot between them (and 0.8 ft)


def columns(rings, taken, units, least: int = 4, span_ft: float = 4.0) -> list:
    """Places worth a second look: rings (level, x, y, radius, on, ...) that no trunk was made of, where at least
    `least` of about one width stand over each other within 20 ft of the ground, span_ft or more from lowest to
    highest. Generous on purpose: `second_look` judges. taken: the rings of trunks already found; only what lies on
    those trunks is left out, so a second stem close beside one is looked at too."""
    from scipy.spatial import cKDTree

    f, fz = units.to_crs(FT), units.z_to_crs(FT)
    R = np.asarray([r[:5] for r in rings], float).reshape(-1, 5)
    R = R[(R[:, 4] >= 0.4) & (R[:, 0] <= 20 * fz) & (R[:, 3] >= 0.1 * f)]
    T = np.asarray([r[:4] for r in taken], float).reshape(-1, 4)
    if len(R) and len(T):
        k = f / fz
        near = cKDTree(np.c_[T[:, 1], T[:, 2], T[:, 0] * k]).query(
            np.c_[R[:, 1], R[:, 2], R[:, 0] * k], k=min(4, len(T)), distance_upper_bound=4 * f
        )
        d, j = (np.asarray(v).reshape(len(R), -1) for v in near)
        on = np.zeros(len(R), bool)
        for c in range(j.shape[1]):
            ok = np.isfinite(d[:, c])
            q = T[j[ok, c]]
            on[ok] |= np.hypot(R[ok, 1] - q[:, 1], R[ok, 2] - q[:, 2]) < np.maximum(q[:, 3], R[ok, 3]) + 0.1 * f
        R = R[~on]
    if not len(R):
        return []
    tree = cKDTree(R[:, 1:3])
    out = []
    for n, near in enumerate(tree.query_ball_point(R[:, 1:3], 3.0 * f)):
        q = R[near]
        dz = np.abs(q[:, 0] - R[n, 0]) / fz
        d = np.hypot(q[:, 1] - R[n, 1], q[:, 2] - R[n, 2])
        ratio = q[:, 3] / R[n, 3]
        fits = (d <= (0.3 + LEAN_IN * dz) * f + 0.35 * R[n, 3]) & (ratio > 0.6) & (ratio < 1.65)
        q, d = q[fits], d[fits]
        o = np.lexsort((d, q[:, 0]))
        q = q[o][np.r_[True, np.diff(q[o][:, 0]) > 0.1 * fz]]  # the nearest at each level
        if len(q) >= least and np.ptp(q[:, 0]) >= span_ft * fz:
            out.append((len(q), n, q))
    out.sort(key=lambda v: (-v[0], v[1]))
    kept: list = []
    have: dict = {}  # (one for each place: the one with the most rings)
    for _n, _i, q in out:
        x, y, r = q[:, 1].mean(), q[:, 2].mean(), np.median(q[:, 3])
        cx, cy = int(np.floor(x / (2 * f))), int(np.floor(y / (2 * f)))
        close = [v for a in (-1, 0, 1) for b in (-1, 0, 1) for v in have.get((cx + a, cy + b), ())]
        if any(np.hypot(x - a, y - b) < 0.3 * f + 0.6 * max(r, c) for a, b, c in close):
            continue
        have.setdefault((cx, cy), []).append((x, y, r))
        kept.append(q)
    return kept


def second_look(col, near, units) -> tuple:
    """(how much of a column shows bark, the rings found (level, x, y, radius, points, arc)): looked for each half
    foot from near the ground to LOOK_TO_FT, along the line through its rings and at about its width."""
    f, fz = units.to_crs(FT), units.z_to_crs(FT)
    c = np.asarray(col, float)
    r = float(np.median(c[:, 3]))
    sx, sy = np.polyfit(c[:, 0], c[:, 1], 1), np.polyfit(c[:, 0], c[:, 2], 1)
    if np.hypot(sx[0], sy[0]) * fz / f > np.tan(np.radians(25)):
        return 0.0, []
    levels = np.arange(LOOK_FROM_FT, max(LOOK_TO_FT, c[-1, 0] / fz) + 0.01, STEP_FT) * fz
    found = []
    for lvl in levels:
        i = int(np.argmin(np.abs(c[:, 0] - lvl)))  # along the line, pulled to its nearest ring
        w = np.exp(-abs(c[i, 0] - lvl) / (2 * fz))
        x = np.polyval(sx, lvl) + w * (c[i, 1] - np.polyval(sx, c[i, 0]))
        y = np.polyval(sy, lvl) + w * (c[i, 2] - np.polyval(sy, c[i, 0]))
        wide = 0.2 * f + 0.2 * r
        px, py = near(x, y, lvl, 1.25 * r + wide + 0.5 * f, HALF_FT * fz)
        if len(px) < MIN_ON:
            continue
        _s, cx, cy, rr, on, arc, inside, clear = _look(px, py, x, y, r, f, wide)
        if on >= MIN_ON and arc >= MIN_ARC and inside <= 0.2 and clear >= 0.55 and 0.75 * r <= rr <= 1.25 * r:
            found.append((float(lvl), cx, cy, rr, on, arc))
    return len(found) / len(levels), found
