"""Rules from Fen's tree review, round 7 (261219)."""

import numpy as np
from sites import wkt_6590

from points_core import crowns3d as C3
from points_core.units import crs_units

U = crs_units(wkt_6590())


def _blob(rng, x, y, h, r, n=4000):
    p = rng.normal(0, r / 2, (n, 3))
    return np.c_[x + p[:, 0], y + p[:, 1], h + p[:, 2] * 0.6]


def _stem(x, y, top, r=0.5):
    """A traced trunk: rings (level, x, y, radius) from 1 ft up to top."""
    return [(float(h), x, y, r) for h in range(1, int(top) + 1)]


def test_a_trunk_carries_on_to_its_own_crown_across_a_gap():
    """Woodland 1127: a 14 in trunk "ended" at 27 ft under an 84 ft canopy; the neighbour, whose points still joined,
    had its crown."""
    rng = np.random.default_rng(1)
    a, b = _stem(0.0, 0.0, 25), _stem(18.0, 0.0, 40)

    def trunk(c):
        return np.array([(x, y, h) for h, x, y, _r in c for _ in range(6)]) + rng.normal(0, 0.15, (len(c) * 6, 3))

    crown_a, crown_b = _blob(rng, 0, 0, 60, 14), _blob(rng, 18, 0, 60, 14)
    P = np.vstack(
        [trunk(a), trunk(b), trunk(_stem(18.0, 0.0, 58)), crown_a, crown_b]
    )  # (b's trunk shows all the way)
    X, Y, H = P.T
    H = np.maximum(H, 0.1)
    seeds = np.array([(x, y, h, t) for t, c in ((1, a), (2, b)) for h, x, y, _r in c])
    reach = {1: (25.0, np.zeros((1, 2)), True), 2: (25.0, np.array([[18.0, 0.0]]), True)}
    over = C3.canopy_over(X, Y, H, U)
    axes = [(t, C3.carried_on(c, 14.0, over(x, 0.0), U)) for t, c, x in ((1, a, 0.0), (2, b, 18.0))]
    assert axes[0][1][-1][2] > 45  # up into the canopy, not through it
    mine = np.hypot(X, Y) < 7
    high = H > 50

    def share(**k):
        lab = C3.grow(X, Y, H, seeds, reach, U, (-40, -40, 60, 40), **k)
        C3.whole_trees(X, Y, H, lab, U, k.get("axes") or ())
        return np.mean(lab[mine & high] == 1)

    assert share(hops=()) < 0.1 and share(axes=axes) > 0.9


def test_a_thin_stem_isnt_carried_up_into_the_tall_canopy_over_it():
    up = C3.carried_on(_stem(0.0, 0.0, 12, 0.15), 3.5, 90.0, U)
    assert up and up[-1][2] < 26  # 85 times its trunk


def test_cars_by_a_tree_are_not_the_tree():
    X, Y, H = np.array([0.4, 9.0, 9.0, 1.5]), np.zeros(4), np.array([3.0, 4.0, 30.0, 6.0])
    lab = np.array([1, 1, 1, 1])
    assert C3.low_by_the_trunk(X, Y, H, lab, {1: _stem(0.0, 0.0, 20)}, U) == 1
    assert lab.tolist() == [1, 0, 1, 1]
    lab = np.array([5, 5, 5, 5])  # an airborne scan's tree: no trunk is known, so nothing low is its own
    C3.low_by_the_trunk(X, Y, H, lab, {}, U, others=[5])
    assert lab.tolist() == [0, 0, 5, 0]


def test_closed_canopy_is_shared_out_by_trunk_size():
    """Fen, 261219: "imagine drawing a circle around each trunk and weighting its size based on the trunk DBH"."""
    rng = np.random.default_rng(2)
    X, Y, H = rng.uniform(-30, 50, 40000), rng.uniform(-30, 30, 40000), rng.uniform(25, 60, 40000)
    lab = np.where(rng.random(40000) < 0.5, 1, 2)  # hopelessly mixed
    way = lambda x, top=60: [(x, 0.0, float(h)) for h in range(1, top)]  # noqa: E731
    trunks = [(1, 20.0, way(0.0)), (2, 10.0, way(20.0)), (3, 3.0, way(8.0))]
    C3.share_by_trunks(X, Y, H, lab, trunks, U)
    n = {t: int((lab == t).sum()) for t in (0, 1, 2, 3)}
    assert n[1] > 1.5 * n[2] > 0 and n[3] == 0  # the sapling, 3 in thick, doesn't reach a canopy over 25 ft
    between = (np.abs(Y) < 2) & (X > 0) & (X < 20)
    edge = X[between & (lab == 1)].max()
    assert 11.5 < edge < 13.5  # 15 ft of circle against 9: five eighths of the way
    assert (lab[X > 46] == 0).all()  # out of every circle's reach


def test_a_tree_standing_free_keeps_the_crown_its_points_show():
    rng = np.random.default_rng(3)
    P = [np.c_[rng.uniform(a, a + 20, 4000), rng.uniform(0, 20, 4000)] for a in (0, 20, 100)]
    X, Y = np.vstack(P).T
    assert C3.in_closed_canopy(X, Y, np.full(len(X), 40.0), np.repeat([1, 2, 3], 4000), [1, 2, 3], U) == set()
    ring = [
        np.c_[rng.uniform(a, a + 20, 4000), rng.uniform(b, b + 20, 4000)] for a in (0, 20, 40) for b in (0, 20, 40)
    ]
    X, Y = np.vstack(ring).T
    assert C3.in_closed_canopy(X, Y, np.full(len(X), 40.0), np.repeat(range(1, 10), 4000), [5], U) == {5}


def test_a_stretch_of_power_line_is_not_a_tree():
    rng = np.random.default_rng(4)
    wire = np.c_[rng.uniform(-20, 20, 400), rng.normal(0, 0.3, 400), rng.normal(22, 0.3, 400)]
    tree = np.c_[60 + rng.normal(0, 5, 900), rng.normal(0, 4, 900), rng.uniform(4, 30, 900)]
    X, Y, H = np.vstack([wire, tree]).T
    lab = np.repeat([1, 2], [400, 900])
    records = [
        {"tree_id": 1, "x": 0.0, "y": 0.0, "height": 22.5},
        {"tree_id": 2, "x": 60.0, "y": 0.0, "height": 30.0},
    ]
    assert C3.wires(X, Y, H, lab, records, U) == {1}
