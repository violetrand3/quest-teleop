"""scripts/episode_timed_video.py: every camera's video of a demo on the demo's own timeline (issue #40)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import episode_timed_video as tv  # noqa: E402

S = 1_000_000_000
T0 = 5_000 * S  # the recorder's clock: any starting point


def times(n: int, rate: float = 15.0, start: int = T0, skip=lambda i: False) -> list[tuple[int, int, int]]:
    return [(start + int(i * S / rate), 0, 0) for i in range(n) if not skip(i)]


class Plan(unittest.TestCase):
    def test_every_picture_once_when_none_is_missed(self):
        f = times(60)
        self.assertEqual(tv.plan(f, T0, f[-1][0], 15), list(range(60)))

    def test_a_missed_picture_is_filled_with_the_one_before(self):
        f = times(60, skip=lambda i: i % 10 == 5)  # 6 of 60 missed: the old way made a video 0.4 s short
        p = tv.plan(f, T0, T0 + 59 * S // 15, 15)
        self.assertEqual(len(p), 60)
        self.assertEqual(p[4], p[5])  # the gap: the picture before, held
        self.assertNotIn(None, p)

    def test_a_camera_that_stops_is_black_after_a_second(self):
        f = times(30)  # 2 s of pictures in a 4 s demo
        p = tv.plan(f, T0, T0 + 4 * S, 15)
        self.assertEqual(len(p), 61)
        self.assertEqual(p[29], 29)
        self.assertEqual(p[30:45], [29] * 15)  # up to a second (and a step) later: still the last picture
        self.assertTrue(all(x is None for x in p[47:]))  # then black, to the end of the demo

    def test_a_camera_that_starts_late_is_black_until_its_first_picture(self):
        f = times(30, start=T0 + 2 * S)
        p = tv.plan(f, T0, T0 + 4 * S, 15)
        self.assertTrue(all(x is None for x in p[:30]))
        self.assertEqual(p[30], 0)


@unittest.skipIf(shutil.which("ffmpeg") is None, "needs ffmpeg")
class Videos(unittest.TestCase):
    def setUp(self):
        self.e = Path(tempfile.mkdtemp())
        self.ff = shutil.which("ffmpeg")

    def tearDown(self):
        shutil.rmtree(self.e, ignore_errors=True)

    def camera(self, name: str, ts: list[int]) -> None:
        """cam_<name>.mjpeg (bright pictures, 320 x 240) and its picture times"""
        jpg = subprocess.run([self.ff, "-v", "error", "-f", "lavfi", "-i", "color=white:s=320x240", "-frames:v", "1", "-f", "mjpeg", "-"],
                             capture_output=True, check=True).stdout
        with open(self.e / f"cam_{name}.mjpeg", "wb") as m, open(self.e / f"cam_{name}.frames.jsonl", "w") as j:
            for i, t in enumerate(ts):
                j.write(json.dumps({"i": i, "t": t, "off": m.tell(), "len": len(jpg)}) + "\n")
                m.write(jpg)

    def probe(self, f: Path) -> tuple[int, str]:
        r = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries",
                            "stream=nb_read_frames:format_tags=comment", "-of", "json", str(f)], capture_output=True, text=True, check=True)
        d = json.loads(r.stdout)
        return int(d["streams"][0]["nb_read_frames"]), d["format"]["tags"]["comment"]

    def brightness(self, f: Path, at_s: float) -> float:
        px = subprocess.run([self.ff, "-v", "error", "-ss", str(at_s), "-i", str(f), "-frames:v", "1", "-vf", "scale=8:8,format=gray",
                             "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
        return sum(px) / len(px)

    def test_every_camera_lasts_as_long_as_the_demo(self):
        self.camera("fixed", [t for t, _, _ in times(60, skip=lambda i: i % 10 == 5)])  # misses pictures
        self.camera("wrist", [t for t, _, _ in times(60)])
        self.camera("other", [t for t, _, _ in times(30)])  # stops halfway
        for c in ("fixed", "wrist", "other"):
            self.assertEqual(tv.make(self.e, c, 15, self.e / f"view_{c}.mp4", self.ff), 0)
        got = {c: self.probe(self.e / f"view_{c}.mp4") for c in ("fixed", "wrist", "other")}
        self.assertEqual(got, {c: (60, tv.TAG) for c in got})
        self.assertGreater(self.brightness(self.e / "view_other.mp4", 0.5), 200)
        self.assertLess(self.brightness(self.e / "view_other.mp4", 3.8), 30)  # stopped: black, not a frozen picture

    def test_no_picture_times_is_exit_3(self):
        (self.e / "cam_old.mjpeg").write_bytes(b"\xff\xd8")
        self.assertEqual(tv.make(self.e, "old", 15, self.e / "view_old.mp4", self.ff), 3)
        self.assertFalse((self.e / "view_old.mp4").exists())


if __name__ == "__main__":
    unittest.main()
