# Saved routes on the NERO arms: go to a spot by itself, do the fine work by hand

A **route** takes one arm by itself from its default position (`ready`) to a named spot on the bench (above rack A,
above the centrifuge, ...), along a path a person drove it once with teleop, and back the same way. Only the travel is
automatic: the delicate part at the spot (placing and holding tubes) stays with teleop.

- Each arm has its own routes: `left_rackA` and `right_rackA` are two different routes.
- A route always starts at `ready`. To go from one spot to another, the arm comes home first.
- The programs: `scripts/arm_routes.py` (recording, saving, playing), `yam_control.py` (the moves), `yam_live.py`
  (the session and `--go`), `scripts/teleop nero-go` / `nero-routes`. Tests: `tests/test_arm_routes.py`,
  `tests/test_nero_routes_sim.py`.

## In the headset (scripts/teleop nero-try / nero-record / nero-sim)

Each hand's **thumbstick** works its own arm's routes. The headset's status strip shows, per arm, the chosen spot and
what a click would do, e.g. `left arm: >rackA (click: go)` or `left arm: at rackA (click: back home)`.

| Thumbstick | What happens |
|---|---|
| flick left / right | choose the spot (from `NERO_SPOTS` in the settings) |
| click, the arm at ready | the arm goes along its saved route to the chosen spot |
| click, the arm at or near a spot | the arm goes back to ready along that spot's route |
| click during a move | the move stops; the arm holds where it is |
| side grip during a move | the move stops, and that hand has the arm from there (as after any grip press) |
| hold down 1.5 s, the arm at ready | recording a route to the chosen spot starts |
| hold down 1.5 s while recording | the route is saved |
| hold down 1.5 s, the arm away from ready | **back to ready, lifted**: the gripper goes straight up, then the arm goes back to ready (below) |

Start a move with the side grip released. The gripper is never moved by a route: what the arm holds stays held.

**Switching the sticks off** (2026-12-18): `NERO_THUMBSTICKS=off` in config/teleop_session.conf. The thumbsticks then do
nothing in a NERO session but **back to ready, lifted** (a hold of 1.5 s, the arm away from ready; a click stops it): no
choosing, going or recording, and the headset's page does not move its pictures by them. A stick clicked by accident
with the arm at ready otherwise starts a move; a hold of 1.5 s is not made by accident, and the headset says to keep
holding when the stick goes down. The saved routes stay, `nero-go` works, and at a session's end an arm at a spot still
goes home along its route. `on`, or no such line: as described here.

### Back to ready, lifted (issue #165)

**Off at the NERO station** (2026-12-25, `NERO_BACK_TO_READY=off` in config/stations/nero-lab.conf): on the real left
arm, after the bin, the lift took the arm's last link 1.1 cm over its hard box (z 0.585 m, the box top 0.57 m) and the
lab helper stopped both arms. The way back checked only the gripper's height, not the last link's. A hold away from
ready now only says that it is off.

**The last link's box** (issue #174). The way back now keeps the arm's last link inside its box (0.5 cm inside, as
teleop does) at every point and at every 1 deg between points. The lift stops at the last height where it is inside,
which may be no lift at all when the wrist is already near the top. Where no such way is found it is not started, and
the headset says why. Every step of any move by itself (this one, saved routes, `nero-go`) is also checked as it is
made: a step that would take the last link out, or further out, waits, and the move stops after a few seconds held. An
arm already outside may still come back in. In simulation, from the pose where it failed and from the 18 most twisted
poses of the left arm's demos, the last link never left its box (with the old way: 6 of the 19 went out, up to 37 mm,
the failed pose 29 mm); 17 reached ready, 2 were not started.

To try it before it is on for everyone: `NERO_BACK_TO_READY=on` in your own config/my_settings.conf (it overrides the
station's file), with an empty gripper and no demo recording; take the line out again afterwards.

For an arm that is stuck or twisted away from ready (its elbow turned far round after reaching the bin, the arm stiff):
**release the side grip and hold that hand's stick down 1.5 s.** The headset says "keep the stick down" when it goes
down. Then, by itself:

1. the gripper goes **straight up** 8 cm, to at least 10 cm above the ready pose's height (less where the last link
   would leave its box: below). Its angle may change where
   the wrist is at an end stop; what it holds stays held (the gripper is not moved);
2. the arm goes over to the point 10 cm above ready, **in ready's shape** (a twisted elbow comes back on the way), with
   the gripper never more than 5 cm below the lifted height;
3. it goes down to ready.

A click on the stick stops it and the arm holds where it is; the side grip stops it and that hand has the arm. The same
checks as teleop and routes apply (the other arm, the desk, itself, joint speed, the arm keeping up). Where there is no
such way (the gripper cannot go up, or the way over would bring it down), it says so and does not start: drive the arm
back by hand. In simulation, from the 18 most twisted poses of the left arm's demos (23-25 Dec), 17 got back to ready
in 6-10 s; one was not started (the way over would have brought the gripper down).

A demo being recorded is not stopped: the move is marked in its `meta.json` (`auto_moves`: which arm, what, from and to
in seconds from the demo's start), and its steps say `"arm": "auto"`, so that part can be cut out or the demo rejected.

### Recording a route

1. The arm is at `ready`. After the session starts, both arms are there.
2. Flick the stick to the spot's name, then **hold the stick down 1.5 s**. The strip shows `RECORDING rackA`.
3. Drive the arm there with teleop as usual: side grip, move, release. Take the way you want it to take: clear of
   the racks, the instruments and the other arm, and end **above** the spot, not in it.
4. **Hold the stick down 1.5 s** again: saved. The strip shows `route to rackA saved (N points, left_rackA.json)`.
5. Click to bring it back and check the route: click again and it goes there by itself.

Recording again under the same name replaces the route. The old one is kept as `left_rackA.prev.json`. The saved
path is the driven one simplified to a few points; it stays within 1 degree of it on every joint.

## Without the headset: scripts/teleop nero-go

```
scripts/teleop nero-go left rackA    # the left arm, from ready to rack A along its route; then it holds there
scripts/teleop nero-go left home     # back to ready along the route of the spot it stands at
```

It asks the go/no-go questions first. An arm that is switched off is then switched on and brought to ready, as at a
session's start. Ctrl-C stops the move where the arm is. Afterwards both arms stay on and hold. The next `nero-go` or
session takes them from there, and `tele.sh park left` / `right` parks them.

A session (nero-try / nero-record) refuses to start while an arm that is on stands at a spot: its start-up would walk
the arm straight to ready, not along the route. It says so; `scripts/teleop nero-go <arm> home` first.

## Where the routes are, and sharing them

- On the NERO PC, routes are saved in `~/nero-teleop/routes/nero/<arm>_<spot>.json` (the installed copy's folder).
  A sync never removes them.
- `scripts/teleop nero-routes` copies them into this checkout's `routes/nero/` and lists them. Then
  `git add routes/nero && git commit && git push` shares them through GitHub.
- `scripts/teleop nero-sync` installs routes from `routes/nero/` that the NERO PC does not have yet. A route the NERO
  PC already has is never replaced: the PC's own recordings stay.

## The route file

One JSON file per arm and spot. Other programs can use it as it is.

```json
{
 "format": "arm-route-1", "spot": "rackA", "arm": "left",
 "robot": "nero", "cell": "0c98e0c0e397edde", "speed_level": 7.5,
 "recorded": "2026-12-09 10:12:31", "driven_s": 11.0,
 "simplified": "4 of 552 points, within 1 deg of the driven path",
 "joints": "radians, joint 1 to joint 7 of the left arm (as the lab's helper and RoboCore number them)",
 "tool_frame": "the world frame of the teleop (NERO: RoboCore's bench frame of the lab's cell: ...)",
 "starts_at": "home (the NERO: its ready pose)",
 "points": [
  {"q": [0.015708, 0.429351, -0.022689, 1.520182, -0.144862, -0.37001, 1.162389],
   "tool": {"xyz_m": [0.38, 0.4474, 0.1601], "quat_xyzw": [-0.19431, 0.98094, 2e-05, 0.00035]}, "grip": 1.0},
  ...
 ]
}
```

- `points[i].q`: the arm's 7 joint angles, in radians. The arm goes from point to point in straight lines in joint
  space (all joints together). The first point is `ready`, the last is the spot.
- `points[i].tool`: where the gripper is at that point. `xyz_m` is in metres in the bench frame: origin on the desk
  top midway between the two arm bases, x toward the wall, y toward the left arm, z up. `quat_xyzw` is its angle.
  This is for reading and for other programs; the moves use `q`.
- `points[i].grip`: the gripper opening (0 closed, 1 open) as it was driven. It is never replayed.
- `cell`: RoboCore's compiled cell the tool positions were computed with.

## Safety: what is checked, and what is not

A route move is made by the same control step as teleop, under the same rules:

- **Checked:**
  - The arm keeps clear of the other arm, of itself and of the desk. A step that would come closer than allowed waits.
    Held 3 s, the move stops.
  - The command never runs more than 7 degrees ahead of where the joints are measured. A step that would waits for the
    arm.
  - The tracking check runs, and so do the lab helper's own watchdogs and box. Either one stops both arms.
  - Speed: every joint at most 20 deg/s (`NERO_ROUTE_SPEED`, rad/s), and the tool at most 10 cm/s.
- **Not checked:** the racks, the centrifuge, the mixer and anything else on the bench are **not** in the model. A
  route is clear of them only because a person drove it clear, and only while they stay where they were. If
  something is moved, record the route again.
- "Back home" from **near** a spot first goes straight to the route's end, up to 10 cm and 25 degrees away: lift
  clear of the rack before clicking.
- When a session ends (Ctrl-C, a lost connection, the time limit), an arm at a spot first goes home along its route.
  Then both are lowered and parked as always.
- As always: someone at the arms with the e-stop in reach.

## Settings (config/teleop_session.conf)

- `NERO_SPOTS=rackA,rackB,centrifuge,roller_mixer`: the spots the thumbstick chooses among. Use letters, digits, `_`
  and `-`. A spot with a saved route but no longer in the list can still be chosen.
- `NERO_ROUTE_SPEED=0.35`: rad/s, the fastest joint during a route move. It is never more than the speed level's.
