"""The real arms for an operator outside the lab, step B, the operator's side (issue #119): scripts/teleop try|record
<station> from a PC without ssh access asks the station's server, waits for someone at the rig, has the server start
the session, then runs it as usual through the server's port (the camera relay included). Stand-ins only."""

from __future__ import annotations

import io
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

import station_server  # noqa: E402
import teleop_cli  # noqa: E402
from test_remote_real import Tty  # noqa: E402
from test_remote_real_start import ServerStart  # noqa: E402


class Client(ServerStart):
    """remote_session.py real: ask, wait for the rig, start"""

    def client(self, *args):
        kf = self.d / "op.key"
        kf.write_text(self.key)
        url = f"http://127.0.0.1:{self.servers[0].server_address[1]}/"
        return subprocess.Popen([sys.executable, "-u", str(ROOT / "scripts" / "remote_session.py"), "--server", url,
                                 "--key-file", str(kf), *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    def rig(self, answer):
        for _ in range(100):  # until the request is there
            if self.stn.real_request().get("state") == "waiting":
                break
            time.sleep(0.05)
        clean = {k: v for k, v in os.environ.items() if k not in ("SSH_CONNECTION", "SSH_CLIENT")}
        answers = iter(["harshad", answer])
        with mock.patch.dict(os.environ, clean, clear=True), mock.patch("sys.stdin", Tty()), mock.patch("sys.stdout", io.StringIO()):
            station_server.rig_confirm(self.stn, ask=lambda _q: next(answers))

    def test_asked_confirmed_and_started(self):
        n = "nerorec_20261224-111500"
        p = self.client("real", n, "record")
        self.rig("yes")
        out, _ = p.communicate(timeout=60)
        self.assertEqual(p.returncode, 0, out)
        for want in ("Waiting for someone at the arms", "CONFIRMED at the rig by harshad", "BRINGS BOTH ARMS TO READY",
                     "Started on the real arms."):
            self.assertIn(want, out)
        self.assertEqual(self.stn.remote_owner(), "utsav")
        self.assertTrue(self.stn.program_running(n))
        self.assertEqual(self.call("POST", f"/api/session/{n}/stop", self.key)[0], 200)

    def test_refused_at_the_rig_starts_nothing(self):
        p = self.client("real", "nerorec_20261224-111500", "record")
        self.rig("no")
        out, _ = p.communicate(timeout=60)
        self.assertEqual(p.returncode, 3, out)
        self.assertIn("Refused at the rig by harshad", out)
        self.assertFalse((self.d / "logs" / "teleop_args.txt").exists())

    def test_a_failed_start_shows_why(self):
        station_server.SignOffs(self.d).add("failing", "passed", "shamir")
        self.key = station_server.Operators(self.d).add("failing")
        p = self.client("real", "nero_20261224-111500", "try")
        self.rig("yes")
        out, _ = p.communicate(timeout=60)
        self.assertEqual(p.returncode, 2, out)
        self.assertIn("NOT started", out)
        self.assertIn("the left arm has a fault", out)


    def test_ctrl_c_during_the_bring_up_stops_it_once_started(self):
        import signal

        station_server.SignOffs(self.d).add("slow", "passed", "shamir")
        self.key = station_server.Operators(self.d).add("slow")
        n = "nerorec_20261224-111500"
        p = self.client("real", n, "record")
        self.rig("yes")
        for _ in range(100):  # the server is bringing it up
            if (self.d / "logs" / "teleop_args.txt").exists():
                break
            time.sleep(0.05)
        p.send_signal(signal.SIGINT)
        out, _ = p.communicate(timeout=60)
        self.assertEqual(p.returncode, 3, out)
        self.assertIn("Stopped: the lab program brings the arms back to ready", out)
        for _ in range(50):
            if not self.stn.program_running(n):
                break
            time.sleep(0.1)
        self.assertFalse(self.stn.program_running(n))


class RemoteMode(unittest.TestCase):
    """scripts/ops/remote_mode.sh with TELEOP_REAL: the real arms through the server, the camera relay carried"""

    def run_mode(self, tail="", **env):
        bindir = Path(tempfile.mkdtemp())
        (bindir / "python3").write_text('#!/usr/bin/env bash\necho "PY $*"\n')
        (bindir / "python3").chmod(0o755)
        script = ('msg() { echo "$1"; }; P=' + str(ROOT) + '; N=nerorec_1; CONF=${CONF:-}; REC=${REC:-0}; LINK_PORT=1; VIEW_PORT=2; '
                  'SCENE=0; . scripts/ops/remote_mode.sh && echo SOURCED ' + tail)
        with tempfile.NamedTemporaryFile("w", suffix=".key", delete=False) as kf:
            kf.write("k" * 40)
        e = {"PATH": f"{bindir}:{os.environ['PATH']}", "TELEOP_SERVER": "http://x:8800/", "TELEOP_KEY_FILE": kf.name, **env}
        return subprocess.run(["bash", "-c", script], cwd=ROOT, env=e, capture_output=True, text=True)

    def test_real_sessions_are_allowed_with_their_confirmation(self):
        ok = {"TELEOP_REAL": "record", "CONF": "confirm.txt", "REC": "1"}
        r = self.run_mode("; lab_start; (lab_tunnel); lab_confirm && echo CONFIRM-NOOP; lab_demos_line || echo NO-DEMOS-LINE", **ok)
        self.assertIn("SOURCED", r.stdout, r.stdout + r.stderr)
        self.assertIn("PY -u " + str(ROOT / "scripts" / "remote_session.py") + " --server http://x:8800/", r.stdout)
        self.assertIn("real nerorec_1 record", r.stdout)
        self.assertRegex(r.stdout, r"station_tunnel\.py .* 1:28766 2:28767 18091:28090")
        self.assertIn("CONFIRM-NOOP", r.stdout)
        self.assertIn("NO-DEMOS-LINE", r.stdout)
        for bad in ({"REC": "0"}, {"CONF": ""}, {"TELEOP_REAL": "yes"}, {"TELEOP_REAL": "try"}):
            self.assertNotIn("SOURCED", self.run_mode(**{**ok, **bad}).stdout, bad)
        self.assertIn("SOURCED", self.run_mode(TELEOP_REAL="try", CONF="c.txt", REC="0").stdout)

    def test_practice_carries_no_camera_relay(self):
        r = self.run_mode("; (lab_tunnel)", TELEOP_PRACTICE="pick")
        self.assertIn("SOURCED", r.stdout, r.stderr)
        self.assertNotIn("28090", r.stdout)


class FrontEnd(unittest.TestCase):
    """scripts/teleop record <station> --remote: the plain warning, a yes, then the session through the server"""

    def setUp(self):
        import dataclasses

        # (the repository has no station addresses: each PC adds its own, config/my_stations.conf)
        self.st = dataclasses.replace(next(s for s in teleop_cli.stations.load() if s.name == "nero-lab"),
                                      host="operator@station.invalid", problem="")
        p = mock.patch.object(teleop_cli.stations, "load", return_value=[self.st])
        p.start()
        self.addCleanup(p.stop)

    def test_record_through_the_server_after_a_yes(self):
        with mock.patch.object(teleop_cli, "remote_checks", return_value=([], "utsav")), \
             mock.patch.object(teleop_cli, "legacy", return_value=0) as legacy, \
             mock.patch.object(teleop_cli, "find_adb", return_value="adb"), \
             mock.patch.object(teleop_cli, "release_check", side_effect=AssertionError("not for a remote session")), \
             mock.patch("builtins.input", return_value="y"), mock.patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(teleop_cli.main(["record", "nero-lab", "--remote"]), 0)
        mode, env = legacy.call_args[0][1], legacy.call_args[0][3]
        self.assertEqual(mode, "record")
        self.assertEqual((env["TELEOP_REMOTE"], env["TELEOP_REAL"], env["OPERATOR_NAME"]), ("1", "record", "utsav"))
        self.assertIn("THE REAL NERO ARMS WILL MOVE", out.getvalue())
        self.assertIn("scripts/teleop rig nero-lab", out.getvalue())

    def test_nothing_is_asked_without_a_yes(self):
        with mock.patch.object(teleop_cli, "remote_checks", return_value=([], "utsav")), \
             mock.patch.object(teleop_cli, "legacy") as legacy, mock.patch("builtins.input", return_value=""), \
             mock.patch("sys.stdout", io.StringIO()):
            self.assertEqual(teleop_cli.remote_real(self.st, "try"), 1)
        legacy.assert_not_called()

    def test_the_session_script_needs_the_matching_kind(self):
        bindir = Path(tempfile.mkdtemp())  # an adb (the headset's tool) for the script's own tool check
        (bindir / "adb").write_text("#!/bin/sh\nexit 0\n")
        (bindir / "adb").chmod(0o755)
        env = dict(os.environ, PATH=f"{bindir}:{os.environ['PATH']}", TELEOP_REMOTE="1", TELEOP_REAL="try", TELEOP_STATION="nero-lab", TELEOP_STATION_ROBOT="nero",
                   TELEOP_STATION_HOST="someone@elsewhere.invalid", TELEOP_NO_MY_SETTINGS="1")
        r = subprocess.run(["bash", str(ROOT / "scripts" / "teleop"), "nero-record"], env=env, capture_output=True, text=True,
                           timeout=60, stdin=subprocess.DEVNULL)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("needs TELEOP_REAL=record", r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
