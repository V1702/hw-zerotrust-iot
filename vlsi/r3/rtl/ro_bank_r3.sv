// ro_bank_r3.sv — the 16-RO array: 3-stage ring, /2^PRESCALE ripple pre-divider, CW-bit counter
// clocked by the divided ring ("cnt_clk"), exposed per ring through TWO read paths:
//
//  (a) STATIC path `cnt` (Gray -> 2-FF -> binary, clk domain). Valid ONLY while the rings are
//      stopped and settled: a running counter changes several bits per clk and the skewed bits
//      tear the sample (every running read was +k*16384 on hw, R3_PUF_LOCK_HANDOFF.md section 9).
//      Used by the PUF (stop-then-read) and as LFSR entropy.
//  (b) SNAPSHOT path for running reads (leakage sensor). A clk-domain toggle `snap_req` is
//      synchronised into each ring's cnt_clk domain, which copies its counter into `snap` and
//      toggles its ack; the ack is synchronised back (`snap_ack`). `snap[i]` is stable from the
//      moment `snap_ack[i] == snap_req` until the next request toggle, so it is read only then.
//      The handshake needs the ring RUNNING (no cnt_clk edges otherwise).
//  (c) COUNT GATE (A-R3-3). The counter advances only while `count_en` (clk domain) is high,
//      synchronised into each cnt_clk domain through the SAME 2-FF depth as `snap_req`, so a gate
//      edge and a request toggle issued in the same clk land on the same cnt_clk edge (+- one edge
//      of routing skew). The core holds count_en high in real AES rounds and in PUF mode only.
//
// Ring cells carry LOC/BEL constraints (r3_ro_loc.xdc, r3_ro_loop.tcl). Crossing constraints:
// r3.xdc (set_max_delay -datapath_only + set_bus_skew).
//
// Simulation models (a combinational ring cannot be simulated):
//  R3_SIM      cnt_clk = clk, gated by `enable`; each count advances sim_rate[i] per clk.
//  R3_SIM_CDC  cnt_clk = the bench's independent clock sim_ro_clk[i] & enable (+1 per edge), and
//              every ring->clk crossing gets per-bit transport skew (r3_xing) so torn reads are
//              possible exactly where the hardware can tear.
`timescale 1ns/1ps

module r3_xing #(parameter int W = 1, parameter int SEED = 0) (
    input  logic [W-1:0] a,
    output logic [W-1:0] y
);
`ifdef R3_SIM_CDC
`ifndef FORMAL
`define R3_XING_SKEW
`endif
`endif
`ifdef R3_XING_SKEW
    // 0.3 .. 3.0 ns per bit, fixed per (SEED, bit): models unequal routing of a crossing bus
    for (genvar k = 0; k < W; k++) begin : g_b
        localparam int D_PS = 300 + ((SEED * 7919 + k * 104729 + 17) % 2701);
        assign #(D_PS / 1000.0) y[k] = a[k];
    end
`else
    assign y = a;
`endif
endmodule

module ro_bank_r3 #(
    parameter int N_RO     = 16,
    parameter int PRESCALE = 2,
    parameter int CW       = 14
) (
    input  logic                 clk,
    input  logic                 rst_n,
    input  logic                 enable,
    input  logic                 count_en,     // clk domain: the counters advance only while high
    output logic [N_RO*CW-1:0]   cnt,          // static path: ring i at [i*CW +: CW], clk domain
    input  logic                 snap_req,     // clk-domain toggle: snapshot every ring
    output logic [N_RO*CW-1:0]   snap,         // cnt_clk-domain snapshots (read only when acked)
    output logic [N_RO-1:0]      snap_ack,     // clk domain: ring i done when == snap_req
    input  logic [N_RO*8-1:0]    sim_rate,     // R3_SIM only: counts per clk, ring i at [8i+:8]
    input  logic [N_RO-1:0]      sim_ro_clk    // R3_SIM_CDC only: ring i's divided clock
);
    function automatic logic [CW-1:0] gray2bin(input logic [CW-1:0] g);
        for (int k = 0; k < CW; k++) gray2bin[k] = ^(g >> k);
    endfunction

    for (genvar i = 0; i < N_RO; i++) begin : g_ring
        logic          cnt_clk, ce;
        logic [CW-1:0] inc;
`ifdef R3_SIM
        assign cnt_clk = clk;
        assign ce      = enable;
        assign inc     = CW'(sim_rate[8*i +: 8]);
`elsif R3_SIM_CDC
        assign cnt_clk = sim_ro_clk[i] & enable;
        assign ce      = 1'b1;
        assign inc     = CW'(1);
`else
        (* keep = "true", DONT_TOUCH = "true", ALLOW_COMBINATORIAL_LOOPS = "true" *)
        logic [2:0] ring;
        assign ring[0] = enable & ~ring[2];
        assign ring[1] = ~ring[0];
        assign ring[2] = ~ring[1];
        wire ro_clk = ring[2];

        (* DONT_TOUCH = "true" *) logic [PRESCALE:0] ripple;
        always_ff @(posedge ro_clk or negedge rst_n)
            if (!rst_n) ripple[0] <= 1'b0; else ripple[0] <= ~ripple[0];
        for (genvar p = 1; p <= PRESCALE; p++) begin : g_pre
            always_ff @(posedge ripple[p-1] or negedge rst_n)
                if (!rst_n) ripple[p] <= 1'b0; else ripple[p] <= ~ripple[p];
        end
        assign cnt_clk = ripple[PRESCALE];
        assign ce      = 1'b1;
        assign inc     = CW'(1);
`endif

        // ---------------- cnt_clk domain: counter + snapshot on a synchronised request
        (* DONT_TOUCH = "true" *) logic [CW-1:0] bin_cnt;
        (* ASYNC_REG = "TRUE" *) logic [1:0] cq;      // count-gate synchroniser (depth = rq's)
        always_ff @(posedge cnt_clk or negedge rst_n)
            if (!rst_n) bin_cnt <= '0; else if (ce && cq[1]) bin_cnt <= bin_cnt + inc;

        logic                            req_x, cen_x;
        (* ASYNC_REG = "TRUE" *) logic [1:0] rq;      // request synchroniser
        logic                            rq_h;       // last request seen = the ack toggle
        (* DONT_TOUCH = "true" *) logic [CW-1:0] snap_r;
        r3_xing #(.W(1), .SEED(4*i + 0)) u_xr (.a(snap_req), .y(req_x));
        r3_xing #(.W(1), .SEED(64 + i))  u_xc (.a(count_en), .y(cen_x));
        always_ff @(posedge cnt_clk or negedge rst_n)
            if (!rst_n) begin rq <= '0; cq <= '0; rq_h <= 1'b0; snap_r <= '0; end
            else if (ce) begin
                rq   <= {rq[0], req_x};
                cq   <= {cq[0], cen_x};
                rq_h <= rq[1];
                if (rq[1] != rq_h) snap_r <= bin_cnt;  // same edge as the ack toggle
            end

        // ---------------- clk domain
        logic [CW-1:0] bin_x, snap_x;
        logic          ack_x;
        r3_xing #(.W(CW), .SEED(4*i + 1)) u_xb (.a(bin_cnt), .y(bin_x));
        r3_xing #(.W(CW), .SEED(4*i + 2)) u_xs (.a(snap_r),  .y(snap_x));
        r3_xing #(.W(1),  .SEED(4*i + 3)) u_xa (.a(rq_h),    .y(ack_x));
        wire [CW-1:0] gray = bin_x ^ (bin_x >> 1);

        (* ASYNC_REG = "TRUE" *) logic [CW-1:0] g_s1, g_s2;
        (* ASYNC_REG = "TRUE" *) logic [1:0]    ak;
        always_ff @(posedge clk or negedge rst_n)
            if (!rst_n) begin g_s1 <= '0; g_s2 <= '0; ak <= '0; end
            else        begin g_s1 <= gray; g_s2 <= g_s1; ak <= {ak[0], ack_x}; end
        assign cnt[i*CW +: CW]  = gray2bin(g_s2);
        assign snap[i*CW +: CW] = snap_x;
        assign snap_ack[i]      = ak[1];
    end
endmodule
