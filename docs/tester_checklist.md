# Tester checklist: the teleop as a new operator

You go through the teleop as a new operator would: from setting up your PC to finishing training Level 1, in the
simulation. No real arm moves. You use the test station `nero-test`, a lab PC that runs only the simulation.

**What we want from you:** everything that is unclear, wrong, slow or broken. For each, write down:
1. the step (for example "B3");
2. what you did (the command, or what you pressed);
3. what you expected;
4. what happened (copy the terminal's text, or take a screenshot; in the headset: hold the Meta button and press the trigger).

Small things count too: a confusing message, a missing step in the docs. Send your notes to your contact in the lab.
Don't fix things yourself, and don't look for workarounds for more than ~10 minutes: a blocker is a result.

## A. Setup (your own PC)

| # | Do | Expected |
|---|---|---|
| A1 | Follow `docs/getting_started.md`, "On Windows: WSL2" (or the Linux/macOS parts), steps 1–6 | each step works as written |
| A2 | `adb devices` | your headset is listed as `device` |
| A3 | `curl -sI http://<station address>:8800/ \| head -1` | an `HTTP/1.0` line |
| A4 | `scripts/teleop stations` | `nero-test` is listed with no problem |
| A5 | `scripts/teleop key nero-test` with the key the lab gave you | saved, and checked with the station |
| A6 | `scripts/teleop check nero-test --remote` | all `ok`, "Ready to start" |

## B. Level 0: simulation basics

Read `docs/training_levels.md`, "Level 0", first. Its exercises are `reach` and `pick`. For each:

| # | Do | Expected |
|---|---|---|
| B1 | `scripts/teleop practice nero-test <exercise> --remote` | the headset's browser opens the simulation; the goal shows in the headset |
| B2 | Do the exercise | the score and PASS or not show in the headset; Ctrl-C in the terminal ends it |
| B3 | `scripts/teleop results nero-test <your name>` | your results, newest first; Level 0 once both are passed |

## C. Level 1: simulation skills

As B, with the Level 1 exercises `angle`, `handover` and `regrip` (`docs/training_levels.md`, "Level 1"). At the end,
`results` shows Level 1.

## D. Things around it

| # | Do | Expected |
|---|---|---|
| D1 | Open the demos page (`http://<station address>:8800/`) and sign in with your key | the page opens; you see the station's state |
| D2 | `scripts/teleop book nero-test now 30`, then `scripts/teleop bookings nero-test`, then `scripts/teleop book nero-test --cancel <id>` | booked, listed, cancelled; each message is clear |
| D3 | `scripts/teleop try nero-test --remote` | refused: a simulation-only station |
| D4 | Start a practice, then unplug the headset's cable | a clear message; the session ends or waits, nothing hangs |
| D5 | Start a practice and press Ctrl-C at once, before putting the headset on | it ends cleanly; the next practice starts normally |
| D6 | Start two practices at once (two terminals) | the second is refused with a clear reason |
| D7 | `scripts/teleop check nero-test --remote` with the headset unplugged | `FIX` with what to do |
| D8 | Anything else you think an operator would try | — |

## When you finish

Send your notes, and the output of `scripts/teleop results nero-test <your name>`.
