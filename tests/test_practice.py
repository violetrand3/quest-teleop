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


def turned(q, axis, deg):
    """q (x, y, z, w) turned by deg about a world axis"""
    h = math.radians(deg) / 2
    r = tuple(a * math.sin(h) for a in axis) + (math.cos(h),)
    return practice.q_mul(r, q)


class Angle(unittest.TestCase):
    def setUp(self):
        self.ex = practice.make("angle", START)

    def hold(self, t: float, q, at=None, secs: float = practice.HOLD + 0.1) -> float:
        """the current target's arm held at its target's place (or `at`) turned q"""
        tg = self.ex.current
        end = t + secs
        while t < end:
            self.ex.update(t, {tg.arm: at or tg.p}, tool_q={tg.arm: q})
            t += 1 / 15
        return t

    def test_four_targets_per_arm_left_first_each_with_a_direction(self):
        ts = self.ex.targets
        self.assertEqual([t.arm for t in ts], ["left"] * 4 + ["right"] * 4)
        for t in ts:
            self.assertLess(t.approach[2], -0.6)  # pointing down, tilted
            self.assertAlmostEqual(sum(v * v for v in t.approach), 1.0)
            self.assertAlmostEqual(sum(a * b for a, b in zip(t.approach, t.jaw)), 0.0, places=6)
        self.assertGreater(ts[2].p[1] - START["left"][1], -0.05)  # toward the middle: down in y for the left arm
        self.assertLess(ts[2].p[1], START["left"][1])
        self.assertGreater(ts[6].p[1], START["right"][1])
        self.assertIn("angle", practice.EXERCISES)

    def test_the_target_counts_only_pointing_and_turned_right(self):
        t = self.ex.current
        self.hold(0.0, turned(t.q, t.approach, 30))  # the wrist 30 deg off
        self.assertIsNone(t.reached_s)
        self.assertIn("wrist 30 deg off", self.ex.status(1.0, {}))
        side = (t.approach[1] * 0 - t.approach[2] * 1, 0.0, t.approach[0])  # a horizontal axis square to the pointing
        self.hold(1.0, turned(t.q, practice._unit(side), 25))  # pointing 25 deg off
        self.assertIsNone(t.reached_s)
        self.assertIn("tilt 25 deg off", self.ex.status(2.0, {}))
        self.hold(2.0, t.q, at=(t.p[0] + 0.05, t.p[1], t.p[2]))  # 5 cm away
        self.assertIsNone(t.reached_s)
        self.hold(3.0, turned(t.q, t.approach, 8))  # close enough
        self.assertIsNotNone(t.reached_s)

    def test_the_fingers_either_way_round_count(self):
        t = self.ex.current
        self.hold(0.0, turned(t.q, t.approach, 180))
        self.assertIsNotNone(t.reached_s)

    def test_all_targets_pass_with_how_far_off(self):
        now = 0.0
        for _ in range(len(self.ex.targets)):
            t = self.ex.current
            now = self.hold(now, turned(t.q, t.approach, 6))
            self.assertIsNotNone(t.reached_s, t)
        r = self.ex.result()
        self.assertTrue(r["passed"])
        self.assertEqual((r["reached"], r["targets"]), (8, 8))
        self.assertAlmostEqual(r["wrist_off_deg"], 6.0, places=0)
        self.assertLess(r["pointing_off_deg"], 1.0)
        self.assertIn("6 deg at the wrist", self.ex.summary())
        self.assertIn("PASS", self.ex.summary())

    def test_the_target_is_drawn_and_turns_green(self):
        t = self.ex.current
        self.ex.update(0.0, {t.arm: (0.0, 0.0, 0.0)}, tool_q={t.arm: t.q})
        objs = self.ex.objects()
        self.assertEqual([o["id"] for o in objs], ["angle_stick", "angle_bar", "angle_tip"])
        self.assertEqual(objs[0]["rgba"][:3], practice.BLUE[:3])
        stick = objs[0]
        back = [p - a * practice.STICK / 2 for p, a in zip(t.p, t.approach)]  # the stick ends at the tip's place
        self.assertEqual([round(v, 6) for v in stick["p"]], [round(v, 6) for v in back])
        self.ex.update(0.1, {t.arm: t.p}, tool_q={t.arm: t.q})
        self.assertEqual(self.ex.objects()[0]["rgba"][:3], practice.GREEN[:3])

    def test_which_way_to_swing_and_turn(self):
        t = self.ex.current
        a = t.approach
        # turning about +y by +30 deg swings a downward pointing tip back (toward -x): the target is forward of it
        self.ex.update(0.0, {t.arm: t.p}, tool_q={t.arm: turned(t.q, (0.0, 1.0, 0.0), 30)})
        self.assertIn("swing the tip forward", self.ex.status(0.1, {}))
        self.ex.update(0.2, {t.arm: t.p}, tool_q={t.arm: turned(t.q, a, 30)})
        self.assertIn("turn it anticlockwise", self.ex.status(0.3, {}))
        self.ex.update(0.4, {t.arm: t.p}, tool_q={t.arm: turned(t.q, a, -30)})
        self.assertIn("turn it clockwise", self.ex.status(0.5, {}))

    def test_without_the_tools_turn_nothing_counts(self):
        t = self.ex.current
        for i in range(30):
            self.ex.update(i / 15, {t.arm: t.p})
        self.assertIsNone(t.reached_s)


class Handover(unittest.TestCase):
    START = {"left": (0.38, 0.447, 0.30), "right": (0.38, -0.448, 0.30)}

    def setUp(self):
        self.ex = practice.make("handover", self.START)
        self.r = self.ex.current
        self.t = 0.0

    def step(self, tools, grip):
        self.t += 0.1
        self.ex.update(self.t, tools, grip=grip)

    def picked(self):
        """the left picks the bar by its own end, lifts it, and holds it up"""
        b = self.r.block
        end = (b[0], b[1] + 0.07, practice.BAR_W / 2)
        self.step({"left": end}, {"left": 1.0})
        self.step({"left": end}, {"left": 0.3})
        self.assertEqual(self.ex.holder, "left")
        up = (b[0], b[1] + 0.05, 0.14)
        self.step({"left": up}, {"left": 0.3})
        self.assertAlmostEqual(self.ex.p[1], b[1] - 0.02)  # carried: the bar's middle 7 cm from the gripper, as picked
        self.assertAlmostEqual(self.ex.p[2], 0.14)
        return up

    def handed(self):
        up = self.picked()
        far = (up[0], self.ex.p[1] - 0.075, up[2])  # the bar's other end
        self.step({"left": up, "right": far}, {"left": 0.3, "right": 1.0})
        self.step({"left": up, "right": far}, {"left": 0.3, "right": 0.3})
        self.assertEqual((self.ex.holder, self.ex.second), ("left", "right"))
        self.assertTrue(self.r.handed)
        self.assertIn("now open the left gripper", self.ex.status(self.t, {"left": up, "right": far}))
        self.step({"left": up, "right": far}, {"left": 1.0, "right": 0.3})
        self.assertEqual((self.ex.holder, self.ex.second), ("right", None))
        return far

    def test_two_rounds_each_to_the_other_arms_side(self):
        a, b = self.ex.rounds
        self.assertEqual((a.arm, a.other, b.arm, b.other), ("left", "right", "right", "left"))
        self.assertGreater(a.block[1], 0.0)
        self.assertLess(a.zone[1], -0.2)  # beyond the left arm's reach (its box ends 0.20 m past the middle)
        self.assertLess(b.block[1], 0.0)
        self.assertGreater(b.zone[1], 0.2)
        self.assertIn("handover", practice.EXERCISES)
        with self.assertRaises(ValueError):
            practice.make("handover", {"left": self.START["left"]})

    def test_handed_over_and_laid_on_the_target(self):
        far = self.handed()
        over = (self.r.zone[0], self.r.zone[1] - (self.ex.p[1] - far[1]), 0.12)
        self.step({"right": over}, {"right": 0.3})
        self.assertAlmostEqual(self.ex.p[1], self.r.zone[1])  # the right carries it, from where it took it
        self.assertIn("carry it to the green rectangle", self.ex.status(self.t, {"right": over}))
        self.step({"right": over}, {"right": 1.0})
        self.assertIsNotNone(self.r.placed_s)
        self.assertIs(self.ex.current, self.ex.rounds[1])
        self.assertEqual(self.ex.handovers, 1)

    def test_laid_on_the_target_without_a_handover_does_not_count(self):
        self.picked()
        over = (self.r.zone[0], self.r.zone[1] + 0.07, 0.12)
        self.step({"left": over}, {"left": 0.3})
        self.step({"left": over}, {"left": 1.0})
        self.assertIsNone(self.r.placed_s)
        self.assertEqual(self.ex.not_handed, 1)
        self.assertIn("counts only once both grippers held it", self.ex.status(self.t, {"left": over}))

    def test_a_gripper_closing_beside_the_bar_or_at_its_end_does_not_hold_it(self):
        up = self.picked()
        for miss in ((up[0] + 0.05, self.ex.p[1], up[2]), (up[0], self.ex.p[1] - practice.BAR_L / 2, up[2])):
            self.step({"left": up, "right": miss}, {"left": 0.3, "right": 1.0})
            self.step({"left": up, "right": miss}, {"left": 0.3, "right": 0.3})
            self.assertIsNone(self.ex.second)
        self.assertFalse(self.r.handed)

    def test_the_other_gripper_letting_go_first_keeps_it_with_the_first(self):
        up = self.picked()
        far = (up[0], self.ex.p[1] - 0.075, up[2])
        self.step({"left": up, "right": far}, {"left": 0.3, "right": 1.0})
        self.step({"left": up, "right": far}, {"left": 0.3, "right": 0.3})
        self.step({"left": up, "right": far}, {"left": 0.3, "right": 1.0})
        self.assertEqual((self.ex.holder, self.ex.second), ("left", None))
        self.assertTrue(self.r.handed)  # it was held by both: the handover counted

    def test_drawn_as_a_bar_and_a_rectangle(self):
        zone, bar = self.ex.objects()
        self.assertEqual(bar["size"], [practice.BAR_W, practice.BAR_L, practice.BAR_W])
        self.assertEqual(zone["size"][:2], list(practice.HAND_ZONE))

    def test_result(self):
        far = self.handed()
        over = (self.r.zone[0], self.r.zone[1] - (self.ex.p[1] - far[1]), 0.12)
        self.step({"right": over}, {"right": 0.3})
        self.step({"right": over}, {"right": 1.0})
        r = self.ex.result()
        self.assertEqual((r["exercise"], r["placed"], r["rounds"], r["handovers"]), ("handover", 1, 2, 1))
        self.assertIsNone(r["total_s"])
        self.assertIn("1 of 2 bars", self.ex.summary())

    def test_with_physics_both_holders_leave_it_alone_and_the_fingers_rest_on_it(self):
        w = FakeWorld()
        ex = practice.make("handover", self.START, physics=w)
        self.assertAlmostEqual(ex.g_hold, practice.BAR_W / 0.1)
        ex.holder, ex.second = "left", "right"
        self.assertEqual(ex.grip_floor(), {"left": ex.g_hold, "right": ex.g_hold})
        ex.t0 = 0.0
        ex.update(1.0, {"left": (0.4, 0.2, 0.2), "right": (0.4, 0.0, 0.2)}, grip={"left": 0.3, "right": 0.3})
        self.assertEqual(w.no_touch, {"left", "right"})


class Regrip(unittest.TestCase):
    def setUp(self):
        self.ex = practice.make("regrip", START, scale=0.667)
        self.t = 0.0

    def look(self, at, on=True, arm="left"):
        self.t += 0.1
        self.ex.update(self.t, {arm: at}, clutch={arm: on})

    def test_three_targets_per_arm_each_far_from_the_last(self):
        ts = self.ex.targets
        self.assertEqual([t.arm for t in ts], ["left"] * 3 + ["right"] * 3)
        for arm in ("left", "right"):
            prev = START[arm]
            for t in (t for t in ts if t.arm == arm):
                d = math.dist(prev, t.p)
                self.assertGreater(d / 0.667, 0.37)  # more than most comfortable hand movements
                prev = t.p
        self.assertIn("regrip", practice.EXERCISES)

    def test_the_strip_explains_regripping_the_first_time_then_says_it_short(self):
        s = START["left"]
        self.look(s)
        self.look((s[0], s[1] - 0.20, s[2]))  # the hand 0.30 m from where it gripped: a long reach, fine
        self.assertNotIn("re-grip", self.ex.status(self.t, {"left": (s[0], s[1] - 0.20, s[2])}).lower())
        self.look((s[0], s[1] - 0.28, s[2]))  # 0.42 m
        self.assertIn("RE-GRIP: your hand has gone far", self.ex.status(self.t, {"left": (s[0], s[1] - 0.28, s[2])}))
        self.look((s[0], s[1] - 0.29, s[2]))
        self.assertIn("RE-GRIP:", self.ex.status(self.t, {"left": (s[0], s[1] - 0.29, s[2])}))  # stays for that grip
        self.look((s[0], s[1] - 0.29, s[2]), on=False)
        self.assertNotIn("re-grip", self.ex.status(self.t, {"left": (s[0], s[1] - 0.29, s[2])}).lower())
        self.look((s[0], s[1] - 0.29, s[2]))
        self.look((s[0], s[1] - 0.57, s[2]))
        st = self.ex.status(self.t, {"left": (s[0], s[1] - 0.57, s[2])})
        self.assertIn("re-grip: let go, bring your hand back, grip again", st)
        self.assertEqual(self.ex.grips, 2)

    def test_the_longest_stretch_is_kept(self):
        s = START["left"]
        self.look(s)
        for k in range(1, 4):
            self.look((s[0], s[1] - 0.06 * k, s[2]))  # 0.27 m of hand movement at the end
        self.look((s[0], s[1] - 0.18, s[2]), on=False)
        self.look((s[0], s[1] - 0.18, s[2]))
        self.look((s[0], s[1] - 0.30, s[2]))  # a fresh grip: 0.18 m
        self.assertAlmostEqual(self.ex.longest_m, 0.18 / 0.667, places=3)
        self.assertEqual(self.ex.grips, 2)

    def test_the_pass_is_on_time_only(self):
        for t in self.ex.targets:
            t.reached_s = 10.0
        self.ex.done_s = 37.0
        self.ex.longest_m = 0.53  # a long reach, as on the first real try
        self.assertTrue(self.ex.passed)
        r = self.ex.result()
        self.assertEqual((r["exercise"], r["longest_stretch_m"], r["hand_scale"]), ("regrip", 0.53, 0.667))
        self.assertIn("the longest stretch 53 cm of hand", self.ex.summary())
        self.ex.done_s = practice.REGRIP_LIMIT + 1
        self.assertFalse(self.ex.passed)
        self.assertIn("not passed (over 180 s)", self.ex.summary())

    def test_a_target_held_counts_as_in_reach(self):
        t = self.ex.current
        now = 0.0
        while now < practice.HOLD + 0.2:
            self.ex.update(now, {t.arm: t.p}, clutch={t.arm: True})
            now += 1 / 15
        self.assertIsNotNone(t.reached_s)


class Smoothness(unittest.TestCase):
    def run_path(self, speeds, clutch=None, dt=1 / 15):
        """the left tool moving along x at these speeds (m/s), one per look"""
        sm, x, t = practice.Smoothness(), 0.0, 0.0
        for i, v in enumerate(speeds):
            x += v * dt
            t += dt
            sm.look(t, {"left": (x, 0.0, 0.2)}, None if clutch is None else {"left": clutch[i]})
        return sm

    def test_a_steady_movement_has_no_stop_and_go(self):
        sm = self.run_path([0.06] * 45)
        self.assertEqual(sm.hesitations, 0)
        self.assertAlmostEqual(sum(sm.path_m.values()), 0.06 * 3, delta=0.02)
        self.assertEqual(sm.mark(), 100)

    def test_a_quick_slow_down_and_go_again_is_a_hesitation(self):
        sm = self.run_path([0.06] * 15 + [0.005] * 4 + [0.06] * 15 + [0.005] * 4 + [0.06] * 15)  # two short slow-downs
        self.assertEqual(sm.hesitations, 2)
        self.assertLess(sm.mark(), 100)

    def test_a_tool_that_moves_in_steps_is_not_jerky(self):
        speeds = [0.12 if i % 3 == 0 else 0.0 for i in range(90)]  # a simulated tool updated 10 times a second, looked at 30
        sm = self.run_path(speeds, dt=1 / 30)
        self.assertEqual(sm.hesitations, 0)

    def test_slow_fine_positioning_is_not_counted(self):
        sm = self.run_path([0.06] * 15 + [0.03, 0.01, 0.035, 0.01, 0.03, 0.01] * 3 + [0.0] * 15)
        self.assertEqual(sm.hesitations, 0)

    def test_a_deliberate_stop_is_not(self):
        sm = self.run_path([0.06] * 15 + [0.0] * 15 + [0.06] * 15)  # held 1 s at a target
        self.assertEqual(sm.hesitations, 0)

    def test_letting_go_of_the_side_grip_starts_afresh(self):
        speeds = [0.06] * 15 + [0.0] * 3 + [0.06] * 15
        sm = self.run_path(speeds, clutch=[True] * 15 + [False] * 3 + [True] * 15)
        self.assertEqual(sm.hesitations, 0)

    def test_the_mark(self):
        sm = practice.Smoothness(path_m={"left": 2.0}, hesitations=4)
        self.assertEqual(sm.mark(), 50)  # 2 per metre: 100 - 2 x 25
        self.assertEqual(sm.mark(safety_stops=2), 40)
        self.assertEqual(practice.Smoothness(path_m={"left": 0.1}, hesitations=10).mark(), 0)
        self.assertIn("information, not part of the pass", sm.words(2))

    def test_every_exercise_keeps_it_in_its_result_but_does_not_show_it(self):
        for name in practice.EXERCISES:
            ex = practice.make(name, START)
            self.assertIn("smoothness", ex.result(), name)
            self.assertFalse(ex.result()["smoothness"]["shown"], name)
            self.assertNotIn("Smoothness", practice.summary(ex), name)
        ex = practice.make("reach", START)
        for i in range(30):  # the tool moving 6 cm/s, looked at 30 times a second
            p = (START["left"][0] + 0.002 * i, START["left"][1], START["left"][2])
            ex.update(i / 30, {"left": p}, clutch={"left": i < 20})
        sm = ex.result()["smoothness"]
        self.assertGreater(sm["moved_m"], 0.03)
        tr = sm["trace"]["left"]
        self.assertEqual(len(tr), 15)  # 15 a second, 1 s
        self.assertEqual(tr[0], [0.0, START["left"][0], START["left"][1], START["left"][2], 1])
        self.assertEqual(tr[-1][4], 0)  # the side grip let go by then
        with tempfile.TemporaryDirectory() as d:
            practice.save(ex, Path(d) / "r.json")
            self.assertEqual(json.loads((Path(d) / "r.json").read_text())["smoothness"]["trace"]["left"], tr)


class Panel(unittest.TestCase):
    def test_every_exercise_fills_the_panel(self):
        for name in practice.EXERCISES:
            ex = practice.make(name, START)
            p = practice.panel(ex, 0.0, {"left": START["left"]})
            self.assertEqual(p["name"], name)
            self.assertFalse(p["started"] or p["done"])
            self.assertGreater(p["n"], 0, name)
            self.assertTrue(p["task"] and not p["task"].startswith("PRACTICE"), name)
            json.dumps(p)

    def test_while_running_and_once_done(self):
        ex = practice.make("reach", START)
        ex.update(100.0, {"left": START["left"]}, clutch={"left": True})
        for t in ex.targets[:3]:
            t.reached_s = 5.0
        p = practice.panel(ex, 137.0, {"left": START["left"]})
        self.assertEqual((p["k"], p["n"], p["t"], p["started"], p["done"]), (3, 8, 37, True, False))
        self.assertTrue(p["now"].startswith("reach target 4/8"))
        self.assertNotRegex(p["now"], r"\| \d+ s$")
        for t in ex.targets:
            t.reached_s = 5.0
        ex.done_s = 48.0
        p = practice.panel(ex, 150.0, {"left": START["left"]}, ends_in=7.2)
        self.assertEqual((p["done"], p["passed"], p["t"], p["ends_in"], p["now"]), (True, True, 48, 8, ""))
        self.assertIn("all 8 targets in 48 s", p["result"])
        self.assertNotIn("smoothness", p)
        self.assertNotIn("Smoothness", p["result"])
        self.assertNotIn("Ctrl-C", ex.status(150.0, {"left": START["left"]}))


if __name__ == "__main__":
    unittest.main()
