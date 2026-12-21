"""scripts/episodes_lerobot.py and scripts/teleop export: demos as a LeRobot dataset.

The parts that pick demos and line up pictures with arm steps run without LeRobot; writing the dataset itself is
LeRobot's own code (checked by hand against a real demo: loaded back with LeRobotDataset, the same arm positions)."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import episodes_lerobot as el  # noqa: E402
import stations  # noqa: E402
import teleop_cli  # noqa: E402

MS = 1_000_000


def step(t_ms: float, k: float) -> dict:
    arm = lambda side: {"q_meas": [k + i / 10 + (0 if side == "left" else 1) for i in range(8)],  # noqa: E731
                        "q_cmd": [k + i / 10 + 0.05 + (0 if side == "left" else 1) for i in range(8)]}
    return {"t": int(t_ms * MS), "left": arm("left"), "right": arm("right")}


def make_demo(sess: Path, name: str, outcome: str = "saved", cams=("rs_color",)) -> Path:
    ep = sess / name
    ep.mkdir(parents=True)
    (ep / "meta.json").write_text(json.dumps({"outcome": outcome, "cameras": {c: {"fps": 15.0} for c in cams}}))
    # steps every 20 ms from 0 to 1000 ms; pictures every 66.7 ms from -100 ms (before the first step) to 1100 ms
    with open(ep / "steps.jsonl", "w") as f:
        for i in range(51):
            f.write(json.dumps(step(i * 20, i)) + "\n")
    for c in cams:
        with open(ep / f"cam_{c}.frames.jsonl", "w") as f:
            for i in range(19):
                f.write(json.dumps({"i": i, "t": int((-100 + i * 200 / 3) * MS), "off": i * 10, "len": 10}) + "\n")
    return ep


class Choose(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.sess = self.root / "episodes" / "nerorec_1"
        for n in ("episode_0001", "episode_0002", "episode_0003"):
            make_demo(self.sess, n)
        make_demo(self.sess, "episode_0004", outcome="discarded")

    def tearDown(self):
        self.tmp.cleanup()

    def test_only_accepted_demos_by_default(self):
        (self.root / "reviews").mkdir()
        (self.root / "reviews" / "nerorec_1.json").write_text(json.dumps({
            "episode_0001": {"verdict": "accepted"}, "episode_0002": {"verdict": "rejected"}, "episode_0004": {"verdict": "accepted"}}))
        self.assertEqual([e.name for e in el.choose([self.sess], False)], ["episode_0001"])

    def test_no_reviews_means_nothing_unless_all(self):
        self.assertEqual(el.choose([self.sess], False), [])
        self.assertEqual([e.name for e in el.choose([self.sess], True)], ["episode_0001", "episode_0002", "episode_0003"])

    def test_nothing_accepted_says_so(self):
        with mock.patch("builtins.print") as p:
            rc = el.main([str(self.sess), "--out", str(self.root / "out"), "--task", "t"])
        self.assertEqual(rc, 1)
        self.assertIn("none is accepted", p.call_args[0][0])
        self.assertFalse((self.root / "out").exists())


class Rows(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ep = make_demo(Path(self.tmp.name) / "s", "episode_0001", cams=("rs_color", "left_wrist"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_one_row_per_picture_inside_the_steps(self):
        rows, steps = el.plan_episode(self.ep, ["rs_color", "left_wrist"])
        # pictures at -100, -33, 33, ..., 1100 ms: those from 33 to 967 ms are inside the steps (0..1000 ms)
        self.assertEqual(len(rows), 15)
        self.assertTrue(all(0 <= r["t"] <= 1000 * MS for r in rows))
        for r in rows:  # the nearest step: within half a step (10 ms)
            self.assertLessEqual(abs(steps[r["step"]]["t"] - r["t"]), 10 * MS)
            self.assertEqual(set(r["frames"]), {"rs_color", "left_wrist"})

    def test_state_and_action_both_arms_in_order(self):
        s = step(0, 2)
        self.assertEqual(el.vec(s, "q_meas"), s["left"]["q_meas"] + s["right"]["q_meas"])
        self.assertEqual(len(el.names(6)), 14)  # the YAM: 6 joints and the gripper per arm
        self.assertEqual(el.joints_of({"left": {"q_cmd": [0] * 7}, "right": {"q_cmd": [0] * 7}}), 6)
        self.assertEqual(len(el.vec({"left": {"q": [0] * 7}, "right": {"q": [1] * 7}}, "q", 6)), 14)
        self.assertEqual(len(el.names()), 16)
        self.assertEqual(el.names()[7], "left_gripper")
        self.assertEqual(el.names()[8], "right_joint_1")

    def test_a_short_arm_record_is_an_error_not_a_wrong_row(self):
        s = step(0, 1)
        s["right"]["q_meas"] = s["right"]["q_meas"][:6]
        with self.assertRaises(ValueError):
            el.vec(s, "q_meas")


class ExportCommand(unittest.TestCase):
    """scripts/teleop export runs episodes_lerobot.py on the station's PC with LeRobot's own Python"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.inst = self.home / "nero-teleop"
        (self.inst / "scripts").mkdir(parents=True)
        py = self.inst / ".venv-lerobot" / "bin" / "python"
        py.parent.mkdir(parents=True)
        py.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$HOME/args.txt"\necho "LeRobot dataset: done"\n')
        py.chmod(py.stat().st_mode | stat.S_IEXEC)
        self.station = stations.Station("nero-lab", "NERO lab", "nero", "localhost", "nero-teleop")

    def tearDown(self):
        self.tmp.cleanup()

    def run_export(self, *args):
        with mock.patch.object(stations, "load", return_value=[self.station]), \
             mock.patch.dict(os.environ, {"HOME": str(self.home)}):
            return teleop_cli.export(["nero-lab", *args])

    def test_runs_on_the_station_with_the_task_and_accepted_demos(self):
        rc = self.run_export("nerorec_1", "--task", "hand the tube over")
        self.assertEqual(rc, 0)
        args = (self.home / "args.txt").read_text().splitlines()
        self.assertEqual(args[0], "nero-teleop/scripts/episodes_lerobot.py")
        self.assertEqual(args[1], "nero-teleop/episodes/nerorec_1")
        self.assertIn("nero-teleop/exports/nerorec_1_lerobot", args)
        self.assertEqual(args[args.index("--task") + 1], "hand the tube over")
        self.assertNotIn("--all", args)
        self.assertTrue((self.home / "nero-teleop" / "exports").is_dir())

    def test_without_lerobot_set_up_it_says_how(self):
        (self.inst / ".venv-lerobot" / "bin" / "python").unlink()
        r = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1]); import teleop_cli, stations; "
                            "stations.load = lambda: [stations.Station('nero-lab', 'N', 'nero', 'localhost', 'nero-teleop')]; "
                            "sys.exit(teleop_cli.export(['nero-lab', 's', '--task', 't']))",
                            str(Path(teleop_cli.__file__).parent)], capture_output=True, text=True, env={**os.environ, "HOME": str(self.home)})
        self.assertEqual(r.returncode, 3)
        self.assertIn("--setup", r.stdout)

    def test_needs_a_task(self):
        with mock.patch("sys.stderr"):
            self.assertEqual(self.run_export("nerorec_1"), 2)


if __name__ == "__main__":
    unittest.main()
