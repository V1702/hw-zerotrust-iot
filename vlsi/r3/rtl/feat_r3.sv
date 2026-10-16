// feat_r3.sv — multiplier-free square-wave spectral features (Claim 4) over the 14
// per-round snapshots of one AES-256 op. Bit-exact with core/zerotrust/schr_v2.round_features:
//
//   B0 = sum x[r];   Bh = sum s_h(r) x[r],  s_h(r) = +1 iff floor(r/h) even, h = 1, 2, 4, 7
//   h = 1, 2, 4 -> the sign is bit 0, 1, 2 of r;  h = 7 -> r < 7 (r <= 13).  Add/sub only.
//
// Also keeps (a) the last op's snapshot x[0..13] and its vector, frozen by a capture
// handshake so the host can read one op whole (datapath check), (b) the last M = 4 vectors
// for the SCHR, oldest first, and (c) `seq`, the number of completed vectors (window_seq).
`timescale 1ns/1ps

module feat_r3 (
    input  logic          clk,
    input  logic          rst_n,
    input  logic          x_valid,
    input  logic [3:0]    x_idx,
    input  logic [15:0]   x,
    input  logic          abort,               // op aborted: drop the partial vector
    output logic          v_valid,             // 1-cycle: a vector completed
    output logic [159:0]  vec,                 // {B0,B1,B2,B3,B4}, B0 in the MSBs, int32 each
    output logic [639:0]  last4,               // 4 vectors, OLDEST in the MSBs (wire order)
    output logic [63:0]   seq,
    // capture (host datapath check)
    input  logic          cap_arm,             // 1-cycle: capture the NEXT complete op
    output logic          cap_full,
    output logic [223:0]  cap_x,               // x[0] in the MSBs
    output logic [159:0]  cap_vec,
    output logic [63:0]   cap_seq
);
    logic signed [31:0] b [5];
    logic [223:0]       xs;
    logic               cap_want;

    function automatic logic signed [31:0] addsub(input logic signed [31:0] a,
                                                  input logic [15:0] v, input logic plus);
        return plus ? a + $signed({16'h0, v}) : a - $signed({16'h0, v});
    endfunction

    wire first = (x_idx == 4'd0);
    logic signed [31:0] nb [5];
    always_comb begin
        nb[0] = addsub(first ? 32'sd0 : b[0], x, 1'b1);
        nb[1] = addsub(first ? 32'sd0 : b[1], x, ~x_idx[0]);
        nb[2] = addsub(first ? 32'sd0 : b[2], x, ~x_idx[1]);
        nb[3] = addsub(first ? 32'sd0 : b[3], x, ~x_idx[2]);
        nb[4] = addsub(first ? 32'sd0 : b[4], x, x_idx < 4'd7);
    end

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            for (int i = 0; i < 5; i++) b[i] <= '0;
            xs <= '0; v_valid <= 1'b0; vec <= '0; last4 <= '0; seq <= '0;
            cap_want <= 1'b0; cap_full <= 1'b0; cap_x <= '0; cap_vec <= '0; cap_seq <= '0;
        end else begin
            v_valid <= 1'b0;
            if (cap_arm) begin cap_want <= 1'b1; cap_full <= 1'b0; end
            if (abort) begin
                for (int i = 0; i < 5; i++) b[i] <= '0;
            end else if (x_valid) begin
                for (int i = 0; i < 5; i++) b[i] <= nb[i];
                xs[223 - 16*x_idx -: 16] <= x;
                if (x_idx == 4'd13) begin
                    v_valid <= 1'b1;
                    vec     <= {nb[0], nb[1], nb[2], nb[3], nb[4]};
                    last4   <= {last4[479:0], nb[0], nb[1], nb[2], nb[3], nb[4]};
                    seq     <= seq + 64'd1;
                    if (cap_want && !cap_arm) begin
                        cap_want <= 1'b0; cap_full <= 1'b1;
                        cap_x    <= {xs[223:16], x};
                        cap_vec  <= {nb[0], nb[1], nb[2], nb[3], nb[4]};
                        cap_seq  <= seq + 64'd1;
                    end
                end
            end
        end
    end
endmodule
