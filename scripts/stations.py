#!/usr/bin/env python3
"""The stations an operator can teleoperate: one robot setup each, described by config/stations/<name>.conf.

    python3 scripts/stations.py list      every station, and whether it is online, busy and up to date
                                          (scripts/teleop stations runs this)

A station is one PC with one robot (two arms or one). Its file holds TITLE, ROBOT (a profile in ROBOTS), DIR (the
installed copy there) and PORT (its station server, scripts/station_server.py; 8800 when not given). Its state is
read from that server, and over ssh when the server does not answer. Its address is the operator's, never committed: a line "nero-lab=user@address" in
config/my_stations.conf (localhost at the station itself). Without that line, the station file's own HOST is used:
the file is sourced by bash after config/teleop_session.conf, so HOST=${NERO_LAB_HOST:-} still reads the old setting.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import time
import os
import re
import shutil
import socket
import subprocess
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import robots  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SETTINGS = ROOT / "config" / "teleop_session.conf"
STATIONS_DIR = ROOT / "config" / "stations"
MY_STATIONS = ROOT / "config" / "my_stations.conf"
MY_SETTINGS = ROOT / "config" / "my_settings.conf"  # this person's own settings, over the shared and the station's (scripts/ops/settings.sh)

# The robots a station can have: one profile each in config/robots/ (scripts/robots.py), with the program of its
# session. Usually one PC has one robot, but one may serve two (linux2: the xArm6 and the YAM): a session is then
# matched to its robot by its program
SSH = ["ssh", "-n", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6", "-o", "ControlMaster=no", "-o", "ControlPath=none"]
LOCAL_NAMES = {"localhost", "127.0.0.1"}


@dataclasses.dataclass
class Station:
    name: str
    title: str
    robot: str
    host: str
    dir: str
    problem: str = ""  # what is wrong with the file itself (nothing: it can be used)
    port: int = 8800  # its station server (scripts/station_server.py)


@dataclasses.dataclass
class Status:
    online: bool
    detail: str = ""  # why it is offline, or what the probe could not read
    installed: str = ""  # the first line of SYNCED_FROM.txt there ("" = nothing installed)
    sessions: list[int] = dataclasses.field(default_factory=list)  # minutes run by each session of this station's robot
    others: list[str] = dataclasses.field(default_factory=list)  # the other robots with a session on the same PC
    server: str = ""  # the station server's address when it answered ("": read over ssh)
    page: str = ""  # over ssh: the demos page's service, active | inactive | failed | none (not installed) | "" (not read)
    bookings: list[dict] = dataclasses.field(default_factory=list)  # its bookings not over yet (issue #22)


def my_addresses(path: Path = MY_STATIONS) -> dict[str, str]:
    """name=user@address lines (# comments and blank lines skipped)"""
    out = {}
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.split("#", 1)[0].strip()
            if "=" in line:
                k, v = (x.strip() for x in line.split("=", 1))
                out[k] = v
    return out


_ASSIGN = re.compile(r"^\s*(?:export\s+)?([A-Za-z_]\w*)=(.*)$")
_EXPAND = re.compile(r"\$\{([A-Za-z_]\w*)(?:(:?-)([^}]*))?\}|\$([A-Za-z_]\w*)")


def read_shell_vars(text: str, env: dict[str, str] | None = None) -> dict[str, str]:
    """The NAME=value lines of a settings or station file as bash would set them, without bash (Windows): quotes,
    # comments, ${NAME}, ${NAME:-default} and $NAME. Other lines (commands, functions) are skipped."""
    v = dict(env or {})
    for line in text.splitlines():
        m = _ASSIGN.match(line)
        if not m:
            continue
        rest, val, i = m.group(2), "", 0
        while i < len(rest) and not rest[i].isspace():
            c = rest[i]
            if c in "\"'":
                j = rest.find(c, i + 1)
                j = len(rest) if j < 0 else j
                part = rest[i + 1:j]
                val += part if c == "'" else _expand(part, v)
                i = j + 1
            else:
                j = i
                while j < len(rest) and not rest[j].isspace() and rest[j] not in "\"'":
                    j += 1
                val += _expand(rest[i:j], v)
                i = j
        v[m.group(1)] = val
    return v




def _expand(s: str, v: dict[str, str]) -> str:
    def one(m: re.Match) -> str:
        name = m.group(1) or m.group(4)
        have = v.get(name)
        if m.group(2) == ":-":
            return have if have else _expand(m.group(3), v)
        if m.group(2) == "-":
            return have if have is not None else _expand(m.group(3), v)
        return have or ""
    return _EXPAND.sub(one, s)


def _read_station(settings: Path, f: Path, mine: Path | None = None) -> tuple[bool, list[str], str]:
    """(read, [TITLE, ROBOT, HOST, DIR, PORT], why not): by bash as the launcher reads it, or without bash. mine: this
    person's own settings (config/my_settings.conf), read after the shared ones as the session scripts read them, so a
    station file's HOST=${NERO_LAB_HOST:-} finds an address set there (2026-12-24: the NERO PC's own checkout had its
    NERO_LAB_HOST=localhost only there, and scripts/teleop rig found no usable station); its own TITLE ... PORT are
    not the station's"""
    keys = ("TITLE", "ROBOT", "HOST", "DIR", "PORT")
    mine = mine if mine is not None and mine.exists() else None
    if shutil.which("bash") is None:
        try:
            env = {k: x for k, x in os.environ.items() if k not in keys}  # a HOST of the shell's is not the station's
            env = read_shell_vars(settings.read_text(), env) if settings.exists() else env
            if mine is not None:
                kept = {k: env[k] for k in keys if k in env}
                env = {k: x for k, x in read_shell_vars(mine.read_text(), env).items() if k not in keys} | kept
            v = read_shell_vars(f.read_text(), env)
        except OSError as e:
            return False, [], str(e)
        return True, [v.get(k) or ("8800" if k == "PORT" else "") for k in keys], ""
    script = ('unset TITLE ROBOT HOST DIR PORT; . "$1" > /dev/null 2>&1; '
              '_mine() { local TITLE ROBOT HOST DIR PORT; . "$1" > /dev/null 2>&1; }; [ -n "$3" ] && _mine "$3"; '
              '. "$2" || exit 3; printf "%s\\0" "${TITLE:-}" "${ROBOT:-}" "${HOST:-}" "${DIR:-}" "${PORT:-8800}"')
    r = subprocess.run(["bash", "-c", script, "-", str(settings), str(f), str(mine or "")], capture_output=True, text=True)
    if r.returncode != 0:
        return False, [], r.stderr.strip()[:200]
    return True, (r.stdout.split("\0") + [""] * 5)[:5], ""


PROFILES = robots.load()
ROBOTS = {name: r.title for name, r in PROFILES.items()}  # the profiles (after the file readers above: robots.py reads them with it)


def load(settings: Path = SETTINGS, stations_dir: Path = STATIONS_DIR, mine: Path = MY_STATIONS,
         my_settings: Path | None = MY_SETTINGS) -> list[Station]:
    """Every station file, worked out as the launcher would (the settings first, then the station), with the
    operator's own address for it"""
    out, addr = [], my_addresses(mine)
    for f in sorted(stations_dir.glob("*.conf")):
        name = f.stem
        own = my_settings if os.environ.get("TELEOP_NO_MY_SETTINGS") != "1" else None  # (as scripts/ops/settings.sh)
        ok, vals, why = _read_station(settings, f, own)
        if not ok:
            out.append(Station(name, "", "", "", "", problem=f"cannot read {f.name}: {why}"))
            continue
        title, robot, host, d, port = vals
        host = addr.get(name) or host
        problem = ""
        if robot not in ROBOTS:
            problem = f"ROBOT={robot or '(empty)'} is not one of {', '.join(ROBOTS)}"
        elif not host:
            problem = f"no address: add a line {name}=user@address to config/my_stations.conf"
        elif not d:
            problem = "no DIR: where its programs are installed"
        elif not port.isdigit():
            problem = f"PORT={port} is not a number"
        out.append(Station(name, title, robot, host, d, problem, int(port) if port.isdigit() else 8800))
    return out


def is_local(host: str) -> bool:
    h = host.split("@", 1)[-1]
    return h in LOCAL_NAMES or h in {socket.gethostname(), socket.gethostname().split(".")[0]}


def sessions_in(ps_lines: list[str]) -> list[tuple[str, int]]:
    """The running sessions in `ps -o etimes=,args=` lines: (robot, minutes running) each"""
    out = []
    for line in ps_lines:
        parts = line.strip().split(None, 1)
        if len(parts) != 2 or not parts[0].isdigit() or "python" not in parts[1]:
            continue
        robot = robots.session_robot(parts[1], PROFILES)
        if robot:
            out.append((robot, int(parts[0]) // 60))
    return out


PAGE_UNIT = "teleop-station.service"  # the demos page's service (scripts/ops/station_service.sh)
PAGE_ENV = 'export XDG_RUNTIME_DIR=${XDG_RUNTIME_DIR:-/run/user/$(id -u)}; '  # systemctl --user over ssh
PAGE_STATE = (PAGE_ENV + '[ -f ~/.config/systemd/user/' + PAGE_UNIT + ' ] && { systemctl --user is-active ' + PAGE_UNIT
              + ' 2>/dev/null || true; } || echo none')
PROBE = ('cat ~/"$1"/SYNCED_FROM.txt 2>/dev/null | head -1; echo "--ps--"; ps -eo etimes=,args= 2>/dev/null; echo "--page--"; '
         + PAGE_STATE + '; echo "--bookings--"; cat ~/"$1"/bookings.json 2>/dev/null; true')


def start_page(st: Station) -> str:
    """starts the station's demos page when its service is installed but stopped (issue #51): its state after"""
    cmd = PAGE_ENV + 'f=~/.config/systemd/user/' + PAGE_UNIT + '; [ -f "$f" ] || { echo none; exit; }; ' \
        + 'systemctl --user start ' + PAGE_UNIT + ' 2>/dev/null; sleep 1; ' + PAGE_STATE
    argv = ["bash", "-c", cmd] if is_local(st.host) else SSH + [st.host, f"bash -c {_q(cmd)}"]
    try:
        r = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20)
    except subprocess.TimeoutExpired:
        return ""
    return (r.stdout.strip().splitlines() or [""])[-1]


def probe(host: str, d: str) -> tuple[bool, str, str]:
    """(reached, what was read, why not) for one PC"""
    cmd = ["bash", "-c", PROBE, "-", d] if is_local(host) else SSH + [host, f"bash -c {_q(PROBE)} - {_q(d)}"]
    try:
        r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15)
    except subprocess.TimeoutExpired:
        return False, "", "no answer in 15 s"
    if r.returncode != 0:
        err = (r.stderr.strip().splitlines() or [f"exit {r.returncode}"])[-1]
        return False, "", err[:120]
    return True, r.stdout, ""


def _q(s: str) -> str:
    return "'" + s.replace("'", "'\\''") + "'"


def status(st: Station, reached: bool, out: str, why: str) -> Status:
    """from what the ssh probe read"""
    if not reached:
        return Status(False, why)
    head, _, ps = out.partition("--ps--\n")
    ps, _, page = ps.partition("--page--\n")
    page, _, booked = page.partition("--bookings--\n")
    s = _status(st, head.strip(), sessions_in(ps.splitlines()))
    s.page = page.strip()
    try:
        s.bookings = sorted((b for b in json.loads(booked or "{}").get("bookings", []) if b["end"] > time.time()),
                            key=lambda b: b["start"])
    except (ValueError, AttributeError, KeyError, TypeError):
        s.bookings = []
    return s


def _status(st: Station, installed: str, found: list[tuple[str, int]], server: str = "") -> Status:
    return Status(True, installed=installed, sessions=[m for r, m in found if r == st.robot],
                  others=sorted({ROBOTS.get(r, r) for r, _ in found if r != st.robot}), server=server)


def server_url(st: Station) -> str:
    """the station's server; TELEOP_SERVER_URL=http://127.0.0.1:18800/ reaches it another way, e.g. through
    ssh -N -L 18800:127.0.0.1:8800 <station PC> while a network rule keeps its port closed (issue #94)"""
    o = os.environ.get("TELEOP_SERVER_URL", "").strip()
    if re.fullmatch(r"https?://[\w.\-\[\]:]+/?", o):
        return o.rstrip("/") + "/"
    h = st.host.split("@", 1)[-1]
    return f"http://{'127.0.0.1' if is_local(st.host) else h}:{st.port}/"


def key_file(station: str) -> Path:
    """where this PC keeps its operator key for a station (issue #80): only readable by its owner, never in the repository"""
    base = Path(os.environ.get("TELEOP_KEY_DIR") or Path.home() / ".config" / "quest-teleop" / "keys")
    return base / f"{station}.key"


def from_server(st: Station, timeout: float = 3.0) -> Status | None:
    """the state from the station's server (/api/status), or None when it does not answer (not installed, or a
    network rule keeps its port closed): then ssh. It sends this PC's operator key if there is one, so the server
    names this operator's own bookings (others' it shows without a name, issue #83)"""
    url = server_url(st)
    try:
        key = key_file(st.name).read_text().strip()
    except OSError:
        key = ""
    req = urllib.request.Request(url + "api/status", headers={"Authorization": f"Bearer {key}"} if key else {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.load(r)
        found = [(x["robot"], int(x["minutes"])) for x in d.get("sessions", [])]
        s = _status(st, str(d.get("installed", "")), found, url)
        s.bookings = [b for b in d.get("bookings", []) if isinstance(b, dict) and {"operator", "start", "end"} <= set(b)]
        return s
    except (OSError, ValueError, KeyError, TypeError):
        return None


def check(st: Station) -> Status:
    """its station server first, ssh when the server does not answer"""
    return from_server(st) or status(st, *probe(st.host, st.dir))


def this_checkout() -> str:
    r = subprocess.run(["git", "-C", str(ROOT), "log", "-1", "--format=%h"], capture_output=True, text=True)
    return r.stdout.strip()


def describe(st: Station, s: Status | None, here: str) -> list[str]:
    lines = [f"{st.name}: {st.title or '(no TITLE)'}"]
    if st.problem:
        return lines + [f"    NOT USABLE: {st.problem}"]
    lines.append(f"    robot {ROBOTS[st.robot]}; PC {st.host}, programs in ~/{st.dir}")
    if s is None or not s.online:
        return lines + [f"    OFFLINE: cannot reach {st.host} ({s.detail if s else 'not checked'})"]
    busy = f"BUSY: a session is running for {s.sessions[0]} min" if s.sessions else "free: no session running"
    if s.others:
        busy += f" (its PC is running a session of the {' and '.join(s.others)})"
    if not s.installed:
        ver = f"nothing installed yet (scripts/teleop install {st.name} installs it)"
    elif here and s.installed.split()[0] == here:
        ver = "programs the same version as this checkout"
    else:
        ver = f"programs {s.installed.split(',')[0]}, this checkout {here or '?'} (scripts/teleop install {st.name} installs it)"
    held = next((b for b in s.bookings if b["start"] <= time.time() < b["end"]), None)
    if held:
        busy += f"; BOOKED by {held['operator']} until {time.strftime('%H:%M', time.localtime(held['end']))}"
    where = (f"    demos to watch and download: {s.server}" if s.server
             else "    (read over ssh: its station server did not answer from here)")
    return lines + [f"    online, {busy}; {ver}", where]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["list"])
    ap.add_argument("--settings", type=Path, default=SETTINGS, help="the operator's settings (default: config/teleop_session.conf)")
    a = ap.parse_args(argv)
    stations = load(a.settings)
    if not stations:
        print(f"No stations: {STATIONS_DIR} has no .conf files.")
        return 1
    usable = [s for s in stations if not s.problem]
    with ThreadPoolExecutor(max_workers=8) as ex:
        found = dict(zip((s.name for s in usable), ex.map(check, usable)))
    here = this_checkout()
    print(f"Stations ({len(stations)}, in config/stations/):")
    for st in stations:
        print("\n".join("  " + x for x in describe(st, found.get(st.name), here)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
