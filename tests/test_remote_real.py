"""The real arms for an operator outside the lab, step A (issue #110): asked through the station's server by an
operator whose Level 2 a trainer signed off, one request at a time, waiting for someone at the station PC to confirm
it at its own keyboard (scripts/teleop rig), refused over ssh. Nothing starts yet."""

from __future__ import annotations

import io
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

import remote_session  # noqa: E402
import station_server  # noqa: E402
from test_remote_sessions import ServerHarness  # noqa: E402


class Tty(io.StringIO):
    def isatty(self):
        return True


class RealArms(ServerHarness):
    def setUp(self):
        super().setUp()
        station_server.SignOffs(self.d).add("utsav", "passed", "shamir", "tube to the printer")

    def rig(self, *answers, env=None):
        it = iter(answers)
        clean = {k: v for k, v in os.environ.items() if k not in ("SSH_CONNECTION", "SSH_CLIENT")}
        with mock.patch.dict(os.environ, env if env is not None else clean, clear=True), \
                mock.patch("sys.stdin", Tty()), mock.patch("sys.stdout", io.StringIO()) as out, mock.patch("sys.stderr", io.StringIO()) as err:
            code = station_server.rig_confirm(self.stn, ask=lambda _q: next(it))
        return code, out.getvalue() + err.getvalue()

    def whats(self):
        return [e["what"] for e in self.stn.operator_keys.entries()]

    def test_asked_confirmed_at_the_rig_and_logged(self):
        code, a = self.call("POST", "/api/real", self.key, {"kind": "record"})
        self.assertEqual(code, 202, a)
        rid = a["request"]
        self.assertEqual(self.call("GET", f"/api/real/{rid}", self.key)[1]["state"], "waiting")
        code, out = self.rig("harshad", "yes")
        self.assertEqual(code, 0, out)
        self.assertIn("utsav asks for the REAL NERO ARMS (recording demos)", out)
        self.assertIn("with the e-stop in reach", out)
        st = self.call("GET", f"/api/real/{rid}", self.key)[1]
        self.assertEqual((st["state"], st["by"]), ("confirmed", "harshad"))
        self.assertIn("/start", st["next"])
        self.assertIn("real arms asked for (record): waiting for someone at the rig", self.whats())
        self.assertIn("real arms CONFIRMED at the rig by harshad for utsav (record)", self.whats())
        # one at a time: busy while one is confirmed
        self.assertEqual(self.call("POST", "/api/real", self.key, {"kind": "try"})[0], 409)

    def test_a_no_at_the_rig_refuses_it(self):
        rid = self.call("POST", "/api/real", self.key, {"kind": "try"})[1]["request"]
        code, out = self.rig("harshad", "no")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.call("GET", f"/api/real/{rid}", self.key)[1]["state"], "refused")
        self.assertIn("real arms refused at the rig by harshad for utsav (try)", self.whats())
        self.assertEqual(self.call("POST", "/api/real", self.key, {"kind": "try"})[0], 202)  # can ask again

    def test_never_over_ssh_or_without_a_keyboard(self):
        self.call("POST", "/api/real", self.key, {"kind": "record"})
        code, out = self.rig("harshad", "yes", env=dict(os.environ, SSH_CONNECTION="1.2.3.4 5 6.7.8.9 22"))
        self.assertEqual(code, 3)
        self.assertIn("not over ssh", out)
        self.assertEqual(self.stn.real_request()["state"], "waiting")

    def test_only_with_level2_signed_off(self):
        code, a = self.call("POST", "/api/real", self.other, {"kind": "record"})  # mallory: never signed off
        self.assertEqual(code, 403)
        self.assertIn("Level 2 signed off", a["error"])
        station_server.SignOffs(self.d).add("utsav", "back", "shamir", "an arm hit the rack")
        self.assertEqual(self.call("POST", "/api/real", self.key, {"kind": "record"})[0], 403)  # sent back: not now
        self.assertEqual(self.call("POST", "/api/real", None, {"kind": "record"})[0], 401)
        self.assertEqual(self.call("POST", "/api/real", self.key, {"kind": "anything"})[0], 400)

    def test_someone_elses_request_is_not_theirs(self):
        station_server.SignOffs(self.d).add("mallory", "passed", "shamir")
        rid = self.call("POST", "/api/real", self.key, {"kind": "record"})[1]["request"]
        self.assertEqual(self.call("GET", f"/api/real/{rid}", self.other)[0], 404)
        self.assertEqual(self.call("POST", f"/api/real/{rid}/cancel", self.other)[0], 404)
        self.assertEqual(self.call("POST", "/api/real", self.other, {"kind": "record"})[0], 409)  # busy

    def test_it_expires_and_can_be_cancelled(self):
        rid = self.call("POST", "/api/real", self.key, {"kind": "record"})[1]["request"]
        self.assertEqual(self.call("POST", f"/api/real/{rid}/cancel", self.key)[0], 200)
        self.assertEqual(self.rig("harshad", "yes")[0], 0)  # nothing waits any more: nothing confirmed
        self.assertEqual(self.stn.real_request()["state"], "cancelled")
        with mock.patch.object(station_server.Station, "REAL_WAIT_S", 0):
            rid = self.call("POST", "/api/real", self.key, {"kind": "record"})[1]["request"]
        time.sleep(0.05)
        self.assertEqual(self.call("GET", f"/api/real/{rid}", self.key)[1]["state"], "expired")
        self.assertIn("real arms: the request expired, nobody confirmed it at the rig", self.whats())

    def test_the_operators_pc_waits_for_the_answer(self):
        out = io.StringIO()
        answered = []

        def at_the_rig(_s):  # instead of waiting: someone at the rig answers while the operator's PC waits
            if not answered:
                answered.append(self.rig("harshad", "yes"))

        code = remote_session.ask_real(self.base + "/", self.key, "record", out=out, sleep=at_the_rig)
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn("Waiting for someone at the arms to confirm it at the station PC", out.getvalue())
        self.assertIn("CONFIRMED at the rig by harshad", out.getvalue())
        self.stn.answer_real(False, "x", "")  # (it is confirmed: nothing changes)
        out = io.StringIO()
        self.assertEqual(remote_session.ask_real(self.base + "/", self.other, "record", out=out, sleep=lambda _s: None), 2)
        self.assertIn("Level 2 signed off", out.getvalue())



class SimulationOnlyStation(ServerHarness):
    """a station with REAL_ARMS=no in its file (issue #179: a test station with no robot) refuses the real arms, through
    its server and from the front end, even for an operator whose Level 2 is signed off"""

    def test_its_server_refuses_a_request_for_the_real_arms(self):
        station_server.SignOffs(self.d).add("utsav", "passed", "shamir", "tube to the printer")
        self.stn.real_arms = "no"
        code, a = self.call("POST", "/api/real", self.key, {"kind": "try"})
        self.assertEqual(code, 400, a)
        self.assertIn("simulation-only station", a["error"])
        self.assertEqual(self.stn.real_request(), {})

    def test_the_station_file_sets_it(self):
        conf = self.d / "config" / "stations"
        conf.mkdir(parents=True, exist_ok=True)
        (conf / "simtest.conf").write_text('TITLE="a test"\nROBOT=nero\nREAL_ARMS=no   # no robot here\n')
        self.assertEqual(station_server.Station("simtest", self.d).real_arms, "no")
        self.assertEqual(self.stn.real_arms, "yes")

    def test_the_front_end_refuses_try_and_record(self):
        import stations
        import teleop_cli

        st = stations.Station("nero-test", "NERO test", "nero", "localhost", "nero-test")
        for mode in ("try", "record"):
            with mock.patch.object(stations, "load", return_value=[st]), \
                    mock.patch.object(teleop_cli, "settings_vars", return_value={"REAL_ARMS": "no"}), \
                    mock.patch.object(teleop_cli, "remote_real", side_effect=AssertionError("asked the server")), \
                    mock.patch("sys.stderr", io.StringIO()) as err:
                self.assertEqual(teleop_cli.main([mode, "nero-test", "--remote"]), 2)
            self.assertIn("simulation-only station", err.getvalue())

    def test_its_check_does_not_look_for_arms_or_cameras(self):
        import stations
        import teleop_cli

        st = stations.Station("nero-test", "NERO test", "nero", "localhost", "nero-test")
        up = stations.Status(online=True, installed="abc 2026-12-28")
        with mock.patch.object(stations, "load", return_value=[st]), mock.patch.object(teleop_cli, "probe", return_value=up, create=True), \
                mock.patch.object(teleop_cli, "settings_vars", return_value={"REAL_ARMS": "no"}), \
                mock.patch.object(teleop_cli, "check_robot", side_effect=AssertionError("looked for arms")), \
                mock.patch.object(teleop_cli, "check_cameras", side_effect=AssertionError("looked for cameras")), \
                mock.patch.object(teleop_cli, "check_headset", return_value=[]), \
                mock.patch("builtins.print") as pr, mock.patch("sys.stderr", io.StringIO()):
            try:
                teleop_cli.main(["check", "nero-test"])
            except AssertionError:
                raise
            except Exception:  # noqa: BLE001 (the rest of the check needs a real station; only the arms and cameras matter)
                pass
        self.assertIn("simulation-only station", "\n".join(" ".join(map(str, c.args)) for c in pr.call_args_list))

    def test_the_test_station_file_in_the_repository_is_simulation_only(self):
        f = ROOT / "config" / "stations" / "nero-test.conf"
        self.assertIn("\nREAL_ARMS=no", f.read_text())
        self.assertEqual(station_server.Station("nero-test", ROOT).real_arms, "no")
if __name__ == "__main__":
    unittest.main()
