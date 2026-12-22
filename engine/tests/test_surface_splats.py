import unittest

import numpy as np
from scipy.spatial.transform import Rotation

from points_engine.scan.surface_splats import quats_z_to


class TestSurfaceSplats(unittest.TestCase):
    def test_quaternion_turns_z_onto_normal(self):
        rng = np.random.default_rng(0)
        n = rng.normal(size=(200, 3))
        n = np.vstack([n, [[0, 0, 1], [0, 0, -1], [1, 0, 0]]])
        n /= np.linalg.norm(n, axis=1, keepdims=True)
        q = quats_z_to(n)  # w x y z
        R = Rotation.from_quat(np.c_[q[:, 1:], q[:, 0]])  # scipy wants x y z w
        np.testing.assert_allclose(R.apply([0, 0, 1]), n, atol=1e-6)

    def test_oval_axes_follow_stripes(self):
        from points_engine.scan.surface_splats import oval_axes, quats_from_axes

        x, y = np.meshgrid(np.arange(0, 2, 0.01), np.arange(0, 1, 0.10))  # stripes along x
        xyz = np.c_[x.ravel(), y.ravel(), np.zeros(x.size)]
        nrm = np.tile([0.0, 0.0, 1.0], (len(xyz), 1))
        e1, e2, n, along, gap = oval_axes(xyz, nrm, chunk=500)
        mid = (xyz[:, 0] > 0.2) & (xyz[:, 0] < 1.8) & (xyz[:, 1] > 0.15) & (xyz[:, 1] < 0.85)
        self.assertGreater(np.abs(e1[mid, 0]).min(), 0.99)  # along the stripe
        np.testing.assert_allclose(np.median(gap[mid]), 0.10, atol=0.005)
        self.assertLess(np.median(along[mid]), 0.03)
        q = quats_from_axes(e1, e2, n)  # a proper rotation
        R = Rotation.from_quat(np.c_[q[:, 1:], q[:, 0]])
        np.testing.assert_allclose(R.apply([0, 0, 1]), n, atol=1e-6)


if __name__ == "__main__":
    unittest.main()
