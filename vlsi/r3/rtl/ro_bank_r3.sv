// ro_bank_r3.sv — the 16-RO array: v84 power_proxy_sensor's FPGA ring + counter structure,
// unchanged (3-stage ring, /2^PRESCALE ripple pre-divider, CW-bit counter clocked by the
// divided ring, Gray code, 2-FF synchroniser into clk), exposed per ring.
//
// Shared by the leakage sensor (per-round snapshots) and the RO-PUF (quiet-window read).
// Rings oscillate only while `enable` is high. The ring cells carry LOC/BEL constraints in
// r3_ro_loc.xdc so the enrolment and production bitstreams place them identically (the PUF
// response depends on placement).
//
// R3_SIM: a combinational ring cannot be simulated; under `R3_SIM` each count advances at a
// per-ring rate set by the bench (sim_rate), which is a MODEL, used only to test the
// downstream logic.
`timescale 1ns/1ps

module ro_bank_r3 #(
    parameter int N_RO     = 16,
    parameter int PRESCALE = 2,
    parameter int CW       = 14
) (
    input  logic                 clk,
    input  logic                 rst_n,
    input  logic                 enable,
    output logic [N_RO*CW-1:0]   cnt,          // ring i at [i*CW +: CW], binary, clk domain
    input  logic [N_RO*8-1:0]    sim_rate      // R3_SIM only: counts per clk, ring i at [8i+:8]
);
    function automatic logic [CW-1:0] gray2bin(input logic [CW-1:0] g);
        for (int k = 0; k < CW; k++) gray2bin[k] = ^(g >> k);
    endfunction

    for (genvar i = 0; i < N_RO; i++) begin : g_ring
`ifdef R3_SIM
        logic [CW-1:0] c;
        always_ff @(posedge clk or negedge rst_n)
            if (!rst_n) c <= '0;
            else if (enable) c <= c + CW'(sim_rate[8*i +: 8]);
        assign cnt[i*CW +: CW] = c;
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

        (* DONT_TOUCH = "true" *) logic [CW-1:0] bin_cnt;
        always_ff @(posedge ripple[PRESCALE] or negedge rst_n)
            if (!rst_n) bin_cnt <= '0; else bin_cnt <= bin_cnt + 1'b1;
        wire [CW-1:0] gray = bin_cnt ^ (bin_cnt >> 1);

        (* ASYNC_REG = "TRUE" *) logic [CW-1:0] g_s1, g_s2;
        always_ff @(posedge clk or negedge rst_n)
            if (!rst_n) begin g_s1 <= '0; g_s2 <= '0; end
            else        begin g_s1 <= gray; g_s2 <= g_s1; end
        assign cnt[i*CW +: CW] = gray2bin(g_s2);
`endif
    end
endmodule
