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
//        UNCAL with calibration, or from DEGRADED / QUARANTINED on a TRUSTED verdict.
//    P5  reset-clean: out of reset the state is BOOT, the gate is shut, all keys are 0.
//  r3_core_fv  = r3_core with ro_bank, aes256_r3, sha256_r3, hkdf_r3, waster CUT (outputs
//                free: a sound over-approximation of the crypto/sensor values)
//    P6  no ciphertext/data output while ALARM: no release event, the CT register reads
//        0 on the bus, and the pending/CT registers are 0 from the cycle after entry.
//    P4  data-op gating: a data AES op starts only when run_data, !quiet, the keys are
//        ready and the data key is not zeroized; the pending ciphertext is written only
//        by a DATA op's completion.
//    P7  per-op sensor data (capture x/vec, last_dev, freeze ring + its status) is never on
//        the bus unless diag_open (closed: bus_err and 0); diag_open is 0 out of reset and
//        rises only the cycle after an EXECUTED DIAG control frame asking to open. That the
//        frame was authenticated (CMAC under k_ctl) is the record engine's job and is shown by
//        simulation (the AES output is free here). The freeze RAM is cut (fz_rdata free).
`ifdef R3_KEYS
module r3_keys_fv (
    input logic        clk,
    input logic        rst_n,
    input logic        helper_set, puf_done, calibrated, both, margin_q,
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
    fsm_r3 u_fsm (.clk, .rst_n, .helper_set, .puf_done, .kdf_done, .calibrated, .both,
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
                    || (($past(state) == 4'd5 || $past(state) == 4'd7)
                        && $past(x_verdict) && $past(x_verdict_code) == 8'd0));
        assert (out_open == (state == 4'd4 || state == 4'd5));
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
          zero_aes, data_op, diag_open, x_diag, x_diag_open;
    logic [127:0] ct_reg, pend_ct;
    r3_core dut (.clk, .rst_n, .bus_req, .bus_we, .bus_addr, .bus_wdata, .bus_rdata, .bus_err,
                 .state_o, .alarm_o, .sim_rate(128'h0),
                 .f_pend_valid(pend_valid), .f_judged(judged), .f_both(both),
                 .f_out_open(out_open), .f_aes_zap(aes_zap), .f_data_go(data_go),
                 .f_run_data(run_data), .f_quiet(quiet), .f_keys_ready(keys_ready),
                 .f_zero_aes(zero_aes), .f_data_op(data_op), .f_ct_reg(ct_reg),
                 .f_pend_ct(pend_ct), .f_diag_open(diag_open), .f_x_diag(x_diag),
                 .f_x_diag_open(x_diag_open));

    logic f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(posedge clk) if (!f_past) assume (!rst_n);

    wire alarm   = (state_o == 4'd6);
    wire release_ev = judged && pend_valid && !aes_zap && out_open && !both;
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
               || bus_addr == 16'h0058 || bus_addr == 16'h0098 || bus_addr == 16'h009C;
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
`ifdef COVER6
    always @(posedge clk) if (f_past && rst_n) begin
        cover (alarm);
        cover (alarm && $past(pend_valid));             // a pending ct existed at entry
        cover (release_ev);                                 // ciphertext IS released (TRUSTED)
        cover (alarm && ct_addr);
        cover (data_go);
        cover (diag_open && bus_addr == 16'h0340 && !bus_err);   // P7 vacuity: the gate does open
        cover (a_entry && diag_open && bus_addr == 16'h0340 && !bus_we);   // P7 vacuity: entry cycle with DIAG still open
    end
`endif
endmodule
`endif
