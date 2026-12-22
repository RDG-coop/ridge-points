"""The whole ground step on made-up files, with the PDAL stand-in."""

import json

import numpy as np
import pytest
from fakepdal import FakeRunner
from sites import X0, Y0, ground_scan, state_scan, terrain, wkt_6590

from points_core import pipelines
from points_core.grids import Grid
from points_core.ground import GroundJob, GroundSettings, site_name
from points_core.report import Stop
from points_core.units import crs_units


@pytest.fixture
def site(tmp_path):
    return {
        "state": state_scan(tmp_path / "state_copc.laz", outliers=20),
        "scan": ground_scan(tmp_path / "scan.laz", z_offset=0.2, outliers=30),
        "dir": tmp_path,
    }


def test_two_scans_give_a_blended_ground_and_a_report(site):
    progress = []
    job = GroundJob(site["state"], site["scan"], runner=FakeRunner(), progress=lambda p, t: progress.append(p))
    b = job.run()
    g = Grid.read(job.outputs["ground"])
    spec = g.spec
    # At the scan's centre the ground is the scan's (0.2 ft above the true terrain).
    row, col = spec.index(np.array([X0 + 150.0]), np.array([Y0 + 150.0]))
    assert g.values[row[0], col[0]] == pytest.approx(terrain(X0 + 150.0, Y0 + 150.0) + 0.2, abs=0.15)
    # Far from it, the airborne scan's.
    row, col = spec.index(np.array([X0 + 10.0]), np.array([Y0 + 290.0]))
    assert g.values[row[0], col[0]] == pytest.approx(terrain(X0 + 10.0, Y0 + 290.0), abs=0.3)
    text = job.report.text()
    assert "20 stray points set aside" in text and "30 stray points set aside" in text
    assert "ground agrees" in text
    assert b.stats["transition_cells"] > 0
    assert progress == sorted(progress) and progress[-1] == 100.0
    rec = json.loads(open(job.outputs["record"]).read())
    assert rec["units"] == "US survey foot" and rec["vertical_unit_source"] == "assumed"
    for k in ("ground", "weight", "flags", "record"):
        assert k in job.outputs
    assert job.outputs["ground"].endswith("state_combined_ground.tif")


def test_nothing_is_redone_when_nothing_changed(site):
    runner = FakeRunner()
    GroundJob(site["state"], site["scan"], runner=runner).run()
    first = len(runner.calls)
    job = GroundJob(site["state"], site["scan"], runner=runner)
    job.run()
    assert len(runner.calls) == first and job.ran == []
    assert "kept from the last run" in job.report.text()
    # A changed setting redoes only what depends on it (the grid, not the ground finding).
    job = GroundJob(site["state"], site["scan"], runner=runner, settings=GroundSettings(cell_m=2 * pipelines.FT))
    job.run()
    assert all(r.endswith("_grid") for r in job.ran) and job.ran


def test_state_only_works(site):
    job = GroundJob(site["state"], runner=FakeRunner())
    job.run()
    assert "weight" not in job.outputs
    assert np.isfinite(Grid.read(job.outputs["ground"]).values).mean() > 0.95


def test_scan_left_in_metres_stops_the_run(tmp_path):
    state = state_scan(tmp_path / "s.laz")
    scan = ground_scan(tmp_path / "g.laz", z_scale=0.3048)
    with pytest.raises(Stop, match="metres in the ground-based scan"):
        GroundJob(state, scan, runner=FakeRunner()).run()


def test_different_crs_stops_the_run(tmp_path):
    from osgeo import osr

    s = osr.SpatialReference()
    s.ImportFromEPSG(32618)
    state = state_scan(tmp_path / "s.laz")
    scan = ground_scan(tmp_path / "g.laz", wkt=s.ExportToWkt())
    with pytest.raises(Stop, match="different coordinate systems"):
        GroundJob(state, scan, runner=FakeRunner()).run()


def test_cancel_stops_and_says_so(site):
    job = GroundJob(site["state"], site["scan"], runner=FakeRunner(), cancelled=lambda: True)
    with pytest.raises(Stop, match="Cancelled"):
        job.run()


def test_site_name_drops_copc_endings():
    assert site_name("/a/USGS_x_copc.laz") == "USGS_x"
    assert site_name("/a/home.copc.laz") == "home"
    assert site_name("/a/home.las") == "home"


def test_pipelines_use_the_crs_units():
    units = crs_units(wkt_6590())
    p = pipelines.clean_and_ground("in.laz", "out.laz", units, pipelines.STATE_SMRF)
    smrf = next(s for s in p if s["type"] == "filters.smrf")
    assert smrf["cell"] == pytest.approx(3.2808, abs=1e-3)  # 1 m in US survey feet
    assert smrf["window"] == pytest.approx(59.055, abs=1e-2)
    assert smrf["ignore"] == "Classification[7:7]"
    scan = next(
        s for s in pipelines.clean_and_ground("in", "out", units, pipelines.SCAN_SMRF) if s["type"] == "filters.smrf"
    )
    assert scan["cell"] == pytest.approx(1.0) and scan["window"] == pytest.approx(18.0)
    assert [s["type"] for s in p][:2] == ["readers.las", "filters.assign"]  # file's classes reset first
