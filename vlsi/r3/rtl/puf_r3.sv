// puf_r3.sv — RO-pair-ordering PUF response from the 16 quiet-window RO totals + PUBLIC
// helper data. Bit-exact with vlsi/r3/host/r3_ref.puf_response.
//
// helper (64 bits, public) = 16 nibbles, group-major: group g = RO indices
//   helper[63-16g -: 16] = {m0, m1, m2, m3}, m0 < m1 < m2 < m3.  It must be a partition of
//   0..15 with ascending members (checked: `helper_ok`); otherwise no response is made.
// response (24 bits) = for g = 0..3 (g = 0 in the MSBs), 6 bits
//   [c(0,1) c(0,2) c(0,3) c(1,2) c(1,3) c(2,3)],  c(i,j) = cnt[m_i] > cnt[m_j].
//
// Sequential: one 32-bit comparator, 24 steps. `clear` zeroizes the response (the caller
// clears it right after the KDF has consumed it; the raw totals are cleared with it).
`timescale 1ns/1ps

module puf_r3 (
    input  logic          clk,
    input  logic          rst_n,
    input  logic [63:0]   helper,
    output logic          helper_ok,
    input  logic [511:0]  cnt,               // ring i total at [32i +: 32]
    input  logic          start,
    input  logic          clear,
    output logic          done,              // 1-cycle
    output logic [23:0]   response
);
    // helper validity (combinational): a partition, ascending inside each group
    logic [15:0] seen;
    logic        asc;
    always_comb begin
        seen = '0;
        asc  = 1'b1;
        for (int k = 0; k < 16; k++) seen[helper[63 - 4*k -: 4]] = 1'b1;
        for (int g = 0; g < 4; g++)
            for (int m = 0; m < 3; m++)
                if (helper[63 - 16*g - 4*m -: 4] >= helper[63 - 16*g - 4*(m+1) -: 4]) asc = 1'b0;
    end
    assign helper_ok = (seen == 16'hFFFF) && asc;

    // pair table: step s = 6g + p, p -> (i, j)
    logic [4:0] s;
    logic       run;
    wire [1:0]  g = s / 6;
    wire [2:0]  p = s % 6;
    logic [1:0] pi, pj;
    always_comb begin
        case (p)
            3'd0: begin pi = 2'd0; pj = 2'd1; end
            3'd1: begin pi = 2'd0; pj = 2'd2; end
            3'd2: begin pi = 2'd0; pj = 2'd3; end
            3'd3: begin pi = 2'd1; pj = 2'd2; end
            3'd4: begin pi = 2'd1; pj = 2'd3; end
            default: begin pi = 2'd2; pj = 2'd3; end
        endcase
    end
    wire [3:0]  ri = helper[63 - 16*g - 4*pi -: 4];
    wire [3:0]  rj = helper[63 - 16*g - 4*pj -: 4];
    wire [31:0] ci = cnt[32*ri +: 32];
    wire [31:0] cj = cnt[32*rj +: 32];

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            s <= '0; run <= 1'b0; done <= 1'b0; response <= '0;
        end else begin
            done <= 1'b0;
            if (clear) begin
                run <= 1'b0; response <= '0; s <= '0;
            end else if (!run) begin
                if (start && helper_ok) begin run <= 1'b1; s <= '0; response <= '0; end
            end else begin
                response <= {response[22:0], (ci > cj)};
                if (s == 5'd23) begin run <= 1'b0; done <= 1'b1; end
                else s <= s + 5'd1;
            end
        end
    end
endmodule
