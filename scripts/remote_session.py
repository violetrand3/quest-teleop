#!/usr/bin/env python3
"""The operator's PC's end of a practice session started through the station's server (issues #87, #89), for
scripts/ops/remote_mode.sh: what yam_session.sh does over ssh, done with the operator's key instead.

    remote_session.py --server URL --key-file F start <session> <exercise>   starts it; says why not (exit 2)
    remote_session.py --server URL --key-file F follow <session>             its console, as it is written, until it ends
    remote_session.py --server URL --key-file F running <session>            exit 0 while its program runs
    remote_session.py --server URL --key-file F enter <session>              the Enter key
    remote_session.py --server URL --key-file F stop <session>               Ctrl-C (the program ends the exercise)
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


def call(server: str, key: str, method: str, path: str, body: dict | None = None, timeout: float = 70.0) -> tuple[int, dict]:
    data = json.dumps(body).encode() if body is not None else (b"" if method == "POST" else None)
    req = urllib.request.Request(server.rstrip("/") + path, data=data, method=method,
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except ValueError:
            return e.code, {}
    except (OSError, ValueError) as e:
        return 0, {"error": f"the station's server did not answer ({e})"}


def follow(server: str, key: str, n: str, out=sys.stdout, poll: float = 0.25) -> int:
    """writes the session's console as it grows; returns when its program has ended and all of it is written"""
    k, misses = 0, 0
    while True:
        code, a = call(server, key, "GET", f"/api/session/{n}/console?from={k}", timeout=15)
        if code != 200:
            misses += 1
            if misses > 40:  # about 10 s without an answer
                print(f"(the session's console: {a.get('error', code)})", file=sys.stderr)
                return 1
            time.sleep(poll)
            continue
        misses = 0
        if a.get("text"):
            out.write(a["text"])
            out.flush()
        k = a.get("next", k)
        if not a.get("running") and not a.get("text"):
            return 0
        if not a.get("text"):
            time.sleep(poll)


def ask_real(server: str, key: str, kind: str, out=sys.stdout, poll: float = 2.0, sleep=time.sleep) -> int:
    """asks for the real arms (kind: try | record) and waits until someone at the rig answers (issue #110): 0 when
    confirmed, 3 refused or expired, 2 not allowed or busy. Ctrl-C cancels the request."""
    code, ans = call(server, key, "POST", "/api/real", {"kind": kind}, timeout=20)
    if code != 202:
        print(ans.get("error") or f"the station's server answered {code}", file=out)
        return 2
    rid = ans["request"]
    print(f"Asked for the real arms. Waiting for someone at the arms to confirm it at the station PC "
          f"(scripts/teleop rig; up to {ans.get('wait_s', 600) // 60} min; Ctrl-C cancels) ...", file=out, flush=True)
    try:
        while True:
            sleep(poll)
            code, st = call(server, key, "GET", f"/api/real/{rid}", timeout=15)
            state = st.get("state") if code == 200 else None
            if state == "confirmed":
                print(f"CONFIRMED at the rig by {st.get('by')}. {st.get('next', '')}".rstrip(), file=out, flush=True)
                return 0
            if state in ("refused", "expired", "cancelled"):
                print({"refused": f"Refused at the rig by {st.get('by')}.", "expired": "Nobody confirmed it in time: not started.",
                       "cancelled": "Cancelled."}[state], file=out, flush=True)
                return 3
    except KeyboardInterrupt:
        call(server, key, "POST", f"/api/real/{rid}/cancel", timeout=15)
        print("\nCancelled: the request for the real arms is withdrawn.", file=out)
        return 3


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--server", required=True, help="the station's server, e.g. http://host:8800/")
    ap.add_argument("--key-file", required=True, type=Path, help="this PC's operator key (scripts/teleop key <station>)")
    ap.add_argument("what", choices=("start", "follow", "running", "enter", "stop", "ask-real"))
    ap.add_argument("session", help="the session's name (ask-real: try or record)")
    ap.add_argument("exercise", nargs="?", default="")
    a = ap.parse_args(argv)
    try:
        key = a.key_file.read_text().strip()
    except OSError as e:
        print(f"no operator key ({e}): scripts/teleop key <station>", file=sys.stderr)
        return 2
    if a.what == "ask-real":
        return ask_real(a.server, key, a.session)
    if a.what == "start":
        code, ans = call(a.server, key, "POST", "/api/session", {"exercise": a.exercise, "session": a.session})
        if code != 200:
            print(ans.get("error") or f"the station's server answered {code}")
            return 2
        return 0
    if a.what == "follow":
        return follow(a.server, key, a.session)
    if a.what == "running":
        code, ans = call(a.server, key, "GET", f"/api/session/{a.session}/console?from=0", timeout=15)
        return 0 if code == 200 and ans.get("running") else 1
    code, ans = call(a.server, key, "POST", f"/api/session/{a.session}/{a.what}", timeout=15)
    if code != 200:
        print(ans.get("error") or f"the station's server answered {code}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
