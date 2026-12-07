// tb_snap_bias.sv — snapshot-interval BIAS bench (Icarus, R3_SIM_CDC): does the measured per-round
// window, and so B0, depend on CM mode or on the spacing between ops? (config/r3_snapshot_bias.json)
//
// The production path, unmodified: aes256_r3 (HOLD 8, CM datapath, real_rnd) -> the r3_core glue
// (count gate = real_rnd delayed 2 clks, op_start / round_tick / op_done gated as in r3_core.sv
// lines 85-117) -> ro_bank_r3 (16 rings) -> sensor_r3. Each ring's divided clock is an independent
// bench clock (period 40 ns / RATIO, per-ring spread +-10.7 %, incommensurate), and every ring->clk
// crossing bit has a fixed 0.3..3.0 ns skew (r3_xing), as in tb_cdc.sv.
//
// TRUE interval (the spec, r3_core.sv line 85-87): each window sums the 8 HOLD clks of one real
// round, so E[x] = 8 * S per window and E[B0] = 112 * S per op, S = sum_i 40 / per_i (counts per
// clk over the 16 rings). The bench prints S and one OPV line per completed vector; the analysis
// (vlsi/r3/tb/cdc/snap_bias.py) forms measured - true.
//
// Schedule (+sched): 0 = FIXED: op k+1's start pulse `gap` idle clks after op k's done cycle;
//                    1 = CORE: the earliest start r3_core allows (data_go needs !pend_valid, which
//                        clears only after the done window's x -> feat v_valid -> detector judged:
//                        CM off +1, CM on +5 clks, r3_core.sv lines 220-252, detector_r3.sv 129/241),
//                        plus `gap` extra idle clks.
// Mutation controls (must be DETECTED): +define+MUT_GATE_ACTIVE  count gate from `busy` (counts
// the dummy rounds: the pre-A-R3-3 gate); +define+MUT_REQ_LAG  one extra clk on snap_req into the
// rings (request lags the count gate by one clk).
// C-08: the bank also carries the reference ring (ring N, own clock inside the same spread): its ack
// is part of every handshake, as in r3_core; it is not in x, B0 or S.
// Plusargs: +ratio +cm=0|1 +sched=0|1 +gap +ops +warm +seed
`timescale 1ns/1ps

module tb_snap_bias;
    localparam int N = 16, CW = 14, NB = N + 1;   // NB: + the C-08 reference ring
    real    RATIO, S, C;
    int     CM, SCHED, GAP, NOPS, WARM, SEED;
    logic [31:0] rs;                                // bench RNG state (xorshift32), from +seed
    function automatic logic [31:0] rnd();
        rs = rs ^ (rs << 13); rs = rs ^ (rs >> 17); rs = rs ^ (rs << 5);
        return rs;
    endfunction
    real    per [NB];

    logic clk = 1'b0, rst_n = 1'b1;
    initial #1 rst_n = 1'b0;
    logic [NB-1:0] rclk = '0;
    always #20 clk = ~clk;

    initial begin
        if (!$value$plusargs("ratio=%f", RATIO)) RATIO = 2.58;
        if (!$value$plusargs("cm=%d", CM)) CM = 0;
        if (!$value$plusargs("sched=%d", SCHED)) SCHED = 1;
        if (!$value$plusargs("gap=%d", GAP)) GAP = 0;
        if (!$value$plusargs("ops=%d", NOPS)) NOPS = 4000;
        if (!$value$plusargs("warm=%d", WARM)) WARM = 16;
        if (!$value$plusargs("seed=%d", SEED)) SEED = 1;
        S = 0.0; C = 0.0;
        for (int i = 0; i < N; i++) begin
            per[i] = 40.0 / RATIO * (1.0 + 0.0142 * (i - 7.5)) * 1.000731;
            S = S + 40.0 / per[i];
`ifndef FORMAL
            // r3_xing skews of snap_req (SEED 4i) and count_en (SEED 64+i), bit 0: the request and
            // the gate reach ring i |dr - dc| apart, so B0 loses E = |dr - dc| / per_i counts per op
            // at one end (B0 telescopes). Same formula as r3_xing D_PS.
            C = C + ((((4*i) * 7919 + 17) % 2701) - (((64+i) * 7919 + 17) % 2701) < 0 ?
                     (((64+i) * 7919 + 17) % 2701) - (((4*i) * 7919 + 17) % 2701) :
                     (((4*i) * 7919 + 17) % 2701) - (((64+i) * 7919 + 17) % 2701)) / 1000.0 / per[i];
`endif
        end
        per[N] = 40.0 / RATIO * (1.0 + 0.0142 * 0.37) * 1.000731;   // reference ring: inside the spread
    end
    for (genvar i = 0; i < NB; i++) begin : g_clk
        initial begin
            #(0.83 * i + 1.17);
            forever #(per[i] / 2.0) rclk[i] = ~rclk[i];
        end
    end

    // ------------------------------------------------------------------ DUT: r3_core's path
    logic         start = 1'b0, cm_mode = 1'b0;
    logic [127:0] seed_v = '0;
    wire  [127:0] ct;
    wire          done, busy, round_tick, real_rnd, rk_loaded;
    wire  [3:0]   round_idx;
    wire  [5:0]   dummies;
    aes256_r3 #(.HOLD(8)) u_aes (.clk, .rst_n, .start, .key({8{32'h0F1E2D3C}}),
        .pt(128'h00112233445566778899AABBCCDDEEFF), .cm_mode, .lfsr_seed(seed_v), .zeroize(1'b0),
        .ct, .done, .busy, .round_tick, .round_idx, .dummies, .real_rnd, .rk_loaded);

    logic data_op;                                  // r3_core: set by data_go, cleared after done
    always_ff @(posedge clk or negedge rst_n)
        if (!rst_n) data_op <= 1'b0;
        else if (start) data_op <= 1'b1;
        else if (done && data_op) data_op <= 1'b0;

    logic rr_q, cnt_gate;                           // r3_core.sv lines 88-91
`ifdef MUT_GATE_ACTIVE
    wire  gate_src = busy;
`else
    wire  gate_src = real_rnd;
`endif
    always_ff @(posedge clk or negedge rst_n)
        if (!rst_n) begin rr_q <= 1'b0; cnt_gate <= 1'b0; end
        else begin rr_q <= gate_src; cnt_gate <= rr_q; end

    wire            ring_en, x_valid, puf_busy, puf_done, snap_req;
    wire [3:0]      x_idx;
    wire [15:0]     x;
    wire [N*32-1:0] puf_cnt;
    wire [NB*CW-1:0] cnt, snap;
    wire [NB-1:0]    snap_ack;
`ifdef MUT_REQ_LAG
    logic req_ring;
    always_ff @(posedge clk or negedge rst_n) if (!rst_n) req_ring <= 1'b0; else req_ring <= snap_req;
`else
    wire  req_ring = snap_req;
`endif
    ro_bank_r3 #(.N_RO(NB)) u_ro (.clk, .rst_n, .enable(ring_en), .count_en(cnt_gate), .cnt,
        .snap_req(req_ring), .snap, .snap_ack, .sim_rate('0), .sim_ro_clk(rclk));
    sensor_r3 #(.N_RO(N), .PUF_LOG2(8), .SUB_LOG2(2)) u_sens (.clk, .rst_n, .cnt, .snap_req,
        .snap, .snap_ack, .ring_en, .op_start(start), .round_tick(round_tick && data_op),
        .op_done(done && data_op), .op_abort(1'b0), .x_valid, .x_idx, .x, .puf_start(1'b0),
        .puf_clr(1'b0), .puf_busy, .puf_done, .puf_cnt, .ref_tot(), .ref_smp(), .ref_sub());

    // ------------------------------------------------------------------ schedule
    localparam logic [1:0] T_ISSUE = 2'd0, T_RUN = 2'd1, T_WAITX = 2'd2, T_WAIT = 2'd3;
    logic [1:0] ts = T_ISSUE;
    int         cnt_w = 0, issued = 0;
    logic       stopped_since_done = 1'b0;
    int         n_stopped = 0;                      // inter-op gaps in which the rings stopped
    always @(posedge clk) if (rst_n) begin
        start <= 1'b0;
        if (ts != T_RUN && ts != T_ISSUE && !ring_en) stopped_since_done = 1'b1;
        case (ts)
            T_ISSUE: if (issued < WARM + NOPS) begin
                start <= 1'b1; cm_mode <= CM[0];
                seed_v <= {rnd(), rnd(), rnd(), rnd()};
                issued++; ts <= T_RUN;
            end
            T_RUN: if (done) begin
                stopped_since_done = 1'b0;
                if (SCHED == 1) ts <= T_WAITX;
                else if (GAP == 0) begin
                    if (issued < WARM + NOPS) begin
                        start <= 1'b1; seed_v <= {rnd(), rnd(), rnd(), rnd()};
                        issued++;
                    end
                    ts <= T_RUN;
                end else begin cnt_w <= GAP - 1; ts <= T_WAIT; end
            end
            // x of the done window is valid in cycle t; the core's data_go is in t+3 (CM off) / t+7
            T_WAITX: if (x_valid && x_idx == 4'd13) begin
                cnt_w <= (CM != 0 ? 5 : 1) + GAP; ts <= T_WAIT;
            end
            T_WAIT: if (cnt_w == 0) begin
                if (stopped_since_done) n_stopped++;
                if (issued < WARM + NOPS) begin
                    start <= 1'b1; seed_v <= {rnd(), rnd(), rnd(), rnd()};
                    issued++; ts <= T_RUN;
                end else ts <= T_ISSUE;
            end else cnt_w <= cnt_w - 1;
        endcase
    end

    // ------------------------------------------------------------------ observation
    // handshake latency (request toggle -> all acks back) and the count-gate clks per window
    int  hs_max = 0, hs_cur = 0, gc = 0;
    int  gc_hist [0:63];
    logic req_q = 1'b0;
    initial for (int j = 0; j < 64; j++) gc_hist[j] = 0;
    always @(posedge clk) if (rst_n) begin
        if (snap_ack != {NB{snap_req}}) begin
            hs_cur++;
            if (hs_cur > hs_max) hs_max = hs_cur;
        end else hs_cur = 0;
        if (snap_req != req_q) begin
            gc_hist[gc > 63 ? 63 : gc]++;
            gc = 0;
        end
        if (cnt_gate) gc++;
        req_q <= snap_req;
    end

    // one OPV line per completed vector: x[0..13], and whether the op was a warm-up
    int   xs [14];
    int   nvec = 0;
    always @(posedge clk) if (rst_n && x_valid) begin
        xs[x_idx] = 32'(x);
        if (x_idx == 4'd13) begin
            if (nvec >= WARM)
                $display("OPV %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d",
                         xs[0], xs[1], xs[2], xs[3], xs[4], xs[5], xs[6], xs[7], xs[8], xs[9],
                         xs[10], xs[11], xs[12], xs[13]);
            nvec++;
            if (nvec == WARM + NOPS) begin
                repeat (4) @(posedge clk);
                $write("GATE_HIST");
                for (int j = 0; j < 64; j++) if (gc_hist[j] != 0) $write(" %0d:%0d", j, gc_hist[j]);
                $display("");
                $display("BIAS_CELL rtl=%s ratio=%0.4f cm=%0d sched=%0d gap=%0d ops=%0d warm=%0d seed=%0d S=%0.9f C=%0.9f hs_max_clks=%0d rings_stopped_gaps=%0d",
`ifdef MUT_GATE_ACTIVE
                         "mut_gate_active",
`elsif MUT_REQ_LAG
                         "mut_req_lag",
`elsif FORMAL
                         "noskew",
`else
                         "fixed",
`endif
                         RATIO, CM, SCHED, GAP, NOPS, WARM, SEED, S, C, hs_max, n_stopped);
                $finish;
            end
        end
    end

    // watchdog: a vector must complete every 20000 clks (a lost done window would hang T_WAITX)
    int idle = 0;
    always @(posedge clk) if (rst_n) begin
        idle = x_valid ? 0 : idle + 1;
        if (idle > 20000) begin
            $display("BIAS_TIMEOUT vectors=%0d issued=%0d", nvec, issued);
            $finish;
        end
    end

    initial begin
        rs = 32'h9E3779B9 ^ SEED[31:0];
        repeat (5) @(posedge clk);
        rst_n <= 1'b1;
    end
endmodule
