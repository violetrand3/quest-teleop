# Sourced by scripts/ops/yam_session.sh (a session from an operator's PC) and scripts/ops/remote_start.sh (a session
# started by the station's server, issue #87): the lab program's arguments, from the settings, in one place.
# lab_args: sets KIND and ARMS from CONF (a confirmation file: the real arms; empty: the simulation), N (the session),
#   YAM_ROBOT, YAM_CELL, TELEOP_PRACTICE, OPERATOR_NAME and the NERO_* settings; returns 2 with a message on a bad setting.
# lab_program_args: everything after scripts/yam_live.py (ARMS, speed, scale, ..., the session's log).
lab_args() {
  if [ -n "$CONF" ]; then KIND="real arms"; ARMS="--arms real --moves-real-arms"; else KIND="simulation, no hardware"; ARMS="--arms sim"; fi
  # The NERO lab (scripts/teleop nero-*): the same session with yam_live.py --robot nero and RoboCore's cell of the lab
  [ "${YAM_ROBOT:-yam}" = nero ] && ARMS="$ARMS --robot nero --cell $YAM_CELL --helper-sock ${NERO_HELPER_SOCK:-~/shamir-teleop/run/piper.sock} --nero-end ${NERO_END:-park}"
  # scripts/teleop practice <station> <exercise>: a simulation with a practice exercise (scripts/practice.py); its result
  # is kept on the lab PC in logs/practice_<session>.json
  case "${TELEOP_PRACTICE:-}" in ""|*[!a-z_]*) ;; *) [ -z "$CONF" ] && ARMS="$ARMS --exercise $TELEOP_PRACTICE --exercise-out logs/practice_$N.json${OPERATOR_NAME:+ --exercise-operator $OPERATOR_NAME}";; esac
  # Saved routes (docs/nero_routes.md): each hand's thumbstick sends its arm along a route to a spot and back, and records
  # new ones; they are read from and saved into routes/nero in the NERO PC's installed copy (scripts/teleop nero-routes)
  [ "${YAM_ROBOT:-yam}" = nero ] && ARMS="$ARMS --routes-dir routes/nero --spots=$(echo "${NERO_SPOTS:-}" | tr -d ' ') --route-speed ${NERO_ROUTE_SPEED:-0.35}"
  # NERO_THUMBSTICKS=off (settings): the thumbsticks do nothing, here and in the headset's page (scripts/teleop: YAM_WEB_STICKS)
  case "${NERO_THUMBSTICKS:-on}" in on|off) ;; *) echo "NERO_THUMBSTICKS must be on or off (config/teleop_session.conf)"; return 2;; esac
  [ "${YAM_ROBOT:-yam}" = nero ] && [ "${NERO_THUMBSTICKS:-on}" = off ] && ARMS="$ARMS --no-thumbsticks"
  # NERO_GRIPPER_GAP=<m> (settings, 0 to 0.02): the two grippers may come this close (a tube handed from one to the other);
  # the rest of the arms keep the speed level's clearance. Unset: the fingertips 1 cm, the other parts the clearance
  if [ "${YAM_ROBOT:-yam}" = nero ] && [ -n "${NERO_GRIPPER_GAP:-}" ]; then
    python3 -c 'import sys; v = float(sys.argv[1]); sys.exit(0 if 0 <= v <= 0.02 else 1)' "$NERO_GRIPPER_GAP" 2> /dev/null \
      || { echo "NERO_GRIPPER_GAP must be metres from 0 to 0.02 (config/teleop_session.conf)"; return 2; }
    ARMS="$ARMS --gripper-gap $NERO_GRIPPER_GAP"
  fi
}
lab_program_args() {
  echo "$ARMS --speed ${YAM_SPEED:-7.5} --scale ${YAM_SCALE:-0.667} $([ "${YAM_VELOCITY_FF:-1}" = 0 ] && echo --no-velocity-ff) --operator-yaw ${OPERATOR_YAW:-0} --log logs/yam_$N.jsonl"
}
