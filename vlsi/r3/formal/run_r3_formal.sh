#!/usr/bin/env bash
# run_r3_formal.sh — R3 formal, inside ztiot-vlsi:v9 (sv2v, yosys 0.33, sby, abc, yices).
#   bash vlsi/r3/formal/run_r3_formal.sh <workdir> [mutation]
# The RTL is COPIED into <workdir>/rtl first; a mutation edits that copy only (never the repo).
# mutation: none | zeroize_removed | zeroize_alarm_off | third_writer | output_in_alarm | key_guard_off
#           | diag_gate_drop | encryptor_bypass | status_ungate | diag_close_drop | diag_mask_drop | real_rnd_exposed
#           | dummies_live | uncal_trusted | out_open_uncal | per_op_gate_drop | eq_cmoff_change | op_hold_drop
#           | margin_late_clear | no_switch_clear | out_open_no_con | ev_exposed
#           | nonce_cmp_drop | nonce_lock_drop | blk_cmp_drop | blk_lock_drop | blk_busy_drop
#           | pn_health_drop | pn_n_drop | pn_dead_drop | pn_var_drop | pn_read_drop | pn_gate_drop
#           | ref_exposed   (C-08)
# Writes <workdir>/formal_r3.json.
set -u
REPO=$(cd "$(dirname "$0")/../../.." && pwd)
WD=${1:?workdir}; MUT=${2:-none}; DROP_CUT=""   # a P2F cut a control mutant removes
rm -rf "$WD"; mkdir -p "$WD/rtl" "$WD/build"
cp "$REPO"/vlsi/r3/rtl/*.sv "$REPO"/vlsi/r3/rtl/*.svh "$WD/rtl/"
cp "$REPO"/vlsi/r3/formal/r3_props.sv "$REPO"/vlsi/r3/formal/r3.sby "$REPO"/vlsi/r3/formal/detector_r3_v2.sv "$WD/"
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
  # hkdf_r3 zeroize block since 6cfa10d (comment re-anchored for the A-R3-2 step-17 schedule): "if (zeroize_aes) begin / k_aes <= '0; / prk..ms..tmp / end"
  zeroize_removed) mutate hkdf_r3.sv "                k_aes <= '0;
                prk <= '0;" "                prk <= '0;" || exit 3 ;;
  zeroize_alarm_off) mutate fsm_r3.sv "    assign zero_aes = (state == S_ALARM) || (state == S_REVOKED);" \
                            "    assign zero_aes = (state == S_REVOKED);" || exit 3 ;;
  third_writer) mutate hkdf_r3.sv "(also cleared at the last step, 17)
            end" \
                       "(also cleared at the last step, 17)
            end
            if (start && run) k_aes <= k_schr;" || exit 3 ;;
  const_writer) mutate hkdf_r3.sv "(also cleared at the last step, 17)
            end" \
                       "(also cleared at the last step, 17)
            end
            if (start && run) k_aes <= 256'h1;" || exit 3 ;;
  output_in_alarm) mutate fsm_r3.sv "    assign out_open = ((state == S_TRUSTED) && calibrated) || ((state == S_DEGRADED) && con_ok);" \
                          "    assign out_open = ((state == S_TRUSTED) && calibrated) || ((state == S_DEGRADED) && con_ok) || ((state == S_ALARM) && calibrated);" || exit 3 ;;
  key_guard_off) mutate r3_top.sv "    parameter bit KEY_GUARD = 1'b1 " "    parameter bit KEY_GUARD = 1'b0 " || exit 3 ;;
  # P2F control: the record carries the PLAINTEXT feature block (the encryptor bypassed)
  encryptor_bypass) mutate rec_r3.sv "                               8'd4, 8'd5, enc_ct,"                            "                               8'd4, 8'd5, pt," || exit 3 ;;
  # P7 control: per-op data (capture, last_dev, the ring) readable without the DIAG frame
  diag_gate_drop) mutate r3_core.sv "    wire         diag_ok = diag_open && !alarm_entry && state != 4'd8;" "    wire         diag_ok = 1'b1;" || exit 3 ;;
  # P7 control: per-op detector state readable in STATUS without the DIAG frame
  status_ungate) mutate r3_core.sv "    wire [1:0] det_pub = diag_ok ? det_state : 2'd0;" "    wire [1:0] det_pub = det_state;" || exit 3 ;;
  # P7 control: a DIAG frame opened before ALARM / REVOKED keeps per-op data readable through them
  # P7 control: the entry-cycle / REVOKED mask dropped (diag_ok = the late-clearing register alone)
  diag_mask_drop) mutate r3_core.sv "    wire         diag_ok = diag_open && !alarm_entry && state != 4'd8;" "    wire         diag_ok = diag_open;" || exit 3 ;;
  # P2 control (A-R3-3): the live per-op dummy counter readable instead of its end-of-op latch
  dummies_live) mutate r3_core.sv "            16'h0020: bus_rdata = {failed_unlock, 10'h0, dummies_last};" "            16'h0020: bus_rdata = {failed_unlock, 10'h0, dummies};" || exit 3 ;;
  # P2 control (A-R3-3): the real/dummy round indicator readable next to the dummy count
  real_rnd_exposed) mutate r3_core.sv "            16'h0020: bus_rdata = {failed_unlock, 10'h0, dummies_last};" "            16'h0020: bus_rdata = {failed_unlock, 9'h0, real_rnd, dummies_last};" || exit 3 ;;
  # P3/P8 controls (A-R3-3b fail-closed fix): the uncalibrated QUARANTINED -> TRUSTED edge re-allowed;
  # the output gate without the calibration term
  uncal_trusted) mutate fsm_r3.sv "                        else if (v_t && calibrated) nstate = S_TRUSTED;
            S_ALARM:" "                        else if (v_t) nstate = S_TRUSTED;
            S_ALARM:" || exit 3 ;;
  out_open_uncal) mutate fsm_r3.sv "    assign out_open = ((state == S_TRUSTED) && calibrated) || ((state == S_DEGRADED) && con_ok);"                          "    assign out_open = (state == S_TRUSTED) || ((state == S_DEGRADED) && con_ok);" || exit 3 ;;
  # P3/P8 control (A-R3-5): the CM-on output gate without the c_on term (calibrated only)
  out_open_no_con) mutate fsm_r3.sv "    assign out_open = ((state == S_TRUSTED) && calibrated) || ((state == S_DEGRADED) && con_ok);"                          "    assign out_open = ((state == S_TRUSTED) && calibrated) || ((state == S_DEGRADED) && calibrated);" || exit 3 ;;
  # P9 control (A-R3-4 a): the pre-fix one-cycle-late (registered) history clear on TRUSTED entry
  margin_late_clear) mutate fsm_r3.sv "    assign clear_hist = ((nstate == S_TRUSTED) && (state != S_TRUSTED))
                     || ((nstate == S_PUF) && (state == S_ALARM));" "    logic clear_q;
    always_ff @(posedge clk or negedge rst_n)
        if (!rst_n) clear_q <= 1'b0;
        else clear_q <= ((nstate == S_TRUSTED) && (state != S_TRUSTED)) || ((nstate == S_PUF) && (state == S_ALARM));
    assign clear_hist = clear_q;" || exit 3 ;;
  # P10 control (A-R3-4 e): no window clear on a mode switch (the pre-fix carry-over)
  no_switch_clear) mutate detector_r3.sv "    wire               sw     = (j_off && win_cm) || (cm_fin && !win_cm);" "    wire               sw     = 1'b0;" || exit 3 ;;
  # P2F control (A-R3-4 b): the provenance statistic exposed in the clear STATUS word
  ev_exposed) mutate r3_core.sv "                       wl_en, stim_on, 6'h0, state};" "                       wl_en, stim_on, ev_d[13:8], state};" || exit 3 ;;
  # P2F controls (2026-10-28 verdict-bit declassification): B0 bits straight into the clear STATUS
  # word, bypassing the verdict bits; and the op_hit cut removed + a direct B0 path into the public
  # ct_suppressed counter
  vec_exposed) mutate r3_core.sv "                       wl_en, stim_on, 6'h0, state};" "                       wl_en, stim_on, vec[133:128], state};" || exit 3 ;;
  cut_drop_direct) DROP_CUT="u_det.op_hit"
    mutate r3_core.sv "                        ct_suppressed <= ct_suppressed + 32'd1;" "                        ct_suppressed <= ct_suppressed + 32'd1 + {31'h0, vec[128]};" || exit 3 ;;
  # P6 control (A-R3-3b): the CM per-op gate dropped from the release
  per_op_gate_drop) mutate r3_core.sv "                    if (out_open && !both && !op_hit) begin" "                    if (out_open && !both) begin" || exit 3 ;;
  # PD control (A-R3-3b): the fail-closed hold of an unjudged CM op dropped
  op_hold_drop) mutate detector_r3.sv "            op_hit <= cm_fin && (!cm_judge || c_hit);" "            op_hit <= cm_fin && c_hit;" || exit 3 ;;
  # EQ control: a CM-off behaviour change in the new detector (severity band 1 edge)
  eq_cmoff_change) mutate detector_r3.sv "                    severity <= !r1 ? 2'd0 : (dev <= (thr << 1)) ? 2'd1" "                    severity <= !r1 ? 2'd0 : (dev < (thr << 1)) ? 2'd1" || exit 3 ;;
  # P11 controls (C-08), one guard each: the CALIB nonce compare; the CALIB "nonce locked" check;
  # the CALIB block-select compare; blk_sel writable after a calibration (lock guard only, the
  # in-flight guard kept); blk_sel writable while a frame is in flight (in-flight guard only, the
  # lock guard kept); the nonce locking without a healthy source; the nonce readable unlocked;
  # data ops allowed before the nonce locked; each health term (run length, no zero sample, changes)
  # dropped on its own
  nonce_cmp_drop) mutate rec_r3.sv "if (!pn_lock || m_arg[95:32] != pnonce || m_arg[25:24] != blk_sel)" "if (!pn_lock || m_arg[25:24] != blk_sel)" || exit 3 ;;
  nonce_lock_drop) mutate rec_r3.sv "if (!pn_lock || m_arg[95:32] != pnonce || m_arg[25:24] != blk_sel)" "if (m_arg[95:32] != pnonce || m_arg[25:24] != blk_sel)" || exit 3 ;;
  blk_cmp_drop) mutate rec_r3.sv "if (!pn_lock || m_arg[95:32] != pnonce || m_arg[25:24] != blk_sel)" "if (!pn_lock || m_arg[95:32] != pnonce)" || exit 3 ;;
  blk_lock_drop) mutate r3_core.sv "16'h00C4: if (!blk_lock && !rec_busy) blk_sel <= bus_wdata[1:0];" "16'h00C4: if (!rec_busy) blk_sel <= bus_wdata[1:0];" || exit 3 ;;
  blk_busy_drop) mutate r3_core.sv "16'h00C4: if (!blk_lock && !rec_busy) blk_sel <= bus_wdata[1:0];" "16'h00C4: if (!blk_lock) blk_sel <= bus_wdata[1:0];" || exit 3 ;;
  pn_health_drop) mutate r3_core.sv "if (kdf_done && pn_hok) begin pn_lock <= 1'b1;" "if (kdf_done) begin pn_lock <= 1'b1;" || exit 3 ;;
  pn_n_drop) mutate r3_core.sv "wire         pn_hok = (pn_n == PN_FULL) && !pn_dead && (pn_chg >= PN_CHG);" "wire         pn_hok = !pn_dead && (pn_chg >= PN_CHG);" || exit 3 ;;
  pn_dead_drop) mutate r3_core.sv "wire         pn_hok = (pn_n == PN_FULL) && !pn_dead && (pn_chg >= PN_CHG);" "wire         pn_hok = (pn_n == PN_FULL) && (pn_chg >= PN_CHG);" || exit 3 ;;
  pn_var_drop) mutate r3_core.sv "wire         pn_hok = (pn_n == PN_FULL) && !pn_dead && (pn_chg >= PN_CHG);" "wire         pn_hok = (pn_n == PN_FULL) && !pn_dead;" || exit 3 ;;
  pn_gate_drop) mutate r3_core.sv "&& !data_op && !pend_valid && (wl_en || go_pulse) && pn_lock;" "&& !data_op && !pend_valid && (wl_en || go_pulse);" || exit 3 ;;
  pn_read_drop) mutate r3_core.sv "16'h00C8: bus_rdata = pn_lock ? pnonce[63:32] : 32'h0;" "16'h00C8: bus_rdata = pnonce[63:32];" || exit 3 ;;
  # P2F control (C-08): the reference-ring count R0 in the clear STATUS word
  ref_exposed) mutate r3_core.sv "                       wl_en, stim_on, 6'h0, state};" "                       wl_en, stim_on, ref_tot[5:0], state};" || exit 3 ;;
  diag_close_drop) mutate r3_core.sv "            if (alarm_entry || state == 4'd8) diag_open <= 1'b0;" "            if (1'b0) diag_open <= 1'b0;" || exit 3 ;;
  *) echo "unknown mutation $MUT"; exit 2 ;;
esac

KEYS_SRC="$PKG/security_pkg.sv $PKG/crypto/aes_pkg.sv $WD/rtl/aes256_r3.sv $WD/rtl/sha256_r3.sv $WD/rtl/hkdf_r3.sv $WD/rtl/fsm_r3.sv"
CORE_SRC="$PKG/security_pkg.sv $PKG/crypto/aes_pkg.sv $WD/rtl/aes256_r3.sv $WD/rtl/sha256_r3.sv \
  $WD/rtl/hkdf_r3.sv $WD/rtl/ro_bank_r3.sv $WD/rtl/sensor_r3.sv $WD/rtl/feat_r3.sv \
  $WD/rtl/detector_r3.sv $WD/rtl/puf_r3.sv $WD/rtl/fsm_r3.sv $WD/rtl/rec_r3.sv \
  $WD/rtl/waster_r3.sv $WD/rtl/xadc_r3.sv $WD/rtl/r3_core.sv"
sv2v -DR3_FORMAL -I "$PKG" -I "$WD/rtl" $KEYS_SRC > "$WD/build/keys_dut.v" || exit 2
sv2v -DR3_FORMAL -DR3_SIM -I "$PKG" -I "$WD/rtl" $CORE_SRC > "$WD/build/core_dut.v" || exit 2
sv2v "$WD/rtl/detector_r3.sv" "$WD/detector_r3_v2.sv" "$WD/rtl/fsm_r3.sv" > "$WD/build/eq_dut.v" || exit 2
# P2 is on the PRODUCTION r3_top netlist (HL bridge + CDC + core: real rings, no formal ports,
# no sim model). BUFG is the one Xilinx primitive: a formal-only pass-through stub.
echo 'module BUFG(input I, output O); assign O = I; endmodule' > "$WD/build/bufg_stub.v"
# C-08: the XADC primitive (xadc_r3, non-sim) is a tied-off stub here; its temperature is public
sv2v "$REPO/vlsi/r3/tb/stubs/XADC.sv" >> "$WD/build/bufg_stub.v" || exit 2
HL="$REPO/vlsi/hostlink/rtl"
sv2v -I "$PKG" -I "$WD/rtl" $CORE_SRC "$HL/hl_uart.sv" "$HL/hl_bridge.sv" \
  "$WD/rtl/axil_cdc_r3.sv" "$WD/rtl/r3_top.sv" > "$WD/build/p2_dut.v" || exit 2

case "$MUT" in
  zeroize_removed|zeroize_alarm_off) TASKS="p1k b1" ;;
  third_writer|const_writer) TASKS="" ;;
  output_in_alarm) TASKS="b6" ;;   # P6 cex by bmc3: pdr needs > 1200 s on the A-R3-2 core
  diag_gate_drop|status_ungate)  TASKS="p7" ;;
  diag_close_drop|diag_mask_drop) TASKS="b7" ;;   # P7 cex by bmc3: DIAG open then ALARM is deeper than k7
  encryptor_bypass) TASKS="" ;;
  uncal_trusted|out_open_uncal|out_open_no_con) TASKS="p3" ;;
  margin_late_clear) TASKS="p9" ;;
  no_switch_clear) TASKS="pd" ;;
  ev_exposed|vec_exposed|cut_drop_direct|ref_exposed) TASKS="" ;;
  nonce_cmp_drop|nonce_lock_drop|blk_cmp_drop|blk_lock_drop|blk_busy_drop|pn_health_drop|pn_n_drop|pn_dead_drop|pn_var_drop|pn_read_drop|pn_gate_drop) TASKS="b11" ;;
  per_op_gate_drop) TASKS="b6" ;;
  eq_cmoff_change) TASKS="eq" ;;
  op_hold_drop) TASKS="pd" ;;
  key_guard_off|real_rnd_exposed|dummies_live) TASKS="" ;;
  *)               TASKS="p1 p1k p3 p5 p6 p4 p7 k1 k3 k5 k6 k4 k7 cover cover6 eq eqcov pd pdcov p9 fdcov p11" ;;   # keq: debug only (TIMEOUT at 1200 s, base case depth 21/24)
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
# A-R3-2: the SCHR v3 CTR ciphertext (u_rec.enc_ct = pt ^ AES_k_senc(J)) is an encryptor output like
# ct_reg; the keystream register u_rec.ks behind it stays a secret.
SECRETS="u_kdf.k_aes u_kdf.k_schr u_kdf.k_ctl u_kdf.k_senc u_rec.ks u_kdf.prk u_kdf.ms u_kdf.tmp u_kdf.u_sha.hash u_aes.kreg u_aes.st \
  u_rec.cm_k1 u_rec.cm_k2 u_rec.cm_x u_rec.cm_key u_rec.aes_key u_puf.response u_sens.puf_cnt   u_kdf.u_sha.a u_kdf.u_sha.b u_kdf.u_sha.c u_kdf.u_sha.d u_kdf.u_sha.e u_kdf.u_sha.f   u_kdf.u_sha.g u_kdf.u_sha.h u_kdf.u_sha.h0 u_kdf.u_sha.h1 u_kdf.u_sha.h2 u_kdf.u_sha.h3   u_kdf.u_sha.h4 u_kdf.u_sha.h5 u_kdf.u_sha.h6 u_kdf.u_sha.h7 \
  u_kdf.u_sha.w?0? u_kdf.u_sha.w?1? u_kdf.u_sha.w?2? u_kdf.u_sha.w?3? u_kdf.u_sha.w?4? u_kdf.u_sha.w?5? u_kdf.u_sha.w?6? u_kdf.u_sha.w?7? u_kdf.u_sha.w?8? u_kdf.u_sha.w?9? u_kdf.u_sha.w?10? u_kdf.u_sha.w?11? u_kdf.u_sha.w?12? u_kdf.u_sha.w?13? u_kdf.u_sha.w?14? u_kdf.u_sha.w?15? \
  real_rnd rr_q cnt_gate u_aes.dummies"
# w?N? = w[N]: yosys turns the SHA schedule array into 16 registers \w[N] ("?" is the brackets)
# A-R3-3: real_rnd (the real/dummy round indicator) and its gate pipeline rr_q -> cnt_gate are
# secrets. Their one declassified sink is each ring's count-gate synchroniser u_ro.g_ring[i].cq:
# the gate decides WHICH clks a ring counts (real-round windows only), so the counts carry no
# dummy-round position by design -- stated, and measured on the board (config/r3_cm_check.json).
# The live per-op dummy counter u_aes.dummies (r3_core `dummies`, an alias the cone never selects) steps at each dummy round (a position marker): only its
# end-of-op latch dummies_last (the public per-op total at 0x0020) is declassified.
# C-08: the reference ring (u_ref) has the same count gate, so the same declassified sink
DECLASS="u_rec.frame_tag u_rec.ack_tag u_rec.status ct_reg rk_loaded key_is_zero u_rec.enc_ct u_ro.g_ring*.cq u_ref.g_ring*.cq dummies_last"
# P2F (A-R3-2): plaintext PER-OP values (features, their digest, detection outputs, the sensor
# capture, the freeze ring) are in no HL/LED output cone except through the declassification
# points: the SCHR v3 encryptor output (u_rec.enc_ct), the authenticated DIAG read word
# (diag_rdata, gated by diag_open: P7), the diag-masked status bits (det_pub, sev_pub), and the
# config digest (written only by the CFG job from public data; the shared SHA also hashes the
# features for fdig, which a structural cone cannot tell apart in time -- stated, not proved).
# A-R3-3b: a CM per-op-gate suppression increments the public ct_suppressed like a `both` suppression
# (the release outcome is public anyway: ct_released, CT register); stated, not a declassification cut.
SECRETS_F="u_rec.l4 u_rec.fdig u_rec.pt last4 vec cap_vec cap_x last_dev det_state severity fz_rdata sup_ts ev_d ev_s ev_v ev_rdata ev_r1 ev_blk ev_mq ev_cm ev_t ev_cnt ref_tot ref_last"
# 2026-10-28 (user ruling): the detector's four 1-bit verdicts are declassified, BOUNDED: each is a
# thresholded function of per-op leakage, observable through FSM state and the public counters
# (alarm_cnt, margin_cnt, ct_suppressed, alarm_ts). Cutting exactly these closes every remaining
# path of every P2F secret (debug run 2026-10-28). Open item "verdict oracle": docs/r3_secret_inventory.md.
DECLASS_F="$DECLASS diag_rdata det_pub sev_pub u_rec.cfg_digest u_det.judged u_det.both u_det.op_hit u_det.margin_q"
for c in $DROP_CUT; do DECLASS_F=$(echo " $DECLASS_F " | sed "s| $c | |"); done
p2_cone () {   # name, secrets, declass
  set -f   # the w?N? secrets are yosys patterns, not shell globs
  local OUTS="o:uart_rxd_out o:led %u"     # %u first: %ci* acts on the top of the select stack only
  {
    echo "read_verilog $WD/build/bufg_stub.v"
    echo "read_verilog $WD/build/p2_dut.v"
    echo "hierarchy -top r3_top"
    # memory -nomap: the HL FIFOs become one cell from write data to read data; without it the
    # $memwr -> $memrd link is no wire and %ci* stops at the FIFO (the read path goes unseen)
    echo "flatten"; echo "proc"; echo "memory -nomap"; echo "opt -fast"
    # A port alias (r3_core `ev_d` = u_det.ev_d) is a module connection, not a cell, and the loads
    # hang off the canonical name: the alias is a leaf no cone reaches (P2F was vacuous for 16
    # aliased secrets until 2026-10-28). Counting: insbuf turns each alias into a $_BUF_, and a
    # secret is the name PLUS its buffer-chain driver (BUFS). Cuts run on the design WITHOUT
    # insbuf (cutpoint resolves aliases itself), so the cone is taken on a copy each time.
    local BUFS="%ci*:+\$_BUF_[A,Y]"
    echo "design -save d0"; echo "insbuf"
    echo "select -set cone0 $OUTS %ci*"
    echo "log READPATH"; echo "select -count w:u_core.bus_rdata @cone0 %i"
    # a secret name that matches nothing would read as "not in the cone": each must exist (gated)
    for s in $2; do echo "log EXIST $s"; echo "select -count w:u_core.$s"; done
    for s in $2; do echo "log PRE $s"; echo "select -count w:u_core.$s $BUFS @cone0 %i"; done
    echo "design -load d0"
    # a cut point that matches nothing hides nothing: its count is recorded and gated
    for d in $3; do echo "log CUT $d"; echo "select -count w:u_core.$d"; echo "cutpoint w:u_core.$d"; done
    echo "opt_clean"; echo "insbuf"
    echo "select -set cone1 $OUTS %ci*"
    for s in $2; do echo "log POST $s"; echo "select -count w:u_core.$s $BUFS @cone1 %i"; done
  } > "$WD/$1.ys"
  set +f
  yosys -q -s "$WD/$1.ys" -l "$WD/$1.log" > /dev/null 2>&1
}
p2_cone p2 "$SECRETS" "$DECLASS"
p2_cone p2f "$SECRETS_F" "$DECLASS_F"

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
    if t.startswith("cover") or t in ("eqcov", "pdcov", "fdcov"):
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
def cone(name, ncut):
    log = open(f"{wd}/{name}.log").read() if os.path.exists(f"{wd}/{name}.log") else ""
    pre, post, cut, exist = {}, {}, {}, {}
    cur = None
    for line in log.splitlines():
        m = re.match(r"(PRE|POST|CUT|EXIST) (\S+)", line.strip())
        if m: cur = m.groups(); continue
        m = re.search(r"(\d+) objects\.", line)
        if m and cur:
            {"PRE": pre, "POST": post, "CUT": cut, "EXIST": exist}[cur[0]][cur[1]] = int(m.group(1)); cur = None
        if line.strip() == "READPATH": cur = ("CUT", "_bus_rdata_in_output_cone")
    return {"top": "r3_top", "observed_outputs": ["uart_rxd_out", "led"],
            "secrets_in_read_cone_before_cut": pre, "secrets_in_read_cone_after_cut": post,
            "declassified_cut_points": cut, "secret_wires_exist": exist,
            "missing_secrets": sorted(k for k, v in exist.items() if v < 1),
            "nonvacuous": sum(pre.values()) >= 1,
            "every_secret_in_cone_before_cut": bool(pre) and all(v >= 1 for v in pre.values()),
            "pass": bool(pre) and sum(pre.values()) >= 1 and bool(post) and sum(post.values()) == 0
                    and all(v >= 1 for v in pre.values())
                    and len(cut) == ncut and all(cut.values())
                    and len(exist) == len(pre) and all(v >= 1 for v in exist.values())}
res["P2"] = cone("p2", 11)
res["P2F"] = cone("p2f", 19)
json.dump(res, open(f"{wd}/formal_r3.json", "w"), indent=1)
print(json.dumps(res, indent=1))
PY
