"""A trainee's practice results, demos and Level (docs/training_levels.md; issue #45).

The station keeps each practice result in logs/practice_<session>.json with who practised ("operator", asked at the
start), and each recorded demo under by_operator/<name>/ with the reviewers' verdicts. From them:

  Level 0 (simulation basics): `reach` passed once, and `pick` passed twice in a row with at most 2 blocks lost each.
  Level 1 (simulation skills): angle, handover and regrip (#15-#17) each passed 3 times in the last 5. The smoothness
                               mark (#18) is kept with each result but not shown until it is tuned (#69).
  Level 2 (real robot, supervised): a trainer (a reviewer) signs it off at the station (signoffs.json; issue #105).
  Level 3 (recording on their own): from that sign-off, kept while at least 80 % of their last 20 reviewed demos
                               recorded since are accepted; below 60 %, or after a safety incident, a trainer signs
                               them back to supervised practice (--back).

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
LEVEL3_LAST, LEVEL3_KEEP, LEVEL3_BACK, LEVEL3_MIN = 20, 0.80, 0.60, 5  # reviewed demos looked at; shares; fewest to judge


def level2(signoffs: list[dict]) -> dict | None:
    """the trainer's sign-off that holds now: the last one, when it passed Level 2; None when there is none or the
    last one sent the trainee back to supervised practice"""
    last = signoffs[-1] if signoffs else None
    return last if last and last.get("what") == "passed" else None


def level3(passed: dict, sessions: list[dict]) -> str:
    """Level 3's state: the accepted share of the reviewed demos recorded since the sign-off (newest sessions first,
    up to the last LEVEL3_LAST reviewed)"""
    since = str(passed.get("at", ""))[:16].replace(" ", "T")
    acc = rej = 0
    for s in sorted(sessions, key=lambda x: str(x.get("started", "")), reverse=True):
        if str(s.get("started", ""))[:16] < since:
            continue
        acc, rej = acc + s.get("accepted", 0), rej + s.get("rejected", 0)
        if acc + rej >= LEVEL3_LAST:
            break
    n = acc + rej
    if n < LEVEL3_MIN:
        return f"records on their own; {n} reviewed demo(s) since the sign-off, too few to judge yet (at least {LEVEL3_MIN})"
    share = acc / n
    if share >= LEVEL3_KEEP:
        return f"records on their own: {share:.0%} of {n} reviewed demos since the sign-off accepted (keeps it at {LEVEL3_KEEP:.0%})"
    if share >= LEVEL3_BACK:
        return (f"records on their own, but only {share:.0%} of {n} reviewed demos since the sign-off accepted "
                f"(below {LEVEL3_KEEP:.0%}: a trainer should look at their demos)")
    return (f"BACK TO SUPERVISED PRACTICE: only {share:.0%} of {n} reviewed demos since the sign-off accepted "
            f"(below {LEVEL3_BACK:.0%}): a trainer signs them back (scripts/teleop signoff <station> <name> --back)")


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
    """a pass (the smoothness mark is information only and does not decide it: issue #64)"""
    return bool(r.get("passed"))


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
        out.append(f"{ex}: passed {n} of the last {len(last)} (needs {LEVEL1_PASSES} of the last {LEVEL1_OF_LAST})")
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
                  + (f"longest stretch {r['longest_stretch_m'] * 100:.0f} cm" if "longest_stretch_m" in r
                     else f"stretched too far {r.get('stretched_too_far', 0)}x"))
    elif ex == "angle":
        off = "" if r.get("pointing_off_deg") is None else (f", {r['pointing_off_deg']:.0f} deg off pointing, "
                                                            f"{r.get('wrist_off_deg') or 0:.0f} at the wrist")
        detail = f"{t}{r.get('reached', 0)}/{r.get('targets', '?')} targets{off}"
    else:
        detail = t.rstrip(", ")
    held = r.get("held_by_safety_rules")
    return f"  {when:16}  {ex:8} {verdict:13} {detail}{f', held by a safety rule {held}x' if held else ''}"


def summary(name: str, results: list[dict], sessions: list[dict], shown: int = 15, exercises: tuple = (),
            signoffs: list[dict] | None = None) -> list[str]:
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
    signoffs = signoffs or []
    passed = level2(signoffs)
    if passed:
        out.append(f"Level 2 ({LEVELS[2]}): PASSED, signed off by {passed.get('by', '?')} on {passed.get('at', '?')}"
                   + (f" ({passed['note']})" if passed.get("note") else "")
                   + ("" if ok0 and ok1 else " (before Levels 0-1 were passed here)"))
        out.append(f"Level 3 ({LEVELS[3]}): {level3(passed, sessions)}")
    elif signoffs:
        b = signoffs[-1]
        out.append(f"Level 2 ({LEVELS[2]}): not now: back to supervised practice, by {b.get('by', '?')} on {b.get('at', '?')}"
                   + (f" ({b['note']})" if b.get("note") else "") + "; a trainer signs it off again")
    else:
        out.append(f"Level 2 ({LEVELS[2]}): not yet: a trainer signs it off after a supervised session "
                   "(scripts/teleop signoff <station> <name>)")
    demos = sum(s.get("demos", 0) for s in sessions)
    acc, rej = sum(s.get("accepted", 0) for s in sessions), sum(s.get("rejected", 0) for s in sessions)
    out.append("")
    if demos:
        share = f"; {100 * acc / (acc + rej):.0f} % of the reviewed ones accepted" if acc + rej else ""
        out.append(f"Demos recorded: {demos} in {len(sessions)} session(s); {acc} accepted, {rej} rejected,"
                   f" {demos - acc - rej} not reviewed yet{share}")
    else:
        out.append("Demos recorded: none under this name")
    reached = 2 if passed else ((1 if ok1 else 0) if ok0 else None)
    out.append("Level reached: " + ("2: records the approved tasks on their own (Level 3, above)" if reached == 2
                                    else str(reached) if reached is not None else "none yet (Level 0 is the first)"))
    return out
