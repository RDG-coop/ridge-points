"""Tests for the engine's objects: the stage registry, sources, the job record, the as-measured
cloud, and the CRS written into LAZ files. No scan data needed.
    python -m unittest discover -s engine/tests -t engine   (from the repository, src on the path)
"""

from __future__ import annotations

import json
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

from points_engine import jobs, sources, stages


class Registry(unittest.TestCase):
    def test_a_stage_reads_only_earlier_stages(self):
        seen = set()
        for k in stages.all_stages():
            self.assertTrue(set(k.reads) <= seen, k.name)
            seen.add(k.name)

    def test_registering_twice_or_out_of_order_is_refused(self):
        with self.assertRaises(ValueError):
            stages.register(stages.StageKind("clean", "clean", "again"))
        with self.assertRaises(ValueError):
            stages.register(stages.StageKind("new_one", "x", "t", reads=("not_there",)))

    def test_every_stage_has_a_module_and_plain_words(self):
        import importlib.util

        for k in stages.all_stages():
            self.assertTrue(k.title, k.name)
            self.assertIsNotNone(importlib.util.find_spec(f"points_engine.scan.{k.module}"), k.name)

    def test_classification_reads_the_unsmoothed_cloud(self):
        # the export waits for the as-measured cloud, and that cloud does not wait for smoothing
        self.assertIn("asmeasured", stages.get("export").reads)
        self.assertEqual(stages.get("asmeasured").reads, ("cloud",))


class Sources(unittest.TestCase):
    def test_a_recording_and_a_cloud_are_told_apart(self):
        d = Path(tempfile.mkdtemp())
        rec = d / "House Scan 2026"
        (rec / "calibration").mkdir(parents=True)
        (rec / "calibration" / "calib.json").write_text("{}")
        cloud = d / "tripod.laz"
        cloud.write_bytes(b"")
        r, c = sources.detect(rec), sources.detect(cloud)
        self.assertIsInstance(r, sources.RavenRecording)
        self.assertEqual(r.name, "HouseScan2026")
        self.assertFalse(r.has_gnss)
        self.assertTrue(r.problems())  # no bags: said, not hidden
        self.assertIsInstance(c, sources.PlainCloud)
        self.assertNotIn("trajectory", c.stage_names())  # a finished cloud has no path to work out

    def test_something_else_is_refused_in_plain_words(self):
        d = Path(tempfile.mkdtemp())
        (d / "notes.docx").write_bytes(b"")
        with self.assertRaises(ValueError) as e:
            sources.detect(d / "notes.docx")
        self.assertIn("Raven recording", str(e.exception))
        with self.assertRaises(ValueError):
            sources.detect(d / "missing")


class Record(unittest.TestCase):
    def test_the_record_follows_a_run_and_survives_a_restart(self):
        work = Path(tempfile.mkdtemp())
        plan = [
            jobs.Step("ingest", "run"),
            jobs.Step("masks", "run"),
            jobs.Step("person_masks", "skip", "not installed"),
        ]
        rec = jobs.JobRecord(work)
        rec.begin(plan, {})
        rec.stage("ingest", jobs.RUNNING)
        self.assertEqual(jobs.JobRecord.read(work)["now"], "ingest")
        rec.stage("ingest", jobs.DONE, minutes=1.5)
        self.assertEqual(jobs.JobRecord.read(work)["progress"], 0.5)  # skipped stages don't count
        rec.stage("masks", jobs.FAILED, why="out of memory")
        rec.end(failed="Masking failed")
        again = jobs.JobRecord(work)  # a new process reads what the old one left
        self.assertEqual(again.data["state"], jobs.FAILED)
        self.assertEqual(again.data["stages"]["ingest"]["minutes"], 1.5)
        self.assertFalse((work / "job.json.part").exists())

    def test_a_plan_runs_nothing_and_restarts_after_what_is_done(self):
        from points_engine.scan import run as R

        work = Path(tempfile.mkdtemp())
        job = jobs.Job(work, raw=work / "raw", until="trajectory", skip=["person_masks"])
        self.assertEqual(
            [(s.name, s.action) for s in job.plan()],
            [("ingest", "run"), ("masks", "run"), ("person_masks", "skip"), ("trajectory", "run")],
        )
        self.assertEqual(list(work.iterdir()), [])
        mk = R.marker("ingest", work, None)
        mk.parent.mkdir()
        mk.write_text("{}")
        self.assertEqual(job.plan()[0].action, "done")
        with self.assertRaises(KeyError):
            jobs.Job(work, until="no_such_stage")


class DoneMarkers(unittest.TestCase):
    def test_numpy_values_are_written_as_plain_ones(self):
        # 2026-12-10: fitting to airborne lidar stopped at its very end, writing a numpy True
        from points_engine.scan.common import Stage

        st = Stage(Path(tempfile.mkdtemp()), "x")
        st.start()
        st.finish({"accepted": np.bool_(True), "shift": np.float32(1.5), "n": np.int64(3), "v": np.array([1.0, 2.0])})
        d = json.loads(st.marker.read_text())
        self.assertEqual((d["accepted"], d["shift"], d["n"], d["v"]), (True, 1.5, 3, [1.0, 2.0]))


class TransformPointHeight(unittest.TestCase):
    def test_a_transform_point_placement_takes_its_height_from_the_airborne_ground(self):
        # 2026-12-10: the Woodland barn, placed by transform points, sat 945 ft below its real
        # elevation: transform points carry no height. One offset from the airborne ground.
        from points_engine.scan.align_3dep import ground_offset
        from points_engine.scan.common import placement

        rng = np.random.default_rng(3)
        xy = rng.uniform(0, 60, (40000, 2))
        slope = 0.05 * xy[:, 0]
        G = np.c_[rng.uniform(0, 60, (9000, 2)), np.zeros(9000)]
        G[:, 2] = 250.0 + 0.05 * G[:, 0]  # the airborne ground, at its real elevation
        S = np.c_[xy, slope + rng.normal(0, 0.02, 40000)]  # our ground, heights from the walk's start
        roof = np.c_[rng.uniform(20, 30, (4000, 2)), np.full(4000, 6.0)]  # a roof faces up too
        dz, n, spread = ground_offset(np.vstack([S, roof]), np.ones(44000), G)
        self.assertAlmostEqual(-dz, 250.0, delta=0.05)  # the roof doesn't pull it
        self.assertLess(spread[1] - spread[0], 0.5)
        # the placement carries the offset only when it was accepted
        work = Path(tempfile.mkdtemp())
        for d in ("georeference", "ties", "tiesheight"):
            (work / d).mkdir()
        (work / "georeference" / "transform.json").write_text(json.dumps({"local_origin_utm": [0, 0, 0]}))
        ties = {
            "source": "ties",
            "correction_utm": np.eye(4).tolist(),
            "local_origin_utm": [0, 0, 0],
            "utm_epsg": 32618,
            "out_epsg": 6590,
            "why": "transform points",
        }
        (work / "ties" / "placement.json").write_text(json.dumps(ties))
        (work / "tiesheight" / "height.json").write_text(json.dumps({"accepted": False, "up_m": 250.0}))
        self.assertEqual(placement(work)["correction_utm"][2][3], 0.0)
        self.assertFalse(placement(work).get("heights_are_elevations"))
        (work / "tiesheight" / "height.json").write_text(json.dumps({"accepted": True, "up_m": 250.0}))
        p = placement(work)
        self.assertEqual(p["correction_utm"][2][3], 250.0)
        self.assertTrue(p["heights_are_elevations"])
        self.assertEqual(p["correction_utm"][0][:3], [1.0, 0.0, 0.0])  # nothing turned or stretched


class HeightDrift(unittest.TestCase):
    def test_slow_drift_is_followed_and_local_features_are_not(self):
        # the Woodland barn walk: 4 ft high at the start, 2 ft low at the end, against airborne ground
        from points_engine.scan.path_height import smooth_error, spread

        t = np.arange(0, 800.0, 1.0)
        drift = 1.2 - 2.0 * t / 800 + 0.3 * np.sin(t / 120)  # metres, slow
        e = drift + np.random.default_rng(4).normal(0, 0.05, len(t))
        e[300:308] += 1.0  # eight seconds on a porch: the "ground" under the scanner is a floor
        e[500:520] = np.nan  # under a roof: the airborne scan has no ground there
        slow = smooth_error(t, e)
        self.assertLess(np.abs(slow - drift)[40:-40].max(), 0.12)  # the drift, to 5 in
        self.assertLess(abs(slow[304] - drift[304]), 0.15)  # the porch didn't pull it
        left = e - slow
        self.assertLess(spread(np.delete(left, np.r_[300:308])), 0.25)
        self.assertGreater(left[304], 0.8)  # the porch is still a porch: local things are kept
        self.assertIsNone(smooth_error(t, np.full(len(t), np.nan)))

    def test_a_correction_must_improve_the_half_it_never_saw(self):
        # pure noise has no slow part: fitted on alternate blocks it doesn't help the other blocks
        from points_engine.scan.path_height import BLOCK_S, HELD_OUT_GAIN, smooth_error, spread

        t = np.arange(0, 600.0, 1.0)
        block = (t // BLOCK_S).astype(int) % 2
        noise = np.random.default_rng(5).normal(0, 0.3, len(t))
        fit = smooth_error(t, np.where(block == 0, noise, np.nan))
        self.assertGreater(spread((noise - fit)[block == 1]), HELD_OUT_GAIN * spread(noise[block == 1]))
        drift = 2.0 * t / 600 + noise * 0.2
        fit = smooth_error(t, np.where(block == 0, drift, np.nan))
        self.assertLess(spread((drift - fit)[block == 1]), HELD_OUT_GAIN * spread(drift[block == 1]))

    def test_two_passes_over_one_place_move_up_and_down_together(self):
        """Fen 261221, Farmhouse: the height correction followed each pass on its own and pulled two passes that the
        path correction had brought within 0.3 ft a foot apart. Kept together at each return, still following the
        ground between them."""
        from points_engine.scan.path_height import RETURN_WINDOW_S, keep_returns, smooth_error

        t = np.arange(0, 400.0, 1.0)
        e = 0.6 * np.sin(t / 40)  # metres: the slow wander the ground asks to take out
        dz = -smooth_error(t, e, median_s=5, smooth_s=5)
        i, j = 60, 190  # the walk comes back to where it was at 60 s, at 190 s
        self.assertGreater(abs(dz[j] - dz[i]), 0.3)  # (as it was: the two passes 1 ft or more apart)
        new, before, after = keep_returns(dz, [(i, j)])
        self.assertGreater(before, 0.3)
        self.assertLess(after, 0.02)  # under an inch apart
        for o in range(-RETURN_WINDOW_S, RETURN_WINDOW_S + 1):
            self.assertLess(abs(new[j + o] - new[i + o]), 0.02)
        far = np.r_[300:380]  # away from the return, it still follows the ground
        self.assertLess(np.abs(new[far] - dz[far]).max(), 0.15)
        same, b0, a0 = keep_returns(dz, [])
        self.assertTrue(np.array_equal(same, dz) and b0 == a0 == 0.0)  # no return: nothing changes


class PathCorrection(unittest.TestCase):
    def test_every_return_is_in_the_fit_unless_asked_otherwise(self):
        """Fen 261221, Farmhouse: holding every fourth return out of the fit, to check on, left it uncorrected (its
        wall doubled 0.77 ft; with it, 0.29 ft). The run asks for every return."""
        import inspect

        from points_engine import site as site_mod

        self.assertIn('"--hold-out", "0"', inspect.getsource(site_mod.Site._path_fix))

    def test_a_correction_made_by_the_old_rule_is_made_again(self):
        from points_engine.site import Site

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            site = Site(root / "site", [], 6590)
            src = type("Src", (), {"name": "House"})()
            base, fixed = root / "site" / "House", root / "site" / "House_path"
            (base / "clean").mkdir(parents=True)
            (base / "clean" / "DONE.json").write_text("{}")
            fixed.mkdir()
            old = {"base": str(base), "done": None, "rule": "path correction as a checked fallback (261216)"}
            (fixed / "made_from.json").write_text(json.dumps(old))
            site._step = lambda *_a: None
            site._from_base(src, fixed, base, rule="path correction on every return (261221)")
            self.assertFalse(fixed.exists())

    def test_the_cut_limit_reaches_the_cut_and_a_new_limit_cuts_again(self):
        """Fen 261221: the limit chosen in Post Processing."""
        from points_engine.scan.cut_drift import ranges_to_cut
        from points_engine.site import Site

        rows = [{"measurable": True, "offset_m": 0.305, "i": 100, "j": 500}]
        t = np.arange(0, 900.0, 1.0)
        self.assertEqual(ranges_to_cut(rows, t), [])  # 1.0 ft is under a run's 1.5 ft
        self.assertTrue(ranges_to_cut(rows, t, cut_m=0.5 * 0.3048))
        with tempfile.TemporaryDirectory() as tmp:
            site = Site(Path(tmp), [], 6590, cut_ft=0.5)
            self.assertEqual(site.cut_ft, 0.5)


class Shear(unittest.TestCase):
    def _warp(self, n=160):
        y, x = np.mgrid[0:n, 0:n].astype(float)
        return 0.5 * np.sin(x / 45.0) + 0.3 * (y / n)  # metres: slow, a foot or two across the scan

    def test_slow_warp_goes_and_a_ditch_stays(self):
        # Fen: the shear is the worst case; it must not erase what the ground scan really saw
        from points_engine.scan.shear import surface, within

        err = self._warp() + np.random.default_rng(7).normal(0, 0.03, (160, 160))
        err[70:74, 20:140] -= 0.9  # a ditch 4 m wide the airborne scan never saw: real, and local
        err[10:30, 10:30] = np.nan  # no ground of the scan's own here
        dz = surface(err)[0]
        left = err + dz
        ditch = np.zeros(err.shape, bool)
        ditch[70:74, 20:140] = True
        self.assertGreater(within(left[~ditch]), 0.97)  # the warp is gone (within 1 ft)
        self.assertLess(within(err[~ditch]), 0.8)
        self.assertLess(np.nanmedian(left[ditch]), -0.7)  # the ditch is still a ditch
        self.assertTrue(np.isfinite(dz).all())

    def test_walls_are_not_leaned(self):
        from points_engine.scan.shear import MAX_LEAN_DEG, surface

        err = self._warp()
        walls = np.zeros(err.shape, bool)
        walls[60:90, 100:102] = True  # a wall right where the warp is steepest
        dz, at_walls, steep_open, _sigma = surface(err, walls)
        self.assertLessEqual(at_walls, MAX_LEAN_DEG + 1e-6)
        free = surface(err)[2]
        self.assertGreater(free, at_walls)  # in the open it follows the ground more closely

    def test_shrubs_are_not_ground(self):
        from points_engine.scan.shear import scan_ground

        rng = np.random.default_rng(8)
        g = np.c_[rng.uniform(0, 30, (60000, 2)), rng.normal(0, 0.01, 60000)]
        shrub = np.c_[rng.uniform(10, 13, (6000, 2)), rng.uniform(0.6, 1.5, 6000)]  # hides its ground
        keep = ~((g[:, 0] > 10) & (g[:, 0] < 13) & (g[:, 1] > 10) & (g[:, 1] < 13))
        grid, x0, y0 = scan_ground(np.vstack([g[keep], shrub]))
        self.assertTrue(np.isnan(grid[11, 11]))  # inside the shrub: no ground claimed
        self.assertLess(np.nanmax(np.abs(grid)), 0.1)  # nowhere is the shrub mistaken for ground
        self.assertGreater(np.isfinite(grid).mean(), 0.8)


class Plumb(unittest.TestCase):
    def test_walls_say_how_a_scan_leans(self):
        # Fen 2026-12-10: tilting a scan to fit the ground must not lean its walls
        from scipy.spatial.transform import Rotation

        from points_engine.scan.plumb import wall_tilt

        rng = np.random.default_rng(6)
        walls = []
        for x0, y0, nx, ny in ((0, 0, 1, 0), (0, 0, 0, 1), (12, 0, 1, 0), (0, 9, 0, 1)):
            u, v = rng.uniform(0, 9, 6000), rng.uniform(0, 5, 6000)
            P = np.c_[x0 + u * ny, y0 + u * nx, v]
            walls.append((P, np.tile([nx, ny, 0.0], (6000, 1))))
        P, N = np.vstack([w[0] for w in walls]), np.vstack([w[1] for w in walls])
        self.assertLess(wall_tilt(P, N)["tilt_deg"], 0.02)
        R = Rotation.from_euler("x", 0.75, degrees=True)
        out = wall_tilt(R.apply(P), R.apply(N))
        self.assertAlmostEqual(out["tilt_deg"], 0.75, delta=0.05)
        self.assertGreaterEqual(out["directions"], 2)
        self.assertIsNone(wall_tilt(P[:100], N[:100])["tilt_deg"])  # too few walls: no number, said


class Level(unittest.TestCase):
    @staticmethod
    def _walls(rng, where):
        P, N = [], []
        for cx, cy in where:
            for x0, y0, nx, ny in ((0, 0, 1, 0), (0, 0, 0, 1), (9, 0, 1, 0), (0, 9, 0, 1)):
                u, v = rng.uniform(0, 9, 4000), rng.uniform(0, 5, 4000)
                P.append(np.c_[cx + x0 + u * ny, cy + y0 + u * nx, v])
                N.append(np.tile([nx, ny, 0.0], (4000, 1)))
        return np.vstack(P), np.vstack(N)

    def test_a_scan_that_leans_as_one_is_turned_until_its_walls_are_plumb(self):
        # Newbuild site 2026-12-12: walls and 26 surveyed points both said the whole scan leaned 0.48 deg
        from scipy.spatial.transform import Rotation

        from points_engine.scan.level import halves_agree, levelling_rotation
        from points_engine.scan.plumb import wall_tilt

        P, N = self._walls(np.random.default_rng(3), ((0, 0), (40, 0), (0, 40), (40, 40)))
        R = Rotation.from_euler("xy", [0.5, -0.3], degrees=True)
        P1, N1 = R.apply(P), R.apply(N)
        w = wall_tilt(P1, N1)
        self.assertTrue(halves_agree(P1, N1, w["lean"])[0])
        back = levelling_rotation(w["lean"])
        self.assertLess(wall_tilt(back.apply(P1), back.apply(N1))["tilt_deg"], 0.05)

    def test_walls_that_lean_differently_from_place_to_place_refuse(self):
        # the Woodland barn 2026-12-10: its halves disagreed, and tilting it would have leaned its walls
        from scipy.spatial.transform import Rotation

        from points_engine.scan.level import halves_agree
        from points_engine.scan.plumb import wall_tilt

        rng = np.random.default_rng(4)
        Pa, Na = self._walls(rng, ((0, 0), (0, 40)))
        Pb, Nb = self._walls(rng, ((40, 0), (40, 40)))
        Ra, Rb = Rotation.from_euler("x", 0.6, degrees=True), Rotation.from_euler("x", -0.2, degrees=True)
        P, N = np.vstack([Ra.apply(Pa), Rb.apply(Pb)]), np.vstack([Ra.apply(Na), Rb.apply(Nb)])
        self.assertFalse(halves_agree(P, N, wall_tilt(P, N)["lean"])[0])


class Reference(unittest.TestCase):
    def test_surveyed_points_win_over_the_airborne_ground_where_they_are(self):
        # RDG's claims to reality (Fen 2026-12-11): "if the airborne lidar and emlid disagree, the emlid wins"
        from points_engine.scan.reference import correction

        rng = np.random.default_rng(5)
        G = np.c_[rng.uniform(0, 100, (20000, 2)), np.zeros(20000)]
        E = np.array([[30.0, 30, 1.0], [70, 30, 1.0], [50, 70, 2.0], [50, 45, 1.5]])
        dz, diff = correction(E, G)
        np.testing.assert_allclose(diff, E[:, 2], atol=0.05)
        near = np.hypot(G[:, 0] - 50, G[:, 1] - 70) < 1.0
        self.assertAlmostEqual(float(np.median(dz[near])), 2.0, delta=0.15)
        far = np.hypot(G[:, 0] - 50, G[:, 1] - 45) > 60  # beyond the points it fades to the airborne ground
        self.assertTrue(far.any() and np.abs(dz[far]).max() < 0.05)

    def test_the_points_shear_is_exact_at_the_points_and_fades_beyond(self):
        from points_engine.scan.shear import CELL_M, points_surface

        XY = np.array([[10.0, 10], [30, 10], [20, 30]])
        diff = np.array([0.3, -0.2, 0.5])
        S = points_surface(XY, diff, (int(60 / CELL_M), int(60 / CELL_M)), 0.0, 0.0)
        for (x, y), d in zip(XY, diff):
            self.assertAlmostEqual(float(S[int(y / CELL_M), int(x / CELL_M)]), d, delta=0.06)
        self.assertAlmostEqual(float(S[-1, -1]), 0.0, delta=1e-6)

    def test_the_scans_ground_under_a_point_ignores_what_stands_over_it(self):
        from points_engine.scan.shear import ground_at_points

        rng = np.random.default_rng(8)
        soil = np.c_[rng.uniform(-1, 1, (4000, 2)), rng.normal(0, 0.01, 4000)]
        grass = np.c_[rng.uniform(-1, 1, (4000, 2)), rng.uniform(0.1, 0.9, 4000)]
        z, above = ground_at_points(np.vstack([soil, grass]), np.array([[0.0, 0.0], [50.0, 50.0]]))
        self.assertAlmostEqual(float(z[0]), 0.0, delta=0.03)
        self.assertGreater(float(above[0]), 0.4)
        self.assertTrue(np.isnan(z[1]))  # no scan there: no value, not a made-up one


class Quality(unittest.TestCase):
    def test_the_quality_map_says_where_scans_disagree_and_how_far_the_ground_is_off(self):
        # Fen 2026-12-10: "make clear where the result falls short"
        from points_engine.scan.quality import measure, shares

        rng = np.random.default_rng(9)
        n = 80000
        a = np.c_[rng.uniform(0, 40, n), rng.uniform(0, 30, n), rng.normal(0, 0.01, n)]
        b = np.c_[rng.uniform(25, 60, n), rng.uniform(0, 30, n), 0.5 + rng.normal(0, 0.01, n)]  # half a metre high
        ref = np.c_[rng.uniform(0, 60, (30000, 2)), np.zeros(30000)]
        grids, _x0, _y0 = measure(np.vstack([a, b]), np.r_[np.full(n, 1), np.full(n, 2)], ref)
        gap = grids["disagree"]
        self.assertTrue(np.isnan(gap[15, 5]) and np.isnan(gap[15, 55]))  # one scan only: nothing to compare
        self.assertAlmostEqual(float(gap[15, 32]), 0.5, delta=0.05)
        self.assertAlmostEqual(float(grids["vs_reference"][15, 5]), 0.0, delta=0.05)
        self.assertAlmostEqual(float(grids["vs_reference"][15, 55]), 0.5, delta=0.05)
        self.assertTrue(np.isnan(grids["density"][0, 0]) or grids["density"][0, 0] > 0)
        rec = shares(grids)
        self.assertGreater(rec["scans_disagree"]["more_than_1_ft_pct"], 90)
        self.assertLess(rec["ground_vs_reference"]["within_1_ft_pct"], 80)


class Roofs(unittest.TestCase):
    def test_roofs_are_found_in_an_airborne_scan_that_has_no_building_class(self):
        # Coastal 2026-12-10: the tile has no class 6, so the scan could only be placed by GPS
        from points_engine.scan.align_3dep import find_roofs

        rng = np.random.default_rng(11)
        n = 40000
        gx, gy = rng.uniform(0, 80, n), rng.uniform(0, 60, n)
        ground = np.c_[gx, gy, 0.02 * gx + rng.normal(0, 0.03, n)]
        hx, hy = rng.uniform(20, 32, 3000), rng.uniform(20, 30, 3000)  # a gable roof 12 by 10 m
        house = np.c_[hx, hy, 0.4 + 4.0 + 2.5 * (1 - np.abs(hy - 25) / 5) + rng.normal(0, 0.03, 3000)]
        tx, ty = rng.uniform(50, 62, 6000), rng.uniform(25, 37, 6000)  # a tree: rough, several returns
        tree = np.c_[tx, ty, rng.uniform(3, 14, 6000)]
        P = np.vstack([ground, house, tree])
        cls = np.r_[np.full(n, 2), np.ones(9000)].astype(int)
        single = np.r_[np.ones(n + 3000, bool), rng.random(6000) < 0.3]
        roofs = find_roofs(P[:, 0], P[:, 1], P[:, 2], cls, single)
        is_house = np.r_[np.zeros(n, bool), np.ones(3000, bool), np.zeros(6000, bool)]
        self.assertGreater(roofs[is_house].mean(), 0.8)  # most of the roof, out to the eave
        self.assertLess(roofs[~is_house].mean(), 0.005)  # not the ground, not the tree


class CutDrift(unittest.TestCase):
    def test_only_the_second_pass_of_a_doubled_return_is_left_out(self):
        # Fen 2026-12-10: "remove the part that disagrees, not the whole scan"
        from points_engine.scan.colorize import build_cloud
        from points_engine.scan.cut_drift import in_ranges, ranges_to_cut

        t = np.arange(0.0, 600.0, 0.1)
        rows = [
            {"i": 100, "j": 3000, "measurable": True, "offset_m": 0.9},  # doubled: cut around t = 300
            {"i": 200, "j": 3150, "measurable": True, "offset_m": 0.7},  # 15 s later: joined to it
            {"i": 300, "j": 5000, "measurable": True, "offset_m": 0.05},  # agrees: kept
            {"i": 400, "j": 5500, "measurable": False, "offset_m": None},  # can't be judged: kept
        ]
        ranges = ranges_to_cut(rows, t)
        self.assertEqual(len(ranges), 1)
        self.assertAlmostEqual(ranges[0][0], 290.0, delta=0.2)
        self.assertAlmostEqual(ranges[0][1], 325.0, delta=0.2)
        out = in_ranges(t, ranges)
        self.assertFalse(out[100] or out[200] or out[5000])  # the first passes and the good return stay
        self.assertTrue(out[3000] and out[3150])

        class Still:  # a scanner that never moves: points stay where they are
            def at(self, tt):
                from scipy.spatial.transform import Rotation

                return Rotation.identity(len(tt)), np.zeros((len(tt), 3))

        rng = np.random.default_rng(1)
        lidar = {"xyz": rng.uniform(2, 9, (len(t), 3)), "t": t, "intensity": np.zeros(len(t))}
        whole = build_cloud(lidar, Still(), 1.0, 40.0, 0.001)[3]
        cut = build_cloud(lidar, Still(), 1.0, 40.0, 0.001, leave_out=ranges)[3]
        self.assertEqual(whole - cut, int(out.sum()))


class Pause(unittest.TestCase):
    def test_a_pause_is_seen_in_the_work_folder_or_the_site_folder(self):
        # Fen 2026-12-12: Pause finishes the step in hand, then stops, so nothing is done twice
        site = Path(tempfile.mkdtemp())
        work = site / "ScanA"
        work.mkdir()
        self.assertFalse(jobs.pause_asked(work))
        (site / jobs.PAUSE_FILE).write_text("")
        self.assertTrue(jobs.pause_asked(work))
        rec = jobs.JobRecord(work)
        rec.begin([jobs.Step("ingest", "run")], {})
        rec.end(paused=True)
        self.assertEqual(jobs.JobRecord.read(work)["state"], jobs.PAUSED)


class Deliver(unittest.TestCase):
    def test_the_finished_files_sit_apart_from_the_working_files(self):
        # Fen 261212: the folder a person browses holds what is to be used (the merged cloud, the
        # paths, each scan under scans/); everything made on the way is under working/, and
        # clearing that leaves the finished files whole
        import shutil
        from types import SimpleNamespace

        from points_engine.site import Site

        root = Path(tempfile.mkdtemp()) / "Lidar Scan_Newbuild"
        work = root / "working"
        gis = work / "merged" / "gis"
        (gis / "quality").mkdir(parents=True)
        (work / "A" / "feet" / "textured").mkdir(parents=True)
        for name in ("merged_asmeasured.laz", "merged.laz", "paths.gpkg", "scan_1_A.laz", "scan_2_B.laz"):
            (gis / name).write_text(name)
        (gis / "quality" / "quality_density.tif").write_text("d")
        (work / "A" / "feet" / "mesh_ft.ply").write_text("m")
        (work / "A" / "feet" / "textured" / "mesh_textured_ft.obj").write_text("t")
        (work / "A" / "feet" / "cloud_clean_ft.ply").write_text("not asked for")
        said = []
        site = Site(work, [], 6589, deliver=root, name="Newbuild", say=said.append)
        site.record["outputs"] = {
            "classify": str(gis / "merged_asmeasured.laz"),
            "smoothed": str(gis / "merged.laz"),
            "paths": str(gis / "paths.gpkg"),
            "quality": {"density": str(gis / "quality" / "quality_density.tif")},
            "on_map": True,
        }
        site.record["scans"] = {"A": {"products": {"mesh": str(work / "A" / "feet"), "splat": "failed"}}, "B": {}}
        site._deliver([SimpleNamespace(name="A"), SimpleNamespace(name="B")])
        outs = site.record["outputs"]
        self.assertEqual(outs["classify"], str(root / "Newbuild_scan_unclassified.laz"))
        self.assertEqual(outs["paths"], str(root / "Newbuild_scan_paths.gpkg"))
        self.assertEqual(outs["quality"]["density"], str(root / "quality" / "quality_density.tif"))
        self.assertEqual(site.record["working_outputs"]["classify"], str(gis / "merged_asmeasured.laz"))
        self.assertEqual(
            sorted(p.name for p in root.iterdir()),
            sorted(
                [
                    "README.txt",
                    "Newbuild_scan_paths.gpkg",
                    "Newbuild_scan_smoothed_unclassified.laz",
                    "Newbuild_scan_unclassified.laz",
                ]
                + ["mesh", "quality", "scans", "working"]
            ),
        )
        self.assertEqual(sorted(p.name for p in (root / "scans").iterdir()), ["scan_1_A.laz", "scan_2_B.laz"])
        self.assertIn("Newbuild_scan_unclassified.laz", (root / "README.txt").read_text())
        shutil.rmtree(work)
        self.assertEqual((root / "Newbuild_scan_unclassified.laz").read_text(), "merged_asmeasured.laz")
        self.assertEqual((root / "mesh" / "A" / "mesh_ft.ply").read_text(), "m")
        self.assertEqual(
            sorted(p.name for p in (root / "mesh" / "A").iterdir()), ["mesh_ft.ply", "mesh_textured_ft.obj"]
        )

    def test_what_a_person_doesnt_open_goes_in_backend(self):
        """Contract 6.0 (Fen 261220): on top only the walking paths, the README and any mesh or splat."""
        from types import SimpleNamespace

        from points_engine.site import Site

        root = Path(tempfile.mkdtemp()) / "Lidar Ground Scan_Newbuild"
        work = root / "backend" / "working"
        gis = work / "merged" / "gis"
        (gis / "quality").mkdir(parents=True)
        for name in ("merged_asmeasured.laz", "merged.laz", "paths.gpkg", "scan_1_A.laz", "scan_2_B.laz", "A.laz"):
            (gis / name).write_text(name)
        (gis / "quality" / "quality_density.tif").write_text("d")
        site = Site(work, [], 6589, deliver=root, backend=root / "backend", name="Newbuild", say=lambda *_a: None)
        site.record["outputs"] = {
            "classify": str(gis / "merged_asmeasured.laz"),
            "smoothed": str(gis / "merged.laz"),
            "paths": str(gis / "paths.gpkg"),
            "quality": {"density": str(gis / "quality" / "quality_density.tif")},
            "not_placed": {"C": str(gis / "A.laz")},
            "on_map": True,
        }
        site.record["scans"] = {"A": {}, "B": {}}
        site._deliver([SimpleNamespace(name="A"), SimpleNamespace(name="B")])
        self.assertEqual(
            sorted(p.name for p in root.iterdir()), ["Newbuild_scan_paths.gpkg", "README.txt", "backend"]
        )
        self.assertEqual(
            sorted(p.name for p in (root / "backend").iterdir()),
            ["Newbuild_scan_smoothed_unclassified.laz", "Newbuild_scan_unclassified.laz", "not placed", "quality",
             "scans", "working"],
        )  # fmt: skip
        self.assertEqual(site.record["outputs"]["classify"], str(root / "backend" / "Newbuild_scan_unclassified.laz"))

    def test_an_addon_is_made_from_a_finished_site_without_building_again(self):
        import json
        from unittest import mock

        from points_engine.site import Site

        top = Path(tempfile.mkdtemp())
        raw, work = top / "A", top / "working"
        (raw / "calibration").mkdir(parents=True)
        (raw / "calibration" / "calib.json").write_text("{}")
        final = work / "A_sheared"  # (its last correction's folder is the one to use)
        (final / "clean").mkdir(parents=True)
        (final / "clean" / "DONE.json").write_text("{}")
        (final / "config.json").write_text('{"mesh": {"depth": 11}, "epsg": 6590}')
        done = {"state": "done", "epsg": 6590, "outputs": {}, "steps": []}
        done["scans"] = {"A": {"state": "built", "work_final": str(final)}}
        (work / "site.json").write_text(json.dumps(done))
        ran = []

        def run(self, module, *args):
            ran.append((module, [str(a) for a in args]))
            if module == "run":
                (final / "mesh").mkdir(exist_ok=True)
                (final / "mesh" / "DONE.json").write_text("{}")
            return 0

        def make(depth, **kw):
            with mock.patch.object(Site, "_run", run), mock.patch.object(Site, "_merge", side_effect=AssertionError):
                return Site(
                    work, [raw], 6590, products=["mesh"], product_settings={"mesh": {"depth": depth}}, **kw
                ).build()

        rec = make(12)
        self.assertEqual([m for m, _a in ran], ["run", "to_feet"])
        self.assertIn(str(final), ran[0][1])
        self.assertNotIn("--redo", ran[0][1])
        self.assertEqual(json.loads((final / "config.json").read_text()), {"mesh": {"depth": 12}, "epsg": 6590})
        self.assertEqual(rec["state"], "done")
        self.assertEqual(rec["product_settings"], {"mesh": {"depth": 12}})
        ran.clear()
        make(10)  # other settings: the mesh there is made again
        self.assertEqual(ran[0][1][ran[0][1].index("--redo") + 1], "mesh")

    def test_nothing_is_moved_when_no_delivery_folder_is_given(self):
        from points_engine.site import Site

        work = Path(tempfile.mkdtemp())
        site = Site(work, [], 6589, say=lambda *_a: None)
        site.record["outputs"] = {"classify": str(work / "x.laz")}
        site._deliver([])
        self.assertEqual(site.record["outputs"], {"classify": str(work / "x.laz")})


class Check(unittest.TestCase):
    def test_what_is_installed_can_be_written_as_json(self):
        # 2026-12-11: the panel's engine check failed because one library keeps a module, not
        # text, as its version; the plugin then said the engine couldn't be started
        from points_engine.__main__ import environment

        env = json.loads(json.dumps(environment()))
        self.assertIn("kiss_icp", env["modules"])
        self.assertTrue(all(isinstance(m["version"], (str, type(None))) for m in env["modules"].values()))


class AsMeasured(unittest.TestCase):
    def test_strays_go_and_nothing_else_changes(self):
        from points_engine.scan.clean import stray_mask

        rng = np.random.default_rng(1)
        wall = np.c_[rng.uniform(0, 5, 20000), rng.normal(0, 0.01, 20000), rng.uniform(0, 3, 20000)]
        far = np.c_[rng.uniform(0, 5, 400), rng.normal(15, 0.01, 400), rng.uniform(0, 3, 400)]  # sparse, real
        strays = np.array([[2.0, 1.5, 1.0], [3.0, -2.0, 2.0], [1.0, 6.0, 0.5]])
        P = np.vstack([wall, far, strays])
        keep = stray_mask(P)
        self.assertFalse(keep[-3:].any())  # the strays are dropped
        self.assertGreater(keep[:20000].mean(), 0.97)
        self.assertGreater(keep[20000:20400].mean(), 0.9)  # a distant, thin wall is not thinned away

    def test_the_decision_is_local_so_a_tile_with_a_margin_agrees(self):
        # ARCHITECTURE §7.3: no number comes from the whole scan, so half the scan read with a
        # margin decides its own points exactly as the whole scan does
        from points_engine.scan.clean import stray_mask

        rng = np.random.default_rng(2)
        P = np.c_[rng.uniform(0, 20, 40000), rng.uniform(0, 4, 40000), rng.normal(0, 0.02, 40000)]
        whole = stray_mask(P)
        own, margin = P[:, 0] < 10, P[:, 0] < 12
        tile = stray_mask(P[margin])
        np.testing.assert_array_equal(tile[own[margin]], whole[own])


class LazFiles(unittest.TestCase):
    def test_the_crs_is_written_as_wkt(self):
        # 0.8.0: Ridge Points read no CRS from any of 23 exported files (it was stored as
        # GeoTIFF keys). The header must hold a WKT record.
        from pyproj import CRS

        from points_engine.scan.colorize import write_las
        from points_engine.scan.gis_export import las_write

        d = Path(tempfile.mkdtemp())
        xyz = np.array([[500000.0, 4700000.0, 100.0], [500010.0, 4700010.0, 101.0]])
        rgb = np.zeros((2, 3), np.uint8)
        write_las(d / "a.laz", xyz, rgb, np.zeros(2), 32618, 6590)
        las_write(d / "b.laz", xyz, rgb, np.array([1, 2]), CRS.from_epsg(6590))
        for name in ("a.laz", "b.laz"):
            self.assertIn("Vermont", _wkt(d / name) or "", name)
        import laspy

        self.assertEqual(list(laspy.read(d / "b.laz").point_source_id), [1, 2])


def _wkt(path):
    """The WKT CRS record of a LAS file, read as Ridge Points reads it (no library)."""
    with open(path, "rb") as f:
        h = f.read(375)
        header_size, _o, n = struct.unpack_from("<HIi", h, 94)
        f.seek(header_size)
        for _ in range(n):
            vh = f.read(54)
            user = vh[2:18].split(b"\0")[0].decode()
            rec_id, length = struct.unpack_from("<HH", vh, 18)
            data = f.read(length)
            if user == "LASF_Projection" and rec_id == 2112:
                return data.split(b"\0")[0].decode()
    return None


class CorrectionsWithoutGps(unittest.TestCase):
    def test_a_corrected_scan_with_no_place_on_the_map_is_still_used(self):
        """Fen's Woodland log (261219): five scans without GPS; "writing the levelled scan failed", though it had been
        written: map files were looked for, and such a scan has none."""
        from points_engine.site import Site

        with tempfile.TemporaryDirectory() as tmp:
            base, fixed = Path(tmp) / "A", Path(tmp) / "A_level"
            for w in (base, fixed):
                (w / "clean").mkdir(parents=True)
            written = lambda: Site._written(None, fixed, base)  # noqa: E731
            self.assertFalse(written())
            (fixed / "clean" / "DONE.json").write_text("{}")
            self.assertTrue(written())
            (base / "export").mkdir()
            (base / "export" / "DONE.json").write_text("{}")
            self.assertFalse(written())  # the scan it was made from has map files: so must this
            (fixed / "export").mkdir()
            (fixed / "export" / "DONE.json").write_text("{}")
            self.assertTrue(written())


class ReusingAMerge(unittest.TestCase):
    """Fen's Woodland log (261219): five scans, none with GPS; House and Barn had transform points, and Barn was still
    "not merged"; the anchor was said to agree with its GPS to 1000000000.0 m."""

    def _site(self, root, names=("House", "Barn")):
        from points_engine.site import Site

        for n in names:
            (root / "raw" / n / "calibration").mkdir(parents=True)
            (root / "raw" / n / "calibration" / "calib.json").write_text("{}")
        site = Site(root, [root / "raw" / n for n in names], 6590)
        site.say = lambda *_a, **_k: None
        for n in names:
            w = root / n
            for st in ("clean", "export", "asmeasured", "georeference"):
                (w / st).mkdir(parents=True)
                (w / st / "DONE.json").write_text(json.dumps({"points_out": 5 if n == "House" else 3}))
            (w / "georeference" / "transform.json").write_text("{}")
        return site

    def _placed(self, root, name, x):
        (root / name / "ties").mkdir(exist_ok=True)
        (root / name / "ties" / "placement.json").write_text(json.dumps({"source": "ties", "x": x}))

    def test_an_anchor_without_gps_isnt_said_to_agree_with_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            site = self._site(root)
            self._placed(root, "House", 1)
            best, why = site.choose_anchor(site.sources)
            self.assertEqual(best.name, "House")
            self.assertNotIn("GPS agrees", why)
            self.assertIn("transform points", why)

    def test_a_corrected_scan_without_gps_is_placed_by_its_points_again(self):
        """Fen's Woodland house, 261219: placed by transform points, its path corrected and built again, then left out
        because the corrected scan had no map files."""
        from unittest import mock

        from points_engine.site import Site

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            site = self._site(root)
            src = next(s for s in site.sources if s.name == "House")
            base, fixed, runs = site.work(src), root / "House_path", []

            def done(folder, what=None):
                folder.mkdir(parents=True, exist_ok=True)
                (folder / "DONE.json").write_text(json.dumps(what or {}))

            done(base / "export")
            done(base / "clean")

            def run(self_, tool, *a, **k):
                runs.append(tool)
                if tool == "path_correct":
                    done(fixed / "path_correct", {"rounds": [{}]})
                elif tool == "place_ties":
                    self.assertEqual(a[a.index("--work") + 1], fixed)
                    done(fixed / "ties")
                elif tool == "run":
                    done(fixed / "clean")
                    if (fixed / "ties").exists():
                        done(fixed / "export")
                return 0

            site.path_correct, site.ties = True, {"House": "points.shp"}
            returns = lambda _s, work: [0.1] if work == fixed else [1.0]  # noqa: E731
            with mock.patch.object(Site, "_run", run), mock.patch.object(Site, "_returns", returns):
                entry = {}
                site._path_fix(src, entry, ["--work", base])
            self.assertEqual(runs, ["path_correct", "seen_twice", "run", "place_ties", "run"])
            self.assertTrue(entry["path_correct"]["accepted"])

    def test_the_record_says_which_part_of_the_run_is_in_hand(self):
        """The panel's "Step 3 of 11" and its time left (Fen 261220) are read from it."""
        from unittest import mock

        from points_engine.site import Site

        with tempfile.TemporaryDirectory() as tmp:
            root, seen = Path(tmp), []

            def said(self_, *a, **k):
                phase = json.loads((root / "site.json").read_text())["phase"]
                seen.append((phase["key"], "correcting" in phase))
                return 0

            site = self._site(root)
            quiet = {n: mock.DEFAULT for n in ("_give_airborne", "_give_survey", "_quality", "_deliver", "_check")}
            steps = {n: said for n in ("_run", "_path_fix", "_merge")}
            rest = {n: mock.DEFAULT for n in ("_height_drift", "_cut", "_level", "_shear", "_more_shear")}
            for src in site.sources:
                src.problems = lambda: []
            with mock.patch.multiple(Site, **quiet, **rest, **steps):
                site.build()
            names = [s.name for s in site.sources]
            want = [(f"scan:{n}", c) for n in names for c in (False, True)] + [("merge", False)]
            self.assertEqual([x for i, x in enumerate(seen) if not i or seen[i - 1] != x], want)

    def test_a_scan_the_merge_leaves_out_is_recorded_with_why(self):
        """Fen's Woodland, 261219: four of five scans weren't merged; the record kept only their names."""
        from unittest import mock

        from points_engine.site import Site

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def run(self_, tool, *a, **k):
                (root / "merged").mkdir(exist_ok=True)
                done = {"merge": {"scans_in_order": ["House"], "not_placed": ["Barn"]}}
                (root / "merged" / "DONE.json").write_text(json.dumps(done))
                return 0

            with mock.patch.object(Site, "_run", run):
                site = self._site(root)
                self._placed(root, "House", 1)
                doubled = root / "Barn" / "revisits"
                doubled.mkdir(parents=True, exist_ok=True)
                (doubled / "DONE.json").write_text(json.dumps({"flagged_over_10cm": 21, "offset_m_max": 10.1}))
                site._merge(site.sources)
                why = site.record["merge"]["why"]["Barn"]
                self.assertIn("no transform points", why)
                self.assertIn("33.1 ft", why)
                self._placed(root, "Barn", 7)
                site._merge(site.sources)
                self.assertIn("give no height", site.record["merge"]["why"]["Barn"])
            self.assertTrue(any("Barn is NOT in the merged scan" in s["text"] for s in site.record["steps"]))

    def test_a_corrected_scan_left_out_is_named_by_its_recording_with_the_reason_its_points_failed(self):
        """Woodland rebuilt, 261220: "Fields_path is NOT in the merged scan: its fit was refused", and the barn
        "has no transform points of its own" when its points had been given and couldn't be used."""
        import json
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace
        from unittest import mock

        from points_engine.site import Site

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            site = Site(root, [], 6590, ties={"Barn": "b.shp"}, say=lambda *_a: None)
            house, fields, barn = (SimpleNamespace(name=n, path=root / n) for n in ("House", "Fields", "Barn"))
            for n in ("House", "Fields_path", "Barn"):
                (root / n / "clean").mkdir(parents=True)
                (root / n / "clean" / "DONE.json").write_text("{}")
            site._corrected["Fields"] = root / "Fields_path"

            def run(self_, tool, *_a):
                if tool == "place_ties":
                    self_._last = "RayStudio's path of this scan is 272 m from ours."
                    return 1
                if tool == "merge_scans":
                    (root / "merged").mkdir(exist_ok=True)
                    done = {"merge": {"scans_in_order": ["House"], "not_placed": ["Fields_path", "Barn"]}}
                    (root / "merged" / "DONE.json").write_text(json.dumps(done))
                return 0

            with (
                mock.patch.object(Site, "_run", run),
                mock.patch.object(Site, "choose_anchor", lambda *_a: (house, "")),
            ):
                site._by_points(barn, root / "Barn", [])
                site._merge([house, fields, barn])
            got = site.record["merge"]
            self.assertEqual(got["not_placed"], ["Fields", "Barn"])
            self.assertIn("no transform points", got["why"]["Fields"])
            self.assertIn("272 m from ours", got["why"]["Barn"])
            self.assertNotIn("no transform points", got["why"]["Barn"])

    def test_transform_points_given_later_make_the_merge_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runs = []

            def run(self_, tool, *a, **k):
                runs.append(tool)
                if tool == "merge_scans":
                    (root / "merged").mkdir(exist_ok=True)
                    (root / "merged" / "DONE.json").write_text(json.dumps({"merge": {"scans_in_order": ["House"]}}))
                return 0

            from unittest import mock

            from points_engine.site import Site

            with mock.patch.object(Site, "_run", run):
                site = self._site(root)
                self._placed(root, "House", 1)
                site._merge(site.sources)
                site._merge(site.sources)
                self.assertEqual(runs.count("merge_scans"), 1)  # nothing changed: used again
                self._placed(root, "Barn", 7)
                site._merge(site.sources)
                self.assertEqual(runs.count("merge_scans"), 2)
                site._merge(site.sources[:1] + site.sources[1:])
                self.assertEqual(runs.count("merge_scans"), 2)
                self._placed(root, "Barn", 8)  # moved points
                site._merge(site.sources)
                self.assertEqual(runs.count("merge_scans"), 3)


if __name__ == "__main__":
    unittest.main()


class MadeFromTheScanAsItIsNow(unittest.TestCase):
    """Fen 261215: with Leave out doubled passes turned on after a run, the height correction made before from
    the uncut scan was used again (it existed), so the doubled pass stayed in the merged cloud."""

    def test_a_correction_made_from_another_version_is_made_again(self):
        from points_engine.site import Site

        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            said = []
            site = Site(work, [], 6589, say=said.append)
            src = type("Src", (), {"name": "Farmhouse"})()
            original, cut = work / "Farmhouse", work / "Farmhouse_cut"
            for b in (original, cut):
                (b / "clean").mkdir(parents=True)
                (b / "clean" / "DONE.json").write_text("{}")
            height = work / "Farmhouse_height"
            (height / "pathheight").mkdir(parents=True)  # made by an earlier run, from the uncut scan, no record
            (height / "pathheight" / "DONE.json").write_text("{}")
            made = site._from_base(src, height, cut)  # now the scan it would be made from is the cut one
            self.assertFalse(height.exists())
            self.assertIn("made from another version of the scan", " ".join(said))
            made()
            self.assertTrue(site._from_base(src, height, cut) and height.exists())  # same version: kept
            (cut / "clean" / "DONE.json").write_text('{"again": 1}')  # the cut scan built again
            import os

            st = os.stat(cut / "clean" / "DONE.json")
            os.utime(cut / "clean" / "DONE.json", ns=(st.st_atime_ns, st.st_mtime_ns + 10**9))
            site._from_base(src, height, cut)
            self.assertFalse(height.exists())

    def test_a_correction_from_the_scan_as_first_built_is_kept(self):
        from points_engine.site import Site

        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            site = Site(work, [], 6589, say=lambda *_a: None)
            src = type("Src", (), {"name": "Farmhouse"})()
            (work / "Farmhouse" / "clean").mkdir(parents=True)
            (work / "Farmhouse" / "clean" / "DONE.json").write_text("{}")
            height = work / "Farmhouse_height"
            (height / "pathheight").mkdir(parents=True)
            site._from_base(src, height, work / "Farmhouse")
            self.assertTrue(height.exists())  # older runs' corrections from the scan itself stay (no rebuild)


class CutAfterTheHeightCorrection(unittest.TestCase):
    """Farmhouse, 261216: Leave out doubled passes was decided on the scan before its height correction; the
    correction changed the doubling and the 2 ft doubling it left was never cut. It is decided on the scan as it
    is after the correction now."""

    def test_the_cut_is_decided_on_the_height_corrected_scan(self):
        from points_engine.site import Site

        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            site = Site(work, [], 6589, cut_doubled=True, say=lambda *_a: None)
            src = type("Src", (), {"name": "Farmhouse"})()
            original, height = work / "Farmhouse", work / "Farmhouse_height"
            for b in (original, height):
                (b / "clean").mkdir(parents=True)
                (b / "clean" / "DONE.json").write_text("{}")
            (original / "revisits").mkdir()
            (original / "revisits" / "DONE.json").write_text("{}")
            site._corrected["Farmhouse"] = height
            calls = []

            def run(stage, *args):
                calls.append((stage, [str(a) for a in args]))
                if stage == "revisit_check":
                    (height / "revisits").mkdir(exist_ok=True)
                    (height / "revisits" / "DONE.json").write_text("{}")
                if stage == "cut_drift":
                    out = Path(args[args.index("--out") + 1])
                    (out / "cut").mkdir(parents=True)
                    (out / "cut" / "DONE.json").write_text('{"accepted": false, "note": "nothing to cut"}')
                return 0

            site._run = run
            site._cut(src, {}, ["--work", str(original)])
            self.assertEqual(calls[0], ("revisit_check", ["--work", str(height)]))  # checked as it is now
            self.assertEqual(calls[1][0], "cut_drift")
            self.assertEqual(calls[1][1][:2], ["--work", str(height)])  # and cut from it


class TimeOfWalk(unittest.TestCase):
    """Fen 261222: "can you add that colors showing the layers timing": each point keeps when it was seen."""

    def test_each_point_keeps_its_time_through_thinning_and_cleaning(self):
        from scipy.spatial.transform import Rotation

        from points_engine.scan.colorize import TIMES, PoseTrack, build_cloud, point_times
        from points_engine.scan.gis_export import times

        t = np.arange(0, 100, 0.5)
        track = PoseTrack(t, np.c_[t, 0 * t, 0 * t], Rotation.from_quat(np.tile([0, 0, 0, 1.0], (len(t), 1))))
        lidar = {"xyz": np.tile([0, 2.0, 0], (len(t), 1)).astype("f4"), "t": t, "intensity": np.ones(len(t))}
        P, _i, _s, _n, seen = build_cloud(lidar, track, 1.0, 30.0, 0.02, with_time=True)
        np.testing.assert_allclose(P[:, 0], seen, atol=1e-6)  # (walked 1 m a second)
        with tempfile.TemporaryDirectory() as tmp:
            w = Path(tmp)
            for d in ("cloud", "clean"):
                (w / d).mkdir()
            self.assertFalse(times(w, "clean", 3).any())  # not known: 0, never a made-up time
            np.save(w / "cloud" / TIMES, seen)
            np.save(w / "clean" / "kept.npy", np.array([5, 7, 9]))
            np.testing.assert_allclose(point_times(w, "clean"), seen[[5, 7, 9]])
            self.assertFalse(times(w, "clean", 4).any())  # another cloud's times aren't used


class SurfacesSeenTwice(unittest.TestCase):
    """Fen 261222, Farmhouse: every return agreed to 0.3 ft and the house's walls were a foot apart. The return check
    only compares passes where the path itself comes back within 4 m; this one compares the walls themselves."""

    @staticmethod
    def _room(shift=0.0, up=0.0):
        r = np.random.default_rng(1)
        n = 40_000
        wall = np.c_[r.uniform(0, 12, n), r.normal(0, 0.005, n) + shift, r.uniform(0, 3, n)]
        ground = np.c_[r.uniform(0, 12, n), r.uniform(-6, 0, n), r.normal(0, 0.005, n) + up]
        return np.vstack([wall, ground])

    def test_a_wall_a_foot_apart_is_measured_as_a_foot_apart(self):
        from points_engine.scan.seen_twice import measure

        blank = [None] * 5
        same = measure([self._room(), *blank, self._room()])
        apart = measure([self._room(), *blank, self._room(shift=0.305)])
        self.assertLess(same["walls"]["apart_in_p90"], 1.0)
        self.assertAlmostEqual(apart["walls"]["apart_in_median"], 12.0, delta=0.7)
        self.assertLess(apart["ground"]["apart_in_p90"], 1.0)  # (only the wall moved)
        self.assertLess(apart["walls"]["agree"], 0.05 * same["walls"]["agree"])

    def test_a_wall_too_far_apart_to_match_counts_as_not_agreeing(self):
        from points_engine.scan.seen_twice import measure

        far = measure([self._room(), *[None] * 5, self._room(shift=2.0)])
        self.assertEqual(far["walls"]["agree"], 0)

    def _judge(self, before, after):
        from points_engine.site import Site

        with tempfile.TemporaryDirectory() as tmp:
            site = Site(Path(tmp), [], 6589, say=lambda *_a: None)
            works = []
            for name, n in (("a", before), ("b", after)):
                d = Path(tmp) / name / "seen_twice"
                d.mkdir(parents=True)
                (d / "DONE.json").write_text(json.dumps({"walls": {"agree": n}, "ground": {"agree": 0}}))
                works.append(d.parent)
            return site._seen_twice(*works)[1]

    def test_a_correction_that_doubles_the_walls_is_refused(self):
        self.assertIn("agreed less", self._judge(66_576, 31_025))  # Farmhouse with 0.8.9.4's correction
        self.assertEqual(self._judge(66_576, 82_289), "")  # and with this one


class PathCorrectionLevelsFirst(unittest.TestCase):
    """Fen 261222, Farmhouse: the walk tipped by 7 degrees partway, which put its second pass 6 ft lower. The
    passes were matched before the tilt was taken out, and the poor matches kept: the walls came out doubled."""

    def test_a_walk_that_tips_partway_comes_out_in_one_piece(self):
        import subprocess

        from scipy.spatial.transform import Rotation

        rng = np.random.default_rng(3)
        with tempfile.TemporaryDirectory() as tmp:
            w = Path(tmp) / "w"
            for d in ("trajectory", "georeference", "ingest", "revisits"):
                (w / d).mkdir(parents=True)
            T = np.arange(0, 240.0, 0.1)  # twice round a 12 x 8 m house, 5 m off its walls
            a = 2 * np.pi * T / 120
            true = np.c_[11 * np.cos(a), 9 * np.sin(a), np.full(len(T), 1.6)]
            head = Rotation.from_euler("z", (a + np.pi / 2)[:, None])
            # what the walls and ground give a scanner standing at each moment
            house, n = [], 12_000
            for s in (-1, 1):
                house += [np.c_[rng.uniform(-6, 6, n), np.full(n, 4.0 * s), rng.uniform(0, 4, n)]]
                house += [np.c_[np.full(n, 6.0 * s), rng.uniform(-4, 4, n), rng.uniform(0, 4, n)]]
            g = rng.uniform(-20, 20, (80_000, 2))
            g = g[(np.abs(g[:, 0]) > 6) | (np.abs(g[:, 1]) > 4)]
            world = np.vstack([*house, np.c_[g, np.zeros(len(g))]])
            out = np.r_[np.repeat([[0, -1, 0], [-1, 0, 0], [0, 1, 0], [1, 0, 0]], n, 0), np.tile([0, 0, 1], (len(g), 1))]
            xyz, ts, start = [], [], []
            for k in range(len(T)):
                v = true[k] - world
                see = np.flatnonzero(((v * out).sum(1) > 0.3) & ((v**2).sum(1) < 15**2))
                pick = rng.choice(see, 400)
                start.append(400 * k)
                xyz.append(head[k].inv().apply(world[pick] - true[k] + rng.normal(0, 0.005, (400, 3))))
                ts.append(np.full(400, T[k]))
            xyz = np.vstack(xyz).astype("f4")
            np.savez(w / "ingest" / "lidar.npz", xyz=xyz, t=np.concatenate(ts), sweep_start=start, sweep_stamp=T,
                     intensity=np.ones(len(xyz), "u1"))
            up = head.inv().apply(np.tile([0, 0, 9.81], (len(T), 1)))
            np.savetxt(w / "ingest" / "imu.csv", np.c_[T, np.zeros((len(T), 3)), up], delimiter=",", header="t")
            # the path as odometry gave it: from 100 s it leans 4 degrees more, over 15 s
            lean = Rotation.from_euler("x", np.radians(4) * np.clip((T - 100) / 15, 0, 1)[:, None])
            step = np.vstack([np.zeros(3), np.diff(true, axis=0)])
            walked = true[0] + np.cumsum(lean.apply(step), axis=0)
            np.savetxt(w / "trajectory" / "poses.tum", np.c_[T, walked, (lean * head).as_quat()])
            (w / "trajectory" / "DONE.json").write_text("{}")
            (w / "georeference" / "transform.json").write_text(
                json.dumps({"T_utm_map": np.eye(4).tolist(), "local_origin_utm": [0, 0, 0], "utm_epsg": None})
            )
            poor = np.tile(np.eye(4), (3, 1, 1))  # matched while the passes were apart: a foot out, sideways
            poor[:, 0, 3], poor[:, 1, 3] = 0.3, -0.3
            np.savez(w / "revisits" / "ties.npz", t_first=[5.0, 40.0, 75.0], t_second=[125.0, 160.0, 195.0], move=poor)
            env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")}

            def tool(name, *args):
                p = subprocess.run([sys.executable, "-m", f"points_engine.scan.{name}", *map(str, args)], env=env,
                                   capture_output=True, text=True)
                self.assertEqual(p.returncode, 0, p.stderr[-1500:])

            fixed = Path(tmp) / "fixed"
            tool("path_correct", "--work", w, "--out", fixed, "--hold-out", 0)
            tool("seen_twice", "--work", fixed, "--frame", w)
            after = json.loads((fixed / "seen_twice" / "DONE.json").read_text())
            # (0.8.9.5's correction, which kept the poor matches: walls 1.2 in apart, ground 1.4)
            self.assertLess(after["walls"]["apart_in_p90"], 0.5, after)
            self.assertLess(after["ground"]["apart_in_p90"], 1.0, after)


class GroundPhoto(unittest.TestCase):
    """Fen 261223: the ground from straight above, from the scanner's own photos. A made-up yard: four coloured
    quarters, a wall, and photos taken 5 ft up, drawn from where the camera was."""

    K = np.array([[280.0, 0, 480], [0, 280.0, 480], [0, 0, 1]])
    COLOURS = np.array([[180, 60, 50], [60, 150, 60], [60, 80, 170], [170, 150, 60]], float)

    def _yard(self, tmp, dark=()):
        from PIL import Image
        from scipy.spatial.transform import Rotation

        w = Path(tmp) / "House"
        for d in ("ingest/images", "georeference", "trajectory", "masks", "asmeasured"):
            (w / d).mkdir(parents=True)
        (Path(tmp) / "merged").mkdir()
        (Path(tmp) / "merged" / "DONE.json").write_text(
            json.dumps({"anchor": "House", "merge": {"scans_in_order": ["House"]}}))
        np.save(Path(tmp) / "merged" / "transform_House.npy", np.eye(4))
        (w / "georeference" / "transform.json").write_text(
            json.dumps({"T_utm_map": np.eye(4).tolist(), "local_origin_utm": [0, 0, 0], "utm_epsg": None}))
        cam = {"K": self.K.tolist(), "dist": [0, 0, 0, 0], "T_cam_lidar": np.eye(4).tolist(), "width": 960,
               "height": 960}
        (w / "ingest" / "calibration.json").write_text(json.dumps({"cameras": {"left": cam}}))
        Image.fromarray(np.full((960, 960), 255, np.uint8)).save(w / "masks" / "left.png")
        # the ground every 4 cm, and a wall 2 m high along x = 1.53, from y = -1 to 1
        g = np.stack(np.meshgrid(np.arange(-6, 6, 0.04), np.arange(-6, 6, 0.04)), -1).reshape(-1, 2)
        a = np.stack(np.meshgrid(np.arange(-1, 1, 0.03), np.arange(0, 2, 0.03)), -1).reshape(-1, 2)
        P = np.vstack([np.c_[g, np.zeros(len(g))], np.c_[np.full(len(a), 1.53), a]]).astype("<f4")
        head = "ply\nformat binary_little_endian 1.0\nelement vertex %d\n" % len(P)
        head += "".join(f"property float {c}\n" for c in "xyz") + "end_header\n"
        (w / "asmeasured" / "cloud_asmeasured_local.ply").write_bytes(head.encode() + P.tobytes())
        # looking straight down (the camera's z is down, its y is the map's -y)
        down = Rotation.from_matrix(np.diag([1.0, -1, -1]))
        spots = [(x, y) for x in (-3, -1, 0.5, 3) for y in (-3, -1, 1, 3)]
        rows, poses = ["stamp,camera,file"], []
        v, u = np.mgrid[0:960, 0:960]
        r = np.hypot(u - 480, v - 480)
        th = r / 280.0
        d = np.stack([(u - 480) / np.maximum(r, 1e-9) * np.sin(th), (v - 480) / np.maximum(r, 1e-9) * np.sin(th),
                      np.cos(th)], -1) @ down.as_matrix().T
        for k, (x, y) in enumerate(spots):
            t = float(k)
            poses.append([t, x, y, 1.5, *down.as_quat()])
            with np.errstate(divide="ignore", invalid="ignore"):
                far = np.where(d[..., 2] < -0.02, -1.5 / d[..., 2], np.inf)
                wall = (1.53 - x) / d[..., 0]
                wy, wz = y + wall * d[..., 1], 1.5 + wall * d[..., 2]
            hits = (wall > 0) & (wall < far) & (np.abs(wy) < 1) & (wz > 0) & (wz < 2)
            gx, gy = x + np.where(np.isfinite(far), far, 0) * d[..., 0], y + np.where(np.isfinite(far), far, 0) * d[..., 1]
            im = self.COLOURS[(gx > 0) * 1 + (gy > 0) * 2]
            im[hits] = (250, 0, 250)  # the wall: never the ground's colour
            im[~np.isfinite(far)] = 255
            if k in dark:
                im = im * 0.5
            Image.fromarray(im.astype(np.uint8)).save(w / "ingest" / "images" / f"{k}.png")
            rows.append(f"{t},left,images/{k}.png")
        (w / "ingest" / "frames.csv").write_text("\n".join(rows) + "\n")
        np.savetxt(w / "trajectory" / "poses.tum", poses)
        # the plan: 10 x 10 m of quarter-metre cells, north up, in the local feet of a site not on the map
        x, y = np.meshgrid(-5 + (np.arange(40) + 0.5) / 4, 5 - (np.arange(40) + 0.5) / 4)
        np.savez(Path(tmp) / "plan.npz", x=x / 0.3048, y=y / 0.3048, z=np.zeros_like(x), use=np.ones(x.shape, bool),
                 per_cell=12, tile=20)
        return w

    def _photo(self, tmp, final=True):
        env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")}
        site = {"scans": {"House": {"work_final": str(Path(tmp) / "House"), "source": {"path": ""}}}}
        if not final:  # (as earlier versions wrote it)
            del site["scans"]["House"]["work_final"]
        (Path(tmp) / "site.json").write_text(json.dumps(site))
        import subprocess

        p = subprocess.run([sys.executable, "-m", "points_engine.scan.ground_photo", "--site", tmp, "--plan",
                            f"{tmp}/plan.npz", "--out", f"{tmp}/out", "--jobs", "2"],
                           env=env, capture_output=True, text=True)
        return p

    def test_the_colours_land_where_they_are_and_the_wall_is_left_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._yard(tmp, dark=(0, 5, 10))  # (the camera sets its own exposure)
            p = self._photo(tmp)
            self.assertEqual(p.returncode, 0, p.stderr[-1500:])
            im = np.zeros((480, 480, 4), np.uint8)
            for f in Path(tmp, "out").glob("tile_*.npy"):
                a, (r, c) = np.load(f), (int(v) * 12 for v in f.stem.split("_")[1:])
                im[r:r + a.shape[0], c:c + a.shape[1]] = a
        seen = im[..., 3] > 0
        self.assertGreater(seen.mean(), 0.9)
        x, y = np.meshgrid(-5 + (np.arange(480) + 0.5) / 48, 5 - (np.arange(480) + 0.5) / 48)
        which = (x > 0) * 1 + (y > 0) * 2
        rgb = im[..., :3].astype(float)
        hue = rgb / rgb.sum(-1, keepdims=True).clip(1)
        want = np.stack([np.median(hue[seen & (which == k)], axis=0) for k in range(4)])
        near = np.linalg.norm(hue[..., None, :] - want, axis=-1).argmin(-1)
        off_line = (np.abs(x) > 0.05) & (np.abs(y) > 0.05)  # two inches either side of the colours' edges
        self.assertGreater((near == which)[seen & off_line].mean(), 0.995)
        self.assertFalse(seen[(np.abs(x - 1.53) < 0.025) & (np.abs(y) < 0.9)].any())  # where the wall stands
        magenta = (rgb[..., 0] > 1.8 * rgb[..., 1]) & (rgb[..., 2] > 1.8 * rgb[..., 1]) & seen
        self.assertLess(magenta.mean(), 0.001)  # nor is it smeared over the ground behind it
        for k in range(4):  # the dark photos leave no dark patches
            level = rgb[seen & off_line & (which == k)].mean(-1)
            self.assertLess(np.percentile(level, 97) / np.percentile(level, 3), 1.12)

    def test_photos_that_were_cleared_and_cant_be_taken_again_are_said(self):
        from points_engine.jobs import PHOTOS_GONE

        with tempfile.TemporaryDirectory() as tmp:
            w = self._yard(tmp)
            (w / "ingest" / PHOTOS_GONE).write_text("")
            p = self._photo(tmp)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("Connect the drive", p.stderr)

    def test_a_corrected_scan_is_found_by_the_name_the_merge_gives_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            w = self._yard(tmp)
            w.rename(Path(tmp) / "House_height")
            np.save(Path(tmp) / "merged" / "transform_House_height.npy", np.eye(4))
            (Path(tmp) / "merged" / "DONE.json").write_text(
                json.dumps({"anchor": "House_height", "merge": {"scans_in_order": ["House_height"]}}))
            p = self._photo(tmp, final=False)
            self.assertEqual(p.returncode, 0, p.stderr[-1500:])
            self.assertEqual(json.loads(Path(tmp, "out", "DONE.json").read_text())["scans"], ["House"])

    def test_photos_missing_without_a_word_are_said_too(self):
        import shutil

        with tempfile.TemporaryDirectory() as tmp:
            shutil.rmtree(self._yard(tmp) / "ingest" / "images")
            p = self._photo(tmp)
        self.assertIn("Connect the drive", p.stderr)

    def test_a_photo_taken_darker_is_made_as_bright_as_the_others(self):
        from points_engine.scan.ground_photo import solve

        # three photos of the same 400 spots (one sharing few is held back), the second half as bright
        spots, colour = np.arange(400), np.log(np.full((400, 3), 100.0))
        g, _spots, n = solve([(spots, colour), (spots, colour + np.log(0.5)), (spots, colour)], 400)
        self.assertAlmostEqual(float((g[1] - g[0]).mean()), float(np.log(0.5)), delta=0.05)
        self.assertEqual(int(n.min()), 3)


class PathCorrectionFallback(unittest.TestCase):
    """Fen 261216: Farmhouse's main walk doubled its ground by 2 ft; the path correction (D39) runs for a walk that
    doubles itself, and is kept only if its returns then agree better and the held-out ones don't get worse."""

    def _site(self, tmp, before, after, held=(0.1, 0.08)):
        from points_engine.site import Site

        work = Path(tmp)
        site = Site(work, [], 6589, say=lambda *_a: None)
        src = type("Src", (), {"name": "Farmhouse", "path": work / "raw"})()
        base = work / "Farmhouse"
        for d in ("clean", "export", "revisits"):
            (base / d).mkdir(parents=True)
            (base / d / "DONE.json").write_text("{}")
        (base / "revisits" / "rows.json").write_text(
            json.dumps([{"measurable": True, "offset_m": v} for v in before])
        )
        calls = []

        def run(stage, *args):
            calls.append(stage)
            out = (
                Path(args[list(args).index("--out") + 1])
                if "--out" in args
                else Path(args[list(args).index("--work") + 1])
            )
            if stage == "path_correct":
                (out / "path_correct").mkdir(parents=True)
                (out / "path_correct" / "DONE.json").write_text(
                    json.dumps(
                        {
                            "before": {"held_out": {"tie_mismatch_m": {"median": held[0]}}},
                            "rounds": [{"held_out": {"tie_mismatch_m": {"median": held[1]}}}],
                        }
                    )
                )
            if stage == "run":
                (out / "export").mkdir(parents=True, exist_ok=True)
                (out / "export" / "DONE.json").write_text("{}")
            if stage == "seen_twice":
                (out / "seen_twice").mkdir(parents=True, exist_ok=True)
                (out / "seen_twice" / "DONE.json").write_text(
                    json.dumps({k: {"agree": 1000, "apart_in_p90": 2.0} for k in ("walls", "ground")})
                )
            if stage == "revisit_check":
                (out / "revisits").mkdir(exist_ok=True)
                (out / "revisits" / "DONE.json").write_text("{}")
                (out / "revisits" / "rows.json").write_text(
                    json.dumps([{"measurable": True, "offset_m": v} for v in after])
                )
            return 0

        site._run = run
        site.placed_on_map = lambda s: True
        site.path_correct = True  # (a person's choice since 261216)
        return site, src, calls

    def test_a_doubled_walk_is_corrected_and_kept_when_it_agrees_better(self):
        with tempfile.TemporaryDirectory() as tmp:
            site, src, calls = self._site(tmp, before=[0.7, 0.55, 0.4], after=[0.05, 0.08, 0.04])
            entry = {}
            site._path_fix(src, entry, ["--raw", str(src.path), "--work", str(Path(tmp) / "Farmhouse")])
            self.assertEqual(calls[:4], ["path_correct", "seen_twice", "seen_twice", "run"])
            self.assertTrue(entry["path_correct"]["accepted"])
            self.assertEqual(site.work(src), Path(tmp) / "Farmhouse_path")

    def test_a_correction_that_leaves_a_held_out_return_doubled_is_not_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            site, src, _calls = self._site(tmp, before=[0.7, 0.55], after=[0.1, 0.1], held=(0.09, 0.31))
            entry = {}
            site._path_fix(src, entry, ["--work", str(Path(tmp) / "Farmhouse")])
            self.assertFalse(entry["path_correct"]["accepted"])  # (held-out left at 0.31 m: over 1 ft)
            self.assertEqual(site.work(src), Path(tmp) / "Farmhouse")

    def test_a_held_out_return_a_little_worse_but_not_doubled_is_kept(self):
        """Farmhouse, 261216: returns 6.1 ft -> 0.8 ft at worst; the held-out one 0.09 -> 0.23 m, under 1 ft."""
        with tempfile.TemporaryDirectory() as tmp:
            site, src, _calls = self._site(
                tmp, before=[1.78, 1.87, 0.11, 0.09], after=[0.09, 0.02, 0.23], held=(0.09, 0.23)
            )
            entry = {}
            site._path_fix(src, entry, ["--work", str(Path(tmp) / "Farmhouse")])
            self.assertTrue(entry["path_correct"]["accepted"])

    def test_it_runs_only_when_asked(self):
        """Farmhouse, 261216: it fixed the doubled ground but thickened walls (5.8 -> 8.8 in): off by default."""
        from points_engine.site import Site

        self.assertFalse(Site(Path(tempfile.mkdtemp()), [], 6589, say=lambda *_a: None).path_correct)
        with tempfile.TemporaryDirectory() as tmp:
            site, src, calls = self._site(tmp, before=[0.7, 0.55], after=[0.05])
            site.path_correct = False
            entry = {}
            site._path_fix(src, entry, ["--work", str(Path(tmp) / "Farmhouse")])
            self.assertEqual(calls, [])
            self.assertNotIn("path_correct", entry)

    def test_a_walk_that_agrees_with_itself_is_left_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            site, src, calls = self._site(tmp, before=[0.05, 0.1], after=[])
            entry = {}
            site._path_fix(src, entry, ["--work", str(Path(tmp) / "Farmhouse")])
            self.assertEqual(calls, []) or self.assertNotIn("path_correct", entry)
