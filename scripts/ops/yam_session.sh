#!/usr/bin/env bash
# One bimanual YAM session: both Quest controllers -> two YAM arms on the lab host (scripts/yam_live.py).
#   yam_session.sh <name>                      SIMULATED arms, no hardware (scripts/teleop yam-sim)
#   yam_session.sh <name> <confirmation file>  the REAL arms: THEY MOVE (scripts/teleop yam-try, after its questions)
#   yam_session.sh <name> <confirmation file> rec    the same, recording demos (scripts/teleop yam-record)
# Ctrl-C ends it: the lab program lowers both arms to rest first. Enter acknowledges a latched hand problem.
set -u
P=$(cd "$(dirname "$(readlink -f "$0")")/../.." && pwd); . "$P/scripts/ops/settings.sh" || exit 2
ROBOT=YAM; ENDWAIT=120   # the robot's name in what is said; half-seconds to wait for the lab program's end
# The settings file just read sets the YAM's speed and scale: a NERO session takes the NERO's again (as scripts/teleop
# did for its questions; on 2026-12-07 a session confirmed at 15 cm/s ran at the YAM's 7.5; yam_live.py now also refuses
# to run at other values than the confirmed ones)
[ "${YAM_ROBOT:-yam}" = nero ] && { LAB_HOST=$NERO_LAB_HOST; LAB_DIR=${NERO_LAB_DIR:-nero-teleop}; YAM_HEADSET=${NERO_HEADSET:-web}; YAM_RECORD_CAMS=${NERO_RECORD_CAMS:-rs_color,left_wrist,right_wrist}
                                   YAM_SPEED=${NERO_SPEED:-7.5}; YAM_SCALE=${NERO_SCALE:-${YAM_SCALE:-0.667}}; ROBOT=NERO; ENDWAIT=300; }   # scripts/teleop nero-*: the NERO lab's PC; the cameras in the headset; what demos record
H=$LAB_HOST; D=${TELEOP_DATA_DIR:-$P/data/sessions}; R=$P/run; N=$1; CONF=${2:-}; REC=$([ "${3:-}" = rec ] && echo 1 || echo 0); L=$LAB_DIR/logs
YAM_RECORD_CAMS=${YAM_RECORD_CAMS:-rs_color}   # cameras saved with every demo (settings): rs_color, rs_depth, left_wrist, right_wrist, zed
. "$P/scripts/ops/lab_args.sh"; lab_args || exit 2   # KIND and ARMS (the same for a session the station's server starts)
# NERO_ARMS=right (issue #185): one arm only; what is said here says so
ONLY=""; BOTH="Both arms"; BOTHL="both arms"
[ "${YAM_ROBOT:-yam}" = nero ] && [ "${NERO_ARMS:-both}" = right ] && { ONLY=right; BOTH="The right arm"; BOTHL="the right arm"; KIND="$KIND, RIGHT ARM ONLY"; }
LAB_PY=${YAM_PYTHON:-/home/dev/yam/i2rt/.venv/bin/python}   # I2RT's environment on the lab host
LINK_PORT=18766; VIEW_PORT=18767                               # this PC; the lab program listens on 28766 / 28767
. "$P/scripts/ops/local_mode.sh"; local_ports                  # at the lab host itself: no SSH, no tunnels, the programs' own ports
# YAM_HEADSET=web: the cameras are shown IN the headset. Its browser opens a VR page served by this PC over the USB
# cable, and that page reads the controllers in place of the headset app (scripts/quest_web_source.py). app: as before.
case "${YAM_HEADSET:-app}" in app|web) ;; *) echo "YAM_HEADSET must be app or web (config/teleop_session.conf)"; exit 2;; esac
WEB=$([ "${YAM_HEADSET:-app}" = web ] && echo 1 || echo 0); WEB_PORT=${YAM_WEB_PORT:-8791}
# A NERO simulation with the headset page: the simulated cell drawn IN the headset (scripts/sim_scene.py): the lab
# program serves it on 28768, the tunnel brings it to this PC's 18768 and adb to the headset's (the page asks for it)
SCENE=0; SCENE_PORT=18768
[ "$WEB" = 1 ] && [ -z "$CONF" ] && [ "${YAM_ROBOT:-yam}" = nero ] && { SCENE=1; ARMS="$ARMS --scene-port 28768"; }
# Hand records sent to the lab host a second. The arm program steps 50 times a second; at 30 records some steps had
# no new hand position and each record was up to 33 ms old. The headset gives about 72.
CMD_HZ=${YAM_CMD_HZ:-60}; case "$CMD_HZ" in 30|50|60|72|90) ;; *) echo "YAM_CMD_HZ must be 30, 50, 60, 72 or 90 (config/teleop_session.conf)"; exit 2;; esac
export YAM_VIEW_BRIGHT=${YAM_VIEW_BRIGHT:-}
export YAM_SCENE_MEMORY=${YAM_SCENE_MEMORY:-0}   # read by the headset page's server (quest_web_source.py)
mkdir -p "$D" "$R"
SSHO=(-n -o BatchMode=yes -o ControlMaster=no -o ControlPath=none -o ConnectTimeout=10)
S=$(adb devices | tr -d '\r' | awk 'NR>1 && $2=="device"{print $1}'); [ "$(echo "$S" | grep -c .)" = 1 ] || { echo "need exactly one headset on adb"; exit 2; }
msg() { printf '[%s] %s\n' "$(date +%H:%M:%S)" "$1"; }
# What is done on the lab PC, one function each (over ssh; scripts/ops/remote_mode.sh does them through the station's
# server instead: a practice session from a PC without ssh access, issue #89). The ones run in the background exec their
# command, so the process id kept for them is the command's own (not at the lab host itself: there ssh is a function of
# scripts/ops/local_mode.sh, which cannot be exec'd, and runs as before).
bg_exec() { if [ "$(type -t "$1")" = file ]; then exec "$@"; else "$@"; fi; }
lab_has_python() { ssh "${SSHO[@]}" "$H" "test -x $LAB_PY"; }
lab_start() { ssh "${SSHO[@]}" "$H" "cd ~/$LAB_DIR && mkdir -p logs && (nohup setsid $LAB_PY -u scripts/yam_live.py $(lab_program_args) > logs/yam_$N.console.txt 2>&1 < /dev/null & echo \$! > logs/yam_pid_$N)"; }
# At the lab host itself the follower ends with the YAM program (--pid): there is no SSH connection whose end stops it.
lab_follow() { bg_exec ssh "${SSHO[@]}" "$H" "tail -n +1 $([ "$LOCAL" = 1 ] && echo "--pid=\$(cat ~/$L/yam_pid_$N 2>/dev/null || echo \$\$)") -F ~/$L/yam_$N.console.txt 2>/dev/null"; }
lab_running() { ssh "${SSHO[@]}" "$H" "ps -o args= -p \$(cat ~/$L/yam_pid_$N 2>/dev/null) 2>/dev/null | grep -q yam_live.py"; }
lab_enter() { ssh "${SSHO[@]}" "$H" "kill -USR1 \$(cat ~/$L/yam_pid_$N)"; }
lab_stop() { ssh "${SSHO[@]}" "$H" "grep -q '^ENDING:' ~/$L/yam_$N.console.txt || kill -INT \$(cat ~/$L/yam_pid_$N) 2>/dev/null"; }
lab_end_lines() { ssh "${SSHO[@]}" "$H" "for i in \$(seq 1 $ENDWAIT); do grep -q '^{\"result\"\|^COULD NOT LOWER' ~/$L/yam_$N.console.txt && break; sleep 0.5; done; grep '^Both arms are at rest\|^The right arm is at rest\|^COULD NOT LOWER\|^demos:\|^{\"result\"' ~/$L/yam_$N.console.txt"; }
# A terminal session (-tt, running "sleep infinity") and not -N: only then does ssh send each small message at once.
# Over -N it held every hand record back until the one before it was confirmed (TCP's Nagle rule on ssh's own
# connection): the arms got each command about 95 ms late, on top of the network (measured 2026-11-26: round trip
# 228 ms over -N, 136 ms over -tt, the network itself 133 ms; in every session since 2026-11-17).
lab_tunnel() { bg_exec ssh "${SSHO[@]:1}" -tt -o ExitOnForwardFailure=yes -o ServerAliveInterval=5 -o ServerAliveCountMax=3 \
  -L 127.0.0.1:$LINK_PORT:127.0.0.1:28766 -L 127.0.0.1:$VIEW_PORT:127.0.0.1:28767 $([ "$SCENE" = 1 ] && echo "-L 127.0.0.1:$SCENE_PORT:127.0.0.1:28768") "$H" "sleep infinity"; }
TUNNEL_MARK="-L 127.0.0.1:$LINK_PORT:"   # in the tunnel's command line: it is ours (stopped at the end)
lab_confirm() { scp -q "${SSHO[@]:1}" "$CONF" "$H:$L/confirm_$N.txt"; }   # the operator's confirmation, next to the program
lab_demos_line() { ssh "${SSHO[@]}" "$H" "grep -m1 '^demos:' ~/$L/yam_$N.console.txt"; }
lab_videos() { bash "$P/scripts/ops/episodes_videos.sh" "$N" >> "$D/yam_videos_$N.txt" 2>&1; }   # (it reaches the lab its own way)
lab_clear_hint() {   # <arm>: how a latched arm fault is cleared, after looking at the arm
  if [ "$LOCAL" = 1 ]; then echo "in another terminal on this PC: $NERO_TELE clear $1 && $NERO_TELE on $1"
  else echo "in another terminal on this PC: ssh $H '$NERO_TELE clear $1 && $NERO_TELE on $1'"; fi
}
[ "${TELEOP_REMOTE:-0}" = 1 ] && { . "$P/scripts/ops/remote_mode.sh" || exit 2; }
listening() {   # is something on this PC listening on 127.0.0.1:$1?  (ss on Linux; lsof where there is no ss: macOS)
  if command -v ss > /dev/null; then ss -ltn | grep -q "127.0.0.1:$1 "; else lsof -nP -iTCP:"$1" -sTCP:LISTEN 2> /dev/null | grep -q "127.0.0.1:$1 "; fi; }
for p in $LINK_PORT $VIEW_PORT $([ "$WEB" = 1 ] && echo $WEB_PORT) $([ "$SCENE" = 1 ] && echo $SCENE_PORT); do listening $p && { msg "Port $p on this PC is in use (another session?). Ending."; exit 2; }; done

BATT="$R/yam_battery_$N.txt"   # what the battery watch puts in front of the headset's status strip (empty: nothing)
LEVEL="$R/yam_level_$N.json"  # the headset's battery level at every reading (the strip on this PC's screen)
finish() {   # $1 = notstarted: the lab program exited at start-up, so there is nothing to lower
  # Exactly once, and only in this script's main process (the traps below make sure of it): a second stop signal
  # while the arms are held (lowering could not finish) would let them go (they drop).
  [ -e "$R/yam_finishing_$N" ] && return
  : > "$R/yam_finishing_$N"
  T=$(cat "$R/yam_power.pid" 2>/dev/null); ps -o args= -p "$T" 2>/dev/null | grep -q headset_power.py && kill "$T"; rm -f "$R/yam_power.pid" "$BATT" "$LEVEL"
  if [ "${1:-}" = notstarted ]; then
    T=$(cat "$R/yam_tx.pid" 2>/dev/null); kill -INT "$T" 2>/dev/null
    T=$(cat "$R/yam_tunnel.pid" 2>/dev/null); ps -o args= -p "$T" 2>/dev/null | grep -q -- "$TUNNEL_MARK" && kill "$T"
    lab_running \
      && msg "WARNING: the $ROBOT program is still running on $H; look at the arms" || msg "The $ROBOT program is not running; nothing was commanded."
    T=$(cat "$R/yam_tail.pid" 2>/dev/null); kill "$T" 2>/dev/null; adb -s "$S" shell am force-stop org.questxarm.reader > /dev/null 2>&1
    [ "$WEB" = 1 ] && adb -s "$S" reverse --remove tcp:$WEB_PORT > /dev/null 2>&1
    [ "$SCENE" = 1 ] && adb -s "$S" reverse --remove tcp:$SCENE_PORT > /dev/null 2>&1
    python3 "$P/scripts/headset_power.py" release --serial "$S"
    return
  fi
  msg "Lowering $BOTHL to rest and ending ..."
  # One stop signal, and none if the program is already ending by itself: a second one, while the arms are held
  # because lowering could not finish, lets them go (they drop). That stays the operator's decision (scripts/teleop stop).
  # Sent before the sender stops, so the lab program ends on the operator's stop, not on a lost connection.
  lab_stop
  T=$(cat "$R/yam_tx.pid" 2>/dev/null); kill -INT "$T" 2>/dev/null; for i in $(seq 1 40); do kill -0 "$T" 2>/dev/null || break; sleep 0.25; done
  sed -i "s/$S/[REDACTED]/g" "$D/yam_tx_$N.console.txt" 2>/dev/null
  T=$(cat "$R/yam_tunnel.pid" 2>/dev/null); ps -o args= -p "$T" 2>/dev/null | grep -q -- "$TUNNEL_MARK" && kill "$T"
  lab_end_lines > "$D/yam_end_$N.txt" 2>&1
  if [ -n "$ONLY" ] && grep -q '"parked_off": true' "$D/yam_end_$N.txt"; then msg "The right NERO arm is parked at rest and switched off; the left arm got no command (the lab's helper still runs)."
  elif grep -q '"parked_off": true' "$D/yam_end_$N.txt"; then msg "Both NERO arms are parked at rest and switched off (the lab's helper still runs: the next session switches them on and brings them to ready itself)."
  elif grep -q '"at_rest": true' "$D/yam_end_$N.txt" && [ "${YAM_ROBOT:-yam}" = nero ] && [ -n "$CONF" ]; then msg "$BOTH of the NERO $([ -n "$ONLY" ] && echo "is" || echo "are") back at ready and hold$([ -n "$ONLY" ] && echo "s") there (still on): park with tele.sh park $([ -n "$ONLY" ] && echo right || echo "left / right")."
  elif grep -q '"at_rest": true' "$D/yam_end_$N.txt"; then msg "Both arms are at rest and the program has ended."
  elif grep -q '^COULD NOT LOWER' "$D/yam_end_$N.txt" && [ "${YAM_ROBOT:-yam}" = nero ]; then
    msg "WARNING: $(grep -m1 '^COULD NOT LOWER' "$D/yam_end_$N.txt" | cut -c1-300)"
    msg "The NERO arms hold where they are (the lab's helper keeps them on). Look at them; park them with tele.sh park left / right."
  elif grep -q '^COULD NOT LOWER' "$D/yam_end_$N.txt"; then
    msg "WARNING: $(grep -m1 '^COULD NOT LOWER' "$D/yam_end_$N.txt" | cut -c1-300)"
    msg "The lab program is still running and holding the arms. Look at the arms; scripts/teleop stop lets them go (they drop), or use the e-stop."
  else msg "WARNING: the lab program did not confirm that the arms are at rest. Look at the arms; use the e-stop if they move."; fi
  T=$(cat "$R/yam_tail.pid" 2>/dev/null); kill "$T" 2>/dev/null
  adb -s "$S" shell am force-stop org.questxarm.reader > /dev/null 2>&1
  [ "$WEB" = 1 ] && adb -s "$S" reverse --remove tcp:$WEB_PORT > /dev/null 2>&1
  [ "$SCENE" = 1 ] && adb -s "$S" reverse --remove tcp:$SCENE_PORT > /dev/null 2>&1
  python3 "$P/scripts/headset_power.py" release --serial "$S"   # controller_wait.py or the app's start kept it awake (prox_close)
  if [ "$REC" = 1 ]; then
    msg "$(grep -m1 '^demos:' "$D/yam_end_$N.txt" 2>/dev/null || lab_demos_line)"
    if [ "${MAKE_VIDEOS:-1}" = 1 ]; then
      msg "Making the videos on $H$([ "${COPY_DEMOS:-0}" = 1 ] && echo " and copying the demos here") ..."
      if lab_videos; then
        [ "${COPY_DEMOS:-0}" = 1 ] && msg "Demos and videos on this PC: $P/data/episodes/$N/"
        demos_page
      else msg "The videos were not made; see $D/yam_videos_$N.txt"; fi
    fi
  fi
}

demos_page() {   # where this session's demos are watched and downloaded: its station's server (scripts/station_server.py)
  if [ "${TELEOP_REMOTE:-0}" = 1 ]; then msg "Watch and download the demos (signed in with your operator key): ${TELEOP_SERVER%/}/s/$N/"; return; fi
  local h=${H#*@} port=${TELEOP_STATION_PORT:-8800}
  [ "$LOCAL" = 1 ] && h=127.0.0.1
  if curl -s -m 4 -o /dev/null "http://$h:$port/api/status"; then msg "Watch and download the demos: http://$h:$port/s/$N/"
  else msg "Watch and download the demos: its page does not open from here; with  ssh -N -L 18800:127.0.0.1:$port $H  running: http://127.0.0.1:18800/s/$N/"; fi
  msg "On $H: ~/$LAB_DIR/episodes/$N/$([ -n "${OPERATOR_NAME:-}" ] && echo " (also in ~/$LAB_DIR/by_operator/$OPERATOR_NAME/)")"
}

msg "Starting the $ROBOT program on $H ($KIND) ..."
lab_has_python || { msg "$([ "$ROBOT" = NERO ] && echo "The NERO environment's Python" || echo "I2RT's Python") ($LAB_PY) is not on $H. Ending."; exit 2; }
if [ -n "$CONF" ]; then lab_confirm || { msg "cannot copy the confirmation to $H. Ending."; exit 2; }
  ARMS="$ARMS --human-confirmation \"\$(tr '\n\"' '  ' < logs/confirm_$N.txt)\""; fi
if [ "$REC" = 1 ]; then LAB_MSG=msg lab_record_args || exit 2; fi
lab_start || { msg "The $ROBOT program could not be started. Ending."; exit 2; }
: > "$D/yam_$N.console.txt"
lab_follow > "$D/yam_$N.console.txt" 2>/dev/null &
echo $! > "$R/yam_tail.pid"
for i in $(seq 1 120); do grep -q "Listening on\|Traceback\|^error" "$D/yam_$N.console.txt" 2>/dev/null && break; sleep 0.25; done
if ! grep -q "Listening on" "$D/yam_$N.console.txt"; then
  msg "NOT STARTED. The $ROBOT program says: $(grep -v 'INFO' "$D/yam_$N.console.txt" | grep '^[A-Za-z]*Error\|^error' | tail -1 | cut -c1-300)"
  finish notstarted; exit 3
fi
# Ctrl-C reaches every process of the session; only the main one ends it (a $(...) subshell just exits). During the
# loop below the trap only notes the stop and the loop runs the ending: a trap that runs while `read -t` waits is cut
# short by read's own timer, wherever it is (2026-11-18, twice: the ending stopped half way, the loop went on, and the
# tunnel and the console tail were left running; the lab program had lowered the arms to rest).
STOP=0; IN_LOOP=0
# Enter: the lab program is asked to acknowledge, and what it ANSWERS is said here (until 2026-12-07 this said
# "Acknowledged." at once, also when the program refused: a NERO arm the lab's helper had stopped stayed stopped)
NERO_TELE=${NERO_TELE:-"~/shamir-teleop/tele.sh"}   # the lab's arm commands on the NERO PC (~: its home there)
enter_pressed() {
  local before after i reply
  before=$(grep -c '^acknowledged:\|^not acknowledged:' "$D/yam_$N.console.txt" 2>/dev/null); before=${before:-0}
  lab_enter || { msg "Enter: the lab program could not be reached."; return; }
  for i in $(seq 1 12); do
    after=$(grep -c '^acknowledged:\|^not acknowledged:' "$D/yam_$N.console.txt" 2>/dev/null)
    [ "${after:-0}" -gt "$before" ] && break; sleep 0.25
  done
  reply=$(grep '^acknowledged:\|^not acknowledged:' "$D/yam_$N.console.txt" 2>/dev/null | tail -n +$((before + 1)) | tail -n 1)
  case "$reply" in
    "not acknowledged:"*)
      msg "NOT CLEARED: ${reply#not acknowledged: }" | cut -c1-400
      if [ "$ROBOT" = NERO ]; then
        for arm in left right; do
          printf '%s' "$reply" | grep -q "$arm arm:" && msg "  the $arm arm, after looking at it, $(lab_clear_hint $arm)   then Enter here again"
        done
      fi;;
    acknowledged:*) msg "Acknowledged: ${reply#acknowledged: }";;
    *) msg "Enter sent; the lab program has not answered yet (its next status line tells)";;
  esac
}
end_now() { trap "" INT TERM HUP PIPE; echo; msg "Ending the session." 2> /dev/null; finish 2> /dev/null; exit 130; }
on_stop() { [ "$BASHPID" = "$$" ] || exit 130; if [ "$IN_LOOP" = 1 ]; then STOP=1; else end_now; fi; }
trap on_stop INT TERM HUP PIPE
lab_tunnel > "$R/yam_tunnel.txt" 2>&1 < /dev/null &
echo $! > "$R/yam_tunnel.pid"; for i in $(seq 1 40); do listening $LINK_PORT && break; sleep 0.25; done
SRC=(--serial "$S"); STATUS="$R/yam_status_$N.txt"; echo "starting" > "$STATUS"
# NERO_PC_STRIP=on (settings): the headset's strip, big and full screen on this PC's screen, for an operator who works
# with the naked eye, the headset hung around the neck (scripts/pc_strip.py: it only reads this session's files and shows
# them; it commands nothing). The page is only served: whoever wants it opens it in their own browser (a bookmark).
# NERO_PC_STRIP_OPEN=on also opens its window here; that one stays open and finds the next session by itself.
if [ "$ROBOT" = NERO ] && [ "${NERO_PC_STRIP:-off}" = on ]; then
  STRIP_PORT=${NERO_PC_STRIP_PORT:-8795}
  STRIP_PROFILE="$R/pc_strip_browser"
  T=$(cat "$R/pc_strip.pid" 2>/dev/null); ps -o args= -p "$T" 2>/dev/null | grep -q pc_strip.py && kill "$T" && sleep 0.5
  python3 -u "$P/scripts/pc_strip.py" --name "$N" --robot "$ROBOT" --console "$D/yam_$N.console.txt" --battery "$BATT" \
    --src-log "$D/yam_src_$N.jsonl" --finishing "$R/yam_finishing_$N" --end "$D/yam_end_$N.txt" --port "$STRIP_PORT" \
    --level "$LEVEL" --browser-profile "$STRIP_PROFILE" \
    --size "${NERO_PC_STRIP_SIZE:-100}" --parent $$ > "$D/pc_strip_$N.txt" 2>&1 < /dev/null &
  echo $! > "$R/pc_strip.pid"
  if [ "${NERO_PC_STRIP_OPEN:-off}" != on ]; then :   # no window by itself (the operators asked, 2026-12-31)
  elif ! pgrep -f -- "--user-data-dir=$STRIP_PROFILE" > /dev/null && command -v brave-browser > /dev/null; then
    ( setsid brave-browser --user-data-dir="$STRIP_PROFILE" --no-first-run --no-default-browser-check --app="http://127.0.0.1:$STRIP_PORT/" --start-maximized > /dev/null 2>&1 < /dev/null & )
  elif ! command -v brave-browser > /dev/null && command -v firefox > /dev/null; then
    # no Brave (2026-12-30: uninstalled at the NERO PC, and the strip never showed): its own Firefox window, full screen,
    # once (it stays open between sessions and finds the next session by itself, as Brave's does); F11 leaves full screen
    FF_PROFILE="$R/pc_strip_firefox"; mkdir -p "$FF_PROFILE"
    pgrep -f -- "$FF_PROFILE" > /dev/null \
      || ( setsid firefox --profile "$FF_PROFILE" --no-remote --kiosk "http://127.0.0.1:$STRIP_PORT/" > /dev/null 2>&1 < /dev/null & )
  elif ! command -v brave-browser > /dev/null && command -v xdg-open > /dev/null; then  # neither: the usual browser, once
    ( setsid xdg-open "http://127.0.0.1:$STRIP_PORT/" > /dev/null 2>&1 < /dev/null & )
  fi
  msg "The strip, if you want it on this PC's screen: open http://127.0.0.1:$STRIP_PORT/ in the browser (F11 for full screen)"
fi
[ "$WEB" = 1 ] && SRC=(--source web --web-port "$WEB_PORT" --web-cams "http://127.0.0.1:${RELAY_LOCAL_PORT:-18091}" --web-views "${YAM_WEB_VIEWS:-}" --web-big "${YAM_WEB_BIG:-}" --web-stereo "${YAM_WEB_STEREO:-}" --web-depth "${YAM_WEB_DEPTH:-}" --web-status "$STATUS")
( cd "$P/scripts" && exec python3 -u quest_pose_stream_sender.py "${SRC[@]}" --port $LINK_PORT --max-rate $CMD_HZ --ack-timeout 8 --source-log "$D/yam_src_$N.jsonl" \
    --summary "$D/yam_tx_$N.summary.json" > "$D/yam_tx_$N.console.txt" 2>&1 ) &
echo $! > "$R/yam_tx.pid"; sleep 2
adb -s "$S" shell am force-stop org.questxarm.reader; sleep 1
if [ "$WEB" = 1 ]; then
  msg "Opening the headset's browser ..."
  adb -s "$S" reverse tcp:$WEB_PORT tcp:$WEB_PORT > /dev/null || { msg "The headset cannot reach this PC over USB (adb reverse). Ending."; finish; exit 3; }
  [ "$SCENE" = 1 ] && { adb -s "$S" reverse tcp:$SCENE_PORT tcp:$SCENE_PORT > /dev/null || msg "The headset cannot reach the simulated cell (adb reverse): it shows the cameras only."; }
  # the session's name in the address: the headset's browser otherwise brings back a tab left open by an earlier session,
  # with that session's copy of the page (2026-12-20: the practice ball, new in the page, never showed). In single
  # quotes: adb runs it through the headset's shell, where a bare & ends the command (the scene's part was cut off)
  URL="http://localhost:$WEB_PORT/?s=$N$([ "$SCENE" = 1 ] && echo "&scene=$SCENE_PORT")"
  adb -s "$S" shell am start -a android.intent.action.VIEW -d "'$URL'" com.oculus.browser > /dev/null 2>&1 \
    || adb -s "$S" shell am start -n com.oculus.vrshell/.MainActivity -d apk://com.oculus.browser -e uri "'$URL'" > /dev/null 2>&1
  msg "PUT THE HEADSET ON. Its browser shows \"Teleop headset view\" (if not: open the Browser and go to localhost:$WEB_PORT)."
  msg "Point a controller at \"Start (see the room)\" and press its trigger. The cameras then float in front of you."
else
  msg "Starting the headset app ..."
  adb -s "$S" shell am broadcast -a com.oculus.vrpowermanager.prox_close > /dev/null 2>&1   # keeps the headset awake while it is not worn
  adb -s "$S" shell am start -W -n org.questxarm.reader/com.rail.oculus.teleop.MainActivity > /dev/null 2>&1
fi
python3 -u "$P/scripts/controller_wait.py" "$D/yam_src_$N.jsonl" --need 2 --serial "$S" $([ "$WEB" = 1 ] && echo --web) || { msg "No controller. Ending."; finish; exit 3; }
sleep 4; lab_enter   # the app's start-up reference notices, once (as on the xArm)
msg "READY ($KIND). Cameras: http://127.0.0.1:${RELAY_LOCAL_PORT:-18091}/   3D view of what the arms are commanded to do: http://127.0.0.1:$VIEW_PORT/"
if [ -z "$CONF" ] && [ "$SCENE" = 1 ]; then  # simulation with the scene in the headset: the browser view is only for someone watching
  msg "SIMULATION: the simulated arms are in the headset. To watch from this PC too: http://127.0.0.1:$VIEW_PORT/"
elif [ -z "$CONF" ]; then  # simulation without it: the arms move only in that 3D view, so it opens by itself and is said plainly
  msg ""
  msg "  >>> SIMULATION: the arms move only in the 3D view:  http://127.0.0.1:$VIEW_PORT/  (opening it in your browser) <<<"
  msg ""
  command -v xdg-open > /dev/null && [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ] && ( setsid xdg-open "http://127.0.0.1:$VIEW_PORT/" > /dev/null 2>&1 < /dev/null & )
fi
msg "Each hand: hold the side grip (middle finger) to move its arm, release to stop; while the grip is held, the index trigger closes its gripper (as on the xArm)."
if [ -n "$ONLY" ]; then msg "RIGHT ARM ONLY: right controller -> right arm. The left arm gets no command; keep the left controller on: X+Y held on it (or Enter) acknowledges a stop, nothing else. Ctrl-C ends."
else msg "Left controller -> left arm, right controller -> right arm (switch the left controller on too). Ctrl-C ends; Enter acknowledges a latched problem."; fi
[ "$REC" = 1 ] && msg "Demos: right thumb A starts one and, pressed again, saves it; B discards the one in progress."
# Says here (and in front of the headset's strip) when its battery is low, and when it has stopped sending
: > "$BATT"; python3 -u "$P/scripts/headset_power.py" watch --serial "$S" --src-log "$D/yam_src_$N.jsonl" --strip "$BATT" --level-file "$LEVEL" $([ -n "$CONF" ] && echo --real) &
echo $! > "$R/yam_power.pid"
prev=""; seen_ep=0; stopped=0; TTY=0; { : < /dev/tty; } 2> /dev/null && TTY=1   # Enter is read only when there is a terminal
IN_LOOP=1
while true; do
  [ "$STOP" = 1 ] && end_now
  if grep -q '^ENDING:\|^{"result"' "$D/yam_$N.console.txt" 2>/dev/null; then
    msg "The $ROBOT program is ending by itself: $(sed -n 's/^ENDING: //p' "$D/yam_$N.console.txt" | head -1)"; finish; exit 0
  fi
  if [ "$TTY" = 1 ]; then
    IFS= read -r -t 0.5 _ < /dev/tty && [ "$STOP" = 0 ] && enter_pressed
    [ "$STOP" = 1 ] && end_now
  else sleep 0.5; fi
  # the lab program's status line names its robot (YAM or NERO): until 2026-12-07 only YAM lines were read, so a NERO
  # session's headset said "starting" all along and this terminal never showed its states, demos' countdown or STOPPED
  line=$(grep ' \(YAM\|NERO\) \(SIMULATION\|REAL ARMS\)' "$D/yam_$N.console.txt" | tail -n 1 | sed 's/^ *[0-9.]*s \(YAM\|NERO\) [^|]*| //')
  now=$(echo "$line" | sed 's/ \[[^]]*\]//g; s/ | ep=.*//')   # a line is shown when a hand's state changes, with its notes
  if [ "$REC" = 1 ]; then   # the recorder's own messages: started, SAVED, DISCARDED, NOT started
    eps=$(grep '^episode \|^EPISODE' "$D/yam_$N.console.txt"); k=$(printf '%s' "$eps" | grep -c .)
    [ "$k" -gt "$seen_ep" ] && { printf '%s\n' "$eps" | tail -n $((k - seen_ep)) | while IFS= read -r e; do msg "DEMO: $e"; done; seen_ep=$k; }
  fi
  [ -n "$now" ] && [ "$now" != "$prev" ] && { msg "  $line"; prev=$now; }
  [ "$WEB" = 1 ] && [ -n "$line" ] && printf '%s%s\n' "$(cat "$BATT" 2>/dev/null)" "$line" > "$STATUS.new" && mv "$STATUS.new" "$STATUS"   # shown in the headset
  # A latched stop: the hands' state says "fault" until Enter. Said once, plainly (the status line is long; on
  # 2026-11-19 the operator did not see "Enter clears it" at its end and kept pressing the grip).
  if printf '%s' "$now" | grep -q ' fault'; then
    [ "$stopped" = 0 ] && { msg "STOPPED: $BOTHL $([ -n "$ONLY" ] && echo "is" || echo "are") holding where $([ -n "$ONLY" ] && echo "it is" || echo "they are") (the reason is in [...] above). The grip does not restart $([ -n "$ONLY" ] && echo it || echo them)."
                            msg "         Look at the arms; when it is safe, press Enter here to continue."; stopped=1; }
  else stopped=0; fi
done
