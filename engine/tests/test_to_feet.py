import tempfile
import unittest
from pathlib import Path

import numpy as np

from points_engine.scan.to_feet import FT_PER_M, read_header, scale_ply


def write_ply(path, rec, faces=b""):
    names = {"<f4": "float", "<f8": "double", "|u1": "uchar"}
    props = "".join(f"property {names[rec.dtype[n].str]} {n}\n" for n in rec.dtype.names)
    face = "element face 1\nproperty list uchar uint vertex_indices\n" if faces else ""
    head = f"ply\nformat binary_little_endian 1.0\nelement vertex {len(rec)}\n{props}{face}end_header\n"
    path.write_bytes(head.encode() + rec.tobytes() + faces)


class ToFeet(unittest.TestCase):
    def test_mesh_positions_scaled_faces_kept(self):
        rec = np.zeros(3, dtype=[("x", "<f8"), ("y", "<f8"), ("z", "<f8"), ("red", "u1")])
        rec["x"] = [0, 1, 0]
        rec["y"] = [0, 0, 1]
        rec["red"] = [10, 20, 30]
        faces = bytes([3]) + np.array([0, 1, 2], "<u4").tobytes()
        with tempfile.TemporaryDirectory() as d:
            src, dst = Path(d, "m.ply"), Path(d, "m_ft.ply")
            write_ply(src, rec, faces)
            scale_ply(src, dst)
            head, n, dt = read_header(dst)
            v = np.fromfile(dst, dtype=dt, count=n, offset=len(head))
            self.assertAlmostEqual(v["x"][1], 3.28084, places=5)
            self.assertEqual(list(v["red"]), [10, 20, 30])
            self.assertTrue(dst.read_bytes().endswith(faces))

    def test_splat_size_and_move(self):
        names = ["x", "y", "z", "scale_0", "scale_1", "scale_2", "rot_0", "rot_1", "rot_2", "rot_3"]
        rec = np.zeros(1, dtype=[(n, "<f4") for n in names])
        rec["x"] = 1.0
        rec["rot_0"] = 1.0  # identity rotation (w first)
        rec["scale_0"] = np.log(0.1)
        turn = np.eye(4)
        turn[:3, :3] = [[0, -1, 0], [1, 0, 0], [0, 0, 1]]  # 90 deg about z
        turn[:3, 3] = [0, 0, 2]
        with tempfile.TemporaryDirectory() as d:
            src, dst = Path(d, "s.ply"), Path(d, "s_ft.ply")
            write_ply(src, rec)
            scale_ply(src, dst, splat=True, move=turn)
            head, n, dt = read_header(dst)
            v = np.fromfile(dst, dtype=dt, count=n, offset=len(head))
        np.testing.assert_allclose([v["x"][0], v["y"][0], v["z"][0]], [0, FT_PER_M, 2 * FT_PER_M], atol=1e-5)
        self.assertAlmostEqual(float(np.exp(v["scale_0"][0])), 0.1 * FT_PER_M, places=5)
        self.assertAlmostEqual(abs(float(v["rot_0"][0])), np.cos(np.pi / 4), places=5)
        self.assertAlmostEqual(abs(float(v["rot_3"][0])), np.sin(np.pi / 4), places=5)


if __name__ == "__main__":
    unittest.main()
