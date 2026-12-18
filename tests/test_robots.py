"""Robot profiles (config/robots/, scripts/robots.py) and the YAM and xArm6 checks before a start (scripts/teleop_cli.py)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import robots  # noqa: E402
import stations  # noqa: E402
import teleop_cli  # noqa: E402

YAM = stations.Station("yam-lab", "YAM lab", "yam", "linux2", "q")
XARM = stations.Station("xarm-lab", "xArm6 lab", "xarm6", "linux2", "q")
ONLINE = stations.Status(True, installed="abc 2026")


class Profiles(unittest.TestCase):
    def test_every_robot_has_a_profile(self):
        p = robots.load()
        self.assertEqual(sorted(p), ["nero", "xarm6", "yam"])
        self.assertEqual(p["nero"].commands, {"sim": "nero-sim", "try": "nero-try", "record": "nero-record", "install": "nero-sync"})
        self.assertIsNone(p["xarm6"].commands["sim"])  # no simulation for the xArm6
        for r in p.values():
            self.assertIn(r.get("ARMS_CHECK"), ("nero_helper", "yam_can", "xarm_status"))

    def test_a_new_robot_is_a_new_file(self):
        d = Path(tempfile.mkdtemp())
        (d / "piper.conf").write_text('TITLE="Piper, one arm"\nSESSION="piper_live.py"\nTRY=piper-try\nRECORD=piper-record\n')
        p = robots.load(d)
        self.assertEqual((p["piper"].title, p["piper"].commands["try"], p["piper"].commands["sim"]), ("Piper, one arm", "piper-try", None))

    def test_a_session_is_matched_to_its_robot(self):
        p = robots.load()
        self.assertEqual(robots.session_robot("python -u scripts/yam_live.py --arms real --robot nero", p), "nero")
        self.assertEqual(robots.session_robot("python -u scripts/yam_live.py --arms real", p), "yam")
        self.assertEqual(robots.session_robot("python3 -u scripts/live_teleop.py --box-abs 1", p), "xarm6")
        self.assertIsNone(robots.session_robot("python3 scripts/station_server.py", p))
        self.assertIsNone(robots.session_robot("python3 -c import x; check('yam_live.py')", p))  # named, not run
        self.assertIsNone(robots.session_robot("python3 tools/grep_for_live_teleop.py.txt", p))


class YamArms(unittest.TestCase):
    def test_in_plain_words(self):
        found = {"hardware": True, "links": {"left": {"dev": "can_left", "there": False},
                                             "right": {"dev": "can_right", "there": True, "up": True, "bus": "ERROR-ACTIVE"}}}
        c = teleop_cli.yam_arms(found, "the lab PC")
        self.assertEqual([x.state for x in c], ["fix", "ok"])
        self.assertIn("the left YAM arm is not connected to the lab PC (no can_left)", c[0].what)
        self.assertIn("its motors are read by the session's start", c[1].what)

    def test_down_bus_off_and_no_bring_up(self):
        found = {"hardware": False, "links": {"left": {"dev": "can_left", "there": True, "up": False},
                                              "right": {"dev": "can_right", "there": True, "up": True, "bus": "BUS-OFF"}}}
        c = teleop_cli.yam_arms(found, "the lab PC")
        self.assertEqual([x.state for x in c], ["fix", "fix", "fix"])
        self.assertIn("is down", c[0].what)
        self.assertIn("bus-off", c[1].what)
        self.assertIn("bring-up is not recorded", c[2].what)

    def test_the_check_reads_the_links_named_in_the_profile(self):
        answer = json.dumps({"hardware": True, "links": {"left": {"dev": "can_left", "there": True, "up": True, "bus": ""},
                                                         "right": {"dev": "can_right", "there": True, "up": True, "bus": ""}}})
        with mock.patch.object(teleop_cli, "run_on", return_value=(True, answer)) as run:
            c = teleop_cli.check_robot(YAM, ONLINE, {})
        argv = run.call_args[0][1]
        self.assertEqual(json.loads(argv[3]), {"left": "can_left", "right": "can_right"})
        self.assertEqual(argv[4], "/home/dev/yam/yam_hardware.json")
        self.assertEqual([x.state for x in c], ["ok", "ok"])


class XarmChecks(unittest.TestCase):
    def test_the_arm_program(self):
        self.assertEqual(teleop_cli.xarm_arm({"_error": "not running", "_down": True})[0].what, "the lab's arm program is not running")
        c = teleop_cli.xarm_arm({"err": [0, 0], "pose": [300.4, -2, 250], "busy": False})
        self.assertEqual((c[0].state, c[0].what), ("ok", "the xArm: no error, not busy (tool at x 300, y -2, z 250 mm)"))
        c = teleop_cli.xarm_arm({"err": [31, 0], "busy": True})
        self.assertEqual([x.state for x in c], ["fix", "fix"])

    def test_the_status_address_from_the_settings(self):
        with mock.patch.object(teleop_cli, "run_on", return_value=(True, '{"err": [0, 0]}')) as run:
            teleop_cli.check_robot(XARM, ONLINE, {"LAB_STEPPER_STATUS": "http://127.0.0.1:9999/api/status"})
        self.assertEqual(run.call_args[0][1][-1], "http://127.0.0.1:9999/api/status")

    def test_the_camera_wall(self):
        page = json.dumps({"cameras": {"iphone": {"viewers": 0}}})
        with mock.patch.object(teleop_cli, "run_on", return_value=(True, page)):
            c, dropped = teleop_cli.check_cameras(XARM, ONLINE, {"CAMERAS": "iphone,rs_color"}, "record")
        self.assertEqual([x.state for x in c], ["ok", "warn"])
        self.assertIn("the camera wall has no rs_color", c[1].what)
        with mock.patch.object(teleop_cli, "run_on", return_value=(True, '{"_error": "not running", "_down": true}')):
            c, _ = teleop_cli.check_cameras(XARM, ONLINE, {"CAMERAS": "iphone"}, "record")
        self.assertEqual((c[0].state, c[0].what), ("fix", "the lab's camera wall is not running"))


if __name__ == "__main__":
    unittest.main()
