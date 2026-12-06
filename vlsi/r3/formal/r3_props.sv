// r3_props.sv — R3 formal properties, re-proved on the R3 RTL (the datapath changed, so
// no V9/R2 proof carries). Same toolchain rules as vlsi/formal: sv2v-normalised DUT,
// immediate assertions in a formal wrapper, no bind.
//
//  r3_keys_fv  = fsm_r3 + hkdf_r3 (its SHA core CUT: hash/done free) + aes256_r3 (full)
//    P1  zeroize (P1-core): (a) the cycle after any ALARM/REVOKED cycle, the data key k_aes
//        is 0 (stated on the FSM state, not on zero_aes, so a zero_aes that drops ALARM fails);
//        (b) the cycle after ALARM/REVOKED entry the AES core holds no round key, no state,
//        no decoy and no ciphertext (the in-use round key is zeroized);
//        (c) the level zeroize zero_aes is asserted in every ALARM/REVOKED cycle (the clear
//        is held for the whole state, so no load can survive it); (d) the cycle after any
//        zero_aes cycle k_aes is 0 (stated on the zeroize itself); (e) zero_aes only in
//        ALARM/REVOKED. Task p1k proves (a)+(c)+(d)+(e) alone.
//        Abstraction (r3.sby, keys model): the KDF's SHA output AND its sequencer (run,
//        wait_sha, step: the load strobe of k_aes) are free every cycle, so a key of any value
//        can be loaded at any time. k_aes, its zeroize clear, its guards and the FSM are RTL.
//        P1-path (two writers of k_aes) is structural, in run_r3_formal.sh.
//    P3  FSM safety: legal encoding only; REVOKED is never left; ALARM is left only to
//        PUF_READ (after an authenticated CLEAR) or REVOKED; ALARM is entered only with a
//        both-rungs verdict (or from an illegal encoding); TRUSTED is entered only from
//        UNCAL with calibration, or from DEGRADED / QUARANTINED on a TRUSTED verdict WITH
//        calibration (A-R3-3b fail-closed fix: no verdict enters TRUSTED uncalibrated).
//    P8  fail closed: out_open == (TRUSTED && calibrated) || (DEGRADED && con_ok), so out_open ->
//        calibrated, and in a CM state out_open -> con_ok (A-R3-5: no CM-on output without a
//        loaded c_on). Here calibrated / con_ok are free inputs (con_ok -> calibrated assumed: the
//        detector's con_ok = calibrated && con_v); r3_core_fv re-proves both on the real detector.
//    P5  reset-clean: out of reset the state is BOOT, the gate is shut, all keys are 0.
//  r3_core_fv  = r3_core with ro_bank, aes256_r3, sha256_r3, hkdf_r3, waster CUT (outputs
//                free: a sound over-approximation of the crypto/sensor values)
//    P6  no ciphertext/data output while ALARM: no release event, the CT register reads
//        0 on the bus, and the pending/CT registers are 0 from the cycle after entry.
//        A-R3-3b: out_open -> calibrated (the real detector register); A-R3-5: out_open in a CM
//        state -> con_ok (the real detector register); every ciphertext release
//        (ct_released steps) happened with the output open, calibrated, and the op's own CM
//        per-op gate NOT fired (op_hit is cut free in this model: true for ANY detector output).
//  r3_eq_fv    = detector_r3 (A-R3-3b) vs detector_r3_v2 (frozen rule-v2 copy), same inputs,
//                v_cm tied 0, v_t free: every output identical every cycle and op_hit 0 (EQ).
//    P4  data-op gating: a data AES op starts only when run_data, !quiet, the keys are
//        ready and the data key is not zeroized; the pending ciphertext is written only
//        by a DATA op's completion.
//    P7  per-op sensor data (capture x/vec, last_dev, freeze ring + its status, the A-R3-4
//        provenance event ring + its count) is never on
//        the bus unless diag_open (closed: bus_err and 0); diag_open is 0 out of reset and
//        rises only the cycle after an EXECUTED DIAG control frame asking to open. That the
//        frame was authenticated (CMAC under k_ctl) is the record engine's job and is shown by
//        simulation (the AES output is free here). The freeze RAM and the event RAM are cut
//        (fz_rdata, ev_rdata free).
//  r3_fd_fv    = fsm_r3 + detector_r3 (A-R3-4 (a)), products cut, every input free
//    P9  an executed VERDICT TRUSTED lands in TRUSTED with margin_q already 0 (cleared at the
//        same edge, not one cycle later), and TRUSTED is left for DEGRADED only on a VERDICT
//        DEGRADED or a margin_q that ROSE in TRUSTED (a new event), never on a stale latch.
//    P11 (C-08 rebuild) per-programming calibration and block size, on the real record engine
//        decision (its AES/SHA outputs free, so any frame can verify):
//        (a) the nonce is locked only once and never changes after it; it is never 0 locked;
//        (b) a calibration is LOADED (x_calib) only when the nonce is locked and the frame's
//            nonce equals it (a calibration made for another programming loads only if that
//            programming locked the same nonce); out of
//            reset `calibrated` is 0 and the output stays shut until a CALIB is loaded since reset;
//        (c) the detector's block size equals the block select of the last loaded calibration
//            whenever calibrated; that select equalled the blk_sel register when the frame was
//            decided, and the register is frozen once a calibration was loaded (blk_lock);
//        (d) no data op runs before the nonce is locked;
//        (e) the nonce locks only in a cycle after its source passed the health test (pn_hok: a
//            full PUF run of stopped-ring reference samples, none 0, not all equal), and it reads 0
//            until locked. P11 says nothing about distinctness ACROSS programmings: that rests on
//            the ring's jitter (MEASURED-HW, L-07). "Fresh calibration per programming" holds in
//            the RTL only in this sense: a CALIB loads only with the nonce this programming locked.
//  r3_pd_fv (below) also proves P10 (A-R3-4 (e)): a window never mixes modes -- the first push
//        of a mode after pushes of the other leaves no older history (hist[31:1] 0, mwin/wpos <= 1).
`ifdef R3_KEYS
module r3_keys_fv (
    input logic        clk,
    input logic        rst_n,
    input logic        helper_set, puf_done, calibrated, con_ok, both, margin_q,
    input logic        x_verdict, x_clear,
    input logic [7:0]  x_verdict_code,
    input logic        kdf_start_in,
    input logic [23:0] response,
    input logic        aes_start,
    input logic [127:0] aes_pt,
    input logic        aes_cm,
    input logic [127:0] lfsr
);
    logic [3:0] state;
    logic puf_start, kdf_start, clear_hist, out_open, run_data, zero_aes, aes_zap,
          cm_mode, quiet, alarm_entry, refuse, kdf_done, kdf_busy;
    logic [255:0] k_aes, k_schr, k_ctl, k_senc;
    fsm_r3 u_fsm (.clk, .rst_n, .helper_set, .puf_done, .kdf_done, .calibrated, .con_ok, .both,
                  .margin_q, .x_verdict, .x_verdict_code, .x_clear, .state, .puf_start,
                  .kdf_start, .clear_hist, .out_open, .run_data, .zero_aes,
                  .aes_zap, .cm_mode, .quiet, .alarm_entry, .refuse);
    hkdf_r3 u_kdf (.clk, .rst_n, .start(kdf_start_in), .response, .k_aes, .k_schr, .k_ctl, .k_senc,
                   .busy(kdf_busy), .done(kdf_done), .zeroize_aes(zero_aes));
    logic [127:0] ct, a_st, a_dst, a_dk;
    logic done, busy, round_tick, rk_loaded;
    logic [3:0] round_idx;
    logic [5:0] dummies;
    aes256_r3 #(.HOLD(2)) u_aes (.clk, .rst_n, .start(aes_start), .key(k_aes), .pt(aes_pt),
        .cm_mode(aes_cm), .lfsr_seed(lfsr), .zeroize(aes_zap), .ct, .done, .busy, .round_tick,
        .round_idx, .dummies, .rk_loaded, .f_st(a_st), .f_dst(a_dst), .f_dk(a_dk));

    logic f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(posedge clk) if (!f_past) assume (!rst_n);
    always @(posedge clk) assume (!con_ok || calibrated);      // detector: con_ok = calibrated && con_v

    wire alarmish = (state == 4'd6) || (state == 4'd8);
`ifdef P1
    always @(posedge clk) if (f_past && rst_n && $past(rst_n)) begin
        if ($past(alarmish)) assert (k_aes == 256'h0);                          // P1a
        if ($past(aes_zap)) assert (!rk_loaded && a_st == 128'h0 && a_dst == 128'h0
                                    && a_dk == 128'h0 && ct == 128'h0 && !busy); // P1b
        if (alarmish) assert (zero_aes);                                         // P1c
        if ($past(zero_aes)) assert (k_aes == 256'h0);                           // P1d
        if (zero_aes) assert (alarmish);                                         // P1e
        if (alarmish && !$past(alarmish)) assert (aes_zap);                      // entry zaps
    end
`endif
`ifdef P1K
    always @(posedge clk) if (f_past && rst_n && $past(rst_n)) begin
        if ($past(alarmish)) assert (k_aes == 256'h0);   // P1a
        if (alarmish) assert (zero_aes);                  // P1c: level zeroize held for all of ALARM/REVOKED
        if ($past(zero_aes)) assert (k_aes == 256'h0);    // P1d (old P1c): no write survives a held zeroize
        if (zero_aes) assert (alarmish);                  // P1e: no zeroize pulse outside ALARM/REVOKED
    end
`endif
`ifdef P3
    always @(posedge clk) if (f_past && rst_n && $past(rst_n)) begin
        assert (state <= 4'd8);
        if ($past(state) == 4'd8) assert (state == 4'd8);
        if ($past(state) == 4'd6) assert (state == 4'd6 || state == 4'd1 || state == 4'd8);
        if ($past(state) == 4'd6 && state == 4'd1) assert ($past(x_clear));
        if (state == 4'd6 && $past(state) != 4'd6) assert ($past(both) || $past(state) > 4'd8);
        if (state == 4'd4 && $past(state) != 4'd4)
            assert (($past(state) == 4'd3 && $past(calibrated))
                    || (($past(state) == 4'd5 || $past(state) == 4'd7) && $past(calibrated)
                        && $past(x_verdict) && $past(x_verdict_code) == 8'd0));
        assert (out_open == ((state == 4'd4 && calibrated) || (state == 4'd5 && con_ok)));   // P8
        if (out_open) assert (calibrated);                                        // P8
        if (out_open && cm_mode) assert (con_ok);                                 // P8 (A-R3-5)
    end
`endif
`ifdef P5
    always @(posedge clk) if (f_past && $past(!rst_n) && rst_n) begin
        assert (state == 4'd0 && !out_open && k_aes == 256'h0 && k_schr == 256'h0
                && k_ctl == 256'h0 && k_senc == 256'h0 && !rk_loaded);
    end
`endif
`ifdef COVER
    always @(posedge clk) if (f_past && rst_n) begin
        cover (state == 4'd6);                              // ALARM reachable
        cover (state == 4'd6 && $past(state) == 4'd4);      // from TRUSTED
        cover (state == 4'd1 && $past(state) == 4'd6);      // CLEAR re-derive
        cover (state == 4'd8);                              // REVOKED
        cover (state == 4'd4);                              // TRUSTED
        cover ($past(aes_zap) && $past(rk_loaded));         // zeroize hit a live round key
        // Tier FORMAL (abstracted source): P1 proved unboundedly at RTL level with the
        // key-derivation output abstracted as an unconstrained input (any value, any load time);
        // the key register, zeroize logic and controller are unabstracted. Key-derivation
        // correctness is shown by RTL simulation against reference vectors, not by formal proof.
        // The cut: r3.sby keys model, cutpoint w:u_kdf.hash/sha_done/run/wait_sha/step.
        // P1 vacuity (with the KDF output/strobe free, see r3.sby): a live key meets ALARM
        cover (state == 4'd6 && $past(state) != 4'd6 && k_aes != 256'h0);       // P1 cover (i)
        cover (zero_aes && !$past(zero_aes) && $past(k_aes) != 256'h0);       // P1 cover (ii)
    end
`endif
endmodule
`endif

`ifdef R3_CORE
module r3_core_fv (
    input logic        clk,
    input logic        rst_n,
    input logic        bus_req,
    input logic        bus_we,
    input logic [15:0] bus_addr,
    input logic [31:0] bus_wdata
);
    logic [31:0] bus_rdata;
    logic bus_err, alarm_o;
    logic [3:0] state_o;
    logic pend_valid, judged, both, out_open, aes_zap, data_go, run_data, quiet, keys_ready,
          zero_aes, data_op, diag_open, x_diag, x_diag_open, calibrated, op_hit, cm_last, con_ok, cm_mode;
    logic [3:0] f_state;
    logic [127:0] ct_reg, pend_ct;
    logic [31:0] ct_released;
    logic x_calib, pn_lock, pn_hok, blk_lock, ref_smp, puf_start, kdf_done;
    logic [13:0] ref_sub;
    logic [1:0] blk_sel, blk_cal, x_cal_blk;
    logic [63:0] pnonce, x_cal_pnonce;
    r3_core dut (.clk, .rst_n, .bus_req, .bus_we, .bus_addr, .bus_wdata, .bus_rdata, .bus_err,
                 .state_o, .alarm_o, .sim_rate(136'h0),
                 .f_pend_valid(pend_valid), .f_judged(judged), .f_both(both),
                 .f_out_open(out_open), .f_aes_zap(aes_zap), .f_data_go(data_go),
                 .f_run_data(run_data), .f_quiet(quiet), .f_keys_ready(keys_ready),
                 .f_zero_aes(zero_aes), .f_data_op(data_op), .f_ct_reg(ct_reg),
                 .f_pend_ct(pend_ct), .f_diag_open(diag_open), .f_x_diag(x_diag),
                 .f_x_diag_open(x_diag_open), .f_calibrated(calibrated), .f_op_hit(op_hit),
                 .f_cm_last(cm_last), .f_con_ok(con_ok), .f_cm_mode(cm_mode), .f_state(f_state),
                 .f_ct_released(ct_released), .f_x_calib(x_calib), .f_pn_lock(pn_lock), .f_pn_hok(pn_hok), .f_ref_smp(ref_smp), .f_ref_sub(ref_sub),
                 .f_puf_start(puf_start), .f_kdf_done(kdf_done),
                 .f_blk_lock(blk_lock), .f_blk_sel(blk_sel), .f_blk_cal(blk_cal), .f_x_cal_blk(x_cal_blk),
                 .f_pnonce(pnonce), .f_x_cal_pnonce(x_cal_pnonce));

    logic f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(posedge clk) if (!f_past) assume (!rst_n);

    wire alarm   = (state_o == 4'd6);
    wire release_ev = judged && pend_valid && !aes_zap && out_open && !both && !op_hit;
    wire ct_addr = bus_addr >= 16'h0060 && bus_addr < 16'h0070;
    logic [3:0] state_q = 4'd0;
    always @(posedge clk) state_q <= state_o;
    wire a_entry = alarm && state_q != 4'd6;              // = fsm alarm_entry (registered with state)
`ifdef P6
    always @(posedge clk) if (f_past && rst_n && $past(rst_n)) begin
        if (alarm) assert (!release_ev);
        if (alarm && ct_addr) assert (bus_rdata == 32'h0);
        if (alarm && $past(alarm)) assert (ct_reg == 128'h0 && pend_ct == 128'h0
                                           && !pend_valid);
        if (alarm) assert (!out_open);
        // Strengthening invariant (k6): k-induction otherwise starts in an unreachable ALARM
        // stretch with a data op in flight and no zap (data_op=1, aes_zap=0 for all 24 steps),
        // then a free aes_done sets pend_valid inside ALARM. Every ALARM cycle after the entry
        // (zap) cycle holds no op, no pending/released ciphertext; a zap occurs only in ALARM/REVOKED.
        if (alarm && !aes_zap) assert (!data_op && !pend_valid && pend_ct == 128'h0
                                       && ct_reg == 128'h0);
        if (aes_zap) assert (zero_aes);
        if (out_open) assert (calibrated);                                         // P8 (real detector)
        if (out_open && cm_mode) assert (con_ok);                                  // P8 A-R3-5 (real detector)
        if (ct_released != $past(ct_released))                                     // per-op gate
            assert ($past(out_open) && $past(calibrated) && $past(judged) && !$past(op_hit) && !$past(both));
        if (ct_reg != $past(ct_reg) && ct_reg != 128'h0)                           // the CT register itself
            assert ($past(out_open) && $past(calibrated) && $past(judged) && $past(pend_valid)
                    && !$past(op_hit) && !$past(both) && !$past(aes_zap));
    end
`endif
`ifdef P4
    always @(posedge clk) if (f_past && rst_n && $past(rst_n)) begin
        if (data_go) assert (run_data && !quiet && keys_ready && !zero_aes);
        if (pend_valid && !$past(pend_valid)) assert ($past(data_op));
    end
`endif
`ifdef P7
    wire per_op = (bus_addr >= 16'h0300 && bus_addr < 16'h0338) || (bus_addr >= 16'h0340 && bus_addr < 16'h0354)
               || (bus_addr >= 16'h1000 && bus_addr < 16'h2000)
               || bus_addr == 16'h0058 || bus_addr == 16'h0098 || bus_addr == 16'h009C
               || bus_addr == 16'h00F0 || bus_addr == 16'h00F4
               || (bus_addr >= 16'h0600 && bus_addr < 16'h0800) || bus_addr == 16'h00F8
               || bus_addr == 16'h0354;                     // C-08: reference-ring count R0
    always @(posedge clk) if (f_past) begin
        if (!$past(rst_n)) assert (!diag_open);
        if (rst_n && !diag_open && per_op && !bus_we) assert (bus_err && bus_rdata == 32'h0);
        // STATUS (0x0008 / 0x004C): det_state [25:24] and severity [23:22] masked while closed
        if (rst_n && !diag_open && (bus_addr == 16'h0008 || bus_addr == 16'h004C) && !bus_we)
            assert (bus_rdata[25:22] == 4'h0);
        if (rst_n && $past(rst_n) && diag_open && !$past(diag_open)) assert ($past(x_diag && x_diag_open));
        // closes on ALARM entry and stays shut in REVOKED (state 8), whatever DIAG frame came before:
        // gated reads are shut IN the entry cycle and every REVOKED cycle, the register from the next
        if (rst_n && $past(rst_n) && (a_entry || state_o == 4'd8) && per_op && !bus_we)
            assert (bus_err && bus_rdata == 32'h0);
        if (rst_n && $past(rst_n) && (a_entry || state_o == 4'd8) && (bus_addr == 16'h0008 || bus_addr == 16'h004C) && !bus_we)
            assert (bus_rdata[25:22] == 4'h0);
        if (rst_n && $past(rst_n) && $past(rst_n, 2) && ($past(a_entry) || $past(state_o) == 4'd8)) assert (!diag_open);
    end
`endif
`ifdef P11
    logic g_cal = 1'b0;                     // a calibration was loaded since reset
    // P11e ghost: the health rule written from its spec, independently of the RTL's pn_hok (the
    // formal build has NSMP = 4, so NCHG = 1): per PUF run, 4 samples, none 0, >= 1 change
    logic [2:0]  g_n = 3'd0, g_chg = 3'd0;
    logic        g_dead = 1'b0;
    logic [13:0] g_last = 14'h0;
    always @(posedge clk)
        if (!rst_n) begin g_n <= 3'd0; g_chg <= 3'd0; g_dead <= 1'b0; g_last <= 14'h0; end
        else if (!pn_lock && !(kdf_done && pn_hok)) begin
            if (puf_start) begin g_n <= 3'd0; g_chg <= 3'd0; g_dead <= 1'b0; end
            else if (ref_smp) begin
                if (g_n != 3'd4) g_n <= g_n + 3'd1;
                if (ref_sub == 14'h0) g_dead <= 1'b1;
                if (g_n != 3'd0 && ref_sub != g_last && g_chg != 3'd4) g_chg <= g_chg + 3'd1;
            end
            if (ref_smp) g_last <= ref_sub;
        end
    always @(posedge clk) if (!rst_n) g_cal <= 1'b0; else if (x_calib) g_cal <= 1'b1;
    always @(posedge clk) if (f_past && rst_n && $past(rst_n)) begin
        if ($past(pn_lock)) assert (pn_lock && pnonce == $past(pnonce));          // P11a
        if (pn_lock) assert (pnonce != 64'h0);                                    // P11a
        if (x_calib) assert ($past(pn_lock) && x_cal_pnonce == pnonce);           // P11b
        if (calibrated || out_open) assert (g_cal);                               // P11b
        if (calibrated && !x_calib) assert (blk_cal == x_cal_blk);                // P11c
        if (x_calib) assert (x_cal_blk == $past(blk_sel));                        // P11c (decide cycle)
        if ($past(blk_lock)) assert (blk_lock && blk_sel == $past(blk_sel));      // P11c
        if (g_cal) assert (blk_lock && blk_sel == blk_cal);                       // P11c: register == detector
        if (!pn_lock) assert (!data_op);       // P11d: nonce locked before any data op (ring counts carry no op yet)
        if (pn_lock && !$past(pn_lock)) assert ($past(pn_hok) && $past(kdf_done)); // P11e: locks at a KDF done ...
        if (pn_lock && !$past(pn_lock))                                           // ... on a run the SPEC calls healthy
            assert ($past(g_n) == 3'd4 && !$past(g_dead) && $past(g_chg) >= 3'd1);
        if (!pn_lock && !bus_we && (bus_addr == 16'h00C8 || bus_addr == 16'h00CC))
            assert (bus_rdata == 32'h0);                                          // P11e: unlocked reads 0
    end
    always @(posedge clk) if (f_past && !$past(rst_n)) assert (!pn_lock && !blk_lock && !calibrated);
`endif
`ifdef COVER6
    always @(posedge clk) if (f_past && rst_n) begin
        cover (alarm);
        cover (alarm && $past(pend_valid));             // a pending ct existed at entry
        cover (release_ev);                                 // ciphertext IS released (TRUSTED)
        cover (judged && pend_valid && out_open && !both && op_hit);   // the CM per-op gate shuts one op
        cover (alarm && ct_addr);
        cover (data_go);
        cover (diag_open && bus_addr == 16'h0340 && !bus_err);   // P7 vacuity: the gate does open
        cover (a_entry && diag_open && bus_addr == 16'h0340 && !bus_we);   // P7 vacuity: entry cycle with DIAG still open
        cover (pn_lock && !$past(pn_lock));                  // P11 vacuity: the nonce locks
        cover (x_calib && x_cal_blk == 2'd3);                // P11 vacuity: an 88-op calibration loads
        cover (calibrated && out_open && blk_cal == 2'd2);   // ... and opens the output
    end
`endif
endmodule
`endif

`ifdef R3_EQ
module r3_eq_fv (
    input logic        clk,
    input logic        rst_n,
    input logic        cal_load, v_valid, clear_hist,
    input logic [31:0] cal_median, cal_mad, b0,
    input logic [7:0]  cal_k1, cal_w, cal_n, cal_q,
    input logic [15:0] cal_se2, cal_sr2,
    input logic [31:0] cal_con,
    input logic [5:0]  v_t
);
    logic        a_cal, a_jud, a_both, a_mq, a_hit, b_cal, b_jud, b_both, b_mq;
    logic [1:0]  a_ds, a_sev, b_ds, b_sev;
    logic [31:0] a_thr, a_dev, a_hist, b_thr, b_dev, b_hist;
    logic [7:0]  a_wpos, a_mwin, b_wpos, b_mwin;
    detector_r3 u_new (.clk, .rst_n, .cal_load, .cal_median, .cal_mad, .cal_k1, .cal_w, .cal_n,
        .cal_q, .cal_se2, .cal_sr2, .cal_con, .v_valid, .b0, .v_cm(1'b0), .v_t, .clear_hist, .blk_sel(2'd0),
        .calibrated(a_cal), .judged(a_jud), .both(a_both), .op_hit(a_hit), .det_state(a_ds),
        .severity(a_sev), .margin_q(a_mq), .thr(a_thr), .last_dev(a_dev), .dbg_hist(a_hist),
        .dbg_wpos(a_wpos), .dbg_mwin(a_mwin));
    detector_r3_v2 u_old (.clk, .rst_n, .cal_load, .cal_median, .cal_mad, .cal_k1, .cal_w, .cal_n,
        .cal_q, .v_valid, .b0, .clear_hist,
        .calibrated(b_cal), .judged(b_jud), .both(b_both), .det_state(b_ds),
        .severity(b_sev), .margin_q(b_mq), .thr(b_thr), .last_dev(b_dev), .dbg_hist(b_hist),
        .dbg_wpos(b_wpos), .dbg_mwin(b_mwin));

    logic f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(posedge clk) if (!f_past) assume (!rst_n);
    always @(posedge clk) if (f_past) begin
        assert (a_cal == b_cal && a_jud == b_jud && a_both == b_both && a_ds == b_ds && a_sev == b_sev
                && a_mq == b_mq && a_thr == b_thr && a_dev == b_dev && a_hist == b_hist
                && a_wpos == b_wpos && a_mwin == b_mwin);
        assert (!a_hit);
    end
`ifdef EQCOV
    always @(posedge clk) if (f_past && rst_n) begin
        cover (a_both);                                     // the compared verdict path is live
        cover (a_mq);
    end
`endif
endmodule
`endif

`ifdef R3_PD
// r3_pd_fv: detector_r3 alone with v_cm FREE (products cut in r3.sby: any arithmetic verdict).
// Assumes ops >= 6 cycles apart (real ops are > 120 cycles). Proves the CM sequencing:
//   every CM vector is judged exactly 5 cycles later (no lost/duplicated `judged`: no pend_valid
//   deadlock in r3_core); op_hit / op_det only with judged and only for a CM vector; an unjudged
//   CM op (uncalibrated, clear_hist or cal_load when it finishes) is held: op_hit = 1, op_det = 0.
module r3_pd_fv (
    input logic        clk,
    input logic        rst_n,
    input logic        cal_load, v_valid, clear_hist, v_cm,
    input logic [31:0] cal_median, cal_mad, b0,
    input logic [7:0]  cal_k1, cal_w, cal_n, cal_q,
    input logic [15:0] cal_se2, cal_sr2,
    input logic [31:0] cal_con,
    input logic [5:0]  v_t,
    input logic [1:0]  blk_sel                  // C-08: free (any block size, changing any cycle)
);
    logic cal, cok, jud, bth, hit, det, mq, epush, ecm;
    logic [1:0] ds, sev;
    logic [31:0] thr, dev, hist;
    logic [7:0] wpos, mwin;
    detector_r3 u_det (.clk, .rst_n, .cal_load, .cal_median, .cal_mad, .cal_k1, .cal_w, .cal_n,
        .cal_q, .cal_se2, .cal_sr2, .cal_con, .v_valid, .b0, .v_cm, .v_t, .clear_hist, .blk_sel,
        .calibrated(cal), .con_ok(cok), .judged(jud), .both(bth), .op_hit(hit), .op_det(det), .det_state(ds),
        .severity(sev), .margin_q(mq), .thr, .last_dev(dev), .dbg_hist(hist), .dbg_wpos(wpos),
        .dbg_mwin(mwin), .ev_push(epush), .ev_cm(ecm));
    logic [3:0] f_age = '0;                     // cycles since reset release (saturating at 15)
    always @(posedge clk) f_age <= !rst_n ? 4'd0 : ((&f_age) ? f_age : f_age + 4'd1);
    logic f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(posedge clk) if (!f_past) assume (!rst_n);
    always @(posedge clk) if (f_past && v_valid)
        assume (rst_n && !$past(v_valid) && !$past(v_valid, 2) && !$past(v_valid, 3) && !$past(v_valid, 4)
                && !$past(v_valid, 5));
    always @(posedge clk) if (f_past && !rst_n) assume (!v_valid);
    logic [4:0] f_cmh = '0;                     // f_cmh[k] = a CM vector k+1 cycles ago
    logic       f_off = 1'b0;                   // a CM-off vector 1 cycle ago
    always @(posedge clk) begin f_cmh <= {f_cmh[3:0], v_valid && v_cm}; f_off <= v_valid && !v_cm; end
    wire cm5  = f_cmh[4];
    wire off1 = f_off;
    always @(posedge clk) if (f_past && rst_n && f_age >= 4'd6) begin
        if (cm5 || off1) assert (jud);
        if (jud) assert (cm5 || off1);
        if (hit || det) assert (jud && cm5);
        if (det) assert (hit);
        if (cm5 && (!$past(cok) || $past(clear_hist) || $past(cal_load))) assert (hit && !det);
    end
    // P10 (A-R3-4 e): one window = one mode. Ghost: the mode of the pushes since the last clear.
    logic g_valid = 1'b0, g_mode = 1'b0;
    always @(posedge clk)
        if (!rst_n || clear_hist || cal_load) g_valid <= 1'b0;
        else if (epush) begin g_valid <= 1'b1; g_mode <= ecm; end
    always @(posedge clk) if (f_past && rst_n && epush && g_valid && ecm != g_mode)
        assert (hist[31:1] == 31'h0 && mwin <= 8'd1 && wpos <= 8'd1);
`ifdef PDCOV
    always @(posedge clk) if (f_past && rst_n) begin
        cover (det);                            // a judged CM per-op hit
        cover (hit && !det);                    // a fail-closed hold
        cover (jud && cm5 && !hit);             // a judged CM op released
        // P10: the first CM judgement after a CM-off window with live history clears it (the CM
        // push itself comes N_BLK ops later, after the clear, so the switch is covered here;
        // jud is registered on the clearing edge, so the live history is the cycle before)
        cover (jud && cm5 && g_valid && !g_mode && $past(hist) != 32'h0 && hist == 32'h0);
    end
`endif
endmodule
`endif

`ifdef R3_FD
// r3_fd_fv: fsm_r3 + detector_r3 as wired in r3_core (products cut in r3.sby: any arithmetic verdict).
module r3_fd_fv (
    input logic        clk,
    input logic        rst_n,
    input logic        helper_set, puf_done, kdf_done, x_verdict, x_clear,
    input logic [7:0]  x_verdict_code,
    input logic        cal_load, v_valid, v_cm,
    input logic [31:0] cal_median, cal_mad, cal_con, b0,
    input logic [7:0]  cal_k1, cal_w, cal_n, cal_q,
    input logic [15:0] cal_se2, cal_sr2,
    input logic [5:0]  v_t,
    input logic [1:0]  blk_sel                  // C-08: free
);
    logic [3:0] state;
    logic calibrated, con_ok, both, margin_q, clear_hist, out_open, cm_mode;
    logic puf_start, kdf_start, run_data, zero_aes, aes_zap, quiet, alarm_entry, refuse;
    detector_r3 u_det (.clk, .rst_n, .cal_load, .cal_median, .cal_mad, .cal_k1, .cal_w, .cal_n, .cal_q,
        .cal_se2, .cal_sr2, .cal_con, .v_valid, .b0, .v_cm, .v_t, .clear_hist, .blk_sel, .calibrated, .con_ok,
        .both, .margin_q);
    fsm_r3 u_fsm (.clk, .rst_n, .helper_set, .puf_done, .kdf_done, .calibrated, .con_ok, .both, .margin_q,
        .x_verdict, .x_verdict_code, .x_clear, .state, .puf_start, .kdf_start, .clear_hist, .out_open,
        .run_data, .zero_aes, .aes_zap, .cm_mode, .quiet, .alarm_entry, .refuse);
    logic f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(posedge clk) if (!f_past) assume (!rst_n);
    always @(posedge clk) if (f_past && v_valid)
        assume (rst_n && !$past(v_valid) && !$past(v_valid, 2) && !$past(v_valid, 3) && !$past(v_valid, 4)
                && !$past(v_valid, 5));
`ifdef P9
    always @(posedge clk) if (f_past && rst_n && $past(rst_n)) begin
        if (state == 4'd4 && $past(state) != 4'd4) assert (!margin_q);                     // P9a
        if ($past(state) == 4'd4 && state == 4'd5)                                          // P9b
            assert (($past(x_verdict) && $past(x_verdict_code) == 8'd1)
                    || ($past(margin_q) && !$past(margin_q, 2)));
    end
`endif
`ifdef FDCOV
    always @(posedge clk) if (f_past && rst_n) begin
        cover (state == 4'd4 && $past(state) == 4'd5 && $past(margin_q));   // VERDICT TRUSTED over a latched margin_q
        cover (state == 4'd5 && $past(state) == 4'd4 && !$past(x_verdict));  // a fresh margin event in TRUSTED
    end
`endif
endmodule
`endif
