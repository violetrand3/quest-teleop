"""The NERO's last link stays inside the lab helper's hard box (nero_setup.WRIST_BOX, yam_control._wrist_worse): the arm
slides along the box's side instead of being stopped with a fault (five sessions, 2026-12-14 to 17). Needs MuJoCo, mink
and NERO_CELL (RoboCore's compiled cell of the lab); skipped without them."""

from __future__ import annotations

import json
import math
import os
import random
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from nero_setup import ARMS, READY, REAL_SPEEDS, WRIST_BOX, limits_at  # noqa: E402

CELL = os.environ.get("NERO_CELL", "")
REAL_JSON = Path(os.environ.get("NERO_REAL_JSON", "~/shamir-teleop/places/nero_lab/real.json")).expanduser()
try:
    import mink  # noqa: F401
    import mujoco  # noqa: F401
except ImportError:
    mujoco = None
STOPPED_RIGHT = [math.radians(v) for v in (-4.9, -17.9, 20.2, 73.3, -10.5, 25.3, 73.2)]  # where the helper stopped them, 2026-12-17
STOPPED_LEFT = [math.radians(v) for v in (-2.9, 22.7, 1.3, 30.9, 1.7, -10.1, 84.3)]


class Numbers(unittest.TestCase):
    @unittest.skipUnless(REAL_JSON.is_file(), "needs the lab's real.json")
    def test_the_box_is_the_helpers(self):
        arms = json.loads(REAL_JSON.read_text())["arms"]
        for n, box in WRIST_BOX.items():
            self.assertEqual([list(v) for v in box], arms[n]["link7_box"], n)


@unittest.skipUnless(mujoco is not None and CELL, "needs MuJoCo, mink and NERO_CELL (RoboCore's compiled cell of the lab)")
class WristBox(unittest.TestCase):
    def rig(self, speed=10, **start):
        from nero_sim import SimNeroPair
        from yam_control import BimanualControl

        lim = limits_at(speed)
        pair = SimNeroPair(ARMS, lim, Path(CELL))
        for n in pair.names:
            pair.place(n, list(start.get(n, READY)) + [1.0])
        c = BimanualControl(pair, ARMS, lim)
        for n in pair.names:
            c.engage(n)
        return pair, c

    def go(self, pair, c, arm, goal, steps):
        """-> (the furthest the last link got out of the helper's box, everything the arm's reports said)"""
        from yam_control import Request

        out, said = 0.0, []
        for _ in range(steps):
            tool = pair.fk(arm, c.q[arm][:7])  # a hand that never runs far ahead, as the operator's
            d = [g - t for g, t in zip(goal[0], tool[0])]
            size = math.sqrt(sum(x * x for x in d))
            k = min(1.0, 0.03 / size) if size > 1e-9 else 1.0
            r = c.tick({arm: Request((tuple(t + k * x for t, x in zip(tool[0], d)), goal[1]))})
            self.assertEqual(c.fault, "")
            out = max(out, pair.wrist_push(arm, c.q[arm][:7])[0])
            said += r[arm].notes
        return out, said

    def test_the_model_knows_where_the_helper_stopped_the_arm(self):
        pair, _ = self.rig()
        self.assertAlmostEqual(pair.wrist_push("right", STOPPED_RIGHT)[0], 0.012, delta=0.003)
        self.assertEqual(pair.wrist_push("right", READY)[0], 0.0)

    def test_going_up_it_stops_short_slides_sideways_and_comes_down(self):
        for speed in REAL_SPEEDS:
            for arm in ("left", "right"):
                with self.subTest(speed=speed, arm=arm):
                    pair, c = self.rig(speed)
                    (x, y, z), q = pair.fk(arm, READY)
                    n = int(0.3 / limits_at(speed).tool_speed / 0.02) + 100
                    out, said = self.go(pair, c, arm, ((x, y, z + 0.30), q), n)
                    self.assertLess(out, 1e-3)
                    self.assertTrue(any("too high: lower the hand" in s for s in said), set(said))
                    top = pair.fk(arm, c.q[arm][:7])[0]
                    self.assertGreater(top[2], z + 0.03)
                    tools = []  # the hand stays too high: the arm stands, it does not shake
                    for _ in range(100):
                        self.go(pair, c, arm, ((x, y, z + 0.30), q), 1)
                        tools.append(pair.fk(arm, c.q[arm][:7])[0])
                    self.assertLess(max(math.dist(a, b) for a, b in zip(tools, tools[1:])), 0.001)
                    self.assertLess(max(math.dist(a, tools[0]) for a in tools), 0.005)
                    top = tools[-1]
                    side = 0.10 if arm == "right" else -0.10  # toward the middle, the hand still too high
                    out, _ = self.go(pair, c, arm, ((x, y + side, z + 0.30), q), n)
                    self.assertLess(out, 1e-3)
                    self.assertGreater(abs(pair.fk(arm, c.q[arm][:7])[0][1] - top[1]), 0.05)
                    out, _ = self.go(pair, c, arm, ((x, y, z), q), n)
                    self.assertLess(out, 1e-3)
                    self.assertLess(math.dist(pair.fk(arm, c.q[arm][:7])[0], (x, y, z)), 0.01)

    def test_an_arm_already_out_may_only_come_back(self):
        pair, c = self.rig(right=STOPPED_RIGHT)
        (x, y, z), q = pair.fk("right", STOPPED_RIGHT)
        start = pair.wrist_push("right", STOPPED_RIGHT)[0]
        out, _ = self.go(pair, c, "right", ((x, y, z + 0.1), q), 100)
        self.assertLess(out, start + 1e-3)
        self.go(pair, c, "right", ((x, y, z - 0.10), q), 200)
        self.assertEqual(pair.wrist_push("right", c.q["right"][:7])[0], 0.0)

    def test_the_way_back_to_ready_does_not_go_further_out(self):
        for arm, q in (("left", STOPPED_LEFT), ("right", STOPPED_RIGHT)):
            with self.subTest(arm=arm):
                pair, c = self.rig(**{arm: q})
                start, worst, done = pair.wrist_push(arm, q)[0], 0.0, False
                for _ in range(2000):
                    done, said = c.park_tick({n: READY for n in pair.names}, 0.3)
                    worst = max(worst, pair.wrist_push(arm, c.q[arm][:7])[0])
                    if done:
                        break
                self.assertTrue(done, said)
                self.assertLess(worst, start + 1e-3)

    def test_wild_hands_never_take_it_out(self):
        rnd = random.Random(7)
        pair, c = self.rig(15)
        for arm in ("left", "right"):
            (x, y, z), q = pair.fk(arm, READY)
            for _ in range(25):
                goal = (x + rnd.uniform(-0.3, 0.2), y + rnd.uniform(-0.3, 0.3), z + rnd.uniform(-0.1, 0.4))
                if not c.engaged[arm]:
                    c.engage(arm)
                out, _ = self.go(pair, c, arm, (goal, q), 60)
                self.assertLess(out, 2e-3)


if __name__ == "__main__":
    unittest.main()
