#!/usr/bin/env bash
# The station server (scripts/station_server.py) as a service of the lab account on a station's PC: it starts at boot,
# restarts if it stops (Restart=always: also after a clean stop of the program; a session start and
# scripts/teleop check start it again if systemd itself stopped it, issue #51), and runs at low priority (it must
# never slow down a session's recording).
#   station_service.sh install <station> <installed copy>   e.g. install nero-lab ~/nero-teleop  (run ON the station PC)
#   station_service.sh status | stop | remove
# The server program is the one next to this script. Starting at boot without anyone logged in needs "linger" for the
# lab account (loginctl show-user $USER -p Linger; an administrator turns it on with loginctl enable-linger <user>).
set -eu
U=teleop-station.service; F=~/.config/systemd/user/$U
S=$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)/station_server.py
case "${1:-}" in
  install)
    [ $# = 3 ] || { echo "usage: $0 install <station> <installed copy>"; exit 2; }
    d=$(cd "$3" && pwd) || { echo "$3 is not a folder"; exit 2; }
    [ -f "$S" ] || { echo "$S is missing"; exit 2; }
    py=$(command -v python3) || { echo "python3 is not installed here"; exit 2; }
    mkdir -p "$(dirname "$F")"
    cat > "$F" <<UNIT
[Unit]
Description=Teleop station server: $2 (its state, and the recorded demos to watch and download)
After=network-online.target

[Service]
ExecStart=$py -u $S --station $2 --dir $d
Restart=always
RestartSec=10
Nice=10
IOSchedulingClass=idle

[Install]
WantedBy=default.target
UNIT
    systemctl --user daemon-reload
    systemctl --user enable "$U" > /dev/null 2>&1
    systemctl --user restart "$U"
    sleep 2
    systemctl --user --no-pager status "$U" | sed -n '1,3p'
    [ "$(loginctl show-user "$(id -un)" -p Linger --value 2>/dev/null)" = yes ] \
      || echo "NOTE: linger is off for $(id -un): the server starts only when this account logs in (loginctl enable-linger $(id -un))";;
  status) systemctl --user --no-pager status "$U"; journalctl --user -u "$U" -n 15 --no-pager;;
  stop) systemctl --user stop "$U";;
  remove) systemctl --user disable --now "$U" 2> /dev/null || true; rm -f "$F"; systemctl --user daemon-reload; echo "removed";;
  *) echo "usage: $0 install <station> <installed copy> | status | stop | remove"; exit 2;;
esac
