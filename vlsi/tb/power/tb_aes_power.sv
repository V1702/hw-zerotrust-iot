// =====================================================================
// tb_aes_power.sv — self-driving power / TVLA stimulus for the AES cores.
//
// Phase V8 side-channel evidence harness.  Instantiates BOTH the reference
// (unmasked) aes256_core and the first-order masked aes256_masked, drives a
// TVLA fixed-vs-random plaintext campaign under a FIXED key, and dumps the
// per-cycle STATE-REGISTER value of each core to a trace file.  Downstream
// Python (vlsi/sca/tvla.py) turns the state register into the classic
// Hamming-distance power model  p[t] = popcount(state[t] ^ state[t-1])  and
// runs a Welch t-test (TVLA) per cycle.
//
// The masked core is given a FRESH random mask_in per encryption (the only
// configuration in which first-order masking is sound — see aes256_masked.sv
// LIMITATION note and the V8 discrepancy protocol).
//
// Self-driving (no cocotb): own clock+reset, stimulus from plusargs:
//   +NFIX=<n>      fixed-plaintext encryptions (TVLA group 0)
//   +NRAND=<n>     random-plaintext encryptions (TVLA group 1)
//   +CYC=<n>       state-register samples captured per encryption
//   +SEED=<n>      $urandom seed (reproducibility)
//   +TRACE_U=<f>   unmasked state trace file   "<grp> <run> <cyc> <hex32>"
//   +TRACE_M=<f>   masked   state trace file
// =====================================================================
`timescale 1ns/1ps
`include "security_pkg.sv"

module tb_aes_power
  import security_pkg::*;
();
  // ---- TVLA campaign (NIST AES-256 key; group-0 fixed plaintext) ----
  localparam logic [255:0] K_FIX  =
      256'h000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f;
  localparam logic [127:0] PT_FIX = 128'h00112233445566778899aabbccddeeff;

  logic                       clk = 1'b0;
  logic                       rst_n;
  logic                       start;
  logic [AES_KEY_WIDTH-1:0]   key;
  logic [AES_BLOCK_WIDTH-1:0] plaintext;
  logic [AES_BLOCK_WIDTH-1:0] mask_in;
  logic [AES_BLOCK_WIDTH-1:0] ct_u, ct_m;
  logic                       done_u, done_m;

  aes256_core u_ref (
    .clk(clk), .rst_n(rst_n), .start(start),
    .key(key), .plaintext(plaintext),
    .ciphertext(ct_u), .done(done_u));

  aes256_masked #(.SECURE_SBOX(1'b1)) u_masked (
    .clk(clk), .rst_n(rst_n), .start(start),
    .key(key), .plaintext(plaintext), .mask_in(mask_in),
    .ciphertext(ct_m), .done(done_m));

  always #5 clk = ~clk;   // 100 MHz

  int nfix, nrand, ncyc, seed;
  int fd_u, fd_m;
  string fu, fm;

  // self-contained, seedable PRNG (64-bit LCG; no $urandom dependency so the
  // campaign is bit-for-bit reproducible across simulators)
  logic [63:0] rng_state;
  function automatic logic [31:0] rand32();
    rng_state = rng_state * 64'd6364136223846793005 + 64'd1442695040888963407;
    return rng_state[63:32];
  endfunction
  function automatic logic [127:0] rand128();
    return {rand32(), rand32(), rand32(), rand32()};
  endfunction

  // drive one encryption on both cores and dump CYC state samples
  task automatic run_enc(input int grp, input int rid,
                         input logic [255:0] k, input logic [127:0] pt,
                         input logic [127:0] msk);
    key       = k;
    plaintext = pt;
    mask_in   = msk;
    @(posedge clk); start = 1'b1;
    @(posedge clk); start = 1'b0;
    for (int c = 0; c < ncyc; c++) begin
      @(posedge clk);
      // u_ref.st / u_masked.sm are the working state registers (128-bit)
      $fwrite(fd_u, "%0d %0d %0d %032x\n", grp, rid, c, u_ref.st);
      $fwrite(fd_m, "%0d %0d %0d %032x\n", grp, rid, c, u_masked.sm);
    end
    // ensure both cores are idle again before the next encryption
    repeat (4) @(posedge clk);
  endtask

  initial begin
    if (!$value$plusargs("NFIX=%d",  nfix))  nfix  = 400;
    if (!$value$plusargs("NRAND=%d", nrand)) nrand = 400;
    if (!$value$plusargs("CYC=%d",   ncyc))  ncyc  = 20;
    if (!$value$plusargs("SEED=%d",  seed))  seed  = 1;
    if (!$value$plusargs("TRACE_U=%s", fu))  fu    = "reports/saif/aes_state_unmasked.txt";
    if (!$value$plusargs("TRACE_M=%s", fm))  fm    = "reports/saif/aes_state_masked.txt";
    rng_state = {32'hC0FFEE00, seed};   // seed the campaign PRNG

    fd_u = $fopen(fu, "w");
    fd_m = $fopen(fm, "w");
    if (fd_u == 0 || fd_m == 0) begin
      $display("FATAL: cannot open trace files"); $finish;
    end

    start = 1'b0; key = '0; plaintext = '0; mask_in = '0;
    rst_n = 1'b0;
    repeat (4) @(posedge clk);
    rst_n = 1'b1;
    repeat (2) @(posedge clk);

    // group 0 — FIXED plaintext, fixed key (masked: fresh random mask each run)
    for (int i = 0; i < nfix; i++)
      run_enc(0, i, K_FIX, PT_FIX, rand128());

    // group 1 — RANDOM plaintext, fixed key (masked: fresh random mask each run)
    for (int i = 0; i < nrand; i++)
      run_enc(1, i, K_FIX, rand128(), rand128());

    $fclose(fd_u);
    $fclose(fd_m);
    $display("tb_aes_power: done nfix=%0d nrand=%0d cyc=%0d", nfix, nrand, ncyc);
    $finish;
  end
endmodule : tb_aes_power
