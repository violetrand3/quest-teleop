#!/usr/bin/env python3
"""The operator's commands, the same for every station (config/stations/<name>.conf):

    scripts/teleop stations                 every station: online, busy, up to date
    scripts/teleop check   <station>        the checks below, nothing started (read-only)
    scripts/teleop sim     <station>        practice: the controllers drive SIMULATED arms (nothing moves; NERO, YAM)
    scripts/teleop try     <station> [min]  the REAL arms, without recording: THEY MOVE (min: xArm6 only)
    scripts/teleop record  <station> [min]  the real arms, recording demos: THEY MOVE (min: xArm6 only)
    scripts/teleop install <station>        install this checkout's programs on the station's PC
    scripts/teleop reviewers <station> [list | add NAME | remove NAME]
                                            who may accept and reject demos on the station's demos page
    scripts/teleop recorded-by <station> <session> <name>   file a session under who really recorded it
    scripts/teleop operators <station> [add|remove NAME]  personal operator keys (a reviewer's key is asked; issue #80)
    scripts/teleop key <station>                 save the operator key a reviewer gave you, on this PC
    scripts/teleop promote <station>             a pull request that gives its real arms the newest nero (issue #75)
    scripts/teleop rollback <station> [--undo]   a pull request that takes its last change back off (issues #48, #75)
    scripts/teleop results <station> <name>      a trainee's practice results, demos and training Level
    scripts/teleop signoff <station> <name> [--back] [--note TEXT]   a trainer signs off Level 2 (a reviewer's key)
    scripts/teleop rig <station>                 at the station PC: confirm (or not) a remote request for the real arms
    scripts/teleop book <station> <when> <minutes> [--note TEXT]   book a time slot (when: now, HH:MM, tomorrow HH:MM, ...)
    scripts/teleop book <station> --cancel <id>   cancel your booking
    scripts/teleop bookings <station>            its bookings, in this PC's time

(python3 scripts/teleop_cli.py ... is the same, also where there is no bash: Windows.)

Before sim, try and record, it checks in plain words, and says how to fix what is wrong:
  - the station's PC can be reached and no session is running there,
  - its programs are this checkout's version (when not, and nothing runs there, it installs them first),
  - adb is found (also outside PATH: the Android SDK's usual places) and exactly one headset is on USB, allowed,
  - the headset's battery,
  - the robot itself (NERO: each arm through the lab's arm helper: no fault, not folding, nobody moving it).
Then it starts the session with the station's own commands (scripts/teleop nero-record and the like), with the
station's address and installed copy (scripts/ops/settings.sh: TELEOP_STATION_*).
"""

from __future__ import annotations

import dataclasses
import glob
import argparse
import getpass
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import stations  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
# What each mode is in the station's own commands (scripts/teleop), robot by robot. None: not there for that robot.
# (from each robot's profile, config/robots/<robot>.conf)
LEGACY = {name: r.commands for name, r in stations.PROFILES.items()}
MODES = ("check", "sim", "practice", "try", "record", "install")


@dataclasses.dataclass
class Check:
    state: str  # ok | warn | fix (fix: the session cannot start until it is fixed)
    what: str
    how: str = ""  # what to do about it


# -- adb and the headset -------------------------------------------------------------------------------------------
def adb_places() -> list[str]:
    """where the Android SDK's adb usually is, on Linux, macOS and Windows"""
    exe = "adb.exe" if os.name == "nt" else "adb"
    roots = [os.environ.get("ANDROID_HOME", ""), os.environ.get("ANDROID_SDK_ROOT", ""), "~/Android/Sdk", "~/Library/Android/sdk",
             os.path.join(os.environ.get("LOCALAPPDATA", ""), "Android", "Sdk") if os.environ.get("LOCALAPPDATA") else "",
             "/opt/android-sdk", "/usr/lib/android-sdk", "/mnt/*/Android/Sdk", "/opt/homebrew/bin/..", "~/platform-tools/.."]
    out = []
    for r in roots:
        if r:
            out += glob.glob(os.path.join(os.path.expanduser(r), "platform-tools", exe))
    return out


def find_adb() -> str | None:
    return shutil.which("adb") or next((p for p in adb_places() if os.access(p, os.X_OK)), None)


def adb_missing_how() -> str:
    if sys.platform == "darwin":
        return "install it: brew install --cask android-platform-tools (see docs/getting_started.md)"
    if os.name == "nt":
        return "install it: winget install Google.PlatformTools, then open a new terminal (see docs/getting_started.md)"
    return "install it: sudo apt install adb, or Google's platform-tools (see docs/getting_started.md)"


def headsets(adb: str) -> list[tuple[str, str]]:
    """(serial, state) of each device adb sees; emulators that are offline are left out"""
    try:
        r = subprocess.run([adb, "devices"], capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return []
    out = []
    for line in r.stdout.replace("\r", "").splitlines()[1:]:
        parts = line.split(None, 1)
        if len(parts) == 2 and not (parts[0].startswith("emulator-") and parts[1] == "offline"):
            out.append((parts[0], parts[1].strip()))
    return out


def check_headset(adb: str | None) -> list[Check]:
    if adb is None:
        return [Check("fix", "adb (it talks to the headset over USB) is not on this PC", adb_missing_how())]
    found = headsets(adb)
    ok = [s for s, st in found if st == "device"]
    if not found:
        return [Check("fix", "no headset on USB", "plug the Quest in with its USB-C cable, put it on and allow USB debugging")]
    if len(found) > 1:
        return [Check("fix", f"{len(found)} devices on USB ({', '.join(s for s, _ in found)})", "unplug all but the headset")]
    serial, state = found[0]
    if state == "unauthorized":
        return [Check("fix", "the headset has not allowed this PC yet", "put it on and answer 'Allow USB debugging' (tick 'Always allow')")]
    if not ok:
        return [Check("fix", f"the headset is on USB but '{state}'", "unplug it and plug it in again; if it stays, restart the headset")]
    out = [Check("ok", f"headset on USB ({serial})")]
    try:
        import headset_power

        b = headset_power.Adb(adb, serial).battery()
        line = headset_power.level_line(b)
        out.append(Check("ok" if b is None or b.level > headset_power.LOW[0] else "warn", line[0].lower() + line[1:]))
    except Exception as e:  # the battery is advice: a failure to read it never stops a session
        out.append(Check("warn", f"headset battery not read ({e})"))
    return out


# -- the station ---------------------------------------------------------------------------------------------------
def this_checkout() -> tuple[str, bool]:
    """(short commit, programs changed but not committed)"""
    head = stations.this_checkout()
    r = subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain", "-uno", "--", "scripts"], capture_output=True, text=True)
    return head, bool(r.stdout.strip())


def git(*args: str) -> str:
    r = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else ""


def release_clean() -> bool:
    r = subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain", "-uno", "--", "scripts", "tests", "config", "docs",
                        ":!config/teleop_session.conf"], capture_output=True, text=True)
    return r.returncode == 0 and not r.stdout.strip()


def release_notes(old: str, new: str) -> list[str]:
    """the pull requests merged from old to new, one line each (as scripts/teleop's release_notes)"""
    out = []
    for c in git("log", "--merges", "--format=%H", f"{old}..{new}").split():
        subj = git("log", "-1", "--format=%s", c)
        if subj.startswith("Merge pull request #"):
            out.append(f"    #{subj.split('#', 1)[1].split()[0]} {(git('log', '-1', '--format=%b', c).splitlines() or [''])[0]}")
    return out or [f"    {git('rev-list', '--count', f'{old}..{new}') or '?'} commit(s)"]


_REMOTES: dict[str, str] = {}


def release_remote(branch: str) -> str:
    """the git remote with the release branch (issue #77, as scripts/teleop's release_remote): the one the branch tracks,
    else the first remote that has it (origin first), else origin. A laptop whose origin is a personal copy of the
    repository finds the team repository's remote."""
    key = f"{ROOT}\n{branch}"
    if key not in _REMOTES:
        r = git("config", f"branch.{branch}.remote")
        if not r:
            names = git("remote").split()
            for c in ["origin"] * ("origin" in names) + [n for n in names if n != "origin"]:
                if subprocess.run(["git", "-C", str(ROOT), "ls-remote", "--exit-code", "--heads", c, branch],
                                  capture_output=True).returncode == 0:
                    r = c
                    break
        _REMOTES[key] = r or "origin"
    return _REMOTES[key]


def release_fetch(branch: str) -> bool:
    """GitHub's branch into <remote>/<branch> (also when it moved back), and its rollback tags"""
    r = release_remote(branch)
    return subprocess.run(["git", "-C", str(ROOT), "fetch", "-q", r, f"+refs/heads/{branch}:refs/remotes/{r}/{branch}",
                           f"+refs/tags/rollback/{branch}/*:refs/tags/rollback/{branch}/*"], capture_output=True).returncode == 0


def is_ancestor(a: str, b: str) -> bool:
    return subprocess.run(["git", "-C", str(ROOT), "merge-base", "--is-ancestor", a, b], capture_output=True).returncode == 0


def _repo_slug(remote: str = "origin") -> str:
    """owner/name of a remote's GitHub repository (from its address), or "" """
    url = git("remote", "get-url", remote)
    m = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?/?$", url)
    return m.group(1) if m else ""


def _release_pr(branch: str, base_tip: str, tree_of: str, parents: list[str], kind: str, title: str, body: str) -> int:
    """a branch on GitHub whose one commit has tree_of's files (parents: base_tip first), and a pull request of it into
    branch (gh, or the address to open it): the release branch is protected, so it only changes by a merged pull request"""
    env = dict(os.environ)
    if not git("config", "user.name"):
        env.update(GIT_AUTHOR_NAME="teleop", GIT_COMMITTER_NAME="teleop")
    if not git("config", "user.email"):
        env.update(GIT_AUTHOR_EMAIL="teleop@localhost", GIT_COMMITTER_EMAIL="teleop@localhost")
    args = ["git", "-C", str(ROOT), "commit-tree", f"{tree_of}^{{tree}}"]
    for p in parents:
        args += ["-p", p]
    r = subprocess.run(args + ["-m", f"{title}\n\n{body}"], capture_output=True, text=True, env=env)
    if r.returncode != 0:
        print(f"Could not make the {kind} commit: {r.stderr.strip()}", file=sys.stderr)
        return 1
    commit, head = r.stdout.strip(), f"{kind}-{branch}-{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}"
    remote = release_remote(branch)
    if subprocess.run(["git", "-C", str(ROOT), "push", "-q", remote, f"{commit}:refs/heads/{head}"]).returncode != 0:
        print(f"Could not push the {kind} branch {head} to GitHub ({remote}): nothing changed.", file=sys.stderr)
        return 1
    slug = _repo_slug(remote)
    made = shutil.which("gh") and slug and subprocess.run(
        ["gh", "pr", "create", "-R", slug, "--base", branch, "--head", head, "--title", title,
         "--body", body + "\n\nMade by `scripts/teleop " + kind + "`."], capture_output=True, text=True)
    if made and made.returncode == 0:
        print(f"Pull request: {made.stdout.strip()}")
    else:
        print(f"Open the pull request on GitHub: https://github.com/{slug or '<owner>/<repo>'}/compare/{branch}...{head}?expand=1")
    print(f"Merge it once its tests pass (about 2 minutes). Nothing changes on the station until then; after it, every"
          f" checkout on {branch} (the station PC's too) takes it at its next session start, before the arms move.")
    return 0


def _ask_station(st: stations.Station) -> bool:
    try:
        typed = input(f"Type the station's name ({st.name}) to go ahead: ").strip()
    except EOFError:
        typed = ""
    if typed != st.name:
        print("Nothing changed.")
        return False
    return True


def _release_station(name: str) -> tuple[stations.Station | None, str, str]:
    """the station, its release branch and its development branch (DEV_BRANCH, default nero)"""
    st = {s.name: s for s in stations.load()}.get(name)
    if st is None or st.problem:
        print(f"There is no usable station '{name}' (scripts/teleop stations).", file=sys.stderr)
        return None, "", ""
    v = settings_vars(st.name)
    branch = v.get("RELEASE_BRANCH", "")
    if not branch:
        print(f"{st.name} has no release branch (RELEASE_BRANCH in config/stations/{st.name}.conf): it runs whatever is"
              " installed; install another version with scripts/teleop install from a checkout of it.", file=sys.stderr)
        return None, "", ""
    return st, branch, v.get("DEV_BRANCH", "") or "nero"


ROLLBACK_MARK = "Rollback-to: "


def rollback(args: list[str]) -> int:
    """scripts/teleop rollback <station> [--undo] (issues #48, #75): a pull request into the station's release branch
    that brings back the files of the version before its last change. The branch is protected, so nothing changes until
    the pull request is merged; then every checkout on it (the station PC's, the operators') takes it at its next
    session start, before the arms move, as an ordinary update. Run it again, or with --undo, to take a rollback back
    off. Afterwards, promote with scripts/teleop promote, which brings everything back with the fix."""
    undo = "--undo" in args
    rest = [a for a in args if a != "--undo"]
    if len(rest) != 1:
        print("usage: scripts/teleop rollback <station> [--undo]", file=sys.stderr)
        return 2
    st, branch, _ = _release_station(rest[0])
    if st is None:
        return 2
    if not release_fetch(branch):
        print(f"Cannot reach GitHub (git fetch of {branch} failed): nothing changed.", file=sys.stderr)
        return 1
    tip = git("rev-parse", "-q", "--verify", f"{release_remote(branch)}/{branch}")
    print(f"(the release branch on {release_remote(branch)}: {git('remote', 'get-url', release_remote(branch))})")
    before = git("rev-parse", "-q", "--verify", f"{tip}^1")
    if not before:
        print(f"{branch} has no version before {tip[:7]}: nothing to go back to.", file=sys.stderr)
        return 1
    last_was_rollback = ROLLBACK_MARK in git("log", "-1", "--format=%B", f"{tip}^2") if git("rev-parse", "-q", "--verify", f"{tip}^2") \
        else ROLLBACK_MARK in git("log", "-1", "--format=%B", tip)
    if undo and not last_was_rollback:
        print(f"Nothing to undo: the last change to {branch} was not a rollback.", file=sys.stderr)
        return 1
    print(f"{branch} is now   {git('log', '-1', '--format=%h %cs %s', tip)}")
    print(f"it would get the files of {git('log', '-1', '--format=%h %cs %s', before)}")
    if last_was_rollback:
        print("Its last change was a rollback: this takes that rollback back off.")
    else:
        print("That takes off these pull requests:\n" + "\n".join(release_notes(before, tip)))
    if not _ask_station(st):
        return 1
    what = "Undo the rollback" if last_was_rollback else f"Roll back {branch}"
    title = f"{what}: the files of {before[:7]} ({git('log', '-1', '--format=%cs', before)})"
    body = (f"{'Takes the last rollback back off' if last_was_rollback else 'Takes off'} the last change to `{branch}`,"
            f" {tip[:7]}:\n" + ("\n".join(release_notes(before, tip)) if not last_was_rollback else "")
            + f"\n\n{ROLLBACK_MARK}{before}")
    return _release_pr(branch, tip, before, [tip], "rollback", title, body)


def promote(args: list[str]) -> int:
    """scripts/teleop promote <station> (issue #75): a pull request into the station's release branch that makes it
    exactly the development branch (DEV_BRANCH, default nero), what was rolled back included, listing the pull
    requests it brings. Merging it is the "OK for the real arms" step."""
    if len(args) != 1:
        print("usage: scripts/teleop promote <station>", file=sys.stderr)
        return 2
    st, branch, dev = _release_station(args[0])
    if st is None:
        return 2
    r = release_remote(branch)
    if not release_fetch(branch) or subprocess.run(["git", "-C", str(ROOT), "fetch", "-q", r,
                                                    f"+refs/heads/{dev}:refs/remotes/{r}/{dev}"], capture_output=True).returncode:
        print(f"Cannot reach GitHub (git fetch of {branch} and {dev} failed): nothing changed.", file=sys.stderr)
        return 1
    tip, new = git("rev-parse", f"{r}/{branch}"), git("rev-parse", f"{r}/{dev}")
    print(f"(the release branch on {r}: {git('remote', 'get-url', r)})")
    if git("rev-parse", f"{tip}^{{tree}}") == git("rev-parse", f"{new}^{{tree}}"):
        print(f"{branch} already has the files of {dev} ({new[:7]}): nothing to promote.")
        return 0
    notes = release_notes(tip, new) if not is_ancestor(new, tip) else []
    print(f"{branch} is now {git('log', '-1', '--format=%h %cs %s', tip)}")
    print(f"it would get the files of {dev} {git('log', '-1', '--format=%h %cs', new)}")
    if notes:
        print("New for the station:\n" + "\n".join(notes))
    rolled = [c for c in git("log", "--format=%H", f"{new}..{tip}").split() if ROLLBACK_MARK in git("log", "-1", "--format=%B", c)]
    if rolled:
        print("It also brings back what a rollback took off.")
    if not _ask_station(st):
        return 1
    body = (f"Promotes `{dev}` ({new[:7]}) to `{branch}`, the version the station's real arms run.\n\n"
            + ("New for the station:\n" + "\n".join(n.replace("    ", "- ", 1) for n in notes) if notes else "")
            + ("\n\nIt also brings back what a rollback took off." if rolled else "")
            + "\n\nMerging it is the OK for the real arms: every checkout on the branch takes it at its next session start.")
    return _release_pr(branch, tip, new, [tip, new], "promote", f"Promote {dev} to {branch}: {git('log', '-1', '--format=%cs', new)}", body)


def release_check(branch: str, mode: str, argv: list[str]) -> tuple[bool, str]:
    """A station's release branch (issue #47; scripts/teleop's release_update and release_gate): a checkout on it,
    behind GitHub's, is brought to the newest one and this command runs again from it; the real arms (try, record)
    run only the newest one, or with TELEOP_UNRELEASED=1 a version being tried. (on the newest release, why not)"""
    on_branch = git("branch", "--show-current") == branch
    fetched = release_fetch(branch)
    head, tip = git("rev-parse", "HEAD"), git("rev-parse", "-q", "--verify", f"{release_remote(branch)}/{branch}")
    if on_branch and fetched and tip and head != tip:
        if not is_ancestor("HEAD", tip):
            # GitHub's is older: rolled back (scripts/teleop rollback, issue #48), when a rollback tag holds this version
            if not (git("tag", "--list", f"rollback/{branch}/*", "--contains", "HEAD") and is_ancestor(tip, "HEAD")):
                return False, f"this checkout's {branch} has commits that GitHub's has not: it is only ever updated from GitHub"
            if not release_clean():
                return False, f"{branch} was rolled back on GitHub, but this checkout has changes that are not committed (git status)"
            if subprocess.run(["git", "-C", str(ROOT), "reset", "-q", "--keep", tip]).returncode != 0:
                return False, f"going back to the rolled-back {branch} failed"
            print(f"{branch} was ROLLED BACK on GitHub: this checkout goes back to {git('log', '-1', '--format=%h %cs')}. Taken out:")
            print("\n".join(release_notes(tip, head)), flush=True)
            os.execv(sys.executable, [sys.executable, str(Path(__file__).resolve()), *argv])
        if not release_clean():
            return False, f"a newer {branch} is out, but this checkout has changes that are not committed (git status)"
        if subprocess.run(["git", "-C", str(ROOT), "merge", "-q", "--ff-only", tip]).returncode != 0:
            return False, f"updating this checkout to the newest {branch} failed"
        print(f"Updated this checkout to the newest {branch} ({git('log', '-1', '--format=%h %cs')}). New since {head[:7]}:")
        print("\n".join(release_notes(head, tip)), flush=True)
        os.execv(sys.executable, [sys.executable, str(Path(__file__).resolve()), *argv])
    on_tip = on_branch and bool(tip) and head == tip and release_clean()
    if on_tip or mode not in ("try", "record"):
        return on_tip, ""
    here = f"{git('branch', '--show-current') or '?'} {git('log', '-1', '--format=%h %cs')}{'' if release_clean() else ', with changes not committed'}"
    if os.environ.get("TELEOP_UNRELEASED") == "1":
        print(f"NOTE: the real arms run a version not promoted for them ({here}), for this session (TELEOP_UNRELEASED=1)."
              " Tell the person at the rig.")
        return False, ""
    return False, (f"the real arms run only the newest {branch}, the versions promoted for them (docs/nero_teleop.md,"
                   f" Versions): this checkout is {here}.\n  git switch {branch} && git pull     then start again\n"
                   f"  To try this version on the real arms anyway: TELEOP_UNRELEASED=1 scripts/teleop ... (tell the person at the rig)")


def check_station(st: stations.Station) -> tuple[list[Check], stations.Status | None]:
    if st.problem:
        return [Check("fix", f"station {st.name} cannot be used: {st.problem}")], None
    s = stations.check(st)
    if not s.online:
        return [Check("fix", f"cannot reach {st.host} ({s.detail})",
                      "is that PC on, and is this PC's Tailscale connected? (tailscale status)")], s
    via = "through its station server" if s.server else "over ssh"
    out = [Check("ok", f"{st.host} reached ({via})")]
    if not s.server and s.page in ("inactive", "failed"):  # its service is installed but stopped: started again (issue #51)
        after = stations.start_page(st)
        if after == "active":
            out.append(Check("warn", "its demos page was down: started it again"))
        else:
            out.append(Check("warn", f"its demos page is down ({s.page}) and did not start",
                             f"on that PC: scripts/ops/station_service.sh status (in ~/{st.dir})"))
    if s.sessions:
        out.append(Check("fix", f"a session has been running there for {s.sessions[0]} min",
                         "someone is using this station: wait until it ends, or ask who it is"))
    else:
        out.append(Check("ok", "no session running"))
    if s.others:
        out.append(Check("warn", f"its PC is running a session of the {' and '.join(s.others)}"))
    head, dirty = this_checkout()
    if not s.installed:
        out.append(Check("warn", "nothing installed there yet", "it is installed first (scripts/teleop install " + st.name + ")"))
    elif s.installed.split()[0] != head:
        out.append(Check("warn", f"its programs are {s.installed.split(',')[0]}, this checkout is {head}",
                         "this checkout's version is installed first (it must be committed and pushed)"))
    else:
        out.append(Check("ok", f"its programs are this checkout's version ({head})"))
    if dirty:
        out.append(Check("warn", "this checkout has program changes that are not committed",
                         "the station's start refuses them: commit and push, or undo them"))
    k = operator_key(st.name)
    if k and s.server:  # this PC's operator key (issue #80), checked with the station's server
        code, ans = ask_station_server(st, "/api/operator", k)
        if code == 200:
            out.append(Check("ok", f"its server knows this PC's operator key: {ans.get('operator')}"))
        elif code == 401:
            out.append(Check("warn", "its server does not know this PC's operator key",
                             f"ask a reviewer for a new one, then: scripts/teleop key {st.name}"))
    return out, s


# -- the robot: what is checked differs (a robot without its own checks says so) ------------------------------------
HELPER_STATE = r"""
import json, os, socket, sys
p = os.path.expanduser(sys.argv[1])
if not os.path.exists(p):
    print(json.dumps({"error": "nohelper"})); sys.exit()
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); s.settimeout(3)
try:
    s.connect(p); s.sendall(b'{"op": "state"}\n'); b = b""
    while not b.endswith(b"\n"):
        c = s.recv(65536)
        if not c: break
        b += c
    print(b.decode().strip())
except OSError as e:
    print(json.dumps({"error": str(e)}))
"""


def run_on(st: stations.Station, argv: list[str]) -> tuple[bool, str]:
    """a short read-only command on the station's PC: (ran, what it printed)"""
    cmd = argv if stations.is_local(st.host) else stations.SSH + [st.host, " ".join(stations._q(a) for a in argv)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, str(e)
    return r.returncode == 0, r.stdout if r.returncode == 0 else (r.stderr.strip().splitlines() or ["?"])[-1]


# Why the NERO arm helper hears nothing from an arm: its state's "link" (helpers before 29 Dec 2026 send none).
# link -> (what, what to do)
NERO_SILENT = {
    "": ("it does not report (no CAN feedback)", "look at its power and cable"),
    "no adapter": ("its USB-CAN adapter is not found on the PC (unplugged?); the helper keeps looking for it",
                   "look at the adapter's USB plug and cable at the PC"),
    "adapter link down": ("its USB-CAN adapter is there, but its CAN link is down",
                          "unplug the adapter and plug it in again (the PC brings it up)"),
    "could not open": ("its USB-CAN adapter is there, but the helper could not open it", "tele.sh status"),
    "arm silent": ("its USB-CAN adapter is there, but the arm does not answer", "look at the arm's power and its CAN cable"),
}


def nero_arms(state: dict, session_running: bool) -> list[Check]:
    """the arm helper's state ({"op": "state"}) in plain words"""
    if state.get("error") == "nohelper":
        return [Check("fix", "the lab's arm helper is not running", "someone at the lab starts it: tele.sh check")]
    if state.get("error"):
        return [Check("fix", f"the lab's arm helper did not answer ({state['error']})", "someone at the lab: tele.sh status")]
    arms = state.get("arms") or {}
    out = []
    for n in ("left", "right"):
        a = arms.get(n)
        if a is None:
            out.append(Check("fix", f"the helper has no {n} arm", "someone at the lab: tele.sh status"))
        elif a.get("phase") == "nocan":
            what, fix = NERO_SILENT.get(a.get("link", ""), NERO_SILENT[""])
            out.append(Check("fix", f"the {n} arm: {what}", f"someone at the lab: {fix}"))
        elif a.get("fault"):
            out.append(Check("fix", f"the {n} arm has a fault ({a['fault']})", f"someone at the lab looks at it, then: tele.sh clear {n}"))
        elif a.get("parking"):
            out.append(Check("fix", f"the {n} arm is still folding into rest", "wait until it is done (its motors go off by themselves)"))
        elif a.get("phase") == "running" and a.get("motion") and not session_running:
            out.append(Check("fix", f"the {n} arm is switched on and MOVING, with no teleop session",
                             "someone at the lab is moving it (tele.sh): ask them before starting"))
        elif a.get("phase") == "running":
            out.append(Check("warn", f"the {n} arm is already switched on (the session takes it from where it is)"))
        else:
            out.append(Check("ok", f"the {n} arm: no fault, not switched on ({a.get('phase', '?')})"))
    return out


YAM_CAN = r"""
import json, os, subprocess, sys
links, hw = json.loads(sys.argv[1]), sys.argv[2]
out = {"hardware": os.path.isfile(hw) and os.path.getsize(hw) > 0, "links": {}}
for arm, dev in links.items():
    r = subprocess.run(["ip", "-details", "link", "show", dev], capture_output=True, text=True)
    t = r.stdout
    out["links"][arm] = {"dev": dev, "there": r.returncode == 0, "up": "state UP" in t or ",UP" in t or "<UP" in t,
                         "bus": (t.split("can state ", 1)[1].split()[0] if "can state " in t else "")}
print(json.dumps(out))
"""

GET_JSON = r"""
import json, sys, urllib.request
try:
    print(json.dumps(json.load(urllib.request.urlopen(sys.argv[1], timeout=4))))
except Exception as e:
    refused = isinstance(getattr(e, "reason", e), ConnectionRefusedError)
    print(json.dumps({"_error": "not running" if refused else f"{type(e).__name__}: {e}"[:120], "_down": refused}))
"""


def yam_arms(found: dict, where: str) -> list[Check]:
    """the YAM arms' CAN links in plain words (the motors are read only by the session's start)"""
    out = []
    for arm, l in found.get("links", {}).items():
        if not l.get("there"):
            out.append(Check("fix", f"the {arm} YAM arm is not connected to {where} (no {l.get('dev')})",
                             "someone at the lab checks the arm's USB-CAN adapter is plugged in and the arm's power is on"))
        elif not l.get("up"):
            out.append(Check("fix", f"the {arm} YAM arm's connection ({l.get('dev')}) is down",
                             f"someone at the lab brings it up as I2RT's setup says (sudo ip link set {l.get('dev')} up type can bitrate 1000000)"))
        elif l.get("bus") == "BUS-OFF":
            out.append(Check("fix", f"the {arm} YAM arm's connection ({l.get('dev')}) is bus-off (it stopped after errors)",
                             "someone at the lab checks the arm's power and cable, then takes the link down and up again"))
        else:
            out.append(Check("ok", f"the {arm} YAM arm is connected ({l.get('dev')}{', ' + l['bus'] if l.get('bus') else ''}); "
                                   "its motors are read by the session's start"))
    if not found.get("hardware"):
        out.append(Check("fix", f"the YAM bring-up is not recorded on {where} (gripper limits and rest poses)", "see docs/yam_teleop.md"))
    return out


def xarm_arm(st_page: dict) -> list[Check]:
    """the lab's own xArm program's status page in plain words"""
    if st_page.get("_error"):
        return [Check("fix", "the lab's arm program is not running" if st_page.get("_down") else f"the lab's arm program does not answer ({st_page['_error']})",
                      "someone at the lab starts it (the stepper page); a session needs it running")]
    out = []
    err = st_page.get("err")
    if err and any(err if isinstance(err, list) else [err]):
        out.append(Check("fix", f"the xArm controller has error {err}", "it is looked at and cleared on the lab side (this tool never clears errors)"))
    if st_page.get("busy") or st_page.get("pending"):
        out.append(Check("fix", "the lab's own arm program is busy or has a step pending", "wait until it is done, or ask who is using it"))
    if not out:
        p = st_page.get("pose") or []
        out.append(Check("ok", "the xArm: no error, not busy" + (f" (tool at x {p[0]:.0f}, y {p[1]:.0f}, z {p[2]:.0f} mm)" if len(p) >= 3 else "")))
    return out


def check_robot(st: stations.Station, s: stations.Status | None, settings: dict[str, str]) -> list[Check]:
    if s is None or not s.online:
        return []
    prof = stations.PROFILES[st.robot]
    how = prof.get("ARMS_CHECK")
    if how == "yam_can":
        links = dict(x.split("=", 1) for x in prof.words("CAN_LINKS") if "=" in x)
        ran, out = run_on(st, ["python3", "-c", YAM_CAN, json.dumps(links), prof.get("HARDWARE_FILE")])
        try:
            return yam_arms(json.loads(out.strip().splitlines()[-1]), "the lab PC") if ran else [Check("warn", f"the arms' connections were not read ({out})")]
        except (ValueError, IndexError):
            return [Check("warn", "the arms' connections: the answer was not understood")]
    if how == "xarm_status":
        ran, out = run_on(st, ["python3", "-c", GET_JSON, settings.get("LAB_STEPPER_STATUS") or prof.get("STATUS_URL")])
        try:
            return xarm_arm(json.loads(out.strip().splitlines()[-1])) if ran else [Check("warn", f"the arm's state was not read ({out})")]
        except (ValueError, IndexError):
            return [Check("warn", "the arm's state: the answer was not understood")]
    if how == "nero_helper":
        sock = settings.get("NERO_HELPER_SOCK") or prof.get("HELPER_SOCK")
        ran, out = run_on(st, ["python3", "-c", HELPER_STATE, sock])
        if not ran:
            return [Check("warn", f"the arms' state was not read ({out})")]
        try:
            state = json.loads(out.strip().splitlines()[-1])
        except (ValueError, IndexError):
            return [Check("warn", "the arm helper's answer was not understood")]
        return nero_arms(state, bool(s.sessions))
    return [Check("warn", f"the {prof.title} arms are not checked here (no ARMS_CHECK in config/robots/{st.robot}.conf): the session's own start checks them")]


# -- the cameras (NERO and YAM: the same camera programs on the station's PC) ------------------------------------------
# Each camera, and the program on the station's PC that serves it (on demand: it opens the camera only while somebody
# watches): the RealSense from lab_rgbd.py (28098), the wrist cameras from lab_usb_cams.py (28097). A wrist camera is
# also a device file, named by the lab PC's USB port (scripts/teleop, NERO_USB_CAMS / YAM_USB_CAMS).
CAMERA_PORTS = {"rs_color": (28098, 28097), "rs_depth": (28098,), "left_wrist": (28097,), "right_wrist": (28097,), "zed": (28097,)}
CAMERA_WORDS = {"rs_color": "the overhead camera (RealSense)", "rs_depth": "the overhead camera's depth", "left_wrist": "the left wrist camera",
                "right_wrist": "the right wrist camera", "zed": "the ZED camera"}

CAMS_PROBE = r"""
import json, os, sys, time, urllib.request
want = json.loads(sys.argv[1])
look = sys.argv[2] == "look"  # "counters": a session is using the cameras; only the files and the servers' counters
out = {}
for cam, w in want.items():
    r = {"device": None, "server": None, "note": "", "frames": 0}
    if w.get("device"):
        r["device"] = os.path.exists(w["device"])
    for port in w["ports"]:
        try:
            st = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/stats", timeout=3))
        except Exception:
            continue
        if cam not in st:
            continue
        r["server"], r["note"] = port, str(st[cam].get("note", ""))
        if r["device"] is False or not look:
            break
        try:  # a few seconds of its stream: the server opens the camera for it, and lets it go after
            t0, buf = time.time(), b""
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/stream/{cam}", timeout=6) as s:
                while time.time() - t0 < 6 and r["frames"] < 5:
                    c = s.read1(65536) if hasattr(s, "read1") else s.read(65536)
                    if not c:
                        break
                    buf += c
                    r["frames"] += c.count(b"\xff\xd9")
                    buf = buf[-4:]
        except Exception as e:
            r["note"] = r["note"] or f"{type(e).__name__}: {e}"[:120]
        break
    out[cam] = r
print(json.dumps(out))
"""


def camera_list(st: stations.Station, settings: dict[str, str], mode: str) -> dict[str, bool]:
    """{camera: recorded} for this station's robot: the cameras its demos record (a missing one stops a demo) and,
    for NERO, the wrist cameras of the headset's view"""
    prof = stations.PROFILES[st.robot]
    rec = [c for c in (settings.get(prof.get("RECORD_CAMS_SETTING")) or "rs_color").replace(",", " ").split()
           if c in CAMERA_PORTS or prof.get("CAMERA_SOURCE") == "wall"]
    cams = {c: mode == "record" for c in rec}
    view = prof.get("VIEW_CAMS_SETTING")
    if not view or settings.get(view, "1") == "1":
        for c in prof.words("CAMERAS"):
            cams.setdefault(c, False)
    return cams


def camera_checks(found: dict, cams: dict[str, bool], where: str, busy: bool = False) -> tuple[list[Check], list[str]]:
    """the probe's answer in plain words, and the recorded cameras that give no picture: the session records without
    them (Shamir, 2026-12-19: record as long as one camera works); when none of the recorded ones works, nothing can
    be recorded: that is to fix. busy: a session is using the cameras, so only their connection and their program's
    last note are known."""
    out, dropped = [], []
    recorded_n = sum(cams.values())
    for cam, recorded in cams.items():
        r, what = found.get(cam) or {}, CAMERA_WORDS.get(cam, cam)
        use = "recorded with every demo" if recorded else "in the headset's view"
        bad, then = ("warn", ": this session records without it") if recorded else ("warn", "")
        if r.get("device") is False:
            dropped += [cam] if recorded and not busy else []
            out.append(Check(bad, f"{what} is not connected to {where} ({use}){then if not busy else ''}",
                             "someone at the lab checks its USB cable: each wrist camera has its own USB port on the lab PC"))
        elif busy:
            note = r.get("note") or ""
            out.append(Check("warn" if note.startswith("no picture") else "ok",
                             f"{what}: {'connected; ' if r.get('device') else ''}"
                             + (f"its program says: {note}" if note else "not looked at (a session is using it)")))
        elif r.get("frames", 0) >= 3:
            out.append(Check("ok", f"{what} sends pictures ({use})"))
        elif r.get("server") is None:
            out.append(Check("ok" if r.get("device") else "warn",
                             f"{what}: {'connected; ' if r.get('device') else ''}its camera program is not running yet (the session's start starts it)"))
        else:
            dropped += [cam] if recorded else []
            out.append(Check(bad, f"{what} sends no picture ({use}){then}: {r.get('note') or 'nothing in 6 s'}",
                             "someone at the lab looks at the camera and its cable"))
    if recorded_n and len(dropped) == recorded_n:
        out.append(Check("fix", "none of the cameras that demos record sends pictures: nothing could be recorded",
                         "someone at the lab looks at the cameras; or practise without recording: scripts/teleop try"))
        dropped = []
    return out, dropped


def check_cameras(st: stations.Station, s: stations.Status | None, settings: dict[str, str], mode: str) -> tuple[list[Check], list[str]]:
    """(the checks, the recorded cameras this session leaves out)"""
    prof = stations.PROFILES[st.robot]
    if s is None or not s.online or mode == "sim":
        return [], []
    if prof.get("CAMERA_SOURCE") == "wall":
        return check_wall(st, settings, mode), []
    if prof.get("CAMERA_SOURCE") != "servers":
        return [], []
    cams = camera_list(st, settings, mode)
    usb = settings.get(prof.get("USB_CAMS_SETTING")) or prof.get("USB_CAMS")
    devices = dict(x.split("=", 1) for x in usb.split() if "=" in x)
    want = {c: {"ports": CAMERA_PORTS[c], "device": devices.get(c, "").split(",")[0]} for c in cams}
    busy = bool(s.sessions)  # a session uses the cameras: no stream is opened, only the counters read
    ran, out = run_on(st, ["python3", "-c", CAMS_PROBE, json.dumps(want), "counters" if busy else "look"])
    try:
        found = json.loads(out.strip().splitlines()[-1]) if ran else None
    except (ValueError, IndexError):
        found = None
    if found is None:
        return [Check("warn", f"the cameras were not looked at ({out if not ran else 'the answer was not understood'})")], []
    return camera_checks(found, cams, "the lab PC", busy)


def check_wall(st: stations.Station, settings: dict[str, str], mode: str) -> list[Check]:
    """the xArm's cameras: the lab's camera wall lists each it serves (its status page; read-only)"""
    prof = stations.PROFILES[st.robot]
    ran, out = run_on(st, ["python3", "-c", GET_JSON, settings.get("LAB_CAMERA_STATUS") or prof.get("CAMERA_STATUS_URL")])
    try:
        page = json.loads(out.strip().splitlines()[-1]) if ran else {"_error": out}
    except (ValueError, IndexError):
        page = {"_error": "the answer was not understood"}
    cams = list(camera_list(st, settings, mode))
    if page.get("_error"):
        return [Check("fix" if mode == "record" else "warn",
                      "the lab's camera wall is not running" if page.get("_down") else f"the lab's camera wall does not answer ({page['_error']})",
                      "someone at the lab starts it; a session takes its cameras from there")]
    have = page.get("cameras") or {}
    return [Check("ok", f"the camera wall has {c}") if c in have else
            Check("warn", f"the camera wall has no {c} (it has: {', '.join(have) or 'none'})", "someone at the lab looks at that camera")
            for c in cams]


# -- the settings' layers -------------------------------------------------------------------------------------------
def _assignments(text: str) -> dict[str, str]:
    """NAME -> its last assignment line, as written (with its comment)"""
    out = {}
    for line in text.splitlines():
        m = stations._ASSIGN.match(line)
        if m:
            out[m.group(1)] = line
    return out


def shared_text() -> str:
    """config/teleop_session.conf as committed (what everyone has), or as it is when this is no git checkout"""
    r = subprocess.run(["git", "-C", str(ROOT), "show", "HEAD:config/teleop_session.conf"], capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else stations.SETTINGS.read_text()


def show_settings(station: str) -> int:
    """the settings that differ from the shared defaults, and the layer each comes from"""
    shared = stations.read_shell_vars(shared_text(), {})
    edited = stations.read_shell_vars(stations.SETTINGS.read_text(), {})
    layers = [("this PC's edits to config/teleop_session.conf", {k: v for k, v in edited.items() if shared.get(k) != v})]
    if station:
        f = stations.STATIONS_DIR / f"{station}.conf"
        if not f.exists():
            print(f"There is no station '{station}' (scripts/teleop stations).")
            return 2
        sv = stations.read_shell_vars(f.read_text(), dict(edited))
        layers.append((f"the station's, config/stations/{station}.conf",
                       {k: v for k, v in sv.items() if k not in STATION_KEYS and edited.get(k) != v}))
    if stations.MY_SETTINGS.exists():
        layers.append(("your own, config/my_settings.conf", stations.read_shell_vars(stations.MY_SETTINGS.read_text(), {})))
    print(f"Settings that differ from the shared defaults (config/teleop_session.conf){' for ' + station if station else ''}, "
          "each layer over the one before:")
    for name, vals in layers:
        print(f"\n  {name}:")
        for k, v in sorted(vals.items()):
            print(f"    {k}={v}")
        if not vals:
            print("    (none)")
    if layers[0][1]:
        print("\nThis PC has edits in the shared file: scripts/teleop settings --move-mine moves them into config/my_settings.conf.")
    return 0


def move_mine(station: str) -> int:
    """this PC's edits to the shared config/teleop_session.conf go to config/my_settings.conf (those the station's file
    now sets the same way are left out), and the shared file goes back to what everyone has (a copy is kept)"""
    if subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--verify", "-q", "HEAD"], capture_output=True).returncode != 0:
        print("This is no git checkout (an installed copy?): nothing to move.")
        return 2
    shared_t, mine_t = shared_text(), stations.SETTINGS.read_text()
    if shared_t == mine_t:
        print("config/teleop_session.conf has no edits on this PC: nothing to move.")
        return 0
    shared, mine = stations.read_shell_vars(shared_t, {}), stations.read_shell_vars(mine_t, {})
    st_vals = {}
    if station:  # the settings the station's file itself sets (its values as bash gives them)
        st_text = (stations.STATIONS_DIR / f"{station}.conf").read_text()
        own = set(_assignments(st_text)) - set(STATION_KEYS)
        st_vals = {k: v for k, v in stations.read_shell_vars(st_text, dict(mine)).items() if k in own}
    lines = _assignments(mine_t)
    moved, skipped = [], []
    for k, v in mine.items():
        if shared.get(k) == v or k not in lines:
            continue
        (skipped if k in st_vals and st_vals[k] == v else moved).append(k)
    gone = [k for k in shared if k not in mine]  # a setting deleted from the shared file on this PC: noted, not moved
    backup = ROOT / "run" / f"teleop_session.conf.before_{time.strftime('%Y%m%d-%H%M%S')}"
    backup.parent.mkdir(exist_ok=True)
    backup.write_text(mine_t)
    if moved:
        head = "" if stations.MY_SETTINGS.exists() else ("# Your own settings, over the shared ones (config/teleop_session.conf) and your station's\n"
                                                        "# (config/stations/<station>.conf): never committed. scripts/teleop settings shows them all.\n")
        with open(stations.MY_SETTINGS, "a") as f:
            f.write(head + f"# moved from this PC's edited config/teleop_session.conf on {time.strftime('%Y-%m-%d')}\n"
                    + "".join(lines[k] + "\n" for k in moved))
    stations.SETTINGS.write_text(shared_t)
    print(f"Moved to config/my_settings.conf: {', '.join(moved) or 'nothing'}")
    if skipped:
        print(f"Left out, the station's file sets them the same way: {', '.join(skipped)}")
    if gone:
        print(f"NOTE: deleted from the shared file on this PC (now back with their defaults): {', '.join(gone)}")
    print(f"config/teleop_session.conf is back to the shared version; the edited one is kept in {backup.relative_to(ROOT)}")
    return 0


# -- running it ----------------------------------------------------------------------------------------------------
MARK = {"ok": "  ok  ", "warn": "  note", "fix": "  FIX "}


def report(st: stations.Station, checks: list[Check]) -> None:
    print(f"Checking {st.name} ({st.title}):")
    for c in checks:
        print(f"{MARK[c.state]}  {c.what}" + (f"\n          -> {c.how}" if c.how and c.state != "ok" else ""))


def station_env(st: stations.Station, adb: str | None) -> dict[str, str]:
    env = dict(os.environ, TELEOP_STATION=st.name, TELEOP_STATION_ROBOT=st.robot, TELEOP_STATION_HOST=st.host, TELEOP_STATION_DIR=st.dir, TELEOP_STATION_PORT=str(st.port))
    if adb and shutil.which("adb") is None:  # the session's own scripts call adb by name
        env["PATH"] = os.path.dirname(adb) + os.pathsep + env.get("PATH", "")
    return env


def legacy(st: stations.Station, mode: str, rest: list[str], env: dict[str, str]) -> int:
    name = LEGACY[st.robot][mode]
    if os.name == "nt" or shutil.which("bash") is None:
        print(f"\nThe checks pass, but a session needs bash, which this PC does not have (Windows: run it in WSL,"
              f" https://learn.microsoft.com/windows/wsl/install). There: scripts/teleop {mode} {st.name}")
        return 2
    argv = ["bash", str(ROOT / "scripts" / "teleop"), name, *rest]
    if mode == "install":
        return subprocess.run(argv, env=env).returncode
    sys.stdout.flush()
    os.execvpe("bash", argv, env)
    return 0  # not reached


STATION_KEYS = ("TITLE", "ROBOT", "HOST", "DIR", "PORT")  # a station file's own names: not settings


def settings_vars(station: str = "") -> dict[str, str]:
    """the settings as scripts/ops/settings.sh layers them: the shared defaults, the station's, this person's"""
    v: dict[str, str] = {}
    layers = [stations.SETTINGS, stations.STATIONS_DIR / f"{station}.conf" if station else None, stations.MY_SETTINGS]
    for i, f in enumerate(layers):
        if f is None or not f.exists():
            continue
        try:
            new = stations.read_shell_vars(f.read_text(), v)
        except OSError:
            continue
        if i == 1:  # the station file: its settings only
            new = {k: x for k, x in new.items() if k not in STATION_KEYS or k in v}
            new.update({k: v[k] for k in STATION_KEYS if k in v})
        v = new
    return v


EXPORT_VENV = ".venv-lerobot"  # on the station's PC, in its installed copy: LeRobot and a CPU-only torch (about 1.5 GB)
EXPORT_SETUP = ("command -v uv >/dev/null && {{ uv venv -q -p 3.12 {v} && VIRTUAL_ENV={v} uv pip install -q --index-strategy "
                "unsafe-best-match --extra-index-url https://download.pytorch.org/whl/cpu torch torchvision 'lerobot[dataset]'; }} "
                "|| {{ python3 -m venv {v} && {v}/bin/pip install -q --extra-index-url https://download.pytorch.org/whl/cpu "
                "torch torchvision 'lerobot[dataset]'; }}")


def export(argv: list[str]) -> int:
    """scripts/teleop export <station> <session> ... --task "what the demos do" [--all] [--setup]: the session's accepted
    demos as a LeRobot dataset, made on the station's PC (scripts/episodes_lerobot.py) in its exports/ folder"""
    ap = argparse.ArgumentParser(prog="scripts/teleop export", description=export.__doc__)
    ap.add_argument("station")
    ap.add_argument("sessions", nargs="*")
    ap.add_argument("--task", default="", help="what the demos do, in words (LeRobot's task)")
    ap.add_argument("--all", action="store_true", help="every saved demo, not only those accepted on the demos page")
    ap.add_argument("--cams", default="", help="cameras, with commas (default: those every chosen demo recorded)")
    ap.add_argument("--setup", action="store_true", help=f"first make LeRobot's environment on the station's PC ({EXPORT_VENV}, about 1.5 GB)")
    a = ap.parse_args(argv)
    st = {s.name: s for s in stations.load()}.get(a.station)
    if st is None or st.problem:
        print(f"Station '{a.station}': {st.problem if st else 'there is none'} (scripts/teleop stations).", file=sys.stderr)
        return 2
    if not a.setup and (not a.sessions or not a.task):
        print('usage: scripts/teleop export <station> <session> ... --task "what the demos do" [--all]', file=sys.stderr)
        return 2
    if st.robot not in ("nero", "yam"):
        print(f"{st.name}: the export is for the two-arm robots (NERO, YAM); {stations.ROBOTS[st.robot]} records differently.", file=sys.stderr)
        return 2
    d = st.dir.rstrip("/")  # under the home folder (or absolute): the script starts there
    venv = f"{d}/{EXPORT_VENV}"
    q = stations._q
    steps = ["cd ~"]
    if a.setup:
        steps.append(f"test -x {venv}/bin/python || {{ echo 'Making the LeRobot environment ({EXPORT_VENV}, about 1.5 GB) ...'; "
                     f"( cd {d} && {EXPORT_SETUP.format(v=EXPORT_VENV)} ); }}")
    if a.sessions:
        steps.append(f"test -x {venv}/bin/python || {{ echo 'LeRobot is not set up on this PC yet: run it once with --setup'; exit 3; }}")
        out = f"{d}/exports/{a.sessions[0]}{'_and_more' if len(a.sessions) > 1 else ''}_lerobot"
        cmd = [f"{venv}/bin/python", f"{d}/scripts/episodes_lerobot.py", *[f"{d}/episodes/{x}" for x in a.sessions],
               "--out", out, "--task", a.task, "--robot-type", f"{st.robot}_bimanual"] + (["--all"] if a.all else []) + \
              (["--cams", a.cams] if a.cams else [])
        steps.append(f"mkdir -p {d}/exports && nice -n 19 " + " ".join(q(x) for x in cmd) + " 2>&1 | { grep --line-buffered -v 'Svt\\[\\|Warning\\|warn(' || true; }")
    script = "set -o pipefail; " + " && ".join(steps)  # the export's own exit status, not the filter's
    argv2 = ["bash", "-c", script] if stations.is_local(st.host) else stations.SSH + [st.host, "bash -c " + q(script)]
    return subprocess.call(argv2, stdin=subprocess.DEVNULL)


def reviewers(args: list[str]) -> int:
    """scripts/teleop reviewers <station> [list | add NAME | remove NAME]: who may accept and reject demos on the
    station's demos page. Kept on the station PC only (reviewers.json in its installed copy), never in the repository."""
    if not args or (args[1:2] and args[1] not in ("list", "add", "remove")) or (args[1:2] in (["add"], ["remove"]) and len(args) != 3):
        print("usage: scripts/teleop reviewers <station> [list | add NAME | remove NAME]", file=sys.stderr)
        return 2
    st = {s.name: s for s in stations.load()}.get(args[0])
    if st is None or st.problem:
        print(f"There is no usable station '{args[0]}' (scripts/teleop stations).", file=sys.stderr)
        return 2
    what = args[1] if len(args) > 1 else "list"
    flag = {"list": ["--list-reviewers"], "add": ["--add-reviewer", args[-1]], "remove": ["--remove-reviewer", args[-1]]}[what]
    key = None
    if what in ("add", "remove"):  # only a reviewer changes the list (issue #73): the key goes over ssh's input, never a command line
        try:
            key = getpass.getpass("Your reviewer key (not shown; just Enter if there are no reviewers yet): ")
        except (EOFError, KeyboardInterrupt):
            print(file=sys.stderr)
            return 1
    r = on_station(st, flag, None if key is None else key.strip() + "\n")
    if r == 2:
        print(f"(If {st.name}'s programs predate reviewers, install first: scripts/teleop install {st.name}.)", file=sys.stderr)
    return r


def operators(args: list[str]) -> int:
    """scripts/teleop operators <station> [list | add NAME | remove NAME] (issue #80): who has a personal operator key
    for sessions through the station server. Kept on the station PC only (operators.json); add and remove ask for your
    own reviewer key, sent to the station as input."""
    if not args or (args[1:2] and args[1] not in ("list", "add", "remove")) or (args[1:2] in (["add"], ["remove"]) and len(args) != 3):
        print("usage: scripts/teleop operators <station> [list | add NAME | remove NAME]", file=sys.stderr)
        return 2
    st = {s.name: s for s in stations.load()}.get(args[0])
    if st is None or st.problem:
        print(f"There is no usable station '{args[0]}' (scripts/teleop stations).", file=sys.stderr)
        return 2
    what = args[1] if len(args) > 1 else "list"
    flag = {"list": ["--list-operators"], "add": ["--add-operator", args[-1]], "remove": ["--remove-operator", args[-1]]}[what]
    key = None
    if what in ("add", "remove"):
        try:
            key = getpass.getpass("Your reviewer key (not shown): ")
        except (EOFError, KeyboardInterrupt):
            print(file=sys.stderr)
            return 1
    r = on_station(st, flag, None if key is None else key.strip() + "\n")
    if r == 2:
        print(f"(If {st.name}'s programs predate operator keys, it gets them with the next promotion.)", file=sys.stderr)
    return r


def key_file(station: str) -> Path:
    """where this PC keeps its operator key for a station (issue #80): only readable by its owner, never in the repository"""
    base = Path(os.environ.get("TELEOP_KEY_DIR") or Path.home() / ".config" / "quest-teleop" / "keys")
    return base / f"{station}.key"


def operator_key(station: str) -> str:
    try:
        return key_file(station).read_text().strip()
    except OSError:
        return ""


def ask_station_server(st: stations.Station, path: str, key: str, timeout: float = 5.0) -> tuple[int, dict]:
    """GET path from the station's server with an operator key: (HTTP status, its answer), (0, {}) when it does not answer"""
    import urllib.error
    import urllib.request

    req = urllib.request.Request(stations.server_url(st) + path.lstrip("/"), headers={"Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except ValueError:
            return e.code, {}
    except (OSError, ValueError):
        return 0, {}


def station_call(st: stations.Station, method: str, path: str, key: str, body: dict | None = None,
                 timeout: float = 10.0) -> tuple[int, dict]:
    """a request to the station's server with an operator key: (HTTP status, its answer), (0, {}) when it does not answer"""
    import urllib.error
    import urllib.request

    data = json.dumps(body).encode() if body is not None else (b"" if method == "POST" else None)
    req = urllib.request.Request(stations.server_url(st) + path.lstrip("/"), data=data, method=method,
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except ValueError:
            return e.code, {}
    except (OSError, ValueError):
        return 0, {}


def parse_when(words: list[str], now: float | None = None) -> float | None:
    """now | HH:MM (today; tomorrow if it has passed) | tomorrow HH:MM | YYYY-MM-DD HH:MM, in this PC's time: seconds"""
    import datetime as dt

    now = time.time() if now is None else now
    w = " ".join(words).strip().lower()
    if w == "now":
        return now
    today = dt.datetime.fromtimestamp(now)
    for fmt in ("%Y-%m-%d %H:%M", "%H:%M", "tomorrow %H:%M"):
        try:
            t = dt.datetime.strptime(w, fmt)
        except ValueError:
            continue
        if fmt == "%Y-%m-%d %H:%M":
            return t.timestamp()
        t = today.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)
        if fmt.startswith("tomorrow") or t.timestamp() < now - 300:
            t += dt.timedelta(days=1)
        return t.timestamp()
    return None


def book(args: list[str]) -> int:
    """scripts/teleop book <station> <when> <minutes> [--note TEXT] | book <station> --cancel <id> (issue #22): a time
    slot on a station, with this PC's operator key (scripts/teleop key <station>); times in this PC's own time zone"""
    import bookings

    usage = ("usage: scripts/teleop book <station> <when> <minutes> [--note TEXT]\n"
             "         when: now | HH:MM | tomorrow HH:MM | YYYY-MM-DD HH:MM (this PC's time)\n"
             "       scripts/teleop book <station> --cancel <id>      (scripts/teleop bookings <station> lists them)")
    note = ""
    if "--note" in args:
        i = args.index("--note")
        note, args = " ".join(args[i + 1:]), args[:i]
    if len(args) < 2:
        print(usage, file=sys.stderr)
        return 2
    st = next((s for s in stations.load() if s.name == args[0]), None)
    if st is None or st.problem:
        print(f"No usable station '{args[0]}' (scripts/teleop stations).", file=sys.stderr)
        return 2
    k = operator_key(st.name)
    if not k:
        print(f"This PC has no operator key for {st.name}: ask a reviewer for one, then scripts/teleop key {st.name}", file=sys.stderr)
        return 2
    if args[1] == "--cancel":
        if len(args) != 3:
            print(usage, file=sys.stderr)
            return 2
        code, ans = station_call(st, "POST", f"/api/bookings/{args[2]}/cancel", k)
        if code == 200:
            print(f"Cancelled: {bookings.describe(ans['cancelled'])}")
            return 0
        print(f"Not cancelled: {ans.get('error') or f'its server did not answer ({stations.server_url(st)})'}", file=sys.stderr)
        return 1
    if not args[-1].isdigit() or len(args) < 3:
        print(usage, file=sys.stderr)
        return 2
    t = parse_when(args[1:-1])
    if t is None:
        print(f"Not a time: {' '.join(args[1:-1])!r}\n{usage}", file=sys.stderr)
        return 2
    code, ans = station_call(st, "POST", "/api/bookings", k, {"start": t, "minutes": int(args[-1]), "note": note})
    if code == 200:
        print(f"Booked {st.name}: {bookings.describe(ans['booking'])}   (this PC's time; cancel: scripts/teleop book {st.name} --cancel {ans['booking']['id']})")
        return 0
    print(f"Not booked: {ans.get('error') or f'its server did not answer ({stations.server_url(st)})'}", file=sys.stderr)
    return 1


def list_bookings(args: list[str]) -> int:
    """scripts/teleop bookings <station> (issue #22): its bookings not over yet, in this PC's own time"""
    import bookings

    st = next((s for s in stations.load() if s.name == (args or [""])[0]), None)
    if st is None or st.problem or len(args) != 1:
        print("usage: scripts/teleop bookings <station>   (scripts/teleop stations lists them)", file=sys.stderr)
        return 2
    s = stations.check(st)
    if not s.online:
        print(f"Cannot reach {st.name} ({s.detail}).", file=sys.stderr)
        return 1
    if not s.bookings:
        print(f"{st.name}: no bookings. Book: scripts/teleop book {st.name} <when> <minutes>")
        return 0
    print(f"{st.name}: bookings, in this PC's time ({time.strftime('%Z')}):")
    for b in s.bookings:
        print(f"  {'NOW  ' if b['start'] <= time.time() else '     '}{bookings.describe(b)}")
    return 0


def booking_checks(st: stations.Station, s: stations.Status | None, me: str) -> list[Check]:
    """a start during someone else's booking warns first; one booked to start soon is said (issue #22)"""
    if s is None or not s.bookings:
        return []
    now, out = time.time(), []
    held = next((b for b in s.bookings if b["start"] <= now < b["end"]), None)
    until = lambda t: time.strftime("%H:%M", time.localtime(t))  # noqa: E731
    if held and held["operator"] == me:
        out.append(Check("ok", f"booked by you until {until(held['end'])}"))
    elif held:
        out.append(Check("warn", f"BOOKED by {held['operator']} until {until(held['end'])} (this PC's time)",
                          f"scripts/teleop bookings {st.name}; ask them before using it"))
    nxt = next((b for b in s.bookings if now <= b["start"] < now + 3600 and b["operator"] != me), None)
    if nxt:
        out.append(Check("warn", f"booked by {nxt['operator']} from {until(nxt['start'])}", "end your session by then"))
    return out


def my_operator_name(st: stations.Station) -> str:
    """the operator this PC's key belongs to (scripts/teleop key), "" when it has none or the server does not answer"""
    k = operator_key(st.name)
    if not k:
        return ""
    code, ans = ask_station_server(st, "/api/operator", k)
    return str(ans.get("operator", "")) if code == 200 else ""


def key(args: list[str]) -> int:
    """scripts/teleop key <station> [--forget] (issue #80): saves the operator key a reviewer gave you, after checking it
    with the station's server, in ~/.config/quest-teleop/keys/<station>.key (only you can read it)"""
    forget = "--forget" in args
    rest = [a for a in args if a != "--forget"]
    if len(rest) != 1:
        print("usage: scripts/teleop key <station> [--forget]", file=sys.stderr)
        return 2
    st = {s.name: s for s in stations.load()}.get(rest[0])
    if st is None or st.problem:
        print(f"There is no usable station '{rest[0]}' (scripts/teleop stations).", file=sys.stderr)
        return 2
    f = key_file(st.name)
    if forget:
        f.unlink(missing_ok=True)
        print(f"This PC no longer has an operator key for {st.name}.")
        return 0
    try:
        k = getpass.getpass(f"Your operator key for {st.name} (not shown): ").strip()
    except (EOFError, KeyboardInterrupt):
        print(file=sys.stderr)
        return 1
    if not k:
        print("Nothing saved.")
        return 1
    code, ans = ask_station_server(st, "/api/operator", k)
    if code == 401:
        print(f"{st.name} does not know this key: nothing saved. (Ask a reviewer for a new one.)", file=sys.stderr)
        return 1
    f.parent.mkdir(parents=True, exist_ok=True)
    f.parent.chmod(0o700)
    tmp = f.with_name(f".{f.name}.part")
    tmp.write_text(k + "\n")
    tmp.chmod(0o600)
    tmp.replace(f)
    if code == 200:
        print(f"Saved: {st.name} knows you as {ans.get('operator')}. ({f}, only you can read it)")
    else:
        print(f"Saved in {f}, but {st.name}'s server did not answer, so the key is not checked yet"
              f" ({stations.server_url(st)}; scripts/teleop check {st.name} checks it later).")
    return 0


def recorded_by(args: list[str]) -> int:
    """scripts/teleop recorded-by <station> <session> <name>: file a session under the person who really recorded it
    (by_operator/<name>/ on the station; the demos page shows it), e.g. after someone pressed Enter for another's name."""
    if len(args) != 3:
        print("usage: scripts/teleop recorded-by <station> <session> <name>   (the session as the demos page names it)", file=sys.stderr)
        return 2
    st = {s.name: s for s in stations.load()}.get(args[0])
    if st is None or st.problem:
        print(f"There is no usable station '{args[0]}' (scripts/teleop stations).", file=sys.stderr)
        return 2
    return on_station(st, ["--recorded-by", args[1], args[2]])


def results(args: list[str]) -> int:
    """scripts/teleop results <station> <name>: a trainee's practice results, demos and training Level, as the
    station keeps them (scripts/training.py; docs/training_levels.md; issue #45)"""
    if len(args) != 2:
        print("usage: scripts/teleop results <station> <name>   (the name typed at the practice or recording start)", file=sys.stderr)
        return 2
    st = {s.name: s for s in stations.load()}.get(args[0])
    if st is None or st.problem:
        print(f"There is no usable station '{args[0]}' (scripts/teleop stations).", file=sys.stderr)
        return 2
    return on_station(st, ["--results", args[1]])


def signoff(args: list[str]) -> int:
    """scripts/teleop signoff <station> <trainee> [--back] [--note TEXT]: a trainer (a reviewer, with their key) signs
    off a trainee's Level 2 after a supervised session on the real robot, or with --back sends them back to it
    (docs/training_levels.md; issue #105). Kept on the station PC and logged; scripts/teleop results shows it."""
    back = "--back" in args
    rest = [a for a in args if a != "--back"]
    note = ""
    if "--note" in rest:
        i = rest.index("--note")
        if i + 1 >= len(rest):
            rest = []
        else:
            note, rest = rest[i + 1], rest[:i] + rest[i + 2:]
    if len(rest) != 2:
        print("usage: scripts/teleop signoff <station> <trainee> [--back] [--note \"the tasks approved, or why back\"]", file=sys.stderr)
        return 2
    st = {s.name: s for s in stations.load()}.get(rest[0])
    if st is None or st.problem:
        print(f"There is no usable station '{rest[0]}' (scripts/teleop stations).", file=sys.stderr)
        return 2
    import getpass

    key = getpass.getpass("Your reviewer key (not shown): ")
    return on_station(st, ["--sign-off", rest[1]] + (["--back"] if back else []) + (["--note", note] if note else []),
                      key.strip() + "\n")


def rig(args: list[str]) -> int:
    """scripts/teleop rig <station>, at the station PC itself: someone at the arms answers a remote operator's request
    for the real arms (issue #110). Runs against the installed copy, with this terminal's keyboard."""
    if len(args) != 1:
        print("usage: scripts/teleop rig <station>   (at the station PC, by someone at the arms)", file=sys.stderr)
        return 2
    st = {s.name: s for s in stations.load()}.get(args[0])
    if st is None or st.problem:
        print(f"There is no usable station '{args[0]}' (scripts/teleop stations).", file=sys.stderr)
        return 2
    if not stations.is_local(st.host):
        print(f"Not from here: scripts/teleop rig is typed at {st.name}'s own PC, by someone at the arms.", file=sys.stderr)
        return 3
    d = st.dir if st.dir.startswith("/") else os.path.expanduser(f"~/{st.dir}")
    return subprocess.run([sys.executable, f"{d}/scripts/station_server.py", "--dir", d, "--station", st.name, "--rig"]).returncode


def on_station(st: stations.Station, flag: list[str], stdin_text: str | None = None) -> int:
    """runs station_server.py with FLAG on the station PC, against its installed copy (stdin_text: its input)"""
    d = st.dir if st.dir.startswith("/") else f"$HOME/{st.dir}"
    script = f'python3 "{d}/scripts/station_server.py" --dir "{d}" ' + " ".join(stations._q(a) for a in flag)
    # ssh -n gives the command no input: not when there is some (a key; issue #92: the keys never reached the station)
    ssh = stations.SSH if stdin_text is None else [a for a in stations.SSH if a != "-n"]
    cmd = ["bash", "-c", script] if stations.is_local(st.host) else ssh + [st.host, "bash -c " + stations._q(script)]
    try:
        r = subprocess.run(cmd, timeout=60, **({"input": stdin_text, "text": True} if stdin_text is not None else {"stdin": subprocess.DEVNULL}))
    except (OSError, subprocess.TimeoutExpired) as e:
        print(f"{st.name}: {e}", file=sys.stderr)
        return 1
    return r.returncode


def ssh_works(st: stations.Station) -> bool:
    """can this PC run commands on the station's PC over ssh (lab members), or not (a remote trainee: issue #89)?"""
    if stations.is_local(st.host):
        return True
    try:
        return subprocess.run(["ssh", "-n", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", st.host, "true"],
                              capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def remote_practice(st: stations.Station, exercise: str) -> int:
    """scripts/teleop practice <station> <exercise> from a PC without ssh access to the station (issue #89): the station's
    server starts the exercise in its simulation, with the station's own settings, and carries the session's data;
    this PC needs only the server's port and its operator key (scripts/teleop key <station>)"""
    print(f"{st.name}: a practice session through its station server (this PC has no ssh access to it, or --remote).")
    checks, who = remote_checks(st)
    if checks is None:
        return 1
    env = station_env(st, find_adb())
    env.update(TELEOP_REMOTE="1", TELEOP_SERVER=stations.server_url(st), TELEOP_KEY_FILE=str(key_file(st.name)),
               TELEOP_PRACTICE=exercise, OPERATOR_NAME=who)
    print(f"\nPractice: {exercise}, in the simulation (no arm moves), as {who}. The goal and your score show in the headset.", flush=True)
    print(f"\nStarting: {LEGACY[st.robot]['sim']} on {st.name}, through its station server\n", flush=True)
    return legacy(st, "sim", [], env)


def remote_real(st: stations.Station, mode: str, ask=None) -> int:
    """scripts/teleop try|record <station> from a PC without ssh access to the station (issue #119): asks its server for
    the REAL arms; someone at the arms confirms it at the station PC (scripts/teleop rig, issue #110); the server then
    checks and brings up the arms and starts the session with the station's own settings (issue #117); the session's
    data, the headset's camera pictures included, goes through the server's port"""
    print(f"{st.name}: the REAL arms, through its station server (this PC has no ssh access to it, or --remote).")
    checks, who = remote_checks(st)
    if checks is None:
        return 1
    print(f"\nTHE REAL {st.robot.upper()} ARMS WILL MOVE, at the station, with its own settings, as {who}.")
    print("  1. This PC asks the station's server; someone AT THE ARMS must confirm it at the station PC "
          f"(scripts/teleop rig {st.name}), within 10 minutes.")
    print("  2. The server then checks the arms and cameras and brings both arms to ready (a few minutes).")
    print("  3. You operate them with the headset" + (" and record demos (right thumb A starts and saves one, B discards it)"
                                                    if mode == "record" else "") + ".")
    print("  Ctrl-C here ends it: the arms go back to ready and are parked. The person at the arms can stop it at any time.")
    try:
        yes = (ask or input)("Ask for the real arms now? [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        yes = False
    if not yes:
        print("Not asked.")
        return 1
    env = station_env(st, find_adb())
    env.update(TELEOP_REMOTE="1", TELEOP_REAL=mode, TELEOP_SERVER=stations.server_url(st), TELEOP_KEY_FILE=str(key_file(st.name)),
               OPERATOR_NAME=who)
    print(f"\nStarting: {LEGACY[st.robot][mode]} on {st.name}, through its station server\n", flush=True)
    return legacy(st, mode, [], env)


def remote_checks(st: stations.Station) -> tuple[list[Check] | None, str]:
    """what a session through the station's server needs, checked and reported: its server, a free station, this PC's
    operator key, one headset. (None, "") when something is to be fixed first; else the checks and the operator's name"""
    k = operator_key(st.name)
    checks: list[Check] = []
    s = stations.check(st)
    if not s.online or not s.server:
        checks.append(Check("fix", f"its station server does not answer from here ({stations.server_url(st)})",
                            "is this PC's Tailscale connected, and does this PC have access to that port? (ask the lab)"))
    else:
        checks.append(Check("ok", f"its station server answers ({stations.server_url(st)})"))
        checks.append(Check("fix", f"a session has been running there for {s.sessions[0]} min", "wait until it ends")
                      if s.sessions else Check("ok", "no session running"))
        head, _ = this_checkout()
        if s.installed and s.installed.split()[0] != head:
            checks.append(Check("warn", f"it runs {s.installed.split(',')[0]}, this checkout is {head}",
                                "the station's version runs; if something does not work, tell the lab"))
    who = ""
    if not k:
        checks.append(Check("fix", "this PC has no operator key for it", f"ask a reviewer for one, then: scripts/teleop key {st.name}"))
    elif s.server:
        code, ans = ask_station_server(st, "/api/operator", k)
        who = str(ans.get("operator", "")) if code == 200 else ""
        checks.append(Check("ok", f"its server knows this PC's operator key: {who}") if who else
                      Check("fix", "its server does not know this PC's operator key",
                            f"ask a reviewer for a new one, then: scripts/teleop key {st.name}"))
    for c in booking_checks(st, s, who):  # its server refuses a session during someone else's booking (issue #22)
        checks.append(Check("fix", c.what, c.how) if c.what.startswith("BOOKED") else c)
    checks += check_headset(find_adb())
    report(st, checks)
    blocked = [c for c in checks if c.state == "fix"]
    if blocked:
        print(f"\nNot started: {len(blocked)} thing(s) to fix first (marked FIX above).")
        return None, ""
    return checks, who


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    if args[0] == "stations":
        return stations.main(["list"])
    if args[0] == "export":
        return export(args[1:])
    if args[0] == "reviewers":
        return reviewers(args[1:])
    if args[0] == "recorded-by":
        return recorded_by(args[1:])
    if args[0] == "rollback":
        return rollback(args[1:])
    if args[0] == "promote":
        return promote(args[1:])
    if args[0] == "operators":
        return operators(args[1:])
    if args[0] == "key":
        return key(args[1:])
    if args[0] == "results":
        return results(args[1:])
    if args[0] == "signoff":
        return signoff(args[1:])
    if args[0] == "rig":
        return rig(args[1:])
    if args[0] == "book":
        return book(args[1:])
    if args[0] == "bookings":
        return list_bookings(args[1:])
    if args[0] == "settings":
        rest = args[1:]
        mv = "--move-mine" in rest
        name = next((a for a in rest if not a.startswith("-")), "")
        return move_mine(name) if mv else show_settings(name)
    if args[0] not in MODES or len(args) < 2:
        print(f"usage: scripts/teleop {{{'|'.join(MODES)}}} <station>   (scripts/teleop stations lists them)", file=sys.stderr)
        return 2
    mode, name, rest = args[0], args[1], args[2:]
    exercise = ""
    remote = "--remote" in rest  # through the station's server even with ssh access (issues #89, #119; for testing)
    rest = [a for a in rest if a != "--remote"]
    if mode == "practice":  # a simulation with an exercise and a score (scripts/practice.py): no arm moves
        import practice

        exercise = rest[0] if rest else ""
        if exercise not in practice.EXERCISES:
            print(f"usage: scripts/teleop practice <station> <exercise>; the exercises: {', '.join(practice.EXERCISES)}", file=sys.stderr)
            return 2
        mode, rest = "sim", rest[1:]
    found = {s.name: s for s in stations.load()}
    st = found.get(name)
    if st is None:
        print(f"There is no station '{name}'. The stations: {', '.join(sorted(found)) or 'none'} (scripts/teleop stations).", file=sys.stderr)
        return 2
    if rest and st.robot != "xarm6":  # the NERO and YAM sessions have no session time limit (each demo has DEMO_MAX_MIN)
        print(f"{st.name}: a {stations.ROBOTS[st.robot]} session has no time limit; leave out '{' '.join(rest)}' "
              f"(Ctrl-C ends it; each demo is closed after DEMO_MAX_MIN minutes).", file=sys.stderr)
        return 2
    if not st.problem and LEGACY[st.robot].get(mode, "") is None:
        print(f"{st.name} ({stations.ROBOTS[st.robot]}) has no '{mode}'. It has: "
              f"{', '.join(m for m, c in LEGACY[st.robot].items() if c)}.", file=sys.stderr)
        return 2
    # a simulation-only station (REAL_ARMS=no in its file, issue #179): nothing on real arms there
    if mode in ("try", "record") and not st.problem and settings_vars(st.name).get("REAL_ARMS", "yes") == "no":
        print(f"{st.name} is a simulation-only station: it has no real arms. Practise there instead: "
              f"scripts/teleop practice {st.name} <exercise>", file=sys.stderr)
        return 2
    # the real arms from a PC without ssh access (issue #119): the station runs its own released version and checks it
    # there (scripts/teleop's server mode, issue #117), so this PC's checkout is not held to the release branch
    if mode in ("try", "record") and st.robot == "nero" and not st.problem and (remote or (operator_key(st.name) and not ssh_works(st))):
        return remote_real(st, mode)
    release = "" if st.problem else settings_vars(st.name).get("RELEASE_BRANCH", "")
    on_release = False
    if release and mode != "check":
        on_release, why = release_check(release, mode, sys.argv[1:] if argv is None else argv)
        if why:
            print(f"STOP: {why}", file=sys.stderr)
            return 1
    if exercise and st.robot == "nero" and not st.problem and (remote or (operator_key(st.name) and not ssh_works(st))):
        return remote_practice(st, exercise)
    checks, s = check_station(st)
    if mode == "install":
        report(st, checks)
        if any(c.state == "fix" for c in checks):
            print("\nNot installed: fix what is marked FIX above, then run it again.")
            return 1
        return legacy(st, "install", [], station_env(st, find_adb()))
    adb = find_adb()
    checks += check_headset(adb)
    dropped, rec_cams = [], []
    settings = settings_vars(st.name) if mode != "sim" else {}
    if settings.get("REAL_ARMS", "yes") == "no":  # a simulation-only station (issue #179): no arms or cameras to look at
        checks.append(Check("ok", "a simulation-only station: no arms or cameras to check"))
    elif mode != "sim":  # practice in simulation does not use the real arms or cameras
        checks += check_robot(st, s, settings)
        cam_checks, dropped = check_cameras(st, s, settings, mode)
        checks += cam_checks
        rec_cams = [c for c, r in camera_list(st, settings, mode).items() if r and c not in dropped]
    booked = booking_checks(st, s, my_operator_name(st) if s is not None and s.bookings else "")
    checks += booked
    report(st, checks)
    blocked = [c for c in checks if c.state == "fix"]
    if mode not in ("check", "install") and not blocked and any(c.what.startswith("BOOKED") for c in booked):
        try:  # someone else's slot: a lab session is not refused (a lab PC has no key to tell), but asked about first
            yes = input("\nSomeone else has booked this station now. Start anyway? [y/N] ").strip().lower() in ("y", "yes")
        except EOFError:
            yes = False
        if not yes:
            print("Not started.")
            return 1
    if mode == "check":
        print("\nReady to start." if not blocked else f"\nNot ready: {len(blocked)} thing(s) to fix (marked FIX above).")
        return 1 if blocked else 0
    if blocked:
        print(f"\nNot started: {len(blocked)} thing(s) to fix first (marked FIX above).")
        return 1
    env = station_env(st, adb)
    if dropped and mode == "record":  # the recorder refuses a demo while a listed camera is missing: list the working ones
        env["TELEOP_RECORD_CAMS"] = ",".join(rec_cams)
        print(f"\nRecording {', '.join(CAMERA_WORDS.get(c, c) for c in rec_cams)} only, this session.")
    head, _ = this_checkout()
    if s is not None and (not s.installed or s.installed.split()[0] != head):
        print(f"\nInstalling this checkout's programs ({head}) on {st.name} first ...", flush=True)
        if on_release:  # the station's release replaces whatever is there (a version tried in the simulation, an older one)
            old = s.installed.split()[0] if s.installed else ""
            if old and git("rev-parse", "-q", "--verify", f"{old}^{{commit}}"):
                print(f"New on the real arms since {old}:\n" + "\n".join(release_notes(old, "HEAD")), flush=True)
        rc = legacy(st, "install", ["--overwrite"] if on_release else [], env)
        if rc != 0:
            print("Not started: the install did not finish (above).")
            return rc
    if exercise:
        env["TELEOP_PRACTICE"] = exercise
        print(f"\nPractice: {exercise}, in the simulation (no arm moves). The goal and your score show in the 3D view's session.", flush=True)
    print(f"\nStarting: {LEGACY[st.robot][mode]} on {st.name}\n", flush=True)
    return legacy(st, mode, rest, env)


if __name__ == "__main__":
    sys.exit(main())
