"""NERO_GRIPPER_GAP (--gripper-gap): the two grippers may come close enough to hand a tube over, the rest of the arms
keep the clearance. Needs the .venv-nero environment and NERO_CELL (RoboCore's compiled cell of the lab)."""

from __future__ import annotations

import dataclasses
import math
import os
import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
try:
    import mujoco

    from nero_setup import ARMS, READY, limits_at
except ImportError:  # MuJoCo / mink missing
    mujoco = None
CELL = os.environ.get("NERO_CELL", "")


def facing(direction: float, at) -> tuple:
    """the gripper level at `at`, pointing along +y (direction 1) or -y, its fingers opening front and back"""
    z, x = np.array([0.0, direction, 0.0]), np.array([1.0, 0.0, 0.0])
    m = np.column_stack([x, np.cross(z, x), z])
    q = np.empty(4)
    mujoco.mju_mat2Quat(q, m.flatten())
    return (tuple(float(v) for v in at), (float(q[1]), float(q[2]), float(q[3]), float(q[0])))


@unittest.skipUnless(mujoco is not None and CELL, "needs MuJoCo, mink and NERO_CELL (RoboCore's compiled cell of the lab)")
class Handover(unittest.TestCase):
    def setUp(self):
        from nero_sim import SimNeroPair

        self.pair = SimNeroPair(ARMS, limits_at(10), Path(CELL))

    def walk(self, name, pose):
        """walked from ready in 1 cm / 3 deg steps, as a hand leads it"""
        p0, o0 = self.pair.fk(name, READY)
        p1, o1 = pose
        dot = abs(float(np.dot(o0, o1)))
        n = int(max(np.linalg.norm(np.subtract(p1, p0)) / 0.01, 2 * math.acos(min(1.0, dot)) / math.radians(3), 2))
        q, sign = list(READY), 1.0 if np.dot(o0, o1) >= 0 else -1.0
        for i in range(1, n + 1):
            t = i / n
            o = np.add(np.multiply(o0, 1 - t), np.multiply(o1, sign * t))
            q, ep, eo = self.pair.solve(name, (tuple(np.add(p0, t * np.subtract(p1, p0))), tuple(o / np.linalg.norm(o))), q)
        self.assertLess(ep, 0.004)
        self.assertLess(eo, 0.06)
        return q

    def test_the_grippers_may_meet_on_a_standing_tube_the_arms_still_keep_apart(self):
        # 2026-12-18 (simulation): the left holds a standing tube's body, the right takes its cap just above; 8 mm apart
        x, y, bottom = 0.35, 0.03, 0.24
        ql = self.walk("left", facing(-1.0, (x, y, bottom + 0.035)))
        qr = self.walk("right", facing(1.0, (x, y, bottom + 0.072)))
        q = {"left": ql + [0.13], "right": qr + [0.18]}
        between = lambda probs: [k for k in probs if "left" in k and "right" in k]  # noqa: E731
        self.assertTrue(between(self.pair.clearance_problems(q)), "the default should hold the grippers 1 cm apart")
        self.pair.lim = dataclasses.replace(self.pair.lim, gripper_gap=0.002)
        self.assertEqual(between(self.pair.clearance_problems(q)), [])
        # only the grippers: two links of the arms 5 mm apart are still a problem
        self.assertTrue(self.pair._judge(("left", "link6"), ("right", "link6"), 0.005))
        self.assertTrue(self.pair._judge(("left", "link7"), ("right", "tool/left_pad"), 0.005))
        self.assertFalse(self.pair._judge(("left", "tool/right_pad"), ("right", "tool/left_finger"), 0.005))


if __name__ == "__main__":
    unittest.main()
