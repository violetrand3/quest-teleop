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
  # NERO_THUMBSTICKS=off (settings): the thumbsticks do nothing, here and in the headset's page (scripts/teleop: YAM_WEB_STICKS),
  # but back to ready, lifted: a stick held down 1.5 s, the arm away from ready (docs/nero_routes.md, #165)
  case "${NERO_THUMBSTICKS:-on}" in on|off) ;; *) echo "NERO_THUMBSTICKS must be on or off (config/teleop_session.conf)"; return 2;; esac
  [ "${YAM_ROBOT:-yam}" = nero ] && [ "${NERO_THUMBSTICKS:-on}" = off ] && ARMS="$ARMS --no-thumbsticks"
  # NERO_BACK_TO_READY=off (settings): a stick held 1.5 s does not bring the arm back to ready by itself (docs/nero_routes.md)
  case "${NERO_BACK_TO_READY:-on}" in on|off) ;; *) echo "NERO_BACK_TO_READY must be on or off"; return 2;; esac
  [ "${YAM_ROBOT:-yam}" = nero ] && [ "${NERO_BACK_TO_READY:-on}" = off ] && ARMS="$ARMS --no-back-to-ready"
  # NERO_ARMS=right (for one session: NERO_ARMS=right scripts/teleop record nero-lab; issue #185): only the right arm is
  # driven; the left arm gets no command at all and stays an obstacle (yam_live.py --arms-used). NERO_LEFT_AT_REST=1:
  # the operator confirmed that the left arm is folded at rest (scripts/teleop asks while it does not report);
  # NERO_SIM_LEFT=silent: in a simulation, the left arm does not report (its rest area is kept free)
  case "${NERO_ARMS:-both}" in both|right) ;; *) echo "NERO_ARMS must be both or right, not '${NERO_ARMS}'"; return 2;; esac
  if [ "${YAM_ROBOT:-yam}" = nero ] && [ "${NERO_ARMS:-both}" = right ]; then
    ARMS="$ARMS --arms-used right"
    [ "${NERO_LEFT_AT_REST:-0}" = 1 ] && ARMS="$ARMS --left-out-at-rest"
    [ -z "$CONF" ] && case "${NERO_SIM_LEFT:-reports}" in reports|silent) ARMS="$ARMS --sim-left-out ${NERO_SIM_LEFT:-reports}";;
                                                        *) echo "NERO_SIM_LEFT must be reports or silent"; return 2;; esac
  fi
  # NERO_GRIPPER_GAP=<m> (settings, 0 to 0.02): the two grippers may come this close (a tube handed from one to the other);
  # the rest of the arms keep the speed level's clearance. Unset: the fingertips 1 cm, the other parts the clearance
  if [ "${YAM_ROBOT:-yam}" = nero ] && [ -n "${NERO_GRIPPER_GAP:-}" ]; then
    python3 -c 'import sys; v = float(sys.argv[1]); sys.exit(0 if 0 <= v <= 0.02 else 1)' "$NERO_GRIPPER_GAP" 2> /dev/null \
      || { echo "NERO_GRIPPER_GAP must be metres from 0 to 0.02 (config/teleop_session.conf)"; return 2; }
    ARMS="$ARMS --gripper-gap $NERO_GRIPPER_GAP"
  fi
}
lab_program_args() {
  # a session the station's server starts for an operator outside the lab (issue #117): the arms hold while the link is
  # too slow (REMOTE_MAX_DELAY_MS in the station's settings; issue #121)
  local link=""; [ "${TELEOP_SERVER_START:-}" = 1 ] && link=" --max-link-delay-ms ${REMOTE_MAX_DELAY_MS:-250}"
  echo "$ARMS$link --speed ${YAM_SPEED:-7.5} --scale ${YAM_SCALE:-0.667} $([ "${YAM_VELOCITY_FF:-1}" = 0 ] && echo --no-velocity-ff) --operator-yaw ${OPERATOR_YAW:-0} --log logs/yam_$N.jsonl"
}
# lab_record_args: adds to ARMS the recording of demos (scripts/teleop *-record): where, how long, and each camera from
#   the program that has it (YAM_RECORD_CAMS, YAM_CAM_URL, YAM_STEREO); returns 2 with a message on a bad setting.
#   Messages go through LAB_MSG (default echo). Moved here from yam_session.sh for sessions the server starts (issue #117).
lab_record_args() {
  ARMS="$ARMS --record-dir episodes/$N --record-max-s $((${DEMO_MAX_MIN:-5} * 60)) --record-min-free-gb ${MIN_FREE_GB:-6}"
  # Each camera from the program that has it: the RealSense from YAM_CAM_URL (the colour-and-depth program in the 3D
  # modes), the wrist webcams and the ZED's two eyes (one picture, side by side) from the camera server on 28097.
  for c in ${YAM_RECORD_CAMS//,/ }; do
    case "$c" in
      rs_color) ARMS="$ARMS --record-cam $c=${YAM_CAM_URL:-http://127.0.0.1:28097/stream}/$c";;
      zed) if [ "${YAM_STEREO:-}" = depth2 ]; then ${LAB_MSG:-echo} "Not recording the ZED: with YAM_STEREO=depth2 it is used for the 3D scene (record it with YAM_STEREO=depth)."
           else ARMS="$ARMS --record-cam $c=http://127.0.0.1:28097/stream/$c"; fi;;
      left_wrist|right_wrist) ARMS="$ARMS --record-cam $c=http://127.0.0.1:28097/stream/$c";;
      # the distance of every pixel of rs_color (16-bit, millimetres): only the colour-and-depth program has it
      rs_depth) case "${YAM_STEREO:-}" in depth|depth2) ARMS="$ARMS --record-cam $c=$YAM_CAM_URL/$c";;
                  *) ${LAB_MSG:-echo} "YAM_RECORD_CAMS: rs_depth needs YAM_STEREO=depth (the program that reads the RealSense's depth sensor). Ending."; return 2;; esac;;
      *) ${LAB_MSG:-echo} "YAM_RECORD_CAMS: unknown camera '$c' (rs_color, rs_depth, left_wrist, right_wrist, zed). Ending."; return 2;;
    esac
  done
}
