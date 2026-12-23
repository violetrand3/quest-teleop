# Sourced by scripts/ops/yam_session.sh when TELEOP_REMOTE=1 (scripts/teleop practice from a PC without ssh access to
# the station, issue #89): the lab actions are done through the station's server with this PC's operator key, in place
# of ssh. The server starts the exercise itself, in the simulation only, with the station's own settings (issue #87);
# the session's data goes through its one port (scripts/station_tunnel.py, issue #85).
# Needs: TELEOP_SERVER (http://host:port/), TELEOP_KEY_FILE, TELEOP_PRACTICE (the exercise); N, CONF, REC, LINK_PORT,
# VIEW_PORT, SCENE, SCENE_PORT, D, ENDWAIT from yam_session.sh.
[ -z "$CONF" ] && [ "$REC" = 0 ] || { echo "A session from a PC without ssh access is a practice session in the simulation only."; return 2; }
[ -n "${TELEOP_SERVER:-}" ] && [ -s "${TELEOP_KEY_FILE:-}" ] || { echo "No station server or operator key for a remote session (scripts/teleop key <station>)."; return 2; }
case "${TELEOP_PRACTICE:-}" in ""|*[!a-z_]*) echo "A remote session is a practice exercise: scripts/teleop practice <station> <exercise>"; return 2;; esac
REMOTE_PY=(python3 -u "$P/scripts/remote_session.py" --server "$TELEOP_SERVER" --key-file "$TELEOP_KEY_FILE")
lab_has_python() { return 0; }   # the server checks its own environment when it starts the program
lab_start() {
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
lab_tunnel() {
  exec python3 -u "$P/scripts/station_tunnel.py" --server "$TELEOP_SERVER" --key-file "$TELEOP_KEY_FILE" \
    "$LINK_PORT:28766" "$VIEW_PORT:28767" $([ "$SCENE" = 1 ] && echo "$SCENE_PORT:28768")
}
TUNNEL_MARK="station_tunnel.py"
H="the station's server ($TELEOP_SERVER)"   # how the station is named in what is said
