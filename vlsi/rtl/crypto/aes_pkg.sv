// =====================================================================
// aes_pkg.sv — shared AES-256 datapath primitives.
//
// Pure combinational helper functions used by BOTH the reference core
// (aes256_core.sv) and the masked core (aes256_masked.sv), so the two
// share one verified implementation of the algorithm:
//
//   sbox(b)            : AES S-box (FIPS-197 Fig. 7)
//   xtime/gmul2/gmul3  : GF(2^8) multiply (poly x^8+x^4+x^3+x+1 = 0x11B)
//   sub_word/rot_word  : 32-bit key-schedule helpers
//   rcon(n)            : round constant (x^(n-1) in GF(2^8))
//   key_expand(key)    : full AES-256 key schedule -> 15 packed round keys
//   sub_bytes(s)       : SubBytes over a 128-bit state
//   shift_rows(s)      : ShiftRows over a 128-bit state
//   mix_columns(s)     : MixColumns over a 128-bit state
//
// BYTE-ORDER CONVENTION (consistent everywhere in this project):
//   A 128-bit block/state holds 16 bytes column-major, byte 0 in the MOST
//   significant bits:  byte i = block[127 - 8*i -: 8].  A 256-bit key holds
//   32 bytes the same way.  This matches the natural left-to-right reading
//   of the NIST hex test vectors.
//
// All functions are `automatic` and pure -> synthesizable combinational
// logic, and safe to call from any always_comb.
// =====================================================================
`ifndef AES_PKG_SV
`define AES_PKG_SV

package aes_pkg;

  // ---- AES S-box (256 bytes, row-major, index = input byte) ----
  localparam logic [7:0] SBOX [256] = '{
    8'h63,8'h7c,8'h77,8'h7b,8'hf2,8'h6b,8'h6f,8'hc5,8'h30,8'h01,8'h67,8'h2b,8'hfe,8'hd7,8'hab,8'h76,
    8'hca,8'h82,8'hc9,8'h7d,8'hfa,8'h59,8'h47,8'hf0,8'had,8'hd4,8'ha2,8'haf,8'h9c,8'ha4,8'h72,8'hc0,
    8'hb7,8'hfd,8'h93,8'h26,8'h36,8'h3f,8'hf7,8'hcc,8'h34,8'ha5,8'he5,8'hf1,8'h71,8'hd8,8'h31,8'h15,
    8'h04,8'hc7,8'h23,8'hc3,8'h18,8'h96,8'h05,8'h9a,8'h07,8'h12,8'h80,8'he2,8'heb,8'h27,8'hb2,8'h75,
    8'h09,8'h83,8'h2c,8'h1a,8'h1b,8'h6e,8'h5a,8'ha0,8'h52,8'h3b,8'hd6,8'hb3,8'h29,8'he3,8'h2f,8'h84,
    8'h53,8'hd1,8'h00,8'hed,8'h20,8'hfc,8'hb1,8'h5b,8'h6a,8'hcb,8'hbe,8'h39,8'h4a,8'h4c,8'h58,8'hcf,
    8'hd0,8'hef,8'haa,8'hfb,8'h43,8'h4d,8'h33,8'h85,8'h45,8'hf9,8'h02,8'h7f,8'h50,8'h3c,8'h9f,8'ha8,
    8'h51,8'ha3,8'h40,8'h8f,8'h92,8'h9d,8'h38,8'hf5,8'hbc,8'hb6,8'hda,8'h21,8'h10,8'hff,8'hf3,8'hd2,
    8'hcd,8'h0c,8'h13,8'hec,8'h5f,8'h97,8'h44,8'h17,8'hc4,8'ha7,8'h7e,8'h3d,8'h64,8'h5d,8'h19,8'h73,
    8'h60,8'h81,8'h4f,8'hdc,8'h22,8'h2a,8'h90,8'h88,8'h46,8'hee,8'hb8,8'h14,8'hde,8'h5e,8'h0b,8'hdb,
    8'he0,8'h32,8'h3a,8'h0a,8'h49,8'h06,8'h24,8'h5c,8'hc2,8'hd3,8'hac,8'h62,8'h91,8'h95,8'he4,8'h79,
    8'he7,8'hc8,8'h37,8'h6d,8'h8d,8'hd5,8'h4e,8'ha9,8'h6c,8'h56,8'hf4,8'hea,8'h65,8'h7a,8'hae,8'h08,
    8'hba,8'h78,8'h25,8'h2e,8'h1c,8'ha6,8'hb4,8'hc6,8'he8,8'hdd,8'h74,8'h1f,8'h4b,8'hbd,8'h8b,8'h8a,
    8'h70,8'h3e,8'hb5,8'h66,8'h48,8'h03,8'hf6,8'h0e,8'h61,8'h35,8'h57,8'hb9,8'h86,8'hc1,8'h1d,8'h9e,
    8'he1,8'hf8,8'h98,8'h11,8'h69,8'hd9,8'h8e,8'h94,8'h9b,8'h1e,8'h87,8'he9,8'hce,8'h55,8'h28,8'hdf,
    8'h8c,8'ha1,8'h89,8'h0d,8'hbf,8'he6,8'h42,8'h68,8'h41,8'h99,8'h2d,8'h0f,8'hb0,8'h54,8'hbb,8'h16
  };

  // ---- single-byte S-box ----
  function automatic logic [7:0] sbox(input logic [7:0] b);
    return SBOX[b];
  endfunction

  // ---- GF(2^8) multiply helpers (AES field, modulus 0x11B) ----
  function automatic logic [7:0] xtime(input logic [7:0] b);
    return (b[7]) ? ((b << 1) ^ 8'h1b) : (b << 1);   // multiply by 2
  endfunction
  function automatic logic [7:0] gmul2(input logic [7:0] b);
    return xtime(b);
  endfunction
  function automatic logic [7:0] gmul3(input logic [7:0] b);
    return xtime(b) ^ b;                              // multiply by 3
  endfunction

  // ---- 32-bit key-schedule helpers (word = {b0,b1,b2,b3}, b0 = MSB) ----
  function automatic logic [31:0] sub_word(input logic [31:0] w);
    return {sbox(w[31:24]), sbox(w[23:16]), sbox(w[15:8]), sbox(w[7:0])};
  endfunction
  function automatic logic [31:0] rot_word(input logic [31:0] w);
    return {w[23:0], w[31:24]};                       // rotate left one byte
  endfunction

  // ---- round constant: rcon(n) = x^(n-1) in GF(2^8), placed in MSB byte ----
  function automatic logic [7:0] rcon(input int n);
    logic [7:0] r;
    r = 8'h01;
    for (int i = 1; i < n; i++) r = xtime(r);
    return r;
  endfunction

  // ---- AES-256 key expansion: returns 15 round keys packed MSB-first.
  //      round key j (128 bits) = packed[1919 - 128*j -: 128].
  //      (Nk=8, Nr=14 -> 60 words W[0..59].) ----
  function automatic logic [1919:0] key_expand(input logic [255:0] key);
    logic [31:0]  w [60];
    logic [31:0]  temp;
    logic [1919:0] rk;
    for (int i = 0; i < 8; i++)
      w[i] = key[255 - 32*i -: 32];
    for (int i = 8; i < 60; i++) begin
      temp = w[i-1];
      if      ((i % 8) == 0) temp = sub_word(rot_word(temp)) ^ {rcon(i/8), 24'h0};
      else if ((i % 8) == 4) temp = sub_word(temp);
      w[i] = w[i-8] ^ temp;
    end
    for (int j = 0; j < 15; j++)
      rk[1919 - 128*j -: 128] = {w[4*j], w[4*j+1], w[4*j+2], w[4*j+3]};
    return rk;
  endfunction

  // ---- SubBytes over a 128-bit state ----
  function automatic logic [127:0] sub_bytes(input logic [127:0] s);
    logic [127:0] o;
    for (int i = 0; i < 16; i++)
      o[127 - 8*i -: 8] = sbox(s[127 - 8*i -: 8]);
    return o;
  endfunction

  // ---- ShiftRows over a 128-bit state (column-major byte numbering) ----
  //   out byte index -> in byte index:
  //   0<-0  1<-5  2<-10 3<-15 | 4<-4  5<-9  6<-14 7<-3
  //   8<-8  9<-13 10<-2 11<-7 |12<-12 13<-1 14<-6 15<-11
  function automatic logic [127:0] shift_rows(input logic [127:0] s);
    logic [7:0] b [16];
    logic [7:0] o [16];
    logic [127:0] r;
    for (int i = 0; i < 16; i++) b[i] = s[127 - 8*i -: 8];
    o[0]=b[0];   o[1]=b[5];   o[2]=b[10];  o[3]=b[15];
    o[4]=b[4];   o[5]=b[9];   o[6]=b[14];  o[7]=b[3];
    o[8]=b[8];   o[9]=b[13];  o[10]=b[2];  o[11]=b[7];
    o[12]=b[12]; o[13]=b[1];  o[14]=b[6];  o[15]=b[11];
    for (int i = 0; i < 16; i++) r[127 - 8*i -: 8] = o[i];
    return r;
  endfunction

  // ---- MixColumns over a 128-bit state (4 columns, bytes 4c..4c+3) ----
  function automatic logic [127:0] mix_columns(input logic [127:0] s);
    logic [7:0] b [16];
    logic [7:0] o [16];
    logic [127:0] r;
    for (int i = 0; i < 16; i++) b[i] = s[127 - 8*i -: 8];
    for (int c = 0; c < 4; c++) begin
      logic [7:0] s0, s1, s2, s3;
      s0 = b[4*c+0]; s1 = b[4*c+1]; s2 = b[4*c+2]; s3 = b[4*c+3];
      o[4*c+0] = gmul2(s0) ^ gmul3(s1) ^ s2        ^ s3;
      o[4*c+1] = s0        ^ gmul2(s1) ^ gmul3(s2) ^ s3;
      o[4*c+2] = s0        ^ s1        ^ gmul2(s2) ^ gmul3(s3);
      o[4*c+3] = gmul3(s0) ^ s1        ^ s2        ^ gmul2(s3);
    end
    for (int i = 0; i < 16; i++) r[127 - 8*i -: 8] = o[i];
    return r;
  endfunction

endpackage : aes_pkg

`endif // AES_PKG_SV
