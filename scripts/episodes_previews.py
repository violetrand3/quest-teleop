#!/usr/bin/env python3
"""Makes a small copy of every demo video, for watching over a slow link: preview_<camera>.mp4 next to each
view_<camera>.mp4, 480 pictures high (854 x 480 from the 1280 x 720 cameras), about 80 kbit/s instead of about
4,500 (2026-12-18, a 41 s demo of the NERO overhead camera: 23 MB -> 0.4 MB; made in under 1 s). The station
server's page plays the preview and offers both for download (scripts/station_server.py).

    python3 scripts/episodes_previews.py <session folder | episodes folder> ...

A preview newer than its video is kept; one that fails leaves nothing behind. Runs at the lowest priority (a session
may be recording on the same PC). scripts/ops/episodes_videos.sh runs it at the end of every recording session;
run it by hand on the lab PC's episodes folder for sessions recorded before 2026-12-19.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

VIEW = re.compile(r"^view_([A-Za-z0-9_]{1,60})\.mp4$")
HEIGHT = 480
CRF = 26  # x264 quality: 23 is its default, higher is smaller (26 keeps the tubes' edges and labels readable at 480)


def previews_needed(root: Path) -> list[Path]:
    """every view_*.mp4 under root (a session or the episodes folder) whose preview is missing or older"""
    out = []
    for v in sorted(root.glob("**/episode_[0-9][0-9][0-9][0-9]/view_*.mp4")):
        m = VIEW.match(v.name)
        if not m:
            continue
        p = v.with_name(f"preview_{m.group(1)}.mp4")
        if not (p.exists() and p.stat().st_mtime >= v.stat().st_mtime):
            out.append(v)
    return out


def make(view: Path, ffmpeg: str) -> bool:
    cam = VIEW.match(view.name).group(1)
    out = view.with_name(f"preview_{cam}.mp4")
    tmp = view.with_name(f".preview_{cam}.mp4.part")
    r = subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-y", "-i", str(view), "-vf", f"scale=-2:'min({HEIGHT},ih)'",
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", str(CRF), "-pix_fmt", "yuv420p", "-an",
                        "-movflags", "+faststart", "-threads", "4", "-f", "mp4", str(tmp)], capture_output=True, text=True)
    if r.returncode != 0 or not tmp.exists() or tmp.stat().st_size == 0:
        tmp.unlink(missing_ok=True)
        print(f"{out}: FAILED ({r.stderr.strip()[:200]})")
        return False
    tmp.replace(out)
    print(f"{out}: {out.stat().st_size / 1e6:.1f} MB (the video: {view.stat().st_size / 1e6:.1f} MB)")
    return True


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if not args:
        print(__doc__)
        return 2
    ff = shutil.which("ffmpeg")
    if ff is None:
        print("ffmpeg is not on this PC: no previews made")
        return 1
    try:
        os.nice(19)
    except OSError:
        pass
    todo = [v for a in args for v in previews_needed(Path(a))]
    bad = sum(not make(v, ff) for v in todo)
    print(f"previews: {len(todo) - bad} made" + (f", {bad} FAILED" if bad else "") + (" (all were there already)" if not todo else ""))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
