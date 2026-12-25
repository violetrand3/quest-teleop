"""Practice sessions started through the station server with an operator's key (issue #87)."""
from __future__ import annotations

import json
import re
import os
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_server  # noqa: E402

# a stand-in for the lab program: says it listens, answers Enter (SIGUSR1) and Ctrl-C (SIGINT) as yam_live.py does
FAKE_PROGRAM = r'''
import signal, sys, time
print("Listening on 127.0.0.1:28766", flush=True)
signal.signal(signal.SIGUSR1, lambda *a: print("ENTER", flush=True))
def stop(*a):
    print("ENDING: the operator stopped", flush=True)
    sys.exit(0)
signal.signal(signal.SIGINT, stop)
for _ in range(600):
    time.sleep(0.1)
'''

# a stand-in for scripts/ops/remote_start.sh: records its arguments, starts the stand-in program as yam_live.py would be
FAKE_START = r'''#!/usr/bin/env bash
cd "$(dirname "$0")/../.." && mkdir -p logs
echo "$@ station=$TELEOP_STATION" > logs/started_with.txt
[ "$2" = broken ] && { echo "the lab program could not start"; exit 2; }
nohup setsid bash -c "echo \$\$ > logs/yam_pid_$1; exec python3 -u scripts/yam_live.py" > logs/yam_$1.console.txt 2>&1 < /dev/null &
for i in $(seq 1 20); do [ -s logs/yam_pid_$1 ] && exit 0; sleep 0.1; done
'''


class ServerHarness(unittest.TestCase):
    """a station server on a free port over a temporary installed copy, with operators utsav and mallory (no tests here)"""

    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        (self.d / "config" / "stations").mkdir(parents=True)
        (self.d / "config" / "stations" / "nero-lab.conf").write_text("TITLE=NERO\nROBOT=nero\nHOST=x\n")
        (self.d / "scripts" / "ops").mkdir(parents=True)
        (self.d / "scripts" / "yam_live.py").write_text(FAKE_PROGRAM)
        start = self.d / "scripts" / "ops" / "remote_start.sh"
        start.write_text(FAKE_START)
        start.chmod(0o755)
        ops = station_server.Operators(self.d)
        self.key, self.other = ops.add("utsav"), ops.add("mallory")
        self.stn = station_server.Station("nero-lab", self.d)
        self.servers = station_server.serve(self.stn, ["127.0.0.1"], 0)
        self.addCleanup(self.stop_all)
        self.base = f"http://127.0.0.1:{self.servers[0].server_address[1]}"
        p = mock.patch.object(station_server, "practice_exercises", return_value=("reach", "pick", "broken"))
        p.start()
        self.addCleanup(p.stop)
        # sessions started over ssh are seen in the PC's process list: none here, whatever else runs on this PC
        p = mock.patch.object(station_server.Station, "status", return_value={"sessions": []})
        p.start()
        self.addCleanup(p.stop)

    def stop_all(self):
        for f in (self.d / "logs").glob("yam_pid_*"):
            try:
                os.kill(int(f.read_text()), 9)
            except (OSError, ValueError):
                pass
        for s in self.servers:
            s.shutdown()
            s.server_close()

    def call(self, method, path, key=None, body=None):
        h = {"Authorization": f"Bearer {key}"} if key else {}
        data = json.dumps(body).encode() if body is not None else (b"" if method == "POST" else None)
        req = urllib.request.Request(self.base + path, data=data, headers=h, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def wait_for(self, n, text, key=None):
        k, got = 0, ""
        for _ in range(100):
            code, a = self.call("GET", f"/api/session/{n}/console?from={k}", key or self.key)
            self.assertEqual(code, 200, a)
            got += a["text"]
            k = a["next"]
            if text in got:
                return got, a
            time.sleep(0.05)
        self.fail(f"{text!r} never came: {got!r}")

class RemoteSessions(ServerHarness):
    def test_an_operator_starts_watches_and_stops_a_practice_session(self):
        code, a = self.call("POST", "/api/session", self.key, {"exercise": "pick"})
        self.assertEqual(code, 200, a)
        n = a["session"]
        self.assertRegex(n, r"^nerosim_\d{8}-\d{6}$")
        self.assertEqual((self.d / "logs" / "started_with.txt").read_text().strip(), f"{n} pick utsav station=nero-lab")
        self.assertEqual(self.stn.remote_owner(), "utsav")  # what lets utsav's tunnel through (issue #85)
        self.wait_for(n, "Listening on")
        self.assertEqual(self.call("POST", f"/api/session/{n}/enter", self.key)[0], 200)
        self.wait_for(n, "ENTER")
        self.assertEqual(self.call("POST", f"/api/session/{n}/stop", self.key)[0], 200)
        _, a = self.wait_for(n, "ENDING:")
        for _ in range(50):
            if not self.stn.program_running(n):
                break
            time.sleep(0.05)
        self.assertFalse(self.call("GET", f"/api/session/{n}/console?from=0", self.key)[1]["running"])
        self.assertFalse(self.stn.remote_file.exists())  # tidied when its console was read after the end (issue #103)
        self.assertEqual(self.stn.remote_owner(), "")  # ended: its note is gone, the tunnel no longer opens
        self.call("GET", f"/api/session/{n}/console?from=0", self.key)  # read again: still its own operator's
        ended = [e for e in self.stn.operator_keys.entries() if e["what"].startswith("remote session ended")]
        self.assertEqual([(e["what"], e["name"], e["by"]) for e in ended], [("remote session ended: pick", n, "utsav")])  # once
        whats = [(e["what"], e["name"], e["by"]) for e in self.stn.operator_keys.entries()]
        self.assertIn(("remote session started: pick", n, "utsav"), whats)
        self.assertIn(("remote session stopped", n, "utsav"), whats)

    def test_refused_without_a_key_for_others_and_while_busy(self):
        self.assertEqual(self.call("POST", "/api/session", None, {"exercise": "pick"})[0], 401)
        self.assertEqual(self.call("POST", "/api/session", "not-an-operators-key-at-all", {"exercise": "pick"})[0], 401)
        self.assertEqual(self.call("POST", "/api/session", self.key, {"exercise": "fly"})[0], 400)
        self.assertEqual(self.call("POST", "/api/session", self.key, {"exercise": "pick; rm -rf /"})[0], 400)
        code, a = self.call("POST", "/api/session", self.key, {"exercise": "reach"})
        self.assertEqual(code, 200, a)
        n = a["session"]
        code, a = self.call("POST", "/api/session", self.other, {"exercise": "pick"})
        self.assertEqual(code, 409, a)  # one session at a time
        for what in ("enter", "stop"):
            self.assertEqual(self.call("POST", f"/api/session/{n}/{what}", self.other)[0], 404)  # not mallory's
        self.assertEqual(self.call("GET", f"/api/session/{n}/console?from=0", self.other)[0], 404)
        self.call("POST", f"/api/session/{n}/stop", self.key)

    def test_a_start_that_fails_says_why_and_leaves_nothing_running(self):
        code, a = self.call("POST", "/api/session", self.key, {"exercise": "broken"})
        self.assertEqual(code, 500)
        self.assertIn("could not start", a["error"])
        self.assertEqual(self.stn.remote_owner(), "")

    def test_refused_while_a_session_started_over_ssh_runs(self):
        with mock.patch.object(station_server.Station, "status", return_value={"sessions": [{"robot": "nero", "minutes": 80}]}):
            code, a = self.call("POST", "/api/session", self.key, {"exercise": "pick"})
        self.assertEqual(code, 409, a)
        self.assertFalse((self.d / "logs" / "started_with.txt").exists())  # nothing was started

    def test_only_nero_stations_for_now(self):
        (self.d / "config" / "stations" / "nero-lab.conf").write_text("TITLE=YAM\nROBOT=yam\nHOST=x\n")
        stn = station_server.Station("nero-lab", self.d)
        self.assertEqual(stn.start_practice("utsav", "pick", "")[0], 400)


class StartScript(unittest.TestCase):
    """scripts/ops/remote_start.sh checks what it is given before anything runs"""

    def run_it(self, *args, **env):
        e = dict(os.environ, TELEOP_STATION="nero-lab")
        e.update(env)
        return subprocess.run(["bash", str(ROOT / "scripts" / "ops" / "remote_start.sh"), *args], capture_output=True,
                              text=True, env=e)

    def test_names_are_checked(self):
        for args in (("x", "pick", "utsav"), ("nerosim_1", "pick;id", "utsav"), ("nerosim_1", "pick", "Utsav Name"),
                     ("nerosim_1", "", "utsav"), ("nerosim_1", "pick", "")):
            r = self.run_it(*args)
            self.assertEqual(r.returncode, 2, (args, r.stdout))
        self.assertEqual(self.run_it("nerosim_1", "pick", "utsav", TELEOP_STATION="").returncode, 2)


class InstalledCopy(unittest.TestCase):
    """scripts/ops/remote_start.sh in a folder laid out as an installed copy is: no config/teleop_session.conf (the
    install leaves it out) and no operator's own settings; the station's own file is there (issue #96)"""

    def test_it_starts_with_the_stations_own_settings(self):
        import shutil

        d = Path(tempfile.mkdtemp())
        for f in ("scripts/ops/remote_start.sh", "scripts/ops/lab_args.sh", "config/stations/nero-lab.conf"):
            (d / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / f, d / f)
        (d / "scripts" / "yam_live.py").write_text("")
        fake = d / "fakepy"
        fake.write_text('#!/usr/bin/env bash\necho "$@" > logs/args.txt\n')
        fake.chmod(0o755)
        self.assertFalse((d / "config" / "teleop_session.conf").exists())
        # a stand-in ps that sees no session: another test's stand-in lab program may still be running on this machine,
        # and the "already running" refusal is not what this test checks (issue #107)
        (d / "bin").mkdir()
        (d / "bin" / "ps").write_text("#!/usr/bin/env bash\nexit 0\n")
        (d / "bin" / "ps").chmod(0o755)
        env = {"PATH": f"{d / 'bin'}:{os.environ['PATH']}", "HOME": str(d), "TELEOP_STATION": "nero-lab", "NERO_PY": str(fake),
               "NERO_CELL": str(d / "cell")}
        r = subprocess.run(["bash", str(d / "scripts" / "ops" / "remote_start.sh"), "nerosim_20261223-101500", "reach", "shamir"],
                           env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for _ in range(50):
            if (d / "logs" / "args.txt").exists():
                break
            time.sleep(0.1)
        args = (d / "logs" / "args.txt").read_text()
        for want in ("--arms sim", "--robot nero", f"--cell {d}/cell", "--exercise reach", "--exercise-operator shamir",
                     "--scene-port 28768", "--speed 7.5", "--scale 0.667", "--log logs/yam_nerosim_20261223-101500.jsonl"):
            self.assertIn(want, args)
        # the station's own file: what differs at this station
        conf = (ROOT / "config" / "stations" / "nero-lab.conf").read_text()
        if re.search(r"^NERO_THUMBSTICKS=off", conf, re.M):
            self.assertIn("--no-thumbsticks", args)
        if re.search(r"^NERO_BACK_TO_READY=off", conf, re.M):
            self.assertIn("--no-back-to-ready", args)
        m = re.search(r"^NERO_GRIPPER_GAP=([0-9.]+)", conf, re.M)
        if m:
            self.assertIn(f"--gripper-gap {m.group(1)}", args)
        self.assertNotIn("--moves-real-arms", args)


class SameArguments(unittest.TestCase):
    """the lab program's arguments, moved into scripts/ops/lab_args.sh, are those yam_session.sh built (issue #87)"""

    CASES = [
        ({}, 0, "--arms sim"),
        ({"CONF": "c.txt"}, 0, "--arms real --moves-real-arms"),
        ({"YAM_ROBOT": "nero", "YAM_CELL": "~/cell", "TELEOP_PRACTICE": "pick", "OPERATOR_NAME": "utsav"}, 0,
         "--arms sim --robot nero --cell ~/cell --helper-sock ~/shamir-teleop/run/piper.sock --nero-end park --exercise pick "
         "--exercise-out logs/practice_nerosim_1.json --exercise-operator utsav --routes-dir routes/nero --spots= --route-speed 0.35"),
        ({"YAM_ROBOT": "nero", "YAM_CELL": "~/cell", "TELEOP_PRACTICE": "pick", "CONF": "c.txt"}, 0,
         "--arms real --moves-real-arms --robot nero --cell ~/cell --helper-sock ~/shamir-teleop/run/piper.sock --nero-end park "
         "--routes-dir routes/nero --spots= --route-speed 0.35"),
        ({"YAM_ROBOT": "nero", "YAM_CELL": "~/cell", "NERO_SPOTS": " a, b ", "NERO_ROUTE_SPEED": "0.2", "NERO_THUMBSTICKS": "off",
          "NERO_GRIPPER_GAP": "0.01"}, 0,
         "--arms sim --robot nero --cell ~/cell --helper-sock ~/shamir-teleop/run/piper.sock --nero-end park --routes-dir routes/nero "
         "--spots=a,b --route-speed 0.2 --no-thumbsticks --gripper-gap 0.01"),
        ({"YAM_ROBOT": "nero", "YAM_CELL": "~/cell", "NERO_GRIPPER_GAP": "0.5"}, 2, ""),
        ({"YAM_ROBOT": "nero", "YAM_CELL": "~/cell", "NERO_THUMBSTICKS": "maybe"}, 2, ""),
        ({"YAM_ROBOT": "nero", "YAM_CELL": "~/cell", "NERO_THUMBSTICKS": "off", "NERO_BACK_TO_READY": "off"}, 0,
         "--arms sim --robot nero --cell ~/cell --helper-sock ~/shamir-teleop/run/piper.sock --nero-end park --routes-dir routes/nero "
         "--spots= --route-speed 0.35 --no-thumbsticks --no-back-to-ready"),
        ({"YAM_ROBOT": "nero", "YAM_CELL": "~/cell", "NERO_BACK_TO_READY": "maybe"}, 2, ""),
    ]

    def test_the_arguments_are_unchanged(self):
        for env, code, arms in self.CASES:
            script = f'CONF=${{CONF:-}}; N=nerosim_1; . "{ROOT}/scripts/ops/lab_args.sh"; lab_args || exit 2; echo "$ARMS"'
            r = subprocess.run(["bash", "-c", script], env={"PATH": "/usr/bin:/bin", **env}, capture_output=True, text=True)
            self.assertEqual(r.returncode, code, (env, r.stdout))
            if code == 0:
                self.assertEqual(r.stdout.strip(), arms, env)


if __name__ == "__main__":
    unittest.main()
