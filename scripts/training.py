"""A trainee's practice results, demos and Level (docs/training_levels.md; issue #45).

The station keeps each practice result in logs/practice_<session>.json with who practised ("operator", asked at the
start), and each recorded demo under by_operator/<name>/ with the reviewers' verdicts. From them:

  Level 0 (simulation basics): `reach` passed once, and `pick` passed twice in a row with at most 2 blocks lost each.
  Level 1 (simulation skills): angle, handover and regrip (#15-#17) each passed 3 times in the last 5, a pass counting
                               only with a smoothness mark at or above its pass mark (#18; results from before
                               it have none and count without).
  Levels 2-3: a trainer signs them off; not kept here yet.

Pure functions: station_server.py --results reads the files and prints summary().
"""

from __future__ import annotations

import json
from pathlib import Path

LEVELS = {0: "simulation basics", 1: "simulation skills", 2: "real robot, supervised", 3: "recording"}
PICK_IN_A_ROW = 2
PICK_MAX_LOST = 2
LEVEL1 = ("angle", "handover", "regrip")  # Level 1's exercises (docs/training_levels.md)
LEVEL1_OF_LAST, LEVEL1_PASSES = 5, 3


def practice_results(logs: Path, name: str) -> list[dict]:
    """this person's practice results, oldest first (each with its file's session name in "session")"""
    out = []
    for f in sorted(logs.glob("practice_*.json")) if logs.is_dir() else []:
        try:
            r = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(r, dict) and str(r.get("operator", "")).lower() == name.lower():
            r["session"] = f.stem[len("practice_"):]
            out.append(r)
    return sorted(out, key=lambda r: (str(r.get("written", "")), r["session"]))


def pick_counts(r: dict) -> bool:
    return bool(r.get("passed")) and int(r.get("lost") or 0) <= PICK_MAX_LOST


def level0(results: list[dict]) -> tuple[bool, list[str]]:
    """(passed, what is still missing) for Level 0, from the results oldest first"""
    missing = []
    if not any(r.get("exercise") == "reach" and r.get("passed") for r in results):
        missing.append("reach: pass it once")
    run = best = 0
    for r in (r for r in results if r.get("exercise") == "pick"):
        run = run + 1 if pick_counts(r) else 0
        best = max(best, run)
    if best < PICK_IN_A_ROW:
        missing.append(f"pick: pass it {PICK_IN_A_ROW} times in a row, at most {PICK_MAX_LOST} blocks lost each"
                       f" (best so far: {best} in a row)")
    return not missing, missing


def level1_pass(r: dict) -> bool:
    """a pass, with a smoothness mark at or above its pass mark (a result from before the mark: the pass alone)"""
    s = r.get("smoothness") or {}
    return bool(r.get("passed")) and ("mark" not in s or s["mark"] >= s.get("pass_mark", 0))


def level1(results: list[dict], exercises: tuple = ()) -> tuple[bool, list[str]]:
    """(passed, one line per Level 1 exercise) from the results oldest first; `exercises`: the ones that exist"""
    out, ok = [], True
    for ex in LEVEL1:
        if ex not in exercises:
            out.append(f"{ex}: not built yet")
            ok = False
            continue
        last = [r for r in results if r.get("exercise") == ex][-LEVEL1_OF_LAST:]
        n = sum(level1_pass(r) for r in last)
        ok = ok and n >= LEVEL1_PASSES
        out.append(f"{ex}: passed smoothly {n} of the last {len(last)} (needs {LEVEL1_PASSES} of the last {LEVEL1_OF_LAST})")
    return ok, out


def line(r: dict) -> str:
    when = str(r.get("written", ""))[:16] or r.get("session", "")
    ex = str(r.get("exercise", "?"))
    verdict = "PASS" if r.get("passed") else ("not finished" if r.get("total_s") is None else "over the time")
    t = "" if r.get("total_s") is None else f"{r['total_s']:.0f} s, "
    if ex == "pick":
        detail = f"{t}{r.get('placed', 0)}/{r.get('blocks', '?')} blocks, lost {r.get('lost', 0)}"
    elif ex == "reach":
        detail = f"{t}{r.get('reached', 0)}/{r.get('targets', '?')} targets"
    elif ex == "handover":
        detail = f"{t}{r.get('placed', 0)}/{r.get('rounds', '?')} bars handed over and placed"
        if r.get("let_go_without_handover"):
            detail += f", {r['let_go_without_handover']} laid down without a handover"
    elif ex == "regrip":
        detail = (f"{t}{r.get('reached', 0)}/{r.get('targets', '?')} targets, {r.get('grips', 0)} grips, "
                  f"stretched too far {r.get('stretched_too_far', 0)}x")
    elif ex == "angle":
        off = "" if r.get("pointing_off_deg") is None else (f", {r['pointing_off_deg']:.0f} deg off pointing, "
                                                            f"{r.get('wrist_off_deg') or 0:.0f} at the wrist")
        detail = f"{t}{r.get('reached', 0)}/{r.get('targets', '?')} targets{off}"
    else:
        detail = t.rstrip(", ")
    held = r.get("held_by_safety_rules")
    s = r.get("smoothness") or {}
    smooth = f", smoothness {s['mark']}/100" if "mark" in s else ""
    if smooth and r.get("passed") and s["mark"] < s.get("pass_mark", 0):
        smooth += " (below the pass mark)"
    return f"  {when:16}  {ex:8} {verdict:13} {detail}{f', held by a safety rule {held}x' if held else ''}{smooth}"


def summary(name: str, results: list[dict], sessions: list[dict], shown: int = 15, exercises: tuple = ()) -> list[str]:
    """what `scripts/teleop results <station> <name>` prints"""
    out = [f"{name}: practice results (newest first){'' if results else ': none yet'}"]
    out += [line(r) for r in reversed(results[-shown:])]
    if len(results) > shown:
        out.append(f"  ... and {len(results) - shown} older")
    ok0, missing = level0(results)
    out.append("")
    out.append(f"Level 0 ({LEVELS[0]}): " + ("PASSED" if ok0 else "not yet: " + "; ".join(missing)))
    ok1, lines1 = level1(results, exercises)
    out.append(f"Level 1 ({LEVELS[1]}): " + ("PASSED" if ok1 and ok0 else "not yet: " + "; ".join(lines1)))
    out.append(f"Levels 2-3 ({LEVELS[2]}, {LEVELS[3]}): signed off by a trainer (not kept here yet)")
    demos = sum(s.get("demos", 0) for s in sessions)
    acc, rej = sum(s.get("accepted", 0) for s in sessions), sum(s.get("rejected", 0) for s in sessions)
    out.append("")
    if demos:
        share = f"; {100 * acc / (acc + rej):.0f} % of the reviewed ones accepted" if acc + rej else ""
        out.append(f"Demos recorded: {demos} in {len(sessions)} session(s); {acc} accepted, {rej} rejected,"
                   f" {demos - acc - rej} not reviewed yet{share}")
    else:
        out.append("Demos recorded: none under this name")
    reached = (1 if ok1 else 0) if ok0 else None
    out.append(f"Level reached: {reached if reached is not None else 'none yet (Level 0 is the first)'}")
    return out
