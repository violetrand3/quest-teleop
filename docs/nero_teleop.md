# Bimanual NERO teleop

The two AgileX NERO arms of the Nine Scale lab (PC tirth-ninescale), driven by the two Quest controllers the YAM
way: the left hand drives the left arm, the right hand the right arm; hold the side grip to move, the index trigger
closes the gripper. It is the YAM's teleop (`yam_teleop`, `yam_control`, `yam_limits`, the session, the recorder),
unchanged except that the arms have 7 joints; only the arm layer and the setup are the NERO's own.

**Status (2026-12-07): all three steps run on the real lab: the simulation, the cameras and the D415's 3D scene in the headset, and the real arms (sessions at speed levels 7.5 and 15; 10 next). It runs from an operator's PC over the network, or at the NERO PC itself (below). On GitHub's `main` since 2026-12-07.** The steps:

1. simulated NERO arms, run on the NERO lab's PC (its arms and cameras are not touched): the feel in the headset;
2. the lab's cameras in the headset (the D415's depth scene and the wrist cameras, as `YAM_STEREO=depth`), no arm motion;
3. the real arms, through the lab's arm helper (RoboCore's `python/dev/nero_side.py`), someone at the e-stop.

## Commands

```
scripts/teleop nero-sync     # install this checkout on the NERO PC (committed and pushed, as sync)
scripts/teleop nero-setup    # once: the Python environment there (.venv-nero: MuJoCo as RoboCore's, mink, viser,
                             # OpenCV, pyrealsense2; imageio-ffmpeg's ffmpeg where the PC has none)
scripts/teleop nero-cameras  # the lab's cameras on this PC's camera page, http://127.0.0.1:18091/ (no arm moves)
scripts/teleop nero-sim      # simulated arms on the NERO PC: no arm moves. The lab's cameras in the headset (the D415
                             # as a 3D scene, the wrist cameras above); the simulated arms at http://127.0.0.1:18767/
scripts/teleop nero-try      # THE REAL ARMS MOVE (step 3, below); nero-record: the same, recording demos
scripts/teleop stop          # from a second terminal: ends the session
scripts/teleop nero-go left rackA   # one arm by itself along its saved route to a spot (home: back); no headset
scripts/teleop nero-routes   # the routes saved on the NERO PC -> routes/nero here, to commit and push
```

**Saved routes** (docs/nero_routes.md): in every NERO session, each hand's thumbstick sends its arm by itself from
ready to a named spot (rack A, the centrifuge, ...) along a route driven once with teleop, and back. The fine work at
the spot stays with teleop. Holding the stick down records a new route.

## At the NERO PC itself

Someone next to the arms can run the sessions on the lab PC, with the headset's cable in that PC. There is no SSH and
no tunnel then, and the hand positions reach the arms without the long network path (measured from a remote
operator: 0.18 s each way). The commands, the questions and the safety rules are the same; only one setting differs.

Once, in a terminal on the lab PC (as tirth):

```
sudo apt-get install -y adb   # the headset over USB (the lab PC had none, 2026-12-07)
grep -l 2833 /lib/udev/rules.d/* /usr/lib/udev/rules.d/* /etc/udev/rules.d/* || echo 'SUBSYSTEM=="usb", ATTR{idVendor}=="2833", MODE="0660", GROUP="plugdev", TAG+="uaccess"' | sudo tee /etc/udev/rules.d/51-quest.rules   # a USB rule for the Quest (then replug it)
git clone -b nero-stable https://github.com/violetrand3/quest-teleop.git ~/quest-xarm-teleop   # the folder keeps its old name on this PC
cd ~/quest-xarm-teleop
# config/teleop_session.conf: NERO_LAB_HOST=localhost (the rest as wanted: NERO_SPEED, ...)
scripts/teleop nero-sync     # installs the checkout into ~/nero-teleop, where the lab programs run from
```

The checkout (~/quest-xarm-teleop) is not the installed copy (~/nero-teleop); nero-sync installs it there, as it does
from an operator's PC. The checkout stays on the `nero-stable` branch: each session brings it to the newest promoted
version and installs that by itself (Versions, below); nothing has to be pulled or installed by hand.

Each session, in a terminal on the lab PC:

```
cd ~/quest-xarm-teleop
~/shamir-teleop/tele.sh status                                  # the arm helper runs; RoboCore's stack does not
scripts/teleop nero-record                                      # or nero-try; Ctrl-C ends it and parks both arms
```

- The headset: developer mode on, its USB cable in the lab PC, and "Allow USB debugging" accepted for this PC
  (`adb devices` lists it as `device`). The session opens the headset's browser on the teleop page by itself.
- The cameras' page: http://127.0.0.1:28090/ in the lab PC's browser.
- When the helper stops an arm, the session's terminal prints the two commands that clear it
  (`~/shamir-teleop/tele.sh clear <arm> && ~/shamir-teleop/tele.sh on <arm>`): run them in a second terminal after
  looking at the arm, then press Enter in the session's terminal. `scripts/teleop stop` from a second terminal ends it.
- Instead of Enter, from the headset: hold **X and Y on the left controller together for 1.5 s** (2026-12-11). It
  does exactly what Enter does: after the view is lined up again (Meta button) and after a red strip. Look at the arms
  first. The lab helper's own stops still need `tele.sh clear` / `tele.sh on` on the PC first.
- **The view fixed to the room** (`NERO_FIXED_VIEW=on` in config/my_settings.conf, default off; an operator who walks along the table). The pictures
  and the hands' directions are fixed when a side grip is first pressed, as they stand then, and stay there when the
  operator walks or the headset resets its view (`scripts/web/fixed_view.js`). After a reset the arms still wait for X+Y.
  To set them anew: stand in the middle, the headset level and facing the arms, no side grip pressed, and hold **X alone**
  (left controller) for 1.5 s: a short buzz = set, a long one = not set; then X+Y. The strip says VIEW FIXED, with "(no
  room lock)" when the headset gives no anchor: resets are then still carried over, but the headset's own drift is
  not corrected. VIEW LOST: no hand pose is sent, so no arm follows, until the headset finds the place again or X is
  held. Pressing Start again begins with a view not fixed yet.
- Demos and their videos stay on the lab PC: ~/nero-teleop/episodes/<session>/, and a copy in the checkout's
  data/episodes/<session>/.
- One session at a time: a session started from a laptop and one at the lab PC refuse to run together.

How: `NERO_LAB_HOST=localhost` (or `user@localhost`, or the PC's own name) switches on the local mode the YAM lab
already had (scripts/ops/local_mode.sh): what would go to the lab PC over SSH runs directly, as the account
NERO_LAB_HOST names (`user@...`), else `NERO_LAB_ACCOUNT`, else whoever runs scripts/teleop.

## Versions: what the real arms run

Pull requests are merged into `nero`, the development branch. The real arms run only **`nero-stable`**, the versions
promoted for them (RELEASE_BRANCH in config/stations/nero-lab.conf; issue #47):

- **`nero-stable` and `nero` are protected on GitHub:** they change only by a merged pull request whose tests passed.
- **Promoting a version:** try it in the simulation (`scripts/teleop sim nero-lab`, `practice`), then
  `scripts/teleop promote nero-lab`. It lists the pull requests that are new for the station, asks for the station's
  name, and opens a pull request that makes `nero-stable` exactly `nero`. Merge it once its tests pass: only then
  does it reach the real arms. (Use it rather than a pull request from `nero` itself: after a rollback, a plain merge
  of `nero` would keep the rollback's changes.)
- **At each session start**, a checkout on `nero-stable` (the lab PC's, or an operator's) is brought to the newest one
  from GitHub, says which pull requests are new, and runs again from the new version; the lab PC's installed copy is
  then replaced with it (also over a version installed for a simulation), unless another session is running.
- **A session on the real arms** (`try`, `record`) starts only from the newest `nero-stable` with nothing changed.
  From another branch it stops and says `git switch nero-stable && git pull`. To try an unpromoted version on the real
  arms on purpose: `TELEOP_UNRELEASED=1 scripts/teleop ...`; it says so at the start; tell the person at the rig.
- The simulation runs any version: a developer installs their branch's (`scripts/teleop sim nero-lab` from it); the
  next session on the real arms puts `nero-stable` back.
- Without GitHub (no internet), the last `nero-stable` fetched is used.
- **Which GitHub repository:** these commands use the git remote that has `nero-stable`: the one the branch tracks,
  else the first remote that has it (`origin` first). A checkout whose `origin` is a personal copy of the repository
  (with the team's repository as another remote) works too; `promote` and `rollback` say which one they use.
- **Rollback**, when a promoted version misbehaves on the real arms: first end the session (that is what stops the
  arms). Then `scripts/teleop rollback nero-lab`, from a checkout at the lab PC or a laptop. It shows the pull
  requests it takes off, asks for the station's name, and opens a pull request into `nero-stable` with the files of
  the version before its last change. Merge it once its tests pass (about 2 minutes); every checkout on
  `nero-stable` then takes it at its next session start, before the arms move, as an ordinary update. Running it
  again (or `--undo`) takes the rollback back off. The fix then comes with `scripts/teleop promote nero-lab`, which
  brings everything back with the fix.
- Every robot's commands work this way (NERO, YAM, xArm): another station gets it with a line
  `RELEASE_BRANCH=<station>-stable` in its file in config/stations/, and that branch made on GitHub from the
  development branch. A station without the line runs whatever is installed, as before.

## The real arms (step 3)

THE ARMS MOVE. The arms are reached only through the lab's arm helper (RoboCore's `python/dev/nero_side.py`, the one
the lab's `tele.sh` starts), which keeps its own safety under this program: every joint at most 20 deg/s, the joint
fences, refused jumps, and watchdogs (an arm behind its command, no feedback, a controller error, the last link out
of its box) that stop an arm where it is, holding. The control program itself never switches a motor on or off:
it asks the helper, as `tele.sh` does (on at the start, park at the end).

Once on the lab PC (after it starts, or after `tele.sh stop`), start the helper (nothing moves; this is the faster
start that speed 15 needs, see below):

```
NERO_VMAX=0.7 NERO_SPEED_PCT=50 tele.sh check    # the helper and RoboCore's cameras
tele.sh status                                   # RoboCore's stack NOT running (tele.sh down if it is)
```

nero-try, nero-record and nero-go do this by themselves: they start the helper when it does not run, and restart it at
the faster cap when it runs too slow for the speed level, but only while both arms' motors are off and no session runs
(they print one line when they did). With an arm on, they stop and say what to do, as before.

The wrist cameras and the D415: RoboCore's camera helper (uvc_stereo.py) holds them after `check`. For the cameras in
the headset, stop only it: `python/dev/helpers.sh stop cams` in ~/shamir-teleop (the arm helper keeps running).

On your PC, with someone at the arms and the e-stop: `scripts/teleop nero-try` (or `nero-record`). It checks on the
lab PC, read-only, that the helper runs, both arms report and are free of faults, and nothing else would command them
(no RoboCore stack, no second helper); asks the go/no-go questions; after the operator's go it switches on each arm
that is off and brings the arms to ready, the left one and then the right one, at 20 deg/s (nero_real.bring_up: what
`tele.sh on` and `tele.sh goto <arm> ready` do, on the same path, slower than the faster helper's own goto); then the
session runs as on the YAM. The path from the folded rest pose to ready keeps clear of the desk and the other arm in
the lab's model (checked 2026-12-07; the only contact is the rest pose's own: the gripper resting on link 5). The walk waits
for the arm: no joint's goal runs more than 0.10 rad ahead of where it is, an arm just switched on is left 1 s first,
and an arm that does not follow at all is held after 3 s with a message (2026-12-07: the left arm, switched on at its
rest pose, followed nothing for about 0.7 s; the first version of the walk ran on and the helper stopped the arm). Recording: right thumb A starts a demo and saves it, B
discards it; the demos are in ~/nero-teleop/episodes/<session>/ on the lab PC (copied to this PC with the videos).

- The height limit (2026-12-17): the lab's helper stops an arm whose last link (the wrist) is more than 1 cm out of its
  hard box, which ends 0.57 m up. The grasp point's own box ends at 0.55 m, and the wrist is usually higher than that:
  five sessions were stopped this way (12-14 to 12-17). Now the arm stops by itself 0.5 cm inside that box
  (`WRIST_BOX` in scripts/nero_setup.py, the helper's numbers) and slides along it: lower the hand to go on. An arm that
  is out already may only come back in, also on its way to ready at a session's end. The helper's box is unchanged.
  Routes (the thumbstick, nero-go) do not have this rule; the helper still watches them.
- Handing a tube from one gripper to the other (2026-12-18): `NERO_GRIPPER_GAP=0.002` in config/teleop_session.conf lets
  the two grippers come 2 mm apart (unset: the fingertips 1 cm, the rest of the grippers the speed level's clearance,
  1.2 cm at 10 cm/s); the rest of the arms keep the clearance. In the middle of the desk neither arm reaches with the
  gripper pointing down (too far from its base): hand over with both grippers level, each pointing at the other arm. In
  simulation the grippers then come 8-14 mm apart, so the old rule held them in about a third of the standing-tube
  handovers. The model's fingertips are about 1 cm shorter than the real ones: go slowly when they are close.
- The headset's battery (2026-12-18; every session, the YAM's too): before the questions the launcher says how full it is.
  During a session the terminal and the headset's strip say when it is at 30, 15 and 5%. If the headset sends nothing
  for 20 s (empty, cable out, page left) the terminal says so, with a beep, and again every minute, and that the arms
  are still on. Nothing is stopped by it. At the end the headset is told that it may go to sleep by itself again: a session can keep it awake
  (`prox_close`), and it then stayed awake on the table. `scripts/headset_power.py`.
- The ready pose (2026-12-10): the gripper 0.30 m over the desk, 0.38 m in front of each arm, leaning 22 deg forward
  (`READY` in scripts/nero_setup.py; joints 0.9, 9.1, -1.3, 80.2, -8.3, -21.2, 66.6 deg). Before, it was RoboCore's
  `ready`, 0.16 m over the desk: at a session's start an arm came down into a thing standing there. Straight down the
  gripper reaches 0.25 m there at most (joint 7 at its end stop), so the higher pose leans. Not yet run on the arms
  when this was written. Each saved route got the new pose as its first point; its second point is the old one.
- When the helper stops an arm, both arms stop here too (latched, its reason on the status line). Look at the arm;
  on the lab PC `tele.sh clear <arm>` and `tele.sh on <arm>`; then Enter in the session's terminal re-engages.
- Ending (Ctrl-C, scripts/teleop stop, the link lost, a fault): both arms go back to ready, then the lab's helper folds
  them into their rest pose at its own parking speed (10 deg/s, about 15 s) and switches their motors off, as
  `tele.sh park` does: the session says "parked at rest and switched off". The helper keeps running, so the next
  session starts from there by itself (it switches them on and brings them to ready). `NERO_END=ready` keeps the
  old ending (both arms hold at ready, switched on; park them yourself). An arm that cannot be brought back or
  folded holds where it is (the helper keeps it on): look at it, then `tele.sh park`. Never switch the power off to
  stop them: the joints do not hold without it.
- The headset and the terminal show the session's status line (each hand's state, the demo being recorded and, in
  its last 30 s, `ENDS-IN-..s`): a demo is saved and closed after DEMO_MAX_MIN minutes (settings, 5; the NERO station: 0, no limit).
  Until 2026-12-07 a NERO session showed "starting" there all along (only YAM lines were read).
- The program runs at exactly the speed level and hand scale the operator confirmed, or refuses to start. Until
  2026-12-07 a NERO session took the YAM's YAM_SPEED from the settings: a session confirmed at 15 ran at 7.5.
- The tracking allowance (yam_control's: a joint further than 0.15 rad plus 0.5 s of its recent speed from its command
  stops both arms) is a guess for the NERO. Measured at 7.5 cm/s (2026-12-07, two sessions): the arms trail their
  commands by 80-120 ms, median 0.5-1.5 deg, at most 5 deg.

## One arm only (NERO_ARMS=right)

For a session while the left arm is broken or without power (issue #185). Put it before the command, at the NERO PC
(or on a PC with ssh access to it); it holds for that one session and changes nothing for the next:

```
NERO_ARMS=right scripts/teleop record nero-lab     # or: try nero-lab, nero-try, nero-record, nero-go right <spot>|home
```

Without it nothing changes. With it:

- The left arm gets no request at all: not on, engage, target, grip, hold, goto, clear or park. Not at the start, not at
  the end (Ctrl-C, scripts/teleop stop, a lost link), not on a fault, and not from a thumbstick (the left one does
  nothing). Only the right arm is switched on, brought to ready, driven and parked. nero-go refuses the left arm.
- Before the questions, the left arm may be silent (no CAN feedback, or no power), off (motors off) or faulty. If it is
  switched on, or still folding into rest, the session does not start: park it first (`tele.sh park left`, with
  someone at the arm), or take its power off when it is folded at rest. The right arm gets every check, as before.
- The left arm stays an obstacle. While it reports, the right arm keeps its clearance from where the left arm really
  is. While it is silent, its last reading is not trusted and it is not taken to be at ready: the right arm keeps clear
  of a fixed box around its folded rest pose (its first joint turned up to 20 degrees either way, plus 5 cm). The start
  then asks the operator to confirm that the left arm is folded at rest. If it stops reporting during a session, the
  right arm stops (latched) until Enter; from then on the box is kept clear.
- The left controller drives nothing: only X+Y held on it acknowledges a stop, as Enter in the terminal does (the
  operator is away from the PC in the headset). The headset, the PC strip, the terminal and the start's questions say
  RIGHT ARM ONLY.
- Recordings: each demo's meta.json has `"active_arms": ["right"]`, and in steps.jsonl the left arm's entry is
  `"valid": false` with all its values null (never made-up numbers). The demos page shows RIGHT ARM ONLY on those
  demos. `scripts/teleop export` puts only the right arm in observation.state and action (8 numbers, `right_...`), and
  refuses to mix one-arm and two-arm demos in one dataset: export them separately.
- Not through the station's server: `--remote` and a start from the demos page refuse it (the server would start both
  arms). In simulation, `NERO_ARMS=right scripts/teleop nero-sim` runs it with a simulated left arm at rest;
  `NERO_SIM_LEFT=silent` also makes it silent (its box kept clear).

## The cameras (step 2)

As the YAM's `YAM_HEADSET=web` with `YAM_STEREO=depth` (docs/yam_teleop.md, "A 3D scene"): the headset's browser shows
the D415's colour picture as a surface shaped by its depth, life size, your head where the camera is (since 2026-12-14 a D455 that
replaced the D415: 1.11 m above the desk, looking 53 deg down at the work area with the wall behind it; the D415
was 0.82 m above the desk, 0.2 m behind the arm bases, 29.5 deg down), and the two wrist
cameras above. The programs are the YAM's, run in the NERO environment on the lab PC:

- `lab_usb_cams.py`: the wrist units (Waveshare AR0144 stereo, both eyes side by side in one 2560x720 MJPG picture;
  the camera view keeps the left eye) as `left_wrist` (RoboCore's wrist_l) and `right_wrist` (wrist_r). How it reads
  them is the station's `NERO_CAM_CAPTURE` (config/stations/nero-lab.conf; issue #146):
  - `ffmpeg` (the default, and every recording before 2026-12-24): ffmpeg decodes each picture and encodes it again.
    The wrist pictures then arrive about 0.8 s after they were taken, against about 0.06 s for the overhead camera.
  - `direct`: the picture is read from the kernel, the newest each time, without that delay, and encoded again by
    OpenCV in one thread at `--direct-quality` 50: about 60 KB, as through ffmpeg (the camera's own are 260 KB).
    Measured 2026-12-25 on both wrists at once: 15 pictures a second, 26% of one core (ffmpeg: 37%), 41 ms median
    from the capture time to being served. A picture that cannot be decoded is skipped and counted (`/stats`). Each
    recorded wrist frame then also has `cap_t` in `cam_<camera>.frames.jsonl`: when the PC received the picture from
    the camera (the kernel's timestamp), on the same clock as `t` and the robot rows. `cap_t` does **not** include the
    exposure nor the camera's own processing before it sends the picture: the picture was taken somewhat before it.
    `t` is still when the recorder got the frame.
  Each camera's entry in a demo's `meta.json` says which it was: `version` (`lab_usb_cams/v4l2-direct-2`,
  `lab_usb_cams/ffmpeg-1`, or `null` from a camera program before 2026-12-24) and `capture_to_arrival_ms` (the
  median of `t - cap_t` in the demo, within the PC only). A change of `NERO_CAM_CAPTURE` restarts the wrist cameras'
  program at the next session, with no gap on its port: a camera watchdog on the station starts its own copy, which
  turns the pictures 180 degrees, when nothing has listened there for about 15 s. A session whose camera port is
  served by another program (no version in its `/stats`) stops before anything moves;
  For one session only, without changing the station's setting for the other operators (issue #152):
  `TELEOP_CAM_CAPTURE=direct scripts/teleop record nero-lab` (also `try`, `sim`). The session says so at the start, and
  the next one without it goes back to the station's setting. A session started through the station server
  (`--remote`) uses the station's setting;
- `lab_rgbd.py`: the D415's colour and depth (it works with any RealSense; the D415 has no accelerometer, so
  `--describe` prints its lens only; the D455's could not be opened on the lab PC, and its tilt in
  web/depth_camera_nero.json was fitted to the desk and the wall in its depth picture: both gave 53 deg);
- `lab_cam_relay.py`: the camera view the headset page and this PC's page read.

The D415's lens and tilt are `scripts/web/depth_camera_nero.json` (`YAM_DEPTH_CAMERA` names it): the tilt from
RoboCore's mount of the ext camera (calib/mount/ext/v8.json), the lens to be measured with `lab_rgbd.py --describe`
(measured 2026-12-07: focal 0.7118, centre 0.4996, 0.5 at 1280x720). Settings: `NERO_HEADSET` (web; app = the cameras on this PC only),
`NERO_STEREO` (depth; empty = the D415's flat picture), `NERO_CAMERAS=0` (a simulation without the cameras),
`NERO_USB_CAMS` (the wrist cameras' devices).

The lab's lights (2026-12-07). Lights on 50 Hz mains flicker 100 times a second. The wrist units' automatic
exposure went down to 0.3 ms, which caught the flicker in every frame (brightness changing by up to 200 of 255
between frames); with the flickering lights switched off they are steady. The D415 still sees a flickering light: a
short exposure shows it as bands rolling down its colour picture. A fixed exposure of a whole number of flicker
cycles (`NERO_RGBD_ARGS=" --power-line off --wb 6500 --exposure-ms 10 --gain 16"`) removes the bands, but in the
lab's light it washes the picture out at any gain (65% of the pixels saturated); the anti-flicker setting changed
nothing but kept the automatic exposure at 10 ms or more. So the D415 runs with automatic exposure, its anti-flicker
off; switching that light off, or a grey filter on its lens, would let the fixed 10 ms work. Since 2026-12-07 it
also runs the lab's light-band filter (`--stabilize-light`, scripts/main_light_filter.py): fewer moving bands, about
43 ms more per picture. The right wrist has a fixed exposure for the dimmed lights (exposure_absolute 10, gain 27:
steady, the table at 142 of 255); the left one stays automatic. Options for the lights: the doc "NERO lab lights
and camera flicker: what to do" (2026-12-07).

Since 2026-12-10 (the flickering lights are gone and the lab is brighter) the defaults are: the D415 at a fixed 10 ms
with gain 48 and without the light-band filter, which drew patches around whatever moved (average 158 of 255, the
white table 227, 0.8% clipped; its automatic exposure gave 117 and 171); both wrist units at a fixed exposure
(step 4, gain 0: average 161 and 187, the table 247, 2-3% clipped, steady). Their automatic exposure was tried and
dropped: with its gain at 0 it jumped between two exposure steps on every picture when the view got brighter. The
right one's older fixed exposure for the dimmed lights was 84% pure white in this light. `NERO_RGBD_ARGS` and `NERO_CAM_CTRLS` in the settings change them; a camera forgets
them when it loses power, so they are set at every start of the camera programs.

The cameras can be used by one program at a time: RoboCore's stack and its camera helper (uvc_stereo.py, rscam) must
be stopped first (`tele.sh stop` on the lab PC, after `park`).

Settings in `config/teleop_session.conf`: `NERO_LAB_HOST` (the PC as ssh reaches it from yours, or localhost on the PC itself; required),
`NERO_LAB_DIR`, `NERO_SPEED`, `NERO_SCALE`, and optionally `NERO_CELL`, `NERO_PY`, `NERO_SETUP_PY`. The headset
settings are the YAM's (`YAM_HEADSET`, `YAM_CMD_HZ`, `OPERATOR_YAW`).

Only one teleop program may have the arms and cameras: while a NERO session runs, the lab's RoboCore stack must not
(and the reverse). The simulation uses neither.

## The NERO's own parts

| File | What |
|---|---|
| `scripts/nero_setup.py` | where the arms stand (RoboCore's `bench` frame), each arm's grasp-point box, the ready pose, the speed levels |
| `scripts/nero_sim.py` | the simulated arms: RoboCore's compiled cell of the lab as the model (arms, grippers on their calibrated mounts, wrist cameras, desk, ext camera); mink IK with a light posture task for the 7th joint, aimed at the arm's own joints moved toward ready by at most 0.5° per step (`NERO_POSTURE_STEP_DEG`), so an elbow that has drifted comes back gradually instead of being refused; the clearance model; the viser view |
| `scripts/nero_sim_check.py` | the YAM's safety rules on the NERO model: PASS/FAIL per rule |
| `scripts/nero_real.py` | the real arms through the lab's arm helper's socket (engage, joint targets, gripper, state); its watchdogs' stops become this program's latched stop |
| `yam_live.py --robot nero --cell ...` | the live program (the YAM's) with the NERO's parts |

The world frame is RoboCore's `bench`: origin on the desk top midway between the bases, x toward the wall (where the
arms work: their bases are turned 180 deg and they reach back over themselves), y toward the left arm, z up. You stand
behind the arms facing the wall (`OPERATOR_YAW` 0).

The model is RoboCore's compiled cell (`build/cell/<hash>/scene.xml`), read where the lab's RoboCore copy built it
(`~/shamir-teleop` by default), so the lab's calibrations (gripper mounts, wrist cameras) carry over. Its collision
shapes are RoboCore's; the desk is "the table" in every message, as on the YAM.

## Speed levels

| Level | Tool | Turn | Joints | Gripper | Gap kept | State |
|---|---|---|---|---|---|---|
| 5 | 5 cm/s | 15 deg/s | 0.35 rad/s | 1.0/s | 1 cm | for the real arms |
| 7.5 | 7.5 cm/s | 22 deg/s | 0.35 rad/s | 1.0/s | 1 cm | for the real arms; the default |
| 10 | 10 cm/s | 30 deg/s | 0.50 rad/s | 1.5/s | 1.2 cm | real arms with the helper started faster (below); asked for 2026-12-07 |
| 15 | 15 cm/s | 45 deg/s | 0.70 rad/s | 2.0/s | 1.5 cm | real arms with the helper started faster (below); simulation checks pass |
| 30 | 30 cm/s | 90 deg/s | 1.2 rad/s | 3.0/s | 2 cm | simulation only, until 15 has been run on the arms |

The lab's helper walks every joint at NERO_VMAX (0.35 rad/s as the lab starts it) and runs the arms' controllers at
NERO_SPEED_PCT (20%). Level 15 needs it started faster, after parking both arms and `tele.sh stop`:
`NERO_VMAX=0.7 NERO_SPEED_PCT=50 tele.sh check` (a `tele.sh goto` then moves at up to 40 deg/s; nero-try's own
bring-up to ready keeps 20 deg/s, and `park` its own 10 deg/s). nero-try refuses a level whose joint speed is above the helper's cap (the
arms would fall behind and stop). Go up one level at a time, small movements first, someone at the e-stop.

The first session at 15 (2026-12-07) ended with the helper stopping the right arm: near the edge of its reach the IK
reversed joints 1 and 3 from -40 to +42 deg/s within 0.2 s; the real joints (about 2 rad/s^2) went on, joint 3 fell
14.6 deg behind and the helper's watchdog (14.3 deg) stopped it, holding. Since then no joint is commanded further
than 0.12 rad (6.9 deg) ahead of where it is measured (`JOINT_LEAD`, nero_setup.py): the commands wait for the arm.
On the recorded commands, with the arm's response fitted on the same session (0.35 deg rms), the gap stays at 7.5 deg
instead of 17.8. Measured at 15 otherwise: the arms trail their commands by about 80-100 ms, at most 6-10 deg.

## Checks

```
.venv-nero/bin/python scripts/nero_sim_check.py --cell <robocore>/build/cell/<hash> --speed 7.5
```

2026-12-07, level 7.5, on linux1: all 15 rules pass (the YAM's, with the NERO's geometry); a control step for both
arms 1.4 ms typical, 99.9% within 9.3 ms. The YAM's "slides past the other arm" scenario is left out: with the
gripper pointing down each NERO reaches only about 0.45 m sideways, so the two grasp points barely meet in the middle.

## Known limits

- The NERO's reach is small: with the gripper pointing down it reaches the desk only 0.30-0.50 m from its base, and
  nothing above about 0.3 m. Out of reach, the arm follows as far as it goes (the status says by how much).
- The wall's instruments (roller mixer, racks) are not in the model: the grasp-point box stops at x 0.50 m, the
  links are not kept off them.
- The simulated arms put the joints straight at each command (no motor dynamics), as on the YAM.
- **ELBOW TWISTED** (issue #164). The arm has seven joints, so it can hold the gripper in the same place with its elbow
  in different positions. Turning the gripper far round, e.g. dropping a bag in the bin left of the left arm, can leave
  joints 1 and 3 turned far opposite ways; the arm is then stiff and hard to bring back. While joints 1 and 3 are
  turned opposite ways and the smaller of the two is past 40 deg (until it is back under 35), the headset's strip turns
  orange and says which arm, the PC strip shows a yellow warning, and the arm's notes start with `ELBOW TWISTED`.
  Turn the gripper back to its usual angle and bring the arm toward ready by hand. (The stick hold that brings the
  arm back by itself is off at the NERO station since 2026-12-25, `NERO_BACK_TO_READY=off`: docs/nero_routes.md.)
