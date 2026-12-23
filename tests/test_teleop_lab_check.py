"""scripts/teleop: lab_check, before a session starts, when the station PC's installed copy differs from this checkout
(issue #43). At the station PC itself (LOCAL=1) a newer checkout is installed first; anywhere else, or when the
installed copy is newer or not on GitHub, the session stops as before. The launcher's own functions, run by bash
with the lab host and git faked (nothing is contacted)."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def functions(*names: str) -> str:
    out, keep = [], False
    for line in (ROOT / "scripts" / "teleop").read_text().splitlines():
        if any(line.startswith(f"{n}() ") for n in names):
            keep = True
        if keep:
            out.append(line)
            if line == "}":
                keep = False
    return "\n".join(out)


FAKES = """
die() { echo "STOP: $*"; exit 2; }
lab_differs() { echo scripts/station_server.py; }
lab_version() { echo "aaaaaaa 2026-12-21, installed by someone"; }
version_here() { echo "bbbbbbb 2026-12-22"; }
lab_order() { echo "$ORDER"; }
lab_sync() { echo "INSTALLING"; [ "$SYNC_OK" = 1 ]; }
"""


@unittest.skipIf(shutil.which("bash") is None, "needs bash")
class LabCheck(unittest.TestCase):
    def run_check(self, local: str, order: str, sync_ok: str = "1") -> subprocess.CompletedProcess:
        script = FAKES + functions("lab_check") + '\nlab_check; echo "SESSION STARTS"'
        env = dict(os.environ, LOCAL=local, ORDER=order, SYNC_OK=sync_ok, LAB_DIR="nero-teleop")
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env)

    def test_at_the_station_pc_a_newer_checkout_is_installed_then_the_session_starts(self):
        r = self.run_check("1", "older")
        self.assertIn("installing it first", r.stdout)
        self.assertIn("INSTALLING", r.stdout)
        self.assertIn("SESSION STARTS", r.stdout)
        self.assertNotIn("STOP", r.stdout)

    def test_when_installing_fails_the_session_does_not_start(self):
        r = self.run_check("1", "older", sync_ok="0")  # e.g. not pushed, uncommitted changes, or a session running
        self.assertIn("INSTALLING", r.stdout)
        self.assertIn("STOP: this checkout is newer, and installing it did not work", r.stdout)
        self.assertNotIn("SESSION STARTS", r.stdout)

    def test_from_another_pc_it_stops_as_before(self):
        r = self.run_check("0", "older")
        self.assertIn("STOP: this checkout is newer: install it with scripts/teleop sync", r.stdout)
        self.assertNotIn("INSTALLING", r.stdout)
        self.assertNotIn("SESSION STARTS", r.stdout)

    def test_a_newer_or_unknown_installed_copy_is_never_replaced(self):
        for order, says in (("newer", "git pull"), ("unknown", "not a version on GitHub")):
            with self.subTest(order=order):
                r = self.run_check("1", order)
                self.assertIn(says, r.stdout)
                self.assertNotIn("INSTALLING", r.stdout)
                self.assertNotIn("SESSION STARTS", r.stdout)

    def test_the_same_programs_start_without_a_word(self):
        script = FAKES + "lab_differs() { :; }\n" + functions("lab_check") + '\nlab_check; echo "SESSION STARTS"'
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=dict(os.environ, LOCAL="1"))
        self.assertEqual(r.stdout.strip(), "SESSION STARTS")


@unittest.skipIf(shutil.which("bash") is None, "needs bash")
class WholeRelease(unittest.TestCase):
    """on the station's release branch, a promoted version is installed also when the session's own programs are the
    same (a promotion that changed only the station server; issue #99)"""

    def run_check(self, tip: str, head: str) -> subprocess.CompletedProcess:
        script = (FAKES + "lab_differs() { :; }\nrelease_tip() { [ \"$TIP\" = 1 ]; }\nlab_is_head() { [ \"$HEAD\" = 1 ]; }\n"
                  + functions("lab_check") + '\nlab_check; echo "SESSION STARTS"')
        env = dict(os.environ, LOCAL="1", TIP=tip, HEAD=head, SYNC_OK="1", RELEASE_BRANCH="nero-stable")
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env)

    def test_a_promoted_version_is_installed_whatever_changed(self):
        r = self.run_check(tip="1", head="0")
        self.assertIn("Installing the newest nero-stable", r.stdout)
        self.assertIn("INSTALLING", r.stdout)
        self.assertIn("SESSION STARTS", r.stdout)

    def test_nothing_when_it_is_installed_or_off_the_release(self):
        for tip, head in (("1", "1"), ("0", "0")):
            with self.subTest(tip=tip, head=head):
                r = self.run_check(tip, head)
                self.assertEqual(r.stdout.strip(), "SESSION STARTS")

    def test_lab_is_head_compares_the_noted_version_with_this_commit(self):
        d = Path(tempfile.mkdtemp())
        subprocess.run(["git", "init", "-q", str(d)], check=True)
        subprocess.run(["git", "-C", str(d), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty",
                        "-m", "one"], check=True)
        head = subprocess.run(["git", "-C", str(d), "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
        for noted, same in ((f"{head} 2026-12-23, installed by x", True), ("1234567 2026-12-20, installed by x", False), ("", False)):
            script = f'P={d}; lab_version() {{ echo "{noted}"; }}\n' + functions("lab_is_head") + "\nlab_is_head && echo SAME || echo DIFFERENT"
            r = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
            self.assertEqual(r.stdout.strip(), "SAME" if same else "DIFFERENT", noted)


@unittest.skipIf(shutil.which("bash") is None or shutil.which("git") is None, "needs bash and git")
class SyncRefuses(unittest.TestCase):
    """the real lab_sync, which lab_check runs: it refuses unpushed work and a running session before copying anything"""

    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        g = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
        self.git = lambda *a, cwd=None: subprocess.run(["git", *a], cwd=cwd, env=g, check=True, capture_output=True)
        self.git("init", "-q", "--bare", "-b", "nero", str(self.d / "github.git"))
        self.co = self.d / "checkout"
        self.git("clone", "-q", str(self.d / "github.git"), str(self.co))
        (self.co / "scripts").mkdir()
        (self.co / "scripts" / "a.py").write_text("x = 1\n")
        self.git("add", ".", cwd=self.co)
        self.git("commit", "-q", "-m", "one", cwd=self.co)
        self.git("push", "-q", "-u", "origin", "HEAD:nero", cwd=self.co)

    def sync(self, session_running: bool) -> subprocess.CompletedProcess:
        fakes = (FAKES.replace('lab_sync() { echo "INSTALLING"; [ "$SYNC_OK" = 1 ]; }\n', "")
                 + "sync_differs() { :; }\nlab_stale() { :; }\nnero_routes_install() { :; }\n"
                 + 'rsync() { echo "COPIED"; }\n'
                 + 'lab() { case "$*" in *pgrep*) [ "$RUNNING" = 1 ];; *) return 1;; esac; }\n')
        script = fakes + functions("lab_sync") + "\nlab_sync"
        env = dict(os.environ, LOCAL="1", P=str(self.co), LAB_HOME=str(self.d / "home"), LAB_DIR="nero-teleop",
                   RUNNING="1" if session_running else "0", LAB_STARTS="", YAM_STARTS="")
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env)

    def test_never_while_a_session_runs(self):
        r = self.sync(session_running=True)
        self.assertIn("STOP: a teleop session is running on the lab host", r.stdout)
        self.assertNotIn("COPIED", r.stdout)

    def test_never_work_that_is_not_pushed(self):
        (self.co / "scripts" / "a.py").write_text("x = 2\n")
        self.git("commit", "-q", "-am", "two", cwd=self.co)
        r = self.sync(session_running=False)
        self.assertIn("commits that are not on GitHub", r.stdout)
        self.assertNotIn("COPIED", r.stdout)

    def test_never_changes_that_are_not_committed(self):
        (self.co / "scripts" / "a.py").write_text("x = 3\n")
        r = self.sync(session_running=False)
        self.assertIn("changes that are not committed", r.stdout)
        self.assertNotIn("COPIED", r.stdout)


@unittest.skipIf(shutil.which("bash") is None or shutil.which("comm") is None, "needs bash and comm")
class Stale(unittest.TestCase):
    """lab_stale: the files the station's copy has and this checkout no longer has, compared byte by byte, so sort and
    comm never disagree (issue #50: on the NERO PC, uutils sort and comm 0.10 did under en_US.UTF-8)"""

    def test_only_the_files_gone_are_listed_and_comm_never_complains(self):
        installed = ["scripts/episode_gallery/README.md", "scripts/episode_cameras.py", "scripts/Old_Tool.py",
                     "scripts/episode_gallery.py", "docs/a-b.md", "docs/a_b.md", "scripts/old_tool.py"]
        here = ["scripts/episode_cameras.py", "scripts/episode_gallery.py", "scripts/episode_gallery/README.md",
                "docs/a_b.md", "docs/a-b.md"]
        script = (f'lab() {{ printf "%s\\n" {" ".join(installed)}; }}\n'
                  f'sync_files() {{ printf "%s\\n" {" ".join(here)}; }}\n' + functions("lab_stale") + "\nlab_stale")
        for loc in ("en_US.UTF-8", "C.UTF-8", "C"):
            with self.subTest(locale=loc):
                r = subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                                   env=dict(os.environ, LANG=loc, LC_ALL=loc, P=".", LAB_DIR="x"))
                self.assertEqual(sorted(r.stdout.split()), ["scripts/Old_Tool.py", "scripts/old_tool.py"])
                self.assertNotIn("comm:", r.stderr)


if __name__ == "__main__":
    unittest.main()
