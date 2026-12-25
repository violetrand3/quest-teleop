#!/usr/bin/env python3
"""The lab host's on-demand USB camera server (lab_usb_cams.py): its camera descriptions, how it cuts ffmpeg's output
into pictures, that a camera is opened only while watched, and reading a camera directly from the kernel (V4L2) with
each picture's capture time. Runs anywhere (a stand-in program plays ffmpeg, a stand-in plays the kernel)."""

from __future__ import annotations

import importlib.util
import json
import mmap
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import lab_usb_cams as uc  # noqa: E402

PIC = lambda body: b"\xff\xd8" + body + b"\xff\xd9"  # noqa: E731
# plays ffmpeg: four pictures a little apart, then goes on waiting (as a camera does)
FAKE = [sys.executable, "-u", "-c", "import sys,time\nfor i in range(4):\n sys.stdout.buffer.write(b'\\xff\\xd8pic%d\\xff\\xd9' % i); sys.stdout.buffer.flush(); time.sleep(0.05)\ntime.sleep(60)"]


class PartsTests(unittest.TestCase):
    def test_camera_descriptions(self) -> None:
        self.assertEqual(uc.parse_cam("zed=/dev/v4l/by-id/usb-Technologies__Inc._ZED_2i_OV0001-video-index0,2560x720,15,yuyv422,1280"),
                         ("zed", "/dev/v4l/by-id/usb-Technologies__Inc._ZED_2i_OV0001-video-index0", "2560x720", 15, "yuyv422", 1280))  # fmt: skip
        self.assertEqual(uc.parse_cam("left_wrist=/dev/v4l/by-path/pci-0000:46:00.1-usb-0:2.4.2:1.0-video-index0,1280x720,30,mjpeg")[5], None)
        for bad in ("zed=/etc/passwd,1x1,1,mjpeg", "zed=/dev/v4l/by-id/x;rm,1x1,1,mjpeg", "Zed=/dev/video0,1x1,1,mjpeg", "zed=/dev/video0,1x1,1"):
            with self.assertRaises(ValueError):
                uc.parse_cam(bad)
        cmd = uc.ffmpeg_cmd("/dev/video0", "2560x720", 15, "yuyv422", 1280, 5, 30)
        self.assertIn("fps=15,scale=1280:-2", cmd)  # never more pictures than the camera gives

    def test_fixed_camera_settings(self) -> None:
        self.assertEqual(uc.parse_ctrl("right_wrist=exposure_auto_priority:0,focus_auto:0,focus_absolute:70"),
                         ("right_wrist", [("exposure_auto_priority", 0), ("focus_auto", 0), ("focus_absolute", 70)]))  # in the order given
        for bad in ("right_wrist=zoom:1", "right_wrist=focus_auto", "right_wrist=focus_auto:0;rm", "=focus_auto:0"):
            with self.assertRaises(ValueError):
                uc.parse_ctrl(bad)
        self.assertIn("settings not applied", uc.set_ctrls("/dev/no_such_camera", [("focus_auto", 0)]))  # reported, never raised

    def test_pictures_are_cut_whole(self) -> None:
        a, b, c = PIC(b"one"), PIC(b"two"), PIC(b"three")
        pics, rest = uc.split_jpegs(a + b + c[:4])
        self.assertEqual((pics, rest), ([a, b], c[:4]))
        pics, rest = uc.split_jpegs(rest + c[4:])
        self.assertEqual((pics, rest), ([c], b""))
        self.assertEqual(uc.split_jpegs(b"junk"), ([], b""))


class ServerTests(unittest.TestCase):
    def test_opened_only_while_watched(self) -> None:
        cam = uc.Camera("zed", FAKE)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), uc.make_handler({"zed": cam}))
        srv.daemon_threads = True
        import threading

        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        stats = lambda: json.loads(urllib.request.urlopen(base + "/stats", timeout=5).read())["zed"]  # noqa: E731
        try:
            self.assertEqual(stats()["starts"], 0)  # nobody watching: the camera was never opened
            r = urllib.request.urlopen(base + "/stream/zed", timeout=5)
            got = b""
            while got.count(b"Content-Length") < 2:
                got += r.read1(4096)
            self.assertIn(b"\xff\xd8pic", got)
            self.assertEqual(stats()["starts"], 1)
            r.close()
            end = time.monotonic() + uc.GRACE_S + 6
            while time.monotonic() < end and "idle" not in stats()["note"]:
                time.sleep(0.2)
            self.assertIn("idle", stats()["note"])  # let go after the last watcher left
            self.assertEqual(stats()["clients"], 0)
        finally:
            srv.shutdown()
            srv.server_close()


class FakeKernel:
    """plays the kernel's side of V4L2 for lab_usb_cams.V4l2: the buffers are pages of a file (mapped as a camera's
    are), and arrive() puts a picture into a queued buffer as a camera does"""

    def __init__(self, path: str, gives: bytes = b"MJPG") -> None:
        self.path, self.gives, self.page = path, int.from_bytes(gives, "little"), mmap.PAGESIZE
        self.queued: list[int] = []
        self.ready: list[tuple[int, int, int, int]] = []  # (buffer, bytes used, flags, capture ns)
        self.calls: list[int] = []

    def __call__(self, fd: int, req: int, arg=None, mutate: bool = True) -> int:  # noqa: ANN001
        self.calls.append(req)
        if req == uc.VIDIOC_S_FMT:
            f = list(uc.FMT.unpack(arg))
            f[3] = self.gives
            uc.FMT.pack_into(arg, 0, *f)
        elif req == uc.VIDIOC_REQBUFS:
            f = list(uc.REQBUFS.unpack(arg))
            os.truncate(self.path, f[0] * self.page)
            uc.REQBUFS.pack_into(arg, 0, *f)
        elif req == uc.VIDIOC_QUERYBUF:
            f = list(uc.BUF.unpack(arg))
            f[10], f[11] = f[0] * self.page, self.page
            uc.BUF.pack_into(arg, 0, *f)
        elif req == uc.VIDIOC_QBUF:
            self.queued.append(uc.BUF.unpack(arg)[0])
        elif req == uc.VIDIOC_DQBUF:
            if not self.ready:
                raise BlockingIOError
            i, used, flags, ns = self.ready.pop(0)
            f = list(uc.BUF.unpack(arg))
            f[0], f[2], f[3], f[5], f[6] = i, used, flags, ns // 1_000_000_000, ns % 1_000_000_000 // 1000
            uc.BUF.pack_into(arg, 0, *f)
        return 0

    def arrive(self, data: bytes, ns: int, flags: int = uc.TS_MONOTONIC) -> None:
        i = self.queued.pop(0)
        with open(self.path, "r+b") as f:
            f.seek(i * self.page)
            f.write(data)
        self.ready.append((i, len(data), flags, ns))


class DirectTests(unittest.TestCase):
    def setUp(self) -> None:
        fd, self.path = tempfile.mkstemp()
        os.close(fd)
        self.addCleanup(os.unlink, self.path)

    def test_the_kernel_calls_are_those_of_linux(self) -> None:
        self.assertEqual((uc.FMT.size, uc.PARM.size, uc.REQBUFS.size, uc.BUF.size), (208, 204, 20, 88))
        self.assertEqual([uc.VIDIOC_S_FMT, uc.VIDIOC_S_PARM, uc.VIDIOC_REQBUFS, uc.VIDIOC_QUERYBUF, uc.VIDIOC_QBUF,
                          uc.VIDIOC_DQBUF, uc.VIDIOC_STREAMON, uc.VIDIOC_STREAMOFF],
                         [0xC0D05605, 0xC0CC5616, 0xC0145608, 0xC0585609, 0xC058560F, 0xC0585611, 0x40045612, 0x40045613])

    def test_which_cameras_are_read_directly(self) -> None:
        self.assertEqual(uc.direct_read("2560x720", 30, "mjpeg", 2560, 15), (2560, 720, 30, 15))  # the NERO wrist units
        self.assertIsNone(uc.direct_read("2560x720", 15, "yuyv422", 2560, 15))  # the ZED: ffmpeg converts it
        self.assertIsNone(uc.direct_read("1280x720", 30, "mjpeg", 960, 15))  # served smaller: ffmpeg scales it

    def test_the_newest_picture_with_its_capture_time_and_nothing_left_waiting(self) -> None:
        k = FakeKernel(self.path)
        cam = uc.V4l2(self.path, 2560, 720, 30, ioctl=k)
        try:
            self.assertEqual(sorted(k.queued), [0, 1, 2, 3])
            for n in range(3):  # three came in while nobody looked
                k.arrive(PIC(b"pic%d" % n), 5_000_000_000 + n * 33_333_000)
            jpeg, cap = cam.newest(0.1)
            self.assertEqual((jpeg, cap), (PIC(b"pic2"), 5_066_666_000))
            self.assertEqual(sorted(k.queued), [0, 1, 2, 3])  # the older ones went straight back to the camera
            self.assertIsNone(cam.newest(0))
            k.arrive(PIC(b"padded") + b"\0" * 40, 6_000_000_000)  # a camera may pad its buffer after the picture
            self.assertEqual(cam.newest(0.1)[0], PIC(b"padded"))
            k.arrive(PIC(b"broken"), 7_000_000_000, uc.TS_MONOTONIC | uc.FLAG_ERROR)
            self.assertIsNone(cam.newest(0.1))
            k.arrive(PIC(b"other clock"), 8_000_000_000, 0)
            self.assertEqual(cam.newest(0.1), (PIC(b"other clock"), None))  # not the monotonic clock: no capture time
        finally:
            cam.close()
        self.assertEqual(k.calls[-1], uc.VIDIOC_STREAMOFF)

    def test_a_camera_that_gives_another_format_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            uc.V4l2(self.path, 2560, 720, 30, ioctl=FakeKernel(self.path, gives=b"YUYV"))


class FakeV4l2:
    """a camera read directly: 30 pictures a second, each with its capture time"""

    def __init__(self, dev: str, width: int, height: int, fps: int) -> None:
        self.n, self.closed = 0, False

    def newest(self, timeout: float):  # noqa: ANN201
        time.sleep(1 / 30)
        self.n += 1
        return PIC(b"pic%d" % self.n), time.monotonic_ns() - 2_000_000

    def close(self) -> None:
        self.closed = True


class DirectServerTests(unittest.TestCase):
    def test_served_at_15_a_second_with_capture_times_and_the_version(self) -> None:
        cam = uc.Camera("left_wrist", ["false"], "/dev/null", direct=(2560, 720, 30, 15), opener=FakeV4l2)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), uc.make_handler({"left_wrist": cam}))
        srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            r = urllib.request.urlopen(f"http://127.0.0.1:{srv.server_address[1]}/stream/left_wrist", timeout=5)
            self.assertEqual(r.headers["X-Camera-Version"], uc.VERSION_DIRECT)
            got, t0 = b"", time.monotonic()
            while got.count(b"Content-Length") < 16:
                got += r.read1(4096)
            took = time.monotonic() - t0
            r.close()
            self.assertGreater(took, 0.8)  # 16 pictures at 15 a second, not at the camera's 30
            caps = [int(x.split(b":")[1]) for x in got.split(b"\r\n") if x.startswith(b"X-Capture-Ns:")]
            self.assertGreaterEqual(len(caps), 15)
            self.assertTrue(all(0 < time.monotonic_ns() - c < 5e9 for c in caps))  # this PC's monotonic clock
        finally:
            srv.shutdown()
            srv.server_close()


class FreeRunningV4l2:
    """a camera read directly that runs on its own at 30 a second: newest() gives the newest picture at that moment
    (picture n taken at n/30 s), as V4l2.newest does by draining the kernel's queue"""

    t0 = None

    def __init__(self, dev: str, width: int, height: int, fps: int) -> None:
        FreeRunningV4l2.t0 = FreeRunningV4l2.t0 or time.monotonic_ns()
        self.last = -1

    def newest(self, timeout: float):  # noqa: ANN201
        while True:
            n = (time.monotonic_ns() - self.t0) * 30 // 1_000_000_000
            if n != self.last:
                self.last = n
                return PIC(b"pic%d" % n), self.t0 + n * 1_000_000_000 // 30
            time.sleep(0.003)

    def close(self) -> None:
        pass


class RecodeTests(unittest.TestCase):
    """direct mode encodes each picture passed on again (issue #146, the reviewer's option 1), with a stand-in encoder"""

    def serve(self, recode, n_parts: int = 16, snap=lambda: None):  # noqa: ANN001, ANN201
        cam = uc.Camera("left_wrist", ["false"], "/dev/null", direct=(2560, 720, 30, 15), opener=FreeRunningV4l2, recode=recode)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), uc.make_handler({"left_wrist": cam}))
        srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        try:
            r = urllib.request.urlopen(base + "/stream/left_wrist", timeout=5)
            got, t0 = b"", time.monotonic()
            while got.count(b"Content-Length") < n_parts and time.monotonic() - t0 < 10:
                got += r.read1(4096)
            stats = json.loads(urllib.request.urlopen(base + "/stats", timeout=5).read())["left_wrist"]
            stats["snap"] = snap()
            r.close()
            parts = []  # (capture ns, body)
            for chunk in got.split(b"--f")[1:]:
                head, _, body = chunk.partition(b"\r\n\r\n")
                cap = [int(x.split(b":")[1]) for x in head.split(b"\r\n") if x.startswith(b"X-Capture-Ns:")]
                if cap and body:
                    parts.append((cap[0], body))
            return parts, stats
        finally:
            srv.shutdown()
            srv.server_close()

    def test_only_the_pictures_passed_on_are_encoded_again_and_keep_their_capture_time(self) -> None:
        calls = []

        def recode(jpeg: bytes) -> bytes:
            calls.append(jpeg)
            return PIC(b"again:" + jpeg)

        parts, stats = self.serve(recode, snap=lambda: len(calls))
        self.assertGreaterEqual(len(parts), 15)
        self.assertLessEqual(stats["snap"], stats["frames"] + 1)  # one per picture served (15 a second), not the camera's 30
        for cap, body in parts:
            self.assertIn(b"again:", body)
            n = int(re.search(rb"pic(\d+)", body).group(1))
            self.assertEqual(cap, FreeRunningV4l2.t0 + n * 1_000_000_000 // 30)  # the original picture's capture time
        self.assertEqual(stats["version"], "lab_usb_cams/v4l2-direct-2")
        self.assertEqual(stats["decode_failed"], 0)
        self.assertLess(stats["lag_ms"]["median"], 200)

    def test_a_slow_encoder_skips_to_the_newest_and_never_builds_a_queue(self) -> None:
        def slow(jpeg: bytes) -> bytes:
            time.sleep(0.2)  # 6 camera pictures go by
            return jpeg

        parts, stats = self.serve(slow, n_parts=8)
        nums = [int(re.search(rb"pic(\d+)", b).group(1)) for _, b in parts]
        self.assertTrue(all(b - a >= 5 for a, b in zip(nums, nums[1:])), nums)  # the newest each time
        self.assertLess(stats["lag_ms"]["max"], 350)  # the capture-to-served time does not grow

    def test_a_picture_that_cannot_be_decoded_is_skipped_and_counted(self) -> None:
        k = []

        def flaky(jpeg: bytes) -> bytes | None:
            k.append(1)
            return None if len(k) % 3 == 0 else jpeg

        parts, stats = self.serve(flaky)
        self.assertGreaterEqual(len(parts), 15)
        self.assertGreater(stats["decode_failed"], 0)
        self.assertTrue(all(b.startswith(b"\xff\xd8") for _, b in parts))

    @unittest.skipUnless(importlib.util.find_spec("cv2"), "needs OpenCV")
    def test_the_opencv_encoder(self) -> None:
        import cv2  # noqa: PLC0415
        import numpy as np  # noqa: PLC0415

        ok, jpeg = cv2.imencode(".jpg", np.full((720, 2560, 3), 128, np.uint8), [cv2.IMWRITE_JPEG_QUALITY, 95])
        again = uc.make_recoder(50)(jpeg.tobytes())
        self.assertTrue(again.startswith(b"\xff\xd8") and again.endswith(b"\xff\xd9"))
        self.assertIsNone(uc.make_recoder(50)(b"\xff\xd8 not a picture \xff\xd9"))


class LauncherTests(unittest.TestCase):
    """scripts/teleop starts the wrist cameras' program as the station's NERO_CAM_CAPTURE says (issue #146): its own
    ensure_usb_cams, run here with stand-ins for the commands on the lab PC (nothing is started)"""

    def start_line(self, capture: str | None, running: bool = False, versions_after: int = 0, ours_on_port: bool = True) -> tuple[int, str]:
        """running: a program with the wanted command line runs; versions_after: /stats names a version from this
        call on (1: already the first; 0: never); ours_on_port: the port is free or held by our program"""
        body = re.search(r"^ensure_usb_cams\(\) \{.*?^\}", (ROOT / "scripts" / "teleop").read_text(), re.S | re.M).group(0)
        stub = ("n=0\nlab() { case \"$1\" in\n"
                f"  pgrep*) return {0 if running else 1};;\n"
                f"  *curl*) n=$((n+1)); [ {versions_after} -gt 0 ] && [ $n -ge {versions_after} ] && return 0; echo \"STATS $n\"; return 1;;\n"
                f"  *'ss -ltnp'*) return {0 if ours_on_port else 1};;\n"
                "  esac; printf '%s\\n' \"$1\"; }\n")
        script = (stub + "die() { echo \"DIE $*\"; exit 3; }\n" + body + "\n"
                  "YAM_USB_PORT=28097 YAM_USB_CAMS=left_wrist=/dev/video0,2560x720,30,mjpeg,2560 YAM_CAM_CTRLS= CAM_FPS=15 "
                  "RN=NERO CAM_ENV= CAM_PY=python3 LAB_DIR=x\n" + (f"USB_CAPTURE={capture}\n" if capture is not None else "")
                  + "ensure_usb_cams\necho CONTINUES\n")
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=10)
        return r.returncode, r.stdout

    def test_ffmpeg_unless_the_station_says_direct(self) -> None:
        for capture in (None, "ffmpeg"):
            code, out = self.start_line(capture, versions_after=1)
            self.assertEqual(code, 0, out)
            self.assertIn("scripts/lab_usb_cams.py --port 28097 --cam left_wrist=", out)  # the command line of before
            self.assertNotIn("--capture", out)
        code, out = self.start_line("direct", versions_after=1)
        self.assertIn("scripts/lab_usb_cams.py --port 28097 --capture direct --cam", out)
        code, out = self.start_line("fast")
        self.assertEqual(code, 3)
        self.assertIn("must be ffmpeg or direct", out)

    def test_ours_with_its_version_is_kept(self) -> None:
        code, out = self.start_line("ffmpeg", running=True, versions_after=1)
        self.assertEqual(code, 0, out)
        self.assertNotIn("pkill", out)
        self.assertNotIn("nohup", out)
        self.assertIn("CONTINUES", out)

    def test_an_old_program_with_the_same_command_line_and_no_version_is_restarted_once(self) -> None:
        # as on the station before this change: same command line, no version in /stats (the first check)
        code, out = self.start_line("ffmpeg", running=True, versions_after=2)
        self.assertEqual(code, 0, out)
        self.assertEqual(sum("pkill" in ln for ln in out.splitlines()), 1)
        self.assertEqual(sum("nohup" in ln for ln in out.splitlines()), 1)
        self.assertIn("CONTINUES", out)

    def test_no_gap_on_the_port_and_only_ours_is_stopped(self) -> None:
        code, out = self.start_line("ffmpeg", versions_after=1)
        self.assertEqual(code, 0, out)
        stop, start = [ln for ln in out.splitlines() if "pkill" in ln or "nohup" in ln]
        self.assertIn("pkill -f -- '-u [s]cripts/lab_usb_cams.py --port 28097 '", stop)  # not a copy run from elsewhere
        self.assertIn("|| break", stop)  # waits only until the port is free, then ours starts at once
        self.assertNotIn("sleep 0.5", stop)
        self.assertIn("&& break", start)

    def test_another_program_on_the_port_is_left_alone_and_stops_the_session(self) -> None:
        code, out = self.start_line("ffmpeg", ours_on_port=False)  # e.g. a camera watchdog's copy
        self.assertEqual(code, 3)
        self.assertIn("served by another program", out)
        self.assertNotIn("pkill", out)
        self.assertNotIn("CONTINUES", out)

    def test_a_restart_that_never_gives_a_version_stops_the_session(self) -> None:
        code, out = self.start_line("ffmpeg", running=True, versions_after=0)
        self.assertEqual(code, 3)
        self.assertIn("served by another program", out)
        self.assertNotIn("CONTINUES", out)

    def test_one_session_can_use_direct_without_changing_the_station(self) -> None:  # issue #152
        text = (ROOT / "scripts" / "teleop").read_text()
        i = text.index("  USB_CAPTURE=${NERO_CAM_CAPTURE:-ffmpeg}\n")
        snippet = text[i:text.index("fi\n", i) + 3]
        for env, want in (({}, "ffmpeg"), ({"TELEOP_CAM_CAPTURE": "direct"}, "direct"), ({"TELEOP_CAM_CAPTURE": ""}, "ffmpeg")):
            r = subprocess.run(["bash", "-c", "NERO_CAM_CAPTURE=ffmpeg\n" + snippet + 'echo "USB=$USB_CAPTURE"'], capture_output=True, text=True,
                               timeout=10, env={"PATH": os.environ.get("PATH", ""), **env})  # fmt: skip
            self.assertIn(f"USB={want}", r.stdout, env)
            self.assertEqual("for this session only" in r.stdout, want == "direct")

        self.assertRegex((ROOT / "config" / "stations" / "nero-lab.conf").read_text(), r"(?m)^NERO_CAM_CAPTURE=ffmpeg\b")
        self.assertIn("USB_CAPTURE=${NERO_CAM_CAPTURE:-ffmpeg}", (ROOT / "scripts" / "teleop").read_text())


if __name__ == "__main__":
    unittest.main()
