// sha256_r3.sv — vlsi/rtl/crypto/sha256_core.sv (the verified single-block compression)
// with three R3 changes, nothing else: (1) the chaining value is an INPUT `iv` (multi-block
// messages and HMAC midstates), (2) `clear` zeroizes every internal register, (3) `done` is
// a one-cycle pulse. `hash` = iv + compress(iv, block) exactly as before when iv = H_INIT.
// =====================================================================
// sha256_core.sv — SHA-256 hash engine (FIPS 180-4).
//
// Hashes ONE 512-bit message block per `start`, beginning from the
// standard SHA-256 initial hash value H0..H7, and outputs the 256-bit
// digest.  The caller is responsible for SHA-256 padding (append 0x80,
// zero pad, 64-bit length) so that the message fits the supplied
// 512-bit block(s); single-block messages such as "abc" and the empty
// string fit one block and are exercised by the testbench.  (Multi-block
// hashing chains by re-seeding H0..H7 with a previous digest — exposed as
// future work; the single-block compression here is the verified core.)
//
// CONTROL: 64-round compression, ONE round per clock cycle (iterative).
//   IDLE   : on `start`, load message schedule window W[0..15] from the
//            block, seed working vars a..h = H0..H7, t<-0, drop `done`.
//   RUN    : each cycle perform one compression round t; the 16-word
//            window slides and computes W[t+16] on the fly (sigma0/sigma1
//            recurrence).
//   FIN    : add a..h back into H0..H7, publish {H0..H7}, raise `done`.
//
// BYTE/WORD ORDER: block[511:0] holds 16 big-endian 32-bit words, word 0
//   in the MOST significant bits: W[t] = block[511 - 32*t -: 32].  The
//   digest hash[255:0] places H0 in the most significant 32 bits.
// =====================================================================
`timescale 1ns/1ps
`include "security_pkg.sv"

module sha256_r3
  import security_pkg::*;
(
  input  logic                          clk,
  input  logic                          rst_n,
  input  logic                          start,
  input  logic [SHA_BLOCK_WIDTH-1:0]    block,   // 512-bit padded message block
  input  logic [SHA_HASH_WIDTH-1:0]     iv,      // R3: chaining value (H0..H7 = SHA-256 IV for block 1)
  input  logic                          clear,   // R3: zeroize w, a..h, running hash, digest
  output logic [SHA_HASH_WIDTH-1:0]     hash,    // 256-bit digest
  output logic                          done
);

  // ---- SHA-256 round constants K[0..63] (FIPS 180-4 §4.2.2) ----
  localparam logic [31:0] K [64] = '{
    32'h428a2f98,32'h71374491,32'hb5c0fbcf,32'he9b5dba5,32'h3956c25b,32'h59f111f1,32'h923f82a4,32'hab1c5ed5,
    32'hd807aa98,32'h12835b01,32'h243185be,32'h550c7dc3,32'h72be5d74,32'h80deb1fe,32'h9bdc06a7,32'hc19bf174,
    32'he49b69c1,32'hefbe4786,32'h0fc19dc6,32'h240ca1cc,32'h2de92c6f,32'h4a7484aa,32'h5cb0a9dc,32'h76f988da,
    32'h983e5152,32'ha831c66d,32'hb00327c8,32'hbf597fc7,32'hc6e00bf3,32'hd5a79147,32'h06ca6351,32'h14292967,
    32'h27b70a85,32'h2e1b2138,32'h4d2c6dfc,32'h53380d13,32'h650a7354,32'h766a0abb,32'h81c2c92e,32'h92722c85,
    32'ha2bfe8a1,32'ha81a664b,32'hc24b8b70,32'hc76c51a3,32'hd192e819,32'hd6990624,32'hf40e3585,32'h106aa070,
    32'h19a4c116,32'h1e376c08,32'h2748774c,32'h34b0bcb5,32'h391c0cb3,32'h4ed8aa4a,32'h5b9cca4f,32'h682e6ff3,
    32'h748f82ee,32'h78a5636f,32'h84c87814,32'h8cc70208,32'h90befffa,32'ha4506ceb,32'hbef9a3f7,32'hc67178f2
  };

  // ---- initial hash value H0..H7 (FIPS 180-4 §5.3.3) ----
  localparam logic [31:0] H_INIT [8] = '{
    32'h6a09e667,32'hbb67ae85,32'h3c6ef372,32'ha54ff53a,
    32'h510e527f,32'h9b05688c,32'h1f83d9ab,32'h5be0cd19
  };

  // ---- bitwise helper functions (FIPS 180-4 §4.1.2) ----
  function automatic logic [31:0] rotr(input logic [31:0] x, input int n);
    return (x >> n) | (x << (32 - n));
  endfunction
  function automatic logic [31:0] big_sig0(input logic [31:0] x);  // Σ0
    return rotr(x,2) ^ rotr(x,13) ^ rotr(x,22);
  endfunction
  function automatic logic [31:0] big_sig1(input logic [31:0] x);  // Σ1
    return rotr(x,6) ^ rotr(x,11) ^ rotr(x,25);
  endfunction
  function automatic logic [31:0] sml_sig0(input logic [31:0] x);  // σ0
    return rotr(x,7) ^ rotr(x,18) ^ (x >> 3);
  endfunction
  function automatic logic [31:0] sml_sig1(input logic [31:0] x);  // σ1
    return rotr(x,17) ^ rotr(x,19) ^ (x >> 10);
  endfunction
  function automatic logic [31:0] ch(input logic [31:0] x, input logic [31:0] y,
                                     input logic [31:0] z);
    return (x & y) ^ (~x & z);
  endfunction
  function automatic logic [31:0] maj(input logic [31:0] x, input logic [31:0] y,
                                      input logic [31:0] z);
    return (x & y) ^ (x & z) ^ (y & z);
  endfunction

  typedef enum logic [1:0] {S_IDLE, S_RUN, S_FIN} state_e;
  state_e state;

  logic [31:0] w [16];                         // sliding 16-word schedule window
  logic [31:0] a,b,c,d,e,f,g,h;                // working variables
  logic [31:0] h0,h1,h2,h3,h4,h5,h6,h7;        // running hash
  logic [6:0]  t;                              // round counter 0..63

  // combinational round terms (use current window head w[0])
  logic [31:0] t1, t2, wnext;
  always_comb begin
    t1    = h + big_sig1(e) + ch(e,f,g) + K[t[5:0]] + w[0];
    t2    = big_sig0(a) + maj(a,b,c);
    // schedule recurrence: W[t+16] = σ1(W[t+14]) + W[t+9] + σ0(W[t+1]) + W[t]
    wnext = sml_sig1(w[14]) + w[9] + sml_sig0(w[1]) + w[0];
  end

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      state <= S_IDLE; t <= '0; done <= 1'b0; hash <= '0;
      for (int i = 0; i < 16; i++) w[i] <= '0;
      {a,b,c,d,e,f,g,h} <= '0;
      {h0,h1,h2,h3,h4,h5,h6,h7} <= '0;
    end else if (clear) begin
      state <= S_IDLE; t <= '0; done <= 1'b0; hash <= '0;
      for (int i = 0; i < 16; i++) w[i] <= '0;
      {a,b,c,d,e,f,g,h} <= '0;
      {h0,h1,h2,h3,h4,h5,h6,h7} <= '0;
    end else begin
      done <= 1'b0;                              // R3: done is a 1-cycle pulse
      case (state)
        S_IDLE: begin
          if (start) begin
            for (int i = 0; i < 16; i++)
              w[i] <= block[511 - 32*i -: 32];
            {a,b,c,d,e,f,g,h}         <= iv;
            {h0,h1,h2,h3,h4,h5,h6,h7} <= iv;
            t    <= '0;
            done <= 1'b0;
            state <= S_RUN;
          end
        end

        S_RUN: begin
          // one compression round
          h <= g; g <= f; f <= e; e <= d + t1;
          d <= c; c <= b; b <= a; a <= t1 + t2;
          // slide window, append W[t+16]
          for (int i = 0; i < 15; i++) w[i] <= w[i+1];
          w[15] <= wnext;
          if (t == 7'd63) state <= S_FIN;
          else            t <= t + 7'd1;
        end

        S_FIN: begin
          hash <= {h0 + a, h1 + b, h2 + c, h3 + d,
                   h4 + e, h5 + f, h6 + g, h7 + h};
          done <= 1'b1;
          state <= S_IDLE;
        end

        default: state <= S_IDLE;
      endcase
    end
  end

endmodule : sha256_r3
