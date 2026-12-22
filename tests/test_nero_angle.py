"""The angle exercise's targets (practice.py, issue #15) can be met by the NERO arms: each arm, led from its ready
pose in small steps as a hand leads it, reaches every target's place, pointing and wrist turn (either way round),
inside its joint limits and without a clearance problem. Needs the .venv-nero environment and NERO_CELL."""

from __future__ import annotations

import math
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
try:
    import numpy as np
    import mujoco  # noqa: F401

    from nero_setup import ARMS, READY, limits_at
except ImportError:  # numpy / MuJoCo / mink missing
    np = None
import practice  # noqa: E402

CELL = os.environ.get("NERO_CELL", "")


@unittest.skipUnless(np is not None and CELL, "needs MuJoCo, mink and NERO_CELL (RoboCore's compiled cell of the lab)")
class AngleTargets(unittest.TestCase):
    def setUp(self):
        from nero_sim import SimNeroPair

        self.pair = SimNeroPair(ARMS, limits_at(7.5), Path(CELL))

    def walk(self, name, pose):
        p0, o0 = self.pair.fk(name, READY)
        p1, o1 = pose
        dot = float(np.dot(o0, o1))
        n = int(max(np.linalg.norm(np.subtract(p1, p0)) / 0.01, 2 * math.acos(min(1.0, abs(dot))) / math.radians(3), 2))
        q, sign = list(READY), 1.0 if dot >= 0 else -1.0
        for i in range(1, n + 1):
            t = i / n
            o = np.add(np.multiply(o0, 1 - t), np.multiply(o1, sign * t))
            q, ep, eo = self.pair.solve(name, (tuple(np.add(p0, t * np.subtract(p1, p0))), tuple(o / np.linalg.norm(o))), q)
        return q, ep, eo

    def test_every_target_is_reachable(self):
        start = {n: tuple(self.pair.fk(n, READY)[0]) for n in self.pair.names}
        ex = practice.make("angle", start, sum(p[1] for p in start.values()) / len(start))
        for t in ex.targets:
            best = None
            for jaw in (t.jaw, tuple(-v for v in t.jaw)):  # the fingers are alike: either way round counts
                q, ep, eo = self.walk(t.arm, (t.p, practice.frame_q(t.approach, jaw)))
                if best is None or ep + eo * 0.05 < best[1] + best[2] * 0.05:
                    best = (q, ep, eo)
            q, ep, eo = best
            with self.subTest(arm=t.arm, target=t.p):
                self.assertLess(ep, 0.004, f"{ep * 1000:.1f} mm off")
                self.assertLess(math.degrees(eo), 3.0, f"{math.degrees(eo):.1f} deg off")
                other = next(n for n in self.pair.names if n != t.arm)
                self.assertEqual(self.pair.clearance_problems({t.arm: q + [1.0], other: list(READY) + [1.0]}), {})
                margin = self.pair.lim.joint_margin
                for v, (lo, hi) in zip(q, self.pair.ranges):
                    self.assertTrue(lo + margin - 1e-6 <= v <= hi - margin + 1e-6)


if __name__ == "__main__":
    unittest.main()
