"""Rules from Fen's buildings review, round 3 (261219)."""

import numpy as np
import pytest
from fakepdal import FakeRunner
from osgeo import ogr
from sites import HOUSE, X0, Y0, state_scan, wkt_6590

from points_core import buildings as B
from points_core import gpkg
from points_core import roofs as RF
from points_core.grids import Grid, GridSpec
from points_core.shells import Shell
from points_core.site import SiteJob
from points_core.units import crs_units

U = crs_units(wkt_6590())


def _cloud(parts, density, seed=3):
    """Roof points (x0, y0, x1, y1, height) at density points a square foot."""
    rng = np.random.default_rng(seed)
    xyz = []
    for x0, y0, x1, y1, h in parts:
        n = int((x1 - x0) * (y1 - y0) * density)
        xyz.append(np.c_[rng.uniform(x0, x1, n), rng.uniform(y0, y1, n), h + rng.normal(0, 0.05, n)])
    a = np.vstack(xyz)
    one = np.ones(len(a))
    return dict(X=a[:, 0], Y=a[:, 1], Z=a[:, 2], HeightAboveGround=a[:, 2], ReturnNumber=one, NumberOfReturns=one)


def _box(x0, y0, x1, y1):
    return ogr.CreateGeometryFromWkt(f"POLYGON (({x0} {y0}, {x1} {y0}, {x1} {y1}, {x0} {y1}, {x0} {y0}))")


def test_a_planes_reach_follows_how_dense_the_scan_is():
    st = RF.RoofSettings()
    sparse = RF.flat_radius(_cloud([(0, 0, 100, 100, 20)], 0.4), U, st)
    dense = RF.flat_radius(_cloud([(0, 0, 100, 100, 20)], 2.6), U, st)
    assert dense == pytest.approx(U.to_crs(st.flat_radius_m)) and 3.7 < sparse < 4.4


def test_every_roof_under_one_seed_is_kept_not_the_largest_alone():
    """Farmhouse: only the largest piece of a building's roof was kept, so whole wings and houses were lost."""
    P = _cloud([(0, 0, 40, 30, 20), (60, 0, 85, 25, 14)], 2.0)
    st = RF.RoofSettings()
    found = RF.outlines(RF.roof_points(P, U, st), _box(0, 0, 85, 30), U, st)
    assert [round(g.GetArea(), -2) for g, _d, _a in found] == [1200, 600]
    near = _cloud([(0, 0, 40, 30, 20), (43, 0, 68, 25, 14)], 2.0)  # 3 ft apart: one building
    assert len(RF.outlines(RF.roof_points(near, U, st), _box(0, 0, 68, 30), U, st)) == 1


def test_faces_are_drawn_straight_and_still_meet():
    """Cutting and joining faces left about 150 corners on each, and a step along every one of them."""
    up = (np.array([10.0, 10.0, 20.0]), np.array([0.0, 0.0, 1.0]))
    low = (np.array([30.0, 10.0, 12.0]), np.array([0.0, 0.0, 1.0]))
    wavy = [(20 + 0.5 * (-1) ** k, y) for k, y in enumerate(range(1, 20))]
    a = "0 0, 20 0, " + ", ".join(f"{x} {y}" for x, y in wavy) + ", 20 20, 0 20, 0 0"
    b = "20 0, 40 0, 40 20, 20 20, " + ", ".join(f"{x} {y}" for x, y in wavy[::-1]) + ", 20 0"
    F = [[ogr.CreateGeometryFromWkt(f"POLYGON (({r}))").Buffer(-0.1).Buffer(0.1), *f] for r, f in ((a, up), (b, low))]
    G = RF.straight_edges(F, 1.5, 0.05, np.array([(0, 0), (40, 0), (40, 20), (0, 20)]))
    assert all(g[0].GetGeometryRef(0).GetPointCount() - 1 <= 6 for g in G)
    assert G[0][0].Intersection(G[1][0]).GetArea() < 0.01
    assert G[0][0].Union(G[1][0]).GetArea() == pytest.approx(800, abs=2)
    assert len(RF._steps([dict(g=g, c=c, n=n) for g, c, n in G], 0.3)) == 1


def test_branches_over_a_roof_are_not_the_building():
    spec = GridSpec(0.0, 0.0, 1.0, 60, 60, wkt_6590())
    ids = np.zeros(spec.shape)
    ids[20:40, 20:40] = 1
    ring = [(20, 20, 112), (40, 20, 112), (40, 40, 112), (20, 40, 112)]
    sh = Shell(1, [p[:2] for p in ring], "roof_edge", 0.0, roofs=[{"ring": ring}])
    wide = B.grown(Grid(spec, ids), U)
    assert wide.values[30, 41] == 1 and wide.values[30, 43] == 0  # walls and gutters, 2 ft out
    top = B.roof_tops([sh], wide, Grid(spec, np.full(spec.shape, 100.0)), U).values
    assert top[30, 30] == pytest.approx(14, abs=0.01) and top[30, 41] == pytest.approx(14, abs=0.01)
    assert top[30, 50] == 0


def test_a_building_across_the_boundary_is_found_whole(tmp_path, monkeypatch):
    """ "the building is cropped at the edge so its getting the wrong roof" """
    monkeypatch.delenv("ROOFER", raising=False)
    monkeypatch.setenv("RIDGEPOINTS_HOME", str(tmp_path / "home"))
    state = state_scan(tmp_path / "state.laz", density=4.0)
    x0, y0, x1, y1 = HOUSE
    line = X0 + (x0 + x1) / 2  # through the middle of the house
    wkt = f"POLYGON (({line} {Y0}, {X0 + 300} {Y0}, {X0 + 300} {Y0 + 140}, {line} {Y0 + 140}, {line} {Y0}))"
    job = SiteJob(state, None, out_dir=tmp_path / "out", name="S", runner=FakeRunner(), boundary=wkt)
    job.run()
    [house] = gpkg.rows(job.outputs["gpkg"], "buildings")
    assert house["area"] == pytest.approx((x1 - x0) * (y1 - y0), rel=0.15)
