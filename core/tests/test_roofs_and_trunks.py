"""Regression tests for what Fen found on 2026-12-06 (made-up points, US survey feet)."""

import numpy as np
import pytest
from osgeo import ogr
from sites import wkt_6590

from points_core import roofs as RF
from points_core import trunks as TK
from points_core.units import crs_units

U = crs_units(wkt_6590())


def _house_points(rng, hole=False):
    """A 40 × 30 ft gable roof sampled like the airborne scan (about 1 point per sq ft), ground around it.
    hole: a 12 × 12 ft corner of the outline with no roof (a deck the walls found, open sky)."""
    x, y = rng.uniform(-30, 30, 9000), rng.uniform(-25, 25, 9000)
    inside = (np.abs(x) < 20) & (np.abs(y) < 15)
    if hole:
        inside &= ~((x < -8) & (y > 3))
    h = np.where(inside, 18 - 8 * np.abs(y) / 15, 0.0) + rng.normal(0, 0.05, x.size)
    return {
        "X": x + 1_000_000,
        "Y": y + 100_000,
        "Z": h + 900,
        "HeightAboveGround": h,
        "ReturnNumber": np.ones(x.size),
        "NumberOfReturns": np.ones(x.size),
    }


def _seed():
    return ogr.CreateGeometryFromWkt(
        "POLYGON ((999985 99990, 1000015 99990, 1000015 100010, 999985 100010, 999985 99990))"
    )


def test_the_roof_outline_follows_the_roof_points_not_the_walls():
    """Fen: "See the roof areas without the red dots? Those shouldn't be roofs." A corner with open sky
    (a deck inside the walls' outline) is left out of the roof."""
    P = _house_points(np.random.default_rng(1), hole=True)
    R = RF.roof_points(P, U, RF.RoofSettings())
    [(poly, dirs, _at)] = RF.outlines(R, _seed(), U, RF.RoofSettings())
    assert poly.GetArea() == pytest.approx(40 * 30 - 12 * 12, rel=0.08)
    corner = ogr.CreateGeometryFromWkt("POINT (999986 100010)")  # inside the walls, no roof over it
    assert not poly.Contains(corner)


def test_the_roof_outline_is_square_to_the_roof():
    P = _house_points(np.random.default_rng(2))
    R = RF.roof_points(P, U, RF.RoofSettings())
    [(poly, dirs, _at)] = RF.outlines(R, _seed(), U, RF.RoofSettings())
    ring = RF._rings(poly)[0]
    assert len(ring) == 4  # no jogs the points don't show
    assert poly.GetArea() == pytest.approx(1200, rel=0.06)
    assert min(dirs[0] % 90, 90 - dirs[0] % 90) < 2


def test_a_small_face_the_points_are_on_is_kept():
    """Fen's screenshot 2: points floating over a step should be roof. A small face roofer made was
    merged away for being small; it stays when the points are on it and on no neighbour."""
    rng = np.random.default_rng(3)
    big = RF._poly(np.array([[0, 0], [30, 0], [30, 20], [0, 20]], float))
    small = RF._poly(np.array([[30, 5], [36, 5], [36, 11], [30, 11]], float))
    up = np.array([0.0, 0.0, 1.0])
    faces = [[big, np.array([15, 10, 910.0]), up], [small, np.array([33, 8, 916.0]), up]]
    x, y = rng.uniform(30.2, 35.8, 60), rng.uniform(5.2, 10.8, 60)
    R = np.c_[x, y, np.full(60, 916.0), np.full(60, np.nan)]
    out, steps, _notes = RF.tidy(faces, R, U, RF.RoofSettings())
    assert len(out) == 2
    assert steps  # the step where the two levels meet


def _trunk(rng, cx, cy, r, top, lean=(0.0, 0.0), n=3000):
    h = rng.uniform(0.3, top, int(top * n / 10))
    a = rng.uniform(-np.pi, np.pi, h.size)
    return cx + lean[0] * h + r * np.cos(a), cy + lean[1] * h + r * np.sin(a), h


def _chain(cx, r=0.4, levels=range(1, 13)):
    # rings: level, cx, cy, r, on, arc, inside, extent, n, guided
    return [[float(lv), cx, 0.0, r, 0.9, 0.6, 0.0, 2 * r, 40, 0.0] for lv in levels]


def test_two_trunks_touching_at_the_ground_are_two_trees():
    """Fen's tree 137: trunks whose bases touch (brush between them) made one tree. Stems are one tree
    only where a ring below them holds both and is no wider than the two together (Fen: a trunk going
    down is never bigger than the trunks above it added up)."""
    chains = [_chain(0.0), _chain(1.0)]
    judged = [TK.judge(c, U, TK.TraceSettings()) for c in chains]
    R = np.array([r for c in chains for r in c])
    assert len(TK.group(chains, judged, R, U, TK.TraceSettings())) == 2
    # a trunk below holding both, no wider than the two together: one tree with two stems
    shared = np.array([[1.0, 0.5, 0.0, 0.9, 0.9, 0.6, 0.0, 1.8, 60, 0.0]])
    trees = TK.group(chains, judged, np.vstack([R, shared]), U, TK.TraceSettings())
    assert len(trees) == 1 and len(trees[0]["ground_stems"]) == 2
    # a "ring" far wider than the two together (brush) doesn't join them
    brush = np.array([[1.0, 0.5, 0.0, 2.5, 0.9, 0.6, 0.0, 5.0, 300, 0.0]])
    assert len(TK.group(chains, judged, np.vstack([R, brush]), U, TK.TraceSettings())) == 2


def test_a_leaning_trunk_is_followed_and_measured():
    rng = np.random.default_rng(5)
    x, y, h = _trunk(rng, 0, 0, 0.5, 30, lean=(0.4, 0.2))  # about 24° from upright
    out = TK.trace(x, y, h, U)
    assert len(out["trees"]) == 1
    t = out["trees"][0]
    assert t["dbh_in"] == pytest.approx(12, abs=1.5) and not t["loose"]


def test_the_smallest_dbh_is_a_setting():
    rng = np.random.default_rng(6)
    x, y, h = _trunk(rng, 0, 0, 0.12, 20)  # under 3 in
    st = TK.TraceSettings(min_dbh_in=4.0)
    out = TK.trace(x, y, h, U, st)
    assert out["trees"] == [] and "thinner than 4 in" in out["counts"]["not_trunks"]


def test_the_airborne_scan_is_used_as_it_comes():
    """Fen, first real run (88.6 million points): still "finding the ground" in the airborne scan, very slowly.
    Its own ground and noise classes are used: no noise filters, no SMRF, one pass."""
    from points_core import pipelines as PL

    stages = PL.clean_and_ground("a.laz", "b.laz", U, PL.STATE_SMRF, keep_ground=True)
    kinds = [s["type"] for s in stages]
    assert "filters.smrf" not in kinds and "filters.outlier" not in kinds and "filters.elm" not in kinds
    assigns = next(s for s in stages if s["type"] == "filters.assign")["value"]
    assert any("Classification == 18" in a for a in assigns)  # its "high noise" kept as noise
    scan = [s["type"] for s in PL.clean_and_ground("a.laz", "b.laz", U, PL.SCAN_SMRF)]
    assert "filters.smrf" in scan  # a ground-based scan's ground is still found


def test_a_boundary_limits_the_run(tmp_path):
    from fakepdal import FakeRunner
    from sites import X0, Y0, ground_scan, state_scan

    from points_core.site import SiteJob

    state, scan = state_scan(tmp_path / "state_copc.laz"), ground_scan(tmp_path / "scan.laz")
    box = f"POLYGON (({X0} {Y0}, {X0 + 150} {Y0}, {X0 + 150} {Y0 + 150}, {X0} {Y0 + 150}, {X0} {Y0}))"
    job = SiteJob(state, scan, runner=FakeRunner(), boundary=box, clouds=False)
    job.run()
    text = job.report.text()
    assert "inside the boundary you chose" in text
    from points_core.grids import Grid

    g = Grid.read(job.outputs["ground"])
    assert g.spec.width <= 152 and g.spec.height <= 152  # not the whole 300 ft scan


def test_a_boundary_away_from_the_scans_stops_before_the_slow_part(tmp_path):
    """Fen, Farmhouse on the Mac (0.8.1): the boundary was in the wrong coordinate system, so it lay far from the
    scans. Every scan was read and cropped to nothing (17 million points, class counts missing) before the run
    stopped. It now stops at once, and says where the boundary is and where the scans are."""
    from fakepdal import FakeRunner
    from sites import X0, Y0, ground_scan, state_scan

    from points_core.report import Stop
    from points_core.site import SiteJob

    state, scan = state_scan(tmp_path / "state_copc.laz"), ground_scan(tmp_path / "scan.laz")
    x, y = X0 * 0.3048, Y0 * 0.3048  # the same place, written in metres: far off in feet
    box = f"POLYGON (({x} {y}, {x + 50} {y}, {x + 50} {y + 50}, {x} {y + 50}, {x} {y}))"
    runner = FakeRunner()
    calls = []
    real = runner.prepare
    runner.prepare = lambda *a, **k: calls.append(a) or real(*a, **k)
    job = SiteJob(state, scan, runner=runner, boundary=box, clouds=False)
    with pytest.raises(Stop) as e:
        job.run()
    assert not calls  # nothing read
    said = str(e.value)
    assert "doesn't overlap the scans" in said and "coordinate system" in said
    assert f"{round(x + 25):,}" in said and "1,600," in said  # both middles, so the mismatch shows


def test_a_copc_airborne_scan_is_read_only_inside_the_boundary():
    """Fen, 2026-12-06: slow even with a boundary: the whole tile (88.6 million points) was read."""
    from points_core import pipelines as PL

    box = "POLYGON ((0 0, 10 0, 10 10, 0 10, 0 0))"
    stages = PL.clean_and_ground("tile.copc.laz", "b.laz", U, PL.STATE_SMRF, keep_ground=True, crop=box)
    assert stages[0] == {"type": "readers.copc", "threads": 1, "filename": "tile.copc.laz", "polygon": box}
    plain = PL.clean_and_ground("tile.laz", "b.laz", U, PL.STATE_SMRF, keep_ground=True, crop=box)
    assert plain[0]["type"] == "readers.las" and plain[1]["type"] == "filters.crop"


def test_stems_forking_low_from_one_trunk_are_one_tree():
    """Fen, first real run: the big tree between the house and the barn came out as four trunks and several
    crowns. It is one trunk at the ground that forks low. Traced down, each stem meets the same trunk below
    it, no wider than the stems together: one tree."""
    base = [[lv, 0.0, 0.0, 1.3, 0.8, 0.9, 0.0, 2.6, 80, 0.0] for lv in (1.0, 2.0, 3.0)]
    stems = []  # four stems splaying out from 4 ft, their bases about 2 ft apart (they don't touch)
    for dx, dy in ((0.7, 0.7), (-0.7, 0.7), (0.7, -0.7), (-0.7, -0.7)):
        stems.append([[lv, dx * (1 + 0.15 * (lv - 4)), dy * (1 + 0.15 * (lv - 4)), 0.5, 0.9, 0.6, 0.0, 1.0, 40, 0.0]
                      for lv in np.arange(4.0, 20.0)])  # fmt: skip
    chains = [base, *stems]
    judged = [TK.judge(c, U, TK.TraceSettings()) for c in chains]
    R = np.array([r for c in chains for r in c])
    trees = TK.group(chains, judged, R, U, TK.TraceSettings())
    assert len(trees) == 1 and len(trees[0]["ground_stems"]) == 4


def _low_fork_tree(rng, cx=0.0, cy=0.0):
    """A 32 in trunk to 5 ft that divides into three leaning stems, as sparse as the real scans."""
    x, y, h = _trunk(rng, cx, cy, 1.3, 5.0, n=4000)
    xs, ys, hs = [x], [y], [h]
    for ang in (0.3, 2.4, 4.4):
        lean = (0.35 * np.cos(ang), 0.35 * np.sin(ang))
        sx, sy, sh = _trunk(rng, 0, 0, 0.45, 20.0, lean=lean, n=600)
        keep = sh > 5.0
        xs.append(cx + sx[keep] - lean[0] * 5 + 0.6 * np.cos(ang))
        ys.append(cy + sy[keep] - lean[1] * 5 + 0.6 * np.sin(ang))
        hs.append(sh[keep])
    return np.concatenate(xs), np.concatenate(ys), np.concatenate(hs)


def test_a_wide_trunk_that_divides_low_is_one_tree():
    """Fen, 0.7.4 with both scans: the big tree between the house and the barn still came out as four
    trunks and two crowns. On his points its trunk is plainly round from 1 to 5 ft, then divides; it was
    turned down as "shorter than 8 ft", and the stems above are too broken up to follow. A short, wide,
    round trunk from the ground that carries stems above it is one tree."""
    rng = np.random.default_rng(11)
    x, y, h = _low_fork_tree(rng)
    out = TK.trace(x, y, h, U)
    assert len(out["trees"]) == 1
    assert out["trees"][0]["dbh_in"] == pytest.approx(31, abs=4)


def test_a_rock_is_not_a_tree():
    """The same short, wide ring with nothing above it (a boulder, a stump, a post) is not a tree."""
    rng = np.random.default_rng(12)
    x, y, h = _trunk(rng, 0, 0, 1.3, 5.0, n=4000)
    out = TK.trace(x, y, h, U)
    assert out["trees"] == []
    assert "nothing above it (a stump, a rock or a post?)" in out["counts"]["not_trunks"]


def _stem(rng, x0, y0, x1, y1, h0, h1, r, n):
    t = rng.uniform(0, 1, n)
    a = rng.uniform(-np.pi, np.pi, n)
    return x0 + (x1 - x0) * t + r * np.cos(a), y0 + (y1 - y0) * t + r * np.sin(a), h0 + (h1 - h0) * t


def test_a_leader_walked_down_to_a_traced_trunk_is_its_top():
    """Fen, 0.7.4: the big tree's crown came out in pieces: its two leaders were each the airborne scan's
    own tree above one traced trunk. Walked down through the points from the top (each step to the lowest
    point near it), a leader lands on the trunk: it is that tree's top. A neighbour whose top walks down
    to its own trunk (not traced) keeps its tree."""
    from points_core import crowns3d as C3

    rng = np.random.default_rng(13)
    parts = [
        _stem(rng, 0, 0, 0, 0, 0.5, 6, 1.3, 3000),  # the trunk
        _stem(rng, 0.5, 0.5, 6, 8, 6, 55, 0.5, 4000),  # two leaders, leaning apart
        _stem(rng, -0.5, -0.5, -5, -9, 6, 50, 0.5, 4000),
        _stem(rng, 25, 0, 25, 0, 0.5, 45, 0.6, 4000),  # a neighbour on its own trunk
    ]
    X, Y, H = (np.concatenate([p[i] for p in parts]) for i in range(3))
    chains = [[[lv, 0.0, 0.0, 1.3] for lv in (1.0, 2.0, 3.0, 4.0, 5.0)]]
    kept = [dict(members=[0], x=0.0, y=0.0, dbh_in=31.0, tree_id=1)]
    records = [
        dict(tree_id=10, x=6.0, y=8.0, height=55.0),
        dict(tree_id=11, x=-5.0, y=-9.0, height=50.0),
        dict(tree_id=12, x=25.0, y=0.0, height=45.0),
    ]
    out = C3.tops_on_trunks(records, kept, chains, X, Y, H, U)
    assert set(out) == {10, 11}
    assert all(v[0]["tree_id"] == 1 for v in out.values())


def test_a_trunk_seen_in_pieces_between_leaves_is_stacked():
    """Fen's review, round 1 (trees 1054, 891, 899): small understory trunks he could plainly see were
    found as one to three rings at a time between the leaves, each piece turned down as "too few rings",
    and the neighbour's crown grew over them. The pieces stack into one stem; a trunk's own branches
    don't, and scattered rings that don't line up don't either."""
    st = TK.TraceSettings()
    big = _chain(0.0, r=0.6, levels=range(1, 21))
    pieces = [_chain(8.0, r=0.25, levels=lv) for lv in ([1, 2], [5], [7, 8], [12], [15, 16, 17])]
    branch = [_chain(0.9, r=0.2, levels=[10, 11])]  # beside the big trunk: its branch
    rng = np.random.default_rng(5)
    clutter = [
        [[float(lv), float(x), float(y), 0.15, 0.9, 0.6, 0.0, 0.3, 30, 0.0]]
        for lv, x, y in zip(rng.integers(1, 25, 40), rng.uniform(-15, 25, 40), rng.uniform(5, 30, 40))
    ]
    chains = [big] + pieces + branch + clutter
    judged = [TK.judge(c, U, st) for c in chains]
    assert judged[0]["trunk"] and not any(j["trunk"] or j["loose"] for j in judged[1:])
    stacks = TK.stack_pieces(chains, judged, U, st)
    assert len(stacks) == 1
    s = np.array(stacks[0])
    assert np.allclose(s[:, 1], 8.0) and list(s[:, 0]) == [1, 2, 5, 7, 8, 12, 15, 16, 17]
    j = TK.judge(stacks[0], U, st)
    assert j["trunk"] or j["loose"]


def test_a_tree_is_one_body():
    """Fen's review, round 1 (trees 709, 187, 179, 193): a tree came out as a crown and a blob 20 ft away.
    A tree keeps its largest piece; a stray piece goes to the tree it touches; one touching no tree stays."""
    from points_core import crowns3d as C3

    rng = np.random.default_rng(3)

    def blob(cx, cy, cz, r, n):
        return np.c_[rng.normal(cx, r, n), rng.normal(cy, r, n), rng.normal(cz, r / 2, n)]

    a_main, b_main = blob(0, 0, 40, 3, 3000), blob(20, 0, 40, 3, 3000)
    a_stray_on_b = blob(25, 0, 40, 1, 200)  # inside B's crown edge, labelled A
    a_far = blob(0, 60, 40, 1, 150)  # alone
    P = np.vstack([a_main, b_main, a_stray_on_b, a_far])
    lab = np.r_[np.full(3000, 1), np.full(3000, 2), np.full(200, 1), np.full(150, 1)]
    out = C3.one_body(P[:, 0], P[:, 1], P[:, 2], lab, U)
    assert (lab[:3000] == 1).mean() > 0.99 and (
        lab[3000:6000] == 2
    ).mean() > 0.99  # (a few stray outer points may move)
    assert (lab[6000:6200] == 2).all()
    assert (lab[6200:] == 1).all()
    assert out["pieces"] >= 1 and out["kept_apart"] >= 1


def test_a_well_traced_tree_is_kept_where_the_scan_saw_little_ground():
    """Fen's review round 2: 9 of the 14 traced trunks he marked had been dropped because the
    ground-based scan saw little ground there (under thick forest), though it saw their trunks in 23 to
    35 round slices; their area went to airborne-scan trees that lump several trees. A traced tree is
    judged by its own trunk."""
    from points_core import crowns3d as C3

    well = dict(x=0.0, y=0.0, usable_rings=23, loose=False)
    brief = dict(x=5.0, y=0.0, usable_rings=2, loose=False)
    kept, dropped = C3.keep_traced([well, brief], None)
    assert kept == [well] and dropped == [brief]
    assert 0 < well["conf"] <= 1


def test_a_small_stem_seen_briefly_is_kept_and_big_short_rings_are_not():
    """Fen's review round 4: short pieces 3 to 12 in thick, with 3+ round slices from near the ground,
    were trunks (8 of 9); bigger rings that short were mostly drawn round two stems or brush; pieces
    starting high were mostly branches."""
    st = TK.TraceSettings()
    big = _chain(0.0, r=0.6, levels=range(1, 21))
    small = _chain(10.0, r=0.3, levels=[2, 3, 4])  # 7 in, from 2 ft
    fat = _chain(20.0, r=0.9, levels=[2, 3, 4])  # 22 in: too big for so short a piece
    high = _chain(30.0, r=0.3, levels=[12, 13, 14])  # starts high: a branch
    near = _chain(1.0, r=0.3, levels=[2, 3, 4])  # beside the big trunk
    chains = [big, small, fat, high, near]
    judged = [TK.judge(c, U, st) for c in chains]
    assert TK.brief_stems(chains, judged, U, st) == [1]


def test_a_small_stem_seen_briefly_becomes_a_tree_with_its_measures():
    """The run stopped on a brief stem: it had no DBH to group by (the judging only measures longer
    stems). A brief stem carries its own measures and becomes a less sure tree."""
    rng = np.random.default_rng(8)
    xs, ys, hs = [], [], []
    for lv in (2.0, 3.0, 4.0):  # a 7 in stem seen at three heights only
        a = rng.uniform(-np.pi, np.pi, 300)
        xs.append(0.3 * np.cos(a))
        ys.append(0.3 * np.sin(a))
        hs.append(lv + rng.uniform(-0.2, 0.2, 300))
    x, y, h = np.concatenate(xs), np.concatenate(ys), np.concatenate(hs)
    x = np.r_[x, rng.normal(0, 2, 600)]  # and wood and leaves above it
    y = np.r_[y, rng.normal(0, 2, 600)]
    h = np.r_[h, rng.uniform(8, 20, 600)]
    out = TK.trace(x, y, h, U)
    assert out["counts"].get("brief", 0) >= 0  # the run must not stop
    for t in out["trees"]:
        assert t["dbh_in"] > 0


def test_rings_wider_than_the_trunk_below_do_not_count_toward_its_width():
    """Fen, rounds 4 to 6: rings got bigger, smaller and bigger again going up one trunk. A trunk only
    narrows going up (or divides); a ring much wider than the one below has taken in brush."""
    st = TK.TraceSettings()
    # height, x, y, radius (ft), fit: a 10 in trunk with two rings blown out by brush at 6 and 9 ft,
    # and a wide root flare at the bottom
    rs = np.array(
        [
            [1.0, 0, 0, 0.75, 0.9],
            [2.0, 0, 0, 0.5, 0.9],
            [3.0, 0, 0, 0.42, 0.9],
            [4.5, 0, 0, 0.42, 0.9],
            [6.0, 0, 0, 0.9, 0.6],
            [7.5, 0, 0, 0.41, 0.9],
            [9.0, 0, 0, 1.1, 0.5],
            [10.5, 0, 0, 0.40, 0.9],
        ]
    )
    keep = TK.taper_rings(rs, U, st)
    assert keep.tolist() == [True, True, True, True, False, True, False, True]


def test_a_roof_face_collapsed_to_a_point_is_left_out():
    """Farmhouse, 261213 (19 buildings): a roof face roofer made collapsed to one point after tidying, and the run
    crashed measuring its area ("array is 1-dimensional"). A face with no area is left out."""
    from points_core import roofs as RF
    from points_core.shells import _open_ring, _signed_area

    assert _signed_area(_open_ring([[1.0, 1.0], [1.0, 1.0], [1.0, 1.0]])) == 0.0
    assert _signed_area([]) == 0.0
    g = ogr.CreateGeometryFromWkt("POLYGON ((5 5, 5 5, 5 5, 5 5))")
    assert RF._face_record(g, np.array([0.0, 0.0, 10.0]), np.array([0.0, 0.0, 1.0])) == []
