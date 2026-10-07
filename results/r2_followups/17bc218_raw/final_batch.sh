#!/usr/bin/env bash
# R2 follow-ups FINAL batch at ONE code SHA. Everything sequential (the suite has
# wall-clock tests; latency must not share the box with a lab). Output dir is
# outside the repo until the end.
set -u
REPO="/c/Users/rajan/Documents/PROJECTS/VLSI/Hardware Zero-Trust IoT with Side-Channel AI Defense"
cd "$REPO"
SHA=$(git rev-parse --short HEAD)
OUT="$1"
mkdir -p "$OUT"
export ZT_R1_GIT_SHA="$SHA" PYTHONUTF8=1
T="$OUT/timeline.txt"
say() { echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] $*" | tee -a "$T"; }
say "START sha=$(git rev-parse HEAD) tracked_mods=$(git status --porcelain --untracked-files=no | wc -l)"
git status --porcelain > "$OUT/tree_at_start.txt"

say "1 full suite (alone)"
python -m pytest -q -p no:cacheprovider > "$OUT/suite.txt" 2>&1; say "suite rc=$?"

say "2 shim validation"
MSYS_NO_PATHCONV=1 docker run --rm -v "$(pwd -W)":/repo:ro -v "$(pwd -W)/deployment/r1/out":/out ztiot-r1:dev \
  sh -c 'sh /repo/deployment/r2/powerloss/install_shim.sh && cd /tmp && python /repo/deployment/r2/powerloss/validate_shim.py' > "$OUT/shim_validation.log" 2>&1
say "shim rc=$?"; cp deployment/r1/out/powerloss_shim_validation.json "$OUT/"

say "3a power-loss count"
rm -rf deployment/r1/out/powerloss/count.json deployment/r1/out/powerloss/drive_* deployment/r1/out/powerloss/verify_* deployment/r1/out/powerloss/campaign_*
python -m deployment.r2.run_powerloss_e2e count --sha "$SHA" > "$OUT/powerloss_count.log" 2>&1; say "count rc=$?"
say "3b power-loss campaign, reconciliation ON"
python -m deployment.r2.run_powerloss_e2e campaign --sha "$SHA" > "$OUT/powerloss_on.log" 2>&1; say "powerloss-on rc=$?"
say "3c power-loss campaign, reconciliation DISABLED (mutation control)"
python -m deployment.r2.run_powerloss_e2e campaign --no-recovery --sha "$SHA" > "$OUT/powerloss_mut.log" 2>&1; say "powerloss-mut rc=$?"
mkdir -p "$OUT/powerloss" && cp -r deployment/r1/out/powerloss/. "$OUT/powerloss/"

say "4a SIGKILL window campaign"
ZT_CRASH_OUT=crash_window_final.json python -m deployment.r2.run_crash_e2e > "$OUT/crash_final.log" 2>&1; say "crash rc=$?"
cp deployment/r1/out/crash_window_final.json "$OUT/" 2>/dev/null
say "4b SIGKILL window campaign, recovery DISABLED (mutation control)"
ZT_CRASH_OUT=crash_window_mut_norecovery.json ZT_CRASH_NO_RECOVERY=1 python -m deployment.r2.run_crash_e2e > "$OUT/crash_mut.log" 2>&1; say "crash-mut rc=$?"
cp deployment/r1/out/crash_window_mut_norecovery.json "$OUT/" 2>/dev/null

for m in none auth rate hdr; do
  say "5 nonce flood mutate=$m"
  ZT_FLOOD_MUTATE=$m ZT_FLOOD_OUT=flood_final_$m.json python -m deployment.r2.run_nonce_flood > "$OUT/flood_$m.log" 2>&1
  say "flood-$m rc=$?"; cp deployment/r1/out/flood_final_$m.json "$OUT/" 2>/dev/null
done

say "6 CRL through SoftHSM proof"
python -m deployment.r2.run_crl_hsm_proof > "$OUT/crl_hsm_proof.log" 2>&1; say "crlhsm rc=$?"
cp deployment/r1/out/crl_hsm_proof.json "$OUT/" 2>/dev/null

for i in 1 2 3; do
  say "7 verify_r1 run $i (tree: $(git status --porcelain --untracked-files=no | wc -l) tracked mods)"
  python verify_r1.py > "$OUT/verify_r1_$i.log" 2>&1; say "verify_r1-$i rc=$?"
done
git status --porcelain > "$OUT/tree_at_end.txt"
say "DONE"
