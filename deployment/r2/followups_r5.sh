#!/usr/bin/env bash
# R2 follow-ups Round 5 (2026-10-16): the SCOPED re-run for items b, c, d, e of the
# "APPROVED WITH NOTES" brief -- only the affected tests + the full suite, at ONE SHA on a
# clean tree. Stamping, resumability and the Docker-down guard follow final_batch_r4.sh.
#   bash deployment/r2/followups_r5.sh <out-dir>
#  1  full suite (alone)
#  2  (b) CRL tests: A-R2-8 exact-set assertion + its 6 mutations; CRL stage; launcher
#  3  (d) ca_proof with the sibling token mounts (+ ca-init on an empty scratch volume);
#         CA volume listing: exactly one token dir, nothing else (no zt-session)
#  4  (c) live CRL, both copies; the scheduled renewal task run once for real
#  5  (e) formal at HEAD (vacuity covers), ALARM-zeroize mutation + its trace, vacuity mutation
#  6  (d) Docker-down guard mutation: Docker Desktop STOPPED -> final_batch_r4.sh must abort
#         at the guard (exit 75, nothing marked done); Docker restarted
#  7  validator (+ stale-JSON mutation), judge, store
set -euo pipefail
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$REPO"
OUT="$1"; mkdir -p "$OUT"
if [ -n "$(git status --porcelain --untracked-files=no)" ]; then echo "dirty tree: refusing" >&2; exit 3; fi
SHA=$(git rev-parse --short HEAD); FULL=$(git rev-parse HEAD)
export ZT_R1_GIT_SHA="$SHA" PYTHONUTF8=1 MSYS_NO_PATHCONV=1
T="$OUT/timeline.txt"
say() { echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] $*" | tee -a "$T"; }
if [ -f "$OUT/.sha" ] && [ "$(cat "$OUT/.sha")" != "$FULL" ]; then
  echo "out-dir was begun at $(cat "$OUT/.sha"), HEAD is $FULL: refusing to resume" >&2; exit 4; fi
echo "$FULL" > "$OUT/.sha"; mkdir -p "$OUT/.done"
[ -f "$OUT/.nonce" ] || python -c "import secrets; print(secrets.token_hex(16))" > "$OUT/.nonce"
NONCE=$(cat "$OUT/.nonce")
WOUT="$(cygpath -w "$OUT" 2>/dev/null || echo "$OUT")"
todo() { if [ -f "$OUT/.done/$1" ]; then say "skip $1 (done in an earlier invocation)"; return 1; fi; }
docker_guard() { local out; if ! out=$(docker info --format '{{.ServerVersion}}' 2>&1); then
    say "ABORT at docker guard ($1): docker daemon unreachable: $(echo "$out" | tr '\n' ' ' | cut -c1-200); step NOT marked done (re-run to resume)"
    exit 75; fi; }
stage_t0() { STAGE_T0=$(python -c "import time; print(time.time() - 1)"); }
begin() { docker_guard "begin"; rm -rf deployment/r1/out; mkdir -p deployment/r1/out; stage_t0; }
end_() { python -m deployment.r2.evidence stamp "$WOUT" --since "$STAGE_T0" --nonce "$NONCE"
         date -u +%Y-%m-%dT%H:%M:%SZ > "$OUT/.done/$1"; }
run() { local l="$1"; shift; local rc=0; "$@" || rc=$?; say "$l rc=$rc"; echo "$rc" > "$OUT/.rc_$l"
        case "$rc" in 75|125|127) say "ABORT: $l rc=$rc is an infrastructure failure; step NOT marked done (re-run to resume)"; exit 75;; esac
        [ "$rc" = 0 ] || docker_guard "$l rc=$rc"; }
say "START sha=$FULL nonce=$NONCE"
[ -f "$OUT/tree_at_start.txt" ] || git status --porcelain --untracked-files=no > "$OUT/tree_at_start.txt"

if todo 1; then begin
  say "1 full suite (alone)"
  run suite sh -c 'python -m pytest -q -p no:cacheprovider > "$0/suite.txt" 2>&1' "$OUT"
end_ 1; fi

if todo 2; then begin
  say "2 (b) CRL tests: A-R2-8 + mutations, CRL stage, launcher"
  run crl-tests sh -c 'python -m pytest -v -p no:cacheprovider -o addopts="" tests/security/test_pki_issuance.py tests/integration/test_reissue_crl_stage_real.py tests/integration/test_launcher.py > "$0/crl_tests.txt" 2>&1' "$OUT"
end_ 2; fi

if todo 3; then begin
  say "3 (d) ca_proof with sibling token mounts; CA volume listing"
  rm -f "$OUT/ca_proof.json"
  run ca-proof sh -c 'python -m deployment.ca.ca_proof --out "$1" --expect-key-file absent > "$2/ca_proof.log" 2>&1' _ "$WOUT" "$OUT"
  rm -rf "$OUT/ca_proof_work"
  docker run --rm -v ztiot-ca-token:/t:ro --entrypoint sh ztiot-r1:dev -c \
    'for e in /t/* /t/.[!.]*; do [ -e "$e" ] || continue; b=$(basename "$e"); if [ -f "$e/token.object" ]; then echo "token $b"; else echo "other $b"; fi; done' \
    > "$OUT/ca_volume_listing.txt"
  python -m deployment.r2.followups_r5_summary volume "$WOUT"
end_ 3; fi

if todo 4; then begin
  say "4 (c) live CRL both copies; scheduled renewal task run once for real"
  T0=$(python -c "import time; print(time.time())")
  N0=$(wc -l < logs/pki_lifecycle.log)
  run renewal-task sh -c 'powershell -NoProfile -Command "schtasks /Run /TN ZTIOT-PKI-Renewal" > "$0/renewal_task_run.txt" 2>&1' "$OUT"
  python -m deployment.r2.followups_r5_summary crl "$WOUT" "$T0" "$N0"
end_ 4; fi

if todo 5; then begin
  say "5 (e) formal: HEAD (vacuity covers) + ALARM-zeroize mutation (trace) + vacuity mutation"
  rm -rf "$OUT/formal_work" "$OUT"/formal_*results.json
  # --force-local + a POSIX path (see final_batch_r4.sh stage 8c)
  TW="$(cygpath -u "$OUT/formal_work" 2>/dev/null || echo "$OUT/formal_work")"
  for d in head mut vac; do mkdir -p "$TW/$d"; git archive HEAD vlsi/rtl vlsi/formal | tar --force-local -xf - -C "$TW/$d"; done
  python -m deployment.r2.followups_r5_summary mutate-zeroize "$OUT/formal_work/mut/vlsi/rtl/control/secure_fsm.sv"
  python -m deployment.r2.followups_r5_summary mutate-vacuity "$OUT/formal_work/vac/vlsi/formal/secure_fsm_props.sv"
  WF="$(cygpath -w "$OUT/formal_work" 2>/dev/null || echo "$OUT/formal_work")"
  fx() { docker run --rm -v "$WF\\$1:/work" -w /work/vlsi ztiot-vlsi:v9 bash formal/run_formal.sh > "$OUT/formal_$1.log" 2>&1; }
  run formal fx head
  run formal-mut fx mut
  run formal-vac-mut fx vac
  R="vlsi/reports"
  cp "$OUT/formal_work/head/$R/formal_results.json" "$OUT/formal_results.json"
  cp "$OUT/formal_work/mut/$R/formal_results.json" "$OUT/formal_mutation_results.json"
  cp "$OUT/formal_work/vac/$R/formal_results.json" "$OUT/formal_vacuity_mutation_results.json"
  cp "$OUT/formal_work/mut/$R/formal_work/security_props_p1/engine_0/trace.vcd" "$OUT/formal_mutation_p1_trace.vcd"
  cp "$OUT/formal_work/mut/$R/formal_work/security_props_p1/logfile.txt" "$OUT/formal_mutation_p1_logfile.txt"
  cp "$OUT/formal_work/head/$R/formal_work/security_props_cover/logfile.txt" "$OUT/formal_cover_logfile.txt"
  cp "$OUT/formal_work/head/$R/formal_work/security_props_cover4/logfile.txt" "$OUT/formal_cover4_logfile.txt"
  cp "$OUT/formal_work/vac/$R/formal_work/security_props_cover/logfile.txt" "$OUT/formal_vacuity_mutation_cover_logfile.txt"
  python -m deployment.r2.followups_r5_summary trace "$WOUT"
  rm -rf "$OUT/formal_work"
end_ 5; fi

if todo 6; then stage_t0
  say "6 (d) Docker-down guard mutation: stop Docker Desktop, run final_batch_r4.sh, expect abort at the guard"
  G="$OUT/guard_mutation_batch"; rm -rf "$G"
  docker desktop stop > "$OUT/docker_stop.txt" 2>&1 || true
  DI=0; docker info > "$OUT/docker_info_while_stopped.txt" 2>&1 || DI=$?
  GR=0; bash deployment/r2/final_batch_r4.sh "$G" > "$OUT/guard_mutation_stdout.txt" 2>&1 || GR=$?
  docker desktop start > "$OUT/docker_start.txt" 2>&1 || true
  for i in $(seq 1 60); do docker info > /dev/null 2>&1 && break; sleep 5; done
  python -m deployment.r2.followups_r5_summary guard "$WOUT" "$DI" "$GR"
  docker_guard "after restart"
end_ 6; fi

git status --porcelain --untracked-files=no > "$OUT/tree_at_end.txt"
say "7 evidence validator over EVERY JSON + stale-file mutation"
VAL=0; python -m deployment.r2.evidence validate "$WOUT" --nonce "$NONCE" > "$OUT/evidence_validation.log" 2>&1 || VAL=$?
MUT="$OUT/../$(basename "$OUT")_validator_mutation"; rm -rf "$MUT"; cp -r "$OUT" "$MUT"
cp results/r2_followups/8a8ae00_20261014T102654Z_raw/ca_proof.json "$MUT/stale_from_8a8ae00.json"
MV=0; python -m deployment.r2.evidence validate "$(cygpath -w "$MUT" 2>/dev/null || echo "$MUT")" --nonce "$NONCE" > "$OUT/evidence_validation_mutation.log" 2>&1 || MV=$?
rm -rf "$MUT"
say "validator rc=$VAL, mutation rc=$MV (must be 1)"
echo "{\"validator_rc\": $VAL, \"mutation_rc\": $MV}" > "$OUT/evidence_validation_rc.log"
run summary sh -c 'python -m deployment.r2.followups_r5_summary judge "$1" > "$2/summary.log" 2>&1' _ "$WOUT" "$OUT"
cat "$OUT/summary.log"
say "DONE"
