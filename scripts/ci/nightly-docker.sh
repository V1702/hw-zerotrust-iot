#!/usr/bin/env bash
# C-04: the SW-MEASURED stack checks on a GitHub runner, in the ztiot-r1:dev image (built by the workflow).
#   nightly-docker.sh <outdir> <replay_n>      -> <outdir>/<stage>.txt + the JSON nightly_docker.py judges
# Every CA, token and PIN here is TEST-GRADE: generated in this job, thrown away with the runner, never secret.
# This script never decides PASS/FAIL (a crashed stage is just a missing JSON); nightly_docker.py judge does.
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
out=$(realpath -m "$1"); n_replay=$2; mkdir -p "$out"
tmp=$(mktemp -d "${RUNNER_TEMP:-/tmp}/c04.XXXXXX")
export ZT_R1_GIT_SHA; ZT_R1_GIT_SHA=$(git rev-parse HEAD)
: "${ZT_CA_TOKEN_VOLUME:?set by the workflow}" "${ZT_SESSION_TOKEN_VOLUME:?set by the workflow}"
labout=deployment/r1/out

stage() {
  local name=$1; shift
  SECONDS=0
  "$@" > "$out/$name.txt" 2>&1
  local rc=$?
  echo "$name rc=$rc ${SECONDS}s" | tee -a "$out/stages.txt"
  # the artifact is the full record; the tail goes to the job log too, folded
  echo "::group::$name (last 60 lines)"; tail -n 60 "$out/$name.txt"; echo "::endgroup::"
}

# --- TEST-GRADE CA + SoftHSM tokens, the production layout (deployment/ca), on per-run volumes
# the PINs are masked on the runner's own stdout (a stage's output goes to a file)
so=$(openssl rand -hex 16); pin=$(openssl rand -hex 16); spin=$(openssl rand -hex 16); sso=$(openssl rand -hex 16)
pins=("$so" "$pin" "$spin" "$sso")
for p in "${pins[@]}"; do echo "::add-mask::$p"; done
ca_setup() (
  set -e
  (umask 077; printf 'HSM_PIN=%s\nZT_SESSION_HSM_PIN=%s\n' "$pin" "$spin" > "$tmp/ca.env")
  # ca.sh and its compose file read deployment/ca/ca.env; the file itself stays in $RUNNER_TEMP
  ln -sf "$tmp/ca.env" deployment/ca/ca.env
  docker volume create "$ZT_CA_TOKEN_VOLUME"
  docker volume create "$ZT_SESSION_TOKEN_VOLUME"
  python -m deployment.r1.pki_init certs
  mkdir -p "$tmp/import" config/mosquitto/certs
  mv certs/intermediate.key "$tmp/import/"
  cp certs/crl.pem config/mosquitto/certs/crl.pem
  ZT_CA_SO_PIN=$so bash deployment/ca/ca.sh init-token
  # the device-key token: the volume IS its token dir (mounted at tokens/zt-session by the CA compose file)
  SO=$sso PIN=$spin docker run --rm -e SO -e PIN -v "$ZT_SESSION_TOKEN_VOLUME:/vol" --entrypoint sh ztiot-r1:dev -c \
    'softhsm2-util --init-token --free --label ztiot-session --so-pin "$SO" --pin "$PIN" >/dev/null
     cp -a /var/lib/softhsm/tokens/*/. /vol/ && ls /vol'
  ZT_CA_IMPORT_DIR=$tmp/import bash deployment/ca/ca.sh import-once --key /import/intermediate.key
  rm -rf "$tmp/import"
  bash deployment/ca/ca.sh selftest
)

# --- the R2 lab drivers write their raw JSON under deployment/r1/out; copy what the judge reads
r2() {
  python - "$@" <<'PY'
import json, os, sys
from deployment.r2 import run_r2
run_id, n, cmd = int(sys.argv[1]), sys.argv[2], sys.argv[3:]
r = run_r2.run_main(run_id, sha=os.environ["ZT_R1_GIT_SHA"],
                    extra_env={"ZT_R2_REPLAY_N": n}, command=cmd or None)
print(r.get("log_tail", ""))
print(json.dumps({k: v for k, v in r.items() if k not in ("raw", "log_tail")}, default=str)[:4000])
PY
}

stage ca_setup ca_setup
stage launcher env ZT_CI=1 ZT_DOCKER_STACK=1 python -m pytest -q -rs -p no:cacheprovider \
  tests/integration/test_launcher.py --junitxml="$out/launcher.xml"
stage schr r2 1 "$n_replay"
cp "$labout/verify_r2_raw_1.json" "$out/schr_raw.json" 2>/dev/null
python - "$out" <<'PY'
import json, sys, pathlib
d = pathlib.Path(sys.argv[1]); raw = d / "schr_raw.json"
json.dump({"raw": json.loads(raw.read_text())} if raw.exists() else {"error": "no harness JSON"},
          open(d / "schr.json", "w"))
PY
stage schr_mutant r2 2 "$n_replay" python /repo/scripts/ci/nightly_docker.py fuzz-mutant
cp "$labout/ci_schr_mutant.json" "$out/schr_mutant.json" 2>/dev/null
stage crash env ZT_CRASH_RANDOM_RUNS=20 ZT_CRASH_OUT=crash_window_ci.json python -m deployment.r2.run_crash_e2e
cp "$labout/crash_window_ci.json" "$out/crash.json" 2>/dev/null
stage crash_mut env ZT_CRASH_RANDOM_RUNS=20 ZT_CRASH_OUT=crash_window_ci_mut.json ZT_CRASH_NO_RECOVERY=1 \
  python -m deployment.r2.run_crash_e2e
cp "$labout/crash_window_ci_mut.json" "$out/crash_mut.json" 2>/dev/null
stage powerloss_count python -m deployment.r2.run_powerloss_e2e count --sha "$ZT_R1_GIT_SHA"
stage powerloss_on python -m deployment.r2.run_powerloss_e2e campaign --post-only --seed 20261013 --n-post 34 \
  --sha "$ZT_R1_GIT_SHA"
# ruling 4: the mutant at a reduced N (5 post-ack points) to save ~10 runner-minutes
stage powerloss_mut python -m deployment.r2.run_powerloss_e2e campaign \
  --no-recovery --post-only --seed 20261013 --n-post 5 --sha "$ZT_R1_GIT_SHA"
cp "$labout/powerloss/campaign_recovery_on.json" "$out/powerloss_on.json" 2>/dev/null
cp "$labout/powerloss/campaign_mut_norecovery.json" "$out/powerloss_mut.json" 2>/dev/null
cp "$labout/powerloss/count.json" "$out/powerloss_count.json" 2>/dev/null

# nothing secret should be in the outputs, but scrub the PINs anyway before the artifact upload
for p in "${pins[@]}"; do grep -rlF "$p" "$out" | xargs -r sed -i "s/$p/<pin>/g"; done
docker volume rm -f "$ZT_CA_TOKEN_VOLUME" "$ZT_SESSION_TOKEN_VOLUME" > /dev/null
rm -rf "$tmp" deployment/ca/ca.env
exit 0
