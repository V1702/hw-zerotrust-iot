// detector_r3_v2.sv -- FROZEN copy of vlsi/r3/rtl/detector_r3.sv at dbb1e82 (rule v2, before A-R3-3b),
// module renamed. The reference side of the formal equivalence miter (r3_props.sv R3_EQ):
// the A-R3-3b detector must be cycle-identical to it with v_cm = 0. Never edited.
// --- original header ---
// detector_r3.sv — the calibrated, attack-blind, fail-closed detector, on chip, over B0.
//
// Calibration (median, MAD, k1, W, n, Q) arrives ONLY through an authenticated CALIB
// control frame (ctl_r3); the host builds it only from the registered (serial, bitstream
// SHA-256) entry (lookup_calibration). Until one is loaded `calibrated` is 0 and the secure
// FSM keeps the ciphertext output closed (fail closed).
//
//   thr     = k1 * MAD          (shift-add, sequential, at load: no DSP)
//   rung 1  : |B0 - median| > thr                      (this op)
//   rung 2  : >= n of the last W ops fired rung 1      (W <= 32)
//   detection_state = BOTH_RUNGS if rung 1 and rung 2, ONE_RUNG if rung 1 only, else CLEAR
//   severity: 0 if dev <= thr, 1 if <= 2 thr, 2 if <= 4 thr, else 3
//   margin  : every W ops, if 0 < count < n the window is "margin" (rung 1 seen, rung 2 not);
//             Q consecutive margin windows -> `margin_q` (Claim 7 margin quarantine)
`timescale 1ns/1ps

module detector_r3_v2 (
    input  logic          clk,
    input  logic          rst_n,
    input  logic          cal_load,          // 1-cycle with the fields below
    input  logic [31:0]   cal_median,
    input  logic [31:0]   cal_mad,
    input  logic [7:0]    cal_k1,
    input  logic [7:0]    cal_w,
    input  logic [7:0]    cal_n,
    input  logic [7:0]    cal_q,
    input  logic          v_valid,
    input  logic [31:0]   b0,                // signed int32 (B0 is non-negative in practice)
    input  logic          clear_hist,        // ALARM cleared / re-derive: forget history
    output logic          calibrated,
    output logic          judged,            // 1-cycle: this op's vector has been judged
    output logic          both,              // 1-cycle with the verdict of this op
    output logic [1:0]    det_state,         // last op: 0 CLEAR, 1 ONE_RUNG, 2 BOTH_RUNGS
    output logic [1:0]    severity,
    output logic          margin_q,          // level until clear_hist
    output logic [31:0]   thr,
    output logic [31:0]   last_dev,
    // observation only (r3_core freeze ring, read behind diag_open)
    output logic [31:0]   dbg_hist,
    output logic [7:0]    dbg_wpos,
    output logic [7:0]    dbg_mwin
);
    logic [31:0] median, mad;
    logic [7:0]  w, n, q, kcnt;
    logic        mul_busy;
    logic [31:0] acc;
    logic [31:0] hist;
    logic [7:0]  wpos, mwin;

    wire signed [32:0] d   = $signed({b0[31], b0}) - $signed({1'b0, median});
    wire [32:0]        ad  = d[32] ? -d : d;
    wire [31:0]        dev = ad[32] ? 32'hFFFF_FFFF : ad[31:0];
    wire               r1  = dev > thr;
    wire [31:0]        wmask = (w >= 8'd32) ? 32'hFFFF_FFFF : ((32'd1 << w) - 32'd1);
    wire [31:0]        nh  = {hist[30:0], r1};
    logic [5:0]        pc;
    always_comb begin
        pc = '0;
        for (int i = 0; i < 32; i++) pc = pc + 6'(nh[i] & wmask[i]);
    end
    wire r2 = (pc >= 6'(n)) && (n != 8'd0);
    assign dbg_hist = hist;
    assign dbg_wpos = wpos;
    assign dbg_mwin = mwin;

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            median <= '0; mad <= 32'd1; w <= 8'd16; n <= 8'd4; q <= 8'd3; thr <= '1;
            calibrated <= 1'b0; mul_busy <= 1'b0; acc <= '0; kcnt <= '0;
            hist <= '0; wpos <= '0; mwin <= '0; both <= 1'b0; det_state <= '0;
            severity <= '0; margin_q <= 1'b0; last_dev <= '0; judged <= 1'b0;
        end else begin
            both   <= 1'b0;
            judged <= v_valid;                  // every vector is judged (uncalibrated: CLEAR)
            if (cal_load) begin
                median <= cal_median;
                mad    <= (cal_mad == 32'd0) ? 32'd1 : cal_mad;
                w      <= (cal_w > 8'd32) ? 8'd32 : cal_w;
                n      <= cal_n;
                q      <= cal_q;
                kcnt   <= cal_k1;
                acc    <= '0;
                mul_busy   <= 1'b1;
                calibrated <= 1'b0;
                hist <= '0; wpos <= '0; mwin <= '0; margin_q <= 1'b0;
            end else if (mul_busy) begin
                // thr = k1 * mad by repeated addition (k1 <= 255 cycles, once per load)
                if (kcnt == 8'd0) begin
                    thr <= acc; mul_busy <= 1'b0; calibrated <= 1'b1;
                end else begin
                    acc  <= acc + mad;
                    kcnt <= kcnt - 8'd1;
                end
            end else if (clear_hist) begin
                hist <= '0; wpos <= '0; mwin <= '0; margin_q <= 1'b0; det_state <= '0;
            end else if (v_valid && calibrated) begin
                hist      <= nh;
                last_dev  <= dev;
                both      <= r1 && r2;
                det_state <= (r1 && r2) ? 2'd2 : r1 ? 2'd1 : 2'd0;
                severity  <= !r1 ? 2'd0 : (dev <= (thr << 1)) ? 2'd1
                           : (dev <= (thr << 2)) ? 2'd2 : 2'd3;
                if (wpos + 8'd1 >= w) begin
                    wpos <= '0;
                    if (pc != 0 && !r2) begin
                        mwin <= mwin + 8'd1;
                        if (mwin + 8'd1 >= q && q != 8'd0) margin_q <= 1'b1;
                    end else begin
                        mwin <= '0;
                    end
                end else begin
                    wpos <= wpos + 8'd1;
                end
            end
        end
    end
endmodule
