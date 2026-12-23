# Sourced by scripts/teleop: ask_operator, who is recording. Kept apart so tests can run it
# (tests/test_teleop_cli.py). Needs $R (where the last name is kept), $LOCAL (1 at the station PC itself) and die.
ask_operator() {   # [practising] who is recording (or practising: their results are kept under the name, issue #45): their demos also appear in ~/LAB_DIR/by_operator/<name>/ on the lab host (Utsav,
  # 2026-12-18: the lab account is shared, so the PC alone cannot tell who recorded what). The default is the name
  # typed last on this PC (or OPERATOR in the settings): one Enter for whoever records here most. -> $OPERATOR_NAME
  # Not on the station PC itself (LOCAL=1): several people record there, so the name is typed each time (issue #28).
  local last i; last=$(cat "$R/operator_name" 2>/dev/null); last=${last:-${OPERATOR:-}}
  [ "$LOCAL" = 1 ] && last=""
  for i in 1 2 3; do
    [ -t 0 ] && { IFS= read -r -s -t 0.05 -N 10000 _typed_ahead 2>/dev/null || true; }
    if [ "${1:-}" = practising ]; then printf 'Who is practising? Your first name, so your results are kept under it%s: ' "${last:+ [Enter: $last]}"
    else printf 'Who is recording? Your first name, so your demos also go in your own folder%s: ' "${last:+ [Enter: $last]}"; fi
    IFS= read -r OPERATOR_NAME || OPERATOR_NAME=""
    OPERATOR_NAME=$(printf '%s' "${OPERATOR_NAME:-$last}" | tr '[:upper:]' '[:lower:]' | tr -c 'a-z0-9_-' '_' | sed 's/^_*//; s/_*$//' | cut -c1-32)
    [ -n "$OPERATOR_NAME" ] && { echo "$OPERATOR_NAME" > "$R/operator_name"; export OPERATOR_NAME; return 0; }
    echo "  A name, please (letters and digits)."
  done
  die "no name given; nothing was started"
}
