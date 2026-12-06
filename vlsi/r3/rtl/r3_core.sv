// r3_core.sv — the R3 device, one 25 MHz domain: sensor -> features -> detector -> secure FSM
// with teeth, on-chip SCHR + CMAC + control/ack engine, RO-PUF + HKDF, register file.
//
// CIPHERTEXT RELEASE (the output gate). A data op's ciphertext goes into a PENDING register;
// it is released to the readable CT register only when THAT op's own feature vector has been
// judged (detector `judged`) AND the FSM output gate is open AND the judgement is not "both
// rungs" AND (CM mode, A-R3-3b) the op's own per-op check did not fire (`op_hit`). Otherwise it is discarded (counted as suppressed). The next data op starts only
// after the pending one is resolved. ALARM entry (aes_zap) clears the pending and the CT
// registers and aborts the AES op in flight. The CT register reads 0 whenever the gate is shut.
//
// KEYS. k_aes / k_schr / k_ctl / k_senc live in hkdf_r3 and reach ONLY the AES key mux (data
// ops use k_aes; the record engine uses k_schr (SCHR v3 MAC) / k_senc (SCHR v3 CTR) / k_ctl). Readable key evidence: ONE bit,
// key_is_zero = (k_aes == 0), at 0x0014. No key checksum of any kind; no other path (P2).
//
// ENROL = 1 only in the enrolment bitstream: the raw quiet-window RO totals are readable at
// 0x0400 (needed once, to compute the public helper data and enrol the device's keys). The
// production bitstream (ENROL = 0) has no such read path and zeroizes the totals after the KDF.
//
// PER-OP SENSOR DATA (capture x/vec 0x0300/0x0340, last_dev 0x0058, the freeze ring 0x1000 and
// its status 0x0098/0x009C, the first per-op-gate suppression time 0x00F0/0x00F4, and the A-R3-4
// provenance event ring 0x0600..0x07FC + its count 0x00F8) reads only while `diag_open`, which only an authenticated CTL DIAG
// frame sets (CMAC under k_ctl, exactly-once seq) and reset clears; closed, they answer bus_err.
// Unauthenticated: rule state only (thr, state/detection bits, op count, sticky event counters).
//
// C-08 REBUILD. (a) XADC die temperature at 0x00C0 {t_cnt, 4'h0, code} (public, xadc_r3).
// (b) A 17th ring, in its OWN one-ring bank u_ref (u_ro, the 16 PUF/sensor rings, keeps its
//     netlist and locked placement), is a differential REFERENCE ring (sensor_r3): the detector input is
//     B0 + 2^15 - 16 * R0, R0 = the reference ring's count over the op (per-op data: DIAG-gated
//     0x0354). The offset keeps it positive (the calibration median is unsigned; on silicon
//     B0 ~ 16 R0, so the plain difference sits around 0).
// (c) blk_sel (0x00C4, CM block = 11 << blk_sel ops) is writable only until the first CALIB of
//     this programming is accepted; the CALIB arg must repeat it, and the detector takes the
//     block size from the accepted (authenticated) arg.
// (d) A per-programming nonce `pnonce` (0x00C8 high, 0x00CC low; 0 until locked) is folded from
//     the reference ring's counts at the PUF stop-then-read points, and locks at the KDF done only
//     if that source passed its health test (0x00C4 bit 3 = pn_lock). A CALIB must carry the
//     locked nonce (rec_r3); with no lock every CALIB is refused and the output stays closed.
//     A calibration made for another programming loads only if that programming drew the same
//     nonce: how unlikely that is depends on the ring's jitter (MEASURED-HW, L-07), not on RTL.
`timescale 1ns/1ps
`include "security_pkg.sv"

module r3_core #(
    parameter bit ENROL    = 1'b0,
    // KEY_GUARD = 0 exists ONLY to build the key-readback MUTATION CONTROL bitstream: it
    // exposes the data key k_aes at 0x00A0..0x00BC. Every deployable build keeps it 1.
    parameter bit KEY_GUARD = 1'b1,
    parameter int HOLD     = 8,
    parameter int PUF_LOG2 = 18,
    parameter int PUF_SUB_LOG2 = 10,             // PUF stop-then-read sub-window (sensor_r3)
    parameter int N_WASTE  = 800,
    parameter logic [31:0] BUILD_ID = 32'h0
) (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        bus_req,
    input  logic        bus_we,
    input  logic [15:0] bus_addr,
    input  logic [31:0] bus_wdata,
    output logic [31:0] bus_rdata,
    output logic        bus_err,
    output logic [3:0]  state_o,
    output logic        alarm_o,
    input  logic [135:0] sim_rate         // R3_SIM only (ro_bank model; [135:128] = reference ring)
`ifdef R3_FORMAL
    , output logic f_pend_valid, f_judged, f_both, f_out_open, f_aes_zap, f_data_go,
      f_run_data, f_quiet, f_keys_ready, f_zero_aes, f_data_op, f_diag_open, f_x_diag, f_x_diag_open,
      f_calibrated, f_op_hit, f_cm_last, f_con_ok, f_cm_mode,
      f_x_calib, f_pn_lock, f_pn_hok, f_blk_lock, f_ref_smp, f_puf_start, f_kdf_done,
      output logic [13:0] f_ref_sub,
      output logic [1:0] f_blk_sel, f_blk_cal, f_x_cal_blk,
      output logic [63:0] f_pnonce, f_x_cal_pnonce,
      output logic [3:0] f_state,
      output logic [31:0] f_ct_released,
      output logic [127:0] f_ct_reg, f_pend_ct     // formal observation only (never built)
`endif
);
    // ================================================================= register-file state
    logic        wl_en, stim_req, go_pulse, doorbell, cap_arm;
    logic [127:0] pt_host;
    logic [63:0] helper;
    logic        helper_hi_w, helper_locked;
    logic [423:0] mbox;
    logic [47:0] cyc, stim_ts, alarm_ts, gate_ts;
    logic [31:0] ops_done, ct_released, ct_suppressed;

    // ================================================================= blocks
    logic [3:0]  state;
    logic        puf_start, kdf_start, clear_hist, out_open, run_data, zero_aes,
                 aes_zap, cm_mode, quiet, alarm_entry, refuse;
    logic        helper_ok, puf_done_s, puf_busy, puf_r_done;
    logic [511:0] puf_cnt;
    logic [23:0] response;
    logic        resp_clr;
    logic [255:0] k_aes, k_schr, k_ctl, k_senc;
    logic        kdf_busy, kdf_done, keys_ready;
    logic        kdf_go, kdf_pending;
    logic        rec_req, rec_gnt, rec_start, rec_busy, frame_ready, ack_ready, ctl_ignored;

    // ---- RO bank + sensor
    logic        ring_en;
    logic [16*14-1:0] ro_cnt, ro_snap;
    logic [15:0]      ro_snap_ack;
    logic [13:0]      ref_cnt, ref_snap;          // C-08 (b): the reference ring (u_ref)
    logic             ref_snap_ack;
    logic             ro_snap_req;
    // A-R3-3: the counters count only in REAL-round windows (and in PUF mode). real_rnd is
    // delayed 2 clks to line up with the snapshot request (round_tick -> sensor -> snap_req), so
    // between two snapshots exactly one real round's HOLD cycles are counted, CM on or off.
    logic        real_rnd, rr_q, cnt_gate;
    always_ff @(posedge clk or negedge rst_n)
        if (!rst_n) begin rr_q <= 1'b0; cnt_gate <= 1'b0; end
        else begin rr_q <= real_rnd; cnt_gate <= rr_q || puf_busy; end
    ro_bank_r3 u_ro (.clk, .rst_n, .enable(ring_en), .count_en(cnt_gate), .cnt(ro_cnt),
                     .snap_req(ro_snap_req), .snap(ro_snap), .snap_ack(ro_snap_ack),
                     .sim_rate(sim_rate[127:0]), .sim_ro_clk(16'h0));
    // same enable, count gate and snapshot request as the bank: it counts the same clks
    ro_bank_r3 #(.N_RO(1)) u_ref (.clk, .rst_n, .enable(ring_en), .count_en(cnt_gate), .cnt(ref_cnt),
                     .snap_req(ro_snap_req), .snap(ref_snap), .snap_ack(ref_snap_ack),
                     .sim_rate(sim_rate[135:128]), .sim_ro_clk(1'b0));

    logic        aes_start, aes_done, aes_busy, round_tick;
    logic [3:0]  round_idx;
    logic [5:0]  dummies, dummies_last;
    logic        op_cm, cm_last;            // the op in flight / last completed op ran with dummy rounds
    logic        rk_loaded;
    logic [127:0] aes_ct, aes_pt;
    logic [255:0] aes_key;
    logic        aes_cm;
    logic        data_op;                      // the op in flight is a data op (measured)
    // the count of the LAST COMPLETED data op only: a live count would step during an op and mark the
    // dummy rounds in time (A-R3-3)
    always_ff @(posedge clk or negedge rst_n)
        if (!rst_n) begin dummies_last <= '0; cm_last <= 1'b0; end
        else if (aes_done && data_op) begin dummies_last <= dummies; cm_last <= op_cm; end
    logic        x_valid;
    logic [3:0]  x_idx;
    logic [15:0] x;
    logic [17:0] ref_tot;
    logic        ref_smp;
    logic [13:0] ref_sub;                   // sensor_r3 CW = 14 (r3_core RCW)
    sensor_r3 #(.PUF_LOG2(PUF_LOG2), .SUB_LOG2(PUF_SUB_LOG2)) u_sens (
        .clk, .rst_n, .cnt({ref_cnt, ro_cnt}), .snap_req(ro_snap_req), .snap({ref_snap, ro_snap}),
        .snap_ack({ref_snap_ack, ro_snap_ack}), .ring_en,
        .op_start(aes_start && !rec_gnt), .round_tick(round_tick && data_op),
        .op_done(aes_done && data_op), .op_abort(aes_zap),
        .x_valid, .x_idx, .x, .ref_tot, .ref_smp, .ref_sub,
        .puf_start, .puf_clr(resp_clr && !ENROL), .puf_busy, .puf_done(puf_done_s),
        .puf_cnt);

    // ---- features + detector
    logic        v_valid, cap_full;
    logic [159:0] vec, cap_vec;
    logic [639:0] last4;
    logic [63:0] seq, cap_seq;
    logic [223:0] cap_x;
    feat_r3 u_feat (.clk, .rst_n, .x_valid, .x_idx, .x, .abort(aes_zap), .v_valid, .vec,
                    .last4, .seq, .cap_arm, .cap_full, .cap_x, .cap_vec, .cap_seq);

    logic        x_calib;
    logic [31:0] x_cal_median, x_cal_mad;
    logic [7:0]  x_cal_k1, x_cal_w, x_cal_n, x_cal_q;
    logic [15:0] x_cal_se2, x_cal_sr2;
    logic [31:0] x_cal_con;
    logic        calibrated, con_ok, judged, both, op_hit, op_det, margin_q;
    logic        ev_push, ev_cm, ev_r1, ev_blk, ev_mq;
    logic [5:0]  ev_t;
    logic signed [23:0] ev_d;
    logic signed [27:0] ev_s;
    logic [30:0] ev_v;
    logic [1:0]  det_state, severity;
    logic [31:0] thr, last_dev, dbg_hist;
    logic [7:0]  dbg_wpos, dbg_mwin;
    // C-08 (b): differential detector input. ref_tot is final when the op's vector completes
    // (its last window lands with x[13]) and holds until the next measured op starts.
    localparam logic signed [31:0] REF_OFS = 32'sd32768;
    wire signed [31:0] b0_diff = $signed(vec[159:128]) + REF_OFS - $signed({10'h0, ref_tot, 4'h0});
    logic [17:0] ref_last;                    // R0 of the last completed vector (DIAG-gated)
    always_ff @(posedge clk or negedge rst_n)
        if (!rst_n) ref_last <= '0; else if (v_valid) ref_last <= ref_tot;
    logic [1:0]  blk_sel, blk_cal, x_cal_blk;
    logic        blk_lock;
    wire  [1:0]  blk_det = blk_cal;           // the detector's block select: the accepted CALIB's
    detector_r3 u_det (.clk, .rst_n, .cal_load(x_calib), .blk_sel(blk_det), .cal_median(x_cal_median),
        .cal_mad(x_cal_mad), .cal_k1(x_cal_k1), .cal_w(x_cal_w), .cal_n(x_cal_n),
        .cal_q(x_cal_q), .cal_se2(x_cal_se2), .cal_sr2(x_cal_sr2), .cal_con(x_cal_con), .v_valid, .b0(b0_diff),
        .v_cm(cm_last), .v_t(dummies_last), .clear_hist, .calibrated, .con_ok, .judged, .both, .op_hit, .op_det, .det_state, .severity, .margin_q, .thr, .last_dev, .dbg_hist, .dbg_wpos, .dbg_mwin,
        .ev_push, .ev_cm, .ev_r1, .ev_blk, .ev_mq, .ev_t, .ev_d, .ev_s, .ev_v);

    // ---- PUF + KDF
    puf_r3 u_puf (.clk, .rst_n, .helper, .helper_ok, .cnt(puf_cnt), .start(puf_done_s),
                  .clear(resp_clr), .done(puf_r_done), .response);

    hkdf_r3 u_kdf (.clk, .rst_n, .start(kdf_go), .response, .k_aes, .k_schr, .k_ctl, .k_senc,
                   .busy(kdf_busy), .done(kdf_done), .zeroize_aes(zero_aes));
    // the FSM's PUF_READ ends when the response is made; the KDF starts on that response
    always_ff @(posedge clk or negedge rst_n)
        if (!rst_n) begin kdf_pending <= 1'b0; keys_ready <= 1'b0; resp_clr <= 1'b0; end
        else begin
            resp_clr <= kdf_done;               // response + raw totals die with the KDF
            if (kdf_start) begin kdf_pending <= 1'b1; keys_ready <= 1'b0; end
            if (kdf_go) kdf_pending <= 1'b0;
            if (kdf_done) keys_ready <= 1'b1;
        end
    assign kdf_go = kdf_pending && !kdf_busy;

    // ---- C-08 (d): per-programming nonce. Its entropy is the reference ring's jitter, read ONLY at
    // the PUF stop-then-read points (rings stopped + settled: the static path's timing assumption
    // holds; never a running read). Each counted sub-window's reference count is folded into a
    // 64-bit LFSR (the reset constant is only its starting state). The nonce locks at the KDF done
    // only if the source passed its health test: a full PUF run of samples (NSMP), none 0 (ring
    // dead or stuck stopped) and >= NCHG sample-to-sample changes (jitter seen). Otherwise it never locks this
    // programming: every CALIB is refused and the output stays shut (fail closed; P11). Locked, it
    // never changes (a CLEAR re-derive keeps it) and is never 0, so a pre-rebuild arg (0) fails.
    // Distinctness across programmings is a physical property: MEASURED-HW (L-07), not provable here.
`ifdef R3_FORMAL
    // formal abstraction (r3.sby core tasks): the sensor is cut (ref_smp / ref_sub free), so only the
    // sample count matters; a 4-sample run keeps the lock reachable inside the bounded depths
    localparam int NSMP = 4;
`else
    localparam int NSMP = 1 << (PUF_LOG2 - PUF_SUB_LOG2);
`endif
    localparam int RCW  = 14;                        // sensor_r3 CW: ref_sub width
    localparam int NCHG = (NSMP >= 32) ? NSMP / 32 : 1;   // changes needed: 8 of 255 pairs at 256 samples
    if (PUF_LOG2 <= PUF_SUB_LOG2) begin : g_bad_nsmp
        $error("r3_core: the nonce health test needs >= 2 PUF sub-windows (PUF_LOG2 > PUF_SUB_LOG2)");
    end
    logic [63:0] pnonce;
    /* verilator lint_off UNUSEDSIGNAL */
    logic [63:0] x_cal_pnonce;              // the accepted arg's nonce: observed by P11 only
    /* verilator lint_on UNUSEDSIGNAL */
    logic        pn_lock, pn_dead;
    logic [$clog2(NSMP+1)-1:0] pn_n, pn_chg;
    logic [RCW-1:0] pn_last;
    localparam logic [$clog2(NSMP+1)-1:0] PN_FULL = ($clog2(NSMP+1))'(NSMP);
    localparam logic [$clog2(NSMP+1)-1:0] PN_CHG  = ($clog2(NSMP+1))'(NCHG);
    // healthy = the LAST full PUF run: NSMP samples, none 0, >= NCHG sample-to-sample changes
    wire         pn_hok = (pn_n == PN_FULL) && !pn_dead && (pn_chg >= PN_CHG);
    always_ff @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            pnonce <= 64'h9E37_79B9_7F4A_7C15; pn_lock <= 1'b0;
            pn_n <= '0; pn_dead <= 1'b0; pn_chg <= '0; pn_last <= '0;
        end else if (!pn_lock) begin
            if (kdf_done && pn_hok) begin pn_lock <= 1'b1; if (pnonce == '0) pnonce <= 64'h1; end
            else begin
                // health is judged per PUF run (a re-run after a failed one starts clean); the
                // fold keeps every sample of every run
                if (puf_start) begin pn_n <= '0; pn_dead <= 1'b0; pn_chg <= '0; end
                else if (ref_smp) begin
                    if (pn_n != PN_FULL) pn_n <= pn_n + 1'b1;
                    if (ref_sub == '0) pn_dead <= 1'b1;
                    if (pn_n != '0 && ref_sub != pn_last && pn_chg != PN_FULL) pn_chg <= pn_chg + 1'b1;
                end
                if (ref_smp) begin
                    pnonce <= {pnonce[62:0], pnonce[63] ^ pnonce[62] ^ pnonce[60] ^ pnonce[59]}
                              ^ {{(64-RCW){1'b0}}, ref_sub};
                    pn_last <= ref_sub;
                end
            end
        end

    // ---- C-08 (c): the block select. The register locks at the first accepted CALIB; the
    // detector's size is the accepted arg's (equal to the register when it was accepted).
    always_ff @(posedge clk or negedge rst_n)
        if (!rst_n) begin blk_lock <= 1'b0; blk_cal <= '0; end
        else if (x_calib) begin blk_lock <= 1'b1; blk_cal <= x_cal_blk; end

    // ---- C-08 (a): XADC die temperature (public)
    logic [11:0] xadc_temp;
    logic [15:0] xadc_cnt;
    xadc_r3 u_xadc (.clk, .rst_n, .temp(xadc_temp), .t_cnt(xadc_cnt));

    // ---- secure FSM
    logic x_verdict, x_clear;
    logic [7:0] x_verdict_code;
    fsm_r3 u_fsm (.clk, .rst_n, .helper_set(helper_locked && helper_ok), .puf_done(puf_r_done),
        .kdf_done, .calibrated, .con_ok, .both, .margin_q, .x_verdict, .x_verdict_code, .x_clear,
        .state, .puf_start, .kdf_start, .clear_hist, .out_open, .run_data,
        .zero_aes, .aes_zap, .cm_mode, .quiet, .alarm_entry, .refuse);
    assign state_o = state;
    assign alarm_o = zero_aes;

    // ---- record / control engine
    logic [255:0] rec_key;
    logic [127:0] rec_pt;
    logic [255:0] cfg_digest;
    logic [1631:0] frame_body;
    logic [127:0] frame_tag, ack_tag;
    logic [119:0] ack_body;
    logic [63:0] counter;
    logic [15:0] failed_unlock;
    logic [1:0]  ctl_state;
    always_comb case (state)
        4'd4:              ctl_state = 2'd1;   // TRUSTED  -> NORMAL
        4'd5:              ctl_state = 2'd2;   // DEGRADED -> MITIGATING
        4'd6, 4'd7, 4'd8:  ctl_state = 2'd3;   // ALARM/QUARANTINED/REVOKED -> LOCKED
        default:           ctl_state = 2'd0;   // BOOT..UNCAL -> NONE
    endcase
    rec_r3 u_rec (.clk, .rst_n, .k_aes, .k_schr, .k_ctl, .k_senc, .keys_ready, .aes_req(rec_req), .aes_gnt(rec_gnt), .aes_abort(aes_zap), .aes_start(rec_start),
        .aes_key(rec_key), .aes_pt(rec_pt), .aes_ct, .aes_done(aes_done && rec_gnt),
        .mbox, .doorbell, .dev_state(state), .last4, .window_seq(seq), .det_state, .severity,
        .controller_state(ctl_state), .tamper(1'b0), .x_verdict, .x_verdict_code, .x_clear,
        .x_calib, .x_cal_median, .x_cal_mad, .x_cal_k1, .x_cal_w, .x_cal_n, .x_cal_q, .x_cal_se2, .x_cal_sr2, .x_cal_con,
        .x_cal_blk, .x_cal_pnonce, .pnonce, .pn_lock, .blk_sel,
        .x_diag, .x_diag_open, .refuse,
        .cfg_digest, .frame_body, .frame_tag, .frame_ready, .ack_body, .ack_tag,
        .ack_ready, .counter, .failed_unlock_count(failed_unlock), .busy(rec_busy),
        .ctl_ignored);

    // ================================================================= AES + arbitration
    // The record engine owns the core whenever it asks and no data op is in flight.
    logic [127:0] lfsr;
    wire          lfsr_fb = lfsr[127] ^ lfsr[125] ^ lfsr[100] ^ lfsr[98] ^ ro_cnt[0] ^ ro_cnt[14];
    logic         pend_valid;
    logic [127:0] pend_ct, ct_reg, pt_lfsr;
    logic         data_go;

    always_ff @(posedge clk or negedge rst_n)
        if (!rst_n) rec_gnt <= 1'b0;
        else if (!rec_gnt) rec_gnt <= rec_req && !aes_busy && !aes_start && !data_op;
        else if (!rec_req) rec_gnt <= 1'b0;

    wire kaes_valid = keys_ready && !zero_aes;
    // the one declassified bit of key evidence (design correction 2026-10-16)
    (* keep *) wire key_is_zero = (k_aes == '0);
    // C-08 (d): no data op before the nonce locked (a programming whose nonce source failed runs none)
    assign data_go = run_data && !quiet && kaes_valid && !rec_gnt && !rec_req && !aes_busy
                  && !data_op && !pend_valid && (wl_en || go_pulse) && pn_lock;

    assign aes_start = rec_gnt ? rec_start : data_go;
    assign aes_key   = rec_gnt ? rec_key : k_aes;
    assign aes_pt    = rec_gnt ? rec_pt  : (wl_en ? pt_lfsr : pt_host);
    assign aes_cm    = rec_gnt ? 1'b0    : cm_mode;

    aes256_r3 #(.HOLD(HOLD)) u_aes (.clk, .rst_n, .start(aes_start), .key(aes_key),
        .pt(aes_pt), .cm_mode(aes_cm), .lfsr_seed(lfsr), .zeroize(aes_zap), .ct(aes_ct),
        .done(aes_done), .busy(aes_busy), .round_tick, .round_idx, .dummies, .real_rnd, .rk_loaded);

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            lfsr <= 128'h0123_4567_89AB_CDEF_FEDC_BA98_7654_3211; pt_lfsr <= 128'h1;
            data_op <= 1'b0; op_cm <= 1'b0; pend_valid <= 1'b0; pend_ct <= '0; ct_reg <= '0;
            ops_done <= '0; ct_released <= '0; ct_suppressed <= '0;
        end else begin
            lfsr <= {lfsr[126:0], lfsr_fb};
            if (data_go) begin
                data_op <= 1'b1;
                op_cm   <= cm_mode;                   // = aes_cm, latched by the core at start
                pt_lfsr <= {pt_lfsr[126:0], pt_lfsr[127] ^ pt_lfsr[125] ^ pt_lfsr[100] ^ pt_lfsr[98]};
            end
            if (aes_zap) begin
                data_op <= 1'b0; pend_valid <= 1'b0; pend_ct <= '0; ct_reg <= '0;
            end else begin
                if (aes_done && data_op) begin
                    data_op <= 1'b0; pend_valid <= 1'b1; pend_ct <= aes_ct;
                    ops_done <= ops_done + 32'd1;
                end
                if (judged && pend_valid) begin
                    pend_valid <= 1'b0; pend_ct <= '0;
                    if (out_open && !both && !op_hit) begin
                        ct_reg <= pend_ct; ct_released <= ct_released + 32'd1;
                    end else begin
                        ct_suppressed <= ct_suppressed + 32'd1;
                    end
                end
            end
        end
    end

    // ================================================================= stimulus + timestamps
    logic stim_on, stim_q, gate_q;
    logic [47:0] sup_ts;                      // first CM per-op-gate suppression after the onset
    logic        sup_arm;
    assign stim_on = stim_req && !quiet;
    logic waster_alive_raw;
    (* ASYNC_REG = "TRUE" *) logic [1:0] alive_s;
    wire  waster_alive = alive_s[1];
    waster_r3 #(.N(N_WASTE)) u_waste (.enable(stim_on), .alive(waster_alive_raw));
    always_ff @(posedge clk) alive_s <= {alive_s[0], waster_alive_raw};
    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            cyc <= '0; stim_ts <= '0; alarm_ts <= '0; gate_ts <= '0; stim_q <= 1'b0; gate_q <= 1'b0;
            sup_ts <= '0; sup_arm <= 1'b0;
        end else begin
            cyc    <= cyc + 48'd1;
            stim_q <= stim_on;
            gate_q <= out_open;
            if (stim_on && !stim_q) begin stim_ts <= cyc; sup_ts <= '0; sup_arm <= 1'b1; end
            // A-R3-3b observation (diag-gated): when the per-op gate first held back an op's ciphertext
            // (a judged hit that alone held back an otherwise-released ciphertext; not a fail-closed hold)
            else if (sup_arm && judged && pend_valid && op_det && out_open && !both && !aes_zap) begin
                sup_ts <= cyc; sup_arm <= 1'b0;
            end
            if (alarm_entry)        alarm_ts <= cyc;
            if (gate_q && !out_open) gate_ts <= cyc;
        end
    end

    // ================================================================= diag gate + event counters
    logic        x_diag, x_diag_open, diag_open, margin_q_d;
    logic [31:0] alarm_cnt, margin_cnt;       // sticky until reset: entries into ALARM / margin_q
    always_ff @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            diag_open <= 1'b0; margin_q_d <= 1'b0; alarm_cnt <= '0; margin_cnt <= '0;
        end else begin
            // closes on ALARM entry and stays shut in REVOKED (a frame opened before them must not
            // keep per-op data readable through them)
            if (alarm_entry || state == 4'd8) diag_open <= 1'b0;
            else if (x_diag) diag_open <= x_diag_open;
            margin_q_d <= margin_q;
            if (alarm_entry && alarm_cnt != '1) alarm_cnt <= alarm_cnt + 32'd1;
            if (margin_q && !margin_q_d && margin_cnt != '1) margin_cnt <= margin_cnt + 32'd1;
        end

    // ================================================================= freeze buffer
    // Read only while diag_open. Every judged op writes one 16-word record into a 64-entry ring; the ring
    // freezes on ALARM entry or margin quarantine (first one wins, until reset). Record words:
    //  0 seq  1 cyc[31:0]  2 {cyc[47:32], 2'b0, mask of x_idx seen}  3..9 x[0..13] (x[2i] high)
    // 10 B0  11 last_dev  12 hist  13 {wpos, mwin, state, det_state, severity, margin_q, both, nx}
    // 14 B1  15 ops_done. x/mask/nx are the sensor stream since the previous judged op.
    logic [31:0] fz_rdata, fz_status, fz_count;
    logic [511:0] fz_mem [64];
    logic [223:0] dx;
    logic [13:0]  dmask;
    logic [5:0]   dn;
    logic [5:0]   fz_wp;
    logic [31:0]  fz_cnt;
    logic         fz_frozen, fz_by_q;
    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            dx <= '0; dmask <= '0; dn <= '0; fz_wp <= '0; fz_cnt <= '0;
            fz_frozen <= 1'b0; fz_by_q <= 1'b0;
        end else begin
            if (x_valid) begin
                dx[223 - 16*x_idx -: 16] <= x;
                dmask[x_idx] <= 1'b1;
                if (dn != 6'h3F) dn <= dn + 6'd1;
            end
            if (judged && !fz_frozen) begin
                fz_wp  <= fz_wp + 6'd1;
                fz_cnt <= fz_cnt + 32'd1;
            end
            if (judged) begin dmask <= '0; dn <= '0; end
            if (!fz_frozen && (alarm_entry || margin_q)) begin
                fz_frozen <= 1'b1; fz_by_q <= !alarm_entry;
            end
        end
    end
    always_ff @(posedge clk)
        if (judged && !fz_frozen)
            fz_mem[fz_wp] <= {seq[31:0], cyc[31:0], cyc[47:32], 2'b0, dmask, dx,
                              vec[159:128], last_dev, dbg_hist, dbg_wpos, dbg_mwin,
                              state, det_state, severity, margin_q, both, dn,
                              vec[127:96], ops_done};
    wire [511:0] fz_ent = fz_mem[bus_addr[11:6]];
    // fz_mem has no reset: an entry not written since reset (fz_cnt counts from 0, fz_wp from 0)
    // reads 0, so no record of a previous boot is ever returned
    wire         fz_live = (fz_cnt > 32'd63) || ({26'h0, bus_addr[11:6]} < fz_cnt);
    assign fz_rdata  = fz_live ? fz_ent[511 - 32*bus_addr[5:2] -: 32] : 32'h0;
    // the oldest entry is at fz_wp once the ring has wrapped (fz_cnt >= 64)
    assign fz_status = {fz_frozen, fz_by_q, 24'h0, fz_wp};
    assign fz_count  = fz_cnt;              // records written (judged ops before the freeze)

    // ================================================================= provenance event ring (A-R3-4 b)
    // Every judgement that is an event -- a judged CM per-op gate hit (op_det), a rung-1 push
    // (CM off: the op; CM on: the block), a margin_q rise, or both rungs (ALARM) -- writes one
    // 8-word entry into a 16-entry ring (oldest overwritten; ev_cnt counts every event, so a
    // reader sees any it missed). Read only while diag_open (per-op functions of B0: P7, P2F).
    // Words: 0 op index (ops_done)  1 {op_det, r1, blk, mq, both, cm, 2'b0, T[5:0], state, 14'h0}
    //        2 d (Q.8, sign-extended)  3 S (Q.8, block end else 0)  4 V / v(T) / var_off (Q8.8)  5..7 0
    logic [159:0] ev_mem [16];
    logic [31:0]  ev_cnt, ev_rdata;
    wire          ev_hit = judged && (op_det || ev_r1 || ev_mq || both);
    always_ff @(posedge clk or negedge rst_n)
        if (!rst_n) ev_cnt <= '0;
        else if (ev_hit && ev_cnt != '1) ev_cnt <= ev_cnt + 32'd1;
    always_ff @(posedge clk)
        if (ev_hit && ev_cnt != '1)
            ev_mem[ev_cnt[3:0]] <= {ops_done, op_det, ev_r1, ev_blk, ev_mq, both, ev_cm, 2'b0, ev_t,
                                    state, 14'h0, {{8{ev_d[23]}}, ev_d}, {{4{ev_s[27]}}, ev_s},
                                    {1'h0, ev_v}};
    wire [159:0] ev_ent  = ev_mem[bus_addr[8:5]];
    // ev_mem has no reset: an entry not written since reset reads 0 (as the freeze ring)
    wire         ev_live = (ev_cnt > 32'd15) || ({28'h0, bus_addr[8:5]} < ev_cnt);
    assign ev_rdata = (ev_live && bus_addr[4:2] < 3'd5) ? ev_ent[159 - 32*bus_addr[4:2] -: 32] : 32'h0;

`ifdef R3_FORMAL
    assign f_pend_valid = pend_valid; assign f_judged = judged; assign f_both = both;
    assign f_out_open = out_open; assign f_aes_zap = aes_zap; assign f_data_go = data_go;
    assign f_run_data = run_data; assign f_quiet = quiet; assign f_keys_ready = keys_ready;
    assign f_zero_aes = zero_aes; assign f_data_op = data_op;
    assign f_ct_reg = ct_reg; assign f_pend_ct = pend_ct;
    assign f_diag_open = diag_open; assign f_x_diag = x_diag; assign f_x_diag_open = x_diag_open;
    assign f_calibrated = calibrated; assign f_op_hit = op_hit; assign f_cm_last = cm_last;
    assign f_con_ok = con_ok; assign f_cm_mode = cm_mode; assign f_state = state;
    assign f_ct_released = ct_released;
    assign f_x_calib = x_calib; assign f_pn_lock = pn_lock; assign f_pn_hok = pn_hok;
    assign f_ref_smp = ref_smp; assign f_ref_sub = ref_sub; assign f_puf_start = puf_start; assign f_kdf_done = kdf_done; assign f_blk_lock = blk_lock;
    assign f_blk_sel = blk_sel; assign f_blk_cal = blk_det; assign f_x_cal_blk = x_cal_blk;
    assign f_pnonce = pnonce; assign f_x_cal_pnonce = x_cal_pnonce;
`endif

    // ================================================================= register file
    localparam logic [31:0] ID = 32'h5233_0001;
    logic [31:0] status_w;
    // diag_open clears one cycle after ALARM entry / REVOKED (alarm_entry is registered): mask those cycles too
    wire         diag_ok = diag_open && !alarm_entry && state != 4'd8;
    // det_state / severity are per-op functions of B0: public only while diag_open
    wire [1:0] det_pub = diag_ok ? det_state : 2'd0;
    wire [1:0] sev_pub = diag_ok ? severity : 2'd0;
    assign status_w = {cm_mode, out_open, calibrated, keys_ready, helper_ok, helper_locked,
                       det_pub, sev_pub, margin_q, waster_alive, frame_ready, ack_ready,
                       rec_busy, cap_full, ctl_ignored, kdf_busy, puf_busy, pend_valid,
                       wl_en, stim_on, 6'h0, state};

    function automatic logic [31:0] word_of(input logic [1631:0] v, input int w);
        return v[1631 - 32*w -: 32];
    endfunction
    wire [1759:0] frame_all = {frame_body, frame_tag};          // 220 bytes = 55 words
    wire [255:0]  ack_all   = {ack_body, ack_tag, 8'h0};        // 31 bytes + 1 pad = 8 words

    // Per-op sensor data (capture x/vec, last_dev, freeze ring + status): ONE gated word. It is
    // the only path of these values to the bus (formal P2F cuts here; P7 proves the gate).
    logic        diag_hit;
    logic [31:0] diag_rdata;
    always_comb begin
        diag_hit = 1'b1;
        diag_rdata = 32'h0;
        if (bus_addr >= 16'h0300 && bus_addr < 16'h0338)
            diag_rdata = {16'h0, cap_x[223 - 16*((bus_addr - 16'h0300) >> 2) -: 16]};
        else if (bus_addr >= 16'h0340 && bus_addr < 16'h0354)
            diag_rdata = cap_vec[159 - 32*((bus_addr - 16'h0340) >> 2) -: 32];
        else if (bus_addr >= 16'h1000 && bus_addr < 16'h2000)
            diag_rdata = fz_rdata;
        else if (bus_addr == 16'h0058) diag_rdata = last_dev;
        else if (bus_addr == 16'h0098) diag_rdata = fz_status;
        else if (bus_addr == 16'h009C) diag_rdata = fz_count;
        else if (bus_addr == 16'h00F0) diag_rdata = sup_ts[31:0];
        else if (bus_addr == 16'h00F4) diag_rdata = {16'h0, sup_ts[47:32]};
        else if (bus_addr >= 16'h0600 && bus_addr < 16'h0800) diag_rdata = ev_rdata;
        else if (bus_addr == 16'h00F8) diag_rdata = ev_cnt;
        else if (bus_addr == 16'h0354) diag_rdata = {14'h0, ref_last};
        else diag_hit = 1'b0;
        if (!diag_ok) diag_rdata = 32'h0;
    end

    always_comb begin
        bus_rdata = 32'h0;
        bus_err   = 1'b0;
        if (diag_hit) begin
            if (diag_ok) bus_rdata = diag_rdata; else bus_err = 1'b1;
        end
        else if (bus_addr >= 16'h0200 && bus_addr < 16'h02DC)
            bus_rdata = frame_all[1759 - 32*((bus_addr - 16'h0200) >> 2) -: 32];
        else if (bus_addr >= 16'h0140 && bus_addr < 16'h0160)
            bus_rdata = ack_all[255 - 32*((bus_addr - 16'h0140) >> 2) -: 32];
        else if (bus_addr >= 16'h0360 && bus_addr < 16'h0380)
            bus_rdata = cfg_digest[255 - 32*((bus_addr - 16'h0360) >> 2) -: 32];
        else if (bus_addr >= 16'h0060 && bus_addr < 16'h0070)
            bus_rdata = out_open ? ct_reg[127 - 32*((bus_addr - 16'h0060) >> 2) -: 32] : 32'h0;
        else if (bus_addr >= 16'h0070 && bus_addr < 16'h0080)
            bus_rdata = pt_host[127 - 32*((bus_addr - 16'h0070) >> 2) -: 32];
        else if (!KEY_GUARD && bus_addr >= 16'h00A0 && bus_addr < 16'h00C0)
            bus_rdata = k_aes[255 - 32*((bus_addr - 16'h00A0) >> 2) -: 32];   // MUTANT ONLY
        else if (ENROL && bus_addr >= 16'h0400 && bus_addr < 16'h0440)
            bus_rdata = puf_cnt[32*((bus_addr - 16'h0400) >> 2) +: 32];
        else case (bus_addr)
            16'h0000: bus_rdata = ID;
            16'h0004: bus_rdata = {ENROL, !KEY_GUARD, 2'h0, 4'(HOLD), BUILD_ID[23:0]};
            16'h0008: bus_rdata = status_w;
            16'h000C: bus_rdata = cyc[31:0];
            16'h0010: bus_rdata = {16'h0, cyc[47:32]};
            16'h0014: bus_rdata = {31'h0, key_is_zero};
            16'h0018: bus_rdata = counter[31:0];
            16'h001C: bus_rdata = counter[63:32];
            16'h0020: bus_rdata = {failed_unlock, 10'h0, dummies_last};
            16'h0024: bus_rdata = ops_done;
            16'h0028: bus_rdata = ct_released;
            16'h002C: bus_rdata = ct_suppressed;
            16'h0030: bus_rdata = {30'h0, stim_req, wl_en};
            16'h0034: bus_rdata = stim_ts[31:0];
            16'h0038: bus_rdata = alarm_ts[31:0];
            16'h003C: bus_rdata = gate_ts[31:0];
            16'h0040: bus_rdata = helper[63:32];
            16'h0044: bus_rdata = helper[31:0];
            16'h004C: bus_rdata = status_w;
            16'h0054: bus_rdata = seq[31:0];
            16'h005C: bus_rdata = thr;
            16'h0084: bus_rdata = {16'h0, stim_ts[47:32]};
            16'h0088: bus_rdata = {16'h0, alarm_ts[47:32]};
            16'h008C: bus_rdata = {16'h0, gate_ts[47:32]};
            16'h0090: bus_rdata = cap_seq[31:0];
            16'h0094: bus_rdata = {31'h0, rk_loaded};   // 1 bit: a round key is loaded
            16'h00E0: bus_rdata = alarm_cnt;
            16'h00E4: bus_rdata = margin_cnt;
            16'h00E8: bus_rdata = seq[63:32];
            16'h00EC: bus_rdata = {31'h0, diag_open};
            16'h00C0: bus_rdata = {xadc_cnt, 4'h0, xadc_temp};
            16'h00C4: bus_rdata = {28'h0, pn_lock, blk_lock, blk_sel};   // pn_lock: nonce source passed
            16'h00C8: bus_rdata = pn_lock ? pnonce[63:32] : 32'h0;
            16'h00CC: bus_rdata = pn_lock ? pnonce[31:0] : 32'h0;
            default:  bus_err = 1'b1;
        endcase
        // writes are judged by the WRITE map (write-only regs have no read decode)
        if (bus_we)
            bus_err = !((bus_addr >= 16'h0100 && bus_addr < 16'h0138)
                     || (bus_addr >= 16'h0070 && bus_addr < 16'h0080)
                     || bus_addr inside {16'h0030, 16'h0040, 16'h0044, 16'h0048, 16'h0050, 16'h0080, 16'h00C4});
    end

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            wl_en <= 1'b0; stim_req <= 1'b0; go_pulse <= 1'b0; doorbell <= 1'b0; cap_arm <= 1'b0;
            pt_host <= '0; helper <= '0; helper_hi_w <= 1'b0; helper_locked <= 1'b0; mbox <= '0;
            blk_sel <= '0;
        end else begin
            doorbell <= 1'b0; cap_arm <= 1'b0;
            if (data_go) go_pulse <= 1'b0;
            if (bus_req && bus_we) begin
                if (bus_addr >= 16'h0100 && bus_addr < 16'h0138) begin
                    // mailbox: 14 words, 424 bits used (word 13 low 16 bits dropped)
                    for (int w = 0; w < 14; w++)
                        if (((bus_addr - 16'h0100) >> 2) == w) begin
                            if (w < 13) mbox[423 - 32*w -: 32] <= bus_wdata;
                            else        mbox[7:0] <= bus_wdata[31:24];
                        end
                end else if (bus_addr >= 16'h0070 && bus_addr < 16'h0080) begin
                    pt_host[127 - 32*((bus_addr - 16'h0070) >> 2) -: 32] <= bus_wdata;
                end else case (bus_addr)
                    16'h0030: begin wl_en <= bus_wdata[0]; stim_req <= bus_wdata[1]; end
                    16'h0040: if (!helper_locked) begin helper[63:32] <= bus_wdata; helper_hi_w <= 1'b1; end
                    16'h0044: if (!helper_locked && helper_hi_w) begin
                                  helper[31:0] <= bus_wdata; helper_locked <= 1'b1;
                              end
                    16'h0048: doorbell <= 1'b1;
                    16'h0050: cap_arm  <= 1'b1;
                    16'h0080: go_pulse <= 1'b1;
                    // C-08 (c): also not while a control frame is in flight (its decide and x_calib cycles)
                    16'h00C4: if (!blk_lock && !rec_busy) blk_sel <= bus_wdata[1:0];
                    default: ;
                endcase
            end
        end
    end
endmodule
