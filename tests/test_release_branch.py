"""A station's release branch (issue #47): the versions promoted for its real arms. A checkout on it is brought to the
newest one at session start and the command runs again from it; the real arms run only that version, or with
TELEOP_UNRELEASED=1 one being tried; the merged pull requests are listed. Both the launcher's functions
(scripts/teleop) and the front end's (scripts/teleop_cli.py), against a throwaway "GitHub" (a bare repository)."""

from __future__ import annotations

import os
import re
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
                  + functions("release_remote", "release_fetch", "release_clean", "release_tip", "release_notes", "release_update", "release_gate")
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
    """scripts/teleop rollback|promote <station> (issues #48, #75): the release branch is protected, so both push a
    branch and open a pull request; nothing changes on the release branch until it is merged"""

    NERO = None

    def setUp(self):
        super().setUp()
        self.promote(5, "Faster grippers", "v2")
        self.git("pull", "-q", cwd=self.co)  # the station's checkout: on v2
        self.ops = self.d / "ops"  # where the rollback is run from (an operator's checkout on the release branch)
        self.git("clone", "-q", "-b", "nero-stable", str(self.d / "github.git"), str(self.ops))

    def run_cmd(self, cmd: str, *args: str, typed: str = "nero-lab") -> tuple[int, str, list]:
        import stations

        st = stations.Station("nero-lab", "NERO lab", "nero", "localhost", "nero-teleop")
        gh = []

        def fake_run(a, *k, **kw):
            if a and a[0] == "gh":
                gh.append(a)
                return subprocess.CompletedProcess(a, 0, "https://github.com/o/r/pull/99\n", "")
            return real_run(a, *k, **kw)

        real_run = subprocess.run
        with mock.patch.object(teleop_cli, "ROOT", self.ops), mock.patch.object(stations, "load", return_value=[st]), \
             mock.patch.object(teleop_cli, "settings_vars", return_value={"RELEASE_BRANCH": "nero-stable"}), \
             mock.patch.object(teleop_cli, "_repo_slug", return_value="o/r"), \
             mock.patch.object(teleop_cli.shutil, "which", return_value="/usr/bin/gh"), \
             mock.patch.object(teleop_cli.subprocess, "run", side_effect=fake_run), \
             mock.patch.dict(os.environ, GIT_ENV), \
             mock.patch("builtins.input", return_value=typed), mock.patch("builtins.print") as pr, mock.patch("sys.stderr"):
            rc = teleop_cli.main([cmd, "nero-lab", *args])
        return rc, "\n".join(" ".join(map(str, c.args)) for c in pr.call_args_list), gh

    def github(self, ref: str = "nero-stable") -> str:
        return self.git("rev-parse", ref, cwd=self.d / "github.git")

    def branches(self, prefix: str) -> list[str]:
        return [b for b in self.git("for-each-ref", "--format=%(refname:short)", "refs/heads", cwd=self.d / "github.git").split()
                if b.startswith(prefix)]

    def merge_pr(self, head: str, number: int) -> None:
        """what GitHub's merge button does: a merge commit of the pull request's branch into nero-stable"""
        self.git("fetch", "-q", "origin", cwd=self.dev)
        self.git("checkout", "-q", "-B", "stable", "origin/nero-stable", cwd=self.dev)
        self.git("merge", "-q", "--no-ff", f"origin/{head}", "-m", f"Merge pull request #{number} from team/{head}\n\nx", cwd=self.dev)
        self.git("push", "-q", "origin", "stable:nero-stable", cwd=self.dev)

    def files(self, ref: str) -> str:
        return self.git("show", f"{ref}:scripts/teleop", cwd=self.d / "github.git")

    def test_rollback_opens_a_pull_request_and_changes_nothing_until_merged(self):
        v2 = self.github()
        rc, said, gh = self.run_cmd("rollback")
        self.assertEqual(rc, 0, said)
        self.assertIn("takes off these pull requests", said)
        self.assertIn("#5 Faster grippers", said)
        self.assertIn("https://github.com/o/r/pull/99", said)
        self.assertEqual(self.github(), v2)  # the release branch did not move
        [head] = self.branches("rollback-nero-stable-")
        self.assertEqual(self.git("rev-parse", f"{head}^1", cwd=self.d / "github.git"), v2)  # on top of the current one
        self.assertIn("RAN v1", self.files(head))  # with the files of the version before
        self.assertEqual(gh[0][:2], ["gh", "pr"])
        self.assertIn("--base", gh[0]); self.assertIn("nero-stable", gh[0]); self.assertIn(head, gh[0])

    def test_without_gh_it_gives_the_address_to_open_the_pull_request(self):
        import stations
        st = stations.Station("nero-lab", "NERO lab", "nero", "localhost", "nero-teleop")
        with mock.patch.object(teleop_cli, "ROOT", self.ops), mock.patch.object(stations, "load", return_value=[st]), \
             mock.patch.object(teleop_cli, "settings_vars", return_value={"RELEASE_BRANCH": "nero-stable"}), \
             mock.patch.object(teleop_cli, "_repo_slug", return_value="o/r"), \
             mock.patch.object(teleop_cli.shutil, "which", return_value=None), mock.patch.dict(os.environ, GIT_ENV), \
             mock.patch("builtins.input", return_value="nero-lab"), mock.patch("builtins.print") as pr:
            self.assertEqual(teleop_cli.main(["rollback", "nero-lab"]), 0)
        said = " ".join(str(c.args[0]) for c in pr.call_args_list)
        self.assertIn("https://github.com/o/r/compare/nero-stable...rollback-nero-stable-", said)

    def test_nothing_is_pushed_without_the_station_name(self):
        rc, _, gh = self.run_cmd("rollback", typed="yes")
        self.assertEqual(rc, 1)
        self.assertEqual(self.branches("rollback-"), [])
        self.assertEqual(gh, [])

    def test_once_merged_checkouts_take_it_as_an_ordinary_update(self):
        self.run_cmd("rollback")
        [head] = self.branches("rollback-nero-stable-")
        self.merge_pr(head, 20)
        script = ('die() { echo "STOP: $*"; exit 2; }\nnote() { echo "  - $*"; }\n'
                  + functions("release_remote", "release_fetch", "release_clean", "release_tip", "release_notes", "release_update", "release_gate")
                  + '\nARGV=("$@"); release_update; echo "NOT AGAIN"')
        r = subprocess.run(["bash", "-c", script, "teleop", "nero-record"], capture_output=True, text=True,
                           env=dict(GIT_ENV, P=str(self.co), RELEASE_BRANCH="nero-stable"))
        self.assertIn("Updated this checkout", r.stdout, r.stdout + r.stderr)
        self.assertIn("RAN v1 nero-record", r.stdout)  # the version before, run again
        self.assertNotIn("NOT AGAIN", r.stdout)

    def test_undo_and_rolling_back_twice_take_the_rollback_off(self):
        self.assertEqual(self.run_cmd("rollback", "--undo")[0], 1)  # the last change was not a rollback
        self.run_cmd("rollback")
        self.merge_pr(self.branches("rollback-nero-stable-")[0], 20)
        rc, said, _ = self.run_cmd("rollback", "--undo")
        self.assertEqual(rc, 0, said)
        self.assertIn("takes that rollback back off", said)
        heads = sorted(self.branches("rollback-nero-stable-"))
        self.assertIn("RAN v2", self.files(heads[-1]))

    def test_promote_after_a_rollback_brings_everything_back_with_the_fix(self):
        """a plain merge of nero would keep the rollback's changes (nero has nothing new for those lines): promote makes
        the release branch exactly nero"""
        self.run_cmd("rollback")
        self.merge_pr(self.branches("rollback-nero-stable-")[0], 20)
        self.assertIn("RAN v1", self.files("nero-stable"))
        self.git("checkout", "-q", "-B", "nero", "origin/nero", cwd=self.dev)
        (self.dev / "fix.txt").write_text("the fix")
        self.git("add", "fix.txt", cwd=self.dev)
        self.git("commit", "-q", "-m", "The fix", cwd=self.dev)
        self.git("push", "-q", "origin", "nero:nero", cwd=self.dev)
        rc, said, gh = self.run_cmd("promote")
        self.assertEqual(rc, 0, said)
        self.assertIn("brings back what a rollback took off", said)
        [head] = self.branches("promote-nero-stable-")
        self.merge_pr(head, 21)
        self.assertEqual(self.git("rev-parse", "nero-stable^{tree}", cwd=self.d / "github.git"),
                         self.git("rev-parse", "nero^{tree}", cwd=self.d / "github.git"))
        self.assertIn("RAN v2", self.files("nero-stable"))
        self.assertTrue(self.git("merge-base", "--is-ancestor", "nero", "nero-stable", cwd=self.d / "github.git") == "")
        rc, said, _ = self.run_cmd("promote")
        self.assertIn("nothing to promote", said)

    def test_promote_lists_the_new_pull_requests(self):
        self.git("checkout", "-q", "-B", "f7", "origin/nero", cwd=self.dev)
        self.write(self.dev, "v3")
        self.git("commit", "-q", "-am", "Slower start", cwd=self.dev)
        self.git("checkout", "-q", "-B", "nero", "origin/nero", cwd=self.dev)
        self.git("merge", "-q", "--no-ff", "f7", "-m", "Merge pull request #7 from team/f7\n\nSlower start", cwd=self.dev)
        self.git("push", "-q", "origin", "nero:nero", cwd=self.dev)
        before = self.github()
        rc, said, gh = self.run_cmd("promote")
        self.assertEqual(rc, 0, said)
        self.assertIn("#7 Slower start", said)
        body = gh[0][gh[0].index("--body") + 1]
        self.assertIn("- #7 Slower start", body)
        self.assertEqual(self.github(), before)  # the release branch moves only when the pull request is merged


class AnotherRemote(Rollback):
    """a laptop whose origin is a personal copy without the release branch, and the team repository under another
    name (issue #77): the release commands find the remote that has the branch"""

    def setUp(self):
        super().setUp()
        self.git("init", "-q", "--bare", str(self.d / "mine.git"))
        self.git("remote", "rename", "origin", "team", cwd=self.ops)
        self.git("remote", "add", "origin", str(self.d / "mine.git"), cwd=self.ops)
        self.git("push", "-q", "origin", "HEAD:refs/heads/my-work", cwd=self.ops)
        self.git("config", "--unset", "branch.nero-stable.remote", cwd=self.ops)

    def test_rollback_and_promote_use_the_team_remote(self):
        rc, said, gh = self.run_cmd("rollback")
        self.assertEqual(rc, 0, said)
        self.assertIn("the release branch on team", said)
        self.assertEqual(len(self.branches("rollback-nero-stable-")), 1)  # pushed to the team repository
        self.assertEqual(self.git("for-each-ref", "refs/heads/rollback-*", cwd=self.d / "mine.git"), "")

    def test_the_session_start_updates_from_the_team_remote(self):
        self.promote(8, "Gentler start", "v3")
        self.git("config", "branch.nero-stable.remote", "team", cwd=self.ops)  # what git pull -u team sets
        script = ('die() { echo "STOP: $*"; exit 2; }\nnote() { echo "  - $*"; }\n'
                  + functions("release_remote", "release_fetch", "release_clean", "release_tip", "release_notes", "release_update")
                  + '\nARGV=("$@"); release_update; echo "NOT AGAIN"')
        r = subprocess.run(["bash", "-c", script, "teleop", "nero-record"], capture_output=True, text=True,
                           env=dict(GIT_ENV, P=str(self.ops), RELEASE_BRANCH="nero-stable"))
        self.assertIn("#8 Gentler start", r.stdout, r.stdout + r.stderr)
        self.assertIn("RAN v3 nero-record", r.stdout)

    def test_without_tracking_it_finds_the_remote_that_has_the_branch(self):
        script = functions("release_remote") + '\nrelease_remote; echo "R=$_RELEASE_REMOTE"'
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                           env=dict(GIT_ENV, P=str(self.ops), RELEASE_BRANCH="nero-stable"))
        self.assertIn("R=team", r.stdout, r.stderr)


class EveryRobot(unittest.TestCase):
    """every robot's own commands honour a station's release branch, so a new station only needs RELEASE_BRANCH"""

    def test_each_real_arm_command_passes_the_gate_before_its_install_check(self):
        text = (ROOT / "scripts" / "teleop").read_text()
        blocks = {"nero-try|nero-record)": "real", "yam-try|yam-record)": "real", "nero-go)": "real", "nero-sim)": "sim",
                  "yam-sim)": "sim", "session() {": "real"}  # session: the xArm's record and try
        for label, kind in blocks.items():
            with self.subTest(command=label):
                start = text.index(label)
                body = text[start:text.index("lab_check", start)]
                self.assertIn("release_update", body)
                if kind == "real":
                    self.assertIn("release_gate", body)
                else:
                    self.assertNotIn("release_gate", body)


    # what starts a session or moves an arm, in a block of the launcher's command table
    MOVES = ("yam_session.sh", "teleop_live_session.sh", "nero_helper ", "bring_up(", "--moves-real-arms", "--arms real", 'session "$1"')

    def test_every_block_that_starts_a_session_or_moves_an_arm_is_listed(self):
        """a new command that can move arms cannot be added without saying whether it needs the gate (issue #139:
        nero-go moved a real arm without it)"""
        text = (ROOT / "scripts" / "teleop").read_text()
        table = text[text.index('\ncase "${1:-}" in\n'):]
        table = table[:table.index("\nesac\n")]
        labels = re.findall(r"^  ([a-z][a-z0-9|-]*)\)", table, re.M)
        self.assertIn("nero-go", labels)
        listed = {"nero-try|nero-record", "yam-try|yam-record", "nero-go", "nero-sim", "yam-sim",
                  "record|try"}  # record|try: the xArm's, through session() (checked above)
        for i, label in enumerate(labels):
            start = table.index(f"\n  {label})")
            end = table.index(f"\n  {labels[i + 1]})") if i + 1 < len(labels) else len(table)
            body = table[start:end]
            with self.subTest(command=label):
                if any(m in body for m in self.MOVES):
                    self.assertIn(label, listed, f"'{label}' starts a session or moves an arm: list it above as real or simulation")


@unittest.skipIf(shutil.which("bash") is None or shutil.which("git") is None, "needs bash and git")
class NeroGo(unittest.TestCase):
    """the real launcher's nero-go, from a checkout that is not the newest release: it stops at the gate, before
    anything reaches the station PC (issue #139)"""

    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        co = self.d / "checkout"
        (co / "scripts").mkdir(parents=True)
        shutil.copy(ROOT / "scripts" / "teleop", co / "scripts" / "teleop")
        shutil.copytree(ROOT / "scripts" / "ops", co / "scripts" / "ops")
        shutil.copytree(ROOT / "config", co / "config", ignore=shutil.ignore_patterns("my_*.conf"))
        # the station: somewhere this test never reaches (a stand-in ssh notes any attempt and fails)
        (co / "config" / "my_stations.conf").write_text("nero-lab=someone@station.invalid\n")
        (co / "config" / "my_settings.conf").write_text("NERO_LAB_HOST=someone@station.invalid\n")
        for a in (("init", "-q", "-b", "nero-stable"), ("add", "."), ("commit", "-q", "-m", "v1"), ("checkout", "-q", "-b", "my-feature")):
            subprocess.run(["git", *a], cwd=co, env=GIT_ENV, check=True, capture_output=True)
        self.co = co
        b = self.d / "bin"
        b.mkdir()
        self.reached = self.d / "reached"
        for name in ("ssh", "scp", "rsync"):
            (b / name).write_text(f'#!/bin/sh\necho "{name} $*" >> {self.reached}\nexit 255\n')
            (b / name).chmod(0o755)
        (b / "adb").write_text("#!/bin/sh\nexit 0\n")
        (b / "adb").chmod(0o755)
        self.env = {k: v for k, v in GIT_ENV.items() if not k.startswith("TELEOP_")}
        self.env["PATH"] = f"{b}:{os.environ['PATH']}"

    def go(self, **env: str) -> subprocess.CompletedProcess:
        return subprocess.run(["bash", str(self.co / "scripts" / "teleop"), "nero-go", "left", "home"], env=dict(self.env, **env),
                              capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)

    def test_another_branch_stops_at_the_gate_and_reaches_nothing(self):
        r = self.go()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("the real arms run only the newest nero-stable", r.stdout + r.stderr)
        self.assertFalse(self.reached.exists(), "nero-go reached the station: " + (self.reached.read_text() if self.reached.exists() else ""))

    def test_a_version_tried_on_purpose_passes_the_gate(self):
        r = self.go(TELEOP_UNRELEASED="1")
        self.assertIn("not promoted for them", r.stdout + r.stderr)
        self.assertTrue(self.reached.exists(), r.stdout + r.stderr)  # then the install check asks the station PC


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
