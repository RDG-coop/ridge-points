"""Nudging the merged ground scan into place with transform points (Fen 261213: "an option to apply
transform points to the final merged ground scan point cloud, in case it needs minor tweaking at the end").

The transform points are Fen's usual point layer of S and D pairs (a text field `Type` = S1, D1, S2, D2 …):
S points picked on the merged scan as it is, D points where those spots really are. One pair moves the scan;
two or more also turn it (a rigid fit: no stretching, no tilting). Heights are left as they are: the D points
carry none, and the scan's heights were already held to the reference ground.

What is moved: the finished ground scans in the scans' folder (`<code>_scan_unclassified.laz`,
`_scan_smoothed_unclassified.laz`,
the files under `scans/`) and the walking paths (`<code>_scan_paths.gpkg`). The quality maps are not: they
describe the scans as they were built, and the README says so. The labelled clouds are made again by the next
run (the scan's fingerprint changes, so nothing stale is kept).

The finished files are hard links to the engine's working copies; each is written anew beside itself and
swapped in, so the working copy is never changed and Undo can link it back. Every adjustment is recorded in
`working/adjust.json`, so a later rebuild of the scans (which delivers fresh, unadjusted files) gets the same
adjustments again.

The other adjustment is the shear to the airborne ground (Fen 261215: "throw a warning, and offer to shear to
the DEM, which would align all the verticals"): every point goes straight up or down by a smooth correction
surface, the airborne ground minus the scan's ground (both from the last run's grids), so the scan's heights
agree with the airborne scan's. Nothing moves in plan. The surface is soft (it follows what is wider than the
spacing chosen), so the scan's own grading and walls stay as they are; how much it helps is measured on ground
it was not worked out from (a checkerboard), and said. Each point keeps how far it was moved, in HeightShift.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .inuse import replace

RECORD = "adjust.json"
BEFORE = "before_adjust"


class AdjustFailed(ValueError):
    """Said in plain words: the transform points can't be used as they are."""


@dataclass
class Fit:
    """A rigid fit of S points onto D points, in the cloud's coordinate system."""

    angle_deg: float
    dx: float
    dy: float
    residuals: dict  # pair number: how far S lands from D after the fit
    pairs: int
    unit: str = "ft"
    warnings: list = field(default_factory=list)
    centre: tuple = (0.0, 0.0)  # where the turn is measured about (the S points' middle)
    factor: float = 1.0  # the scan's unit into the map's (3.28: it is in metres), never a fit: only a unit's size

    @property
    def matrix(self) -> list:
        """The 4 × 4 matrix (rows) that applies the fit: x' = c·x − s·y + tx, y' = s·x + c·y + ty, z' = z."""
        c, s = math.cos(math.radians(self.angle_deg)), math.sin(math.radians(self.angle_deg))
        cx, cy = self.centre
        tx = cx + self.dx - (c * cx - s * cy)
        ty = cy + self.dy - (s * cx + c * cy)
        k = self.factor
        return [[k * c, -k * s, 0.0, tx], [k * s, k * c, 0.0, ty], [0.0, 0.0, k, 0.0], [0.0, 0.0, 0.0, 1.0]]

    def describe(self) -> str:
        """In plain words, for the confirmation."""
        u = self.unit
        move = math.hypot(self.dx, self.dy)
        worst = max(self.residuals.values()) if self.residuals else 0.0
        text = f"Moves the scan {move:.2f} {u} ({self.dx:+.2f} {u} east, {self.dy:+.2f} {u} north)"
        if self.pairs > 1:
            text += f" and turns it {self.angle_deg:+.3f}° about the middle of the S points"
            text += f". The {self.pairs} pairs agree within {worst:.2f} {u}"
        else:
            text += " (one pair: moved only, not turned)"
        return text + ". Heights are left as they are."


def _points(path: str, wanted_wkt: str):
    """{'S1': (x, y), 'D1': ...} from a point layer file, in the coordinate system wanted_wkt."""
    from osgeo import ogr, osr

    ds = ogr.Open(str(path))
    if ds is None:
        raise AdjustFailed(f"{Path(path).name} can't be opened as a point layer.")
    lyr = ds.GetLayer(0)
    srs = lyr.GetSpatialRef()
    tr = None
    if srs is not None and wanted_wkt:
        dst = osr.SpatialReference()
        dst.ImportFromWkt(wanted_wkt)
        for s in (srs, dst):
            s.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
        if not srs.IsSame(dst):
            tr = osr.CoordinateTransformation(srs, dst)
    defn = lyr.GetLayerDefn()
    names = {
        defn.GetFieldDefn(i).GetName().lower(): defn.GetFieldDefn(i).GetName() for i in range(defn.GetFieldCount())
    }
    if "type" not in names:
        raise AdjustFailed(f"{Path(path).name} has no field named Type (S1, D1, S2, D2 …).")
    pts = {}
    for f in lyr:
        typ = str(f.GetField(names["type"]) or "").strip().upper()
        g = f.GetGeometryRef()
        if not typ or g is None:
            continue
        g = g.Clone()
        if tr is not None:
            g.Transform(tr)
        pts[typ] = (g.GetX(), g.GetY())
    return pts


UNIT_FACTORS = (3937 / 1200, 1200 / 3937)  # metres to feet, feet to metres


def _other_unit(s: list, d: list) -> float:
    """3.28 (or 0.305) when every pair of S points is that many times too close (too far) compared with their D
    points: the scan is in metres and the map in feet (or the other way round). Else 1."""
    ratios = [
        math.dist(d[i], d[j]) / math.dist(s[i], s[j])
        for i in range(len(s))
        for j in range(i + 1, len(s))
        if math.dist(s[i], s[j]) > 0
    ]
    for f in UNIT_FACTORS:
        if ratios and all(abs(r / f - 1) < 0.05 for r in ratios):
            return f
    return 1.0


def fit(path: str, cloud_wkt: str, unit: str = "ft", raw: bool = False) -> Fit:
    """The rigid fit from the S/D pairs in the layer file at path, in the cloud's coordinate system. raw: the scan
    may still be in another unit (a scanner's metres): two pairs or more show it, and it is converted."""
    pts = _points(path, cloud_wkt)
    nums = sorted({k[1:] for k in pts if k[:1] in "SD" and k[1:].isdigit()}, key=int)
    pairs = [n for n in nums if f"S{n}" in pts and f"D{n}" in pts]
    warnings = [f"S{n} or D{n} has no partner, so it isn't used." for n in nums if n not in pairs]
    if not pairs:
        raise AdjustFailed(
            f"{Path(path).name} has no S and D pairs (Type = S1 and D1, S2 and D2 …), so nothing can be moved."
        )
    s = [pts[f"S{n}"] for n in pairs]
    d = [pts[f"D{n}"] for n in pairs]
    k = len(pairs)
    factor = _other_unit(s, d) if raw else 1.0
    s0 = s
    s = [(p[0] * factor, p[1] * factor) for p in s]
    sx, sy = sum(p[0] for p in s) / k, sum(p[1] for p in s) / k
    dx_, dy_ = sum(p[0] for p in d) / k, sum(p[1] for p in d) / k
    angle = 0.0
    if k > 1:
        a = sum((p[0] - sx) * (q[0] - dx_) + (p[1] - sy) * (q[1] - dy_) for p, q in zip(s, d, strict=True))
        b = sum((p[0] - sx) * (q[1] - dy_) - (p[1] - sy) * (q[0] - dx_) for p, q in zip(s, d, strict=True))
        angle = math.degrees(math.atan2(b, a))
    out = Fit(angle, dx_ - sx, dy_ - sy, {}, k, unit, warnings, (sx, sy), factor)
    m = out.matrix
    for n, p, q in zip(pairs, s0, d, strict=True):
        x = m[0][0] * p[0] + m[0][1] * p[1] + m[0][3]
        y = m[1][0] * p[0] + m[1][1] * p[1] + m[1][3]
        out.residuals[int(n)] = math.hypot(x - q[0], y - q[1])
    if k > 1:  # the same two spots should be as far apart on the scan as on the map
        for i in range(k):
            for j in range(i + 1, k):
                ds_ = math.dist(s[i], s[j])
                dd = math.dist(d[i], d[j])
                if abs(ds_ - dd) > max(1.0, 0.02 * dd):
                    out.warnings.append(
                        f"Pairs {pairs[i]} and {pairs[j]} disagree: {ds_:.1f} {unit} apart on the scan, {dd:.1f} "
                        f"{unit} on the map. Check that S{pairs[i]} and D{pairs[i]} are the same spot."
                    )
    if abs(angle) > 5:
        out.warnings.append(f"It turns the scan {angle:+.1f}°: more than a final nudge. Check the pairs.")
    return out


@dataclass
class HeightFit:
    """The shear to the airborne ground: a correction surface (a GeoTIFF in the cloud's coordinate system) added
    to every point's height."""

    raster: str
    spacing: float
    unit: str
    low: float  # the correction's range over the scan's ground (5th and 95th percentile)
    high: float
    middle: float
    before: float  # the share of held-out ground cells within the tolerance, before and after
    after: float
    tolerance: float
    cells: int
    warnings: list = field(default_factory=list)

    def describe(self) -> str:
        u = self.unit
        return (
            f"Moves the scan's heights onto the airborne ground: {self.middle:+.2f} {u} in the middle "
            f"({self.low:+.2f} to {self.high:+.2f} {u} across it), following what is wider than "
            f"{self.spacing:g} {u}. "
            f"On ground it wasn't worked out from, {100 * self.before:.0f}% of cells were within "
            f"{self.tolerance:g} {u} of the airborne ground; after it, {100 * self.after:.0f}%. Nothing moves "
            "sideways."
        )


def _soft(values, mask, sigma):
    """A soft average of values where mask, spread smoothly (normalised Gaussian), NaN where nothing is near."""
    from scipy import ndimage

    w = ndimage.gaussian_filter(mask.astype(float), sigma, mode="constant")
    v = ndimage.gaussian_filter(np.where(mask, values, 0.0), sigma, mode="constant")
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(w > 1e-3, v / w, np.nan), w


def height_fit(ground_work: str, out_tif: str, spacing: float, tolerance: float, unit: str = "ft") -> HeightFit:
    """The correction surface from the last run's grids in ground_work (the run's working folder): the airborne
    ground minus the scan's, where both have dense ground, softened to what is wider than spacing (in the cloud's
    units), written to out_tif. Raises AdjustFailed in plain words when it can't be worked out."""
    from .grids import Grid

    gw = Path(ground_work)
    need = ["scan_ground_mean.tif", "scan_ground_count.tif", "state_ground_mean.tif", "state_ground_count.tif"]
    if not all((gw / n).is_file() for n in need):
        raise AdjustFailed(
            "The ground of the last run isn't there (run first, with an airborne scan and the ground scan), so "
            "there is nothing to shear the scan onto."
        )
    sm, sc = Grid.read(gw / need[0]), Grid.read(gw / need[1])
    am, ac = Grid.read(gw / need[2], expect=sm.spec), Grid.read(gw / need[3], expect=sm.spec)
    both = (np.nan_to_num(sc.values) >= 2) & (np.nan_to_num(ac.values) >= 2) & sm.filled & am.filled
    if both.sum() < 100:
        raise AdjustFailed(
            f"The scan and the airborne scan share ground in only {int(both.sum())} cells, too few to shear on."
        )
    d = np.where(both, am.values - sm.values, np.nan)
    med = float(np.nanmedian(d))
    mad = float(np.nanmedian(np.abs(d - med))) * 1.4826
    keep = both & (np.abs(d - med) <= max(4 * mad, 3 * tolerance))  # bushes taken for ground, a stray patch
    cell = sm.spec.cell
    sigma = max(1.0, spacing / 2 / cell)
    block = max(2, int(round(spacing / cell)))
    yy, xx = np.indices(d.shape)
    half = ((yy // block + xx // block) % 2) == 0
    test_surf, _ = _soft(d, keep & half, sigma)
    held = keep & ~half & np.isfinite(test_surf)
    if held.sum() < 50:
        held = keep & np.isfinite(test_surf)
    before = float((np.abs(d[held]) <= tolerance).mean()) if held.any() else 0.0
    after = float((np.abs(d[held] - test_surf[held]) <= tolerance).mean()) if held.any() else 0.0
    surf, _w = _soft(d, keep, sigma)
    wide, _ = _soft(d, keep, sigma * 4)  # far from the scan's own ground: the broad level, then the middle
    surf = np.where(np.isfinite(surf), surf, np.where(np.isfinite(wide), wide, med))
    Grid(sm.spec, surf).write(out_tif, f"Height correction (airborne ground minus the scan's), {unit}")
    on = surf[keep]
    out = HeightFit(
        str(out_tif),
        spacing,
        unit,
        float(np.percentile(on, 5)),
        float(np.percentile(on, 95)),
        float(np.median(on)),
        before,
        after,
        tolerance,
        int(keep.sum()),
    )
    if after < before:
        out.warnings.append(
            "On ground it wasn't worked out from, it makes the heights agree less well, not better: the scan's "
            "ground may be newer than the airborne scan's (regraded since), or the difference is too fine for this "
            "spacing. Try a smaller spacing, or leave the scan as it is."
        )
    return out


def compose(matrices: list) -> list:
    """One matrix that does each in turn (the first first)."""
    out = [[1.0 if i == j else 0.0 for j in range(4)] for i in range(4)]
    for m in matrices:
        out = [[sum(m[i][k] * out[k][j] for k in range(4)) for j in range(4)] for i in range(4)]
    return out


def matrix_text(m: list) -> str:
    """PDAL's filters.transformation matrix: 16 numbers, row by row."""
    return " ".join(repr(float(v)) for row in m for v in row)


def cloud_pipeline(src: str, dst: str, m: list) -> list:
    """Every point moved by m; everything else in the file (its dimensions, scale, CRS) kept. The offset is worked out
    anew: a scan moved a million feet from its own 0, 0 may not fit the file's whole numbers with the old one."""
    out = {"type": "writers.las", "filename": str(dst), "forward": "all", "extra_dims": "all", "compression": True}
    return [
        {"type": "readers.las", "filename": str(src)},
        {"type": "filters.transformation", "matrix": matrix_text(m)},
        {**out, "offset_x": "auto", "offset_y": "auto", "offset_z": "auto"},
    ]


def _cells(x, y, cell):
    """One whole number for each point's cell."""
    return np.floor(x / cell).astype(np.int64) * 10_000_000 + np.floor(y / cell).astype(np.int64)


def height_offset(scan: dict, ground: dict, units) -> dict:
    """How far up a scan placed only in plan must go to stand on the airborne ground: {"up", "cells", "agree"}.
    In each 3 ft cell with airborne ground, the scan's lowest surface against it; the commonest difference, then the
    middle of the differences near it (brush and car tops are a minority), as the scan engine does for recordings
    (ties_height). agree: the share of cells within 1.5 ft of it."""
    from .pipelines import FT

    cell, f = units.to_crs(3 * FT), units.z_to_crs(FT)
    none = {"up": None, "cells": 0, "agree": 0.0}
    if not len(scan["X"]) or not len(ground["X"]):
        return none
    gk, gi = np.unique(_cells(ground["X"], ground["Y"], cell), return_inverse=True)
    gz = np.bincount(gi, ground["Z"]) / np.bincount(gi)
    k = _cells(scan["X"], scan["Y"], cell)
    at = np.minimum(np.searchsorted(gk, k), len(gk) - 1)
    ok = gk[at] == k
    k, z, at = k[ok], scan["Z"][ok], at[ok]
    if not len(k):
        return none
    order = np.lexsort((z, k))
    k, z, at = k[order], z[order], at[order]
    start = np.flatnonzero(np.r_[True, k[1:] != k[:-1]])
    n = np.diff(np.r_[start, len(k)])
    low = z[start + (0.05 * n).astype(int)]  # (the very lowest are strays)
    near = (z >= np.repeat(low, n)) & (z <= np.repeat(low, n) + 0.4 * f)
    which = np.repeat(np.arange(len(start)), n)
    surf = np.bincount(which[near], z[near], len(start)) / np.maximum(
        np.bincount(which[near], minlength=len(start)), 1
    )
    d, w = (gz[at[start]] - surf)[n >= 5], n[n >= 5]
    if not len(d):
        return none
    bins = np.round(d / (0.25 * f)).astype(np.int64)
    vals, which = np.unique(bins, return_inverse=True)
    count = np.bincount(which, w)  # (by points: where the scan is densest, round the buildings, counts most)
    close = np.abs(d - vals[count.argmax()] * 0.25 * f) <= 1.5 * f
    return {"up": float(np.median(d[close])), "cells": int(len(d)), "agree": float(close.mean())}


# fewer places, or fewer of them agreeing, and the scan isn't where its points say; under GOOD_AGREE its height drifts
# along the walk (Fen's Woodland barn: two levels 5 ft apart, 946 ft up as the scan engine also found)
MIN_CELLS, MIN_AGREE, GOOD_AGREE = 200, 0.2, 0.6
HEIGHT_RULES = 2


def _height_from(path: str, placed: str, airborne: str, runner, report) -> float | None:
    """The height to add to a scan that was in its own coordinates before its transform points placed it (None when it
    was on the site already: its heights are its own)."""
    from . import checks
    from .lasheader import read_header
    from .units import crs_units

    h, a, now = read_header(path), read_header(airborne), read_header(placed)
    if not checks.apart(h, a):
        return None
    if checks.apart(now, a):
        report.stop(
            checks.off_site(now, [a]).split(" Select it")[0]
            + f" That is after its transform points moved it: check that the D points of {h.name} are on the site."
        )
    units = crs_units(a.wkt, a.name)
    ground = ground_under(airborne, now, runner, units, Path(placed).parent)
    scan = runner.read(placed, [], step=max(1, now.point_count // 6_000_000))
    got = height_offset(scan, ground, units)
    v = units.vertical.short
    if got["up"] is None or got["cells"] < MIN_CELLS or got["agree"] < MIN_AGREE:
        report.stop(
            f"{h.name} was placed by its transform points, but its height couldn't be worked out from the airborne "
            f"ground ({got['cells']:,} places compared, {100 * got['agree']:.0f}% of them agreeing within 1.5 ft). "
            "Check that each S and D pair is the same spot."
        )
    report.info(
        f"{h.name} had its own heights (from where the walk began): raised {got['up']:+,.2f} {v} onto the airborne "
        f"scan's ground ({got['cells']:,} places compared, {100 * got['agree']:.0f}% within 1.5 ft). Nothing tilted."
    )
    if got["agree"] < GOOD_AGREE:
        report.warn(
            f"{h.name}'s height drifts along its walk: raised as one piece, only {100 * got['agree']:.0f}% of it is "
            "within 1.5 ft of the airborne ground. If you have its Raven recording, add that (its folder) instead of "
            "this file: the scan engine corrects the drift along the walk."
        )
    return got["up"]


def ground_under(airborne: str, scan, runner, units, work) -> dict:
    """The airborne scan's ground points under a scan (its header): its own, or found there when it came without
    its ground marked."""
    box = [f"{ax}[{scan.mins[i]:.3f}:{scan.maxs[i]:.3f}]" for i, ax in enumerate("XY")]
    got = runner.read(airborne, ["Classification[2:2]", *box])
    if len(got["X"]) >= MIN_CELLS:
        return got
    from . import pipelines

    (x0, y0), (x1, y1), pad = scan.mins[:2], scan.maxs[:2], units.to_crs(20.0)
    x0, y0, x1, y1 = x0 - pad, y0 - pad, x1 + pad, y1 + pad
    crop = f"POLYGON (({x0} {y0}, {x1} {y0}, {x1} {y1}, {x0} {y1}, {x0} {y0}))"
    dst = str(Path(work) / f"{Path(scan.path).stem}_airborne_ground.laz")
    runner.prepare(str(airborne), dst, units, pipelines.STATE_SMRF, pipelines.CleanSettings(), False, crop)
    return runner.read(dst, ["Classification[2:2]", *box])


FAR_M = 6.0  # (20 ft) heights further than this from the airborne ground are in another system, as in checks


def settled_heights(path: str, airborne: str, out_dir, runner, report) -> str:
    """A ground scan that stands on the site but whose heights are in another unit or system, in a copy that stands
    on the airborne ground: metres turned into feet (or back), or the whole scan raised by one offset (heights from
    the ellipsoid, or from where the walk began). One within 20 ft is used as it is, and so is one nothing fits: the
    run then stops and says so."""
    from . import checks
    from .lasheader import fingerprint, read_header
    from .units import crs_units

    h, a = read_header(path), read_header(airborne)
    if checks.apart(h, a) or not h.point_count:
        return path
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    stem = Path(path).name.split(".copc.")[0]
    stem = stem[:-4] if stem.lower().endswith((".laz", ".las")) else stem
    dst, stamp = out / f"{stem}_heights.laz", out / f"{stem}_heights.key.json"
    key = json.dumps([fingerprint(path), fingerprint(airborne), HEIGHT_RULES])
    try:
        rec = json.loads(stamp.read_text())
    except (OSError, ValueError):
        rec = {}
    if not isinstance(rec, dict) or rec.get("key") != key or (rec.get("said") and not dst.exists()):
        units = crs_units(a.wkt, a.name)
        v, far = units.vertical.short, units.z_to_crs(FAR_M)
        ground = ground_under(airborne, h, runner, units, out)
        scan = runner.read(path, [], step=max(1, h.point_count // 4_000_000))
        tried = {f: height_offset(dict(scan, Z=scan["Z"] * f), ground, units) for f in (1.0, *UNIT_FACTORS)}

        def fits(g):
            return g["up"] is not None and g["cells"] >= MIN_CELLS and g["agree"] >= MIN_AGREE

        own, said, m = tried[1.0], "", None
        if own["up"] is not None and abs(own["up"]) > far:
            other = [f for f in UNIT_FACTORS if fits(tried[f]) and abs(tried[f]["up"]) <= far]
            other = [f for f in other if tried[f]["agree"] >= own["agree"] - 0.05]
            if other:
                f = other[0]
                was, now = ("metres", "feet") if f > 1 else ("feet", "metres")
                m = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, f, 0], [0, 0, 0, 1]]
                said = (
                    f"{h.name}'s heights were in {was}, though its positions are in {units.horizontal.plural}: they "
                    f"were converted into {now} in a copy, which agrees with the airborne ground"
                )
            elif fits(own):
                m = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, own["up"]], [0, 0, 0, 1]]
                said = (
                    f"{h.name}'s heights are in another system (GPS heights above the ellipsoid, or heights of its "
                    f"own): the whole scan was moved {own['up']:+,.2f} {v} onto the airborne ground, in a copy "
                    f"({own['cells']:,} places compared, {100 * own['agree']:.0f}% within 1.5 ft). Nothing tilted"
                )
        if m:
            runner.transform(str(path), str(dst), m)
        rec = {"key": key, "said": said}
        stamp.write_text(json.dumps(rec))
    if not rec["said"]:
        return path
    report.warn(rec["said"] + f". Check it in a section ({dst.name}); the original is unchanged.")
    return str(dst)


def placed_copy(path: str, points: str, out_dir, runner, report, airborne: str | None = None) -> str:
    """A ground scan that is a point cloud file, moved by its transform points (Fen's Mac, 261218: they could be given
    only to a recording). The S points are picked on the scan as it is shown in QGIS, the D points where those spots
    really are. A moved copy is written once in out_dir (<name>_placed.laz), again only when the scan or the points
    change; the original is never changed. Points that can't be used stop the run, said plainly.

    airborne: the airborne scan. A scan that was nowhere near it (in the scanner's own coordinates) has heights of its
    own too, and the D points carry none, so its height comes from the airborne ground (Fen 261219, Woodland)."""
    import hashlib

    from .lasheader import fingerprint, read_header
    from .units import crs_units

    h = read_header(path)
    try:
        f = fit(points, h.wkt, crs_units(h.wkt, h.name).horizontal.short, raw=True)
    except AdjustFailed as e:
        report.stop(f"The transform points for {h.name}: {e}")
    stem = Path(path).name
    for ext in (".copc.laz", ".laz", ".las"):
        if stem.lower().endswith(ext):
            stem = stem[: -len(ext)]
            break
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    dst, stamp = out / f"{stem}_placed.laz", out / f"{stem}_placed.key.json"
    key = json.dumps([fingerprint(path), hashlib.sha256(Path(points).read_bytes()).hexdigest(), f.matrix])
    air = [fingerprint(airborne), HEIGHT_RULES] if airborne else None
    rec = {}
    if dst.exists() and stamp.exists():
        try:
            rec = json.loads(stamp.read_text())
        except ValueError:
            rec = {}  # its record can't be read: moved again
    if not isinstance(rec, dict) or rec.get("key") != key or rec.get("airborne") != air:
        stamp.unlink(missing_ok=True)
        runner.transform(str(path), str(dst), f.matrix)
        said = len(report.lines)
        up = _height_from(path, str(dst), airborne, runner, report) if airborne else None
        if up is not None:
            m = [list(r) for r in f.matrix]
            m[2][3] += up
            runner.transform(str(path), str(dst), m)
        rec = {"key": key, "airborne": air, "said": report.lines[said:]}
        stamp.write_text(json.dumps(rec))
    else:
        for kind, t in rec.get("said", []):
            (report.warn if kind == "warning" else report.info)(t)
    raised = bool(rec.get("said"))  # placed from its own 0, 0: a big turn and a new height are expected
    moved = f.describe().replace(" Heights are left as they are.", "") if raised else f.describe()
    report.info(
        f"{h.name} was moved by its transform points ({Path(points).name}): {moved} Written as {dst.name}; "
        "the original is unchanged."
    )
    if f.factor != 1.0:
        size, was, now = (
            (f"{f.factor:.2f}", "metres", "feet") if f.factor > 1 else (f"{f.factor:.3f}", "feet", "metres")
        )
        report.info(
            f"{h.name} was still in {was}: its S points are exactly {size} times as far apart on the map. It was "
            f"converted into {now} (a change of unit, not a fit)."
        )
    for w in f.warnings:
        if raised and "more than a final nudge" in w:
            continue
        report.warn(f"{h.name}'s transform points: {w}")
    return str(dst)


def height_stages(raster: str) -> list:
    """Every point up or down by the correction surface where it stands (kept in HeightShift)."""
    return [
        {"type": "filters.colorization", "raster": str(raster), "dimensions": "HeightShift:1:1.0"},
        {"type": "filters.assign", "value": "Z = Z + HeightShift"},
    ]


def steps_pipeline(src: str, dst: str, steps: list) -> list:
    """The recorded adjustments in order (each a matrix or a height surface); everything else in the file kept."""
    stages = [{"type": "readers.las", "filename": str(src)}]
    for st in steps:
        if "heights" in st:
            stages += height_stages(st["heights"])
        else:
            stages.append({"type": "filters.transformation", "matrix": matrix_text(st["matrix"])})
    stages.append(
        {"type": "writers.las", "filename": str(dst), "forward": "all", "extra_dims": "all", "compression": True}
    )
    return stages


def move_vectors(src: str, dst: str, m: list):
    """A copy of a vector file (the walking paths) with every vertex moved by m."""
    from osgeo import ogr

    drv = ogr.GetDriverByName("GPKG")
    if os.path.exists(dst):
        drv.DeleteDataSource(dst)
    out = drv.CopyDataSource(ogr.Open(str(src)), str(dst))

    def move(g):
        for i in range(g.GetGeometryCount()):
            move(g.GetGeometryRef(i))
        for i in range(g.GetPointCount()):
            x, y, z = g.GetX(i), g.GetY(i), g.GetZ(i)
            nx = m[0][0] * x + m[0][1] * y + m[0][3]
            ny = m[1][0] * x + m[1][1] * y + m[1][3]
            if g.GetCoordinateDimension() == 3:
                g.SetPoint(i, nx, ny, z)
            else:
                g.SetPoint_2D(i, nx, ny)

    for li in range(out.GetLayerCount()):
        lyr = out.GetLayer(li)
        lyr.StartTransaction()
        for f in lyr:
            g = f.GetGeometryRef()
            if g is not None:
                g = g.Clone()
                move(g)
                f.SetGeometry(g)
                lyr.SetFeature(f)
        lyr.CommitTransaction()
    out = None


def files(folder: str, name: str) -> list:
    """The finished files that are moved, as they are in the scans' folder."""
    top = Path(folder)
    out = [top / f"{name}_scan_paths.gpkg"]
    for root in (top / "backend", top):  # (backend/ since contract 6.0, Fen 261220; on top before)
        out += [root / f"{name}_scan_unclassified.laz", root / f"{name}_scan_smoothed_unclassified.laz"]
        out += [root / f"{name}_scans.laz", root / f"{name}_scans_smoothed.laz"]  # (named so until 0.8.3)
        out += sorted((root / "scans").glob("*.laz"))
    return [p for p in out if p.is_file()]


def _record(work: Path) -> dict:
    try:
        return json.loads((work / RECORD).read_text())
    except (OSError, ValueError):
        return {"adjustments": [], "files": {}}


def _stamp(p: Path) -> list:
    st = p.stat()  # a rebuild links the working copy back in: another file, even when size and time match
    return [st.st_size, st.st_mtime_ns, st.st_ino]


def _write(pdal, src: Path, steps: list, dst: Path | None = None):
    """src with the adjustments (steps: [{"matrix": m} | {"heights": tif}]), written to dst (default: src
    itself, swapped in so a hard link elsewhere keeps the old). The walking paths only move in plan."""
    dst = dst or src
    part = dst.with_name(dst.name + ".part" + dst.suffix)
    if src.suffix.lower() == ".gpkg":
        ms = [st["matrix"] for st in steps if "matrix" in st]
        if not ms:
            return
        move_vectors(str(src), str(part), compose(ms))
    else:
        pdal.run(steps_pipeline(str(src), str(part), steps), label=f"Moving {src.name}")
    replace(part, dst)


def _step(a: dict) -> dict:
    return {"heights": a["heights"]} if a.get("heights") else {"matrix": a["matrix"]}


def _keep_before(work: Path, folder: Path, targets: list):
    """The files as they are now, linked (not copied) into working/before_adjust, for Undo."""
    before = work / BEFORE
    if before.exists():
        shutil.rmtree(before)
    for p in targets:
        q = before / p.relative_to(folder)
        q.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.link(p, q)
        except OSError:
            shutil.copy2(p, q)


def apply(pdal, folder: str, work: str, name: str, f, points: str) -> list:
    """Move the finished ground scans and paths by the fit (a Fit, or a HeightFit: the shear to the airborne
    ground); record it. Returns the files moved."""
    folder_, work_ = Path(folder), Path(work)
    targets = files(folder, name)
    if not targets:
        raise AdjustFailed(f"There is no finished ground scan in {folder} to adjust yet: run first.")
    rec = _record(work_)
    if not rec["adjustments"]:
        _keep_before(work_, folder_, targets)
    if isinstance(f, HeightFit):  # the surface is kept with the record (the working copy is replaced next time)
        keep = work_ / f"heights_{len(rec['adjustments']) + 1}.tif"
        work_.mkdir(parents=True, exist_ok=True)
        if Path(f.raster).resolve() != keep.resolve():
            shutil.copy2(f.raster, keep)
        entry = {"heights": str(keep)}
    else:
        entry = {"matrix": f.matrix}
    for p in targets:
        _write(pdal, p, [entry])
    rec["adjustments"].append(
        {"points": str(points), **entry, "said": f.describe(), "when": time.strftime("%Y-%m-%d %H:%M")}
    )
    rec["files"] = {str(p.relative_to(folder_)): _stamp(p) for p in targets}
    work_.mkdir(parents=True, exist_ok=True)
    (work_ / RECORD).write_text(json.dumps(rec, indent=1))
    return targets


def needs_again(folder: str, work: str, name: str) -> bool:
    """Were adjustments recorded, and are the finished files no longer the adjusted ones (a rebuild
    delivered them again)?"""
    rec = _record(Path(work))
    if not rec["adjustments"]:
        return False
    now = {str(p.relative_to(folder)): _stamp(p) for p in files(folder, name)}
    return any(now.get(k) != v for k, v in rec["files"].items()) or any(k not in rec["files"] for k in now)


def apply_again(pdal, folder: str, work: str, name: str) -> int:
    """After a rebuild: the recorded adjustments, all at once, on the freshly delivered files. Returns how many."""
    folder_, work_ = Path(folder), Path(work)
    rec = _record(work_)
    targets = files(folder, name)
    _keep_before(work_, folder_, targets)
    steps = [_step(a) for a in rec["adjustments"]]
    for p in targets:
        _write(pdal, p, steps)
    rec["files"] = {str(p.relative_to(folder_)): _stamp(p) for p in targets}
    (work_ / RECORD).write_text(json.dumps(rec, indent=1))
    return len(rec["adjustments"])


def undo(folder: str, work: str) -> int:
    """Every adjustment taken back: the files as they were before the first. Returns how many files."""
    folder_, work_ = Path(folder), Path(work)
    before = work_ / BEFORE
    if not before.is_dir():
        raise AdjustFailed(
            "The files from before the adjustment aren't kept any more (the working files were cleared), "
            "so it can't be undone. Run New builds the scans again."
        )
    n = 0
    for q in before.rglob("*"):
        if q.is_file():
            p = folder_ / q.relative_to(before)
            p.parent.mkdir(parents=True, exist_ok=True)
            part = p.with_name(p.name + ".part")
            try:
                os.link(q, part)
            except OSError:
                shutil.copy2(q, part)
            replace(part, p)
            n += 1
    shutil.rmtree(before)
    (work_ / RECORD).unlink(missing_ok=True)
    return n


def adjusted(work: str) -> list:
    """The adjustments recorded (what each said), for the panel."""
    return [a.get("said", "") for a in _record(Path(work))["adjustments"]]
