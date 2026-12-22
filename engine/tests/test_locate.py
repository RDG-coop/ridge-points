"""Locating one scan by its transform points, and merging again without building (Fen 261220)."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from points_engine.scan import locate as L


class OwnPlacementIsPutBack(unittest.TestCase):
    def test_a_try_leaves_the_scan_as_it_was_links_and_all(self):
        """A corrected scan links to the stages of the scan it came from (Woodland, 261220: "File exists")."""
        with tempfile.TemporaryDirectory() as tmp:
            base, work, site = Path(tmp) / "House", Path(tmp) / "House_height", Path(tmp)
            (base / "ties").mkdir(parents=True)
            (base / "ties" / "placement.json").write_text("old")
            work.mkdir()
            (work / "ties").symlink_to(base / "ties", target_is_directory=True)
            L.set_aside(work)
            self.assertFalse((work / "ties").exists())
            (work / "ties").mkdir()
            (work / "ties" / "placement.json").write_text("tried")
            (work / "tiesheight").mkdir()
            L.put_back(work)
            self.assertTrue((work / "ties").is_symlink())
            self.assertFalse((work / "tiesheight").exists())  # it had none
            self.assertEqual(sorted(p.name for p in work.iterdir()), ["ties"])
            (site / "locate" / "House" / "ties").mkdir(parents=True)
            (site / "locate" / "House" / "ties" / "placement.json").write_text("new")
            L.take_up(site, "House", work)
            self.assertEqual((work / "ties" / "placement.json").read_text(), "new")
            self.assertEqual((base / "ties" / "placement.json").read_text(), "old")


class Heights(unittest.TestCase):
    def test_the_floor_is_the_flat_level_under_the_scanner(self):
        from points_engine.scan import gis_export
        from points_engine.scan.ties_height import floor_z

        rng = np.random.default_rng(0)
        flat = lambda z, n: np.c_[rng.uniform(0, 5, (n, 2)), np.full(n, z) + rng.normal(0, 0.01, n)]  # noqa: E731
        P = np.vstack([flat(-1.5, 3000), flat(-0.75, 800), flat(1.0, 4000)])  # a floor, a table, a ceiling
        N = np.tile([0.0, 0.0, 1.0], (len(P), 1))
        with mock.patch.object(gis_export, "scan_path_local", lambda _w: np.zeros((50, 3))):
            self.assertAlmostEqual(floor_z(".", P, N), -1.5, delta=0.01)
            self.assertIsNone(floor_z(".", P[3800:], N[3800:]))

    def test_rooms_dont_take_their_height_from_the_ground_outside(self):
        from points_engine.scan.ties_height import of_rooms

        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "trajectory").mkdir()
            for inside in (True, False):
                (Path(tmp) / "trajectory" / "DONE.json").write_text(json.dumps({"settings": {"indoors": inside}}))
                self.assertEqual(of_rooms(tmp), inside)

    def test_a_scan_with_elevations_meets_a_gps_anchors_own_heights(self):
        """An anchor placed by GPS keeps heights above the ellipsoid, 28 m from elevations in New England."""
        from points_engine.scan.merge_scans import apply, by_own_points

        eye = np.eye(4).tolist()
        place = {"utm_epsg": 32618, "correction_utm": eye, "local_origin_utm": [0, 0, 0]}
        mine = {**place, "source": "ties", "heights_are_elevations": True}
        p = np.array([[1.0, 2.0, 100.0]])
        self.assertAlmostEqual(apply(by_own_points(mine, {**place, "source": "usgs_3dep"}, -28.0), p)[0, 2], 72.0)
        self.assertAlmostEqual(apply(by_own_points(mine, mine, -28.0), p)[0, 2], 100.0)

    def test_a_scan_already_merged_is_not_compared_with_itself(self):
        """Woodland's House, 261220: 14 cm "from the merged scan's walls", which held House; 25 from Barn's."""
        from points_engine.scan import merge_scans

        eye = np.eye(4).tolist()
        place = {"utm_epsg": 32618, "correction_utm": eye, "local_origin_utm": [0, 0, 0], "source": "ties"}
        place["heights_are_elevations"] = True
        y, z = (v.ravel() for v in np.meshgrid(np.arange(0, 10, 0.05), np.arange(0, 3, 0.05)))
        wall = lambda x: np.c_[np.full(len(y), x), y, z]  # noqa: E731
        N = np.tile([1.0, 0.0, 0.0], (len(y), 1)).astype(np.float32)
        clouds = {"Barn_shear": wall(2.0), "House": wall(2.2)}
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "merged").mkdir()
            for n in clouds:
                np.save(Path(tmp) / "merged" / f"transform_{n}.npy", np.eye(4))
            scans = {"Barn": {"work_final": f"{tmp}/Barn_shear"}, "House": {"work_final": f"{tmp}/House"}}
            rec = {"anchor": {"scan": "Barn"}, "scans": scans, "merge": {"placed": ["Barn", "House"]}}
            with (
                mock.patch("points_engine.scan.common.placement", lambda _w: place),
                mock.patch.object(merge_scans, "load", lambda w: (clouds[w.name], None, N)),
            ):
                cm, _places = L.walls_apart(Path(tmp), rec, "House", place, clouds["House"], N)
        self.assertAlmostEqual(cm, 20.0, delta=0.5)


class Remerge(unittest.TestCase):
    def _site(self, root, anchor_on_map=True):
        from points_engine.site import Site

        names = ("Barn", "House", "Fields", "Second")
        for n in names:
            (root / "raw" / n / "calibration").mkdir(parents=True)
            (root / "raw" / n / "calibration" / "calib.json").write_text("{}")
            (root / n / "clean").mkdir(parents=True)
            (root / n / "clean" / "cloud_clean_local.ply").write_text("x")
        if anchor_on_map:
            (root / "Barn" / "export").mkdir()
            (root / "Barn" / "export" / "DONE.json").write_text("{}")
        (root / "merged" / "gis").mkdir(parents=True)
        scans = {"House": {"method": "4 its own transform points"}, "Second": {"method": "1 walls top view"}}
        done = {"scans": scans, "merge": {"scans_in_order": ["Barn", "House", "Second"], "not_placed": ["Fields"]}}
        (root / "merged" / "DONE.json").write_text(json.dumps(done))
        rec = {
            "state": "done",
            "steps": [],
            "anchor": {"scan": "Barn"},
            "scans": {n: {"state": "built", "work_final": str(root / n)} for n in names},
            "outputs": {"classify": "the last one"},
        }
        (root / "site.json").write_text(json.dumps(rec))
        return Site(root, [root / "raw" / n for n in names], 6590, say=lambda *_a: None)

    def _tried(self, root, name, ok=True):
        (root / "locate" / name / "ties").mkdir(parents=True)
        (root / "locate" / name / "ties" / "placement.json").write_text('{"source": "ties", "located": true}')
        (root / "locate" / name / "report.json").write_text(json.dumps({"ok": ok}))

    def test_only_what_was_located_is_worked_out_again(self):
        from points_engine.site import Site

        with tempfile.TemporaryDirectory() as tmp:
            root, runs = Path(tmp), []
            site = self._site(root)
            self._tried(root, "Fields")

            def run(self_, tool, *a):
                runs.append((tool, list(map(str, a))))
                if tool == "merge_scans":
                    done = {"merge": {"scans_in_order": ["Barn", "House", "Fields", "Second"], "not_placed": []}}
                    (root / "merged" / "DONE.json").write_text(json.dumps(done))
                return 0

            with mock.patch.object(Site, "_run", run):
                rec = site.remerge(["Fields"])
            self.assertEqual([t for t, _a in runs], ["merge_scans", "gis_export"])
            args = runs[0][1]
            self.assertEqual(args[args.index("--keep") + 1 : args.index("--by-points")], ["Second"])
            self.assertEqual(args[args.index("--by-points") + 1 :], ["House", "Fields"])
            self.assertEqual((rec["state"], rec["merge"]["not_placed"]), ("done", []))
            self.assertTrue((root / "Fields" / "ties" / "placement.json").exists())

    def test_it_stops_before_touching_anything_when_something_is_missing(self):
        from points_engine.site import Site

        for name, ok, on_map, said in (("Fields", False, True, "previewed"), ("Fields", True, False, "Barn")):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                site = self._site(root, on_map)
                self._tried(root, name, ok)
                with mock.patch.object(Site, "_run", side_effect=AssertionError):
                    rec = site.remerge([name])
                self.assertIn(said, rec["remerge"]["failed"])
                self.assertEqual((rec["state"], rec["outputs"]["classify"]), ("done", "the last one"))
                self.assertFalse((root / name / "ties").exists())

    def test_a_new_site_with_no_scan_on_the_map_is_placed_by_its_anchor(self):
        """Fen 261220: two new scans, no GPS, no points: they merge onto the largest, which is then located."""
        from points_engine.site import Site

        with tempfile.TemporaryDirectory() as tmp:
            root, runs = Path(tmp), []
            site = self._site(root, anchor_on_map=False)

            def run(self_, tool, *a):
                runs.append(tool)
                if tool == "gis_export":
                    for f in ("merged.laz", "merged_asmeasured.laz"):
                        (root / "merged" / "gis" / f).write_text("x")
                if tool == "merge_scans":
                    done = {"merge": {"scans_in_order": ["Barn", "House", "Second"], "not_placed": []}}
                    (root / "merged" / "DONE.json").write_text(json.dumps(done))
                return 0

            with mock.patch.object(Site, "_run", run), mock.patch.object(Site, "_quality"):
                site.record = json.loads((root / "site.json").read_text())  # (as after its build)
                barn = next(s for s in site.sources if s.name == "Barn")
                site._merged(barn, list(site.sources))
                outs = site.record["outputs"]
                self.assertFalse(outs["on_map"])
                self.assertEqual(outs["not_placed"], {"Barn": str(root / "merged" / "gis" / "merged.laz")})
                self._tried(root, "Barn")
                rec = site.remerge(["Barn"])
            self.assertTrue(rec["outputs"]["on_map"])
            self.assertNotIn("Barn", rec["outputs"]["not_placed"])

    def test_a_site_of_one_scan_without_gps_can_be_located_too(self):
        from points_engine.site import Site

        with tempfile.TemporaryDirectory() as tmp:
            root, runs = Path(tmp), []
            site = self._site(root, anchor_on_map=False)
            site.sources = [s for s in site.sources if s.name == "Barn"]
            (root / "merged" / "DONE.json").unlink()
            rec = json.loads((root / "site.json").read_text())
            rec["scans"] = {"Barn": rec["scans"]["Barn"]}
            (root / "site.json").write_text(json.dumps(rec))

            def run(self_, tool, *a):
                runs.append(tool)
                if tool == "gis_export":
                    f = Path(a[a.index("--out") + 1])
                    f.parent.mkdir(exist_ok=True)
                    f.write_text("x")
                if tool == "run":
                    (root / "Barn" / "export").mkdir()
                    (root / "Barn" / "export" / "DONE.json").write_text("{}")
                return 0

            with mock.patch.object(Site, "_run", run), mock.patch.object(Site, "_quality"):
                site.record = rec
                site._merge(site.sources)
                self.assertTrue(Path(site.record["outputs"]["not_placed"]["Barn"]).is_file())
                self._tried(root, "Barn")
                rec = site.remerge(["Barn"])
            self.assertEqual(runs, ["gis_export", "run", "quality"][: len(runs)])
            self.assertTrue(rec["outputs"]["on_map"])
            self.assertEqual(rec["remerge"], {"located": ["Barn"]})


if __name__ == "__main__":
    unittest.main()
