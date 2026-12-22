#!/usr/bin/env python3
"""Makes one camera's video of a demo on the demo's own timeline: view_<camera>.mp4 from cam_<camera>.mjpeg, picture by
picture at the time each one was taken (cam_<camera>.frames.jsonl), so every camera's video of a demo lasts as long as
the demo and shows each moment at the same time as the others (issue #40).

Until 2026-12-22 the pictures were put one after the other at a fixed rate: a camera that missed pictures made a
shorter video that ran ahead of the others (the NERO overhead camera, 7-11 Dec, at 14.88 pictures a second: 2.3 s short
in 5 minutes; a wrist camera that stopped mid-demo: up to 15 s short, and the rest squeezed together).

    python3 scripts/episode_timed_video.py <episode folder> <camera> <rate> <output.mp4>

The timeline runs from the first picture of any camera of the demo to the last one, at <rate> pictures a second. At
each step the video shows the camera's latest picture; while the camera gave none for more than GAP_S (it had not
started, or it stopped), a black picture instead of a frozen one. Exit 3: the demo has no picture times (recordings
from before the times were kept): scripts/ops/episodes_videos.sh then makes the video the old way.
The video carries the comment TAG, so a video made before this one is recognised and made again.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

TAG = "timed-v1"  # in the video's comment: made on the demo's timeline
GAP_S = 1.0  # longer without a picture: black, not the last picture held


def frame_times(ep: Path, cam: str) -> list[tuple[int, int, int]] | None:
    """[(t_ns, off, len)] of the camera's pictures in time order; None without picture times"""
    f = ep / f"cam_{cam}.frames.jsonl"
    if not f.is_file():
        return None
    out = []
    for line in f.read_text().splitlines():
        try:
            r = json.loads(line)
            out.append((int(r["t"]), int(r["off"]), int(r["len"])))
        except (ValueError, KeyError, TypeError):
            continue  # a line cut short when the recording stopped
    out.sort()
    return out or None


def timeline(ep: Path) -> tuple[int, int] | None:
    """(first, last) picture time in ns over every camera of the demo"""
    ends = [ft for c in ep.glob("cam_*.frames.jsonl") if (ft := frame_times(ep, c.name[4:-len(".frames.jsonl")]))]
    if not ends:
        return None
    return min(f[0][0] for f in ends), max(f[-1][0] for f in ends)


def plan(frames: list[tuple[int, int, int]], t0: int, t1: int, rate: float) -> list[int | None]:
    """for each step of the timeline, the index of the picture to show, or None for black"""
    step = 1e9 / rate
    n = int((t1 - t0) / step + 0.5) + 1  # the last picture included (a time a few ns short of a step)
    out: list[int | None] = []
    j = -1
    for k in range(n):
        t = t0 + k * step + step / 2  # a picture taken up to half a step later still belongs to this step
        while j + 1 < len(frames) and frames[j + 1][0] <= t:
            j += 1
        out.append(j if j >= 0 and t - frames[j][0] <= GAP_S * 1e9 + step else None)
    return out


def jpeg_size(data: bytes) -> tuple[int, int]:
    """(width, height) from a JPEG's start-of-frame marker"""
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            i += 1
            continue
        m = data[i + 1]
        if 0xC0 <= m <= 0xCF and m not in (0xC4, 0xC8, 0xCC):
            return int.from_bytes(data[i + 7:i + 9], "big"), int.from_bytes(data[i + 5:i + 7], "big")
        i += 2 + int.from_bytes(data[i + 2:i + 4], "big")
    raise ValueError("no picture size in the JPEG")


def black_jpeg(ffmpeg: str, w: int, h: int) -> bytes:
    return subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-f", "lavfi", "-i", f"color=black:s={w}x{h}", "-frames:v", "1",
                           "-f", "mjpeg", "-"], capture_output=True, check=True).stdout


def make(ep: Path, cam: str, rate: float, out: Path, ffmpeg: str = "ffmpeg") -> int:
    frames = frame_times(ep, cam)
    span = timeline(ep)
    if frames is None or span is None:
        return 3
    steps = plan(frames, span[0], span[1], rate)
    with open(ep / f"cam_{cam}.mjpeg", "rb") as raw:
        def picture(i: int) -> bytes:
            raw.seek(frames[i][1])
            return raw.read(frames[i][2])

        black = black_jpeg(ffmpeg, *jpeg_size(picture(0)))
        p = subprocess.Popen([ffmpeg, "-nostdin", "-loglevel", "error", "-y", "-f", "mjpeg", "-framerate", str(rate), "-i", "-",
                              "-c:v", "libx264", "-crf", "20", "-pix_fmt", "yuv420p", "-threads", "4", "-metadata", f"comment={TAG}",
                              "-f", "mp4", str(out)], stdin=subprocess.PIPE)
        assert p.stdin is not None
        try:
            last, data = -2, b""
            for i in steps:
                if i != last:
                    data, last = (black if i is None else picture(i)), i
                p.stdin.write(data)
        except BrokenPipeError:
            pass
        finally:
            p.stdin.close()
    return 0 if p.wait() == 0 else 1


def main(argv: list[str] | None = None) -> int:
    a = sys.argv[1:] if argv is None else argv
    if len(a) != 4:
        print(__doc__)
        return 2
    ff = shutil.which("ffmpeg")
    if ff is None:
        print("ffmpeg is not on this PC")
        return 1
    return make(Path(a[0]), a[1], float(a[2]), Path(a[3]), ff)


if __name__ == "__main__":
    sys.exit(main())
