"""The station's demos page is brought back when its service is installed but stopped (issue #51): the station probe
reads its state, `scripts/teleop check` and the front end's session start start it again, and so does each robot's own
session start (scripts/teleop demos_page_up). Nothing is contacted: the station and its systemd are faked."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import stations  # noqa: E402
import teleop_cli  # noqa: E402

NERO = stations.Station("nero-lab", "NERO lab", "nero", "tirth@nero-lab", "nero-teleop")


class Probe(unittest.TestCase):
    def test_the_page_state_is_read_after_the_sessions(self):
        s = stations.status(NERO, True, "abc 2026-12-22, installed by x\n--ps--\n--page--\ninactive\n", "")
        self.assertEqual((s.installed, s.page), ("abc 2026-12-22, installed by x", "inactive"))
        self.assertEqual(stations.status(NERO, True, "abc\n--ps--\n", "").page, "")  # an older probe: not read

    @unittest.skipIf(shutil.which("bash") is None, "needs bash")
    def test_the_probe_says_none_where_no_page_is_installed(self):
        with mock.patch.dict(os.environ, {"HOME": str(Path(__file__).parent)}):  # a home without the service file
            ok, out, _ = stations.probe("localhost", "no-such-dir")
        self.assertTrue(ok)
        self.assertEqual(out.rpartition("--page--\n")[2].partition("--bookings--")[0].strip(), "none")


class Check(unittest.TestCase):
    def check(self, status: stations.Status, after: str = "active"):
        with mock.patch.object(stations, "check", return_value=status), \
             mock.patch.object(stations, "start_page", return_value=after) as start, \
             mock.patch.object(teleop_cli, "this_checkout", return_value=("abc", False)):
            out, _ = teleop_cli.check_station(NERO)
        return [c.what for c in out if "demos page" in c.what], start

    def test_a_stopped_page_is_started_again_and_said(self):
        said, start = self.check(stations.Status(True, installed="abc", page="inactive"))
        start.assert_called_once_with(NERO)
        self.assertEqual(said, ["its demos page was down: started it again"])

    def test_a_page_that_does_not_start_is_said_with_what_to_do(self):
        said, _ = self.check(stations.Status(True, installed="abc", page="failed"), after="failed")
        self.assertEqual(said, ["its demos page is down (failed) and did not start"])

    def test_nothing_is_done_when_it_runs_or_is_not_installed(self):
        for st in (stations.Status(True, installed="abc", server="http://x:8800/"),  # it answered
                   stations.Status(True, installed="abc", page="active"),
                   stations.Status(True, installed="abc", page="none")):
            with self.subTest(status=st):
                said, start = self.check(st)
                start.assert_not_called()
                self.assertEqual(said, [])


@unittest.skipIf(shutil.which("bash") is None, "needs bash")
class SessionStart(unittest.TestCase):
    def run_fn(self, answer: str) -> str:
        fn, keep = [], False
        for line in (ROOT / "scripts" / "teleop").read_text().splitlines():
            keep = keep or line.startswith("demos_page_up() ")
            if keep:
                fn.append(line)
                if line == "}":
                    break
        script = 'note() { echo "  - $*"; }\nlab() { echo "$ANSWER"; }\n' + "\n".join(fn) + "\ndemos_page_up; echo GOES ON"
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                           env=dict(os.environ, ANSWER=answer, LAB_DIR="nero-teleop"))
        return r.stdout

    def test_it_says_what_it_did_and_the_session_goes_on(self):
        self.assertIn("the demos page was down: started it again", self.run_fn("started"))
        self.assertIn("did not start (on the lab PC: scripts/ops/station_service.sh status, in ~/nero-teleop)", self.run_fn("failed"))
        self.assertEqual(self.run_fn("").strip(), "GOES ON")
        self.assertIn("GOES ON", self.run_fn("failed"))

    def test_every_robots_session_start_runs_it(self):
        text = (ROOT / "scripts" / "teleop").read_text()
        for label in ("nero-try|nero-record)", "yam-try|yam-record)", "session() {"):
            with self.subTest(command=label):
                start = text.index(label)
                self.assertIn("demos_page_up", text[start:text.index("\n", text.index("lab_check", start))])


class Service(unittest.TestCase):
    def test_the_service_restarts_after_any_stop_of_the_program(self):
        self.assertIn("Restart=always", (ROOT / "scripts" / "ops" / "station_service.sh").read_text())


if __name__ == "__main__":
    unittest.main()
