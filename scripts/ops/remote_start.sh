#!/usr/bin/env bash
# scripts/ops/remote_start.sh <session> <exercise> <operator>: run ON the station PC by its server (issue #87), from
# its installed copy: starts the lab program for a practice exercise in the SIMULATION (no arm moves), with the
# station's own settings (not the operator's), as scripts/teleop practice <station> <exercise> would on the lab side.
# TELEOP_STATION names the station (set by the server). Only NERO stations for now. Prints nothing on success; the
# program's own console is logs/yam_<session>.console.txt and its process id logs/yam_pid_<session>.
set -u
P=$(cd "$(dirname "$(readlink -f "$0")")/../.." && pwd)
N=${1:-}; EXERCISE=${2:-}; OPERATOR=${3:-}
case "$N" in nerosim_[0-9]*) ;; *) echo "not a simulation session's name: $N"; exit 2;; esac
case "$N$EXERCISE" in *[!a-z0-9_-]*) echo "a session or exercise name with other characters"; exit 2;; esac
case "$OPERATOR" in ""|*[!a-z0-9_-]*) echo "not an operator's name: $OPERATOR"; exit 2;; esac
[ -n "$EXERCISE" ] || { echo "no exercise"; exit 2; }
[ -n "${TELEOP_STATION:-}" ] || { echo "TELEOP_STATION (the station) is not set"; exit 2; }
# The settings: an installed copy has no config/teleop_session.conf (the install leaves it out: on an operator's PC it
# was that PC's own), so settings.sh is not used here. The shared file if it is there, then the station's own file,
# which is installed and holds what differs on this station (issue #96). Never an operator's own settings.
if [ -f "$P/config/teleop_session.conf" ]; then . "$P/config/teleop_session.conf" || exit 2; fi
station_layer() { local TITLE ROBOT HOST DIR PORT; . "$1" || return 2; }   # its own names stay inside
[ -f "$P/config/stations/$TELEOP_STATION.conf" ] || { echo "no station file config/stations/$TELEOP_STATION.conf"; exit 2; }
station_layer "$P/config/stations/$TELEOP_STATION.conf" || exit 2
# the NERO station's lab program, as scripts/teleop sets it up for nero-sim (its own settings: speed, scale, cell)
export YAM_ROBOT=nero YAM_PYTHON=${NERO_PY:-"$P/.venv-nero/bin/python"} YAM_SPEED=${NERO_SPEED:-7.5} YAM_SCALE=${NERO_SCALE:-${YAM_SCALE:-0.667}}
export YAM_CELL=${NERO_CELL:-'~/shamir-teleop/build/cell/$(tr -d "[:space:]" < ~/shamir-teleop/build/tmp/stack-cell-shamir)'}
CONF=""; TELEOP_PRACTICE=$EXERCISE; OPERATOR_NAME=$OPERATOR
. "$P/scripts/ops/lab_args.sh"; lab_args || exit 2
ARMS="$ARMS --scene-port 28768"   # the simulated cell for the headset page, through the server's tunnel (issue #85)
cd "$P" && mkdir -p logs || exit 2
ps -eo args | grep -q '[s]cripts/yam_live.py' && { echo "a session is already running on this PC"; exit 3; }
# ~ and $(...) in the settings (YAM_PYTHON, YAM_CELL) are meant for a shell on this PC, as in the ssh command of
# scripts/ops/yam_session.sh: eval does what that remote shell did. Everything else here is checked above.
eval "test -x $YAM_PYTHON" || { echo "no NERO environment ($YAM_PYTHON)"; exit 2; }
# the program writes its own process id (setsid may start it as a new child: $! would then be a process that has ended)
eval "nohup setsid bash -c 'echo \$\$ > logs/yam_pid_$N; exec $YAM_PYTHON -u scripts/yam_live.py $(lab_program_args)' > logs/yam_$N.console.txt 2>&1 < /dev/null &"
for i in $(seq 1 20); do [ -s "logs/yam_pid_$N" ] && exit 0; sleep 0.1; done
echo "the lab program did not start"; exit 2
