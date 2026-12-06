#!/usr/bin/env bash
# C-03: run vlsi/r3/formal/run_r3_formal.sh once per mutation, in ztiot-vlsi:v9, offline, repo read-only.
#   nightly-formal.sh <outdir> <mutation>...      -> <outdir>/<m>.json  <m>.secs  <m>.logs.tgz
# FORMAL_JOBS=N runs N mutations at a time (default 1). The workflow sets 2 = the runner's vCPUs: each mutation is
# single-threaded, so two at once halve the wall time AND the billed minutes; more than the vCPU count would only
# slow each solver toward its 1200 s time-box.
# The sby time-box (1200 s per task, TIMEOUT recorded, never PASS) lives in run_r3_formal.sh and is not changed here.
# Judging is nightly_formal.py's job; this script never decides PASS/FAIL, so a crashed run is just a missing JSON.
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
out=$1; shift; mkdir -p "$out"
jobs_max=${FORMAL_JOBS:-1}

run_one() {
  local m=$1 c=nf-$1-$$
  SECONDS=0
  docker run --name "$c" --network none -v "$PWD:/repo:ro" ztiot-vlsi:v9 bash -c \
    "bash /repo/vlsi/r3/formal/run_r3_formal.sh /tmp/wd $m >/dev/null 2>&1
     cat /tmp/wd/formal_r3.json >&2
     cd /tmp/wd && tar czf /tmp/logs.tgz \$(ls *.log rc_* *.json sby_*/status sby_*/logfile.txt 2>/dev/null)" \
    > /dev/null 2> "$out/$m.json.tmp"
  docker cp "$c:/tmp/logs.tgz" "$out/$m.logs.tgz" 2>/dev/null; docker rm -f "$c" > /dev/null
  mv "$out/$m.json.tmp" "$out/$m.json"; echo "$SECONDS" > "$out/$m.secs"
  echo "[nightly-formal] $m: ${SECONDS}s"
}

for m in "$@"; do
  while [ "$(jobs -rp | wc -l)" -ge "$jobs_max" ]; do wait -n; done
  run_one "$m" &
done
wait
