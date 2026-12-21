"""scripts/station_server.py: the station's pages, its videos (with seeking) and the session download, on a fake
installed copy (no station PC is contacted)."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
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
        raw = d / "episodes" / "nerorec_20261218-010000" / "episode_0001"
        raw.mkdir(parents=True)
        (raw / "cam_rs_color.mjpeg").write_bytes(b"x")
        (d / "secret.txt").write_text("not for the web")
        (d / "by_operator" / "utsav").mkdir(parents=True)
        (d / "by_operator" / "utsav" / "nerorec_20261217-211557").symlink_to("../../episodes/nerorec_20261217-211557")
        cls.dir = d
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

    def test_the_page_plays_the_small_copy_and_offers_both(self):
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
        self.assertEqual(self.post("/review/nerorec_20261217-211557/episode_0001", {"verdict": "accepted", "by": "X"},
                                   {"Host": "evil.example.com:8800"})[0], 421)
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

    def test_a_reviewer_accepts_and_rejects_demos(self):
        self.addCleanup(lambda: (self.dir / "reviews" / "nerorec_20261217-211557.json").unlink(missing_ok=True))
        s, e = "nerorec_20261217-211557", "episode_0001"
        code, headers, _ = self.post(f"/review/{s}/{e}", {"verdict": "accepted", "note": "  clean grasp  ", "by": "Harshad"})
        self.assertEqual((code, headers["Location"]), (303, f"/s/{s}/#{e}"))
        self.post(f"/review/{s}/episode_0002", {"verdict": "rejected", "note": "dropped the tube", "by": "Harshad"})
        self.post(f"/review/{s}/{e}", {"verdict": "rejected", "note": "on second look: hit the rack", "by": "Shamir"})  # changed
        r = json.loads(self.get(f"/api/reviews/{s}")[2])
        self.assertEqual((r[e]["verdict"], r[e]["by"], r[e]["note"]), ("rejected", "Shamir", "on second look: hit the rack"))
        self.assertEqual([(h["verdict"], h["by"], h["note"]) for h in r[e]["history"]], [("accepted", "Harshad", "clean grasp")])
        text = self.get(f"/s/{s}/")[2].decode()
        self.assertIn("<span class='verdict rejected'>Rejected</span> by Shamir", text)
        self.assertIn("“dropped the tube”", text)
        self.assertIn("<span class='warn'>2 rejected</span>", self.get("/")[2].decode())
        with zipfile.ZipFile(io.BytesIO(self.get(f"/zip/{s}.zip")[2])) as z:
            self.assertEqual(json.loads(z.read(f"{s}/reviews.json"))[e]["verdict"], "rejected")
        self.assertEqual(sorted(p.name for p in (self.dir / "episodes" / s / e).iterdir()),
                         ["meta.json", "preview_rs_color.mp4", "view_rs_color.mp4"])  # the recording is untouched

    def test_a_review_that_is_refused(self):
        self.addCleanup(lambda: (self.dir / "reviews" / "nerorec_20261217-211557.json").unlink(missing_ok=True))
        s = "nerorec_20261217-211557"
        self.assertEqual(self.post(f"/review/{s}/episode_0001", {"verdict": "accepted", "by": ""})[0], 400)  # no name
        self.assertEqual(self.post(f"/review/{s}/episode_0001", {"verdict": "maybe", "by": "Harshad"})[0], 400)
        self.assertEqual(self.post(f"/review/{s}/episode_0009", {"verdict": "accepted", "by": "Harshad"})[0], 404)  # no such demo
        self.assertEqual(self.post(f"/review/{s}/..", {"verdict": "accepted", "by": "Harshad"})[0], 404)
        self.assertEqual(self.post(f"/review/{s}/episode_0001", {"verdict": "accepted", "by": "Harshad"},
                                   {"Origin": "http://evil.example"})[0], 403)  # from another site's page
        self.assertEqual(self.post(f"/review/{s}/episode_0001", {"verdict": "accepted", "by": "Harshad", "note": "x" * 5000})[0], 413)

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


if __name__ == "__main__":
    unittest.main()
