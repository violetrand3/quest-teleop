"""A station's release branch (issue #47): the versions promoted for its real arms. A checkout on it is brought to the
newest one at session start and the command runs again from it; the real arms run only that version, or with
TELEOP_UNRELEASED=1 one being tried; the merged pull requests are listed. Both the launcher's functions
(scripts/teleop) and the front end's (scripts/teleop_cli.py), against a throwaway "GitHub" (a bare repository)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import teleop_cli  # noqa: E402

GIT_ENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")


def functions(*names: str) -> str:
    out, keep = [], False
    for line in (ROOT / "scripts" / "teleop").read_text().splitlines():
        if any(line.startswith(f"{n}() ") for n in names):
            keep = True
        if keep:
            out.append(line)
            if line == "}" or (line.endswith("; }") and not line.startswith(" ") and keep and line.startswith(tuple(f"{n}() " for n in names))):
                keep = False
    return "\n".join(out)


@unittest.skipIf(shutil.which("bash") is None or shutil.which("git") is None, "needs bash and git")
class Repo(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        self.git("init", "-q", "--bare", "-b", "nero", str(self.d / "github.git"))
        self.dev = self.d / "dev"  # where pull requests are merged and promoted
        self.git("clone", "-q", str(self.d / "github.git"), str(self.dev))
        self.write(self.dev, "v1")
        self.git("add", ".", cwd=self.dev)
        self.git("commit", "-q", "-m", "first", cwd=self.dev)
        self.git("push", "-q", "origin", "HEAD:nero", "HEAD:nero-stable", cwd=self.dev)
        self.co = self.d / "station"  # the station PC's checkout, on the release branch
        self.git("clone", "-q", "-b", "nero-stable", str(self.d / "github.git"), str(self.co))

    def git(self, *a: str, cwd: Path | None = None) -> str:
        return subprocess.run(["git", *a], cwd=cwd, env=GIT_ENV, check=True, capture_output=True, text=True).stdout.strip()

    @staticmethod
    def write(repo: Path, version: str) -> None:
        (repo / "scripts").mkdir(exist_ok=True)
        teleop = repo / "scripts" / "teleop"
        teleop.write_text(f'#!/usr/bin/env bash\necho "RAN {version} $*"\n')
        teleop.chmod(0o755)

    def promote(self, number: int, title: str, version: str) -> None:
        """a pull request merged into nero, then nero promoted into nero-stable"""
        self.git("checkout", "-q", "-B", f"f{number}", "origin/nero", cwd=self.dev)
        self.write(self.dev, version)
        self.git("commit", "-q", "-am", title, cwd=self.dev)
        self.git("checkout", "-q", "-B", "nero", "origin/nero", cwd=self.dev)
        self.git("merge", "-q", "--no-ff", f"f{number}", "-m", f"Merge pull request #{number} from team/f{number}\n\n{title}", cwd=self.dev)
        self.git("checkout", "-q", "-B", "stable", "origin/nero-stable", cwd=self.dev)
        self.git("merge", "-q", "--no-ff", "nero", "-m", f"Merge pull request #{number + 1} from team/nero\n\nPromote: {title}", cwd=self.dev)
        self.git("push", "-q", "origin", "nero:nero", "stable:nero-stable", cwd=self.dev)


class Launcher(Repo):
    def run_fn(self, body: str, cwd: Path | None = None, **env: str) -> subprocess.CompletedProcess:
        script = ('die() { echo "STOP: $*"; exit 2; }\nnote() { echo "  - $*"; }\n'
                  'version_here() { git -C "$P" log -1 --format="%h %cs"; }\n'
                  + functions("release_fetch", "release_clean", "release_tip", "release_notes", "release_update", "release_gate")
                  + "\n" + body)
        e = dict(GIT_ENV, P=str(cwd or self.co), RELEASE_BRANCH="nero-stable", TELEOP_UNRELEASED="")
        e.update(env)
        return subprocess.run(["bash", "-c", script, "teleop", "nero-record"], capture_output=True, text=True, env=e)

    def test_a_checkout_behind_is_updated_lists_the_pull_requests_and_runs_again(self):
        self.promote(5, "Faster grippers", "v2")
        r = self.run_fn('ARGV=("$@"); release_update; echo "NOT AGAIN"')
        self.assertIn("Updated this checkout to the newest nero-stable", r.stdout)
        self.assertIn("#5 Faster grippers", r.stdout)
        self.assertIn("RAN v2 nero-record", r.stdout)  # the updated launcher, with the same arguments
        self.assertNotIn("NOT AGAIN", r.stdout)

    def test_the_newest_release_passes_the_gate(self):
        r = self.run_fn("release_update; release_gate; echo ARMS MOVE")
        self.assertIn("ARMS MOVE", r.stdout)
        self.assertNotIn("Updated", r.stdout)

    def test_another_branch_does_not_reach_the_real_arms_unless_asked(self):
        self.git("checkout", "-q", "-b", "my-feature", cwd=self.co)
        r = self.run_fn("release_update; release_gate; echo ARMS MOVE")
        self.assertIn("STOP: the real arms run only the newest nero-stable", r.stdout)
        self.assertIn("git switch nero-stable", r.stdout)
        self.assertNotIn("ARMS MOVE", r.stdout)
        r = self.run_fn("release_gate; echo ARMS MOVE", TELEOP_UNRELEASED="1")
        self.assertIn("not promoted for them", r.stdout)
        self.assertIn("ARMS MOVE", r.stdout)

    def test_changes_not_committed_are_neither_updated_over_nor_run_on_the_arms(self):
        (self.co / "scripts" / "teleop").write_text("changed\n")
        r = self.run_fn("release_gate; echo ARMS MOVE")
        self.assertIn("with changes not committed", r.stdout)
        self.assertNotIn("ARMS MOVE", r.stdout)
        self.promote(5, "Faster grippers", "v2")
        r = self.run_fn('ARGV=("$@"); release_update; echo NOT UPDATED')
        self.assertIn("STOP: a newer nero-stable is out, but this checkout has changes", r.stdout)
        self.assertEqual((self.co / "scripts" / "teleop").read_text(), "changed\n")

    def test_without_github_the_last_known_release_is_used(self):
        self.git("remote", "set-url", "origin", str(self.d / "gone.git"), cwd=self.co)
        r = self.run_fn("release_update; release_gate; echo ARMS MOVE")
        self.assertIn("cannot reach GitHub", r.stdout)
        self.assertIn("ARMS MOVE", r.stdout)

    def test_a_station_without_a_release_branch_is_not_affected(self):
        self.git("checkout", "-q", "-b", "my-feature", cwd=self.co)
        r = self.run_fn("release_update; release_gate; echo ARMS MOVE", RELEASE_BRANCH="")
        self.assertEqual(r.stdout.strip(), "ARMS MOVE")


class Rollback(Repo):
    """scripts/teleop rollback <station> [--undo] (issue #48): the release branch goes back on GitHub, the version taken
    off keeps a tag, and every checkout on the branch follows at its next session start"""

    NERO = None

    def setUp(self):
        super().setUp()
        self.promote(5, "Faster grippers", "v2")
        self.git("pull", "-q", cwd=self.co)  # the station's checkout: on v2
        self.ops = self.d / "ops"  # where the rollback is run from (an operator's checkout on the release branch)
        self.git("clone", "-q", "-b", "nero-stable", str(self.d / "github.git"), str(self.ops))

    def rollback(self, *args: str, typed: str = "nero-lab", session: bool = False) -> tuple[int, str]:
        import stations

        st = stations.Station("nero-lab", "NERO lab", "nero", "localhost", "nero-teleop")
        status = stations.Status(True, installed="x", sessions=[3] if session else [])
        with mock.patch.object(teleop_cli, "ROOT", self.ops), mock.patch.object(stations, "load", return_value=[st]), \
             mock.patch.object(stations, "check", return_value=status), \
             mock.patch.object(teleop_cli, "settings_vars", return_value={"RELEASE_BRANCH": "nero-stable"}), \
             mock.patch("builtins.input", return_value=typed), mock.patch("builtins.print") as pr, mock.patch("sys.stderr"):
            rc = teleop_cli.main(["rollback", "nero-lab", *args])
        return rc, "\n".join(" ".join(map(str, c.args)) for c in pr.call_args_list)

    def github(self) -> str:
        return self.git("rev-parse", "nero-stable", cwd=self.d / "github.git")

    def test_rollback_moves_the_branch_back_keeps_a_tag_and_undo_puts_it_back(self):
        v2 = self.github()
        rc, said = self.rollback()
        self.assertEqual(rc, 0, said)
        self.assertIn("takes off these pull requests", said)
        self.assertIn("#5 Faster grippers", said)
        self.assertEqual(self.github(), self.git("rev-parse", f"{v2}^1", cwd=self.co))
        tags = self.git("tag", "--list", "rollback/nero-stable/*", cwd=self.d / "github.git").split()
        self.assertEqual([self.git("rev-parse", f"{t}^{{commit}}", cwd=self.d / "github.git") for t in tags], [v2])
        rc, said = self.rollback("--undo")
        self.assertEqual(rc, 0, said)
        self.assertIn("puts back these pull requests", said)
        self.assertEqual(self.github(), v2)

    def test_nothing_changes_without_the_station_name_or_while_a_session_runs(self):
        v2 = self.github()
        self.assertEqual(self.rollback(typed="yes")[0], 1)
        self.assertEqual(self.rollback(session=True)[0], 1)
        self.assertEqual(self.github(), v2)
        self.assertEqual(self.git("tag", "--list", cwd=self.d / "github.git"), "")

    def test_undo_is_refused_once_something_newer_was_promoted(self):
        self.assertEqual(self.rollback()[0], 0)
        self.promote(9, "The fix", "v3")
        after = self.github()
        rc, _ = self.rollback("--undo")
        self.assertEqual(rc, 1)
        self.assertEqual(self.github(), after)

    def test_the_station_checkout_follows_back_at_its_next_session_start(self):
        self.assertEqual(self.rollback()[0], 0)
        script = ('die() { echo "STOP: $*"; exit 2; }\nnote() { echo "  - $*"; }\n'
                  + functions("release_fetch", "release_clean", "release_tip", "release_notes", "release_update", "release_gate")
                  + '\nARGV=("$@"); release_update; echo "NOT AGAIN"')
        r = subprocess.run(["bash", "-c", script, "teleop", "nero-record"], capture_output=True, text=True,
                           env=dict(GIT_ENV, P=str(self.co), RELEASE_BRANCH="nero-stable"))
        self.assertIn("ROLLED BACK", r.stdout, r.stdout + r.stderr)
        self.assertIn("#5 Faster grippers", r.stdout)
        self.assertIn("RAN v1 nero-record", r.stdout)  # the version before, run again
        self.assertNotIn("NOT AGAIN", r.stdout)

    def test_an_operator_checkout_follows_back_through_the_front_end(self):
        self.assertEqual(self.rollback()[0], 0)
        with mock.patch.object(teleop_cli, "ROOT", self.co), mock.patch.dict(os.environ, {"TELEOP_UNRELEASED": ""}), \
             mock.patch("os.execv", side_effect=SystemExit) as ex, mock.patch("builtins.print") as pr:
            with self.assertRaises(SystemExit):
                teleop_cli.release_check("nero-stable", "record", ["record", "nero-lab"])
        ex.assert_called_once()
        self.assertIn("ROLLED BACK", " ".join(str(c.args[0]) for c in pr.call_args_list))
        self.assertIn("RAN v1", (self.co / "scripts" / "teleop").read_text())

    def test_local_commits_are_never_thrown_away(self):
        self.write(self.co, "mine")
        self.git("commit", "-q", "-am", "my own change", cwd=self.co)
        script = ('die() { echo "STOP: $*"; exit 2; }\nnote() { echo "  - $*"; }\n'
                  + functions("release_fetch", "release_clean", "release_tip", "release_notes", "release_update")
                  + '\nARGV=("$@"); release_update; echo GOES ON')
        r = subprocess.run(["bash", "-c", script, "teleop", "nero-record"], capture_output=True, text=True,
                           env=dict(GIT_ENV, P=str(self.co), RELEASE_BRANCH="nero-stable"))
        self.assertIn("has commits that GitHub's has not", r.stdout)
        self.assertIn("RAN mine", (self.co / "scripts" / "teleop").read_text())


class EveryRobot(unittest.TestCase):
    """every robot's own commands honour a station's release branch, so a new station only needs RELEASE_BRANCH"""

    def test_each_real_arm_command_passes_the_gate_before_its_install_check(self):
        text = (ROOT / "scripts" / "teleop").read_text()
        blocks = {"nero-try|nero-record)": "real", "yam-try|yam-record)": "real", "nero-sim)": "sim", "yam-sim)": "sim",
                  "session() {": "real"}  # session: the xArm's record and try
        for label, kind in blocks.items():
            with self.subTest(command=label):
                start = text.index(label)
                body = text[start:text.index("lab_check", start)]
                self.assertIn("release_update", body)
                if kind == "real":
                    self.assertIn("release_gate", body)
                else:
                    self.assertNotIn("release_gate", body)


class FrontEnd(Repo):
    def check(self, mode: str, **env: str):
        with mock.patch.object(teleop_cli, "ROOT", self.co), mock.patch.dict(os.environ, {"TELEOP_UNRELEASED": "", **env}), \
             mock.patch("os.execv", side_effect=SystemExit("RAN AGAIN")) as ex, mock.patch("builtins.print") as pr:
            try:
                res = teleop_cli.release_check("nero-stable", mode, [mode, "nero-lab"])
            except SystemExit:
                res = None
        return res, ex, "\n".join(" ".join(map(str, c.args)) for c in pr.call_args_list)

    def test_the_newest_release_starts(self):
        self.assertEqual(self.check("record")[0], (True, ""))

    def test_a_checkout_behind_is_updated_and_runs_again(self):
        self.promote(7, "Wrist camera fix", "v2")
        res, ex, printed = self.check("record")
        self.assertIsNone(res)
        ex.assert_called_once()
        self.assertEqual(ex.call_args.args[1][-2:], ["record", "nero-lab"])
        self.assertIn("#7 Wrist camera fix", printed)
        self.assertIn("RAN v2", (self.co / "scripts" / "teleop").read_text())

    def test_another_branch_stops_before_the_real_arms_but_not_the_simulation(self):
        self.git("checkout", "-q", "-b", "my-feature", cwd=self.co)
        on_tip, why = self.check("record")[0]
        self.assertFalse(on_tip)
        self.assertIn("the real arms run only the newest nero-stable", why)
        self.assertEqual(self.check("sim")[0], (False, ""))
        res, _, printed = self.check("try", TELEOP_UNRELEASED="1")
        self.assertEqual(res, (False, ""))
        self.assertIn("not promoted for them", printed)


if __name__ == "__main__":
    unittest.main()
