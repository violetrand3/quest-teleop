"""scripts/sim_scene.py: the simulated cell for the headset (shapes once, then where they are)."""

from __future__ import annotations

import base64
import json
import socket
import sys
import unittest
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
try:
    import mujoco
    import numpy as np

    import sim_scene
except ImportError:  # the operator's PC may have neither: the lab PC runs these
    mujoco = None

XML = """<mujoco><worldbody>
  <body name="bench_0"><geom name="bench_0/top" type="box" size="0.3 0.9 0.015" pos="0.25 0 -0.015" group="0"/></body>
  <body name="left/link1" pos="0 0.45 0.2"><joint name="j" type="hinge"/>
    <geom name="left/link1" type="box" size="0.02 0.02 0.1" group="2" rgba="0.5 0.5 0.5 1"/></body>
  <body name="hidden"><geom type="sphere" size="0.05" group="3"/></body>
</worldbody></mujoco>"""


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


@unittest.skipIf(mujoco is None, "needs mujoco and numpy (the lab PC's venv)")
class SimScene(unittest.TestCase):
    def test_simplify_merges_close_vertices_and_drops_collapsed_triangles(self):
        v = np.array([[0, 0, 0], [0.001, 0, 0], [0.1, 0, 0], [0, 0.1, 0]], dtype=float)
        f = np.array([[0, 2, 3], [1, 2, 3], [0, 1, 2]])
        nv, nf = sim_scene.simplify(v, f, cell=0.005)
        self.assertEqual(len(nv), 3)
        self.assertEqual(len(nf), 1)  # the two triangles became one; the one between the merged pair vanished

    def test_shapes_are_the_visual_ones_and_the_desk_top(self):
        m = mujoco.MjModel.from_xml_string(XML)
        names = [s["name"] for s in sim_scene.shapes(m)]
        self.assertEqual(sorted(names), ["bench_0/top", "left/link1"])

    def test_served_mesh_and_state(self):
        m = mujoco.MjModel.from_xml_string(XML)
        d = mujoco.MjData(m)
        mujoco.mj_kinematics(m, d)
        port = free_port()
        srv = sim_scene.SceneServer(m, port)
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/mesh", timeout=5) as r:
                self.assertEqual(r.headers["Access-Control-Allow-Origin"], "*")
                j = json.loads(r.read())
            box = next(g for g in j["geoms"] if g["name"] == "left/link1")
            self.assertEqual(len(base64.b64decode(box["v"])), 8 * 3 * 4)
            self.assertEqual(len(base64.b64decode(box["f"])), 12 * 3 * 4)
            srv.publish(d, [{"kind": "box", "id": "block"}])
            st = json.loads(srv._state)
            row = next(r for r in st["g"] if r[0] == box["id"])
            self.assertAlmostEqual(row[2], 0.45)  # y of the link's place
            self.assertEqual(st["o"][0]["id"], "block")
        finally:
            srv.close()


if __name__ == "__main__":
    unittest.main()
