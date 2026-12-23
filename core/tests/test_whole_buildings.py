"""Buildings that cross the boundary keep all their points (Fen 261223: "Keep whole buildings"), and every labelled
cloud keeps to the boundary otherwise (0.8.9.6: the final ground cloud wasn't cut at all)."""

import laspy
import numpy as np
import pytest
from fakepdal import FakeRunner
from sites import HOUSE, X0, Y0, ground_scan, state_scan, terrain, write_cloud

from points_core.site import SiteJob

x0, y0, x1, y1 = HOUSE
LINE = X0 + (x0 + x1) / 2  # through the middle of the house
KEPT = f"POLYGON (({LINE} {Y0}, {X0 + 300} {Y0}, {X0 + 300} {Y0 + 200}, {LINE} {Y0 + 200}, {LINE} {Y0}))"


def _past(path):
    """(the cloud, which of its points are past the line, which of those stand at the house)"""
    c = laspy.read(path)
    x, y = np.asarray(c.x), np.asarray(c.y)
    past = (x < LINE) | (y > Y0 + 200)
    house = (x > X0 + x0 - 4) & (y > Y0 + y0 - 4) & (y < Y0 + y1 + 4)
    return c, past, house


def _scan(path):
    """A ground scan walked round the house: the ground, and the house's four walls."""
    ground_scan(path, center=((x0 + x1) / 2, (y0 + y1) / 2), radius=90.0, trunks=False)
    g = laspy.read(path)
    x, y, z = (np.asarray(a) for a in (g.x, g.y, g.z))
    out = ~((x > X0 + x0) & (x < X0 + x1) & (y > Y0 + y0) & (y < Y0 + y1))
    rng, n = np.random.default_rng(5), 20000
    u, v = rng.uniform(x0, x1, n), rng.uniform(y0, y1, n)
    side = rng.integers(0, 4, n)
    wx = X0 + np.choose(side, [u, u, np.full(n, x0), np.full(n, x1)])
    wy = Y0 + np.choose(side, [np.full(n, y0), np.full(n, y1), v, v])
    wz = terrain(wx, wy) + rng.uniform(0.2, 9.5, n)
    cls = np.r_[np.full(out.sum(), 2), np.ones(n)]
    return write_cloud(path, np.r_[x[out], wx], np.r_[y[out], wy], np.r_[z[out], wz], cls)


def _run(tmp_path, monkeypatch, runner, smooth=False):
    monkeypatch.delenv("ROOFER", raising=False)
    monkeypatch.setenv("RIDGEPOINTS_HOME", str(tmp_path / "home"))
    state = state_scan(tmp_path / "state.laz", density=4.0)
    scan = _scan(tmp_path / "S_scan_unclassified.laz")
    job = SiteJob(
        state,
        [scan],
        out_dir=tmp_path / "out",
        name="S",
        runner=runner,
        boundary=KEPT,
        smoothed={str(scan): str(scan)} if smooth else None,
    )
    job.run()
    return job


def _whole(path):
    c, past, house = _past(path)
    assert past.sum() > 50 and house[past].all()  # nothing past the line but the house
    cls = np.asarray(c.classification)[past]
    assert np.isin(cls, (3, 4, 6)).all() and (cls == 6).mean() > 0.5  # no ground, no trees; low points at its walls
    assert (np.asarray(c.BuildingID)[past][cls == 6] > 0).all()
    assert np.asarray(c.x)[past].min() < X0 + x0 + 3  # to its far wall
    return c, past


def test_the_clouds_keep_whole_buildings(tmp_path, monkeypatch):
    job = _run(tmp_path, monkeypatch, FakeRunner())
    for k in ("state_cloud", next(k for k in job.outputs if k.startswith("scan") and k.endswith("_cloud"))):
        _whole(job.outputs[k])
    assert "so buildings that cross it are whole" in job.report.text()


def test_the_final_cloud_keeps_to_the_boundary_and_whole_buildings(tmp_path, monkeypatch):
    from points_core.runner import PdalRunner

    runner = PdalRunner()
    if not runner.pdal.available:
        pytest.skip("PDAL isn't installed here")
    job = _run(tmp_path, monkeypatch, runner, smooth=True)
    clouds = [
        k for k in job.outputs if k == "state_cloud" or k.startswith("scan") and k.endswith(("_cloud", "_final"))
    ]
    assert len(clouds) == 3
    for k in clouds:
        c, past = _whole(job.outputs[k])
        assert "HeightAboveGround" in c.point_format.dimension_names
        assert np.asarray(c.HeightAboveGround)[past].max() < 60
    again = _run(tmp_path, monkeypatch, runner, smooth=True)  # nothing changed: nothing done again
    assert not [k for k in again.ran if "cloud" in k or "final" in k or "past" in k]
