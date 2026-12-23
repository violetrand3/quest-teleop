"""A practice block with physics, in the simulated NERO cell (practice.py's pick and place). NO HARDWARE.

The simulation of the arms is kinematic (nero_sim.py: the joints go straight to each command). Here a second MuJoCo
model of the same cell gets one free body, the block, and only the block is simulated: each step the arms and fingers
are put where the commands have them (moving at the speed they moved), and the block falls, slides, tips over and is
pushed by them and by the desk. The arms are made very heavy (armature), so the block never pushes an arm back.

Only contacts with the block are worked out: every other collision shape gets contype = its group's bit and
conaffinity 0 (the arms' own clearance rules are nero_sim's, not this). The bits: 1 the desk, the wall, the camera
and the arms' links; 2 the left gripper; 4 the right gripper. A gripper that holds the block, or has just let go of
it, is left out of its contacts (practice.py: the grasp is a rule, not finger friction).
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Iterable, Mapping, Sequence

import mujoco
import numpy as np

from nero_sim import N_ARM, cell_spec

BITS = {"left": 2, "right": 4}
OTHER = 1
ARMATURE = 1e4  # kg m^2 on every arm and finger joint: the block cannot move them
MAX_DT = 0.1  # s: a longer pause (a stalled view) is not caught up


class BlockWorld:
    """the block (edge `size`, m; or its three edges, a bar) in the cell `cell`, with the arms `names`; step() once
    per view update"""

    def __init__(self, cell: Path, names: Sequence[str], size: float | Sequence[float], mass: float = 0.1):
        spec = cell_spec(cell)
        half = [v / 2 for v in size] if isinstance(size, (tuple, list)) else [size / 2] * 3
        body = spec.worldbody.add_body(name="practice_block", pos=[0.3, 0.0, half[2]])
        body.add_freejoint()
        body.add_geom(name="practice_block", type=mujoco.mjtGeom.mjGEOM_BOX, size=half, mass=mass,
                      friction=[1.0, 0.01, 0.0002], condim=4, rgba=[0.95, 0.8, 0.2, 1])  # condim 4: it does not spin in place on the desk
        m = self.m = spec.compile()
        m.opt.disableflags |= int(mujoco.mjtDisableBit.mjDSBL_EQUALITY | mujoco.mjtDisableBit.mjDSBL_LIMIT
                                  | mujoco.mjtDisableBit.mjDSBL_ACTUATION)  # fmt: skip
        self.d = mujoco.MjData(m)
        self.size, self.names = size, tuple(names)
        self.geom = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_GEOM, "practice_block")
        j = int(m.body("practice_block").jntadr[0])
        self.qa, self.da = int(m.jnt_qposadr[j]), int(m.jnt_dofadr[j])
        for g in range(m.ngeom):
            if g == self.geom or not (m.geom_contype[g] or m.geom_conaffinity[g]):
                continue
            body_name = mujoco.mj_id2name(m, mujoco.mjtObj.mjOBJ_BODY, m.geom_bodyid[g]) or ""
            arm = next((n for n in BITS if body_name.startswith(f"{n}/tool")), None)
            m.geom_contype[g], m.geom_conaffinity[g] = (BITS[arm] if arm else OTHER), 0
        m.geom_contype[self.geom] = 0
        self.all_bits = OTHER | sum(BITS[n] for n in self.names if n in BITS)
        jid = lambda n: mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_JOINT, n)  # noqa: E731
        self.qadr, self.dadr = {}, {}
        for n in self.names:
            js = [jid(f"{n}/joint{i + 1}") for i in range(N_ARM)] + [jid(f"{n}/tool/left_finger"), jid(f"{n}/tool/right_finger")]
            if min(js) < 0:
                raise ValueError(f"the cell has no arm '{n}' with joints joint1..joint7 and a gripper")
            self.qadr[n] = np.array([m.jnt_qposadr[k] for k in js])
            self.dadr[n] = np.array([m.jnt_dofadr[k] for k in js])
            m.dof_armature[self.dadr[n]] = ARMATURE
        self.slide = tuple(float(v) for v in m.jnt_range[jid(f"{self.names[0]}/tool/left_finger")])
        self.gap = self._gap_per_grip()
        self.arm_q: dict = {}
        self.prev_q: dict = {}
        self.last_s: float | None = None
        self.prev_carried: tuple | None = None
        self.reset((0.3, 0.0, half[2]), (0.0, 0.0, 0.0, 1.0))

    def _gap_per_grip(self) -> tuple:
        """the gap between one gripper's pads at command 0 and 1 (m): the gap is linear in the command"""
        m, d, n = self.m, mujoco.MjData(self.m), self.names[0]
        pads = [mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_GEOM, f"{n}/tool/{s}_pad") for s in ("left", "right")]
        out = []
        for g in (0.0, 1.0):
            d.qpos[self.qadr[n][N_ARM:]] = self.slide[0] + g * (self.slide[1] - self.slide[0])
            mujoco.mj_kinematics(m, d)
            out.append(mujoco.mj_geomDistance(m, d, pads[0], pads[1], 1.0, np.zeros(6)))
        return tuple(out)

    def grip_for(self, gap: float) -> float:
        """the gripper command (0 closed, 1 open) at which its pads are `gap` apart"""
        g0, g1 = self.gap
        return min(1.0, max(0.0, (gap - g0) / (g1 - g0)))

    def _qpos(self, q: Sequence[float]) -> np.ndarray:
        g = float(q[N_ARM]) if len(q) > N_ARM else 0.0
        f = self.slide[0] + g * (self.slide[1] - self.slide[0])
        return np.array(list(q[:N_ARM]) + [f, f], dtype=float)

    def set_arms(self, q_by_name: Mapping[str, Sequence[float]]) -> None:
        """where the arms and grippers are now (as nero_sim's view shows them: 7 joints, then the gripper command)"""
        self.arm_q = {n: self._qpos(q) for n, q in q_by_name.items() if n in self.qadr}

    def reset(self, p: Sequence[float], q: Sequence[float]) -> None:
        """the block at p, turned q (x, y, z, w), at rest"""
        x, y, z, w = q
        self.d.qpos[self.qa:self.qa + 7] = [*p, w, x, y, z]
        self.d.qvel[self.da:self.da + 6] = 0.0
        self.prev_carried = None

    def pose(self) -> tuple:
        b = self.d.qpos[self.qa:self.qa + 7]
        return tuple(float(v) for v in b[:3]), (float(b[4]), float(b[5]), float(b[6]), float(b[3]))

    def step(self, now_s: float, carried: tuple | None = None, no_touch: Iterable[str] = ()) -> tuple:
        """moves the arms to set_arms()'s places over the time since the last step, and the block with them: carried
        ((p, q) where a gripper holds it), or free. The grippers in no_touch do not touch it. Returns the block's
        middle, its turn (x, y, z, w) and its speed (m/s)."""
        m, d = self.m, self.d
        dt = 0.0 if self.last_s is None else min(MAX_DT, max(0.0, now_s - self.last_s))
        self.last_s = now_s
        aff = self.all_bits
        for n in no_touch:
            aff &= ~BITS.get(n, 0)
        m.geom_conaffinity[self.geom] = aff
        if dt <= 0.0:
            for n, q in self.arm_q.items():
                d.qpos[self.qadr[n]] = q
            self.prev_q = {n: q.copy() for n, q in self.arm_q.items()}
            if carried is not None:
                self.reset(*carried)
            mujoco.mj_forward(m, d)
            return (*self.pose(), 0.0)
        k = max(1, round(dt / m.opt.timestep))
        start = {n: self.prev_q.get(n, q) for n, q in self.arm_q.items()}
        vel = {n: (q - start[n]) / dt for n, q in self.arm_q.items()}
        if carried is not None:
            (p1, (x, y, z, w)) = carried
            p0 = self.prev_carried[0] if self.prev_carried is not None else self.pose()[0]
            v = [(b - a) / dt for a, b in zip(p0, p1)]
        for i in range(k):
            a = (i + 1) / k
            for n, q in self.arm_q.items():
                d.qpos[self.qadr[n]] = start[n] + a * (q - start[n])
                d.qvel[self.dadr[n]] = vel[n]
            if carried is not None:
                d.qpos[self.qa:self.qa + 7] = [*(a0 + a * (a1 - a0) for a0, a1 in zip(p0, p1)), w, x, y, z]
                d.qvel[self.da:self.da + 6] = [*v, 0.0, 0.0, 0.0]
            mujoco.mj_step(m, d)
        if carried is not None:  # exactly where the gripper has it; let go, it keeps the speed it was carried at
            d.qpos[self.qa:self.qa + 7] = [*p1, w, x, y, z]
            d.qvel[self.da:self.da + 6] = [*v, 0.0, 0.0, 0.0]
            self.prev_carried = (tuple(p1), carried[1])
        else:
            self.prev_carried = None
        self.prev_q = {n: q.copy() for n, q in self.arm_q.items()}
        return (*self.pose(), float(math.sqrt(sum(float(v) ** 2 for v in d.qvel[self.da:self.da + 3]))))
