"""Run everything: ground, buildings, trees, the GeoPackage and the labelled clouds (DESIGN §1).

`SiteJob` chains the lifts. Each costly part is cached in the work folder by what it was made
from (working principle 8), so changing a tree setting redoes only the trees and what follows.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__, gpkg, names, pipelines
from .buildings import Buildings, BuildingSettings
from .grids import Grid
from .ground import DETAILS, WORKING, GroundJob, GroundSettings, site_name
from .progress import Progress
from .report import Report
from .roofs import RoofSettings
from .runner import PdalRunner
from .scanbuildings import ScanBuildingSettings
from .shells import ShellSettings
from .site_buildings import BuildingsPart
from .site_clouds import STYLE_FILES, CloudsPart, cloud_path, final_path, label_rules
from .site_ground import GroundPart
from .site_trees import TreesPart
from .stems import StemSettings
from .steps import Steps, file_hash, kept_words
from .trees import TreeSettings
from .trunks import TraceSettings

FT = pipelines.FT


@dataclass(frozen=True)
class SiteSettings:
    """Everything a full run uses (lengths in metres inside each part's settings)."""

    ground: GroundSettings = field(default_factory=GroundSettings)
    buildings: BuildingSettings = field(default_factory=BuildingSettings)
    trees: TreeSettings = field(default_factory=TreeSettings)
    stems: StemSettings = field(default_factory=StemSettings)
    shells: ShellSettings = field(default_factory=ShellSettings)  # the experimental walls from the ground scan
    roofs: RoofSettings = field(default_factory=RoofSettings)
    scan_buildings: ScanBuildingSettings = field(default_factory=ScanBuildingSettings)  # newer than the airborne scan
    trace: TraceSettings = field(default_factory=TraceSettings)
    forest_crowns: str = "trunks"  # closed canopy: "trunks" (shared out by DBH) or "points" (followed through them)
    low_veg_max_m: float = 0.5  # labelled clouds: vegetation below this is low (3)
    medium_veg_max_m: float = 2.0  # below this medium (4), above high (5)


def airborne_as_one(paths, out_dir, name: str, runner, report: Report) -> str:
    """The airborne scan as one file. One tile is used as it is; several (a site across a tile
    edge) are taken together into <out_dir>/<name>_airborne_merged.laz, once, and again only when
    a tile changes. Tiles in different coordinate systems stop the run, said plainly."""
    from .lasheader import fingerprint, read_header
    from .units import crs_units

    paths = [str(p) for p in (paths if isinstance(paths, list | tuple) else [paths]) if p]
    if len(paths) <= 1:
        return paths[0] if paths else ""
    heads = [read_header(p) for p in paths]
    units = [crs_units(h.wkt, h.name) for h in heads]
    odd = [h.name for h, u in zip(heads, units) if not u.same_crs(units[0])]
    if not odd and len({(u.vertical.name, u.horizontal.name) for u in units}) > 1:
        report.stop(
            "The airborne tiles' heights are in different units ("
            + "; ".join(f"{h.name}: {u.vertical.plural}" for h, u in zip(heads, units))
            + "). Choose the target coordinate system under Settings, and the run converts them to match."
        )
    if odd:
        report.stop(
            f"The airborne tiles are in different coordinate systems ({units[0].name}, but not {', '.join(odd)}). "
            "Choose the target coordinate system under Settings (a projected one, in feet or metres), and the run "
            "converts them to match."
        )
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    dst, stamp = out / f"{name}_airborne_merged.laz", out / f"{name}_airborne_merged.key.json"
    key = json.dumps([fingerprint(p) for p in paths])
    if not (dst.exists() and stamp.exists() and stamp.read_text() == key):
        runner.merge(paths, str(dst))
        stamp.write_text(key)
    total = sum(h.point_count for h in heads)
    report.info(f"{len(paths)} airborne tiles taken together as one ({total:,} points): {dst.name}.")
    return str(dst)


class SiteJob(GroundPart, BuildingsPart, TreesPart, CloudsPart, Steps):
    """The whole run on files. Options switch lifts off (ground always runs)."""

    def __init__(
        self,
        state_path,
        scan_path=None,
        out_dir=None,
        name: str | None = None,
        settings: SiteSettings | None = None,
        buildings: bool = True,
        shells: bool = True,
        trees: bool = True,
        clouds: bool = True,
        runner=None,
        progress=None,
        report: Report | None = None,
        cancelled=None,
        boundary: str | None = None,
        cloud_dirs: dict | None = None,
        readme: bool = False,
        cleaned=(),
        smoothed=None,
        drawn_buildings: str | None = None,
        categories_dir=None,
        delivered: dict | None = None,
    ):
        self.alone = not state_path  # ground scans only (Fen 261219)
        self.state_path = str(state_path or "")
        self.smoothed = {
            os.path.realpath(k): str(v) for k, v in (smoothed or {}).items()
        }  # ground scan: its smoothed copy
        self.cleaned = list(cleaned or ())  # ground scans the scan engine built: their strays are out
        # buildings the person drew (a polygon file): they win over what was found where they overlap
        self.drawn_buildings = str(drawn_buildings) if drawn_buildings else None
        self.structures = []  # upright runs that aren't buildings (fences, walls): never trees
        self.boundary = boundary or None
        # where the labelled clouds go, when not beside their sources (Fen 261212, a project's
        # folders): {"state": folder, "scan": folder}. readme: write README.txt in the output folder
        self.cloud_dirs = {k: Path(v) for k, v in (cloud_dirs or {}).items() if v}
        self.readme = readme
        if isinstance(scan_path, list | tuple):
            self.scan_paths = [str(p) for p in scan_path if p]
        else:
            self.scan_paths = [str(scan_path)] if scan_path else []
        self.scan_path = self.scan_paths[0] if self.scan_paths else None
        first = self.state_path or self.scan_path or ""
        self.out_dir = Path(out_dir) if out_dir else Path(first).parent
        # the file of everything categorized: in the project's own folder, when there is one (Fen 261220)
        self.categories_dir = Path(categories_dir) if categories_dir else self.out_dir
        # files made before this run that the contract lists too (the engine's walking paths: {"scan_paths": path})
        self.delivered = dict(delivered or {})
        self.name = name or site_name(first)
        self.settings = settings or SiteSettings()
        self.do_buildings, self.do_trees, self.do_clouds = buildings, trees, clouds
        self.do_shells = shells
        self.runner = runner or PdalRunner()
        self.progress = Progress.of(progress)
        self.report = report or Report()
        self.cancelled = cancelled or (lambda: False)
        self.outputs: dict = {}
        self.reused: list = []
        self.ran: list = []
        self.result: dict = {}

    # ------------------------------------------------------------------ the run

    def run(self) -> dict:
        """Run every switched-on step; returns {"buildings": Buildings, "trees": Trees}."""
        p, rep, st = self.progress, self.report, self.settings
        ground = GroundJob(
            self.state_path,
            self.scan_paths,
            out_dir=self.out_dir,
            name=self.name,
            settings=st.ground,
            runner=self.runner,
            progress=p.part(0.0, 0.35, "Ground: "),
            report=rep,
            cancelled=self.cancelled,
            boundary=self.boundary,
            cleaned=self.cleaned,
        )
        ground.run()
        self.ran += ground.ran
        self.reused += ground.reused
        self.outputs.update({f"ground_{k}" if k != "ground" else k: v for k, v in ground.outputs.items()})
        self.work = ground.work
        units, spec = ground.units, ground.spec
        ground_grid = Grid.read(ground.outputs["ground"], expect=spec)
        ghash = file_hash(ground.outputs["ground"])
        roles = list(ground.prepared)
        self.units_wkt = units.wkt

        hag = self._heights(ground, roles, ghash)
        tall = round(units.z_to_crs(st.buildings.min_height_m) * 0.75, 3)
        grids = self._height_grids(hag, roles, units, spec, tall)

        # Buildings.
        past = self._past_the_line(ground, ground_grid, ghash, units, spec, tall)
        bld = None
        if self.do_buildings:
            bld = self._buildings(hag, grids, roles, units, spec, ground_grid, past)
            self.result["buildings"] = bld
        else:
            rep.skipped("Buildings (switched off).")

        # Trees.
        trs, slabs = None, None
        gpkg_path = names.categories(self.categories_dir, self.name)
        last = gpkg_path  # the latest one: its tree numbers, edits and run history go on
        if self.readme and not gpkg_path.exists():
            last = next(iter(names.existing([self.categories_dir, self.out_dir], self.name, "gpkg")), gpkg_path)
        if self.do_trees:
            trs, slabs = self._trees(
                ground,
                grids,
                hag,
                roles,
                units,
                spec,
                ground_grid,
                bld,
                last,
                p.part(0.64, 0.8, "Trees: "),
                past,
            )
            self.result["trees"] = trs
        else:
            rep.skipped("Trees (switched off).")

        # The GeoPackage.
        self._stop_if_cancelled()
        p(0.8, "Writing the GeoPackage")
        if trs is not None and trs.records:
            n = sum(1 for r in trs.records if r.get("dbh"))
            rep.info(f"DBH: {n} have a DBH circle, {len(trs.records) - n} have no measured trunk (so no circle).")
        run_info = {
            "plugin_version": __version__,
            "run_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "sources": gpkg.sources_list([(s.role, s.header.path) for s in ground.scans], self.categories_dir),
            "crs": f"EPSG:{units.epsg} {units.name}" if units.epsg else units.name,
            "units": units.horizontal.name,
            "vertical_unit_source": "declared" if units.vertical_declared else "assumed",
            "settings": {**_settings_record(st), "area": self._area(units)},
            "notes": gpkg.plain_paths(
                rep.text(), self.categories_dir, [s.header.path for s in ground.scans] + [self.state_path or ""]
            ),
        }
        if bld is not None and getattr(bld, "shells", None):
            self._meet_roofs(bld, units)
        if trs is not None or bld is not None:
            gpkg.write(gpkg_path, units, trees=trs, buildings=bld, run_info=run_info, start_from=last)
            self.outputs["gpkg"] = str(gpkg_path)
            rep.info(f"{gpkg_path.name}: everything categorized, from {self._made_from(roles)}.")

        ids, wide, tops = self._id_rasters(trs, bld, ground_grid, units)
        if self.do_clouds:
            over = self._over_the_line(bld, past, units)
            self._clouds(ground, hag, roles, ghash, units, bld, ids, wide, tops, slabs, over)
        else:
            rep.skipped("Labelled point clouds (switched off).")
        said = kept_words(self.reused)
        if said:
            rep.info(f"Kept from the last run, as nothing they were made from has changed: {said}.")
        for k, v in self.outputs.items():
            rep.info(f"Output ({k.replace('_', ' ')}): {v}")
        self._list_outputs()
        if self.readme:
            self._take_earlier_away(ground)
            self._write_readme(units, self._made_from({s.role for s in ground.scans}))
        p.done("All done")
        return self.result

    ROLES = {  # (contract 6.0) role: the outputs' key, or a test on it
        "categories": "gpkg",
        "ground": "ground",
        "ground_air": "ground_air",
        "ground_change": "ground_change",
        "ground_flags": "ground_flags",
        "ground_weight": "ground_weight",
        "cloud_air": "state_cloud",
    }

    def _list_outputs(self):
        """Every file the run made, in run_info.outputs (contract 6.0): Ridge finds them by role, not by name."""
        o, gp = self.outputs, self.outputs.get("gpkg")
        if not gp or not Path(gp).is_file():
            return
        files = {role: o[k] for role, k in self.ROLES.items() if o.get(k)}
        finals = [v for k, v in sorted(o.items()) if k.startswith("scan") and k.endswith("_final")]
        alls = [v for k, v in sorted(o.items()) if k.startswith("scan") and k.endswith("_cloud")]
        if finals:
            files["cloud_ground"], files["cloud_ground_all_points"] = finals, alls
        elif alls:
            files["cloud_ground"] = alls
        files.update({k: v for k, v in self.delivered.items() if v})
        try:
            gpkg.set_outputs(gp, gpkg.outputs_list(gp, files))
        except Exception as e:  # noqa: BLE001 (the results stand; only the list is missing, and said)
            self.report.warn(f"The list of files couldn't be written into {Path(gp).name} ({e}).")

    def _area(self, units) -> dict | None:
        """The boundary the run kept to, for whoever reads the results (Ridge, 261220): its outline (WKT, in the
        results' coordinate system) and acres. None: everything in the scans was looked at."""
        if not self.boundary:
            return None
        from osgeo import ogr

        m2 = ogr.CreateGeometryFromWkt(self.boundary).GetArea() * units.horizontal.metres**2
        return {"wkt": self.boundary, "acres": round(m2 / 4046.8564224, 2)}

    def _made_from(self, roles) -> str:
        """Which scans the results came from, in words."""
        return {
            "scan": "the ground scans alone",
            "combined": "the airborne scan and the ground scans together",
            "air": "the airborne scan",
        }[names.source(self.alone, "scan" in roles)]

    def _take_earlier_away(self, ground):
        """The same results under the names of earlier runs (in a project's folders only)."""
        o, earlier = self.outputs, []
        for kind in names.KINDS:
            if o.get(kind):
                for d in dict.fromkeys([self.out_dir, self.categories_dir if kind == "gpkg" else self.out_dir]):
                    earlier += names.earlier_names(d, self.name, kind)
        if o.get("ground"):
            d = self.out_dir / DETAILS
            earlier += [d / f"{self.name}_points_ground{e}" for e in ("_weight.tif", "_flags.tif", ".json")]
        for s in ground.scans:
            new = o.get(f"{s.role}_cloud")
            if new:
                was = Path(new).with_name(site_name(s.header.path) + "_points.copc.laz")
                if was.is_file() and was != Path(new):
                    stem = was.name[: -len(".copc.laz")]
                    earlier += [was, *(was.with_name(f"{stem} - {q}.qml") for q in STYLE_FILES)]
        keep = [*o.values(), *(s.header.path for s in ground.scans), self.state_path, *self.scan_paths]
        names.take_away(earlier, self.report, keep)

    def _write_readme(self, units, made_from):
        """README.txt in the output folder: what each file is, and which folders can be ignored."""
        o = self.outputs
        rows = [
            (
                "gpkg",
                f"everything categorized, from {made_from}: the trees, trunks, crowns, buildings, roofs and walls "
                "(the file Ridge reads). Its date is the day of the run.",
            ),
            ("ground", f"the ground the heights were measured from, in {units.vertical.plural}."),
            ("state_cloud", "the airborne scan with every point labelled."),
        ]
        for k in sorted(o):
            if k.startswith("scan") and k.endswith("_final"):
                rows.append((k, "THE FINAL GROUND SCAN: the smoothed scans (thinner walls), labelled."))
            elif k.startswith("scan") and k.endswith("_cloud"):
                rows.append(
                    (k, "the ground scan labelled, with every point of every scan (thick where scans overlap).")
                )
        lines = [f"{self.out_dir.name}: what Ridge Points {__version__} found at {self.name}", "", "What to use:"]
        for key, what in rows:
            if o.get(key):
                path = Path(o[key])
                where = path.name if path.parent == self.out_dir else str(path)
                if path.parent == self.out_dir.parent:
                    where = f"(in the project's folder, beside this one) {path.name}"
                lines.append(f"  {where}: {what}")
        lines += [
            "",
            "Every labelled point carries its class (2 ground, 3 to 5 vegetation by height, 6 building, 7 noise),",
            f"TreeID, BuildingID and HeightAboveGround (in {units.vertical.plural}). The .qml files beside a",
            "labelled cloud are QGIS styles: by class, by tree, by scan and in the camera's colours.",
            "",
            f"{DETAILS}/: files that explain the results (where the scans' grounds disagreed, how much of the",
            "ground came from which scan, the run's record). Nothing needs them.",
            "",
            f"{WORKING}/ (when it is here): what was made on the way. The files above do not need it. The panel",
            'deletes it after a run that finishes, unless "Keep working files" is ticked; it stays after a run that',
            "was stopped, so the next one can carry on.",
        ]
        try:
            (self.out_dir / "README.txt").write_text("\n".join(lines) + "\n")
        except OSError as e:
            self.report.warn(f"The README couldn't be written in {self.out_dir} ({e}).")


def _settings_record(st: SiteSettings) -> dict:
    from dataclasses import asdict

    return asdict(st)


__all__ = ["Buildings", "SiteJob", "SiteSettings", "airborne_as_one", "cloud_path", "final_path", "label_rules"]
