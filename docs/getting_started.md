# Getting started

How to set up a new operator PC for teleoperating the lab's robots with a Meta Quest 3S: the xArm6, and the two
YAM arms. The setup is the same for both. Daily use: `teleop_usage.md` (xArm), `yam_teleop.md` (YAM).

## How it fits together

```
Quest 3S --USB--> your PC: scripts/teleop --SSH--> lab host (linux2, user dev): ~/quest-xarm-teleop-dryrun
                  (reads the controllers,                        xArm: live_teleop.py talks to the arm, the
                   shows the camera page)                              gripper service and the cameras
                                                                 YAM:  yam_live.py drives both arms (CAN)
```

Everything runs from your PC. `scripts/teleop` starts and stops the program on the lab host over SSH, and
opens the tunnels it needs.

## What you need

- **A Linux PC, Windows with WSL2, or a Mac** (see the sections below for the last two).
- **Tools on the PATH:** `python3` (3.10 or newer, standard library only), `ssh`, `rsync` and `adb` (Android
  platform-tools). `scripts/teleop` names any of them that is missing.
- **SSH to the lab host as `dev` without a password prompt** (key login). Check it with `ssh linux2 true`.
  If your SSH config uses another name for that machine, set `LAB_HOST` in `config/teleop_session.conf`.
- **A Meta Quest 3S** with developer mode on and the teleop app installed (below).

## The headset app

The app is `org.questxarm.reader`, build `s4a-ff0da2692500`: our fork of oculus_reader with the changes in
`patches/`. The APK is attached to the repository's GitHub release `quest-app-s4a-ff0da2692500`, not
committed. Its SHA-256 starts with `57f2936ccf175626`.

1. Turn on developer mode for the headset in the Meta Horizon phone app (Devices, then Headset settings,
   then Developer mode). This needs a Meta developer account, which is free.
2. Connect the headset by USB. In the headset, allow USB debugging ("Always allow from this computer").
   `adb devices` must then list it as `device`.
3. Install the app: `adb install org.questxarm.reader-debug-s4a-ff0da2692500.apk`.

Nothing else is needed on the headset. `scripts/teleop` starts the app itself at the beginning of each
session.

## At the lab host itself (no second PC)

Since 2026-11-25 a YAM session can also be run sitting at the lab host, with the headset plugged into it. The
launcher notices that `LAB_HOST` is the machine it runs on and then uses no SSH and no tunnels
(`scripts/ops/local_mode.sh`). Tried on 2026-11-25 with the simulated arms up to the point where the headset's Start
is pressed, with stand-ins for adb and sudo; not yet with a headset on, and not with the real arms.

Everything on the operator's side (the checkout, adb, the headset's page) runs as the account you are logged in
with. The lab programs (the arms, the cameras) still run as the lab account `dev`, in its `~/quest-xarm-teleop-dryrun`,
as in every session started from an operator's PC: so their files, the demos and the arms' lock keep one owner, and a
remote operator can stop or restart what you started. From another account that is done with `sudo -u dev` without a
password.

1. Once, as an account with sudo (here for the account `linux2`):
   ```
   echo 'linux2 ALL=(dev) NOPASSWD: ALL' | sudo tee /etc/sudoers.d/teleop-linux2-as-dev > /dev/null
   sudo chmod 440 /etc/sudoers.d/teleop-linux2-as-dev && sudo visudo -c
   ```
   (`scripts/teleop` prints this line for your account when it is missing.)
2. `adb devices` must list the headset as `device` for your account.
3. Clone the repository in your own home, set the YAM settings in its `config/teleop_session.conf` (`yam_teleop.md`),
   and run `scripts/teleop status`, then `yam-sim`, `yam-try`, `yam-record` as on any operator PC. If it says the
   lab host runs another version: `git pull`; `scripts/teleop sync` works from here too.
4. The pages are on the programs' own ports: cameras `http://127.0.0.1:28090/`, the commanded arms
   `http://127.0.0.1:28767/`.

Logged in as `dev` itself, no sudo is needed: run it from `~/quest-xarm-teleop-dryrun` (its own settings file there has
a YAM block), or from a clone. The xArm sessions (`record`, `try`) are not available at the lab host.

## On macOS

`scripts/teleop` is written for bash 4 or newer and the GNU tools; macOS ships bash 3.2 and the BSD tools. With
Homebrew's versions in front on the PATH it runs the same programs as on Linux. This setup has not been tried
yet (2026-11-23). If a step does not work as described here, please report it.

```
brew install bash coreutils grep gnu-sed python android-platform-tools
B=$(brew --prefix)
export PATH="$B/bin:$B/opt/coreutils/libexec/gnubin:$B/opt/grep/libexec/gnubin:$B/opt/gnu-sed/libexec/gnubin:$PATH"
```

The `export` line is for the terminal you run `scripts/teleop` in (put it in `~/.zshrc` to keep it). Check with
`bash --version` (5 or newer), `sha256sum --version`, `sed --version` (GNU) and `python3 --version` (3.10 or
newer). macOS has no `ss`; the launcher uses `lsof`, which macOS has, to see which ports are in use.

## On Windows: WSL2

`scripts/teleop` is a bash program, so on Windows it runs inside WSL2 (Ubuntu). As of 2026-12-28 this has not been
tried end to end with a headset: the first Windows tester follows these steps (issue #180). If a step does not work as
written, note what you did and what you saw, and report it.

This is the setup for an operator **outside the lab**, who reaches a station through its server (`--remote`): no ssh
to the lab is needed. (For the older xArm and YAM sessions over ssh, also do step 3 of the ssh notes at the end.)

**1. WSL2 and Ubuntu.** In an administrator PowerShell: `wsl --install -d Ubuntu`, then restart. Check with
`wsl -l -v` (VERSION 2). On Windows 11, put this in `%UserProfile%\.wslconfig`, then run `wsl --shutdown`:
```
[wsl2]
networkingMode=mirrored
```
Mirrored networking lets WSL use Windows' network as it is, Tailscale included, and makes the local ports the headset
needs the same in Windows and in WSL. (On Windows 10, leave it out: the default also works for the local ports, but
use the station's Tailscale address, 100.x.y.z, not its name.)

**2. The tools, in Ubuntu:**
```
sudo apt update && sudo apt install -y python3 git rsync openssh-client iproute2 curl
```

**3. Tailscale, on Windows.** Install Tailscale for Windows and sign in to the lab's network (ask the lab). The
station's port 8800 must be open to you; check from Ubuntu: `curl -sI http://<station address>:8800/ | head -1`
(any `HTTP/1.0` line is good; nothing after 10 s means it is blocked: ask the lab).

**4. The headset, through Windows' adb.** WSL does not see USB devices by itself. Install Android platform-tools on
Windows (unzip it, for example to `C:\platform-tools`), plug the Quest in, allow USB debugging in the headset, then in
Ubuntu make `adb` call the Windows one:
```
mkdir -p ~/.local/bin
printf '#!/bin/sh\nexec "/mnt/c/platform-tools/adb.exe" "$@"\n' > ~/.local/bin/adb
chmod +x ~/.local/bin/adb
```
Open a new Ubuntu terminal and check: `adb devices` lists the headset as `device`. (adb.exe ends its lines with CRLF;
`scripts/teleop` allows for that.)

If that does not work, the other way is to pass the USB device itself into WSL with **usbipd-win**: install it on
Windows (`winget install usbipd`), then in an administrator PowerShell `usbipd list`, `usbipd bind --busid <id>` and
`usbipd attach --wsl --busid <id>` for the Quest; in Ubuntu `sudo apt install adb` and use that `adb` (remove
`~/.local/bin/adb`). The attach has to be done again each time the headset is plugged in.

**5. Nothing to install on the headset for NERO stations:** their sessions open the Quest's own browser, through the
USB cable (`adb reverse`). The headset app above is only for the xArm and YAM sessions.

**6. The checkout, inside Ubuntu** (in `~`, not on `C:`):
```
git clone https://github.com/violetrand3/quest-teleop.git && cd quest-teleop && git checkout nero
echo "<station>=<the address the lab gives you>" >> config/my_stations.conf
```

**7. Your operator key.** A reviewer gives you one (`docs/teleop_usage.md`, Operator keys); save it with
`scripts/teleop key <station>`.

**8. Check, then practise:**
```
scripts/teleop check <station> --remote
scripts/teleop practice <station> reach --remote
```
Pages that `scripts/teleop` prints (`http://127.0.0.1:...`) open in your Windows browser.

**Notes for ssh sessions (xArm, YAM).** SSH from inside Ubuntu: put your key in Ubuntu's `~/.ssh` and check
`ssh linux2 true`. If the name does not resolve there, add a `Host` entry with the address to `~/.ssh/config`.

## First time

```
git clone git@github.com:violetrand3/quest-teleop.git && cd quest-teleop
scripts/teleop status
```

`status` is read-only. It shows the arm, the cameras, the disk, whether the headset and its app are
there, and whether the lab host runs the same programs as your checkout.

The lab host has **one copy of the programs, shared by everyone** who uses the `dev` account
(`~/quest-xarm-teleop-dryrun`). `record` and `try` refuse to start when the programs that run there differ
from your checkout, so a session never runs code you don't have. Files that run only on your PC (such as
the headset reader) are not compared.

To install a new version there, commit it and push it to GitHub first, then:

```
scripts/teleop sync
```

`sync` installs only a version that is committed, pushed, and not older than what the lab host has, and
never while a session is running. So the others can always match it with `git pull`. When it refuses, it
says why:

| Message | What to do |
|---|---|
| changes that are not committed | commit and `git push`, then sync |
| commits that are not on GitHub | `git push`, then sync |
| GitHub has newer commits, or the lab host runs a newer version | `git pull` (then there is usually nothing to sync) |
| the lab host's copy is not a version on GitHub | someone installed work in progress with an older launcher. Ask them to push it, or replace it with `scripts/teleop sync --overwrite` |

## Working with others

Several people can use the rig from their own PCs, one session at a time. They share the lab host's copy, so:

- **`git pull` before every session.** When the lab host runs a newer version than your checkout, the session
  commands refuse to start and say so; `git pull` fixes it. Never `sync --overwrite` someone else's version
  unless they agree.
- **Change the programs only in your clone**, then commit, push and `scripts/teleop sync`. The lab host's copy is
  not a git checkout (the lab host would need a GitHub login for this private repository): `sync` installs it from
  your checkout. Its `README.txt` and `SYNCED_FROM.txt` say which commit it is and who installed it, and `sync`
  moves files that the repository no longer has into a `backup_*_removed` folder there.
- **One session at a time** (one xArm, one pair of YAM arms, one camera page). `scripts/teleop status` says when
  one is running.

To give someone access: invite them to the GitHub repository (it is private), and have their SSH public key added
to the lab account on linux2 by whoever manages it. They then follow this page from "What you need".

## Then

Read `teleop_usage.md` (xArm) or `yam_teleop.md` (YAM): before a session, the controls, and troubleshooting. Then:

```
scripts/teleop record          # xArm
scripts/teleop yam-sim         # YAM, simulated: nothing moves; then scripts/teleop yam-record
```

## Rules of the rig

- The arms are shared and safety-sensitive. Someone must be at the rig with the physical stop (xArm) or the
  e-stop (YAM) in reach, nobody near the arms, and no other program commanding them (for example a policy
  started from the lab's stepper page, or another agent on the lab host).
- The software never clears controller errors and never changes the controller's safety settings (fence,
  reduced mode). Those are lab-side decisions.
- Only one session at a time. `status` says when a session is already running.
- The YAM arms go limp and drop when their program or the power stops; a YAM session lowers them to rest first
  (`yam_teleop.md`).
- Ctrl-C and `scripts/teleop stop` are software stops, not the physical stop.
