// =====================================================================
// entropy_gate.sv — Phase V9 entropy-crypto interlock.
//
// A masked AES encryption may only BEGIN once the TRNG has produced valid
// entropy.  Per aes256_masked.sv: "If mask_in is zero the masking degenerates
// to identity" — i.e. launching a masked encryption before the on-chip TRNG
// has assembled real entropy would run the cipher with an all-zero mask and
// leak as if unprotected.  This block enforces the interlock:
//
//   * mask_valid latches high the first cycle trng_ok is seen and stays high
//     (entropy, once produced, keeps streaming);
//   * start_gated passes a host AES-start request through ONLY when mask_valid.
//
// Formally proved in vlsi/formal (property P4):
//   start_gated |-> mask_valid           (no crypto start without a valid mask)
//   mask_valid rises only after trng_ok   (validity is entropy-sourced)
//
// The interlock is transparent in normal operation: the Secure FSM must pass
// SELF_TEST (which itself requires trng_ok) before any crypto command is
// accepted, so mask_valid is already high by the time the host starts AES.
// =====================================================================
`timescale 1ns/1ps
module entropy_gate (
  input  logic clk,
  input  logic rst_n,
  input  logic trng_ok,      // TRNG has assembled at least one entropy word
  input  logic start_req,    // requested AES start pulse (from AXI)
  output logic mask_valid,   // entropy seen -> masking is effective
  output logic start_gated   // gated start: asserted only when mask_valid
);
  logic mv;
  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n)       mv <= 1'b0;
    else if (trng_ok) mv <= 1'b1;
  end
  assign mask_valid  = mv;
  assign start_gated = start_req & mv;
endmodule : entropy_gate
