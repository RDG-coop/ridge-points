"""The trees: the airborne canopy, trunks traced from the ground up, crowns grown in 3D.

A part of a run (site.SiteJob), which holds the settings, the report and the work folder.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from . import crowns3d as C3
from . import gpkg, pipelines
from .grids import Grid
from .steps import PDAL_STEP, code, file_hash_array
from .trees import canopy, find_trees
from .trunks import RULES as TRACE_RULES
from .trunks import trace

FT = pipelines.FT


TALL_FT = 50.0  # an airborne tree this high or more is kept where no trunk was seen (_no_trunk_there)


class TreesPart:
    """The trees: the airborne canopy, trunks traced from the ground up, crowns grown in 3D."""

    def _around(self, past, chm, bld, units):
        """The airborne canopy to a little past the boundary's line (trees.Around), or None without a boundary."""
        from . import rasterops as ro
        from .trees import Around

        if past is None:
            return None
        spec, big, pad, win, touched = chm.spec, past["spec"], past["pad"], past["win"], past["touched"]
        vals = past["top"].values.copy()
        if past.get("buildings") is not None:
            vals[ro.dilate(past["buildings"], max(1, int(np.ceil(units.to_crs(3 * FT) / spec.cell))))] = np.nan
        core = ro.erode(touched, 2)  # a cell on the line has only some of its points: out there it has them all
        vals[win] = np.where(core, chm.values, np.fmax(chm.values, vals[win]))
        if bld is not None:
            b = ro.dilate(np.nan_to_num(bld.ids.values) > 0, max(1, int(np.ceil(units.to_crs(3 * FT) / spec.cell))))
            vals[win][b] = np.nan
        return Around(Grid(big, vals), pad, touched)

    def _trees(self, ground, grids, hag, roles, units, spec, ground_grid, bld, gpkg_path, p, past=None):
        """The airborne scan's trees (the canopy method) everywhere; trees traced from the trunk up where
        the ground-based scan covers them well, their crowns grown in 3D with the airborne scan's trees
        competing. Returns (Trees, the TreeID slabs or None)."""
        from .grids import Grid as _Grid

        st, rep, H = self.settings, self.report, pipelines.HAG
        self._stop_if_cancelled()
        p(
            0.0,
            "Trees from the canopy the ground scans saw" if self.alone else "Trees from the airborne scan's canopy",
        )
        if self.alone:
            rep.warn(
                "Tree heights come from the ground scans alone: a tree whose top was hidden is taller than given."
            )
        chm = canopy(
            [grids[("state", "top")], grids.get(("scan", "top"))], bld.ids if bld else None, units.to_crs(3 * FT)
        )
        low = grids[("state", "low")].values
        if ("scan", "low") in grids:
            low = np.fmin(low, grids[("scan", "low")].values)
        previous, note = gpkg.previous_trees(gpkg_path, "canopy")
        traced_before, _n = gpkg.previous_trees(gpkg_path, "traced")
        if note:
            rep.warn(note)
        edits = gpkg.read_edits(gpkg_path)
        if edits:
            rep.info(f"Re-applying your {len(edits)} tree edits from earlier (to the airborne scan's trees).")
        sources = ", ".join(Path(s.header.path).name for s in ground.scans)
        dbh_h = round(units.z_to_crs(st.stems.dbh_height_m), 3)
        trs = find_trees(
            chm,
            ground_grid,
            units,
            st.trees,
            state_top=None if self.alone else grids[("state", "top")],
            low=_Grid(spec, low),
            stems=[],
            previous=previous,
            sources=sources,
            dbh_height=dbh_h,
            buildings=bld.ids if bld else None,
            edits=edits,
            base_height=round(units.z_to_crs(st.trees.base_height_m), 3),
            around=self._around(past, chm, bld, units),
        )
        for note in trs.notes:
            rep.info(note)
        for r in trs.records:
            r.setdefault("method", "canopy")
            r.setdefault("crown_from", "points")
        from .trees import join_narrow

        joined = join_narrow(trs, units)
        if joined:
            rep.info(
                f"{joined} of the airborne scan's trees much narrower than they are tall joined the tree beside them "
                "(one tree's crown cut into several)."
            )
        trs.trunks = []
        if "scan" not in roles:
            rep.skipped(
                "Trees traced from the trunk up: there is no ground-based scan, so every tree comes from the "
                "airborne scan's canopy."
            )
            self._tree_summary(trs, 0, 0, units)
            return trs, None
        # trunks traced in the ground-based scan
        self._stop_if_cancelled()
        lo, hi = units.z_to_crs(0.75 * FT), units.z_to_crs((st.trace.top_ft + 0.5) * FT)
        key = {
            "scan": self._key("scan"),
            "s": st.trace.as_dict(),
            "rules": TRACE_RULES,
            "code": code("trunks", "taper", "pipelines", own=(*PDAL_STEP, "site_trees")),
        }

        def make_trace():
            p(0.05, "Reading the ground-based scan's trunks (1 to 40 ft up)")
            pts = self.runner.read(hag["scan"], [pipelines.NOT_NOISE, f"{H}[{lo:.3f}:{hi:.3f}]"], (H,))
            return trace(pts["X"], pts["Y"], pts[H], units, st.trace, p.part(0.1, 0.5, "Trunks: "))

        tr, _again = self._cached("trunks", key, [], make_trace)
        c = tr["counts"]
        rep.info(
            f"Trunks traced in the ground-based scan: {c['trunks']} trunks from the ground and {c['loose']} short "
            f"or partly hidden stems, in {c['trees']} trees ({c['multi_stem']} with several stems sharing a trunk "
            f"below, "
            f"{c['forks']} forks traced above); {c['rings']:,} round slices found."
        )
        w = c.get("widths") or {}
        if w.get("measured") or w.get("evened"):
            rep.info(
                f"A trunk only narrows going up: {w['measured'] + w['evened']:,} stems had a round slice wider "
                f"than one below it. {w['measured']:,} were measured again as whole trunks; {w['evened']:,} showed "
                f"too little bark for that, so their own widths were evened out and they count as less sure. "
                f"{w['left_out']:,} slices showing no bark at the trunk's width were left out."
            )
        if w.get("swelling"):
            rep.info(
                f"{w['swelling']:,} stems kept getting wider going up, as no trunk does (likely a ring round several "
                "stems, or brush): kept as less sure; worth a look."
            )
        weight = _Grid.read(ground.outputs["weight"], expect=spec) if ground.outputs.get("weight") else None
        kept, dropped = C3.keep_traced(tr["trees"], weight)
        wrong = C3.not_trees(
            kept, tr["chains"], None if self.alone else grids[("state", "top")], bld.ids if bld else None, units
        )
        if wrong:
            kept = [t for i, t in enumerate(kept) if i not in wrong]  # (numbered later)
            for why in sorted(set(wrong.values())):
                n = sum(w == why for w in wrong.values())
                rep.info(f'{n} traced "tree(s)" not counted: {why}.')
        rep.info(
            f"Traced trees kept: {len(kept)}; {len(dropped)} left to the airborne scan's trees (their trunk showed "
            "fewer than 5 good round slices)."
        )
        if trs.outside and kept:  # (its trunk was traced inside: it is counted, with its own crown)
            from osgeo import ogr

            def stands_in(g):
                pts = [ogr.CreateGeometryFromWkt(f"POINT ({t['x']} {t['y']})") for t in kept]
                return any(g.Contains(q) for q in pts)

            trs.outside = [w for w in trs.outside if not stands_in(ogr.CreateGeometryFromWkb(w))]
        pts_path = self.work / "crown_points.npz"
        pkey = {
            "scan": self._key("scan"),
            "state": None if self.alone else self._key("state"),
            "b": None if bld is None else file_hash_array(bld.ids.values),
            "code": code("pipelines", "rasterops", own=(*PDAL_STEP, "site_trees")),
        }

        def read_points():
            p(0.5, "Reading the points for growing crowns")
            floor = units.z_to_crs(1 * FT)
            conds = [pipelines.NOT_NOISE, pipelines.NOT_GROUND, f"{H}[{floor:.3f}:]"]
            sc = self.runner.read(hag["scan"], conds, (H,), step=4)
            if not len(sc["X"]):
                np.savez(pts_path, X=[], Y=[], H=[], extent=np.zeros(4))
                return {"points": 0, "scan_points": 0}
            x0, x1 = float(sc["X"].min()), float(sc["X"].max())
            y0, y1 = float(sc["Y"].min()), float(sc["Y"].max())
            pad = units.to_crs(45 * FT)
            box = [f"X[{x0 - pad:.3f}:{x1 + pad:.3f}]", f"Y[{y0 - pad:.3f}:{y1 + pad:.3f}]"]
            if self.alone:
                sa = {k: np.zeros(0) for k in ("X", "Y", H)}
            else:
                sa = self.runner.read(hag["state"], conds + box, (H,))
            X, Y = np.r_[sc["X"], sa["X"]], np.r_[sc["Y"], sa["Y"]]
            Hh = np.r_[sc[H], sa[H]]
            if bld is not None:  # building points aren't crowns
                from . import rasterops as ro

                b = ro.dilate(np.nan_to_num(bld.ids.values) > 0, 1)
                r, cc = spec.index(X, Y)
                inb = np.zeros(len(X), bool)
                ok = r >= 0
                inb[ok] = b[r[ok], cc[ok]]
                X, Y, Hh = X[~inb], Y[~inb], Hh[~inb]
            np.savez(pts_path, X=X, Y=Y, H=Hh, extent=np.array([x0, y0, x1, y1]))
            return {"points": int(len(X)), "scan_points": int(len(sc["X"]))}

        got, _again = self._cached("crown_points", pkey, [str(pts_path)], read_points)
        if not (got or {}).get("scan_points", 1):  # (Fen 261219: this crashed the run)
            rep.warn(
                "The ground-based scan has no points more than a foot above the ground, so no tree could be traced "
                "in it: every tree comes from the airborne scan's canopy. Check that the scan is in its place and at "
                "its height."
            )
            self._tree_summary(trs, 0, 0, units)
            return trs, None

        taken = C3.taken_state_trees(kept, tr["chains"], trs.crown_ids)
        d = np.load(pts_path)
        walked = C3.tops_on_trunks(
            [r for r in trs.records if r["tree_id"] not in taken], kept, tr["chains"], d["X"], d["Y"], d["H"], units
        )
        del d
        if walked:
            rep.info(
                f"{len(walked)} of the airborne scan's trees are the tops of traced trees: walked down through the "
                "points, their top lands on a traced trunk."
            )
            taken.update(walked)
        # an airborne tree standing where the scan saw the ground all round, and no trunk, isn't one (Fen's round 7:
        # of five, four were a building, a power line, a shrub and something else, and one was part of a neighbour)
        aside = set(taken)
        bare = self._no_trunk_there([r for r in trs.records if r["tree_id"] not in taken], units, spec)
        if bare:
            aside |= bare
            trs.records = [r for r in trs.records if r["tree_id"] not in bare]
            trs.crowns = {k: v for k, v in trs.crowns.items() if k not in bare}
            trs.ids.values[np.isin(trs.ids.values, list(bare))] = 0
            rep.info(
                f"{len(bare)} tree(s) of the airborne scan's stand where the ground-based scan saw the ground all "
                "round and no trunk: not counted. Their points went to the trees whose trunks they join, or to none."
            )
        taken_tops = {}
        for sid in taken:  # where the airborne scan's tree's top was (it seeds the trunk's crown below it)
            rec = next((r for r in trs.records if r["tree_id"] == sid), None)
            if rec is not None and rec.get("height"):
                taken_tops[sid] = rec["height"]
        if taken:
            trs.records = [r for r in trs.records if r["tree_id"] not in taken]
            trs.crowns = {k: v for k, v in trs.crowns.items() if k not in taken}
            for t in taken:
                trs.ids.values[trs.ids.values == t] = 0
            rep.info(f"{len(taken)} of the airborne scan's trees step aside for trees traced from their trunk.")
        # ids for the traced trees: an earlier run's number where the same trunk is found again
        used = {r["tree_id"] for r in trs.records}
        nxt = max([*used, *(t[2] for t in previous), *(t[2] for t in traced_before), 0]) + 1
        for t in kept:
            best = None
            for px, py, pid in traced_before:
                d = np.hypot(px - t["x"], py - t["y"])
                if d < units.to_crs(3 * FT) and pid not in used and (best is None or d < best[0]):
                    best = (d, pid)
            if best:
                t["tree_id"] = best[1]
            else:
                t["tree_id"] = nxt
                nxt += 1
            used.add(t["tree_id"])
        # crowns grown in 3D
        lab_path = self.work / "crowns3d.npz"
        state_seeds = [
            (r["tree_id"], round(r["x"], 2), round(r["y"], 2), r.get("height"), r.get("canopy_width"))
            for r in trs.records
        ]
        key = {
            "trunks": key,
            "kept": [(t["tree_id"], t["members"]) for t in kept],
            "state": state_seeds,
            "crowns": file_hash_array(trs.crown_ids.values),
            "taken": sorted(aside),
            "rules": C3.RULES,
            "forest": st.forest_crowns,
            "code": code("crowns3d", own=("site_trees",)),
        }

        def make_crowns():
            d = np.load(pts_path)
            X, Y, Hh, (x0, y0, x1, y1) = d["X"], d["Y"], d["H"], d["extent"]
            seeds, reach, axes = [], {}, []
            over = C3.canopy_over(X, Y, Hh, units)
            for t in kept:
                axis = np.vstack([np.asarray(tr["chains"][m])[:, 1:3] for m in t["members"]])
                for m in t["ground_stems"]:
                    up = C3.carried_on(tr["chains"][m], t["dbh_in"], over(t["x"], t["y"]), units)
                    if up:
                        axes.append((t["tree_id"], up))
                        axis = np.vstack([axis, np.asarray(up)[:, :2]])
                reach[t["tree_id"]] = (C3.reach_of(t["dbh_in"], units), axis, True)
                for m in t["members"]:
                    for ring in tr["chains"][m]:  # the centre and round the bark (a wide trunk is hollow to a scan)
                        seeds.append((ring[1], ring[2], ring[0], t["tree_id"]))
                        for a in np.linspace(0, 2 * np.pi, 8, endpoint=False):
                            seeds.append(
                                (ring[1] + ring[3] * np.cos(a), ring[2] + ring[3] * np.sin(a), ring[0], t["tree_id"])
                            )
            r, cc = trs.crown_ids.spec.index(X, Y)
            crown_of = np.zeros(len(X), np.int64)
            ok = r >= 0
            crown_of[ok] = np.nan_to_num(trs.crown_ids.values[r[ok], cc[ok]]).astype(np.int64)
            for sid, height in taken_tops.items():  # a taken state tree's top: the nearest trunk under it
                top = np.flatnonzero((crown_of == sid) & (Hh >= 0.85 * height))
                under = taken[sid]
                for q in top[::3][:60]:
                    t = min(under, key=lambda t: np.hypot(t["x"] - X[q], t["y"] - Y[q]))
                    seeds.append((X[q], Y[q], Hh[q], t["tree_id"]))
            for rec in trs.records:
                if not rec.get("height"):
                    continue
                top = np.flatnonzero((crown_of == rec["tree_id"]) & (Hh >= 0.85 * rec["height"]))
                for q in top[::3][:60]:
                    seeds.append((X[q], Y[q], Hh[q], rec["tree_id"]))
                w = rec.get("canopy_width") or units.to_crs(30 * FT)
                reach[rec["tree_id"]] = (w / 2 + units.to_crs(6 * FT), np.array([[rec["x"], rec["y"]]]), False)
            if seeds:
                lab = C3.grow(
                    X,
                    Y,
                    Hh,
                    np.array(seeds, dtype=float),
                    reach,
                    units,
                    (x0, y0, x1, y1),
                    p.part(0.55, 0.9, ""),
                    axes=axes,
                )
            else:
                lab = np.zeros(len(X), np.int64)
            C3.fill_unlabelled(X, Y, Hh, lab, units, crown_of, aside)
            body = C3.whole_trees(X, Y, Hh, lab, units, axes)
            rings = {
                t["tree_id"]: np.vstack([np.asarray(tr["chains"][m])[:, :4] for m in t["members"]]) for t in kept
            }
            closed = []
            if st.forest_crowns == "trunks":
                closed = sorted(C3.in_closed_canopy(X, Y, Hh, lab, [t["tree_id"] for t in kept], units))
                ways = {}
                for t in kept:
                    stem = max(t["ground_stems"], key=lambda m: tr["chains"][m][-1][0])
                    up = next((np.asarray(a).tolist() for i, a in axes if i == t["tree_id"]), [])
                    ways[t["tree_id"]] = [(r[1], r[2], r[0]) for r in tr["chains"][stem]] + up
                dbh = {t["tree_id"]: t["dbh_in"] for t in kept}
                C3.share_by_trunks(X, Y, Hh, lab, [(i, dbh[i], ways[i]) for i in closed], units)
            C3.low_by_the_trunk(X, Y, Hh, lab, rings, units, [r["tree_id"] for r in trs.records])
            np.savez_compressed(lab_path, X=X, Y=Y, H=Hh, lab=lab, extent=np.array([x0, y0, x1, y1]))
            return {"labelled": int((lab > 0).sum()), "one_body": body, "closed": [int(i) for i in closed]}

        key["points"] = pkey
        c3, _again = self._cached("crowns3d", key, [str(lab_path)], make_crowns)
        body = (c3 or {}).get("one_body") if isinstance(c3, dict) else None
        by_size = set((c3 or {}).get("closed") or ()) if isinstance(c3, dict) else set()
        if by_size:
            rep.info(
                f"{len(by_size)} traced trees stand in closed canopy, where one tree's branches can't be told from "
                "the next one's: the canopy is shared out round their trunks by DBH. Their crowns are estimates "
                "(crown_from: trunk size)."
            )
        if body and body["pieces"]:
            rep.info(
                f"Trees kept in one piece: {body['pieces']:,} stray bits of crown (not joined to the rest of their "
                f"tree) went to the tree they touch, {body['moved']:,} points"
                + (
                    f"; {body['kept_apart']} touching no other tree stayed with theirs."
                    if body["kept_apart"]
                    else "."
                )
            )
        d = np.load(lab_path)
        X, Y, Hh, lab, ext = d["X"], d["Y"], d["H"], d["lab"], d["extent"]
        # not trees after all (Fen's rounds 7 and 8): stretches of power line, and "trunks" far too thick for their
        # height (a power pole with its wires came out 54 in thick and 35 ft tall; stubs and boulders)
        lines = C3.wires(X, Y, Hh, lab, trs.records, units)
        stubs = C3.strung(X, Y, Hh, lab, [t["tree_id"] for t in kept], units)  # (a pole and its wires)
        for t in kept:
            tall = C3.measure(*(v[lab == t["tree_id"]] for v in (X, Y, Hh)), units)["height"]
            if tall and tall / units.z_to_crs(FT) < 8.5 * t["dbh_in"] / 12:
                stubs.add(t["tree_id"])
        if lines or stubs:
            lab = np.where(np.isin(lab, list(lines | stubs)), 0, lab)
            kept = [t for t in kept if t["tree_id"] not in stubs]
            trs.records = [r for r in trs.records if r["tree_id"] not in lines]
            trs.crowns = {k: v for k, v in trs.crowns.items() if k not in lines}
            trs.ids.values[np.isin(trs.ids.values, list(lines))] = 0
            for n, what in (
                (len(lines), "stretch(es) of power line taken for trees"),
                (len(stubs), '"trunk(s)" far too thick for their height, or carrying wires (poles, stubs, boulders)'),
            ):
                if n:
                    rep.info(f"{n} {what}: not counted.")
        p(0.92, "Measuring the traced trees")
        recs, crowns, stems, trunks = [], {}, [], []

        for t in kept:
            m = lab == t["tree_id"]
            meas = C3.measure(X[m], Y[m], Hh[m], units)
            gz = ground_grid.values[
                spec.index(np.array([t["x"]]), np.array([t["y"]]))[0][0],
                spec.index(np.array([t["x"]]), np.array([t["y"]]))[1][0],
            ]
            rec = dict(
                tree_id=int(t["tree_id"]),
                x=t["x"],
                y=t["y"],
                ground_z=float(gz) if np.isfinite(gz) else None,
                **meas,
                dbh=round(t["dbh"], 3),
                dbh_height=dbh_h,
                dbh_fit=round(t["fit"], 2),
                base_diameter=None,
                base_height=None,
                trunk_count=len(t["ground_stems"]),
                confidence=t["conf"],
                trunk_found="traced",
                understory=0,
                edited=None,
                source=sources,
                method="traced",
                crown_from="trunk size" if t["tree_id"] in by_size else "points",
                forks=t["forks"],
                dbh_estimated=int(t["dbh_estimated"]),
                trunk_sure=0 if t["loose"] or t.get("uneven") else 1,
            )
            recs.append(rec)
            wkb = C3.outline_of(X[m], Y[m], units)
            if wkb is not None:
                crowns[rec["tree_id"]] = wkb
            for mbr in t["members"]:
                rings = np.asarray(tr["chains"][mbr])
                kind = "ground" if mbr in t["ground_stems"] else "fork"
                r_, c_ = spec.index(rings[:, 1], rings[:, 2])
                gzs = np.where(r_ >= 0, ground_grid.values[np.maximum(r_, 0), np.maximum(c_, 0)], np.nan)
                gzs = np.where(np.isfinite(gzs), gzs, rec["ground_z"] if rec["ground_z"] is not None else 0.0)
                trunks.append(
                    dict(
                        tree_id=rec["tree_id"],
                        kind=kind,
                        ground_z=0.0,
                        rings=np.c_[rings[:, 0] + gzs, rings[:, 1:4]].tolist(),
                    )
                )
                if kind == "ground":
                    j = tr["judged"][mbr]
                    stems.append(
                        dict(
                            tree_id=rec["tree_id"],
                            role="trunk",
                            kind="dbh",
                            at=dbh_h,
                            x=j["x"],
                            y=j["y"],
                            dbh=j["dbh"],
                            dbh_fit=round(j["fit"], 2),
                            points=None,
                        )
                    )
        trs.records += recs
        trs.crowns.update(crowns)
        trs.stems = stems
        trs.trunks = trunks
        # The TreeID slabs cover only where crowns were grown (the ground-based scans' extent): a whole state
        # tile in 3D would need gigabytes. Elsewhere TreeID comes from the airborne scan's crowns (2D).
        from .grids import GridSpec

        c0 = max(0, int(np.floor((ext[0] - spec.xmin) / spec.cell)))
        c1 = min(spec.width, int(np.ceil((ext[2] - spec.xmin) / spec.cell)))
        r0 = max(0, int(np.floor((spec.ymax - ext[3]) / spec.cell)))
        r1 = min(spec.height, int(np.ceil((spec.ymax - ext[1]) / spec.cell)))
        win = GridSpec(spec.xmin + c0 * spec.cell, spec.ymax - r1 * spec.cell, spec.cell, c1 - c0, r1 - r0, spec.wkt)
        region = np.ones(win.shape, bool)
        arr, step, bands = C3.slabs(win, X, Y, Hh, lab, np.zeros(win.shape), region, units)
        # (as the clouds are labelled: the slabs also give a crown the points close by that growing left out)
        final = C3.labels_in(win, arr, step, X, Y, Hh, lab)
        again = C3.redraw(
            [r for r in trs.records if r.get("method") == "canopy" and not r.get("understory")],
            X,
            Y,
            Hh,
            final,
            ext,
            trs.crown_ids,
            chm,
            units,
        )
        bare = 0
        for r in trs.records:
            wkb, fields = again.get(r["tree_id"], (None, None))
            if wkb is not None:
                trs.crowns[r["tree_id"]] = wkb
                r.update(fields)
            elif fields is not None and not r.get("edited"):
                bare += 1
                r["confidence"] = min(r.get("confidence") or 0.0, 0.2)
        if again:
            rep.info(
                f"{len(again) - bare} of the airborne scan's trees had their outline and width drawn again from the "
                "points they ended up with, once crowns were grown in 3D."
            )
        if bare:
            rep.info(
                f"{bare} more kept almost no points of their own (their neighbours' crowns took them): they keep "
                "their first outline, with confidence 0.2 at most. Check whether they are trees."
            )
        paths = C3.write_slabs(self.work / "tree_slabs.tif", win, arr)
        slabs = pipelines.Slabs(paths, 0.0, round(step, 4), bands, (win.xmin, win.ymin, win.xmax, win.ymax))
        self._tree_summary(trs, len(recs), len(kept), units)
        return trs, slabs

    def _no_trunk_there(self, records, units, spec) -> set:
        """The trees (no trunk known) that stand where the ground-based scan has ground points in at least half of the
        8 ft round them, as it has round 9 in 10 of the trunks it traced. Trees TALL_FT high or more are kept: under
        them the scan sees the ground and still misses trunks in the brush (Fen's round 9, Farmhouse: seven trees of
        60 to 79 ft, among them a huge one between the house and the street, were taken away; the trees the rule was
        made for were 18 to 47 ft)."""
        tif = self.work / "scan_ground_count.tif"
        if not tif.is_file():
            return set()
        seen = np.nan_to_num(Grid.read(tif, expect=spec).values) > 0
        n = max(1, int(round(units.to_crs(8 * FT) / spec.cell)))
        yy, xx = np.mgrid[-n : n + 1, -n : n + 1]
        yy, xx = yy[yy**2 + xx**2 <= n * n], xx[yy**2 + xx**2 <= n * n]
        out = set()
        tall = units.z_to_crs(TALL_FT * FT)
        for rec in records:
            r, c = spec.index(np.array([rec["x"]]), np.array([rec["y"]]))
            if r[0] < 0 or rec.get("edited") or (rec.get("height") or 0) >= tall:
                continue
            rr, cc = r[0] + yy, c[0] + xx
            ok = (rr >= 0) & (rr < spec.height) & (cc >= 0) & (cc < spec.width)
            if seen[rr[ok], cc[ok]].sum() >= 0.5 * len(yy):
                out.add(rec["tree_id"])
        return out

    def _tree_summary(self, trs, traced: int, kept: int, units):
        canopy_n = sum(1 for r in trs.records if r.get("method") == "canopy")
        loose = sum(1 for r in trs.records if r.get("method") == "traced" and not r.get("trunk_sure"))
        low = sum(1 for r in trs.records if (r.get("confidence") or 0) < 0.5)
        whose = "the ground scans'" if self.alone else "the airborne scan's"
        self.report.info(
            f"Trees: {len(trs.records)} in all; {traced} traced from the trunk up ({loose} of them less sure: "
            f"short or partly hidden stems), {canopy_n} from {whose} canopy; {low} with confidence "
            "under 0.5 "
            "(worth checking)."
        )
