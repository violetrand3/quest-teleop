"""scripts/teleop: who is recording (ask_operator), and the link to their session in by_operator/<name>/ on the lab
host (operator_link): the launcher's two functions, run by bash with a fake lab host (nothing is contacted)."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def functions(*names: str) -> str:
    """the launcher's own definitions of these functions, as text (ask_operator is in scripts/ops/ask_operator.sh)"""
    lines = ((ROOT / "scripts" / "teleop").read_text() + "\n" + (ROOT / "scripts" / "ops" / "ask_operator.sh").read_text()).splitlines()
    out, keep = [], False
    for line in lines:
        if any(line.startswith(f"{n}() ") for n in names):
            keep = True
        if keep:
            out.append(line)
            if line == "}":
                keep = False
    return "\n".join(out)


@unittest.skipIf(shutil.which("bash") is None, "needs bash")
class Operator(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        (self.d / "run").mkdir()
        self.home = self.d / "home"
        (self.home / "nero-teleop" / "episodes").mkdir(parents=True)

    def run_bash(self, body: str, typed: str, **env) -> subprocess.CompletedProcess:
        script = ("die() { echo \"STOP: $*\"; exit 2; }\n"
                  "lab() { HOME=\"$FAKE_HOME\" bash -c \"$*\"; }\n"  # the lab host: this PC, with a fake home
                  + functions("ask_operator", "operator_link") + "\n" + body)
        e = dict(os.environ, R=str(self.d / "run"), FAKE_HOME=str(self.home), LAB_DIR="nero-teleop", LAB_HOST="nero-lab", OPERATOR="")
        e.update(env)
        return subprocess.run(["bash", "-c", script], input=typed, capture_output=True, text=True, env=e)

    def test_the_name_is_asked_cleaned_and_remembered(self):
        r = self.run_bash('ask_operator; echo "NAME=$OPERATOR_NAME"', "  Utsav K.\n")
        self.assertIn("NAME=utsav_k", r.stdout)
        self.assertEqual((self.d / "run" / "operator_name").read_text().strip(), "utsav_k")
        r = self.run_bash('ask_operator; echo "NAME=$OPERATOR_NAME"', "\n")  # Enter: the last name typed on this PC
        self.assertIn("[Enter: utsav_k]", r.stdout)
        self.assertIn("NAME=utsav_k", r.stdout)

    def test_at_the_station_pc_a_name_is_typed_each_time(self):
        # several people record at the station PC itself (LOCAL=1): Enter does not take the last name (issue #28)
        self.run_bash('ask_operator', "utsav\n", LOCAL="0")
        r = self.run_bash('ask_operator; echo "NAME=$OPERATOR_NAME"', "\nShamir\n", LOCAL="1")
        self.assertNotIn("utsav", r.stdout)
        self.assertIn("A name, please", r.stdout)
        self.assertIn("NAME=shamir", r.stdout)
        self.assertIn("STOP: no name given", self.run_bash('ask_operator', "\n\n\n", LOCAL="1").stdout)

    def test_no_name_no_session(self):
        r = self.run_bash('ask_operator; echo "NAME=$OPERATOR_NAME"', "\n\n\n")
        self.assertIn("STOP: no name given", r.stdout)
        self.assertNotIn("NAME=", r.stdout)

    def test_the_session_appears_in_the_operators_folder(self):
        s = self.home / "nero-teleop" / "episodes" / "nerorec_20261218-120000"
        s.mkdir()
        r = self.run_bash('OPERATOR_NAME=utsav; operator_link nerorec_20261218-120000', "")
        link = self.home / "nero-teleop" / "by_operator" / "utsav" / "nerorec_20261218-120000"
        self.assertTrue(link.is_symlink())
        self.assertEqual(link.resolve(), s.resolve())
        self.assertIn("Your demos of this session: ~/nero-teleop/by_operator/utsav/nerorec_20261218-120000", r.stdout)
        r = self.run_bash('OPERATOR_NAME=; operator_link x', "")  # no name (a session that records nothing): no link
        self.assertEqual(r.stdout, "")


if __name__ == "__main__":
    unittest.main()
