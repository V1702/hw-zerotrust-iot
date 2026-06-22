// =====================================================================
// aes256_core.sv — AES-256 block cipher, encrypt direction (reference).
//
// AES-256 (FIPS-197): Nk=8, Nr=14 rounds, 128-bit block, 256-bit key.
// ITERATIVE datapath — ONE round per clock cycle (low area), so a full
// encryption takes 14 round-cycles after the initial AddRoundKey.
//
// PIPELINE / CONTROL:
//   IDLE  : on `start`, latch key+plaintext, do AddRoundKey(rk[0]),
//           rnd<-1, drop `done`.
//   RUN   : rnd 1..13  -> AddRoundKey(MixColumns(ShiftRows(SubBytes)))
//           rnd 14      -> AddRoundKey(ShiftRows(SubBytes))   (no MixColumns)
//   FIN   : publish ciphertext, raise `done` (held until next start).
//
// The full key schedule (15 round keys) is computed combinationally from
// the latched key via aes_pkg::key_expand().
//
// I/O (functional core interface; wrapped by an AXI4-Lite shell at the SoC
// level, register map base BASE_AES): key[255:0], plaintext[127:0],
// start -> ciphertext[127:0], done.
// =====================================================================
`timescale 1ns/1ps
`include "security_pkg.sv"
`include "crypto/aes_pkg.sv"

module aes256_core
  import security_pkg::*;
  import aes_pkg::*;
(
  input  logic                          clk,
  input  logic                          rst_n,
  input  logic                          start,
  input  logic [AES_KEY_WIDTH-1:0]      key,        // 256-bit key
  input  logic [AES_BLOCK_WIDTH-1:0]    plaintext,  // 128-bit block
  output logic [AES_BLOCK_WIDTH-1:0]    ciphertext, // 128-bit block
  output logic                          done
);

  localparam logic [3:0] NR = 4'd14;

  typedef enum logic [1:0] {S_IDLE, S_RUN, S_FIN} state_e;
  state_e state;

  logic [255:0]  key_reg;
  logic [1919:0] rkflat;                 // 15 packed round keys (latched key)
  logic [1919:0] rk_live;                // 15 packed round keys (live input key)
  logic [127:0]  st;                     // working state
  logic [3:0]    rnd;                    // round counter (1..14)

  // round-key selector (round j in MSB-first packing)
  function automatic logic [127:0] rk_of(input logic [3:0] j);
    return rkflat[1919 - 128*j -: 128];
  endfunction

  // key schedule is purely combinational; both over the latched key (for the
  // round loop) and over the live input key (for the initial AddRoundKey).
  always_comb rkflat  = key_expand(key_reg);
  always_comb rk_live = key_expand(key);

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      state      <= S_IDLE;
      st         <= '0;
      rnd        <= '0;
      key_reg    <= '0;
      ciphertext <= '0;
      done       <= 1'b0;
    end else begin
      case (state)
        S_IDLE: begin
          if (start) begin
            key_reg <= key;
            // initial AddRoundKey uses rk[0] derived from the *incoming* key
            st      <= plaintext ^ rk_live[1919 -: 128];
            rnd     <= 4'd1;
            done    <= 1'b0;
            state   <= S_RUN;
          end
        end

        S_RUN: begin
          if (rnd != NR) begin
            // full round: SubBytes -> ShiftRows -> MixColumns -> AddRoundKey
            st  <= mix_columns(shift_rows(sub_bytes(st))) ^ rk_of(rnd);
            rnd <= rnd + 4'd1;
          end else begin
            // final round (no MixColumns)
            st    <= shift_rows(sub_bytes(st)) ^ rk_of(NR);
            state <= S_FIN;
          end
        end

        S_FIN: begin
          ciphertext <= st;
          done       <= 1'b1;
          state      <= S_IDLE;
        end

        default: state <= S_IDLE;
      endcase
    end
  end

endmodule : aes256_core
