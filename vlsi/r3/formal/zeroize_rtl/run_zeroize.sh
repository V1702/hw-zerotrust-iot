#!/bin/bash
# Real-RTL zeroize evidence (no key-source cut). Run inside ztiot-vlsi:v9-r3 from the repo root:
#   bash vlsi/r3/formal/zeroize_rtl/run_zeroize.sh [cover]
# 1. RTL-SIM from reset, every variant under its property (test_kz.py = the formal checks line
#    for line), with the unmutated partner in the same bench.
# 2. FORMAL abc pdr (unbounded) on pre / fix / fix_mut. No timeout: a loaded host is slow, not
#    wrong. The mutants are NOT given to pdr: their counterexample is ~960 cycles deep and pdr
#    gave no verdict in ~3h25m (2026-10-20); the sim trace from reset is their FAIL witness.
# 3. "cover": the formal ALARM cover on fix (smtbmc, depth 1000), capped at ${COVER_CAP:-1800} s.
# Writes build/zeroize.json.
set -u
H=$(cd "$(dirname "$0")" && pwd); PKG=$H/../../../rtl; B=$H/build
rm -rf "$B"; python3 "$H/gen_variants.py" || exit 1
SIMS="pre:strict pre_mut:strict pre:relaxed pre_mut_relaxed:relaxed fix:strict fix:relaxed fix_mut:relaxed fix_mut_both:relaxed"
for vp in $SIMS; do
  v=${vp%%:*}; p=${vp##*:}; SECONDS=0
  make -C "$H/sim" V=$v PROP=$p > "$B/simlog_${v}_${p}.txt" 2>&1; echo "$v $p $? $SECONDS" >> "$B/sim_times.txt"
done
for v in pre fix fix_mut; do
  mkdir -p "$B/pdr_$v"; cd "$B/pdr_$v"
  sv2v --exclude=Assert -I "$PKG" -I "$B/$v" "$PKG/security_pkg.sv" "$B/$v/sha256_r3.sv" "$B/$v/hkdf_r3.sv" \
       "$B/$v/fsm_r3.sv" "$B/$v/kz_top.sv" > kz.v
  echo "$v $(grep -c 'assert.*sha_fz' kz.v)" >> "$B/asserts_in_v.txt"
  cp "$H/kz.sby" .; SECONDS=0; sby -f kz.sby > prove.log 2>&1; echo "$v $? $SECONDS" >> "$B/pdr_times.txt"
done
if [ "${1:-}" = cover ]; then
  mkdir -p "$B/cover"; cd "$B/cover"; cp "$B/pdr_fix/kz.v" .
  sed -e 's/mode prove/mode cover\ndepth 1000/' -e 's/abc pdr/smtbmc yices/' "$H/kz.sby" > kzc.sby
  SECONDS=0; timeout ${COVER_CAP:-1800} sby -f kzc.sby > cover.log 2>&1; echo "$? $SECONDS ${COVER_CAP:-1800}" > "$B/cover_time.txt"
fi
python3 "$H/collect.py" "$B"
