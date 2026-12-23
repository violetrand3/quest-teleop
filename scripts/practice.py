"""Practice in the simulation (training level 0): exercises with a goal in the 3D view and a score at the end.
Simulation only: yam_live.py --arms sim --exercise NAME runs one; scripts/teleop practice <station> <exercise> starts it.

    reach   touch targets that appear one at a time, left arm then right arm: bring the gripper's tip (the tool
            point) within TOL of the target and hold it there HOLD s. The targets are around where each arm starts
            (its ready pose), so they are within reach and inside its working area.
    pick    pick and place: a block lies on the desk; pick it up (gripper around it, then close the gripper with the
            trigger), carry it and let it go (open the gripper) over the green square. Two rounds per arm. The
            simulation moves only the arms, so the grasp is a rule: the block goes with the gripper that closed
            around it, and when the gripper opens it drops straight down onto the desk.
    angle   targets with a direction (training level 1, issue #15): a stick shows which way the gripper must point
            and a bar where its fingers must open; the tip at the stick's end, pointing and turned within ANGLE_TOL
            and WRIST_TOL, held HOLD s. The score adds how far off the pointing and the wrist were.
    regrip  reach's balls, but 27-31 cm apart: more than one comfortable hand movement (training level 1, issue
            #17). Let go of the side grip, bring the hand back and grip again on the way; a grip whose hand goes past
            REGRIP_ADVISE gets the strip's re-grip advice. The pass is on time only; the grips and the longest
            stretch are information (issue #68).
    handover a bar picked up by one arm, taken by the other (both grippers closed on it at once), and laid on the
            other arm's side (training level 1, issue #16). Let go there without a handover, it does not count.

The score: the time for each target and in all, how often a safety rule held an arm (its report "held": the edge of
its working area, keeping clear of the table or the other arm, a joint at its limit), and a pass when every target is
reached within LIMIT s. Pure Python: the exercise only sees tool positions and the arms' reports; it moves nothing.
"""

from __future__ import annotations

import json
import math
import re
import time
from dataclasses import dataclass, field
from typing import Mapping, Sequence

EXERCISES = ("reach", "pick", "angle", "handover", "regrip")
TOL = 0.03  # m: the tool point this close to the target counts as touching it
HOLD = 0.5  # s held there
LIMIT = 180.0  # s for the whole exercise, to pass
# Around each arm's start, in the world (bench) frame, metres: up, forward (+x), toward the middle and back
REACH_OFFSETS = ((0.0, 0.0, 0.10), (0.10, 0.0, 0.0), (0.0, 0.10, 0.0), (-0.06, -0.06, 0.06))


# ---- smoothness: every exercise also scores how the arms moved (training level 1, issue #18) ----------------------------
V_MOVE = 0.04  # m/s: the tool faster than this is moving; slower is fine positioning (near a target), not counted
DIP = 0.4  # a moving tool slowing below this share of its peak speed, and speeding up again soon, hesitated
DIP_MAX_S = 0.3  # s: a slow-down longer than this is a deliberate stop (at a target, a re-grip), not a hesitation
SPEED_WINDOW_S = 0.25  # s: the speed is the distance moved over this long
SAME_S = 0.25  # s: a tool at the very same place is waited for this long before it counts as stopped (the simulated
# tool moves in steps, several looks apart)
SMOOTH_PER_HES_M = 25.0  # mark points per hesitation per metre moved
SMOOTH_PER_STOP = 5.0  # mark points per safety stop
# Not shown, and does not decide a pass (issues #64, #69): with the live arm (its speed limit, slowing near each
# target) fast clean passes scored 18/100 on 2026-12-22, though their hand movements replay at about 90. Each
# result keeps the mark and each arm's tool trace (TRACE_HZ), so the numbers above can be tuned on real tries.
TRACE_HZ = 15.0  # the tool trace kept with each result: this many positions a second per arm


@dataclass
class Smoothness:
    """how smoothly the arms' tools moved while the side grip was held: hesitations (a quick slow-down and speed-up
    in the middle of a movement: stop-and-go) per metre moved, and the safety stops. A mark out of 100:
    100 - SMOOTH_PER_HES_M x hesitations per metre - SMOOTH_PER_STOP x safety stops. Letting go of the side grip
    (re-gripping) starts a fresh movement and is never counted against it."""

    path_m: dict = field(default_factory=dict)
    hesitations: int = 0
    _last: dict = field(default_factory=dict)  # per arm: (time, position)
    _v: dict = field(default_factory=dict)  # per arm: the speed over the last SPEED_WINDOW_S
    _recent: dict = field(default_factory=dict)  # per arm: the looks of the last SPEED_WINDOW_S
    trace: dict = field(default_factory=dict)  # per arm: [s since the first look, x, y, z, side grip held 0/1], TRACE_HZ
    _t0: float | None = None
    _traced: dict = field(default_factory=dict)  # per arm: when its trace last took a position
    _peak: dict = field(default_factory=dict)  # per arm: the top speed of this movement
    _slow: dict = field(default_factory=dict)  # per arm: since when it is slow (after moving)

    def look(self, now_s: float, tool: Mapping[str, Sequence[float]], clutch: Mapping[str, bool] | None = None) -> None:
        if self._t0 is None:
            self._t0 = now_s
        for arm, p in tool.items():
            tr = self.trace.setdefault(arm, [])
            if not tr or now_s - self._traced[arm] >= 1.0 / TRACE_HZ - 1e-6:
                self._traced[arm] = now_s
                tr.append([round(now_s - self._t0, 3), *(round(float(v), 4) for v in p[:3]),
                           int(bool((clutch or {}).get(arm, False)))])
            last = self._last.get(arm)
            if last is not None and math.dist(p, last[1]) < 1e-6 and now_s - last[0] < SAME_S:
                continue  # not a new position yet (the simulated tool moves in steps): nothing to judge
            self._last[arm] = (now_s, tuple(p))
            if last is None or not 0.0 < now_s - last[0] <= 0.5:
                continue
            d = math.dist(p, last[1])
            recent = [x for x in self._recent.get(arm, []) if now_s - x[0] <= SPEED_WINDOW_S] + [(now_s, tuple(p))]
            self._recent[arm] = recent
            if now_s - recent[0][0] < 0.5 * SPEED_WINDOW_S:
                continue
            v = self._v[arm] = math.dist(p, recent[0][1]) / (now_s - recent[0][0])
            if v > V_MOVE:
                self.path_m[arm] = self.path_m.get(arm, 0.0) + d
            if clutch is not None and not clutch.get(arm, True):  # the hand let go: a new movement after it
                self._peak[arm], self._slow[arm] = 0.0, None
                continue
            peak, slow = self._peak.get(arm, 0.0), self._slow.get(arm)
            if v > V_MOVE and v >= DIP * peak:
                if slow is not None and now_s - slow <= DIP_MAX_S:
                    self.hesitations += 1
                self._slow[arm], self._peak[arm] = None, max(peak, v) if slow is None else v
            elif peak > V_MOVE and v < DIP * peak and slow is None:
                self._slow[arm] = now_s
            elif slow is not None and now_s - slow > DIP_MAX_S:  # stopped on purpose: the next movement starts afresh
                self._peak[arm], self._slow[arm] = 0.0, None

    def mark(self, safety_stops: int = 0) -> int:
        m = sum(self.path_m.values())
        per_m = self.hesitations / m if m > 0.05 else 0.0
        return int(round(max(0.0, min(100.0, 100.0 - SMOOTH_PER_HES_M * per_m - SMOOTH_PER_STOP * safety_stops))))

    def result(self, safety_stops: int = 0) -> dict:
        m = sum(self.path_m.values())
        return {"mark": self.mark(safety_stops), "hesitations": self.hesitations,
                "moved_m": round(m, 3), "safety_stops": safety_stops, "shown": False, "trace_hz": TRACE_HZ,
                "trace": self.trace}

    def words(self, safety_stops: int = 0) -> str:
        return (f"Smoothness {self.mark(safety_stops)}/100 (information, not part of the pass): {self.hesitations} "
                f"stop-and-go in {sum(self.path_m.values()):.1f} m moved, {safety_stops} safety stop(s).")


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
    smooth: Smoothness = field(default_factory=Smoothness)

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
               active: bool = True, **_) -> None:
        """one look at the arms: each arm's tool position, whether a safety rule holds it now, and whether a hand holds
        its arm (the clock starts the first time one does: not while the headset is put on)"""
        if self.done_s is not None:
            return
        if self.t0 is None:
            if not active:
                return
            self.t0 = now_s
        self.smooth.look(now_s, tool, _.get("clutch"))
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
        return directions(tool[t.arm], t.p, self.operator_yaw)

    def objects(self, tool: Mapping[str, Sequence[float]] | None = None) -> list[dict]:
        """what the headset and the 3D view draw: the current ball (world frame), green with the tool point in it"""
        t = self.current
        if t is None:
            return []
        d = self.distance(tool or {})
        return [{"kind": "ball", "id": "ball", "p": list(t.p), "r": TOL,
                 "rgba": GREEN if d is not None and d <= TOL else BLUE if t.arm == "left" else ORANGE}]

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
            return f"reach DONE in {self.done_s:.0f} s ({'PASS' if self.passed else 'over the time'}): it ends by itself in a few seconds"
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
                "held_by_safety_rules": self.held_events,
                "smoothness": self.smooth.result(self.held_events), "time_limit_s": LIMIT, "tolerance_m": TOL, "hold_s": HOLD,
                "each": each, "written": time.strftime("%Y-%m-%d %H:%M:%S")}

    def intro(self) -> str:
        return (f"PRACTICE reach: touch each ball with that arm's gripper tip and hold it there {HOLD:g} s; blue = left arm, "
                f"orange = right arm. Pass: all {len(self.targets)} within {LIMIT:.0f} s.")

    def summary(self) -> str:
        r = self.result()
        if r["total_s"] is None:
            return f"PRACTICE reach: {r['reached']} of {r['targets']} targets reached (not finished)."
        return (f"PRACTICE reach: all {r['targets']} targets in {r['total_s']:.0f} s, held by a safety rule {r['held_by_safety_rules']} "
                f"time(s): {'PASS' if r['passed'] else f'not passed (over {LIMIT:.0f} s)'}.")


BLUE, ORANGE, GREEN, YELLOW = (0.3, 0.6, 1.0, 0.75), (1.0, 0.6, 0.25, 0.75), (0.25, 0.85, 0.35, 0.55), (0.95, 0.8, 0.2, 1.0)


def directions(frm: Sequence[float], to: Sequence[float], operator_yaw: float = 0.0) -> str:
    """where `to` is from `frm`, in the operator's words, largest first: "up 8 cm, left 3 cm" (world +x is the
    operator's forward, +y their left, +z up, for an operator facing the arms: OPERATOR_YAW 0)"""
    d = [b - a for a, b in zip(frm, to)]
    c, s = math.cos(math.radians(operator_yaw)), math.sin(math.radians(operator_yaw))
    fwd, left = c * d[0] + s * d[1], -s * d[0] + c * d[1]  # the world turned back by the operator's yaw
    parts = [(abs(fwd), "forward" if fwd > 0 else "back"), (abs(left), "left" if left > 0 else "right"), (abs(d[2]), "up" if d[2] > 0 else "down")]
    return ", ".join(f"{w} {v * 100:.0f} cm" for v, w in sorted(parts, reverse=True) if v >= 0.015)


# ---- pick and place ------------------------------------------------------------------------------------------------
BLOCK = 0.05  # m: the block's edge (a cube lying on the desk, the desk's top at z = DESK_Z)
DESK_Z = 0.0
ZONE = 0.12  # m: the green square's side; the block's middle inside it counts as placed
GRASP_XY, GRASP_Z = 0.03, 0.035  # m: the tool point this close to the block's middle (sideways, up/down) can grasp it
GRIP_CLOSED, GRIP_OPEN = 0.5, 0.7  # the gripper command (1 open, 0 closed): closing below grasps, opening above lets go
PICK_LIMIT = 300.0  # s for the whole exercise, to pass
# With physics (nero_physics.py: the block falls, tips over and is pushed by the arms):
SETTLED_SPEED, SETTLED_S = 0.03, 0.3  # m/s, s: slower than this for this long, a block that was let go has landed
LYING_Z = 0.75  # its middle below DESK_Z + LYING_Z * BLOCK: it lies on the desk (on any side), not on a gripper
LOST_M = 0.30  # m: a block that lies farther than this from its arm's start (sideways), or fell off the desk, is laid out again
GRACE_S = 1.0  # s: a gripper that let go does not touch the block until it is BLOCK away from it, at most this long
# Each round, from that arm's start (x forward, y toward the middle), m: where the block lies and where the square is
PICK_ROUNDS = (((0.02, 0.0), (0.02, 0.16)), ((0.06, 0.12), (-0.06, -0.02)))  # all reached with the gripper down (2026-12-20)


def q_mul(a, b):  # quaternions (x, y, z, w)
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return (aw * bx + ax * bw + ay * bz - az * by, aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw, aw * bw - ax * bx - ay * by - az * bz)


def q_conj(q):
    return (-q[0], -q[1], -q[2], q[3])


def q_rot(q, v):
    x, y, z, _ = q_mul(q_mul(q, (v[0], v[1], v[2], 0.0)), q_conj(q))
    return (x, y, z)


def q_yaw(q) -> tuple:
    """only the turn about the vertical of q (x, y, z, w): how a block that was turned any way lies once it drops"""
    x, y, z, w = q
    yaw = math.atan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z))
    return (0.0, 0.0, math.sin(yaw / 2), math.cos(yaw / 2))


@dataclass
class Round:
    arm: str
    block: tuple  # where the block lies at the round's start (x, y)
    zone: tuple  # the green square's middle (x, y)
    placed_s: float | None = None


@dataclass
class PickPlace:
    """pick and place for the given arms, from each arm's starting tool position (world frame, m)"""

    start: Mapping[str, Sequence[float]]
    middle_y: float = 0.0
    operator_yaw: float = 0.0
    rounds: list = field(default_factory=list)
    t0: float | None = None
    done_s: float | None = None
    held_events: int = 0
    drops: int = 0  # let go outside the square
    grasps: int = 0
    lost: int = 0  # with physics: knocked off the desk or out of reach, and laid out again
    physics: object | None = None  # nero_physics.BlockWorld, or None: the block drops straight down when let go
    p: tuple = (0.0, 0.0, 0.0)  # the block's middle
    q: tuple = (0.0, 0.0, 0.0, 1.0)  # its turn (x, y, z, w)
    holder: str | None = None  # the arm whose gripper holds it
    _off: tuple = ((0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0))  # the block in the holding tool's frame
    _was_held: dict = field(default_factory=dict)
    _open: dict = field(default_factory=dict)  # per arm: its gripper seen open since it last closed
    _grace: dict = field(default_factory=dict)  # with physics, per arm: when its gripper let go (it does not touch the block yet)
    _landing: bool = False  # with physics: let go, and not judged yet
    _still: float | None = None  # with physics: since when it has been slow
    g_grasp: float = GRIP_CLOSED  # the gripper command that grasps (closing to it around the block)
    g_hold: float = GRIP_CLOSED  # with physics: the fingers are not shown closer than this while they hold it (they touch it)
    g_open: float = GRIP_OPEN  # opening to this lets go
    smooth: Smoothness = field(default_factory=Smoothness)

    def __post_init__(self):
        if self.physics is not None:  # the pads touch the block's sides at g_hold; it grasps 2 mm a side before
            self.g_hold = self.physics.grip_for(BLOCK)
            self.g_grasp = self.physics.grip_for(BLOCK + 0.004)
            self.g_open = self.physics.grip_for(BLOCK + 0.02)
        if not self.rounds:
            for arm in ("left", "right"):
                if arm not in self.start:
                    continue
                x, y, _ = self.start[arm]
                inward = 1.0 if y < self.middle_y else -1.0
                for (bx, by), (zx, zy) in PICK_ROUNDS:
                    self.rounds.append(Round(arm, (x + bx, y + inward * by), (x + zx, y + inward * zy)))
        self._lay(self.rounds[0].block)

    def _lay(self, xy) -> None:
        self.p, self.q, self.holder = (xy[0], xy[1], DESK_Z + BLOCK / 2), (0.0, 0.0, 0.0, 1.0), None
        self._landing, self._still = False, None
        if self.physics is not None:
            self.physics.reset(self.p, self.q)

    def grip_floor(self) -> dict:
        """with physics, per arm: the lowest gripper command to show (a gripper that holds the block rests on it)"""
        return {self.holder: self.g_hold} if self.physics is not None and self.holder is not None else {}

    def _placed(self, now_s: float) -> None:
        r = self.current
        r.placed_s = now_s - self.t0
        if self.current is None:
            self.done_s = r.placed_s
        else:
            self._lay(self.current.block)

    @property
    def current(self) -> Round | None:
        return next((r for r in self.rounds if r.placed_s is None), None)

    def in_zone(self) -> bool:
        r = self.current
        return r is not None and self.holder is None and all(abs(a - b) <= ZONE / 2 for a, b in zip(self.p[:2], r.zone))

    def update(self, now_s: float, tool: Mapping[str, Sequence[float]], held: Mapping[str, bool] | None = None,
               active: bool = True, tool_q: Mapping[str, Sequence[float]] | None = None,
               grip: Mapping[str, float] | None = None, **_) -> None:
        """one look at the arms: each arm's tool position and turn (x, y, z, w), its gripper command (1 open, 0
        closed), whether a safety rule holds it, and whether a hand holds its arm (the clock starts then)"""
        if self.done_s is not None:
            return
        if self.t0 is None:
            if not active:
                return
            self.t0 = now_s
        self.smooth.look(now_s, tool, _.get("clutch"))
        for arm, h in (held or {}).items():
            if h and not self._was_held.get(arm):
                self.held_events += 1
            self._was_held[arm] = bool(h)
        tool_q, grip = tool_q or {}, grip or {}
        if self.holder is not None and self.holder in tool:  # carried: it goes with the gripper (first: a gripper that opens now lets go here)
            tp, tq = tool[self.holder], tool_q.get(self.holder, (0.0, 0.0, 0.0, 1.0))
            o = q_rot(tq, self._off[0])
            self.p, self.q = tuple(a + b for a, b in zip(tp, o)), q_mul(tq, self._off[1])
        for arm, g in grip.items():
            if g is None or arm not in tool:
                continue
            if g >= self.g_open:
                if self.holder == arm and self.physics is not None:  # let go: it falls, and is judged once it lies still
                    self.holder, self._landing, self._still = None, True, None
                    self._grace[arm] = now_s
                elif self.holder == arm:  # let go: it drops onto the desk, lying the way it was turned about the vertical
                    self.p, self.q, self.holder = (self.p[0], self.p[1], DESK_Z + BLOCK / 2), q_yaw(self.q), None
                    if self.in_zone():
                        self._placed(now_s)
                    else:
                        self.drops += 1
                self._open[arm] = True
            elif g <= self.g_grasp and self._open.get(arm) and self.holder is None:
                self._open[arm] = False  # closed: around the block, it holds it; elsewhere it only closed
                tp, tq = tool[arm], tool_q.get(arm, (0.0, 0.0, 0.0, 1.0))
                if math.dist(tp[:2], self.p[:2]) <= GRASP_XY and abs(tp[2] - self.p[2]) <= GRASP_Z:
                    inv = q_conj(tq)
                    self._off = (q_rot(inv, [b - a for a, b in zip(tp, self.p)]), q_mul(inv, self.q))
                    self.holder = arm
                    self.grasps += 1
                    self._landing = False
            elif g <= self.g_grasp:
                self._open[arm] = False
        if self.physics is not None and self.done_s is None:
            self._physics(now_s, tool)

    def _physics(self, now_s: float, tool: Mapping[str, Sequence[float]]) -> None:
        for arm, t in list(self._grace.items()):  # a gripper that let go touches the block again once clear of it
            if now_s - t > GRACE_S or arm not in tool or self._clear(tool[arm]):
                del self._grace[arm]
        no_touch = set(self._grace) | self._holders()
        self.p, self.q, speed = self.physics.step(now_s, (self.p, self.q) if self.holder is not None else None, no_touch)
        if self.holder is not None:
            return
        r = self.current
        if self.p[2] < DESK_Z - BLOCK or (speed < SETTLED_SPEED and self._out_of_reach(r)):
            self.lost += 1  # off the desk, or out of reach: a new one where this round's lay
            self._lay(r.block)
            return
        if not self._landing:
            return
        if speed >= SETTLED_SPEED:
            self._still = None
            return
        self._still = self._still if self._still is not None else now_s
        if now_s - self._still < SETTLED_S:
            return
        self._landing = False  # landed: inside the square and lying on the desk, it is placed
        self._settled(now_s)

    def _settled(self, now_s: float) -> None:
        if self.in_zone() and self.p[2] < DESK_Z + LYING_Z * BLOCK:
            self._placed(now_s)
        else:
            self.drops += 1

    def _holders(self) -> set:
        return {self.holder} if self.holder is not None else set()

    def _clear(self, tp) -> bool:
        """a gripper that let go is clear of the block (it may touch it again)"""
        return math.dist(tp, self.p) > BLOCK

    def _out_of_reach(self, r) -> bool:
        return math.dist(self.p[:2], self.start[r.arm][:2]) > LOST_M

    def objects(self, tool: Mapping[str, Sequence[float]] | None = None) -> list[dict]:
        """what the headset and the 3D view draw: the green square on the desk, and the block (world frame)"""
        r = self.current
        out = []
        if r is not None:
            out.append({"kind": "box", "id": "zone", "p": [r.zone[0], r.zone[1], DESK_Z + 0.001], "q": [0, 0, 0, 1],
                        "size": [ZONE, ZONE, 0.002], "rgba": GREEN})
        out.append({"kind": "box", "id": "block", "p": list(self.p), "q": list(self.q), "size": [BLOCK] * 3, "rgba": YELLOW})
        return out

    def distance(self, tool: Mapping[str, Sequence[float]]) -> float | None:
        r = self.current
        return None if r is None or r.arm not in tool else math.dist(tool[r.arm], self.p)

    def status(self, now_s: float, tool: Mapping[str, Sequence[float]]) -> str:
        n = len(self.rounds)
        if self.t0 is None:
            return f"pick: hold a side grip to start; the first block is for the {self.current.arm} arm"
        if self.done_s is not None:
            return f"pick DONE in {self.done_s:.0f} s ({'PASS' if self.passed else 'over the time'}): it ends by itself in a few seconds"
        r = self.current
        k = n - sum(x.placed_s is None for x in self.rounds) + 1
        el = f" | {now_s - self.t0:.0f} s"
        if self.holder is not None:
            go = directions(self.p, (r.zone[0], r.zone[1], self.p[2]), self.operator_yaw)
            return (f"pick block {k}/{n}: carry it to the green square" + (f": move it {go}" if go else ": open the gripper (let go of the trigger)") + el)
        if r.arm not in tool:
            return f"pick block {k}/{n} with the {r.arm} arm" + el
        tp = tool[r.arm]
        if self._landing:
            return f"pick block {k}/{n}: let go - landing" + el
        if math.dist(tp[:2], self.p[:2]) <= GRASP_XY and abs(tp[2] - self.p[2]) <= GRASP_Z:
            return f"pick block {k}/{n}: the gripper is around it - close it (press the trigger)" + el
        go = directions(tp, self.p, self.operator_yaw)
        return f"pick block {k}/{n} with the {r.arm} arm, open gripper around it: move it {go}" + el

    @property
    def passed(self) -> bool:
        return self.done_s is not None and self.done_s <= PICK_LIMIT

    def result(self) -> dict:
        prev, each = 0.0, []
        for r in self.rounds:
            each.append({"arm": r.arm, "block_m": [round(v, 4) for v in r.block], "square_m": [round(v, 4) for v in r.zone],
                         "time_s": None if r.placed_s is None else round(r.placed_s - prev, 2)})
            prev = r.placed_s if r.placed_s is not None else prev
        return {"exercise": "pick", "passed": self.passed, "total_s": None if self.done_s is None else round(self.done_s, 2),
                "placed": sum(r.placed_s is not None for r in self.rounds), "blocks": len(self.rounds),
                "dropped_outside": self.drops, "lost": self.lost, "grasps": self.grasps, "held_by_safety_rules": self.held_events,
                "smoothness": self.smooth.result(self.held_events),
                "physics": self.physics is not None,
                "time_limit_s": PICK_LIMIT, "each": each, "written": time.strftime("%Y-%m-%d %H:%M:%S")}

    def summary(self) -> str:
        r = self.result()
        if r["total_s"] is None:
            return f"PRACTICE pick: {r['placed']} of {r['blocks']} blocks placed (not finished)."
        lost = f", knocked off or out of reach {r['lost']} time(s)" if r["lost"] else ""
        return (f"PRACTICE pick: all {r['blocks']} blocks placed in {r['total_s']:.0f} s, dropped outside the square "
                f"{r['dropped_outside']} time(s){lost}, held by a safety rule {r['held_by_safety_rules']} time(s): "
                f"{'PASS' if r['passed'] else f'not passed (over {PICK_LIMIT:.0f} s)'}.")

    def intro(self) -> str:
        return (f"PRACTICE pick: pick up the yellow block (open gripper around it, then press the trigger), carry it to the "
                f"green square and let go of the trigger. {len(self.rounds)} blocks; pass: all within {PICK_LIMIT:.0f} s.")


# ---- handover: pass a bar from one gripper to the other (training level 1, issue #16) ------------------------------------
BAR_L, BAR_W = 0.20, 0.035  # m: the bar's length and its square cross-section
BAR_GRASP_END = 0.01  # m: a gripper closing this close to an end (or past it) does not hold it
HAND_ZONE = (0.12, 0.30)  # m: the target rectangle (forward, sideways); the bar's middle within ZONE_IN of its middle counts
ZONE_IN = (0.05, 0.07)
HANDOVER_LIMIT = 360.0  # s for both rounds, to pass
REACH_X, REACH_Y = (-0.05, 0.55), 0.55  # m: a bar that settles outside this (x; y from the middle) is out of reach: laid out again
# Each round, from that arm's start (x forward, y toward the middle), m: the bar's middle on the desk at the start, lying
# toward the middle, and the target's middle on the OTHER arm's side (from that arm's start). 2026-12-23, the NERO
# simulation (tests/test_nero_handover_practice.py): the starting arm picks the bar by its own end, pointing down, and
# holds it up about 0.42 m out and 12-16 cm high, its gripper about 0.22 m from the middle; the other arm takes the far
# end with its gripper turned sideways (pointing down, the two wrists come too close), carries it to its side and lets it
# drop. Pointing-down handovers and sideways grasps on the desk were all stopped by the clearance rules there.
HAND_ROUNDS = (((0.04, 0.277), (0.04, 0.208)),)


@dataclass
class HandRound(Round):
    other: str = ""
    handed: bool = False  # both grippers held it at the same moment


@dataclass
class Handover(PickPlace):
    """a bar picked up by one arm, handed to the other (both grippers on it at once), and laid on the other arm's side"""

    second: str | None = None  # the arm that also holds it (the first holder carries it)
    handovers: int = 0
    not_handed: int = 0  # let go inside the target without a handover: does not count
    _off2: tuple = ((0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0))

    def __post_init__(self):
        if self.physics is not None:
            self.g_hold = self.physics.grip_for(BAR_W)
            self.g_grasp = self.physics.grip_for(BAR_W + 0.004)
            self.g_open = self.physics.grip_for(BAR_W + 0.02)
        if not self.rounds:
            arms = [a for a in ("left", "right") if a in self.start]
            if len(arms) == 2:
                for arm in arms:
                    other = arms[1] if arm == arms[0] else arms[0]
                    (x, y, _), (ox, oy, _) = self.start[arm], self.start[other]
                    inward, o_in = (1.0 if y < self.middle_y else -1.0), (1.0 if oy < self.middle_y else -1.0)
                    for (bx, by), (zx, zy) in HAND_ROUNDS:
                        self.rounds.append(HandRound(arm, (x + bx, y + inward * by), (ox + zx, oy + o_in * zy), other=other))
        if not self.rounds:
            raise ValueError("handover needs both arms")
        self._lay(self.rounds[0].block)

    def _lay(self, xy) -> None:  # lying toward the middle (its length along world y)
        self.p, self.q, self.holder, self.second = (xy[0], xy[1], DESK_Z + BAR_W / 2), (0.0, 0.0, 0.0, 1.0), None, None
        self._landing, self._still = False, None
        if self.physics is not None:
            self.physics.reset(self.p, self.q)

    def _holders(self) -> set:
        return {a for a in (self.holder, self.second) if a is not None}

    def grip_floor(self) -> dict:
        return {a: self.g_hold for a in self._holders()} if self.physics is not None else {}

    def in_zone(self) -> bool:
        r = self.current
        return (r is not None and self.holder is None and abs(self.p[0] - r.zone[0]) <= ZONE_IN[0]
                and abs(self.p[1] - r.zone[1]) <= ZONE_IN[1])

    def _out_of_reach(self, r) -> bool:
        return not (REACH_X[0] <= self.p[0] <= REACH_X[1]) or abs(self.p[1] - self.middle_y) > REACH_Y

    def _clear(self, tp) -> bool:
        loc = q_rot(q_conj(self.q), [b - a for a, b in zip(self.p, tp)])
        return abs(loc[0]) > BAR_W or abs(loc[1]) > BAR_L / 2 + BAR_W or abs(loc[2]) > BAR_W

    def around(self, tp) -> bool:
        """a gripper's tool point between the bar's sides (not at its ends)"""
        loc = q_rot(q_conj(self.q), [b - a for a, b in zip(self.p, tp)])
        return abs(loc[0]) <= GRASP_XY and abs(loc[1]) <= BAR_L / 2 - BAR_GRASP_END and abs(loc[2]) <= GRASP_Z

    def _grab(self, arm, tool, tool_q) -> tuple:
        tp, tq = tool[arm], tool_q.get(arm, (0.0, 0.0, 0.0, 1.0))
        inv = q_conj(tq)
        return (q_rot(inv, [b - a for a, b in zip(tp, self.p)]), q_mul(inv, self.q))

    def _let_go_here(self, now_s: float) -> None:
        """the bar was let go: with physics it falls and is judged once still; without, it lies down where it is"""
        if self.physics is not None:
            self._landing, self._still = True, None
            return
        self.p, self.q = (self.p[0], self.p[1], DESK_Z + BAR_W / 2), q_yaw(self.q)
        self._judge(now_s)

    def _judge(self, now_s: float) -> None:
        r = self.current
        if not self.in_zone():
            self.drops += 1
        elif r.handed:
            self._placed(now_s)
        else:
            self.not_handed += 1

    def update(self, now_s: float, tool: Mapping[str, Sequence[float]], held: Mapping[str, bool] | None = None,
               active: bool = True, tool_q: Mapping[str, Sequence[float]] | None = None,
               grip: Mapping[str, float] | None = None, **_) -> None:
        if self.done_s is not None:
            return
        if self.t0 is None:
            if not active:
                return
            self.t0 = now_s
        self.smooth.look(now_s, tool, _.get("clutch"))
        for arm, h in (held or {}).items():
            if h and not self._was_held.get(arm):
                self.held_events += 1
            self._was_held[arm] = bool(h)
        tool_q, grip = tool_q or {}, grip or {}
        if self.holder is not None and self.holder in tool:  # carried by the first holder
            tp, tq = tool[self.holder], tool_q.get(self.holder, (0.0, 0.0, 0.0, 1.0))
            self.p, self.q = tuple(a + b for a, b in zip(tp, q_rot(tq, self._off[0]))), q_mul(tq, self._off[1])
        r = self.current
        for arm, g in grip.items():
            if g is None or arm not in tool:
                continue
            if g >= self.g_open:
                if arm == self.second:
                    self.second = None
                    self._grace[arm] = now_s
                elif arm == self.holder:
                    self._grace[arm] = now_s
                    if self.second is not None:  # handed over: the other gripper has it now, where it is
                        self.holder, self.second = self.second, None
                        self._off = self._grab(self.holder, tool, tool_q)
                    else:
                        self.holder = None
                        self._let_go_here(now_s)
                self._open[arm] = True
            elif g <= self.g_grasp and self._open.get(arm):
                self._open[arm] = False  # closed: around the bar, it holds it; elsewhere it only closed
                if not self.around(tool[arm]):
                    continue
                if self.holder is None:
                    self.holder, self._off = arm, self._grab(arm, tool, tool_q)
                    self.grasps += 1
                    self._landing = False
                elif arm != self.holder and self.second is None:
                    self.second = arm
                    self.grasps += 1
                    if r is not None and arm == r.other and not r.handed:
                        r.handed = True
                        self.handovers += 1
            elif g <= self.g_grasp:
                self._open[arm] = False
        if self.physics is not None and self.done_s is None:
            self._physics(now_s, tool)

    def _settled(self, now_s: float) -> None:
        if self.p[2] < DESK_Z + LYING_Z * BLOCK:
            self._judge(now_s)

    def objects(self, tool: Mapping[str, Sequence[float]] | None = None) -> list[dict]:
        r = self.current
        out = []
        if r is not None:
            out.append({"kind": "box", "id": "zone", "p": [r.zone[0], r.zone[1], DESK_Z + 0.001], "q": [0, 0, 0, 1],
                        "size": [HAND_ZONE[0], HAND_ZONE[1], 0.002], "rgba": GREEN})
        out.append({"kind": "box", "id": "bar", "p": list(self.p), "q": list(self.q), "size": [BAR_W, BAR_L, BAR_W],
                    "rgba": YELLOW})
        return out

    def _ends(self) -> list:
        """the bar's two grasping places (each end, inside BAR_GRASP_END + 2 cm)"""
        k = BAR_L / 2 - BAR_GRASP_END - 0.02
        return [tuple(a + b for a, b in zip(self.p, q_rot(self.q, (0.0, s * k, 0.0)))) for s in (1.0, -1.0)]

    def status(self, now_s: float, tool: Mapping[str, Sequence[float]]) -> str:
        n = len(self.rounds)
        if self.t0 is None:
            return f"handover: hold a side grip to start; the {self.current.arm} arm picks up the bar first"
        if self.done_s is not None:
            return f"handover DONE in {self.done_s:.0f} s ({'PASS' if self.passed else 'over the time'}): it ends by itself in a few seconds"
        r = self.current
        k = n - sum(x.placed_s is None for x in self.rounds) + 1
        el = f" | {now_s - self.t0:.0f} s"
        head = f"handover {k}/{n}"
        if self._landing:
            return f"{head}: let go - landing" + el
        if self.holder is not None and self.second is not None:
            return f"{head}: both grippers hold it - now open the {self.holder} gripper" + el
        if self.holder is not None and r.handed:
            go = directions(self.p, (r.zone[0], r.zone[1], self.p[2]), self.operator_yaw)
            return f"{head}: carry it to the green rectangle" + (f": move it {go}" if go else ": let go over it") + el
        if self.holder is not None:  # the starting arm has it: the other takes the far end
            o = r.other
            if o not in tool:
                return f"{head}: hold it up; the {o} arm takes the other end" + el
            near = min(self._ends(), key=lambda e: math.dist(e, tool[o]))
            if self.around(tool[o]):
                return f"{head}: the {o} gripper is around it - close it" + el
            go = directions(tool[o], near, self.operator_yaw)
            return (f"{head}: hold it up near the middle; {o} arm, gripper turned sideways, to its end: move it {go}" + el)
        who = r.other if r.handed else r.arm
        if who not in tool:
            return f"{head}: pick up the bar with the {who} arm" + el
        if self.around(tool[who]):
            return f"{head}: the {who} gripper is around it - close it (press the trigger)" + el
        near = min(self._ends(), key=lambda e: math.dist(e, tool[who]))
        go = directions(tool[who], near, self.operator_yaw)
        why = "" if not self.not_handed else " (it counts only once both grippers held it)"
        return f"{head}: pick up the bar by its end with the {who} arm{why}: move it {go}" + el

    @property
    def passed(self) -> bool:
        return self.done_s is not None and self.done_s <= HANDOVER_LIMIT

    def result(self) -> dict:
        prev, each = 0.0, []
        for r in self.rounds:
            each.append({"from": r.arm, "to": r.other, "bar_m": [round(v, 4) for v in r.block], "target_m": [round(v, 4) for v in r.zone],
                         "time_s": None if r.placed_s is None else round(r.placed_s - prev, 2)})
            prev = r.placed_s if r.placed_s is not None else prev
        return {"exercise": "handover", "passed": self.passed, "total_s": None if self.done_s is None else round(self.done_s, 2),
                "placed": sum(r.placed_s is not None for r in self.rounds), "rounds": len(self.rounds), "handovers": self.handovers,
                "let_go_without_handover": self.not_handed, "dropped_outside": self.drops, "lost": self.lost,
                "grasps": self.grasps, "held_by_safety_rules": self.held_events,
                "smoothness": self.smooth.result(self.held_events), "physics": self.physics is not None,
                "time_limit_s": HANDOVER_LIMIT, "each": each, "written": time.strftime("%Y-%m-%d %H:%M:%S")}

    def summary(self) -> str:
        r = self.result()
        if r["total_s"] is None:
            return f"PRACTICE handover: {r['placed']} of {r['rounds']} bars handed over and placed (not finished)."
        return (f"PRACTICE handover: both bars handed over and placed in {r['total_s']:.0f} s, dropped outside the target "
                f"{r['dropped_outside']} time(s), held by a safety rule {r['held_by_safety_rules']} time(s): "
                f"{'PASS' if r['passed'] else f'not passed (over {HANDOVER_LIMIT:.0f} s)'}.")

    def intro(self) -> str:
        return (f"PRACTICE handover: pick up the yellow bar by its end and hold it up near the middle; with the other arm, "
                f"its gripper turned sideways, take the other end (both grippers closed on it), then open the first "
                f"gripper, carry the bar to the green rectangle on the other side and let go. {len(self.rounds)} bars; "
                f"pass: both within {HANDOVER_LIMIT:.0f} s.")


# ---- regrip: targets too far for one hand movement (training level 1, issue #17) --------------------------------------
REGRIP_ADVISE = 0.40  # m of hand movement in one grip from which the strip says to re-grip (a long reach is fine:
# on the first real try, 2026-12-22, hands went up to 53 cm in one grip, comfortably)
REGRIP_LIMIT = 180.0  # s for the whole exercise, to pass
# Each target, from the arm's start: (forward, toward the middle, up) m; one after the other 0.27-0.31 m apart, so
# 0.40-0.46 m of hand movement at the usual hand scale 0.667: two grips or more each. 2026-12-23, the NERO
# simulation (tests/test_nero_regrip.py): each met within 4 mm, both arms, gripper kept pointing down.
REGRIP_OFFSETS = ((0.0, 0.22, -0.16), (-0.06, -0.08, -0.16), (0.08, 0.15, -0.02))


@dataclass
class Regrip(Reach):
    """reach's balls, far apart: let go of the side grip, bring the hand back and grip again on the way"""

    scale: float = 0.667
    grips: int = 0
    longest_m: float = 0.0  # the longest stretch: the most the hand moved from where it gripped, in one grip
    stroke: dict = field(default_factory=dict)  # per arm: the hand's movement in this grip (m)
    _from: dict = field(default_factory=dict)  # per arm: the tool where this grip began
    _on: dict = field(default_factory=dict)
    taught: bool = False  # the long explanation was shown (it stays for the rest of that grip)
    _teaching: tuple | None = None  # (arm, grip number) during which it shows

    def __post_init__(self):
        if not self.targets:
            for arm in ("left", "right"):
                if arm not in self.start:
                    continue
                x, y, z = self.start[arm]
                inward = 1.0 if y < self.middle_y else -1.0
                for dx, dy, dz in REGRIP_OFFSETS:
                    self.targets.append(Target(arm, (x + dx, y + inward * dy, z + dz)))

    def update(self, now_s: float, tool: Mapping[str, Sequence[float]], held: Mapping[str, bool] | None = None,
               active: bool = True, clutch: Mapping[str, bool] | None = None, **_) -> None:
        """as reach; `clutch`: per arm, whether its side grip is held now (the stroke is measured from its start)"""
        if self.done_s is None and (self.t0 is not None or active):
            for arm, on in (clutch or {}).items():
                if arm not in tool:
                    continue
                if on and not self._on.get(arm):
                    self.grips += 1
                    self._from[arm] = tuple(tool[arm])
                self._on[arm] = bool(on)
                self.stroke[arm] = math.dist(tool[arm], self._from[arm]) / self.scale if on else 0.0
                self.longest_m = max(self.longest_m, self.stroke[arm])
        super().update(now_s, tool, held, active, clutch=clutch)

    def regrip_words(self) -> str:
        """the re-grip advice, when the current arm's hand has gone far in this grip"""
        t = self.current
        if t is None or self.stroke.get(t.arm, 0.0) < REGRIP_ADVISE:
            return ""
        here = (t.arm, self.grips)
        if not self.taught or self._teaching == here:
            self.taught, self._teaching = True, here
            return ("RE-GRIP: your hand has gone far - let go of the side grip (the arm stays where it is), bring your "
                    "hand back to a comfortable place, then hold the grip again and go on")
        return "re-grip: let go, bring your hand back, grip again"

    def status(self, now_s: float, tool: Mapping[str, Sequence[float]]) -> str:
        n = len(self.targets)
        if self.t0 is None:
            return f"regrip: hold a side grip to start; the first ball is for the {self.current.arm} arm"
        if self.done_s is not None:
            return f"regrip DONE in {self.done_s:.0f} s ({'PASS' if self.passed else 'not passed'}): it ends by itself in a few seconds"
        t = self.current
        d = self.distance(tool)
        tip = self.regrip_words()
        if d is not None and d <= TOL:
            where = " - HOLD IT THERE"
        elif d is not None:
            go = self.directions(tool)
            where = f", {d * 100:.0f} cm away" + (f": move it {go}" if go else "")
        else:
            where = ""
        k = n - sum(x.reached_s is None for x in self.targets) + 1
        return (f"regrip target {k}/{n} with the {t.arm} arm{where}" + (f" | {tip}" if tip else "")
                + f" | {now_s - self.t0:.0f} s")

    @property
    def passed(self) -> bool:
        return self.done_s is not None and self.done_s <= REGRIP_LIMIT

    def result(self) -> dict:
        r = super().result()
        r.update({"exercise": "regrip", "passed": self.passed, "grips": self.grips, "longest_stretch_m": round(self.longest_m, 3),
                  "hand_scale": self.scale, "time_limit_s": REGRIP_LIMIT})
        return r

    def intro(self) -> str:
        return (f"PRACTICE regrip: touch each ball with that arm's gripper tip and hold it {HOLD:g} s; they are far "
                f"apart. When your hand runs out of room, let go of the side grip (the arm stays), bring your hand "
                f"back and grip again. Pass: all {len(self.targets)} within {REGRIP_LIMIT:.0f} s.")

    def summary(self) -> str:
        r = self.result()
        if r["total_s"] is None:
            return f"PRACTICE regrip: {r['reached']} of {r['targets']} targets reached (not finished)."
        return (f"PRACTICE regrip: all {r['targets']} targets in {r['total_s']:.0f} s with {r['grips']} grips, the "
                f"longest stretch {r['longest_stretch_m'] * 100:.0f} cm of hand, held by a safety rule "
                f"{r['held_by_safety_rules']} time(s): {'PASS' if r['passed'] else f'not passed (over {REGRIP_LIMIT:.0f} s)'}.")


# ---- angle: arrive at the target turned and tilted the right way (training level 1, issue #15) --------------------------
ANGLE_TOL = 15.0  # deg: the gripper's pointing direction this close to the target's
WRIST_TOL = 15.0  # deg: its fingers' opening direction this close (either way round: the two fingers are alike)
ANGLE_LIMIT = 240.0  # s for the whole exercise, to pass
STICK, BAR = 0.12, 0.09  # m: the target's stick (the gripper's direction) and bar (where the fingers open)
# Each target, from that arm's start: (forward, toward the middle, up) m; the gripper's tilt from straight down
# forward and toward the middle (deg); the fingers' opening direction, turned about the vertical from sideways (deg,
# toward the front for the left arm, mirrored for the right). 2026-12-23, the NERO simulation (tests/test_nero_angle.py):
# its last joint stops the gripper pointing straighter down than about 22 deg forward there, or tilting back or out;
# a wrist turn of 90 deg is out of reach. These four are each met within 3 mm and 3 deg, by both arms.
ANGLE_TARGETS = (((0.0, 0.0, -0.03), 25.0, 0.0, 0.0),  # as it starts, a little lower and straighter: the warm-up
                 ((0.04, 0.0, -0.03), 30.0, 0.0, -45.0),  # the wrist turned
                 ((0.02, 0.04, 0.0), 30.0, 15.0, 30.0),  # tilted toward the middle, and turned the other way
                 ((0.08, 0.02, -0.04), 45.0, 0.0, 30.0))  # reaching forward, steeply


def frame_q(approach, jaw) -> tuple:
    """the turn (x, y, z, w) of a frame whose z is `approach` and whose y is `jaw` (made square to it)"""
    z = _unit(approach)
    y = _unit(tuple(j - _dot(jaw, z) * c for j, c in zip(jaw, z)))
    x = (y[1] * z[2] - y[2] * z[1], y[2] * z[0] - y[0] * z[2], y[0] * z[1] - y[1] * z[0])
    m = ((x[0], y[0], z[0]), (x[1], y[1], z[1]), (x[2], y[2], z[2]))
    tr = m[0][0] + m[1][1] + m[2][2]
    if tr > 0:
        s = 2.0 * math.sqrt(tr + 1.0)
        q = ((m[2][1] - m[1][2]) / s, (m[0][2] - m[2][0]) / s, (m[1][0] - m[0][1]) / s, s / 4)
    elif m[0][0] > m[1][1] and m[0][0] > m[2][2]:
        s = 2.0 * math.sqrt(1.0 + m[0][0] - m[1][1] - m[2][2])
        q = (s / 4, (m[0][1] + m[1][0]) / s, (m[0][2] + m[2][0]) / s, (m[2][1] - m[1][2]) / s)
    elif m[1][1] > m[2][2]:
        s = 2.0 * math.sqrt(1.0 + m[1][1] - m[0][0] - m[2][2])
        q = ((m[0][1] + m[1][0]) / s, s / 4, (m[1][2] + m[2][1]) / s, (m[0][2] - m[2][0]) / s)
    else:
        s = 2.0 * math.sqrt(1.0 + m[2][2] - m[0][0] - m[1][1])
        q = ((m[0][2] + m[2][0]) / s, (m[1][2] + m[2][1]) / s, s / 4, (m[1][0] - m[0][1]) / s)
    return _unit(q)


def _dot(a, b) -> float:
    return sum(x * y for x, y in zip(a, b))


def _unit(v) -> tuple:
    n = math.sqrt(_dot(v, v)) or 1.0
    return tuple(x / n for x in v)


def _deg(c: float) -> float:
    return math.degrees(math.acos(max(-1.0, min(1.0, c))))


@dataclass
class AngleTarget:
    arm: str
    p: tuple
    approach: tuple  # where the gripper points (its z), world frame
    jaw: tuple  # where its fingers open (its y)
    reached_s: float | None = None
    held_at: float | None = None
    off: list = field(default_factory=list)  # while held: (pointing off, wrist off) deg, for the score

    @property
    def q(self) -> tuple:
        return frame_q(self.approach, self.jaw)


@dataclass
class Angle:
    """targets with a direction: bring the gripper's tip there, pointing the target's way, its fingers opening along the
    target's bar, and hold it HOLD s. From each arm's starting tool position (world frame, m)."""

    start: Mapping[str, Sequence[float]]
    middle_y: float = 0.0
    operator_yaw: float = 0.0
    targets: list = field(default_factory=list)
    t0: float | None = None
    done_s: float | None = None
    held_events: int = 0
    _was_held: dict = field(default_factory=dict)
    _now: dict = field(default_factory=dict)  # the last look: distance, pointing off, wrist off, and which way to go
    smooth: Smoothness = field(default_factory=Smoothness)

    def __post_init__(self):
        if not self.targets:
            for arm in ("left", "right"):
                if arm not in self.start:
                    continue
                x, y, z = self.start[arm]
                inward = 1.0 if y < self.middle_y else -1.0
                for (dx, dy, dz), fwd, side, wrist in ANGLE_TARGETS:
                    a = (math.tan(math.radians(fwd)), inward * math.tan(math.radians(side)), -1.0)
                    w = math.radians(wrist) * inward
                    jaw, a = (-math.sin(w), math.cos(w), 0.0), _unit(a)  # sideways (world y) turned about the vertical,
                    jaw = _unit(tuple(j - _dot(jaw, a) * c for j, c in zip(jaw, a)))  # then made square to the pointing
                    self.targets.append(AngleTarget(arm, (x + dx, y + inward * dy, z + dz), a, jaw))

    @property
    def current(self) -> AngleTarget | None:
        return next((t for t in self.targets if t.reached_s is None), None)

    def offsets(self, tool, tool_q) -> tuple | None:
        """(distance m, pointing off deg, wrist off deg) of the current target's arm, or None"""
        t = self.current
        if t is None or t.arm not in tool or t.arm not in tool_q:
            return None
        q = tool_q[t.arm]
        a, j = q_rot(q, (0.0, 0.0, 1.0)), q_rot(q, (0.0, 1.0, 0.0))
        return math.dist(tool[t.arm], t.p), _deg(_dot(a, t.approach)), _deg(abs(_dot(j, t.jaw)))

    def update(self, now_s: float, tool: Mapping[str, Sequence[float]], held: Mapping[str, bool] | None = None,
               active: bool = True, tool_q: Mapping[str, Sequence[float]] | None = None, **_) -> None:
        if self.done_s is not None:
            return
        if self.t0 is None:
            if not active:
                return
            self.t0 = now_s
        self.smooth.look(now_s, tool, _.get("clutch"))
        for arm, h in (held or {}).items():
            if h and not self._was_held.get(arm):
                self.held_events += 1
            self._was_held[arm] = bool(h)
        t, o = self.current, self.offsets(tool, tool_q or {})
        self._now = {}
        if t is None or o is None:
            return
        d, point, wrist = o
        self._now = {"d": d, "point": point, "wrist": wrist, "tool": tuple(tool[t.arm]), "q": tuple((tool_q or {})[t.arm])}
        if d > TOL or point > ANGLE_TOL or wrist > WRIST_TOL:
            t.held_at, t.off = None, []
            return
        if t.held_at is None:
            t.held_at = now_s
        t.off.append((point, wrist))
        if now_s - t.held_at >= HOLD:
            t.reached_s = now_s - self.t0
            if self.current is None:
                self.done_s = t.reached_s

    def objects(self, tool: Mapping[str, Sequence[float]] | None = None) -> list[dict]:
        """the target: a stick along the way the gripper must point (it ends at the tip's place) and a bar across it
        where the fingers must open; green once all three are right"""
        t = self.current
        if t is None:
            return []
        n = self._now
        ok = bool(n) and n["d"] <= TOL and n["point"] <= ANGLE_TOL and n["wrist"] <= WRIST_TOL
        col = GREEN if ok else BLUE if t.arm == "left" else ORANGE
        col = (col[0], col[1], col[2], 0.8)
        q = list(t.q)
        stick = [p - a * STICK / 2 for p, a in zip(t.p, t.approach)]
        return [{"kind": "box", "id": "angle_stick", "p": stick, "q": q, "size": [0.012, 0.012, STICK], "rgba": col},
                {"kind": "box", "id": "angle_bar", "p": list(t.p), "q": q, "size": [0.012, BAR, 0.012], "rgba": col},
                {"kind": "ball", "id": "angle_tip", "p": list(t.p), "r": 0.012, "rgba": col}]

    def distance(self, tool: Mapping[str, Sequence[float]]) -> float | None:
        return self._now.get("d")

    def turn_words(self) -> str:
        """which way to tilt and turn the gripper, in the operator's words"""
        t, n = self.current, self._now
        if t is None or not n:
            return ""
        out = []
        if n["point"] > ANGLE_TOL:
            a = q_rot(n["q"], (0.0, 0.0, 1.0))
            swing = tuple(x - y for x, y in zip(t.approach, a))  # where the tip must swing to
            c, s = math.cos(math.radians(self.operator_yaw)), math.sin(math.radians(self.operator_yaw))
            fwd, left = c * swing[0] + s * swing[1], -s * swing[0] + c * swing[1]
            way = ("forward" if fwd > 0 else "back") if abs(fwd) >= abs(left) else ("left" if left > 0 else "right")
            out.append(f"tilt {n['point']:.0f} deg off: swing the tip {way}")
        if n["wrist"] > WRIST_TOL:
            j = q_rot(n["q"], (0.0, 1.0, 0.0))
            jt = t.jaw if _dot(j, t.jaw) >= 0 else tuple(-v for v in t.jaw)
            a = q_rot(n["q"], (0.0, 0.0, 1.0))
            cross = (j[1] * jt[2] - j[2] * jt[1], j[2] * jt[0] - j[0] * jt[2], j[0] * jt[1] - j[1] * jt[0])
            # a turn about the pointing direction: seen from behind the gripper (from above when it points down),
            # positive is clockwise
            way = "clockwise" if _dot(cross, a) > 0 else "anticlockwise"
            out.append(f"wrist {n['wrist']:.0f} deg off: turn it {way} (seen from above)")
        return ", ".join(out)

    def status(self, now_s: float, tool: Mapping[str, Sequence[float]]) -> str:
        n = len(self.targets)
        if self.t0 is None:
            return f"angle: hold a side grip to start; the first target is for the {self.current.arm} arm"
        if self.done_s is not None:
            return f"angle DONE in {self.done_s:.0f} s ({'PASS' if self.passed else 'over the time'}): it ends by itself in a few seconds"
        t, k = self.current, self._now
        el = now_s - self.t0
        where = ""
        if k:
            if k["d"] > TOL:
                go = directions(k["tool"], t.p, self.operator_yaw)
                where = f", {k['d'] * 100:.0f} cm away: move it {go}" if go else f", {k['d'] * 100:.0f} cm away"
            turn = self.turn_words()
            where += f"; {turn}" if turn else (" - HOLD IT THERE" if k["d"] <= TOL else "")
        return f"angle target {n - sum(x.reached_s is None for x in self.targets) + 1}/{n} with the {t.arm} arm{where} | {el:.0f} s"

    @property
    def passed(self) -> bool:
        return self.done_s is not None and self.done_s <= ANGLE_LIMIT

    def result(self) -> dict:
        prev, each, offs = 0.0, [], []
        for t in self.targets:
            mp = sum(o[0] for o in t.off) / len(t.off) if t.reached_s is not None and t.off else None
            mw = sum(o[1] for o in t.off) / len(t.off) if t.reached_s is not None and t.off else None
            if mp is not None:
                offs.append((mp, mw))
            each.append({"arm": t.arm, "target_m": [round(v, 4) for v in t.p], "pointing": [round(v, 3) for v in t.approach],
                         "time_s": None if t.reached_s is None else round(t.reached_s - prev, 2),
                         "pointing_off_deg": None if mp is None else round(mp, 1), "wrist_off_deg": None if mw is None else round(mw, 1)})
            prev = t.reached_s if t.reached_s is not None else prev
        return {"exercise": "angle", "passed": self.passed, "total_s": None if self.done_s is None else round(self.done_s, 2),
                "reached": sum(t.reached_s is not None for t in self.targets), "targets": len(self.targets),
                "pointing_off_deg": round(sum(o[0] for o in offs) / len(offs), 1) if offs else None,
                "wrist_off_deg": round(sum(o[1] for o in offs) / len(offs), 1) if offs else None,
                "held_by_safety_rules": self.held_events,
                "smoothness": self.smooth.result(self.held_events), "time_limit_s": ANGLE_LIMIT, "tolerance_m": TOL,
                "angle_tolerance_deg": ANGLE_TOL, "wrist_tolerance_deg": WRIST_TOL, "hold_s": HOLD,
                "each": each, "written": time.strftime("%Y-%m-%d %H:%M:%S")}

    def intro(self) -> str:
        return (f"PRACTICE angle: bring the gripper's tip to the end of the stick, pointing along the stick, its fingers "
                f"opening along the bar, and hold it {HOLD:g} s (blue = left arm, orange = right arm; green = right). "
                f"Pass: all {len(self.targets)} within {ANGLE_LIMIT:.0f} s.")

    def summary(self) -> str:
        r = self.result()
        if r["total_s"] is None:
            return f"PRACTICE angle: {r['reached']} of {r['targets']} targets reached (not finished)."
        return (f"PRACTICE angle: all {r['targets']} targets in {r['total_s']:.0f} s, on average {r['pointing_off_deg']:.0f} deg "
                f"off in pointing and {r['wrist_off_deg']:.0f} deg at the wrist, held by a safety rule "
                f"{r['held_by_safety_rules']} time(s): {'PASS' if r['passed'] else f'not passed (over {ANGLE_LIMIT:.0f} s)'}.")


PHYSICS_SIZE = {"pick": (BLOCK, BLOCK, BLOCK), "handover": (BAR_W, BAR_L, BAR_W)}  # the object's box (m) with physics


def make(name: str, start: Mapping[str, Sequence[float]], middle_y: float = 0.0, operator_yaw: float = 0.0,
         physics=None, scale: float = 0.667):
    """physics: for pick and handover, a nero_physics.BlockWorld of PHYSICS_SIZE[name] (or None: the block drops
    straight down when let go). scale: the session's hand scale (tool movement per hand movement; regrip)"""
    if name == "reach":
        return Reach(start, middle_y, operator_yaw)
    if name == "pick":
        return PickPlace(start, middle_y, operator_yaw, physics=physics)
    if name == "angle":
        return Angle(start, middle_y, operator_yaw)
    if name == "handover":
        return Handover(start, middle_y, operator_yaw, physics=physics)
    if name == "regrip":
        return Regrip(start, middle_y, operator_yaw, scale=scale)
    raise ValueError(f"no exercise '{name}' (there are: {', '.join(EXERCISES)})")


def summary(ex) -> str:
    """the exercise's summary (the smoothness mark is kept in the result, not shown until tuned: issue #69)"""
    return ex.summary()


# ---- the practice panel in the headset (issue #65): the task, how far along, and the result --------------------------
END_AFTER_S = 10.0  # s after an exercise is done that the session ends by itself (a simulation)


def panel(ex, now_s: float, tool: Mapping[str, Sequence[float]], ends_in: float | None = None) -> dict:
    """what the headset's practice panel shows: the exercise, its task, its progress and the next step, the time
    against its limit, and once done whether it passed, its result and when the session ends"""
    r = ex.result()
    done = ex.done_s is not None
    k = r.get("reached", r.get("placed", 0))
    n = r.get("targets", r.get("blocks", r.get("rounds", 0)))
    t = ex.done_s if done else (now_s - ex.t0 if ex.t0 is not None else 0.0)
    return {"name": r.get("exercise", ""), "task": ex.intro().split(": ", 1)[-1], "k": k, "n": n,
            "now": "" if done else re.sub(r" \| \d+ s$", "", ex.status(now_s, tool)),
            "t": round(t), "limit": r.get("time_limit_s"), "started": ex.t0 is not None, "done": done,
            "passed": bool(r.get("passed")), "result": ex.summary().split(": ", 1)[-1] if done else "",
            "ends_in": None if ends_in is None else max(0, math.ceil(ends_in))}


def save(ex, path, operator: str = "") -> None:
    """the exercise's result, with who practised (scripts/teleop asks the name; training.py reads it, issue #45)"""
    r = dict(ex.result())
    if operator:
        r["operator"] = operator
    with open(path, "w") as f:
        json.dump(r, f, indent=1)
