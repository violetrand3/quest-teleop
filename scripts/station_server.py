#!/usr/bin/env python3
"""The station server: a small web server on a station's PC (one per station; config/stations/<name>.conf).

READ-ONLY. It shows the station's state and its recorded sessions, so operators watch and download their demos
in a browser instead of copying them with the launcher:

    /                      the station and its sessions, newest first, with who recorded each
    /o/<name>/             only the sessions <name> recorded (by_operator/<name>/: scripts/teleop asks the name)
    /s/<session>/          a session's demos: watch each camera's video, download it
    /v/<session>/<episode>/<view_camera.mp4>   one video (seeking works); preview_<camera>.mp4: its small copy
    /zip/<session>.zip     every video and the demos' notes (meta.json) of a session, in one download
    /zip/small/<session>.zip   the same with the small copies (scripts/episodes_previews.py) instead of the videos
    POST /review/<session>/<episode>   a reviewer accepts or rejects a demo, with a note (reviews/<session>.json; the
                           only thing this server writes, never the recordings); /api/reviews/<session> reads them
    /reviewer              a reviewer signs in with their key (once a browser): only they see Accept and Reject

Reviewers are kept on the station PC only, in reviewers.json of --dir (never in the repository): a name and the
SHA-256 of a random key, which only that person has. Everyone else watches and downloads, and sees the verdicts.

    python3 scripts/station_server.py --dir ~/nero-teleop --add-reviewer NAME      prints NAME's new key, once
    python3 scripts/station_server.py --dir ~/nero-teleop --remove-reviewer NAME
    python3 scripts/station_server.py --dir ~/nero-teleop --list-reviewers
    (from an operator's PC: scripts/teleop reviewers <station> [add|remove NAME])

Who recorded a session is the link by_operator/<name>/<session> (scripts/teleop asks the name). One filed under the
wrong person is moved with:

    python3 scripts/station_server.py --dir ~/nero-teleop --recorded-by SESSION NAME
    (from an operator's PC: scripts/teleop recorded-by <station> <session> <name>)
    /api/status            the station's state as JSON (scripts/teleop stations reads it)

    python3 scripts/station_server.py --station nero-lab --dir ~/nero-teleop [--bind ADDRESS ...] [--port 8800]

Without --bind it listens on 127.0.0.1 and on this PC's Tailscale address (tailscale ip -4): only devices in that
Tailscale network reach it. It needs only Python's standard library (the station PC's own python3).
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import hmac
import html
import ipaddress
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from email.utils import formatdate
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote

sys.path.insert(0, str(Path(__file__).resolve().parent))
import stations  # noqa: E402
from bookings import Bookings, covering  # noqa: E402

PORT = 8800
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,120}$")  # a session or episode folder: no / and no leading dot
VIDEO = re.compile(r"^(view|preview)_[A-Za-z0-9_]{1,60}\.mp4$")  # preview_: the small copy (episodes_previews.py)
CHUNK = 1 << 20


REVIEW_LOCK = threading.Lock()
VERDICTS = {"accepted": "Accepted", "rejected": "Rejected", "": "To review"}
REVIEWER = re.compile(r"^[A-Za-z][A-Za-z0-9._-]{0,39}$")  # a reviewer's name in reviewers.json
COOKIE = "teleop_reviewer"
OP_COOKIE = "teleop_operator"  # issue #82: an operator signed in to see the demos
LOCAL = {"127.0.0.1", "::1"}  # visitors at the station PC itself (or through an ssh tunnel): no sign-in needed
TUNNEL_PORTS = {28766, 28767, 28768}  # issue #85: the session's own ports on this PC (hands, cameras, simulated scene)
RELAY_PORT = 28090  # the camera relay (config/teleop_session.conf RELAY_PORT): the headset's camera pictures, real-arm sessions only (#117)
TUNNEL_UPGRADE = "teleop-tunnel"
SESSION_LOCK = threading.Lock()


def practice_exercises() -> tuple[str, ...]:
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import practice

        return tuple(practice.EXERCISES)
    except Exception:  # noqa: BLE001 (an older copy without practice.py: no exercises)
        return ()
OPERATORS_SEE_ALL = True  # for now operators see everyone's demos; False: only their own (issue #83)
KEY = re.compile(r"^[A-Za-z0-9_-]{20,100}$")


def _key_hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def where_from() -> str:
    """where a command on the station came from: the operator's PC over ssh, or the station itself"""
    c = os.environ.get("SSH_CLIENT", "").split()
    return f"over ssh from {c[0]}" if c else "on the station PC"


class Reviewers:
    """reviewers.json in the installed copy: {name: {"key_sha256", "added"}}. Only on the station PC: the install
    (scripts/teleop sync) never copies, moves or removes it.

    reviewers_log.jsonl beside it (issue #73): one line per change to the list and per verdict, with who, when and
    from where, and the list's fingerprint after it. A list that no longer matches the last fingerprint was changed
    some other way (edited by hand): check() records that, and the demos page shows the log (/log). With one shared
    account on the station PC this makes a wrong change visible; it cannot make it impossible."""

    KIND = "reviewers"

    def __init__(self, d: Path):
        self.file = d / f"{self.KIND}.json"
        self.logfile = d / "reviewers_log.jsonl"  # one log for both lists (issue #80): entries say which ("kind")

    def _fingerprint(self) -> str:
        try:
            return hashlib.sha256(self.file.read_bytes()).hexdigest()
        except OSError:
            return ""

    def log(self, what: str, name: str = "", by: str = "", where: str = "") -> None:
        line = {"at": time.strftime("%Y-%m-%d %H:%M:%S %z"), "what": what, "name": name, "by": by, "from": where,
                "kind": self.KIND, "list": self._fingerprint()}
        with REVIEW_LOCK, self.logfile.open("a") as f:
            f.write(json.dumps(line) + "\n")

    def entries(self) -> list[dict]:
        try:
            lines = self.logfile.read_text().splitlines()
        except OSError:
            return []
        out = []
        for ln in lines:
            try:
                e = json.loads(ln)
            except ValueError:
                continue
            if isinstance(e, dict):
                out.append(e)
        return out

    def check(self) -> None:
        """records a list changed outside the command (or found already there when the log starts)"""
        now = self._fingerprint()
        es = [e for e in self.entries() if e.get("kind", "reviewers") == self.KIND]
        pre = "" if self.KIND == "reviewers" else f"{self.KIND}: "
        if not es:
            if now:
                self.log(pre + "list found when the log started: " + (", ".join(sorted(self.all())) or "none"))
        elif es[-1].get("list", "") != now:
            self.log(pre + "LIST CHANGED OUTSIDE THE COMMAND (edited by hand?): now " + (", ".join(sorted(self.all())) or "none"))

    def all(self) -> dict:
        return _read_json(self.file)

    def who(self, key: str) -> str | None:
        """the reviewer whose key this is, or None"""
        if not key or not KEY.match(key):
            return None
        h = _key_hash(key)
        found = None
        for name, r in self.all().items():
            if isinstance(r, dict) and hmac.compare_digest(str(r.get("key_sha256", "")), h):
                found = name
        return found

    def _save(self, all_: dict) -> None:
        tmp = self.file.with_name(f".{self.KIND}.json.part")
        tmp.write_text(json.dumps(all_, indent=1))
        tmp.chmod(0o600)
        tmp.replace(self.file)

    def add(self, name: str) -> str:
        """a new key for name (replacing an earlier one): returned once, only its hash is kept"""
        key = secrets.token_urlsafe(24)
        all_ = self.all()
        all_[name] = {"key_sha256": _key_hash(key), "added": time.strftime("%Y-%m-%d %H:%M:%S %z")}
        self._save(all_)
        return key

    def remove(self, name: str) -> bool:
        all_ = self.all()
        if name not in all_:
            return False
        del all_[name]
        self._save(all_)
        return True


class Operators(Reviewers):
    """operators.json beside reviewers.json (issue #80): who may run sessions through the station server, each with a
    personal key (only its hash is kept). Only a reviewer adds or removes an operator; every change is in the same log.
    Names are as scripts/teleop files them (lower case), so their sessions and practice results are filed under them."""

    KIND = "operators"


class Station:
    """What the server reads: the installed copy `dir` and the station file of `name` in it"""

    def __init__(self, name: str, d: Path):
        self.name, self.dir = name, d.expanduser().resolve()
        self.episodes = self.dir / "episodes"
        self.reviews_dir = self.dir / "reviews"  # reviews/<session>.json: kept apart from the recordings, never changed by them
        self.reviewers = Reviewers(self.dir)
        self.operator_keys = Operators(self.dir)
        self.bookings = Bookings(self.dir)  # time slots on this station (issue #22)
        self.remote_file = self.dir / "logs" / "remote_session.json"  # the session run through this server (#85, #86)
        self.title, self.robot, self.lab_checkout = name, "", "quest-xarm-teleop"
        self.real_arms = "yes"  # REAL_ARMS=no in the station file: a simulation-only station (issue #179)
        f = self.dir / "config" / "stations" / f"{name}.conf"
        if not f.exists():  # a copy installed before stations existed: this program's own checkout
            f = Path(__file__).resolve().parents[1] / "config" / "stations" / f"{name}.conf"
        if f.exists():
            for line in f.read_text().splitlines():
                m = re.match(r'^(TITLE|ROBOT|LAB_CHECKOUT|REAL_ARMS)=("?)(.*?)\2\s*(#.*)?$', line.strip())
                if m:
                    setattr(self, m.group(1).lower(), m.group(3))

    # -- reading the folders ------------------------------------------------------------------------------------------
    def session_dir(self, s: str) -> Path | None:
        if not NAME.match(s):
            return None
        p = (self.episodes / s).resolve()
        return p if p.parent == self.episodes.resolve() and p.is_dir() else None

    def operators(self) -> dict[str, str]:
        """session -> who recorded it: the links in by_operator/<name>/<session> (scripts/teleop asks the name)"""
        out, root = {}, self.dir / "by_operator"
        if root.is_dir():
            for who in sorted(root.iterdir()):
                if who.is_dir() and NAME.match(who.name):
                    for link in who.iterdir():
                        if NAME.match(link.name):
                            out[link.name] = who.name
        return out

    def sessions(self, who: str | None = None) -> list[dict]:
        if not self.episodes.is_dir():
            return []
        out, ops = [], self.operators()
        for p in self.episodes.iterdir():
            if not p.is_dir() or not NAME.match(p.name) or (who is not None and ops.get(p.name) != who):
                continue
            eps = self.episodes_of(p)
            rv = self.reviews(p.name)
            verdicts = [(rv.get(e["name"]) or {}).get("verdict", "") for e in eps]
            out.append({"name": p.name, "operator": ops.get(p.name, ""), "mtime": p.stat().st_mtime, "demos": len(eps),
                        "accepted": verdicts.count("accepted"), "rejected": verdicts.count("rejected"),
                        "videos": sum(len(e["videos"]) for e in eps), "seconds": sum(e["seconds"] or 0 for e in eps),
                        "bytes": sum(v["bytes"] for e in eps for v in e["videos"]),
                        "saved_at_end": int(_read_json(p / "session_end.json").get("saved") or 0),  # demos it saved (issue #156)
                        "started": _read_json(p / "session.json").get("created_wall")
                        or time.strftime("%Y-%m-%dT%H:%M", time.localtime(p.stat().st_mtime))})
        return sorted(out, key=lambda s: s["mtime"], reverse=True)

    def episodes_of(self, sdir: Path) -> list[dict]:
        out = []
        for e in sorted(sdir.glob("episode_*")):
            if not e.is_dir() or not NAME.match(e.name):
                continue
            meta = _read_json(e / "meta.json")
            vids = []
            for v in sorted(e.glob("view_*.mp4")):
                if VIDEO.match(v.name):
                    p = v.with_name("preview_" + v.name[5:])
                    vids.append({"file": v.name, "camera": v.stem[5:], "bytes": v.stat().st_size,
                                 "preview": p.name if p.is_file() else "", "preview_bytes": p.stat().st_size if p.is_file() else 0})
            out.append({"name": e.name, "videos": vids, "seconds": meta.get("duration_s"), "outcome": meta.get("outcome", ""),
                        "closed_by": meta.get("closed_by", ""), "problems": meta.get("problems") or [],
                        "arms": list(meta.get("active_arms") or ["left", "right"]),
                        "raw": any(e.glob("cam_*.mjpeg"))})
        return out

    def reviews(self, s: str) -> dict:
        """{episode: {"verdict": accepted|rejected, "note", "by", "at", "history": [earlier ones]}} of a session"""
        return _read_json(self.reviews_dir / f"{s}.json")

    def review(self, s: str, e: str, verdict: str, note: str, by: str, where: str = "") -> dict:
        """records a reviewer's verdict on one demo (the one before it is kept in its history), and in the log"""
        self.reviewers.check()
        self.reviewers.log(verdict, f"{s}/{e}", by, where)
        with REVIEW_LOCK:
            all_ = self.reviews(s)
            old = all_.get(e) or {}
            hist = old.pop("history", []) + ([old] if old else [])
            all_[e] = {"verdict": verdict, "note": note, "by": by, "at": time.strftime("%Y-%m-%d %H:%M:%S %z"), "history": hist[-20:]}
            self.reviews_dir.mkdir(exist_ok=True)
            tmp = self.reviews_dir / f".{s}.json.part"
            tmp.write_text(json.dumps(all_, indent=1))
            tmp.replace(self.reviews_dir / f"{s}.json")
            return all_[e]

    def remote_session(self) -> dict:
        """the session started through this server (issue #87) while its program runs, else {} (a finished one's note
        is removed): {"operator", "session", "exercise", "started"}"""
        d = _read_json(self.remote_file)
        if not isinstance(d, dict) or not d:
            return {}
        if not self.program_running(str(d.get("session", ""))):
            try:  # ended: its note goes, and the end is logged once (whoever removes the note; issue #103)
                self.remote_file.unlink()
            except FileNotFoundError:
                return {}
            self.operator_keys.log(f"remote session ended: {d.get('exercise', '')}".rstrip(": "), str(d.get("session", "")),
                                   str(d.get("operator", "")), "the station server")
            if d.get("kind") == "real":
                self.make_videos(str(d.get("session", "")))
            return {}
        return d

    def remote_owner(self) -> str:
        """the operator whose session runs through this server now, or "" """
        return str(self.remote_session().get("operator", ""))

    def program_pid(self, n: str) -> int:
        try:
            return int((self.dir / "logs" / f"yam_pid_{n}").read_text().strip())
        except (OSError, ValueError):
            return 0

    def program_running(self, n: str) -> bool:
        """the lab program of session n still runs (its process id, and it is yam_live.py)"""
        pid = self.program_pid(n) if NAME.match(n or "-") else 0
        if pid <= 0:
            return False
        try:
            return b"yam_live.py" in Path(f"/proc/{pid}/cmdline").read_bytes()
        except OSError:
            return False

    def start_practice(self, operator: str, exercise: str, where: str, session: str = "") -> tuple[int, dict]:
        """starts a practice exercise in the simulation for an operator (issue #87): (HTTP status, answer). session: the
        name the operator's PC chose (nerosim_<date>-<time>, as its own files are named; issue #89), else one is made"""
        if self.robot != "nero":
            return 400, {"error": "sessions through the station's server are for NERO stations for now"}
        if not re.fullmatch(r"[a-z_]+", exercise or "") or exercise not in practice_exercises():
            return 400, {"error": f"no such exercise: {exercise!r} (one of {', '.join(practice_exercises())})"}
        if (other := self.booked_by_other(operator)):
            return 409, other
        with SESSION_LOCK:
            if self.remote_owner() or self.status().get("sessions"):
                return 409, {"error": "a session is running on this station: try again when it has ended"}
            n = session or f"nerosim_{time.strftime('%Y%m%d-%H%M%S')}"
            if not re.fullmatch(r"nerosim_\d{8}-\d{6}", n) or (self.dir / "logs" / f"yam_{n}.console.txt").exists():
                return 400, {"error": f"not a new simulation session's name: {n!r}"}
            env = dict(os.environ, TELEOP_STATION=self.name)
            try:
                r = subprocess.run(["bash", str(self.dir / "scripts" / "ops" / "remote_start.sh"), n, exercise, operator],
                                   cwd=self.dir, env=env, capture_output=True, text=True, timeout=60)
            except (OSError, subprocess.TimeoutExpired) as e:
                return 500, {"error": f"could not start: {e}"}
            if r.returncode != 0:
                return 409 if r.returncode == 3 else 500, {"error": (r.stdout + r.stderr).strip()[-500:] or "could not start"}
            (self.dir / "logs").mkdir(exist_ok=True)
            tmp = self.remote_file.with_name(".remote_session.json.part")
            tmp.write_text(json.dumps({"operator": operator, "session": n, "exercise": exercise,
                                       "started": time.strftime("%Y-%m-%d %H:%M:%S %z")}))
            tmp.replace(self.remote_file)
        self.operator_keys.log("remote session started: " + exercise, n, operator, where)
        return 200, {"session": n}

    # ---- the real arms for an operator outside the lab (issue #110): asked through the server, confirmed at the rig ----
    REAL_WAIT_S = 600  # a request waits this long for someone at the rig

    @property
    def real_file(self) -> Path:
        return self.dir / "logs" / "real_request.json"

    def real_request(self) -> dict:
        """the request for the real arms that stands now ({} if none): one at a time; an unanswered one expires"""
        d = _read_json(self.real_file)
        if not isinstance(d, dict) or not d.get("id"):
            return {}
        if d.get("state") == "waiting" and time.time() > float(d.get("expires", 0)):
            d["state"] = "expired"
            self._write_real(d)
            self.operator_keys.log("real arms: the request expired, nobody confirmed it at the rig", d.get("kind", ""),
                                   d.get("operator", ""), "the station server")
        return d

    def _write_real(self, d: dict) -> None:
        (self.dir / "logs").mkdir(exist_ok=True)
        tmp = self.real_file.with_name(".real_request.json.part")
        tmp.write_text(json.dumps(d))
        tmp.replace(self.real_file)

    def ask_real(self, operator: str, kind: str, where: str) -> tuple[int, dict]:
        """an operator asks for a session on the real arms (kind: try | record): only with Level 2 signed off by a
        trainer; it waits for someone at the station PC to confirm (scripts/teleop rig). (HTTP status, answer)"""
        if self.robot != "nero":
            return 400, {"error": "the real arms through the station's server are for NERO stations for now"}
        if self.real_arms == "no":
            return 400, {"error": f"{self.name} is a simulation-only station: it has no real arms (scripts/teleop practice)"}
        if kind not in ("try", "record"):
            return 400, {"error": "kind is try or record"}
        if (other := self.booked_by_other(operator)):
            return 409, other
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import training

        if not training.level2(SignOffs(self.dir).of(operator)):
            self.operator_keys.log(f"real arms refused ({kind}): Level 2 is not signed off", operator, operator, where)
            return 403, {"error": "the real arms need Level 2 signed off by a trainer (scripts/teleop results shows it); "
                                  "until then: scripts/teleop practice"}
        with SESSION_LOCK:
            r = self.real_request()
            if r.get("state") in ("waiting", "confirmed") or self.remote_owner() or self.status().get("sessions"):
                return 409, {"error": "the station is busy (a session, or a request for the real arms): try again later"}
            d = {"id": secrets.token_urlsafe(12), "operator": operator, "kind": kind, "state": "waiting",
                 "asked": time.strftime("%Y-%m-%d %H:%M:%S %z"), "expires": time.time() + self.REAL_WAIT_S, "from": where}
            self._write_real(d)
        self.operator_keys.log(f"real arms asked for ({kind}): waiting for someone at the rig", d["id"], operator, where)
        return 202, {"request": d["id"], "state": "waiting", "wait_s": self.REAL_WAIT_S}

    def answer_real(self, yes: bool, by: str, where: str) -> dict:
        """someone at the station PC answers the waiting request (scripts/teleop rig): the request, as it now stands"""
        with SESSION_LOCK:
            d = self.real_request()
            if d.get("state") != "waiting":
                return d
            d.update(state="confirmed" if yes else "refused", by=by, answered=time.strftime("%Y-%m-%d %H:%M:%S %z"),
                     confirmed_at=time.time())
            self._write_real(d)
        self.operator_keys.log(f"real arms {'CONFIRMED' if yes else 'refused'} at the rig by {by} for {d['operator']} "
                               f"({d['kind']})", d["id"], by, where)
        return d

    REAL_START_S = 300  # a confirmed request is started within this long, or it lapses

    def start_real(self, operator: str, rid: str, session: str, where: str) -> tuple[int, dict]:
        """the confirmed request is started (issue #117): at this PC, its checkout's scripts/teleop nero-record (or nero-try)
        in its server mode (TELEOP_SERVER_START), with the station's own settings, runs the same checks, cameras and
        bring-up as a session started from a lab PC, then leaves the lab program running. THE ARMS MOVE."""
        kind_cmd = {"record": ("nerorec", "nero-record"), "try": ("nero", "nero-try")}
        with SESSION_LOCK:
            d = self.real_request()
            if d.get("id") != rid or d.get("operator") != operator:
                return 404, {"error": "no such request of yours"}
            if d.get("state") != "confirmed":
                return 409, {"error": f"the request is {d.get('state', 'gone')}, not confirmed at the rig"}
            if time.time() > float(d.get("confirmed_at", 0)) + self.REAL_START_S:
                d["state"] = "expired"
                self._write_real(d)
                return 409, {"error": "confirmed too long ago: ask again"}
            prefix, cmd = kind_cmd[d["kind"]]
            if not re.fullmatch(prefix + r"_\d{8}-\d{6}", session or ""):
                return 400, {"error": f"not a session name for {d['kind']}: {session!r}"}
            if self.remote_owner() or self.status().get("sessions"):
                return 409, {"error": "a session is running on this station"}
            co = Path.home() / self.lab_checkout
            if not (co / "scripts" / "teleop").is_file():
                return 500, {"error": f"the station PC's checkout is not at ~/{self.lab_checkout} (LAB_CHECKOUT)"}
            logs = self.dir / "logs"
            logs.mkdir(exist_ok=True)
            conf = logs / f"real_confirm_{session}.txt"
            conf.write_text(f"Remote operator {operator} (personal operator key) through the station's server from "
                            f"{d.get('from', '?')}, asked {d.get('asked', '?')} for {d['kind']}; confirmed at the station "
                            f"PC's own keyboard by {d.get('by', '?')} at {d.get('answered', '?')}, who confirmed: "
                            + "; ".join(RIG_CHECKLIST) + ".\n")
            env = dict(os.environ, TELEOP_SERVER_START="1", TELEOP_SESSION=session, OPERATOR_NAME=operator,
                       TELEOP_CONFIRM_FILE=str(conf), TELEOP_STATION=self.name, TELEOP_STATION_HOST="localhost",
                       TELEOP_STATION_ROBOT=self.robot, TELEOP_STATION_DIR=self.dir.name, TELEOP_NO_MY_SETTINGS="1")
            out_f = logs / f"real_start_{session}.txt"
            self.operator_keys.log(f"real arms: starting ({d['kind']}): THE ARMS ARE BROUGHT TO READY", session, operator, where)
            try:
                with out_f.open("w") as out:
                    r = subprocess.run(["bash", str(co / "scripts" / "teleop"), cmd], cwd=co, env=env, stdout=out,
                                       stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=420)
                rc = r.returncode
            except (OSError, subprocess.TimeoutExpired) as e:
                rc = -1
                with out_f.open("a") as out:
                    out.write(f"\n{e}\n")
            text = out_f.read_text(errors="replace")
            running = False
            for _ in range(25):  # (the program's own process, a moment after its start script: up to 5 s)
                running = self.program_running(session)
                if running or rc != 0:
                    break
                time.sleep(0.2)
            if rc != 0 or f"STARTED {session}" not in text or not running:
                d["state"] = "failed"
                self._write_real(d)
                self.operator_keys.log("real arms: NOT started (see logs/" + out_f.name + ")", session, operator, where)
                if self.stop_unclaimed(session):  # never left running without its operator: it parks the arms
                    self.operator_keys.log("real arms: the lab program that did start was stopped (it parks the arms)",
                                           session, operator, where)
                return 500, {"error": "not started", "output": text[-3000:]}
            tmp = self.remote_file.with_name(".remote_session.json.part")
            tmp.write_text(json.dumps({"operator": operator, "session": session, "exercise": d["kind"], "kind": "real",
                                       "started": time.strftime("%Y-%m-%d %H:%M:%S %z")}))
            tmp.replace(self.remote_file)
            d["state"] = "started"
            d["session"] = session
            self._write_real(d)
        self.operator_keys.log(f"remote session started: real arms ({d['kind']})", session, operator, where)
        return 200, {"session": session, "output": text[-3000:]}

    def stop_unclaimed(self, session: str, wait_s: float = 5.0) -> bool:
        """a start the server calls failed: a lab program of that session that runs anyway (or starts a moment later)
        is stopped, as Ctrl-C (it brings the arms back to ready and parks them). True if one was stopped."""
        import signal

        t_end = time.monotonic() + wait_s
        while True:
            pid = self.program_pid(session)
            if pid > 0:
                try:
                    if b"yam_live.py" in Path(f"/proc/{pid}/cmdline").read_bytes():
                        os.kill(pid, signal.SIGINT)
                        return True
                except OSError:
                    pass
            if time.monotonic() > t_end:
                return False
            time.sleep(0.2)

    def make_videos(self, session: str) -> None:
        """after a remote recording ends: its videos, as yam_session.sh makes them after a session from a lab PC"""
        co = Path.home() / self.lab_checkout
        if not re.fullmatch(r"nerorec_\d{8}-\d{6}", session) or not (co / "scripts" / "ops" / "episodes_videos.sh").is_file():
            return
        env = dict(os.environ, TELEOP_STATION=self.name, TELEOP_STATION_HOST="localhost", TELEOP_STATION_ROBOT=self.robot,
                   TELEOP_STATION_DIR=self.dir.name, TELEOP_NO_MY_SETTINGS="1")
        with (self.dir / "logs" / f"yam_videos_{session}.txt").open("a") as out:
            subprocess.Popen(["nice", "-n", "19", "bash", str(co / "scripts" / "ops" / "episodes_videos.sh"), session], cwd=co,
                             env=env, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)

    def cancel_real(self, rid: str, operator: str, where: str) -> bool:
        with SESSION_LOCK:
            d = self.real_request()
            if d.get("id") != rid or d.get("operator") != operator or d.get("state") not in ("waiting", "confirmed"):
                return False
            d["state"] = "cancelled"
            self._write_real(d)
        self.operator_keys.log("real arms: the request was cancelled by its operator", rid, operator, where)
        return True

    def video(self, s: str, e: str, f: str) -> Path | None:
        sdir = self.session_dir(s)
        if sdir is None or not NAME.match(e) or not VIDEO.match(f):
            return None
        p = (sdir / e / f).resolve()
        return p if p.parent.parent == sdir and p.is_file() else None

    def status(self) -> dict:
        try:
            ps = subprocess.run(["ps", "-eo", "etimes=,args="], capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.TimeoutExpired):
            ps = ""
        ver = (self.dir / "SYNCED_FROM.txt")
        du = shutil.disk_usage(self.dir)
        return {"station": self.name, "title": self.title, "robot": self.robot,
                "installed": ver.read_text().splitlines()[0] if ver.exists() and ver.read_text().strip() else "",
                "sessions": [{"robot": r, "minutes": m} for r, m in stations.sessions_in(ps.splitlines())],
                "free_gb": round(du.free / 1e9, 1), "time": time.strftime("%Y-%m-%d %H:%M:%S %z"),
                "bookings": [{k: b[k] for k in ("id", "operator", "start", "end", "note")} for b in self.bookings.upcoming()]}

    def booked_by_other(self, operator: str) -> dict | None:
        """a session through this server during someone else's booking is refused (issue #22): (HTTP status, answer)"""
        b = self.bookings.holder()
        if b and b["operator"] != operator:
            until = time.strftime("%H:%M %Z", time.localtime(b["end"]))
            return {"error": f"{self.name} is booked by {b['operator']} until {until} (station time): "
                             f"scripts/teleop bookings {self.name}"}
        return None


def _read_json(p: Path) -> dict:
    try:
        d = json.loads(p.read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1000 or unit == "GB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1000
    return ""


def _dur(s: float | None) -> str:
    if not s:
        return "?"
    s = int(round(s))
    return f"{s // 60} min {s % 60:02d} s" if s >= 60 else f"{s} s"


# -- the pages ---------------------------------------------------------------------------------------------------------
CSS = """body{font:15px/1.45 system-ui,sans-serif;margin:0;background:#f6f6f4;color:#1d1d1b}
main{max-width:1100px;margin:0 auto;padding:20px}h1{font-size:22px;margin:0 0 4px}h2{font-size:17px;margin:24px 0 8px}
.sub{color:#666;margin-bottom:16px}.state{padding:10px 14px;border-radius:8px;background:#fff;border:1px solid #ddd;margin-bottom:18px}
.busy{border-color:#d9822b;background:#fff6ec}table{border-collapse:collapse;width:100%;background:#fff;border:1px solid #ddd}
th,td{text-align:left;padding:8px 10px;border-bottom:1px solid #eee}th{font-weight:600;background:#fafaf8}
a{color:#1a5fb4}.demo{background:#fff;border:1px solid #ddd;border-radius:8px;padding:12px 14px;margin:12px 0}
.vids{display:flex;flex-wrap:wrap;gap:12px;margin-top:8px}.vid{width:480px;max-width:100%}
video{width:100%;background:#000;border-radius:4px}.muted{color:#777}.warn{color:#a4471b}.ok{color:#1f7a3a}
form.rv{margin:8px 0 2px;display:flex;flex-wrap:wrap;gap:6px;align-items:center}form.rv input{padding:4px 6px;border:1px solid #ccc;border-radius:4px}
form.rv input[name=note]{flex:1;min-width:200px}div.rv{margin:8px 0 2px}form.inline{display:inline}form.inline button{padding:1px 8px}form.rv button{padding:4px 10px;border:1px solid #bbb;border-radius:4px;background:#fafafa;cursor:pointer}
.verdict{font-weight:600;padding:2px 8px;border-radius:10px}.verdict.accepted{background:#e3f4e8;color:#1f7a3a}
.verdict.rejected{background:#fbe9e2;color:#a4471b}.verdict.none{background:#eee;color:#666}"""


def page(title: str, body: str) -> bytes:
    return (f"<!DOCTYPE html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width'>"
            f"<title>{html.escape(title)}</title><style>{CSS}</style></head><body><main>{body}</main></body></html>").encode()


def state_html(st: dict) -> str:
    busy = [s for s in st["sessions"] if not st["robot"] or s["robot"] == st["robot"]]
    if busy:
        line = f"<b>Busy:</b> a session has been running for {busy[0]['minutes']} min."
    else:
        line = "<b>Free:</b> no session running."
    ver = html.escape(st["installed"].split(",")[0]) if st["installed"] else "not recorded"
    now = time.time()
    held = covering(st.get("bookings", []), now)
    if held:
        line += f" <b>Booked</b> by {html.escape(held['operator'])} until {time.strftime('%H:%M', time.localtime(held['end']))}."
    soon = [b for b in st.get("bookings", []) if b is not held and b["start"] < now + 7 * 86400]
    booked = ("<div class='sub'>Bookings (station's clock; <code>scripts/teleop book</code>): " + " · ".join(
        f"{time.strftime('%a %d %b %H:%M', time.localtime(b['start']))}-{time.strftime('%H:%M', time.localtime(b['end']))} "
        f"{html.escape(b['operator'])}" + (f" ({html.escape(b['note'])})" if b.get("note") else "") for b in soon) + "</div>") if soon else ""
    return (f"<div class='state{' busy' if busy or held else ''}'>{line} Programs {ver}. Free disk {st['free_gb']} GB. "
            f"<span class='muted'>({html.escape(st['time'])})</span></div>{booked}")


def home(stn: Station, who: str | None = None, reviewer: str | None = None, line: str = "", show_empty: bool = False) -> bytes:
    st = stn.status()
    every = stn.sessions(who)
    # Sessions without a demo (issue #156) are hidden unless asked for: one that never saved any (a quick test), and one
    # whose demos were removed from this PC (its session_end.json says how many it saved).
    empty = [s for s in every if not s["demos"]]
    shown = every if show_empty else [s for s in every if s["demos"]]

    def videos(s: dict) -> str:
        if s["demos"]:
            return _size(s["bytes"]) if s["videos"] else "<span class=muted>no videos yet</span>"
        return f"<span class=muted>demos removed ({s['saved_at_end']})</span>" if s["saved_at_end"] else "<span class=muted>no demos</span>"

    rows = "".join(
        f"<tr><td><a href='/s/{quote(s['name'])}/'>{html.escape(s['name'])}</a></td>"
        f"<td>{_who_link(s['operator']) if s['operator'] else '<span class=muted>not recorded</span>'}</td>"
        f"<td>{html.escape(s['started'][:16].replace('T', ' '))}</td><td>{s['demos']}</td><td>{_reviewed(s)}</td><td>{_dur(s['seconds'])}</td>"
        f"<td>{videos(s)}</td></tr>"
        for s in shown)
    here = "/o/" + quote(who) + "/" if who else "/"
    removed = [s for s in empty if s["saved_at_end"]]
    hidden = ""
    if empty:
        what = " and ".join(x for x in (f"{len(empty) - len(removed)} never saved one" if len(empty) > len(removed) else "",
                                         f"{len(removed)} had demos that were removed from this PC ({sum(s['saved_at_end'] for s in removed)})"
                                         if removed else "") if x)  # fmt: skip
        hidden = (f"<p class='muted'>{len(empty)} session{'s' if len(empty) != 1 else ''} without demos "
                  + (f"shown ({what}). <a href='{here}'>Hide them</a></p>" if show_empty else f"hidden ({what}). <a href='{here}?empty=1'>Show them</a></p>"))
    table = (f"<table><tr><th>Session</th><th>Recorded by</th><th>Started (station's clock)</th><th>Demos</th><th>Reviewed</th><th>Length</th><th>Videos</th></tr>"
             f"{rows}</table>" if rows else "<p class='muted'>No recorded sessions" + (f" by {html.escape(who)}" if who else "") + " yet.</p>") + hidden
    people = sorted(set(stn.operators().values()))
    pick = ("<p>Show: " + " · ".join(["<a href='/'>everyone</a>" if who else "<b>everyone</b>"]
                                     + [f"<b>{html.escape(p)}</b>" if p == who else _who_link(p) for p in people]) + "</p>") if people else ""
    heading = f"Recorded sessions by {html.escape(who)}" if who else "Recorded sessions"
    return page(stn.title, f"<h1>{html.escape(stn.title)}</h1><div class='sub'>Station <b>{html.escape(stn.name)}</b>"
                f"{' · robot ' + html.escape(stations.ROBOTS.get(stn.robot, stn.robot)) if stn.robot else ''}"
                + (f" · {line}" if line else f" · {reviewer_line(reviewer, '/o/' + quote(who) + '/' if who else '/')} · <a href='/log'>reviewer log</a>")
                + "</div>"
                f"{state_html(st)}<h2>{heading}</h2>{pick}{table}")


def log_page(stn: Station) -> bytes:
    """the reviewer log, newest first: changes to the reviewer list and verdicts (issue #73)"""
    es = stn.reviewers.entries()[::-1][:300]
    rows = "".join(
        f"<tr{' class=warn' if 'OUTSIDE' in e.get('what', '') or e.get('what', '').startswith('refused') else ''}>"
        f"<td>{html.escape(str(e.get('at', ''))[:19])}</td><td>{html.escape(str(e.get('what', '')))}</td>"
        f"<td>{html.escape(str(e.get('name', '')))}</td><td>{html.escape(str(e.get('by', '')))}</td>"
        f"<td>{html.escape(str(e.get('from', '')))}</td></tr>" for e in es)
    table = (f"<table><tr><th>When (station's clock)</th><th>What</th><th>Who or which demo</th><th>By</th><th>From</th></tr>{rows}</table>"
             if rows else "<p class='muted'>Nothing yet.</p>")
    return page(f"{stn.title}: reviewer log", f"<h1>Reviewer and operator log</h1><div class='sub'><a href='/'>Back to the demos</a></div>"
                "<p>Every change to who is a reviewer or has an operator key, and every accept or reject. A line in red: "
                "a list was changed some other way than with <code>scripts/teleop reviewers</code> or "
                f"<code>operators</code>, or someone tried without a reviewer's key.</p>{table}")


def _reviewed(s: dict) -> str:
    if not s["demos"]:
        return ""
    left = s["demos"] - s["accepted"] - s["rejected"]
    parts = ([f"<span class='ok'>{s['accepted']} accepted</span>"] if s["accepted"] else []) + \
            ([f"<span class='warn'>{s['rejected']} rejected</span>"] if s["rejected"] else []) + \
            ([f"<span class='muted'>{left} to review</span>"] if left else [])
    return ", ".join(parts)


def _who_link(name: str) -> str:
    return f"<a href='/o/{quote(name)}/'>{html.escape(name)}</a>"


def session_page(stn: Station, s: str, sdir: Path, reviewer: str | None = None, line: str = "") -> bytes:
    eps = stn.episodes_of(sdir)
    reviews = stn.reviews(s)
    parts = []
    for e in eps:
        info = [_dur(e["seconds"])]
        if e["closed_by"]:
            info.append(f"ended by {html.escape(e['closed_by'])}")
        if len(e.get("arms") or []) == 1:  # a session that left an arm out (#185): the other arm's values are not valid
            info.append(f"<b>{html.escape(e['arms'][0].upper())} ARM ONLY</b>")
        if e["problems"]:
            info.append(f"<span class='warn'>problems: {html.escape('; '.join(map(str, e['problems']))[:300])}</span>")
        if e["videos"]:
            base = f"/v/{quote(s)}/{quote(e['name'])}/"
            vids = "".join(
                f"<div class='vid'><video controls preload='none' src='{base}{quote(v['preview'] or v['file'])}'></video>"
                f"<div>{html.escape(v['camera'])} · <a download href='{base}{quote(v['file'])}'>download full quality</a>"
                f" <span class='muted'>({_size(v['bytes'])})</span>"
                + (f" · <a download href='{base}{quote(v['preview'])}'>download small</a> <span class='muted'>({_size(v['preview_bytes'])})</span>"
                   if v["preview"] else " · <span class='muted'>playing full quality: no small copy yet</span>")
                + "</div></div>" for v in e["videos"])
        else:
            vids = ("<div class='muted'>No video made yet: the session's end makes them"
                    f"{' (the raw camera recording is here)' if e['raw'] else ''}.</div>")
        r = reviews.get(e["name"]) or {}
        verdict = f"<span class='vtext'>{verdict_html(r)}</span>"
        form = (f"<form class='rv' method='post' action='/review/{quote(s)}/{quote(e['name'])}'>{verdict} "
                f"<input name='note' placeholder='note (what was good or wrong)' maxlength='300' value='{html.escape(r.get('note', ''), quote=True)}'>"
                f"<button name='verdict' value='accepted'>Accept</button><button name='verdict' value='rejected'>Reject</button></form>"
                if reviewer else f"<div class='rv'>{verdict}</div>")
        parts.append(f"<div class='demo' id='{html.escape(e['name'])}'><b>{html.escape(e['name'].replace('_', ' '))}</b> · {' · '.join(info)}"
                     f"{form}<div class='vids'>{vids}</div></div>")
    n_vids = sum(len(e["videos"]) for e in eps)
    n_small = sum(1 for e in eps for v in e["videos"] if v["preview"])
    dl = (f"<p><a href='/zip/{quote(s)}.zip'>Download all {n_vids} videos of this session, full quality</a> "
          f"<span class='muted'>({_size(sum(v['bytes'] for e in eps for v in e['videos']))}, one .zip)</span>"
          + (f"<br><a href='/zip/small/{quote(s)}.zip'>Download all {n_small} small copies</a> "
             f"<span class='muted'>({_size(sum(v['preview_bytes'] for e in eps for v in e['videos']))}, one .zip, 480 high)</span>"
             if n_small else "") + "</p>") if n_vids else ""
    return page(f"{s} · {stn.title}", f"<p><a href='/'>← {html.escape(stn.title)}</a></p><h1>{html.escape(s)}</h1>"
                f"<div class='sub'>{len(eps)} demos · {line or reviewer_line(reviewer, f'/s/{quote(s)}/')}</div>"
                f"{dl}{''.join(parts) or '<p class=muted>No demos in this session.</p>'}<script>{SESSION_JS}</script>")


def verdict_html(r: dict) -> str:
    """a demo's verdict as the page shows it: who, when and the note"""
    v = r.get("verdict", "")
    said = (f" by {html.escape(r.get('by', '?'))}, {html.escape(r.get('at', '')[:16])}" if v else "") + \
           (f": “{html.escape(r.get('note', ''))}”" if r.get("note") else "")
    return f"<span class='verdict {v or 'none'}'>{VERDICTS.get(v, v)}</span>{said}"


# The session page on a slow, distant link (issue #142): a video loads nothing until its demo comes near, so a page
# of 40 demos doesn't start 120 downloads at once; the demo in view and the next one load in full ahead of time; and
# Accept/Reject save without reloading the page (which would start every video again). Without JavaScript the page
# still works: videos load when played, and the review form posts and reloads as before.
SESSION_JS = """(()=>{
const demos=[...document.querySelectorAll('.demo')];
const warm=d=>{if(!d)return;for(const v of d.querySelectorAll('video'))if(v.preload!=='auto'){v.preload='auto';if(v.readyState===0)v.load();}};
const near=new IntersectionObserver(es=>{for(const x of es)if(x.isIntersecting){const i=demos.indexOf(x.target);warm(demos[i]);warm(demos[i+1]);}},{rootMargin:'0px'});
demos.forEach(d=>near.observe(d));
document.addEventListener('play',e=>{const d=e.target.closest&&e.target.closest('.demo');if(d)warm(demos[demos.indexOf(d)+1]);},true);
for(const f of document.querySelectorAll('form.rv'))f.addEventListener('submit',async e=>{
 e.preventDefault();const b=e.submitter,t=f.querySelector('.vtext'),body=new URLSearchParams(new FormData(f));
 if(b&&b.name)body.set(b.name,b.value);t.textContent='saving…';
 try{const r=await fetch(f.action,{method:'POST',body,headers:{'Accept':'application/json'},credentials:'same-origin'});
  if(!r.ok)throw new Error(r.status);t.innerHTML=(await r.json()).html;}
 catch(x){t.innerHTML="<span class='warn'>Not saved ("+x.message+"): reload the page and try again</span>";}});
})();"""


def reviewer_line(reviewer: str | None, here: str) -> str:
    if reviewer:
        return (f"reviewing as <b>{html.escape(reviewer)}</b> "
                f"<form class='inline' method='post' action='/reviewer/out'><input type='hidden' name='next' value='{html.escape(here, quote=True)}'>"
                f"<button>sign out</button></form>")
    return f"<a href='/reviewer?next={quote(here)}'>reviewers: sign in to accept or reject</a>"


def signin_page(nxt: str, wrong: bool = False) -> bytes:
    return page("Sign in", "<h1>Sign in</h1>"
                + ("<p class='warn'>That key is not a reviewer's or an operator's key here.</p>" if wrong else "")
                + "<p>Paste the reviewer or operator key you were given (once a browser: this browser then remembers it)."
                " Reviewers can accept and reject demos; operators can watch and download them.</p>"
                f"<form method='post' action='/reviewer'><input type='hidden' name='next' value='{html.escape(nxt, quote=True)}'>"
                "<input name='key' type='password' autocomplete='current-password' size='40' required> <button>Sign in</button></form>"
                "<p class='muted'>No key? Ask a reviewer of this station for one "
                "(scripts/teleop operators &lt;station&gt; add &lt;name&gt;).</p>")


def _next(v: str) -> str:
    """where to go after signing in: a page of this server only"""
    return v if v.startswith("/") and not v.startswith("//") and "\\" not in v else "/"


# -- the server --------------------------------------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    station: Station
    server_version = "teleop-station/1"

    def log_message(self, fmt, *args):  # one line a request, on stderr (the service's journal)
        sys.stderr.write(f"{self.address_string()} {fmt % args}\n")

    def send(self, code: int, body: bytes, ctype: str = "text/html; charset=utf-8") -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def not_found(self) -> None:
        self.send(404, page("Not found", "<h1>Not found</h1><p><a href='/'>Back to the station</a></p>"))

    def host_ok(self) -> bool:
        """reached by an address, a name without dots (this PC's, Tailscale's short one) or a Tailscale name: not by
        some web site's name that leads here (DNS rebinding: that site's page could then read and post as a visitor)"""
        h = (self.headers.get("Host") or "").strip()
        h = h[1:h.index("]")] if h.startswith("[") and "]" in h else h.rsplit(":", 1)[0] if h.count(":") == 1 else h
        try:
            ipaddress.ip_address(h)
            return True
        except ValueError:
            return bool(h) and ("." not in h or h.lower().endswith(".ts.net"))

    def refuse_host(self) -> None:
        self.send(421, page("Refused", "<h1>Refused</h1><p>Open this page by the station PC's address or Tailscale name.</p>"))

    def do_HEAD(self):  # noqa: N802
        self.do_GET()

    def do_GET(self):  # noqa: N802
        if not self.host_ok():
            return self.refuse_host()
        path = unquote(self.path.split("?", 1)[0])
        stn = self.station
        m = re.fullmatch(r"/tunnel/(\d+)", path)
        if m:
            return self.tunnel(int(m.group(1)))
        if path.startswith(("/api/session/", "/api/real/")) or path == "/api/bookings":
            return self.session_api(path)
        try:
            if path not in ("/reviewer", "/api/status", "/api/operator"):  # everything else: signed in, or at the station PC
                kind, name = self.viewer()
                if kind is None:
                    if path.startswith(("/api/", "/v/", "/zip/")):
                        return self.send(401, json.dumps({"error": "sign in first"}).encode(), "application/json")
                    return self.see_other(f"/reviewer?next={quote(path)}")
                if path == "/log" and kind == "operator":
                    return self.send(403, page("Reviewers only", "<h1>Reviewers only</h1><p>The log is for reviewers.</p>"
                                               "<p><a href='/'>Back to the demos</a></p>"))
                if kind == "operator" and not OPERATORS_SEE_ALL:
                    m = re.fullmatch(r"/(?:s|v|api/reviews|zip(?:/small)?)/([^/.]+)(?:[/.].*)?", path)
                    if m and stn.operators().get(m.group(1)) != name:
                        return self.not_found()
                    if path == "/" or path.startswith("/o/"):
                        return self.send(200, home(stn, name, None, self.signed_line(), self.show_empty()))
            if path == "/":
                return self.send(200, home(stn, reviewer=self.reviewer(), line=self.signed_line(), show_empty=self.show_empty()))
            if path == "/reviewer":
                q = parse_qs(self.path.split("?", 1)[1]) if "?" in self.path else {}
                return self.send(200, signin_page(_next(q.get("next", ["/"])[0])))
            m = re.fullmatch(r"/o/([^/]+)/?", path)
            if m:
                return self.send(200, home(stn, m.group(1), self.reviewer(), self.signed_line(), self.show_empty())) if NAME.match(m.group(1)) else self.not_found()
            m = re.fullmatch(r"/api/reviews/([^/]+)", path)
            if m:
                return self.send(200, json.dumps(stn.reviews(m.group(1))).encode(), "application/json") \
                    if stn.session_dir(m.group(1)) else self.not_found()
            if path == "/api/operator":  # issue #80: whose operator key this is (Authorization: Bearer <key>)
                who = self.operator()
                return self.send(200 if who else 401, json.dumps({"operator": who} if who else {"error": "not an operator's key"}).encode(),
                                 "application/json")
            if path == "/log":
                stn.reviewers.check()
                stn.operator_keys.check()
                return self.send(200, log_page(stn))
            if path == "/api/status":
                return self.send(200, json.dumps(stn.status()).encode(), "application/json")
            m = re.fullmatch(r"/s/([^/]+)/?", path)
            if m:
                sdir = stn.session_dir(m.group(1))
                return self.send(200, session_page(stn, m.group(1), sdir, self.reviewer(), self.signed_line())) if sdir else self.not_found()
            m = re.fullmatch(r"/v/([^/]+)/([^/]+)/([^/]+)", path)
            if m:
                f = stn.video(*m.groups())
                return self.file(f) if f else self.not_found()
            m = re.fullmatch(r"/zip/(small/)?([^/]+)\.zip", path)
            if m:
                sdir = stn.session_dir(m.group(2))
                return self.zip(sdir, "preview" if m.group(1) else "view") if sdir else self.not_found()
            return self.not_found()
        except (BrokenPipeError, ConnectionResetError):
            return None  # the viewer closed the page or stopped a download

    def cookie(self, name: str) -> str:
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == name:
                return v
        return ""

    def viewer(self) -> tuple[str | None, str]:
        """who looks (issue #82): ("reviewer", name), ("operator", name), ("local", "") at the station PC itself, or
        (None, "") for someone who has to sign in first"""
        r = self.reviewer()
        if r:
            return "reviewer", r
        o = self.station.operator_keys.who(self.cookie(OP_COOKIE))
        if o:
            return "operator", o
        return ("local", "") if self.client_address[0] in LOCAL else (None, "")

    def show_empty(self) -> bool:
        """?empty=1: also the sessions without demos (issue #156)"""
        return parse_qs(self.path.split("?", 1)[1]).get("empty", [""])[0] == "1" if "?" in self.path else False

    def signed_line(self) -> str:
        kind, name = self.viewer()
        out = (f"<form class='inline' method='post' action='/reviewer/out'><input type='hidden' name='next' value='/'>"
               "<button>sign out</button></form>")
        if kind == "operator":
            return f"signed in as <b>{html.escape(name)}</b> (operator) {out}"
        return ""

    def json_answer(self, code: int, d: dict) -> None:
        self.send(code, json.dumps(d).encode(), "application/json")

    def session_api(self, path: str) -> None:
        """sessions through the station's server, for an operator's key (Authorization: Bearer; issue #87):
        POST /api/session {"exercise": "pick"}   starts a practice exercise in the simulation, answers {"session": n}
        GET  /api/session/<n>/console?from=<k>   its console from byte k: {"text", "next", "running"}
        POST /api/session/<n>/enter              the Enter key of a session (acknowledge, start-up reference)
        POST /api/session/<n>/stop               ends it (as Ctrl-C: the program ends the exercise and stops)
        Only the operator who started a session reaches it."""
        stn, who = self.station, self.operator()
        if not who:
            return self.json_answer(401, {"error": "not an operator's key"})
        m = re.fullmatch(r"/api/bookings(?:/([0-9a-f]{6})/cancel)?", path)
        if m:  # issue #22: GET the bookings; POST {"start": seconds since 1970, "minutes", "note"} books; .../<id>/cancel
            where = f"the station server from {self.client_address[0]}"
            if self.command == "GET" and m.group(1) is None:
                return self.json_answer(200, {"bookings": stn.bookings.upcoming(), "time": time.time()})
            if self.command != "POST":
                return self.json_answer(405, {"error": "POST"})
            if m.group(1):
                code, ans = stn.bookings.cancel(m.group(1), who)
                if code == 200:
                    b = ans["cancelled"]
                    stn.operator_keys.log(f"booking cancelled: {time.strftime('%Y-%m-%d %H:%M', time.localtime(b['start']))}, "
                                          f"{round((b['end'] - b['start']) / 60)} min", b["id"], who, where)
                return self.json_answer(code, ans)
            try:
                n = int(self.headers.get("Content-Length") or "0")
                body = json.loads(self.rfile.read(n) if 0 < n <= 4096 else b"{}")
            except ValueError:
                body = {}
            body = body if isinstance(body, dict) else {}
            code, ans = stn.bookings.add(who, body.get("start"), body.get("minutes"), str(body.get("note", "")))
            if code == 200:
                b = ans["booking"]
                stn.operator_keys.log(f"booked: {time.strftime('%Y-%m-%d %H:%M', time.localtime(b['start']))}, "
                                      f"{round((b['end'] - b['start']) / 60)} min", b["id"], who, where)
            return self.json_answer(code, ans)
        m = re.fullmatch(r"/api/real(?:/([A-Za-z0-9_-]{1,40})(/cancel|/start)?)?", path)
        if m:  # issue #110
            where = f"the station server from {self.client_address[0]}"
            rid, cancel = m.groups()
            if rid is None:
                if self.command != "POST":
                    return self.json_answer(405, {"error": "POST"})
                try:
                    n = int(self.headers.get("Content-Length") or "0")
                    body = json.loads(self.rfile.read(n) if 0 < n <= 4096 else b"{}")
                except ValueError:
                    body = {}
                body = body if isinstance(body, dict) else {}
                return self.json_answer(*stn.ask_real(who, str(body.get("kind", "")), where))
            d = stn.real_request()
            if d.get("id") != rid or d.get("operator") != who:
                return self.json_answer(404, {"error": "no such request of yours"})
            if cancel == "/start":
                if self.command != "POST":
                    return self.json_answer(405, {"error": "POST"})
                try:
                    n = int(self.headers.get("Content-Length") or "0")
                    body = json.loads(self.rfile.read(n) if 0 < n <= 4096 else b"{}")
                except ValueError:
                    body = {}
                return self.json_answer(*stn.start_real(who, rid, str((body if isinstance(body, dict) else {}).get("session", "")), where))
            if cancel:
                if self.command != "POST":
                    return self.json_answer(405, {"error": "POST"})
                return self.json_answer(200 if stn.cancel_real(rid, who, where) else 409, {"state": stn.real_request().get("state", "")})
            ans = {k: d.get(k) for k in ("state", "kind", "asked", "by", "answered")}
            ans["left_s"] = max(0, int(float(d.get("expires", 0)) - time.time())) if d.get("state") == "waiting" else 0
            if d.get("state") == "confirmed":
                ans["next"] = "start it: POST /api/real/<id>/start {\"session\": ...}"
            return self.json_answer(200, ans)
        if path == "/api/session":
            if self.command != "POST":
                return self.json_answer(405, {"error": "POST"})
            try:
                n = int(self.headers.get("Content-Length") or "0")
                body = json.loads(self.rfile.read(n) if 0 < n <= 4096 else b"{}")
            except ValueError:
                body = {}
            body = body if isinstance(body, dict) else {}
            code, ans = stn.start_practice(who, str(body.get("exercise", "")), f"the station server from {self.client_address[0]}",
                                           str(body.get("session", "")))
            return self.json_answer(code, ans)
        m = re.fullmatch(r"/api/session/([^/]+)/(console|enter|stop)", path)
        if not m:
            return self.json_answer(404, {"error": "no such thing"})
        n, what = m.groups()
        d = _read_json(stn.remote_file)
        if not isinstance(d, dict) or d.get("session") != n or d.get("operator") != who:
            if not (NAME.match(n) and (stn.dir / "logs" / f"yam_{n}.console.txt").exists() and _started_by(stn, n) == who):
                return self.json_answer(404, {"error": f"no session {n} of {who} here"})
        running = stn.program_running(n)
        if not running:
            stn.remote_session()  # ended: tidied and logged now, while its operator's PC still reads its console
        if what == "console":
            q = parse_qs(self.path.split("?", 1)[1]) if "?" in self.path else {}
            try:
                k = max(0, int(q.get("from", ["0"])[0]))
            except ValueError:
                k = 0
            f = stn.dir / "logs" / f"yam_{n}.console.txt"
            try:
                with f.open("rb") as fh:
                    fh.seek(k)
                    chunk = fh.read(65536)
            except OSError:
                chunk = b""
            return self.json_answer(200, {"text": chunk.decode(errors="replace"), "next": k + len(chunk), "running": running})
        if self.command != "POST":
            return self.json_answer(405, {"error": "POST"})
        if not running:
            return self.json_answer(409, {"error": f"session {n} has ended"})
        import signal

        sig = signal.SIGUSR1 if what == "enter" else signal.SIGINT
        try:
            os.kill(stn.program_pid(n), sig)
        except OSError as e:
            return self.json_answer(500, {"error": str(e)})
        if what == "stop":
            stn.operator_keys.log("remote session stopped", n, who, f"the station server from {self.client_address[0]}")
        return self.json_answer(200, {"ok": True})

    def tunnel(self, port: int) -> None:
        """GET /tunnel/<port> with Upgrade: teleop-tunnel and an operator's key (issue #85): after "101 Switching
        Protocols" the connection carries bytes both ways to that port on this PC, as an ssh -L tunnel did. Only to the
        session's own ports (TUNNEL_PORTS), and only for the operator whose session runs through this server."""
        who = self.operator()
        if (self.headers.get("Upgrade") or "").lower() != TUNNEL_UPGRADE:
            return self.send(400, b'{"error": "a tunnel needs Upgrade: teleop-tunnel"}', "application/json")
        if not who:
            return self.send(401, b'{"error": "not an operator\'s key"}', "application/json")
        if port not in TUNNEL_PORTS and not (port == RELAY_PORT and _read_json(self.station.remote_file).get("kind") == "real"):
            return self.send(403, b'{"error": "not one of the session\'s ports"}', "application/json")
        if self.station.remote_owner() != who:
            return self.send(403, json.dumps({"error": f"no session of {who} runs through this station's server"}).encode(),
                             "application/json")
        import socket
        try:
            inner = socket.create_connection(("127.0.0.1", port), timeout=5)
        except OSError:
            return self.send(502, b'{"error": "the session\'s program does not listen there (yet)"}', "application/json")
        self.send_response(101, "Switching Protocols")
        self.send_header("Upgrade", TUNNEL_UPGRADE)
        self.send_header("Connection", "Upgrade")
        self.end_headers()
        self.wfile.flush()
        self.close_connection = True
        outer = self.connection
        splice(outer, inner, self.rfile)

    def operator(self) -> str | None:
        """the operator whose key is in the Authorization header (Bearer), checked against operators.json"""
        h = self.headers.get("Authorization") or ""
        return self.station.operator_keys.who(h[7:].strip()) if h.startswith("Bearer ") else None

    def reviewer(self) -> str | None:
        """the signed-in reviewer: the key in this browser's cookie, checked against reviewers.json"""
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == COOKIE:
                return self.station.reviewers.who(v)
        return None

    def see_other(self, where: str, *cookies: str | None) -> None:
        self.send_response(303)
        self.send_header("Location", where)
        for cookie in cookies:
            if cookie is not None:
                self.send_header("Set-Cookie", cookie)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def read_form(self) -> dict[str, str] | None:
        """the posted form, or None after refusing it (another site's page, a bad or too long body)"""
        # from this server's own page only (a page elsewhere cannot make a browser post here)
        origin = self.headers.get("Origin")
        if origin and origin.split("://", 1)[-1] != (self.headers.get("Host") or ""):
            self.send(403, page("Refused", "<h1>Refused</h1><p>Reviews are made from this station's own page.</p>"))
            return None
        n = self.headers.get("Content-Length") or "0"
        n = int(n) if n.isdigit() else -1  # not a plain number (or below 0): refused, not read
        if n < 0:
            self.send(400, page("Not saved", "<h1>Not saved</h1>"))
            return None
        if n > 4096:
            self.send(413, page("Too long", "<h1>Too long</h1>"))
            return None
        return {k: v[0] for k, v in parse_qs(self.rfile.read(n).decode("utf-8", "replace")).items()}

    def do_POST(self):  # noqa: N802
        """POST /review/<session>/<episode>: verdict (accepted | rejected) and note, from a signed-in reviewer. The only
        thing this server writes: reviews/<session>.json, never the recordings. POST /reviewer: sign in with a key
        (a cookie for a year, sent only by this server's own pages); /reviewer/out: sign out."""
        if not self.host_ok():
            return self.refuse_host()
        path = unquote(self.path.split("?", 1)[0])
        stn = self.station
        if path in ("/api/session", "/api/real", "/api/bookings") or path.startswith(("/api/session/", "/api/real/", "/api/bookings/")):
            return self.session_api(path)
        if path == "/reviewer":
            form = self.read_form()
            if form is None:
                return None
            key, nxt = form.get("key", "").strip(), _next(form.get("next", "/"))
            if stn.reviewers.who(key) is not None:
                return self.see_other(nxt, f"{COOKIE}={key}; Path=/; Max-Age=31536000; HttpOnly; SameSite=Strict")
            if stn.operator_keys.who(key) is not None:  # issue #82: an operator signs in to see the demos
                return self.see_other(nxt, f"{OP_COOKIE}={key}; Path=/; Max-Age=31536000; HttpOnly; SameSite=Strict")
            return self.send(403, signin_page(nxt, wrong=True))
        if path == "/reviewer/out":
            form = self.read_form()
            if form is None:
                return None
            return self.see_other(_next(form.get("next", "/")), f"{COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict",
                                  f"{OP_COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict")
        m = re.fullmatch(r"/review/([^/]+)/([^/]+)", path)
        if not m or stn.session_dir(m.group(1)) is None or not NAME.match(m.group(2)) \
                or not (stn.session_dir(m.group(1)) / m.group(2)).is_dir():
            return self.not_found()
        form = self.read_form()
        if form is None:
            return None
        by = self.reviewer()
        if by is None:
            return self.send(403, page("Not saved", "<h1>Not saved: reviewers only</h1><p>Only a reviewer accepts or rejects demos. "
                                       f"<a href='/reviewer?next={quote('/s/' + m.group(1) + '/')}'>Sign in</a> with your reviewer key.</p>"))
        verdict = form.get("verdict", "")
        note = " ".join(form.get("note", "").split())[:300]
        if verdict not in ("accepted", "rejected"):
            return self.send(400, page("Not saved", "<h1>Not saved</h1><p>Press Accept or Reject.</p>"
                                       f"<p><a href='/s/{quote(m.group(1))}/'>Back</a></p>"))
        saved = stn.review(m.group(1), m.group(2), verdict, note, by, f"the demos page from {self.client_address[0]}")
        if "application/json" in (self.headers.get("Accept") or ""):  # saved from the page without reloading it
            return self.json_answer(200, {"html": verdict_html(saved)})
        self.see_other(f"/s/{quote(m.group(1))}/#{quote(m.group(2))}")

    def file(self, f: Path) -> None:
        """the file, or the part asked for (Range: bytes=a-b), so a video can be watched from any point"""
        size = f.stat().st_size
        start, end, code = 0, size - 1, 200
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                start, end = int(m.group(1)), min(int(m.group(2)) if m.group(2) else size - 1, size - 1)
            else:  # the last N bytes
                start = max(0, size - int(m.group(2)))
            if start > end or start >= size:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
            code = 206
        self.send_response(code)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "private, max-age=86400")  # a video is written once (issue #142)
        self.send_header("Last-Modified", formatdate(f.stat().st_mtime, usegmt=True))
        self.send_header("Content-Length", str(end - start + 1))
        if code == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(f, "rb") as fh:
            fh.seek(start)
            left = end - start + 1
            while left > 0:
                b = fh.read(min(CHUNK, left))
                if not b:
                    break
                self.wfile.write(b)
                left -= len(b)

    def zip(self, sdir: Path, kind: str = "view") -> None:
        """the session's videos (kind: view = full quality, preview = the small copies) and notes, written as they are
        read (no copy on the station's disk); stored, not compressed: the videos are compressed already"""
        files = [p for e in sorted(sdir.glob("episode_*")) if NAME.match(e.name)
                 for p in sorted(e.glob(f"{kind}_*.mp4")) if VIDEO.match(p.name)]
        files += [p for p in (sdir / "session.json", sdir / "session_end.json") if p.is_file()]
        rv = self.station.reviews_dir / f"{sdir.name}.json"
        extra = [(rv, f"{sdir.name}/reviews.json")] if rv.is_file() else []
        files += [e / "meta.json" for e in sorted(sdir.glob("episode_*")) if (e / "meta.json").is_file()]
        self.send_response(200)
        self.send_header("Content-Type", "application/zip")
        self.send_header("Content-Disposition", f'attachment; filename="{sdir.name}{"_small" if kind == "preview" else ""}.zip"')
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command == "HEAD":
            return
        with zipfile.ZipFile(_Unseekable(self.wfile), "w", zipfile.ZIP_STORED) as z:
            for p, arc in [(p, f"{sdir.name}/{p.relative_to(sdir)}") for p in files] + extra:
                info = zipfile.ZipInfo(arc, time.localtime(p.stat().st_mtime)[:6])
                with open(p, "rb") as src, z.open(info, "w", force_zip64=True) as dst:
                    shutil.copyfileobj(src, dst, CHUNK)


class _Unseekable:
    """the connection as zipfile sees it: written to in order, never sought (it then writes the sizes after each file)"""

    def __init__(self, w):
        self.w, self.n = w, 0

    def write(self, b) -> int:
        self.w.write(b)
        self.n += len(b)
        return len(b)

    def tell(self) -> int:
        return self.n

    def seekable(self) -> bool:
        return False

    def flush(self) -> None:
        self.w.flush()


def tailscale_ip() -> str | None:
    try:
        r = subprocess.run(["tailscale", "ip", "-4"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    ip = r.stdout.split()[0] if r.returncode == 0 and r.stdout.split() else None
    return ip if ip and re.fullmatch(r"100\.\d+\.\d+\.\d+", ip) else None


class SignOffs:
    """signoffs.json in the installed copy (issue #105): a trainer's sign-offs of the real-robot Level, kept on the
    station PC only, like the reviewer list. {"entries": [{"trainee", "level": 2, "what": passed | back, "by", "at",
    "note"}]}: "passed" = Level 2 passed (the trainee records approved tasks on their own: Level 3); "back" = back to
    supervised practice (a safety incident, too few demos accepted). Only a reviewer signs off; each is logged."""

    def __init__(self, d: Path):
        self.file = d / "signoffs.json"

    def entries(self) -> list[dict]:
        e = _read_json(self.file).get("entries", [])
        return [x for x in e if isinstance(x, dict)] if isinstance(e, list) else []

    def of(self, trainee: str) -> list[dict]:
        return [e for e in self.entries() if e.get("trainee") == trainee]

    def add(self, trainee: str, what: str, by: str, note: str = "") -> dict:
        e = {"trainee": trainee, "level": 2, "what": what, "by": by, "at": time.strftime("%Y-%m-%d %H:%M %z"),
             "note": note[:300]}
        tmp = self.file.with_name(".signoffs.json.part")
        tmp.write_text(json.dumps({"entries": self.entries() + [e]}, indent=1))
        tmp.replace(self.file)
        return e


RIG_CHECKLIST = (
    "you are at the NERO arms RIGHT NOW, and stay there for the whole session, with the e-stop in reach",
    "the way from where the arms are to ready is clear, and so is the desk around them",
    "nothing else will command the NERO arms (RoboCore's stack is down: tele.sh down; no other session or agent)",
    "you can stop the session at this PC at any time (Ctrl-C in its terminal, or scripts/teleop stop)",
)


def rig_confirm(stn: Station, ask=input) -> int:
    """scripts/teleop rig <station>, typed at the station PC's own keyboard: shows the request for the real arms that
    waits, the checklist, and asks the name of the person at the rig and their yes (issue #110). Refused over ssh: the
    person confirming must be at the arms."""
    if os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_CLIENT") or not sys.stdin.isatty():
        print("Not here: this is answered at the station PC's own keyboard, by someone at the arms (not over ssh).", file=sys.stderr)
        return 3
    d = stn.real_request()
    if d.get("state") != "waiting":
        print("No request for the real arms is waiting" + (f" (the last one: {d['state']})." if d.get("state") else "."))
        return 0
    left = max(0, int(float(d.get("expires", 0)) - time.time()))
    print(f"{d['operator']} asks for the REAL NERO ARMS ({'recording demos' if d['kind'] == 'record' else 'a try, no recording'}), "
          f"from {d.get('from', '?')}, asked {d.get('asked', '?')} ({left // 60} min {left % 60} s left).")
    print("The arms will be switched on and brought to ready, then follow their hands. Say yes only if all of this is true:")
    for c in RIG_CHECKLIST:
        print("  - " + c)
    name = ask("Your name (the person at the rig): ").strip().lower()
    if not OPERATOR.match(name):
        print("Not answered: a name is lower case letters and digits first, then _ -.", file=sys.stderr)
        return 2
    yes = ask("Is all of this true, and do you confirm? (yes/no): ").strip().lower() == "yes"
    d = stn.answer_real(yes, name, "at the station PC's keyboard")
    if d.get("state") not in ("confirmed", "refused") or d.get("by") != name:
        print(f"Not answered: the request is no longer waiting ({d.get('state', 'gone')}).", file=sys.stderr)
        return 3
    print(f"{'CONFIRMED' if yes else 'Refused'}: {d['operator']} is told. " + ("Stay at the arms until the session ends." if yes else ""))
    return 0


def _started_by(stn: Station, n: str) -> str:
    """who started session n through this server (from the log), or "" """
    for e in reversed(stn.operator_keys.entries()):
        if e.get("name") == n and str(e.get("what", "")).startswith("remote session started"):
            return str(e.get("by", ""))
    return ""


def splice(a, b, a_buffered=None) -> None:
    """bytes both ways between two sockets until either side closes (a_buffered: a's reader, which may already
    hold bytes read past the request's headers). Each small message is sent at once (no Nagle delay)."""
    import socket

    for x in (a, b):
        x.settimeout(None)
        try:
            x.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass

    def pump(src_read, dst) -> None:
        try:
            while True:
                data = src_read(65536)
                if not data:
                    break
                dst.sendall(data)
        except OSError:
            pass
        finally:
            for x in (a, b):
                try:
                    x.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    first = a_buffered.read1 if a_buffered is not None else a.recv
    t = threading.Thread(target=pump, args=(first, b), daemon=True)
    t.start()
    pump(b.recv, a)
    t.join(timeout=2)
    b.close()


def serve(station: Station, binds: list[str], port: int) -> list[ThreadingHTTPServer]:
    handler = type("StationHandler", (Handler,), {"station": station})
    servers = []
    for b in binds:
        srv = ThreadingHTTPServer((b, port), handler)
        srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, daemon=True, name=f"http {b}").start()
        servers.append(srv)
    return servers


OPERATOR = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")  # as scripts/teleop files a name: lower case, letters, digits, _ -


def set_operator(d: Path, session: str, name: str) -> tuple[str, str]:
    """file SESSION under NAME: by_operator/NAME/SESSION -> ../../episodes/SESSION, and any other person's link to it
    removed. Returns (who it was under before, or "", an error or "")."""
    name = name.lower()
    if not NAME.match(session) or not (d / "episodes" / session).is_dir():
        return "", f"there is no session {session} in {d / 'episodes'}"
    if not OPERATOR.match(name):
        return "", "a name is one word: lower-case letters and digits, _ or -, at most 32"
    before = ""
    root = d / "by_operator"
    if root.is_dir():
        for who in root.iterdir():
            link = who / session
            if who.is_dir() and link.is_symlink():
                before = who.name if who.name != name else before
                link.unlink()
    (root / name).mkdir(parents=True, exist_ok=True)
    (root / name / session).symlink_to(Path("..") / ".." / "episodes" / session)
    return before, ""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--station", help="its name: config/stations/<name>.conf in --dir (needed to serve)")
    ap.add_argument("--dir", required=True, type=Path, help="the installed copy on this PC (its episodes/ are shown)")
    ap.add_argument("--bind", action="append", help="an address to listen on (repeatable; default: 127.0.0.1 and the Tailscale address)")
    ap.add_argument("--port", type=int, default=PORT)
    who = ap.add_mutually_exclusive_group()
    who.add_argument("--add-reviewer", metavar="NAME", help="make NAME a reviewer (or give them a new key): prints the key once")
    who.add_argument("--remove-reviewer", metavar="NAME", help="NAME is no longer a reviewer (their key stops working)")
    who.add_argument("--list-reviewers", action="store_true", help="who may accept and reject demos here")
    who.add_argument("--add-operator", metavar="NAME", help="give NAME a personal operator key (a reviewer's key is asked): prints it once")
    who.add_argument("--remove-operator", metavar="NAME", help="NAME's operator key stops working (a reviewer's key is asked)")
    who.add_argument("--list-operators", action="store_true", help="who has an operator key here")
    who.add_argument("--recorded-by", nargs=2, metavar=("SESSION", "NAME"), help="file SESSION under NAME (who recorded it)")
    who.add_argument("--results", metavar="NAME", help="NAME's practice results, demos and training Level (training.py)")
    who.add_argument("--rig", action="store_true", help="at the station PC itself: answer a request for the real arms (issue #110)")
    who.add_argument("--sign-off", metavar="NAME", help="a trainer signs off NAME's Level 2 (real robot, supervised): a reviewer's key is asked")
    ap.add_argument("--back", action="store_true", help="with --sign-off: NAME goes back to supervised practice (Level 2)")
    ap.add_argument("--note", default="", help="with --sign-off: what for (the tasks approved, the reason for --back)")
    a = ap.parse_args(argv)
    d = a.dir.expanduser().resolve()
    if not d.is_dir():
        print(f"error: {d} is not a folder", file=sys.stderr)
        return 2
    if a.recorded_by is not None:
        session, name = a.recorded_by
        before, err = set_operator(d, session, name)
        if err:
            print(f"error: {err}", file=sys.stderr)
            return 2
        print(f"{session}: recorded by {name.lower()}" + (f" (it was filed under {before})" if before else "") + ".")
        return 0
    if a.rig:  # issue #110
        return rig_confirm(Station(a.station or "", d))
    if a.results is not None:  # issue #45
        name = a.results.lower()
        if not OPERATOR.match(name):
            print(f"error: {a.results!r} is not a name as scripts/teleop files it (letters, digits, _ and -)", file=sys.stderr)
            return 2
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import practice
        import training

        print("\n".join(training.summary(name, training.practice_results(d / "logs", name), Station(a.station or "", d).sessions(name),
                                         exercises=practice.EXERCISES, signoffs=SignOffs(d).of(name))))
        return 0
    rv = Reviewers(d)
    rv.check()
    by = ""
    if a.sign_off is not None:  # issue #105
        name = a.sign_off.lower()
        if not OPERATOR.match(name):
            print("error: a trainee's name is as scripts/teleop files it: lower case letters and digits first, then _ -", file=sys.stderr)
            return 2
        if not rv.all():
            print("Not changed: add a reviewer first (scripts/teleop reviewers <station> add NAME): only a reviewer signs off.", file=sys.stderr)
            return 3
        key = (getpass.getpass("Your reviewer key (not shown): ") if sys.stdin.isatty() else sys.stdin.readline()).strip()
        by = rv.who(key) or ""
        what = "back" if a.back else "passed"
        if not by:
            rv.log(f"refused: a Level 2 sign-off ({what}) without a reviewer's key", name, "", where_from())
            print("Not changed: only a reviewer signs off a trainee, with their own key.", file=sys.stderr)
            return 3
        e = SignOffs(d).add(name, what, by, a.note.strip())
        rv.log("Level 2 passed: records approved tasks on their own" if what == "passed" else "back to supervised practice (Level 2)",
               name, by, where_from())
        print(f"{name}: " + ("Level 2 passed, signed off by " if what == "passed" else "back to supervised practice (Level 2), by ")
              + f"{by} on {e['at']}" + (f" ({e['note']})" if e["note"] else "") + ".")
        return 0
    if a.add_reviewer is not None or a.remove_reviewer is not None:
        if a.add_reviewer is not None and not REVIEWER.match(a.add_reviewer):
            print("error: a reviewer's name is one word: letters first, then letters, digits, . _ -", file=sys.stderr)
            return 2
        if rv.all():  # only a reviewer changes the list (issue #73); the very first one needs no one's key
            key = (getpass.getpass("Your reviewer key (not shown): ") if sys.stdin.isatty() else sys.stdin.readline()).strip()
            by = rv.who(key) or ""
            if not by:
                rv.log("refused: " + ("add" if a.add_reviewer is not None else "remove") + " without a reviewer's key",
                       a.add_reviewer or a.remove_reviewer, "", where_from())
                print("Not changed: only a reviewer can add or remove reviewers, with their own key "
                      "(scripts/teleop reviewers <station> add|remove NAME asks for it).", file=sys.stderr)
                return 3
        else:
            by = "(the first reviewer: no one to ask)"
    if a.add_reviewer is not None:
        again = a.add_reviewer in rv.all()
        key = rv.add(a.add_reviewer)
        rv.log("new key" if again else "added", a.add_reviewer, by, where_from())
        print(f"{a.add_reviewer} is {'given a new key (the old one no longer works)' if again else 'now a reviewer'}. "
              f"Their key (shown only this once; send it to them privately):\n\n    {key}\n\n"
              "They open the demos page, click 'reviewers: sign in' and paste it (once a browser).")
        return 0
    if a.remove_reviewer is not None:
        if rv.remove(a.remove_reviewer):
            rv.log("removed", a.remove_reviewer, by, where_from())
            print(f"{a.remove_reviewer} is no longer a reviewer (their key no longer works; their past verdicts stay).")
            return 0
        print(f"{a.remove_reviewer} is not a reviewer here.", file=sys.stderr)
        return 1
    if a.add_operator is not None or a.remove_operator is not None:  # issue #80
        ops, name = Operators(d), (a.add_operator or a.remove_operator or "").lower()
        ops.check()
        if not OPERATOR.match(name):
            print("error: an operator's name is as scripts/teleop files it: lower case letters and digits first, then _ -",
                  file=sys.stderr)
            return 2
        if not rv.all():
            print("Not changed: add a reviewer first (scripts/teleop reviewers <station> add NAME): only a reviewer gives"
                  " out operator keys.", file=sys.stderr)
            return 3
        key = (getpass.getpass("Your reviewer key (not shown): ") if sys.stdin.isatty() else sys.stdin.readline()).strip()
        by = rv.who(key) or ""
        what = "operator added" if a.add_operator is not None else "operator removed"
        if not by:
            ops.log(f"refused: {'add' if a.add_operator is not None else 'remove'} an operator without a reviewer's key", name, "", where_from())
            print("Not changed: only a reviewer can give out or take back operator keys, with their own key.", file=sys.stderr)
            return 3
        if a.add_operator is not None:
            again = name in ops.all()
            okey = ops.add(name)
            ops.log("operator new key" if again else what, name, by, where_from())
            print(f"{name} {'has a new operator key (the old one no longer works)' if again else 'is now an operator'}. "
                  f"Their key (shown only this once; send it to them privately):\n\n    {okey}\n\n"
                  f"They save it on their PC with: scripts/teleop key <station>")
            return 0
        if ops.remove(name):
            ops.log(what, name, by, where_from())
            print(f"{name}'s operator key no longer works (their sessions and results stay).")
            return 0
        print(f"{name} has no operator key here.", file=sys.stderr)
        return 1
    if a.list_operators:
        ops = Operators(d)
        ops.check()
        all_ = ops.all()
        print("Operators: " + (", ".join(f"{n} (since {r.get('added', '?')[:10]})" for n, r in sorted(all_.items())) if all_ else "none yet"))
        return 0
    if a.list_reviewers:
        all_ = rv.all()
        print("Reviewers: " + (", ".join(f"{n} (since {r.get('added', '?')[:10]})" for n, r in sorted(all_.items())) if all_ else "none yet"))
        return 0
    if not a.station:
        print("error: --station is needed to serve the demos page", file=sys.stderr)
        return 2
    stn = Station(a.station, d)
    binds = a.bind or ["127.0.0.1"]
    try:
        serve(stn, binds, a.port)
    except OSError as e:
        print(f"error: cannot listen on port {a.port}: {e}", file=sys.stderr)
        return 2
    print(f"station {stn.name} ({stn.title}): serving {stn.episodes} on " + ", ".join(f"http://{b}:{a.port}/" for b in binds), flush=True)
    # Without --bind, the Tailscale address too: at boot Tailscale may come up after this program, so it is looked for
    # every 20 s until it is there
    tail = a.bind is None
    try:
        while True:
            if tail and (ip := tailscale_ip()):
                try:
                    serve(stn, [ip], a.port)
                    print(f"and on http://{ip}:{a.port}/ (Tailscale)", flush=True)
                    tail = False
                except OSError as e:
                    print(f"cannot listen on {ip}:{a.port} yet: {e}", file=sys.stderr, flush=True)
            time.sleep(20 if tail else 3600)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
