"""yam_input.hand_sample: a headset record's fields reach the right fields of the sample (issue #170)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import quest_pose_v1 as qp  # noqa: E402
import yam_input  # noqa: E402

FLAGS = 0xF  # position and orientation valid and tracked


def record(click: bool | None, stick=(0.3, 0.0)) -> qp.PoseRecord:
    pose = lambda k: qp.Pose(k, True, 0, True, FLAGS, (0.1, 1.0, -0.3), (0.0, 0.0, 0.0, 1.0))  # noqa: E731
    hand = {"squeeze": 0.0, "trigger": 0.2, "x": False, "y": False, "a": False, "b": False, "thumbstick": None if stick is None else list(stick),
            "thumbstick_click": click}
    return qp.PoseRecord("b", "s", 1, 0, "FOCUSED", True, 0, 0, {"grip_l": pose("grip_l"), "grip_r": pose("grip_r")},
                         {"in_l": dict(hand), "in_r": dict(hand)})


class HandSample(unittest.TestCase):
    def test_a_pressed_stick_is_a_click_and_not_a_slow_link(self):
        for hand in ("left", "right"):
            s = yam_input.hand_sample(record(True), hand, 0, 1, (), 0)
            self.assertTrue(s.available, s.reasons)
            self.assertIs(s.stick_click, True)
            self.assertIs(s.link_slow, False)
            self.assertAlmostEqual(s.stick_x, 0.3)
            self.assertEqual((s.grip, s.trigger), (0.0, 0.2))

    def test_released_or_missing(self):
        self.assertIs(yam_input.hand_sample(record(False), "left", 0, 1, (), 0).stick_click, False)
        s = yam_input.hand_sample(record(None, stick=None), "left", 0, 1, (), 0)
        self.assertEqual((s.stick_click, s.stick_x, s.link_slow), (None, None, False))


if __name__ == "__main__":
    unittest.main()
