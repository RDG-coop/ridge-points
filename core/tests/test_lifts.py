"""Buildings, trunks and trees on made-up grids and points."""

import numpy as np
import pytest
from sites import wkt_6590

from points_core import rasterops as ro
from points_core.buildings import find_buildings
from points_core.grids import Grid, GridSpec
from points_core.stems import find_stems, fit_circle
from points_core.trees import TreeSettings, assign_ids, find_trees
from points_core.units import crs_units

UNITS = crs_units(wkt_6590())


def dome(n, cx, cy, h, r):
    yy, xx = np.mgrid[0:n, 0:n]
    d = np.hypot(xx - cx, yy - cy)
    return np.where(d < r, h * np.sqrt(np.clip(1 - (d / r) ** 2, 0, 1)), 0.0)


def test_label_and_per_label():
    m = np.zeros((10, 10), bool)
    m[1:3, 1:3] = True
    m[6:9, 5:9] = True
    lab, n = ro.label(m)
    assert n == 2
    cnt = ro.per_label(lab, n, np.ones(m.shape), "count")
    assert sorted(cnt[1:].tolist()) == [4.0, 12.0]
    big = np.zeros((300, 300), bool)
    big[10:290, 150] = True  # long thin area: still one
    assert ro.label(big)[1] == 1


def test_plane_rms_is_zero_on_a_sloping_roof_and_large_on_a_crown():
    yy, xx = np.mgrid[0:20, 0:20].astype(float)
    assert np.nanmax(ro.plane_rms(0.5 * xx + 0.2 * yy)) < 1e-5
    rng = np.random.default_rng(0)
    assert np.nanmean(ro.plane_rms(rng.uniform(30, 60, (20, 20)))) > 3


def test_a_house_is_a_building_and_a_tree_is_not():
    n = 120
    spec = GridSpec(0, 0, 1.0, n, n, wkt_6590())
    chm = np.full((n, n), np.nan)
    yy, xx = np.mgrid[0:n, 0:n]
    # gable roof 30 × 40 ft, eaves 10 ft, ridge 18 ft
    house = (xx >= 20) & (xx < 60) & (yy >= 20) & (yy < 50)
    chm[house] = 10 + 8 * (1 - np.abs(yy[house] - 34.5) / 15)
    rng = np.random.default_rng(1)
    tree = dome(n, 90, 90, 50, 15) > 0
    chm[tree] = dome(n, 90, 90, 50, 15)[tree] + rng.normal(0, 3, tree.sum())
    returns = np.where(tree, 2.5, 1.0)
    ground = Grid(spec, np.full((n, n), 900.0))
    b = find_buildings(Grid(spec, chm), Grid(spec, returns), ground, UNITS)
    assert len(b.records) == 1
    rec = b.records[0]
    assert rec["roof_z"] == pytest.approx(918, abs=0.6)
    assert rec["eave_z"] == pytest.approx(910, abs=2.5)
    assert rec["ground_z"] == pytest.approx(900)
    assert 1000 < rec["area"] < 1500
    assert b.ids.values[90, 90] == 0


def trunk_points(cx, cy, r, n=300, seed=0, arc=360):
    rng = np.random.default_rng(seed)
    a = np.radians(rng.uniform(0, arc, n))
    rr = r + rng.normal(0, 0.01, n)
    return cx + rr * np.cos(a), cy + rr * np.sin(a), rng.uniform(3.5, 5.5, n)


def test_circle_fit_recovers_a_half_seen_trunk():
    x, y, _ = trunk_points(10, 20, 0.6, arc=180)
    cx, cy, r, rms = fit_circle(x, y)
    assert (cx, cy, r) == pytest.approx((10, 20, 0.6), abs=0.02)
    assert rms < 0.02


def test_trunks_found_and_shrubs_and_walls_rejected():
    rng = np.random.default_rng(3)
    xs, ys, hs = [], [], []
    for i, (cx, cy, r) in enumerate([(10, 10, 0.5), (30, 12, 1.0), (50, 40, 0.25)]):
        x, y, h = trunk_points(cx, cy, r, seed=i, arc=200)
        xs.append(x)
        ys.append(y)
        hs.append(h)
    # a shrub: a blob of twigs, all at one height
    xs.append(rng.normal(70, 1.0, 400))
    ys.append(rng.normal(70, 1.0, 400))
    hs.append(rng.uniform(4.3, 4.7, 400))
    # a wall: a straight line of points
    xs.append(np.linspace(5, 25, 600))
    ys.append(np.full(600, 60.0) + rng.normal(0, 0.02, 600))
    hs.append(rng.uniform(3.5, 5.5, 600))
    stems, counts = find_stems(np.concatenate(xs), np.concatenate(ys), np.concatenate(hs), UNITS)
    got = sorted((round(s["x"]), round(s["y"]), round(s["dbh"], 1)) for s in stems)
    assert got == [(10, 10, 1.0), (30, 12, 2.0), (50, 40, 0.5)]
    assert counts["clusters"] >= 5


def test_trees_crowns_trunks_and_understory():
    n = 160
    spec = GridSpec(0, 0, 1.0, n, n, wkt_6590())
    chm = np.fmax(dome(n, 40, 40, 70, 22), dome(n, 110, 50, 55, 18))
    chm = np.fmax(chm, dome(n, 70, 120, 40, 14))
    chm[chm == 0] = np.nan
    chm_g = Grid(spec, chm)
    ground = Grid(spec, np.full((n, n), 900.0))
    # trunks: one under the first tree (offset from its top), one with no crown (understory)
    sx, sy = spec.xmin + 42.5, spec.ymax - 40.5
    ux, uy = spec.xmin + 140.5, spec.ymax - 140.5
    chm_g.values[138:143, 138:143] = 8.0  # a small understory tree, below the 10 ft tree minimum
    stems = [
        {"x": sx, "y": sy, "dbh": 2.0, "dbh_fit": 0.9, "points": 200},
        {"x": ux, "y": uy, "dbh": 0.5, "dbh_fit": 0.8, "points": 60},
    ]
    t = find_trees(chm_g, ground, UNITS, TreeSettings(), stems=stems, dbh_height=4.5, sources="a.laz")
    assert t.counts["trees"] == 4
    big = max(t.records, key=lambda r: r["height"] or 0)
    assert big["height"] == pytest.approx(70, abs=0.5)
    assert big["trunk_found"] == "stem" and big["dbh"] == 2.0
    assert (big["x"], big["y"]) == (sx, sy)
    assert big["canopy_width"] == pytest.approx(44 * 0.8, rel=0.35)
    u = [r for r in t.records if r["understory"]]
    assert len(u) == 1 and u[0]["height"] == 8.0
    assert {r["trunk_found"] for r in t.records if not r["understory"] and r is not big} == {"under_top"}
    assert len(t.crowns) == 3
    ids = {r["tree_id"] for r in t.records}
    assert ids == {1, 2, 3, 4}
    assert all(r["ground_z"] == 900.0 for r in t.records)


def test_ids_are_kept_for_trees_found_again():
    prev = [(0.0, 0.0, 7), (100.0, 0.0, 3)]
    ids, kept = assign_ids(np.array([[1.0, 1.0], [50.0, 50.0], [99.0, 0.0]]), prev, 5.0)
    assert ids.tolist() == [7, 8, 3] and kept == 2


def test_a_crown_over_two_trunks_becomes_two_trees():
    """RDG's sample: crowns merged in leaf-off data while the ground scan saw separate trunks."""
    n = 100
    spec = GridSpec(0, 0, 1.0, n, n, wkt_6590())
    # one broad flat-topped crown (a single top) over two trunks 30 ft apart
    chm = dome(n, 50, 50, 60, 35)
    chm[chm == 0] = np.nan
    stems = [
        {"x": spec.xmin + 35.5, "y": spec.ymax - 50.5, "dbh": 1.5, "dbh_fit": 0.9, "points": 200},
        {"x": spec.xmin + 65.5, "y": spec.ymax - 50.5, "dbh": 1.2, "dbh_fit": 0.8, "points": 150},
    ]
    t = find_trees(Grid(spec, chm), Grid(spec, np.full((n, n), 900.0)), UNITS, stems=stems, dbh_height=4.5)
    assert t.counts["trees"] == 2 and t.counts["with_trunk"] == 2
    assert sorted(r["dbh"] for r in t.records) == [1.2, 1.5]
    assert any("split between them" in note for note in t.notes)


def test_trunks_at_a_building_are_left_out():
    n = 60
    spec = GridSpec(0, 0, 1.0, n, n, wkt_6590())
    chm = dome(n, 45, 45, 50, 12)
    chm[chm == 0] = np.nan
    bld = np.zeros((n, n))
    bld[5:20, 5:20] = 1
    post = {"x": spec.xmin + 20.5, "y": spec.ymax - 12.5, "dbh": 0.5, "dbh_fit": 0.9, "points": 80}
    t = find_trees(
        Grid(spec, chm), Grid(spec, np.full((n, n), 900.0)), UNITS, stems=[post], buildings=Grid(spec, bld)
    )
    assert t.counts["trees"] == 1 and t.counts["understory"] == 0
    assert any("next to buildings" in note for note in t.notes)


def test_a_big_tree_over_thin_stems_stays_one_tree():
    """Fen's report (2026-12-05): one big freestanding tree came out as four. Thin stems under its
    crown (saplings, low branches) each took a slice of it."""
    n = 120
    spec = GridSpec(0, 0, 1.0, n, n, wkt_6590())
    chm = dome(n, 60, 60, 80, 30)  # 80 ft tall, 60 ft wide
    chm[chm == 0] = np.nan
    trunk = {"x": spec.xmin + 60.5, "y": spec.ymax - 60.5, "dbh": 2.5, "dbh_fit": 0.8, "points": 300}
    thin = [
        {"x": spec.xmin + 45.5 + 9 * k, "y": spec.ymax - 40.5 - 7 * k, "dbh": 0.35, "dbh_fit": 0.6, "points": 40}
        for k in range(3)
    ]  # 4-inch stems
    t = find_trees(Grid(spec, chm), Grid(spec, np.full((n, n), 900.0)), UNITS, stems=[trunk, *thin], dbh_height=4.5)
    assert t.counts["trees"] == 1, t.notes
    assert t.records[0]["dbh"] == 2.5 and t.records[0]["trunk_count"] == 1
    assert sorted(s["role"] for s in t.stems) == ["trunk", "under crown", "under crown", "under crown"]
    assert any("thin stems stand under" in note for note in t.notes)


def test_stems_close_together_are_one_multi_stem_tree():
    n = 80
    spec = GridSpec(0, 0, 1.0, n, n, wkt_6590())
    chm = dome(n, 40, 40, 60, 20)
    chm[chm == 0] = np.nan
    a = {"x": spec.xmin + 39.0, "y": spec.ymax - 40.0, "dbh": 1.2, "dbh_fit": 0.8, "points": 200}
    b = {"x": spec.xmin + 42.0, "y": spec.ymax - 41.0, "dbh": 0.9, "dbh_fit": 0.7, "points": 150}  # 3 ft apart
    t = find_trees(Grid(spec, chm), Grid(spec, np.full((n, n), 900.0)), UNITS, stems=[a, b], dbh_height=4.5)
    assert t.counts["trees"] == 1
    r = t.records[0]
    assert r["trunk_count"] == 2 and r["dbh"] == pytest.approx(np.sqrt(1.2**2 + 0.9**2), abs=0.002)
    assert (r["x"], r["y"]) == (a["x"], a["y"])  # at the thickest stem


def vase_tree(n=140):
    """Fen's tree NE of the house (2026-12-05): one trunk at the ground dividing ~9 ft up into stems
    whose crowns make four high points, read as four treetops."""
    spec = GridSpec(0, 0, 1.0, n, n, wkt_6590())
    chm = np.zeros((n, n))
    for cx, cy, h in ((58, 62, 55), (82, 60, 53), (70, 80, 54), (66, 48, 52)):
        chm = np.fmax(chm, dome(n, cx, cy, h, 17))
    chm[chm == 0] = np.nan
    base = {"x": spec.xmin + 70.5, "y": spec.ymax - 62.5, "dbh": 2.1, "dbh_fit": 0.8, "points": 300, "kind": "base"}
    return spec, Grid(spec, chm), base


def test_one_trunk_at_the_ground_is_one_tree():
    """Fen: 'if a tree starts as one trunk at the ground, its whole canopy is one tree'. The four
    pieces have no trunk of their own, the scan sees the ground clearly, and nothing stands 1–3 ft
    high near their tops: they join the crown of the one base."""
    spec, chm, base = vase_tree()
    seen = np.ones(spec.shape, bool)
    occupied = np.zeros(spec.shape, bool)
    occupied[60:65, 68:73] = True  # the trunk itself
    ground = Grid(spec, np.full(spec.shape, 900.0))
    bases_on = TreeSettings(use_bases=True)  # bases are experimental since 2026-12-06
    plain = find_trees(chm, ground, UNITS, bases_on, stems=[base])
    assert plain.counts["trees"] >= 3  # without the bottom-up rule: split by its high points
    t = find_trees(chm, ground, UNITS, bases_on, stems=[base], seen=seen, occupied=occupied, base_height=2.0)
    assert t.counts["trees"] == 1, t.notes
    r = t.records[0]
    assert r["trunk_found"] == "stem" and r["base_diameter"] == 2.1 and r["dbh"] is None  # never made up
    assert r["canopy_width"] > 45
    assert any("one trunk at the ground, one tree" in note for note in t.notes)


def test_a_piece_that_could_hide_a_trunk_is_not_joined():
    spec, chm, base = vase_tree()
    seen = np.ones(spec.shape, bool)
    occupied = np.zeros(spec.shape, bool)
    occupied[40:85, 76:90] = True  # clutter 1–3 ft high under the east piece: a trunk may hide there
    t = find_trees(
        chm,
        Grid(spec, np.full(spec.shape, 900.0)),
        UNITS,
        TreeSettings(use_bases=True),
        stems=[base],
        seen=seen,
        occupied=occupied,
    )
    assert t.counts["trees"] >= 2


def test_stems_at_dbh_rising_from_one_base_are_one_tree():
    """Where stems divide below 4.5 ft, the base 2 ft up shows they are one tree."""
    n = 100
    spec = GridSpec(0, 0, 1.0, n, n, wkt_6590())
    chm = np.fmax(dome(n, 42, 50, 60, 20), dome(n, 58, 50, 58, 20))
    chm[chm == 0] = np.nan
    base = {"x": spec.xmin + 50.5, "y": spec.ymax - 50.5, "dbh": 3.0, "dbh_fit": 0.7, "points": 300, "kind": "base"}
    stems = [
        base,
        {"x": spec.xmin + 48.0, "y": spec.ymax - 50.5, "dbh": 1.4, "dbh_fit": 0.8, "points": 200},
        {"x": spec.xmin + 53.0, "y": spec.ymax - 50.5, "dbh": 1.3, "dbh_fit": 0.8, "points": 200},
    ]
    t = find_trees(
        Grid(spec, chm),
        Grid(spec, np.full((n, n), 900.0)),
        UNITS,
        TreeSettings(use_bases=True),
        stems=stems,
        dbh_height=4.5,
    )
    crowns = [r for r in t.records if not r["understory"]]
    with_trunk = [r for r in crowns if r["trunk_found"] == "stem"]
    assert len(with_trunk) == 1
    r = with_trunk[0]
    assert r["trunk_count"] == 2 and r["base_diameter"] == 3.0
    assert r["dbh"] == pytest.approx(np.hypot(1.4, 1.3), abs=0.002)
    assert (r["x"], r["y"]) == (base["x"], base["y"])  # at the base


def test_a_trunk_with_flare_and_a_branch_is_still_a_trunk():
    """The big tree NE of the house: its trunk at 2 ft had root flare and a low branch attached, so a
    plain circle fit was rejected. The robust fit sets those points aside."""
    rng = np.random.default_rng(7)
    x, y, h = trunk_points(20, 20, 1.1, n=600, seed=7)
    flare = rng.random(600) < 0.15
    x[flare] += rng.uniform(0.2, 0.5, flare.sum()) * np.sign(x[flare] - 20)  # points bulging outward
    bx = np.linspace(21.1, 24.0, 150)  # a low branch reaching out east
    xs = np.concatenate([x, bx])
    ys = np.concatenate([y, np.full(150, 20.0) + rng.normal(0, 0.05, 150)])
    hs = np.concatenate([h, rng.uniform(3.5, 5.5, 150)])
    stems, counts = find_stems(xs, ys, hs, UNITS)
    assert len(stems) == 1, counts
    # within ~10%: flare close to the bark still counts as bark (why a base's width counts as 0.8 DBH)
    assert stems[0]["dbh"] == pytest.approx(2.2, abs=0.25)
    assert (stems[0]["x"], stems[0]["y"]) == pytest.approx((20, 20), abs=0.2)


def test_a_filled_clump_is_not_a_trunk():
    """A trunk is solid, so the laser sees only its surface; a shrub clump is full of points."""
    rng = np.random.default_rng(8)
    r = 1.0 * np.sqrt(rng.random(800))
    a = rng.uniform(0, 2 * np.pi, 800)
    stems, counts = find_stems(30 + r * np.cos(a), 30 + r * np.sin(a), rng.uniform(3.5, 5.5, 800), UNITS)
    assert stems == [] and counts["filled"] + counts["poor_fit"] >= 1


def test_a_barn_under_overhanging_trees_is_found_by_its_single_returns():
    """Fen's barn (2026-12-06): state lidar is too sparse for a strict flatness test, so only a strip
    of the roof was found. The roof gives one return per pulse; where branches overhang its edges, a
    little more. Two-level threshold: clear roof grown into probable roof."""
    n = 120
    rng = np.random.default_rng(2)
    spec = GridSpec(0, 0, 1.0, n, n, wkt_6590())
    yy, xx = np.mgrid[0:n, 0:n]
    barn = (xx >= 30) & (xx < 80) & (yy >= 30) & (yy < 80)  # 50 × 50 ft
    chm = np.full((n, n), np.nan)
    chm[barn] = 20 + 10 * (1 - np.abs(yy[barn] - 54.5) / 25) + rng.normal(0, 0.8, barn.sum())  # noisy
    chm[rng.random((n, n)) < 0.2] = np.nan  # gaps in sparse data
    returns = np.where(barn, 1.05, np.nan)
    rim = barn & ((xx < 36) | (yy < 36))  # branches over the west and south edges
    returns[rim] = 1.7
    trees = (~barn) & (np.hypot(xx - 100, yy - 100) < 15)
    chm[trees] = 45 + rng.normal(0, 3, trees.sum())
    returns[trees] = 2.6
    b = find_buildings(Grid(spec, chm), Grid(spec, returns), Grid(spec, np.full((n, n), 900.0)), UNITS)
    assert len(b.records) == 1
    assert b.records[0]["area"] > 0.85 * 2500
    assert b.ids.values[100, 100] == 0


def test_bases_are_off_by_default():
    """Fen (2026-12-06): circles 1–3 ft up fit poorly in many places; DBH is safer."""
    spec, chm, base = vase_tree()
    t = find_trees(chm, Grid(spec, np.full(spec.shape, 900.0)), UNITS, stems=[base])
    assert all(r["base_diameter"] is None for r in t.records)
    assert t.stems == []


def test_split_crowns_meet_in_the_gap_not_on_a_straight_line():
    """Fen (2026-12-06): trees "split down the middle". Two crowns of different sizes over two trunks:
    the boundary follows the low ground between them, not the line halfway between the trunks."""
    n = 120
    spec = GridSpec(0, 0, 1.0, n, n, wkt_6590())
    chm = np.fmax(dome(n, 40, 60, 70, 34), dome(n, 88, 60, 60, 16))  # a big crown and a small one
    chm[chm == 0] = np.nan
    stems = [
        {"x": spec.xmin + 40.5, "y": spec.ymax - 60.5, "dbh": 2.5, "dbh_fit": 0.9, "points": 300},
        {"x": spec.xmin + 88.5, "y": spec.ymax - 60.5, "dbh": 1.4, "dbh_fit": 0.9, "points": 200},
    ]
    t = find_trees(Grid(spec, chm), Grid(spec, np.full((n, n), 900.0)), UNITS, stems=stems)
    ids = t.crown_ids.values
    big, small = ids[60, 40], ids[60, 88]
    assert big != small
    # halfway between the trunks is x = 64; the gap between the crowns is near x = 72
    assert ids[60, 68] == big


@pytest.mark.parametrize("method", ["A", "C"])
def test_the_other_methods_find_the_trees(method):
    n = 160
    spec = GridSpec(0, 0, 1.0, n, n, wkt_6590())
    chm = np.fmax(dome(n, 40, 40, 70, 22), dome(n, 110, 50, 55, 18))
    chm = np.fmax(chm, dome(n, 70, 120, 40, 14))
    chm[chm == 0] = np.nan
    stem = {"x": spec.xmin + 42.5, "y": spec.ymax - 40.5, "dbh": 2.0, "dbh_fit": 0.9, "points": 200}
    t = find_trees(
        Grid(spec, chm), Grid(spec, np.full((n, n), 900.0)), UNITS, TreeSettings(method=method), stems=[stem]
    )
    assert t.counts["trees"] == 3
    big = max(t.records, key=lambda r: r["height"] or 0)
    assert big["dbh"] == 2.0


def test_the_foot_of_a_wall_is_building_and_a_shrub_under_the_eave_is_not(tmp_path):
    # the Woodland barn, 261211: the bottom few feet of every wall were classed as vegetation
    import laspy
    from fakepdal import FakeRunner

    from points_core import pipelines
    from points_core.buildings import wall_cells

    rng = np.random.default_rng(2)
    n = 6000
    wall = np.c_[np.full(n, 20.0) + rng.normal(0, 0.03, n), rng.uniform(10, 40, n), rng.uniform(0.0, 12.0, n)]
    shrub = np.c_[rng.uniform(22, 24, n), rng.uniform(20, 23, n), rng.uniform(0.0, 2.8, n)]
    P = np.vstack([wall, shrub])
    header = laspy.LasHeader(point_format=6, version="1.4")
    header.scales, header.offsets = [0.001] * 3, [0, 0, 0]
    header.add_extra_dim(laspy.ExtraBytesParams(name="HeightAboveGround", type=np.float32))
    las = laspy.LasData(header)
    las.x, las.y, las.z = P[:, 0], P[:, 1], 900 + P[:, 2]
    las["HeightAboveGround"] = P[:, 2].astype(np.float32)
    las.classification = np.ones(len(P), np.uint8)
    src = tmp_path / "scan_hag.laz"
    las.write(src)

    spec = GridSpec(0, 0, 1.0, 60, 60, wkt_6590())
    ids = np.zeros((60, 60))
    ids[60 - 45 : 60 - 5, 18:45] = 1  # the footprint: x 18 to 45, y 5 to 45 (the eave overhangs the wall)
    ids = Grid(spec, ids)
    runner = FakeRunner()
    walls, count = wall_cells(runner, str(src), ids, UNITS, tmp_path / "walls.tif")
    assert walls and count > 20
    g = Grid.read(walls)
    r, c = g.spec.index(np.array([20.0, 23.0]), np.array([25.0, 21.5]))
    assert g.values[r[0], c[0]] == 1 and not g.values[r[1], c[1]] > 0

    id_tif = ids.write(tmp_path / "ids.tif", "BuildingID", dtype="UInt32")
    rules = pipelines.LabelRules(low_max=1.5, medium_max=6.0, building_min=3.0, tree_min=0.5, wall_min=0.5)
    runner.label(str(src), str(tmp_path / "out.laz"), {"BuildingID": id_tif}, rules, None, walls)
    out = laspy.read(tmp_path / "out.laz")
    cls, h, x = np.asarray(out.classification), P[:, 2], P[:, 0]
    foot = (x < 21) & (h > 0.6) & (h < 2.9)
    assert np.mean(cls[foot] == 6) > 0.95  # the wall's foot is building now
    bush = (x > 21.9) & (h > 0.6)
    assert np.mean(cls[bush] == 6) < 0.02  # the shrub under the eave stays vegetation
    # without the wall cells nothing changes from before
    runner.label(str(src), str(tmp_path / "old.laz"), {"BuildingID": id_tif}, rules)
    assert np.mean(np.asarray(laspy.read(tmp_path / "old.laz").classification)[foot] == 6) == 0
