#!/usr/bin/env bash
# R2 follow-ups Round 4: the FINAL batch. ONE SHA, a CLEAN tree, nothing by hand,
# everything sequential (the suite and the latency bars are wall-clock).
#   bash deployment/r2/final_batch_r4.sh <out-dir>
# Successor of final_batch_r3.sh (whose c0c81a8 run is INVALID: the crash stage wrote
# git_sha "unknown" and other stages wrote no SHA). EVIDENCE STAMPING:
#  * a batch_nonce is generated once per batch run ($OUT/.nonce);
#  * before each stage deployment/r1/out/ (and the stage's own dir in $OUT) is emptied;
#  * every copy is plain `cp` under `set -e` (a missing file aborts the batch);
#  * after each stage EVERY new JSON in $OUT passes through ONE helper
#    (deployment/r2/evidence.py stamp) that writes git_sha=HEAD, clean, batch_nonce
#    and refuses a file older than the stage or with a producer SHA != HEAD;
#  * at the end the validator checks EVERY JSON in $OUT (git_sha == HEAD and
#    batch_nonce == this run's) and a planted stale JSON must make it FAIL.
# RESUMABLE: $OUT/.done/<step>; re-running with the SAME out-dir skips finished steps
# and re-runs the interrupted one from its start. Refuses an out-dir begun at another SHA.
set -euo pipefail
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$REPO"
OUT="$1"; mkdir -p "$OUT"
if [ -n "$(git status --porcelain --untracked-files=no)" ]; then echo "dirty tree: refusing" >&2; exit 3; fi
SHA=$(git rev-parse --short HEAD)
FULL=$(git rev-parse HEAD)
export ZT_R1_GIT_SHA="$SHA" PYTHONUTF8=1 MSYS_NO_PATHCONV=1
T="$OUT/timeline.txt"
say() { echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] $*" | tee -a "$T"; }
if [ -f "$OUT/.sha" ] && [ "$(cat "$OUT/.sha")" != "$FULL" ]; then
  echo "out-dir was begun at $(cat "$OUT/.sha"), HEAD is $FULL: refusing to resume" >&2; exit 4; fi
echo "$FULL" > "$OUT/.sha"; mkdir -p "$OUT/.done"
[ -f "$OUT/.nonce" ] || python -c "import secrets; print(secrets.token_hex(16))" > "$OUT/.nonce"
NONCE=$(cat "$OUT/.nonce")
WOUT="$(cygpath -w "$OUT" 2>/dev/null || echo "$OUT")"
WREPO="$(pwd -W 2>/dev/null || pwd)"
todo() { if [ -f "$OUT/.done/$1" ]; then say "skip $1 (done in an earlier invocation)"; return 1; fi; }
# begin <step>: empty the shared producer dir, remember the stage start for the stamp
# DOCKER-DOWN GUARD (2026-10-16): the old guard keyed on rc 75/125/127 only and missed
# rc=1 "failed to connect to the docker API" (the abandoned c701707 batch). Now the
# daemon is probed before every stage AND after every non-zero rc; a failed probe is
# an infrastructure abort (exit 75, step NOT marked done), never a scored result.
docker_guard() { local out; if ! out=$(docker info --format '{{.ServerVersion}}' 2>&1); then
    say "ABORT at docker guard ($1): docker daemon unreachable: $(echo "$out" | tr '
' ' ' | cut -c1-200); step NOT marked done (re-run to resume)"
    exit 75; fi; }
begin() { docker_guard "begin"; rm -rf deployment/r1/out; mkdir -p deployment/r1/out; STAGE_T0=$(python -c "import time; print(time.time() - 1)"); }
# end <step>: stamp every new JSON (refuses stale / foreign-SHA files), then mark done
end_() { python -m deployment.r2.evidence stamp "$WOUT" --since "$STAGE_T0" --nonce "$NONCE"
         date -u +%Y-%m-%dT%H:%M:%SZ > "$OUT/.done/$1"; }
# run <label> <cmd...>: record rc without aborting (a mutation is MEANT to exit != 0)
# rc 75 (EX_TEMPFAIL, a runner saw the docker CLI fail), 125 or 127 (docker / a command
# could not start) is INFRASTRUCTURE, not a result: abort WITHOUT marking the step done,
# so re-running with the same out-dir redoes that step.
run() { local l="$1"; shift; local rc=0; "$@" || rc=$?; say "$l rc=$rc"; echo "$rc" > "$OUT/.rc_$l"
        case "$rc" in 75|125|127) say "ABORT: $l rc=$rc is an infrastructure failure; step NOT marked done (re-run to resume)"; exit 75;; esac
        [ "$rc" = 0 ] || docker_guard "$l rc=$rc"; }
say "START sha=$FULL nonce=$NONCE tracked_mods=$(git status --porcelain --untracked-files=no | wc -l)"
[ -f "$OUT/tree_at_start.txt" ] || git status --porcelain --untracked-files=no > "$OUT/tree_at_start.txt"

if todo 1; then begin
  say "1 full suite (alone)"
  run suite sh -c 'python -m pytest -q -p no:cacheprovider > "$0/suite.txt" 2>&1' "$OUT"
end_ 1; fi

if todo 1b; then begin
  say "1b re-login under flood + its mutations (explicit)"
  run relogin sh -c 'python -m pytest -v -p no:cacheprovider -o addopts="" tests/unit/test_r2_relogin_flood.py > "$0/relogin_flood.txt" 2>&1' "$OUT"
end_ 1b; fi

if todo 2; then begin
  say "2 shim validation (fix ON) + legacy dir-fdatasync mutation"
  for L in 0 1; do
    rm -f "$OUT/powerloss_shim_validation.json" "$OUT/shim_validation_legacy$L.json"
    run "shim-legacy$L" sh -c 'docker run --rm -e PLSHIM_LEGACY_DIR_FDATASYNC=$1 -v "$2":/repo:ro -v "$3":/out ztiot-r1:dev \
      sh -c "sh /repo/deployment/r2/powerloss/install_shim.sh && cd /tmp && python /repo/deployment/r2/powerloss/validate_shim.py" > "$4/shim_validation_legacy$1.log" 2>&1' _ "$L" "$WREPO" "$WOUT" "$OUT"
    mv "$OUT/powerloss_shim_validation.json" "$OUT/shim_validation_legacy$L.json"
  done
end_ 2; fi

if todo 3; then begin
  say "3 emulated power loss (SQLite incl.): count, ON (pre-ack + >=30 acked-then-crash), reconciliation OFF"
  rm -rf "$OUT/powerloss"
  run powerloss-count sh -c 'python -m deployment.r2.run_powerloss_e2e count --sha "$1" > "$2/powerloss_count.log" 2>&1' _ "$SHA" "$OUT"
  run powerloss-on sh -c 'python -m deployment.r2.run_powerloss_e2e campaign --seed 20261013 --n 40 --n-post 34 --sha "$1" > "$2/powerloss_on.log" 2>&1' _ "$SHA" "$OUT"
  run powerloss-mut sh -c 'python -m deployment.r2.run_powerloss_e2e campaign --no-recovery --seed 20261013 --n 40 --n-post 34 --sha "$1" > "$2/powerloss_mut.log" 2>&1' _ "$SHA" "$OUT"
  mkdir -p "$OUT/powerloss"; cp -r deployment/r1/out/powerloss/. "$OUT/powerloss/"
end_ 3; fi

# Stage 4 is FOUR resumable steps (the VM stage is ~5 h): a stop loses at most the step
# in progress. Each step deletes only its OWN outputs; earlier steps' files are already
# stamped and are skipped by the stamper. vm_count.json belongs to 4_on (4_mut reuses it).
VM() { docker run --rm -v ztiot-vm-scratch:/vm -v "$WREPO:/repo:ro" -v "$WOUT/vm:/out" ztiot-vm-qemu:dev python /repo/deployment/r2/vm/run_vm_powerloss.py "$@"; }
if todo 4_build; then begin
  say "4 VM power loss (QEMU TCG): build guest at this SHA"
  rm -rf "$OUT/vm"; mkdir -p "$OUT/vm"
  run vm-build sh -c 'bash deployment/r2/vm/build_vm.sh > "$0/vm_build.log" 2>&1' "$OUT"
end_ 4_build; fi
if todo 4_validate; then begin
  say "4 VM validate (unsynced lost / synced survives)"
  rm -f "$OUT/vm/vm_validate.json"; mkdir -p "$OUT/vm"
  vm_validate() { VM validate > "$OUT/vm_validate.log" 2>&1; }
  run vm-validate vm_validate
end_ 4_validate; fi
if todo 4_on; then begin
  say "4 VM ON (pre-ack + >=30 acked-then-crash)"
  rm -f "$OUT/vm/vm_count.json" "$OUT/vm/vm_campaign_recovery_on.json"; mkdir -p "$OUT/vm"
  vm_on() { VM campaign --seed 20261013 --n 24 --n-post 34 > "$OUT/vm_on.log" 2>&1; }
  run vm-on vm_on
end_ 4_on; fi
if todo 4_mut; then begin
  say "4 VM reconciliation OFF (post-ack)"
  rm -f "$OUT/vm/vm_campaign_mut_norecovery.json"
  vm_mut() { VM campaign --no-recovery --post-only --seed 20261013 --n-post 34 > "$OUT/vm_mut.log" 2>&1; }
  run vm-mut vm_mut
end_ 4_mut; fi

if todo 5; then begin
  say "5 SIGKILL crash window + recovery-disabled mutation"
  run crash sh -c 'ZT_CRASH_OUT=crash_window_final.json python -m deployment.r2.run_crash_e2e > "$0/crash_final.log" 2>&1' "$OUT"
  cp deployment/r1/out/crash_window_final.json "$OUT/"
  run crash-mut sh -c 'ZT_CRASH_OUT=crash_window_mut_norecovery.json ZT_CRASH_NO_RECOVERY=1 python -m deployment.r2.run_crash_e2e > "$0/crash_mut.log" 2>&1' "$OUT"
  cp deployment/r1/out/crash_window_mut_norecovery.json "$OUT/"
end_ 5; fi

for m in none auth rate hdr; do
  todo 6_flood_$m || continue
  begin
  say "6 nonce flood mutate=$m"
  run "flood-$m" sh -c 'ZT_FLOOD_MUTATE=$1 ZT_FLOOD_OUT=flood_final_$1.json python -m deployment.r2.run_nonce_flood > "$2/flood_$1.log" 2>&1' _ "$m" "$OUT"
  cp "deployment/r1/out/flood_final_$m.json" "$OUT/"
  end_ 6_flood_$m
done

if todo 7; then begin
  say "7 CRL via PKCS#11 (lab proof, all checks)"
  run crlhsm sh -c 'python -m deployment.r2.run_crl_hsm_proof > "$0/crl_hsm_proof.log" 2>&1' "$OUT"
  cp deployment/r1/out/crl_hsm_proof.json "$OUT/"
end_ 7; fi

if todo 8; then begin
  say "8 CA key off disk: host proof (host broker, paired accept-good, June-CA + fail-closed mutations)"
  rm -f "$OUT/ca_proof.json"
  run ca-proof sh -c 'python -m deployment.ca.ca_proof --out "$1" --expect-key-file absent > "$2/ca_proof.log" 2>&1' _ "$WOUT" "$OUT"
  rm -rf "$OUT/ca_proof_work"
end_ 8; fi

if todo 8b; then begin
  say "8b CA-mismatch mutation for each LAB broker family"
  rm -f "$OUT/broker_ca_mismatch.json"
  run ca-mismatch sh -c 'python -m deployment.r2.broker_ca_mismatch --out "$1" > "$2/broker_ca_mismatch.log" 2>&1' _ "$WOUT" "$OUT"
  rm -rf "$OUT/broker_ca_mismatch_work"
end_ 8b; fi

if todo 8c; then begin
  say "8c formal properties P1-P5 in ztiot-vlsi:v9 (sv2v + sby + yosys) on git archive HEAD, + ALARM-zeroize mutation"
  rm -rf "$OUT/formal_work" "$OUT/formal_results.json" "$OUT/formal_mutation_results.json"
  mkdir -p "$OUT/formal_work/head" "$OUT/formal_work/mut"
  # --force-local + a POSIX path: with MSYS_NO_PATHCONV a "C:..." path made tar read "C:" as
  # a remote host (the 6bc8841 batch needed TAR_OPTIONS=--force-local by hand).
  TW="$(cygpath -u "$OUT/formal_work" 2>/dev/null || echo "$OUT/formal_work")"
  git archive HEAD vlsi/rtl vlsi/formal | tar --force-local -xf - -C "$TW/head"
  git archive HEAD vlsi/rtl vlsi/formal | tar --force-local -xf - -C "$TW/mut"
  F=$OUT/formal_work/mut/vlsi/rtl/control/secure_fsm.sv
  python - "$F" <<'PY'
import sys, re
p = sys.argv[1]; s = open(p).read()
i = s.index("CTRL_ALARM: begin")
j = s.index("device_key            <= '0;", i)
s = s[:j] + "device_key            <= device_key;  // MUTATION: ALARM zeroize removed" + s[j + len("device_key            <= '0;"):]
open(p, "w").write(s)
PY
  WF="$(cygpath -w "$OUT/formal_work" 2>/dev/null || echo "$OUT/formal_work")"
  fh() { docker run --rm -v "$WF\head:/work" -w /work/vlsi ztiot-vlsi:v9 bash formal/run_formal.sh > "$OUT/formal.log" 2>&1; }
  fm() { docker run --rm -v "$WF\mut:/work" -w /work/vlsi ztiot-vlsi:v9 bash formal/run_formal.sh > "$OUT/formal_mutation.log" 2>&1; }
  run formal fh
  run formal-mut fm
  cp "$OUT/formal_work/head/vlsi/reports/formal_results.json" "$OUT/formal_results.json"
  cp "$OUT/formal_work/mut/vlsi/reports/formal_results.json" "$OUT/formal_mutation_results.json"
  # the counterexample (needs yices in ztiot-vlsi:v9, added 2026-10-16)
  cp "$OUT/formal_work/mut/vlsi/reports/formal_work/security_props_p1/engine_0/trace.vcd" "$OUT/formal_mutation_p1_trace.vcd"
  rm -rf "$OUT/formal_work"
end_ 8c; fi

for i in 1 2 3; do
  todo 9_verify_r1_$i || continue
  begin
  say "9 verify_r1 run $i (REVOKED latency n>=200, app-layer accept-good)"
  run "verify_r1-$i" sh -c 'python verify_r1.py > "$0/verify_r1_$1.log" 2>&1' "$OUT" "$i"
  NEW=$(python - "$SHA" "$STAGE_T0" <<'EOF'
import sys, pathlib
sha, t0 = sys.argv[1], float(sys.argv[2])
c = [p for p in pathlib.Path("results/r1").glob(f"{sha}_*.json") if p.stat().st_mtime >= t0]
if len(c) != 1:
    sys.exit(f"verify_r1 wrote {len(c)} result files at {sha} in this stage")
print(c[0])
EOF
)
  cp "$NEW" "$OUT/verify_r1_$i.json"
  end_ 9_verify_r1_$i
done

git status --porcelain --untracked-files=no > "$OUT/tree_at_end.txt"
say "10 evidence validator over EVERY JSON in the raw dir + its stale-file mutation"
VAL=0; python -m deployment.r2.evidence validate "$WOUT" --nonce "$NONCE" > "$OUT/evidence_validation.log" 2>&1 || VAL=$?
say "validator rc=$VAL"
MUT="$OUT/../$(basename "$OUT")_validator_mutation"; rm -rf "$MUT"; cp -r "$OUT" "$MUT"
STALE=$(ls results/r2_followups/8a8ae00_20261014T102654Z_raw/ca_proof.json)
cp "$STALE" "$MUT/stale_from_8a8ae00.json"
MV=0; python -m deployment.r2.evidence validate "$(cygpath -w "$MUT" 2>/dev/null || echo "$MUT")" --nonce "$NONCE" > "$OUT/evidence_validation_mutation.log" 2>&1 || MV=$?
say "validator mutation (stale JSON from 8a8ae00 planted) rc=$MV (must be 1)"
rm -rf "$MUT"
echo "{\"validator_rc\": $VAL, \"mutation_rc\": $MV}" > "$OUT/evidence_validation_rc.log"

say "11 judge + store (append-only, SHA256SUMS)"
run summary sh -c 'python -m deployment.r2.final_batch_r4_summary "$1" > "$2/summary.log" 2>&1' _ "$WOUT" "$OUT"
say "DONE"
