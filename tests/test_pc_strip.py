"""scripts/pc_strip.py: the headset's status strip on the PC's own screen, read from the session's console."""

from __future__ import annotations

import json
import sys
import time
from argparse import Namespace
from tempfile import TemporaryDirectory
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
        ep = pc_strip.parse_ep("rec#5:12s nopic=left_wrist,right_wrist saved=4 disc=0 ref=0")
        self.assertEqual((ep["kind"], ep["n"], ep["nopic"], ep["saved"]), ("rec", 5, ["left_wrist", "right_wrist"], 4))
        self.assertEqual(pc_strip.parse_ep("idle saved=3")["nopic"], [])


# Utsav's own tests of the strip (written with it at the lab, 19 Dec)

REC = ("  190.1s NERO REAL ARMS (THE ARMS MOVE) | input=CONNECTED | left: ARMED idle grip=holds (the trigger works while the side "
       "grip is held) | right: ACTIVE following grip=waiting for the trigger to match: press it to 100% [speed limit; slowed: joint 7 "
       "at its speed limit] | ep=rec#2:271s ENDS-IN-29s saved=4 disc=1 ref=0")
FAULT = ("   24.0s NERO REAL ARMS (THE ARMS MOVE) | input=CONNECTED | left: FAULT_LATCHED idle grip=holds [latched "
         "(reference_counter_changed): press Enter or hold X+Y (left controller) 1.5 s] | right: ARMED idle grip=holds | ep=nocam saved=0 disc=0 ref=3")


class PcStripTest(unittest.TestCase):
    def strip(self, d: Path, console: str, **kw) -> dict:
        (d / "c.txt").write_text(console)
        a = Namespace(name="s", robot="NERO", console=d / "c.txt", battery=kw.get("battery"), src_log=None,
                      finishing=kw.get("finishing"), end=kw.get("end"), level=kw.get("level"), size=100)
        return pc_strip.Strip(a).state(now=time.time())

    def test_recording(self):
        with TemporaryDirectory() as t:
            s = self.strip(Path(t), "episode 2 started\n" + REC + "\n")
        self.assertEqual(s["phase"], "running")
        ep = s["status"]["ep"]
        self.assertEqual((ep["kind"], ep["n"], ep["secs"], ep["ends_in"], ep["saved"], ep["disc"]), ("rec", 2, 271, 29, 4, 1))
        self.assertEqual(s["status"]["left"]["state"], "ARMED")
        right = s["status"]["right"]
        self.assertEqual((right["state"], right["mode"]), ("ACTIVE", "following"))
        self.assertTrue(right["grip"].startswith("waiting for the trigger"))
        self.assertIn("joint 7", right["notes"])
        self.assertEqual(s["events"][-1][1], "episode 2 started")

    def test_fault_nocam_battery(self):
        with TemporaryDirectory() as t:
            (Path(t) / "b.txt").write_text("HEADSET BATTERY 25% | ")
            s = self.strip(Path(t), FAULT + "\n", battery=Path(t) / "b.txt")
        self.assertEqual(s["status"]["left"]["state"], "FAULT_LATCHED")
        self.assertIn("reference_counter_changed", s["status"]["left"]["notes"])
        self.assertEqual(s["status"]["ep"]["kind"], "nocam")
        self.assertEqual(s["warnings"][0], "HEADSET BATTERY 25%")
        self.assertTrue(any("CAMERA" in w for w in s["warnings"]))

    def test_a_twisted_elbow_is_a_warning(self):  # issue #164
        with TemporaryDirectory() as t:
            s = self.strip(Path(t), REC.replace("input=CONNECTED | ", "input=CONNECTED | ELBOW TWISTED right | ") + "\n")
        self.assertEqual(s["status"]["twisted"], ["right"])
        self.assertEqual(s["status"]["right"]["state"], "ACTIVE")
        self.assertTrue(any(w.startswith("RIGHT ARM: ELBOW TWISTED") and "toward ready" in w for w in s["warnings"]), s["warnings"])
        with TemporaryDirectory() as t:
            self.assertEqual(self.strip(Path(t), REC + "\n")["warnings"], [])

    def test_a_camera_without_picture_is_a_warning_not_a_block(self):
        with TemporaryDirectory() as t:
            s = self.strip(Path(t), REC.replace("ep=rec#2:271s ENDS-IN-29s", "ep=rec#2:271s ENDS-IN-29s nopic=left_wrist") + "\n")
        self.assertEqual(s["status"]["ep"]["kind"], "rec")
        self.assertIn("NO PICTURE FROM LEFT_WRIST: demos are recorded without it", s["warnings"])

    def test_the_headsets_battery_level(self):
        with TemporaryDirectory() as t:
            f = Path(t) / "level.json"
            self.assertIsNone(self.strip(Path(t), REC + "\n")["headset"])
            self.assertIsNone(self.strip(Path(t), REC + "\n", level=f)["headset"])  # not read yet
            f.write_text(json.dumps({"level": 78, "plugged": True, "t": time.time()}))
            s = self.strip(Path(t), REC + "\n", level=f)
            self.assertEqual((s["headset"], s["warnings"]), (78, []))
            f.write_text(json.dumps({"level": 78, "plugged": True, "t": time.time() - pc_strip.LEVEL_OLD_S - 1}))
            self.assertIsNone(self.strip(Path(t), REC + "\n", level=f)["headset"])  # too old to be shown as the level now

    def test_the_window_gets_its_own_name_and_picture(self):
        with TemporaryDirectory() as t:
            pc_strip.install_launcher(Path("/x y/profile"), 8795, Path(t))
            entry = (Path(t) / "applications/nero-teleop-strip.desktop").read_text()
            icon = Path(next(ln for ln in entry.splitlines() if ln.startswith("Icon="))[5:])
            self.assertEqual(icon.read_text(), pc_strip.ICON)
        self.assertIn(f"StartupWMClass={pc_strip.WINDOW_CLASS}\n", entry)
        self.assertIn('"--user-data-dir=/x y/profile"', entry)

    def test_phases(self):
        with TemporaryDirectory() as t:
            d = Path(t)
            self.assertEqual(self.strip(d, "")["phase"], "starting")
            (d / "fin").write_text("")
            self.assertEqual(self.strip(d, REC + "\n", finishing=d / "fin")["phase"], "ending")
            (d / "end.txt").write_text('{"result": "stopped", "at_rest": true, "parked_off": true}\n')
            s = self.strip(d, REC + "\n", finishing=d / "fin", end=d / "end.txt")
        self.assertEqual(s["phase"], "ended")
        self.assertIn("parked", s["ended"])


if __name__ == "__main__":
    unittest.main()
