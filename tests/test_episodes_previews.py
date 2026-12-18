"""scripts/episodes_previews.py: a small copy of each demo video, 480 high, made once."""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import episodes_previews as ep  # noqa: E402


@unittest.skipIf(shutil.which("ffmpeg") is None, "needs ffmpeg")
class Previews(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.e = self.root / "nerorec_20261218-120000" / "episode_0001"
        self.e.mkdir(parents=True)
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=1280x720:rate=15:duration=2", "-c:v", "libx264",
                        "-pix_fmt", "yuv420p", str(self.e / "view_rs_color.mp4")], check=True)
        (self.e / "cam_rs_color.mjpeg").write_bytes(b"raw")  # not a video: left alone

    def size(self, f: Path) -> str:
        return subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                               "-of", "csv=p=0", str(f)], capture_output=True, text=True).stdout.strip()

    def test_made_480_high_once(self):
        self.assertEqual(ep.main([str(self.root)]), 0)  # the episodes folder: every session in it
        p = self.e / "preview_rs_color.mp4"
        self.assertEqual(self.size(p), "854,480")
        self.assertLess(p.stat().st_size, (self.e / "view_rs_color.mp4").stat().st_size)
        self.assertEqual(ep.previews_needed(self.root), [])  # made: not again
        self.assertEqual(sorted(x.name for x in self.e.iterdir()), ["cam_rs_color.mjpeg", "preview_rs_color.mp4", "view_rs_color.mp4"])

    def test_a_video_that_cannot_be_read_leaves_nothing(self):
        (self.e / "view_wrist_left.mp4").write_bytes(b"not a video")
        self.assertEqual(ep.main([str(self.e.parent)]), 1)  # one session folder
        self.assertTrue((self.e / "preview_rs_color.mp4").exists())
        self.assertEqual([x.name for x in self.e.iterdir() if "wrist" in x.name], ["view_wrist_left.mp4"])


if __name__ == "__main__":
    unittest.main()
