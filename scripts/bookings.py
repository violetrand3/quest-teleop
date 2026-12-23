#!/usr/bin/env python3
"""Bookings of a station (issue #22): an operator reserves a time slot on a station's PC, so two people don't try to
use the same robot at once. Kept by the station's server in <its folder>/bookings.json; times are seconds since 1970
(each PC shows them in its own time zone). Only the station's server writes the file (station_server.py)."""

from __future__ import annotations

import json
import os
import secrets
import threading
import time
from pathlib import Path

MIN_MIN, MAX_MIN = 15, 240  # a booking is 15 minutes to 4 hours
AHEAD_DAYS = 14  # up to two weeks ahead
MAX_UPCOMING = 3  # upcoming bookings per operator


def covering(bookings: list[dict], t: float) -> dict | None:
    """the booking that holds time t, or None"""
    return next((b for b in bookings if b["start"] <= t < b["end"]), None)


def when(t: float, with_date: bool = True) -> str:
    """t in this PC's own time zone"""
    return time.strftime("%a %d %b %H:%M" if with_date else "%H:%M", time.localtime(t))


def describe(b: dict) -> str:
    same_day = time.localtime(b["start"])[:3] == time.localtime(b["end"] - 1)[:3]
    note = f": {b['note']}" if b.get("note") else ""
    return f"{when(b['start'])}-{when(b['end'], not same_day)} {b['operator']}{note}  ({b['id']})"


class Bookings:
    def __init__(self, d: Path):
        self.file = Path(d) / "bookings.json"
        self._lock = threading.Lock()

    def _read(self) -> list[dict]:
        try:
            d = json.loads(self.file.read_text())
            out = d.get("bookings", []) if isinstance(d, dict) else []
            return [b for b in out if isinstance(b, dict) and {"id", "operator", "start", "end"} <= set(b)]
        except (OSError, ValueError):
            return []

    def _write(self, items: list[dict]) -> None:
        tmp = self.file.with_name(".bookings.json.part")
        tmp.write_text(json.dumps({"bookings": items}, indent=1))
        os.replace(tmp, self.file)

    def upcoming(self, now: float | None = None) -> list[dict]:
        """the bookings not over yet, earliest first"""
        now = time.time() if now is None else now
        return sorted((b for b in self._read() if b["end"] > now), key=lambda b: b["start"])

    def holder(self, now: float | None = None) -> dict | None:
        """the booking that holds the station now"""
        return covering(self.upcoming(now), time.time() if now is None else now)

    def add(self, operator: str, start: float, minutes: int, note: str = "", now: float | None = None) -> tuple[int, dict]:
        now = time.time() if now is None else now
        try:
            start, minutes = float(start), int(minutes)
        except (TypeError, ValueError):
            return 400, {"error": "start (seconds since 1970) and minutes are needed"}
        if not MIN_MIN <= minutes <= MAX_MIN:
            return 400, {"error": f"a booking is {MIN_MIN} minutes to {MAX_MIN // 60} hours"}
        if start < now - 300:
            return 400, {"error": "that time has passed"}
        start = max(start, now)  # one asked for "now" (or a moment ago) starts now
        if start > now + AHEAD_DAYS * 86400:
            return 400, {"error": f"at most {AHEAD_DAYS} days ahead"}
        end = start + minutes * 60
        note = " ".join(str(note).split())[:80]
        with self._lock:
            items = self.upcoming(now)
            clash = next((b for b in items if b["start"] < end and start < b["end"]), None)
            if clash:
                return 409, {"error": f"it overlaps a booking: {describe(clash)}", "booking": clash}
            if sum(b["operator"] == operator for b in items) >= MAX_UPCOMING:
                return 409, {"error": f"at most {MAX_UPCOMING} upcoming bookings each: cancel one first"}
            b = {"id": secrets.token_hex(3), "operator": operator, "start": start, "end": end, "note": note, "at": now}
            self._write(items + [b])
        return 200, {"booking": b}

    def cancel(self, bid: str, operator: str, now: float | None = None) -> tuple[int, dict]:
        with self._lock:
            items = self.upcoming(now)
            b = next((x for x in items if x["id"] == bid), None)
            if b is None:
                return 404, {"error": "no such booking"}
            if b["operator"] != operator:
                return 403, {"error": "only the one who booked it cancels it"}
            self._write([x for x in items if x is not b])
        return 200, {"cancelled": b}
