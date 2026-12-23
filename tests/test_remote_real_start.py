"""The real arms for an operator outside the lab, step B (issue #117): a request someone at the rig confirmed is started
by the station's server, which runs the station PC's own checkout's scripts/teleop nero-record (or nero-try) in its
server mode, with the station's own settings; the session's camera relay is carried for it; its videos are made at the
end. Everything with stand-ins: no arm, no camera, no lab program."""

from __future__ import annotations

import io
import json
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
from test_remote_real import Tty  # noqa: E402
from test_remote_sessions import ServerHarness  # noqa: E402

# a stand-in for the checkout's scripts/teleop in its server mode: checks what the server gives it, then starts the
# stand-in lab program in the installed copy as server_start_program does
FAKE_TELEOP = r'''#!/usr/bin/env bash
[ "$TELEOP_SERVER_START" = 1 ] && [ "$TELEOP_NO_MY_SETTINGS" = 1 ] && [ "$TELEOP_STATION_HOST" = localhost ] || { echo "wrong environment"; exit 9; }
echo "$1 $TELEOP_SESSION $OPERATOR_NAME $TELEOP_STATION $TELEOP_STATION_DIR" > "$INSTALLED/logs/teleop_args.txt"
cp "$TELEOP_CONFIRM_FILE" "$INSTALLED/logs/seen_confirm.txt"
[ "$OPERATOR_NAME" = failing ] && { echo "STOP: the left arm has a fault"; exit 2; }
[ "$OPERATOR_NAME" = slow ] && sleep 3   # (the bring-up takes a while)
# racy: the pid is written a second before the process becomes the program (as the start script does, a moment)
w=$([ "$OPERATOR_NAME" = racy ] && echo 1 || echo 0)
cd "$INSTALLED" && (nohup setsid bash -c "echo \$\$ > logs/yam_pid_$TELEOP_SESSION; sleep $w; exec python3 -u scripts/yam_live.py" > logs/yam_$TELEOP_SESSION.console.txt 2>&1 < /dev/null &)
[ "$OPERATOR_NAME" = racy ] && { echo "STARTED $TELEOP_SESSION"; exit 0; }   # (the old check: the pid file only)
for i in $(seq 1 30); do [ -s "$INSTALLED/logs/yam_pid_$TELEOP_SESSION" ] && break; sleep 0.1; done
[ "$OPERATOR_NAME" = halfway ] && { sleep 0.5; echo "STOP: something after the start failed"; exit 2; }   # started, then failed
[ -s "$INSTALLED/logs/yam_pid_$TELEOP_SESSION" ] && { echo "STARTED $TELEOP_SESSION"; exit 0; }
exit 3
'''


class ServerStart(ServerHarness):
    def setUp(self):
        super().setUp()
        self.home = Path(tempfile.mkdtemp())
        t = self.home / "quest-xarm-teleop" / "scripts" / "teleop"
        t.parent.mkdir(parents=True)
        t.write_text(FAKE_TELEOP)
        (self.d / "logs").mkdir(exist_ok=True)
        for p in (mock.patch.object(Path, "home", return_value=self.home), mock.patch.dict(os.environ, {"INSTALLED": str(self.d)}),
                  mock.patch.object(station_server.Station, "make_videos")):
            p.start()
            self.addCleanup(p.stop)
        self.stn.robot = "nero"
        station_server.SignOffs(self.d).add("utsav", "passed", "shamir")

    def confirmed(self, kind="record", key=None):
        code, a = self.call("POST", "/api/real", key or self.key, {"kind": kind})
        self.assertEqual(code, 202, a)
        clean = {k: v for k, v in os.environ.items() if k not in ("SSH_CONNECTION", "SSH_CLIENT")}
        answers = iter(["harshad", "yes"])
        with mock.patch.dict(os.environ, clean, clear=True), mock.patch("sys.stdin", Tty()), mock.patch("sys.stdout", io.StringIO()):
            station_server.rig_confirm(self.stn, ask=lambda _q: next(answers))
        return a["request"]

    def test_a_confirmed_request_is_started_and_carries_its_cameras(self):
        rid = self.confirmed()
        n = "nerorec_20261224-101500"
        code, a = self.call("POST", f"/api/real/{rid}/start", self.key, {"session": n})
        self.assertEqual(code, 200, a)
        self.assertEqual((self.d / "logs" / "teleop_args.txt").read_text().split(),
                         ["nero-record", n, "utsav", "nero-lab", self.d.name])
        confirm = (self.d / "logs" / "seen_confirm.txt").read_text()
        for want in ("Remote operator utsav", "confirmed at the station PC's own keyboard by harshad", "e-stop in reach"):
            self.assertIn(want, confirm)
        self.assertEqual(self.stn.remote_owner(), "utsav")
        self.assertEqual(json.loads(self.stn.remote_file.read_text())["kind"], "real")
        self.assertEqual(self.stn.real_request()["state"], "started")
        self.assertIn("remote session started: real arms (record)", [e["what"] for e in self.stn.operator_keys.entries()])
        # the console, Enter and stop work as for practice; the stop ends the program (it parks the arms: yam_live.py)
        self.wait_for(n, "Listening on")
        self.assertEqual(self.call("POST", f"/api/session/{n}/stop", self.key)[0], 200)
        for _ in range(50):
            if not self.stn.program_running(n):
                break
            time.sleep(0.1)
        self.assertEqual(self.stn.remote_owner(), "")
        station_server.Station.make_videos.assert_called_with(n)

    def test_the_camera_relay_is_carried_only_for_a_real_session(self):
        self.stn.remote_file.write_text(json.dumps({"operator": "utsav", "session": "x", "kind": "real"}))
        with mock.patch.object(station_server.Station, "remote_owner", return_value="utsav"):
            for kind, port, opens in (("real", station_server.RELAY_PORT, True), ("", station_server.RELAY_PORT, False),
                                      ("real", 22, False)):
                self.stn.remote_file.write_text(json.dumps({"operator": "utsav", "session": "x", "kind": kind}))
                with self.subTest(kind=kind, port=port):
                    code = self.tunnel_code(port)
                    self.assertEqual(code != 403, opens, code)

    def tunnel_code(self, port):
        import http.client

        c = http.client.HTTPConnection("127.0.0.1", self.servers[0].server_address[1], timeout=5)
        c.request("GET", f"/tunnel/{port}", headers={"Authorization": f"Bearer {self.key}", "Upgrade": "teleop-tunnel",
                                                     "Connection": "Upgrade"})
        code = c.getresponse().status
        c.close()
        return code

    def test_only_confirmed_in_time_and_with_a_session_name_of_its_kind(self):
        rid = self.call("POST", "/api/real", self.key, {"kind": "record"})[1]["request"]
        self.assertEqual(self.call("POST", f"/api/real/{rid}/start", self.key, {"session": "nerorec_20261224-101500"})[0], 409)  # waiting
        self.stn.cancel_real(rid, "utsav", "")
        rid = self.confirmed("try")
        self.assertEqual(self.call("POST", f"/api/real/{rid}/start", self.key, {"session": "nerorec_20261224-101500"})[0], 400)  # try: nero_
        self.assertEqual(self.call("POST", f"/api/real/{rid}/start", self.other, {"session": "nero_20261224-101500"})[0], 404)
        with mock.patch.object(station_server.Station, "REAL_START_S", -1):
            self.assertEqual(self.call("POST", f"/api/real/{rid}/start", self.key, {"session": "nero_20261224-101500"})[0], 409)
        self.assertEqual(self.stn.real_request()["state"], "expired")
        self.assertFalse((self.d / "logs" / "teleop_args.txt").exists())  # nothing was run

    def test_a_failed_start_says_why_and_lapses(self):
        station_server.SignOffs(self.d).add("failing", "passed", "shamir")
        key = station_server.Operators(self.d).add("failing")
        rid = self.confirmed(key=key)
        code, a = self.call("POST", f"/api/real/{rid}/start", key, {"session": "nerorec_20261224-101500"})
        self.assertEqual(code, 500)
        self.assertIn("the left arm has a fault", a["output"])
        self.assertEqual(self.stn.real_request()["state"], "failed")
        self.assertEqual(self.stn.remote_owner(), "")


    def started_as(self, name):
        station_server.SignOffs(self.d).add(name, "passed", "shamir")
        key = station_server.Operators(self.d).add(name)
        rid = self.confirmed("try", key=key)
        return key, self.call("POST", f"/api/real/{rid}/start", key, {"session": "nero_20261224-014311"})

    def test_a_program_that_becomes_itself_a_moment_later_is_started(self):
        key, (code, a) = self.started_as("racy")  # 2026-12-24: called not started, and left running without its operator
        self.assertEqual(code, 200, a)
        self.assertTrue(self.stn.program_running("nero_20261224-014311"))
        self.assertEqual(self.stn.remote_owner(), "racy")
        self.call("POST", "/api/session/nero_20261224-014311/stop", key)

    def test_a_failed_start_stops_what_it_did_start(self):
        _, (code, a) = self.started_as("halfway")
        self.assertEqual(code, 500, a)
        for _ in range(50):
            if not self.stn.program_running("nero_20261224-014311"):
                break
            time.sleep(0.1)
        self.assertFalse(self.stn.program_running("nero_20261224-014311"))
        whats = [e["what"] for e in self.stn.operator_keys.entries()]
        self.assertIn("real arms: the lab program that did start was stopped (it parks the arms)", whats)


class ServerMode(unittest.TestCase):
    """scripts/teleop nero-record's server mode refuses anywhere but the station PC itself, and the program's start"""

    def test_only_at_the_station_pc(self):
        env = dict(os.environ, TELEOP_SERVER_START="1", TELEOP_STATION="nero-lab", TELEOP_STATION_ROBOT="nero",
                   TELEOP_STATION_HOST="someone@elsewhere.invalid", TELEOP_NO_MY_SETTINGS="1", TELEOP_SESSION="nerorec_20261224-101500",
                   OPERATOR_NAME="utsav", TELEOP_CONFIRM_FILE="/dev/null")
        r = subprocess.run(["bash", str(ROOT / "scripts" / "teleop"), "nero-record"], env=env, capture_output=True, text=True,
                           timeout=60, stdin=subprocess.DEVNULL)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("TELEOP_SERVER_START is only for the station PC itself", r.stdout + r.stderr)

    def test_the_station_settings_only(self):
        d = Path(tempfile.mkdtemp())
        (d / "config" / "stations").mkdir(parents=True)
        (d / "scripts" / "ops").mkdir(parents=True)
        (d / "scripts" / "ops" / "settings.sh").write_text((ROOT / "scripts" / "ops" / "settings.sh").read_text())
        (d / "config" / "teleop_session.conf").write_text("NERO_SCALE=0.667\n")
        (d / "config" / "stations" / "nero-lab.conf").write_text("ROBOT=nero\nDEMO_MAX_MIN=0\n")
        (d / "config" / "my_settings.conf").write_text("NERO_SCALE=0.5\nDEMO_MAX_MIN=15\n")
        for no_mine, want in (("", "0.5 15"), ("1", "0.667 0")):
            r = subprocess.run(["bash", "-c", f'P={d}; . "$P/scripts/ops/settings.sh"; echo "$NERO_SCALE $DEMO_MAX_MIN"'],
                               env=dict(os.environ, TELEOP_STATION="nero-lab", TELEOP_NO_MY_SETTINGS=no_mine), capture_output=True, text=True)
            self.assertEqual(r.stdout.strip(), want, r.stderr)

    def test_the_program_is_started_with_the_session_scripts_arguments(self):
        from test_teleop_lab_check import functions

        d = Path(tempfile.mkdtemp())
        lab = d / "home" / "nero-teleop"
        (lab / "logs").mkdir(parents=True)
        fake_py = d / "fakepy"
        fake_py.write_text('#!/usr/bin/env bash\nprintf "%s\\n" "$@" > logs/args.txt\nsleep 1\n')
        fake_py.chmod(0o755)
        conf = d / "confirm.txt"
        conf.write_text('Remote operator utsav, confirmed by harshad: "all true"\n')
        # ssh to the lab host = a shell in its home (as local_mode.sh's does)
        script = (f'P={ROOT}; HOME={d / "home"}; LAB_HOST=localhost; LAB_DIR=nero-teleop; SSHO=(); YAM_PYTHON={fake_py}\n'
                  'die() { echo "STOP: $*"; exit 2; }\n'
                  'ssh() { while [ "${1:0:1}" = - ]; do shift; done; shift; bash -c "cd; $*"; }\n'
                  'lab() { ssh -n "${SSHO[@]}" "$LAB_HOST" "$@" < /dev/null; }\n'
                  'YAM_ROBOT=nero YAM_CELL=/cell NERO_THUMBSTICKS=off YAM_RECORD_CAMS=rs_color,left_wrist YAM_CAM_URL=http://127.0.0.1:28098/stream '
                  'DEMO_MAX_MIN=0 YAM_SPEED=7.5 YAM_SCALE=0.667\n'
                  + functions("server_start_program") + f'\nserver_start_program nerorec_20261224-101500 {conf} rec')
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("STARTED nerorec_20261224-101500", r.stdout)
        for _ in range(30):
            if (lab / "logs" / "args.txt").exists():
                break
            time.sleep(0.1)
        args = (lab / "logs" / "args.txt").read_text().splitlines()
        self.assertIn("--moves-real-arms", args)
        self.assertEqual(args[args.index("--human-confirmation") + 1], 'Remote operator utsav, confirmed by harshad:  all true  ')
        self.assertEqual(args[args.index("--record-max-s") + 1], "0")
        self.assertIn("rs_color=http://127.0.0.1:28098/stream/rs_color", args)
        self.assertIn("--no-thumbsticks", args)
        self.assertEqual(args[args.index("--log") + 1], "logs/yam_nerorec_20261224-101500.jsonl")
        self.assertTrue((lab / "logs" / "yam_pid_nerorec_20261224-101500").read_text().strip().isdigit())


if __name__ == "__main__":
    unittest.main()
