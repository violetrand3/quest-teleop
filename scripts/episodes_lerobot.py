#!/usr/bin/env python3
"""Exports recorded two-arm demos (NERO, YAM: episodes/<session>/episode_NNNN/) as a LeRobot dataset, the format
robot-learning code loads directly (huggingface.co/docs/lerobot). Written with LeRobot's own code
(LeRobotDataset.create / add_frame / save_episode / finalize), so the files are always in the format the library
of that version expects (its format changed in 2025, to v3.0); it runs in its own Python environment on the
station's PC (scripts/teleop export-setup makes it: ~/<installed copy>/.venv-lerobot).

    episodes_lerobot.py <session folder> ... --out <folder> --task "what the demos do" [--all] [--cams rs_color,...]

Which demos: those a reviewer accepted on the station's page (reviews/<session>.json next to episodes/), or with
--all every saved one. Each demo becomes one LeRobot episode, one row per picture of the first camera:
  observation.state  both arms' measured joints and gripper (left 7 + gripper, right 7 + gripper: 16 numbers),
                     at the step nearest the picture's time (the steps are 50 a second, the pictures 15)
  action             what the teleoperation commanded then (q_cmd: the same 16)
  observation.images.<camera>  the picture (other cameras: their picture nearest in time)
  task               the --task words
The rate is the first camera's (15 a second for the D415 as recorded). The recordings are read, never changed.
Demos of a session that left an arm out (NERO_ARMS=right, meta.json active_arms; issue #185) have only the arms used in
observation.state and action (right 7 + gripper: 8 numbers, named right_...): the left arm's values were not valid and
are not made up. Such demos and two-arm demos cannot be in one dataset: export them separately.
"""

from __future__ import annotations

import argparse
import bisect
import io
import json
import shutil
import sys
from pathlib import Path

ARMS = ("left", "right")
JOINTS = 7  # the NERO's; a demo's own steps say how many (joints_of: the YAM has 6)


def names(joints: int = JOINTS, arms: tuple = ARMS) -> list[str]:
    return [f"{a}_{n}" for a in arms for n in [f"joint_{i}" for i in range(1, joints + 1)] + ["gripper"]]


def arms_of(ep: Path) -> tuple:
    """the arms whose values a demo recorded as valid (meta.json active_arms; both before it was written)"""
    meta = json.loads((ep / "meta.json").read_text()) if (ep / "meta.json").exists() else {}
    used = tuple(a for a in ARMS if a in (meta.get("active_arms") or ARMS))
    return used or ARMS


def joints_of(step: dict, arms: tuple = ARMS) -> int:
    """the arm's joints in a recorded step: its commanded values less the gripper"""
    return len(step[arms[0]]["q_cmd"]) - 1


def read_steps(ep: Path) -> list[dict]:
    out = []
    with open(ep / "steps.jsonl") as f:
        for line in f:
            if line.strip():
                out.append(json.loads(line))
    return out


def read_frames(ep: Path, cam: str) -> list[dict]:
    """[{i, t, off, len}] of a camera's raw recording cam_<cam>.mjpeg (each picture one JPEG, at off, len bytes)"""
    with open(ep / f"cam_{cam}.frames.jsonl") as f:
        return [json.loads(x) for x in f if x.strip()]


def nearest(ts: list[int], t: int) -> int:
    i = bisect.bisect_left(ts, t)
    if i == 0:
        return 0
    if i == len(ts):
        return len(ts) - 1
    return i if ts[i] - t < t - ts[i - 1] else i - 1


def vec(step: dict, key: str, joints: int = JOINTS, arms: tuple = ARMS) -> list[float]:
    v = []
    for a in arms:
        q = step[a][key]
        if q is None or step[a].get("valid") is False:
            raise ValueError(f"{key} of the {a} arm is not valid in this step (the arm was left out of its session)")
        if len(q) < joints + 1:
            raise ValueError(f"{key} of the {a} arm has {len(q)} values, not {joints + 1}")
        v += [float(x) for x in q[:joints + 1]]
    return v


def plan_episode(ep: Path, cams: list[str]) -> list[dict]:
    """the rows of one demo: for each picture of the first camera inside the steps' time, the step and the picture of
    each camera to use ({"step": index, "frames": {cam: frame record}})"""
    steps = read_steps(ep)
    st_t = [s["t"] for s in steps]
    frames = {c: read_frames(ep, c) for c in cams}
    fr_t = {c: [x["t"] for x in frames[c]] for c in cams}
    rows = []
    for fr in frames[cams[0]]:
        if not (st_t[0] <= fr["t"] <= st_t[-1]):
            continue
        rows.append({"step": nearest(st_t, fr["t"]), "t": fr["t"],
                     "frames": {c: frames[c][nearest(fr_t[c], fr["t"])] for c in cams}})
    return rows, steps


def picture(ep: Path, cam: str, fr: dict, cache: dict):
    """one picture as an array (height, width, 3), decoded from the raw recording"""
    import numpy as np
    from PIL import Image

    f = cache.get(cam)
    if f is None:
        f = cache[cam] = open(ep / f"cam_{cam}.mjpeg", "rb")
    f.seek(fr["off"])
    return np.asarray(Image.open(io.BytesIO(f.read(fr["len"]))).convert("RGB"))


def accepted(session: Path) -> dict[str, str]:
    """{episode: verdict} from the station page's reviews (reviews/<session>.json beside episodes/)"""
    p = session.parent.parent / "reviews" / f"{session.name}.json"
    try:
        return {e: r.get("verdict", "") for e, r in json.loads(p.read_text()).items()}
    except (OSError, ValueError):
        return {}


def choose(sessions: list[Path], take_all: bool) -> list[Path]:
    out = []
    for s in sessions:
        verdicts = accepted(s)
        for ep in sorted(s.glob("episode_[0-9][0-9][0-9][0-9]")):
            meta = json.loads((ep / "meta.json").read_text()) if (ep / "meta.json").exists() else {}
            if meta.get("outcome", "saved") != "saved" or not (ep / "steps.jsonl").exists():
                continue
            if take_all or verdicts.get(ep.name) == "accepted":
                out.append(ep)
    return out


def camera_shape(ep: Path, cam: str) -> tuple[int, int, int]:
    fr = read_frames(ep, cam)[0]
    return tuple(picture(ep, cam, fr, {}).shape)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("sessions", nargs="+", type=Path)
    ap.add_argument("--out", required=True, type=Path, help="the dataset's folder (made; must not exist)")
    ap.add_argument("--task", required=True, help="what the demos do, in words (LeRobot's task)")
    ap.add_argument("--all", action="store_true", help="every saved demo, not only the accepted ones")
    ap.add_argument("--cams", default="", help="cameras, with commas (default: those every chosen demo recorded)")
    ap.add_argument("--robot-type", default="nero_bimanual")
    ap.add_argument("--repo-id", default="", help="the dataset's name (default: local/<out folder's name>)")
    a = ap.parse_args(argv)

    eps = choose([s.resolve() for s in a.sessions], a.all)
    if not eps:
        print("No demo to export: none is accepted on the station's page yet (or use --all for every saved demo).")
        return 1
    # a camera counts only where it gave pictures: one that gave none in a demo (left out while it had no picture,
    # episode_recorder.py) is not in that demo
    have = [{c for c, v in (json.loads((e / "meta.json").read_text()).get("cameras") or {}).items() if (v or {}).get("frames")}
            & {p.name.removeprefix("cam_").removesuffix(".frames.jsonl") for p in e.glob("cam_*.frames.jsonl")}
            for e in eps]
    cams = [c for c in a.cams.split(",") if c] or sorted(set.intersection(*have))
    missing = [str(e) for e, h in zip(eps, have) if not set(cams) <= h]
    if not cams or missing:
        print(f"Cameras {cams or 'none'}: not recorded in every chosen demo ({', '.join(missing[:3])}). Choose with --cams.")
        return 1
    used = {e: arms_of(e) for e in eps}
    if len(set(used.values())) > 1:
        print("These demos record different arms (" + "; ".join(f"{'+'.join(k)}: {sum(1 for v in used.values() if v == k)} demos"
              for k in sorted(set(used.values()))) + "): export the one-arm and the two-arm demos into separate datasets.")
        return 1
    arms = used[eps[0]]
    fps = round(json.loads((eps[0] / "meta.json").read_text())["cameras"][cams[0]].get("fps", 15))
    if a.out.exists():
        print(f"{a.out} exists already: choose a new folder.")
        return 1

    from lerobot.datasets.lerobot_dataset import LeRobotDataset  # here: the rest runs without LeRobot (its tests)
    import numpy as np

    joints = joints_of(read_steps(eps[0])[0], arms)
    n = names(joints, arms)
    features = {"observation.state": {"dtype": "float32", "shape": (len(n),), "names": n},
                "action": {"dtype": "float32", "shape": (len(n),), "names": n}}
    for c in cams:
        features[f"observation.images.{c}"] = {"dtype": "video", "shape": camera_shape(eps[0], c), "names": ["height", "width", "channels"]}
    ds = LeRobotDataset.create(repo_id=a.repo_id or f"local/{a.out.name}", fps=fps, features=features, root=a.out,
                               robot_type=a.robot_type, use_videos=True)
    made, ok = [], False
    try:
        for ep in eps:
            rows, steps = plan_episode(ep, cams)
            if len(rows) < 2:
                print(f"{ep}: fewer than 2 pictures inside the recorded steps, left out")
                continue
            cache: dict = {}
            for r in rows:
                s = steps[r["step"]]
                frame = {"observation.state": np.asarray(vec(s, "q_meas", joints, arms), dtype=np.float32),
                         "action": np.asarray(vec(s, "q_cmd", joints, arms), dtype=np.float32), "task": a.task}
                for c in cams:
                    frame[f"observation.images.{c}"] = picture(ep, c, r["frames"][c], cache)
                ds.add_frame(frame)
            ds.save_episode()
            for f in cache.values():
                f.close()
            made.append((ep, len(rows)))
            print(f"{ep.parent.name}/{ep.name}: {len(rows)} rows ({len(rows) / fps:.1f} s)", flush=True)
        ok = True
    finally:
        ds.finalize()
        if not ok:  # a half-made dataset would only block the next try ("exists already")
            shutil.rmtree(a.out, ignore_errors=True)
            print(f"The export stopped: {a.out} removed.", file=sys.stderr)
    (a.out / "SOURCE.json").write_text(json.dumps({"from": [f"{e.parent.name}/{e.name}" for e, _ in made], "task": a.task,
                                                   "cameras": cams, "fps": fps, "state_names": n, "arms": list(arms),
                                                   "chosen": "every saved demo" if a.all else "demos accepted on the station's page"}, indent=1))
    print(f"LeRobot dataset: {a.out} ({len(made)} episodes, {sum(k for _, k in made)} rows, {fps} a second)")
    return 0 if made else 1


if __name__ == "__main__":
    sys.exit(main())
