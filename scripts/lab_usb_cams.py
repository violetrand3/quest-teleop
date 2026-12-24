#!/usr/bin/env python3
"""USB cameras on the lab host as loopback MJPEG streams, on demand (standard library + ffmpeg).

Why: the ZED 2i gives both its eyes side by side in one picture (2560x720), which the lab's camera wall does not
publish (it shows the left eye only). This serves that picture, for the 3D view in the headset (YAM_STEREO=zed;
docs/yam_teleop.md). The camera relay (lab_cam_relay.py) takes it from here like any other loopback stream.

On demand: a camera is opened only while somebody is watching its stream and is let go GRACE_S after the last one
leaves, so other programs can use it the rest of the time. If another program holds the camera, the stream stays
empty and the camera is tried again every few seconds. Bound to 127.0.0.1 only; no robot or gripper code.
  GET /stream/<name>   multipart MJPEG (each part with Content-Length)
  GET /stats           JSON counters

Two ways to read a camera (--capture; the NERO station's setting NERO_CAM_CAPTURE):
  ffmpeg  (the default) ffmpeg decodes each camera's pictures and encodes them again. The NERO wrist pictures then
          arrive about 0.8 s after they were taken (measured 2026-12-24); every recording before was made so.
  direct  a camera that gives MJPEG at the size served is read straight from the kernel (V4L2, a few memory-mapped
          buffers, always the newest picture). Each picture passed on is decoded and encoded again with OpenCV, in
          one thread, at --direct-quality (the camera's own JPEGs were 260 KB, 4.4 times today's 59 KB; at 50
          they are about 60 KB, ~7 ms each); only the pictures passed on, the newest each time, never a queue;
          one that cannot be decoded is skipped and counted (/stats: decode_failed). Each part
          then also carries X-Capture-Ns, the original picture's: when this PC received the picture (the kernel's timestamp, as the picture
          began to come in over USB), on this PC's monotonic clock, the recorder's. It does not include the exposure
          nor the camera's own processing before it sends the picture. Other cameras (another format, or a smaller
          size served) still go through ffmpeg, with no such time.
The stream's X-Camera-Version header says which (VERSION_DIRECT, VERSION_FFMPEG), so recordings can tell them apart.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import mmap
import os
import re
import select
import socket
import struct
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

GRACE_S = 3.0
RETRY_S = 3.0
STALL_S = 5.0  # a camera read directly that sends nothing for this long is let go and tried again
SOI, EOI = b"\xff\xd8", b"\xff\xd9"
VERSION_DIRECT = "lab_usb_cams/v4l2-direct-2"  # read from the kernel, with its capture time, encoded again by OpenCV
# (v4l2-direct-1, the camera's own JPEGs passed on as they were, was only ever run in a test, 2026-12-25)
LAG_KEEP = 150  # the last this many pictures served: /stats lag_ms, from the capture time to being served
VERSION_FFMPEG = "lab_usb_cams/ffmpeg-1"  # through ffmpeg (how every camera was read before 2026-12-24)


def split_jpegs(buf: bytes) -> tuple[list[bytes], bytes]:
    """The whole JPEG pictures at the start of ffmpeg's output so far, and what is left over."""
    out = []
    while True:
        a = buf.find(SOI)
        b = buf.find(EOI, a + 2) if a >= 0 else -1
        if a < 0 or b < 0:
            return out, (buf[a:] if a >= 0 else b"")
        out.append(buf[a : b + 2])
        buf = buf[b + 2 :]


def ffmpeg_cmd(dev: str, size: str, fps: int, fmt: str, out_width: int, quality: int, out_fps: int) -> list[str]:
    return ["ffmpeg", "-v", "error", "-nostdin", "-f", "v4l2", "-input_format", fmt, "-video_size", size, "-framerate", str(fps),
            "-i", dev, "-vf", f"fps={min(fps, out_fps)},scale={out_width}:-2", "-q:v", str(quality), "-f", "mjpeg", "-"]  # fmt: skip


# Camera settings that can be fixed at every start (--ctrl): their V4L2 numbers. A webcam forgets them when it loses
# power, and its own automatic focus and frame rate disturb a camera on a moving wrist (2026-11-30: the right wrist's
# C920 refocused all the time, and in a dim room slowed its pictures down to lengthen the exposure).
CTRLS = {"exposure_auto": 0x9A0901, "exposure_absolute": 0x9A0902, "exposure_auto_priority": 0x9A0903,
         "focus_absolute": 0x9A090A, "focus_auto": 0x9A090C,
         # the NERO lab's wrist units (AR0144, global shutter): under lights on 50 Hz mains a picture exposed for a time
         # that is not a whole number of the lights' 10 ms flicker comes out brighter or darker than the one before, so
         # the view flickers (2026-12-07). power_line_frequency 1 = 50 Hz keeps the automatic exposure to such times
         # (RoboCore's camera helper sets the same; python/dev/uvc_stereo.py set_controls)
         "power_line_frequency": 0x980918, "backlight_compensation": 0x98091C, "gain": 0x980913,
         # the camera's own brightness (-64..64 on the AR0144 units): shifts the picture, the automatic exposure stays on
         "brightness": 0x980900,
         "white_balance_automatic": 0x98090C, "white_balance_temperature": 0x98091A}  # fmt: skip


def parse_ctrl(item: str) -> tuple[str, list[tuple[str, int]]]:
    """name=<setting>:<value>[,<setting>:<value>...], in the order they are to be set, e.g.
    right_wrist=exposure_auto_priority:0,focus_auto:0,focus_absolute:70"""
    m = re.fullmatch(r"([a-z0-9_]+)=((?:[a-z_]+:-?\d+)(?:,[a-z_]+:-?\d+)*)", item)
    if not m or any(p.split(":")[0] not in CTRLS for p in m.group(2).split(",")):
        raise ValueError(f"setting {item!r}: expected name=<setting>:<value>,... with settings from {sorted(CTRLS)}")
    return m.group(1), [(p.split(":")[0], int(p.split(":")[1])) for p in m.group(2).split(",")]


def set_ctrls(dev: str, ctrls: list[tuple[str, int]]) -> str:
    """Sets them on the camera (VIDIOC_S_CTRL; ffmpeg may hold the camera meanwhile). Returns what did not work, or ''."""
    import fcntl
    import struct

    bad = []
    try:
        fd = os.open(dev, os.O_RDWR)
    except OSError as e:
        return f"settings not applied: {e}"
    try:
        for name, value in ctrls:
            try:
                fcntl.ioctl(fd, 0xC008561C, struct.pack("Ii", CTRLS[name], value))
            except OSError as e:
                bad.append(f"{name}={value}: {e.strerror}")
    finally:
        os.close(fd)
    return "; ".join(bad)


# -- V4L2, read directly (64-bit Linux; linux/videodev2.h) -------------------------------------------------------


def _ioc(direction: int, nr: int, size: int) -> int:
    return (direction << 30) | (size << 16) | (ord("V") << 8) | nr


FMT = struct.Struct("@I4x12I152x")  # struct v4l2_format, its pix part: 208 bytes
PARM = struct.Struct("@I6I4I160x")  # struct v4l2_streamparm, its capture part: 204 bytes
REQBUFS = struct.Struct("@IIIIB3x")  # struct v4l2_requestbuffers: 20 bytes
BUF = struct.Struct("@IIIIIqq16sIIQIIi4x")  # struct v4l2_buffer: 88 bytes
VIDIOC_S_FMT, VIDIOC_S_PARM = _ioc(3, 5, FMT.size), _ioc(3, 22, PARM.size)
VIDIOC_REQBUFS, VIDIOC_QUERYBUF = _ioc(3, 8, REQBUFS.size), _ioc(3, 9, BUF.size)
VIDIOC_QBUF, VIDIOC_DQBUF = _ioc(3, 15, BUF.size), _ioc(3, 17, BUF.size)
VIDIOC_STREAMON, VIDIOC_STREAMOFF = _ioc(1, 18, 4), _ioc(1, 19, 4)
CAPTURE, MMAP = 1, 1  # V4L2_BUF_TYPE_VIDEO_CAPTURE, V4L2_MEMORY_MMAP
MJPG = int.from_bytes(b"MJPG", "little")
FLAG_ERROR, TS_MASK, TS_MONOTONIC = 0x40, 0xE000, 0x2000


class V4l2:
    """One MJPEG camera read from the kernel: a few memory-mapped buffers, and newest() hands out the newest picture
    that has come in, giving the older ones straight back to the camera (so nothing waits in a queue)."""

    def __init__(self, dev: str, width: int, height: int, fps: int, buffers: int = 4, ioctl=fcntl.ioctl):  # noqa: ANN001
        self.ioctl, self.maps = ioctl, []
        self.fd = os.open(dev, os.O_RDWR | os.O_NONBLOCK)
        try:
            f = self._call(VIDIOC_S_FMT, FMT.pack(CAPTURE, width, height, MJPG, 0, 0, 0, 0, 0, 0, 0, 0, 0), FMT)
            if f[1:4] != (width, height, MJPG):
                raise ValueError(f"the camera gives {f[1]}x{f[2]} {f[3].to_bytes(4, 'little').decode('latin-1')}, not {width}x{height} MJPG")
            self._call(VIDIOC_S_PARM, PARM.pack(CAPTURE, 0, 0, 1, fps, 0, 0, 0, 0, 0, 0), PARM)
            n = self._call(VIDIOC_REQBUFS, REQBUFS.pack(buffers, CAPTURE, MMAP, 0, 0), REQBUFS)[0]
            for i in range(n):
                b = self._call(VIDIOC_QUERYBUF, self._buf(i), BUF)
                self.maps.append(mmap.mmap(self.fd, b[11], mmap.MAP_SHARED, mmap.PROT_READ, offset=b[10] & 0xFFFFFFFF))
                self._call(VIDIOC_QBUF, self._buf(i), BUF)
            self.ioctl(self.fd, VIDIOC_STREAMON, struct.pack("i", CAPTURE))
        except BaseException:
            self.close()
            raise

    @staticmethod
    def _buf(i: int) -> bytes:
        return BUF.pack(i, CAPTURE, 0, 0, 0, 0, 0, b"", 0, MMAP, 0, 0, 0, 0)

    def _call(self, req: int, data: bytes, st: struct.Struct) -> tuple:
        b = bytearray(data)
        self.ioctl(self.fd, req, b, True)
        return st.unpack(b)

    def newest(self, timeout: float) -> tuple[bytes, int | None] | None:
        """(the newest picture's JPEG, when the kernel took it in: monotonic ns), or None when none came in time"""
        if not select.select([self.fd], [], [], timeout)[0]:
            return None
        last = None
        while True:
            try:
                b = self._call(VIDIOC_DQBUF, self._buf(0), BUF)
            except BlockingIOError:
                break
            if last is not None:
                self._call(VIDIOC_QBUF, self._buf(last[0]), BUF)
            last = b
        if last is None:
            return None
        i, used, flags, sec, usec = last[0], last[2], last[3], last[5], last[6]
        data = bytes(self.maps[i][:used])
        self._call(VIDIOC_QBUF, self._buf(i), BUF)
        a, e = data.find(SOI), data.rfind(EOI)  # a camera may pad its buffer after the picture
        if flags & FLAG_ERROR or a != 0 or e < 0:
            return None
        return data[: e + 2], (sec * 1_000_000_000 + usec * 1000) if flags & TS_MASK == TS_MONOTONIC else None

    def close(self) -> None:
        if self.fd is None:
            return
        try:
            self.ioctl(self.fd, VIDIOC_STREAMOFF, struct.pack("i", CAPTURE))
        except OSError:
            pass
        for m in self.maps:
            m.close()
        self.maps = []
        os.close(self.fd)
        self.fd = None


class Camera(threading.Thread):
    """One camera: ffmpeg runs while the stream is watched; only the newest picture is kept."""

    def __init__(self, name: str, cmd: list[str], dev: str = "", ctrls: list[tuple[str, int]] | None = None,
                 direct: tuple[int, int, int, int] | None = None, opener=V4l2, recode=None):  # noqa: ANN001
        """cmd: ffmpeg's command line; direct: (width, height, camera fps, fps served) to read the camera directly instead;
        recode: JPEG -> JPEG or None (make_recoder), for each picture passed on in direct mode (None: as the camera made it)"""
        super().__init__(daemon=True)
        self.name_, self.cmd = name, cmd
        self.dev, self.ctrls, self.ctrl_note = dev, ctrls or [], ""
        self.direct, self.opener, self.recode = direct, opener, recode
        self.decode_failed = 0
        self.lags_ms: list[float] = []  # from the capture time to being served, the last LAG_KEEP pictures
        self.version = VERSION_DIRECT if direct else VERSION_FFMPEG
        self.cv = threading.Condition()
        self.frame: bytes | None = None
        self.cap_ns: int | None = None  # when the kernel took the current frame in (direct only)
        self.seq = 0
        self.clients = 0
        self.last_drop = 0.0
        self.frames = self.starts = self.failures = 0
        self.note = "not opened yet"
        self.start()

    def wanted(self) -> bool:
        with self.cv:
            return self.clients > 0 or time.monotonic() - self.last_drop < GRACE_S

    def acquire(self) -> None:
        with self.cv:
            self.clients += 1
            self.cv.notify_all()

    def release(self) -> None:
        with self.cv:
            self.clients -= 1
            self.last_drop = time.monotonic()

    def next_frame(self, last_seq: int, timeout: float = 2.0) -> tuple[bytes | None, int, int | None]:
        with self.cv:
            if self.seq == last_seq:
                self.cv.wait(timeout=timeout)
            return self.frame, self.seq, self.cap_ns

    def _publish(self, jpeg: bytes, cap_ns: int | None, got: int) -> None:
        if not got and self.ctrls:  # the camera has just started: its fixed settings
            self.ctrl_note = set_ctrls(self.dev, self.ctrls)
            if self.ctrl_note:
                print(f"{self.name_}: {self.ctrl_note}", flush=True)
        self.frames += 1
        self.note = "running"
        if cap_ns is not None:
            self.lags_ms = (self.lags_ms + [(time.monotonic_ns() - cap_ns) / 1e6])[-LAG_KEEP:]
        with self.cv:
            self.frame, self.cap_ns = jpeg, cap_ns
            self.seq += 1
            self.cv.notify_all()

    def run(self) -> None:
        while True:
            with self.cv:
                while self.clients == 0:
                    self.cv.wait(timeout=1.0)
            self.starts += 1
            if self.direct:
                self._run_direct()
                continue
            got = 0
            try:
                p = subprocess.Popen(self.cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            except OSError as e:
                self.note = f"ffmpeg did not start: {e}"
                time.sleep(RETRY_S)
                continue
            err: list[str] = []  # ffmpeg's last messages (read as they come, so a full pipe never stops it)
            threading.Thread(target=lambda: err.extend(line.decode("utf-8", "replace").strip() for line in p.stderr), daemon=True).start()  # type: ignore[union-attr]
            try:
                assert p.stdout is not None
                buf = b""
                fd = p.stdout.fileno()
                while self.wanted():
                    if not select.select([fd], [], [], 0.5)[0]:
                        continue  # nothing arrived: look again whether anybody still watches (a stalled camera is let go too)
                    chunk = os.read(fd, 65536)  # what has arrived (a buffered read() would wait for a full block: several pictures late)
                    if not chunk:
                        break
                    pics, buf = split_jpegs(buf + chunk)
                    if len(buf) > 16_000_000:
                        buf = b""
                    if pics:
                        self._publish(pics[-1], None, got)
                        got += len(pics)
                        self.frames += len(pics) - 1
            finally:
                p.kill()
                p.wait()
                time.sleep(0.05)
            if self.wanted():  # it ended by itself: in use elsewhere, unplugged, a size it does not have
                self.failures += 1
                self.note = ("no picture: " + (err[-1][-160:] if err else "ffmpeg ended")) if not got else "the camera stopped"
                with self.cv:
                    self.frame = None
                time.sleep(RETRY_S)
            else:
                self.note = "idle (nobody watching): the camera is free"

    def _run_direct(self) -> None:
        """reads the camera from the kernel while it is watched; at most `fps served` pictures a second, the newest"""
        width, height, fps, out_fps = self.direct  # type: ignore[misc]
        period, got, last_pub, last_any = 1.0 / max(1, min(fps, out_fps)), 0, None, time.monotonic()
        try:
            cam = self.opener(self.dev, width, height, fps)
        except (OSError, ValueError) as e:  # in use elsewhere, unplugged, a size it does not have
            self.failures += 1
            self.note = f"no picture: {e}"[:200]
            time.sleep(RETRY_S)
            return
        try:
            while self.wanted():
                r = cam.newest(0.5)
                now = time.monotonic()
                if r is None:
                    if now - last_any > STALL_S:
                        break
                    continue
                last_any = now
                jpeg, cap = r
                t = cap / 1e9 if cap is not None else now
                if last_pub is not None and t - last_pub < 0.75 * period:
                    continue  # the camera gives more pictures a second than are served: the next one
                last_pub = t
                if self.recode is not None:
                    jpeg = self.recode(jpeg)  # then the newest again: what came in meanwhile waits in the kernel, the older dropped
                    if jpeg is None:
                        self.decode_failed += 1
                        continue
                self._publish(jpeg, cap, got)
                got += 1
        except OSError as e:
            self.note = f"the camera stopped: {e}"[:200]
        finally:
            cam.close()
            time.sleep(0.05)
        if self.wanted():  # it stopped by itself
            self.failures += 1
            if self.note == "running":
                self.note = "the camera stopped" if got else "no picture"
            with self.cv:
                self.frame = None
            time.sleep(RETRY_S)
        else:
            self.note = "idle (nobody watching): the camera is free"


def direct_stats(c: Camera) -> dict:
    lags = sorted(c.lags_ms)
    lag = {"median": round(lags[len(lags) // 2], 1), "max": round(lags[-1], 1), "n": len(lags)} if lags else None
    return {"decode_failed": c.decode_failed, "lag_ms": lag}


def make_handler(cams: dict[str, Camera]) -> type:
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self) -> None:  # noqa: N802
            p = self.path.split("?")[0]
            if p == "/stats":
                body = json.dumps({k: {"clients": c.clients, "frames": c.frames, "starts": c.starts, "failures": c.failures,
                                       "note": c.note, **({"version": c.version} if getattr(c, "version", None) else {}),
                                       **(direct_stats(c) if getattr(c, "direct", None) else {}), **({"info": c.info} if getattr(c, "info", None) else {})} for k, c in cams.items()}).encode()  # fmt: skip
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif p.startswith("/stream/") and p[8:] in cams:
                c = cams[p[8:]]
                c.acquire()
                try:
                    self.send_response(200)
                    self.send_header("Cache-Control", "no-cache, private")
                    self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=f")
                    if getattr(c, "version", None):
                        self.send_header("X-Camera-Version", c.version)
                    self.end_headers()
                    seq = -1
                    while True:
                        jpeg, new, *more = c.next_frame(seq)  # lab_rgbd.py's streams give no capture time
                        cap = more[0] if more else None
                        if jpeg is None or new == seq:  # nothing to send: has the watcher gone?
                            if select.select([self.connection], [], [], 0)[0] and not self.connection.recv(1, socket.MSG_PEEK):
                                break
                            continue
                        seq = new
                        kind = b"png" if jpeg[:4] == b"\x89PNG" else b"jpeg"  # lab_rgbd.py's rs_depth
                        when = b"X-Capture-Ns: %d\r\n" % cap if cap is not None else b""
                        self.wfile.write(b"--f\r\nContent-Type: image/%s\r\n%sContent-Length: %d\r\n\r\n" % (kind, when, len(jpeg)) + jpeg + b"\r\n")
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                finally:
                    c.release()
                    self.close_connection = True
            else:
                self.send_error(404)

        def log_message(self, *a: Any) -> None:
            pass

    return H


def parse_cam(item: str) -> tuple[str, str, str, int, str, int | None]:
    """name=<device>,<width>x<height>,<fps>,<format>[,<width served>], e.g.
    zed=/dev/v4l/by-id/usb-...-video-index0,2560x720,15,yuyv422,1280"""
    m = re.fullmatch(r"([a-z0-9_]+)=(/dev/(?:v4l/by-(?:id|path)/[A-Za-z0-9_.:+-]+|video\d+)),(\d+x\d+),(\d+),([a-z0-9]+)(?:,(\d+))?", item)
    if not m:
        raise ValueError(f"camera {item!r}: expected name=/dev/v4l/by-id/<camera>,<W>x<H>,<fps>,<format>[,<width served>]")
    return m.group(1), m.group(2), m.group(3), int(m.group(4)), m.group(5), int(m.group(6)) if m.group(6) else None


def make_recoder(quality: int):  # noqa: ANN201
    """-> a function: JPEG bytes -> the picture encoded again at quality (OpenCV, one thread), or None if it cannot be
    decoded. Raises ImportError without OpenCV."""
    import cv2  # noqa: PLC0415  (only direct mode needs it)
    import numpy as np  # noqa: PLC0415

    cv2.setNumThreads(1)
    params = [cv2.IMWRITE_JPEG_QUALITY, int(quality)]

    def recode(jpeg: bytes) -> bytes | None:
        im = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        if im is None:
            return None
        ok, buf = cv2.imencode(".jpg", im, params)
        return buf.tobytes() if ok else None

    return recode


def direct_read(size: str, fps: int, fmt: str, out_width: int, out_fps: int) -> tuple[int, int, int, int] | None:
    """(width, height, camera fps, fps served) when the camera can be read directly: it gives MJPEG at the width served"""
    w, h = (int(x) for x in size.split("x"))
    return (w, h, fps, out_fps) if fmt == "mjpeg" and out_width == w else None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--port", type=int, default=28097, help="loopback port (host is always 127.0.0.1)")
    ap.add_argument("--cam", action="append", default=[], help=parse_cam.__doc__)
    ap.add_argument("--ctrl", action="append", default=[], help=parse_ctrl.__doc__)
    ap.add_argument("--out-width", type=int, default=960, help="width of the pictures served when a camera does not give its own")
    ap.add_argument("--out-fps", type=int, default=15, help="at most this many pictures a second per camera")
    ap.add_argument("--quality", type=int, default=5, help="ffmpeg's JPEG scale: 2 best, 31 worst")
    ap.add_argument("--capture", choices=("direct", "ffmpeg"), default="ffmpeg",
                    help="ffmpeg (default): every camera through ffmpeg, as before 2026-12-24; direct: a camera that gives "
                         "MJPEG at the size served is read from the kernel, with the time this PC received each picture")
    ap.add_argument("--direct-quality", type=int, default=50,
                    help="direct mode: the JPEG quality the pictures are encoded again at (OpenCV, 0-100); 50: about 60 KB "
                         "for the NERO wrist cameras' 2560x720, as through ffmpeg")
    ap.add_argument("--duration", type=float, help="exit after this many seconds")
    args = ap.parse_args(argv)
    try:
        specs = [parse_cam(c) for c in args.cam]
        ctrls = dict(parse_ctrl(c) for c in args.ctrl)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if not specs:
        print("error: no --cam given", file=sys.stderr)
        return 2
    recode = None
    if args.capture == "direct":
        try:
            recode = make_recoder(args.direct_quality)
        except ImportError:
            print("error: --capture direct needs OpenCV (cv2) in this Python", file=sys.stderr)
            return 2
    cams = {n: Camera(n, ffmpeg_cmd(dev, size, fps, fmt, w or args.out_width, args.quality, args.out_fps), dev, ctrls.get(n),
                      direct_read(size, fps, fmt, w or args.out_width, args.out_fps) if args.capture == "direct" else None,
                      recode=recode)
            for n, dev, size, fps, fmt, w in specs}  # fmt: skip
    srv = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(cams))
    srv.daemon_threads = True
    print(f"USB cameras (on demand) on 127.0.0.1:{args.port}: "
          + ", ".join(f"{n} ({'direct' if c.direct else 'ffmpeg'})" for n, c in cams.items())
          + f", at most {args.out_fps} pictures a second each", flush=True)
    if args.duration:
        threading.Timer(args.duration, srv.shutdown).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
