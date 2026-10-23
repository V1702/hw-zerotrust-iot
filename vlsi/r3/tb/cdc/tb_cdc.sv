// tb_cdc.sv — multi-clock CROSSING bench for ro_bank_r3 + sensor_r3 (Icarus, R3_SIM_CDC).
//
// Each ring's divided clock is an independent bench clock (period 40 ns / RATIO, per-ring spread
// +-11 %, incommensurate with clk and with each other), and every ring->clk crossing bit has a
// fixed 0.3..3.0 ns skew (r3_xing). A clk-domain READ of a ring value is TORN if the value it
// captures is not the value the ring register actually held (snapshot / stopped counter), or,
// for a running counter, differs from the value at its sampling edge by more than 1 count.
//
//   +define+OLD_RTL  -> the pre-fix RTL (tb/cdc/ro_bank_r3_old_cdc.sv + sensor_r3 @3479d13):
//                       MUST tear (mutation control).
//   default          -> the fixed RTL: MUST NOT tear.
// Plusargs: +ratio=<counts per clk>  +reads=<min reads per ring per consumer>
// Prints one CDC_RING line per ring and a CDC_SUMMARY line.
`timescale 1ns/1ps

module tb_cdc;
    localparam int N = 4, CW = 14, MASK = (1 << CW) - 1;
    real    RATIO;
    longint NREADS;
    real    per [N];

    // rst_n FALLS at 1 ns: async-reset flops in a ring domain whose clock has not ticked yet
    // must still see a reset edge (on hw the GSR initialises them); an initial 0 has no edge
    logic clk = 1'b0, rst_n = 1'b1;
    initial #1 rst_n = 1'b0;
    logic [N-1:0] rclk = '0;
    always #20 clk = ~clk;

    initial begin
        if (!$value$plusargs("ratio=%f", RATIO)) RATIO = 2.58;
        if (!$value$plusargs("reads=%d", NREADS)) NREADS = 1000000;
        for (int i = 0; i < N; i++) per[i] = 40.0 / RATIO * (1.0 + 0.071 * (i - 1.5)) * 1.000731;
    end
    for (genvar i = 0; i < N; i++) begin : g_clk
        initial begin
            #(3.3 * i + 1.17);
            forever #(per[i] / 2.0) rclk[i] = ~rclk[i];
        end
    end

    logic op_start = 0, round_tick = 0, op_done = 0, op_abort = 0, puf_start = 0, puf_clr = 0;
    wire  ring_en, x_valid, puf_busy, puf_done;
    wire [3:0]      x_idx;
    wire [15:0]     x;
    wire [N*32-1:0] puf_cnt;
    wire [N*CW-1:0] cnt;
`ifdef OLD_RTL
    ro_bank_r3 #(.N_RO(N)) u_ro (.clk, .rst_n, .enable(ring_en), .cnt, .sim_rate('0),
                                 .sim_ro_clk(rclk));
    sensor_r3 #(.N_RO(N), .PUF_LOG2(8)) u_sens (.clk, .rst_n, .cnt, .ring_en, .op_start,
        .round_tick, .op_done, .op_abort, .x_valid, .x_idx, .x, .puf_start, .puf_clr, .puf_busy,
        .puf_done, .puf_cnt);
    wire s_read = u_sens.meas || (u_sens.settle != 0);     // reads cnt every clk
    wire p_read = u_sens.pmode;                             // reads cnt every clk
`else
    wire            snap_req;
    wire [N*CW-1:0] snap;
    wire [N-1:0]    snap_ack;
    ro_bank_r3 #(.N_RO(N)) u_ro (.clk, .rst_n, .enable(ring_en), .count_en(1'b1), .cnt, .snap_req, .snap,
                                 .snap_ack, .sim_rate('0), .sim_ro_clk(rclk));
    sensor_r3 #(.N_RO(N), .PUF_LOG2(8), .SUB_LOG2(2)) u_sens (.clk, .rst_n, .cnt, .snap_req,
        .snap, .snap_ack, .ring_en, .op_start, .round_tick, .op_done, .op_abort, .x_valid,
        .x_idx, .x, .puf_start, .puf_clr, .puf_busy, .puf_done, .puf_cnt);
    wire s_read = u_sens.pend && u_sens.acked;             // srd <= snap at this edge
    wire p_read = (u_sens.pst == 3'd1 || u_sens.pst == 3'd3) && (u_sens.sc == 0);
`endif

    // ------------------------------------------------------------------ per-ring checkers
    longint s_rd [N], s_torn [N], s_exact_bad [N], p_rd [N], p_torn [N], p_exact_bad [N];
    longint sh [N], sh_base [N];
    longint n_x = 0;
    longint p_runs = 0, p_total_bad = 0, x_n = 0, x_ffff = 0, x_big = 0, ops = 0;
    for (genvar i = 0; i < N; i++) begin : g_chk
        logic [CW-1:0] t1, t2;                              // true count at the g_s1 edge, aligned
        logic [CW-1:0] rd;
        int            lag;
        always @(posedge u_ro.g_ring[i].cnt_clk) sh[i] = sh[i] + 1;
        initial begin sh[i] = 0; s_rd[i] = 0; s_torn[i] = 0; s_exact_bad[i] = 0;
                      p_rd[i] = 0; p_torn[i] = 0; p_exact_bad[i] = 0; end
        always @(posedge clk) begin
            rd  = cnt[i*CW +: CW];
            lag = (int'(t2) - int'(rd)) & MASK;
            if (rst_n && (s_read || p_read) && ($isunknown(rd) || $isunknown(t2))) n_x++;
            if (rst_n && s_read) begin
                s_rd[i]++;
`ifdef OLD_RTL
                if (lag > 1) s_torn[i]++;
                if (lag != 0) s_exact_bad[i]++;
`else
                if (u_ro.g_ring[i].snap_x !== u_ro.g_ring[i].snap_r) begin
                    s_torn[i]++; s_exact_bad[i]++;
                end
`endif
            end
            if (rst_n && p_read) begin
                p_rd[i]++;
                if (lag > 1) p_torn[i]++;
`ifdef OLD_RTL
                if (lag != 0) p_exact_bad[i]++;
`else
                if (rd !== u_ro.g_ring[i].bin_cnt) p_exact_bad[i]++;   // stopped: must be exact
`endif
            end
            t1 <= u_ro.g_ring[i].bin_cnt;
            t2 <= t1;
        end
    end

    // window bound: <= 10 clks per window, +11 % ring spread, +2 per ring for edge effects
    int x_bound;
    initial x_bound = int'(N * (10.0 * RATIO * 1.12 + 2.0));
    always @(posedge clk) if (x_valid) begin
        x_n++;
        if (x == 16'hFFFF) x_ffff++;
        if (x > x_bound) x_big++;
    end

    // PUF end-to-end: the totals vs the true number of counter edges over the run
`ifdef OLD_RTL
    logic pmode_q = 1'b0;
    always @(posedge clk) begin
        if (u_sens.pmode && !pmode_q) for (int i = 0; i < N; i++) sh_base[i] = sh[i];
        pmode_q <= u_sens.pmode;
    end
    localparam int TOL = 4;                                 // pipeline edges at the window ends
`else
    always @(posedge clk) if (u_sens.pst == 3'd3 && u_sens.sc == 0 && u_sens.pwarm)  // warm-up re-baseline
        for (int i = 0; i < N; i++) sh_base[i] = sh[i];
    localparam int TOL = 0;                                 // stopped at both ends: exact
`endif
    longint want, got;
    always @(posedge clk) if (puf_done) begin
        #1;
        p_runs++;
        for (int i = 0; i < N; i++) begin
            want = sh[i] - sh_base[i];
            got  = puf_cnt[32*i +: 32];
            if (got - want > TOL || want - got > TOL) begin
                p_total_bad++;
                if (p_total_bad <= 3) $display("CDC_DBG puf ring=%0d want=%0d got=%0d", i, want, got);
            end
        end
    end

    // ------------------------------------------------------------------ stimulus
    task automatic do_op();
        @(posedge clk) op_start <= 1'b1;
        @(posedge clk) op_start <= 1'b0;
        repeat (7) @(posedge clk);
        for (int r = 0; r < 14; r++) begin
            @(posedge clk) round_tick <= 1'b1;
            @(posedge clk) round_tick <= 1'b0;
            repeat (6) @(posedge clk);
        end
        @(posedge clk) op_done <= 1'b1;
        @(posedge clk) op_done <= 1'b0;
        repeat (2) @(posedge clk);
        ops++;
    endtask

    function automatic longint min_rd(input bit puf);
        min_rd = 64'h7FFFFFFFFFFFFFFF;
        for (int i = 0; i < N; i++) begin
            if (!puf && s_rd[i] < min_rd) min_rd = s_rd[i];
            if (puf && p_rd[i] < min_rd) min_rd = p_rd[i];
        end
    endfunction

    initial begin
        repeat (5) @(posedge clk);
        rst_n <= 1'b1;
        repeat (5) @(posedge clk);
        while (min_rd(0) < NREADS) do_op();
        repeat (20) @(posedge clk);
        while (min_rd(1) < NREADS) begin
            @(posedge clk) puf_start <= 1'b1;
            @(posedge clk) puf_start <= 1'b0;
            @(posedge puf_done);
            repeat (3) @(posedge clk);
        end
        for (int i = 0; i < N; i++)
            $display("CDC_RING ring=%0d period_ns=%0.3f s_reads=%0d s_torn=%0d s_exact_bad=%0d p_reads=%0d p_torn=%0d p_exact_bad=%0d",
                     i, per[i], s_rd[i], s_torn[i], s_exact_bad[i], p_rd[i], p_torn[i], p_exact_bad[i]);
        $display("CDC_SUMMARY rtl=%s ratio=%0.2f ops=%0d x=%0d x_ffff=%0d x_over_bound=%0d bound=%0d puf_runs=%0d puf_total_bad=%0d x_reads=%0d",
`ifdef OLD_RTL
                 "old",
`else
                 "fixed",
`endif
                 RATIO, ops, x_n, x_ffff, x_big, x_bound, p_runs, p_total_bad, n_x);
        $finish;
    end
endmodule
