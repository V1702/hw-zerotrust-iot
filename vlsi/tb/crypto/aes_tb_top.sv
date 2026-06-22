// =====================================================================
// aes_tb_top.sv — cocotb verification harness for the AES-256 cores.
//
// Instantiates the reference core (aes256_core) and the masked core
// (aes256_masked) side by side, sharing key/plaintext/start, so the
// testbench (test_aes256.py) can in a single simulation:
//   * check the reference ciphertext against NIST FIPS-197 vectors, and
//   * check that the masked core produces an IDENTICAL ciphertext
//     (masking changes power, not function).
// =====================================================================
`timescale 1ns/1ps
`include "security_pkg.sv"

module aes_tb_top
  import security_pkg::*;
(
  input  logic                       clk,
  input  logic                       rst_n,
  input  logic                       start,
  input  logic [AES_KEY_WIDTH-1:0]   key,
  input  logic [AES_BLOCK_WIDTH-1:0] plaintext,
  input  logic [AES_BLOCK_WIDTH-1:0] mask_in,

  output logic [AES_BLOCK_WIDTH-1:0] ciphertext,        // reference core
  output logic                       done,
  output logic [AES_BLOCK_WIDTH-1:0] ciphertext_masked, // masked core
  output logic                       done_masked
);

  aes256_core u_ref (
    .clk        (clk),
    .rst_n      (rst_n),
    .start      (start),
    .key        (key),
    .plaintext  (plaintext),
    .ciphertext (ciphertext),
    .done       (done)
  );

  aes256_masked u_masked (
    .clk        (clk),
    .rst_n      (rst_n),
    .start      (start),
    .key        (key),
    .plaintext  (plaintext),
    .mask_in    (mask_in),
    .ciphertext (ciphertext_masked),
    .done       (done_masked)
  );

endmodule : aes_tb_top
