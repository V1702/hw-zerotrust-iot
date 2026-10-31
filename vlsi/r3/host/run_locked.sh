#!/bin/bash
# Run one board command holding the board lock; the lock goes on any exit. From the repo root in Git Bash:
#   bash vlsi/r3/host/run_locked.sh <owner> <log> <command...>
set -u
OWNER=${1:?owner}
LOG=${2:?log}
shift 2
LOCK="${TEMP:-/tmp}/ztiot_board.lock"
WINPID=$(cat /proc/$$/winpid 2>/dev/null || echo $$)
# noclobber: create-if-absent is atomic, so two runs cannot both take the lock
if ! ( set -o noclobber; printf '{"pid": %s, "owner": "%s", "start_utc": "%s", "cmd": "%s"}\n' \
        "$WINPID" "$OWNER" "$(date -u +%FT%TZ)" "$*" > "$LOCK" ) 2>/dev/null; then
  echo "REFUSED: $LOCK exists"; cat "$LOCK"; exit 2
fi
trap 'rm -f "$LOCK"' EXIT
ZT_BOARD_LOCK_OWNER="$OWNER" PYTHONPATH=. "$@" > "$LOG" 2>&1
rc=$?
echo "exit $rc" >> "$LOG"
exit $rc
