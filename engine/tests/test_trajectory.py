"""Synthetic check of the gyro-led odometry: a scanner turning on the spot in a box room."""

import unittest

import numpy as np
from scipy.spatial.transform import Rotation

from points_engine.scan.trajectory import run_odometry


def room_points(rng, n=20000):
    """Walls of a 12 x 8 x 4 m room around the origin, plus a few boxes for structure."""
    pts = []
    for axis, val in [(0, -6), (0, 6), (1, -4), (1, 4)]:
        p = rng.uniform([-6, -4, -1.5], [6, 4, 2.5], size=(n // 4, 3))
        p[:, axis] = val
        pts.append(p)
    for c in [(3, 2, 0), (-4, -2, 0.5), (2, -3, 1)]:
        p = rng.uniform(-0.5, 0.5, size=(800, 3)) + c
        pts.append(p)
    return np.vstack(pts)


class TestGyroLed(unittest.TestCase):
    def test_turn_on_the_spot(self):
        rng = np.random.default_rng(0)
        world = room_points(rng)
        sweeps, rate, yaw_rate = 40, 0.1, np.radians(30)  # 120 deg in 4 s
        xyz, t, starts, stamps = [], [], [], []
        for i in range(sweeps):
            starts.append(sum(len(a) for a in xyz))
            stamps.append(i * rate)
            tp = i * rate + np.sort(rng.uniform(0, rate, 4000))  # each point at its own time
            Rw = Rotation.from_euler("z", yaw_rate * tp[:, None])
            pts = Rw.inv().apply(world[rng.choice(len(world), 4000, replace=False)])
            xyz.append(pts.astype(np.float32))
            t.append(tp)
        lidar = {
            "xyz": np.vstack(xyz),
            "t": np.concatenate(t),
            "sweep_start": np.array(starts),
            "sweep_stamp": np.array(stamps),
        }
        ti = np.arange(0, sweeps * rate + 0.2, 0.005)
        imu = np.c_[ti, np.zeros_like(ti), np.zeros_like(ti), np.full_like(ti, yaw_rate)]
        for share in (1.0, 0.3):
            _, poses = run_odometry(lidar, 0.5, 30.0, 0.5, imu, share)
            yaw = np.degrees(Rotation.from_matrix(poses[-1, :3, :3]).as_euler("xyz")[2])
            moved = np.linalg.norm(poses[-1, :3, 3])
            self.assertAlmostEqual(yaw, np.degrees(yaw_rate * (sweeps - 1) * rate), delta=2.0, msg=f"share {share}")
            self.assertLess(moved, 0.2, msg=f"share {share}")



class Indoors(unittest.TestCase):
    def test_a_scan_of_rooms_is_told_from_one_outdoors(self):
        from points_engine.scan.trajectory import indoors

        rng = np.random.default_rng(1)
        n, sweeps = 400_000, 400
        way = rng.normal(size=(n, 3))
        way /= np.linalg.norm(way, axis=1, keepdims=True)
        base = {"t": np.linspace(0, 40, n), "sweep_start": np.arange(0, n, n // sweeps)}
        self.assertTrue(indoors({**base, "xyz": way * rng.uniform(0.5, 5, (n, 1))})[0])
        self.assertFalse(indoors({**base, "xyz": way * rng.uniform(0.5, 30, (n, 1))})[0])


if __name__ == "__main__":
    unittest.main()
