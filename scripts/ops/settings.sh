# Sourced (never run) by scripts/teleop and every script it starts, in place of config/teleop_session.conf itself:
# the operator's settings, then the station the front end chose (scripts/teleop_cli.py: TELEOP_STATION_*), whose
# address and installed copy replace the old per-robot settings (NERO_LAB_HOST / LAB_HOST and their DIRs).
# The caller has set P (the checkout).
. "$P/config/teleop_session.conf" || return 2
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
