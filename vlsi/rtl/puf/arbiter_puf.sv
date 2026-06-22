// =====================================================================
// arbiter_puf.sv — Arbiter PUF (N-stage delay-path race).
//
// STRUCTURE: two nominally-identical delay paths run in parallel through N
// stages. Each stage is a pair of 2:1 muxes whose select is challenge[i]:
// the challenge either passes the two paths straight or crosses them. After
// N stages an arbiter DFF latches which path arrived first -> 1 response bit.
//
// SIMULATION METHODOLOGY (see ro_puf header for rationale):
//   Real path delays come from manufacturing variation. For sim we model each
//   stage's top/bottom delay delta with a seeded profile (SIM_VARIATION) and
//   compute the accumulated delay difference; the arbiter bit is its sign.
//   Crossing stages swap the running (top,bottom) delay pair, exactly as the
//   physical muxes route the racing edges. On FPGA the carry-chain delays
//   provide the entropy.
// =====================================================================
`timescale 1ns/1ps
`include "security_pkg.sv"

module arbiter_puf
  import security_pkg::*;
#(
  parameter int unsigned N             = 64,            // number of stages
  parameter int unsigned SIM_VARIATION = 32'hC0FFEE01,  // sim delay seed
  parameter int unsigned DLY_W         = 12             // per-stage delay width
) (
  input  logic                          clk,
  input  logic                          rst_n,
  input  logic [N-1:0]                  challenge,
  input  logic                          start,      // pulse to evaluate
  output logic                          done,
  output logic                          response_bit
);

  // --- Per-stage delay deltas (top, bottom) derived from SIM_VARIATION ---
  // A small xorshift mix gives per-stage independent, repeatable deltas.
  function automatic logic [DLY_W-1:0] stage_delay(input int idx,
                                                   input logic top);
    logic [31:0] x;
    x = SIM_VARIATION ^ (32'h9E3779B9 * (idx + 1)) ^ (top ? 32'h5BD1E995 : 32'h27D4EB2F);
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    return x[DLY_W-1:0];
  endfunction

  // Accumulate the (always-positive) delay along the racing pair.
  // Running pair (a=top path delay, b=bottom path delay); a cross swaps them.
  localparam int unsigned ACC_W = DLY_W + $clog2(N) + 1;
  function automatic logic eval_arbiter(input logic [N-1:0] ch);
    logic [ACC_W-1:0] a, b, t;
    a = '0; b = '0;
    for (int i = 0; i < N; i++) begin
      a = a + {{(ACC_W-DLY_W){1'b0}}, stage_delay(i, 1'b1)};
      b = b + {{(ACC_W-DLY_W){1'b0}}, stage_delay(i, 1'b0)};
      if (ch[i]) begin           // crossed: swap accumulated path delays
        t = a; a = b; b = t;
      end
    end
    return (a < b);              // top path faster -> arbiter captures 1
  endfunction

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      done         <= 1'b0;
      response_bit <= 1'b0;
    end else begin
      done <= 1'b0;
      if (start) begin
        response_bit <= eval_arbiter(challenge);
        done         <= 1'b1;
      end
    end
  end

endmodule : arbiter_puf
