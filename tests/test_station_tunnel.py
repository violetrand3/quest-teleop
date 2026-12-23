"""The tunnel through the station server (issue #85): an operator's session ports, carried over the server's one port."""
from __future__ import annotations

import json
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_server  # noqa: E402
import station_tunnel  # noqa: E402


def echo_server() -> socket.socket:
    """a stand-in for the session's program: answers each message with "got " + it"""
    ls = socket.socket()
    ls.bind(("127.0.0.1", 0))
    ls.listen(4)

    def run() -> None:
        while True:
            try:
                c, _ = ls.accept()
            except OSError:
                return

            def talk(c=c) -> None:
                with c:
                    while True:
                        d = c.recv(4096)
                        if not d:
                            return
                        c.sendall(b"got " + d)

            threading.Thread(target=talk, daemon=True).start()

    threading.Thread(target=run, daemon=True).start()
    return ls


class Tunnel(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        (self.d / "logs").mkdir()
        ops = station_server.Operators(self.d)
        self.key, self.other = ops.add("utsav"), ops.add("mallory")
        self.echo = echo_server()
        self.addCleanup(self.echo.close)
        self.port = self.echo.getsockname()[1]
        p = mock.patch.object(station_server, "TUNNEL_PORTS", {self.port})
        p.start()
        self.addCleanup(p.stop)
        # the session's program "runs" (issue #87: a finished session's note is removed, so its tunnel no longer opens)
        p = mock.patch.object(station_server.Station, "program_running", return_value=True)
        p.start()
        self.addCleanup(p.stop)
        self.servers = station_server.serve(station_server.Station("nero-lab", self.d), ["127.0.0.1"], 0)
        self.addCleanup(lambda: [(s.shutdown(), s.server_close()) for s in self.servers])
        self.url = f"http://127.0.0.1:{self.servers[0].server_address[1]}/"

    def owner(self, name: str) -> None:
        (self.d / "logs" / "remote_session.json").write_text(json.dumps({"operator": name, "session": "nerosim_1"}))

    def test_refused_without_the_operators_own_session(self):
        with self.assertRaisesRegex(station_tunnel.Refused, "401"):
            station_tunnel.open_tunnel(self.url, self.port, "not-an-operators-key-at-all")
        with self.assertRaisesRegex(station_tunnel.Refused, "no session of utsav"):
            station_tunnel.open_tunnel(self.url, self.port, self.key)  # no session runs through the server
        self.owner("mallory")
        with self.assertRaisesRegex(station_tunnel.Refused, "no session of utsav"):
            station_tunnel.open_tunnel(self.url, self.port, self.key)  # someone else's session
        self.owner("utsav")
        with self.assertRaisesRegex(station_tunnel.Refused, "not one of the session's ports"):
            station_tunnel.open_tunnel(self.url, 22, self.key)  # ssh, or anything else on the station PC

    def test_bytes_go_both_ways_at_once(self):
        self.owner("utsav")
        t = station_tunnel.open_tunnel(self.url, self.port, self.key)
        try:
            for msg in (b"hand 1", b"hand 2"):
                t.sendall(msg)
                self.assertEqual(t.recv(100), b"got " + msg)
        finally:
            t.close()

    def test_the_laptops_end_listens_and_carries_each_connection(self):
        self.owner("utsav")
        free = socket.socket()
        free.bind(("127.0.0.1", 0))
        local = free.getsockname()[1]
        free.close()
        listeners = station_tunnel.serve(self.url, self.key, [(local, self.port)])
        self.addCleanup(lambda: [ls.close() for ls in listeners])
        for _ in range(2):  # a program that connects again (after a reload) gets a new tunnel
            with socket.create_connection(("127.0.0.1", local), timeout=5) as c:
                t0 = time.monotonic()
                c.sendall(b"pose")
                self.assertEqual(c.recv(100), b"got pose")
                self.assertLess(time.monotonic() - t0, 1.0)

    def test_the_key_comes_from_a_file_not_the_command_line(self):
        self.assertEqual(station_tunnel.main(["--server", self.url, "--key-file", str(self.d / "none.key"), "1:2"]), 2)


if __name__ == "__main__":
    unittest.main()
