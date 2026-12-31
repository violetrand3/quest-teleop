# Using the teleop (xArm)

How to run an xArm6 session. The two YAM arms: `yam_teleop.md`. Setting up a new PC: `getting_started.md`.

Everything is run from the PC the Quest is plugged into. The command starts and stops the lab-host
(linux2) side by itself; nothing has to be started there by hand. `git pull` first: the session refuses to start
when the lab host runs a different version than your checkout.

```
cd quest-teleop              # wherever you cloned it
scripts/teleop record        # demo recording session; runs until you press Ctrl-C
```

## Before a session

1. Quest connected by USB, right controller on. Put the headset down with its **front pointing away from
   you**, the way you face (or wear it). If it faces you instead, set `OPERATOR_YAW=180` in the settings;
   with the wrong value forward/back and left/right are swapped.
2. Someone is at the rig with the physical stop in reach, and nobody is near the arm.
3. Nothing else is commanding the arm or the gripper: no policy or agent running from the lab's stepper page.
4. `scripts/teleop status` shows the arm with `error [0, 0]`. An error has to be cleared on the lab side.

## Commands

| Command | What it does |
|---|---|
| `scripts/teleop check <station>` | Read-only: checks the station (reachable, free, up to date), adb and the headset (battery too) and the robot (NERO: each arm through the lab's helper), and the cameras (NERO, YAM: each is connected and sends pictures for a few seconds; a camera that demos record and that sends none is left out of that session's recording, and `record` stops only when none of them works; while a session runs, only whether each is connected), and says how to fix what is wrong |
| `scripts/teleop sim\|try\|record <station> [minutes]` | The same commands for every station: the checks first, then the station's own session (e.g. `record nero-lab` runs `nero-record`); its programs are installed first when they are not this checkout's version and nothing runs there. Minutes: xArm6 stations only (a NERO or YAM session runs until Ctrl-C) |
| `scripts/teleop install <station>` | Installs this checkout's programs on the station's PC (as `sync` / `nero-sync`) |
| `scripts/teleop book <station> <when> <minutes> [--note TEXT]` | Books a time slot on a station (15 min to 4 h, up to 14 days ahead, at most 3 upcoming each), with your operator key. `when`: `now`, `14:30` (today, or tomorrow if it has passed), `tomorrow 09:00`, `2026-12-28 08:15`, in your PC's own time. `--cancel <id>` cancels one of yours |
| `scripts/teleop bookings <station>` | Its bookings, in your PC's time (also on its demos page, in the station's time, and in `scripts/teleop stations`) |
| `scripts/teleop stations` | Every robot setup in `config/stations/`: online or not, busy or free, programs up to date or not (no headset needed) |
| `scripts/teleop record [minutes]` | Session with demo recording |
| `scripts/teleop try [minutes]` | The same without recording |
| `scripts/teleop status` | Read-only: arm state, who is connected to it, camera view, headset, disk |
| `scripts/teleop cameras` | Starts the camera view if needed and prints its address |
| `scripts/teleop yam-cameras` | The same for the YAM: every camera (both wrists, the RealSense and the ZED; no arm moves). While a session runs it shows that session's cameras, without the ZED |
| `scripts/teleop episodes [session]` | Lists recorded sessions, or checks the demos of one |
| `scripts/teleop watch` | Follows the lab program's console during a session (second terminal) |
| `scripts/teleop stop` | Ends the running session from a second terminal (software stop) |
| `scripts/teleop sync` | Installs this checkout's programs on the lab host: only a committed, pushed version, not older than the lab's (see `getting_started.md`) |
| `scripts/teleop studio` | Opens UFactory Studio, the arm's own control page, at `http://127.0.0.1:18333/`: clearing a controller error, turning a wrist joint back |

A session has no time limit unless you give minutes. It ends when you press Ctrl-C, and by itself when
the arm program has lost this PC for 60 s, or when the arm has not followed the hand for 15 min. A demo
still recording after 5 min is saved and closed. These three values are settings.

`record` and `try` check the rig, wait until the camera page (`http://127.0.0.1:18091/`) is open, show
four conditions and ask once for `yes`. What you type is saved with the session. `no` ends it with
nothing started.

Operate from that camera page: the gripper camera and the RealSense, 8 pictures a second, about 70 ms old
when they reach this PC (measured 2026-10-14), plus the cameras' own delay. Do not operate from the lab's
stepper page and preferably close it during a session: it shows the gripper camera as one still picture
every 2 s, and its RealSense stream at full rate (about 1.5 MB/s) uses roughly everything the link carries.
Which cameras are shown and recorded is the `CAMERAS` setting (the ZED is left out while it sends no picture).

## During a session

There is no sound. The terminal tells you where you are:

| Line in the terminal | Meaning |
|---|---|
| `Arm armed. workspace …` | The arm program on linux2 is up and has checked the arm |
| `Headset battery: …` (before the questions) | How full the headset is. Low: charge it on its own wall charger first; a PC's USB port can give less than it uses. Nothing is stopped by it. |
| `Waiting for the controller: …` | The headset app cannot use the right controller yet. The line says why and what fixes it, and changes when the cause changes:<br>• **not showing the app / not sending anything**: the headset is asleep. Press its power button briefly or put it on for a moment<br>• **a system window is in front of the app**: put the headset on and close it (boundary, tracking or battery warning, menu). A stationary boundary avoids most of these<br>• **not connected**: the controller is asleep, its battery is flat, or the headset switched to hand tracking. Pick it up and press any button<br>• **cannot see it**: hold it in front of the headset, in a lit place<br>It waits until the controller is found (no time limit); Ctrl-C ends the session |
| `Controller found.` | The headset app is running and sees the right controller |
| `Release the side grip (middle finger).` | Only shown if you are holding it at the start |
| `READY, no time limit: Ctrl-C ends the session. …` | Hold the side grip and move |
| `arm following` / `paused` | The clutch engaged / released |
| `DEMO RECORDING …` / `DEMO SAVED` / `DEMO DISCARDED` | What your A and B presses did |
| `DEMO NOT STARTED: …` | A camera is not delivering, or the disk is nearly full |
| `The arm program is ending: …` | It stopped by itself; the line says why (connection lost, idle, stopped from another terminal) |
| `20 seconds left` | Only with a time limit: save the demo in progress now |
| `FAULT: …` | The arm is stopped, but the session goes on. The next lines say what to do; then press Enter to continue (Ctrl-C ends the session) |
| `Time is up. Release the side grip.` | Only with a time limit |

| Control (right controller) | Effect |
|---|---|
| Side grip, middle finger (hold) | The arm follows your hand; release and it stops |
| Index trigger | Closes the jaws |
| A, lower thumb button | Starts a demo; pressed again, stops and saves it |
| B, upper thumb button | Discards the demo in progress |

### Limits you will feel

All of them hold the arm at the edge, the way a wall would: no error, and the other directions keep working.

- **Box** (`BOX_ABS`): where the flange may go. The floor (`fence`) follows the lab's fence, 5 mm above it,
  so you can reach the tray floor; it limits the flange, not the jaw tips, so go down gently near the tray.
- **Tilt** (`TILT_MAX=60`): how far the gripper may lean from pointing straight down. If the session
  starts with the gripper leaning more than that, that lean is the limit, and you can always straighten it.
- **Turn** (`TURN_MAX=90`): how far the gripper may turn about the vertical, either way, from where it pointed
  at the start. 90 degrees is enough to put the jaws across an object lying in any direction.
- **Speed**: the target moves at most `V_MAX` mm/s, and the gripper turns at most `ROT_SPEED` degrees/s.
- **Wrist**: when the gripper points along the forearm (for example reaching close to the base, or high
  with the gripper tilted outward), joint 5 comes near 0. That is the wrist's turning point: there two
  wrist joints spin a full turn for a small move (2026-10-31: that stopped the arm with error 23). The
  program reads the joints every 20 ms and works out, from the arm's geometry, what each move would do to
  them. Within 15° of that point (or 45° of the joint 4/6 limits) it follows every move, or part of a move,
  that does not take the wrist further in, and stops the rest. You can always move away in a direction that
  helps; you do not have to retrace your path. The terminal then says, for example,
  `WRIST HELD (joint 5 at 15deg, …). Try: tilt the gripper back toward straight down.` The suggestion is
  worked out for the pose the arm is in.

A demo still open when the session ends is saved and marked `closed_by: session_end`.
Ctrl-C ends the session cleanly: the lab program parks the arm. Neither Ctrl-C nor
`scripts/teleop stop` replaces the physical stop.

## After a session

The summary lists the demos. The videos are made on linux2 and copied here with the rest of each demo, except the
raw camera files (`cam_*.mjpeg`, about 0.7 MB/s per camera), which stay on linux2: copying them took most of the
wait. A 2-demo, 8-minute session takes about 2 minutes. For each demo, on this PC and on linux2:

```
data/episodes/<session>/episode_0001/view_iphone.mp4     gripper camera, for watching
data/episodes/<session>/episode_0001/view_rs_color.mp4   fixed RealSense camera (before 2026-10-14: view_zed.mp4)
data/episodes/<session>/episode_0001/steps.jsonl         arm pose, joints, targets, jaws every 20 ms
data/episodes/<session>/episode_0001/cam_*.frames.jsonl the time of every recorded frame
```

The raw frames themselves (`cam_*.mjpeg`) are only on linux2. To copy them here too: `scripts/ops/episodes_fetch.sh <session>`.

On linux2 the same folders are under `~/quest-xarm-teleop-dryrun/episodes/<session>/`.
Action labels: `python3 scripts/episode_inspect.py <session folder> --labels 8` (see the report).

## When the arm stops with a fault

The session keeps running. The terminal shows the reason and, for a controller error, what it means.
1. Someone at the rig deals with the cause (whatever was hit, an emergency stop, a wound wrist).
2. Clear a controller error in UFactory Studio: `scripts/teleop studio` in a second terminal, then **Clear**
   on that page. For error 23 (a joint at its limit) also turn that wrist joint a full turn back toward 0
   in its joint control. Close the page afterwards: it can move the arm too.
3. Press **Enter** in the session's terminal. If the controller still has an error, it says so; otherwise
   release the side grip and hold it again to move. A demo that was recording goes on recording.

This program never clears a controller error itself.

## When something goes wrong

| What you see | What to do |
|---|---|
| `BLOCKED: the arm controller has error …` | Have it checked and cleared on the lab side, then start again |
| `ABORTED: reduced mode is ON with a TCP speed limit…` | Reduced mode was switched on at the controller. Have it switched off, or lower the speeds in the settings |
| `box fitted: …` at the start | Not an error. The box was cut back to stay `FENCE_MARGIN` mm inside the controller's fence, or stretched to where the arm was left (up to 50 mm outside it, never below the floor). The session runs |
| `ABORTED: the arm is at …` (far outside the box, below its floor, or near the controller's fence) | The arm was left far away by another program. Press "Next stage toward START" on the lab page, then start again |
| `FAULT: … wrist_limit:joint …` | The wrist still got within 15° of a joint limit; this program stopped the arm before the controller did, so there is no error to clear. Turn that joint a full turn back toward 0 in UFactory Studio, then press Enter |
| `ABORTED: the wrist is wound up: joint …` | Another program left a wrist joint a full turn from 0, close to its limit. Someone at the rig turns it back a full turn in UFactory Studio (joint control), then start again |
| `FAULT: …` with a controller error | See "When the arm stops with a fault" above |
| `NOT STARTED. The arm program says: …` | Read the reason; the two rows above are the usual ones |
| Camera page frozen | `scripts/teleop cameras`, then reload the page |
| Gripper picture upside down | The phone app turns its picture 180° when the wrist tilts. Click the picture on the camera page to turn it; your browser remembers it per camera. Recorded demos keep the picture as the phone sends it |
| `DEMO NOT STARTED` naming a camera | That camera sends no picture (the ZED, 2026-10-14). Take it out of `CAMERAS` in the settings and start again |
| `need exactly one headset` | Check the USB cable and allow debugging in the headset |
| `the lab host runs a newer version` | `git pull`, then start again |
| `this checkout is newer` | Your checkout has a version the lab host does not run yet: `scripts/teleop sync` (see `getting_started.md`) |

## Stations

A station is one robot setup that an operator picks by name: `config/stations/nero-lab.conf`, `yam-lab.conf` and
`xarm-lab.conf`. Each holds its `TITLE`, its `ROBOT` (nero, yam or xarm6), the `HOST` of its PC and the `DIR` of the
programs installed there. A station file takes its address from your own settings (`HOST=${NERO_LAB_HOST:-}`), so no
address is committed; `scripts/teleop stations` says which setting is missing.

### The test station (simulation only)

`nero-test` is a NERO station on a lab PC with no robot and no cameras (issue #179). Its file says `REAL_ARMS=no`:
`scripts/teleop try|record nero-test` and its server refuse the real arms. Everything else works as on nero-lab: the
check, practice in the simulation (Levels 0 and 1), results, keys, bookings and the demos page. Testers and trainees use
it to practise without waiting for nero-lab to be free:

    scripts/teleop check nero-test
    scripts/teleop practice nero-test reach --remote

Its address goes in your own `config/my_stations.conf` (ask for it). A reviewer gives you an operator key for it as for
nero-lab (`scripts/teleop operators nero-test add <name>`), and `scripts/teleop key nero-test` saves it on your PC.
It installs the newest `nero`, not `nero-stable`: it never moves an arm.
A tester's walk through it, step by step: `docs/tester_checklist.md`.

### Robot profiles

Each kind of robot has a profile, `config/robots/<robot>.conf` (nero, yam, xarm6): its title, how its session shows
on the station's PC, its own commands for `sim`, `try`, `record` and `install`, and how its arms and cameras are
checked before a start:

| Robot | Arms (read-only) | Cameras |
|---|---|---|
| NERO | the lab's arm helper: each arm's fault, power, motion | the camera programs on its PC: connected, and pictures for a few seconds |
| YAM | each arm's CAN link (`can_left`, `can_right`: there, up, not bus-off) and I2RT's bring-up record; the motors are read only by the start, after the go | as NERO |
| xArm6 | the lab's arm program's status page: error code, busy | the lab's camera wall lists each camera |

A new robot is a new profile, plus a station file that names it.

### The end of a recording session: videos and the demos page

When a recording session ends, the lab PC makes a video of each demo and camera, and the session's end prints the
address of its page on the station server, where every demo's videos play and download.

The session is no longer copied to your PC at its end (it was, until 2026-12-19): set `COPY_DEMOS=1` in your settings
to have it copied as before, or download what you need from the page.

### Practice in the simulation (training levels 0 and 1)

The training levels, from setup to recording on your own, are in `docs/training_levels.md`.


`scripts/teleop practice nero-lab <exercise>` starts a simulation (no arm moves) with an exercise. In the headset,
the simulated cell (the desk, both arms, the exercise's objects) is drawn in front of you, as if you stood behind the
robot, instead of the lab's camera pictures; the status strip stays. The right thumbstick sideways makes it smaller or
larger; pressing a thumbstick brings it back in front of you. The laptop's 3D view is not opened (its address is in
the terminal, for someone watching from the PC).

A practice panel under the status strip shows the exercise's task, how many targets or blocks are done, the next
step and the time against the limit. Once the exercise is done it shows PASS (green) or NOT PASSED (red) with the
result, and the session ends by itself 10 seconds later; the result is saved first. Ctrl-C
still ends it at any time.

- `pick` (pick and place): a yellow block lies on the desk. Bring the open gripper around it, press the trigger to
  close it, carry the block to the green square and let go of the trigger over it. Two blocks per arm; pass: all four
  within 5 minutes. The block has physics (`scripts/nero_physics.py`): the arms and fingers push it, it falls when let
  go, and it can tip over or slide. The grasp itself is a rule: the block goes with a gripper that closes around it
  (its tool point within 3 cm sideways and 3.5 cm up or down of the block's middle; the fingers then rest on its
  sides), and the gripper lets go when opened 1 cm a side. A block counts once it has landed and lies still on the
  desk with its middle inside the square; let go elsewhere, it lies where it lands: pick it up again. Knocked off the
  desk or pushed out of reach, a new one is laid out (counted as "lost").
- `angle` (training level 1): a stick and a bar show where the gripper's tip must go, which way it must point (along
  the stick) and where its fingers must open (along the bar). Bring it there and hold it half a second; the target
  turns green when the place, the pointing and the wrist are all within 3 cm and 15 degrees. The status line says
  which way to move, tilt and turn. Four targets per arm; pass: all eight within 4 minutes. The score also keeps how
  far off the pointing and the wrist were.
- `handover` (training level 1): a yellow bar lies on the desk on one arm's side. Pick it up by its own end with that
  arm and hold it up near the middle (about 15 cm high). Turn the other arm's gripper sideways (pointing toward the
  first) and close it on the bar's other end; once both grippers hold it, open the first. Carry the bar to the green
  rectangle on the other side and let go over it. It counts only if both grippers held it at the same moment. Two
  bars, one each way; pass: both within 6 minutes. (Handing over with both grippers pointing down brings the two
  wrists too close for the clearance rules, and a gripper turned sideways cannot reach down to the desk.)
- `regrip` (training level 1): balls as in `reach`, but 27-31 cm apart (40-46 cm of hand at the usual hand scale).
  When your hand runs out of room, let go of the side grip (the arm stays where it is), bring your hand back and
  grip again. The strip explains it the first time your hand goes far, then says
  "re-grip". Three balls per arm; pass: all six within 3 minutes. The number of grips and the longest stretch (the
  most your hand moved in one grip) are shown as information; a long reach is fine. The re-grip advice comes from 40
  cm of hand movement in one grip.

Every exercise also works out a smoothness mark (stop-and-go per metre moved, and safety stops). It is kept in the
result file but not shown, and does not decide a pass, until it has been tuned on real tries; the result file also
keeps each arm's tool positions over time (15 a second, with whether its side grip was held) for that.
- `reach`: a ball appears, blue for the left arm, orange for the right; bring that arm's gripper tip into it and hold
  it there half a second, then the next one appears. Four balls per arm, around where each arm starts. A warm-up.

- It asks who is practising (as a recording asks who is recording) and keeps the result under that name:
  `scripts/teleop results nero-lab <name>` lists them with the training Level reached (`docs/training_levels.md`).
- The clock starts the first time a hand holds its arm (not while the headset is put on).
- The score: the time for each block or ball and in all, blocks dropped outside the square, how often a safety rule
  held an arm (the edge of its working area, keeping clear of the table or the other arm), and a pass. It shows in the
  practice panel and the status line while practising and at the end; it is kept on the station's PC in `logs/practice_<session>.json`.
- The headset draws the cell from `scripts/sim_scene.py` (the lab program serves it on port 28768; the session tunnels
  it to the laptop's 18768 and adb to the headset). Only in NERO simulations with the headset page.
- `scripts/practice.py` holds the exercises; more can be added there.

### The strip on the PC's screen (operator at the arms)

An operator standing at the arms often works with the naked eye, the headset hung around the neck. With
`NERO_PC_STRIP=on` (in `config/my_settings.conf`), a session also serves the headset's status strip as a big page for
the PC's own screen (open `http://127.0.0.1:8795/` in the browser, F11 for full screen): each arm's state and what to do, the demo being recorded, the headset's battery (its level next to the clock) and warnings.
It only reads the session's own files and shows them (`scripts/pc_strip.py`, on `http://127.0.0.1:8795/`); it commands
nothing. No window opens by itself; `NERO_PC_STRIP_OPEN=on` opens one at each session start, and it stays open between sessions. `NERO_PC_STRIP_SIZE` sets its text size (50 to 200 %).

### Demos as a LeRobot dataset

`scripts/teleop export nero-lab <session> --task "hand the tube from one gripper to the other"` turns a session's
**accepted** demos (see Reviewing demos below; `--all` for every saved demo) into a
[LeRobot](https://huggingface.co/docs/lerobot) dataset, the format robot-learning code loads directly. It is made on
the station's PC, in `~/nero-teleop/exports/<session>_lerobot/`; the recordings are not changed.

- Each row is one picture of the first camera (15 a second for the overhead D415), with both arms' measured joints and
  gripper at that moment (`observation.state`, 16 numbers: left joints 1-7, left gripper, right joints 1-7, right
  gripper) and what the teleoperation commanded (`action`, the same 16), and the `--task` words.
- It uses LeRobot's own code, in its own environment on the station's PC (about 1.5 GB). Make it once with
  `scripts/teleop export nero-lab --setup`.
- For the two-arm robots (NERO, YAM); `SOURCE.json` in the dataset lists the demos it came from.

### Reviewing demos on the page

Anyone who can open the page watches and downloads the demos and sees the verdicts. Only a **reviewer** accepts or
rejects them: a reviewer signs in once in their browser ("reviewers: sign in" at the top of the page) with a personal
key, and then each demo has Accept and Reject buttons and a note ("dropped the tube at the printer"). The verdict
carries the reviewer's name from the key, not a typed one. The session list says how many demos are accepted, rejected
and still to review. A new verdict replaces the last one, which is kept in its history. Reviews are stored apart from
the recordings, in `~/<installed copy>/reviews/<session>.json` on the lab PC (also in the session's .zip as
`reviews.json`, and at `/api/reviews/<session>`); the recordings are never changed.

Who is a reviewer is kept on the station's PC only (`reviewers.json` in its installed copy, with a hash of each key,
never in the repository):

    scripts/teleop reviewers nero-lab                 # who they are
    scripts/teleop reviewers nero-lab add harshad     # prints harshad's key once: send it to them privately
    scripts/teleop reviewers nero-lab remove harshad  # their key stops working; their past verdicts stay

`add` for someone who is already a reviewer gives them a new key (a lost or leaked one stops working).

Only a reviewer changes the list: `add` and `remove` ask for your own reviewer key (not shown, and sent to the station
as input, never in a command line). The very first reviewer needs none. Every change to the list, every refused try,
and every accept or reject goes into `reviewers_log.jsonl` beside it, with who, when and from where; the demos page
shows it ("reviewer log", `/log`). If `reviewers.json` is changed any other way (edited by hand), the log says so in
red. With one shared account on the station PC this makes a wrong change visible, not impossible: that needs a
separate account per person there.

### Who can see the demos page

At the station PC itself (or through an ssh tunnel to it) the page opens without signing in, as before. From any
other PC it asks to sign in first, with a reviewer's or an operator's key (issue #82); the browser then remembers it:

- **Reviewers** see everything, accept and reject demos, and see the reviewer and operator log.
- **Operators** watch and download the demos. For now they see everyone's (`OPERATORS_SEE_ALL` in
  scripts/station_server.py); later only their own. They do not see the log.
- **Without a key**, only the sign-in page, and the station's state that `scripts/teleop check` reads (`/api/status`).

### Operator keys (for sessions through the station server)

Each operator can have a personal key for a station, so that later they can run sessions through the station's
server without an ssh account on its PC (issue #21; this part is issue #80). A reviewer gives them out and takes them
back; the station PC keeps only a hash of each, in `operators.json` beside `reviewers.json`:

    scripts/teleop operators nero-lab                 # who has one
    scripts/teleop operators nero-lab add utsav       # asks your reviewer key; prints utsav's key once: send it privately
    scripts/teleop operators nero-lab remove utsav    # their key stops working; their sessions and results stay

Names are lower case, as "Who is recording?" files them. Every change is in the reviewer and operator log on the demos
page (`/log`). The operator saves their key on their own PC once:

    scripts/teleop key nero-lab             # asks for it (not shown), checks it with the station's server, saves it
    scripts/teleop key nero-lab --forget    # removes it from this PC

It is kept in `~/.config/quest-teleop/keys/<station>.key`, readable only by its owner. `scripts/teleop check` says
whether the station's server knows it.

A remote session's data (the hands' movements, the cameras, the simulated scene) can go through the station's server
instead of ssh tunnels (issue #85): `scripts/station_tunnel.py` on the operator's PC listens on the session's local
ports and carries each connection over the server's one port, with the operator's key. The server lets it through only
to the session's own ports, and only for the operator whose session runs through it.

**Practice sessions started through the server** (issue #87). With an operator key, the station's server starts a
practice exercise in the **simulation** (never the real arms), with the station's own settings: the operator's PC sends
only the exercise's name. `POST /api/session {"exercise": "pick"}` starts it and answers its name;
`GET /api/session/<name>/console?from=<byte>` reads its console as it is written; `POST /api/session/<name>/enter` and
`.../stop` are the Enter key and Ctrl-C. Only the operator who started a session reaches it, one session runs at a time
(also refused while a session started over ssh runs), and starts and stops are in the reviewer log. `scripts/teleop
practice` does all this by itself (issue #89, below).

**The real arms for an operator outside the lab** (issues #110, #117, #119 and #121).
From a PC without ssh access to the station, with an operator key whose Level 2 is signed off:

    scripts/teleop record nero-lab        # or try; --remote uses the server even with ssh access (for testing)

It says what will happen and asks for a yes; then it asks the station's server and waits until someone at the arms
confirms it at the station PC (`scripts/teleop rig nero-lab`; Ctrl-C withdraws the request). The server brings the arms
up and starts the session (a few minutes), and the session runs as usual: the headset's hands, its camera pictures and
the console all go through the server's port. Ctrl-C ends it: the arms go back to ready and are parked; Ctrl-C while the
arms are still being brought up stops the session as soon as it has started. The demos stay on the station; its server
makes their videos, and they are on its demos page (signed in with the operator key).

A slow link holds the arms (#121): while the operator's hands arrive more than `REMOTE_MAX_DELAY_MS` late (250 ms,
the station's settings) for 0.3 s, each arm lets go and holds where it is, and the headset says LINK TOO SLOW. Once
the link has been back under the limit for a second, the operator releases the side grip and grips again to go on
(the arm never jumps to catch up). The estimate is the larger of half the round trip the operator's PC measures and
how much later than the best seen a packet arrives; it is in the status line ("link NN ms") and the session's log.
Sessions from a lab PC are not checked. An operator whose Level 2 a trainer signed off (`scripts/teleop signoff`) asks the station's server for the real
arms, to try or to record; anyone else is refused. One request at a time, and it waits at most 10 minutes for someone
at the arms to answer it at the station PC's own keyboard:

```
scripts/teleop rig nero-lab
```

It shows who asks and for what, the checklist (at the arms for the whole session with the e-stop in reach, the way to
ready and the desk clear, nothing else commanding the arms, able to stop the session at that PC), and asks the person's
name and their yes. It refuses over ssh. Asking, the answer, a cancel and an expiry are all in the reviewer log.

Once confirmed (within 5 minutes), the operator's PC asks the server to start it. The server runs the station PC's own
checkout (`LAB_CHECKOUT` in the station's file, on its release branch) `scripts/teleop nero-record` (or `nero-try`) in
its server mode: the same release and version checks, the arm helper and fault checks, the cameras, the bring-up to
ready and the lab program, with the station's own settings only (not the personal `config/my_settings.conf` of
whoever uses that PC). It does not ask the questions the rig and the operator key answered, and needs no headset
there. It never installs: if the station needs an install first, it says so (`scripts/teleop nero-sync` at the
station PC). The session then runs as one from a lab PC: the lab program parks the arms at its end, `scripts/teleop
stop` at the station PC stops it, the camera relay's port is carried for the headset's pictures, and a recording's
videos are made when it ends. What the start said is kept in `logs/real_start_<session>.txt`.

**Practising from a PC without ssh access** (a trainee outside the lab; issue #89). Such a PC needs only Tailscale
access to the station server's port, a headset, this repository, and an operator key saved once with
`scripts/teleop key <station>`. Then the same command as in the lab:

```
scripts/teleop practice nero-lab pick
```

It finds that this PC cannot reach the station over ssh, and goes through the station's server: the server starts the
exercise in its simulation with the station's own settings, the session's console comes back here, Enter and Ctrl-C
work as usual, and the headset's data goes through the server's port (`scripts/station_tunnel.py`). Nothing is
installed from this PC: the station runs its own version (a difference is noted). It is the simulation only, NERO
stations only for now, one session at a time on the station. The lab cameras are not shown (not needed in the
simulation). `--remote` takes this way also from a PC that has ssh access (for testing). While a network rule keeps the server's port closed
from other PCs, reach it through an ssh tunnel (issue #94), in a second terminal:
`ssh -N -L 18800:127.0.0.1:8800 <station PC>`, then
`TELEOP_SERVER_URL=http://127.0.0.1:18800/ scripts/teleop practice nero-lab reach --remote` (also for `key` and
`check`).

### Bookings

A booking holds a station for its operator (issue #22). During someone else's booking, a session through the station's
server (practice or the real arms for an operator outside the lab) is refused; one started from a lab PC says who has
it and asks "Start anyway?" (a lab PC may have no operator key to tell who you are). `check` also says when someone's
booking starts within the hour. Bookings and cancellations are in the reviewer log.

### Who recorded what: a folder per person

`record` (and `yam-record`, `nero-record`) asks "Who is recording?" before the go/no-go question. On your own PC, Enter
takes the name typed last there (or `OPERATOR=<name>` in your settings). At the station PC itself, where several people
record, the name must be typed each time. The name goes into the saved confirmation, and the
session also appears in `~/<installed copy>/by_operator/<name>/` on the lab PC: a link to its folder in `episodes/`
(nothing is moved or copied, so every program that reads `episodes/` is unchanged). The station server's page says who
recorded each session and lists one person's sessions at `/o/<name>/`.

A session filed under the wrong person is moved to the right one (only the link moves; the session stays where it is):

```
scripts/teleop recorded-by nero-lab nerorec_20261221-120000 utsav
```

### The station server: watching and downloading demos

Each station's PC runs `scripts/station_server.py` (a service of the lab account: `scripts/ops/station_service.sh
install <station> <installed copy>` on that PC). Open `http://<the station PC's Tailscale address>:8800/` from any
device in the Tailscale network: the station's state and every recorded session, newest first; on a session's page
each demo's videos play in the browser and download one by one, or the whole session as one .zip. It is read-only
and serves only the demos' videos and notes.

If the page does not open: `scripts/teleop check <station>` starts it again when its service is installed but stopped
(it says so), and so does every session start. When it says it did not start, on the station PC: `scripts/ops/station_service.sh status`
(in the installed copy) shows why. The service also restarts by itself when the program stops; after an update of
this script, run its `install` again on that PC so the service file has `Restart=always`.

## Settings

Settings come in three layers, each over the one before:

1. `config/teleop_session.conf`: the shared defaults, committed. Do not edit it on your PC.
2. `config/stations/<station>.conf`: that station's settings, committed, the same for everyone who uses it (for the
   NERO lab: no saved spots, thumbsticks off, the 2 mm gripper gap, which cameras demos record). The robot's own
   commands (`nero-record`, ...) use them too when there is one station of that robot.
3. `config/my_settings.conf`: your own (speed, hand scale, name), never committed.

`scripts/teleop settings <station>` lists what differs from the shared defaults and which layer it comes from.
A PC whose `config/teleop_session.conf` has its own edits (as every PC had before 2026-12-19):
`scripts/teleop settings --move-mine <station>` moves them into `config/my_settings.conf`, leaves out those the
station's file now sets the same way, and puts the shared file back (the edited one is kept in `run/`).

`config/teleop_session.conf`: the box, speeds, tilt and turn limits, gripper, headset direction, the cameras,
whether to wait for the camera page, default lengths. Detailed logs of each session are in `data/sessions/`. The floor
(`z_min` 240 mm) was found by touching down in one bin; other bins may be shallower.

## Not done yet

- Running with the headset plugged straight into the arm's PC (one machine). The programs allow it; this command still assumes linux2 over SSH.
- Video inside the headset.
- Moving the arm to a fixed start pose before each demo.
