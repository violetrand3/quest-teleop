"""The regrip exercise's targets (practice.py REGRIP_OFFSETS, issue #17) can be met by the NERO arms one after the
other, each arm led from its ready pose in small steps as a hand leads it, its gripper kept about as it starts
(pointing down): each within 1 cm and without a clearance problem. Needs the .venv-nero environment and NERO_CELL."""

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
class RegripTargets(unittest.TestCase):
    def test_one_after_the_other(self):
        from nero_sim import SimNeroPair

        pair = SimNeroPair(ARMS, limits_at(7.5), Path(CELL))
        start = {n: tuple(pair.fk(n, READY)[0]) for n in pair.names}
        ex = practice.make("regrip", start, sum(p[1] for p in start.values()) / len(start))
        q = {n: list(READY) for n in pair.names}
        for t in ex.targets:
            p0, o0 = pair.fk(t.arm, q[t.arm])
            n = int(max(math.dist(p0, t.p) / 0.01, 2))
            for i in range(1, n + 16):
                s = min(1.0, i / n)
                q[t.arm], ep, _ = pair.solve(t.arm, (tuple(np.add(p0, s * np.subtract(t.p, p0))), o0), q[t.arm], orientation_cost=0.3)
            other = next(a for a in pair.names if a != t.arm)
            with self.subTest(arm=t.arm, target=t.p):
                self.assertLess(ep, 0.01, f"{ep * 1000:.1f} mm")
                self.assertEqual(pair.clearance_problems({t.arm: q[t.arm] + [1.0], other: list(READY) + [1.0]}), {})


if __name__ == "__main__":
    unittest.main()
