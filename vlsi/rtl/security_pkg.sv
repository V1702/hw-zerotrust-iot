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

  // ---- Secure Control FSM states (coarse legacy view) ----
  typedef enum logic [2:0] {
    ST_RESET    = 3'd0,  // power-on / hard reset
    ST_BOOT     = 3'd1,  // secure boot, PUF identity check
    ST_KEYLOAD  = 3'd2,  // derive / load crypto keys
    ST_IDLE     = 3'd3,  // ready, awaiting command
    ST_CRYPTO   = 3'd4,  // AES / SHA operation in flight
    ST_MONITOR  = 3'd5,  // SCA monitor capturing features
    ST_LOCKDOWN = 3'd6   // attack detected -> quarantine
  } sec_state_e;

  // ---- Secure Control FSM states (full lifecycle — Phase V5) ----
  // RESET -> SELF_TEST -> PUF_ENROLL -> KEY_DERIVE -> IDLE ->
  //   {CRYPTO_OP | MONITOR | KEY_ROTATE} -> ... and any state -> ALARM.
  typedef enum logic [3:0] {
    CTRL_RESET      = 4'd0,  // power-on / hard reset, registers cleared
    CTRL_SELF_TEST  = 4'd1,  // verify TRNG entropy + PUF liveness
    CTRL_PUF_ENROLL = 4'd2,  // measure PUF -> device identity response
    CTRL_KEY_DERIVE = 4'd3,  // derive device key from PUF response + entropy
    CTRL_IDLE       = 4'd4,  // ready, awaiting host command
    CTRL_CRYPTO_OP  = 4'd5,  // AES / SHA operation in flight (monitored)
    CTRL_MONITOR    = 4'd6,  // SCA monitor capturing a feature window
    CTRL_KEY_ROTATE = 4'd7,  // re-derive device key from fresh entropy
    CTRL_ALARM      = 4'd8   // tamper / attack -> zeroize + quarantine
  } ctrl_state_e;

  // ===================================================================
  // Register-map offsets per block (byte offsets within each 4 KiB region).
  // The top AXI4-Lite slave decodes addr[15:12] to select the region
  // (BASE_* above) and addr[7:0] to select the register below.
  // ===================================================================

  // PUF (BASE_PUF) — identity enrolment, read-only to host.
  parameter logic [7:0] REG_PUF_CTRL    = 8'h00;  // RW  bit0=start measurement
  parameter logic [7:0] REG_PUF_STATUS  = 8'h04;  // RO  bit0=done, bit1=enrolled
  parameter logic [7:0] REG_PUF_RESP0   = 8'h08;  // RO  response[31:0]
  parameter logic [7:0] REG_PUF_RESP1   = 8'h0C;  // RO  response[63:32]
  parameter logic [7:0] REG_PUF_ID      = 8'h10;  // RO  magic

  // TRNG (BASE_TRNG) — entropy word readout.
  parameter logic [7:0] REG_TRNG_RANDOM = 8'h00;  // RO  latest 32-bit word
  parameter logic [7:0] REG_TRNG_STATUS = 8'h04;  // RO  bit0=word_valid
  parameter logic [7:0] REG_TRNG_ID     = 8'h08;  // RO  magic

  // AES-256 (BASE_AES) — key/plaintext in, ciphertext out.
  parameter logic [7:0] REG_AES_KEY0    = 8'h00;  // RW  key[31:0]   .. key[255:224] @0x1C
  parameter logic [7:0] REG_AES_PT0     = 8'h20;  // RW  plaintext[31:0] .. @0x2C
  parameter logic [7:0] REG_AES_CTRL    = 8'h30;  // RW  bit0=start (self-clearing)
  parameter logic [7:0] REG_AES_STATUS  = 8'h34;  // RO  bit0=done
  parameter logic [7:0] REG_AES_CT0     = 8'h40;  // RO  ciphertext[31:0] .. @0x4C
  parameter logic [7:0] REG_AES_ID      = 8'h50;  // RO  magic

  // SHA-256 (BASE_SHA) — one 512-bit padded block in, digest out.
  parameter logic [7:0] REG_SHA_BLOCK0  = 8'h00;  // RW  block words 0..15 @0x00..0x3C
  parameter logic [7:0] REG_SHA_CTRL    = 8'h40;  // RW  bit0=start (self-clearing)
  parameter logic [7:0] REG_SHA_STATUS  = 8'h44;  // RO  bit0=done
  parameter logic [7:0] REG_SHA_HASH0   = 8'h48;  // RO  hash words 0..7 @0x48..0x64
  parameter logic [7:0] REG_SHA_ID      = 8'h68;  // RO  magic

  // Secure Control FSM (BASE_CTRLFSM).
  parameter logic [7:0] REG_FSM_STATUS  = 8'h00;  // RO  see bit map below
  parameter logic [7:0] REG_FSM_CTRL    = 8'h04;  // RW  command bits (self-clearing)
  parameter logic [7:0] REG_FSM_KEYSUM  = 8'h08;  // RO  device-key checksum (0 after zeroize)
  parameter logic [7:0] REG_FSM_ID      = 8'h0C;  // RO  magic
  // REG_FSM_STATUS bits:
  //   [3:0]=ctrl_state, 4=key_valid, 5=key_zeroized, 6=self_test_pass,
  //   7=puf_enrolled, 8=alarm, 9=countermeasure_enable, 10=sca_attack
  // REG_FSM_CTRL bits (write 1 to pulse):
  //   0=go_crypto, 1=go_monitor, 2=go_rotate, 3=tamper, 4=clear_alarm

  // SCA Monitor (BASE_SCA) — feature vector + attack status (mirrors the
  // sca_monitor / feature_extractor_hw register layout).
  parameter logic [7:0] REG_SCA_FEAT0   = 8'h00;  // RO  feature words 0..15 @0x00..0x3C
  parameter logic [7:0] REG_SCA_STATUS  = 8'h40;  // RO  bit0=feature_ready, bit1=attack
  parameter logic [7:0] REG_SCA_ID      = 8'h48;  // RO  magic

  // Block identity magics.
  parameter logic [AXI_DATA_WIDTH-1:0] PUF_MAGIC    = 32'h0F0F_0001;
  parameter logic [AXI_DATA_WIDTH-1:0] TRNG_MAGIC   = 32'h17A6_0001;
  parameter logic [AXI_DATA_WIDTH-1:0] AES_MAGIC    = 32'hAE50_0001;
  parameter logic [AXI_DATA_WIDTH-1:0] SHA_MAGIC    = 32'h5A40_0001;
  parameter logic [AXI_DATA_WIDTH-1:0] CTRLFSM_MAGIC= 32'hC7F0_0001;
  parameter logic [AXI_DATA_WIDTH-1:0] SCA_MAGIC    = 32'h5CA0_0001;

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
