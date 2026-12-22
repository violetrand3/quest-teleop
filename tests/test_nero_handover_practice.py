"""The handover exercise's places (practice.py HAND_ROUNDS, issue #16) can be met by the NERO arms, for both rounds:
the starting arm picks the bar by its own end on the desk (pointing down) and holds it up; the other arm, its gripper
turned sideways, takes the far end; then carries the bar to the target on its own side. Each arm is led there in small
steps as a hand leads it; every place within 1 cm (the grasp allows 3 cm; turned exactly sideways the left
arm settles 6-7 mm off anywhere, 2026-12-23), and no clearance problem (the grippers may come NERO_GRIPPER_GAP
close, as the station sets it). Needs the .venv-nero environment and NERO_CELL."""

from __future__ import annotations

import dataclasses
import math
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
try:
    import numpy as np
    import mujoco

    from nero_setup import ARMS, READY, limits_at
except ImportError:  # numpy / MuJoCo / mink missing
    np = None
import practice  # noqa: E402

CELL = os.environ.get("NERO_CELL", "")
LIFT = 0.14  # m: where the bar is held up for the handover
SET_DOWN = 0.12  # m: the carrying gripper's height over the target when it lets go


def sideways(direction: float) -> tuple:
    """the gripper level, pointing along +y (1) or -y (-1), its fingers opening up and down"""
    z, x = np.array([0.0, direction, 0.0]), np.array([1.0, 0.0, 0.0])
    m = np.column_stack([x, np.cross(z, x), z])
    q = np.empty(4)
    mujoco.mju_mat2Quat(q, m.flatten())
    return (float(q[1]), float(q[2]), float(q[3]), float(q[0]))


@unittest.skipUnless(np is not None and CELL, "needs MuJoCo, mink and NERO_CELL (RoboCore's compiled cell of the lab)")
class HandoverPlaces(unittest.TestCase):
    def setUp(self):
        from nero_sim import SimNeroPair

        self.pair = SimNeroPair(ARMS, dataclasses.replace(limits_at(7.5), gripper_gap=0.002), Path(CELL))

    def walk(self, name, p1, o1=None, q0=None, oc=1.0):
        q0 = list(READY) if q0 is None else q0
        p0, o0 = self.pair.fk(name, q0)
        o1 = o0 if o1 is None else o1
        dot = float(np.dot(o0, o1))
        n = int(max(np.linalg.norm(np.subtract(p1, p0)) / 0.01, 2 * math.acos(min(1.0, abs(dot))) / math.radians(3), 2))
        q, sign = list(q0), 1.0 if dot >= 0 else -1.0
        for i in range(1, n + 16):
            t = min(1.0, i / n)
            o = np.add(np.multiply(o0, 1 - t), np.multiply(o1, sign * t))
            q, ep, _ = self.pair.solve(name, (tuple(np.add(p0, t * np.subtract(p1, p0))), tuple(o / np.linalg.norm(o))), q,
                                       orientation_cost=oc)
        return q, ep

    def clear(self, qs):
        return self.pair.clearance_problems({n: list(q) + [0.3] for n, q in qs.items()})

    def test_both_rounds(self):
        start = {n: tuple(self.pair.fk(n, READY)[0]) for n in self.pair.names}
        mid = sum(p[1] for p in start.values()) / len(start)
        for r in practice.make("handover", start, mid).rounds:
            with self.subTest(handover=f"{r.arm} to {r.other}"):
                s = 1.0 if start[r.arm][1] > mid else -1.0  # the starting arm's side
                x, by = r.block
                qa, e = self.walk(r.arm, (x, by + s * 0.07, practice.BAR_W / 2), oc=0.3)  # its own end, on the desk
                self.assertLess(e, 0.01, f"picking: {e * 1000:.1f} mm")
                self.assertEqual(self.clear({r.arm: qa, r.other: READY}), {})
                qa, e = self.walk(r.arm, (x, by + s * 0.05, LIFT), q0=qa, oc=0.3)  # held up
                self.assertLess(e, 0.01, f"holding it up: {e * 1000:.1f} mm")
                far = by - s * 0.02 - s * 0.075  # the bar's middle, then its far end
                qb, e = self.walk(r.other, (x, far, LIFT), sideways(s))
                self.assertLess(e, 0.01, f"taking the far end: {e * 1000:.1f} mm")
                self.assertEqual(self.clear({r.arm: qa, r.other: qb}), {})
                qb, e = self.walk(r.other, (r.zone[0], r.zone[1] - s * 0.075, SET_DOWN), sideways(s), q0=qb)
                self.assertLess(e, 0.01, f"over the target: {e * 1000:.1f} mm")
                self.assertEqual(self.clear({r.arm: READY, r.other: qb}), {})


if __name__ == "__main__":
    unittest.main()
