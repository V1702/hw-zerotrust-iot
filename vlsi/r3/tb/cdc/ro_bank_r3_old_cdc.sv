// ro_bank_r3_old_cdc.sv — MUTATION CONTROL for the CDC bench (tb_cdc.sv), never built.
// The PRE-FIX ro_bank_r3 (commit 3479d13) verbatim, with ONLY the two model substitutions that
// the fixed RTL's R3_SIM_CDC branch also makes:
//   (1) the ring + ripple divider -> cnt_clk = the bench's sim_ro_clk[i] & enable (+1 per edge);
//   (2) the ring->clk crossing bus (bin_cnt bits) goes through r3_xing (per-bit 0.3..3.0 ns skew).
// The Gray encode then happens on the clk side of the skewed bits, as Vivado placed it (the
// g_s1[k]_i_1 XOR LUTs sit next to g_s1 in r3_ro_loc.xdc). r3_xing is a copy of the RTL's.
`timescale 1ns/1ps

module r3_xing #(parameter int W = 1, parameter int SEED = 0) (
    input  logic [W-1:0] a,
    output logic [W-1:0] y
);
    for (genvar k = 0; k < W; k++) begin : g_b
        localparam int D_PS = 300 + ((SEED * 7919 + k * 104729 + 17) % 2701);
        assign #(D_PS / 1000.0) y[k] = a[k];
    end
endmodule

module ro_bank_r3 #(
    parameter int N_RO     = 16,
    parameter int PRESCALE = 2,
    parameter int CW       = 14
) (
    input  logic                 clk,
    input  logic                 rst_n,
    input  logic                 enable,
    output logic [N_RO*CW-1:0]   cnt,
    input  logic [N_RO*8-1:0]    sim_rate,
    input  logic [N_RO-1:0]      sim_ro_clk,    // model substitution (1)
    output logic [N_RO*CW-1:0]   f_cross        // formal observation: the value g_s1 samples
);
    function automatic logic [CW-1:0] gray2bin(input logic [CW-1:0] g);
        for (int k = 0; k < CW; k++) gray2bin[k] = ^(g >> k);
    endfunction

    for (genvar i = 0; i < N_RO; i++) begin : g_ring
        wire cnt_clk = sim_ro_clk[i] & enable;     // model substitution (1)

        logic [CW-1:0] bin_cnt;
        always_ff @(posedge cnt_clk or negedge rst_n)
            if (!rst_n) bin_cnt <= '0; else bin_cnt <= bin_cnt + 1'b1;
        logic [CW-1:0] bin_x;                       // model substitution (2), same SEED as the fix
        r3_xing #(.W(CW), .SEED(4*i + 1)) u_xb (.a(bin_cnt), .y(bin_x));
        wire [CW-1:0] gray = bin_x ^ (bin_x >> 1);

        (* ASYNC_REG = "TRUE" *) logic [CW-1:0] g_s1, g_s2;
        always_ff @(posedge clk or negedge rst_n)
            if (!rst_n) begin g_s1 <= '0; g_s2 <= '0; end
            else        begin g_s1 <= gray; g_s2 <= g_s1; end
        assign cnt[i*CW +: CW] = gray2bin(g_s2);
        assign f_cross[i*CW +: CW] = bin_cnt;
    end
endmodule
