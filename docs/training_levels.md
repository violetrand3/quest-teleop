# Training levels (proposal)

How a new operator goes from "never used it" to recording demos on their own. Each Level says what it covers, how
it is passed, and what the trainee may do alone afterwards. The numbers (times, counts, rates) are a first guess, to be
tuned once a few trainees have gone through.

The levels are the same for every robot (NERO, YAM, xArm6); the exercises run in that robot's simulation.

**Where the simulation runs:** on the station PC, not the trainee's own PC (the NERO lab's model files are not given
out). A trainee outside the lab practises from their own PC and headset through the station's server, with a personal
operator key and no login on the station PC (`docs/teleop_usage.md`, "Practising from a PC without ssh access"). The
station runs one session at a time, so trainees take turns on it.

## Summary

A practice session asks "Who is practising?" and keeps the result under that name (through the station's server, the
name is the operator key's). `scripts/teleop results <station>
<name>` shows a trainee's results (newest first), their recorded demos and how many reviewers accepted, and the Level
reached as far as it can be worked out (`scripts/training.py`: Levels 0 and 1 from the practice results).

| Level | Where | Who is there | Passed when | Afterwards, alone |
|---|---|---|---|---|
| Entry: setup | own PC and headset | nobody | `scripts/teleop check` is all ok, a practice session starts | Level 0 |
| 0: simulation basics | own PC and headset, the station's simulation | nobody | `reach` and `pick` passed | practise any time |
| 1: simulation skills | own PC and headset, the station's simulation | nobody | the four skill exercises passed, smoothly | ask for a supervised slot |
| 2: real robot, supervised | the station, real arms | a trainer watching, a person at the rig | the trainer signs off after the checklist | Level 3 |
| 3: recording | the station, real arms | a person at the rig | stays at Level 3 while reviewers accept enough demos | record the approved tasks |

**Always:** while the real arms move, a person stands at the rig. The lab has no emergency stop.

## Entry: setup

A Meta Quest 3 or 3S, a PC (Linux today; Windows and Mac are issue #20), a network link to the station's server
(Tailscale) and an operator key from a reviewer.

- Install as in `docs/getting_started.md`, save the key with `scripts/teleop key <station>`, then
  `scripts/teleop check <station>`.
- **Passed when** every line is ok (the station's server answers and knows the key), and a practice session
  (`scripts/teleop practice <station> reach`) starts and the simulated arms follow the hands.
- The link to the station matters: above about 250 ms round trip, the real arms feel slow to follow. Fine for the
  simulation, a reason to wait before Level 2. (The check does not measure it yet.)

## Level 0: simulation basics

The controls, in the simulation (no real arm moves; see "Practice in the simulation" in `docs/teleop_usage.md`):

- hold a side grip to move an arm, let go to stop it, grip again to carry on from where the hand is now;
- the trigger opens and closes the gripper;
- what a safety rule holding an arm looks like, and how a latched arm is cleared;
- the status strip in the headset, and making the scene bigger, smaller or back in front of you.

Exercises:

- `reach`: **passed** when all 8 targets are reached within 3 minutes. A warm-up; done once.
- `pick` (pick and place): **passed** when all 4 blocks are placed within 5 minutes, **twice in a row**, with no more
  than 2 blocks lost.

**Afterwards, alone:** practise in the simulation any time.

## Level 1: simulation skills

What makes a real demo good or bad, each as an exercise (issues #15–#18):

- **angle**: the gripper has to arrive tilted or turned the right way (#15; `scripts/teleop practice <station> angle`);
- **handover**: pass an object from one gripper to the other (#16; `scripts/teleop practice <station> handover`);
- **re-grip**: targets far apart, reached by letting go and gripping again when the hand runs out of room (#17, #68; `scripts/teleop practice <station> regrip`). It passes on time; a long reach is fine;
- **smoothness**: every exercise also works out a smoothness mark (#18), kept with its result but not shown yet (#69).

**Passed when** each of the three exercises is passed **3 times out of the last 5**. The smoothness mark does not
decide it (#64): re-gripping and careful positioning are normal.

The smoothness mark (100, less 25 for each stop-and-go per metre the tools moved, less 5 for each safety stop) is
not shown until it is tuned: on the first real tries, fast clean passes scored 18/100 with the live arm. Each
result keeps the mark and each arm's tool positions over time (15 a second), so it can be tuned on real tries.

**Afterwards, alone:** ask for a supervised slot on the real robot (booking: #22).

## Level 2: real robot, supervised

At the station with the real arms (`scripts/teleop try <station>`), a trainer watching (in the room or over video) and
a person at the rig. One or two sessions of about an hour.

The trainer's checklist:

1. Starting and ending a session; the arms' home and rest positions.
2. Moving slowly near the table, the other arm and the objects; recovering when a safety rule holds an arm.
3. A single pick and place of a real object (a tube from the rack to a tray, or the station's simplest task).
4. Two or three steps of the station's real task, for example on the NERO station: take a tube from the tray, place it
   on the printer, take it from the printer's plate.
5. Recording: start, save and discard a demo (`scripts/teleop record <station>`), and what makes a demo worth keeping.

**Passed when** the trainer has seen every item done cleanly, and the trainee recorded **5 demos of one task** that a
reviewer accepts, with no safety incident (an arm hitting something, or the person at the rig having to step in).
The trainer, a reviewer, records it with their reviewer key (issue #105), naming the tasks approved:

```
scripts/teleop signoff <station> <name> --note "the tasks approved, e.g. tube from the tray to the printer"
```

**Afterwards, alone:** Level 3.

## Level 3: recording

The operator records demos of the tasks a trainer has approved for them, with a person at the rig, and with no trainer
needed. Each demo is reviewed on the station's demos page; only reviewers accept or reject.

- **Stays at Level 3** while at least **80 %** of their last 20 reviewed demos are accepted.
- **Back to Level 2** (a supervised session) after a safety incident, or when the accepted share falls below **60 %**:
  a trainer records it with `scripts/teleop signoff <station> <name> --back --note "why"`, and signs Level 2 off again
  after the supervised session.
- `scripts/teleop results <station> <name>` shows the sign-off and the accepted share of the reviewed demos recorded
  since it (the last 20; at least 5 to judge), against these two lines.
- A new task: one supervised session on it first (Level 2's items 3–5 for that task).

## Using the levels to recruit

- **Entry and Levels 0–1 need no lab time.** They can be the selection step: anyone with a headset and a PC does them
  remotely, and only those who pass get a supervised slot on a real robot.
- What a candidate needs: a Quest 3 or 3S, a PC, a stable link to the station (see Entry), and a few hours.
- Real-robot time goes only to Level 2 and 3 operators, so the station is booked only for people likely to pass.

## Not here yet

- Booking (#22).
