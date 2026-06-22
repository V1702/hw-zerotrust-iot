// =====================================================================
// security_pkg.sv — shared parameters / types for the
// Hardware Zero-Trust IoT Security SoC (PUF + TRNG + AES-256 + SHA-256
// + SCA Monitor + Secure Control FSM on an AXI4-Lite fabric).
//
// Mirrors the SW-track contracts: 256-bit keys (AES-256), 128-bit blocks,
// SHA-256 hashing, and a 16x16 SCA feature vector that feeds the CNN-LSTM
// inference engine (Phase 6-7 of the software track).
// =====================================================================
`ifndef SECURITY_PKG_SV
`define SECURITY_PKG_SV

package security_pkg;

  // ---- AXI4-Lite bus geometry ----
  parameter int unsigned AXI_ADDR_WIDTH = 32;
  parameter int unsigned AXI_DATA_WIDTH = 32;
  parameter int unsigned AXI_STRB_WIDTH = AXI_DATA_WIDTH / 8;

  // AXI response codes
  parameter logic [1:0] AXI_RESP_OKAY   = 2'b00;
  parameter logic [1:0] AXI_RESP_SLVERR = 2'b10;

  // ---- PUF identity ----
  parameter int unsigned PUF_CHALLENGE_WIDTH = 128;
  parameter int unsigned PUF_RESPONSE_WIDTH  = 128;

  // ---- Crypto ----
  parameter int unsigned AES_KEY_WIDTH   = 256;  // AES-256
  parameter int unsigned AES_BLOCK_WIDTH = 128;
  parameter int unsigned SHA_HASH_WIDTH  = 256;  // SHA-256 digest
  parameter int unsigned SHA_BLOCK_WIDTH = 512;  // SHA-256 message block

  // ---- TRNG ----
  parameter int unsigned TRNG_WIDTH = 32;

  // ---- SCA Monitor feature vector (patent differentiator) ----
  // FEATURE_COUNT samples of FEATURE_WIDTH bits => fed to AI inference engine.
  parameter int unsigned FEATURE_WIDTH = 16;
  parameter int unsigned FEATURE_COUNT = 16;
  parameter int unsigned FEATURE_VECTOR_WIDTH = FEATURE_WIDTH * FEATURE_COUNT; // 256

  // ---- Secure Control FSM states ----
  typedef enum logic [2:0] {
    ST_RESET    = 3'd0,  // power-on / hard reset
    ST_BOOT     = 3'd1,  // secure boot, PUF identity check
    ST_KEYLOAD  = 3'd2,  // derive / load crypto keys
    ST_IDLE     = 3'd3,  // ready, awaiting command
    ST_CRYPTO   = 3'd4,  // AES / SHA operation in flight
    ST_MONITOR  = 3'd5,  // SCA monitor capturing features
    ST_LOCKDOWN = 3'd6   // attack detected -> quarantine
  } sec_state_e;

  // ---- Register-map address constants (byte addresses on AXI4-Lite) ----
  // Per-block base addresses (4 KiB regions).
  parameter logic [AXI_ADDR_WIDTH-1:0] BASE_HEARTBEAT = 32'h0000_0000;
  parameter logic [AXI_ADDR_WIDTH-1:0] BASE_PUF       = 32'h0000_1000;
  parameter logic [AXI_ADDR_WIDTH-1:0] BASE_TRNG      = 32'h0000_2000;
  parameter logic [AXI_ADDR_WIDTH-1:0] BASE_AES       = 32'h0000_3000;
  parameter logic [AXI_ADDR_WIDTH-1:0] BASE_SHA       = 32'h0000_4000;
  parameter logic [AXI_ADDR_WIDTH-1:0] BASE_CTRLFSM   = 32'h0000_5000;
  parameter logic [AXI_ADDR_WIDTH-1:0] BASE_SCA       = 32'h0000_6000;

  // Heartbeat block register offsets (smoke-test block).
  parameter logic [7:0] REG_HEARTBEAT_COUNT = 8'h00;  // RO  free-running/saturating counter
  parameter logic [7:0] REG_HEARTBEAT_CTRL  = 8'h04;  // RW  bit0=run (default 1)
  parameter logic [7:0] REG_HEARTBEAT_ID    = 8'h08;  // RO  magic id 0x1B10_0000

  parameter logic [AXI_DATA_WIDTH-1:0] HEARTBEAT_MAGIC = 32'h1B10_0000; // "ZT IoT" id

endpackage : security_pkg

`endif // SECURITY_PKG_SV
