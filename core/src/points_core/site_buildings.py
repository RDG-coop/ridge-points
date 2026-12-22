"""The buildings: the airborne roofs, the walls the ground scans saw, and what a person drew.

A part of a run (site.SiteJob), which holds the settings, the report and the work folder.
"""

from __future__ import annotations

import numpy as np

from . import pipelines
from . import roofer as roofer_tool
from . import roofs as RF
from .buildings import Buildings, find_buildings
from .grids import Grid
from .shells import apply as apply_shells
from .shells import find_shell
from .steps import PDAL_STEP, code, file_hash_array

FT = pipelines.FT


class _NotKept(Exception):
    """A step that failed in a way worth trying again next run (not cached)."""

    def __init__(self, msgs):
        super().__init__("not kept")
        self.msgs = msgs


def SB_poly(ring):  # noqa: N802 (a polygon from a ring of (x, y))
    from .shells import _poly

    return _poly(np.asarray(ring, dtype=float))


def _grown(ring, by: float) -> list:
    """A ring grown outward by `by` (for the building raster, so points standing on the outline are in it)."""
    from .shells import _offset_ring

    return [[float(x), float(y)] for x, y in _offset_ring(np.asarray(ring, dtype=float), by)]


def _signed(r) -> float:
    r = np.asarray(r)
    return float(0.5 * np.sum(r[:, 0] * np.roll(r[:, 1], -1) - np.roll(r[:, 0], -1) * r[:, 1]))


def _poly_mask(g, spec) -> np.ndarray:
    """The cells of the grid whose centres a polygon covers."""
    from osgeo import gdal, ogr

    ds = gdal.GetDriverByName("MEM").Create("", spec.width, spec.height, 1, gdal.GDT_Byte)
    ds.SetGeoTransform(spec.geotransform)
    vds = ogr.GetDriverByName("Memory").CreateDataSource("m")
    lyr = vds.CreateLayer("m")
    f = ogr.Feature(lyr.GetLayerDefn())
    f.SetGeometry(g)
    lyr.CreateFeature(f)
    gdal.RasterizeLayer(ds, [1], lyr, burn_values=[1])
    out = ds.GetRasterBand(1).ReadAsArray() > 0
    del ds, vds
    return out


class BuildingsPart:
    """The buildings: the airborne roofs, the walls the ground scans saw, and what a person drew."""

    def _buildings(self, hag, grids, roles, units, spec, ground_grid, past):
        """Every building: found from the airborne roofs and the scan's walls, and drawn by a person."""
        p, rep, st = self.progress, self.report, self.settings
        self._stop_if_cancelled()
        p(0.58, "Finding buildings")
        if self.alone:  # (roofs are told from trees by the airborne pulses' returns: a handheld scan has none)
            from .buildings import Buildings

            notes = ["No airborne scan: only buildings whose walls the ground scans saw are found."]
            bld = Buildings(Grid(spec, np.zeros(spec.shape)), [], notes)
        elif past is not None:  # (Fen's round 3: buildings cut at the edge came out with the wrong roof and walls)
            whole = find_buildings(past["top"], past["returns"], past["ground"], units, st.buildings)
            bld = self._reaching_in(whole, past, spec, units)
        else:
            bld = find_buildings(
                grids[("state", "top")], grids.get(("state", "returns")), ground_grid, units, st.buildings
            )
        for note in bld.notes:
            rep.info(note)
        rep.info(f"Buildings: {len(bld.records)} found.")
        if self.do_shells and bld.records:
            self._roofs(bld, hag, roles, units, ground_grid, p.part(0.585, 0.63, "Roofs and walls: "), past)
        elif bld.records:
            rep.skipped("Building roofs and walls (switched off): buildings are their roof outlines.")
        for rec in bld.records:
            rec.setdefault("roof_from", "airborne")
        if "scan" in roles:  # buildings the airborne scan has no roof for (Fen 261213: Newbuild's new house)
            self._scan_buildings(bld, hag, units, ground_grid, p.part(0.63, 0.64, "Buildings in the scan: "))
        if self.drawn_buildings:
            self._drawn_buildings(bld, grids, units, ground_grid)
        return bld

    def _meet_roofs(self, bld, units):
        """Fen's two basic rules (261216), made to hold: a wall meets the roof over it, and never stands above it."""
        rep = self.report
        from .shells import fit_walls_to_roof, rules_broken

        moved = sum(
            bool(fit_walls_to_roof(sh, units.to_crs(0.5 * FT), units.to_crs(FT), units.z_to_crs(0.5 * FT)))
            for sh in bld.shells
        )
        still = [sh.building_id for sh in bld.shells if rules_broken(sh, units.z_to_crs(FT), units.to_crs(0.5 * FT))]
        if moved:
            rep.info(
                f"Walls of {moved} building(s) taken up or down to meet the underside of the roof over them (and "
                "no higher than the highest roof)."
            )
        if still:
            rep.warn(
                f"Building(s) {', '.join(map(str, still))}: a wall still doesn't meet its roof (a wall with no "
                "roof found over it); check them."
            )

    def _scan_buildings(self, bld, hag, units, ground_grid, p):
        """Buildings found from the ground-based scan's walls where the airborne scan has no roof, and the
        upright structures that aren't buildings (scanbuildings.py), cached."""
        from . import scanbuildings as SB
        from .shells import Shell, apply

        st, rep, H = self.settings.scan_buildings, self.report, pipelines.HAG

        def compute():
            p(0.0, "Reading the ground-based scan")
            low = round(units.z_to_crs(0.3 * FT), 3)
            P = self.runner.read(hag["scan"], [pipelines.NOT_NOISE, pipelines.NOT_GROUND, f"{H}[{low}:]"], (H,))
            p(0.5, "Looking for walls")
            f = SB.find(P, ground_grid, bld.ids, units, st)
            return {
                "buildings": f.buildings,
                "structures": f.structures,
                "notes": f.notes,
                "groups": f.groups,
                "not_buildings": f.not_buildings,
            }

        key = {
            "scan": self._key("scan"),
            "ids": file_hash_array(bld.ids.values),
            "st": st.as_dict(),
            "rules": SB.RULES,
            "code": code("scanbuildings", "pipelines", own=(*PDAL_STEP, "site_buildings")),
        }
        res, _again = self._cached("scan_buildings", key, [], compute)
        for note in res["notes"]:
            rep.info(note)
        gone = [i for i in res.get("not_buildings", []) if any(r["building_id"] == i for r in bld.records)]
        if gone:  # (Fen's round 1: a hedge and trees taken for roofs)
            bld.records = [r for r in bld.records if r["building_id"] not in gone]
            bld.shells = [sh for sh in bld.shells if sh.building_id not in gone]
            bld.ids.values[np.isin(bld.ids.values, gone)] = 0
        self.structures = [tuple(s_) for s_ in res["structures"]]
        if not res["buildings"]:
            return
        next_id = max([r["building_id"] for r in bld.records] + [0]) + 1
        shells = []
        for b in res["buildings"]:
            bid = next_id
            next_id += 1
            g = SB_poly(b["ring"])
            bld.records.append(
                {
                    "building_id": bid,
                    "footprint_from": "scan_walls",
                    "geometry": bytes(g.ExportToWkb()),
                    "ground_z": b["ground_z"],
                    "roof_z": b["roof_z"],
                    "eave_z": b["eave_z"],
                    "area": round(g.GetArea(), 2),
                    "overhang": 0.0,
                    "confidence": b["confidence"],
                    "roof_from": b["roof_from"],
                }
            )
            walls = []
            for w in b["walls"]:
                L = float(np.hypot(w["q"][0] - w["p"][0], w["q"][1] - w["p"][1]))
                top = w.get("top") or ([[0.0, w["top_z"]], [L, w["top_z"]]] if w["top_z"] is not None else [])
                walls.append(
                    dict(
                        w, top=top, thickness=round(units.to_crs(0.5 * FT), 3), measured=0, confidence=b["confidence"]
                    )
                )
            shells.append(
                Shell(
                    building_id=bid,
                    outline=b["ring"],
                    outline_from="scan_walls",
                    overhang=0.0,
                    walls=walls,
                    roofs=b.get("roofs") or [],
                    roof_outline=_grown(b["ring"], units.to_crs(FT)),  # (the raster: the walls' points on the line)
                    eave_z=b["eave_z"],
                    roof_z=b["roof_z"],
                    confidence=b["confidence"],
                    notes=b["notes"],
                )
            )
            v = units.vertical.short
            hts = ""
            if b["ground_z"] is not None and b["eave_z"] is not None:
                hts = f"; walls {b['eave_z'] - b['ground_z']:.0f} {v} high"
            if b["roof_from"] == "scan" and b["ground_z"] is not None:
                roof = f", roof {b['roof_z'] - b['ground_z']:.0f} {v} up (seen from the ground)"
            elif b["roof_from"] == "walls" and b["ground_z"] is not None:
                roof = (
                    f", a gabled roof with its ridge {b['roof_z'] - b['ground_z']:.0f} {v} up (from the gable walls' "
                    "peaks; the roof itself wasn't seen)"
                )
            else:
                roof = "; its roof wasn't seen from the ground (the roof height given is the walls' top)"
            rep.info(
                f"Building {bid} (from the ground-based scan's walls): {g.GetArea():,.0f} sq "
                f"{units.horizontal.short}{hts}{roof}; {b['seen'] * 100:.0f} % of its outline on walls the scan saw."
            )
        for note in apply(bld, list(bld.shells) + shells, units):
            rep.info(note)

    def _drawn_buildings(self, bld, grids, units, ground_grid):
        """Buildings the person drew (Fen 261213: "the fallback I control ... under the post processing"): each
        polygon is a building; a found building it overlaps is replaced by it. Heights from the points
        inside."""
        from osgeo import ogr, osr

        from . import rasterops as ro
        from .shells import Shell, apply

        rep = self.report
        ds = ogr.Open(self.drawn_buildings)
        if ds is None:
            rep.warn(f"The drawn buildings ({self.drawn_buildings}) couldn't be opened, so they weren't used.")
            return
        lyr = ds.GetLayer(0)
        dst = osr.SpatialReference()
        dst.ImportFromWkt(units.wkt)
        tr = None
        if lyr.GetSpatialRef() is not None:
            src = lyr.GetSpatialRef()
            for s_ in (src, dst):
                s_.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
            if not src.IsSame(dst):
                tr = osr.CoordinateTransformation(src, dst)
        polys = []
        for f in lyr:
            g = f.GetGeometryRef()
            if g is None:
                continue
            g = g.Clone()
            if tr is not None:
                g.Transform(tr)
            parts = (
                [g]
                if g.GetGeometryName() == "POLYGON"
                else [g.GetGeometryRef(i) for i in range(g.GetGeometryCount())]
            )
            polys += [p_.Clone() for p_ in parts if p_.GetGeometryName() == "POLYGON" and p_.GetArea() > 0]
        if not polys:
            rep.info("The drawn buildings layer has no shapes yet: nothing drawn was used.")
            return
        replaced = []
        for rec in list(bld.records):
            g0 = rec.get("geometry")
            if g0 is None:
                continue
            g0 = ogr.CreateGeometryFromWkb(g0)
            for g in polys:
                ov = g0.Intersection(g)
                if ov is not None and ov.GetArea() > 0.3 * min(g0.GetArea(), g.GetArea()):
                    replaced.append(rec["building_id"])
                    break
        if replaced:
            bld.records = [r for r in bld.records if r["building_id"] not in replaced]
            bld.shells = [sh for sh in bld.shells if sh.building_id not in replaced]
            bld.ids.values[np.isin(bld.ids.values, replaced)] = 0
            rep.info(
                f"Drawn buildings replace {len(replaced)} found one(s) they overlap "
                f"(building {', '.join(map(str, replaced))})."
            )
        spec = ground_grid.spec
        tops = [grids.get(("state", "top")), grids.get(("scan", "top"))]
        next_id = max([r["building_id"] for r in bld.records] + [0]) + 1
        shells = []
        for g in polys:
            mask = _poly_mask(g, spec)
            ring_mask = ro.dilate(mask, 3) & ~ro.dilate(mask, 1)
            gv = ground_grid.values
            gz = float(np.nanmedian(gv[ring_mask])) if np.isfinite(gv[ring_mask]).any() else None
            best, roof_from = None, "not seen"
            for name, t in zip(("airborne", "scan"), tops, strict=True):
                if t is None or not mask.any():
                    continue
                v = t.values[mask]
                v = v[np.isfinite(v)]
                if len(v) > 0.3 * mask.sum() and (best is None or np.percentile(v, 95) > best[0]):
                    best, roof_from = (float(np.percentile(v, 95)), float(np.percentile(v, 10))), name
            roof_z = None if best is None or gz is None else gz + best[0]
            eave_z = None if best is None or gz is None else gz + best[1]
            bid = next_id
            next_id += 1
            ring = np.array(g.GetGeometryRef(0).GetPoints())[:, :2]
            if len(ring) > 1 and np.allclose(ring[0], ring[-1]):
                ring = ring[:-1]
            if _signed(ring) < 0:
                ring = ring[::-1]
            walls = []
            for k in range(len(ring)):
                a, b = ring[k], ring[(k + 1) % len(ring)]
                L = float(np.hypot(*(b - a)))
                if L <= 0:
                    continue
                walls.append(
                    dict(
                        p=a.tolist(),
                        q=b.tolist(),
                        base_z=gz,
                        top=[[0.0, eave_z], [L, eave_z]] if eave_z else [],
                        top_z=eave_z,
                        peak_z=roof_z,
                        seen=0.0,
                        missing=0.0,
                        thickness=round(units.to_crs(0.5 * FT), 3),
                        measured=0,
                        confidence=1.0,
                    )
                )
            bld.records.append(
                {
                    "building_id": bid,
                    "footprint_from": "drawn",
                    "geometry": bytes(g.ExportToWkb()),
                    "ground_z": None if gz is None else round(gz, 2),
                    "roof_z": None if roof_z is None else round(roof_z, 2),
                    "eave_z": None if eave_z is None else round(eave_z, 2),
                    "area": round(g.GetArea(), 2),
                    "overhang": 0.0,
                    "confidence": 1.0,
                    "roof_from": roof_from,
                }
            )
            ring_l = [[float(x), float(y)] for x, y in ring]
            shells.append(
                Shell(
                    building_id=bid,
                    outline=ring_l,
                    outline_from="drawn",
                    overhang=0.0,
                    walls=walls,
                    roofs=[],
                    roof_outline=_grown(ring_l, units.to_crs(FT)),
                    eave_z=eave_z,
                    roof_z=roof_z,
                    confidence=1.0,
                    notes=["drawn"],
                )
            )
        rep.info(f"Drawn buildings: {len(polys)} used (building {next_id - len(polys)} to {next_id - 1}).")
        for note in apply(bld, list(bld.shells) + shells, units):
            rep.info(note)

    def _scan_shell(self, rec, hag, roles, units, ground_at):
        """The experimental walls: the walls the ground-based scan saw (shells.find_shell), cached."""
        from osgeo import ogr

        st, H = self.settings, pipelines.HAG
        margin = units.to_crs(st.shells.margin_m)
        low = round(-units.z_to_crs(2 * FT), 3)
        e = ogr.CreateGeometryFromWkb(rec["geometry"]).GetEnvelope()
        where = [
            pipelines.NOT_NOISE,
            f"{H}[{low}:]",
            f"X[{e[0] - margin:.3f}:{e[1] + margin:.3f}]",
            f"Y[{e[2] - margin:.3f}:{e[3] + margin:.3f}]",
        ]
        bid = rec["building_id"]
        key = {
            "hag": {r: self._key(r) for r in roles},
            "fp": rec["geometry"].hex(),
            "s": st.shells.as_dict(),
            "code": code("shells", "pipelines", own=(*PDAL_STEP, "site_buildings")),
        }

        def make():
            scan = self.runner.points(hag["scan"], where, ["X", "Y", "Z", H])
            state = self.runner.points(hag["state"], where, ["X", "Y", "Z", H, "ReturnNumber", "NumberOfReturns"])
            sh = find_shell(bid, rec["geometry"], scan, state, ground_at, units, st.shells)
            return sh.as_dict() if sh is not None else None

        res, _again = self._cached(f"shell_{bid}", key, [], make)
        from .shells import Shell

        return Shell.from_dict(res) if res else None

    def _roofs(self, bld, hag, roles, units, ground_grid, p, past=None):
        """Each building's roof faces (roofer, from the airborne scan's roof points), checked against the
        points, and its walls (roofs.py)."""
        from osgeo import ogr

        from .shells import _offset_ring, _open_ring, _poly, _rings, regularise_ring

        st, rep, H = self.settings.roofs, self.report, pipelines.HAG
        exe = roofer_tool.find()
        if exe is None:
            rep.warn(roofer_tool.status()[1])
            return
        if past is not None:  # whole buildings, past the boundary's line too
            ground_grid, hag = past["ground"], {**hag, "state": past["hag"]}
        spec = ground_grid.spec

        def ground_at(xy):
            r, c = spec.index(xy[:, 0], xy[:, 1])
            out = np.full(len(xy), np.nan)
            ok = r >= 0
            out[ok] = ground_grid.values[r[ok], c[ok]]
            return out

        msgs = []

        def say(kind, text):
            msgs.append((kind, text))

        def compute():
            recs = [r for r in bld.records if r.get("geometry") is not None]
            if not recs:
                return {"shells": [], "msgs": msgs, "more": [], "bare": []}
            margin = units.to_crs(st.margin_m)
            envs = {r["building_id"]: ogr.CreateGeometryFromWkb(r["geometry"]).GetEnvelope() for r in recs}
            x0 = min(e[0] for e in envs.values()) - margin
            x1 = max(e[1] for e in envs.values()) + margin
            y0 = min(e[2] for e in envs.values()) - margin
            y1 = max(e[3] for e in envs.values()) + margin
            p(0.0, "Reading the airborne scan around the buildings")
            boxes = [  # only the points around each building (a whole state tile wouldn't fit in memory)
                f"POLYGON (({e[0] - margin} {e[2] - margin}, {e[1] + margin} {e[2] - margin}, "
                f"{e[1] + margin} {e[3] + margin}, {e[0] - margin} {e[3] + margin}, {e[0] - margin} {e[2] - margin}))"
                for e in envs.values()
            ]
            union = ogr.CreateGeometryFromWkt(boxes[0])
            for b in boxes[1:]:  # one shape: overlapping boxes would give their points twice
                union = union.Union(ogr.CreateGeometryFromWkt(b))
            boxes = [union.ExportToWkt()]
            P = self.runner.read(
                hag["state"],
                [pipelines.NOT_NOISE, f"X[{x0:.3f}:{x1:.3f}]", f"Y[{y0:.3f}:{y1:.3f}]"],
                (H,),
                crop=boxes,
            )
            walls_mode = st.walls
            if walls_mode == "scan" and "scan" not in roles:
                say(
                    "warn",
                    "Walls from the ground-based scan were asked for, but there is no ground-based scan: walls "
                    "come straight down from the roof's edge instead.",
                )
                walls_mode = "roof"
            plans, more, bare = {}, [], []
            next_id = max(r["building_id"] for r in bld.records) + 1
            todo = []  # (record, its roof points, one roof's outline)
            for i, rec in enumerate(recs):
                self._stop_if_cancelled()
                bid = rec["building_id"]
                p(0.05 + 0.25 * i / len(recs), f"Roof points of building {bid}")
                e = envs[bid]
                m = (
                    (P["X"] > e[0] - margin)
                    & (P["X"] < e[1] + margin)
                    & (P["Y"] > e[2] - margin)
                    & (P["Y"] < e[3] + margin)
                )
                Pb = {k: v[m] for k, v in P.items()}
                R = RF.roof_points(Pb, units, st)
                seed = ogr.CreateGeometryFromWkb(rec["geometry"])
                found = RF.outlines(R, seed, units, st) if len(R) else []
                if not found:  # (Fen's rounds 1 to 3: none of these was ever a building; most were trees)
                    bare.append(bid)
                    continue
                for k, o in enumerate(found):
                    if k:  # a roof apart from the first: a building of its own
                        rec = dict(rec, building_id=next_id, geometry=bytes(o[0].ExportToWkb()))
                        more.append({"building_id": next_id, "from": bid, "geometry": rec["geometry"].hex()})
                        next_id += 1
                    todo.append((rec, R, o))
            for rec, R, (poly, dirs, dirs_at) in todo:
                bid = rec["building_id"]
                plan = dict(
                    R=R,
                    outline=poly,
                    dirs=dirs,
                    dirs_at=dirs_at,
                    ring=_rings(poly)[0],
                    seen=[],
                    overhang=0.0,
                    outline_from="roof_edge",
                )
                if walls_mode == "scan":
                    sh0 = self._scan_shell(rec, hag, roles, units, ground_at)
                    if sh0 is not None and sh0.outline_from == "walls":
                        over = sh0.overhang or units.to_crs(st.overhang_m)
                        seen = [(w["p"], w["q"]) for w in sh0.walls if w["seen"] >= 0.3]
                        base = _poly(_offset_ring(np.asarray(sh0.outline), over))
                        sup = poly.Buffer(units.to_crs(0.5 * FT))
                        g = base.Buffer(0).Intersection(sup)
                        if g is not None and not g.IsEmpty() and g.GetArea() > 0.5 * poly.GetArea():
                            big = max(_rings(g), key=lambda r: abs(RF._signed_area(r)))
                            rr, _ = regularise_ring(
                                big,
                                dirs,
                                [],
                                units.to_crs(FT),
                                0,
                                join=units.to_crs(st.join_m),
                                min_edge=units.to_crs(st.min_edge_m),
                                dirs_at=dirs_at,
                            )
                            poly = _poly(_open_ring(rr))
                            wl = []
                            for a, b in seen:
                                a, b = np.asarray(a), np.asarray(b)
                                L = float(np.linalg.norm(b - a))
                                wl.append(
                                    {
                                        "a": float(np.degrees(np.arctan2(*(b - a)[::-1])) % 180),
                                        "p": a,
                                        "d": (b - a) / L,
                                        "t": (0.0, L),
                                    }
                                )
                            inset = _offset_ring(_rings(poly)[0], -over)
                            wr, _ = regularise_ring(
                                inset,
                                dirs,
                                wl,
                                units.to_crs(0.5 * FT),
                                units.to_crs(2.5 * FT),
                                join=units.to_crs(FT),
                                min_edge=units.to_crs(2 * FT),
                                dirs_at=dirs_at,
                                min_unseen=units.to_crs(5 * FT),
                            )
                            plan.update(
                                outline=poly,
                                ring=_open_ring(wr),
                                seen=seen,
                                overhang=round(over, 3),
                                outline_from="walls",
                            )
                        else:
                            say(
                                "info",
                                f"Building {bid}: the walls the ground-based scan saw don't match its roof; its "
                                "walls come straight down from the roof's edge.",
                            )
                    else:
                        say(
                            "info",
                            f"Building {bid}: the ground-based scan didn't see enough of its walls; its walls come "
                            "straight down from the roof's edge.",
                        )
                plans[bid] = plan
            if not plans:
                return {"shells": [], "msgs": msgs, "more": more, "bare": bare}
            # roofer, on all buildings at once
            p(0.35, "roofer: roof faces")
            rdir = self.work / "roofer"
            rdir.mkdir(exist_ok=True)

            def run_roofer():
                self._roofer_inputs(P, plans, units, rdir)
                faces = roofer_tool.run(
                    exe, rdir / "roof_points.las", rdir / "outlines.gpkg", rdir / "out", units.horizontal.metres
                )
                return {str(k): [np.asarray(r).tolist() for r in v] for k, v in faces.items()}

            try:
                faces = run_roofer()
            except RuntimeError as e:
                say("warn", f"{e} Buildings stay their roof outlines.")
                raise _NotKept(msgs) from e
            shells = []
            for i, (bid, pl) in enumerate(plans.items()):
                self._stop_if_cancelled()
                p(0.6 + 0.4 * i / len(plans), f"Checking building {bid}'s roof against the points")
                rings = [np.asarray(r) for r in faces.get(str(bid), [])]
                if not rings:
                    say("info", f"Building {bid}: roofer made no roof faces for it; it stays its roof outline.")
                    continue
                F, filled = RF.straighten(rings, pl["outline"])
                F, steps, notes = RF.tidy(F, pl["R"], units, st, pl["ring"])
                if filled:
                    notes.insert(0, f"{filled} notch(es) between the faces and the outline filled")
                walls = RF.walls_under(pl["ring"], F, ground_at, pl["seen"], units)
                shells.append(
                    RF.make_shell(
                        bid, pl["ring"], F, steps, walls, pl["R"], units, pl["outline_from"], pl["overhang"], notes
                    )
                )
                sh = shells[-1]
                sh.roof_outline = [[float(x), float(y)] for x, y in _open_ring(_rings(pl["outline"])[0])]
            return {"shells": [sh.as_dict() for sh in shells], "msgs": msgs, "more": more, "bare": bare}

        key = {
            "state": self._key("state"),
            "past": bool(past),
            "scan": self._key("scan") if st.walls == "scan" and "scan" in roles else None,
            "buildings": [(r["building_id"], r["geometry"].hex()) for r in bld.records if r.get("geometry")],
            "s": st.as_dict(),
            "shells": self.settings.shells.as_dict() if st.walls == "scan" else None,
            "roofer": [roofer_tool.VERSION, exe],
            "code": code("roofs", "shells", "lasraw", "pipelines", own=(*PDAL_STEP, "site_buildings", "roofer")),
        }
        try:
            res, _again = self._cached("roofs", key, [], compute)
        except _NotKept as e:
            res = {"shells": [], "msgs": e.msgs, "more": [], "bare": []}
        for kind, text in res["msgs"]:
            (rep.warn if kind == "warn" else rep.info)(text)
        from .shells import Shell

        shells = [Shell.from_dict(d) for d in res["shells"]]
        made = {sh.building_id for sh in shells}
        for m in res["more"]:
            if m["building_id"] in made:
                first = next(r for r in bld.records if r["building_id"] == m["from"])
                bld.records.append(dict(first, building_id=m["building_id"], geometry=bytes.fromhex(m["geometry"])))
        if res["bare"]:
            gone = set(res["bare"])
            bld.records = [r for r in bld.records if r["building_id"] not in gone]
            bld.ids.values[np.isin(bld.ids.values, list(gone))] = 0
            rep.info(
                f"{len(gone)} high, solid patches whose points lie on no flat or sloping surface aren't buildings "
                "(nearly always trees), and were left out."
            )
        for note in apply_shells(bld, shells, units):
            rep.info(note)
        v, sq = units.vertical.short, f"sq {units.horizontal.short}"
        for sh in bld.shells:
            rec = next(r for r in bld.records if r["building_id"] == sh.building_id)
            gz = rec.get("ground_z")
            hts = ""
            if gz is not None and sh.eave_z is not None and sh.roof_z is not None:
                hts = f"; eaves about {sh.eave_z - gz:.0f} {v} and the top {sh.roof_z - gz:.0f} {v} above the ground"
            how = (
                "walls straight down from the roof's edge"
                if sh.outline_from == "roof_edge"
                else f"walls from the ground-based scan (experimental), overhang {sh.overhang:.1f} "
                f"{units.horizontal.short}"
            )
            rep.info(
                f"Building {sh.building_id}: {len(sh.roofs)} roof faces (roofer), {len(sh.steps)} steps between roof "
                f"levels, {len(sh.walls)} walls, {how} ({rec['area']:,.0f} {sq}){hts}; the faces fit "
                f"{100 * sh.confidence:.0f}% of its roof points."
            )
            for note in sh.notes:
                rep.info(f"Building {sh.building_id}: {note}.")
        p.done("done")

    def _roofer_inputs(self, P, plans, units, rdir):
        """What roofer reads: the airborne scan's points around the buildings (2 ground, 6 roof inside an
        outline, 1 the rest) and the outlines (a GeoPackage with an id per building)."""
        from osgeo import ogr, osr

        from . import lasraw
        from .shells import _Ras, _region_mask

        H = pipelines.HAG
        cell = units.to_crs(0.5 * FT)
        xy = np.c_[P["X"], P["Y"]]
        ras = _Ras.around(xy, cell, cell * 4)
        inside = np.zeros((ras.h, ras.w), bool)
        for pl in plans.values():
            inside |= _region_mask(pl["outline"], ras)
        j, i, ok = ras.index(P["X"], P["Y"])
        ins = np.zeros(len(xy), bool)
        ins[ok] = inside[j[ok], i[ok]]
        cls = np.ones(len(xy), np.uint8)
        cls[np.abs(P[H]) < units.z_to_crs(0.5 * FT)] = 2
        roof = (
            ins
            & (P[H] > units.z_to_crs(self.settings.roofs.roof_min_m))
            & (P["ReturnNumber"] == P["NumberOfReturns"])
        )
        cls[roof] = 6
        wkt = self.units_wkt
        lasraw.write(rdir / "roof_points.las", P["X"], P["Y"], P["Z"], cls, wkt)
        path = rdir / "outlines.gpkg"
        if path.exists():
            path.unlink()
        srs = osr.SpatialReference()
        srs.ImportFromWkt(wkt)
        ds = ogr.GetDriverByName("GPKG").CreateDataSource(str(path))
        lyr = ds.CreateLayer("outlines", srs, ogr.wkbMultiPolygon)
        lyr.CreateField(ogr.FieldDefn("bid", ogr.OFTInteger))
        for bid, pl in plans.items():
            f = ogr.Feature(lyr.GetLayerDefn())
            f.SetField("bid", int(bid))
            f.SetGeometry(ogr.ForceToMultiPolygon(pl["outline"].Clone()))
            lyr.CreateFeature(f)
        ds = None

    def _reaching_in(self, whole, past, spec, units):
        """The buildings found past the boundary's line too, only those with 50 sq ft or more inside it."""
        ids = np.where(past["touched"], whole.ids.values[past["win"]], 0).astype(np.int64)
        cells = np.bincount(ids.ravel(), minlength=len(whole.records) + 1)
        least = units.to_crs(units.to_crs(50 * FT * FT)) / spec.cell_area
        keep = [r for r in whole.records if cells[r["building_id"]] >= least]
        new = np.zeros(len(cells), np.int64)
        for k, r in enumerate(keep, start=1):
            new[r["building_id"]] = k
            r["building_id"] = k
        past["buildings"] = np.nan_to_num(whole.ids.values) > 0
        return Buildings(Grid(spec, new[ids].astype(float)), keep, whole.notes)
