// cdc_props.sv — formal harnesses for the RO-counter read discipline (R3_PUF_LOCK_HANDOFF.md s9).
// Small instances (2 rings, 4-bit counters; the fixed RTL adds the C-08 reference ring as a 3rd,
// with its own free clock); every sensor input is free. +OLD selects the pre-fix RTL (3479d13),
// which MUST fail both (mutation control).
//
// PUF_STATIC (single clock, sensor_r3 alone, `cnt` free):
//   every change of puf_cnt to a nonzero value is a READ of `cnt`, and it happens only after the
//   rings have been off (ring_en low) for >= SETTLE consecutive clks. C-08: the same holds for
//   every reference-ring sample (ref_smp, the nonce source): never a running read.
// SNAP_MC (multiclock: clk and each ring clock are independent free clocks; ro_bank_r3 in its
//   R3_SIM_CDC model without skew + sensor_r3):
//   fixed:  the snapshot the clk domain reads is stable at every global step after the
//           handshake is complete (`acked` held at the previous step), i.e. throughout the clk
//           period that ends in the read and on the read edge itself;
//   old:    the value g_s1 samples on every clk edge (the running counter) is stable at every
//           step -- the same claim for a design that reads all the time.
`timescale 1ns/1ps

`ifdef PUF_STATIC
module puf_fv (
    input logic clk, rst_n, op_start, round_tick, op_done, op_abort, puf_start, puf_clr,
`ifdef OLD
    input logic [7:0] cnt, snap,
    input logic [1:0] snap_ack
`else
    input logic [11:0] cnt, snap,           // 2 rings + the reference ring
    input logic [2:0] snap_ack
`endif
);
    localparam int SETTLE = 3;
    wire        ring_en, x_valid, puf_busy, puf_done, snap_req;
    wire [3:0]  x_idx;
    wire [15:0] x;
    wire [63:0] puf_cnt;
`ifdef OLD
    sensor_r3 #(.N_RO(2), .CW(4), .LAT(2), .PUF_LOG2(3)) dut (.clk, .rst_n, .cnt, .ring_en,
        .op_start, .round_tick, .op_done, .op_abort, .x_valid, .x_idx, .x, .puf_start, .puf_clr,
        .puf_busy, .puf_done, .puf_cnt);
`else
    wire        ref_smp;
    wire [3:0]  ref_sub;
    wire [17:0] ref_tot;
    sensor_r3 #(.N_RO(2), .CW(4), .PUF_LOG2(3), .SUB_LOG2(1), .SETTLE(SETTLE)) dut (.clk, .rst_n,
        .cnt, .snap_req, .snap, .snap_ack, .ring_en, .op_start, .round_tick, .op_done, .op_abort,
        .x_valid, .x_idx, .x, .ref_tot, .ref_smp, .ref_sub, .puf_start, .puf_clr, .puf_busy,
        .puf_done, .puf_cnt);
`endif
    reg       f_past = 1'b0;
    reg [3:0] off = 4'd0;                    // consecutive clks with the rings off
    always @(posedge clk) begin
        f_past <= 1'b1;
        if (!f_past) assume (!rst_n);
        else         assume (rst_n);
        off <= ring_en ? 4'd0 : ((off == 4'd15) ? off : off + 4'd1);
        // a change of puf_cnt to a NONZERO value is a read of `cnt` (clears/starts only zero it):
        // no exemption for clear or start cycles
        if (f_past && $past(rst_n) && $changed(puf_cnt) && puf_cnt != 64'h0) begin
            assert ($past(off) >= SETTLE && !$past(ring_en));
        end
        cover (f_past && $past(rst_n) && $changed(puf_cnt) && puf_cnt != 64'h0);
`ifndef OLD
        // C-08: a reference-ring sample is a read of `cnt` too: rings off >= SETTLE clks
        if (f_past && $past(rst_n) && ref_smp) assert ($past(off) >= SETTLE && !$past(ring_en));
        cover (f_past && $past(rst_n) && ref_smp);
`endif
        cover (f_past && puf_done);
    end
endmodule
`endif

`ifdef SNAP_MC
module snap_fv (
    input logic clk, rst_n, op_start, round_tick, op_done, op_abort, puf_start, puf_clr,
    input logic count_en,                   // A-R3-3 count gate: free (any pattern)
`ifdef OLD
    input logic [1:0] rclk
`else
    input logic [2:0] rclk                  // + the reference ring's own clock
`endif
);
    wire        ring_en, x_valid, puf_busy, puf_done;
    wire [3:0]  x_idx;
    wire [15:0] x;
    wire [63:0] puf_cnt;
`ifdef OLD
    wire [7:0]  cnt;
    wire [7:0]  val;
    ro_bank_r3 #(.N_RO(2), .CW(4)) u_ro (.clk, .rst_n, .enable(ring_en), .cnt, .sim_rate(16'h0),
        .sim_ro_clk(rclk), .f_cross(val));
    sensor_r3 #(.N_RO(2), .CW(4), .LAT(2), .PUF_LOG2(3)) u_sens (.clk, .rst_n, .cnt, .ring_en,
        .op_start, .round_tick, .op_done, .op_abort, .x_valid, .x_idx, .x, .puf_start, .puf_clr,
        .puf_busy, .puf_done, .puf_cnt);
    wire rd_win = 1'b1;                     // g_s1 samples the counter on every clk edge
`else
    wire [11:0] cnt;
    wire        snap_req;
    wire [11:0] val;                        // 2 rings + the reference ring (ring 2)
    wire [2:0]  snap_ack;
    wire        ref_smp;
    wire [3:0]  ref_sub;
    wire [17:0] ref_tot;
    ro_bank_r3 #(.N_RO(3), .CW(4)) u_ro (.clk, .rst_n, .enable(ring_en), .count_en, .cnt, .snap_req,
        .snap(val), .snap_ack, .sim_rate(24'h0), .sim_ro_clk(rclk));
    sensor_r3 #(.N_RO(2), .CW(4), .PUF_LOG2(3), .SUB_LOG2(1), .SETTLE(3)) u_sens (.clk, .rst_n,
        .cnt, .snap_req, .snap(val), .snap_ack, .ring_en, .op_start, .round_tick, .op_done,
        .op_abort, .x_valid, .x_idx, .x, .ref_tot, .ref_smp, .ref_sub, .puf_start, .puf_clr,
        .puf_busy, .puf_done, .puf_cnt);
    wire rd_win = (snap_ack == {3{snap_req}});   // the snapshot may be read (sensor: pend && acked)
`endif
    reg init = 1'b1;
    always @($global_clock) begin
        init <= 1'b0;
        if (init) assume (!rst_n);
        else      assume (rst_n);
        if (!init && $past(rst_n) && $past(rd_win)) assert ($stable(val));
`ifndef OLD
        cover (!init && $past(rst_n) && !$past(rd_win) && rd_win);   // a handshake completes
`endif
        cover (!init && $past(rst_n) && $changed(val));
    end
endmodule
`endif
