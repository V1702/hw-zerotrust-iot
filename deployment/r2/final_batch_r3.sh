#!/usr/bin/env bash
# R2 follow-ups Round 3, Step 7: the FINAL batch. ONE SHA, a CLEAN tree, nothing by hand,
# everything sequential (the suite and the latency bars are wall-clock). Output goes
# outside the repo ($1) until final_batch_r3_summary.py copies it into results/.
#   bash deployment/r2/final_batch_r3.sh <out-dir>
# RESUMABLE: each step leaves $OUT/.done/<step> when it ran to the end (whatever its rc --
# a mutation is meant to exit 1). Re-running with the SAME out-dir skips finished steps and
# re-runs the interrupted one from its start. It refuses an out-dir begun at another SHA,
# so the evidence is still one SHA on a clean tree.
set -u
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$REPO"
OUT="$1"; mkdir -p "$OUT"
if [ -n "$(git status --porcelain --untracked-files=no)" ]; then echo "dirty tree: refusing" >&2; exit 3; fi
SHA=$(git rev-parse --short HEAD)
export ZT_R1_GIT_SHA="$SHA" PYTHONUTF8=1 MSYS_NO_PATHCONV=1
T="$OUT/timeline.txt"
say() { echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] $*" | tee -a "$T"; }
FULL=$(git rev-parse HEAD)
if [ -f "$OUT/.sha" ] && [ "$(cat "$OUT/.sha")" != "$FULL" ]; then
  echo "out-dir was begun at $(cat "$OUT/.sha"), HEAD is $FULL: refusing to resume" >&2; exit 4; fi
echo "$FULL" > "$OUT/.sha"; mkdir -p "$OUT/.done"
todo() { if [ -f "$OUT/.done/$1" ]; then say "skip $1 (done in an earlier invocation)"; return 1; fi; }
done_() { date -u +%Y-%m-%dT%H:%M:%SZ > "$OUT/.done/$1"; }
WOUT="$(cygpath -w "$OUT" 2>/dev/null || echo "$OUT")"
WREPO="$(pwd -W 2>/dev/null || pwd)"
say "START sha=$FULL tracked_mods=$(git status --porcelain --untracked-files=no | wc -l)"
[ -f "$OUT/tree_at_start.txt" ] || git status --porcelain --untracked-files=no > "$OUT/tree_at_start.txt"

if todo 1; then
  say "1 full suite (alone)"
  python -m pytest -q -p no:cacheprovider > "$OUT/suite.txt" 2>&1; say "suite rc=$?"
done_ 1; fi

if todo 1b; then
  say "1b re-login under flood + its mutations (explicit)"
  python -m pytest -v -p no:cacheprovider -o addopts="" tests/unit/test_r2_relogin_flood.py > "$OUT/relogin_flood.txt" 2>&1; say "relogin rc=$?"
done_ 1b; fi

if todo 2; then
  say "2 shim validation (fix ON) + legacy dir-fdatasync mutation"
  for L in 0 1; do
    docker run --rm -e PLSHIM_LEGACY_DIR_FDATASYNC=$L -v "$WREPO":/repo:ro -v "$WOUT":/out ztiot-r1:dev \
      sh -c 'sh /repo/deployment/r2/powerloss/install_shim.sh && cd /tmp && python /repo/deployment/r2/powerloss/validate_shim.py' > "$OUT/shim_validation_legacy$L.log" 2>&1
    say "shim legacy=$L rc=$?"; mv "$OUT/powerloss_shim_validation.json" "$OUT/shim_validation_legacy$L.json"
  done
done_ 2; fi

if todo 3; then
  say "3 emulated power loss (SQLite included): count, ON, reconciliation OFF"
  rm -rf deployment/r1/out/powerloss
  python -m deployment.r2.run_powerloss_e2e count --sha "$SHA" > "$OUT/powerloss_count.log" 2>&1; say "count rc=$?"
  python -m deployment.r2.run_powerloss_e2e campaign --seed 20261013 --sha "$SHA" > "$OUT/powerloss_on.log" 2>&1; say "powerloss-on rc=$?"
  python -m deployment.r2.run_powerloss_e2e campaign --no-recovery --seed 20261013 --sha "$SHA" > "$OUT/powerloss_mut.log" 2>&1; say "powerloss-mut rc=$?"
  mkdir -p "$OUT/powerloss" && cp -r deployment/r1/out/powerloss/. "$OUT/powerloss/"
done_ 3; fi

if todo 4; then
  say "4 VM power loss (QEMU TCG): build at this SHA, validate, ON, reconciliation OFF"
  bash deployment/r2/vm/build_vm.sh > "$OUT/vm_build.log" 2>&1; say "vm-build rc=$?"
  mkdir -p "$OUT/vm"
  VM() { docker run --rm -v ztiot-vm-scratch:/vm -v "$WREPO:/repo:ro" -v "$WOUT/vm:/out" ztiot-vm-qemu:dev python /repo/deployment/r2/vm/run_vm_powerloss.py "$@"; }
  VM validate > "$OUT/vm_validate.log" 2>&1; say "vm-validate rc=$?"
  VM campaign --seed 20261013 --n 24 > "$OUT/vm_on.log" 2>&1; say "vm-on rc=$?"
  VM campaign --no-recovery --seed 20261013 --n 24 > "$OUT/vm_mut.log" 2>&1; say "vm-mut rc=$?"
done_ 4; fi

if todo 5; then
  say "5 SIGKILL crash window + recovery-disabled mutation"
  ZT_CRASH_OUT=crash_window_final.json python -m deployment.r2.run_crash_e2e > "$OUT/crash_final.log" 2>&1; say "crash rc=$?"
  cp deployment/r1/out/crash_window_final.json "$OUT/" 2>/dev/null
  ZT_CRASH_OUT=crash_window_mut_norecovery.json ZT_CRASH_NO_RECOVERY=1 python -m deployment.r2.run_crash_e2e > "$OUT/crash_mut.log" 2>&1; say "crash-mut rc=$?"
  cp deployment/r1/out/crash_window_mut_norecovery.json "$OUT/" 2>/dev/null
done_ 5; fi

for m in none auth rate hdr; do
  todo 6_flood_$m || continue
  say "6 nonce flood mutate=$m"
  ZT_FLOOD_MUTATE=$m ZT_FLOOD_OUT=flood_final_$m.json python -m deployment.r2.run_nonce_flood > "$OUT/flood_$m.log" 2>&1
  say "flood-$m rc=$?"; cp deployment/r1/out/flood_final_$m.json "$OUT/" 2>/dev/null
  done_ 6_flood_$m
done

if todo 7; then
  say "7 CRL via PKCS#11 (lab proof, all checks)"
  python -m deployment.r2.run_crl_hsm_proof > "$OUT/crl_hsm_proof.log" 2>&1; say "crlhsm rc=$?"
  cp deployment/r1/out/crl_hsm_proof.json "$OUT/" 2>/dev/null
done_ 7; fi

if todo 8; then
  say "8 CA key off disk: host proof (host broker, paired accept-good, June-CA + fail-closed mutations)"
  python -m deployment.ca.ca_proof --out "$WOUT" --expect-key-file absent > "$OUT/ca_proof.log" 2>&1; say "ca-proof rc=$?"
  rm -rf "$OUT/ca_proof_work"
done_ 8; fi

if todo 8b; then
  say "8b CA-mismatch mutation for each LAB broker family"
  python -m deployment.r2.broker_ca_mismatch --out "$WOUT" > "$OUT/broker_ca_mismatch.log" 2>&1; say "ca-mismatch rc=$?"
done_ 8b; fi

for i in 1 2 3; do
  todo 9_verify_r1_$i || continue
  say "9 verify_r1 run $i (REVOKED latency n>=200)"
  python verify_r1.py > "$OUT/verify_r1_$i.log" 2>&1; say "verify_r1-$i rc=$?"
  done_ 9_verify_r1_$i
done

git status --porcelain --untracked-files=no > "$OUT/tree_at_end.txt"
say "10 judge + store (append-only, SHA256SUMS)"
python -m deployment.r2.final_batch_r3_summary "$WOUT" > "$OUT/summary.log" 2>&1; say "summary rc=$?"
say "DONE"
