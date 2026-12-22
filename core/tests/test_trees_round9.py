"""Rules from Fen's tree review, round 9 (261220): what was marked "not a tree" or "missed" in round 8 and again."""

import numpy as np
from osgeo import ogr
from sites import wkt_6590

from points_core import crowns3d as C3
from points_core.grids import Grid, GridSpec
from points_core.trees import Trees, join_narrow
from points_core.units import crs_units

U = crs_units(wkt_6590())
SPEC = GridSpec(0.0, 0.0, 1.0, 200, 200, wkt_6590())


def grid(v=np.nan):
    return Grid(SPEC, np.full(SPEC.shape, v, float))


def traced(tid, x, y, top, dbh_in, conf=0.8):
    return dict(x=x, y=y, dbh_in=dbh_in, conf=conf, ground_stems=[tid]), [
        (1.0, x, y, 0.3),
        (top, x, y, 0.3),
    ]


def judge(*trees, state_top=None, buildings=None):
    kept, chains = [], {}
    for t, c in trees:  # (traced trees have no number yet: they are told by their place in the list)
        kept.append(t)
        chains[t["ground_stems"][0]] = c
    return {kept[i]["ground_stems"][0]: why for i, why in C3.not_trees(kept, chains, state_top, buildings, U).items()}


def test_a_thick_short_trunk_with_nothing_over_it_isnt_a_tree():
    """Woodland 787: a "36 in trunk" traced 6 ft up in brush, 27 ft "tall" from the canopy shared to it."""
    top = grid(1.0)
    top.values[150:, 150:] = 70.0  # a real tree's canopy
    got = judge(traced(1, 50, 150, 6, 36), traced(2, 160, 40, 6, 36), state_top=top)
    assert set(got) == {1} and "stub" in got[1]
    assert not judge(traced(1, 50, 150, 6, 36), state_top=grid())  # no airborne points there: not judged


def test_short_unsure_trees_and_trunks_in_buildings_arent_counted():
    """Woodland 788 and 789 (9 and 10 ft, confidence 0); Farmhouse 171, part of a house."""
    b = grid(0.0)
    b.values[90:110, 90:110] = 4
    got = judge(
        traced(1, 20, 20, 9, 8, conf=0.0),
        traced(2, 40, 40, 30, 10, conf=0.0),  # (tall enough)
        traced(3, 100, 100, 25, 10, conf=0.38),
        traced(4, 101, 99, 60, 20, conf=0.9),  # (sure: a tree by a wall whose outline took it in)
        state_top=grid(1.0),
        buildings=b,
    )
    assert got == {1: "short and unsure", 3: "it stands in a building"}


def test_one_tree_cut_into_narrow_trees_is_joined():
    """Farmhouse 40 to 48: five "trees" 52 to 60 ft tall, 9 to 11 ft wide, within 10 ft of each other.
    (Their widths here are made up.)"""

    def disc(x, y, r):
        return bytes(ogr.CreateGeometryFromWkt(f"POINT ({x} {y})").Buffer(r).ExportToWkb())

    ids = grid(0.0)
    recs, crowns = [], {}
    for tid, x, w, h in ((1, 50, 16, 52), (2, 58, 9, 59), (3, 44, 10, 59), (9, 150, 30, 60), (10, 120, 8, 55)):
        recs.append(dict(tree_id=tid, x=float(x), y=50.0, height=float(h), canopy_width=float(w), method="canopy"))
        crowns[tid] = disc(x, 50, w / 2)
        ids.values[45:55, int(x) - 2 : int(x) + 2] = tid
    trs = Trees(recs, crowns, [], ids, Grid(SPEC, ids.values.copy()))
    assert join_narrow(trs, U) == 2
    assert sorted(r["tree_id"] for r in trs.records) == [1, 9, 10]  # (10 is narrow, but alone)
    one = next(r for r in trs.records if r["tree_id"] == 1)
    assert one["height"] == 59 and one["canopy_width"] > 16
    assert set(np.unique(trs.ids.values)) == {0, 1, 9, 10} and set(trs.crowns) == {1, 9, 10}


def test_a_pole_with_its_wires_isnt_a_tree():
    """Farmhouse 182 ("power lines and pole, again"): its "crown" was wires."""
    rng = np.random.default_rng(3)
    wires = [np.c_[np.linspace(-60, 60, 3000), np.full(3000, dy), np.full(3000, 30.0)] for dy in (-7.0, 0.0, 7.0)]
    crown = rng.normal(0, 8, (9000, 3)) + [200, 0, 40]
    P = np.vstack([*wires, np.c_[np.zeros(300), np.zeros(300), np.linspace(1, 35, 300)], crown])
    P += rng.normal(0, 0.05, P.shape)
    lab = np.r_[np.full(9300, 1), np.full(9000, 2)]
    assert C3.strung(P[:, 0], P[:, 1], P[:, 2], lab, [1, 2], U) == {1}
