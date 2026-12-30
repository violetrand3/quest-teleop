#!/usr/bin/env python3
"""The headset's status strip, big and full screen, on this PC's own screen (an operator who works with the naked eye,
the headset hung around the neck, reads it from where they stand at the arms).

SHOWS ONLY: it reads the files a session already writes (the lab program's console, the battery note, the headset's
record log) and serves one page; it commands nothing, sends nothing to the lab program and touches no arm.

    python3 scripts/pc_strip.py --name SESSION --console FILE [--battery FILE] [--src-log FILE] [--finishing FILE]
                                [--end FILE] [--level FILE] [--browser-profile DIR] [--port 8795] [--size 100] [--parent PID]

    /        the page (full screen; it asks /api twice a second and keeps showing the last state when the session ends)
    /api     the state as JSON
    /icon.svg  the window's picture

Started by scripts/ops/yam_session.sh when NERO_PC_STRIP=on (config/teleop_session.conf). With --parent it ends a few
seconds after that process (the session) has ended.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import signal
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

STATUS_RE = re.compile(r" (YAM|NERO) (SIMULATION|REAL ARMS)[^|]*\| (.*)$")
HAND_RE = re.compile(r"^(\S+) (\S+)(?: grip=(.*?))?(?: \[(.*)\])?$")
EVENT_RE = re.compile(r"^(episode |EPISODE|X\+Y held|acknowledged:|ENDING:|COULD NOT LOWER|Both arms are)")
SILENT_S = 20.0  # s without a record from the headset (as headset_power.py's LOST_S)
TAIL_BYTES = 400_000
LEVEL_OLD_S = 180.0  # s: a battery level older than this is not shown (headset_power.py reads it once a minute)
# Brave names an --app window after the address without its port; the desktop finds the window's name and picture by it
WINDOW_CLASS = "brave-127.0.0.1__-Default"
ICON = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128">
<rect x="4" y="4" width="120" height="120" rx="26" fill="#15202b"/>
<rect x="20" y="22" width="88" height="30" rx="8" fill="#d22"/><circle cx="37" cy="37" r="8" fill="#fff"/>
<rect x="53" y="33" width="43" height="8" rx="4" fill="#fff"/>
<rect x="20" y="62" width="40" height="44" rx="8" fill="#4d4"/><rect x="68" y="62" width="40" height="44" rx="8" fill="#6af"/>
</svg>
"""


def parse_hand(text: str) -> dict:
    m = HAND_RE.match(text.strip())
    if not m:
        return {"state": "?", "mode": "", "grip": "", "notes": text.strip()}
    return {"state": m.group(1), "mode": m.group(2), "grip": (m.group(3) or "").strip(), "notes": (m.group(4) or "").strip()}


def parse_ep(text: str) -> dict:
    """idle / nocam / rec#N:Ts [ENDS-IN-Xs] / saving#N / error, then saved= disc= ref=."""
    counts = {k: int(v) for k, v in re.findall(r"\b(saved|disc|ref)=(\d+)", text)}
    ep = {"kind": "idle", "n": None, "secs": None, "ends_in": None, **{k: counts.get(k, 0) for k in ("saved", "disc", "ref")}}
    nopic = re.search(r"\bnopic=([\w,]+)", text)
    ep["nopic"] = nopic.group(1).split(",") if nopic else []  # cameras giving no picture: demos are recorded without them
    if m := re.match(r"rec#(\d+):(\d+)s", text):
        ep.update(kind="rec", n=int(m.group(1)), secs=int(m.group(2)))
        if e := re.search(r"ENDS-IN-(\d+)s", text):
            ep["ends_in"] = int(e.group(1))
    elif m := re.match(r"saving#(\d+)", text):
        ep.update(kind="saving", n=int(m.group(1)))
    elif text.startswith(("nocam", "error")):
        ep["kind"] = text.split()[0]
    return ep


def parse_status(line: str) -> dict:
    """The lab program's status line after its robot name: input=... | left: ... | right: ... | ep=..."""
    st = {"input": "", "left": None, "right": None, "ep": None, "twisted": [], "only": ""}
    for part in line.split(" | "):
        part = part.strip()
        if part.endswith(" ARM ONLY") and part.split()[0] in ("LEFT", "RIGHT"):  # a session that leaves an arm out (#185)
            st["only"] = part.split()[0].lower()
        elif part.startswith("ELBOW TWISTED "):  # an arm's elbow twisted (#164)
            st["twisted"] = part[len("ELBOW TWISTED "):].split(",")
        elif part.startswith("input="):
            st["input"] = part[6:]
        elif part.startswith(("left: ", "right: ")):
            side, _, rest = part.partition(": ")
            st[side] = parse_hand(rest)
        elif part.startswith("ep="):
            st["ep"] = parse_ep(part[3:])
    return st


def read_tail(path: Path | None) -> str:
    if path is None or not path.exists():
        return ""
    with path.open("rb") as f:
        f.seek(0, os.SEEK_END)
        f.seek(max(0, f.tell() - TAIL_BYTES))
        return f.read().decode("utf-8", errors="replace")


def read_level(path: Path | None, now: float) -> int | None:
    """The headset's battery in %, as headset_power.py last read it; None: not known, or read too long ago."""
    try:
        d = json.loads(path.read_text()) if path else {}
        level, t = int(d["level"]), float(d["t"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return level if now - t < LEVEL_OLD_S else None


def install_launcher(profile: Path, port: int, share: Path | None = None) -> None:
    """The window's own name and picture on a Linux desktop. Without this entry the desktop does not know the window and
    shows a stand-in gear, which looks like the Settings app. Written only when it is not there yet or has changed."""
    share = share or Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    icon = share / "icons/hicolor/scalable/apps/nero-teleop-strip.svg"
    entry = f"""[Desktop Entry]
Type=Application
Name=Teleop Strip
Comment=The teleop session's status, big on this PC's screen (it only shows)
Exec=brave-browser "--user-data-dir={profile}" --no-first-run --no-default-browser-check --app=http://127.0.0.1:{port}/ --start-maximized
Icon={icon}
Terminal=false
NoDisplay=true
StartupWMClass={WINDOW_CLASS}
"""
    for path, text in ((icon, ICON), (share / "applications/nero-teleop-strip.desktop", entry)):
        if path.exists() and path.read_text() == text:
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".new")
        tmp.write_text(text)
        tmp.replace(path)


class Strip:
    def __init__(self, a: argparse.Namespace):
        self.a = a
        self.events: list[list] = []  # [time first seen (None: before this program), text]
        self.seen = 0  # event lines seen so far
        self.lock = threading.Lock()

    def state(self, now: float | None = None) -> dict:
        now = time.time() if now is None else now
        a = self.a
        text = read_tail(a.console)
        lines = text.splitlines()
        status = None
        for ln in reversed(lines):
            if m := STATUS_RE.search(ln):
                status = parse_status(m.group(3))
                break
        ev = [ln.strip() for ln in lines if EVENT_RE.match(ln.strip())]
        with self.lock:
            if len(ev) > self.seen:
                first = self.seen == 0
                self.events += [[None if first else now, e] for e in ev[self.seen:]]
                self.events = self.events[-8:]
                self.seen = len(ev)
            events = list(self.events)
        end = read_tail(a.end) if a.end else ""
        if '"result"' in end or "COULD NOT LOWER" in end:
            phase = "ended"
        elif (a.finishing and a.finishing.exists()) or any(ln.startswith("ENDING:") for ln in lines):
            phase = "ending"
        elif status is None:
            phase = "starting"
        else:
            phase = "running"
        warnings = []
        bat = a.battery.read_text(errors="replace").strip(" |\n") if a.battery and a.battery.exists() else ""
        if bat:
            warnings.append(bat)
        if phase == "running" and a.src_log and a.src_log.exists():
            age = now - a.src_log.stat().st_mtime
            if age >= SILENT_S:
                warnings.append(f"THE HEADSET HAS SENT NOTHING FOR {age:.0f} s: asleep, cable out, or its page is not started")
        for arm in (status or {}).get("twisted") or []:
            warnings.append(f"{arm.upper()} ARM: ELBOW TWISTED. Turn the gripper back and bring the arm toward ready")
        if status and status["input"] and status["input"] != "CONNECTED":
            warnings.append(f"HEADSET INPUT {status['input']}")
        if status and status["ep"] and status["ep"]["kind"] == "nocam":
            warnings.append("NO CAMERA SENDS A PICTURE: a demo cannot start")
        elif status and status["ep"] and status["ep"].get("nopic"):
            warnings.append(f"NO PICTURE FROM {', '.join(status['ep']['nopic']).upper()}: demos are recorded without it")
        ended = ""
        if phase == "ended":
            ended = ("Both arms are parked at rest and switched off." if '"parked_off": true' in end else
                     "Both arms are at ready and hold there: park them." if '"at_rest": true' in end else
                     "LOOK AT THE ARMS: they were not confirmed at rest.")
        return {"name": a.name, "robot": a.robot, "phase": phase, "status": status, "warnings": warnings,
                "events": events, "ended": ended, "now": now, "size": a.size,
                "headset": read_level(a.level, now)}


PAGE = r"""<!doctype html>
<html><head><meta charset="utf-8"><title>Teleop Strip</title><link rel="icon" type="image/svg+xml" href="/icon.svg">
<style>
:root { --k: 1; }
* { box-sizing: border-box; margin: 0; padding: 0; }
html, body { height: 100%; background: #000; color: #eee; font-family: "DejaVu Sans", Arial, sans-serif; overflow: hidden; }
body { display: flex; flex-direction: column; padding: 1.5vh 2vw; gap: 1.5vh; }
.band { border-radius: 1.2vh; padding: 1vh 2vw; display: flex; align-items: center; justify-content: space-between; }
#rec { font-size: calc(11vh * var(--k)); font-weight: 800; min-height: 20vh; white-space: nowrap; }
#rec.idle { background: #222; color: #aaa; }
#rec.rec { background: #c00; color: #fff; }
#rec.saving { background: #036; color: #fff; }
#rec.nocam, #rec.error { background: #a70; color: #000; }
#rec .ends { font-size: calc(6.5vh * var(--k)); background: #ff0; color: #000; padding: 0 1.5vw; border-radius: 1vh; animation: blink 1s steps(2) infinite; }
#counts { font-size: calc(6.5vh * var(--k)); font-weight: 700; background: #111; flex-wrap: wrap; column-gap: 2vw; }
#counts b { color: #6f6; } #counts i { font-style: normal; color: #f96; }
#right { display: flex; align-items: center; gap: 2.5vw; color: #999; white-space: nowrap; }
#quest { display: flex; align-items: center; gap: 0.8vw; font-size: calc(4.8vh * var(--k)); color: #6f6; }
#quest.low { color: #fc3; } #quest.verylow { color: #f44; } #quest.unknown { color: #777; }
#cell { width: calc(8vh * var(--k)); height: calc(4vh * var(--k)); border: 0.45vh solid currentColor; border-radius: 0.8vh; padding: 0.4vh; }
#fill { height: 100%; width: 0; background: currentColor; border-radius: 0.3vh; }
#clock { font-size: calc(4.8vh * var(--k)); }
#hands { display: flex; gap: 2vw; flex: 1; min-height: 0; }
.hand { flex: 1; background: #111; border-radius: 1.2vh; padding: 1.5vh 1.5vw; overflow: hidden; }
.hand h2 { font-size: calc(4vh * var(--k)); color: #888; font-weight: 600; }
.hand .st { font-size: calc(8vh * var(--k)); font-weight: 800; margin: 0.5vh 0; }
.hand .hint { font-size: calc(3.6vh * var(--k)); color: #fc3; }
.hand .notes { font-size: calc(2.8vh * var(--k)); color: #888; margin-top: 0.8vh; }
.green { color: #4f4; } .grey { color: #999; } .yellow { color: #fc3; } .red { color: #f44; } .blue { color: #6af; }
#only { display: none; background: #fff; color: #000; font-size: calc(6.5vh * var(--k)); font-weight: 900; justify-content: center; }
#warn { display: flex; flex-direction: column; gap: 1vh; }
#warn div { background: #fc3; color: #000; font-size: calc(4.5vh * var(--k)); font-weight: 700; padding: 1vh 2vw; border-radius: 1vh; }
#events { font-size: calc(2.8vh * var(--k)); color: #aaa; display: flex; justify-content: space-between; gap: 2vw; }
#events .new { color: #fff; }
#over { position: fixed; inset: 0; display: none; flex-direction: column; justify-content: center; align-items: center;
        text-align: center; padding: 4vh 4vw; gap: 3vh; }
#over h1 { font-size: calc(16vh * var(--k)); font-weight: 900; }
#over p { font-size: calc(5vh * var(--k)); font-weight: 700; max-width: 90vw; }
#over small { font-size: calc(3vh * var(--k)); opacity: 0.85; max-width: 90vw; }
#over.stop { background: #b00; color: #fff; }
#over.start { background: #024; color: #fff; }
#over.ending { background: #a50; color: #fff; }
#over.ended, #over.none { background: #222; color: #ddd; }
#key { position: fixed; left: 0; right: 0; bottom: 0; display: none; background: #fff; color: #000; text-align: center;
       font-size: calc(5vh * var(--k)); font-weight: 800; padding: 2vh; }
@keyframes blink { 50% { opacity: 0.25; } }
</style></head>
<body>
<div id="rec" class="band idle"><span id="rect">-</span><span id="ends"></span></div>
<div id="counts" class="band"><span>Saved <b id="saved">0</b></span><span>Discarded <i id="disc">0</i></span><span id="right"><span id="quest" class="unknown">Quest <span id="cell"><div id="fill"></div></span><span id="level">?</span></span><span id="clock"></span></span></div>
<div id="only" class="band"></div>
<div id="warn"></div>
<div id="hands">
  <div class="hand"><h2>LEFT HAND</h2><div class="st" id="lst">-</div><div class="hint" id="lhint"></div><div class="notes" id="lnotes"></div></div>
  <div class="hand"><h2>RIGHT HAND</h2><div class="st" id="rst">-</div><div class="hint" id="rhint"></div><div class="notes" id="rnotes"></div></div>
</div>
<div id="events"></div>
<div id="over"><h1 id="oh"></h1><p id="op"></p><small id="os"></small></div>
<div id="key">Ctrl-C works only in the TERMINAL: click it (or Alt+Tab), then Ctrl-C</div>
<script>
const $ = (id) => document.getElementById(id);
const mmss = (s) => Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0");
let last = null/*INIT*/, fails = 0;
function hand(h, p) {
  let st = "-", cls = "grey", hint = "", notes = "";
  if (h) {
    notes = h.notes || "";
    if (h.state === "OFF") { st = "NOT USED"; cls = "grey"; hint = ""; notes = "this arm gets no command in this session"; }
    else if (h.state === "FAULT_LATCHED") { st = "STOPPED"; cls = "red"; }
    else if (h.state === "STALLED") { st = "LINK STALLED"; cls = "yellow"; hint = "let go and grip again"; }
    else if (h.state === "ACTIVE") { st = "MOVING"; cls = "green"; }
    else if (h.state === "ARMED") { st = "READY"; cls = "blue"; hint = "hold the side grip to move"; }
    else if (h.state === "WAIT_RELEASE") { st = "NOT READY"; cls = "grey"; hint = "let go of the side grip (controller seen?)"; }
    else { st = h.state; }
    if (h.grip && h.grip.startsWith("waiting for the trigger")) hint = h.grip;
    if (/held; turn the hand back|outside|blocked/.test(notes)) { hint = notes; notes = ""; }
  }
  $(p + "st").textContent = st; $(p + "st").className = "st " + cls;
  $(p + "hint").textContent = hint; $(p + "notes").textContent = notes;
}
function over(cls, h, p, s) {
  const o = $("over");
  if (!cls) { o.style.display = "none"; return; }
  o.className = cls; o.style.display = "flex"; $("oh").textContent = h; $("op").textContent = p || ""; $("os").textContent = s || "";
}
function show(d) {
  document.documentElement.style.setProperty("--k", (d.size || 100) / 100);
  const st = d.status || {}, ep = st.ep || { kind: "idle", saved: 0, disc: 0 };
  const r = $("rec");
  r.className = "band " + ep.kind;
  $("rect").textContent = ep.kind === "rec" ? "● REC #" + ep.n + "   " + mmss(ep.secs || 0)
    : ep.kind === "saving" ? "SAVING #" + ep.n + " …" : ep.kind === "nocam" ? "CAMERA NOT READY" : ep.kind === "error" ? "RECORDER ERROR" : "NOT RECORDING";
  $("ends").textContent = ep.ends_in != null ? "ENDS IN " + ep.ends_in + " s" : "";
  $("ends").className = ep.ends_in != null ? "ends" : "";
  $("saved").textContent = ep.saved; $("disc").textContent = ep.disc;
  $("clock").textContent = new Date(d.now * 1000).toLocaleTimeString();
  const q = d.headset;
  $("quest").className = q == null ? "unknown" : q <= 15 ? "verylow" : q <= 30 ? "low" : "";
  $("level").textContent = q == null ? "?" : q + "%"; $("fill").style.width = (q || 0) + "%";
  $("warn").innerHTML = ""; for (const w of d.warnings) { const e = document.createElement("div"); e.textContent = "⚠ " + w; $("warn").appendChild(e); }
  hand(st.left, "l"); hand(st.right, "r");
  const only = st.only || "";   // a session that leaves an arm out (#185): said large, all the time
  $("only").style.display = only ? "flex" : "none";
  $("only").textContent = only ? only.toUpperCase() + " ARM ONLY: the " + (only === "right" ? "left" : "right") + " arm is not used" : "";
  const ev = d.events.slice(-3).reverse();
  $("events").innerHTML = "";
  for (const [t, x] of ev) { const e = document.createElement("span"); if (t && d.now - t < 15) e.className = "new";
    e.textContent = (t ? new Date(t * 1000).toLocaleTimeString() + "  " : "") + x; $("events").appendChild(e); }
  const fault = [st.left, st.right].filter((h) => h && h.state === "FAULT_LATCHED");
  if (d.phase === "ended") over("ended", "SESSION ENDED", d.ended, d.name);
  else if (d.phase === "ending") over("ending", "ENDING", "The arms are going to rest. Stay near the arms.", d.name);
  else if (d.phase === "starting") over("start", "STARTING", "Put the headset on and press Start on its page. Then hang it around your neck.", d.name);
  else if (fault.length) over("stop", "STOPPED", st.only ? "The " + st.only + " arm holds where it is. Look at the arms, then hold X + Y on the left controller for 1.5 s."
                               : "Both arms hold where they are. Look at the arms, then hold X + Y on the left controller for 1.5 s.",
                               fault.map((h) => h.notes).filter(Boolean)[0] || "");
  else over(null);
}
async function tick() {
  try {
    const r = await fetch("/api", { cache: "no-store" });
    last = await r.json(); fails = 0; show(last);
  } catch (e) {
    if (++fails >= 4) {
      const was = last && last.phase === "ended" ? last.ended : "";
      over("none", "NO SESSION RUNNING", was, last ? "last: " + last.name + " · this page finds the next session by itself" : "");
    }
  }
}
document.addEventListener("keydown", (e) => {
  if ((e.ctrlKey && (e.key === "c" || e.key === "C")) || e.key === "Escape") {
    $("key").style.display = "block"; setTimeout(() => ($("key").style.display = "none"), 6000);
  }
});
if (last) show(last);
tick(); setInterval(tick, 500);
</script></body></html>
"""


def serve(strip: Strip, port: int) -> ThreadingHTTPServer:
    class H(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            if self.path.split("?")[0] == "/api":
                body, ctype = json.dumps(strip.state()).encode(), "application/json"
            elif self.path.split("?")[0] == "/":
                init = json.dumps(strip.state()).replace("</", "<\\/")  # the first picture without waiting for /api
                body, ctype = PAGE.replace("null/*INIT*/", init).encode(), "text/html; charset=utf-8"
            elif self.path == "/icon.svg":
                body, ctype = ICON.encode(), "image/svg+xml"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    ThreadingHTTPServer.allow_reuse_address = True
    return ThreadingHTTPServer(("127.0.0.1", port), H)


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--name", required=True)
    ap.add_argument("--robot", default="NERO")
    ap.add_argument("--console", type=Path, required=True)
    ap.add_argument("--battery", type=Path)
    ap.add_argument("--src-log", type=Path)
    ap.add_argument("--finishing", type=Path)
    ap.add_argument("--end", type=Path)
    ap.add_argument("--level", type=Path, help="the headset's battery level (headset_power.py watch --level-file)")
    ap.add_argument("--browser-profile", type=Path, help="the strip window's browser profile: gives the window its own name and picture")
    ap.add_argument("--port", type=int, default=8795)
    ap.add_argument("--size", type=int, default=100, help="text size in percent (50 to 200)")
    ap.add_argument("--parent", type=int, help="end a few seconds after this process has ended")
    a = ap.parse_args()
    a.size = min(200, max(50, a.size))
    # Ctrl-C in the session's terminal ends the session, not this page: it keeps showing the ending (arms going to
    # rest) and ends by itself a few seconds after the session (--parent)
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    if a.browser_profile and sys.platform == "linux":
        try:
            install_launcher(a.browser_profile, a.port)
        except (OSError, ValueError) as e:  # only looks: the strip shows without it
            print(f"the window's name and picture were not set: {e}", flush=True)
    httpd = serve(Strip(a), a.port)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    print(f"strip on http://127.0.0.1:{a.port}/ for {a.name}", flush=True)
    try:
        while a.parent is None or alive(a.parent):
            time.sleep(1)
        time.sleep(5)  # the page reads the ended state once more
    except KeyboardInterrupt:
        pass
    httpd.shutdown()


if __name__ == "__main__":
    main()
