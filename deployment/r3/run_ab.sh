#!/bin/bash
# R3 controlled-load A/B of the CRL deferral, exactly as pre-registered in
# config/r1_gate_plan.json: calibration (crl_defer=off, ascending loads, first load
# with BOTH runs p99 > 100 ms), then OFF ON OFF ON OFF ON at 1000 events, fresh
# containers, same load. Results: results/r3_ab/ (verify_r1 run files + logs).
REPO="$(cd "$(dirname "$0")/../.." && pwd)"; cd "$REPO" || exit 2
OUT=results/r3_ab; mkdir -p "$OUT"; LOG="$OUT/ab.log"
export ZT_R1_LOAD_COMPOSE="$REPO/deployment/r3/docker-compose.load.yml" ZT_R1_RESULT_PHASE=r3_ab
plan() { python -c "import json;d=json.load(open('config/r1_gate_plan.json'));print($1)"; }

one() {  # crl_defer load events tag -> prints the new run file
  export ZT_R1_CRL_DEFER=$1 ZT_R3_LOAD=$2 ZT_R1_LATENCY_RUNS=$3
  git checkout -q -- verify_r1_result.json      # tracked copy of the last run
  local before; before=$(ls "$OUT"/*Z.json 2>/dev/null | sort)
  echo "$(date -u +%FT%TZ) start $4 defer=$1 load=$2 events=$3" >> "$LOG"
  python verify_r1.py > "$OUT/$4.out" 2>&1
  local rc=$? new; new=$(comm -13 <(echo "$before") <(ls "$OUT"/*Z.json | sort) | tail -1)
  echo "$(date -u +%FT%TZ) end $4 rc=$rc file=$new" >> "$LOG"
  echo "$4 $1 $2 $new" >> "$OUT/manifest.txt"
  echo "$new"
}

p99_over() { python -c "import sys,json;sys.path.insert(0,'deployment/r3');import ab_report as A;s=A.summarise('$1');print(s);sys.exit(0 if s.get('p99',0)>100 else 1)" >> "$LOG"; }

if [ ! -f "$OUT/calibration.json" ]; then
  EV=$(plan "d['calibration']['calibration_events']"); chosen=""
  for L in $(plan "' '.join(map(str,d['calibration']['candidate_loads']))"); do
    f1=$(one off "$L" "$EV" "calib_L${L}_1"); f2=$(one off "$L" "$EV" "calib_L${L}_2")
    if p99_over "$f1" && p99_over "$f2"; then chosen=$L; break; fi
  done
  printf '{"chosen_load": %s, "runs": "manifest.txt calib_*"}\n' "${chosen:-null}" > "$OUT/calibration.json"
  [ -z "$chosen" ] && { echo "NO LOAD QUALIFIED: A/B not run" | tee -a "$LOG"; exit 4; }
fi
L=$(python -c "import json;print(json.load(open('$OUT/calibration.json'))['chosen_load'])")
[ "$L" = None ] && { echo "calibration found no load: A/B not run" | tee -a "$LOG"; exit 4; }
EV=$(plan "d['ab']['events_per_run']"); files=(); i=0
for m in $(plan "' '.join(d['ab']['order'])"); do
  i=$((i+1)); files+=("$(one "$m" "$L" "$EV" "ab${i}_$m")")
done
git checkout -q -- verify_r1_result.json
python deployment/r3/ab_report.py --decide "${files[@]}" | tee "$OUT/ab_report.jsonl"
