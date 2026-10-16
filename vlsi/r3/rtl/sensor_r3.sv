// sensor_r3.sv — per-round leakage sensor + RO-PUF quiet-window counter, over ro_bank_r3.
//
// PER-ROUND SNAPSHOTS (sensor mode). Every clk the per-ring count delta (mod 2^CW; a ring
// advances far less than 2^CW per clk) is summed over the 16 rings into `acc`. The AES
// core's round_tick (rounds 1..14) and its done are delayed by LAT clks (the CDC latency of
// the counts, settle discipline) and close the windows: delayed tick k (k = 1..13) closes
// x[k-1] (the window of round k), the delayed done closes x[13]. So each op yields exactly
// 14 snapshots x[0..13], emitted as a stream (x_valid, x_idx, x). Snapshots are taken only
// for ops flagged `measure` at their start (data ops; CMAC ops are not measured).
//
// PUF MODE. `puf_start` runs the rings for 2^PUF_LOG2 clks with the AES idle (the caller
// guarantees the quiet window) and accumulates each ring's delta into a 32-bit counter;
// `puf_done` pulses when the window ends and the 16 totals are in `puf_cnt`.
`timescale 1ns/1ps

module sensor_r3 #(
    parameter int N_RO     = 16,
    parameter int CW       = 14,
    parameter int LAT      = 4,
    parameter int PUF_LOG2 = 18
) (
    input  logic               clk,
    input  logic               rst_n,
    input  logic [N_RO*CW-1:0] cnt,
    output logic               ring_en,
    // sensor mode
    input  logic               op_start,     // a measured op starts (aes start, measure=1)
    input  logic               round_tick,
    input  logic               op_done,
    input  logic               op_abort,     // zeroize: drop the op's partial vector
    output logic               x_valid,
    output logic [3:0]         x_idx,        // 0..13
    output logic [15:0]        x,
    // PUF mode
    input  logic               puf_start,
    input  logic               puf_clr,      // zeroize the raw totals (after the KDF)
    output logic               puf_busy,
    output logic               puf_done,
    output logic [N_RO*32-1:0] puf_cnt
);
    logic [N_RO*CW-1:0] prev;
    logic [CW+4:0]      dsum;                 // sum of 16 deltas this clk
    always_comb begin
        dsum = '0;
        for (int i = 0; i < N_RO; i++)
            dsum = dsum + (CW+5)'(CW'(cnt[i*CW +: CW] - prev[i*CW +: CW]));
    end

    logic [LAT-1:0] tick_d, done_d;
    logic           meas, op_ring;
    logic [4:0]     settle;                   // keeps the rings up until the last window closes
    logic [3:0]     k;                        // windows closed so far in this op
    logic [19:0]    acc;

    logic [PUF_LOG2:0] pw;
    logic              pmode;

    assign ring_en  = op_ring | pmode;
    assign puf_busy = pmode;

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            prev <= '0; tick_d <= '0; done_d <= '0; meas <= 1'b0; op_ring <= 1'b0;
            settle <= '0; k <= '0; acc <= '0; x_valid <= 1'b0; x_idx <= '0; x <= '0;
            pw <= '0; pmode <= 1'b0; puf_done <= 1'b0; puf_cnt <= '0;
        end else begin
            prev     <= cnt;
            x_valid  <= 1'b0;
            puf_done <= 1'b0;
            tick_d   <= {tick_d[LAT-2:0], round_tick & meas};
            done_d   <= {done_d[LAT-2:0], op_done & meas};

            // ---------------- sensor mode
            if (op_abort) begin
                meas <= 1'b0; op_ring <= 1'b0; settle <= '0; k <= '0; acc <= '0;
                tick_d <= '0; done_d <= '0;
            end else if (op_start && !pmode) begin
                meas <= 1'b1; op_ring <= 1'b1; k <= '0; acc <= '0; settle <= '0;
            end else if (meas || settle != 0) begin
                acc <= acc + 20'(dsum);
                if (tick_d[LAT-1]) begin
                    if (k != 0) begin
                        x_valid <= 1'b1; x_idx <= k - 4'd1;
                        x <= (acc > 20'hFFFF) ? 16'hFFFF : acc[15:0];
                    end
                    acc <= 20'(dsum);               // the new window starts with this clk
                    k   <= k + 4'd1;
                end
                if (done_d[LAT-1]) begin
                    x_valid <= 1'b1; x_idx <= 4'd13;
                    x <= (acc > 20'hFFFF) ? 16'hFFFF : acc[15:0];
                    meas <= 1'b0; settle <= 5'd1;
                end
                if (settle != 0) begin
                    settle <= '0; op_ring <= 1'b0;
                end
            end

            // ---------------- PUF mode (exclusive with measured ops)
            if (puf_clr && !pmode) begin
                puf_cnt <= '0;
            end else if (puf_start && !pmode && !meas) begin
                pmode <= 1'b1; pw <= '0; puf_cnt <= '0;
            end else if (pmode) begin
                for (int i = 0; i < N_RO; i++)
                    puf_cnt[32*i +: 32] <= puf_cnt[32*i +: 32]
                        + 32'(CW'(cnt[i*CW +: CW] - prev[i*CW +: CW]));
                pw <= pw + 1'b1;
                if (pw[PUF_LOG2]) begin pmode <= 1'b0; puf_done <= 1'b1; end
            end
        end
    end
endmodule
