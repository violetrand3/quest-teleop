"""Bimanual NERO: two SIMULATED arms behind the interface yam_control drives. NO HARDWARE.

The model is RoboCore's compiled cell of the lab (`--cell build/cell/<hash>`, its scene.xml): both arms at their
bases, the grippers on their calibrated mounts, the wrist camera brackets, the desk and the ext camera. RoboCore's
test blocks (free bodies) are left out. The arms are in the world (bench) frame already.

As in yam_sim: the simulated arms put the joints straight at each command (no motor dynamics), so a simulation shows
what the control decides, not how smoothly the real arms would follow.

Kinematics: mink's damped least-squares IK toward the tool target (the gripper's `tcp` site), started from the arm's
last command, inside the joint ranges less joint_margin. The NERO has 7 joints, one more than a pose needs: a light
posture task settles the spare one, so the elbow does not wander: its target is the arm's own joints moved toward
the ready pose by at most POSTURE_STEP, so an elbow that has drifted comes back a little at a time, never in one jump.
Clearance: one MuJoCo model of the whole cell (its collision shapes, RoboCore's); a pair of parts is a problem when
  - the two arms come closer than lim.clearance (fingertips: lim.tip_gap; the two grippers: lim.gripper_gap when set),
  - an arm part comes closer to the desk ("the table", as on the YAM) than lim.clearance (fingertips: touching is
    allowed, pressing in is not; the base stands on it),
  - an arm part comes closer to the ext camera than lim.clearance,
  - two parts of the same arm overlap by more than 1 mm (the cell's own exclusions and neighbouring links aside).
An arm can be left out of a session (`used`, NERO_ARMS=right: issue #185): it is never commanded, and it stays an
obstacle where it is measured, or, while it does not report (set_blocked), as a box around its rest pose
(nero_setup.REST, BLOCK_MARGIN); problems among its own parts, or with the desk, are not the session's.
"""

from __future__ import annotations

import functools
import math
import os
import threading
from pathlib import Path
from typing import Mapping, Sequence

import mink
import mujoco
import numpy as np

from nero_setup import BLOCK_J1_SWING, BLOCK_MARGIN, READY, REST
from yam_setup import ArmSetup, Limits

N_ARM = 7
IK_SETTLED = 5e-6  # rad: an IK iteration that moves every joint less than this has settled
POSTURE_COST = 0.02  # the posture task's weight per joint (the tool's pose: 1)
# Joints 1 and 3: their weight in the posture task (NERO_ELBOW_PULL_COST; POSTURE_COST = the old behaviour). Taking a
# bag to the bin left of the left arm, the hand turns the gripper to where joint 7 is near its end stop; joints 1 and 3
# then turn far opposite ways to give the rest of the angle (-64 and +109 deg), and the light pull never brought them
# back over the tray: the arm stayed stiff and twisted, and demos were saved that way (issue #163). The pull on them
# grows from POSTURE_COST to ELBOW_PULL_COST as the further of the two goes from ELBOW_PULL_FROM to ELBOW_PULL_FULL deg
# away from ready. Replayed through all 284 left-arm demos of 23-25 Dec (2026-12-25): demos saved twisted 62 -> 12, the
# seconds spent twisted over the tray 1940 -> 598; in the demos that never twisted, the gripper's position followed as
# closely (4.2 mm on average, was 4.4) and its angle 3.60 deg off on average (was 3.53). Ramping from 40 to 60 deg left
# 27 saved twisted; the full pull everywhere, 10, but the angle 3.92 deg off.
ELBOW_PULL_COST = float(os.environ.get("NERO_ELBOW_PULL_COST", "0.1"))
ELBOW_PULL_FROM, ELBOW_PULL_FULL = math.radians(15.0), math.radians(35.0)
ELBOW_JOINTS = (0, 2)  # joints 1 and 3
# The posture task's target: the arm's own joints, moved toward ready by at most this much per joint in one solve (rad;
# NERO_POSTURE_STEP_DEG). Aimed straight at ready, the spare joint jumped all the way back in one step: from an elbow
# that had drifted far (joint 3 at 91 deg, joint 1 at -72 deg, 2026-12-25), every answer swung joint 3 by ~87 deg,
# joint_step refused each one, and the arm held for good. Moved a little at a time, it comes back while following.
POSTURE_STEP = math.radians(float(os.environ.get("NERO_POSTURE_STEP_DEG", "0.5")))
# ELBOW TWISTED (issue #164): joints 1 and 3 turned opposite ways, the smaller of the two past TWIST_WARN_DEG; the
# warning goes again under TWIST_CLEAR_DEG. In the left arm's 284 demos of 23-25 Dec it would have shown in 31, for a
# median of 6 s, and was still showing when 3 of them were saved.
TWIST_WARN_DEG, TWIST_CLEAR_DEG = 40.0, 35.0
SELF_OVERLAP = -0.001
TIPS = {"tool/left_pad", "tool/right_pad", "tool/left_finger", "tool/right_finger"}
# 2026-12-17: the fingertips may go this far below the desk in the model before "pressing into the table" (m). At 0 a
# tube lying flat in the printer's exit tray could not be reached: there, at the edge of the right arm's reach, the wrist
# cannot point the gripper straight down, the lower fingertip met the desk with the gripper's middle still ~1.5 cm up.
# The real desk (or the tray's floor) still stops the fingers; NERO_TIP_SINK=0 restores the old rule.
TIP_SINK = float(os.environ.get("NERO_TIP_SINK", "0.008"))
FIXED = {"bench_0": "table", "ext/cam": "ext camera"}  # the desk is "the table", as yam_control names it (its desk rules look for that word)


def pose_to_T(pose: Sequence) -> np.ndarray:
    (x, y, z), (qx, qy, qz, qw) = pose
    T = np.eye(4)
    T[:3, :3] = [[1 - 2 * (qy * qy + qz * qz), 2 * (qx * qy - qz * qw), 2 * (qx * qz + qy * qw)],
                 [2 * (qx * qy + qz * qw), 1 - 2 * (qx * qx + qz * qz), 2 * (qy * qz - qx * qw)],
                 [2 * (qx * qz - qy * qw), 2 * (qy * qz + qx * qw), 1 - 2 * (qx * qx + qy * qy)]]  # fmt: skip
    T[:3, 3] = (x, y, z)
    return T


def T_to_pose(T: np.ndarray) -> tuple:
    q = np.empty(4)
    mujoco.mju_mat2Quat(q, np.ascontiguousarray(T[:3, :3]).flatten())  # (w, x, y, z)
    return (tuple(float(v) for v in T[:3, 3]), (float(q[1]), float(q[2]), float(q[3]), float(q[0])))


def cell_spec(cell: Path) -> mujoco.MjSpec:
    """RoboCore's cell without its test blocks (bodies with a free joint), not compiled yet (nero_physics.py adds its own)"""
    xml = Path(cell) / "scene.xml"
    if not xml.is_file():
        raise FileNotFoundError(f"{xml} does not exist: --cell names RoboCore's compiled cell folder (build/cell/<hash>)")
    spec = mujoco.MjSpec.from_file(str(xml))
    for b in list(spec.bodies):
        if b.name and any(j.type == mujoco.mjtJoint.mjJNT_FREE for j in b.joints):
            spec.delete(b)
    return spec


def load_cell(cell: Path) -> mujoco.MjModel:
    """RoboCore's compiled cell without its test blocks (bodies with a free joint)."""
    return cell_spec(cell).compile()


def _one_at_a_time(f):
    """The MuJoCo data these methods share (the IK's and FK's configurations, the clearance model) is used by one
    thread at a time. The control step (scheduler thread) and the status line (main thread: the saved routes' "where
    is the arm") both call fk; at the same time on one MjData, mink's update raced (2026-12-11, 21:39: "mj_makeConstraint:
    nefc under-allocation", the live program died in the middle of a session)."""

    @functools.wraps(f)
    def g(self, *a, **k):
        with self._mj:
            return f(self, *a, **k)

    return g


class SimNeroPair:
    sim = True
    n_arm = N_ARM

    def __init__(self, arms: Sequence[ArmSetup], lim: Limits, cell: Path, ik_iters: int = 15,  # 15: the slowest steps stay under half the 20 ms period
                 used: Sequence[str] | None = None):
        self._mj = threading.RLock()  # see _one_at_a_time
        self.lim, self.ik_iters = lim, ik_iters
        self.arms = {a.name: a for a in arms}
        self.names = tuple(self.arms)
        # the arms this session drives (all of them, or NERO_ARMS=right: the right one); the others are left out (#185)
        self.used = tuple(used) if used else self.names
        if not self.used or any(n not in self.names for n in self.used):
            raise ValueError(f"the arms used must be some of {self.names}, not {used}")
        self.left_out = tuple(n for n in self.names if n not in self.used)
        self.blocked = {n: False for n in self.names}  # an arm left out that does not report: its rest area instead
        self.cell = Path(cell)
        self.model = load_cell(cell)
        m = self.model
        jid = lambda n: mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_JOINT, n)  # noqa: E731
        self.qadr, self.dadr, self.fadr, self.site = {}, {}, {}, {}
        for n in self.names:
            ids = [jid(f"{n}/joint{i + 1}") for i in range(N_ARM)]
            fids = [jid(f"{n}/tool/left_finger"), jid(f"{n}/tool/right_finger")]
            if min(ids + fids) < 0:
                raise ValueError(f"the cell has no arm '{n}' with joints joint1..joint7 and a gripper")
            self.qadr[n] = [int(m.jnt_qposadr[j]) for j in ids]
            self.dadr[n] = [int(m.jnt_dofadr[j]) for j in ids]
            self.fadr[n] = [int(m.jnt_qposadr[j]) for j in fids]
            self.site[n] = f"{n}/tool/tcp"
        self.last_link = {n: int(m.jnt_bodyid[jid(f"{n}/joint{N_ARM}")]) for n in self.names}
        self.base_body = {n: int(m.body_parentid[m.jnt_bodyid[jid(f"{n}/joint1")]]) for n in self.names}
        any_arm = self.names[0]
        self.ranges = [tuple(float(v) for v in m.jnt_range[jid(f"{any_arm}/joint{i + 1}")]) for i in range(N_ARM)]
        self.slide = tuple(float(v) for v in m.jnt_range[jid(f"{any_arm}/tool/left_finger")])
        # The neutral configuration every IK and FK starts from: both arms ready, grippers closed. An arm's IK moves
        # only its own joints (the others do not change its tool), and the other arm's place does not matter to it.
        self.q0 = np.array(m.qpos0)
        for n in self.names:
            self.q0[self.qadr[n]] = READY
        # IK limits: every arm joint joint_margin inside its range (the fingers' 0.05 m travel stays as it is)
        self.lm = load_cell(cell)
        for n in self.names:
            for i in range(N_ARM):
                j = jid(f"{n}/joint{i + 1}")
                self.lm.jnt_range[j] = (self.lm.jnt_range[j][0] + lim.joint_margin, self.lm.jnt_range[j][1] - lim.joint_margin)
        self.ik_limits = [mink.ConfigurationLimit(self.lm)]
        self.cfg = {n: mink.Configuration(m, self.q0.copy()) for n in self.names}
        self.posture = {}
        for n in self.names:
            cost = np.zeros(m.nv)
            cost[self.dadr[n]] = POSTURE_COST
            t = mink.PostureTask(m, cost=cost)
            t.set_target(self.q0)
            self.posture[n] = t
        self.state = {n: list(READY) + [1.0] for n in self.names}
        self._twisted: set[str] = set()  # the arms whose ELBOW TWISTED warning shows (elbow_twist)
        self._build_clearance_model()

    # --- the interface yam_control uses ----------------------------------------------------------------------
    def joint_ranges(self, name: str) -> list[tuple[float, float]]:
        return list(self.ranges)

    def joints(self, name: str) -> list[float]:
        return list(self.state[name])

    def command(self, name: str, q: Sequence[float]) -> None:
        if name not in self.used:
            raise RuntimeError(f"the {name} arm is left out of this session: it is never commanded")
        self.state[name] = [float(v) for v in q]

    def _full(self, name: str, q7: Sequence[float], grip: float = 0.0, base: np.ndarray | None = None) -> np.ndarray:
        q = (self.q0 if base is None else base).copy()
        q[self.qadr[name]] = q7[:N_ARM]
        q[self.fadr[name]] = self.slide[0] + grip * (self.slide[1] - self.slide[0])
        return q

    @_one_at_a_time
    def fk(self, name: str, q7: Sequence[float]) -> tuple:
        c = self.cfg[name]
        c.update(self._full(name, q7))
        return T_to_pose(c.get_transform_frame_to_world(self.site[name], "site").as_matrix())

    @_one_at_a_time
    def elbow_twist(self, name: str, q7: Sequence[float]) -> float | None:
        """The arm's elbow twist in deg (joints 1 and 3 turned opposite ways: the smaller of the two), while it is
        past TWIST_WARN_DEG (and until it is back under TWIST_CLEAR_DEG); else None."""
        j1, j3 = math.degrees(q7[0]), math.degrees(q7[2])
        twist = min(abs(j1), abs(j3)) if j1 * j3 < 0 else 0.0
        was = name in self._twisted
        if twist > TWIST_WARN_DEG or (was and twist > TWIST_CLEAR_DEG):
            self._twisted.add(name)
            return twist
        self._twisted.discard(name)
        return None

    def wrist_push(self, name: str, q7: Sequence[float], margin: float = 0.0) -> tuple[float, tuple]:
        """-> (how far (m) the last link is out of its box made `margin` smaller, the move (world frame, m) that would
        bring it back in). The distance is the helper's: the largest over the axes. (0, zeros) inside, or without a box."""
        box = self.arms[name].wrist_box
        if box is None:
            return 0.0, (0.0, 0.0, 0.0)
        c = self.cfg[name]
        c.update(self._full(name, q7))
        d, base = c.data, self.base_body[name]
        R = d.xmat[base].reshape(3, 3)
        p = R.T @ (d.xpos[self.last_link[name]] - d.xpos[base])
        back = np.maximum(np.array(box[0]) + margin - p, 0.0) - np.maximum(p - np.array(box[1]) + margin, 0.0)
        return float(np.max(np.abs(back))), tuple(float(v) for v in R @ back)

    def _posture_cost(self, name: str, q_arm) -> np.ndarray:
        """The posture task's weights for this solve: POSTURE_COST, joints 1 and 3 more the further they are twisted."""
        cost = np.zeros(self.model.nv)
        cost[self.dadr[name]] = POSTURE_COST
        far = max(abs(float(q_arm[i]) - READY[i]) for i in ELBOW_JOINTS)
        w = min(1.0, max(0.0, (far - ELBOW_PULL_FROM) / (ELBOW_PULL_FULL - ELBOW_PULL_FROM)))
        for i in ELBOW_JOINTS:
            cost[self.dadr[name][i]] = POSTURE_COST + w * (ELBOW_PULL_COST - POSTURE_COST)
        return cost

    @_one_at_a_time
    def solve(self, name: str, pose: Sequence, q7_init: Sequence[float], orientation_cost: float = 1.0) -> tuple[list[float], float, float]:
        """-> (joints, position error m, orientation error rad). orientation_cost < 1 lets the orientation give way
        to the position when both cannot be reached."""
        c = self.cfg[name]
        # a start outside the IK's limits (an arm switched on past a joint's margin) would make the step unsolvable:
        # the IK starts from the nearest inside them; joint_step keeps the real start's rule (may come back, not go further)
        q_init = [min(max(v, lo + self.lim.joint_margin), hi - self.lim.joint_margin) for v, (lo, hi) in zip(q7_init[:N_ARM], self.ranges)]
        c.update(self._full(name, q_init))
        q_arm = np.array(q_init)
        self.posture[name].set_cost(self._posture_cost(name, q_arm))
        self.posture[name].set_target(self._full(name, q_arm + np.clip(np.array(READY) - q_arm, -POSTURE_STEP, POSTURE_STEP)))
        task = mink.FrameTask(frame_name=self.site[name], frame_type="site", position_cost=1.0,
                              orientation_cost=orientation_cost, lm_damping=1.0)  # fmt: skip
        task.set_target(mink.SE3.from_matrix(pose_to_T(pose)))
        tasks = [task, self.posture[name]]
        err = task.compute_error(c)
        size, stuck = float(np.linalg.norm(err)), 0
        for k in range(self.ik_iters):
            # the tool on target: done, but after at least one iteration, so the posture pull still acts when the hand
            # holds still (it never did: a twisted elbow stayed twisted for as long as the hand did not move, #163)
            if k and np.linalg.norm(err[:3]) <= 1e-4 and np.linalg.norm(err[3:]) <= 1e-4:
                break
            vel = mink.solve_ik(c, tasks, 0.01, "quadprog", damping=1e-4, limits=self.ik_limits)
            c.integrate_inplace(vel, 0.01)
            err = task.compute_error(c)
            if float(np.max(np.abs(vel))) * 0.01 < IK_SETTLED:
                break
            # A pose out of reach is never met; the error then shrinks by less and less. Two iterations in a row that
            # take off under 2% of it: settled (the out-of-reach steps otherwise ran all the iterations, three solves
            # per arm, and the slowest control steps took 16 ms of the 20)
            now = float(np.linalg.norm(err))
            stuck = stuck + 1 if now > size * 0.98 else 0
            size = now
            if stuck >= 2:
                break
        return [float(v) for v in c.q[self.qadr[name]]], float(np.linalg.norm(err[:3])), float(np.linalg.norm(err[3:]))

    def _set_clearance(self, q_by_name: Mapping[str, Sequence[float]]) -> None:
        d = self.cd
        for n, q in q_by_name.items():
            d.qpos[self.qadr[n]] = q[:N_ARM]
            g = q[N_ARM] if len(q) > N_ARM else 0.0
            d.qpos[self.fadr[n]] = self.slide[0] + g * (self.slide[1] - self.slide[0])
        # positions and contacts only (mj_forward would also work out the dynamics, which nothing here uses)
        mujoco.mj_kinematics(self.cm, d)
        mujoco.mj_collision(self.cm, d)

    @_one_at_a_time
    def clearance_problems(self, q_by_name: Mapping[str, Sequence[float]]) -> dict[str, float]:
        self._set_clearance(q_by_name)
        out: dict[str, float] = {}
        d = self.cd
        for c in d.contact[: d.ncon]:
            a, b = self.cm_part[c.geom1], self.cm_part[c.geom2]
            if a > b:
                a, b = b, a
            what = self._judge(a, b, float(c.dist))
            if what and (what not in out or c.dist < out[what]):
                out[what] = float(c.dist)
        return out

    @_one_at_a_time
    def approach_direction(self, q_by_name: Mapping[str, Sequence[float]], name: str) -> tuple | None:
        """As yam_sim: the direction (unit vector, world frame) in which arm `name` gets further from the OTHER arm
        where the two are closest and closer than allowed; None if they are not."""
        self._set_clearance(q_by_name)
        d, best = self.cd, None
        for c in d.contact[: d.ncon]:
            a, b = self.cm_part[c.geom1], self.cm_part[c.geom2]
            if name not in (a[0], b[0]) or "" in (a[0], b[0]) or a[0] == b[0]:
                continue
            if self._judge(*((a, b) if a <= b else (b, a)), float(c.dist)) and (best is None or c.dist < best[0]):
                sign = -1.0 if a[0] == name else 1.0  # the normal points from geom1 to geom2
                best = (float(c.dist), tuple(sign * float(v) for v in c.frame[:3]))
        return best[1] if best else None

    def rest(self, name: str) -> list[float]:
        """Where a session ends: the ready pose (the real arms are parked by the lab's helper afterwards)."""
        return list(READY)

    def place(self, name: str, q: Sequence[float]) -> None:
        """Put a simulated arm somewhere (test set-up; an arm left out too). Not part of the arm interface."""
        self.state[name] = [float(v) for v in q]

    @_one_at_a_time
    def set_blocked(self, name: str, on: bool) -> None:
        """An arm left out of the session that does not report where it is (on), or does again (off): the clearance
        check then keeps the used arms out of the box around its rest pose, instead of away from its parts."""
        if name not in self.left_out:
            raise ValueError(f"only an arm left out of the session can be blocked, not the {name} arm")
        if self.blocked[name] == bool(on):
            return
        self.blocked[name] = bool(on)
        m = self.cm
        for g, (ct, ca) in self._arm_geoms[name].items():
            m.geom_contype[g], m.geom_conaffinity[g] = (0, 0) if on else (ct, ca)
        g, (ct, ca) = self._box_geom[name]
        m.geom_contype[g], m.geom_conaffinity[g] = (ct, ca) if on else (0, 0)

    def rest_area(self, name: str) -> tuple[tuple, tuple]:
        """((x, y, z) low corner, high corner) of the box kept free around a left-out arm's rest pose, world frame, m."""
        return self._box_at[name]

    def close(self) -> None:
        pass

    # --- clearance model ---------------------------------------------------------------------------------------
    def _rest_boxes(self) -> dict[str, tuple[np.ndarray, np.ndarray]]:
        """{arm left out: (low, high corner)}: every collision part of the arm at its rest pose (nero_setup.REST), joint 1
        turned up to BLOCK_J1_SWING either way, by its bounding sphere; and BLOCK_MARGIN more."""
        m = self.model
        d = mujoco.MjData(m)
        out = {}
        for n in self.left_out:
            geoms = [g for g in range(m.ngeom) if (m.geom_contype[g] or m.geom_conaffinity[g])
                     and (mujoco.mj_id2name(m, mujoco.mjtObj.mjOBJ_BODY, m.geom_bodyid[g]) or "").startswith(n + "/")]
            lo, hi = np.full(3, np.inf), np.full(3, -np.inf)
            for k in np.linspace(-1.0, 1.0, 9):
                q = list(REST[n])
                q[0] += k * BLOCK_J1_SWING
                d.qpos[:] = self.q0
                d.qpos[self.qadr[n]] = q
                mujoco.mj_kinematics(m, d)
                for g in geoms:
                    r = float(m.geom_rbound[g])
                    lo, hi = np.minimum(lo, d.geom_xpos[g] - r), np.maximum(hi, d.geom_xpos[g] + r)
            out[n] = (lo - BLOCK_MARGIN, hi + BLOCK_MARGIN)
        return out

    def _build_clearance_model(self) -> None:
        self._box_at: dict[str, tuple] = {}
        if self.left_out:  # a box around each left-out arm's rest pose, switched off until that arm stops reporting
            spec = cell_spec(self.cell)
            m = self.model
            arm_ct = arm_ca = 0
            for g in range(m.ngeom):
                b = mujoco.mj_id2name(m, mujoco.mjtObj.mjOBJ_BODY, m.geom_bodyid[g]) or ""
                if b.split("/", 1)[0] in self.used:
                    arm_ct, arm_ca = arm_ct | int(m.geom_contype[g]), arm_ca | int(m.geom_conaffinity[g])
            for n, (lo, hi) in self._rest_boxes().items():
                spec.worldbody.add_geom(name=f"{n}_rest_area", type=mujoco.mjtGeom.mjGEOM_BOX, size=(hi - lo) / 2, pos=(hi + lo) / 2,
                                        contype=arm_ca, conaffinity=arm_ct, rgba=[1.0, 0.4, 0.0, 0.2])
                self._box_at[n] = (tuple(float(v) for v in lo), tuple(float(v) for v in hi))
            self.cm = spec.compile()
        else:
            self.cm = self.model
        self.cd = mujoco.MjData(self.cm)
        self.cd.qpos[:] = self.q0
        m = self.cm
        # contacts are reported from (sum of margins) apart: the clearance between two collision shapes
        for g in range(m.ngeom):
            if m.geom_contype[g] or m.geom_conaffinity[g]:
                m.geom_margin[g] = self.lim.clearance / 2
        name = lambda kind, i: mujoco.mj_id2name(m, kind, i) or ""  # noqa: E731
        self.cm_part = []  # per geom: (arm or "", part) e.g. ("left", "link3"), ("left", "tool/left_pad"), ("", "desk")
        for g in range(m.ngeom):
            b = name(mujoco.mjtObj.mjOBJ_BODY, m.geom_bodyid[g])
            arm = b.split("/", 1)[0] if "/" in b else ""
            gn = name(mujoco.mjtObj.mjOBJ_GEOM, g)
            if gn.endswith("_rest_area") and gn[: -len("_rest_area")] in self.left_out:
                self.cm_part.append(("", f"{gn[: -len('_rest_area')]} arm's rest area"))
            else:
                self.cm_part.append((arm, b.split("/", 1)[1]) if arm in self.arms else ("", FIXED.get(b, b or "world")))
        # what set_blocked switches: each left-out arm's own parts, and the box around its rest pose
        self._arm_geoms = {n: {g: (int(m.geom_contype[g]), int(m.geom_conaffinity[g])) for g in range(m.ngeom)
                               if self.cm_part[g][0] == n and (m.geom_contype[g] or m.geom_conaffinity[g])} for n in self.left_out}
        self._box_geom = {}
        for n in self.left_out:
            g = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_GEOM, f"{n}_rest_area")
            self._box_geom[n] = (g, (int(m.geom_contype[g]), int(m.geom_conaffinity[g])))
            m.geom_contype[g] = m.geom_conaffinity[g] = 0

    def _judge(self, a: tuple, b: tuple, dist: float) -> str:
        (arm_a, part_a), (arm_b, part_b) = a, b
        if arm_a not in self.used and arm_b not in self.used:  # an arm left out, with itself or the desk: not this session's
            return ""
        lim = self.lim
        if arm_a == "":  # a fixed thing (sorted first)
            if arm_b == "":
                return ""
            if part_a == "table":
                if part_b == "base":
                    return ""
                if part_b in TIPS:
                    return f"{arm_b} fingertip pressing into the table" if dist < -TIP_SINK else ""
                return f"{arm_b} {part_b} and the table" if dist < lim.clearance else ""
            return f"{arm_b} {part_b} and the {part_a}" if dist < lim.clearance else ""
        if arm_a != arm_b:
            gap = lim.tip_gap if part_a in TIPS and part_b in TIPS else lim.clearance
            if lim.gripper_gap is not None and part_a.startswith("tool/") and part_b.startswith("tool/"):
                gap = lim.gripper_gap  # the two grippers on one object (NERO_GRIPPER_GAP); the rest of the arms keep the clearance
            return f"{arm_a} {part_a} and {arm_b} {part_b}" if dist < gap else ""
        if part_a.startswith("tool/") and part_b.startswith("tool/"):
            return ""
        return f"{arm_a} arm: {part_a} and {part_b} overlap" if dist < SELF_OVERLAP else ""


class SimView:
    """Browser view of the two simulated arms (viser), on loopback only: reach it through an SSH tunnel. Shows the
    cell's visual shapes, each arm's box and its current target. View only: no controls."""

    def __init__(self, pair: SimNeroPair, port: int):
        import viser

        self.pair = pair
        self.server = viser.ViserServer(host="127.0.0.1", port=port, verbose=False)
        m = pair.model
        self.vd = mujoco.MjData(m)
        self.vd.qpos[:] = pair.q0
        sc = self.server.scene
        sc.add_grid("/floor", width=2.0, height=1.2, cell_size=0.1, position=(0.2, 0.0, -0.001))
        self.handles = {}
        for g in range(m.ngeom):
            if m.geom_group[g] != 2:  # the cell's visual shapes
                continue
            col = tuple(int(c * 255) for c in m.geom_rgba[g][:3])
            t = m.geom_type[g]
            if t == mujoco.mjtGeom.mjGEOM_MESH:
                mid = m.geom_dataid[g]
                v = m.mesh_vert[m.mesh_vertadr[mid] : m.mesh_vertadr[mid] + m.mesh_vertnum[mid]]
                f = m.mesh_face[m.mesh_faceadr[mid] : m.mesh_faceadr[mid] + m.mesh_facenum[mid]]
                self.handles[g] = sc.add_mesh_simple(f"/cell/g{g}", v.copy(), f.copy(), color=col)
            elif t == mujoco.mjtGeom.mjGEOM_BOX:
                self.handles[g] = sc.add_box(f"/cell/g{g}", dimensions=tuple(2 * m.geom_size[g]), color=col)
        for n, a in pair.arms.items():
            x0, x1, y0, y1, z0, z1 = a.box
            sc.add_box(f"/boxes/{n}", dimensions=(x1 - x0, y1 - y0, z1 - z0), position=((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2),
                       color=(80, 160, 255) if n == "left" else (255, 160, 80), opacity=0.08)  # fmt: skip
        self.targets = {n: sc.add_frame(f"/targets/{n}", axes_length=0.05, axes_radius=0.003) for n in pair.names}
        # practice (practice.py): each arm's tool point as shown, and the exercise's goal, a ball the tool must touch
        self.tcp = {n: mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_SITE, pair.site[n]) for n in pair.names}
        self.tool: dict = {}  # per arm: the tool point (world, m)
        self.tool_q: dict = {}  # per arm: the tool's turn (x, y, z, w)
        self.objects: dict = {}  # the exercise's objects drawn: id -> (what was drawn, its handle)

    def show_objects(self, objs: list[dict]) -> None:
        """a practice exercise's objects (practice.py objects(): balls and boxes, world frame); each is drawn anew when its
        size or colour changes (viser 1.1 cannot change a shape's colour), and moved otherwise"""
        sc, seen = self.server.scene, set()
        for o in objs:
            k = o.get("id", o["kind"])
            seen.add(k)
            look = (o["kind"], tuple(o.get("size", ())), o.get("r"), tuple(o["rgba"]))
            old = self.objects.get(k)
            if old is None or old[0] != look:
                if old is not None:
                    old[1].remove()
                col, op = tuple(int(c * 255) for c in o["rgba"][:3]), float(o["rgba"][3])
                h = (sc.add_icosphere(f"/practice/{k}", radius=o["r"], color=col, opacity=op) if o["kind"] == "ball"
                     else sc.add_box(f"/practice/{k}", dimensions=tuple(o["size"]), color=col, opacity=op))
                self.objects[k] = old = (look, h)
            old[1].position = tuple(o["p"])
            if "q" in o:
                x, y, z, w = o["q"]
                old[1].wxyz = (w, x, y, z)
        for k in [k for k in self.objects if k not in seen]:
            self.objects.pop(k)[1].remove()

    def show(self, q_by_name: Mapping[str, Sequence[float]], targets: Mapping[str, Sequence | None]) -> None:
        m, d, p = self.pair.model, self.vd, self.pair
        for n, q in q_by_name.items():
            d.qpos[p.qadr[n]] = q[:N_ARM]
            g = q[N_ARM] if len(q) > N_ARM else 0.0
            d.qpos[p.fadr[n]] = p.slide[0] + g * (p.slide[1] - p.slide[0])
        mujoco.mj_kinematics(m, d)
        self.tool = {n: tuple(float(v) for v in d.site_xpos[i]) for n, i in self.tcp.items()}
        w = np.empty(4)
        for n, i in self.tcp.items():
            mujoco.mju_mat2Quat(w, d.site_xmat[i])
            self.tool_q[n] = (float(w[1]), float(w[2]), float(w[3]), float(w[0]))
        with self.server.atomic():
            for g, h in self.handles.items():
                h.position = d.geom_xpos[g].copy()
                w = np.empty(4)
                mujoco.mju_mat2Quat(w, d.geom_xmat[g])
                h.wxyz = w
            for n, t in targets.items():
                self.targets[n].visible = t is not None
                if t is not None:
                    self.targets[n].position = t[0]
                    self.targets[n].wxyz = (t[1][3], t[1][0], t[1][1], t[1][2])

    def close(self) -> None:
        self.server.stop()

