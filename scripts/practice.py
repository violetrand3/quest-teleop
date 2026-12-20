"""Practice in the simulation (training level 0): exercises with a goal in the 3D view and a score at the end.
Simulation only: yam_live.py --arms sim --exercise NAME runs one; scripts/teleop practice <station> <exercise> starts it.

    reach   touch targets that appear one at a time, left arm then right arm: bring the gripper's tip (the tool
            point) within TOL of the target and hold it there HOLD s. The targets are around where each arm starts
            (its ready pose), so they are within reach and inside its working area.

The score: the time for each target and in all, how often a safety rule held an arm (its report "held": the edge of
its working area, keeping clear of the table or the other arm, a joint at its limit), and a pass when every target is
reached within LIMIT s. Pure Python: the exercise only sees tool positions and the arms' reports; it moves nothing.
"""

from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass, field
from typing import Mapping, Sequence

EXERCISES = ("reach",)
TOL = 0.03  # m: the tool point this close to the target counts as touching it
HOLD = 0.5  # s held there
LIMIT = 180.0  # s for the whole exercise, to pass
# Around each arm's start, in the world (bench) frame, metres: up, forward (+x), toward the middle and back
REACH_OFFSETS = ((0.0, 0.0, 0.10), (0.10, 0.0, 0.0), (0.0, 0.10, 0.0), (-0.06, -0.06, 0.06))


@dataclass
class Target:
    arm: str
    p: tuple
    reached_s: float | None = None  # seconds from the exercise's start
    held_at: float | None = None  # when the tool came within TOL (still there)


@dataclass
class Reach:
    """the reach exercise for the given arms, from each arm's starting tool position (world frame, m)"""

    start: Mapping[str, Sequence[float]]
    middle_y: float = 0.0  # the bench's middle between the arms: "toward the middle" offsets point there
    operator_yaw: float = 0.0  # deg: the operator's forward turned from the arms' +x (yam_live --operator-yaw)
    targets: list = field(default_factory=list)
    t0: float | None = None
    done_s: float | None = None
    held_events: int = 0
    _was_held: dict = field(default_factory=dict)
    closest: float = math.inf

    def __post_init__(self):
        if not self.targets:
            for arm in ("left", "right"):
                if arm not in self.start:
                    continue
                x, y, z = self.start[arm]
                inward = 1.0 if y < self.middle_y else -1.0
                for dx, dy, dz in REACH_OFFSETS:
                    self.targets.append(Target(arm, (x + dx, y + inward * dy, z + dz)))

    @property
    def current(self) -> Target | None:
        return next((t for t in self.targets if t.reached_s is None), None)

    def update(self, now_s: float, tool: Mapping[str, Sequence[float]], held: Mapping[str, bool] | None = None,
               active: bool = True) -> None:
        """one look at the arms: each arm's tool position, whether a safety rule holds it now, and whether a hand holds
        its arm (the clock starts the first time one does: not while the headset is put on)"""
        if self.done_s is not None:
            return
        if self.t0 is None:
            if not active:
                return
            self.t0 = now_s
        for arm, h in (held or {}).items():
            if h and not self._was_held.get(arm):
                self.held_events += 1
            self._was_held[arm] = bool(h)
        t = self.current
        if t is None or t.arm not in tool:
            return
        d = math.dist(tool[t.arm], t.p)
        self.closest = min(self.closest, d)
        if d > TOL:
            t.held_at = None
            return
        if t.held_at is None:
            t.held_at = now_s
        if now_s - t.held_at >= HOLD:
            t.reached_s = now_s - self.t0
            self.closest = math.inf
            if self.current is None:
                self.done_s = t.reached_s

    def directions(self, tool: Mapping[str, Sequence[float]]) -> str:
        """where the current ball is from the gripper tip, in the operator's words (world +x is the operator's forward,
        +y their left, +z up, for an operator facing the arms: OPERATOR_YAW 0), largest first: "up 8 cm, left 3 cm" """
        t = self.current
        if t is None or t.arm not in tool:
            return ""
        d = [b - a for a, b in zip(tool[t.arm], t.p)]
        c, s = math.cos(math.radians(self.operator_yaw)), math.sin(math.radians(self.operator_yaw))
        fwd, left = c * d[0] + s * d[1], -s * d[0] + c * d[1]  # the world turned back by the operator's yaw
        parts = [(abs(fwd), "forward" if fwd > 0 else "back"), (abs(left), "left" if left > 0 else "right"), (abs(d[2]), "up" if d[2] > 0 else "down")]
        return ", ".join(f"{w} {v * 100:.0f} cm" for v, w in sorted(parts, reverse=True) if v >= 0.015)

    def hand_goal(self, R: Sequence[Sequence[float]], scale: float, p_hand0: Sequence[float] | None,
                  tool0: Sequence[float] | None) -> tuple | None:
        """where the operator's controller must be (the headset's LOCAL frame, m) for the current ball, with the hand
        mapped as it is now: tool = tool0 + scale * R (hand - hand0), so hand = hand0 + R^T (ball - tool0) / scale.
        None before that arm has been held once (no mapping yet)."""
        t = self.current
        if t is None or p_hand0 is None or tool0 is None:
            return None
        d = [b - a for a, b in zip(tool0, t.p)]
        return tuple(h + sum(R[k][i] * d[k] for k in range(3)) / scale for i, h in enumerate(p_hand0))

    def distance(self, tool: Mapping[str, Sequence[float]]) -> float | None:
        t = self.current
        return None if t is None or t.arm not in tool else math.dist(tool[t.arm], t.p)

    def status(self, now_s: float, tool: Mapping[str, Sequence[float]]) -> str:
        """one short line for the status line and the strip"""
        n = len(self.targets)
        if self.t0 is None:
            return f"reach: hold a side grip to start; the first ball is for the {self.current.arm} arm"
        if self.done_s is not None:
            return f"reach DONE in {self.done_s:.0f} s ({'PASS' if self.passed else 'over the time'}): Ctrl-C ends"
        t = self.current
        el = 0.0 if self.t0 is None else now_s - self.t0
        d = self.distance(tool)
        go = self.directions(tool)
        where = "" if d is None else (" - HOLD IT THERE" if d <= TOL else f", {d * 100:.0f} cm away: move it {go}" if go else f", {d * 100:.0f} cm away")
        return f"reach target {n - sum(x.reached_s is None for x in self.targets) + 1}/{n} with the {t.arm} arm{where} | {el:.0f} s"

    @property
    def passed(self) -> bool:
        return self.done_s is not None and self.done_s <= LIMIT

    def result(self) -> dict:
        prev, each = 0.0, []
        for t in self.targets:
            each.append({"arm": t.arm, "target_m": [round(v, 4) for v in t.p],
                         "time_s": None if t.reached_s is None else round(t.reached_s - prev, 2)})
            prev = t.reached_s if t.reached_s is not None else prev
        return {"exercise": "reach", "passed": self.passed, "total_s": None if self.done_s is None else round(self.done_s, 2),
                "reached": sum(t.reached_s is not None for t in self.targets), "targets": len(self.targets),
                "held_by_safety_rules": self.held_events, "time_limit_s": LIMIT, "tolerance_m": TOL, "hold_s": HOLD,
                "each": each, "written": time.strftime("%Y-%m-%d %H:%M:%S")}

    def summary(self) -> str:
        r = self.result()
        if r["total_s"] is None:
            return f"PRACTICE reach: {r['reached']} of {r['targets']} targets reached (not finished)."
        return (f"PRACTICE reach: all {r['targets']} targets in {r['total_s']:.0f} s, held by a safety rule {r['held_by_safety_rules']} "
                f"time(s): {'PASS' if r['passed'] else f'not passed (over {LIMIT:.0f} s)'}.")


def make(name: str, start: Mapping[str, Sequence[float]], middle_y: float = 0.0, operator_yaw: float = 0.0) -> Reach:
    if name == "reach":
        return Reach(start, middle_y, operator_yaw)
    raise ValueError(f"no exercise '{name}' (there are: {', '.join(EXERCISES)})")


def save(ex: Reach, path) -> None:
    with open(path, "w") as f:
        json.dump(ex.result(), f, indent=1)
