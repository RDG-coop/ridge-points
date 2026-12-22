"""Are an airborne scan's heights in the unit its file says? Asked of the laser beam itself.

One pulse often gives several returns: a leaf, a branch, the ground. They lie on one straight line, the beam,
whose lean is known: the file records the scan angle of every pulse. So the sideways run between two returns,
over the drop between them, is the tangent of that angle, when positions and heights are in the same unit.
With heights in metres and positions in feet it is 3.28 times that. Measured on four USGS and state files
(261219): 1.03 times, with nine tenths of the pulses between 1.01 and 1.05, so the two can't be confused, and
no trees, buildings or other scan are needed to tell.

A scanner that sweeps a cone (Woodland's) leans the same 20 degrees everywhere while its file records another angle;
there the lean itself is looked at: with heights in metres it would come out near 50 degrees, which no survey
flies.
"""

from __future__ import annotations

import numpy as np

FT = 3937.0 / 1200.0
MIN_PAIRS = 500
RULES = 1  # (in the record's key: raised when the rule changes)


def beam_factor(p: dict) -> float | None:
    """What the heights must be multiplied by to be in the positions' unit: 1, 3.28 (they are in metres, the
    positions in feet), 0.305 (the other way round), or None when the beams can't tell. p: {"X", "Y", "Z",
    "GpsTime", "ScanAngle" (degrees), "ReturnNumber", "PointSourceId"} of neighbouring points."""
    if len(p["X"]) < 2 * MIN_PAIRS:
        return None
    o = np.lexsort((p["ReturnNumber"], p["PointSourceId"], p["GpsTime"]))
    x, y, z, t, r, a, s = (p[k][o] for k in ("X", "Y", "Z", "GpsTime", "ReturnNumber", "ScanAngle", "PointSourceId"))
    i = np.flatnonzero((np.diff(t) == 0) & (np.diff(s) == 0) & (np.diff(r) == 1) & (t[:-1] != 0))
    drop = z[i] - z[i + 1]
    i, drop = i[drop > 0], drop[drop > 0]
    if len(i) < MIN_PAIRS:
        return None
    far = drop >= np.percentile(drop, 60)  # (the longer the drop, the less the points' own rounding matters)
    i, drop = i[far], drop[far]
    run = np.hypot(x[i + 1] - x[i], y[i + 1] - y[i]) / drop
    lean = np.abs(a[i])
    k = lean > 6
    if k.sum() >= MIN_PAIRS:
        lo, mid, hi = np.percentile(run[k] / np.tan(np.radians(lean[k])), [10, 50, 90])
        if hi < 1.35 * lo:  # the beams follow the recorded angles
            for factor in (1.0, FT, 1 / FT):
                if 0.85 < mid / factor < 1.2:
                    return factor
            return None
    lo, mid, hi = np.degrees(np.arctan(np.percentile(run, [10, 50, 90])))
    if hi - lo < 4:  # one lean everywhere: a cone
        if mid > 42:
            return FT if 10 < np.degrees(np.arctan(np.tan(np.radians(mid)) / FT)) < 35 else None
        if mid > 10:
            return 1.0
    return None
