"""The simulated cell for the headset: its shapes once, then where each one is, many times a second.

The headset page (web/headset.html) draws the simulated arms, the desk and a practice exercise's objects (practice.py)
in front of the operator, so practice in the simulation looks like the robot and not like the operator's own hands.

    GET /mesh   the shapes, once: {"geoms": [{"id", "rgba", "v": base64 float32 xyz, "f": base64 uint32 triangles}]}
                in each shape's own frame (metres). The arms' meshes are simplified (vertices merged on a grid of
                CELL m: ~70 000 triangles instead of ~520 000, which the headset draws easily).
    GET /ws     WebSocket: {"g": [[id, x, y, z, qw, qx, qy, qz], ...], "o": [object, ...]} at each publish(); only the
                newest is sent (a slow link skips states, it never falls behind).

On loopback only (the session script tunnels it to the operator's PC, and adb takes it to the headset). Read-only: the
page sends nothing that this side acts on.
"""

from __future__ import annotations

import base64
import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import mujoco
import numpy as np

from quest_web_source import ws_accept, ws_frame

CELL = 0.005  # m: the grid the arms' mesh vertices are merged on
DESK_BODIES = ("bench_0",)  # the desk's shapes (collision only in the model, group 0) are drawn too: their top and edge
DESK_GEOMS = ("bench_0/top", "bench_0/edge")


def simplify(v: np.ndarray, f: np.ndarray, cell: float = CELL) -> tuple[np.ndarray, np.ndarray]:
    """vertex clustering: the vertices in one grid cell become their mean; triangles that collapse are dropped"""
    k = np.floor(v / cell).astype(np.int64)
    _, inv = np.unique(k, axis=0, return_inverse=True)
    inv = inv.ravel()
    n = int(inv.max()) + 1
    nv = np.zeros((n, 3))
    np.add.at(nv, inv, v)
    nv /= np.bincount(inv, minlength=n)[:, None]
    nf = inv[f]
    ok = (nf[:, 0] != nf[:, 1]) & (nf[:, 1] != nf[:, 2]) & (nf[:, 0] != nf[:, 2])
    nf = nf[ok]
    _, first = np.unique(np.sort(nf, axis=1), axis=0, return_index=True)
    return nv.astype(np.float32), nf[np.sort(first)].astype(np.uint32)


def box_mesh(half: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    s = np.array([[x, y, z] for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)], dtype=np.float32) * half.astype(np.float32)
    f = np.array([[0, 1, 3], [0, 3, 2], [4, 6, 7], [4, 7, 5], [0, 4, 5], [0, 5, 1], [2, 3, 7], [2, 7, 6],
                  [0, 2, 6], [0, 6, 4], [1, 5, 7], [1, 7, 3]], dtype=np.uint32)
    return s, f


def shapes(m: mujoco.MjModel) -> list[dict]:
    """the shapes drawn: the cell's visual shapes (group 2: arms, grippers, brackets) and the desk's top"""
    b64 = lambda a: base64.b64encode(np.ascontiguousarray(a).tobytes()).decode()  # noqa: E731
    out = []
    for g in range(m.ngeom):
        name = mujoco.mj_id2name(m, mujoco.mjtObj.mjOBJ_GEOM, g) or ""
        if m.geom_group[g] != 2 and name not in DESK_GEOMS:
            continue
        t = m.geom_type[g]
        if t == mujoco.mjtGeom.mjGEOM_MESH:
            mid = m.geom_dataid[g]
            v = m.mesh_vert[m.mesh_vertadr[mid] : m.mesh_vertadr[mid] + m.mesh_vertnum[mid]]
            f = m.mesh_face[m.mesh_faceadr[mid] : m.mesh_faceadr[mid] + m.mesh_facenum[mid]]
            v, f = simplify(np.asarray(v, dtype=np.float64), np.asarray(f))
        elif t == mujoco.mjtGeom.mjGEOM_BOX:
            v, f = box_mesh(m.geom_size[g])
        else:
            continue
        rgba = [round(float(c), 3) for c in m.geom_rgba[g]]
        if name in DESK_GEOMS:
            rgba = [0.55, 0.45, 0.35, 1.0] if name.endswith("top") else [0.35, 0.3, 0.25, 1.0]
        out.append({"id": int(g), "name": name, "rgba": rgba, "v": b64(v), "f": b64(f)})
    return out


class SceneServer:
    def __init__(self, model: mujoco.MjModel, port: int, host: str = "127.0.0.1"):
        self.geoms = shapes(model)
        self.ids = [s["id"] for s in self.geoms]
        self._mesh = json.dumps({"geoms": self.geoms}).encode()
        self._state = ""
        self._seq = 0
        self._cv = threading.Condition()
        self._running = True
        outer = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):  # quiet
                pass

            def do_GET(self):
                path = self.path.split("?", 1)[0]
                if path == "/mesh":
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(outer._mesh)))
                    self.send_header("Access-Control-Allow-Origin", "*")  # the page comes from the PC's other port
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(outer._mesh)
                elif path == "/ws" and self.headers.get("Upgrade", "").lower() == "websocket":
                    outer._serve_ws(self)
                else:
                    self.send_error(404)

        class Server(ThreadingHTTPServer):
            def handle_error(self, request, client_address):  # a page that went away mid-request: nothing to report
                pass

        self.srv = Server((host, port), H)
        self.srv.daemon_threads = True
        threading.Thread(target=self.srv.serve_forever, name="sim-scene", daemon=True).start()

    def publish(self, d: mujoco.MjData, objects: list | None = None, panel: dict | None = None) -> None:
        """the newest state: each drawn shape's place and turn (from d, after mj_kinematics), the exercise's objects,
        and what its panel shows (practice.panel)"""
        q = np.empty(4)
        g = []
        for i in self.ids:
            mujoco.mju_mat2Quat(q, d.geom_xmat[i])
            p = d.geom_xpos[i]
            g.append([i, round(float(p[0]), 4), round(float(p[1]), 4), round(float(p[2]), 4),
                      round(float(q[0]), 4), round(float(q[1]), 4), round(float(q[2]), 4), round(float(q[3]), 4)])
        text = json.dumps({"g": g, "o": objects or [], **({"p": panel} if panel else {})}, separators=(",", ":"))
        with self._cv:
            self._state, self._seq = text, self._seq + 1
            self._cv.notify_all()

    def _serve_ws(self, h: BaseHTTPRequestHandler) -> None:
        h.send_response(101, "Switching Protocols")
        h.send_header("Upgrade", "websocket")
        h.send_header("Connection", "Upgrade")
        h.send_header("Sec-WebSocket-Accept", ws_accept(h.headers["Sec-WebSocket-Key"]))
        h.end_headers()
        h.wfile.flush()
        seen = -1
        try:
            while self._running:
                with self._cv:
                    self._cv.wait_for(lambda: self._seq != seen or not self._running, timeout=1.0)
                    if self._seq == seen:
                        continue
                    seen, text = self._seq, self._state
                h.wfile.write(ws_frame(text))
                h.wfile.flush()
        except OSError:
            pass
        finally:
            try:
                h.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def close(self) -> None:
        self._running = False
        with self._cv:
            self._cv.notify_all()
        self.srv.shutdown()
        self.srv.server_close()
