"""The NERO IK's posture pull (nero_sim.POSTURE_STEP, ELBOW_PULL_STEP) from an elbow that has drifted far from the ready pose.

On 2026-12-25 the left arm's elbow drifted during teleop to joint 1 at -72 deg and joint 3 at 91 deg. With the posture
task aimed straight at ready, every IK answer from there swung joint 3 by ~87 deg in one step; joint_step refused each
one and the arm held for good. Needs MuJoCo, mink and NERO_CELL (RoboCore's compiled cell of the lab); skipped without."""

from __future__ import annotations

import math
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
CELL = os.environ.get("NERO_CELL", "")
try:
    import mink  # noqa: F401
    import mujoco  # noqa: F401
except ImportError:
    mujoco = None

STUCK = [-1.2523, 0.1369, 1.5958, 1.7956, -0.178, -0.067, 1.2035]  # the left arm's joints when it was stuck (rad)
# The left arm over the tray after the bin, still twisted (demo 12 of nerorec_20261224-224306, 60 s; rad): joints 1
# and 3 at -64 and +109 deg, where a fresh reach to the same tool pose has them near 0 (issue #163)
TWISTED = [-1.12109, 0.38594, 1.90246, 1.52225, 0.12772, 0.23489, 1.47031]


@unittest.skipUnless(mujoco is not None and CELL, "needs MuJoCo, mink and NERO_CELL (RoboCore's compiled cell of the lab)")
class DriftedElbowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from nero_setup import ARMS
        from nero_sim import SimNeroPair
        from yam_setup import Limits

        cls.lim = Limits()
        cls.pair = SimNeroPair(ARMS, cls.lim, Path(CELL))

    def step(self, q, target):
        from yam_limits import joint_step

        q_ik, e_pos, _ = self.pair.solve("left", target, q)
        return joint_step(q, q_ik, self.pair.joint_ranges("left"), self.lim), e_pos

    def test_a_small_hand_move_from_the_drifted_elbow_is_followed(self):
        p, r = self.pair.fk("left", STUCK)
        target, q = ((p[0] + 0.01, p[1], p[2]), r), list(STUCK)
        for k in range(5):  # 0.1 s: the elbow far from ready is pulled back harder (#163), the gripper still follows
            js, _ = self.step(q, target)
            self.assertIsNotNone(js.q, js.refused)
            q = list(js.q)
        self.assertLess(math.dist(self.pair.fk("left", q)[0], target[0]), 0.003)

    def test_the_elbow_comes_back_toward_ready_while_following_without_a_refused_step(self):
        from nero_setup import READY

        q = list(STUCK)
        p0, r0 = self.pair.fk("left", q)
        biggest, errs = 0.0, []
        for k in range(250):  # 5 s: the hand moves 3 cm sideways and back, slowly
            y = 0.03 * math.sin(k * 0.02 * 2 * math.pi / 5.0)
            target = ((p0[0], p0[1] + y, p0[2]), r0)
            js, _ = self.step(q, target)
            self.assertIsNotNone(js.q, f"step {k}: {js.refused}")
            biggest = max(biggest, max(abs(b - a) for a, b in zip(q, js.q)))
            q = list(js.q)
            errs.append(math.dist(self.pair.fk("left", q)[0], target[0]))
        self.assertLess(biggest, self.lim.joint_flip)
        self.assertLess(abs(q[2] - READY[2]), abs(STUCK[2] - READY[2]) - math.radians(10), "joint 3 did not come back")
        self.assertLess(max(errs[25:]), 0.01, "the gripper did not follow the hand")

    def test_from_ready_a_hand_move_is_followed_as_before(self):
        from nero_setup import READY

        q = list(READY)
        p0, r0 = self.pair.fk("left", q)
        for k in range(100):
            target = ((p0[0], p0[1] - 0.001 * (k + 1), p0[2]), r0)  # 10 cm in 2 s
            js, e_pos = self.step(q, target)
            self.assertIsNotNone(js.q, f"step {k}: {js.refused}")
            q = list(js.q)
        self.assertLess(math.dist(self.pair.fk("left", q)[0], target[0]), 0.005)
        self.assertLess(max(abs(a - b) for a, b in zip(q, READY)), math.radians(30))

    def test_the_elbow_pull_grows_only_past_15_deg_from_ready(self):  # issue #163
        import nero_sim
        from nero_setup import READY

        j = self.pair.dadr["left"]
        cost = lambda q: [round(float(self.pair._posture_cost("left", q)[j[i]]), 4) for i in (0, 1, 2)]  # noqa: E731
        base, pull = nero_sim.POSTURE_COST, nero_sim.ELBOW_PULL_COST
        self.assertEqual(cost(list(READY)), [base] * 3)
        near = list(READY)
        near[2] += math.radians(14)  # near ready: as before
        self.assertEqual(cost(near), [base] * 3)
        near[2] = READY[2] + math.radians(25)  # halfway up the ramp: joints 1 and 3 only
        self.assertEqual(cost(near), [round(base + (pull - base) / 2, 4), base, round(base + (pull - base) / 2, 4)])
        self.assertEqual(cost(TWISTED), [pull, base, pull])

    def test_a_twisted_elbow_never_jumps_and_the_gripper_stays_while_the_hand_holds_still(self):  # issue #163
        q = list(TWISTED)
        target = self.pair.fk("left", q)
        for k in range(250):  # 5 s, the hand still
            js, _ = self.step(q, target)
            self.assertIsNotNone(js.q, f"step {k}: {js.refused}")
            self.assertLess(max(abs(b - a) for a, b in zip(q, js.q)), math.radians(1.0))
            q = list(js.q)
        self.assertLess(math.dist(self.pair.fk("left", q)[0], target[0]), 0.005, "the gripper moved")


    def test_elbow_twisted_shows_past_40_deg_and_goes_under_35(self):  # issue #164
        p, deg = self.pair, math.radians
        q = lambda j1, j3: [deg(j1), 0.2, deg(j3), 1.4, 0, 0, 1.2]  # noqa: E731
        self.assertIsNone(p.elbow_twist("right", q(-30, 100)))  # joint 1 only 30 deg round
        self.assertIsNone(p.elbow_twist("right", q(60, 100)))  # the same way round: not twisted
        self.assertAlmostEqual(p.elbow_twist("right", q(-64, 109)), 64.0, places=3)
        self.assertAlmostEqual(p.elbow_twist("right", q(-38, 109)), 38.0, places=3)  # still showing, under 40
        self.assertIsNone(p.elbow_twist("right", q(-34, 109)))  # gone under 35
        self.assertIsNone(p.elbow_twist("right", q(-38, 109)))  # and not back until past 40


if __name__ == "__main__":
    unittest.main()
