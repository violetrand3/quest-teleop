"""Booking a station (issue #22): book, list and cancel time slots; the station's server refuses a session during
someone else's booking; a lab PC's start warns and asks first."""

from __future__ import annotations

import io
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

import bookings  # noqa: E402
import station_server  # noqa: E402
import stations  # noqa: E402
import teleop_cli  # noqa: E402
from test_remote_sessions import ServerHarness  # noqa: E402

H = 3600
REAL_STATUS = station_server.Station.status  # (the server tests replace it, to not depend on this PC's programs)


class Rules(unittest.TestCase):
    def setUp(self):
        self.b = bookings.Bookings(Path(tempfile.mkdtemp()))
        self.now = 1_800_000_000.0

    def add(self, who, start_h, minutes, **kw):
        return self.b.add(who, self.now + start_h * H, minutes, now=self.now, **kw)

    def test_book_list_hold_and_cancel(self):
        code, a = self.add("utsav", 1, 60, note="pick and place")
        self.assertEqual(code, 200, a)
        self.assertEqual([x["operator"] for x in self.b.upcoming(self.now)], ["utsav"])
        self.assertIsNone(self.b.holder(self.now))
        self.assertEqual(self.b.holder(self.now + 1.5 * H)["operator"], "utsav")
        self.assertEqual(self.b.cancel(a["booking"]["id"], "mallory", now=self.now)[0], 403)  # only their own
        self.assertEqual(self.b.cancel(a["booking"]["id"], "utsav", now=self.now)[0], 200)
        self.assertEqual(self.b.upcoming(self.now), [])

    def test_no_overlap_and_the_limits(self):
        self.assertEqual(self.add("utsav", 1, 60)[0], 200)
        code, a = self.add("shamir", 1.5, 60)
        self.assertEqual(code, 409)
        self.assertIn("overlaps", a["error"])
        self.assertEqual(self.add("shamir", 2, 60)[0], 200)  # right after it: fine
        for start_h, minutes in ((3, 10), (3, 300), (-1, 60), (15 * 24, 60)):
            self.assertEqual(self.add("shamir", start_h, minutes)[0], 400, (start_h, minutes))
        self.assertEqual(self.add("shamir", 4, 30)[0], 200)
        self.assertEqual(self.add("shamir", 6, 30)[0], 200)
        self.assertEqual(self.add("shamir", 8, 30)[0], 409)  # three upcoming each

    def test_now_starts_now_and_past_ones_drop_off(self):
        code, a = self.b.add("utsav", self.now - 60, 30, now=self.now)
        self.assertEqual(a["booking"]["start"], self.now)
        self.assertEqual(self.b.upcoming(self.now + H), [])


class When(unittest.TestCase):
    def test_times_in_this_pcs_zone(self):
        now = time.mktime((2026, 12, 24, 10, 0, 0, 0, 0, -1))
        self.assertEqual(teleop_cli.parse_when(["now"], now), now)
        self.assertEqual(teleop_cli.parse_when(["14:30"], now), time.mktime((2026, 12, 24, 14, 30, 0, 0, 0, -1)))
        self.assertEqual(teleop_cli.parse_when(["09:00"], now), time.mktime((2026, 12, 25, 9, 0, 0, 0, 0, -1)))  # passed: tomorrow
        self.assertEqual(teleop_cli.parse_when(["tomorrow", "10:00"], now), time.mktime((2026, 12, 25, 10, 0, 0, 0, 0, -1)))
        self.assertEqual(teleop_cli.parse_when(["2026-12-28", "08:15"], now), time.mktime((2026, 12, 28, 8, 15, 0, 0, 0, -1)))
        self.assertIsNone(teleop_cli.parse_when(["soon"], now))


class Server(ServerHarness):
    def test_book_through_the_server_and_its_status(self):
        code, a = self.call("POST", "/api/bookings", self.key, {"start": time.time() + H, "minutes": 60, "note": "demos"})
        self.assertEqual(code, 200, a)
        self.assertEqual(self.call("POST", "/api/bookings", self.other, {"start": time.time() + H, "minutes": 30})[0], 409)
        self.assertEqual(self.call("GET", "/api/bookings", None)[0], 401)  # an operator's key
        self.assertEqual([b["operator"] for b in REAL_STATUS(self.stn)["bookings"]], ["utsav"])
        self.assertIn("booked: ", [e["what"][:8] for e in self.stn.operator_keys.entries()])
        bid = a["booking"]["id"]
        self.assertEqual(self.call("POST", f"/api/bookings/{bid}/cancel", self.other)[0], 403)
        self.assertEqual(self.call("POST", f"/api/bookings/{bid}/cancel", self.key)[0], 200)

    def test_a_session_during_someone_elses_booking_is_refused(self):
        self.assertEqual(self.call("POST", "/api/bookings", self.other, {"start": time.time(), "minutes": 60})[0], 200)
        code, a = self.call("POST", "/api/session", self.key, {"exercise": "reach"})
        self.assertEqual(code, 409)
        self.assertIn("is booked by another operator until", a["error"])  # not who (issue #83)
        self.assertEqual(self.call("POST", "/api/real", self.key, {"kind": "try"})[0], 409)
        self.assertIsNone(self.stn.booked_by_other("mallory"))  # their own slot: fine

    def test_an_operator_sees_others_bookings_without_name_or_note(self):
        """issue #83: their own bookings in full, anyone else's only as a time that is taken"""
        self.assertEqual(self.call("POST", "/api/bookings", self.other, {"start": time.time() + H, "minutes": 60, "note": "exam"})[0], 200)
        self.assertEqual(self.call("POST", "/api/bookings", self.key, {"start": time.time() + 3 * H, "minutes": 30, "note": "demos"})[0], 200)

        def seen(key):
            return [(b["operator"], b["note"]) for b in self.call("GET", "/api/bookings", key)[1]["bookings"]]

        self.assertEqual(seen(self.key), [("another operator", ""), ("utsav", "demos")])
        self.assertEqual(seen(self.other), [("mallory", "exam"), ("another operator", "")])

        def status(key):
            return [(b["operator"], b["note"]) for b in self.call("GET", "/api/status", key)[1]["bookings"]]

        with mock.patch.object(station_server.Station, "status", REAL_STATUS):
            self.assertEqual(status(None)[1], ("utsav", "demos"))  # at the station PC itself: everyone's
            with mock.patch.object(station_server, "LOCAL", set()):  # from another PC: names only with that operator's key
                self.assertEqual(status(None), [("another operator", "")] * 2)
                self.assertEqual(status(self.key), [("another operator", ""), ("utsav", "demos")])
                # scripts/teleop check sends this PC's saved key, so it still knows its own booking
                keys = Path(tempfile.mkdtemp())
                (keys / "nero-lab.key").write_text(self.key + "\n")
                st = stations.Station("nero-lab", "NERO lab", "nero", "user@station.invalid", "nero-teleop")
                with mock.patch.dict("os.environ", {"TELEOP_KEY_DIR": str(keys), "TELEOP_SERVER_URL": self.base + "/"}):
                    s = stations.from_server(st)
                self.assertEqual([b["operator"] for b in s.bookings], ["another operator", "utsav"])
                warn = teleop_cli.booking_checks(st, s, "utsav")  # the other one starts within the hour: said, without who
                self.assertEqual([(c.state, c.what[:31]) for c in warn], [("warn", "booked by another operator from")])


class LabStart(unittest.TestCase):
    """a lab PC's session (no key needed) is not refused during someone else's booking, but asked about first"""

    def setUp(self):
        self.st = stations.Station("nero-lab", "NERO lab", "nero", "user@station.invalid", "nero-teleop")
        held = {"id": "abc123", "operator": "utsav", "start": time.time() - 60, "end": time.time() + H, "note": ""}
        self.status = stations.Status(True, installed="x", bookings=[held])

    def test_checks_say_who_has_it(self):
        c = teleop_cli.booking_checks(self.st, self.status, "shamir")
        self.assertEqual(c[0].state, "warn")
        self.assertIn("BOOKED by utsav until", c[0].what)
        self.assertEqual(teleop_cli.booking_checks(self.st, self.status, "utsav")[0].state, "ok")

    def test_read_over_ssh_and_listed(self):
        import json

        b = self.status.bookings[0]
        out = f"abc 2026-12-24\n--ps--\n--page--\nactive\n--bookings--\n{json.dumps({'bookings': [b]})}\n"
        s = stations.status(self.st, True, out, "")
        self.assertEqual((s.page, [x["operator"] for x in s.bookings]), ("active", ["utsav"]))
        self.assertIn("BOOKED by utsav until", " ".join(stations.describe(self.st, s, "abc")))
        self.assertEqual(stations.status(self.st, True, "abc\n--ps--\n--page--\nactive\n", "").bookings, [])  # an older copy

    def test_a_start_asks_first(self):
        with mock.patch.object(teleop_cli.stations, "load", return_value=[self.st]), \
             mock.patch.object(teleop_cli, "check_station", return_value=([], self.status)), \
             mock.patch.object(teleop_cli, "my_operator_name", return_value=""), \
             mock.patch.object(teleop_cli, "check_headset", return_value=[]), \
             mock.patch.object(teleop_cli, "release_check", return_value=(False, "")), \
             mock.patch.object(teleop_cli, "settings_vars", return_value={}), \
             mock.patch.object(teleop_cli, "legacy", return_value=0) as legacy, \
             mock.patch("builtins.input", return_value="n") as ask, mock.patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(teleop_cli.main(["sim", "nero-lab"]), 1)
        ask.assert_called_once()
        legacy.assert_not_called()
        self.assertIn("Not started.", out.getvalue())


if __name__ == "__main__":
    unittest.main()
