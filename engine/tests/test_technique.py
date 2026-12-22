"""How a recording was walked, against the field guide: made-up walks whose faults are known."""

import unittest

import numpy as np

from points_engine.scan import technique as T


def walk(minutes=4.0, still=8.0, back=True, spin=False):
    """(t, gyro, acc, path times, path): out along a line and (back) home again, turning at the far end in a curve."""
    t = np.arange(0, minutes * 60, 0.01)
    gyro, acc = np.zeros((len(t), 3)), np.tile([0.0, 0.0, 9.81], (len(t), 1))
    gyro[t > still, 0] = 0.4  # the sway of walking
    pace = 0.9
    s = np.clip(t - still, 0, None) * pace
    far = s[-1] / 2
    x = np.where(s < far, s, 2 * far - s) if back else s
    y = np.where(s < far, 0.0, 1.0) if back else np.zeros(len(t))
    if spin:
        on = (t > 60) & (t < 65)
        gyro[on, 2] = np.radians(60)
        x[t > 60] = np.where(t[t > 60] < 65, x[t > 60][0], x[t > 60] - 4.5)
    return t, gyro, acc, t, np.c_[x, y, np.zeros(len(t))]


def verdicts(**kw):
    t, g, a, pt, p = walk(**kw)
    return {c["key"]: c["verdict"] for c in T.judge(t, g, a, "this scan as built", pt, p)["checks"]}


class Technique(unittest.TestCase):
    def test_a_walk_as_the_guide_asks(self):
        self.assertEqual(set(verdicts().values()), {"good"})

    def test_each_fault_is_named(self):
        self.assertEqual(verdicts(still=1.0)["still"], "differs")
        one_way = verdicts(back=False, minutes=20)
        self.assertEqual({k for k, v in one_way.items() if v == "differs"}, {"length", "end", "returns"})
        self.assertEqual(verdicts(spin=True)["spin"], "differs")

    def test_without_a_path_it_says_it_cannot_tell(self):
        t, g, a, _pt, _p = walk()
        got = T.judge(t, g, a, None, None, None, "no walking path in the recording yet")
        cant = [c for c in got["checks"] if c["verdict"] == "can't tell"]
        self.assertEqual({c["key"] for c in cant}, {"spin", "end", "returns", "pace"})
        self.assertTrue(all("no walking path" in c["text"] for c in cant))

    def test_every_difference_says_what_to_do(self):
        t, g, a, pt, p = walk(back=False, minutes=20, still=0)
        for c in T.judge(t, g, a, "GPS", pt, p)["checks"]:
            self.assertEqual(bool(c["advice"]), c["verdict"] == "differs", c)


if __name__ == "__main__":
    unittest.main()
