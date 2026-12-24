"""scripts/teleop stop: the stop really reaches the running lab program (issue #137: for NERO sessions an apostrophe in
the text sent along with the signal broke the whole remote command, so nothing was stopped).

The real launcher runs here, from a copy of the scripts with its own settings, in local mode (this PC is the lab
host: scripts/ops/local_mode.sh runs the lab commands in a shell here, in HOME), against stand-in lab programs that
note the Ctrl-C signal they get. Nothing reaches another machine."""

from __future__ import annotations

import os
import pwd
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# the YAM and xArm lab directory, as the shared settings name it (their station files take it from there)
LAB_DIR = re.search(r"^LAB_DIR=(\S+)", (ROOT / "config" / "teleop_session.conf").read_text(), re.M).group(1)

# a stand-in lab program: its command line names the real program (the launcher checks it), and it writes INT to the
# file named first when Ctrl-C reaches it
FAKE = "import signal, sys, time\nsignal.signal(signal.SIGINT, lambda *a: (open(sys.argv[1], 'w').write('INT'), sys.exit(0)))\ntime.sleep(60)\n"


class Stop(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        p = self.d / "checkout"  # a checkout of its own: its run/ says which session runs
        (p / "scripts" / "ops").mkdir(parents=True)
        shutil.copy(ROOT / "scripts" / "teleop", p / "scripts" / "teleop")
        for f in (ROOT / "scripts" / "ops").glob("*.sh"):
            shutil.copy(f, p / "scripts" / "ops" / f.name)
        (p / "config" / "stations").mkdir(parents=True)
        shutil.copy(ROOT / "config" / "teleop_session.conf", p / "config" / "teleop_session.conf")
        for f in (ROOT / "config" / "stations").glob("*.conf"):
            shutil.copy(f, p / "config" / "stations" / f.name)
        # this PC is the lab host of every station (local mode): config/my_stations.conf comes before every other
        # address, so no setting of this PC or of the shared files can send a command elsewhere
        (p / "config" / "my_stations.conf").write_text("nero-lab=localhost\nyam-lab=localhost\nxarm-lab=localhost\n")
        (p / "config" / "my_settings.conf").write_text("NERO_LAB_HOST=localhost\nLAB_HOST=localhost\n")
        (p / "run").mkdir()
        self.p = p
        self.home = self.d / "home"
        for lab_dir in ("nero-teleop", LAB_DIR):
            (self.home / lab_dir / "scripts").mkdir(parents=True)
            (self.home / lab_dir / "logs").mkdir(parents=True)
        b = self.d / "bin"  # stand-ins: no headset here, and the lab account's home is this test's HOME
        b.mkdir()
        self.ssh_mark = self.d / "ssh_was_called"
        refuse = f'echo "$0 $*" >> {self.ssh_mark}; echo "test: no ssh or scp here" >&2; exit 99'
        tools = {"adb": "exit 0", "rsync": "exit 0", "getent": 'echo "$2:x:0:0::$HOME:/bin/sh"', "ssh": refuse, "scp": refuse}
        for name, body in tools.items():
            (b / name).write_text(f"#!/bin/sh\n{body}\n")
            (b / name).chmod(0o755)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("TELEOP_")}
        # the lab programs' account is the one running this (the YAM/xArm lab's default is another, "dev")
        self.env.update(HOME=str(self.home), PATH=f"{b}:{os.environ['PATH']}", LAB_ACCOUNT=pwd.getpwuid(os.getuid()).pw_name)
        self.procs: list[subprocess.Popen] = []
        self.addCleanup(self.end_programs)

    def end_programs(self):
        for pr in self.procs:
            if pr.poll() is None:
                pr.kill()
            pr.wait(timeout=5)

    def program(self, lab_dir: str, pid_file: str, argv_tail: list[str]) -> tuple[subprocess.Popen, Path]:
        """starts a stand-in lab program and writes its pid where the session writes the real one's"""
        mark = self.d / f"got_{pid_file}"
        pr = subprocess.Popen([sys.executable, "-c", FAKE, str(mark), *argv_tail])
        self.procs.append(pr)
        (self.home / lab_dir / "logs" / pid_file).write_text(f"{pr.pid}\n")
        time.sleep(0.3)  # its signal handler is in place
        return pr, mark

    def stop(self) -> subprocess.CompletedProcess:
        # an 80-column terminal (COLUMNS=80, no terminal of its own): ps then cuts each command line at 80 columns, and the
        # stand-in's name of the real program comes after that, as a long path to the lab's Python would put it
        r = subprocess.run(["bash", str(self.p / "scripts" / "teleop"), "stop"], env=dict(self.env, COLUMNS="80"),
                           capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL, start_new_session=True)
        self.assertFalse(self.ssh_mark.exists(), "the launcher called ssh or scp: " + (self.ssh_mark.read_text() if self.ssh_mark.exists() else ""))
        return r

    def wait_end(self, pr: subprocess.Popen) -> bool:
        try:
            pr.wait(timeout=10)
            return True
        except subprocess.TimeoutExpired:
            return False

    def test_a_nero_session_is_stopped(self):
        s = "nerorec_20261224-120000"
        (self.p / "run" / "current_yam_session").write_text(s + "\n")
        pr, mark = self.program("nero-teleop", f"yam_pid_{s}", ["scripts/yam_live.py", "--robot", "nero"])
        r = self.stop()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"stop sent to the NERO program of {s}", r.stdout)
        self.assertIn("lab's helper park them", r.stdout)  # the text that used to break the command, printed here
        self.assertTrue(self.wait_end(pr), "the NERO program was not stopped")
        self.assertEqual(mark.read_text(), "INT")  # Ctrl-C: the program's own ending (arms to ready, then parked)

    def test_a_yam_session_is_stopped(self):
        s = "yamrec_20261224-120000"
        (self.p / "run" / "current_yam_session").write_text(s + "\n")
        pr, mark = self.program(LAB_DIR, f"yam_pid_{s}", ["scripts/yam_live.py"])
        r = self.stop()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"stop sent to the YAM program of {s}", r.stdout)
        self.assertTrue(self.wait_end(pr), "the YAM program was not stopped")
        self.assertEqual(mark.read_text(), "INT")

    def test_an_xarm_session_is_stopped(self):
        s = "teleop_20261224-120000"
        (self.p / "run" / "current_session").write_text(s + "\n")
        pr, mark = self.program(LAB_DIR, f"pid_{s}", ["scripts/live_teleop.py"])
        r = self.stop()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"stop sent to the lab program of {s}", r.stdout)
        self.assertTrue(self.wait_end(pr), "the xArm program was not stopped")
        self.assertEqual(mark.read_text(), "INT")

    def test_nothing_running_is_said_and_fails(self):
        s = "nero_20261224-120000"
        (self.p / "run" / "current_yam_session").write_text(s + "\n")
        pr = subprocess.Popen(["sleep", "60"])  # an old pid file whose number now belongs to another program
        self.procs.append(pr)
        (self.home / "nero-teleop" / "logs" / f"yam_pid_{s}").write_text(f"{pr.pid}\n")
        r = self.stop()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(f"no running NERO program ({s})", r.stdout)
        self.assertIsNone(pr.poll(), "a program that is not the lab program was signalled")

    def test_no_pid_file(self):
        s = "nero_20261224-120000"
        (self.p / "run" / "current_yam_session").write_text(s + "\n")
        r = self.stop()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(f"no running NERO program ({s})", r.stdout)


if __name__ == "__main__":
    unittest.main()
