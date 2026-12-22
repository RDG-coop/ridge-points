"""The results a person sees (Fen 261219): names that say what is in a file, crowns at the boundary, and working files
gone after a run that finished."""

import json
import time
from pathlib import Path

import numpy as np
from fakepdal import FakeRunner
from sites import TREES, X0, Y0, ground_scan, state_scan

from points_core import edits, gpkg, names, tidy
from points_core.report import Report
from points_core.site import SiteJob, cloud_path


def _run(state, out, scan=None, **more):
    job = SiteJob(
        state,
        scan,
        out_dir=out,
        name="BiWa",
        runner=FakeRunner(),
        cloud_dirs={"state": out, "scan": out},
        readme=True,
        **more,
    )
    job.run()
    return job


def test_names_say_what_is_in_a_file_and_an_earlier_runs_are_carried_over(tmp_path):
    state, out = state_scan(tmp_path / "USGS_tile.laz"), tmp_path / "Lidar_BiWa"
    job = _run(state, out)
    files = {p.name for p in out.iterdir() if p.is_file()}
    found = f"Ridge Points to Ridge_BiWa_{time.strftime('%y%m%d')}.gpkg"
    assert files == {found, "BiWa_air_ground.tif", "BiWa_air_scan_FINAL.copc.laz", "README.txt"}  # (contract 6.0)
    ids = sorted(r["tree_id"] for r in gpkg.rows(job.outputs["gpkg"], "trees"))
    edits.record(job.outputs["gpkg"], "merge", ids[:2])
    # the same folder as 0.8.7.4 left it, then a run with a ground scan too
    for new, old in (
        (found, "BiWa_points.gpkg"),
        ("BiWa_air_ground.tif", "BiWa_points_ground.tif"),
        ("BiWa_air_scan_FINAL.copc.laz", "USGS_tile_points.copc.laz"),
    ):
        (out / new).rename(out / old)
    (out / "BiWa_points_ground.tif.aux.xml").write_text("x")
    (out / "USGS_tile_points - by class.qml").write_text("x")
    (out / "mine.txt").write_text("a person's own file")
    job = _run(state, out, ground_scan(tmp_path / "walk.laz"))
    assert {p.name for p in out.iterdir() if p.is_file()} == {
        found,
        "BiWa_combined_ground.tif",
        "BiWa_air_ground.tif",
        "BiWa_air_scan_FINAL.copc.laz",
        "walk_classified.copc.laz",
        "README.txt",
        "mine.txt",
    }
    assert len(gpkg.read_edits(job.outputs["gpkg"])) == 1  # the edit made before the names changed
    assert names.site_of(job.outputs["gpkg"]) == names.site_of("x/BiWa_points.gpkg") == "BiWa"


def test_the_categories_file_is_in_the_project_folder_with_its_date(tmp_path):
    """Fen 261220: "Ridge Points Categories_<code>_YYMMDD.gpkg" in the project's own folder (it was in Lidar_<code>,
    and read as the airborne scan's alone). A run on a later day starts from the last one's numbers and edits, and
    leaves that day's file as it was."""
    state, out = state_scan(tmp_path / "USGS_tile.laz"), tmp_path / "Lidar_BiWa"
    out.mkdir()
    today = tmp_path / f"Ridge Points to Ridge_BiWa_{time.strftime('%y%m%d')}.gpkg"
    job = _run(state, out, categories_dir=tmp_path)
    assert job.outputs["gpkg"] == str(today) and today.is_file() and not list(out.glob("*.gpkg"))
    assert f"{today.name}: " in (out / "README.txt").read_text() and "from the airborne scan." in job.report.text()
    ids = sorted(r["tree_id"] for r in gpkg.rows(today, "trees"))
    edits.record(today, "merge", ids[:2])
    # yesterday's; another site's; and 0.8.7.7's name in the airborne folder, older than both
    day = tmp_path / "Ridge Points to Ridge_BiWa_261201.gpkg"
    today.rename(day)
    (tmp_path / "Ridge Points to Ridge_BiWa North_261202.gpkg").write_bytes(b"x")
    (out / "BiWa_combined_trees_and_buildings.gpkg").write_bytes(b"x")
    was = tmp_path / "Ridge Points Categories_BiWa_261130.gpkg"  # (0.8.7.8's name: replaced, as the others)
    was.write_bytes(b"x")
    before = day.read_bytes()
    assert names.existing([tmp_path, out], "BiWa", "gpkg")[0] == day
    job = _run(state, out, ground_scan(tmp_path / "walk.laz"), categories_dir=tmp_path)
    assert len(gpkg.read_edits(today)) == 1 and day.read_bytes() == before
    assert len(gpkg.rows(today, "run_info")) == 2  # the run history goes on
    assert "from the airborne scan and the ground scans together." in job.report.text()
    assert not (out / "BiWa_combined_trees_and_buildings.gpkg").exists() and not was.exists()  # earlier names go
    assert (tmp_path / "Ridge Points to Ridge_BiWa North_261202.gpkg").exists()
    assert names.site_of(today) == "BiWa" and names.site_of("x/BiWa_combined_trees_and_buildings.gpkg") == "BiWa"


def test_a_run_that_stops_leaves_no_file_with_todays_date(tmp_path, monkeypatch):
    """The last file was copied under the new name before the trees were found: a stopped run left old results dated
    today."""
    import pytest

    state, out = state_scan(tmp_path / "USGS_tile.laz"), tmp_path / "Lidar_BiWa"
    today = Path(_run(state, out, categories_dir=tmp_path).outputs["gpkg"])
    today.rename(tmp_path / "Ridge Points to Ridge_BiWa_261201.gpkg")

    def stop(*_a, **_k):
        raise RuntimeError("stopped")

    monkeypatch.setattr(SiteJob, "_trees", stop)
    with pytest.raises(RuntimeError, match="stopped"):
        _run(state, out, categories_dir=tmp_path)
    assert not today.exists()


def test_a_finished_file_used_again_is_never_written_over_or_taken_away(tmp_path):
    first = tmp_path / "BiWa_airborne_classified.copc.laz"
    assert cloud_path(str(first), tmp_path, None, tmp_path, "BiWa") != first
    first.write_bytes(b"x")
    names.take_away([first], Report(), keep=[str(first)])
    assert first.exists()


def test_a_crown_cut_by_the_boundary_is_not_a_tree_of_its_own(tmp_path):
    """Fen's picture, 261219: a row of trees on the boundary's line. A tree standing outside keeps the part of its
    crown that reaches in, uncounted; one standing inside counts, however close to the line."""
    state = state_scan(tmp_path / "state.laz", density=4.0)
    tx, ty, _h, radius = TREES[0]
    for reach, counted in ((-8.0, 0), (8.0, 1)):  # the line 8 ft past the trunk's far side, then 8 ft short of it
        x0 = X0 + tx - reach
        ring = [(x0, Y0 + 20), (x0 + 62, Y0 + 20), (x0 + 62, Y0 + 140), (x0, Y0 + 140), (x0, Y0 + 20)]
        line = "POLYGON ((" + ", ".join(f"{x} {y}" for x, y in ring) + "))"
        job = _run(state, tmp_path / f"out{counted}", boundary=line)
        trees = gpkg.rows(job.outputs["gpkg"], "trees")
        outside = gpkg.rows(job.outputs["gpkg"], "crowns_outside")
        [info] = gpkg.rows(job.outputs["gpkg"], "run_info")  # (Ridge, 261220: the area a run kept to is recorded)
        area = json.loads(info["settings"])["area"]
        assert area["wkt"] == line and area["acres"] == 0.17 and "points outside it are left out" in info["notes"]
        assert (len(trees), len(outside)) == (counted, 1 - counted)
        assert all(abs(r["x"] - X0 - tx) < 6 and abs(r["y"] - Y0 - ty) < 6 for r in trees)


def test_working_files_go_after_a_run_but_what_a_shear_needs_stays(tmp_path):
    state, out = state_scan(tmp_path / "s.laz"), tmp_path / "Lidar_BiWa"
    _run(state, out, ground_scan(tmp_path / "walk.laz"))
    results = {p.name: p.stat().st_size for p in out.iterdir() if p.is_file()}
    assert tidy.grounds(out) == str(out / "backend" / "working")
    freed, failed = tidy.after_run(out)
    assert freed > 0 and not failed and not (out / "backend" / "working").exists()
    assert {p.name: p.stat().st_size for p in out.iterdir() if p.is_file()} == results
    from points_core.grids import Grid

    kept = tidy.grounds(out)
    assert kept.endswith("ground_compared")
    assert all(np.isfinite(Grid.read(f"{kept}/{g}").values).any() for g in tidy.GROUNDS)
    _run(state, tmp_path / "alone")
    tidy.after_run(tmp_path / "alone")
    assert not (tmp_path / "alone" / "backend" / "details" / "ground_compared").exists()


def test_a_canopy_trees_outline_follows_the_points_it_ended_up_with():
    """Fen's picture, 261219: a crown's outline beside its tree. The outline was the crown seen from above, though
    crowns grown in 3D had since given the tree other points."""
    from osgeo import ogr
    from sites import wkt_6590

    from points_core import crowns3d as C3
    from points_core.grids import Grid, GridSpec
    from points_core.units import crs_units

    spec = GridSpec(0.0, 0.0, 1.0, 100, 60, wkt_6590())
    first = np.zeros(spec.shape)
    first[20:40, 10:30] = 1  # tree 1 as seen from above: x 10 to 30
    first[20:40, 70:90] = 2  # tree 2, past the ground scan's reach
    first[5:10, 40:45] = 3  # tree 3, whose points all went to a neighbour
    chm = Grid(spec, np.where(first > 0, 50.0, np.nan))
    rng = np.random.default_rng(4)
    x, y, h = rng.uniform(20, 50, 4000), rng.uniform(20, 40, 4000), rng.uniform(5, 40, 4000)  # tree 1's points
    records = [{"tree_id": t, "height": 50.0, "canopy_width": 20.0} for t in (1, 2, 3)]
    got = C3.redraw(records, x, y, h, np.ones(4000, int), (0, 0, 60, 60), Grid(spec, first), chm, crs_units(spec.wkt))
    assert set(got) == {1, 3} and got[3] == (None, {})
    outline = ogr.CreateGeometryFromWkb(got[1][0])
    x0, x1, _y0, _y1 = outline.GetEnvelope()
    assert 19 <= x0 <= 21 and 49 <= x1 <= 51
    assert got[1][1]["height"] < 41 and 22 < got[1][1]["canopy_width"] < 27  # its old top isn't its own any more


def test_an_earlier_result_goes_with_the_look_qgis_opens_it_with(tmp_path):
    """Fen 261220: point size and hillshade kept beside the files (<file>.qml, as QGIS names it); a replaced result's
    goes with it, and nothing else of the same first name."""
    old, ground = tmp_path / "BiWa_points.copc.laz", tmp_path / "BiWa_points_ground.tif"
    for f in (old, ground, tmp_path / "BiWa_points.copc.qml", tmp_path / "BiWa_points_ground.qml"):
        f.write_bytes(b"x")
    keep = tmp_path / "BiWa_points.qml"  # (someone else's)
    keep.write_bytes(b"x")
    names.take_away([old, ground], Report())
    assert sorted(p.name for p in tmp_path.iterdir()) == ["BiWa_points.qml"]


def test_after_a_run_the_scan_engines_photos_go_and_come_back_when_needed(tmp_path):
    """Fen 261220: "by default, at the end of a run, the system should delete all unnecessary process files". The
    photos taken out of each recording go (Woodland: 55 of 82 GB); a corrected scan's link to them is left alone."""
    import os

    from points_core import tidy

    work = tmp_path / "backend" / "working"
    ingest = work / "House" / "ingest"
    (ingest / "images" / "left").mkdir(parents=True)
    (ingest / "images" / "left" / "1.jpg").write_bytes(b"x" * 4000)
    (ingest / "DONE.json").write_text("{}")
    (ingest / "lidar.npz").write_bytes(b"kept")
    (work / "House_path").mkdir()
    os.symlink(ingest, work / "House_path" / "ingest")
    freed, failed = tidy.photos(work)
    assert (freed, failed) == (4000, []) and not (ingest / "images").exists()
    assert (ingest / tidy.PHOTOS_GONE).is_file() and (ingest / "lidar.npz").is_file()
    assert tidy.photos(work) == (0, [])  # (once)
