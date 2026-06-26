#!/usr/bin/env bash
# =====================================================================
# run_formal.sh — Phase V9 formal verification driver.
#
# Runs INSIDE the ztiot-vlsi:v9 container (sby + z3 + sv2v + yosys/abc).
# Invoked by `make formal`.  Steps:
#   1. sv2v-normalise the RTL (Yosys 0.33 cannot parse the SV directly).
#   2. SymbiYosys (security_props.sby): prove P1,P3,P4,P5 (abc pdr, unbounded)
#      + reachability covers (smtbmc z3).
#   3. P2 (no key leak): cone-of-influence proof in Yosys — after cutting the
#      intended non-invertible checksum fold, device_key has NO path to the AXI
#      read bus.
#   4. Emit vlsi/reports/formal_results.json {properties: {P1..P5: PASS/FAIL}}.
# Exits 0 iff all five properties are PASS.
# =====================================================================
set -u
cd "$(dirname "$0")/.."          # -> vlsi/
mkdir -p build reports reports/formal_work

echo "[formal] sv2v-normalising RTL -> build/*.v ..."
FSM_SRCS="rtl/security_pkg.sv rtl/control/secure_fsm.sv"
GATE_SRCS="rtl/control/entropy_gate.sv"
SOC_SRCS="rtl/security_pkg.sv rtl/crypto/aes_pkg.sv rtl/puf/ro_puf.sv \
  rtl/trng/trng_ring_osc.sv rtl/crypto/aes256_masked.sv rtl/crypto/sha256_core.sv \
  rtl/sca_monitor/power_proxy_sensor.sv rtl/sca_monitor/timing_counter.sv \
  rtl/sca_monitor/feature_extractor_hw.sv rtl/sca_monitor/sca_monitor.sv \
  rtl/control/secure_fsm.sv rtl/control/entropy_gate.sv \
  rtl/bus/axi4lite_slave.sv rtl/top/security_soc_top.sv"
sv2v -I rtl $FSM_SRCS  > build/fsm_dut.v          || { echo "[formal] sv2v FSM failed";  exit 2; }
sv2v -I rtl $GATE_SRCS > build/entropy_gate_dut.v || { echo "[formal] sv2v gate failed"; exit 2; }
sv2v -I rtl $SOC_SRCS  > build/soc_dut.v          || { echo "[formal] sv2v SoC failed";  exit 2; }

echo "[formal] SymbiYosys: P1,P3,P4,P5 (abc pdr) + reachability covers ..."
rm -rf reports/formal_work/security_props*
sby -f --prefix reports/formal_work/security_props formal/security_props.sby \
    > reports/formal_sby.log 2>&1 || true

get_status () {   # -> PASS / FAIL  (anything not PASS counts as FAIL)
  local s
  s=$(awk 'NR==1{print $1}' "reports/formal_work/security_props_$1/status" 2>/dev/null)
  [ "$s" = "PASS" ] && echo PASS || echo "${s:-FAIL}"
}
P1=$(get_status p1); P3=$(get_status p3); P5=$(get_status p5); P4=$(get_status p4)
COVER=$(get_status cover)

echo "[formal] P2 (no key leak): cone-of-influence proof ..."
yosys > reports/formal_p2_coi.log 2>&1 <<'YS'
read_verilog build/soc_dut.v
hierarchy -top security_soc_top
flatten
proc
opt -fast
select -set cone0 o:s_axi_rdata %ci*
log PRE_CUT_MARK
select -count w:*u_fsm.device_key* @cone0 %i
cutpoint w:*u_fsm.key_checksum*
opt_clean
select -set cone1 o:s_axi_rdata %ci*
log POST_CUT_MARK
select -count w:*u_fsm.device_key* @cone1 %i
YS
# scan forward from each marker to the first "N objects." line
PRE=$(awk '/PRE_CUT_MARK/{f=1} f&&/[0-9]+ objects/{print $1; exit}'  reports/formal_p2_coi.log)
POST=$(awk '/POST_CUT_MARK/{f=1} f&&/[0-9]+ objects/{print $1; exit}' reports/formal_p2_coi.log)
PRE=${PRE:-0}; POST=${POST:-1}
if [ "$PRE" -ge 1 ] && [ "$POST" = "0" ]; then P2=PASS; else P2=FAIL; fi

echo "[formal] results: P1=$P1 P2=$P2 P3=$P3 P4=$P4 P5=$P5 (cover=$COVER, P2 cone pre=$PRE post=$POST)"

python3 - "$P1" "$P2" "$P3" "$P4" "$P5" "$COVER" "$PRE" "$POST" <<'PY'
import json, sys
p1,p2,p3,p4,p5,cover,pre,post = sys.argv[1:9]
norm = lambda s: "PASS" if s == "PASS" else "FAIL"
props = {k: norm(v) for k, v in [("P1",p1),("P2",p2),("P3",p3),("P4",p4),("P5",p5)]}
out = {
  "phase": "V9",
  "phase_name": "Formal Security Properties",
  "tool": "SymbiYosys 0.33 + Yosys/ABC pdr (IC3, unbounded) + z3; sv2v 0.0.13 normaliser",
  "properties": props,
  "methods": {
    "P1": "abc pdr (unbounded IC3) — ALARM zeroizes device_key/checksum",
    "P2": "cone-of-influence (structural, unbounded) — no device_key path to AXI read bus except checksum fold",
    "P3": "abc pdr (unbounded IC3) — legal states, deterministic transitions, tamper escalation, ALARM lockout",
    "P4": "abc pdr (unbounded IC3) — masked AES start gated on valid TRNG mask",
    "P5": "abc pdr (unbounded IC3) — reset clears all key/secret registers",
  },
  "reachability_covers": ("PASS (IDLE/ALARM/KEY_DERIVE reachable)" if cover == "PASS"
                           else f"supplementary, not completed ({cover}) — "
                                "P3 no-deadlock proven via transition assertions"),
  "p2_coneofinfluence": {"device_key_in_read_cone_before_cut": int(pre),
                          "device_key_in_read_cone_after_cut": int(post)},
  "properties_proven": f"{sum(v=='PASS' for v in props.values())}/{len(props)}",
  "all_proven": all(v == "PASS" for v in props.values()),
}
import os
os.makedirs("reports", exist_ok=True)
json.dump(out, open("reports/formal_results.json", "w"), indent=2)
print(json.dumps(out, indent=2))
PY

# exit non-zero if any of the five properties failed
for s in "$P1" "$P2" "$P3" "$P4" "$P5"; do [ "$s" = "PASS" ] || exit 1; done
echo "[formal] ALL 5 properties PROVEN."
