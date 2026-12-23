# Sourced by scripts/ops/yam_session.sh when TELEOP_REMOTE=1 (scripts/teleop practice from a PC without ssh access to
# the station, issue #89): the lab actions are done through the station's server with this PC's operator key, in place
# of ssh. The server starts the exercise itself, in the simulation only, with the station's own settings (issue #87);
# the session's data goes through its one port (scripts/station_tunnel.py, issue #85).
# Needs: TELEOP_SERVER (http://host:port/), TELEOP_KEY_FILE, TELEOP_PRACTICE (the exercise); N, CONF, REC, LINK_PORT,
# VIEW_PORT, SCENE, SCENE_PORT, D, ENDWAIT from yam_session.sh.
# TELEOP_REAL=try|record (issue #119): the REAL arms, asked for at the station's server, confirmed there by someone at the
# arms (scripts/teleop rig), then brought up and started by the server (issue #117); CONF is this operator's own
# confirmation (kept here; the server records its own), REC=1 for record.
[ -n "${TELEOP_SERVER:-}" ] && [ -s "${TELEOP_KEY_FILE:-}" ] || { echo "No station server or operator key for a remote session (scripts/teleop key <station>)."; return 2; }
case "${TELEOP_REAL:-}" in
  "") [ -z "$CONF" ] && [ "$REC" = 0 ] || { echo "A remote session on the real arms needs TELEOP_REAL (scripts/teleop record <station>)."; return 2; }
      case "${TELEOP_PRACTICE:-}" in ""|*[!a-z_]*) echo "A remote session is a practice exercise: scripts/teleop practice <station> <exercise>"; return 2;; esac;;
  try|record) [ -n "$CONF" ] && [ "$REC" = "$([ "$TELEOP_REAL" = record ] && echo 1 || echo 0)" ] \
                || { echo "A remote session on the real arms: scripts/teleop try|record <station>"; return 2; }
              COPY_DEMOS=0;;   # the demos stay on the station; its server makes their videos and shows them
  *) echo "TELEOP_REAL must be try or record"; return 2;;
esac
REMOTE_PY=(python3 -u "$P/scripts/remote_session.py" --server "$TELEOP_SERVER" --key-file "$TELEOP_KEY_FILE")
lab_has_python() { return 0; }   # the server checks its own environment when it starts the program
lab_start() {
  if [ -n "${TELEOP_REAL:-}" ]; then   # asks, waits for the rig, then the server brings the arms up and starts the program
    "${REMOTE_PY[@]}" real "$N" "$TELEOP_REAL"; return; fi
  local why
  why=$("${REMOTE_PY[@]}" start "$N" "$TELEOP_PRACTICE" 2>&1) || { msg "The station's server did not start it: $why"; return 1; }
}
lab_follow() { exec "${REMOTE_PY[@]}" follow "$N"; }
lab_running() { "${REMOTE_PY[@]}" running "$N" 2> /dev/null; }
lab_enter() { "${REMOTE_PY[@]}" enter "$N"; }
lab_stop() { grep -q '^ENDING:' "$D/yam_$N.console.txt" 2> /dev/null || "${REMOTE_PY[@]}" stop "$N"; }
lab_end_lines() {   # the console comes here as it is written (lab_follow): its end is read here
  local i
  for i in $(seq 1 "$ENDWAIT"); do grep -q '^{"result"\|^COULD NOT LOWER' "$D/yam_$N.console.txt" 2> /dev/null && break; sleep 0.5; done
  grep '^Both arms are at rest\|^COULD NOT LOWER\|^demos:\|^{"result"' "$D/yam_$N.console.txt"
}
lab_tunnel() {   # (a real session: also the camera relay, for the headset's camera pictures)
  exec python3 -u "$P/scripts/station_tunnel.py" --server "$TELEOP_SERVER" --key-file "$TELEOP_KEY_FILE" \
    "$LINK_PORT:28766" "$VIEW_PORT:28767" $([ "$SCENE" = 1 ] && echo "$SCENE_PORT:28768") \
    $([ -n "${TELEOP_REAL:-}" ] && echo "${RELAY_LOCAL_PORT:-18091}:28090")
}
lab_confirm() { return 0; }   # the server wrote the confirmation the program gets (who asked, who confirmed at the rig)
lab_demos_line() { return 1; }   # the console is here (lab_follow): its demos line was read already
lab_videos() { msg "The station's server makes the videos now, on the station PC."; }
lab_clear_hint() { echo "ask the person at the arms to look at the $1 arm and clear it at the station PC"; }
TUNNEL_MARK="station_tunnel.py"
H="the station's server ($TELEOP_SERVER)"   # how the station is named in what is said
