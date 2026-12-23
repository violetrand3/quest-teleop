# Sourced (never run) by scripts/teleop and every script it starts, in place of config/teleop_session.conf itself.
# The settings come in layers, each one over the one before (scripts/stations.py reads them the same way, without bash):
#   1. config/teleop_session.conf       the shared defaults (committed: nobody edits it on their own PC)
#   2. config/stations/<station>.conf   that station's settings (committed: the same for everyone using it), when a
#                                       station is known: TELEOP_STATION, set by the front end (scripts/teleop_cli.py)
#                                       or by scripts/teleop for the robot's own commands (nero-record: the NERO station)
#   3. config/my_settings.conf          this person's own (not committed: speed, name, ...)
# then the station the front end chose replaces the old per-robot address settings (NERO_LAB_HOST / LAB_HOST, DIRs).
# The caller has set P (the checkout).
. "$P/config/teleop_session.conf" || return 2
_teleop_station_layer() {   # the station file's settings; its own TITLE, ROBOT, HOST, DIR, PORT stay inside (but noted)
  local TITLE ROBOT HOST DIR PORT
  . "$1" || return 2
  _TS_ROBOT=${ROBOT:-}; _TS_HOST=${HOST:-}; _TS_DIR=${DIR:-}
}
_TS_ROBOT=; _TS_HOST=; _TS_DIR=
if [ -n "${TELEOP_STATION:-}" ] && [ -f "$P/config/stations/$TELEOP_STATION.conf" ]; then
  _teleop_station_layer "$P/config/stations/$TELEOP_STATION.conf" || return 2
fi
unset -f _teleop_station_layer
# TELEOP_NO_MY_SETTINGS=1: layers 1 and 2 only (a session the station's server starts for a remote operator: the
# station's own settings, not those of whoever uses the station PC; issue #117)
if [ -f "$P/config/my_settings.conf" ] && [ "${TELEOP_NO_MY_SETTINGS:-}" != 1 ]; then . "$P/config/my_settings.conf" || return 2; fi
# The robot's own commands (nero-record, stop, ... without the front end): the station's address as the front end
# would use it, the operator's own line in config/my_stations.conf first (scripts/stations.py my_addresses)
if [ -z "${TELEOP_STATION_HOST:-}" ] && [ -n "${TELEOP_STATION:-}" ] && [ -n "$_TS_ROBOT" ]; then
  _h=
  if [ -f "$P/config/my_stations.conf" ]; then
    _h=$(sed -e 's/#.*//' "$P/config/my_stations.conf" | awk -F= -v n="$TELEOP_STATION" '{k=$1; gsub(/^[ \t]+|[ \t]+$/, "", k)} k==n {v=substr($0, index($0, "=") + 1); gsub(/^[ \t]+|[ \t]+$/, "", v); h=v} END {print h}')
  fi
  _h=${_h:-$_TS_HOST}
  if [ -n "$_h" ]; then TELEOP_STATION_HOST=$_h; TELEOP_STATION_ROBOT=$_TS_ROBOT; TELEOP_STATION_DIR=$_TS_DIR; fi
  unset _h
fi
unset _TS_ROBOT _TS_HOST _TS_DIR
if [ -n "${TELEOP_STATION_HOST:-}" ]; then
  case "${TELEOP_STATION_ROBOT:-}" in
    nero) NERO_LAB_HOST=$TELEOP_STATION_HOST; NERO_LAB_DIR=${TELEOP_STATION_DIR:-$NERO_LAB_DIR};;
    yam|xarm6) LAB_HOST=$TELEOP_STATION_HOST; LAB_DIR=${TELEOP_STATION_DIR:-$LAB_DIR};;
    *) echo "TELEOP_STATION_ROBOT=${TELEOP_STATION_ROBOT:-} is not nero, yam or xarm6" >&2; return 2;;
  esac
fi
# The cameras this session records, when the front end found some of the usual ones giving no picture (it records
# with the others: one working camera is enough)
if [ -n "${TELEOP_RECORD_CAMS:-}" ]; then NERO_RECORD_CAMS=$TELEOP_RECORD_CAMS; YAM_RECORD_CAMS=$TELEOP_RECORD_CAMS; fi
