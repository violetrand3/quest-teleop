"""scripts/teleop practice from a PC without ssh access, through the station's server (issue #89)."""
from __future__ import annotations

import io
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))
import remote_session  # noqa: E402
import station_server  # noqa: E402
import stations  # noqa: E402
import teleop_cli  # noqa: E402
from test_remote_sessions import RemoteSessions  # noqa: E402


class Client(RemoteSessions):
    """scripts/remote_session.py, the operator PC's end, against a real station server and a stand-in lab program"""

    def run_client(self, *args, key=None):
        kf = self.d / "my.key"
        kf.write_text((key or self.key) + "\n")
        out = io.StringIO()
        with mock.patch("sys.stdout", out), mock.patch("sys.stderr", io.StringIO()):
            rc = remote_session.main(["--server", self.base, "--key-file", str(kf), *args])
        return rc, out.getvalue()

    # the server's own tests are in test_remote_sessions: not again here
    test_an_operator_starts_watches_and_stops_a_practice_session = None
    test_refused_without_a_key_for_others_and_while_busy = None
    test_a_start_that_fails_says_why_and_leaves_nothing_running = None
    test_refused_while_a_session_started_over_ssh_runs = None
    test_only_nero_stations_for_now = None

    def test_start_with_this_pcs_session_name_follow_enter_and_stop(self):
        n = "nerosim_20261223-101500"
        self.assertEqual(self.run_client("start", n, "pick")[0], 0)
        self.assertEqual(self.stn.remote_owner(), "utsav")
        self.assertEqual(self.run_client("running", n)[0], 0)
        got = io.StringIO()
        t = threading.Thread(target=remote_session.follow, args=(self.base, self.key, n, got, 0.05))
        t.start()
        for _ in range(100):
            if "Listening on" in got.getvalue():
                break
            time.sleep(0.05)
        self.assertEqual(self.run_client("enter", n)[0], 0)
        for _ in range(100):
            if "ENTER" in got.getvalue():
                break
            time.sleep(0.05)
        self.assertEqual(self.run_client("stop", n)[0], 0)
        t.join(10)
        self.assertFalse(t.is_alive(), "follow did not end with the program")
        self.assertIn("Listening on", got.getvalue())
        self.assertIn("ENDING: the operator stopped", got.getvalue())  # all of it, to the end
        self.assertEqual(self.run_client("running", n)[0], 1)

    def test_a_used_or_odd_session_name_is_refused(self):
        rc, out = self.run_client("start", "nerosim_1; rm -rf ~", "pick")
        self.assertEqual(rc, 2)
        self.assertIn("not a new simulation session's name", out)
        n = "nerosim_20261223-101501"
        self.assertEqual(self.run_client("start", n, "reach")[0], 0)
        self.run_client("stop", n)
        for _ in range(50):
            if not self.stn.program_running(n):
                break
            time.sleep(0.05)
        rc, out = self.run_client("start", n, "reach")  # its console is there: not new
        self.assertEqual(rc, 2)

    def test_another_operators_key_reaches_nothing(self):
        n = "nerosim_20261223-101502"
        self.assertEqual(self.run_client("start", n, "pick")[0], 0)
        self.assertEqual(self.run_client("stop", n, key=self.other)[0], 1)
        self.assertEqual(self.run_client("running", n, key=self.other)[0], 1)
        self.assertEqual(self.run_client("running", n)[0], 0)  # still running: mallory's stop did nothing
        self.run_client("stop", n)


class SessionScript(unittest.TestCase):
    """scripts/ops/yam_session.sh does every lab action through one function, which remote_mode.sh replaces"""

    def test_no_lab_action_outside_its_function(self):
        lines = (ROOT / "scripts" / "ops" / "yam_session.sh").read_text().splitlines()
        direct = [ln for ln in lines if re.search(r'\bssh "\$\{SSHO', ln) and not re.match(r"\s*lab_\w+\(\) \{", ln)
                  and "^demos:" not in ln]  # (the demos' line: recording sessions only, never remote)
        self.assertEqual(direct, [])
        remote = (ROOT / "scripts" / "ops" / "remote_mode.sh").read_text()
        for f in ("lab_has_python", "lab_start", "lab_follow", "lab_running", "lab_enter", "lab_stop", "lab_end_lines",
                  "lab_tunnel"):
            self.assertIn(f"{f}() {{", "\n".join(lines))
            self.assertIn(f"{f}() {{", remote)
        code = "\n".join(ln.split("#", 1)[0] for ln in remote.splitlines())
        self.assertNotRegex(code, r"(^|[;&|{(]\s*|\bexec\s+)ssh\b")  # no ssh command (the word in messages is fine)

    def source_remote(self, **env):
        script = ('msg() { echo "$1"; }; P=' + str(ROOT) + '; N=nerosim_1; CONF=${CONF:-}; REC=${REC:-0}; '
                  '. scripts/ops/remote_mode.sh && echo SOURCED "$TUNNEL_MARK"')
        e = {"PATH": os.environ["PATH"], **env}
        return subprocess.run(["bash", "-c", script], cwd=ROOT, env=e, capture_output=True, text=True)

    def test_remote_mode_is_practice_in_the_simulation_only(self):
        with tempfile.NamedTemporaryFile("w", suffix=".key") as kf:
            kf.write("k" * 40)
            kf.flush()
            ok = {"TELEOP_SERVER": "http://x:8800/", "TELEOP_KEY_FILE": kf.name, "TELEOP_PRACTICE": "pick"}
            self.assertIn("SOURCED station_tunnel.py", self.source_remote(**ok).stdout)
            for bad in ({"CONF": "confirm.txt"}, {"REC": "1"}, {"TELEOP_PRACTICE": ""}, {"TELEOP_PRACTICE": "pick;id"},
                        {"TELEOP_SERVER": ""}, {"TELEOP_KEY_FILE": "/nonexistent"}):
                r = self.source_remote(**{**ok, **bad})
                self.assertNotIn("SOURCED", r.stdout, bad)


class Choice(unittest.TestCase):
    """scripts/teleop practice goes through the station's server only with an operator key and no ssh access, or --remote"""

    def setUp(self):
        self.st = stations.Station("nero-lab", "NERO", "nero", "lab@10.0.0.9", "nero-teleop", port=8800)
        p = mock.patch.object(stations, "load", return_value=[self.st])
        p.start()
        self.addCleanup(p.stop)
        for name in ("settings_vars",):
            p = mock.patch.object(teleop_cli, name, return_value={})
            p.start()
            self.addCleanup(p.stop)

    def run_main(self, argv, key="", ssh=True):
        with mock.patch.object(teleop_cli, "operator_key", return_value=key), \
             mock.patch.object(teleop_cli, "ssh_works", return_value=ssh), \
             mock.patch.object(teleop_cli, "remote_practice", return_value=7) as rp, \
             mock.patch.object(teleop_cli, "check_station", side_effect=RuntimeError("the ssh way")):
            try:
                rc = teleop_cli.main(argv)
            except RuntimeError:
                rc = "ssh way"
        return rc, rp

    def test_the_choice(self):
        self.assertEqual(self.run_main(["practice", "nero-lab", "pick"], key="k", ssh=False)[0], 7)  # a remote trainee
        self.assertEqual(self.run_main(["practice", "nero-lab", "pick"], key="k", ssh=True)[0], "ssh way")  # lab member
        self.assertEqual(self.run_main(["practice", "nero-lab", "pick"], key="", ssh=False)[0], "ssh way")  # no key: as before
        self.assertEqual(self.run_main(["practice", "nero-lab", "pick", "--remote"], key="k", ssh=True)[0], 7)
        self.assertEqual(self.run_main(["sim", "nero-lab"], key="k", ssh=False)[0], "ssh way")  # only practice goes remote


if __name__ == "__main__":
    unittest.main()
