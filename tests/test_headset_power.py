#!/usr/bin/env python3
"""The headset's battery and sleep during sessions (headset_power.py), with a stand-in adb: no headset, no arm."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import headset_power as hp  # noqa: E402

DUMP = """Current Battery Service state:
  AC powered: false
  USB powered: {usb}
  Wireless powered: false
  Max charging current: 500000
  status: 2
  level: {level}
  scale: 100
  voltage: 3900
"""
ADB = """#!{py}
import pathlib, sys
d = pathlib.Path({dir!r}); a = sys.argv[1:]
with (d / "calls").open("a") as f: f.write(" ".join(a) + "\\n")
level = (d / "level").read_text().strip()
if level == "gone": sys.exit("adb: device not found")
if a[2:] == ["shell", "dumpsys", "battery"]: print({dump!r}.format(usb="true", level=level))
elif a[2:] == ["get-state"]: print("device")
"""


class Rules(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(hp.parse(DUMP.format(usb="true", level=45)), hp.Battery(45, True))
        self.assertEqual(hp.parse(DUMP.format(usb="false", level=1)), hp.Battery(1, False))
        for bad in ("", "level: x", "no service", "level: 120\nscale: 100"):
            self.assertIsNone(hp.parse(bad), bad)

    def test_the_line_before_a_session(self):
        self.assertEqual(hp.level_line(hp.Battery(80, True)), "Headset battery: 80%.")
        self.assertIn("NOT charging", hp.level_line(hp.Battery(80, False)))
        self.assertIn("charge it first", hp.level_line(hp.Battery(30, True)))
        self.assertIn("VERY LOW", hp.level_line(hp.Battery(15, True)))
        self.assertIn("not known", hp.level_line(None))

    def test_each_mark_is_said_once_and_again_only_after_charging(self):
        w = hp.Watch(real=True)
        said = [(v, w.battery(hp.Battery(v, True))) for v in (60, 31, 30, 29, 16, 15, 14, 5, 4, 1)]
        self.assertEqual([v for v, s in said if s], [30, 15, 5])
        self.assertIn("uses more than the cable gives", said[2][1])
        self.assertIn("Ctrl-C", said[2][1])
        self.assertEqual(w.battery(hp.Battery(33, True)), "")
        self.assertEqual(w.battery(hp.Battery(30, True)), "")  # 33 was not far enough above 30
        w.battery(hp.Battery(50, True))
        self.assertTrue(w.battery(hp.Battery(30, True)))

    def test_started_low_it_says_one_thing(self):
        w = hp.Watch(real=True)
        self.assertIn("12%", w.battery(hp.Battery(12, True)))
        self.assertEqual(w.battery(hp.Battery(11, True)), "")

    def test_the_strip_only_while_low(self):
        w = hp.Watch(real=True)
        self.assertEqual(w.strip(), "")
        w.battery(hp.Battery(31, True))
        self.assertEqual(w.strip(), "")
        w.battery(hp.Battery(30, True))
        self.assertEqual(w.strip(), "HEADSET BATTERY 30% | ")

    def test_silence(self):
        w = hp.Watch(real=True)
        self.assertEqual(w.silence(hp.LOST_S - 1, 100.0, None), "")
        s = w.silence(hp.LOST_S, 101.0, False)
        self.assertIn("ARMS ARE STILL SWITCHED ON", s)
        self.assertIn("does not see it on USB", s)
        self.assertEqual(w.silence(hp.LOST_S + 5, 106.0, None), "")
        self.assertIn("page is not in VR", w.silence(hp.LOST_S + 60, 161.0, True))
        self.assertEqual(w.silence(0.1, 170.0, None), "The headset is sending again.")
        self.assertEqual(w.silence(0.1, 171.0, None), "")
        self.assertNotIn("ARMS", hp.Watch(real=False).silence(99.0, 0.0, True))


class Program(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.adb = self.d / "adb"
        self.adb.write_text(ADB.format(py=sys.executable, dir=str(self.d), dump=DUMP))
        self.adb.chmod(self.adb.stat().st_mode | stat.S_IXUSR)
        (self.d / "calls").write_text("")
        self.level("45")

    def tearDown(self):
        self.tmp.cleanup()

    def level(self, v):
        (self.d / "level").write_text(v)

    def args(self, what, *extra):
        return [sys.executable, "-u", str(ROOT / "scripts" / "headset_power.py"), what, "--serial", "FAKE", "--adb", str(self.adb), *extra]

    def run_it(self, what):
        return subprocess.run(self.args(what), capture_output=True, text=True, timeout=20)

    def test_level_never_fails(self):
        self.assertEqual(self.run_it("level").stdout, "Headset battery: 45%.\n")
        self.level("gone")
        r = self.run_it("level")
        self.assertEqual((r.returncode, "not known" in r.stdout), (0, True))

    def test_release_takes_the_keep_awake_back(self):
        r = self.run_it("release")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("com.oculus.vrpowermanager.automation_disable", (self.d / "calls").read_text())
        self.assertIn("may go to sleep by itself again (battery 45%)", r.stdout)
        self.level("gone")
        r = self.run_it("release")
        self.assertIn("not on USB", r.stdout)

    def test_watch_says_it_writes_the_strip_and_ends_with_its_session(self):
        src, strip, level = self.d / "src.jsonl", self.d / "strip", self.d / "level.json"
        src.write_text("first line, skipped\n" + json.dumps({"host_ns": time.monotonic_ns() - int(90e9), "kind": "pose", "raw": "{}"}) + "\n")
        self.level("12")
        cmd = self.args("watch", "--src-log", str(src), "--strip", str(strip), "--level-file", str(level), "--real", "--step", "0.05")
        # a shell in between, as the session script: when it is gone, the watch ends by itself
        sh = subprocess.Popen(["bash", "-c", '"$@" & echo $!; read -r _', "x", *cmd], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        pid = int(sh.stdout.readline())
        said = [sh.stdout.readline(), sh.stdout.readline()]
        self.assertIn("HEADSET BATTERY 12%", said[0])
        self.assertIn("THE HEADSET HAS SENT NOTHING FOR 90 s and THE ARMS ARE STILL SWITCHED ON", said[1])
        self.assertEqual(strip.read_text(), "HEADSET BATTERY 12% | ")
        self.assertEqual(json.loads(level.read_text())["level"], 12)
        sh.stdin.close()
        sh.wait(timeout=10)
        for _ in range(100):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.05)
        else:
            self.fail("the watch outlived its session")
        sh.stdout.close()


if __name__ == "__main__":
    unittest.main()
