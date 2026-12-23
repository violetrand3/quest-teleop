"""A session over the internet (issue #121): the arms hold while the operator's hands arrive too late, and follow again
only after the link is back and the hand is released and gripped again. Runs anywhere (the arms are a stand-in)."""

from __future__ import annotations

import dataclasses
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

from teleop_input import ACTIVE, ARMED, WAIT_RELEASE  # noqa: E402
from test_yam_teleop import Hand, Rig  # noqa: E402
from yam_input import LinkDelay  # noqa: E402
from yam_teleop import what_to_do  # noqa: E402

MS = 1_000_000


def pkt(send_ms, rtt=None, run="run1"):
    p = {"send_mono_ns": int(send_ms * MS), "sender_run": run}
    if rtt is not None:
        p["link_rtt_ms"] = rtt
    return p


class Measure(unittest.TestCase):
    def test_the_change_in_arrival_counts_not_the_clocks(self):
        d = LinkDelay(250)
        # the sender's clock is 5 s behind this one: only how much later than the best a packet arrives counts
        for i in range(10):
            d.update(pkt(i * 20), (5000 + i * 20 + 30) * MS)
        self.assertAlmostEqual(d.ms, 0.0)
        d.update(pkt(200), (5000 + 200 + 30 + 120) * MS)  # this one took 120 ms more
        self.assertAlmostEqual(d.ms, 120.0)

    def test_half_the_senders_round_trip(self):
        d = LinkDelay(250)
        d.update(pkt(0, rtt=380), 1000 * MS)
        self.assertAlmostEqual(d.ms, 190.0)

    def test_slow_only_after_a_while_and_back_only_after_longer(self):
        d, t = LinkDelay(250), 0
        d.update(pkt(0), 0)
        for t in range(20, 300, 20):  # 280 ms over the limit (600 ms round trip): not yet
            self.assertFalse(d.update(pkt(t, rtt=600), t * MS))
        self.assertTrue(d.update(pkt(320, rtt=600), 320 * MS))
        for t in range(340, 1320, 20):  # under it again: still holding for a second
            self.assertTrue(d.update(pkt(t, rtt=100), t * MS))
        self.assertFalse(d.update(pkt(1360, rtt=100), 1360 * MS))

    def test_one_late_packet_is_not_slow(self):
        d = LinkDelay(250)
        d.update(pkt(0), 0)
        d.update(pkt(20), 420 * MS)  # one packet 400 ms late
        self.assertFalse(d.slow)
        for t in range(40, 400, 20):
            d.update(pkt(t), (t + 0) * MS)
        self.assertFalse(d.slow)

    def test_a_new_sender_starts_over(self):
        d = LinkDelay(250)
        d.update(pkt(0, run="a"), 0)
        d.update(pkt(0, run="b"), 900 * MS)  # another clock: not 900 ms late
        self.assertAlmostEqual(d.ms, 0.0)


class SlowHand(Hand):
    slow = False

    def view(self, now_ns):
        v = super().view(now_ns)
        return dataclasses.replace(v, sample=dataclasses.replace(v.sample, link_slow=self.slow))


class Hold(unittest.TestCase):
    def rig(self):
        r = Rig()
        r.hands = {"left": SlowHand(), "right": SlowHand()}
        r.step()
        return r

    def test_the_arm_holds_and_needs_a_new_grip_after_the_link_is_back(self):
        r = self.rig()
        self.assertEqual(r.engage("left")["left"].clutch, ACTIVE)
        r.hands["left"].slow = True
        rep = r.step()
        self.assertEqual(rep["left"].clutch, WAIT_RELEASE)  # let go: it holds where it is
        x = r.pair.cmd["left"][0]
        r.hands["left"].p = (0.0, 1.0, -0.40)
        rep = r.step(10)
        self.assertEqual(r.pair.cmd["left"][0], x)  # the hand moved, the arm did not
        self.assertIn("LINK TOO SLOW", " ".join(rep["left"].notes))
        r.hands["left"].slow = False  # back, but the grip is still held: no jump to where the hand is now
        rep = r.step(10)
        self.assertEqual(rep["left"].clutch, WAIT_RELEASE)
        self.assertEqual(r.pair.cmd["left"][0], x)
        self.assertEqual(r.engage("left")["left"].clutch, ACTIVE)  # released and gripped again

    def test_no_engaging_while_slow(self):
        r = self.rig()
        r.hands["left"].slow = True
        r.hands["left"].grip = 0.0
        r.step()
        r.hands["left"].grip = 1.0
        self.assertNotEqual(r.step(5)["left"].clutch, ACTIVE)
        self.assertNotEqual(r.step()["left"].clutch, ARMED)

    def test_the_operator_is_told(self):
        self.assertIn("LINK TOO SLOW", what_to_do("left", "link_slow"))


class Wiring(unittest.TestCase):
    def test_a_server_started_session_gets_the_stations_limit(self):
        import subprocess

        script = (f'P={ROOT}; ARMS="--arms real"; N=x; . scripts/ops/lab_args.sh; '
                  'lab_program_args; TELEOP_SERVER_START=1 REMOTE_MAX_DELAY_MS=300 lab_program_args')
        out = subprocess.run(["bash", "-c", script], cwd=ROOT, capture_output=True, text=True).stdout.splitlines()
        self.assertNotIn("--max-link-delay-ms", out[0])  # a session from a lab PC: not checked
        self.assertIn("--max-link-delay-ms 300", out[1])

    def test_the_sender_reports_its_round_trip(self):
        src = (ROOT / "scripts" / "quest_pose_stream_sender.py").read_text()
        self.assertIn('pkt["link_rtt_ms"]', src)


if __name__ == "__main__":
    unittest.main()
