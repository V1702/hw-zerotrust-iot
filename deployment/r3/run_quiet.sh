#!/bin/bash
# R3 step 3: verify_r1 then verify_r2 --runs 1, three times, each behind the strict quiet gate,
# each with a per-second CPU log. QG_ADVISORY=1 (user decision 2026-10-19, pre-gate retired):
# the pre-gate and forbidden processes are recorded, not enforced. Stops at the first gate abort (exit 3). Output: $OUT.
REPO="$(cd "$(dirname "$0")/../.." && pwd)"; cd "$REPO" || exit 2
OUT="${OUT:-scratch/r3_quiet}"; mkdir -p "$OUT"; MAN="$OUT/manifest.txt"; : > "$MAN"
PS="powershell -NoProfile -ExecutionPolicy Bypass -File deployment/r3/quiet_host.ps1"
for i in 1 2 3; do
  for v in r1 r2; do
    tag="run${i}_$v"
    $PS pre "$OUT/${tag}_pre.csv" | tee -a "$OUT/gate.log"
    if [ "${PIPESTATUS[0]}" -ne 0 ] && [ -z "$QG_ADVISORY" ]; then echo "ABORT before $tag: quiet gate" | tee -a "$OUT/gate.log"; exit 3; fi
    rm -f "$OUT/stop"; $PS log "$OUT/${tag}_cpu.csv" "$OUT/stop" & lg=$!
    before=$(ls results/$v/*.json 2>/dev/null | sort)
    if [ $v = r1 ]; then python verify_r1.py > "$OUT/$tag.out" 2>&1; else python verify_r2.py --runs 1 > "$OUT/$tag.out" 2>&1; fi
    echo "$tag rc=$?" | tee -a "$OUT/gate.log"
    touch "$OUT/stop"; wait $lg
    res=$(comm -13 <(echo "$before") <(ls results/$v/*.json | sort) | tail -1)
    echo "$v $res $OUT/${tag}_cpu.csv" >> "$MAN"
  done
done
python deployment/r3/quiet_report.py "$MAN" | tee "$OUT/report.jsonl"
