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
    return _ask_real(server, key, kind, out, poll, sleep)[0]


def real(server: str, key: str, session: str, kind: str, out=sys.stdout, poll: float = 2.0, sleep=time.sleep) -> int:
    """the real arms for this operator (issue #119): asks, waits for someone at the rig, then the station's server brings
    the arms to ready and starts the program (issue #117; it takes up to a few minutes). 0 when started."""
    rc, rid = _ask_real(server, key, kind, out, poll, sleep)
    if rc != 0:
        return rc
    print("Starting: the station's server checks the arms and cameras, then BRINGS BOTH ARMS TO READY (up to a few "
          "minutes) ...", file=out, flush=True)
    try:
        code, ans = call(server, key, "POST", f"/api/real/{rid}/start", {"session": session}, timeout=480)
    except KeyboardInterrupt:
        return stop_when_started(server, key, rid, session, out, sleep)
    if code != 200:
        print(f"NOT started: {ans.get('error') or f'the station server answered {code}'}", file=out)
        tail = [ln for ln in str(ans.get("output", "")).splitlines() if ln.strip()][-12:]
        if tail:
            print("  " + "\n  ".join(tail), file=out)
        return 2
    print("Started on the real arms.", file=out, flush=True)
    return 0


def stop_when_started(server: str, key: str, rid: str, session: str, out=sys.stdout, sleep=time.sleep,
                      wait_s: float = 480) -> int:
    """Ctrl-C while the server brings the arms up: the start cannot be taken back half way, so the session is stopped as
    soon as it runs (the lab program brings the arms back to ready and parks them), never left without its operator"""
    print("\nInterrupted while the station's server brings the arms up: it is stopped as soon as it has started "
          "(the arms go back to ready and are parked) ...", file=out, flush=True)
    t_end = time.monotonic() + wait_s
    try:
        while time.monotonic() < t_end:
            code, ans = call(server, key, "GET", f"/api/real/{rid}", timeout=15)
            state = ans.get("state") if code == 200 else ""
            if state == "started":
                if call(server, key, "POST", f"/api/session/{session}/stop", timeout=15)[0] == 200:
                    print("Stopped: the lab program brings the arms back to ready and parks them.", file=out, flush=True)
                    return 3
            elif state in ("failed", "expired", "cancelled", "refused"):
                print("It did not start: nothing to stop.", file=out, flush=True)
                return 3
            sleep(2)
    except KeyboardInterrupt:
        pass
    print("WARNING: could not confirm the session was stopped. The person at the arms must look: scripts/teleop stop "
          "at the station PC.", file=out, flush=True)
    return 2


def _ask_real(server: str, key: str, kind: str, out, poll: float, sleep) -> tuple[int, str]:
    code, ans = call(server, key, "POST", "/api/real", {"kind": kind}, timeout=20)
    if code != 202:
        print(ans.get("error") or f"the station's server answered {code}", file=out)
        return 2, ""
    rid = ans["request"]
    print(f"Asked for the real arms. Waiting for someone at the arms to confirm it at the station PC "
          f"(scripts/teleop rig; up to {ans.get('wait_s', 600) // 60} min; Ctrl-C cancels) ...", file=out, flush=True)
    try:
        while True:
            sleep(poll)
            code, st = call(server, key, "GET", f"/api/real/{rid}", timeout=15)
            state = st.get("state") if code == 200 else None
            if state == "confirmed":
                print(f"CONFIRMED at the rig by {st.get('by')}.", file=out, flush=True)
                return 0, rid
            if state in ("refused", "expired", "cancelled"):
                print({"refused": f"Refused at the rig by {st.get('by')}.", "expired": "Nobody confirmed it in time: not started.",
                       "cancelled": "Cancelled."}[state], file=out, flush=True)
                return 3, rid
    except KeyboardInterrupt:
        call(server, key, "POST", f"/api/real/{rid}/cancel", timeout=15)
        print("\nCancelled: the request for the real arms is withdrawn.", file=out)
        return 3, rid


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--server", required=True, help="the station's server, e.g. http://host:8800/")
    ap.add_argument("--key-file", required=True, type=Path, help="this PC's operator key (scripts/teleop key <station>)")
    ap.add_argument("what", choices=("start", "follow", "running", "enter", "stop", "ask-real", "real"))
    ap.add_argument("session", help="the session's name (ask-real: try or record)")
    ap.add_argument("exercise", nargs="?", default="", help="start: the exercise; real: try or record")
    a = ap.parse_args(argv)
    try:
        key = a.key_file.read_text().strip()
    except OSError as e:
        print(f"no operator key ({e}): scripts/teleop key <station>", file=sys.stderr)
        return 2
    if a.what == "ask-real":
        return ask_real(a.server, key, a.session)
    if a.what == "real":
        if a.exercise not in ("try", "record"):
            print("real <session> try|record", file=sys.stderr)
            return 2
        return real(a.server, key, a.session, a.exercise)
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
