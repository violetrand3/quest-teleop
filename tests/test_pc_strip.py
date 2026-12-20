"""scripts/pc_strip.py: the headset's status strip on the PC's own screen, read from the session's console."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import pc_strip  # noqa: E402


class Parse(unittest.TestCase):
    def test_a_status_line_of_the_lab_program(self):
        line = ("  26.0s NERO SIMULATION (no hardware) | input=CONNECTED | left: ARMED idle grip=holds (the trigger works "
                "while the side grip is held) [hold the side grip to move this arm] | right: ACTIVE moving grip=0.40 | ep=rec#2:31s saved=1 disc=0 ref=0")
        st = pc_strip.parse_status(line)
        self.assertIsNotNone(st)
        self.assertEqual(st["left"]["state"], "ARMED")
        self.assertEqual(st["right"]["state"], "ACTIVE")
        self.assertIn("side grip", st["left"]["notes"])
        self.assertEqual(st["ep"]["kind"], "rec")
        self.assertEqual((st["ep"]["n"], st["ep"]["secs"], st["ep"]["saved"]), (2, 31, 1))

    def test_episode_words(self):
        self.assertEqual(pc_strip.parse_ep("idle saved=3 disc=1 ref=0")["saved"], 3)
        self.assertEqual(pc_strip.parse_ep("rec#4:299s ENDS-IN-1s saved=0")["ends_in"], 1)
        self.assertEqual(pc_strip.parse_ep("saving#4 saved=3")["kind"], "saving")


if __name__ == "__main__":
    unittest.main()
