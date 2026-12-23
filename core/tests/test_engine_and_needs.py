"""The plugin's side of the scan engine (finding it, its environment, following a run) and the list
of what is needed. The engine itself is not started here; its own tests are in engine/tests."""

import json
import os
import sys

import pytest

from points_core import engine, needs


def test_without_an_engine_it_says_so_and_offers_the_install(tmp_path, monkeypatch):
    monkeypatch.setenv("RIDGEPOINTS_HOME", str(tmp_path))
    monkeypatch.delenv("RIDGEPOINTS_ENGINE_PYTHON", raising=False)
    assert engine.python() is None
    ok, line = engine.status()
    assert not ok and "Install scan engine" in line
    n = {x.key: x for x in needs.all_needs()}
    assert n["engine"].action == "install_engine" and not n["engine"].essential
    assert n["roofer"].action == "install_roofer"
    assert n["pdal"].essential and n["scipy"].essential
    assert "Scan engine" in needs.headline(list(n.values()))


def test_the_engine_is_started_clear_of_qgis_python(tmp_path, monkeypatch):
    # QGIS sets PYTHONHOME for its own Python; handed to another Python it stops it from starting
    monkeypatch.setenv("PYTHONHOME", "/Applications/QGIS.app/Contents/Frameworks")
    monkeypatch.setenv("PYTHONPATH", "/somewhere/qgis/python")
    monkeypatch.setenv("RIDGEPOINTS_ENGINE_PYTHON", sys.executable)
    env = engine.run_env()
    assert "PYTHONHOME" not in env
    assert env["PYTHONPATH"] == str(engine.source())
    assert (engine.source() / "points_engine" / "__main__.py").is_file()
    cmd = engine.site_command(tmp_path, ["/scans/A", "/scans/B"], 6590, "0 0.071 -0.008", "A")
    assert cmd[:4] == [sys.executable, "-m", "points_engine", "site"]
    assert cmd[cmd.index("--epsg") + 1] == "6590" and cmd[cmd.index("--anchor") + 1] == "A"
    assert cmd[-2:] == ["--shear-spacing-ft", "100"]
    assert cmd[cmd.index("--lever-arm") + 1 : cmd.index("--lever-arm") + 4] == ["0", "0.071", "-0.008"]


def test_progress_is_read_from_the_records(tmp_path):
    assert engine.site_progress(tmp_path)["state"] == "none"
    site = {
        "state": "running",
        "scans": {"House": {"state": "built"}, "Barn": {"state": None}},
        "steps": [{"text": "Building scan 2 of 2: Barn"}],
        "outputs": {},
    }
    (tmp_path / "site.json").write_text(json.dumps(site))
    (tmp_path / "Barn").mkdir()
    job = {"progress": 0.5, "now": "cloud", "stages": {"cloud": {"title": "Building and colouring the points"}}}
    (tmp_path / "Barn" / "job.json").write_text(json.dumps(job))
    (tmp_path / "site.pid").write_text(str(os.getpid()))  # a process that is alive
    p = engine.site_progress(tmp_path)
    assert p["state"] == "running"
    assert abs(p["fraction"] - 0.9 * 1.5 / 2) < 1e-6  # one scan built, the other half way
    # Fen 261212: with several scans the status says which one it is on
    assert p["text"] == "Scan 2 of 2: Barn: Building and colouring the points"
    # the count is known from the start, before the later scans have a record of their own
    site.update(scan_count=5, scans={"House": {"state": None}})
    (tmp_path / "site.json").write_text(json.dumps(site))
    (tmp_path / "House").mkdir()
    (tmp_path / "House" / "job.json").write_text(json.dumps(job))
    p = engine.site_progress(tmp_path)
    assert p["text"].startswith("Scan 1 of 5: House") and abs(p["fraction"] - 0.9 * 0.5 / 5) < 1e-6
    site.update(scan_count=2, scans={"House": {"state": "built"}, "Barn": {"state": None}})
    (tmp_path / "site.json").write_text(json.dumps(site))
    # the engine is gone but the record still says running: it stopped, and that is said
    (tmp_path / "site.pid").write_text("999999999")
    p = engine.site_progress(tmp_path)
    assert p["state"] == "stopped" and "picks up where it left off" in p["text"]
    site.update(state="done", outputs={"classify": "x.laz", "on_map": True})
    (tmp_path / "site.json").write_text(json.dumps(site))
    p = engine.site_progress(tmp_path)
    assert p["state"] == "done" and p["fraction"] == 1.0 and p["outputs"]["classify"] == "x.laz"


def test_a_folder_that_is_not_a_recording_is_refused_in_plain_words(tmp_path):
    assert "isn't a Raven recording" in engine.recording_problems(tmp_path)[0]
    (tmp_path / "calibration").mkdir()
    (tmp_path / "calibration" / "calib.json").write_text("{}")
    assert engine.recording_problems(tmp_path) == []
    assert engine.recording_problems(tmp_path / "gone")


def test_there_is_an_installer_for_macs_and_windows():
    for key in (("Darwin", "arm64"), ("Windows", "AMD64"), ("Linux", "x86_64")):
        assert engine.RELEASES[key].startswith("micromamba-")


def test_the_panel_settings_reach_the_run():
    # Fen 2026-12-12: the blend band wider by default (36 ft), and a setting; a scan the engine built
    # is not filtered for strays a second time (it set aside real points in tree crowns)
    from sites import wkt_6590

    from points_core import panel as P
    from points_core import pipelines
    from points_core.units import crs_units

    st = P.site_settings({})
    assert abs(st.ground.band_m - 36 * pipelines.FT) < 1e-9
    assert st.ground.clean.scan_outliers is True
    st = P.site_settings({"blend_band": 20.0, "scans_cleaned": True})
    assert abs(st.ground.band_m - 20 * pipelines.FT) < 1e-9
    assert st.ground.clean.scan_outliers is False
    u = crs_units(wkt_6590())

    def kinds(clean):
        stages = pipelines.clean_and_ground("a.laz", "b.laz", u, pipelines.SCAN_SMRF, clean)
        return [x["type"] for x in stages]

    assert "filters.outlier" in kinds(pipelines.CleanSettings())
    off = kinds(pipelines.CleanSettings(scan_outliers=False))
    assert "filters.outlier" not in off and "filters.elm" in off and "filters.smrf" in off


def test_the_project_folder_and_code_name_everything():
    # Fen 2026-12-12: one project folder; the system makes "Lidar Scan_<code>" and "Lidar_<code>" in it
    from points_core import panel as P

    f = P.project_folders("/Sites/Newbuild site", "Newbuild")
    assert f == {
        "ground": "/Sites/Newbuild site/Lidar Ground Scan_Newbuild",
        "airborne": "/Sites/Newbuild site/Lidar Air Scan_Newbuild",
        "downloads": "/Sites/Newbuild site/Lidar Airborne_Newbuild",
        "name": "Newbuild",
    }
    win = P.project_folders("C:\\Sites\\Woodland\\", "StMi")["ground"]
    assert win == "C:\\Sites\\Woodland\\Lidar Ground Scan_StMi"
    assert P.project_folders("", "Newbuild")["ground"] == ""  # no folder chosen: nothing is made up
    assert P.project_folders("/Sites/X", "")["name"] == "Site"
    keys = [s.key for s in P.SECTIONS]
    inside = {s.key: s.parent for s in P.SECTIONS}
    title = {s.key: s.title for s in P.SECTIONS}
    # Fen 261219: seven steps in the order they are done, one open at a time
    assert [title[k] for k in P.TOPS] == [
        "Step 1: Inputs",
        "Step 2: Optional Processes",
        "Step 3: Assess Inputs",
        "Step 4: Run",
        "Step 5: Results",
        "Step 6: Post Processing",
        "Advanced",
    ]
    assert inside["scans"] == inside["site"] == inside["settings"] == "inputs"
    assert [title[k] for k in keys if inside[k] == "optional"] == [
        "Categorize Elements (Experimental)",
        "Ground Photo",
        "Mesh (Experimental)",
        "Gaussian Splat (Experimental)",
    ]
    assert [f.key for f in P.FIELDS["buildings"]] == ["walls", "roofer_status", "install_roofer"]
    assert [len(P.FIELDS[k]) for k in ("buildings_adv", "trees_adv")] == [4, 5]
    assert [k for k in keys if inside[k] == "elements"] == ["buildings", "trees", "elements_adv"]
    assert inside["report"] == inside["needs"] == "advanced"
    assert len([k for k in P.TOPS if k in P.OPEN]) == 1
    assert inside["inputs_adv"] == "settings" and title["inputs_adv"] == "Advanced"
    assert not any(f.group for fs in (P.FIELDS["inputs_adv"], P.FIELDS["run"]) for f in fs)  # no carets inside
    assert "scans_cleaned" not in P.DEFAULTS  # decided per scan now
    assert P.MESH_NOTE.startswith("Experimental") and P.SPLAT_NOTE.startswith("Experimental")
    band = next(f for f in P.FIELDS["inputs_adv"] if f.key == "blend_band")
    assert "airborne scan's ground" in band.note
    assert {s.key for s in P.SECTIONS if s.check} == {
        "elements",
        "buildings",
        "trees",
        "run_photo",
        "mesh",
        "splat",
    }
    assert all(s.built for s in P.SECTIONS)
    assert not any(f.key in ("buildings", "trees") for fs in P.FIELDS.values() for f in fs)  # the carets' boxes


def test_several_airborne_tiles_become_one(tmp_path):
    # Fen 2026-12-12: "sometimes there are tiles that need to be merged"
    import pytest
    from fakepdal import FakeRunner
    from sites import state_scan, wkt_6590

    from points_core.report import Report, Stop
    from points_core.site import airborne_as_one

    a, b = tmp_path / "tile_a.laz", tmp_path / "tile_b.laz"
    state_scan(a, size=60.0, seed=1)
    state_scan(b, size=60.0, seed=2)
    runner, rep = FakeRunner(), Report()
    assert airborne_as_one([str(a)], tmp_path, "site", runner, rep) == str(a)  # one tile: used as it is
    one = airborne_as_one([str(a), str(b)], tmp_path / "out", "site", runner, rep)
    assert one.endswith("site_airborne_merged.laz") and "2 airborne tiles" in rep.text()
    calls = len(runner.calls)
    airborne_as_one([str(a), str(b)], tmp_path / "out", "site", runner, Report())
    assert len(runner.calls) == calls  # nothing changed: not merged again
    other = tmp_path / "metres.laz"
    state_scan(other, size=60.0, wkt=wkt_6590().replace("6590", "32618"), seed=3)
    if "32618" in wkt_6590().replace("6590", "32618"):
        with pytest.raises(Stop):
            airborne_as_one([str(a), str(other)], tmp_path / "out2", "site", runner, Report())


def test_pause_is_asked_for_through_a_file_and_ends_when_started_again(tmp_path):
    assert engine.pause_site(tmp_path) and (tmp_path / "PAUSE").exists()
    (tmp_path / "site.json").write_text(json.dumps({"state": "paused", "scans": {}, "steps": [], "outputs": {}}))
    p = engine.site_progress(tmp_path)
    assert p["state"] == "paused" and "Resume" in p["text"]


def test_assess_says_what_each_scan_has_and_what_is_needed(tmp_path):
    # Fen 2026-12-12: assess first, and ask for transform points up front when they will be needed
    from points_core import assess

    def rec(name, gga=None):
        d = tmp_path / name
        (d / "calibration").mkdir(parents=True)
        (d / "calibration" / "calib.json").write_text("{}")
        (d / f"LIDAR_{name}.bag").write_bytes(b"0" * 1000)
        if gga:
            (d / "gga.txt").write_text(gga)
        return str(d)

    def gga(quality, n=60):
        return "".join(
            f"$GNGGA,1512{i:02d}.00,4347.9,N,07011.0,W,{quality},18,0.9,25.4,M,-27.1,M,,*7D\n" for i in range(n)
        )

    plain, fixed, none = rec("Plain", gga("1")), rec("Fixed", gga("4")), rec("NoGps")
    assert assess.recording(plain)["gps"] == "plain" and assess.recording(fixed)["gps"] == "fixed"
    r = assess.recording(none)
    assert r["gps"] == "none" and r["needs_points"]
    assert not assess.recording(tmp_path)["ok"]  # not a recording: said, not guessed
    # Fen 261212: "If one of the clouds has GPS points, I would assume we can match and not ask for
    # transform points yet, or note that they may be needed." Needed before running only when no
    # scan has GPS; otherwise a note, and one plain line that says which.
    s = assess.summary([plain, none], [], [])
    assert not s["ask"] and any("NoGps has no GPS" in n and "matched to" in n for n in s["notes"])
    assert s["headline"].startswith("Nothing else is needed to run. May be needed afterwards")
    s = assess.summary([none], [], [])
    # Fen 261220: they can't be picked before the scan is built, so nothing is asked for before running
    assert not s["ask"] and s["headline"] == assess.NO_PLACE == s["notes"][0]
    assert "Run builds the scans first; give them afterwards in Step 6 › A" in s["headline"]
    s = assess.summary([fixed], [], [])
    assert not s["ask"] and not s["notes"] and s["headline"] == "Nothing else is needed: ready to run."
    assert assess.summary([], [], [])["headline"].startswith("Nothing to assess yet")
    s = assess.summary([none], [], [], ties={none: "points.shp"})
    assert not s["ask"]
    cmd = engine.site_command(tmp_path, [none], 6590, ties={assess.scan_name(none): "points.shp"}, s_frame="local")
    assert cmd[cmd.index("--ties") + 1] == "NoGps=points.shp" and cmd[-1] == "local"


def test_a_cloud_in_another_system_is_converted_once_heights_too(tmp_path):
    # Fen 2026-12-10: airborne scans "sometimes need reprojecting and then vertically scaling"
    from sites import state_scan, wkt_6590

    from points_core import convert
    from points_core.report import Report

    assert convert.target_srs(6590) == ("EPSG:6590+6360", "US survey foot")  # NAVD88 in US survey feet
    assert convert.target_srs(32618)[0] == "EPSG:32618+5703"
    here = tmp_path / "in_feet.laz"
    state_scan(here, size=40.0, wkt=wkt_6590())
    assert convert.needs_converting(here, 6590)[0] is False
    need, why, in_srs = convert.needs_converting(here, 6589)  # the same place, in metres
    assert need and "not the project's" in why and in_srs == "EPSG:6590+6360"
    stages = convert.pipeline("a.copc.laz", "b.copc.laz", "EPSG:6590+6360", "EPSG:6589+5703")
    assert [x["type"] for x in stages] == ["readers.copc", "filters.reprojection", "writers.copc"]
    assert stages[0]["override_srs"] == "EPSG:6589+5703" and stages[1]["out_srs"] == "EPSG:6590+6360"

    class Runner:
        calls = []

        def reproject(self, src, dst, out_srs, in_srs=None):
            import laspy
            import numpy as np

            self.calls.append((src, out_srs))
            las = laspy.read(src)  # (feet into metres, done right)
            las.header.offsets = [las.header.offsets[0], las.header.offsets[1], 0.0]
            las.z = np.asarray(las.z) * (1200 / 3937)
            las.write(dst)

    r, rep = Runner(), Report()
    assert convert.to_project(here, 6590, tmp_path / "c", r, rep) == str(here) and not r.calls
    out = convert.to_project(here, 6589, tmp_path / "c", r, rep)
    assert out.endswith("in_feet_epsg6589.copc.laz") and "original is unchanged" in rep.text()
    convert.to_project(here, 6589, tmp_path / "c", r, Report())
    assert len(r.calls) == 1  # not converted twice


def test_heights_left_in_metres_by_the_conversion_are_scaled_and_said(tmp_path):
    """Fen's Mac, 261216: the airborne scan was converted into EPSG:26863 (US survey feet, declared), but its heights
    stayed in metres (PROJ there moved the positions only), so the labelled airborne scan sat 60 ft low."""
    import laspy
    import numpy as np
    from osgeo import osr
    from sites import state_scan, wkt_6590

    from points_core import convert
    from points_core.report import Report

    srs = osr.SpatialReference()
    srs.ImportFromEPSG(6589)
    v = osr.SpatialReference()
    v.ImportFromEPSG(5703)
    m = osr.SpatialReference()
    m.SetCompoundCS("Vermont (m) + NAVD88 (m)", srs, v)
    here = tmp_path / "in_metres.laz"
    state_scan(here, size=40.0, wkt=m.ExportToWkt())
    src_z = np.asarray(laspy.read(here).z)

    class MacRunner:
        """Reprojects positions (and declares feet), but leaves the heights as they were."""

        def reproject(self, src, dst, out_srs, in_srs=None):
            las = laspy.read(src)
            out = laspy.LasData(las.header)
            out.points = las.points.copy()
            out.header.add_crs(__import__("pyproj").CRS.from_wkt(wkt_6590(6360)))
            out.write(dst)

        def scale_heights(self, src, dst, factor, srs):
            las = laspy.read(src)
            las.header.offsets = [las.header.offsets[0], las.header.offsets[1], 0.0]
            las.z = np.asarray(las.z) * factor
            las.write(dst)

    rep = Report()
    out = convert.to_project(here, 6590, tmp_path / "c", MacRunner(), rep)
    z = np.asarray(laspy.read(out).z)
    assert np.allclose(z, src_z / 0.3048006, atol=0.01)  # metres -> US survey feet
    assert any("heights were scaled" in w for w in rep.warnings)


def test_survey_points_tight_shear_and_add_ons_reach_the_engine(tmp_path):
    more = {"survey_points": ["pts.shp"], "tight_shear": True, "products": ["mesh"], "brush": "", "cut_doubled": True}
    cmd = engine.site_command(tmp_path, ["/scans/A"], 3586, more=more)
    assert cmd[cmd.index("--survey-points") + 1] == "pts.shp" and "--tight-shear" in cmd
    assert cmd[cmd.index("--products") + 1] == "mesh" and "--brush" not in cmd
    assert "--cut-doubled" in cmd
    plain = engine.site_command(tmp_path, ["/scans/A"], 3586)
    assert "--survey-points" not in plain and "--tight-shear" not in plain and "--products" not in plain


def test_airborne_lidar_found_for_an_area_is_grouped_by_collection_newest_first(tmp_path):
    from points_core import airborne

    staged = "https://rockyweb.usgs.gov/vdelivery/Datasets/Staged/Elevation/LPC/Projects/"
    items = [
        {
            "title": "USGS Lidar Point Cloud VT_Old_2014 A1",
            "downloadURL": staged + "old/a1.laz",
            "sizeInBytes": 10,
            "publicationDate": "2015-03-01",
        },
        {
            "title": "USGS Lidar Point Cloud VT_Statewide_A23 N1",
            "downloadURL": staged + "new/n1.laz",
            "sizeInBytes": 150_000_000,
            "publicationDate": "2024-06-02",
        },
        {
            "title": "USGS Lidar Point Cloud VT_Statewide_A23 N2",
            "downloadURL": staged + "new/n2.laz",
            "sizeInBytes": 160_000_000,
            "publicationDate": "2024-06-01",
        },
        {"title": "USGS Lidar Point Cloud Nothing X"},  # no address: left out, not guessed
    ]
    found = airborne.group(items)
    assert [c.name for c in found] == ["VT_Statewide_A23", "VT_Old_2014"]
    new = found[0]
    assert new.date == "2024-06-02" and len(new.tiles) == 2 and "310 MB" in new.describe()
    assert new.tiles[0].urls[0].startswith(airborne.MIRROR) and new.tiles[0].name == "n1.laz"
    with pytest.raises(airborne.DownloadFailed):
        airborne.search(10, 5, 9, 6)  # not a box: said, and nothing is sent
    # a tile already there at its full size is not fetched again (no network is touched)
    (tmp_path / "a1.laz").write_bytes(b"0123456789")
    assert airborne.download(found[1], tmp_path) == [str(tmp_path / "a1.laz")]


def test_what_is_installed_goes_in_a_visible_folder_the_person_can_choose(tmp_path, monkeypatch):
    # Fen 261212: "it should allow the user to pick the location and probably shouldn't have the period"
    from points_core import home, roofer

    monkeypatch.delenv("RIDGEPOINTS_HOME", raising=False)
    monkeypatch.setattr(home.Path, "home", classmethod(lambda cls: tmp_path))
    home.choose(None)
    try:
        assert engine.home() == tmp_path / "ridge-points" / "engine"  # no leading period
        assert roofer.home() == tmp_path / "ridge-points" / "roofer"
        (tmp_path / ".ridgepoints" / "roofer").mkdir(parents=True)  # installed by 0.8.0: still found
        assert roofer.home() == tmp_path / ".ridgepoints" / "roofer"
        assert engine.home() == tmp_path / "ridge-points" / "engine"
        home.choose(tmp_path / "Apps" / "ridge-points")
        assert engine.home() == tmp_path / "Apps" / "ridge-points" / "engine"
        (tmp_path / "Apps" / "ridge-points" / "roofer").mkdir(parents=True)
        assert roofer.home() == tmp_path / "Apps" / "ridge-points" / "roofer"  # the chosen folder wins once it has it
    finally:
        home.choose(None)


def test_working_files_sit_apart_and_can_be_cleared(tmp_path):
    # Fen 261212: "It's really unclear when a human browses into there what we should actually be
    # using". The engine's working files go in <folder>/working, the finished files beside it.
    from points_core import tidy

    root = tmp_path / "Lidar Ground Scan_Newbuild"
    assert engine.work_folder(root) == root / "backend" / "working"  # (0.8.8: Fen 261220)
    mid = tmp_path / "Lidar Scan_Mid"  # (0.8.1 to 0.8.7, not moved yet: carries on in working/)
    (mid / "working").mkdir(parents=True)
    (mid / "working" / "site.json").write_text("{}")
    assert engine.work_folder(mid) == mid / "working"
    cmd = engine.site_command(
        engine.work_folder(root), ["/r/A"], 6590, more={"deliver": str(root), "name": "Newbuild"}
    )
    assert cmd[cmd.index("--out") + 1] == str(root / "backend" / "working")
    assert cmd[cmd.index("--deliver") + 1] == str(root) and cmd[cmd.index("--name") + 1] == "Newbuild"
    # a site built by 0.8.0 has its records in the folder itself, and carries on there
    old = tmp_path / "Lidar Scan_Old"
    old.mkdir()
    (old / "site.json").write_text("{}")
    assert engine.work_folder(old) == old
    # clearing: everything but the small records goes; a finished file linked from it stays whole
    work = root / "backend" / "working"
    (work / "A" / "cloud").mkdir(parents=True)
    (work / "A" / "cloud" / "big.bin").write_bytes(b"x" * 5000)
    (work / "site.json").write_text("{}")
    (work / "final.laz").write_bytes(b"y" * 3000)
    os.link(work / "final.laz", root / "Newbuild_scan_unclassified.laz")
    assert tidy.size(work) == 5002  # the linked file frees nothing, so it is not counted
    assert tidy.words(5002) == "5.0 KB" and tidy.words(0) == "nothing"
    freed, failed = tidy.clear(work, keep=("site.json",))
    assert freed == 5000 and not failed
    assert sorted(x.name for x in work.iterdir()) == ["site.json"]
    assert (root / "Newbuild_scan_unclassified.laz").read_bytes() == b"y" * 3000
    with pytest.raises(ValueError):  # only ever a folder named working
        tidy.clear(root)


def test_scans_the_engine_built_are_not_filtered_for_strays_twice(tmp_path):
    """Fen 261213: "Ground-based scans are already cleaned" should be off by default (most come raw); can the
    system tell? It can: a scan the engine built has had its strays taken out, any other file hasn't. Decided
    per scan, so a built scan and a RayStudio export can be used together."""
    from fakepdal import FakeRunner
    from sites import ground_scan, state_scan

    from points_core.site import SiteJob

    state = state_scan(tmp_path / "state.laz")
    built, other = ground_scan(tmp_path / "Farmhouse_scans.laz"), ground_scan(tmp_path / "export.laz", seed=3)
    runner = FakeRunner()
    seen = {}
    real = runner.prepare
    runner.prepare = lambda src, dst, units, smrf, clean, *a, **k: (
        seen.__setitem__(os.path.basename(src), clean.scan_outliers) or real(src, dst, units, smrf, clean, *a, **k)
    )
    job = SiteJob(state, [built, other], runner=runner, clouds=False, buildings=False, trees=False, cleaned=[built])
    job.run()
    assert seen["Farmhouse_scans.laz"] is False and seen["export.laz"] is True
    assert "built by the scan engine" in job.report.text()


def test_the_status_says_the_next_step():
    """Fen 261213: one status at the top of General, "very easy to follow for a new user ... if Inputs haven't
    been entered yet, can it instruct to enter inputs (step by step instructions, for the next step)"; anything
    critical in red with a caution sign."""
    from points_core import panel as P

    st = {}
    text, warn = P.next_step(st)
    assert text.startswith("Step 1:") and "project folder" in text and not warn
    st["project"] = "/Sites/Farmhouse"
    assert P.next_step(st)[0].startswith("Step 1:") and "Add…" in P.next_step(st)[0]
    st["scans"] = 5
    text, warn = P.next_step(st)  # (it can go on without one, Fen 261219)
    assert "Download from USGS" in text and "ground scans alone" in text and not warn
    assert P.next_step({**st, "assessed": True}) == ("Ready: press Run.", False)
    assert P.complete({"project": "p", "scans": 1}) == ["inputs", "optional"]
    st["airborne"] = 1
    assert P.next_step(st)[0].startswith("Step 3:") and "Assess" in P.next_step(st)[0]
    st["assessed"] = True
    assert P.next_step(st) == ("Ready: press Run.", False)
    st["partial"] = True
    assert "Resume" in P.next_step(st)[0]
    assert P.next_step({**st, "missing": ["PDAL"]}) == (
        "PDAL is missing: install it under Advanced › Dependencies (opened below).",
        True,
    )
    text, warn = P.next_step({**st, "ask": ["transform points for FarmhouseSec"]})
    assert warn and "transform points for FarmhouseSec" in text
    assert P.next_step({**st, "gone": ["Farmhouse_scans.laz"]})[1] is True
    assert P.next_step({**st, "busy": True})[0].startswith("Running")
    assert "press Run" in P.next_step({**st, "rerun": True})[0]


def test_a_walk_that_doubles_itself_is_a_red_warning_naming_the_fix():
    """Farmhouse, 261215: two grounds 2 ft apart in a section, both from the main scan; the engine had said "4 of 4
    places the walk returns to are doubled ... up to 2.3 ft" in one line, and nothing more."""
    from points_core import engine
    from points_core import panel as P

    rec = {
        "scans": {
            "Farmhouse20261208230831": {
                "doubled_areas": {"flagged_over_10cm": 4, "measurable": 4, "offset_m_max": 0.70}
            },
            "FarmhousePorch": {"doubled_areas": {"flagged_over_10cm": 1, "measurable": 3, "offset_m_max": 0.12}},
            "Cut": {"doubled_areas": {"flagged_over_10cm": 2, "offset_m_max": 0.9}, "cut": {"used": True}},
        }
    }
    assert engine.doubled(rec) == [("Farmhouse20261208230831", 2.3)]  # small ones and cut ones aren't
    st = {"project": "p", "scans": 5, "airborne": 1, "done": True, "doubled": engine.doubled(rec)}
    text, warn = P.next_step(st)
    assert warn and "doubles itself by up to 2.3 ft" in text and "Leave out doubled passes" in text


def test_leave_out_doubled_passes_is_on_by_default():
    """Fen 261216: "make leave out double passes the default setting"."""
    from points_core import panel as P

    assert P.DEFAULTS["cut_doubled"] is True


def test_diagnostics_paths_are_safe_to_paste():
    """Fen 261216: diagnostics pasted into a GitHub issue showed the home folder and the cloud drive's account."""
    from points_core import panel as P

    text = (
        "Output: /Users/someone/Library/CloudStorage/GoogleDrive-a.person@example.org/Shared drives/Team/Site/out\n"
        "PDAL: /opt/local/bin/pdal; roofer: /home/someone/.ridgepoints/roofer/bin/roofer; C:\\Users\\someone\\x"
    )
    out = P.shorten_paths(text, home="/Users/someone")
    assert "someone" not in out and "a.person" not in out and "@" not in out
    assert "<cloud drive>/Shared drives/Team/Site/out" in out and "/opt/local/bin/pdal" in out


def test_path_correction_is_a_choice_that_reaches_the_engine(tmp_path):
    """Farmhouse, 261216: a choice that reaches the engine; on by default (Fen: "run the correct walk path if there
    are any doubles automatically"; it acts only where the walk check finds one over 1 ft)."""
    from points_core import engine
    from points_core import panel as P

    assert P.DEFAULTS["path_correct"] is True
    cmd = engine.site_command(tmp_path, ["/r/A"], 6590, more={"path_correct": True})
    assert "--path-correct" in cmd
    assert "--path-correct" not in engine.site_command(tmp_path, ["/r/A"], 6590, more={})


def test_a_cloud_with_no_crs_in_its_file_uses_the_one_set_on_its_qgis_layer(tmp_path):
    """Fen's Mac, 261218: "Lidar Scan Home Raw_261005.las doesn't say which coordinate system it is in", though its
    CRS was set on the layer in QGIS. QGIS keeps that in the project, not in the file, and the run read only the
    file. Now the layer's CRS is used for a file that has none (a copy is written with it), and said."""
    import laspy
    from sites import state_scan

    from points_core import assess, convert
    from points_core.report import Report
    from points_core.units import NoCrs

    here = tmp_path / "Home Raw.las"
    state_scan(here, size=40.0, wkt=False)  # no coordinate system in the file
    with pytest.raises(NoCrs) as e:
        convert.needs_converting(here, 6590)
    assert "on its layer in QGIS" in str(e.value)  # says how, in the words of where Fen looked

    need, why, in_srs = convert.needs_converting(here, 6590, assigned="EPSG:6590")
    assert need and "no coordinate system in the file" in why and in_srs == "EPSG:6590+6360"  # heights: its unit

    class Runner:
        calls = []

        def reproject(self, src, dst, out_srs, in_srs=None):
            self.calls.append((src, out_srs, in_srs))
            las = laspy.read(src)
            las.header.add_crs(__import__("pyproj").CRS.from_user_input("EPSG:6590"))
            las.write(dst)

    r, rep = Runner(), Report()
    out = convert.to_project(here, 6590, tmp_path / "c", r, rep, assigned="EPSG:6590")
    assert out.endswith("Home Raw_epsg6590.copc.laz") and r.calls[0][2] == "EPSG:6590+6360"
    assert "set on its layer in QGIS" in rep.text() and "original is unchanged" in rep.text()
    assert convert.to_project(here, 6590, tmp_path / "c", r, Report(), assigned="EPSG:6590") == out
    assert len(r.calls) == 1  # not made twice

    # the inputs check says so before the run, or asks for it when there is none
    said = assess.summary([], [], [str(here)], 6590, assigned={str(here): "EPSG:6590"})
    assert not said["ask"] and any("set on its layer in QGIS" in x for x in said["lines"])
    asked = assess.summary([], [], [str(here)], 6590)
    assert asked["ask"] and "on its layer in QGIS" in asked["ask"][0]
    tile = assess.airborne(here, 6590, assigned="EPSG:6590")
    assert tile["ok"] and tile["epsg"] == 6590


def test_points_given_to_a_recording_count_however_its_folder_is_written(tmp_path):
    """Fen's Mac, 261219 (Woodland): transform points shown beside two recordings, yet Assess said every one still
    needed them. Their folders' paths were compared in two forms (one with a slash at its end). And a scan without
    GPS can be matched to one placed by transform points, so points for it may be needed, not must be."""
    from points_core import assess

    recs = []
    for name in ("House", "Fields"):
        d = tmp_path / name
        (d / "calibration").mkdir(parents=True)
        (d / "calibration" / "calib.json").write_text("{}")
        (d / "LIDAR_x.bag").write_bytes(b"x")
        recs.append(str(d) + "/")
    s = assess.summary(recs, [], ties={recs[0]: "/p/Points Home.gpkg"})
    assert not s["ask"], s["ask"]
    assert any("placed by its transform points (Points Home.gpkg)" in ln for ln in s["lines"])
    assert any("Fields has no GPS" in n and "matched to House" in n for n in s["notes"])
    none = assess.summary(recs, [])  # none given: said once, with where to give them afterwards
    assert not none["ask"] and none["notes"].count(assess.NO_PLACE) == 1


def test_several_things_needed_are_one_short_status_line():
    from points_core import panel as P

    st = {"project": "p", "scans": 3, "airborne": 1, "ask": ["House needs points.", "Barn needs points.", "c."]}
    assert P.next_step(st) == (
        "Needed before running: House needs points. (and 2 more: see Step 3: Assess Inputs)",
        True,
    )


def test_the_signs_after_the_steps_titles():
    """Fen 261219: "a graphical green check box for when each item is complete and ready to move to the rest"; and the
    caution sign where the status line's warning is."""
    from points_core import panel as P

    st = {"project": "p"}
    assert P.complete(st) == []  # nothing is checked before the inputs are in
    st["airborne"] = 1
    assert P.complete(st) == ["inputs", "optional"]
    assert P.complete({**st, "optional_needs": ["roofer"]}) == ["inputs"]
    assert P.complete({**st, "gone": ["a.laz"]}) == []
    st["assessed"] = True
    assert P.complete({**st, "ask": ["points"]}) == ["inputs", "optional"]
    assert P.complete(st)[-1] == "assess"
    st["done"] = True
    assert P.complete(st)[-1] == "run" and P.complete({**st, "partial": True})[-1] == "assess"
    st["loaded"] = True
    assert P.complete(st) == ["inputs", "optional", "assess", "run", "results", "post"]
    assert P.complete({**st, "heights": "-0.8 ft"})[-1] == "results"
    base = {"project": "p", "scans": 1, "airborne": 1}
    assert P.attention({**base, "missing": ["PDAL"]}) == ["needs", "advanced"]
    assert P.attention({**base, "gone": ["a.laz"], "gone_where": "site"}) == ["site", "inputs"]
    assert P.attention({**base, "ask": ["points"]}) == ["assess"]
    assert P.attention({**base, "done": True, "doubled": [("Farmhouse", 2.3)]}) == [
        "inputs_adv",
        "settings",
        "inputs",
    ]
    assert P.attention({**base, "done": True, "heights": "-0.8 ft"}) == ["post"]
    assert P.attention({**base, "done": True}) == [] and P.attention({"busy": True, "missing": ["x"]}) == []


def test_what_a_ticked_process_still_lacks_is_said():
    from points_core import panel as P

    assert P.optional_needs({}, 1, True, False) == []
    assert "Install roofer" in P.optional_needs({}, 1, False, False)[0]
    assert P.optional_needs({"elements": False}, 1, False, False) == []
    assert len(P.optional_needs({"mesh": True, "splat": True}, 0, True, False)) == 3
    assert P.optional_needs({"mesh": True, "splat": True}, 1, True, True) == []


def test_each_scan_has_its_own_part_in_assess(tmp_path):
    """Fen 261219: a section for ground scans and one for airborne, each scan in bold with its information below."""
    from sites import state_scan

    from points_core import assess

    rec = tmp_path / "Barn"
    (rec / "calibration").mkdir(parents=True)
    (rec / "calibration" / "calib.json").write_text("{}")
    (rec / "LIDAR_x.bag").write_bytes(b"x")
    air = state_scan(tmp_path / "tile <1>.laz", size=30)
    walked = {
        str(rec): {
            "path_from": "RayStudio",
            "checks": [
                {
                    "key": "length",
                    "verdict": "differs",
                    "text": "A long walk: 20 minutes.",
                    "advice": "Keep it short.",
                },
                {"key": "end", "verdict": "good", "text": "Came back.", "advice": ""},
                {"key": "pace", "verdict": "can't tell", "text": "no path", "advice": ""},
            ],
        }
    }
    res = assess.summary([str(rec)], [air], project_epsg=6590, walked=walked)
    (ground, g), (airborne, a) = res["sections"]
    assert (ground, airborne) == ("Ground scans", "Airborne scans")
    assert g[0][0] == "Barn" and a[0][0] == "tile <1>.laz"
    kinds = [k for k, _t in g[0][1]]
    assert "need" not in kinds and kinds.count("advice") == 2  # (no GPS is not asked for before running: 261220)
    said = " ".join(t for _k, t in g[0][1])
    assert (
        "1 of 3 as it asks; 1 can't be told, the path from RayStudio" in said and "Next time: Keep it short." in said
    )
    html = assess.as_html(res)
    assert "Barn: a Raven" not in html and "A Raven recording" in html  # its name once, as the heading
    assert "<b>Barn</b>" in html and "tile &lt;1&gt;.laz" in html
    assert "\u26a0" in assess.as_html(assess.summary([str(tmp_path / "gone")], [air]))  # (what is needed is marked)
    res = assess.summary([str(rec)], [air], ties={str(rec): "/p/t.shp"})
    assert not res["ask"] and "isn't installed" in assess.as_html(res)
    assert "None added." in assess.as_html(assess.summary([], [air]))


def test_brush_is_installed_only_when_its_fingerprint_is_the_published_one(tmp_path, monkeypatch):
    import hashlib
    import io
    import tarfile
    import urllib.request

    from points_core import brush, needs

    monkeypatch.setenv("RIDGEPOINTS_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("BRUSH", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(brush.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(brush.platform, "machine", lambda: "arm64")
    assert brush.release()[0] == "brush-app-aarch64-apple-darwin.tar.xz" and brush.find() is None
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:xz") as t:
        info = tarfile.TarInfo("brush-app-aarch64-apple-darwin/brush_app")
        info.size = 4
        t.addfile(info, io.BytesIO(b"prog"))
    data = buf.getvalue()

    class Answer(io.BytesIO):
        headers = {"Content-Length": str(len(data))}

    monkeypatch.setattr(urllib.request, "urlopen", lambda *_a, **_k: Answer(data))
    with pytest.raises(RuntimeError, match="fingerprint differs"):
        brush.install()
    assert brush.find() is None
    mine = (brush.RELEASES[("Darwin", "arm64")][0], hashlib.sha256(data).hexdigest())
    monkeypatch.setitem(brush.RELEASES, ("Darwin", "arm64"), mine)
    exe = brush.install()
    assert exe.endswith("brush_app") and brush.find() == exe and brush.status()[0]
    chosen = tmp_path / "other"
    chosen.write_text("x")
    assert brush.find(str(chosen)) == str(chosen)  # the one a person picked wins
    n = next(n for n in needs.all_needs() if n.key == "brush")
    assert n.ok and n.extra and not next(n for n in needs.all_needs(splat=True) if n.key == "brush").extra


def test_brush_missing_is_not_a_warning_until_a_splat_is_asked_for():
    from points_core.needs import Need, headline

    def one(extra):
        return [Need("brush", "Brush", False, "", False, extra=extra)]

    assert "is installed" in headline(one(True)) and "Not installed yet: Brush" in headline(one(False))


def test_mesh_and_splat_settings_reach_the_engine(tmp_path):
    import json

    from points_core import panel as P

    assert P.product_settings({}) == {}
    got = P.product_settings({"mesh": True, "mesh_detail": "12", "mesh_floaters": False})
    assert got == {"mesh": {"depth": 12, "float_above": 0}}
    got = P.product_settings({"mesh": True, "mesh_texture": True, "splat": True, "splat_quality": "full"})
    assert got["textured"] and got["splats"]["steps"] == 30000 and got["splat_dataset"]["views"] == "center,down"
    cmd = engine.site_command(tmp_path, ["/a"], 6590, more={"products": ["splat"], "product_settings": got})
    assert json.loads(cmd[cmd.index("--product-settings") + 1]) == got
    assert {q for q, _t in P.SPLAT_CHOICES} == set(P.SPLAT_SETTINGS)


def test_an_addon_ticked_after_the_scans_were_built_is_still_made(tmp_path):
    import json

    assert not engine.products_to_make(tmp_path, ["mesh"], {})  # nothing built yet: the build makes it
    rec = {"state": "done", "scans": {"A": {"state": "built"}, "B": {"state": "failed"}}}
    (tmp_path / "site.json").write_text(json.dumps(rec))
    assert engine.products_to_make(tmp_path, ["mesh"], {"mesh": {"depth": 11}})
    assert not engine.products_to_make(tmp_path, [], {})
    rec["scans"]["A"]["products"], rec["product_settings"] = {"mesh": "/w/feet"}, {"mesh": {"depth": 11}}
    (tmp_path / "site.json").write_text(json.dumps(rec))
    assert not engine.products_to_make(tmp_path, ["mesh"], {"mesh": {"depth": 11}})
    assert engine.products_to_make(tmp_path, ["mesh"], {"mesh": {"depth": 12}})  # other settings
    assert engine.products_to_make(tmp_path, ["mesh", "splat"], {"mesh": {"depth": 11}})
    rec["scans"]["A"]["products"]["splat"] = "failed"  # (Brush wasn't there yet): tried again
    (tmp_path / "site.json").write_text(json.dumps(rec))
    assert engine.products_to_make(tmp_path, ["splat"], {"mesh": {"depth": 11}})


def test_tree_detail_in_the_panel_gives_more_trees():
    """Fen, 261219: "Re too many trees, I was actually thinking too few." Higher detail: more trees."""
    import numpy as np
    from sites import wkt_6590

    from points_core import panel as P
    from points_core.grids import Grid, GridSpec
    from points_core.trees import segment
    from points_core.units import crs_units

    assert P.site_settings({}).trees.split == 1.0 and P.site_settings({"tree_detail": 2.0}).trees.split == 0.5
    y, x = np.mgrid[0:120, 0:120].astype(float)
    # one broad 60 ft crown with two high points 16 ft apart
    top = np.maximum(60 - 0.04 * np.hypot(x - 52, y - 60) ** 2, 59 - 0.04 * np.hypot(x - 68, y - 60) ** 2)
    chm = Grid(GridSpec(0.0, 0.0, 1.0, 120, 120, wkt_6590()), np.where(top > 8, top, np.nan))
    units = crs_units(chm.spec.wkt)
    count = [segment(chm, units, P.site_settings({"tree_detail": k}).trees)[1] for k in (0.5, 1.0)]
    assert count == [1, 2]


WOODLAND = {
    "state": "done",
    "scans": {
        **{n: {"state": "built"} for n in ("House20261004", "Fields20261004", "HouseOldSecond20261206")},
        "Barn": {"state": "failed", "why": "its recording has no lidar"},
    },
    "merge": {"placed": ["House20261004"], "not_placed": ["Fields20261004", "HouseOldSecond20261206"]},
}


def test_recordings_the_merge_left_out_are_said_everywhere(tmp_path):
    """Fen's Woodland, 261219: "I basically only returned the one home scan, no indoors, but didnt report that
    anywhere": every step had its green check and the status line said Done."""
    import json

    from points_core import engine
    from points_core import panel as P

    (tmp_path / "site.json").write_text(json.dumps(WOODLAND))
    left = engine.site_progress(tmp_path)["left_out"]
    assert [n for n, _w in left] == ["Barn", "Fields20261004", "HouseOldSecond20261206"]
    assert left[0][1] == "its recording has no lidar" and "couldn't be matched" in left[1][1]
    assert engine.left_out({**WOODLAND, "state": "running"}) == []  # not known until it has finished
    st = {"project": "p", "scans": 4, "recordings": 4, "airborne": 1, "done": True, "loaded": True, "left_out": left}
    text, warn = P.next_step(st)
    assert warn and "3 of your 4 recordings are NOT in the results" in text and "transform points" in text
    assert {"scans", "inputs", "results"} <= set(P.attention(st)) and "post" not in P.complete(st)
    assert P.next_step({**st, "left_out": []})[1] is False
    assert P.key_of("/a/House Old Second 20261206") == P.key_of("HouseOldSecond20261206")


def test_a_corrected_scan_the_merge_left_out_keeps_its_recordings_name():
    """Fen's Woodland rebuilt, 261220: the merge names a corrected scan by its folder (..._path, ..._cut), so the
    results, which go by the recording's name, would have dropped the very warning 0.8.7.6 added."""
    from points_core import engine

    scans = {n: {"state": "built"} for n in ("House", "Fields", "Fields_2", "Second")}
    left = ["Fields_path", "Fields_2_level", "Second"]
    rec = {"state": "done", "scans": scans, "merge": {"not_placed": left, "why": {"Fields_path": "walls"}}}
    out = engine.left_out(rec)
    assert [n for n, _w in out] == ["Fields", "Fields_2", "Second"] and out[0][1] == "walls"


def test_the_same_transform_points_written_again_read_the_same(tmp_path):
    from points_core import engine

    def write(name, x):
        (tmp_path / name).write_text(f"Type,X,Y\nS1,{x},2\n")
        return engine.points_key(str(tmp_path / name))

    assert write("a.csv", 1) == write("b.csv", 1) != write("c.csv", 5)
    assert engine.points_key("") == "" == engine.points_key(str(tmp_path / "none.csv"))
