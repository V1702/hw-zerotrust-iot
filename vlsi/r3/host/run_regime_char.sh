#!/bin/bash
# R3 Phase A regime characterisation (config/r3_regime_char.json). Holds the board lock for the run
# and removes it on exit (any exit). Run from the repo root in Git Bash:
#   bash vlsi/r3/host/run_regime_char.sh <owner> <log>
set -u
OWNER=${1:?owner}
LOG=${2:?log}
LOCK="${TEMP:-/tmp}/ztiot_board.lock"
WINPID=$(cat /proc/$$/winpid 2>/dev/null || echo $$)
# noclobber: create-if-absent is atomic, so two runs cannot both take the lock
if ! ( set -o noclobber; printf '{"pid": %s, "owner": "%s", "start_utc": "%s", "check": "r3_regime_char"}\n' \
        "$WINPID" "$OWNER" "$(date -u +%FT%TZ)" > "$LOCK" ) 2>/dev/null; then
  echo "REFUSED: $LOCK exists"; cat "$LOCK"; exit 2
fi
trap 'rm -f "$LOCK"' EXIT
ZT_BOARD_LOCK_OWNER="$OWNER" PYTHONPATH=. python -u -m vlsi.r3.host.regime_char run > "$LOG" 2>&1
rc=$?
echo "exit $rc" >> "$LOG"
exit $rc
