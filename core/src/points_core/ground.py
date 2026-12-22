"""Step 1: the blended ground surface (DESIGN §4).

The ground is found in each scan separately (PDAL's SMRF, `pipelines.clean_and_ground`) and
gridded on one shared grid. Then:

1. the airborne scan's ground, with its gaps filled from their neighbours;
2. the ground-based scan's ground where it is dense (small holes in it, such as at a trunk's foot,
   filled first so they don't count as edges);
3. across a transition band inward from the edge of the dense area, a weight that falls smoothly
   from 1 to 0 blends scan ground into state ground;
4. where both are dense and differ by more than the tolerance, the cell is flagged, not averaged.

`blend` is the calculation (plain function, tested on made-up grids); `GroundJob` runs the whole
step on files, caching each costly part by what it was made from.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

import numpy as np

from . import __version__, checks, names, pipelines
from . import rasterops as ro
from .grids import Grid, GridSpec, distance_to, fill_gaps, sieve, smoothstep
from .lasheader import LasHeader, fingerprint, read_header
from .layout import DETAILS, WORKING  # (in backend/ since 0.8.8)
from .progress import Progress
from .report import Report
from .runner import PdalRunner  # noqa: F401 (also imported from here by the plugin)
from .steps import PDAL_STEP, Steps, code
from .units import CrsUnits, crs_units

FT = pipelines.FT


MIN_GROUND = 0.002  # an airborne scan with less of it marked as ground than this wasn't really classified


@dataclass(frozen=True)
class GroundSettings:
    """Step 1 settings. Lengths in metres here; used in the CRS's units (defaults are round
    numbers of feet)."""

    cell_m: float = 1 * FT  # grid cell
    band_m: float = 15 * FT  # transition band, inward from the edge of the scan's dense ground
    tolerance_m: float = 1 * FT  # flag cells where the two grounds differ by more
    min_scan_points: int = 2  # ground points (within ~0.7 cell) for a scan cell to count as dense
    # Gaps the scan surrounds up to this wide (under shrubs, at trunks) are filled from the scan, not
    # treated as edges. 3 ft left dozens of faded patches on RDG's sample; 20 ft keeps only buildings.
    scan_hole_m: float = 20 * FT
    state_fill_m: float = 30 * FT  # gaps in the airborne scan's ground filled up to this far
    state_smrf: pipelines.SmrfPreset = pipelines.STATE_SMRF
    scan_smrf: pipelines.SmrfPreset = pipelines.SCAN_SMRF
    clean: pipelines.CleanSettings = field(default_factory=pipelines.CleanSettings)
    trust_state_ground: bool = True  # a airborne scan comes with its ground found (Fen 2026-12-06): use it

    def in_crs(self, units: CrsUnits) -> dict:
        """The lengths in the CRS's units, for the calculation and the report."""
        return {
            "cell": round(units.to_crs(self.cell_m), 4),
            "band": round(units.to_crs(self.band_m), 4),
            "tolerance": round(units.z_to_crs(self.tolerance_m), 4),
            "scan_hole": round(units.to_crs(self.scan_hole_m), 4),
            "state_fill": round(units.to_crs(self.state_fill_m), 4),
            "min_scan_points": self.min_scan_points,
        }

    def as_dict(self) -> dict:
        """Everything, for the run's record and cache keys."""
        return asdict(self)


@dataclass
class Blend:
    """The result of `blend`: the ground, the scan's weight, flags, and figures for the report."""

    ground: Grid
    weight: Grid  # 1 = scan ground, 0 = state ground
    flags: Grid  # 1 = both dense and they disagree by more than the tolerance; 0 = checked, agree
    stats: dict
    air: Grid | None = None  # the airborne scan's ground as it went into the blend (gaps filled)


def joined_ground(mean: Grid, count: Grid, min_points: int) -> tuple:
    """A ground scan's ground without the pieces cut off from where it was walked: far specks, mostly treetops and
    distant hits taken for ground (they stood 10 to 30 ft off on Woodland's House, 261219). Pieces at least a quarter
    the size of the largest stay: another scan of the same site may stand apart from the first."""
    seen = (np.nan_to_num(count.values, nan=0.0) >= min_points) & mean.filled
    lab, n = ro.label(ro.dilate(seen, 1))
    if n:
        size = np.bincount(lab[seen], minlength=n + 1)
        size[0] = 0
        seen &= size[lab] >= 0.25 * size.max()
    return tuple(Grid(mean.spec, np.where(seen, g.values, np.nan)) for g in (mean, count))


def blend(
    state_mean: Grid,
    state_count: Grid,
    scan_mean: Grid | None,
    scan_count: Grid | None,
    cell_settings: dict,
) -> Blend:
    """Blend the scan's ground into the airborne scan's ground (see the module's description).

    cell_settings are the lengths in the CRS's units (`GroundSettings.in_crs`)."""
    spec = state_mean.spec
    s = cell_settings
    state_has = np.nan_to_num(state_count.values, nan=0.0) >= 1
    state_obs = np.where(state_has, state_mean.values, np.nan)
    state_surf = fill_gaps(Grid(spec, state_obs), s["state_fill"]).values

    weight = np.zeros(spec.shape)
    flags = np.full(spec.shape, np.nan)
    ground = state_surf.copy()
    stats = {"cells": int(np.prod(spec.shape)), "cell": spec.cell}
    if scan_mean is not None:
        scan_dense = (np.nan_to_num(scan_count.values, nan=0.0) >= s["min_scan_points"]) & scan_mean.filled
        scan_obs = np.where(scan_dense, scan_mean.values, np.nan)
        # Gaps it surrounds (under a shrub, at a trunk) closed, so they are not edges of the scan's
        # ground; small specks of dense ground off on their own dropped (GDAL's sieve).
        hole_cells = max(1, int(round((s["scan_hole"] / spec.cell) ** 2)))
        support = sieve(scan_dense, spec, hole_cells)
        scan_surf = fill_gaps(Grid(spec, scan_obs), s["scan_hole"]).values
        support &= np.isfinite(scan_surf)
        holes_filled = support & ~scan_dense
        d = distance_to(~support, spec)
        weight = np.where(support, smoothstep(d / max(s["band"], spec.cell)), 0.0)
        use = support & np.isfinite(scan_surf)
        both = np.isfinite(state_surf) & use
        ground = np.where(both, weight * scan_surf + (1 - weight) * state_surf, state_surf)
        only_scan = use & ~np.isfinite(state_surf)
        ground[only_scan] = scan_surf[only_scan]
        compare = scan_dense & state_has
        diff = scan_mean.values - state_obs
        flags = np.where(compare, (np.abs(diff) > s["tolerance"]).astype(float), np.nan)
        n_cmp = int(compare.sum())
        stats.update(
            scan_dense_cells=int(scan_dense.sum()),
            scan_holes_filled=int(holes_filled.sum()),
            scan_full_weight_cells=int((weight >= 0.999).sum()),
            transition_cells=int(((weight > 0.001) & (weight < 0.999)).sum()),
            compared_cells=n_cmp,
            flagged_cells=int(np.nansum(flags)),
            median_difference=float(np.median(diff[compare])) if n_cmp else None,
        )
    stats["no_ground_cells"] = int((~np.isfinite(ground)).sum())
    stats["state_ground_cells"] = int(state_has.sum())
    return Blend(Grid(spec, ground), Grid(spec, weight), Grid(spec, flags), stats, Grid(spec, state_surf))


# ---------------------------------------------------------------------------- running on files


@dataclass
class Scan:
    """One input cloud: its role, file, header and units."""

    role: str  # "state", or "scan1", "scan2" ... for the ground-based scans
    header: LasHeader
    units: CrsUnits

    @property
    def label(self) -> str:
        """How the report names it."""
        if self.role == "state":
            return "the airborne scan"
        return f"the ground-based scan {Path(self.header.path).name}"

    @property
    def smrf_preset(self) -> str:
        """Which SMRF preset its role uses."""
        return "state_smrf" if self.role == "state" else "scan_smrf"


PAST_M = 60 * 0.3048  # how far past the boundary the canopy is looked at: more than a crown reaches (40 ft)


def site_name(path: str) -> str:
    """The name outputs start with: the file's name without extensions or a _copc ending."""
    stem = Path(path).name
    for ext in (".laz", ".las", ".copc"):
        if stem.lower().endswith(ext):
            stem = stem[: -len(ext)]
    for ext in (".copc", "_copc"):
        if stem.lower().endswith(ext):
            stem = stem[: -len(ext)]
    return stem


class GroundJob(Steps):
    """Steps 0 and 1 on files: checks, cleaning, ground per scan, grids, the blend, outputs.

    Costly parts (each scan's cleaning and ground; each grid) are cached in the work folder, keyed
    by the source file's fingerprint and the settings, and skipped when nothing they depend on
    changed (working principle 8)."""

    def __init__(
        self,
        state_path,
        scan_path=None,
        out_dir=None,
        name: str | None = None,
        settings: GroundSettings | None = None,
        runner=None,
        progress=None,
        report: Report | None = None,
        cancelled=None,
        boundary: str | None = None,
        cleaned=(),
    ):
        # no airborne scan (Fen 261219): the ground is the ground scans' own, and nothing checks their heights
        self.alone = not state_path
        self.state_path = str(state_path or "")
        # ground scans whose strays are already out (built by the scan engine): not filtered a second time,
        # which would set aside real points in tree crowns (Fen 261213: decided per scan, no setting)
        self.cleaned = {os.path.realpath(str(c)) for c in cleaned or () if c}
        self.boundary = boundary or None  # a polygon (WKT, the scans' CRS): only points inside it are used
        # one or more ground-based scans (Fen 2026-12-06: a site may have several); taken together
        if scan_path is None or scan_path == "":
            self.scan_paths = []
        elif isinstance(scan_path, list | tuple):
            self.scan_paths = [str(p) for p in scan_path if p]
        else:
            self.scan_paths = [str(scan_path)]
        self.scan_path = self.scan_paths[0] if self.scan_paths else None
        first = self.state_path or (self.scan_paths[0] if self.scan_paths else "")
        self.out_dir = Path(out_dir) if out_dir else Path(first).parent
        self.name = name or site_name(first)
        self.settings = settings or GroundSettings()
        self.runner = runner or PdalRunner()
        self.progress = Progress.of(progress)
        self.report = report or Report()
        self.cancelled = cancelled or (lambda: False)
        # what is made on the way (Fen 261212: apart from the results, in one folder a person can clear)
        self.work = self.out_dir / WORKING
        self.details = self.out_dir / DETAILS  # files that explain the results; nothing reads them back
        self.outputs: dict = {}
        self.reused: list = []  # and which stood from the last run
        self.ran: list = []  # which costly parts actually ran (tests count them)
        # What later steps (SiteJob) build on, set by run():
        self.scans: list = []
        self.units: CrsUnits | None = None
        self.prepared: dict = {}  # "state" / "scan" (all ground-based scans together) -> working copy
        self.parts: dict = {}  # "scan1", "scan2" ... -> each ground-based scan's own working copy
        self.past: str | None = None  # the airborne scan to a little past the boundary's line
        self.heights: dict | None = None  # the scan's ground against the airborne scan's (checks.pair_units)
        self.alignment: list = []  # how the ground-based scans agree with the airborne scan and each other
        self.spec: GridSpec | None = None

    # -------------------------------------------------------------- helpers

    def _past_the_line(self, units) -> str | None:
        """The boundary and PAST_M more all round (WKT), or None without a boundary."""
        if not self.boundary:
            return None
        from osgeo import ogr

        return ogr.CreateGeometryFromWkt(self.boundary).Buffer(units.to_crs(PAST_M)).ExportToWkt()

    def _scan(self, role: str, path: str) -> Scan:
        header = read_header(path)
        units = crs_units(header.wkt, header.name)
        return Scan(role, header, units)

    # -------------------------------------------------------------- the step

    def run(self) -> Blend:
        """Run Steps 0–1. Returns the Blend; outputs are listed in self.outputs."""
        p, rep, st = self.progress, self.report, self.settings
        p(0.0, "Reading the files")
        try:
            scans = [] if self.alone else [self._scan("state", self.state_path)]
            for k, path in enumerate(self.scan_paths, start=1):
                scans.append(self._scan(f"scan{k}", path))
        except (OSError, ValueError) as e:
            rep.stop(str(e))
        if not scans:
            rep.stop("There is no scan to work on.")
        state = scans[0]  # (the airborne scan; without one, the first ground scan stands for the site)
        units = state.units
        if units.unmeasurable():
            rep.stop(
                f"{state.header.name} can't be worked on as it is: {units.unmeasurable()}. Choose the target "
                "coordinate system under Settings (your state plane, or a UTM zone), and the run converts it first."
            )
        rep.info(f"Units: {units.describe()}.")
        if self.boundary:
            from osgeo import ogr

            area = ogr.CreateGeometryFromWkt(self.boundary).GetArea() * units.horizontal.metres**2
            acres = area / 4046.8564224
            rep.info(f"Working inside the boundary you chose ({acres:,.1f} acres); points outside it are left out.")
        else:
            whole = "the ground scans" if self.alone else "the whole airborne scan"
            rep.info(f"Working on {whole} (no boundary chosen).")
        for sc in scans[1:]:
            if not sc.units.same_crs(units):
                rep.stop(
                    f"The two scans are in different coordinate systems ({units.name} and {sc.units.name}). "
                    "Reproject one to match the other first."
                )
            if sc.units.vertical != units.vertical and (sc.units.vertical_declared or units.vertical_declared):
                rep.stop(
                    f"The two scans declare different height units ({units.vertical.plural} and "
                    f"{sc.units.vertical.plural}). Convert one to match the other first."
                )
        others = [] if self.alone else scans[1:]
        away = [m for m in (checks.off_site(sc.header, [state.header]) for sc in others) if m]
        if away:
            rep.stop(" ".join(away))
        cs = st.in_crs(units)
        u = units.horizontal.short
        bounds = [(s.header.mins[0], s.header.mins[1], s.header.maxs[0], s.header.maxs[1]) for s in scans]
        if self.boundary:  # checked before anything is read: a boundary in the wrong place crops to nothing
            from osgeo import ogr

            e = ogr.CreateGeometryFromWkt(self.boundary).GetEnvelope()
            x0, y0 = max(min(b[0] for b in bounds), e[0]), max(min(b[1] for b in bounds), e[2])
            x1, y1 = min(max(b[2] for b in bounds), e[1]), min(max(b[3] for b in bounds), e[3])
            if x1 <= x0 or y1 <= y0:
                bx, by = (e[0] + e[1]) / 2, (e[2] + e[3]) / 2
                sx = (min(b[0] for b in bounds) + max(b[2] for b in bounds)) / 2
                sy = (min(b[1] for b in bounds) + max(b[3] for b in bounds)) / 2
                rep.stop(
                    f"The boundary doesn't overlap the scans: its middle is at {bx:,.0f}, {by:,.0f} and the scans' "
                    f"at {sx:,.0f}, {sy:,.0f} ({units.name}). Check it is the right layer, and that its coordinate "
                    "system is set correctly (Layer Properties, Source)."
                )
            bounds = [(x0, y0, x1, y1)]
        try:
            old = self.out_dir / f"{self.name}_points_work"  # 0.8.0's name: its finished steps are kept
            if old.is_dir() and not self.work.exists():
                self.work.parent.mkdir(parents=True, exist_ok=True)
                old.rename(self.work)
            self.work.mkdir(parents=True, exist_ok=True)
            self.details.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            rep.stop(f"Can't write in {self.out_dir} ({e}). Choose another output folder.")

        # Step 0 + ground: clean and find ground in each scan (the slow part).
        prepared = {}
        n = len(scans)
        for i, sc in enumerate(scans):
            self._stop_if_cancelled()
            part = p.part(0.05 + 0.6 * i / n, 0.05 + 0.6 * (i + 1) / n)
            if sc.role == "state" and st.trust_state_ground:
                where = " inside the boundary" if self.boundary else ""
                part(
                    0.0,
                    f"Reading {sc.label}{where}, keeping its own ground and noise ({sc.header.point_count:,} "
                    "points in the file)",
                )
            else:
                part(0.0, f"Cleaning and finding ground in {sc.label} ({sc.header.point_count:,} points)")
            dst = str(self.work / f"{sc.role}_ground.laz")
            smrf = getattr(st, sc.smrf_preset)
            keep = sc.role == "state" and st.trust_state_ground
            clean = st.clean
            if sc.role != "state" and os.path.realpath(sc.header.path) in self.cleaned:
                clean = replace(st.clean, scan_outliers=False)
                rep.info(
                    f"{sc.label.capitalize()} was built by the scan engine, which has taken its strays out: "
                    "it isn't filtered for strays a second time."
                )

            past = self._past_the_line(units) if sc.role == "state" else None
            wide = str(self.work / "state_past_the_line.laz") if past else None

            def prepare(sc=sc, dst=dst, smrf=smrf, keep=keep, clean=clean, past=past, wide=wide):
                src, crop = sc.header.path, self.boundary
                if (
                    past
                ):  # read once, a little past the line, then cut at it (what is out there only tells trees apart)
                    self.runner.prepare(src, wide, sc.units, smrf, clean, keep, past)
                    src, keep = wide, True
                counts = self.runner.prepare(src, dst, sc.units, smrf, clean, keep, crop)
                return {str(k): v for k, v in counts.items()}

            key = {
                "source": fingerprint(sc.header.path),
                "boundary": self.boundary,
                "smrf": None if keep else asdict(smrf),
                "clean": clean.as_dict(),
                "code": code("pipelines", own=(*PDAL_STEP, "ground")),
            }
            made = [dst, wide] if wide else [dst]
            counts, reused = self._cached(f"{sc.role}_ground", key, made, prepare)
            self.past = wide or self.past
            counts = {int(k): int(v) for k, v in (counts or {}).items()}
            marked = counts.get(pipelines.GROUND, 0)
            if keep and counts and marked < MIN_GROUND * sum(counts.values()):
                few = (
                    f"with only {marked:,} of its points marked as ground" if marked else "without its ground marked"
                )
                rep.warn(
                    f"The airborne scan came {few}, so the ground was found with SMRF instead "
                    "(slower; usually the airborne scan's own ground is used as it is)."
                )
                key["smrf"] = asdict(smrf)
                counts, reused = self._cached(f"{sc.role}_ground", key, made, lambda: prepare(keep=False))
                counts = {int(k): int(v) for k, v in (counts or {}).items()}
            elif keep:
                rep.info("The airborne scan's own ground is used as it is (it comes with the ground found).")
            total = sum(counts.values()) or sc.header.point_count
            noise = counts.get(pipelines.NOISE, 0)
            groundn = counts.get(pipelines.GROUND, 0)
            again = " (kept from the last run: nothing it depends on changed)" if reused else ""
            rep.info(
                f"{sc.label.capitalize()}: {total:,} points; {groundn:,} found to be ground; "
                f"{noise:,} stray points set aside as noise and left out{again}."
            )
            if not counts and sc.role != "state" and read_header(dst).point_count == 0:
                where = "inside the boundary" if self.boundary else "left after cleaning"
                rep.skipped(f"{sc.label.capitalize()} has no points {where}, so it isn't used.")
                continue
            if not counts:
                from .pdaltools import LAST_UNREAD

                seen = f" (PDAL wrote: {LAST_UNREAD[0]})" if LAST_UNREAD else ""
                rep.warn(
                    f"PDAL didn't report class counts for {sc.label}, so the numbers above are incomplete{seen}."
                )
            elif groundn == 0:
                if sc.role == "state":
                    rep.stop("No ground was found in the airborne scan, so heights can't be measured.")
                used = "it isn't used" if self.alone else "only the airborne scan's ground is used"
                rep.skipped(f"No ground was found in {sc.label}; {used}.")
                continue
            prepared[sc.role] = dst
            part.done()

        if not prepared:
            rep.stop("No ground was found in any of the ground scans, so heights can't be measured.")
        # The ground-based scans, taken together as more of the same (Fen 2026-12-06).
        parts = {r: v for r, v in prepared.items() if r != "state"}
        if len(parts) == 1:
            prepared["scan"] = next(iter(parts.values()))
        elif len(parts) > 1:
            self._stop_if_cancelled()
            p(0.64, f"Taking the {len(parts)} ground-based scans together")
            dst = str(self.work / "scan_ground.laz")
            key = {
                "parts": {r: json.loads((self.work / f"{r}_ground.key.json").read_text())["key"] for r in parts},
                "code": code("pipelines", own=(*PDAL_STEP, "ground")),
            }
            self._cached("scan_merged", key, [dst], lambda: self.runner.merge(list(parts.values()), dst))
            prepared["scan"] = dst
            rep.info(f"The {len(parts)} ground-based scans are used together, as one.")
        for r in parts:
            del prepared[r]

        # Grids on one shared grid.
        self._stop_if_cancelled()
        bounds = [(s.header.mins[0], s.header.mins[1], s.header.maxs[0], s.header.maxs[1]) for s in scans]
        if self.boundary:
            from osgeo import ogr

            e = ogr.CreateGeometryFromWkt(self.boundary).GetEnvelope()
            x0, y0 = max(min(b[0] for b in bounds), e[0]), max(min(b[1] for b in bounds), e[2])
            x1, y1 = min(max(b[2] for b in bounds), e[1]), min(max(b[3] for b in bounds), e[3])
            if x1 <= x0 or y1 <= y0:
                rep.stop("The boundary doesn't overlap the scans. Check it is the right layer, in the scans' place.")
            bounds = [(x0, y0, x1, y1)]
        spec = GridSpec.covering(bounds, cs["cell"], units.wkt)
        rep.info(f"Grid: {spec.width:,} × {spec.height:,} cells of {spec.cell:g} {u}.")
        grids = {}
        jobs = [(role, "ground", pipelines.GROUND_ONLY, ("mean", "count")) for role in prepared]
        if len(parts) > 1:
            jobs += [(role, "ground", pipelines.GROUND_ONLY, ("mean", "count")) for role in parts]
        src_of = {**prepared, **parts}
        if "state" in prepared:
            jobs.append(("state", "top", pipelines.NOT_NOISE, ("max",)))
        for j, (role, what, classes, kinds) in enumerate(jobs):
            self._stop_if_cancelled()
            p(
                0.65 + 0.2 * j / len(jobs),
                f"Gridding the {what} of {'the airborne scan' if role == 'state' else 'the ground-based scan'}",
            )
            outs = {k: str(self.work / f"{role}_{what}_{k}.tif") for k in kinds}
            key = {"from": self._made_from(role, parts), "grid": spec.key()}
            self._cached(
                f"{role}_{what}_grid",
                key,
                list(outs.values()),
                lambda role=role, outs=outs, classes=classes: self.runner.grid(src_of[role], spec, outs, [classes]),
            )
            for k, path in outs.items():
                grids[(role, what, k)] = Grid.read(path, expect=spec)

        # Step 0: unit checks on the grids.
        p(0.86, "Checking height units")
        top = None if self.alone else grids[("state", "top", "max")].values
        if "scan" in prepared and not self.alone:
            self.heights = checks.pair_units(
                grids[("scan", "ground", "mean")].values,
                grids[("state", "ground", "mean")].values,
                units,
                rep,
                cs["tolerance"],
            )
        if top is not None:
            checks.canopy_units(top, grids[("state", "ground", "mean")].values, units, rep)

        # The ground-based scans against the airborne scan and each other: measured and said, never corrected.
        if len(parts) > 1:
            self._alignment(grids, parts, scans, units, cs)

        # Step 1: the blend.
        self._stop_if_cancelled()
        p(0.9, "Blending the ground")
        has_scan = "scan" in prepared and not self.alone
        own = (grids[("scan" if self.alone else "state", "ground", k)] for k in ("mean", "count"))
        mean, count = joined_ground(*own, cs["min_scan_points"]) if self.alone else own
        result = blend(
            mean,
            count,
            grids[("scan", "ground", "mean")] if has_scan else None,
            grids[("scan", "ground", "count")] if has_scan else None,
            cs,
        )
        self._describe(result, units, has_scan)

        p(0.96, "Writing the ground")
        out, u = self.out_dir, units.vertical.plural
        what = (
            f"Ground (blended), heights in {units.vertical.plural}"
            if has_scan
            else f"Ground, heights in {units.vertical.plural}"
        )
        self.outputs["ground"] = result.ground.write(
            names.result(out, self.name, "ground", names.source(self.alone, has_scan)), what
        )
        if not self.alone:  # (contract 6.0, Fen 261220: the airborne ground too, and how the scans changed it)
            if has_scan:
                self.outputs["air"] = result.air.write(
                    names.result(out, self.name, "ground", "air"), f"The airborne ground alone, heights in {u}"
                )
                change = Grid(result.ground.spec, result.ground.values - result.air.values)
                self.outputs["change"] = change.write(
                    self.details / f"{self.name}_ground_change.tif",
                    f"The combined ground minus the airborne ground ({u}; + where the ground scans raised it)",
                )
            else:
                self.outputs["air"] = self.outputs["ground"]
        if has_scan:
            self.outputs["weight"] = result.weight.write(
                self.details / f"{self.name}_ground_weight.tif",
                "Share of the ground taken from the ground-based scan (0–1)",
            )
            self.outputs["flags"] = result.flags.write(
                self.details / f"{self.name}_ground_flags.tif",
                f"1 where the two scans' ground differs by more than {cs['tolerance']:g} {units.vertical.short}",
                dtype="Byte",
            )
        self._write_record(scans, units, cs)
        self.scans, self.units, self.prepared, self.spec = scans, units, prepared, spec
        self.parts = parts
        for k, v in self.outputs.items():
            rep.info(f"Wrote the {k}: {v}")
        p.done("Ground done")
        return result

    def _made_from(self, role: str, parts: dict) -> str:
        """The cache key of the working copy a role's grids are made from."""
        if role == "scan":
            stamp = "scan_merged" if len(parts) > 1 else f"{next(iter(parts))}_ground"
        else:
            stamp = f"{role}_ground"
        return json.loads((self.work / f"{stamp}.key.json").read_text())["key"]

    def _alignment(self, grids, parts, scans, units, cs):
        """How well the ground-based scans line up: each against the airborne scan and against each
        other where they overlap (median height difference of their ground, and the share of cells
        differing by more than the tolerance). Reported, and kept in self.alignment; nothing is moved."""
        rep, tol, v = self.report, cs["tolerance"], units.vertical.short
        name = {s.role: Path(s.header.path).name for s in scans}

        def dense(role):
            c = np.nan_to_num(grids[(role, "ground", "count")].values) >= cs["min_scan_points"]
            return np.where(c, grids[(role, "ground", "mean")].values, np.nan)

        surf = {r: dense(r) for r in parts}
        state = dense("state") if ("state", "ground", "count") in grids else None
        pairs = [(r, "state") for r in parts] + [
            (a, b) for i, a in enumerate(sorted(parts)) for b in sorted(parts)[i + 1 :]
        ]
        for a, b in pairs:
            other = state if b == "state" else surf[b]
            if other is None:
                continue
            both = np.isfinite(surf[a]) & np.isfinite(other)
            n = int(both.sum())
            if n < 20:
                if b != "state":
                    rep.info(f"{name[a]} and {name[b]} barely overlap ({n} cells), so they can't be compared.")
                continue
            d = surf[a][both] - other[both]
            med, off = float(np.median(d)), float((np.abs(d) > tol).mean())
            rec = {
                "a": name[a],
                "b": "the airborne scan" if b == "state" else name[b],
                "cells": n,
                "median": round(med, 3),
                "share_off": round(off, 3),
            }
            self.alignment.append(rec)
            msg = (
                f"{rec['a']} against {rec['b']}: their ground differs by {med:+.2f} {v} in the middle "
                f"(over {n:,} cells); {100 * off:.0f}% of cells differ by more than {tol:g} {v}."
            )
            if abs(med) > tol or off > 0.25:
                rep.warn(msg + " They don't line up well: check the scans' registration (nothing was moved).")
            else:
                rep.info(msg)

    def _describe(self, b: Blend, units: CrsUnits, has_scan: bool):
        rep, s = self.report, b.stats
        area = units.horizontal
        if self.alone:
            known = s["cells"] - s["no_ground_cells"]
            share = 100.0 * s["state_ground_cells"] / max(known, 1)
            rep.warn(
                "There is no airborne scan, so the ground is the ground scans' own. It is good near where you "
                "walked and less sure further out, where shrubs and other low things can be taken for ground (on "
                "three sites checked against airborne ground, 1 cell in 8 to 1 in 3 was over a foot too high more "
                "than 30 ft from the path), and the heights drift over a long walk that doesn't come back. "
                f"{share:.0f}% of it was seen; the rest is filled in from around it. Nothing could check the scans' "
                "heights or position. Free USGS lidar fixes both: Step 1 › Airborne Scan(s) › Add… › Download."
            )
        cell_area = s["cell"] ** 2
        unit_a = "acres" if area.is_feet else "hectares"
        to_a = (
            (lambda c: c * cell_area * (area.metres**2) / 4046.8564224)
            if area.is_feet
            else (lambda c: c * cell_area * (area.metres**2) / 10000.0)
        )
        if has_scan:
            rep.info(
                f"Ground-based scan's ground used fully over {to_a(s['scan_full_weight_cells']):.2f} {unit_a}, "
                f"blended into the airborne scan's over {to_a(s['transition_cells']):.2f} {unit_a}; "
                f"gaps in it (under shrubs, at trunks) filled from around them over "
                f"{to_a(s['scan_holes_filled']):.2f} {unit_a}."
            )
            if s["compared_cells"]:
                pct = 100.0 * s["flagged_cells"] / s["compared_cells"]
                msg = (
                    f"Where both scans have ground ({s['compared_cells']:,} cells), {pct:.1f}% differ by more than "
                    f"the tolerance; they are marked in the flags file."
                )
                (rep.warn if pct > 10 else rep.info)(msg)
        if s["no_ground_cells"]:
            rep.skipped(
                f"{s['no_ground_cells']:,} cells ({to_a(s['no_ground_cells']):.2f} {unit_a}) have no ground nearby "
                "(water, a large building, or the edge of the data) and are left empty."
            )

    def _write_record(self, scans, units: CrsUnits, cs: dict):
        rec = {
            "plugin_version": __version__,
            "run_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "sources": [
                {"role": s.role, "file": s.header.path, "fingerprint": fingerprint(s.header.path)} for s in scans
            ],
            "crs": {"epsg": units.epsg, "name": units.name},
            "units": units.horizontal.name,
            "vertical_unit_source": "declared" if units.vertical_declared else "assumed",
            "settings_in_crs_units": cs,
            "heights": self.heights,  # the panel's warning reads it (Fen 261215)
            "settings": self.settings.as_dict(),
            "pdal": self.runner.describe(),
            "report": self.report.text(),
        }
        path = self.details / f"{self.name}_ground_record.json"
        path.write_text(json.dumps(rec, indent=2, default=str))
        self.outputs["record"] = str(path)


def short_hash(text: str) -> str:
    """Eight characters identifying a text (for file names)."""
    return hashlib.sha1(text.encode()).hexdigest()[:8]


def writable(folder) -> bool:
    """True when files can be created in folder."""
    return os.access(str(folder), os.W_OK)
