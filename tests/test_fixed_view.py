#!/usr/bin/env python3
"""The headset view fixed to the room (scripts/web/fixed_view.js, NERO_FIXED_VIEW): run with node, on a made-up room in
which the headset's space is turned and moved under the operator, as a reset does. No headset, no arm."""

from __future__ import annotations

import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
# world: true places in the room. space: where the page's "local" space stands in it {yaw, p}; see() gives a true pose
# as the page gets it.
JS = r"""
const F = require(process.argv[1]), out = {};
const rot = (a, v) => [Math.cos(a) * v[0] + Math.sin(a) * v[2], v[1], -Math.sin(a) * v[0] + Math.cos(a) * v[2]];
const qy = (a) => [0, Math.sin(a / 2), 0, Math.cos(a / 2)];
const qmul = (a, b) => [a[3]*b[0]+a[0]*b[3]+a[1]*b[2]-a[2]*b[1], a[3]*b[1]-a[0]*b[2]+a[1]*b[3]+a[2]*b[0], a[3]*b[2]+a[0]*b[1]-a[1]*b[0]+a[2]*b[3], a[3]*b[3]-a[0]*b[0]-a[1]*b[1]-a[2]*b[2]];
const see = (sp, p, q, em) => ({p: rot(-sp.yaw, p.map((v, i) => v - sp.p[i])), q: qmul(qy(-sp.yaw), q), emulated: !!em});
const A = {yaw: 0, p: [0, 0, 0]}, B = {yaw: 1.2, p: [0.7, 0.1, -0.4]}, C = {yaw: -2.5, p: [-1, 0, 2]};
const down = (yaw, deg) => qmul(qy(yaw), [Math.sin(-deg * Math.PI / 360), 0, 0, Math.cos(deg * Math.PI / 360)]);
const hand = [0.3, 1.0, -0.5], head = [0, 1.5, 0];
function world(opts) {
  opts = opts || {};
  const v = F.make(), w = {v, t: 0, sp: A, head, hq: qy(0), grip: 0, x: false, y: false, anchorAt: null, acts: []};
  v.start();
  w.tick = (n, dt) => { for (let i = 0; i < (n || 1); i++) { w.t += dt || 14;
    const a = w.anchorAt && !w.noAnchor ? see(w.sp, w.anchorAt.p, w.anchorAt.q) : null;
    const r = v.step({tMs: w.t, head: w.blind ? null : see(w.sp, w.head, w.hq, w.emulated), anchor: a, grips: [0, w.grip], x: w.x, y: w.y});
    if (r) w.acts.push(r);
    if (r === "fixed" && opts.anchor) w.anchorAt = {p: [0, 0, 0], q: qy(0)};   // its true place: the frame is A
  } };
  w.reset = (sp) => { w.sp = sp; return v.reset(); };
  w.hand = (p) => v.toSent(see(w.sp, p || hand, qy(0.4)));
  w.fix = () => { w.tick(5); w.grip = 1; w.tick(3); w.grip = 0; w.tick(3); };
  w.say = () => ({hand: w.hand(), pic: Array.from(v.matrixOf(v.view({yaw: 0, p: [0, 0, 0]}))), lost: v.hidden(), fixed: v.fixed, acts: w.acts});
  return w;
}
const shownAt = (w) => { const m = w.v.shown, r = rot(w.sp.yaw, m.p); return [r[0] + w.sp.p[0], r[1] + w.sp.p[1], r[2] + w.sp.p[2], m.yaw + w.sp.yaw]; };  // in the room
let w = world(); w.tick(5); out.open_reset = w.reset(B); w.tick(); out.open_hand = w.hand(); out.open_raw = see(B, hand, qy(0.4));
for (const anchor of [false, true]) {
  w = world({anchor}); w.fix(); const k = anchor ? "anchor_" : "carry_";
  out[k + "before"] = w.hand(); w.head = [1, 1.4, 0.3]; w.hq = down(0.9, 75); w.tick(50); out[k + "walked"] = w.hand();
  out[k + "reset_says"] = w.reset(B); out[k + "between"] = w.v.hidden(); w.tick(); out[k + "after"] = w.hand(); out[k + "room"] = shownAt(w);
  w.reset(C); w.tick(100); out[k + "twice"] = w.hand(); out[k + "lost"] = w.v.hidden();
}
w = world(); w.fix(); w.reset(B); w.tick(1, 5000); out.gap_lost = w.v.hidden(); w.tick(50); out.gap_still = w.v.hidden();
w.head = [0, 1.5, 0]; w.hq = qy(0); w.x = true; w.tick(150); out.gap_x = w.acts.slice(); out.gap_set = w.v.setHere(see(B, w.head, w.hq)); out.gap_ok = !w.v.hidden(); out.gap_hand = w.hand();
w = world({anchor: true}); w.fix(); w.reset(B); w.tick(1, 5000); out.gap_anchor_lost = w.v.hidden(); out.gap_anchor_hand = w.hand();
w = world(); w.fix(); w.emulated = true; w.reset(B); w.tick(); out.emulated_lost = w.v.hidden();
// the headset's own drift (no reset): the pictures follow the anchor at once, the hands' frame only once the grips are open
w = world({anchor: true}); w.fix(); w.grip = 1; w.tick(3); const held = w.v.sent; w.sp = {yaw: 0.2, p: [0.1, 0, 0]}; w.tick(60);
out.drift_held = w.v.sent === held; out.drift_room = shownAt(w); w.grip = 0; w.tick(); out.drift_free = w.hand();
// X alone, X with Y, X with a side grip
w = world(); w.x = true; w.tick(90); out.x_short = w.acts.slice(); w.tick(200); out.x_once = w.acts.slice();
w = world(); w.x = true; w.tick(60); w.y = true; w.tick(60); w.y = false; w.tick(300); out.x_with_y = w.acts.slice();
w = world(); w.fix(); w.grip = 1; w.x = true; w.tick(300); out.x_gripped = w.acts.slice();
const s = F.make(); out.steep = s.setHere(see(A, head, down(0.5, 80))); out.level = s.setHere(see(A, [1, 1.5, 2], down(0.5, 30))); out.level_yaw = s.sent.yaw;
const c = s.toSent(see(A, hand, qy(0))); out.round = s.fromSent(c.p);
console.log(JSON.stringify(out));
"""


@unittest.skipUnless(NODE, "node is not installed")
class FixedViewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        r = subprocess.run([NODE, "-e", JS, str(ROOT / "scripts/web/fixed_view.js")], capture_output=True, text=True, timeout=30)
        if r.returncode != 0:
            raise AssertionError(r.stderr)
        cls.o = json.loads(r.stdout)

    def same(self, a: dict, b: dict) -> None:
        for x, y in zip(a["p"] + a["q"], b["p"] + b["q"]):
            self.assertAlmostEqual(x, y, places=5)

    def test_before_it_is_fixed_a_reset_works_as_before(self) -> None:
        self.assertTrue(self.o["open_reset"])
        self.same(self.o["open_hand"], self.o["open_raw"])

    def test_walking_and_resets_change_nothing_once_fixed(self) -> None:
        for k in ("carry_", "anchor_"):
            with self.subTest(k):
                self.assertFalse(self.o[k + "reset_says"])
                self.assertTrue(self.o[k + "between"])  # not known until the first frame after the reset
                for when in ("walked", "after", "twice"):
                    self.same(self.o[k + "before"], self.o[k + when])
                self.assertFalse(self.o[k + "lost"])
                for x in self.o[k + "room"]:
                    self.assertAlmostEqual(x, 0, places=5)

    def test_a_reset_that_cannot_be_followed_is_lost_not_guessed(self) -> None:
        self.assertTrue(self.o["gap_lost"] and self.o["gap_still"] and self.o["emulated_lost"])
        self.assertEqual(self.o["gap_x"], ["fixed", "here"])
        self.assertTrue(self.o["gap_set"] and self.o["gap_ok"])
        self.assertFalse(self.o["gap_anchor_lost"])  # the anchor gives the place back
        self.same(self.o["gap_anchor_hand"], self.o["carry_before"])

    def test_the_anchor_never_moves_the_hands_frame_while_a_grip_is_held(self) -> None:
        self.assertTrue(self.o["drift_held"])
        for x in self.o["drift_room"]:
            self.assertAlmostEqual(x, 0, places=5)
        self.same(self.o["drift_free"], self.o["carry_before"])

    def test_x_alone_held_sets_it(self) -> None:
        self.assertEqual(self.o["x_short"], [])
        self.assertEqual(self.o["x_once"], ["here"])
        self.assertEqual(self.o["x_with_y"], [])
        self.assertEqual(self.o["x_gripped"], ["fixed"])
        self.assertFalse(self.o["steep"])
        self.assertTrue(self.o["level"])
        self.assertAlmostEqual(self.o["level_yaw"], 0.5, places=5)
        for x, y in zip(self.o["round"], (0.3, 1.0, -0.5)):
            self.assertAlmostEqual(x, y, places=5)


if __name__ == "__main__":
    unittest.main()
