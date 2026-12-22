"""Small synthetic checks of the processor-only splat renderer (no data needed)."""

import unittest

import numpy as np

from points_engine.scan.compare_splats import colour_match
from points_engine.scan.splat_render import C0, Splats, quat_to_rot, render, sh_colour


def one_splat(pos, colour, size=0.05, opacity=0.99):
    sh = np.zeros((1, 1, 3), np.float32)
    sh[0, 0] = (np.asarray(colour) - 0.5) / C0
    return Splats(np.array([pos], float), np.eye(3)[None] * size**2, np.array([opacity]), sh)


class TestSplatRender(unittest.TestCase):
    cam = dict(fx=100.0, fy=100.0, cx=32.0, cy=24.0, W=64, H=48)

    def test_splat_lands_where_projected(self):
        s = one_splat((0.2, -0.1, 2.0), (1.0, 0.0, 0.0))
        img, T = render(s, np.eye(3), np.zeros(3), **self.cam)
        v, u = np.unravel_index(np.argmax(img[..., 0]), img.shape[:2])
        self.assertAlmostEqual(u + 0.5, 32 + 100 * 0.2 / 2.0, delta=1.0)
        self.assertAlmostEqual(v + 0.5, 24 - 100 * 0.1 / 2.0, delta=1.0)
        self.assertGreater(img[v, u, 0], 0.9)
        self.assertLess(T[0, 0], 1.0 + 1e-6)
        self.assertAlmostEqual(float(T[0, 0]), 1.0, places=5)  # corner untouched

    def test_behind_camera_not_drawn(self):
        s = one_splat((0, 0, -2.0), (1, 1, 1))
        img, T = render(s, np.eye(3), np.zeros(3), background=(0, 0, 1), **self.cam)
        self.assertTrue(np.allclose(img[..., 2], 1) and np.allclose(T, 1))

    def test_front_splat_hides_back_splat(self):
        a, b = one_splat((0, 0, 2.0), (1, 0, 0), 0.2), one_splat((0, 0, 4.0), (0, 1, 0), 0.4)
        s = Splats(
            np.r_[b.means, a.means], np.r_[b.cov, a.cov], np.r_[b.opacity, a.opacity], np.r_[b.sh, a.sh]
        )  # back one listed first: order must come from depth
        img, _ = render(s, np.eye(3), np.zeros(3), **self.cam)
        self.assertGreater(img[24, 32, 0], 0.9)
        self.assertLess(img[24, 32, 1], 0.1)

    def test_moving_camera_equals_moving_splats(self):
        rng = np.random.default_rng(1)
        s = one_splat((0.1, 0.0, 3.0), (0.2, 0.6, 0.9), 0.1)
        Rs = quat_to_rot(rng.normal(size=(1, 4)))[0]
        ts = np.array([-0.1, 0.05, 2.5]) - Rs @ s.means[0]  # moved splat ends up in view
        moved = Splats(s.means @ Rs.T + ts, Rs @ s.cov @ Rs.T, s.opacity, s.sh)
        R, t = np.eye(3), np.zeros(3)
        # camera sees `moved` in the world; the same view of `s` uses camera R Rs, R ts + t
        a, _ = render(moved, R, t, **self.cam)
        b, _ = render(s, R @ Rs, R @ ts + t, **self.cam)
        self.assertGreater(a.max(), 0.5)  # not trivially two empty pictures
        self.assertTrue(np.allclose(a, b, atol=1e-4))

    def test_sh_degree0_colour(self):
        sh = np.zeros((1, 1, 3), np.float32)
        sh[0, 0] = (0.25 - 0.5) / C0
        c = sh_colour(sh, np.array([[0, 0, 1.0]], np.float32))
        self.assertTrue(np.allclose(c, 0.25, atol=1e-5))

    def test_colour_match_removes_gain_and_offset(self):
        rng = np.random.default_rng(0)
        gt = rng.uniform(20, 230, size=(10, 10, 3))
        im = (gt - 10) / 1.2
        m = np.ones((10, 10), bool)
        self.assertTrue(np.allclose(colour_match(im, gt, m), gt, atol=1e-6))


if __name__ == "__main__":
    unittest.main()
