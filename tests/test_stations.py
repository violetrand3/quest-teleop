"""scripts/stations.py: the station files, and how a station's state is read (no PC is contacted)."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import stations  # noqa: E402

PS = """    1250 /home/u/nero-teleop/.venv-nero/bin/python -u scripts/yam_live.py --robot nero --real
      90 python3 -u scripts/yam_live.py --real
     400 python3 -u scripts/live_teleop.py --record
      10 vim scripts/yam_live.py
"""


class Files(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        (self.d / "st").mkdir()
        self.settings = self.d / "settings.conf"
        self.settings.write_text("NERO_LAB_HOST=me@10.0.0.5\nLAB_HOST=\necho this output is ignored\n")

    def station(self, name, text):
        (self.d / "st" / f"{name}.conf").write_text(text)

    def test_the_address_comes_from_the_operators_settings(self):
        self.station("nero-lab", 'TITLE="NERO lab"\nROBOT=nero\nHOST=${NERO_LAB_HOST:-}\nDIR=nero-teleop\n')
        (st,) = stations.load(self.settings, self.d / "st", self.d / "none.conf", self.d / "none.conf")
        self.assertEqual((st.name, st.title, st.robot, st.host, st.dir, st.problem), ("nero-lab", "NERO lab", "nero", "me@10.0.0.5", "nero-teleop", ""))

    def test_the_operators_own_address_file_comes_first(self):
        self.station("nero-lab", "ROBOT=nero\nHOST=${NERO_LAB_HOST:-}\nDIR=nero-teleop\n")
        self.station("yam-lab", "ROBOT=yam\nHOST=${LAB_HOST:-}\nDIR=q\n")
        mine = self.d / "my_stations.conf"
        mine.write_text("# my addresses\nnero-lab = me@100.1.2.3   # over Tailscale\nyam-lab=localhost\n")
        nero, yam = stations.load(self.settings, self.d / "st", mine, self.d / "none.conf")
        self.assertEqual((nero.host, yam.host, yam.problem), ("me@100.1.2.3", "localhost", ""))

    def own(self, text):
        p = self.d / "my_settings.conf"
        p.write_text(text)
        return p

    def test_the_address_in_a_persons_own_settings(self):
        # 2026-12-24: the NERO PC's checkout had NERO_LAB_HOST=localhost only in its config/my_settings.conf
        self.settings.write_text("NERO_LAB_HOST=\n")
        self.station("nero-lab", "ROBOT=nero\nHOST=${NERO_LAB_HOST:-}\nDIR=nero-teleop\n")
        own = self.own("NERO_LAB_HOST=localhost       # this PC itself\nTITLE=mine\nHOST=elsewhere\n")
        for bash in (True, False):
            with self.subTest(bash=bash), mock.patch.object(stations.shutil, "which", return_value="/bin/bash" if bash else None):
                (st,) = stations.load(self.settings, self.d / "st", self.d / "none.conf", own)
                self.assertEqual((st.host, st.title, st.problem), ("localhost", "", ""))  # its own TITLE/HOST not the station's

    def test_own_settings_over_the_shared_and_under_the_address_file(self):
        self.station("nero-lab", "ROBOT=nero\nHOST=${NERO_LAB_HOST:-}\nDIR=nero-teleop\n")
        own = self.own("NERO_LAB_HOST=me@10.9.9.9\n")
        (st,) = stations.load(self.settings, self.d / "st", self.d / "none.conf", own)
        self.assertEqual(st.host, "me@10.9.9.9")
        mine = self.d / "my_stations.conf"
        mine.write_text("nero-lab=me@100.1.2.3\n")
        (st,) = stations.load(self.settings, self.d / "st", mine, own)
        self.assertEqual(st.host, "me@100.1.2.3")

    def test_no_own_settings_for_a_session_of_the_station_server(self):
        self.settings.write_text("NERO_LAB_HOST=\n")
        self.station("nero-lab", "ROBOT=nero\nHOST=${NERO_LAB_HOST:-}\nDIR=nero-teleop\n")
        own = self.own("NERO_LAB_HOST=localhost\n")
        with mock.patch.dict(os.environ, {"TELEOP_NO_MY_SETTINGS": "1"}):
            (st,) = stations.load(self.settings, self.d / "st", self.d / "none.conf", own)
        self.assertIn("no address", st.problem)

    def test_a_station_that_cannot_be_used_says_why(self):
        self.station("a", "ROBOT=yam\nHOST=${LAB_HOST:-}\nDIR=x\n")
        self.station("b", "ROBOT=ur5\nHOST=h\nDIR=x\n")
        self.station("c", "ROBOT=yam\nHOST=h\n")
        a, b, c = stations.load(self.settings, self.d / "st", self.d / "none.conf", self.d / "none.conf")
        self.assertIn("no address: add a line a=user@address to config/my_stations.conf", a.problem)
        self.assertIn("ROBOT=ur5 is not one of", b.problem)
        self.assertIn("no DIR", c.problem)
        self.assertIn("NOT USABLE: no address", "\n".join(stations.describe(a, None, "abc")))


class State(unittest.TestCase):
    def test_each_session_is_matched_to_its_robot(self):
        # an editor with a program's name open is no session
        self.assertEqual(stations.sessions_in(PS.splitlines()), [("nero", 20), ("yam", 1), ("xarm6", 6)])
        self.assertEqual(stations.sessions_in(["  10 vim scripts/yam_live.py"]), [])

    def test_two_robots_on_one_pc(self):
        # linux2 serves the xArm6 and the YAM: a YAM session makes the YAM busy, and the xArm6 is told about it
        ps = "--ps--\n      90 python3 -u scripts/yam_live.py --real\n"
        yam = stations.Station("yam-lab", "YAM", "yam", "linux2", "q")
        xarm = stations.Station("xarm-lab", "xArm6", "xarm6", "linux2", "q")
        self.assertIn("BUSY: a session is running for 1 min;", stations.describe(yam, stations.status(yam, True, ps, ""), "a")[-2])
        self.assertIn("free: no session running (its PC is running a session of the YAM, two arms);",
                      stations.describe(xarm, stations.status(xarm, True, ps, ""), "a")[-2])

    def test_what_the_operator_reads(self):
        st = stations.Station("nero-lab", "NERO lab", "nero", "me@h", "nero-teleop")
        same = stations.status(st, True, "5852178 2026-12-17, installed by x\n--ps--\n", "")
        self.assertIn("online, free: no session running; programs the same version as this checkout", stations.describe(st, same, "5852178")[-2])
        busy = stations.status(st, True, "5852178 2026-12-17, installed by x\n--ps--\n" + PS, "")
        self.assertIn("BUSY: a session is running for 20 min", stations.describe(st, busy, "abcdef0")[-2])
        self.assertIn("programs 5852178 2026-12-17, this checkout abcdef0", stations.describe(st, busy, "abcdef0")[-2])
        none = stations.status(st, True, "--ps--\n", "")
        self.assertIn("nothing installed yet", stations.describe(st, none, "abc")[-2])
        off = stations.status(st, False, "", "Connection timed out")
        self.assertIn("OFFLINE: cannot reach me@h (Connection timed out)", stations.describe(st, off, "abc")[-1])

    def test_the_station_pc_itself_is_not_reached_by_ssh(self):
        self.assertTrue(stations.is_local("tirth@localhost"))
        self.assertTrue(stations.is_local("127.0.0.1"))
        self.assertFalse(stations.is_local("tirth@100.82.177.53"))
        ok, out, _ = stations.probe("localhost", "no-such-dir-here")
        self.assertTrue(ok)
        self.assertTrue(out.startswith("--ps--"))

    def test_the_station_server_first_then_ssh(self):
        import station_server

        d = Path(tempfile.mkdtemp())
        (d / "SYNCED_FROM.txt").write_text("4057839 2026-12-18, installed by x\n")
        srv = station_server.serve(station_server.Station("nero-lab", d), ["127.0.0.1"], 0)[0]
        try:
            st = stations.Station("nero-lab", "NERO lab", "nero", "tirth@localhost", str(d), port=srv.server_address[1])
            s = stations.check(st)
            self.assertEqual((s.online, s.installed, s.server), (True, "4057839 2026-12-18, installed by x", f"http://127.0.0.1:{st.port}/"))
            self.assertIn(f"demos to watch and download: http://127.0.0.1:{st.port}/", stations.describe(st, s, "4057839")[-1])
        finally:
            srv.shutdown()
            srv.server_close()
        s = stations.check(st)  # nothing answers on that port now: read over ssh (here: this PC, no ssh needed)
        self.assertEqual((s.online, s.server), (True, ""))
        self.assertIn("read over ssh", stations.describe(st, s, "4057839")[-1])

    def test_the_committed_stations_are_valid(self):
        # their addresses come from the operator's settings: only the robot and the copy are checked here
        for st in stations.load():
            self.assertIn(st.robot, stations.ROBOTS, st.name)
            self.assertTrue(st.title, st.name)


if __name__ == "__main__":
    unittest.main()


class ServerAddress(unittest.TestCase):
    """TELEOP_SERVER_URL reaches a station's server another way, e.g. through an ssh tunnel (issue #94)"""

    def test_the_override(self):
        st = stations.Station("nero-lab", "NERO", "nero", "lab@100.1.2.3", "nero-teleop", port=8800)
        with mock.patch.dict(os.environ, {"TELEOP_SERVER_URL": ""}):
            self.assertEqual(stations.server_url(st), "http://100.1.2.3:8800/")
        with mock.patch.dict(os.environ, {"TELEOP_SERVER_URL": "http://127.0.0.1:18800"}):
            self.assertEqual(stations.server_url(st), "http://127.0.0.1:18800/")
        for odd in ("127.0.0.1:18800", "file:///etc/passwd", "http://x/path?q", "javascript:alert(1)"):
            with mock.patch.dict(os.environ, {"TELEOP_SERVER_URL": odd}):
                self.assertEqual(stations.server_url(st), "http://100.1.2.3:8800/", odd)
