"""The start of a run: every scan's heights above the ground, and grids of them.

A part of a run (site.SiteJob), which holds the settings, the report and the work folder.
"""

from __future__ import annotations

import json

import numpy as np

from . import pipelines
from .grids import Grid
from .site_clouds import _label
from .steps import PDAL_STEP, code

FT = pipelines.FT


class GroundPart:
    """What a run's other parts stand on: heights above the ground, and grids of them."""

    def _heights(self, ground, roles, ghash) -> dict:
        """Heights above ground for each scan's working copy: {role: its cloud}."""
        p = self.progress
        hag = {}
        for i, role in enumerate(roles):
            self._stop_if_cancelled()
            p(0.35 + 0.12 * i / len(roles), f"Heights above ground in the {_label(role)}")
            dst = str(self.work / f"{role}_hag.laz")
            prep_key = ground._made_from(role, ground.parts)
            self._cached(
                f"{role}_hag",
                {"from": prep_key, "ground": ghash, "code": code("pipelines", own=PDAL_STEP)},
                [dst],
                lambda role=role, dst=dst: self.runner.hag(ground.prepared[role], dst, ground.outputs["ground"]),
            )
            hag[role] = dst
        return hag

    def _height_grids(self, hag, roles, units, spec, tall) -> dict:
        """Grids of heights above ground: {(role, what): Grid}. Ground scans alone also stand in for the airborne
        scan (what it would show from above is what they saw), in hag too."""
        p, st = self.progress, self.settings
        H = pipelines.HAG
        base = [pipelines.NOT_NOISE, pipelines.NOT_GROUND]
        floor = round(units.z_to_crs(0.5 * FT), 3)
        cb = round(units.z_to_crs(st.trees.crown_base_floor_m), 3)
        jobs = []
        for role in roles:
            jobs.append((role, "top", base + [f"{H}[{floor}:]"], H, ("max",)))
            jobs.append((role, "low", base + [f"{H}[{cb}:]"], H, ("min",)))
        if "state" in roles:
            jobs.append(("state", "returns", base + [f"{H}[{tall}:]"], "NumberOfReturns", ("mean",)))
        if "scan" in roles:  # what stands 1–3 ft up: could a trunk be hidden here? (joining crowns)
            jobs.append(("scan", "near_ground", base + [f"{H}[{floor * 2}:{floor * 6}]"], H, ("count",)))
        grids = {}
        for j, (role, what, conds, dim, kinds) in enumerate(jobs):
            self._stop_if_cancelled()
            p(0.47 + 0.1 * j / len(jobs), f"Gridding the {what} of the {_label(role)}")
            outs = {k: str(self.work / f"{role}_{what}_hag_{k}.tif") for k in kinds}
            key = {
                "hag": json.loads((self.work / f"{role}_hag.key.json").read_text())["key"],
                "c": conds,
                "grid": spec.key(),
            }
            self._cached(
                f"{role}_{what}_hag_grid",
                key,
                list(outs.values()),
                lambda role=role, outs=outs, conds=conds, dim=dim: self.runner.grid(
                    hag[role], spec, outs, conds, dim
                ),
            )
            for path in outs.values():  # one output type per grid here
                grids[(role, what)] = Grid.read(path, expect=spec)
        if self.alone:  # what the airborne scan would show from above is what the ground scans saw
            hag["state"] = hag["scan"]
            for what in ("top", "low"):
                grids[("state", what)] = grids[("scan", what)]
        return grids

    def _past_the_line(self, ground, ground_grid, ghash, units, spec, tall):
        """The airborne scan to a little past the boundary's line, for telling whole buildings and trees there: a dict
        (spec, pad, win: the run's grid in it; touched: cells the boundary touches; hag: the cloud with heights above
        ground; ground, top, returns: grids), or None without a boundary."""
        from . import rasterops as ro
        from .grids import GridSpec, fill_gaps
        from .ground import PAST_M

        if self.alone or not (self.boundary and ground.past):
            return None
        pad = int(np.ceil(units.to_crs(PAST_M) / spec.cell))
        big = GridSpec(
            spec.xmin - pad * spec.cell,
            spec.ymin - pad * spec.cell,
            spec.cell,
            spec.width + 2 * pad,
            spec.height + 2 * pad,
            spec.wkt,
        )
        made_from = ground._made_from("state", ground.parts)
        win = (slice(pad, pad + spec.height), slice(pad, pad + spec.width))
        touched = ro.inside(self.boundary, spec)
        mean, used = str(self.work / "past_the_line_ground.tif"), str(self.work / "past_the_line_ground_used.tif")
        cloud = str(self.work / "past_the_line_hag.laz")
        key = {
            "from": made_from,
            "grid": big.key(),
            "ground": ghash,
            "code": code("pipelines", "grids", own=(*PDAL_STEP, "ground", "site_ground")),
        }

        def heights():
            self.runner.grid(ground.past, big, {"mean": mean}, [pipelines.GROUND_ONLY])
            z = fill_gaps(Grid.read(mean, expect=big), units.to_crs(PAST_M)).values
            z[win] = np.where(touched & np.isfinite(ground_grid.values), ground_grid.values, z[win])
            Grid(big, z).write(used, "The ground, to a little past the boundary")
            self.runner.hag(ground.past, cloud, used)

        self._cached("past_the_line_hag", key, [cloud, used], heights)
        H, out = pipelines.HAG, {}
        base = [pipelines.NOT_NOISE, pipelines.NOT_GROUND]
        floor = round(units.z_to_crs(0.5 * FT), 3)
        for what, conds, dim, kind in (
            ("top", [*base, f"{H}[{floor}:]"], H, "max"),
            ("returns", [*base, f"{H}[{tall}:]"], "NumberOfReturns", "mean"),
        ):
            dst = str(self.work / f"past_the_line_{what}.tif")
            self._cached(
                f"past_the_line_{what}",
                key,
                [dst],
                lambda dst=dst, conds=conds, dim=dim, kind=kind: self.runner.grid(
                    cloud, big, {kind: dst}, conds, dim
                ),
            )
            out[what] = Grid.read(dst, expect=big)
        ground_there = Grid.read(used, expect=big)
        return dict(out, spec=big, pad=pad, win=win, touched=touched, hag=cloud, ground=ground_there, ground_tif=used)
