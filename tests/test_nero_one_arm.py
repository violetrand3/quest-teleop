"""NERO_ARMS=right (issue #185): a NERO session that drives the right arm only. The left arm gets no command at all
(not on, engage, target, grip, hold, goto or park; not at the end, on a fault, on a stop or from a thumbstick), it may be
off, faulty or silent, and it stays an obstacle: where it is measured, or the box around its rest pose while silent.

The parts that need the arms' model (MuJoCo, mink and RoboCore's compiled cell: NERO_CELL=<robocore>/build/cell/<hash>)
are skipped without them. The lab's arm helper is a stand-in here that records every request: no hardware."""

from __future__ import annotations

import contextlib
import io
import json
import math
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
CELL = os.environ.get("NERO_CELL", "")
try:
    import mink  # noqa: F401
    import mujoco  # noqa: F401
except ImportError:
    mujoco = None
NEEDS_MODEL = unittest.skipUnless(mujoco is not None and CELL and Path(CELL, "scene.xml").is_file(),
                                  "needs MuJoCo, mink and NERO_CELL (RoboCore's compiled cell of the lab)")


# --- without the model ------------------------------------------------------------------------------------------------
class Recording(unittest.TestCase):
    def test_a_left_out_arm_is_all_null_and_marked_not_valid(self):
        from yam_recorder import ARM_FIELDS, YamEpisodeRecorder

        right = {k: None for k in ARM_FIELDS} | {"clutch": "ACTIVE", "arm": "following", "q_meas": [0.1] * 7 + [0.5], "tcp_p": [0.3, -0.4, 0.2]}
        row = YamEpisodeRecorder._row({"t": 5, "dt_ms": 20.0, "arms": {"left": {"valid": False}, "right": right}}, None)
        self.assertEqual(row["left"], {"valid": False, **{k: None for k in ARM_FIELDS}})
        self.assertNotIn("valid", row["right"])  # a used arm's entry is as before
        ep = {"active_ns": 0, "last_p": None, "rows_without_pose": 0, "travel_mm": 0.0, "grip_min": 100.0, "grip_max": 0.0, "t0": 0}
        YamEpisodeRecorder._count(ep, row, {"dt_ms": 20.0})
        self.assertEqual(ep["rows_without_pose"], 0)  # the left arm's nulls are not "rows without a pose"
        self.assertEqual(YamEpisodeRecorder._extra_meta(ep, 20)["active_arms"], ["right"])


class LeRobotExport(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def demo(self, sess: str, name: str, arms: list[str]) -> Path:
        ep = self.root / "episodes" / sess / name
        ep.mkdir(parents=True)
        (ep / "meta.json").write_text(json.dumps({"outcome": "saved", "active_arms": arms, "cameras": {"rs_color": {"fps": 15.0, "frames": 19}}}))
        with open(ep / "steps.jsonl", "w") as f:
            for i in range(51):
                arm = lambda k: {"q_meas": [i + k] * 8, "q_cmd": [i + k + 0.5] * 8}  # noqa: E731
                f.write(json.dumps({"t": i * 20_000_000, "left": arm(0) if "left" in arms else {"valid": False, "q_meas": None, "q_cmd": None},
                                    "right": arm(1)}) + "\n")
        with open(ep / "cam_rs_color.frames.jsonl", "w") as f:
            for i in range(19):
                f.write(json.dumps({"i": i, "t": i * 55_000_000, "off": i * 10, "len": 10}) + "\n")
        return ep

    def test_right_only_demos_have_the_right_arm_only(self):
        import episodes_lerobot as el

        ep = self.demo("nerorec_1", "episode_0001", ["right"])
        self.assertEqual(el.arms_of(ep), ("right",))
        step = el.read_steps(ep)[3]
        self.assertEqual(el.names(7, ("right",))[:2], ["right_joint_1", "right_joint_2"])
        self.assertEqual(len(el.names(7, ("right",))), 8)
        self.assertEqual(el.vec(step, "q_meas", 7, ("right",)), [4.0] * 8)
        with self.assertRaisesRegex(ValueError, "not valid"):
            el.vec(step, "q_meas", 7)  # both arms: the left one's values are not there, and are not made up
        self.assertEqual(el.arms_of(self.demo("nerorec_2", "episode_0001", ["left", "right"])), ("left", "right"))

    def test_one_arm_and_two_arm_demos_are_not_mixed(self):
        import episodes_lerobot as el

        self.demo("nerorec_1", "episode_0001", ["right"])
        self.demo("nerorec_2", "episode_0001", ["left", "right"])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = el.main([str(self.root / "episodes" / "nerorec_1"), str(self.root / "episodes" / "nerorec_2"),
                          "--out", str(self.root / "out"), "--task", "t", "--all"])
        self.assertEqual(rc, 1)
        self.assertIn("separate datasets", out.getvalue())
        self.assertFalse((self.root / "out").exists())


class Shown(unittest.TestCase):
    def test_the_pc_strip_reads_right_arm_only(self):
        import pc_strip

        st = pc_strip.parse_status("RIGHT ARM ONLY | input=CONNECTED | left: OFF unused grip=not used [the left arm and the left "
                                   "controller are not used in this session] | right: ACTIVE following grip=following | ep=idle saved=0 disc=0 ref=0")
        self.assertEqual(st["only"], "right")
        self.assertEqual(st["left"]["state"], "OFF")
        self.assertEqual(st["right"]["state"], "ACTIVE")
        self.assertEqual(pc_strip.parse_status("input=CONNECTED | left: ARMED idle grip=following | right: ARMED idle grip=following")["only"], "")

    def test_the_demos_page_says_right_arm_only(self):
        import station_server

        with tempfile.TemporaryDirectory() as d:
            for name, arms in (("episode_0001", ["right"]), ("episode_0002", None)):
                ep = Path(d, "episodes", "nerorec_1", name)
                ep.mkdir(parents=True)
                (ep / "meta.json").write_text(json.dumps({"outcome": "saved", "duration_s": 3.0, **({"active_arms": arms} if arms else {})}))
            stn = station_server.Station("nero-lab", Path(d))
            sdir = Path(d, "episodes", "nerorec_1")
            self.assertEqual([e["arms"] for e in stn.episodes_of(sdir)], [["right"], ["left", "right"]])
            page = station_server.session_page(stn, "nerorec_1", sdir).decode()
            self.assertEqual(page.count("RIGHT ARM ONLY"), 1)


class Settings(unittest.TestCase):
    def args(self, **env) -> subprocess.CompletedProcess:
        script = f'. "{ROOT}/scripts/ops/lab_args.sh"; YAM_CELL=c; N=s; lab_args && echo "ARMS=$ARMS"'
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True, env={"PATH": os.environ["PATH"], "YAM_ROBOT": "nero", **env})

    def test_nero_arms_right_reaches_the_lab_program(self):
        r = self.args(CONF="x", NERO_ARMS="right")
        self.assertIn("--arms-used right", r.stdout)
        self.assertNotIn("--left-out-at-rest", r.stdout)
        self.assertIn("--left-out-at-rest", self.args(CONF="x", NERO_ARMS="right", NERO_LEFT_AT_REST="1").stdout)
        self.assertIn("--sim-left-out silent", self.args(CONF="", NERO_ARMS="right", NERO_SIM_LEFT="silent").stdout)
        self.assertNotIn("--arms-used", self.args(CONF="x").stdout)  # without it, nothing changes
        bad = self.args(CONF="x", NERO_ARMS="left")
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("NERO_ARMS must be both or right", bad.stdout)

    def test_scripts_teleop_refuses_another_value_and_a_carried_in_confirmation(self):
        r = subprocess.run(["bash", str(ROOT / "scripts" / "teleop")], capture_output=True, text=True,
                           env={**os.environ, "NERO_ARMS": "left"})
        self.assertEqual(r.returncode, 2)
        self.assertIn("NERO_ARMS must be both or right", r.stderr)
        text = (ROOT / "scripts" / "teleop").read_text()
        self.assertIn("unset NERO_LEFT_AT_REST", text)  # only the operator's own answer sets it


class Teleop(unittest.TestCase):
    def test_the_left_controller_is_not_read(self):
        from yam_control import ArmReport
        from yam_teleop import YamTeleop

        calls = {"engage": [], "tick": []}

        class Control:
            arms = {"left": None, "right": None}
            active = ("right",)
            engaged = {"left": False, "right": False}
            q = {"left": [0.0] * 8, "right": [0.0] * 8}
            N = 7
            pair = types.SimpleNamespace(fk=lambda n, q: ((0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0)))

            def engage(self, h):
                calls["engage"].append(h)
                return []

            def release(self, h):
                pass

            def tick(self, req):
                calls["tick"].append(sorted(req))
                return {"left": ArmReport("unused", [0.0] * 8), "right": ArmReport("idle", [0.0] * 8)}

            def clear_fault(self):
                return ""

        t = YamTeleop(Control(), 0.667, 0.0, 400.0)

        class Boom:  # reading the left controller at all would fail
            def __getattr__(self, k):
                raise AssertionError(f"the left controller was read ({k})")

        out = t.tick({"left": Boom(), "right": None}, 1_000_000_000)
        self.assertEqual(calls["engage"], [])
        self.assertEqual(calls["tick"], [["right"]])
        self.assertEqual((out["left"].clutch, out["left"].arm), ("OFF", "unused"))
        self.assertTrue(all(not x.startswith("left") for x in t.acknowledge()))


# --- with the model ---------------------------------------------------------------------------------------------------
class StandInHelper:
    """The lab's arm helper, as nero_real sees it, with every request kept in `log`. The arms follow their command at
    once; a park folds an arm into rest within a few state reads, then its motors are off."""

    def __init__(self, left: str = "off"):
        from nero_setup import READY, REST

        self.REST = REST
        self.path = "stand-in"  # never the lab's socket
        self.log: list[dict] = []
        self.lock = threading.Lock()
        self.a = {"left": {"phase": "ready", "fault": "", "q": list(REST["left"]), "motion": False, "engaged": False, "parking": False},
                  "right": {"phase": "ready", "fault": "", "q": [v + 0.05 for v in READY], "motion": False, "engaged": False, "parking": False}}
        self.set_left(left)
        self.park_reads = {}

    def set_left(self, how: str) -> None:
        a = self.a["left"]
        a.update(phase={"off": "ready", "silent": "nocan", "fault": "fault"}[how], fault="joint 7 not enabled" if how == "fault" else "",
                 motion=False, q=list(self.REST["left"]) if how != "silent" else [0.0] * 7)

    def left_requests(self) -> list[dict]:
        return [r for r in self.log if r.get("role") == "left"]

    def _st(self, n: str) -> dict:
        a = self.a[n]
        if a["parking"]:
            self.park_reads[n] = self.park_reads.get(n, 0) + 1
            if self.park_reads[n] > 3:
                a.update(parking=False, motion=False, phase="ready", engaged=False, q=list(self.REST[n]))
        return {**a, "q": list(a["q"]), "width": 0.05, "link": "ok" if a["phase"] != "nocan" else "arm silent"}

    def ask(self, r: dict) -> dict:
        with self.lock:
            self.log.append(dict(r))
            n, op = r.get("role"), r["op"]
            if op == "state":
                return {"arms": {m: self._st(m) for m in self.a}} if n is None else self._st(n)
            a = self.a[n]
            if op == "on":
                a.update(phase="running", motion=True)
            elif op == "engage":
                if a["phase"] != "running":
                    return {"error": f"{n}: not on"}
                a["engaged"] = True
            elif op in ("goto", "target"):
                if not a["fault"]:
                    a["q"] = [float(v) for v in r["q"]]
            elif op == "park":
                if a["fault"]:
                    return {"error": f"{n}: fault"}
                a.update(parking=True, engaged=False)
                return {"ok": True, "goal": list(self.REST[n])}
            elif op not in ("hold", "grip"):
                return {"error": f"unknown op {op}"}
            return {"ok": True}

    def close(self):
        pass


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@NEEDS_MODEL
class LeftArmLeftOut(unittest.TestCase):
    def setUp(self):
        import nero_real

        self.nero_real = nero_real
        self.saved = (nero_real.HelperLink, nero_real.other_clients, nero_real.helper_vmax)
        nero_real.other_clients = lambda: []  # the PC running the tests may run the lab's own helper and stacks
        nero_real.helper_vmax = lambda: None
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.nero_real.HelperLink, self.nero_real.other_clients, self.nero_real.helper_vmax = self.saved
        self.tmp.cleanup()

    def pair(self, helper, at_rest=True):
        from nero_setup import ARMS, limits_at

        self.nero_real.HelperLink = lambda path, timeout=1.0: helper
        return self.nero_real.RealNeroPair(ARMS, limits_at(7.5), Path(CELL), "stand-in", log=lambda m: None, used=("right",),
                                           left_out_at_rest=at_rest)

    def test_what_a_left_out_arm_may_be(self):
        lp, ls = self.nero_real.left_out_problem, self.nero_real.left_out_state
        self.assertEqual(lp("left", {"phase": "nocan"}), "")
        self.assertEqual(lp("left", {"phase": "ready", "motion": False}), "")
        self.assertEqual(lp("left", {"phase": "fault", "fault": "joint 7", "motion": True}), "")
        self.assertIn("switched on", lp("left", {"phase": "running", "motion": True}))
        self.assertIn("folding into rest", lp("left", {"phase": "ready", "parking": True, "motion": True}))
        self.assertEqual([ls({"phase": "nocan"}), ls({"phase": "fault", "fault": "x"}), ls({"phase": "ready"})], ["silent", "fault", "off"])

    def test_no_request_ever_reaches_the_left_arm(self):
        # the bring-up, engaging, following, a helper's stop, Enter, lowering, the helper's park and the end: for a left
        # arm that is off, faulty and silent
        from nero_setup import ARMS, READY, limits_at
        from yam_control import BimanualControl, Request

        for left in ("off", "fault", "silent"):
            with self.subTest(left=left):
                h = StandInHelper(left)
                self.assertEqual(self.nero_real.bring_up(h, READY, names=("right",), log=lambda m: None, settle_s=0.0), "")
                pair = self.pair(h)
                self.assertEqual(pair.blocked["left"], left == "silent")
                c = BimanualControl(pair, ARMS, limits_at(7.5))
                self.assertEqual(c.engage("right"), [])
                self.assertIn("left out", c.engage("left")[0])
                with self.assertRaises(ValueError):
                    c.start_auto("left", object())
                tool = pair.fk("right", c.q["right"][:7])
                for k in range(20):
                    goal = ((tool[0][0] + 0.002 * k, tool[0][1], tool[0][2]), tool[1])
                    r = c.tick({"left": Request(goal, grip=0.0), "right": Request(goal, grip=0.4)})
                    self.assertEqual(r["left"].state, "unused")
                self.assertEqual(pair.helper_faults(), {})
                h.a["right"]["fault"] = "a joint is behind its command"  # the helper stops the right arm
                pair._read(fresh=True)  # the state is read again every STATE_MAX_AGE
                self.assertEqual(set(pair.helper_faults()), {"right"})
                h.a["right"]["fault"] = ""
                self.assertEqual(pair.engage_all(), "")  # as Enter does
                for _ in range(400):
                    done, _ = c.park_tick({"right": READY}, 0.3)
                    if done:
                        break
                self.assertTrue(done)
                self.assertEqual(pair.park_all(), "")
                for _ in range(10):
                    prog = pair.park_progress()
                self.assertEqual(prog, {"right": "parked, motors off"})
                pair.close()
                self.assertEqual(h.left_requests(), [])
                self.assertTrue(any(r["op"] == "target" and r["role"] == "right" for r in h.log))
                with self.assertRaises(self.nero_real.HelperError):
                    pair.command("left", READY + [0.0])

    def test_a_left_arm_that_is_on_or_silent_and_not_confirmed_is_refused(self):
        h = StandInHelper("off")
        h.a["left"].update(phase="running", motion=True)
        with self.assertRaisesRegex(self.nero_real.HelperError, "switched on"):
            self.pair(h)
        self.assertEqual(h.left_requests(), [])
        h = StandInHelper("silent")
        from nero_setup import READY

        self.nero_real.bring_up(h, READY, names=("right",), log=lambda m: None, settle_s=0.0)
        with self.assertRaisesRegex(self.nero_real.HelperError, "folded at rest"):
            self.pair(h, at_rest=False)
        self.assertEqual(h.left_requests(), [])
        self.assertFalse(any(r["op"] == "engage" for r in h.log))  # nothing was engaged

    def test_a_left_arm_that_stops_reporting_is_news_and_its_rest_area_is_kept_free(self):
        from nero_setup import ARMS, READY, limits_at

        h = StandInHelper("off")
        self.nero_real.bring_up(h, READY, names=("right",), log=lambda m: None, settle_s=0.0)
        pair = self.pair(h, at_rest=False)
        self.assertEqual((pair.blocked["left"], pair.news), (False, []))
        h.set_left("silent")
        pair._read(fresh=True)
        self.assertTrue(pair.blocked["left"])
        self.assertEqual(pair.news, ["the left arm stopped reporting where it is"])
        pair.close()

    def test_the_left_arm_is_an_obstacle_where_it_is_or_its_rest_area_while_silent(self):
        from nero_setup import ARMS, READY, REST, limits_at
        from nero_sim import SimNeroPair

        p = SimNeroPair(ARMS, limits_at(7.5), Path(CELL), used=("right",))
        lo, hi = p.rest_area("left")
        rest = REST["left"] + [0.0]
        # a right gripper low on the left side: within the clearance of the box around the left arm's rest pose
        q = list(READY)
        for _ in range(40):
            q, _, _ = p.solve("right", ((0.10, 0.20, 0.15), p.fk("right", READY)[1]), q, orientation_cost=0.05)
        here = {"left": rest, "right": q + [1.0]}
        self.assertEqual(p.clearance_problems(here), {})  # the left arm reports, folded at rest: clear of it
        p.set_blocked("left", True)
        self.assertTrue(any("left arm's rest area" in k for k in p.clearance_problems(here)), p.clearance_problems(here))
        self.assertTrue(lo[1] > 0.0 and hi[1] > 0.6 and lo[2] < 0.0)
        p.set_blocked("left", False)
        # the left arm reporting where it really is: raised and turned toward the middle; the right gripper next to it
        raised = list(READY)
        raised[0] = math.radians(-60)
        lt = p.fk("left", raised)[0]
        q = list(READY)
        for _ in range(60):
            q, _, _ = p.solve("right", ((lt[0], lt[1] - 0.06, lt[2]), p.fk("right", READY)[1]), q, orientation_cost=0.05)
        probs = p.clearance_problems({"left": raised + [1.0], "right": q + [1.0]})
        self.assertTrue(any(k.startswith("left ") and " and right " in k for k in probs), probs)
        # the left arm's own parts and the desk are not this session's: no problem with the right arm far away
        down = list(REST["left"])
        down[1] = 0.6
        down[3] = 0.0
        self.assertEqual(p.clearance_problems({"left": down + [0.0], "right": READY + [1.0]}), {})

    def test_the_thumbsticks_never_move_the_left_arm(self):
        from arm_routes import HOLD_S, RouteDesk
        from nero_setup import ARMS, READY, REST, limits_at
        from nero_sim import SimNeroPair
        from yam_control import BimanualControl

        lim = limits_at(7.5)
        p = SimNeroPair(ARMS, lim, Path(CELL), used=("right",))
        p.place("left", REST["left"] + [0.0])
        p.place("right", READY + [1.0])
        c = BimanualControl(p, ARMS, lim)
        desk = RouteDesk(c, Path(self.tmp.name), [], {n: READY for n in p.names}, log=lambda m: None)
        stick = types.SimpleNamespace(available=True, stick_x=0.0, stick_click=True, grip=0.0)
        now = 0
        for _ in range(int((HOLD_S + 1.0) / lim.dt)):  # the left stick held down well past the back-to-ready hold
            now += int(lim.dt * 1e9)
            desk.tick({"left": types.SimpleNamespace(sample=stick), "right": None}, now)
            desk.after_step(c.tick({}), now)
            self.assertIsNone(c.auto["left"])
        self.assertEqual(desk.return_home(now), [])
        self.assertEqual(p.joints("left"), REST["left"] + [0.0])


@NEEDS_MODEL
class LiveProgram(unittest.TestCase):
    """yam_live.py as the session runs it, the arms through a stand-in helper (and once simulated): no request to the
    left arm from the start to the end, whichever way the session ends."""

    def setUp(self):
        import nero_real
        import yam_live

        self.nero_real, self.yam_live = nero_real, yam_live
        self.saved = (nero_real.HelperLink, nero_real.other_clients, nero_real.helper_vmax, yam_live.NERO_LOCK)
        nero_real.other_clients = lambda: []
        nero_real.helper_vmax = lambda: None
        self.tmp = tempfile.TemporaryDirectory()
        yam_live.NERO_LOCK = Path(self.tmp.name, "lock")  # never the real arms' lock
        self.handlers = {s: signal.getsignal(s) for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGUSR1)}

    def tearDown(self):
        self.nero_real.HelperLink, self.nero_real.other_clients, self.nero_real.helper_vmax, self.yam_live.NERO_LOCK = self.saved
        for s, h in self.handlers.items():
            signal.signal(s, h)
        self.tmp.cleanup()

    def run_live(self, extra: list[str], during=None) -> tuple[int, str]:
        routes = Path(self.tmp.name, "routes")
        routes.mkdir(exist_ok=True)
        self.yam_live.NERO_LOCK = Path(tempfile.mkdtemp(dir=self.tmp.name), "lock")  # never the real arms' lock; one per run
        argv = ["--robot", "nero", "--cell", CELL, "--port", str(free_port()), "--view-port", str(free_port()),
                "--routes-dir", str(routes), "--arms-used", "right", *extra]
        out = io.StringIO()
        timer = threading.Timer(1.5, during) if during else None
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            if timer:
                timer.start()
            rc = self.yam_live.main(argv)
        if timer:
            timer.cancel()
        return rc, out.getvalue()

    def real(self, helper, extra: list[str], during=None) -> tuple[int, str, dict]:
        from nero_setup import READY

        self.assertEqual(self.nero_real.bring_up(helper, READY, names=("right",), log=lambda m: None, settle_s=0.0), "")
        self.nero_real.HelperLink = lambda path, timeout=1.0: helper
        rc, out = self.run_live(["--arms", "real", "--helper-sock", str(Path(self.tmp.name, "no-helper.sock")), "--moves-real-arms", "--human-confirmation",
                                 "test: RIGHT ARM ONLY, speed level 7.5 cm/s, hand scale 0.667", *extra], during)
        lines = [ln for ln in out.splitlines() if ln.startswith('{"result"')]
        return rc, out, json.loads(lines[-1]) if lines else {}

    def test_a_session_to_its_end_parks_the_right_arm_and_never_asks_the_left(self):
        for left in ("off", "fault", "silent"):
            with self.subTest(left=left):
                h = StandInHelper(left)
                rc, out, res = self.real(h, ["--duration", "2", "--left-out-at-rest"])
                self.assertEqual(rc, 0, out[-2000:])
                self.assertNotIn("Traceback", out)
                self.assertTrue(res.get("parked_off"), out[-2000:])
                self.assertEqual(res["arms_used"], ["right"])
                self.assertIn("RIGHT ARM ONLY | input=", out)
                self.assertIn("The right arm is at rest: parked by the lab's helper, motors off.", out)
                self.assertEqual(h.left_requests(), [])
                self.assertTrue(any(r["op"] == "park" and r["role"] == "right" for r in h.log))

    def test_a_stop_a_fault_and_a_silent_left_arm_during_the_session(self):
        # scripts/teleop stop (SIGINT): the same end
        h = StandInHelper("off")
        rc, out, res = self.real(h, ["--left-out-at-rest"], during=lambda: os.kill(os.getpid(), signal.SIGINT))
        self.assertTrue(res.get("parked_off"), out[-2000:])
        self.assertEqual(h.left_requests(), [])
        # the helper stops the right arm: latched; the end then cannot park it (it holds), still nothing to the left
        h = StandInHelper("off")

        def fault():
            h.a["right"]["fault"] = "a joint is behind its command"
            time.sleep(1.0)
            os.kill(os.getpid(), signal.SIGINT)

        rc, out, res = self.real(h, [], during=fault)
        self.assertIn("stopped by the lab's arm helper", out)
        self.assertIn("COULD NOT LOWER THE RIGHT ARM TO REST", out)
        self.assertEqual(h.left_requests(), [])
        # the left arm stops reporting: the right arm stops until Enter, its rest area is kept free
        h = StandInHelper("off")

        def silent():
            h.set_left("silent")
            time.sleep(1.0)
            os.kill(os.getpid(), signal.SIGINT)

        rc, out, res = self.real(h, [], during=silent)
        self.assertIn("the left arm stopped reporting where it is: the right arm holds", out)
        self.assertEqual(h.left_requests(), [])

    def test_a_silent_left_arm_not_confirmed_at_rest_starts_nothing(self):
        h = StandInHelper("silent")
        rc, out, res = self.real(h, [])
        self.assertEqual(rc, 2)
        self.assertIn("folded at rest", out)
        self.assertEqual(h.left_requests(), [])
        self.assertFalse(any(r["op"] == "engage" for r in h.log))

    def test_the_simulation_with_a_silent_left_arm(self):
        rc, out = self.run_live(["--arms", "sim", "--sim-left-out", "silent", "--duration", "2"])
        self.assertEqual(rc, 0, out[-2000:])
        self.assertNotIn("Traceback", out)  # the simulated left arm raises if anything commands it
        self.assertIn('"at_rest": true', out)
        self.assertIn("RIGHT ARM ONLY", out)

    def test_options_that_do_not_go_with_it(self):
        for extra in (["--robot", "yam"], ["--exercise", "reach"], ["--go", "left:home"]):
            with self.subTest(extra=extra):
                out = io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                    try:
                        rc = self.yam_live.main(["--robot", "nero", "--cell", CELL, "--arms-used", "right", "--routes-dir", self.tmp.name, *extra])
                    except SystemExit as e:
                        rc = e.code
                self.assertNotEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
