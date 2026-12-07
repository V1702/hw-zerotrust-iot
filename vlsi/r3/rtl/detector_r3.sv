// detector_r3.sv — the calibrated, attack-blind, fail-closed detector, on chip, over B0.
//
// Calibration (median, MAD, k1, W, n, Q, and A-R3-3b sigma_e^2 / sigma_real^2 in Q8.8) arrives
// ONLY through an authenticated CALIB control frame (ctl_r3); the host builds it only from the
// registered (serial, bitstream SHA-256) entry (lookup_calibration). Until one is loaded
// `calibrated` is 0 and the secure FSM keeps the ciphertext output closed (fail closed).
//
// CM OFF (the op ran without dummy rounds; v_cm = 0), unchanged from rule v2:
//   thr     = k1 * MAD          (shift-add, sequential, at load: no DSP)
//   rung 1  : |B0 - median| > thr                      (this op)
//   rung 2  : >= n of the last W judgements fired rung 1      (W <= 32)
//   detection_state = BOTH_RUNGS if rung 1 and rung 2, ONE_RUNG if rung 1 only, else CLEAR
//   severity: 0 if dev <= thr, 1 if <= 2 thr, 2 if <= 4 thr, else 3
//   margin  : every W judgements, if 0 < count < n the window is "margin" (rung 1 seen, rung 2
//             not); Q consecutive margin windows -> `margin_q` (Claim 7 margin quarantine)
//
// CM ON (A-R3-3b; v_cm = 1, the op ran on the dummy-round datapath). Each run of real rounds adds
// two snapshot end-point errors, so B0 variance is v(T) = sigma_real^2 + E[m|T] sigma_e^2, T the
// op's PUBLIC dummy total (dummies_last); E[m|T] is the exact schedule enumeration (em_q below,
// vlsi/r3/host/cm_model.py). var_off = sigma_real^2 + 2 sigma_e^2 is the CM-off variance thr is
// set against, so the z-threshold thr / sqrt(var_off) is the same in both modes:
//   per-op gate : d^2 * var_off > thr^2 * v(T)          -> op_hit: THIS op's ciphertext is not
//                 released (Claim 1 per-op gating). It feeds no rung.
//   block rung 1: over nblk = N_BLK << blk_sel = 11 / 22 / 44 / 88 consecutive CM ops (C-08 (c);
//                 blk_sel is the core's register, locked at the first accepted CALIB and bound
//                 into it), S = sum d, V = sum v(T):
//                 S^2 * var_off > thr^2 * V             -> one rung-1 judgement per block
//   rung 2 / margin count block judgements (W judgements = W * nblk ops); BOTH only at a block end.
//   severity: 0 clear, 1 per-op hit only, 2 block rung 1, 3 both rungs; det_state as CM off.
//   A-R3-5: in CM mode d = B0 - c_on, c_on = the calibrated CM-on centre (mean of benign CM-on B0,
//   signed int32 with 8 fractional bits; 0 = not loaded). d is Q.8, saturated to |d| <= 0xFFFFF
//   (4096 counts) and thr to 65535 for the products (benign |d| is < 64 counts); a CM op with |d|
//   beyond that, or any CM op under thr > 65535, is a per-op hit (the saturated test would be
//   wrong). The products carry 2^16 on the d side, so the threshold side is shifted by 16.
//   Without c_on (or calibration) no CM op is judged: each is held (op_hit) and pushes no rung.
//
// A-R3-4 (e): a window never mixes modes. When an op is judged in the other mode than the
// judgements already in the window history, hist / wpos / mwin are cleared first (the margin
// latch margin_q is a level, cleared only by clear_hist / a new calibration).
// A-R3-4 (b) provenance: with `judged`, ev_* describe the judgement (mode, T, per-op Q.8
// deviation, block sum, rung-1 push, margin rise). They are per-op functions of B0: observation
// only, readable only behind the authenticated DIAG gate (r3_core event ring; P2F secrets).
`timescale 1ns/1ps

module detector_r3 (
    input  logic          clk,
    input  logic          rst_n,
    input  logic          cal_load,          // 1-cycle with the fields below
    input  logic [31:0]   cal_median,
    input  logic [31:0]   cal_mad,
    input  logic [7:0]    cal_k1,
    input  logic [7:0]    cal_w,
    input  logic [7:0]    cal_n,
    input  logic [7:0]    cal_q,
    input  logic [15:0]   cal_se2,           // sigma_e^2, Q8.8 (0 floors to 1 LSB)
    input  logic [15:0]   cal_sr2,           // sigma_real^2, Q8.8 (0 floors to 1 LSB)
    input  logic [31:0]   cal_con,           // A-R3-5 CM-on centre c_on, signed Q.8 (0 = absent)
    input  logic          v_valid,
    input  logic [31:0]   b0,                // signed int32 (B0 is non-negative in practice)
    input  logic          v_cm,              // this op ran with dummy rounds
    input  logic [5:0]    v_t,               // this op's dummy total (public)
    input  logic          clear_hist,        // ALARM cleared / re-derive: forget history
    input  logic [1:0]    blk_sel,           // C-08 (c): CM block = N_BLK << blk_sel ops
    output logic          calibrated,
    output logic          con_ok,            // calibrated AND a c_on is loaded: CM ops are judged
    output logic          judged,            // 1-cycle: this op's vector has been judged
    output logic          both,              // 1-cycle with the verdict of this op
    output logic          op_hit,            // 1-cycle with judged: CM per-op gate shut (0 CM off)
    output logic          op_det,            // 1-cycle with judged: op_hit by a JUDGED CM check (not a hold)
    output logic [1:0]    det_state,         // last op: 0 CLEAR, 1 ONE_RUNG, 2 BOTH_RUNGS
    output logic [1:0]    severity,
    output logic          margin_q,          // level until clear_hist
    output logic [31:0]   thr,
    output logic [31:0]   last_dev,
    // observation only (r3_core freeze ring, read behind diag_open)
    output logic [31:0]   dbg_hist,
    output logic [7:0]    dbg_wpos,
    output logic [7:0]    dbg_mwin,
    // provenance (with judged; observation only, DIAG-gated in r3_core)
    output logic          ev_push,           // this judgement updated the window history
    output logic          ev_cm,             // its mode
    output logic          ev_r1,             // rung 1 pushed (CM off: the op; CM on: the block)
    output logic          ev_blk,            // a CM block ended here
    output logic          ev_mq,             // margin_q rose here
    output logic [5:0]    ev_t,              // the op's dummy total (0 CM off)
    output logic signed [23:0] ev_d,         // the op's deviation, Q.8 (CM off: B0 - median)
    output logic signed [27:0] ev_s,         // the block sum S, Q.8 (0 unless ev_blk)
    output logic [30:0]   ev_v               // its variance, Q8.8: V (block end), v(T) (CM op), var_off (CM off)
);
    localparam int N_BLK = 11;               // var_on / var_off <= 10.9 measured (A-R3-3b)
    wire [6:0] nblk = 7'(N_BLK) << blk_sel;  // 11 / 22 / 44 / 88

    // E[m | T] in Q8.8, exact enumeration over lfsr_seed[17:0] (cm_model.em_table; T > 42 cannot
    // occur and maps to the maximum, m = 28). Checked against the generator by
    // tests/unit/test_r3_detector_ref.py.
    function automatic logic [15:0] em_q(input logic [5:0] t);
        case (t)
            6'd0:  em_q = 16'd512;   6'd1:  em_q = 16'd805;   6'd2:  em_q = 16'd884;
            6'd3:  em_q = 16'd1422;  6'd4:  em_q = 16'd1707;  6'd5:  em_q = 16'd1819;
            6'd6:  em_q = 16'd2271;  6'd7:  em_q = 16'd2575;  6'd8:  em_q = 16'd2703;
            6'd9:  em_q = 16'd3080;  6'd10: em_q = 16'd3372;  6'd11: em_q = 16'd3506;
            6'd12: em_q = 16'd3826;  6'd13: em_q = 16'd4096;  6'd14: em_q = 16'd4228;
            6'd15: em_q = 16'd4503;  6'd16: em_q = 16'd4746;  6'd17: em_q = 16'd4869;
            6'd18: em_q = 16'd5105;  6'd19: em_q = 16'd5320;  6'd20: em_q = 16'd5430;
            6'd21: em_q = 16'd5632;  6'd22: em_q = 16'd5818;  6'd23: em_q = 16'd5912;
            6'd24: em_q = 16'd6081;  6'd25: em_q = 16'd6239;  6'd26: em_q = 16'd6315;
            6'd27: em_q = 16'd6453;  6'd28: em_q = 16'd6583;  6'd29: em_q = 16'd6639;
            6'd30: em_q = 16'd6746;  6'd31: em_q = 16'd6848;  6'd32: em_q = 16'd6886;
            6'd33: em_q = 16'd6962;  6'd34: em_q = 16'd7034;  6'd35: em_q = 16'd7055;
            6'd36: em_q = 16'd7101;  6'd37: em_q = 16'd7141;  6'd38: em_q = 16'd7149;
            default: em_q = 16'd7168;
        endcase
    endfunction

    logic [31:0] median, mad;
    logic [7:0]  w, n, q, kcnt;
    logic        mul_busy;
    logic [31:0] acc;
    logic [31:0] hist;
    logic [7:0]  wpos, mwin;
    logic [15:0] se2, sr2;
    logic [17:0] var_off;
    logic [31:0] thr2;
    logic [31:0] con;
    logic        con_v, win_cm;
    assign con_ok = calibrated && con_v;

    wire signed [32:0] d   = $signed({b0[31], b0}) - $signed({1'b0, median});
    wire [32:0]        ad  = d[32] ? -d : d;
    wire [31:0]        dev = ad[32] ? 32'hFFFF_FFFF : ad[31:0];
    wire               r1  = dev > thr;

    // ---- CM pipeline: 4 stages after v_valid, judged on the 5th cycle (CM off: the 1st)
    logic [3:0]         cp;
    logic signed [20:0] c_sd;             // Q.8, |d| <= 0xFFFFF
    logic [39:0]        c_d2;
    logic [31:0]        c_dev;
    logic [23:0]        c_v;
    logic [57:0]        c_lhs;
    logic [55:0]        c_rhs;
    logic signed [27:0] s_acc, c_ss;      // |S| <= 88 * 0xFFFFF < 2^27
    logic [26:0]        c_sa;
    logic [30:0]        v_acc, c_vb;      // V <= 88 * (2^24 - 1) < 2^31
    logic [6:0]         bcnt;
    logic               c_blk, c_hit, c_sat;
    logic [5:0]         c_t;
    logic [53:0]        c_s2;
    logic [71:0]        c_lb;
    logic [62:0]        c_rb;
    // A-R3-5: the CM deviation from the CM-on centre, Q.8
    wire signed [40:0]  dq    = $signed({b0[31], b0, 8'h0}) - $signed({{9{con[31]}}, con});
    wire        [40:0]  adq   = dq[40] ? -dq : dq;
    wire        [19:0]  dq20  = (adq > 41'hFFFFF) ? 20'hFFFFF : adq[19:0];
    wire  [15:0]        thr16 = (acc > 32'd65535) ? 16'hFFFF : acc[15:0];
    wire  [28:0]        em_se = em_q(v_t) * se2;
    wire signed [27:0]  s_new = s_acc + 28'(c_sd);
    wire  [30:0]        v_new = v_acc + 31'(c_v);
    // >= : a block never overruns, even if blk_sel were to shrink mid-block (it is locked in r3_core)
    wire                blk_last = (bcnt >= nblk - 7'd1);
    wire                cm_fin = cp[3];
    wire                rb     = c_blk && ({7'h0, c_lb} > {c_rb, 16'h0});
    wire                r1_in  = cm_fin ? rb : r1;
    wire                cm_judge = calibrated && con_v && !cal_load && !clear_hist;
    // CM-off deviation as Q.8 for provenance, saturated to the 24-bit field
    wire signed [23:0]  d_off = (d > 33'sd32767) ? 24'sh7FFF00 : (d < -33'sd32767) ? -24'sh7FFF00
                              : {d[15:0], 8'h0};

    // A-R3-4 (e): this judgement's mode differs from the window's -> the window starts empty
    wire               j_off  = v_valid && !v_cm;
    wire               sw     = (j_off && win_cm) || (cm_fin && !win_cm);
    wire [31:0]        hist_b = sw ? 32'h0 : hist;
    wire [7:0]         wpos_b = sw ? 8'h0 : wpos;
    wire [7:0]         mwin_b = sw ? 8'h0 : mwin;

    wire [31:0]        wmask = (w >= 8'd32) ? 32'hFFFF_FFFF : ((32'd1 << w) - 32'd1);
    wire [31:0]        nh  = {hist_b[30:0], r1_in};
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
            cp <= '0; c_sd <= '0; c_d2 <= '0; c_dev <= '0; c_v <= '0; c_lhs <= '0; c_rhs <= '0;
            s_acc <= '0; c_sa <= '0; v_acc <= '0; c_vb <= '0; bcnt <= '0; c_blk <= 1'b0;
            c_hit <= 1'b0; c_sat <= 1'b0; c_s2 <= '0; c_lb <= '0; c_rb <= '0; c_ss <= '0; c_t <= '0;
        end else begin
            cp <= {cp[2:0], v_valid && v_cm};
            if (v_valid && v_cm) begin                                   // stage 0
                c_sd  <= dq[40] ? -$signed({1'b0, dq20}) : $signed({1'b0, dq20});
                c_d2  <= dq20 * dq20;
                c_v   <= 24'(sr2) + 24'(em_se >> 8);
                c_dev <= dev;
                c_t   <= v_t;
                c_sat <= (adq > 41'hFFFFF) || (thr > 32'd65535);
            end
            if (cp[0]) begin                                             // stage 1
                c_lhs <= c_d2 * var_off;
                c_rhs <= thr2 * c_v;
                c_sa  <= s_new[27] ? 27'(-s_new) : 27'(s_new);
                c_ss  <= s_new;
                c_vb  <= v_new;
                c_blk <= blk_last;
                if (blk_last) begin s_acc <= '0; v_acc <= '0; bcnt <= '0; end
                else begin s_acc <= s_new; v_acc <= v_new; bcnt <= bcnt + 7'd1; end
            end
            if (cp[1]) begin                                             // stage 2
                c_hit <= ({14'h0, c_lhs} > {c_rhs, 16'h0}) || c_sat;
                c_s2  <= c_sa * c_sa;
            end
            if (cp[2]) begin                                             // stage 3
                c_lb <= c_s2 * var_off;
                c_rb <= thr2 * c_vb;
            end
            // a block never spans a CM-off op, a history clear or a new calibration
            if (cal_load || clear_hist || (v_valid && !v_cm)) begin
                s_acc <= '0; v_acc <= '0; bcnt <= '0;
            end
        end
    end

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            median <= '0; mad <= 32'd1; w <= 8'd16; n <= 8'd4; q <= 8'd3; thr <= '1;
            calibrated <= 1'b0; mul_busy <= 1'b0; acc <= '0; kcnt <= '0;
            hist <= '0; wpos <= '0; mwin <= '0; both <= 1'b0; det_state <= '0;
            severity <= '0; margin_q <= 1'b0; last_dev <= '0; judged <= 1'b0;
            se2 <= 16'd1; sr2 <= 16'd1; var_off <= 18'd3; thr2 <= '1; op_hit <= 1'b0; op_det <= 1'b0;
            con <= '0; con_v <= 1'b0; win_cm <= 1'b0;
            ev_push <= 1'b0; ev_cm <= 1'b0; ev_r1 <= 1'b0; ev_blk <= 1'b0; ev_mq <= 1'b0;
            ev_t <= '0; ev_d <= '0; ev_s <= '0; ev_v <= '0;
        end else begin
            both   <= 1'b0;
            ev_push <= 1'b0; ev_r1 <= 1'b0; ev_blk <= 1'b0; ev_mq <= 1'b0;
            if (j_off || cm_fin) begin
                ev_cm <= cm_fin;
                ev_t  <= cm_fin ? c_t : 6'd0;
                ev_d  <= cm_fin ? 24'(c_sd) : d_off;
                ev_s  <= (cm_fin && c_blk) ? c_ss : 28'sd0;
                ev_v  <= !cm_fin ? 31'(var_off) : c_blk ? c_vb : 31'(c_v);
            end
            judged <= (v_valid && !v_cm) || cm_fin;   // every vector is judged (uncalibrated: CLEAR)
            // an unjudged CM op (uncalibrated, clear, reload) keeps its ciphertext (fail closed)
            op_hit <= cm_fin && (!cm_judge || c_hit);
            op_det <= cm_fin && cm_judge && c_hit;
            if (cal_load) begin
                median <= cal_median;
                mad    <= (cal_mad == 32'd0) ? 32'd1 : cal_mad;
                w      <= (cal_w > 8'd32) ? 8'd32 : cal_w;
                n      <= cal_n;
                q      <= cal_q;
                kcnt   <= cal_k1;
                acc    <= '0;
                se2    <= (cal_se2 == 16'd0) ? 16'd1 : cal_se2;
                sr2    <= (cal_sr2 == 16'd0) ? 16'd1 : cal_sr2;
                con    <= cal_con;
                con_v  <= (cal_con != 32'd0);
                var_off <= 18'((cal_sr2 == 16'd0) ? 16'd1 : cal_sr2)
                         + 18'({((cal_se2 == 16'd0) ? 16'd1 : cal_se2), 1'b0});
                mul_busy   <= 1'b1;
                calibrated <= 1'b0;
                hist <= '0; wpos <= '0; mwin <= '0; margin_q <= 1'b0;
            end else if (mul_busy) begin
                // thr = k1 * mad by repeated addition (k1 <= 255 cycles, once per load)
                if (kcnt == 8'd0) begin
                    thr <= acc; thr2 <= thr16 * thr16; mul_busy <= 1'b0; calibrated <= 1'b1;
                end else begin
                    acc  <= acc + mad;
                    kcnt <= kcnt - 8'd1;
                end
            end else if (clear_hist) begin
                hist <= '0; wpos <= '0; mwin <= '0; margin_q <= 1'b0; det_state <= '0;
            end else if (calibrated && (j_off || (cm_fin && c_blk && con_v))) begin
                win_cm    <= cm_fin;
                ev_push   <= 1'b1;
                ev_r1     <= r1_in;
                ev_blk    <= cm_fin;
                hist      <= nh;
                last_dev  <= cm_fin ? c_dev : dev;
                both      <= r1_in && r2;
                det_state <= (r1_in && r2) ? 2'd2 : (r1_in || (cm_fin && c_hit)) ? 2'd1 : 2'd0;
                if (cm_fin)
                    severity <= (rb && r2) ? 2'd3 : rb ? 2'd2 : c_hit ? 2'd1 : 2'd0;
                else
                    severity <= !r1 ? 2'd0 : (dev <= (thr << 1)) ? 2'd1
                              : (dev <= (thr << 2)) ? 2'd2 : 2'd3;
                if (wpos_b + 8'd1 >= w) begin
                    wpos <= '0;
                    if (pc != 0 && !r2) begin
                        mwin <= mwin_b + 8'd1;
                        if (mwin_b + 8'd1 >= q && q != 8'd0) begin
                            margin_q <= 1'b1;
                            ev_mq    <= !margin_q;
                        end
                    end else begin
                        mwin <= '0;
                    end
                end else begin
                    wpos <= wpos_b + 8'd1;
                    mwin <= mwin_b;
                end
            end else if (calibrated && cm_fin) begin   // a CM op inside a block (or no c_on): per-op only
                if (sw) begin hist <= '0; wpos <= '0; mwin <= '0; win_cm <= 1'b1; end
                last_dev  <= c_dev;
                det_state <= (con_v && c_hit) ? 2'd1 : 2'd0;
                severity  <= (con_v && c_hit) ? 2'd1 : 2'd0;
            end
        end
    end
endmodule
