#!/usr/bin/env python3
"""Robot profiles: config/robots/<robot>.conf, one per kind of robot (NERO, YAM, xArm6, ...). A station file names
one (ROBOT=nero). A profile says what the station front end needs to know about that robot: its title, how its
session shows on the station's PC, its own commands for each mode, how its arms and cameras are checked before a
start. Adding a robot = adding a profile (and, for a new kind of check, its code in scripts/teleop_cli.py).

Read without bash (Windows, Mac), with the same reader as the station files (stations.read_shell_vars).
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROFILES = ROOT / "config" / "robots"
MODES = ("sim", "try", "record", "install")


@dataclasses.dataclass(frozen=True)
class Robot:
    name: str
    title: str
    session: tuple[str, ...]  # a session's program: its command line has all of these
    commands: dict  # mode -> the station's own command (scripts/teleop), None when the robot has no such mode
    vars: dict  # every line of the profile (ARMS_CHECK, CAMERAS, ...)

    def get(self, key: str, default: str = "") -> str:
        return self.vars.get(key) or default

    def words(self, key: str) -> list[str]:
        return self.get(key).replace(",", " ").split()


def _read(p: Path) -> Robot:
    from stations import read_shell_vars  # here: stations imports this module

    v = read_shell_vars(p.read_text(), {})
    return Robot(p.stem, v.get("TITLE") or p.stem, tuple(x.strip() for x in (v.get("SESSION") or "").split(";") if x.strip()),
                 {m: (v.get(m.upper()) or None) for m in MODES}, v)


def load(folder: Path = PROFILES) -> dict[str, Robot]:
    return {p.stem: _read(p) for p in sorted(folder.glob("*.conf"))}


def session_robot(args: str, robots: dict[str, Robot]) -> str | None:
    """the robot whose session this command line is: the profile matching the most of its SESSION parts (the NERO's
    yam_live.py --robot nero is the YAM's yam_live.py too)"""
    words = args.split()
    best, n = None, 0
    for r in robots.values():
        if not r.session:
            continue
        # its program is what runs (a word of the command line that is the script), not merely named in it (a
        # `python3 -c "...yam_live.py..."` or a grep for it is no session)
        runs = any(w == r.session[0] or w.endswith("/" + r.session[0]) for w in words)
        if runs and all(s in args for s in r.session[1:]) and len(r.session) > n:
            best, n = r.name, len(r.session)
    return best
