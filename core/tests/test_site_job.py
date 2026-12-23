"""The whole run on a made-up site: ground, buildings, trees with trunks, GeoPackage, labelled clouds."""

import time

import laspy
import numpy as np
import pytest
from fakepdal import FakeRunner
from osgeo import ogr
from sites import HOUSE, TREES, TRUNK, UNDERSTORY, X0, Y0, ground_scan, state_scan, terrain, write_cloud

from points_core.site import SiteJob, SiteSettings
from points_core.trees import TreeSettings


@pytest.fixture
def site(tmp_path):
    return state_scan(tmp_path / "state_copc.laz"), ground_scan(tmp_path / "scan.laz"), tmp_path


def layer_rows(path, name):
    ds = ogr.Open(str(path))
    lyr = ds.GetLayerByName(name)
    rows = []
    for f in lyr:
        g = f.GetGeometryRef()
        rows.append({**f.items(), "_geom": g.Clone() if g else None})
    return rows, lyr.GetMetadataItem("DESCRIPTION") or ""


@pytest.fixture
def fake_roofer(tmp_path, monkeypatch):
    """roofer is the stand-in (fakeroofer.py), run as a program like the real one."""
    import sys
    from pathlib import Path

    exe = tmp_path / "roofer"
    exe.write_text(f'#!/bin/sh\nexec {sys.executable} {Path(__file__).parent / "fakeroofer.py"} "$@"\n')
    exe.chmod(0o755)
    monkeypatch.setenv("ROOFER", str(exe))
    monkeypatch.setenv("RIDGEPOINTS_HOME", str(tmp_path / "home"))
    return exe


@pytest.fixture
def no_roofer(tmp_path, monkeypatch):
    monkeypatch.delenv("ROOFER", raising=False)
    monkeypatch.setenv("RIDGEPOINTS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")


def test_everything_on_a_made_up_site(site, fake_roofer):
    state, scan, folder = site
    pct = []
    job = SiteJob(state, scan, runner=FakeRunner(), progress=lambda p, t: pct.append(p))
    job.run()
    text = job.report.text()

    # Buildings: the one house, with its heights.
    rows, desc = layer_rows(job.outputs["gpkg"], "buildings")
    assert len(rows) == 1, text
    b = rows[0]
    x0, y0, x1, y1 = HOUSE
    floor = terrain(X0 + x0 - 3, Y0 + (y0 + y1) / 2)  # the house sits level with its low side
    assert b["roof_z"] == pytest.approx(floor + 18, abs=0.6)
    assert b["eave_z"] == pytest.approx(floor + 10, abs=2.5)
    assert b["ground_z"] == pytest.approx(floor, abs=3)  # the ground around it slopes
    assert b["_geom"].Contains(ogr.CreateGeometryFromWkt(f"POINT ({X0 + (x0 + x1) / 2} {Y0 + (y0 + y1) / 2})"))
    assert "US survey feet" in desc

    # Its roof (roofer) and walls straight down from the roof's edge (Fen 2026-12-06: option 1).
    assert b["footprint_from"] == "roof_edge", text
    walls, wdesc = layer_rows(job.outputs["gpkg"], "building_walls")
    roofs, _ = layer_rows(job.outputs["gpkg"], "building_roofs")
    faces, _ = layer_rows(job.outputs["gpkg"], "building_wall_faces")
    assert len(walls) == 4, text
    assert len(roofs) == 2, text
    assert len(faces) == 4
    for r in roofs:
        assert r["slope"] == pytest.approx(28.1, abs=2)  # 8 ft rise over 15 ft
    lengths = sorted(w["_geom"].Length() for w in walls)  # the roof's own 40 × 30 ft
    assert lengths == pytest.approx([30, 30, 40, 40], abs=2.5)
    for w in walls:
        assert w["seen"] == 0
        assert w["peak_z"] == pytest.approx(floor + (18 if w["_geom"].Length() < 35 else 10), abs=1.5)
    assert "counter-clockwise" in wdesc
    for r in roofs:
        zs = [r["_geom"].GetGeometryRef(0).GetZ(k) for k in range(r["_geom"].GetGeometryRef(0).GetPointCount())]
        assert max(zs) == pytest.approx(floor + 18, abs=0.6)
    assert "roof faces (roofer)" in text

    # Trees: two from the airborne scan's canopy; the trunk under the second traced from the ground up (its
    # crown grown from it, the airborne scan's tree there stepping aside), and the understory stem (less sure).
    trees, desc = layer_rows(job.outputs["gpkg"], "trees")
    assert "US survey feet" in desc and "traced" in desc
    canopy = [t for t in trees if t["method"] == "canopy"]
    traced = [t for t in trees if t["method"] == "traced"]
    assert len(canopy) == 2 and len(traced) == 2, text
    for tx, ty, th, _tr in (TREES[0], TREES[2]):
        t = min(canopy, key=lambda r: np.hypot(r["_geom"].GetX() - X0 - tx, r["_geom"].GetY() - Y0 - ty))
        assert np.hypot(t["_geom"].GetX() - X0 - tx, t["_geom"].GetY() - Y0 - ty) < 4
        assert t["height"] == pytest.approx(th, abs=4)
    t = min(traced, key=lambda r: np.hypot(r["_geom"].GetX() - X0 - TRUNK[0], r["_geom"].GetY() - Y0 - TRUNK[1]))
    assert t["dbh"] == pytest.approx(2 * TRUNK[2], abs=0.1)
    assert t["dbh_height"] == pytest.approx(4.5, abs=0.01)
    assert t["trunk_sure"] == 1 and t["trunk_found"] == "traced"
    assert np.hypot(t["_geom"].GetX() - X0 - TRUNK[0], t["_geom"].GetY() - Y0 - TRUNK[1]) < 0.3
    assert t["height"] == pytest.approx(TREES[1][2], abs=4)  # the crown above it is its own
    u = next(r for r in traced if r is not t)
    assert u["trunk_sure"] == 0 and u["dbh"] == pytest.approx(2 * UNDERSTORY[2], abs=0.1)
    assert u["height"] == pytest.approx(UNDERSTORY[3], abs=1)
    assert all(r["ground_z"] is not None for r in trees)
    assert len({r["tree_id"] for r in trees}) == 4
    # Each trunk as a circle as wide as its DBH, with everything its point says; no trunk measured, no circle.
    circles, cdesc = layer_rows(job.outputs["gpkg"], "dbh")
    assert "no circle" in cdesc and {c["tree_id"] for c in circles} == {r["tree_id"] for r in trees if r["dbh"]}
    assert len(circles) == 2 and "2 have a DBH circle, 2 have no measured trunk" in text
    for c in circles:
        point = next(r for r in trees if r["tree_id"] == c["tree_id"])
        assert {k: v for k, v in c.items() if k != "_geom"} == {k: v for k, v in point.items() if k != "_geom"}
        x0, x1, y0, y1 = c["_geom"].GetEnvelope()
        assert (x1 - x0, y1 - y0) == pytest.approx((c["dbh"], c["dbh"]), rel=0.002)
        assert ((x0 + x1) / 2, (y0 + y1) / 2) == pytest.approx(
            (point["_geom"].GetX(), point["_geom"].GetY()), abs=1e-3
        )
        assert c["_geom"].GetArea() == pytest.approx(np.pi * c["dbh"] ** 2 / 4, rel=0.005)
    trunks, _ = layer_rows(job.outputs["gpkg"], "trunks")
    assert len(trunks) == 2 and all(r["kind"] == "ground" for r in trunks)
    crowns_layer, _ = layer_rows(job.outputs["gpkg"], "crowns")
    assert len(crowns_layer) == 4
    info, _ = layer_rows(job.outputs["gpkg"], "run_info")
    assert len(info) == 1 and (info[0]["contract_version"], info[0]["contract_minor"]) == (6, 1)
    assert info[0]["units"] == "US survey foot"

    # Labelled clouds beside the sources, with TreeID (in 3D) and BuildingID.
    las = laspy.read(job.outputs["state_cloud"])
    assert job.outputs["state_cloud"].endswith("state_classified.copc.laz")
    cls = np.asarray(las.classification)
    tid = np.asarray(las["TreeID"])
    bid = np.asarray(las["BuildingID"])
    assert (cls == 6).sum() > 500 and set(np.unique(bid[cls == 6])) == {1}
    assert (bid[cls != 6] == 0).all()
    assert (tid[cls == 2] == 0).all()
    assert {c["tree_id"] for c in canopy} | {t["tree_id"]} >= set(np.unique(tid[cls == 5])) - {0}
    scan_las = laspy.read(job.outputs["scan1_cloud"])
    assert job.outputs["scan1_cloud"].endswith("scan_classified.copc.laz")
    trunk_ids = np.asarray(scan_las["TreeID"])[np.asarray(scan_las.classification) != 2]
    assert t["tree_id"] in set(np.unique(trunk_ids))  # the trunk's points carry its tree's ID

    assert pct == sorted(pct) and pct[-1] == 100.0
    assert "Trees: 4 in all; 2 traced" in text and "Buildings: 1 found" in text


def test_without_roofer_buildings_are_their_roof_outlines(site, no_roofer):
    state, _scan, _folder = site
    job = SiteJob(state, runner=FakeRunner(), trees=False, clouds=False)
    job.run()
    rows, _ = layer_rows(job.outputs["gpkg"], "buildings")
    assert len(rows) == 1 and rows[0]["footprint_from"] in (None, "roof")
    walls, _ = layer_rows(job.outputs["gpkg"], "building_walls")
    assert walls == []
    assert "roofer isn't installed" in job.report.text()


def test_a_rerun_keeps_ids_and_redoes_only_what_changed(site, fake_roofer):
    state, scan, _folder = site
    runner = FakeRunner()
    first_job = SiteJob(state, scan, runner=runner)
    first_job.run()
    ids = sorted(r["tree_id"] for r in first_job.result["trees"].records)
    first = len(runner.calls)
    job = SiteJob(state, scan, runner=runner, clouds=False)
    job.run()
    assert len(runner.calls) == first  # nothing costly redone
    assert sorted(r["tree_id"] for r in job.result["trees"].records) == ids
    assert "roofer" not in job.ran and "trunks" not in job.ran
    job = SiteJob(state, scan, runner=runner, clouds=False, settings=SiteSettings(trees=TreeSettings(split=0.8)))
    job.run()
    assert len(runner.calls) == first  # a tree setting needs no PDAL work


def test_state_only_run(site):
    state, _scan, _folder = site
    job = SiteJob(state, runner=FakeRunner())
    job.run()
    trees, _ = layer_rows(job.outputs["gpkg"], "trees")
    assert len(trees) == 3 and all(t["trunk_found"] == "under_top" and t["dbh"] is None for t in trees)
    assert all(t["method"] == "canopy" for t in trees)
    assert "no ground-based scan" in job.report.text()


def test_a_run_that_stops_part_way_resumes_and_leaves_no_damaged_files(site):
    """Fen (2026-12-06): long runs may fail; restart from the last good data, not from the start."""
    state, scan, folder = site

    class Crashes(FakeRunner):
        def label(self, src, dst, id_rasters, rules, tree_slabs=None, wall_cells=None, **_more):
            open(dst, "wb").write(b"half a file")  # PDAL dies part-way through writing
            raise RuntimeError("PDAL stopped")

    first = Crashes()
    with pytest.raises(RuntimeError):
        SiteJob(state, scan, runner=first).run()
    assert not (folder / "state_classified.copc.laz").exists()  # no damaged cloud under the real name
    runner = FakeRunner()
    job = SiteJob(state, scan, runner=runner)
    job.run()
    done_before = {k for k in first.calls if k[0] in ("prepare", "hag", "read")}
    again = [c for c in runner.calls if c[0] in ("prepare", "hag", "read")]
    # all kept from the stopped run (the final cloud's thinning reads the labelled cloud just written: new work)
    assert not [c for c in again if not str(c[1]).endswith("_classified.copc.laz")]
    assert done_before and job.outputs["state_cloud"].endswith("state_classified.copc.laz")
    assert laspy.read(job.outputs["state_cloud"]).header.point_count > 0


def test_a_projects_folder_holds_the_results_and_the_rest_is_in_subfolders(site, tmp_path):
    """Fen 261212: "I'd prefer under Lidar_xxxx it's just the resulting files, the state scan
    processed, the ground dem, and if there are other files they go into a subfolder"."""
    state, scan, folder = site
    out, scans = tmp_path / "Lidar_Newbuild", tmp_path / "Lidar Scan_Newbuild"
    old = out / "Newbuild_points_work"  # a run by 0.8.0 left its working files under the old name
    old.mkdir(parents=True)
    (old / "left.txt").write_text("kept")
    job = SiteJob(
        state,
        scan,
        out_dir=out,
        name="Newbuild",
        runner=FakeRunner(),
        cloud_dirs={"state": out, "scan": scans},
        readme=True,
    )
    job.run()
    assert sorted(p.name for p in out.iterdir()) == sorted(
        [
            "README.txt",
            f"Ridge Points to Ridge_Newbuild_{time.strftime('%y%m%d')}.gpkg",
            "Newbuild_combined_ground.tif",
            "Newbuild_air_ground.tif",
            "backend",
            "Newbuild_air_scan_FINAL.copc.laz",
        ]
    )
    assert sorted(p.name for p in (out / "backend").iterdir()) == ["details", "working"]  # (Fen 261220)
    assert sorted(p.name for p in (out / "backend" / "details").iterdir()) == [
        "Newbuild_ground_change.tif",
        "Newbuild_ground_flags.tif",
        "Newbuild_ground_record.json",
        "Newbuild_ground_weight.tif",
        "steps",  # (what the next run needn't do again: Fen 261221)
    ]
    assert (out / "backend" / "working" / "left.txt").read_text() == "kept" and not old.exists()
    assert [p.name for p in scans.iterdir()] == ["scan_classified.copc.laz"]
    assert not list(folder.glob("*_classified.copc.laz"))  # nothing written beside the sources
    readme = (out / "README.txt").read_text()
    assert "Ridge Points to Ridge_Newbuild_" in readme and "HeightAboveGround" in readme and "working/" in readme
    # every labelled point carries its height above the ground (Fen asked whether it does)
    las = laspy.read(job.outputs["state_cloud"])
    assert "HeightAboveGround" in las.point_format.dimension_names


def test_a_scan_that_is_not_on_the_site_stops_the_run_at_once(tmp_path):
    """Fen's Mac, 261219 (Woodland): raw scans in the scanner's own coordinates (near 0, 0), labelled with the site's
    coordinate system but never moved there, ran to 72 % and ended in "zero-size array to reduction operation
    minimum which has no identity". Said at the start now, with the scan's name and what to do."""
    import laspy

    from points_core.report import Stop

    state, scan = state_scan(tmp_path / "state_copc.laz"), str(tmp_path / "Home Raw.laz")
    las = laspy.read(ground_scan(tmp_path / "scan.laz"))
    x, y = np.asarray(las.x) - X0 - 150, np.asarray(las.y) - Y0 - 150
    write_cloud(scan, x, y, np.asarray(las.z), np.asarray(las.classification))
    r = FakeRunner()
    with pytest.raises(Stop, match="Home Raw.laz isn't on the site.*Transform points"):
        SiteJob(state, [scan], runner=r, clouds=False).run()
    assert not r.calls  # before anything slow


def test_a_scan_with_nothing_above_the_ground_leaves_the_trees_to_the_airborne_scan(tmp_path):
    """The same crash's other way in: a ground scan of open ground only (no point a foot up)."""
    import laspy

    state = state_scan(tmp_path / "state_copc.laz")
    src = ground_scan(tmp_path / "scan.laz", trunks=False)
    las = laspy.read(src)
    flat = str(tmp_path / "flat.laz")
    write_cloud(flat, np.asarray(las.x), np.asarray(las.y), np.asarray(las.z), np.full(len(las.x), 2))
    job = SiteJob(state, [flat], runner=FakeRunner(), clouds=False)
    job.run()
    assert job.result["trees"].records and "no points more than a foot above the ground" in job.report.text()


def test_ground_scans_alone(site, no_roofer):
    """Fen 261219: can it run on ground scans with no airborne scan, and is its ground still right?"""
    _state, scan, folder = site
    job = SiteJob("", [scan], runner=FakeRunner(), out_dir=folder / "out", name="s")
    job.run()
    text = job.report.text()
    from points_core.grids import Grid

    g = Grid.read(job.outputs["ground"])
    r, c = g.spec.index(np.array([X0 + 150.0]), np.array([Y0 + 140.0]))
    assert abs(g.values[r[0], c[0]] - terrain(X0 + 150.0, Y0 + 140.0)) < 0.3
    assert "no airborne scan" in text and "less sure further out" in text and "Nothing could check" in text
    trees, _ = layer_rows(job.outputs["gpkg"], "trees")
    traced = [t for t in trees if t["method"] == "traced"]
    assert (
        traced
        and min(np.hypot(t["_geom"].GetX() - X0 - TRUNK[0], t["_geom"].GetY() - Y0 - TRUNK[1]) for t in traced) < 2
    )
    assert "state_cloud" not in job.outputs and any(
        k.endswith("_cloud") for k in job.outputs
    )  # nothing written twice
    cls = np.asarray(laspy.read(next(v for k, v in job.outputs.items() if k.endswith("_cloud"))).classification)
    assert not (cls == 6).any()  # no roof made up from a canopy
    for said in ("airborne scan's canopy", "airborne scan's ground is used"):
        assert said not in text


def test_several_ground_scans_alone(site, no_roofer):
    _state, scan, folder = site
    two = ground_scan(folder / "two.laz", center=(190.0, 150.0), seed=5)
    job = SiteJob(None, [scan, two], runner=FakeRunner(), out_dir=folder / "out", name="s", clouds=False)
    job.run()
    assert "scan.laz against two.laz" in job.report.text()  # still checked against each other


def test_no_scan_at_all_is_said(tmp_path):
    from points_core.report import Stop

    with pytest.raises(Stop, match="no scan to work on"):
        SiteJob("", [], runner=FakeRunner(), out_dir=tmp_path).run()
