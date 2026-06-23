// =====================================================================
// aes_power_tb_top.sv — Phase V8 real-RTL power/TVLA harness (Verilator).
//
// Instantiates BOTH AES cores and TAPS their internal working-state registers
// (u_ref.st, u_masked.sm) out to observation ports via hierarchical reference,
// so the cocotb campaign (test_aes_power.py) can record the real per-cycle
// register value WITHOUT modifying the verified cores.  The Hamming distance of
// these registers between cycles is the textbook leakage / power-model node.
// =====================================================================
`timescale 1ns/1ps
`include "security_pkg.sv"

module aes_power_tb_top
  import security_pkg::*;
(
  input  logic                       clk,
  input  logic                       rst_n,
  input  logic                       start,
  input  logic [AES_KEY_WIDTH-1:0]   key,
  input  logic [AES_BLOCK_WIDTH-1:0] plaintext,
  input  logic [AES_BLOCK_WIDTH-1:0] mask_in,
  output logic [AES_BLOCK_WIDTH-1:0] ciphertext,
  output logic                       done,
  output logic [AES_BLOCK_WIDTH-1:0] ciphertext_masked,
  output logic                       done_masked,
  output logic [127:0]               st_obs,     // u_ref.st   (unmasked register)
  output logic [127:0]               sm_obs      // u_masked.sm (masked register)
);

  aes256_core u_ref (
    .clk(clk), .rst_n(rst_n), .start(start),
    .key(key), .plaintext(plaintext),
    .ciphertext(ciphertext), .done(done));

  aes256_masked #(.SECURE_SBOX(1'b1)) u_masked (
    .clk(clk), .rst_n(rst_n), .start(start),
    .key(key), .plaintext(plaintext), .mask_in(mask_in),
    .ciphertext(ciphertext_masked), .done(done_masked));

  // hierarchical taps of the internal working-state registers
  assign st_obs = u_ref.st;
  assign sm_obs = u_masked.sm;

endmodule : aes_power_tb_top
