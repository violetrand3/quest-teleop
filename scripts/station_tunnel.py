#!/usr/bin/env python3
"""The laptop's end of a session's tunnel through the station server (issue #85), in place of ssh -L.

    python3 scripts/station_tunnel.py --server http://nero-lab:8800/ --key-file ~/.config/quest-teleop/keys/nero-lab.key \
        18766:28766 18767:28767 18768:28768

Listens on 127.0.0.1:<local> on this PC. Each connection there becomes a connection through the station's server
(GET /tunnel/<remote> with Upgrade: teleop-tunnel and the operator's key) to <remote> on the station PC, bytes both
ways, each small message sent at once. It prints "listening <local>" for each port once it listens, and runs until it
is stopped. The key is read from the file (never from the command line, where other programs could see it).
"""
from __future__ import annotations

import argparse
import json
import socket
import sys
import threading
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from station_server import TUNNEL_UPGRADE, splice  # noqa: E402


class Refused(Exception):
    pass


def open_tunnel(server: str, remote: int, key: str, timeout: float = 10.0) -> socket.socket:
    """a connection through the station's server to `remote` on the station PC, or Refused with its reason"""
    u = urllib.parse.urlsplit(server)
    host, port = u.hostname or "127.0.0.1", u.port or 80
    s = socket.create_connection((host, port), timeout=timeout)
    s.sendall((f"GET /tunnel/{remote} HTTP/1.1\r\nHost: {u.netloc}\r\nConnection: Upgrade\r\nUpgrade: {TUNNEL_UPGRADE}\r\n"
               f"Authorization: Bearer {key}\r\n\r\n").encode())
    head = b""
    while b"\r\n\r\n" not in head:
        chunk = s.recv(4096)
        if not chunk:
            s.close()
            raise Refused("the station's server closed the connection")
        head += chunk
        if len(head) > 65536:
            s.close()
            raise Refused("the station's server sent no answer to the tunnel")
    status, _, rest = head.partition(b"\r\n\r\n")
    code = status.split(b" ", 2)[1:2]
    if code != [b"101"]:
        want = next((int(l.split(b":", 1)[1]) for l in status.split(b"\r\n")[1:] if l.lower().startswith(b"content-length:")), 0)
        try:
            while len(rest) < min(want, 4096):
                chunk = s.recv(4096)
                if not chunk:
                    break
                rest += chunk
        except OSError:
            pass
        s.close()
        try:
            body = str(json.loads(rest).get("error", rest.decode(errors="replace")))
        except (ValueError, AttributeError):
            body = rest.decode(errors="replace").strip()
        raise Refused(f"the station's server refused the tunnel ({status.splitlines()[0].decode(errors='replace')}): {body}")
    if rest:  # bytes from the session's program already: hand them on first
        return _Prefixed(s, rest)
    return s


class _Prefixed:
    """a socket whose first bytes were already read with the answer's headers"""

    def __init__(self, s: socket.socket, first: bytes):
        self._s, self._first = s, first

    def recv(self, n: int) -> bytes:
        if self._first:
            out, self._first = self._first[:n], self._first[n:]
            return out
        return self._s.recv(n)

    def __getattr__(self, name):
        return getattr(self._s, name)


def serve(server: str, key: str, pairs: list[tuple[int, int]], ready=None) -> list[socket.socket]:
    """listens on each local port; returns the listening sockets (closed to stop)"""
    listeners = []
    for local, remote in pairs:
        ls = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        ls.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        ls.bind(("127.0.0.1", local))
        ls.listen(8)
        listeners.append(ls)

        def accept(ls=ls, remote=remote) -> None:
            while True:
                try:
                    c, _ = ls.accept()
                except OSError:
                    return
                threading.Thread(target=one, args=(c, server, key, remote), daemon=True).start()

        threading.Thread(target=accept, daemon=True).start()
        print(f"listening {ls.getsockname()[1]} -> {remote}", flush=True)
    if ready:
        ready()
    return listeners


def one(c: socket.socket, server: str, key: str, remote: int) -> None:
    try:
        t = open_tunnel(server, remote, key)
    except (OSError, Refused) as e:
        print(f"tunnel to {remote}: {e}", file=sys.stderr, flush=True)
        c.close()
        return
    splice(c, t)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--server", required=True, help="the station's server, e.g. http://nero-lab:8800/")
    ap.add_argument("--key-file", required=True, type=Path, help="the operator's key (scripts/teleop key <station>)")
    ap.add_argument("pairs", nargs="+", metavar="LOCAL:REMOTE")
    a = ap.parse_args(argv)
    try:
        key = a.key_file.expanduser().read_text().strip()
    except OSError as e:
        print(f"no operator key: {e} (scripts/teleop key <station>)", file=sys.stderr)
        return 2
    pairs = []
    for p in a.pairs:
        local, _, remote = p.partition(":")
        if not (local.isdigit() and remote.isdigit()):
            print(f"not LOCAL:REMOTE: {p}", file=sys.stderr)
            return 2
        pairs.append((int(local), int(remote)))
    try:
        serve(a.server, key, pairs)
    except OSError as e:
        print(f"cannot listen: {e}", file=sys.stderr)
        return 2
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
