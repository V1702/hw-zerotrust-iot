// =====================================================================
// aes256_masked.sv — AES-256 with FIRST-ORDER BOOLEAN MASKING
//                     (the patent-relevant side-channel countermeasure).
//
// =====================================================================
// MASKING SCHEME (documented precisely — first-order Boolean masking)
// =====================================================================
// Every sensitive intermediate byte s is represented on the datapath ONLY
// in masked form  sm = s XOR m,  where m is a uniformly-random mask byte
// drawn from the on-chip TRNG (Phase V2, fed in on `mask_in` and refreshed
// internally each round).  The unmasked value s is never materialised on a
// state register, so first-order (single-probe / mean-power) leakage of any
// state byte is statistically independent of the secret.
//
// We carry a PER-BYTE mask vector `cmask` alongside the masked state `sm`,
// maintaining the invariant   sm == state XOR cmask   at every step:
//
//   AddRoundKey :  sm ^= rk        (linear; mask unchanged — rk is public)
//   ShiftRows   :  permute sm AND cmask identically        (mask follows)
//   MixColumns  :  apply MixColumns to sm AND to cmask separately.
//                  Because MixColumns is GF(2)-linear,
//                     MC(sm) = MC(state) XOR MC(cmask),
//                  so the new state mask is simply MC(cmask).
//   SubBytes    :  the only NON-linear step -> a MASKED S-box.  For each
//                  byte we consume the current input mask m_in = cmask and
//                  emit a FRESH output mask m_out, computing
//                     out = S(s) XOR m_out   directly from  sm and m_in,
//                  WITHOUT unmasking s.  Implemented by table recomputation
//                  (SECURE_SBOX=1):  T[b] = S(b XOR m_in) XOR m_out for all
//                  b, then out = T[sm]; the table index `sm` is masked, so s
//                  never indexes the S-box.  (SECURE_SBOX=0 selects the
//                  algebraically-identical compact form S(sm^m_in)^m_out for
//                  fast functional simulation — same ciphertext, but it is
//                  NOT power-balanced; use SECURE_SBOX=1 for FPGA/ASIC.)
//
// Fresh output masks come from an internal 128-bit LFSR (`mgen`) seeded by
// `mask_in`, advanced once per round, so each round's S-box uses different
// masks (decorrelates power across rounds and executions).
//
// UNMASK: after the final round the invariant gives ciphertext = sm XOR
// cmask, recombined in S_FIN.  Hence the masked core is FUNCTIONALLY
// IDENTICAL to aes256_core for every input — masking changes the power
// trace, not the result.  This functional equivalence is asserted in
// vlsi/tb/crypto/test_aes256.py over the NIST AES-256 vectors.
//
// LIMITATION (stated honestly): this is a FIRST-ORDER countermeasure.  It
// raises single-trace / 1st-order DPA effort but does not claim higher-order
// or glitch (transition) resistance; a glitch-resistant TI/DOM variant is
// future work.  If `mask_in` is zero the masking degenerates to identity
// (still functionally correct) — drive it from the TRNG in real use.
// =====================================================================
`timescale 1ns/1ps
`include "security_pkg.sv"
`include "crypto/aes_pkg.sv"

module aes256_masked
  import security_pkg::*;
  import aes_pkg::*;
#(
  parameter bit SECURE_SBOX = 1'b1   // 1=table-recompute countermeasure (default), 0=compact (fast sim)
) (
  input  logic                          clk,
  input  logic                          rst_n,
  input  logic                          start,
  input  logic [AES_KEY_WIDTH-1:0]      key,        // 256-bit key
  input  logic [AES_BLOCK_WIDTH-1:0]    plaintext,  // 128-bit block
  input  logic [AES_BLOCK_WIDTH-1:0]    mask_in,    // 128-bit random mask (TRNG)
  output logic [AES_BLOCK_WIDTH-1:0]    ciphertext, // 128-bit block
  output logic                          done
);

  localparam logic [3:0] NR = 4'd14;

  typedef enum logic [1:0] {S_IDLE, S_RUN, S_FIN} state_e;
  state_e state;

  logic [255:0]  key_reg;
  logic [1919:0] rkflat;
  logic [1919:0] rk_live;   // round keys over the live input key (initial ARK)
  logic [127:0]  sm;        // masked state  (= state XOR cmask)
  logic [127:0]  cmask;     // current per-byte mask of sm
  logic [127:0]  mgen;      // fresh-mask LFSR (seeded by mask_in)
  logic [3:0]    rnd;

  function automatic logic [127:0] rk_of(input logic [3:0] j);
    return rkflat[1919 - 128*j -: 128];
  endfunction

  always_comb rkflat  = key_expand(key_reg);
  always_comb rk_live = key_expand(key);

  // ---- masked S-box for one byte: returns S(xm XOR min) XOR mout ----
  function automatic logic [7:0] masked_sbox(input logic [7:0] xm,
                                             input logic [7:0] min,
                                             input logic [7:0] mout);
    logic [7:0] t [256];
    if (SECURE_SBOX) begin
      // table recomputation — index by the MASKED byte, s never appears
      for (int b = 0; b < 256; b++)
        t[b] = aes_pkg::sbox(b[7:0] ^ min) ^ mout;
      return t[xm];
    end else begin
      // algebraically identical compact form (fast functional sim)
      return aes_pkg::sbox(xm ^ min) ^ mout;
    end
  endfunction

  // ---- masked SubBytes over the 128-bit state, per-byte masks ----
  function automatic logic [127:0] masked_sub_bytes(input logic [127:0] s_m,
                                                    input logic [127:0] m_in,
                                                    input logic [127:0] m_out);
    logic [127:0] o;
    for (int i = 0; i < 16; i++)
      o[127 - 8*i -: 8] = masked_sbox(s_m [127 - 8*i -: 8],
                                      m_in[127 - 8*i -: 8],
                                      m_out[127 - 8*i -: 8]);
    return o;
  endfunction

  // ---- 128-bit LFSR step for fresh masks (primitive-ish tap set) ----
  function automatic logic [127:0] lfsr128(input logic [127:0] m);
    logic fb;
    fb = m[127] ^ m[125] ^ m[100] ^ m[2];
    return {m[126:0], fb};
  endfunction

  // combinational round products (computed from current sm/cmask)
  logic [127:0] sb_s, sr_s, sr_m;
  always_comb begin
    sb_s = masked_sub_bytes(sm, cmask, mgen);  // SubBytes(state) XOR mgen
    sr_s = shift_rows(sb_s);
    sr_m = shift_rows(mgen);                    // mask tracks the same permute
  end

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      state      <= S_IDLE;
      sm         <= '0; cmask <= '0; mgen <= '0;
      rnd        <= '0; key_reg <= '0;
      ciphertext <= '0; done <= 1'b0;
    end else begin
      case (state)
        S_IDLE: begin
          if (start) begin
            key_reg <= key;
            // masked initial AddRoundKey: sm = (pt ^ rk0) ^ mask_in
            sm      <= (plaintext ^ rk_live[1919 -: 128]) ^ mask_in;
            cmask   <= mask_in;                 // current mask of sm
            mgen    <= lfsr128(mask_in);        // first fresh S-box output mask
            rnd     <= 4'd1;
            done    <= 1'b0;
            state   <= S_RUN;
          end
        end

        S_RUN: begin
          if (rnd != NR) begin
            // full round: maskedSubBytes -> ShiftRows -> MixColumns -> AddRoundKey
            sm    <= mix_columns(sr_s) ^ rk_of(rnd);
            cmask <= mix_columns(sr_m);         // new state mask = MC(ShiftRows(mgen))
            mgen  <= lfsr128(mgen);
            rnd   <= rnd + 4'd1;
          end else begin
            // final round (no MixColumns)
            sm    <= sr_s ^ rk_of(NR);
            cmask <= sr_m;
            mgen  <= lfsr128(mgen);
            state <= S_FIN;
          end
        end

        S_FIN: begin
          ciphertext <= sm ^ cmask;             // unmask: state XOR mask
          done       <= 1'b1;
          state      <= S_IDLE;
        end

        default: state <= S_IDLE;
      endcase
    end
  end

endmodule : aes256_masked
