"""A trunk only narrows going up (Fen, rounds 4 to 6 and 261222: "starts off at 13 in then up to 18 then back to
15 ... that breaks a rule"). Made-up trunks of known width."""

import numpy as np
from sites import wkt_6590

from points_core import climb, taper
from points_core import trunks as TK
from points_core.units import crs_units

U = crs_units(wkt_6590())


def trunk(dbh_in, seen=0.5, noise_ft=0.04, brush=0.0, seed=1, top=20, lean=0.0):
    """Points on a trunk seen from one side: x, y, height. It narrows 1.1% a foot; brush stands against it."""
    rng = np.random.default_rng(seed)
    out = []
    for lv in range(1, top + 1):
        r = dbh_in / 24 * (1 - 0.011 * (lv - 4.5))
        a = rng.uniform(-np.pi, np.pi, 160) * seen
        d = r + rng.normal(0, noise_ft, 160)
        p = np.c_[d * np.cos(a), d * np.sin(a)]
        if brush and rng.random() < 0.6:
            c = rng.uniform(-1.5, 1.5)
            p = np.r_[p, (r + 0.3) * np.array([np.cos(c), np.sin(c)]) + rng.normal(0, 0.25, (int(160 * brush), 2))]
        out.append(np.c_[p[:, 0] + lean * lv, p[:, 1], lv + rng.uniform(-0.2, 0.2, len(p))])
    return np.vstack(out)


def near_of(P):
    def near(lv, x, y, reach):
        q = P[(np.abs(P[:, 2] - lv) <= 0.25) & (np.hypot(P[:, 0] - x, P[:, 1] - y) < reach)]
        return q[:, 0], q[:, 1]

    return near


def ring(lv, r, x=0.0, y=0.0):
    return [float(lv), x, y, r, 0.8, 0.5, 0.0, 2 * r, 100, 0.0]


def never_wider(rings):
    r = np.array([q[3] for q in rings])
    return bool((np.diff(r) <= 1e-9).all())


def test_a_trunk_that_goes_13_18_15_is_measured_again_and_never_widens():
    """Fen's trunk: 13.6 in at 6 ft, 18.6 at 10, 15.1 at 15, 16.7 at 24. The scan holds a 15 in trunk."""
    P = trunk(15, seen=0.45, brush=0.3, top=24)
    was = {6: 13.6, 8: 13.4, 10: 18.6, 12: 19.1, 13: 23.9, 15: 15.1, 17: 17.7, 20: 14.0, 24: 16.7}
    rings = [ring(lv, w / 24) for lv, w in was.items()]
    assert taper.widens(rings)
    new, how = taper.hold(rings, near_of(P), U)
    assert how == "measured" and never_wider(new) and len(new) >= 7
    for q in new:
        true = 15 * (1 - 0.011 * (q[0] - 4.5))
        assert abs(q[3] * 24 - true) < 1.8, (q[0], q[3] * 24, true)
        assert np.hypot(q[1], q[2]) < 0.2  # and centred on the trunk


def test_a_trunk_that_keeps_the_rule_is_left_alone():
    rings = [ring(lv, 0.6 - 0.01 * lv) for lv in range(1, 12)]
    new, how = taper.hold(rings, near_of(np.zeros((0, 3))), U)
    assert how == "kept" and new == rings


def test_where_too_little_shows_the_rings_own_widths_are_evened_and_it_says_so():
    rings = [ring(lv, r) for lv, r in ((2, 0.3), (3, 0.5), (4, 0.4), (5, 0.2))]
    new, how = taper.hold(rings, near_of(np.zeros((0, 3))), U)
    assert how == "evened" and never_wider(new)
    assert [round(q[3], 2) for q in new] == [0.4, 0.4, 0.4, 0.2]


def test_rings_that_go_on_swelling_are_a_red_flag():
    assert taper.swells([ring(lv, 0.4 + 0.05 * lv) for lv in range(1, 12)])
    assert not taper.swells([ring(lv, r) for lv, r in ((1, 0.6), (2, 0.5), (3, 0.62), (4, 0.5), (5, 0.55), (6, 0.5))])


def test_every_trunk_of_a_run_keeps_the_rule_and_its_dbh_is_near_the_truth():
    P = [trunk(d, seen=0.6, brush=0.25, seed=i, lean=0.03) for i, d in enumerate((9, 14, 22))]
    for i, p in enumerate(P):
        p[:, 0] += 30 * i
    x, y, h = np.vstack(P).T
    out = TK.trace(x, y, h, U)
    assert len(out["trees"]) == 3
    for t in out["trees"]:
        for m in t["members"]:
            assert never_wider(out["chains"][m])
        true = (9, 14, 22)[round(t["x"] / 30)]
        assert abs(t["dbh_in"] - true) < 0.12 * true, (t["dbh_in"], true)
    w = out["counts"]["widths"]
    assert w["kept"] + w["measured"] + w["evened"] == sum(len(t["members"]) for t in out["trees"])


def test_following_a_trunk_on_up_never_widens_it_either():
    P = trunk(14, seen=1.0, top=30)
    own = [ring(lv, 14 / 24 * (1 - 0.011 * (lv - 4.5))) for lv in range(2, 13)]

    def near(x, y, lv, reach, half):
        q = P[(np.abs(P[:, 2] - lv) <= half) & (np.hypot(P[:, 0] - x, P[:, 1] - y) < reach)]
        return q[:, 0], q[:, 1]

    more = climb.climb(own, near, U)
    assert more and more[-1][0] > 24
    assert never_wider([[q[0], 0, 0, q[3]] for q in [*own, *more]])
