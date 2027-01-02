"""scripts/teleop_cli.py: the same commands for every station, and their plain-words checks (a fake adb and fake
station answers; no PC, headset or arm is contacted)."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import stations  # noqa: E402
import teleop_cli  # noqa: E402

NERO = stations.Station("nero-lab", "NERO lab", "nero", "tirth@100.82.177.53", "nero-teleop")
XARM = stations.Station("xarm-lab", "xArm6 lab", "xarm6", "linux2", "q")


def fake_adb(d: Path, devices: str, battery: str = "  level: 92\n  scale: 100\n  USB powered: true\n") -> str:
    """an adb that prints `devices` for `adb devices` and `battery` for dumpsys battery"""
    p = d / "adb"
    p.write_text(f"#!/bin/sh\nif [ \"$1\" = devices ]; then printf '%s' '{devices}'; else printf '%s' '{battery}'; fi\n")
    p.chmod(p.stat().st_mode | stat.S_IEXEC)
    return str(p)


@unittest.skipIf(os.name == "nt", "the fake adb is a shell script")
class Headset(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())

    def states(self, devices, **kw):
        return [(c.state, c.what) for c in teleop_cli.check_headset(fake_adb(self.d, devices, **kw))]

    def test_one_headset_allowed(self):
        got = self.states("List of devices attached\n340YC10GC50L0J\tdevice\nemulator-5554\toffline\n\n")
        self.assertEqual(got[0], ("ok", "headset on USB (340YC10GC50L0J)"))
        self.assertEqual(got[1], ("ok", "headset battery: 92%."))

    def test_what_is_wrong_and_how_to_fix_it(self):
        cases = {"List of devices attached\n\n": "no headset on USB",
                 "List of devices attached\nA\tunauthorized\n": "the headset has not allowed this PC yet",
                 "List of devices attached\nA\tdevice\nB\tdevice\n": "2 devices on USB (A, B)",
                 "List of devices attached\nA\toffline\n": "the headset is on USB but 'offline'"}
        for out, what in cases.items():
            (c,) = teleop_cli.check_headset(fake_adb(self.d, out))
            self.assertEqual((c.state, c.what), ("fix", what))
            self.assertTrue(c.how)

    def test_a_low_battery_is_a_note_not_a_stop(self):
        got = self.states("List of devices attached\nA\tdevice\n", battery="  level: 12\n  scale: 100\n")
        self.assertEqual(got[1][0], "warn")
        self.assertIn("12%, NOT charging", got[1][1])

    def test_no_adb(self):
        (c,) = teleop_cli.check_headset(None)
        self.assertEqual(c.state, "fix")
        self.assertIn("install it", c.how)

    def test_adb_is_found_outside_path(self):
        sdk = self.d / "sdk" / "platform-tools"
        sdk.mkdir(parents=True)
        fake_adb(sdk, "")
        with mock.patch.dict(os.environ, {"ANDROID_HOME": str(self.d / "sdk"), "PATH": "/nonexistent"}):
            self.assertEqual(teleop_cli.find_adb(), str(sdk / "adb"))
            env = teleop_cli.station_env(NERO, str(sdk / "adb"))
        self.assertTrue(env["PATH"].startswith(str(sdk) + os.pathsep))
        self.assertEqual((env["TELEOP_STATION_ROBOT"], env["TELEOP_STATION_HOST"], env["TELEOP_STATION_DIR"]),
                         ("nero", "tirth@100.82.177.53", "nero-teleop"))


class NeroArms(unittest.TestCase):
    def arm(self, **kw):
        a = {"phase": "ready", "fault": "", "parking": False, "motion": False}
        a.update(kw)
        return a

    def test_ready_arms(self):
        got = teleop_cli.nero_arms({"arms": {"left": self.arm(), "right": self.arm()}}, False)
        self.assertEqual([c.state for c in got], ["ok", "ok"])

    def test_what_stops_a_start(self):
        for kw, words in (({"fault": "joint 3 over current"}, "has a fault (joint 3 over current)"), ({"parking": True}, "still folding"),
                          ({"phase": "nocan"}, "does not report"), ({"phase": "running", "motion": True}, "switched on and MOVING")):
            got = teleop_cli.nero_arms({"arms": {"left": self.arm(**kw), "right": self.arm()}}, False)
            self.assertEqual(got[0].state, "fix", kw)
            self.assertIn(words, got[0].what)
        self.assertEqual(teleop_cli.nero_arms({"error": "nohelper"}, False)[0].state, "fix")

    def test_a_silent_arm_says_why_when_the_helper_knows(self):
        for link, words in (("no adapter", "adapter is not found"), ("arm silent", "the arm does not answer"),
                            ("adapter link down", "CAN link is down"), ("could not open", "could not open it")):
            got = teleop_cli.nero_arms({"arms": {"left": self.arm(phase="nocan", link=link), "right": self.arm()}}, False)
            self.assertEqual(got[0].state, "fix", link)
            self.assertIn(words, got[0].what)
        got = teleop_cli.nero_arms({"arms": {"left": self.arm(phase="nocan"), "right": self.arm()}}, False)
        self.assertIn("does not report", got[0].what)    # a helper from before 29 Dec 2026 sends no link

    def test_an_arm_left_switched_on_and_still_is_only_a_note(self):
        got = teleop_cli.nero_arms({"arms": {"left": self.arm(phase="running"), "right": self.arm()}}, False)
        self.assertEqual(got[0].state, "warn")


class Cameras(unittest.TestCase):
    def test_which_cameras(self):
        cams = teleop_cli.camera_list(NERO, {"NERO_RECORD_CAMS": "rs_color,left_wrist"}, "record")
        self.assertEqual(cams, {"rs_color": True, "left_wrist": True, "right_wrist": False})  # right: the view only
        self.assertEqual(set(teleop_cli.camera_list(NERO, {}, "try").values()), {False})  # try records nothing
        self.assertEqual(teleop_cli.camera_list(NERO, {"NERO_CAMERAS": "0"}, "record"), {"rs_color": True})

    def test_in_plain_words(self):
        found = {"rs_color": {"device": None, "server": 28098, "frames": 5},
                 "left_wrist": {"device": True, "server": 28097, "frames": 0, "note": "no picture: Error opening input"},
                 "right_wrist": {"device": False, "server": 28097, "frames": 0}}
        c, dropped = teleop_cli.camera_checks(found, {"rs_color": True, "left_wrist": True, "right_wrist": False}, "the lab PC")
        self.assertEqual([x.state for x in c], ["ok", "warn", "warn"])  # one recorded camera works: record without the other
        self.assertEqual(dropped, ["left_wrist"])
        self.assertIn("the overhead camera (RealSense) sends pictures (recorded with every demo)", c[0].what)
        self.assertIn("sends no picture (recorded with every demo): this session records without it: no picture", c[1].what)
        self.assertIn("the right wrist camera is not connected to the lab PC (in the headset's view)", c[2].what)
        c, _ = teleop_cli.camera_checks({"rs_color": {"device": None, "server": None}}, {"rs_color": True}, "the lab PC")
        self.assertEqual((c[0].state, "not running yet" in c[0].what), ("warn", True))  # not known to be broken: kept

    def test_no_recorded_camera_works_nothing_can_be_recorded(self):
        found = {"rs_color": {"server": 28098, "frames": 0, "note": "no picture"}, "left_wrist": {"device": False}}
        c, dropped = teleop_cli.camera_checks(found, {"rs_color": True, "left_wrist": True}, "the lab PC")
        self.assertEqual([x.state for x in c][-1], "fix")
        self.assertIn("nothing could be recorded", c[-1].what)
        self.assertEqual(dropped, [])

    def test_while_a_session_runs_only_what_is_known(self):
        found = {"rs_color": {"server": 28098, "note": "running"}, "right_wrist": {"device": True, "server": 28097, "note": "no picture: gone"}}
        c, dropped = teleop_cli.camera_checks(found, {"rs_color": True, "right_wrist": False}, "the lab PC", busy=True)
        self.assertEqual([x.state for x in c], ["ok", "warn"])
        self.assertIn("its program says: running", c[0].what)
        self.assertEqual(dropped, [])

    def test_record_goes_on_with_the_working_cameras(self):
        st = stations.Status(True, installed=teleop_cli.this_checkout()[0] + " 2026")
        found = {"rs_color": {"server": 28098, "frames": 5}, "left_wrist": {"device": False}}
        with mock.patch.object(stations, "load", return_value=[NERO]), mock.patch.object(stations, "check", return_value=st), \
             mock.patch.object(teleop_cli, "check_headset", return_value=[]), mock.patch.object(teleop_cli, "check_robot", return_value=[]), \
             mock.patch.object(teleop_cli, "settings_vars", return_value={"NERO_RECORD_CAMS": "rs_color,left_wrist", "NERO_CAMERAS": "0"}), \
             mock.patch.object(teleop_cli, "run_on", return_value=(True, json.dumps(found))), \
             mock.patch.object(teleop_cli, "legacy", return_value=0) as leg, mock.patch("builtins.print"):
            self.assertEqual(teleop_cli.main(["record", "nero-lab"]), 0)
        self.assertEqual(leg.call_args[0][1], "record")
        self.assertEqual(leg.call_args[0][3]["TELEOP_RECORD_CAMS"], "rs_color")

    def test_the_probe_against_a_camera_server(self):
        import json, subprocess, threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        class Cam(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):  # noqa: N802
                if self.path == "/stats":
                    body = json.dumps({"rs_color": {"note": "idle"}, "left_wrist": {"note": "no picture: gone"}}).encode()
                    self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
                elif self.path == "/stream/rs_color":
                    self.send_response(200); self.end_headers()
                    for _ in range(6):
                        self.wfile.write(b"--f\r\n\xff\xd8picture\xff\xd9\r\n"); self.wfile.flush()
                else:  # left_wrist: the stream opens and stays empty
                    self.send_response(200); self.end_headers()

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Cam)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        port = srv.server_address[1]
        want = {"rs_color": {"ports": [port], "device": ""}, "left_wrist": {"ports": [port], "device": "/nonexistent/cam"},
                "right_wrist": {"ports": [port + 1 if port < 65535 else 1], "device": ""}}
        try:
            r = subprocess.run([sys.executable, "-c", teleop_cli.CAMS_PROBE, json.dumps(want), "look"], capture_output=True, text=True, timeout=30)
        finally:
            srv.shutdown()
        out = json.loads(r.stdout)
        self.assertGreaterEqual(out["rs_color"]["frames"], 3)
        self.assertEqual((out["left_wrist"]["device"], out["left_wrist"]["frames"]), (False, 0))  # not connected: not opened
        self.assertIsNone(out["right_wrist"]["server"])  # no program serves it


class Export(unittest.TestCase):
    def run_export(self, *args):
        with mock.patch.object(stations, "load", return_value=[NERO]), \
             mock.patch.object(teleop_cli.subprocess, "call", return_value=0) as call:
            self.assertEqual(teleop_cli.export(["nero-lab", *args]), 0)
        argv = call.call_args[0][0]
        self.assertEqual(argv[-2], NERO.host)
        self.assertTrue(argv[-1].startswith("bash -c "))
        import shlex
        return shlex.split(argv[-1])[2]  # the script that runs on the station's PC

    def test_the_script_is_valid_bash_and_keeps_the_exports_exit_status(self):
        import subprocess
        script = self.run_export("nerorec_20261217-211557", "--task", "it's a test", "--setup")
        self.assertTrue(script.startswith("set -o pipefail; "))
        self.assertEqual(subprocess.run(["bash", "-n", "-c", script]).returncode, 0)
        # the filter after the export never decides the exit status
        self.assertEqual(subprocess.run(["bash", "-c", "set -o pipefail; false 2>&1 | { grep -v x || true; }"]).returncode, 1)


class Commands(unittest.TestCase):
    def test_minutes_are_refused_where_a_session_has_no_time_limit(self):
        with mock.patch.object(stations, "load", return_value=[NERO]), mock.patch("sys.stderr") as err:
            self.assertEqual(teleop_cli.main(["record", "nero-lab", "10"]), 2)
        self.assertIn("no time limit", "".join(c.args[0] for c in err.write.call_args_list))

    def test_an_unknown_station_lists_the_others(self):
        with mock.patch.object(stations, "load", return_value=[NERO, XARM]), mock.patch("sys.stderr") as err:
            self.assertEqual(teleop_cli.main(["record", "mars-lab"]), 2)
        self.assertIn("nero-lab, xarm-lab", "".join(c.args[0] for c in err.write.call_args_list))

    def test_a_mode_the_robot_does_not_have(self):
        with mock.patch.object(stations, "load", return_value=[XARM]), mock.patch("sys.stderr") as err:
            self.assertEqual(teleop_cli.main(["sim", "xarm-lab"]), 2)
        self.assertIn("has no 'sim'", "".join(c.args[0] for c in err.write.call_args_list))

    def test_nothing_starts_while_something_must_be_fixed(self):
        st = stations.Status(True, installed="abc 2026", sessions=[12])
        with mock.patch.object(stations, "load", return_value=[NERO]), mock.patch.object(stations, "check", return_value=st), \
             mock.patch.object(teleop_cli, "check_headset", return_value=[]), mock.patch.object(teleop_cli, "check_robot", return_value=[]), \
             mock.patch.object(teleop_cli, "release_check", return_value=(True, "")), \
             mock.patch.object(teleop_cli, "legacy") as leg, mock.patch("builtins.print"):
            self.assertEqual(teleop_cli.main(["record", "nero-lab"]), 1)
        leg.assert_not_called()

    def test_a_clean_start_installs_if_needed_then_runs_the_stations_own_command(self):
        st = stations.Status(True, installed="0000000 2026-12-01")
        with mock.patch.object(stations, "load", return_value=[NERO]), mock.patch.object(stations, "check", return_value=st), \
             mock.patch.object(teleop_cli, "check_headset", return_value=[]), mock.patch.object(teleop_cli, "check_robot", return_value=[]), \
             mock.patch.object(teleop_cli, "this_checkout", return_value=("a8b88dc", False)), \
             mock.patch.object(teleop_cli, "release_check", return_value=(False, "")), \
             mock.patch.object(teleop_cli, "legacy", return_value=0) as leg, mock.patch("builtins.print"):
            self.assertEqual(teleop_cli.main(["record", "nero-lab"]), 0)
        self.assertEqual([c.args[1:3] for c in leg.call_args_list], [("install", []), ("record", [])])

    def test_the_newest_release_replaces_whatever_the_station_has(self):
        # issue #47: on the newest nero-stable, the install overwrites a version tried in the simulation or an older one
        st = stations.Status(True, installed="0000000 2026-12-01")
        with mock.patch.object(stations, "load", return_value=[NERO]), mock.patch.object(stations, "check", return_value=st), \
             mock.patch.object(teleop_cli, "check_headset", return_value=[]), mock.patch.object(teleop_cli, "check_robot", return_value=[]), \
             mock.patch.object(teleop_cli, "this_checkout", return_value=("a8b88dc", False)), \
             mock.patch.object(teleop_cli, "release_check", return_value=(True, "")) as rel, \
             mock.patch.object(teleop_cli, "legacy", return_value=0) as leg, mock.patch("builtins.print"):
            self.assertEqual(teleop_cli.main(["record", "nero-lab"]), 0)
        self.assertEqual(rel.call_args.args[:2], ("nero-stable", "record"))
        self.assertEqual([c.args[1:3] for c in leg.call_args_list], [("install", ["--overwrite"]), ("record", [])])

    def test_the_real_arms_do_not_start_on_a_version_not_promoted(self):
        with mock.patch.object(stations, "load", return_value=[NERO]), \
             mock.patch.object(teleop_cli, "release_check", return_value=(False, "the real arms run only the newest nero-stable")), \
             mock.patch.object(teleop_cli, "check_station") as chk, mock.patch.object(teleop_cli, "legacy") as leg, mock.patch("sys.stderr"):
            self.assertEqual(teleop_cli.main(["record", "nero-lab"]), 1)
        chk.assert_not_called()
        leg.assert_not_called()

    def test_recorded_by_runs_on_the_station(self):
        with mock.patch.object(stations, "load", return_value=[NERO]), mock.patch.object(teleop_cli, "on_station", return_value=0) as on:
            self.assertEqual(teleop_cli.main(["recorded-by", "nero-lab", "nerorec_1", "utsav"]), 0)
        on.assert_called_once_with(NERO, ["--recorded-by", "nerorec_1", "utsav"])
        with mock.patch.object(stations, "load", return_value=[NERO]), mock.patch("sys.stderr"):
            self.assertEqual(teleop_cli.main(["recorded-by", "nero-lab", "nerorec_1"]), 2)
            self.assertEqual(teleop_cli.main(["recorded-by", "mars-lab", "nerorec_1", "utsav"]), 2)

    def test_each_robot_has_its_own_commands(self):
        self.assertEqual(teleop_cli.LEGACY["nero"]["record"], "nero-record")
        self.assertEqual(teleop_cli.LEGACY["yam"]["try"], "yam-try")
        self.assertEqual(teleop_cli.LEGACY["xarm6"]["record"], "record")


@unittest.skipIf(os.name == "nt", "bash")
class Routing(unittest.TestCase):
    """scripts/teleop hands every station command to teleop_cli.py, so a mistyped station name is reported as such;
    only the xArm's own "try|record [minutes]" stays in the bash script (issue #29). Runs scripts/teleop with a PATH
    where python3 only records a call to teleop_cli.py, and adb, ssh and rsync are missing: the old commands then stop
    at their first check ("'adb' is not installed"), before they touch anything."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        b = Path(cls.tmp.name)
        for d in os.environ.get("PATH", "").split(os.pathsep):
            if not os.path.isdir(d):
                continue
            for f in os.listdir(d):
                src, dst = os.path.join(d, f), b / f
                if f in ("adb", "ssh", "rsync", "python3") or dst.exists() or not os.access(src, os.X_OK):
                    continue
                dst.symlink_to(src)
        py = b / "python3"
        py.write_text(f'#!/bin/sh\ncase "$1" in *teleop_cli.py) shift; echo "CLI $*"; exit 0;; esac\nexec "{sys.executable}" "$@"\n')
        py.chmod(0o755)
        cls.env = dict(os.environ, PATH=str(b), HOME=cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_teleop(self, *args: str) -> str:
        r = subprocess.run(["bash", str(ROOT / "scripts" / "teleop"), *args], env=self.env, capture_output=True, text=True, timeout=60)
        return r.stdout + r.stderr

    def test_station_commands_go_to_the_front_end_whatever_follows(self):
        for args in (["record", "nero-lb"], ["try", "xarm"], ["record", "10x"], ["record", "../x"], ["check", "nero-lb"],
                     ["sim"], ["install"], ["practice", "nero-lb", "reach"], ["record", "nero-lab"],
                     ["recorded-by", "nero-lab", "nerorec_1", "utsav"]):
            with self.subTest(args=args):
                self.assertEqual(self.run_teleop(*args).strip(), "CLI " + " ".join(args))

    def test_only_the_xarms_try_and_record_with_minutes_or_nothing_stay_here(self):
        for args in (["record"], ["try"], ["record", "10"], ["try", "5"]):
            with self.subTest(args=args):
                out = self.run_teleop(*args)
                self.assertNotIn("CLI", out)
                self.assertIn("'adb' is not installed", out)


@unittest.skipIf(os.name == "nt", "bash")
class SettingsAddress(unittest.TestCase):
    """the robot's own commands (nero-record, stop) without the front end find the station's address as it would"""

    def address(self, mine: str | None) -> str:
        import shutil
        import subprocess
        with tempfile.TemporaryDirectory() as t:
            p = Path(t)
            (p / "config" / "stations").mkdir(parents=True)
            (p / "scripts" / "ops").mkdir(parents=True)
            shutil.copy(Path(__file__).resolve().parents[1] / "scripts" / "ops" / "settings.sh", p / "scripts" / "ops")
            (p / "config" / "teleop_session.conf").write_text("NERO_LAB_HOST=old@shared\nNERO_LAB_DIR=nero-teleop\n")
            (p / "config" / "stations" / "lab-a.conf").write_text("ROBOT=nero\nHOST=${NERO_LAB_HOST:-}\nDIR=nero-teleop\n")
            if mine is not None:
                (p / "config" / "my_stations.conf").write_text(mine)
            out = subprocess.run(["bash", "-c", '. "$P/scripts/ops/settings.sh" && echo "$NERO_LAB_HOST"'],
                                 env={**os.environ, "P": str(p), "TELEOP_STATION": "lab-a"}, capture_output=True, text=True)
            return out.stdout.strip()

    def test_the_operators_own_line_comes_first(self):
        self.assertEqual(self.address("# mine\nother = x@y\n lab-a = me@100.1.2.3   # the lab\n"), "me@100.1.2.3")

    def test_without_one_the_station_files_address(self):
        self.assertEqual(self.address(None), "old@shared")
        self.assertEqual(self.address("other=x@y\n"), "old@shared")


@unittest.skipIf(os.name == "nt", "bash")
class StationOfTheRobotsOwnCommands(unittest.TestCase):
    """nero-record and the like, without a station's name, take the settings of the robot's one station with real arms"""

    def station(self, *args: str, more: dict[str, str] | None = None, **env: str) -> tuple[int, str]:
        import shutil
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as t:
            p = Path(t)
            (p / "scripts" / "ops").mkdir(parents=True)
            shutil.copy(root / "scripts" / "teleop", p / "scripts")
            shutil.copytree(root / "config" / "stations", p / "config" / "stations")   # the real ones
            (p / "scripts" / "ops" / "settings.sh").write_text('echo "STATION=${TELEOP_STATION:-}"; exit 0\n')
            for name, text in (more or {}).items():
                (p / "config" / "stations" / name).write_text(text)
            base = {k: v for k, v in os.environ.items() if k != "TELEOP_STATION"}
            r = subprocess.run(["bash", str(p / "scripts" / "teleop"), *args], env={**base, **env}, capture_output=True, text=True, timeout=30)
            return r.returncode, r.stdout.strip() + r.stderr.strip()

    def test_a_simulation_only_station_does_not_hide_the_lab(self):
        for command in ("nero-record", "nero-try", "nero-go", "nero-sim", "nero-sync"):
            with self.subTest(command):
                self.assertEqual(self.station(command), (0, "STATION=nero-lab"))
        self.assertEqual(self.station("yam-record"), (0, "STATION=yam-lab"))

    def test_a_named_station_stays(self):
        self.assertEqual(self.station("nero-sim", TELEOP_STATION="nero-test"), (0, "STATION=nero-test"))

    def test_two_with_real_arms_stop_instead_of_running_without_settings(self):
        code, out = self.station("nero-record", more={"nero-two.conf": "ROBOT=nero   # another lab\n"})
        self.assertEqual(code, 2)
        self.assertIn("nero-lab nero-two", out)
        self.assertNotIn("STATION=\n", out)


class SettingsWithoutBash(unittest.TestCase):
    def test_the_shell_reader_matches_bash(self):
        text = 'A=one   # a comment\nB="two words"\nC=${A:-x}-${MISSING:-def}\nD=\'$A literal\'\nexport E=$A\nF=${UNSET-}\necho hi\n'
        v = stations.read_shell_vars(text)
        self.assertEqual((v["A"], v["B"], v["C"], v["D"], v["E"], v["F"]), ("one", "two words", "one-def", "$A literal", "one", ""))
        self.assertNotIn("echo", v)

    def test_station_files_without_bash(self):
        d = Path(tempfile.mkdtemp())
        (d / "st").mkdir()
        (d / "s.conf").write_text("NERO_LAB_HOST=me@10.0.0.5\n")
        (d / "st" / "nero-lab.conf").write_text('TITLE="NERO lab"\nROBOT=nero   # x\nHOST=${NERO_LAB_HOST:-}\nDIR=${NERO_LAB_DIR:-nero-teleop}\n')
        with mock.patch.object(stations.shutil, "which", return_value=None), mock.patch.dict(os.environ, {"HOST": "my-laptop"}):
            (st,) = stations.load(d / "s.conf", d / "st", d / "none", d / "none")
        self.assertEqual((st.title, st.robot, st.host, st.dir, st.port, st.problem), ("NERO lab", "nero", "me@10.0.0.5", "nero-teleop", 8800, ""))


class Reviewers(unittest.TestCase):
    """adding or removing a reviewer asks for the operator's own reviewer key and sends it as input (issue #73)"""

    def setUp(self):
        self.st = stations.Station(name="nero-lab", title="NERO lab", host="tirth@100.64.0.9", dir="nero-teleop", robot="nero")

    def run_it(self, args, key="the-reviewers-key-1234567"):
        with mock.patch.object(teleop_cli.stations, "load", return_value=[self.st]), \
                mock.patch.object(teleop_cli.getpass, "getpass", return_value=key) as ask, \
                mock.patch.object(teleop_cli.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as run:
            code = teleop_cli.reviewers(args)
        return code, ask, run

    def test_add_sends_the_key_as_input_not_in_the_command(self):
        code, ask, run = self.run_it(["nero-lab", "add", "harshad"])
        self.assertEqual(code, 0)
        ask.assert_called_once()
        cmd, kw = run.call_args.args[0], run.call_args.kwargs
        self.assertEqual(kw.get("input"), "the-reviewers-key-1234567\n")
        self.assertNotIn("the-reviewers-key", " ".join(cmd))
        self.assertIn("--add-reviewer", cmd[-1])
        self.assertIn("harshad", cmd[-1])

    def test_list_asks_for_nothing(self):
        code, ask, run = self.run_it(["nero-lab", "list"])
        ask.assert_not_called()
        self.assertEqual(run.call_args.kwargs.get("stdin"), subprocess.DEVNULL)


class OperatorKey(unittest.TestCase):
    """scripts/teleop key <station> (issue #80): the operator key is checked with the station's server, then kept in a
    file only its owner can read; scripts/teleop operators asks for the reviewer key like reviewers does"""

    def setUp(self):
        self.st = stations.Station(name="nero-lab", title="NERO lab", host="tirth@100.64.0.9", dir="nero-teleop", robot="nero")
        self.dir = Path(tempfile.mkdtemp())
        self.env = mock.patch.dict(os.environ, {"TELEOP_KEY_DIR": str(self.dir / "keys")})
        self.env.start()
        self.addCleanup(self.env.stop)

    def run_key(self, typed, answer):
        with mock.patch.object(teleop_cli.stations, "load", return_value=[self.st]), \
                mock.patch.object(teleop_cli.getpass, "getpass", return_value=typed), \
                mock.patch.object(teleop_cli, "ask_station_server", return_value=answer) as ask, \
                mock.patch("builtins.print"), mock.patch("sys.stderr"):
            return teleop_cli.key(["nero-lab"]), ask

    def test_a_known_key_is_saved_for_its_owner_only(self):
        code, ask = self.run_key(" the-operators-key-1234567 ", (200, {"operator": "utsav"}))
        self.assertEqual(code, 0)
        self.assertEqual(ask.call_args.args[1:], ("/api/operator", "the-operators-key-1234567"))
        f = self.dir / "keys" / "nero-lab.key"
        self.assertEqual(f.read_text(), "the-operators-key-1234567\n")
        self.assertEqual(f.stat().st_mode & 0o777, 0o600)
        self.assertEqual(teleop_cli.operator_key("nero-lab"), "the-operators-key-1234567")

    def test_an_unknown_key_is_not_saved(self):
        self.assertEqual(self.run_key("wrong-key-wrong-key-wrong", (401, {}))[0], 1)
        self.assertFalse((self.dir / "keys" / "nero-lab.key").exists())

    def test_without_the_server_it_is_saved_unchecked(self):
        self.assertEqual(self.run_key("the-operators-key-1234567", (0, {}))[0], 0)
        self.assertTrue((self.dir / "keys" / "nero-lab.key").exists())

    def test_operators_sends_the_reviewer_key_as_input(self):
        with mock.patch.object(teleop_cli.stations, "load", return_value=[self.st]), \
                mock.patch.object(teleop_cli.getpass, "getpass", return_value="the-reviewers-key-1234567"), \
                mock.patch.object(teleop_cli.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as run:
            self.assertEqual(teleop_cli.operators(["nero-lab", "add", "utsav"]), 0)
        self.assertEqual(run.call_args.kwargs.get("input"), "the-reviewers-key-1234567\n")
        self.assertNotIn("the-reviewers-key", " ".join(run.call_args.args[0]))
        self.assertIn("--add-operator", run.call_args.args[0][-1])


if __name__ == "__main__":
    unittest.main()


class SettingsLayers(unittest.TestCase):
    """config/teleop_session.conf (shared), config/stations/<station>.conf, config/my_settings.conf (personal)"""

    def setUp(self):
        import shutil as sh
        self.root = Path(tempfile.mkdtemp())
        (self.root / "config" / "stations").mkdir(parents=True)
        (self.root / "scripts" / "ops").mkdir(parents=True)
        sh.copy(Path(__file__).resolve().parents[1] / "scripts" / "ops" / "settings.sh", self.root / "scripts" / "ops")
        self.shared = 'NERO_SPEED=7.5      # speed\nNERO_SPOTS=rackA,rackB\nDEMO_MAX_MIN=5\n'
        (self.root / "config" / "teleop_session.conf").write_text(self.shared)
        (self.root / "config" / "stations" / "nero-lab.conf").write_text(
            'TITLE="NERO lab"\nROBOT=nero\nHOST=${NERO_LAB_HOST:-}\nDIR=nero-teleop\nNERO_SPOTS=\nNERO_THUMBSTICKS=off\n')
        self.p = [mock.patch.object(stations, "SETTINGS", self.root / "config" / "teleop_session.conf"),
                  mock.patch.object(stations, "STATIONS_DIR", self.root / "config" / "stations"),
                  mock.patch.object(stations, "MY_SETTINGS", self.root / "config" / "my_settings.conf"),
                  mock.patch.object(teleop_cli, "ROOT", self.root),
                  mock.patch.object(teleop_cli, "shared_text", lambda: self.shared)]
        for x in self.p:
            x.start()
            self.addCleanup(x.stop)

    def bash(self, station: str) -> str:
        import subprocess
        env = dict(os.environ, P=str(self.root), TELEOP_STATION=station)
        return subprocess.run(["bash", "-c", 'ROBOT=YAM; . "$P/scripts/ops/settings.sh"; '
                               'echo "$NERO_SPEED|$NERO_SPOTS|${NERO_THUMBSTICKS:-}|$DEMO_MAX_MIN|$ROBOT|${TITLE:-}"'],
                              env=env, capture_output=True, text=True).stdout.strip()

    def test_each_layer_over_the_one_before_in_bash_and_in_python(self):
        (self.root / "config" / "my_settings.conf").write_text("NERO_SPEED=10\n")
        self.assertEqual(self.bash(""), "10|rackA,rackB||5|YAM|")
        self.assertEqual(self.bash("nero-lab"), "10||off|5|YAM|")  # the station file's own names stay inside it
        v = teleop_cli.settings_vars("nero-lab")
        self.assertEqual((v["NERO_SPEED"], v["NERO_SPOTS"], v["NERO_THUMBSTICKS"], "TITLE" in v), ("10", "", "off", False))

    def test_move_mine(self):
        import subprocess
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        subprocess.run(["git", "-C", str(self.root), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "x"], check=True)
        (self.root / "config" / "teleop_session.conf").write_text(
            'NERO_SPEED=10      # mine\nNERO_SPOTS=\nDEMO_MAX_MIN=15   # a whole task\nNERO_LAB_HOST=tirth@x\n')
        with mock.patch("builtins.print"):
            self.assertEqual(teleop_cli.move_mine("nero-lab"), 0)
        mine = (self.root / "config" / "my_settings.conf").read_text()
        self.assertIn("NERO_SPEED=10      # mine\n", mine)
        self.assertIn("DEMO_MAX_MIN=15   # a whole task\n", mine)
        self.assertIn("NERO_LAB_HOST=tirth@x\n", mine)
        self.assertNotIn("NERO_SPOTS", mine)  # the station's file sets it the same way
        self.assertEqual((self.root / "config" / "teleop_session.conf").read_text(), self.shared)
        self.assertEqual(len(list((self.root / "run").glob("teleop_session.conf.before_*"))), 1)
        self.assertEqual(self.bash("nero-lab"), "10||off|15|YAM|")  # the same values as before the move


class KeysReachTheStation(unittest.TestCase):
    """the reviewer's key typed here reaches the station PC through ssh's input (issue #92: ssh -n dropped it), with a
    stand-in ssh that does what the real one does with -n (no input for the command) and runs the command here"""

    FAKE_SSH = """#!/usr/bin/env bash
no_input=0
while [ $# -gt 0 ]; do case "$1" in -n) no_input=1; shift;; -o) shift 2;; -*) shift;; *) break;; esac; done
shift   # the host
[ "$no_input" = 1 ] && exec bash -c "$*" < /dev/null
exec bash -c "$*"
"""

    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        (self.d / "scripts").symlink_to(ROOT / "scripts")
        bin_dir = self.d / "bin"
        bin_dir.mkdir()
        (bin_dir / "ssh").write_text(self.FAKE_SSH)
        (bin_dir / "ssh").chmod(0o755)
        p = mock.patch.dict(os.environ, {"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"})
        p.start()
        self.addCleanup(p.stop)
        sys.path.insert(0, str(ROOT / "scripts"))
        import station_server

        self.rkey = station_server.Reviewers(self.d).add("shamir")
        self.st = stations.Station("nero-lab", "NERO", "nero", "lab@10.0.0.9", str(self.d), port=8800)
        p = mock.patch.object(stations, "load", return_value=[self.st])
        p.start()
        self.addCleanup(p.stop)
        self.station_server = station_server

    def test_a_reviewer_gives_out_an_operator_key_from_another_pc(self):
        with mock.patch("getpass.getpass", return_value=self.rkey), mock.patch("sys.stdout"), mock.patch("sys.stderr"):
            self.assertEqual(teleop_cli.main(["operators", "nero-lab", "add", "utsav"]), 0)
        self.assertIn("utsav", self.station_server.Operators(self.d).all())

    def test_a_reviewer_adds_a_reviewer_from_another_pc(self):
        with mock.patch("getpass.getpass", return_value=self.rkey), mock.patch("sys.stdout"), mock.patch("sys.stderr"):
            self.assertEqual(teleop_cli.main(["reviewers", "nero-lab", "add", "harshad"]), 0)
        self.assertIn("harshad", self.station_server.Reviewers(self.d).all())

    def test_a_trainer_signs_off_from_another_pc(self):  # issue #105
        with mock.patch("getpass.getpass", return_value=self.rkey), mock.patch("sys.stdout"), mock.patch("sys.stderr"):
            self.assertEqual(teleop_cli.main(["signoff", "nero-lab", "anna", "--note", "tube to the printer"]), 0)
        e = self.station_server.SignOffs(self.d).of("anna")
        self.assertEqual([(x["what"], x["by"], x["note"]) for x in e], [("passed", "shamir", "tube to the printer")])
        with mock.patch("getpass.getpass", return_value=self.rkey), mock.patch("sys.stdout"), mock.patch("sys.stderr"):
            self.assertEqual(teleop_cli.main(["signoff", "nero-lab", "anna", "--back"]), 0)
        self.assertEqual(self.station_server.SignOffs(self.d).of("anna")[-1]["what"], "back")
        with mock.patch("sys.stderr"):
            self.assertEqual(teleop_cli.main(["signoff", "nero-lab"]), 2)

    def test_a_wrong_key_is_still_refused(self):
        with mock.patch("getpass.getpass", return_value="not-the-key"), mock.patch("sys.stdout"), mock.patch("sys.stderr"):
            self.assertNotEqual(teleop_cli.main(["operators", "nero-lab", "add", "utsav"]), 0)
        self.assertNotIn("utsav", self.station_server.Operators(self.d).all())
