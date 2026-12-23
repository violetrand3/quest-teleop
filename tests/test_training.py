"""A trainee's results and Level (issue #45; docs/training_levels.md): who practised is kept in each practice result,
scripts/training.py works out Level 0 from them, station_server.py --results prints it with their demos' reviews, and
scripts/teleop results <station> <name> runs that on the station."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import practice  # noqa: E402
import stations  # noqa: E402
import teleop_cli  # noqa: E402
import training  # noqa: E402


def pick(passed: bool = True, lost: int = 0, at: str = "2026-12-22 10:00:00") -> dict:
    return {"exercise": "pick", "passed": passed, "total_s": 200.0 if passed else None, "placed": 4 if passed else 2,
            "blocks": 4, "lost": lost, "held_by_safety_rules": 1, "written": at}


def reach(passed: bool = True, at: str = "2026-12-22 09:00:00") -> dict:
    return {"exercise": "reach", "passed": passed, "total_s": 60.0, "reached": 8, "targets": 8, "written": at}


class Level0(unittest.TestCase):
    def test_reach_once_and_pick_twice_in_a_row(self):
        self.assertEqual(training.level0([reach(), pick(), pick()]), (True, []))

    def test_what_is_missing_is_said(self):
        ok, missing = training.level0([pick(), pick(passed=False), pick()])
        self.assertFalse(ok)
        self.assertEqual(len(missing), 2)
        self.assertIn("reach: pass it once", missing[0])
        self.assertIn("best so far: 1 in a row", missing[1])

    def test_a_pass_with_too_many_blocks_lost_does_not_count(self):
        self.assertFalse(training.level0([reach(), pick(), pick(lost=3)])[0])
        self.assertTrue(training.level0([reach(), pick(lost=2), pick(lost=2)])[0])


class Level1(unittest.TestCase):
    def angle(self, passed=True):
        return {"exercise": "angle", "passed": passed, "total_s": 100.0, "reached": 8, "targets": 8,
                "pointing_off_deg": 4.0, "wrist_off_deg": 7.0, "written": "2026-12-23 10:00:00"}

    def test_3_of_the_last_5_and_the_ones_not_built_yet(self):
        rs = [self.angle(False)] * 4 + [self.angle(), self.angle(False), self.angle(), self.angle(False), self.angle()]
        ok, lines = training.level1(rs, ("angle",))
        self.assertFalse(ok)  # handover and re-grip do not exist yet
        self.assertIn("angle: passed 3 of the last 5", lines[0])
        self.assertEqual(lines[1:], ["handover: not built yet", "regrip: not built yet"])
        self.assertIn("passed 2 of the last 5", training.level1(rs[:-1], ("angle",))[1][0])
        self.assertTrue(training.level1([{"exercise": e, "passed": True} for e in training.LEVEL1] * 3, training.LEVEL1)[0])

    def test_a_handover_result_reads(self):
        line = training.line({"exercise": "handover", "passed": False, "total_s": None, "placed": 1, "rounds": 2,
                              "let_go_without_handover": 1, "written": "2026-12-23 11:00:00"})
        self.assertIn("1/2 bars handed over and placed, 1 laid down without a handover", line)

    def test_the_smoothness_mark_is_information_only(self):
        jerky = {**self.angle(), "smoothness": {"mark": 40}}
        self.assertTrue(training.level1_pass(jerky))
        self.assertIn("angle: passed 3 of the last 3", training.level1([jerky] * 3, ("angle",))[1][0])
        self.assertNotIn("smoothness", training.line(jerky))  # kept, not shown until tuned (#69)
        self.assertNotIn("pass mark", training.line(jerky))

    def test_a_regrip_result_reads(self):
        line = training.line({"exercise": "regrip", "passed": True, "total_s": 90.0, "reached": 6, "targets": 6, "grips": 14,
                              "longest_stretch_m": 0.53, "written": "2026-12-23 12:00:00"})
        self.assertIn("6/6 targets, 14 grips, longest stretch 53 cm", line)
        old = training.line({"exercise": "regrip", "passed": False, "reached": 6, "targets": 6, "grips": 10,
                             "stretched_too_far": 4, "written": "2026-12-22 21:14:00"})
        self.assertIn("stretched too far 4x", old)  # results from before #68

    def test_an_angle_result_reads(self):
        self.assertIn("8/8 targets, 4 deg off pointing, 7 at the wrist", training.line(self.angle()))


class Files(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        (self.d / "logs").mkdir()

    def put(self, session: str, r: dict, who: str | None = "anna") -> None:
        (self.d / "logs" / f"practice_{session}.json").write_text(json.dumps({**r, **({"operator": who} if who else {})}))

    def test_only_this_persons_results_oldest_first(self):
        self.put("nerosim_2", pick(at="2026-12-22 11:00:00"))
        self.put("nerosim_1", reach(at="2026-12-22 09:00:00"), who="Anna")
        self.put("nerosim_3", pick(), who="ben")
        self.put("nerosim_4", pick(), who=None)  # before names were kept
        (self.d / "logs" / "practice_nerosim_5.json").write_text("{not json")
        got = training.practice_results(self.d / "logs", "anna")
        self.assertEqual([(r["session"], r["exercise"]) for r in got], [("nerosim_1", "reach"), ("nerosim_2", "pick")])

    def test_the_result_file_keeps_who_practised(self):
        ex = mock.Mock()
        ex.result.return_value = {"exercise": "pick", "passed": True}
        practice.save(ex, self.d / "r.json", "anna")
        self.assertEqual(json.loads((self.d / "r.json").read_text())["operator"], "anna")
        practice.save(ex, self.d / "s.json")
        self.assertNotIn("operator", json.loads((self.d / "s.json").read_text()))

    def test_the_station_prints_results_demos_and_level(self):
        for i, r in enumerate([reach(at="2026-12-22 09:00:00"), pick(at="2026-12-22 10:00:00"), pick(at="2026-12-22 11:00:00")]):
            self.put(f"nerosim_{i}", r)
        ep = self.d / "episodes" / "nerorec_1" / "episode_0001"
        ep.mkdir(parents=True)
        (self.d / "episodes" / "nerorec_1" / "episode_0002").mkdir()
        (self.d / "by_operator" / "anna").mkdir(parents=True)
        (self.d / "by_operator" / "anna" / "nerorec_1").symlink_to("../../episodes/nerorec_1")
        (self.d / "reviews").mkdir()
        (self.d / "reviews" / "nerorec_1.json").write_text(json.dumps({"episode_0001": {"verdict": "accepted"}}))
        r = subprocess.run([sys.executable, str(ROOT / "scripts" / "station_server.py"), "--dir", str(self.d), "--results", "Anna"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("anna: practice results (newest first)", r.stdout)
        self.assertIn("Level 0 (simulation basics): PASSED", r.stdout)
        self.assertIn("Demos recorded: 2 in 1 session(s); 1 accepted, 0 rejected, 1 not reviewed yet; 100 % of the reviewed ones accepted", r.stdout)
        self.assertIn("Level reached: 0", r.stdout)
        self.assertIn("angle: passed 0 of the last 0", r.stdout)
        lines = r.stdout.splitlines()
        self.assertLess(lines.index(next(x for x in lines if "11:00" in x)), lines.index(next(x for x in lines if "09:00" in x)))

    def test_a_name_that_is_not_one_is_refused(self):
        r = subprocess.run([sys.executable, str(ROOT / "scripts" / "station_server.py"), "--dir", str(self.d), "--results", "../x"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)


class Commands(unittest.TestCase):
    def test_results_runs_on_the_station(self):
        st = stations.Station("nero-lab", "NERO lab", "nero", "localhost", "nero-teleop")
        with mock.patch.object(stations, "load", return_value=[st]), mock.patch.object(teleop_cli, "on_station", return_value=0) as on:
            self.assertEqual(teleop_cli.main(["results", "nero-lab", "anna"]), 0)
        on.assert_called_once_with(st, ["--results", "anna"])
        with mock.patch.object(stations, "load", return_value=[st]), mock.patch("sys.stderr"):
            self.assertEqual(teleop_cli.main(["results", "nero-lab"]), 2)

    def test_a_practice_session_passes_the_name_to_the_lab_program(self):
        self.assertIn("--exercise-operator $OPERATOR_NAME", (ROOT / "scripts" / "ops" / "lab_args.sh").read_text())
        self.assertIn('lab_args.sh"; lab_args', (ROOT / "scripts" / "ops" / "yam_session.sh").read_text())
        teleop = (ROOT / "scripts" / "teleop").read_text()
        self.assertEqual(teleop.count('[ -n "${TELEOP_PRACTICE:-}" ] && ask_operator practising'), 2)  # nero-sim, yam-sim

    @unittest.skipIf(shutil.which("bash") is None, "needs bash")
    def test_the_question_says_practising(self):
        script = ('die() { echo "STOP: $*"; exit 2; }\n. "$ROOT/scripts/ops/ask_operator.sh"\n'
                  'ask_operator practising; echo "NAME=$OPERATOR_NAME"')
        with tempfile.TemporaryDirectory() as r:
            out = subprocess.run(["bash", "-c", script], input="Anna\n", capture_output=True, text=True,
                                 env=dict(os.environ, ROOT=str(ROOT), R=r, LOCAL="0", OPERATOR="")).stdout
        self.assertIn("Who is practising?", out)
        self.assertIn("NAME=anna", out)


if __name__ == "__main__":
    unittest.main()
