"""scripts/practice.py: the simulator exercises (training level 0) and scripts/teleop practice."""

from __future__ import annotations

import json
import math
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

    def test_pick_and_place_a_block(self):
        ex = practice.make("pick", START)
        r = ex.current
        bp = ex.p
        up = (bp[0], bp[1], bp[2] + 0.15)
        down = (0.0, 0.0, 0.0, 1.0)
        ex.update(0.0, {"left": up}, active=False, grip={"left": 1.0})
        self.assertIsNone(ex.t0)  # not started before a hand holds an arm
        ex.update(1.0, {"left": up}, active=True, grip={"left": 1.0})
        ex.update(2.0, {"left": up}, grip={"left": 0.2}, tool_q={"left": down})  # closed in the air: nothing held
        self.assertIsNone(ex.holder)
        ex.update(3.0, {"left": bp}, grip={"left": 0.2}, tool_q={"left": down})  # still closed: it must open first
        self.assertIsNone(ex.holder)
        ex.update(4.0, {"left": bp}, grip={"left": 1.0}, tool_q={"left": down})
        ex.update(5.0, {"left": bp}, grip={"left": 0.3}, tool_q={"left": down})  # closed around it
        self.assertEqual(ex.holder, "left")
        self.assertIn("carry it to the green square", ex.status(5.0, {"left": bp}))
        above = (r.zone[0], r.zone[1], 0.2)
        ex.update(6.0, {"left": above}, grip={"left": 0.3}, tool_q={"left": down})  # carried
        self.assertAlmostEqual(ex.p[2], 0.2, places=9)
        ex.update(7.0, {"left": above}, grip={"left": 0.9}, tool_q={"left": down})  # let go over the square
        self.assertIsNotNone(r.placed_s)
        self.assertAlmostEqual(r.placed_s, 6.0)
        self.assertEqual(ex.drops, 0)
        nxt = ex.current
        self.assertEqual(ex.p[:2], nxt.block)  # the next block lies at its place

    def test_pick_a_block_let_go_outside_the_square_lies_there(self):
        ex = practice.make("pick", START)
        bp = ex.p
        turned = (0.0, 0.0, math.sin(0.3), math.cos(0.3))
        ex.update(0.0, {"left": bp}, active=True, grip={"left": 1.0})
        ex.update(1.0, {"left": bp}, grip={"left": 0.0}, tool_q={"left": turned})
        away = (bp[0] - 0.2, bp[1], 0.3)
        ex.update(2.0, {"left": away}, grip={"left": 1.0}, tool_q={"left": turned})
        self.assertIsNone(ex.holder)
        self.assertEqual(ex.drops, 1)
        self.assertAlmostEqual(ex.p[2], practice.BLOCK / 2)
        self.assertAlmostEqual(ex.p[0], bp[0] - 0.2)
        self.assertIsNone(ex.current.placed_s)
        kinds = {o["id"] for o in ex.objects()}
        self.assertEqual(kinds, {"zone", "block"})

    def test_pick_rounds_are_on_each_arms_side_and_on_the_desk(self):
        ex = practice.make("pick", START)
        self.assertEqual([r.arm for r in ex.rounds], ["left", "left", "right", "right"])
        for r in ex.rounds:
            self.assertEqual(r.block[1] > 0, START[r.arm][1] > 0)
            self.assertEqual(r.zone[1] > 0, START[r.arm][1] > 0)
            self.assertGreater(math.dist(r.block, r.zone), practice.ZONE)

    def test_result_is_saved(self):
        ex = practice.make("reach", START)
        with tempfile.TemporaryDirectory() as d:
            practice.save(ex, Path(d) / "r.json")
            self.assertEqual(json.loads((Path(d) / "r.json").read_text())["exercise"], "reach")

    def test_unknown_exercise(self):
        with self.assertRaises(ValueError):
            practice.make("juggle", START)


class FakeWorld:
    """stands in for nero_physics.BlockWorld: the block goes where the test says (fall), its speed as the test says"""

    def __init__(self):
        self.p, self.q, self.speed, self.no_touch, self.carried = (0, 0, 0), (0, 0, 0, 1), 0.0, set(), None

    def grip_for(self, gap):
        return gap / 0.1

    def reset(self, p, q):
        self.p, self.q, self.speed = tuple(p), tuple(q), 0.0

    def step(self, now_s, carried=None, no_touch=()):
        self.carried, self.no_touch = carried, set(no_touch)
        if carried is not None:
            self.p, self.q = carried
        return self.p, self.q, self.speed


class PickWithPhysics(unittest.TestCase):
    START = {"left": (0.38, 0.45, 0.3), "right": (0.38, -0.45, 0.3)}

    def grasped(self):
        w = FakeWorld()
        ex = practice.make("pick", self.START, physics=w)
        self.assertAlmostEqual(ex.g_hold, 0.5)
        r = ex.current
        at = (r.block[0], r.block[1], practice.BLOCK / 2)
        ex.update(1.0, {"left": at}, grip={"left": 1.0})
        ex.update(1.1, {"left": at}, grip={"left": 0.5})
        self.assertEqual(ex.holder, "left")
        self.assertEqual(ex.grip_floor(), {"left": 0.5})  # the fingers are shown resting on the block
        self.assertEqual(w.no_touch, {"left"})  # the holding gripper does not push it
        return ex, w, r

    def test_let_go_over_the_square_lands_then_counts(self):
        ex, w, r = self.grasped()
        over = (r.zone[0], r.zone[1], 0.1)
        ex.update(2.0, {"left": over}, grip={"left": 0.5})
        self.assertEqual(w.p[:2], over[:2])  # carried
        w.speed = 0.5
        ex.update(2.1, {"left": over}, grip={"left": 1.0})
        self.assertIsNone(ex.holder)
        self.assertIsNone(r.placed_s)  # still falling: not judged yet
        self.assertIn("landing", ex.status(2.1, {"left": over}))
        w.p, w.speed = (r.zone[0], r.zone[1], practice.BLOCK / 2), 0.0
        ex.update(2.2, {"left": over}, grip={"left": 1.0})
        self.assertIsNone(r.placed_s)  # still for less than SETTLED_S
        ex.update(2.2 + practice.SETTLED_S + 0.01, {"left": over}, grip={"left": 1.0})
        self.assertIsNotNone(r.placed_s)
        self.assertEqual(ex.drops, 0)
        self.assertEqual(ex.p[:2], ex.current.block)  # the next block was laid out
        self.assertEqual(w.p[:2], ex.current.block)

    def test_a_block_that_lands_on_its_edge_against_something_is_not_placed(self):
        ex, w, r = self.grasped()
        ex.update(2.0, {"left": (r.zone[0], r.zone[1], 0.1)}, grip={"left": 1.0})
        w.p = (r.zone[0], r.zone[1], practice.BLOCK)  # resting high (on the gripper), not on the desk
        ex.update(2.1, {}, grip={})
        ex.update(2.5, {}, grip={})
        self.assertIsNone(r.placed_s)
        self.assertEqual(ex.drops, 1)

    def test_the_gripper_that_let_go_touches_it_again_once_clear(self):
        ex, w, r = self.grasped()
        at = (r.block[0], r.block[1], practice.BLOCK / 2)
        ex.update(2.0, {"left": at}, grip={"left": 1.0})
        self.assertEqual(w.no_touch, {"left"})
        ex.update(2.1, {"left": (at[0], at[1], 0.2)}, grip={"left": 1.0})
        self.assertEqual(w.no_touch, set())

    def test_knocked_off_the_desk_is_laid_out_again(self):
        w = FakeWorld()
        ex = practice.make("pick", self.START, physics=w)
        r = ex.current
        ex.update(1.0, {"left": (0.3, 0.45, 0.3)}, grip={"left": 1.0})
        w.p, w.speed = (0.7, 0.45, -0.3), 1.0
        ex.update(1.1, {"left": (0.3, 0.45, 0.3)}, grip={"left": 1.0})
        self.assertEqual(ex.lost, 1)
        self.assertEqual(ex.p[:2], r.block)
        self.assertEqual(ex.result()["lost"], 1)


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
