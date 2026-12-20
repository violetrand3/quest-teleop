"""scripts/practice.py: the simulator exercises (training level 0) and scripts/teleop practice."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import practice  # noqa: E402
import stations  # noqa: E402
import teleop_cli  # noqa: E402

START = {"left": (0.40, 0.30, 0.25), "right": (0.40, -0.30, 0.25)}


def touch(ex: practice.Reach, t: float, arm_pos: dict, secs: float = practice.HOLD + 0.1, step: float = 1 / 15) -> float:
    """hold the given tool positions for secs, looking at them like the viewer does (15 a second)"""
    end = t + secs
    while t < end:
        ex.update(t, arm_pos)
        t += step
    return t


class Reach(unittest.TestCase):
    def test_targets_around_each_arm_left_first(self):
        ex = practice.make("reach", START, 0.0)
        self.assertEqual([t.arm for t in ex.targets], ["left"] * 4 + ["right"] * 4)
        for t in ex.targets:
            self.assertLessEqual(max(abs(a - b) for a, b in zip(t.p, START[t.arm])), 0.10 + 1e-9)
        # "toward the middle" points to the bench's middle for both arms
        left_in = [t for t in ex.targets if t.arm == "left"][2].p
        right_in = [t for t in ex.targets if t.arm == "right"][2].p
        self.assertLess(left_in[1], START["left"][1])
        self.assertGreater(right_in[1], START["right"][1])

    def test_a_target_counts_only_when_held(self):
        ex = practice.make("reach", START)
        g = ex.current
        t = touch(ex, 0.0, {"left": g.p, "right": START["right"]}, secs=practice.HOLD / 2)
        t = touch(ex, t, {"left": START["left"], "right": START["right"]}, secs=0.2)  # left it too early
        self.assertIs(ex.current, g)
        near = tuple(v + practice.TOL * 0.5 for v in g.p)
        touch(ex, t, {"left": near, "right": START["right"]})
        self.assertIsNot(ex.current, g)
        self.assertIsNotNone(g.reached_s)

    def test_all_targets_pass_with_score(self):
        ex = practice.make("reach", START)
        t, pos = 0.0, dict(START)
        while ex.current is not None:
            g = ex.current
            pos[g.arm] = g.p
            t = touch(ex, t + 2.0, pos)
        r = ex.result()
        self.assertTrue(r["passed"])
        self.assertEqual((r["reached"], r["targets"]), (8, 8))
        self.assertLess(r["total_s"], practice.LIMIT)
        self.assertTrue(all(e["time_s"] > 0 for e in r["each"]))
        self.assertIn("PASS", ex.summary())
        self.assertIn("DONE", ex.status(t, pos))

    def test_too_slow_does_not_pass(self):
        ex = practice.make("reach", START)
        t, pos = 0.0, dict(START)
        while ex.current is not None:
            g = ex.current
            pos[g.arm] = g.p
            t = touch(ex, t + 30.0, pos)
        self.assertFalse(ex.result()["passed"])
        self.assertIn("not passed", ex.summary())

    def test_safety_rule_holds_are_counted_once_each(self):
        ex = practice.make("reach", START)
        for i, held in enumerate([False, True, True, False, True, False]):
            ex.update(i * 0.1, START, {"left": held, "right": False})
        self.assertEqual(ex.result()["held_by_safety_rules"], 2)

    def test_the_clock_starts_when_a_hand_first_holds_its_arm(self):
        ex = practice.make("reach", START)
        ex.update(0.0, START, active=False)
        ex.update(20.0, START, active=False)
        self.assertIn("hold a side grip to start", ex.status(20.0, START))
        ex.update(25.0, START, active=True)
        self.assertEqual(ex.t0, 25.0)

    def test_status_says_what_to_do(self):
        ex = practice.make("reach", START)
        ex.update(0.0, START)
        s = ex.status(3.0, START)
        self.assertIn("target 1/8 with the left arm", s)
        self.assertIn("cm away", s)

    def test_directions_in_the_operators_words(self):
        ex = practice.make("reach", START)
        g = ex.current  # the left arm's first ball: 10 cm straight up
        self.assertEqual(ex.directions(START), "up 10 cm")
        tool = {"left": (g.p[0] - 0.05, g.p[1] + 0.03, g.p[2]), "right": START["right"]}
        self.assertEqual(ex.directions(tool), "forward 5 cm, right 3 cm")
        ex.update(0.0, START)
        self.assertIn("move it up 10 cm", ex.status(1.0, START))
        turned = practice.make("reach", START, operator_yaw=90.0)  # facing +y: world +y is forward
        self.assertEqual(turned.directions({"left": (g.p[0], g.p[1] - 0.04, g.p[2])}), "forward 4 cm")

    def test_the_ball_in_hand_space_maps_onto_the_target(self):
        import yam_teleop
        ex = practice.make("reach", START)
        R, scale = yam_teleop.world_from_local(0.0), 0.667
        hand0, tool0 = (0.1, -0.2, -0.3), START["left"]
        hg = ex.hand_goal(R, scale, hand0, tool0)
        m = yam_teleop.HandMap(scale, R)
        m.anchor(hand0, (0, 0, 0, 1), (tool0, (0, 0, 0, 1)))
        p, _ = m.target(hg, (0, 0, 0, 1))  # the controller at the ball puts the tool on the target
        for a, b in zip(p, ex.current.p):
            self.assertAlmostEqual(a, b, places=9)
        self.assertIsNone(ex.hand_goal(R, scale, None, tool0))

    def test_result_is_saved(self):
        ex = practice.make("reach", START)
        with tempfile.TemporaryDirectory() as d:
            practice.save(ex, Path(d) / "r.json")
            self.assertEqual(json.loads((Path(d) / "r.json").read_text())["exercise"], "reach")

    def test_unknown_exercise(self):
        with self.assertRaises(ValueError):
            practice.make("juggle", START)


class Command(unittest.TestCase):
    NERO = stations.Station("nero-lab", "NERO lab", "nero", "tirth@100.82.177.53", "nero-teleop")

    def test_needs_a_known_exercise(self):
        with mock.patch("sys.stderr") as err:
            self.assertEqual(teleop_cli.main(["practice", "nero-lab"]), 2)
            self.assertEqual(teleop_cli.main(["practice", "nero-lab", "juggle"]), 2)
        self.assertIn("reach", "".join(c.args[0] for c in err.write.call_args_list))

    def test_starts_the_simulation_with_the_exercise(self):
        st = stations.Status(online=True, installed="abc1234 2026-12-20", sessions=[])
        with mock.patch.object(stations, "load", return_value=[self.NERO]), mock.patch.object(stations, "check", return_value=st), \
             mock.patch.object(teleop_cli, "check_headset", return_value=[]), \
             mock.patch.object(teleop_cli, "this_checkout", return_value=("abc1234", False)), \
             mock.patch.object(teleop_cli, "legacy", return_value=0) as leg, mock.patch("builtins.print"):
            self.assertEqual(teleop_cli.main(["practice", "nero-lab", "reach"]), 0)
        (station, mode, rest, env), _ = leg.call_args
        self.assertEqual(mode, "sim")
        self.assertEqual(env["TELEOP_PRACTICE"], "reach")


if __name__ == "__main__":
    unittest.main()
