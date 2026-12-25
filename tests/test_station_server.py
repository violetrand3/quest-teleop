"""scripts/station_server.py: the station's pages, its videos (with seeking) and the session download, on a fake
installed copy (no station PC is contacted)."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from unittest import mock
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_server  # noqa: E402

VIDEO = bytes(range(256)) * 40  # 10240 bytes standing for an mp4


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


class Server(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        d = Path(tempfile.mkdtemp()) / "nero-teleop"
        (d / "config" / "stations").mkdir(parents=True)
        (d / "config" / "stations" / "nero-lab.conf").write_text('TITLE="NERO lab: two NERO arms"\nROBOT=nero   # the profile\nHOST=x\n')
        (d / "SYNCED_FROM.txt").write_text("5852178 2026-12-17, installed by tirth@nero-lab\n")
        s = d / "episodes" / "nerorec_20261217-211557"
        for i, secs in ((1, 41.46), (2, 247.44)):
            e = s / f"episode_000{i}"
            e.mkdir(parents=True)
            (e / "meta.json").write_text(json.dumps({"duration_s": secs, "outcome": "saved", "closed_by": "operator", "problems": []}))
            (e / "view_rs_color.mp4").write_bytes(VIDEO)
        (s / "episode_0001" / "preview_rs_color.mp4").write_bytes(b"small" * 100)  # demo 2 has no small copy yet
        (s / "session.json").write_text(json.dumps({"created_wall": "2026-12-18T06:46:32+0530"}))
        for n, saved in (("nerorec_20261207-104700", 3), ("nerorec_20261208-090000", 0)):  # no demos (issue #156): removed, never saved
            (d / "episodes" / n).mkdir(parents=True)
            (d / "episodes" / n / "session.json").write_text(json.dumps({"created_wall": "2026-12-07T20:17:17+0530"}))
            (d / "episodes" / n / "session_end.json").write_text(json.dumps({"saved": saved}))
        raw = d / "episodes" / "nerorec_20261218-010000" / "episode_0001"
        raw.mkdir(parents=True)
        (raw / "cam_rs_color.mjpeg").write_bytes(b"x")
        (d / "secret.txt").write_text("not for the web")
        (d / "by_operator" / "utsav").mkdir(parents=True)
        (d / "by_operator" / "utsav" / "nerorec_20261217-211557").symlink_to("../../episodes/nerorec_20261217-211557")
        cls.dir = d
        rv = station_server.Reviewers(d)
        cls.keys = {"Harshad": rv.add("Harshad"), "Shamir": rv.add("Shamir")}
        cls.okey = station_server.Operators(d).add("utsav")
        cls.servers = station_server.serve(station_server.Station("nero-lab", d), ["127.0.0.1"], 0)
        cls.base = f"http://127.0.0.1:{cls.servers[0].server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        for s in cls.servers:
            s.shutdown()
            s.server_close()

    def get(self, path, headers=None):
        try:
            with urllib.request.urlopen(urllib.request.Request(self.base + path, headers=headers or {}), timeout=5) as r:
                return r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read()

    def get_raw(self, path, headers=None):
        """GET without following a redirect"""
        try:
            with urllib.request.build_opener(NoRedirect).open(urllib.request.Request(self.base + path, headers=headers or {}), timeout=5) as r:
                return r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read()

    def from_elsewhere(self):
        """as a visitor from another PC (not the station PC itself)"""
        p = mock.patch.object(station_server, "LOCAL", set())
        p.start()
        self.addCleanup(p.stop)

    def test_from_elsewhere_everything_needs_signing_in(self):
        self.from_elsewhere()
        s = "nerorec_20261217-211557"
        code, h, _ = self.get_raw(f"/s/{s}/")
        self.assertEqual((code, h["Location"]), (303, f"/reviewer?next=/s/{s}/"))
        self.assertEqual(self.get_raw("/")[0], 303)
        self.assertEqual(self.get_raw("/log")[0], 303)
        for path in (f"/v/{s}/episode_0001/view_rs_color.mp4", f"/zip/{s}.zip", f"/api/reviews/{s}"):
            self.assertEqual(self.get(path)[0], 401, path)
        self.assertEqual(self.get("/reviewer")[0], 200)  # the sign-in page
        self.assertEqual(self.get("/api/status")[0], 200)  # what scripts/teleop check reads before anyone signs in
        self.assertEqual(self.get("/api/operator", {"Authorization": f"Bearer {self.okey}"})[0], 200)
        self.assertEqual(self.get_raw("/", {"Cookie": f"{station_server.OP_COOKIE}=not-an-operators-key-at-all"})[0], 303)

    def test_an_operator_signs_in_and_sees_the_demos_but_not_the_log(self):
        self.from_elsewhere()
        s = "nerorec_20261217-211557"
        code, h, _ = self.post("/reviewer", {"key": self.okey, "next": f"/s/{s}/"})
        self.assertEqual((code, h["Location"]), (303, f"/s/{s}/"))
        self.assertIn(f"{station_server.OP_COOKIE}={self.okey}", h["Set-Cookie"])
        me = {"Cookie": f"{station_server.OP_COOKIE}={self.okey}"}
        page = self.get(f"/s/{s}/", me)[2].decode()
        self.assertIn("signed in as <b>utsav</b> (operator)", page)
        self.assertNotIn("<button name='verdict'", page)  # operators do not accept or reject
        self.assertEqual(self.get(f"/v/{s}/episode_0001/view_rs_color.mp4", me)[0], 200)
        home = self.get("/", me)[2].decode()
        self.assertIn(s, home)
        self.assertNotIn("reviewer log", home)
        self.assertEqual(self.get("/log", me)[0], 403)
        self.assertEqual(self.post(f"/review/{s}/episode_0001", {"verdict": "accepted"}, me)[0], 403)
        req = urllib.request.Request(self.base + "/reviewer/out", data=b"next=%2F", headers=me, method="POST")
        try:
            urllib.request.build_opener(NoRedirect).open(req, timeout=5)
        except urllib.error.HTTPError as e:
            cookies = " ".join(e.headers.get_all("Set-Cookie") or [])
        self.assertIn(f"{station_server.OP_COOKIE}=;", cookies)
        self.assertIn(f"{station_server.COOKIE}=;", cookies)

    def test_a_reviewer_from_elsewhere_sees_everything(self):
        self.from_elsewhere()
        rv = self.as_("Shamir")
        self.assertEqual(self.get("/log", rv)[0], 200)
        self.assertIn("reviewing as <b>Shamir</b>", self.get("/", rv)[2].decode())

    def test_operators_can_be_kept_to_their_own_demos(self):
        """OPERATORS_SEE_ALL = False (for later): an operator sees only the sessions filed under their name"""
        self.from_elsewhere()
        p = mock.patch.object(station_server, "OPERATORS_SEE_ALL", False)
        p.start()
        self.addCleanup(p.stop)
        mallory = station_server.Operators(self.dir).add("mallory")
        self.addCleanup(lambda: station_server.Operators(self.dir).remove("mallory"))
        s, them = "nerorec_20261217-211557", {"Cookie": f"{station_server.OP_COOKIE}={mallory}"}
        self.assertEqual(self.get(f"/s/{s}/", them)[0], 404)  # utsav's session
        self.assertEqual(self.get(f"/zip/{s}.zip", them)[0], 404)
        self.assertNotIn(s, self.get("/", them)[2].decode())
        mine = {"Cookie": f"{station_server.OP_COOKIE}={self.okey}"}
        self.assertEqual(self.get(f"/s/{s}/", mine)[0], 200)
        self.assertIn(s, self.get("/", mine)[2].decode())

    def test_the_server_says_whose_operator_key_it_is(self):
        code, _, body = self.get("/api/operator", {"Authorization": f"Bearer {self.okey}"})
        self.assertEqual((code, json.loads(body)), (200, {"operator": "utsav"}))
        for h in ({}, {"Authorization": "Bearer not-an-operators-key-at-all"}, {"Authorization": f"Bearer {self.keys['Shamir']}"},
                  {"Authorization": self.okey}):
            self.assertEqual(self.get("/api/operator", h)[0], 401, h)

    def test_the_station_page_lists_its_sessions(self):
        code, _, body = self.get("/")
        text = body.decode()
        self.assertEqual(code, 200)
        self.assertIn("NERO lab: two NERO arms", text)
        self.assertIn("Free:</b> no session running", text)
        self.assertIn("Programs 5852178 2026-12-17", text)
        self.assertIn("href='/s/nerorec_20261217-211557/'", text)
        self.assertIn("<td>2</td><td><span class='muted'>2 to review</span></td><td>4 min 49 s</td><td>20 KB</td>", text)
        self.assertIn("no videos yet", text)  # the session whose videos are not made yet

    def test_sessions_without_demos_are_hidden_until_asked_for(self):  # issue #156
        text = self.get("/")[2].decode()
        self.assertNotIn("nerorec_20261207-104700", text)
        self.assertNotIn("nerorec_20261208-090000", text)
        self.assertIn("2 sessions without demos hidden (1 never saved one and 1 had demos that were removed from this PC (3)). "
                      "<a href='/?empty=1'>Show them</a>", text)
        text = self.get("/?empty=1")[2].decode()
        self.assertIn("href='/s/nerorec_20261207-104700/'", text)
        self.assertIn("demos removed (3)", text)
        self.assertIn("no demos</span>", text)
        self.assertIn("<a href='/'>Hide them</a>", text)
        self.assertIn("href='/s/nerorec_20261217-211557/'", text)  # the others stay

        text = self.get("/s/nerorec_20261217-211557/")[2].decode()
        self.assertIn("src='/v/nerorec_20261217-211557/episode_0001/preview_rs_color.mp4'", text)
        self.assertIn("src='/v/nerorec_20261217-211557/episode_0002/view_rs_color.mp4'", text)  # no small copy: the video
        self.assertIn("download small</a>", text)
        self.assertIn("no small copy yet", text)
        self.assertIn("Download all 1 small copies", text)
        code, _, body = self.get("/v/nerorec_20261217-211557/episode_0001/preview_rs_color.mp4")
        self.assertEqual((code, body), (200, b"small" * 100))
        code, headers, body = self.get("/zip/small/nerorec_20261217-211557.zip")
        self.assertEqual(code, 200)
        with zipfile.ZipFile(io.BytesIO(body)) as z:
            names = z.namelist()
        self.assertIn("nerorec_20261217-211557/episode_0001/preview_rs_color.mp4", names)
        self.assertFalse([n for n in names if "/view_" in n])
        with zipfile.ZipFile(io.BytesIO(self.get("/zip/nerorec_20261217-211557.zip")[2])) as z:
            self.assertFalse([n for n in z.namelist() if "/preview_" in n])  # the full download: videos only

    def post(self, path, fields, headers=None):
        data = urllib.parse.urlencode(fields).encode()
        req = urllib.request.Request(self.base + path, data=data, headers=headers or {}, method="POST")
        opener = urllib.request.build_opener(NoRedirect)
        try:
            with opener.open(req, timeout=5) as r:
                return r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read()

    def test_reached_by_a_foreign_name_it_refuses(self):
        self.assertEqual(self.get("/", {"Host": "evil.example.com"})[0], 421)
        self.assertEqual(self.post("/review/nerorec_20261217-211557/episode_0001", {"verdict": "accepted"},
                                   self.as_("Harshad", {"Host": "evil.example.com:8800"}))[0], 421)
        for ok in ("127.0.0.1:8800", "100.82.177.53:8800", "nero-lab:8800", "nero-lab.tail1234.ts.net", "[::1]:8800"):
            self.assertEqual(self.get("/", {"Host": ok})[0], 200, ok)

    def test_a_bad_length_is_refused_not_waited_for(self):
        import http.client
        host, port = self.base.split("//")[1].split(":")
        for n in ("-5", "abc"):
            c = http.client.HTTPConnection(host, int(port), timeout=5)
            c.putrequest("POST", "/review/nerorec_20261217-211557/episode_0001")
            c.putheader("Content-Length", n)
            c.endheaders()
            self.assertEqual(c.getresponse().status, 400, n)
            c.close()

    def as_(self, name, headers=None):
        return {**(headers or {}), "Cookie": f"other=1; {station_server.COOKIE}={self.keys[name]}"}

    def test_a_reviewer_accepts_and_rejects_demos(self):
        self.addCleanup(lambda: (self.dir / "reviews" / "nerorec_20261217-211557.json").unlink(missing_ok=True))
        self.addCleanup(lambda: (self.dir / "reviewers_log.jsonl").unlink(missing_ok=True))
        s, e = "nerorec_20261217-211557", "episode_0001"
        code, headers, _ = self.post(f"/review/{s}/{e}", {"verdict": "accepted", "note": "  clean grasp  ", "by": "Mallory"},
                                     self.as_("Harshad"))  # a typed name is ignored: the key says who
        self.assertEqual((code, headers["Location"]), (303, f"/s/{s}/#{e}"))
        self.post(f"/review/{s}/episode_0002", {"verdict": "rejected", "note": "dropped the tube"}, self.as_("Harshad"))
        self.post(f"/review/{s}/{e}", {"verdict": "rejected", "note": "on second look: hit the rack"}, self.as_("Shamir"))  # changed
        r = json.loads(self.get(f"/api/reviews/{s}")[2])
        self.assertEqual((r[e]["verdict"], r[e]["by"], r[e]["note"]), ("rejected", "Shamir", "on second look: hit the rack"))
        self.assertEqual([(h["verdict"], h["by"], h["note"]) for h in r[e]["history"]], [("accepted", "Harshad", "clean grasp")])
        text = self.get(f"/s/{s}/")[2].decode()
        self.assertIn("<span class='verdict rejected'>Rejected</span> by Shamir", text)
        self.assertNotIn("<button name='verdict'", text)  # not signed in: the verdicts, no buttons
        self.assertIn("reviewers: sign in to accept or reject", text)
        mine = self.get(f"/s/{s}/", self.as_("Harshad"))[2].decode()
        self.assertIn("<button name='verdict' value='accepted'>Accept</button>", mine)
        self.assertIn("reviewing as <b>Harshad</b>", mine)
        self.assertIn("“dropped the tube”", text)
        self.assertIn("<span class='warn'>2 rejected</span>", self.get("/")[2].decode())
        with zipfile.ZipFile(io.BytesIO(self.get(f"/zip/{s}.zip")[2])) as z:
            self.assertEqual(json.loads(z.read(f"{s}/reviews.json"))[e]["verdict"], "rejected")
        self.assertEqual(sorted(p.name for p in (self.dir / "episodes" / s / e).iterdir()),
                         ["meta.json", "preview_rs_color.mp4", "view_rs_color.mp4"])  # the recording is untouched
        log = self.get("/log")[2].decode()  # every verdict in the reviewer log (issue #73)
        self.assertIn(f"<td>accepted</td><td>{s}/{e}</td><td>Harshad</td><td>the demos page from 127.0.0.1</td>", log)
        self.assertIn(f"<td>rejected</td><td>{s}/{e}</td><td>Shamir</td>", log)
        self.assertIn("<a href='/log'>reviewer log</a>", self.get("/")[2].decode())

    def test_a_review_saved_from_the_page_without_reloading_it(self):
        # issue #142: the page's script posts the same form asking for JSON, and shows the verdict it gets back
        self.addCleanup(lambda: (self.dir / "reviews" / "nerorec_20261217-211557.json").unlink(missing_ok=True))
        self.addCleanup(lambda: (self.dir / "reviewers_log.jsonl").unlink(missing_ok=True))
        s, e = "nerorec_20261217-211557", "episode_0002"
        H = {**self.as_("Harshad"), "Accept": "application/json", "Origin": self.base}
        code, headers, body = self.post(f"/review/{s}/{e}", {"verdict": "rejected", "note": "hit <the> rack"}, H)
        self.assertEqual((code, headers["Content-Type"]), (200, "application/json"))
        shown = json.loads(body)["html"]
        self.assertTrue(shown.startswith("<span class='verdict rejected'>Rejected</span> by Harshad, 20"), shown)
        self.assertTrue(shown.endswith(": “hit &lt;the&gt; rack”"), shown)  # the note escaped
        self.assertIn(shown, self.get(f"/s/{s}/")[2].decode())  # the same as the page shows after a reload
        self.assertEqual(json.loads(self.get(f"/api/reviews/{s}")[2])[e]["verdict"], "rejected")
        # refused as before, whatever it asks for: no key, or another site's page
        self.assertEqual(self.post(f"/review/{s}/{e}", {"verdict": "accepted"}, {"Accept": "application/json"})[0], 403)
        self.assertEqual(self.post(f"/review/{s}/{e}", {"verdict": "accepted"}, {**H, "Origin": "http://evil.example"})[0], 403)
        self.assertEqual(json.loads(self.get(f"/api/reviews/{s}")[2])[e]["verdict"], "rejected")

    def test_a_review_that_is_refused(self):
        self.addCleanup(lambda: (self.dir / "reviews" / "nerorec_20261217-211557.json").unlink(missing_ok=True))
        s = "nerorec_20261217-211557"
        H = self.as_("Harshad")
        self.assertEqual(self.post(f"/review/{s}/episode_0001", {"verdict": "accepted", "by": "Harshad"})[0], 403)  # no key
        self.assertEqual(self.post(f"/review/{s}/episode_0001", {"verdict": "accepted"},
                                   {"Cookie": f"{station_server.COOKIE}=not-a-reviewers-key-at-all"})[0], 403)
        self.assertEqual(self.post(f"/review/{s}/episode_0001", {"verdict": "maybe"}, H)[0], 400)
        self.assertEqual(self.post(f"/review/{s}/episode_0009", {"verdict": "accepted"}, H)[0], 404)  # no such demo
        self.assertEqual(self.post(f"/review/{s}/..", {"verdict": "accepted"}, H)[0], 404)
        self.assertEqual(self.post(f"/review/{s}/episode_0001", {"verdict": "accepted"},
                                   {**H, "Origin": "http://evil.example"})[0], 403)  # from another site's page
        self.assertEqual(self.post(f"/review/{s}/episode_0001", {"verdict": "accepted", "note": "x" * 5000}, H)[0], 413)
        self.assertFalse((self.dir / "reviews" / f"{s}.json").exists())  # nothing was saved

    def test_signing_in_and_out(self):
        s = "nerorec_20261217-211557"
        self.assertIn("<h1>Sign in</h1>", self.get(f"/reviewer?next=/s/{s}/")[2].decode())
        code, _, body = self.post("/reviewer", {"key": "wrong-key-wrong-key-wrong", "next": f"/s/{s}/"})
        self.assertEqual(code, 403)
        self.assertIn("not a reviewer's or an operator's key", body.decode())
        code, h, _ = self.post("/reviewer", {"key": " " + self.keys["Shamir"] + " ", "next": f"/s/{s}/"})
        self.assertEqual((code, h["Location"]), (303, f"/s/{s}/"))
        self.assertIn(f"{station_server.COOKIE}={self.keys['Shamir']}; Path=/", h["Set-Cookie"])
        self.assertIn("HttpOnly; SameSite=Strict", h["Set-Cookie"])
        code, h, _ = self.post("/reviewer", {"key": self.keys["Shamir"], "next": "//evil.example/x"})
        self.assertEqual(h["Location"], "/")  # only to this server's own pages
        code, h, _ = self.post("/reviewer/out", {"next": f"/s/{s}/"}, self.as_("Shamir"))
        self.assertEqual((code, h["Location"]), (303, f"/s/{s}/"))
        self.assertIn("Max-Age=0", h["Set-Cookie"])
        self.assertIn("reviewing as <b>Shamir</b>", self.get("/", self.as_("Shamir"))[2].decode())


    def test_who_recorded_each_session(self):
        text = self.get("/")[2].decode()
        self.assertIn("<td><a href='/o/utsav/'>utsav</a></td>", text)
        self.assertIn("not recorded", text)  # the other session: nobody's name
        self.assertIn("Show: <b>everyone</b> · <a href='/o/utsav/'>utsav</a>", text)
        mine = self.get("/o/utsav/")[2].decode()
        self.assertIn("Recorded sessions by utsav", mine)
        self.assertIn("nerorec_20261217-211557", mine)
        self.assertNotIn("nerorec_20261218-010000", mine)
        self.assertIn("No recorded sessions by harshad yet", self.get("/o/harshad/")[2].decode())
        self.assertEqual(self.get("/o/..%2F/")[0], 404)

    def test_a_session_page_shows_each_demos_videos(self):
        code, _, body = self.get("/s/nerorec_20261217-211557/")
        text = body.decode()
        self.assertEqual(code, 200)
        self.assertEqual(text.count("<video "), 2)
        self.assertIn("src='/v/nerorec_20261217-211557/episode_0002/view_rs_color.mp4'", text)
        self.assertIn("4 min 07 s", text)
        self.assertIn("Download all 2 videos of this session", text)
        # issue #142: no video downloads before its demo comes near; the page's script loads the near ones
        self.assertEqual(text.count("preload='none'"), 2)
        self.assertNotIn("preload='metadata'", text)
        self.assertIn(f"<script>{station_server.SESSION_JS}</script>", text)
        self.assertIn("the raw camera recording is here", self.get("/s/nerorec_20261218-010000/")[2].decode())

    def test_a_video_can_be_watched_from_any_point(self):
        p = "/v/nerorec_20261217-211557/episode_0001/view_rs_color.mp4"
        code, h, body = self.get(p)
        self.assertEqual((code, body, h["Accept-Ranges"]), (200, VIDEO, "bytes"))
        code, h, body = self.get(p, {"Range": "bytes=100-199"})
        self.assertEqual((code, body, h["Content-Range"]), (206, VIDEO[100:200], f"bytes 100-199/{len(VIDEO)}"))
        code, h, body = self.get(p, {"Range": "bytes=10000-"})
        self.assertEqual((code, body), (206, VIDEO[10000:]))
        code, h, body = self.get(p, {"Range": "bytes=-40"})
        self.assertEqual((code, body), (206, VIDEO[-40:]))
        self.assertEqual(self.get(p, {"Range": "bytes=99999-"})[0], 416)
        # issue #142: the browser keeps it a day, so watching it again or after a reload downloads nothing
        self.assertEqual(h["Cache-Control"], "private, max-age=86400")
        self.assertIn("GMT", h["Last-Modified"])

    def test_nothing_outside_the_recorded_videos_is_served(self):
        for p in ("/v/nerorec_20261217-211557/episode_0001/meta.json", "/v/..%2F..%2Fsecret.txt/x/view_a.mp4",
                  "/v/nerorec_20261217-211557/..%2F..%2F/view_rs_color.mp4", "/s/..%2F/", "/s/.hidden/", "/zip/..%2Fepisodes.zip",
                  "/secret.txt", "/v/nerorec_20261217-211557/episode_0009/view_rs_color.mp4"):
            self.assertEqual(self.get(p)[0], 404, p)

    def test_a_whole_session_in_one_download(self):
        code, h, body = self.get("/zip/nerorec_20261217-211557.zip")
        self.assertEqual((code, h["Content-Type"]), (200, "application/zip"))
        z = zipfile.ZipFile(io.BytesIO(body))
        names = sorted(z.namelist())
        self.assertEqual(names, ["nerorec_20261217-211557/episode_0001/meta.json", "nerorec_20261217-211557/episode_0001/view_rs_color.mp4",
                                 "nerorec_20261217-211557/episode_0002/meta.json", "nerorec_20261217-211557/episode_0002/view_rs_color.mp4",
                                 "nerorec_20261217-211557/session.json"])
        self.assertEqual(z.read("nerorec_20261217-211557/episode_0002/view_rs_color.mp4"), VIDEO)
        self.assertIsNone(z.testzip())

    def test_the_state_for_programs(self):
        code, h, body = self.get("/api/status")
        st = json.loads(body)
        self.assertEqual((code, st["station"], st["robot"], st["installed"]), (200, "nero-lab", "nero", "5852178 2026-12-17, installed by tirth@nero-lab"))
        self.assertIsInstance(st["sessions"], list)
        self.assertGreater(st["free_gb"], 0)


class ReviewerList(unittest.TestCase):
    def test_add_replace_remove(self):
        d = Path(tempfile.mkdtemp())
        rv = station_server.Reviewers(d)
        k1 = rv.add("Harshad")
        self.assertEqual(rv.who(k1), "Harshad")
        self.assertNotIn(k1, (d / "reviewers.json").read_text())  # only its hash is kept
        self.assertEqual((d / "reviewers.json").stat().st_mode & 0o777, 0o600)
        k2 = rv.add("Harshad")  # a new key: the old one stops working
        self.assertEqual((rv.who(k1), rv.who(k2)), (None, "Harshad"))
        self.assertTrue(rv.remove("Harshad"))
        self.assertIsNone(rv.who(k2))
        self.assertFalse(rv.remove("Harshad"))
        self.assertIsNone(rv.who(""))

    def test_the_command(self):
        import contextlib
        d = Path(tempfile.mkdtemp())
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(station_server.main(["--dir", str(d), "--add-reviewer", "Shamir"]), 0)
        key = out.getvalue().split("\n\n")[1].strip()
        self.assertEqual(station_server.Reviewers(d).who(key), "Shamir")
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), \
                mock.patch("sys.stdin", io.StringIO(key + "\n")):
            self.assertEqual(station_server.main(["--dir", str(d), "--add-reviewer", "two words"]), 2)
            self.assertEqual(station_server.main(["--dir", str(d), "--remove-reviewer", "Nobody"]), 1)
            self.assertEqual(station_server.main(["--dir", str(d)]), 2)  # serving needs --station

    def run_main(self, d, args, stdin=""):
        import contextlib
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch("sys.stdin", io.StringIO(stdin)):
            code = station_server.main(["--dir", str(d)] + args)
        return code, out.getvalue(), err.getvalue()

    def test_only_a_reviewer_changes_the_list_and_every_change_is_logged(self):
        d = Path(tempfile.mkdtemp())
        code, out, _ = self.run_main(d, ["--add-reviewer", "Shamir"])  # the first one: no one to ask
        self.assertEqual(code, 0)
        key = out.split("\n\n")[1].strip()
        code, _, err = self.run_main(d, ["--add-reviewer", "Mallory"], "not-a-reviewers-key-at-all\n")
        self.assertEqual(code, 3)
        self.assertIn("only a reviewer can add or remove reviewers", err)
        self.assertEqual(self.run_main(d, ["--add-reviewer", "Mallory"], "\n")[0], 3)
        self.assertNotIn("Mallory", station_server.Reviewers(d).all())
        code, out, _ = self.run_main(d, ["--add-reviewer", "Harshad"], key + "\n")
        self.assertEqual(code, 0)
        self.assertEqual(self.run_main(d, ["--remove-reviewer", "Harshad"], key + "\n")[0], 0)
        log = station_server.Reviewers(d).entries()
        self.assertEqual([(e["what"], e["name"], e["by"]) for e in log],
                         [("added", "Shamir", "(the first reviewer: no one to ask)"),
                          ("refused: add without a reviewer's key", "Mallory", ""),
                          ("refused: add without a reviewer's key", "Mallory", ""),
                          ("added", "Harshad", "Shamir"), ("removed", "Harshad", "Shamir")])
        self.assertTrue(all(e["from"] == "on the station PC" for e in log))
        with mock.patch.dict("os.environ", {"SSH_CLIENT": "100.64.0.7 51234 22"}):
            self.run_main(d, ["--add-reviewer", "Harshad"], key + "\n")
        self.assertEqual(station_server.Reviewers(d).entries()[-1]["from"], "over ssh from 100.64.0.7")
        self.assertNotIn(key, (d / "reviewers_log.jsonl").read_text())

    def test_a_list_changed_by_hand_shows_in_the_log(self):
        d = Path(tempfile.mkdtemp())
        rv = station_server.Reviewers(d)
        rv.add("Shamir")
        rv.check()  # a list from before the log: noted once
        self.assertEqual(rv.entries()[-1]["what"], "list found when the log started: Shamir")
        rv.check()
        self.assertEqual(len(rv.entries()), 1)  # nothing new: nothing logged
        all_ = rv.all()
        all_["Mallory"] = {"key_sha256": "0" * 64, "added": "x"}
        (d / "reviewers.json").write_text(json.dumps(all_))  # by hand
        rv.check()
        self.assertIn("LIST CHANGED OUTSIDE THE COMMAND", rv.entries()[-1]["what"])
        self.assertIn("Mallory", rv.entries()[-1]["what"])
        rv.check()
        self.assertEqual(len(rv.entries()), 2)


class Operators(unittest.TestCase):
    """personal operator keys (issue #80): only a reviewer gives them out, every change is logged"""

    def run_main(self, d, args, stdin=""):
        import contextlib
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch("sys.stdin", io.StringIO(stdin)):
            code = station_server.main(["--dir", str(d)] + args)
        return code, out.getvalue(), err.getvalue()

    def test_only_a_reviewer_gives_out_operator_keys(self):
        d = Path(tempfile.mkdtemp())
        self.assertEqual(self.run_main(d, ["--add-operator", "utsav"], "\n")[0], 3)  # no reviewers yet
        rkey = station_server.Reviewers(d).add("Shamir")
        code, _, err = self.run_main(d, ["--add-operator", "utsav"], "not-a-reviewers-key-at-all\n")
        self.assertEqual(code, 3)
        self.assertIn("only a reviewer", err)
        code, out, _ = self.run_main(d, ["--add-operator", "Utsav"], rkey + "\n")
        self.assertEqual(code, 0, out)
        okey = out.split("\n\n")[1].strip()
        ops = station_server.Operators(d)
        self.assertEqual(ops.who(okey), "utsav")  # filed in lower case, as scripts/teleop files names
        self.assertIsNone(station_server.Reviewers(d).who(okey))  # an operator key is not a reviewer key
        self.assertIsNone(ops.who(rkey))
        self.assertNotIn(okey, (d / "operators.json").read_text())
        self.assertEqual((d / "operators.json").stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.run_main(d, ["--add-operator", "two words"], rkey + "\n")[0], 2)
        self.assertIn("utsav (since", self.run_main(d, ["--list-operators"])[1])
        self.assertEqual(self.run_main(d, ["--remove-operator", "utsav"], rkey + "\n")[0], 0)
        self.assertIsNone(ops.who(okey))
        log = [(e["what"], e["name"], e["by"], e.get("kind")) for e in ops.entries()]
        self.assertIn(("refused: add an operator without a reviewer's key", "utsav", "", "operators"), log)
        self.assertIn(("operator added", "utsav", "Shamir", "operators"), log)
        self.assertIn(("operator removed", "utsav", "Shamir", "operators"), log)
        self.assertNotIn(okey, (d / "reviewers_log.jsonl").read_text())

    def test_the_two_lists_are_checked_apart_in_one_log(self):
        d = Path(tempfile.mkdtemp())
        rv, ops = station_server.Reviewers(d), station_server.Operators(d)
        rv.add("Shamir")
        rv.check()
        ops.add("utsav")
        ops.check()  # the operators' list, found when its part of the log starts
        rv.check()
        self.assertEqual([e["what"] for e in rv.entries()],
                         ["list found when the log started: Shamir", "operators: list found when the log started: utsav"])
        (d / "operators.json").write_text(json.dumps({"mallory": {"key_sha256": "0" * 64}}))
        ops.check()
        rv.check()
        self.assertIn("operators: LIST CHANGED OUTSIDE THE COMMAND", rv.entries()[-1]["what"])
        self.assertEqual(len(rv.entries()), 3)


class RecordedBy(unittest.TestCase):
    """a session filed under the wrong person is moved (issue #28)"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        (self.d / "episodes" / "nerorec_1").mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def links(self) -> dict:
        root = self.d / "by_operator"
        return {f"{w.name}/{l.name}": l.resolve() for w in root.iterdir() for l in w.iterdir()} if root.is_dir() else {}

    def test_filed_then_moved_to_the_right_person(self):
        self.assertEqual(station_server.set_operator(self.d, "nerorec_1", "Utsav"), ("", ""))
        target = (self.d / "episodes" / "nerorec_1").resolve()
        self.assertEqual(self.links(), {"utsav/nerorec_1": target})
        self.assertEqual(station_server.set_operator(self.d, "nerorec_1", "shamir"), ("utsav", ""))
        self.assertEqual(self.links(), {"shamir/nerorec_1": target})
        self.assertEqual(station_server.set_operator(self.d, "nerorec_1", "shamir"), ("", ""))  # again: nothing changes
        self.assertEqual(self.links(), {"shamir/nerorec_1": target})
        self.assertTrue((self.d / "episodes" / "nerorec_1").is_dir())  # the session itself is never moved

    def test_refused(self):
        for session, name in (("nerorec_2", "utsav"), ("../episodes", "utsav"), ("nerorec_1", "two words"), ("nerorec_1", "../x"),
                              ("nerorec_1", "")):
            with self.subTest(session=session, name=name):
                self.assertNotEqual(station_server.set_operator(self.d, session, name)[1], "")
        self.assertEqual(self.links(), {})

    def test_the_command(self):
        import contextlib
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            station_server.main(["--dir", str(self.d), "--recorded-by", "nerorec_1", "utsav"])
            self.assertEqual(station_server.main(["--dir", str(self.d), "--recorded-by", "nerorec_1", "Harshad"]), 0)
        self.assertIn("nerorec_1: recorded by harshad (it was filed under utsav).", out.getvalue())
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(station_server.main(["--dir", str(self.d), "--recorded-by", "nope", "harshad"]), 2)


if __name__ == "__main__":
    unittest.main()
