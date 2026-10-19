#!/usr/bin/env bash
# run_r3_formal.sh — R3 formal, inside ztiot-vlsi:v9 (sv2v, yosys 0.33, sby, abc, yices).
#   bash vlsi/r3/formal/run_r3_formal.sh <workdir> [mutation]
# The RTL is COPIED into <workdir>/rtl first; a mutation edits that copy only (never the repo).
# mutation: none | zeroize_removed | output_in_alarm | key_guard_off
# Writes <workdir>/formal_r3.json.
set -u
REPO=$(cd "$(dirname "$0")/../../.." && pwd)
WD=${1:?workdir}; MUT=${2:-none}
rm -rf "$WD"; mkdir -p "$WD/rtl" "$WD/build"
cp "$REPO"/vlsi/r3/rtl/*.sv "$REPO"/vlsi/r3/rtl/*.svh "$WD/rtl/"
cp "$REPO"/vlsi/r3/formal/r3_props.sv "$REPO"/vlsi/r3/formal/r3.sby "$WD/"
PKG="$REPO/vlsi/rtl"

mutate () {   # file, old, new  (exactly one match or abort)
  python3 - "$WD/rtl/$1" "$2" "$3" <<'PY'
import sys
p, old, new = sys.argv[1:4]
s = open(p).read()
n = s.count(old)
if n != 1:
    sys.exit(f"MUTATION POINT MOVED: {n} matches of {old!r} in {p}")
open(p, "w").write(s.replace(old, new))
PY
}
case "$MUT" in
  none) ;;
  zeroize_removed) mutate hkdf_r3.sv "            if (zeroize_aes) k_aes <= '0;" "" || exit 3 ;;
  output_in_alarm) mutate fsm_r3.sv "    assign out_open = (state == S_TRUSTED) || (state == S_DEGRADED);" \
                          "    assign out_open = (state == S_TRUSTED) || (state == S_DEGRADED) || (state == S_ALARM);" || exit 3 ;;
  key_guard_off) mutate r3_top.sv "    parameter bit KEY_GUARD = 1'b1 " "    parameter bit KEY_GUARD = 1'b0 " || exit 3 ;;
  *) echo "unknown mutation $MUT"; exit 2 ;;
esac

KEYS_SRC="$PKG/security_pkg.sv $PKG/crypto/aes_pkg.sv $WD/rtl/aes256_r3.sv $WD/rtl/sha256_r3.sv $WD/rtl/hkdf_r3.sv $WD/rtl/fsm_r3.sv"
CORE_SRC="$PKG/security_pkg.sv $PKG/crypto/aes_pkg.sv $WD/rtl/aes256_r3.sv $WD/rtl/sha256_r3.sv \
  $WD/rtl/hkdf_r3.sv $WD/rtl/ro_bank_r3.sv $WD/rtl/sensor_r3.sv $WD/rtl/feat_r3.sv \
  $WD/rtl/detector_r3.sv $WD/rtl/puf_r3.sv $WD/rtl/fsm_r3.sv $WD/rtl/rec_r3.sv \
  $WD/rtl/waster_r3.sv $WD/rtl/r3_core.sv"
sv2v -DR3_FORMAL -I "$PKG" -I "$WD/rtl" $KEYS_SRC > "$WD/build/keys_dut.v" || exit 2
sv2v -DR3_FORMAL -DR3_SIM -I "$PKG" -I "$WD/rtl" $CORE_SRC > "$WD/build/core_dut.v" || exit 2
# P2 is on the PRODUCTION r3_top netlist (HL bridge + CDC + core: real rings, no formal ports,
# no sim model). BUFG is the one Xilinx primitive: a formal-only pass-through stub.
echo 'module BUFG(input I, output O); assign O = I; endmodule' > "$WD/build/bufg_stub.v"
HL="$REPO/vlsi/hostlink/rtl"
sv2v -I "$PKG" -I "$WD/rtl" $CORE_SRC "$HL/hl_uart.sv" "$HL/hl_bridge.sv" \
  "$WD/rtl/axil_cdc_r3.sv" "$WD/rtl/r3_top.sv" > "$WD/build/p2_dut.v" || exit 2

case "$MUT" in
  zeroize_removed) TASKS="p1" ;;
  output_in_alarm) TASKS="p6" ;;
  key_guard_off)   TASKS="" ;;
  *)               TASKS="p1 p3 p5 p6 p4 k1 k3 k5 k6 k4 cover cover6" ;;
esac
cd "$WD"
for t in $TASKS; do
  sby -f --prefix "$WD/sby" r3.sby "$t" > "$WD/sby_$t.log" 2>&1
done

# ----------------------------------------------------------------- P2 (structural COI)
# At r3_top, from EVERY output pin: the HL UART (the only data readout; no ILA or other debug
# core is instantiated) and the LEDs. Declassified: frame/ack tags, ack status, ciphertext
# register, rk_loaded, and the single key_is_zero bit (design correction 2026-10-16).
SECRETS="u_kdf.k_aes u_kdf.k_schr u_kdf.k_ctl u_kdf.prk u_kdf.ms u_kdf.tmp u_aes.kreg u_aes.st \
  u_rec.cm_k1 u_rec.cm_k2 u_rec.cm_x u_rec.cm_key u_rec.aes_key u_puf.response u_sens.puf_cnt"
DECLASS="u_rec.frame_tag u_rec.ack_tag u_rec.status ct_reg rk_loaded key_is_zero"
OUTS="o:uart_rxd_out o:led %u"     # %u first: %ci* acts on the top of the select stack only
{
  echo "read_verilog $WD/build/bufg_stub.v"
  echo "read_verilog $WD/build/p2_dut.v"
  echo "hierarchy -top r3_top"
  # memory -nomap: the HL FIFOs become one cell from write data to read data; without it the
  # $memwr -> $memrd link is no wire and %ci* stops at the FIFO (the read path goes unseen)
  echo "flatten"; echo "proc"; echo "memory -nomap"; echo "opt -fast"
  echo "select -set cone0 $OUTS %ci*"
  echo "log READPATH"; echo "select -count w:u_core.bus_rdata @cone0 %i"
  for s in $SECRETS; do echo "log PRE $s"; echo "select -count w:u_core.$s @cone0 %i"; done
  # a cut point that matches nothing hides nothing: its count is recorded and gated
  for d in $DECLASS; do echo "log CUT $d"; echo "select -count w:u_core.$d"; echo "cutpoint w:u_core.$d"; done
  echo "opt_clean"
  echo "select -set cone1 $OUTS %ci*"
  for s in $SECRETS; do echo "log POST $s"; echo "select -count w:u_core.$s @cone1 %i"; done
} > "$WD/p2.ys"
yosys -q -s "$WD/p2.ys" -l "$WD/p2.log" > /dev/null 2>&1

python3 - "$WD" "$MUT" "$TASKS" <<'PY'
import json, os, re, sys
wd, mut, tasks = sys.argv[1], sys.argv[2], sys.argv[3].split()
def status(t):
    try: return open(f"{wd}/sby_{t}/status").read().split()[0]
    except OSError: return "ERROR"
def covers(t):
    try: log = open(f"{wd}/sby_{t}/logfile.txt").read()
    except OSError: return None
    reached = re.findall(r"Reached cover statement .* in step (\d+)", log)
    unreached = len(re.findall(r"Unreached cover statement", log))
    return {"reached": len(reached), "unreached": unreached,
            "deepest_step": max(map(int, reached)) if reached else None}
def trace(t):
    d = f"{wd}/sby_{t}/engine_0"
    return [f for f in (os.listdir(d) if os.path.isdir(d) else []) if f.endswith(".vcd")]
res = {"mutation": mut, "tasks": {t: status(t) for t in tasks}}
for t in tasks:
    if t.startswith("cover"):
        res.setdefault("covers", {})[t] = covers(t)
    if status(t) == "FAIL":
        res.setdefault("counterexample_traces", {})[t] = trace(t)
p2 = open(f"{wd}/p2.log").read() if os.path.exists(f"{wd}/p2.log") else ""
pre, post, cut = {}, {}, {}
cur = None
for line in p2.splitlines():
    m = re.match(r"(PRE|POST|CUT) (\S+)", line.strip())
    if m: cur = m.groups(); continue
    m = re.search(r"(\d+) objects\.", line)
    if m and cur:
        {"PRE": pre, "POST": post, "CUT": cut}[cur[0]][cur[1]] = int(m.group(1)); cur = None
    if line.strip() == "READPATH": cur = ("CUT", "_bus_rdata_in_output_cone")
res["P2"] = {"top": "r3_top", "observed_outputs": ["uart_rxd_out", "led"],
             "secrets_in_read_cone_before_cut": pre, "secrets_in_read_cone_after_cut": post,
             "declassified_cut_points": cut,
             "nonvacuous": sum(pre.values()) >= 1,
             "pass": bool(pre) and sum(pre.values()) >= 1 and bool(post) and sum(post.values()) == 0
                     and len(cut) == 7 and all(cut.values())}
json.dump(res, open(f"{wd}/formal_r3.json", "w"), indent=1)
print(json.dumps(res, indent=1))
PY
