"""The labelled clouds a run writes: where they go, what they are called, and every point's class, tree and building.

A part of a run (site.SiteJob), which holds the settings, the report and the work folder.
"""

from __future__ import annotations

import os
from pathlib import Path

from . import names, pipelines
from .ground import site_name
from .inuse import replace
from .lasheader import fingerprint
from .layout import BACKEND
from .report import Report
from .steps import PDAL_STEP, code, file_hash

FT = pipelines.FT


STYLE_FILES = ("by class", "by tree", "by scan", "colour")  # the QGIS styles the panel writes beside a cloud


def cloud_path(source: str, out_dir: Path, report: Report | None = None, into=None, site: str | None = None) -> Path:
    """<source>_classified.copc.laz in the folder given (a project's), else beside the source, or in the output folder
    when that can't be written. site: a project's airborne scan, <site>_air_scan_FINAL (contract 6.0; it was
    <site>_airborne_classified). In a project the merged ground scans' every-point cloud goes in the folder's backend/
    (Fen 261220: only what a person opens on top). Never the source itself (a finished file used again)."""
    path = _cloud_path(source, out_dir, report, into, site)
    if os.path.realpath(path) == os.path.realpath(source):
        path = path.with_name(path.name.replace(".copc.laz", "_again.copc.laz"))
    return path


def _cloud_path(source: str, out_dir: Path, report, into, site) -> Path:
    src = Path(source)
    stem = site_name(str(src))
    if site:
        name = names.AIR_FINAL.format(site=site)
    elif stem.endswith("_scan_unclassified"):  # the scan engine's merged scans (Fen 261215: clearer names)
        name = stem[: -len("_unclassified")] + "_classified_all_points.copc.laz"
        into = Path(into) / BACKEND if into else into
    else:
        name = stem + "_classified.copc.laz"
    if into:
        Path(into).mkdir(parents=True, exist_ok=True)
        return Path(into) / name
    if os.access(src.parent, os.W_OK):
        return src.parent / name
    if report is not None:
        report.info(f"Can't write beside {src.name}; its labelled copy goes in {out_dir} instead.")
    return Path(out_dir) / name


def final_path(labelled: Path) -> Path:
    """<code>_scan_final.copc.laz beside <code>_scan_classified_all_points.copc.laz (or <x>_final beside
    <x>_classified for a cloud named otherwise). In a project (the every-point cloud in backend/):
    <code>_ground_scan_FINAL.copc.laz on top (contract 6.0)."""
    name = labelled.name
    end = "_scan_classified_all_points.copc.laz"
    if labelled.parent.name == BACKEND and name.endswith(end):
        return labelled.parent.parent / names.GROUND_FINAL.format(site=name[: -len(end)])
    for end in ("_scan_classified_all_points.copc.laz", "_classified.copc.laz"):
        if name.endswith(end):
            tail = "_scan_final.copc.laz" if end.startswith("_scan") else "_final.copc.laz"
            return labelled.with_name(name[: -len(end)] + tail)
    return labelled.with_name(name.replace(".copc.laz", "") + "_final.copc.laz")


def label_rules(units, st) -> pipelines.LabelRules:
    """How points are classed in the labelled clouds, in the CRS's units."""
    return pipelines.LabelRules(
        low_max=round(units.z_to_crs(st.low_veg_max_m), 3),
        medium_max=round(units.z_to_crs(st.medium_veg_max_m), 3),
        building_min=round(units.z_to_crs(st.buildings.min_height_m) * 0.5, 3),
        tree_min=round(units.z_to_crs(0.5 * FT), 3),
        wall_min=round(units.z_to_crs(0.5 * FT), 3),
    )


def _label(role: str) -> str:
    return "airborne scan" if role == "state" else "ground-based scan"


def _slabs_key(s) -> list:
    """What the slabs of TreeIDs hold, for a step's key."""
    files = s.path if isinstance(s.path, list | tuple) else [s.path]
    return [[file_hash(f) for f in files], s.bottom, s.step, s.bands, s.window]


class CloudsPart:
    """The labelled clouds: every point given its class, its tree and its building."""

    def _id_rasters(self, trs, bld, ground_grid, units) -> tuple:
        """Which tree and which building stands at each spot: ({"TreeID": raster, …}, the buildings grown a little,
        how high each reaches)."""
        wide = None
        ids = {}
        if trs is not None:  # (the 3D slabs, where there are any, override it inside their window)
            ids["TreeID"] = trs.ids.write(self.work / "tree_ids.tif", "TreeID", dtype="UInt32")
        if trs is not None:
            trs.crown_ids.write(self.work / "crown_ids.tif", "Crown tree IDs", dtype="UInt32")
        tops = None
        if bld is not None:
            from .buildings import grown, roof_tops

            wide = grown(bld.ids, units)
            ids["BuildingID"] = wide.write(self.work / "building_ids.tif", "BuildingID", dtype="UInt32")
            if bld.shells:
                tops = roof_tops(bld.shells, wide, ground_grid, units).write(
                    self.work / "roof_tops.tif", "How high above the ground a building reaches"
                )
        return ids, wide, tops

    def _clouds(self, ground, hag, roles, ghash, units, bld, ids, wide, tops, slabs):
        """Each scan written out labelled, and the final (smoothed) ground scan."""
        p, rep, st = self.progress, self.report, self.settings
        rules = label_rules(units, st)
        sources = [] if self.alone else [("state", hag["state"])]
        if "scan" in roles:
            if len(ground.parts) > 1:  # each ground-based scan labelled on its own (its own file)
                for role, prepared in ground.parts.items():
                    dst = str(self.work / f"{role}_hag.laz")
                    self._cached(
                        f"{role}_hag",
                        {
                            "from": ground._made_from(role, {role: 1}),
                            "ground": ghash,
                            "code": code("pipelines", own=PDAL_STEP),
                        },
                        [dst],
                        lambda prepared=prepared, dst=dst: self.runner.hag(prepared, dst, ground.outputs["ground"]),
                    )
                    sources.append((role, dst))
            else:
                sources.append((next(iter(ground.parts)), hag["scan"]))
        for i, (role, src) in enumerate(sources):
            self._stop_if_cancelled()
            scan = next(s for s in ground.scans if s.role == role)
            n_pts = scan.header.point_count  # (Fen 261215: 95% for a long while, and nothing said why)
            into = self.cloud_dirs.get("state" if role == "state" else "scan")
            project = self.name if role == "state" and into and self.readme else None
            dst = cloud_path(scan.header.path, self.out_dir, self.report, into, project)
            # Written to a temporary file and swapped in when complete: a run that stops part-way
            # never leaves a damaged cloud under the real name.
            part = dst.with_name(dst.name + ".part.copc.laz")
            walls = None
            if bld is not None and role != "state":  # the foot of each wall (ground-based scans only)
                from .buildings import wall_cells

                walls, n_wall = wall_cells(self.runner, src, wide, units, self.work / f"{role}_walls.tif")
                if walls:
                    rep.info(
                        f"{scan.label}: walls found standing in {n_wall:,} half-foot cells; their points "
                        "are classed as building down to half a foot above the ground."
                    )
            structs = None
            if self.structures and role != "state":
                from .buildings import structure_cells

                structs = structure_cells(self.structures, units, self.work / f"{role}_structures.tif")
            more = {"structures": structs, "roof_tops": tops}
            more = {k_: v_ for k_, v_ in more.items() if v_}  # (only when there are any)
            key = {
                "from": self._stamp(Path(src).stem),
                "ids": {k: file_hash(v) for k, v in {**ids, "walls": walls, **more}.items() if v},
                "slabs": slabs and _slabs_key(slabs),
                "rules": str(rules),
                "code": code("pipelines", own=PDAL_STEP),
            }

            def write(i=i, role=role, src=src, part=part, dst=dst, walls=walls, more=more, n_pts=n_pts):
                p(
                    0.82 + 0.17 * i / len(sources),
                    f"Writing the labelled {_label(role)} ({n_pts / 1e6:,.1f} million points): one PDAL step that "
                    f"shows no progress until it ends, often a few minutes per 10 million points",
                )
                n = self.runner.label(src, str(part), ids, rules, slabs, walls, **more)
                replace(part, dst)
                return {str(k): int(v) for k, v in (n or {}).items()}

            counts, again = self._cached(f"{role}_cloud", key, [str(dst)], write, finished=True)
            counts = {int(k): v for k, v in counts.items()}
            if again:
                rep.info(f"{dst.name} is the last run's: no point in it would get another class, tree or building.")
            self.outputs[f"{role}_cloud"] = str(dst)
            if counts:
                class_names = {
                    2: "ground",
                    3: "low veg.",
                    4: "medium veg.",
                    5: "high veg.",
                    6: "building",
                    7: "noise",
                }
                parts = ", ".join(f"{class_names.get(k, f'class {k}')} {v:,}" for k, v in sorted(counts.items()))
                rep.info(f"Labelled {scan.label}: {parts}.")
            else:
                from .pdaltools import LAST_UNREAD

                seen = f" (PDAL wrote: {LAST_UNREAD[0]})" if LAST_UNREAD else ""
                rep.warn(f"PDAL didn't report how many points of each class {scan.label} has{seen}.")
            smooth = self.smoothed.get(os.path.realpath(scan.header.path)) if role != "state" else None
            if smooth and os.path.isfile(smooth):  # (Fen 261215: "make the final cloud the smoothed")
                fin = final_path(Path(dst))
                fpart = fin.with_name(fin.name + ".part.copc.laz")
                fkey = {
                    "smoothed": fingerprint(smooth),
                    "labelled": key,
                    "ground": ghash,
                    "spacing": units.to_crs(0.0127),
                }

                def write_final(i=i, role=role, smooth=smooth, dst=dst, fin=fin, fpart=fpart):
                    p(
                        0.82 + 0.17 * (i + 0.7) / len(sources),
                        f"Writing the final {_label(role)} (the smoothed scans, labelled): no progress shown until "
                        "it ends",
                    )
                    self.runner.pdal.run(
                        pipelines.final(
                            smooth,
                            str(dst),
                            str(fpart),
                            ground.outputs["ground"],
                            ids,
                            rules,
                            slabs,
                            spacing=units.to_crs(0.0127),
                        ),
                        label=f"Writing the final {_label(role)}",
                    )
                    replace(fpart, fin)

                _r, again = self._cached(f"{role}_final", fkey, [str(fin)], write_final, finished=True)
                if again:
                    rep.info(f"{fin.name} is the last run's: nothing it was made from has changed.")
                self.outputs[f"{role}_final"] = str(fin)
                rep.info(
                    f"Final {scan.label}: the scan engine's smoothed copy ({Path(smooth).name}: each scan's "
                    "noise taken out, one scan kept per 3 cm spot, and no two points closer than half an inch), "
                    f"every point given the class, tree and building of the nearest point of {Path(dst).name}. "
                    "Walls are thinner in it (Farmhouse: 3.9 in against 6.7 in); points moved about half an "
                    "inch. "
                    "Measure trunks and heights on the every-point cloud."
                )
            elif role != "state":
                rep.info(
                    f"{scan.label} has no smoothed copy from the scan engine, so it has no final cloud: its "
                    "labelled cloud is the one to use."
                )
        rep.info(
            "In the labelled clouds, everything that isn't ground, building or noise is classed as "
            "vegetation by height (fences, cars and wires too, until a later lift sorts them). Each tree's "
            "points carry its TreeID, worked out in 3D where your ground-based scan covers the trees."
        )
