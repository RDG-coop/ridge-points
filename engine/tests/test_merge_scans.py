import unittest

import numpy as np

from points_engine.scan.merge_scans import coarse, combine, rot2


def walls(rng):
    """Top view of a few walls of different lengths (an L-shaped house, a shed, a fence)."""
    segs = [
        ((0, 0), (14, 0)),
        ((14, 0), (14, 9)),
        ((14, 9), (6, 9)),
        ((6, 9), (6, 5)),
        ((6, 5), (0, 5)),
        ((0, 5), (0, 0)),
        ((22, 3), (26, 3)),
        ((26, 3), (26, 7)),
        ((-6, -4), (-6, 12)),
    ]
    pts = []
    for (x0, y0), (x1, y1) in segs:
        t = rng.random(int(np.hypot(x1 - x0, y1 - y0) * 40))
        pts.append(np.c_[x0 + t * (x1 - x0), y0 + t * (y1 - y0)])
    return np.vstack(pts) + rng.normal(0, 0.01, (sum(len(p) for p in pts), 2))


class Coarse(unittest.TestCase):
    def test_recovers_turn_and_shift(self):
        rng = np.random.default_rng(1)
        dst = walls(rng)
        yaw, shift = np.radians(73.0), np.array([5.3, -8.1])
        src = (dst - shift) @ rot2(-yaw).T  # src is dst moved; coarse must undo it
        src = src[rng.random(len(src)) < 0.7]  # partly overlapping, different sampling
        T, ratio, _ = coarse(src, dst)
        back = src @ T[:2, :2].T + T[:2, 3]
        self.assertLess(np.median(np.linalg.norm(back - (src @ rot2(yaw).T + shift), axis=1)), 0.3)
        self.assertGreater(ratio, 1.25)


class Combine(unittest.TestCase):
    def test_densest_scan_wins_each_cell(self):
        a = np.zeros((10, 3)) + [0.01, 0.01, 0.01]  # 10 points in one cell
        b = np.zeros((3, 3)) + [0.012, 0.01, 0.01]  # 3 in the same cell
        c = np.array([[1.0, 1.0, 1.0]])  # b also has a point elsewhere
        rgb = lambda n, v: np.full((n, 3), v, np.uint8)
        nrm = lambda n: np.zeros((n, 3), np.float32)
        P, col, _, sid, st = combine([(a, rgb(10, 1), nrm(10)), (np.vstack([b, c]), rgb(4, 2), nrm(4))])
        self.assertEqual(st["kept_per_scan"], [10, 1])
        self.assertEqual(st["cells_seen_by_several_scans"], 1)


if __name__ == "__main__":
    unittest.main()


class LevelICP(unittest.TestCase):
    def test_recovers_turn_and_shift_without_tilting(self):
        from points_engine.scan.merge_scans import icp_level, apply

        rng = np.random.default_rng(2)
        # a box room: floor and four walls, with normals
        n = 4000
        pts, nrm = [], []
        for axis, val, normal in (
            (2, 0.0, (0, 0, 1)),
            (0, 0.0, (1, 0, 0)),
            (0, 8.0, (-1, 0, 0)),
            (1, 0.0, (0, 1, 0)),
            (1, 6.0, (0, -1, 0)),
        ):
            P = rng.random((n, 3)) * [8, 6, 3]
            P[:, axis] = val
            pts.append(P)
            nrm.append(np.tile(normal, (n, 1)))
        D, DN = np.vstack(pts), np.vstack(nrm).astype(float)
        T = np.eye(4)
        T[:2, :2] = rot2(np.radians(3.0))
        T[:3, 3] = [0.3, -0.2, 0.05]
        S = apply(np.linalg.inv(T), D)  # D moved; icp_level must find T
        R = icp_level(S, D, DN, np.eye(4), dist=1.0, iters=60)
        self.assertLess(np.abs(apply(R, S) - D).max(), 1e-3)
        self.assertAlmostEqual(R[2, 2], 1.0, places=9)  # no tilt


class TiesAndPlanar(unittest.TestCase):
    def test_fit_level_from_two_pairs(self):
        from points_engine.scan.merge_scans import fit_level, apply

        T = np.eye(4)
        T[:2, :2] = rot2(np.radians(-37.0))
        T[:3, 3] = [12.0, -4.0, 1.5]
        S = np.array([[0.0, 0, 0], [10.0, 3, 1]])
        R = fit_level(S, apply(T, S))
        np.testing.assert_allclose(R, T, atol=1e-9)

    def test_planar_walls_drop_scatter(self):
        from points_engine.scan.merge_scans import planar_walls

        rng = np.random.default_rng(3)
        wall = np.c_[rng.random(5000) * 10, np.zeros(5000), rng.random(5000) * 3]
        tree = rng.normal([5, 8, 2], 1.0, (5000, 3))
        P = np.vstack([wall, tree])
        N = np.vstack([np.tile([0, 1.0, 0], (5000, 1)), np.tile([1.0, 0, 0], (5000, 1))])
        kept = planar_walls(P, N)
        self.assertGreater((np.abs(kept[:, 1]) < 0.01).mean(), 0.9)  # nearly all from the wall


class FrameRoundTrip(unittest.TestCase):
    def test_local_feet_round_trip(self):
        from points_engine.scan.gis_export import Frame

        f = Frame.__new__(Frame)
        f.placed = False
        P = np.array([[1.0, 2.0, 3.0]])
        np.testing.assert_allclose(f.to_local(f.out(P)), P)


def _wall(p0, p1, h=3.0, step=0.05, inward=None):
    """Points and normals of a vertical wall from p0 to p1 (2D), height h."""
    p0, p1 = np.asarray(p0, float), np.asarray(p1, float)
    L = np.linalg.norm(p1 - p0)
    u = (p1 - p0) / L
    t, z = np.meshgrid(np.arange(0, L, step), np.arange(0, h, step))
    xy = p0 + np.outer(t.ravel(), u)
    P = np.c_[xy, z.ravel()]
    n = np.array([-u[1], u[0], 0.0])
    return P, np.tile(n, (len(P), 1))


def _ground(lo, hi, step=0.25):
    x, y = np.meshgrid(np.arange(lo[0], hi[0], step), np.arange(lo[1], hi[1], step))
    P = np.c_[x.ravel(), y.ravel(), np.zeros(x.size)]
    return P, np.tile([0.0, 0.0, 1.0], (len(P), 1))


def _cat(*parts):
    return np.vstack([p[0] for p in parts]), np.vstack([p[1] for p in parts])


class SharedWalls(unittest.TestCase):
    """Tier 2b: a scan that shares only one building corner with the other."""

    def _house(self):  # a 12 x 8 m house with a 4 x 3 m wing
        return [
            _wall((0, 0), (12, 0)),
            _wall((12, 0), (12, 8)),
            _wall((12, 8), (0, 8)),
            _wall((0, 8), (0, 0)),
            _wall((12, 2), (16, 2)),
            _wall((16, 2), (16, 5)),
            _wall((16, 5), (12, 5)),
        ]

    def test_places_from_one_shared_corner(self):
        from points_engine.scan import merge_walls as MW

        rng = np.random.default_rng(0)
        # ground only where each scan could see it: a scan that saw open ground next to a wall
        # would have seen the wall too (the free-space check relies on that)
        dst = _cat(*self._house(), _ground((-10, -6), (28, 20)))
        # the other scan: only the house's south-east corner (two walls, partly), plus a barn
        # of its own that the first scan never saw, and its own ground
        seen = [_wall((5, 0), (12, 0)), _wall((12, 0), (12, 2)), _wall((12, 2), (16, 2)), _wall((16, 2), (16, 5))]
        barn = [
            _wall((30, -20), (45, -20)),
            _wall((45, -20), (45, -8)),
            _wall((45, -8), (30, -8)),
            _wall((30, -8), (30, -20)),
        ]
        src_true = _cat(*seen, *barn, _ground((5, -25), (50, -0.5)), _ground((16.5, -0.5), (50, 6)))
        yaw, t = np.radians(37.0), np.array([-20.0, 11.0])
        R = rot2(yaw)
        # src expressed in its own frame: true = R @ own + t  ->  own = R.T @ (true - t)
        P = src_true[0].copy()
        P[:, :2] = (P[:, :2] - t) @ R
        N = src_true[1].copy()
        N[:, :2] = N[:, :2] @ R
        P = P + rng.normal(0, 0.005, P.shape)
        ok, T, info = MW.place(P, N, dst[0], dst[1])
        self.assertTrue(ok, info.get("checks"))
        got = np.degrees(np.arctan2(T[1, 0], T[0, 0]))
        self.assertAlmostEqual((got - 37.0 + 180) % 360 - 180, 0.0, delta=0.3)
        np.testing.assert_allclose(T[:2, 3], t, atol=0.08)

    def test_refuses_a_single_shared_wall(self):
        from points_engine.scan import merge_walls as MW

        dst = _cat(*self._house(), _ground((-10, -6), (28, 20)))
        # only part of one long wall is shared: the shift along it is free -> refuse
        src = _cat(
            _wall((2, 0), (10, 0)), _wall((40, 30), (55, 30)), _wall((55, 30), (55, 40)), _ground((0, -5), (60, 45))
        )
        ok, T, info = MW.place(src[0], src[1], dst[0], dst[1])
        self.assertFalse(ok)


class OwnPoints(unittest.TestCase):
    """Fen 261219 (Woodland): House and Barn each had transform points; the merge used only the anchor's."""

    @staticmethod
    def place(yaw, shift, up, **more):
        D = np.eye(4)
        D[:2, :2] = rot2(np.radians(yaw))
        D[:3, 3] = [*shift, up]
        base = {"source": "ties", "correction_utm": D.tolist(), "local_origin_utm": [0.0, 0.0, 0.0]}
        return {**base, "utm_epsg": 32618, "heights_are_elevations": True, **more}

    def test_a_scan_goes_where_its_own_points_put_it(self):
        from points_engine.scan.merge_scans import apply, by_own_points
        from points_engine.scan.common import local_to_utm

        a, b = self.place(40, (691200, 4748900), 290), self.place(-70, (691260, 4748950), 288)
        b["local_origin_utm"] = [5.0, -3.0, 1.0]
        P = np.array([[0.0, 0, 0], [10, 2, 1], [-4, 8, 3]])
        got = local_to_utm(apply(by_own_points(b, a), P), a)
        np.testing.assert_allclose(got, local_to_utm(P, b), atol=1e-6)

    def test_never_without_its_own_points_or_a_known_height(self):
        from points_engine.scan.merge_scans import by_own_points

        a = self.place(0, (0, 0), 0)
        self.assertIsNone(by_own_points(self.place(0, (0, 0), 0, heights_are_elevations=False), a))
        self.assertIsNone(by_own_points(self.place(0, (0, 0), 0, source="gnss"), a))
        self.assertIsNone(by_own_points(self.place(0, (0, 0), 0, utm_epsg=32619), a))

    def test_a_runaway_raystudio_path_is_refused(self):
        from points_engine.scan.place_ties import path_problem

        self.assertEqual(path_problem({"residual_m_median": 0.36}), "")  # Woodland's house
        self.assertIn("272 m from ours", path_problem({"residual_m_median": 272.3}))  # its barn

    def test_the_site_reads_each_scans_points_as_they_were_picked(self):
        import tempfile

        from points_engine.site import Site

        with tempfile.TemporaryDirectory() as tmp:
            site = Site(tmp, [], 6590, ties={"House": "h", "Barn": "b"}, ties_local=["Barn"], say=lambda *_a: None)
        self.assertEqual(
            [("local" if n in site.ties_local else site.s_frame) for n in site.ties], ["raystudio", "local"]
        )
