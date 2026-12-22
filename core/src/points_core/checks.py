"""Step 0: are the heights in the units the files say?

RDG converts both scans from metres to US survey feet before this plugin; these checks catch a
file that was missed. They work on the ground grids, so they cost nothing extra.

* Two scans: their ground heights where both have ground must agree. A scale of about 0.305 or
  3.28 between them means one is still in metres: the run stops and says which.
* One scan in feet, no declared vertical unit: if the tallest vegetation looks like metres, warn.
"""

from __future__ import annotations

import numpy as np

from .report import Report
from .units import CrsUnits

FT_PER_M = 1.0 / 0.3048
SCALES = {"metres in the ground-based scan": 0.3048, "metres in the airborne scan": FT_PER_M}


def apart(a, b) -> bool:
    """Do two clouds' headers (their bounds) share no ground at all?"""
    return any(a.maxs[i] < b.mins[i] or b.maxs[i] < a.mins[i] for i in (0, 1))


def own_coordinates(head) -> bool:
    """Is a cloud still in its scanner's own coordinates (they start at 0, 0)? From its header."""
    size = max(head.maxs[i] - head.mins[i] for i in (0, 1))
    return max(abs((head.mins[i] + head.maxs[i]) / 2) for i in (0, 1)) < 5 * max(size, 1.0)


def off_site(scan, airborne) -> str:
    """What to say when a ground scan doesn't lie on the airborne scan at all, from their headers ("" when it does).
    Nothing found could be right, and an empty scan crashed the run (Fen 261219, Woodland: raw scans in the scanner's
    own coordinates, given the site's coordinate system without being moved there)."""
    if not airborne or not all(apart(scan, a) for a in airborne):
        return ""
    sx, sy = ((scan.mins[i] + scan.maxs[i]) / 2 for i in (0, 1))
    ax, ay = ((airborne[0].mins[i] + airborne[0].maxs[i]) / 2 for i in (0, 1))
    why = ""
    if own_coordinates(scan):
        why = (
            " It is still in the scanner's own coordinates (they start at 0, 0): assigning a coordinate system "
            "labels a scan, it doesn't move it."
        )
    return (
        f"{scan.name} isn't on the site: it is at about {sx:,.0f}, {sy:,.0f} and the airborne scan at {ax:,.0f}, "
        f"{ay:,.0f}.{why} Select it under Inputs › Ground Scan(s) and give it Transform points…, or remove it."
    )


def _near(value: float, target: float, rel: float = 0.06) -> bool:
    return abs(value - target) <= rel * target


def pair_units(scan_z: np.ndarray, state_z: np.ndarray, units: CrsUnits, report: Report, tolerance: float):
    """Compare the two scans' ground heights in cells where both have ground.

    Stops when one scan looks like metres; warns when they are offset by more than three times
    the tolerance (different vertical datums?). Returns (median difference, count of cells)."""
    ok = np.isfinite(scan_z) & np.isfinite(state_z)
    n = int(ok.sum())
    if n < 50:
        report.warn(
            f"The two scans share ground in only {n} cells, so their heights couldn't be compared "
            "(check that they cover the same place)."
        )
        return None
    a, b = scan_z[ok], state_z[ok]
    scale = None
    relief = float(np.percentile(b, 95) - np.percentile(b, 5))
    if relief > units.z_to_crs(3.0):  # enough relief: the slope of scan vs state is the scale
        scale = float(np.polyfit(b, a, 1)[0])
    elif abs(float(np.median(b))) > units.z_to_crs(30.0):  # flat but well above zero: the ratio
        scale = float(np.median(a) / np.median(b))
    if scale is not None:
        for which, target in SCALES.items():
            if _near(scale, target):
                report.stop(
                    f"The ground-based scan's heights are about {scale:.3f} times the airborne scan's: it looks "
                    f"like {which} (the files should both be in {units.vertical.plural}). Convert that file's "
                    "heights, then run this again."
                )
        if not _near(scale, 1.0, 0.05):
            report.warn(
                f"The ground-based scan's heights are {scale:.3f} times the airborne scan's, not 1. "
                "Check both files' height units."
            )
    diff = a - b
    med = float(np.median(diff))
    q1, q3 = np.percentile(diff, [25, 75])
    off = float((np.abs(diff) > tolerance).mean())
    v = units.vertical.short
    out = {"median": round(med, 3), "q1": round(float(q1), 3), "q3": round(float(q3), 3), "off": round(off, 3)}
    out["cells"], out["tolerance"] = n, tolerance
    fix = (
        "If the scan engine built it, press Shear to the airborne ground under Post Processing (it moves every "
        "point of the scan up or down onto the airborne ground, so the heights agree), then Run again"
    )
    if abs(med) > units.z_to_crs(6.0):  # 20 ft: not a datum quirk or a regrade, another height system
        report.stop(
            f"The ground-based scan's ground is {med:+,.0f} {v} from the airborne scan's (over {n:,} cells): its "
            "heights are in another system (local heights, the ellipsoid, or another datum), so nothing was "
            f"blended or classified. {fix}; otherwise convert that file's heights first."
        )
    if abs(med) > 3 * tolerance:
        report.warn(
            f"The two scans' ground differs by {med:+.2f} {v} on average where both have "
            "ground. They may use different height datums (e.g. NAVD88 and the ellipsoid). The ground-based "
            f"scan's ground is still used where it is dense. {fix}."
        )
    elif abs(med) > tolerance / 2 or off > 0.4:  # (scatter under woods alone is not a shift to take out)
        report.warn(
            f"The scans' heights disagree: the ground-based scan's ground is {med:+.2f} {v} from the airborne "
            f"scan's in the middle (half within {q1:+.2f} to {q3:+.2f}), and {100 * off:.0f}% of {n:,} shared "
            f"cells differ by more than {tolerance:g} {v}. {fix}."
        )
    else:
        report.info(
            f"The two scans' ground agrees: median difference {med:+.2f} {v} "
            f"(half within {q1:+.2f} to {q3:+.2f}) over {n:,} shared cells."
        )
    return out


def canopy_units(top: np.ndarray, ground: np.ndarray, units: CrsUnits, report: Report):
    """Warn when vegetation heights in a feet CRS look like metres (only when the file declares no
    vertical unit). An open site can look the same, so this is a warning only."""
    if units.vertical_declared or not units.horizontal.is_feet:
        return None
    hag = top - ground
    tall = np.isfinite(hag) & (hag > 6.0)
    if tall.sum() < 200:
        return None
    p = float(np.percentile(hag[tall], 99.9))
    if p < 50.0:
        report.warn(
            f"The tallest things on this site are only {p:.0f} ft above the ground. If there are full-grown "
            "trees, the heights may still be in metres: check the airborne scan's height units."
        )
    return p
