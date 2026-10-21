#!/usr/bin/env bash
# run_r3_formal.sh — R3 formal, inside ztiot-vlsi:v9 (sv2v, yosys 0.33, sby, abc, yices).
#   bash vlsi/r3/formal/run_r3_formal.sh <workdir> [mutation]
# The RTL is COPIED into <workdir>/rtl first; a mutation edits that copy only (never the repo).
# mutation: none | zeroize_removed | zeroize_alarm_off | third_writer | output_in_alarm | key_guard_off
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
  # hkdf_r3 zeroize block since 6cfa10d: "if (zeroize_aes) begin / k_aes <= '0; / prk..ms..tmp / end"
  zeroize_removed) mutate hkdf_r3.sv "                k_aes <= '0;
                prk <= '0;" "                prk <= '0;" || exit 3 ;;
  zeroize_alarm_off) mutate fsm_r3.sv "    assign zero_aes = (state == S_ALARM) || (state == S_REVOKED);" \
                            "    assign zero_aes = (state == S_REVOKED);" || exit 3 ;;
  third_writer) mutate hkdf_r3.sv "(also cleared at step 13)
            end" \
                       "(also cleared at step 13)
            end
            if (start && run) k_aes <= k_schr;" || exit 3 ;;
  const_writer) mutate hkdf_r3.sv "(also cleared at step 13)
            end" \
                       "(also cleared at step 13)
            end
            if (start && run) k_aes <= 256'h1;" || exit 3 ;;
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
  zeroize_removed|zeroize_alarm_off) TASKS="p1k b1" ;;
  third_writer|const_writer) TASKS="" ;;
  output_in_alarm) TASKS="p6" ;;
  key_guard_off)   TASKS="" ;;
  *)               TASKS="p1 p1k p3 p5 p6 p4 k1 k3 k5 k6 k4 cover cover6" ;;
esac
TASKS=${R3_TASKS:-$TASKS}   # debug override: run a subset (the gate always uses the default)
cd "$WD"
for t in $TASKS; do
  SECONDS=0     # time-box: 20 min per task; a timeout is recorded as TIMEOUT, never PASS
  timeout 1200 sby -f --prefix "$WD/sby" r3.sby "$t" > "$WD/sby_$t.log" 2>&1
  echo $? $SECONDS > "$WD/rc_$t"
done

# ------------------------------------------------- P1-path (structural, the real hkdf_r3)
# k_aes has exactly two writers: the KDF load (u_sha.hash, under the sequencer) and the
# zeroize clear. The D/enable cone of its register, stopped at every other register, may
# reach only these names; a third data source (or a missing writer) fails.
# LIMIT of the SAT half: one step, zeroize at t1 with every other register free. It sees only
# a writer that overrides the clear on the SAME cycle (const_writer, third_writer). A writer
# guarded by !zeroize_aes, or one that fires a cycle later, is invisible to it; the cone half
# catches such a writer only when it adds a data source (gate: `extra` must be empty), and
# p1/p1k (P1a, P1d) are the temporal check.
sv2v -I "$PKG" -I "$WD/rtl" "$PKG/security_pkg.sv" "$WD/rtl/sha256_r3.sv" "$WD/rtl/hkdf_r3.sv" \
  > "$WD/build/kdf_only.v" || exit 2
cat > "$WD/p1path.ys" <<YS
read_verilog $WD/build/kdf_only.v
hierarchy -top hkdf_r3
proc; flatten; opt -fast
select -set d w:k_aes %ci1 %ci1:+[D,EN,SRST,ARST] w:k_aes %d
select -set cone @d %ci*:-\$adff,\$dff,\$adffe,\$dffe,\$sdff,\$sdffe,\$aldff
log P1PATH_BEGIN
select -list @cone w:* %i
log P1PATH_END
async2sync
opt_clean
log P1SAT_BEGIN
sat -seq 2 -set rst_n 1 -set-at 1 zeroize_aes 1 -prove-skip 1 -prove k_aes 0 -verify -show-inputs
log P1SAT_END
YS
yosys -s "$WD/p1path.ys" > "$WD/p1path.log" 2>&1; echo $? > "$WD/rc_p1sat"

# ----------------------------------------------------------------- P2 (structural COI)
# At r3_top, from EVERY output pin: the HL UART (the only data readout; no ILA or other debug
# core is instantiated) and the LEDs. Declassified: frame/ack tags, ack status, ciphertext
# register, rk_loaded, and the single key_is_zero bit (design correction 2026-10-16).
SECRETS="u_kdf.k_aes u_kdf.k_schr u_kdf.k_ctl u_kdf.prk u_kdf.ms u_kdf.tmp u_kdf.u_sha.hash u_aes.kreg u_aes.st \
  u_rec.cm_k1 u_rec.cm_k2 u_rec.cm_x u_rec.cm_key u_rec.aes_key u_puf.response u_sens.puf_cnt   u_kdf.u_sha.a u_kdf.u_sha.b u_kdf.u_sha.c u_kdf.u_sha.d u_kdf.u_sha.e u_kdf.u_sha.f   u_kdf.u_sha.g u_kdf.u_sha.h u_kdf.u_sha.h0 u_kdf.u_sha.h1 u_kdf.u_sha.h2 u_kdf.u_sha.h3   u_kdf.u_sha.h4 u_kdf.u_sha.h5 u_kdf.u_sha.h6 u_kdf.u_sha.h7 \
  u_kdf.u_sha.w?0? u_kdf.u_sha.w?1? u_kdf.u_sha.w?2? u_kdf.u_sha.w?3? u_kdf.u_sha.w?4? u_kdf.u_sha.w?5? u_kdf.u_sha.w?6? u_kdf.u_sha.w?7? u_kdf.u_sha.w?8? u_kdf.u_sha.w?9? u_kdf.u_sha.w?10? u_kdf.u_sha.w?11? u_kdf.u_sha.w?12? u_kdf.u_sha.w?13? u_kdf.u_sha.w?14? u_kdf.u_sha.w?15?"
# w?N? = w[N]: yosys turns the SHA schedule array into 16 registers \w[N] ("?" is the brackets)
DECLASS="u_rec.frame_tag u_rec.ack_tag u_rec.status ct_reg rk_loaded key_is_zero"
set -f   # the w?N? secrets are yosys patterns, not shell globs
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
  # a secret name that matches nothing would read as "not in the cone": each must exist (gated)
  for s in $SECRETS; do echo "log EXIST $s"; echo "select -count w:u_core.$s"; done
  for s in $SECRETS; do echo "log PRE $s"; echo "select -count w:u_core.$s @cone0 %i"; done
  # a cut point that matches nothing hides nothing: its count is recorded and gated
  for d in $DECLASS; do echo "log CUT $d"; echo "select -count w:u_core.$d"; echo "cutpoint w:u_core.$d"; done
  echo "opt_clean"
  echo "select -set cone1 $OUTS %ci*"
  for s in $SECRETS; do echo "log POST $s"; echo "select -count w:u_core.$s @cone1 %i"; done
} > "$WD/p2.ys"
set +f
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
    # sby 0.33 cites a span "A.B-C.D" (from the previous statement's end); C is the cover's line
    reached = dict(re.findall(r"Reached cover statement at \S*?r3_props\.sv:(?:\d+\.\d+-)?(\d+)\.\d+.*? in step (\d+)", log))
    unreached = sorted(set(re.findall(r"Unreached cover statement at \S*?r3_props\.sv:(?:\d+\.\d+-)?(\d+)", log)))
    blk = re.split(rf"`ifdef {t.upper()}\r?\n", open(f"{wd}/r3_props.sv").read())[1].split("`endif")[0]
    return {"expected": len(re.findall(r"^\s*cover \(", blk, re.M)), "reached": len(reached), "unreached": len(unreached),
            "step_by_line": {k: int(v) for k, v in reached.items()}, "unreached_lines": unreached,
            "deepest_step": max(map(int, reached.values())) if reached else None}
def runinfo(t):
    try: rc, secs = open(f"{wd}/rc_{t}").read().split(); return {"rc": int(rc), "secs": int(secs)}
    except (OSError, ValueError): return None
def cex_step(t):
    try: log = open(f"{wd}/sby_{t}/logfile.txt").read()
    except OSError: return None
    m = re.findall(r"asserted in frame (\d+)", log) or re.findall(r"Assert failed.*?step (\d+)", log) \
        or re.findall(r"Checking assertions in step (\d+)", log)
    return int(m[-1]) if m else None
def trace(t):
    d = f"{wd}/sby_{t}/engine_0"
    return [f for f in (os.listdir(d) if os.path.isdir(d) else []) if f.endswith(".vcd")]
res = {"mutation": mut, "tasks": {t: ("TIMEOUT" if (runinfo(t) or {}).get("rc") == 124 else status(t))
                                     for t in tasks},
       "runs": {t: runinfo(t) for t in tasks}}
for t in tasks:
    if t.startswith("cover"):
        res.setdefault("covers", {})[t] = covers(t)
    if status(t) == "FAIL":
        res.setdefault("counterexample_traces", {})[t] = trace(t)
        res.setdefault("counterexample_step", {})[t] = cex_step(t)
pl = open(f"{wd}/p1path.log").read() if os.path.exists(f"{wd}/p1path.log") else ""
blk = pl.split("P1PATH_BEGIN")[-1].split("P1PATH_END")[0] if "P1PATH_END" in pl else ""
names = sorted({l.split("/", 1)[1] for l in blk.split() if l.startswith("hkdf_r3/") and "$" not in l})
ALLOWED = {"k_aes", "u_sha.hash", "zeroize_aes", "rst_n", "start", "run", "wait_sha", "step",
           "s2", "u_sha.done"}
res["P1path"] = {"cone_sources": names, "extra": sorted(set(names) - ALLOWED),
                 "sat_pass": (open(f"{wd}/rc_p1sat").read().strip() == "0") if os.path.exists(f"{wd}/rc_p1sat") else False}
res["P1path"]["pass"] = res["P1path"]["sat_pass"] and {"u_sha.hash", "zeroize_aes"} <= set(names)
p2 = open(f"{wd}/p2.log").read() if os.path.exists(f"{wd}/p2.log") else ""
pre, post, cut, exist = {}, {}, {}, {}
cur = None
for line in p2.splitlines():
    m = re.match(r"(PRE|POST|CUT|EXIST) (\S+)", line.strip())
    if m: cur = m.groups(); continue
    m = re.search(r"(\d+) objects\.", line)
    if m and cur:
        {"PRE": pre, "POST": post, "CUT": cut, "EXIST": exist}[cur[0]][cur[1]] = int(m.group(1)); cur = None
    if line.strip() == "READPATH": cur = ("CUT", "_bus_rdata_in_output_cone")
res["P2"] = {"top": "r3_top", "observed_outputs": ["uart_rxd_out", "led"],
             "secrets_in_read_cone_before_cut": pre, "secrets_in_read_cone_after_cut": post,
             "declassified_cut_points": cut, "secret_wires_exist": exist,
             "missing_secrets": sorted(k for k, v in exist.items() if v < 1),
             "nonvacuous": sum(pre.values()) >= 1,
             "pass": bool(pre) and sum(pre.values()) >= 1 and bool(post) and sum(post.values()) == 0
                     and len(cut) == 7 and all(cut.values())
                     and len(exist) == len(pre) and all(v >= 1 for v in exist.values())}
json.dump(res, open(f"{wd}/formal_r3.json", "w"), indent=1)
print(json.dumps(res, indent=1))
PY
