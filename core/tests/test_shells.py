"""Building shells (shells.py): walls, roof faces and outline, on made-up points (US survey feet)."""

from __future__ import annotations

import numpy as np
import pytest
from sites import wkt_6590

from points_core import shells as S
from points_core.units import crs_units

UNITS = crs_units(wkt_6590())
GROUND = 900.0


def ground(xy):
    return np.full(len(xy), GROUND)


def _house(
    seen_sides=(0, 1, 2, 3), angle=30.0, w=40.0, d=30.0, eave=10.0, ridge=18.0, overhang=2.0, tree=True, seed=3
):
    """A gable house turned by `angle`, its walls (with a window) seen on `seen_sides` (0 = front, then
    counter-clockwise), the roof seen from the air (and partly from the ground), ground all round but not
    inside, and a round tree beside it. Returns (scan, state, rotate)."""
    rng = np.random.default_rng(seed)
    a = np.radians(angle)
    rot = np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]])

    def place(u, v):
        p = np.c_[u, v] @ rot.T
        return p[:, 0] + 1_000_000.0, p[:, 1] + 100_000.0

    def roof_z(u, v):
        return GROUND + ridge - (ridge - eave) * np.abs(v) / (d / 2)

    # ground around (not inside the walls)
    u, v = rng.uniform(-60, 60, 120_000), rng.uniform(-60, 60, 120_000)
    out = (np.abs(u) > w / 2) | (np.abs(v) > d / 2)
    gx, gy = place(u[out], v[out])
    scan = [(gx, gy, np.full(out.sum(), GROUND) + rng.normal(0, 0.03, out.sum()))]
    # walls: outer faces, 0.5 to the eaves, a window 4 ft wide from 3 to 7 ft on each
    sides = [
        ((-w / 2, -d / 2), (w / 2, -d / 2)),
        ((w / 2, -d / 2), (w / 2, d / 2)),
        ((w / 2, d / 2), (-w / 2, d / 2)),
        ((-w / 2, d / 2), (-w / 2, -d / 2)),
    ]
    for k in seen_sides:
        (u0, v0), (u1, v1) = sides[k]
        n = 25_000
        t = rng.uniform(0, 1, n)
        z = rng.uniform(0.3, eave, n)
        L = np.hypot(u1 - u0, v1 - v0)
        window = (np.abs(t * L - L / 2) < 2) & (z > 3) & (z < 7)
        t, z = t[~window], z[~window]
        uu, vv = u0 + (u1 - u0) * t, v0 + (v1 - v0) * t
        px, py = place(uu + rng.normal(0, 0.02, len(t)), vv + rng.normal(0, 0.02, len(t)))
        scan.append((px, py, GROUND + z))
    # the roof from the ground (the near half of each slope)
    u, v = (
        rng.uniform(-w / 2 - overhang, w / 2 + overhang, 30_000),
        rng.uniform(-d / 2 - overhang, d / 2 + overhang, 30_000),
    )
    px, py = place(u, v)
    scan.append((px, py, roof_z(u, v) + rng.normal(0, 0.03, len(u))))
    # airborne scan: sparse, roof one return, ground elsewhere
    u, v = rng.uniform(-60, 60, 20_000), rng.uniform(-60, 60, 20_000)
    on_roof = (np.abs(u) <= w / 2 + overhang) & (np.abs(v) <= d / 2 + overhang)
    z = np.where(on_roof, roof_z(u, v), GROUND) + rng.normal(0, 0.1, len(u))
    sx, sy = place(u, v)
    sret, snum = np.ones(len(u)), np.ones(len(u))
    if tree:  # a round crown beside the house (several returns): not a roof
        tu, tv, r, top = w / 2 + 18, 0.0, 10.0, 40.0
        k = 8000
        ang, rad = rng.uniform(0, 2 * np.pi, k), r * np.sqrt(rng.random(k))
        cu, cv = tu + rad * np.cos(ang), tv + rad * np.sin(ang)
        cz = GROUND + top * np.sqrt(1 - (rad / r) ** 2) * rng.uniform(0.85, 1.0, k)
        cx, cy = place(cu, cv)
        scan.append((cx, cy, cz))
        sx, sy, z = np.r_[sx, cx[:3000]], np.r_[sy, cy[:3000]], np.r_[z, cz[:3000]]
        sret, snum = np.r_[sret, np.ones(3000)], np.r_[snum, np.full(3000, 3.0)]
    x, y, zz = (np.concatenate([p[i] for p in scan]) for i in range(3))
    scan_d = {"X": x, "Y": y, "Z": zz, "HeightAboveGround": zz - GROUND}
    state_d = {
        "X": sx,
        "Y": sy,
        "Z": z,
        "HeightAboveGround": z - GROUND,
        "ReturnNumber": sret,
        "NumberOfReturns": snum,
    }

    def to_local(px, py):
        p = np.c_[np.asarray(px) - 1_000_000.0, np.asarray(py) - 100_000.0] @ rot
        return p[:, 0], p[:, 1]

    return scan_d, state_d, to_local


def _check_rectangle(sh, to_local, w, d, tol):
    xs, ys = to_local([p[0] for p in sh.outline], [p[1] for p in sh.outline])
    assert np.abs(xs).max() == pytest.approx(w / 2, abs=tol)
    assert np.abs(ys).max() == pytest.approx(d / 2, abs=tol)
    assert abs(S._signed_area(np.c_[xs, ys][:-1])) == pytest.approx(w * d, rel=0.05)


def test_a_house_seen_all_round_gets_its_walls_from_the_scan():
    scan, state, to_local = _house()
    sh = S.find_shell(1, None, scan, state, ground, UNITS)
    assert sh is not None
    assert sh.outline_from == "walls"
    _check_rectangle(sh, to_local, 40, 30, 0.4)
    assert len(sh.walls) == 4
    assert all(w["seen"] > 0.7 for w in sh.walls)
    assert all(w["base_z"] == pytest.approx(GROUND) for w in sh.walls)
    for w in sh.walls:  # long walls carry the eaves; gable ends rise to the ridge
        assert w["top_z"] == pytest.approx(GROUND + 10, abs=0.8)
        assert w["peak_z"] in (pytest.approx(GROUND + 10, abs=0.8), pytest.approx(GROUND + 18, abs=0.6))
    assert sh.overhang == pytest.approx(2.0, abs=0.5)
    assert len(sh.roofs) == 2
    assert all(r["slope"] == pytest.approx(np.degrees(np.arctan(8 / 15)), abs=1.5) for r in sh.roofs)
    assert sh.roof_z == pytest.approx(GROUND + 18, abs=0.5)
    # the tree beside it is not a roof, and walls go round counter-clockwise (the building on the left)
    for r in sh.roofs:
        xs, _ys = to_local([p[0] for p in r["ring"]], [p[1] for p in r["ring"]])
        assert xs.max() < 20 + 2 + 1.5
    pts = np.array([w["p"] for w in sh.walls])
    assert S._signed_area(pts) > 0


def test_a_house_seen_on_two_sides_takes_the_rest_from_its_roof():
    """Fen's barn: the scan walked two sides; the others come from the roof less its overhang."""
    scan, state, to_local = _house(seen_sides=(0, 3), tree=False)
    sh = S.find_shell(1, None, scan, state, ground, UNITS)
    assert sh is not None
    _check_rectangle(sh, to_local, 40, 30, 0.8)
    seen = [w for w in sh.walls if w["seen"] > 0.5]
    assert len(seen) == 2
    assert len(sh.walls) == 4


def test_without_a_ground_scan_the_roof_alone_gives_the_shell():
    _scan, state, to_local = _house(tree=False)
    sh = S.find_shell(1, None, None, state, ground, UNITS)
    assert sh is not None and sh.outline_from == "roof"
    _check_rectangle(sh, to_local, 40, 30, 1.5)  # roof less an assumed 1.5 ft overhang (it is 2)
    assert len(sh.roofs) == 2
    assert all(w["seen"] == 0 for w in sh.walls)


def test_the_regularised_outline_is_square_and_has_no_small_jogs():
    rng = np.random.default_rng(0)
    # a 30 × 20 rectangle at 30°, its edges noisy (as a gridded outline is)
    t = np.linspace(0, 1, 60, endpoint=False)
    sq = np.r_[
        np.c_[t * 30, 0 * t], np.c_[30 + 0 * t, t * 20], np.c_[30 - t * 30, 20 + 0 * t], np.c_[0 * t, 20 - t * 20]
    ]
    sq = sq + rng.normal(0, 0.25, sq.shape)
    a = np.radians(30)
    ring = sq @ np.array([[np.cos(a), np.sin(a)], [-np.sin(a), np.cos(a)]])
    out, _ = S.regularise_ring(ring, [30.0], [], 1.0, 0, join=1.0)
    out = S._open_ring(out)
    assert len(out) == 4
    e = np.diff(np.vstack([out, out[:1]]), axis=0)
    ang = np.degrees(np.arctan2(e[:, 1], e[:, 0])) % 90
    assert np.allclose(ang, 30, atol=0.01)
