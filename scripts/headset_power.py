#!/usr/bin/env python3
"""The headset's battery and sleep, for the session scripts (runs on the operator's PC, over adb; commands no arm).

  headset_power.py level --serial S                  the battery now, in one line, with advice when it is low
  headset_power.py watch --serial S --src-log FILE   during a session: says when the battery is low (30, 15 and 5%) and
                                                     when the headset has stopped sending while the session is still open
  headset_power.py release --serial S                at a session's end: the headset may go to sleep by itself again

A session keeps the headset awake while it is not worn (prox_close: it then believes it is worn). Nothing took that
back, so it could stay awake on the table until its battery was empty. And on 2026-12-18 a headset was gone for 50
minutes, its battery at 1%, while the real arms stood switched on: nothing in the terminal said so.
Nothing here ever stops a session or an arm: it only says what is the case, and what to do.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from controller_wait import newest

LOW = (30, 15, 5)  # %: said once each on the way down
REARM = 5  # %: charged this far above a mark again, the mark counts again
FELL = 3  # %: fallen this much with the cable in: the cable gives less than the headset uses
BATTERY_EVERY_S = 60.0
LOST_S = 20.0  # s without any record from the headset
LOST_AGAIN_S = 60.0
SLEEP_AGAIN = ["shell", "am", "broadcast", "-a", "com.oculus.vrpowermanager.automation_disable"]  # takes prox_close back
CHARGE = "its own wall charger"


@dataclass
class Battery:
    level: int
    plugged: bool


def parse(text: str) -> Battery | None:
    """From `dumpsys battery`; None when there is no level in it."""
    v = {}
    for line in text.splitlines():
        k, sep, x = line.strip().partition(": ")
        if sep:
            v.setdefault(k.lower(), x.strip())
    try:
        level, scale = int(v["level"]), int(v.get("scale", "100"))
    except (KeyError, ValueError):
        return None
    if scale <= 0 or not 0 <= level <= scale:
        return None
    return Battery(round(100 * level / scale), any(v.get(f"{k} powered") == "true" for k in ("ac", "usb", "wireless", "dock")))


class Adb:
    def __init__(self, adb: str, serial: str):
        self.cmd = [adb, "-s", serial]

    def run(self, *args: str) -> str | None:
        """What it printed, or None (no such headset, no answer within 5 s, no adb)."""
        try:
            r = subprocess.run([*self.cmd, *args], capture_output=True, text=True, errors="replace", timeout=5, check=False, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return r.stdout if r.returncode == 0 else None

    def battery(self) -> Battery | None:
        out = self.run("shell", "dumpsys", "battery")
        return None if out is None else parse(out)


def level_line(b: Battery | None) -> str:
    if b is None:
        return "Headset battery: not known (the headset did not say)."
    cable = "" if b.plugged else ", NOT charging (is its cable in?)"
    advice = ("" if b.level > LOW[0] else f" Low: good for a short session only; better charge it first on {CHARGE}." if b.level > LOW[1]
              else f" VERY LOW: charge it first on {CHARGE}, or it can switch off during the session.")  # fmt: skip
    return f"Headset battery: {b.level}%{cable}.{advice}"


class Watch:
    """The rules, without the clock or adb: battery() and silence() return what there is to say now, or ''."""

    def __init__(self, real: bool):
        self.real, self.said, self.top = real, set(), None
        self.last: Battery | None = None
        self.lost_at: float | None = None

    def battery(self, b: Battery) -> str:
        self.top = b.level if self.top is None or b.level > self.top else self.top
        self.last = b
        self.said = {m for m in self.said if b.level <= m + REARM}
        new = [m for m in LOW if b.level <= m and m not in self.said]
        if not new:
            return ""
        self.said |= set(new)
        why = ("" if not b.plugged and self.top - b.level < FELL else " It is not charging: look at its cable." if not b.plugged
               else " It is on the cable, but it uses more than the cable gives." if self.top - b.level >= FELL else "")  # fmt: skip
        todo = ("Finish what you are doing, then end the session (Ctrl-C)" if b.level > LOW[1] else
                "It switches off soon: put down what the arms hold and end the session now (Ctrl-C)")  # fmt: skip
        return f"HEADSET BATTERY {b.level}%.{why} {todo} and charge it on {CHARGE}."

    def strip(self) -> str:
        """In front of the headset's status strip, while low."""
        return "" if self.last is None or self.last.level > LOW[0] else f"HEADSET BATTERY {self.last.level}% | "

    def silence(self, age_s: float, now: float, on_usb: bool | None) -> str:
        """age_s: since the headset's last record. on_usb: None = not asked."""
        if age_s < LOST_S:
            back, self.lost_at = self.lost_at is not None, None
            return "The headset is sending again." if back else ""
        if self.lost_at is not None and now - self.lost_at < LOST_AGAIN_S:
            return ""
        self.lost_at = now
        t = f"{age_s:.0f} s" if age_s < 120 else f"{age_s / 60:.0f} min"
        arms = " and THE ARMS ARE STILL SWITCHED ON" if self.real else ""
        bat = f" (its battery was at {self.last.level}%)" if self.last is not None else ""
        why = (f"This PC does not see it on USB: it is off{bat}, or its cable is out" if on_usb is False else
               "It is asleep, or its page is not in VR (press Start in it again)")  # fmt: skip
        return f"THE HEADSET HAS SENT NOTHING FOR {t}{arms}. {why}. Not going on now? End the session: Ctrl-C."


def watch(a: argparse.Namespace) -> int:
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # Ctrl-C ends the session, and the session ends this
    adb, w, parent = Adb(a.adb, a.serial), Watch(a.real), os.getppid()
    strip = Path(a.strip) if a.strip else None
    level_file = Path(a.level_file) if a.level_file else None

    def say(text: str) -> None:
        print(time.strftime("[%H:%M:%S] ") + text + ("\a" if sys.stdout.isatty() else ""), flush=True)

    next_battery, shown = 0.0, None
    while os.getppid() == parent:  # the session script is gone: so is this
        now = time.monotonic()
        if now >= next_battery:
            next_battery = now + a.battery_every
            b = adb.battery()
            text = w.battery(b) if b is not None else ""
            if text:
                say(text)
            if b is not None and level_file is not None:  # not read: the old one stays, and its time says how old it is
                tmp = level_file.with_name(level_file.name + ".new")
                tmp.write_text(json.dumps({"level": b.level, "plugged": b.plugged, "t": time.time()}))
                tmp.replace(level_file)
            if strip is not None and w.strip() != shown:
                shown = w.strip()
                tmp = strip.with_name(strip.name + ".new")
                tmp.write_text(shown)
                tmp.replace(strip)
        rec, _ = newest(a.src_log)
        if rec is not None and isinstance(rec.get("host_ns"), int):
            age = (time.monotonic_ns() - rec["host_ns"]) / 1e9
            ask = age >= LOST_S and (w.lost_at is None or now - w.lost_at >= LOST_AGAIN_S)
            text = w.silence(age, now, (adb.run("get-state") or "").strip() == "device" if ask else None)
            if text:
                say(text)
        time.sleep(a.step)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=("level", "watch", "release"))
    ap.add_argument("--serial", required=True)
    ap.add_argument("--adb", default="adb")
    ap.add_argument("--src-log", help="watch: the sender's source log (every record the headset sends)")
    ap.add_argument("--strip", help="watch: this file gets what the headset's status strip shows in front (empty: nothing)")
    ap.add_argument("--level-file", help="watch: this file gets the battery level at every reading, low or not (the PC's strip shows it)")
    ap.add_argument("--real", action="store_true", help="watch: the session has real arms")
    ap.add_argument("--battery-every", type=float, default=BATTERY_EVERY_S)
    ap.add_argument("--step", type=float, default=1.0)
    a = ap.parse_args(argv)
    if a.what == "watch":
        if not a.src_log:
            ap.error("watch needs --src-log")
        return watch(a)
    adb = Adb(a.adb, a.serial)
    if a.what == "level":
        print(level_line(adb.battery()), flush=True)
        return 0
    stamp = time.strftime("[%H:%M:%S] ")
    if adb.run(*SLEEP_AGAIN) is None:
        print(stamp + "The headset is not on USB, so it could not be told that it may sleep again. If it is on: hold its power button and "
              f"switch it off. Then put it on {CHARGE}.", flush=True)  # fmt: skip
        return 1
    b = adb.battery()
    print(stamp + f"The headset may go to sleep by itself again{'' if b is None else f' (battery {b.level}%)'}. Not using it now? Press its power "
          f"button once and put it on {CHARGE}.", flush=True)  # fmt: skip
    return 0


if __name__ == "__main__":
    sys.exit(main())
