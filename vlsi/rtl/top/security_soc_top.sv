// =====================================================================
// security_soc_top.sv — top-level Security SoC integration (Phase V5).
//
// Assembles every security block under the Secure Control FSM and a single
// AXI4-Lite host interface, in ONE synthesizable, single-clock-domain top:
//
//   ┌──────────────────────────── security_soc_top ────────────────────────┐
//   │                                                                       │
//   │  ro_puf ──resp──┐                          ┌── trng_ring_osc          │
//   │                 │                          │   (rand stream)          │
//   │            secure_fsm ◄── trng_ok ─────────┘        │                 │
//   │             │  │  │                          128-bit mask             │
//   │   puf_start─┘  │  └─ device_key (zeroized on ALARM) │                 │
//   │                │                                     ▼                 │
//   │        aes256_masked ◄── key/pt (AXI) ── mask_in ◄── TRNG             │
//   │        sha256_core   ◄── block (AXI)                                   │
//   │             │ crypto activity                                         │
//   │             ▼                                                          │
//   │   power_proxy_sensor + timing_counter + feature_extractor_hw          │
//   │             │  (= the SCA monitor, the patent differentiator)         │
//   │             ▼  features ─────────────────► (output + AXI + IRQ)       │
//   │        axi4lite_slave  ◄══════ AXI4-Lite host ═══════►                │
//   └───────────────────────────────────────────────────────────────────────┘
//
// WIRING (per spec):
//   * TRNG random  -> AES mask_in  (first-order masking entropy)
//   * crypto activity (AES in flight) -> SCA monitor stimulus + timing markers
//   * PUF response -> FSM key derivation
//   * SCA attack flag -> FSM (countermeasure_enable / ALARM)
//   * tamper pin    -> FSM ALARM -> key-register zeroize
//
// The per-block AXI slaves (TRNG, SCA) are exercised standalone in their own
// testbenches; inside the SoC the host bus is the single top-level
// axi4lite_slave, and those block AXI ports are parked idle (their streaming
// / parallel datapath outputs are used instead).
// =====================================================================
`timescale 1ns/1ps
`include "security_pkg.sv"

module security_soc_top
  import security_pkg::*;
#(
  parameter bit          SIM_MODE       = 1'b1,
  parameter int unsigned SENSOR_WINDOW  = 4,    // SoC SCA sensor sub-sampling
  parameter int unsigned FEATURE_WINDOW = 16    // SoC SCA feature window (pow2)
) (
  input  logic                            clk,
  input  logic                            rst_n,

  // ---- AXI4-Lite host interface ----
  input  logic [AXI_ADDR_WIDTH-1:0]       s_axi_awaddr,
  input  logic                            s_axi_awvalid,
  output logic                            s_axi_awready,
  input  logic [AXI_DATA_WIDTH-1:0]       s_axi_wdata,
  input  logic [AXI_STRB_WIDTH-1:0]       s_axi_wstrb,
  input  logic                            s_axi_wvalid,
  output logic                            s_axi_wready,
  output logic [1:0]                      s_axi_bresp,
  output logic                            s_axi_bvalid,
  input  logic                            s_axi_bready,
  input  logic [AXI_ADDR_WIDTH-1:0]       s_axi_araddr,
  input  logic                            s_axi_arvalid,
  output logic                            s_axi_arready,
  output logic [AXI_DATA_WIDTH-1:0]       s_axi_rdata,
  output logic [1:0]                      s_axi_rresp,
  output logic                            s_axi_rvalid,
  input  logic                            s_axi_rready,

  // ---- sideband ----
  input  logic                            tamper,         // board tamper pin
  output logic                            irq,            // SCA attack | op done
  output logic [FEATURE_VECTOR_WIDTH-1:0] features,       // SCA feature vector
  output logic                            feature_valid
);

  localparam int unsigned PUF_RESP_W = 64;

  // ===================================================================
  // PUF — identity.  Driven by the FSM during self-test + enrolment.
  // ===================================================================
  logic                  puf_start_fsm, puf_start_host, puf_start;
  logic                  puf_done;
  logic [PUF_RESP_W-1:0] puf_response;
  logic [128*16-1:0]     puf_sim_freq;

  assign puf_start = puf_start_fsm | puf_start_host;

  // Seeded per-RO frequency "variation profile" (constant in time, varied per
  // RO) — emulates manufacturing spread for the SIM PUF model.
  function automatic logic [15:0] puf_freq_const(input int unsigned i);
    logic [31:0] x;
    x = (i + 1) * 32'h9E3779B1;     // golden-ratio hash of the RO index
    x = x ^ (x >> 15);
    return 16'd1000 + (x[15:0] % 16'd59000);
  endfunction
  for (genvar gi = 0; gi < 128; gi++) begin : g_puf_freq
    assign puf_sim_freq[gi*16 +: 16] = puf_freq_const(gi);
  end

  ro_puf #(.SIM_MODE(SIM_MODE)) u_puf (
    .clk      (clk),
    .rst_n    (rst_n),
    .start    (puf_start),
    .done     (puf_done),
    .response (puf_response),
    .sim_freq (puf_sim_freq)
  );

  // ===================================================================
  // TRNG — entropy.  Use the streaming debiased output; assemble our own
  // 32-bit word + 128-bit mask.  The block's AXI port is parked idle.
  // ===================================================================
  logic rand_bit, rand_valid;
  /* verilator lint_off PINCONNECTEMPTY */
  trng_ring_osc #(.SIM_MODE(SIM_MODE)) u_trng (
    .clk           (clk),
    .rst_n         (rst_n),
    .rand_bit      (rand_bit),
    .rand_valid    (rand_valid),
    .s_axi_awaddr  ('0),  .s_axi_awvalid (1'b0), .s_axi_awready (),
    .s_axi_wdata   ('0),  .s_axi_wstrb   ('0),   .s_axi_wvalid  (1'b0),
    .s_axi_wready  (),    .s_axi_bresp   (),     .s_axi_bvalid  (),
    .s_axi_bready  (1'b0),
    .s_axi_araddr  ('0),  .s_axi_arvalid (1'b0), .s_axi_arready (),
    .s_axi_rdata   (),    .s_axi_rresp   (),     .s_axi_rvalid  (),
    .s_axi_rready  (1'b0)
  );
  /* verilator lint_on PINCONNECTEMPTY */

  logic [31:0]  trng_word;
  logic         trng_ok;       // at least one word assembled (entropy alive)
  logic [127:0] trng_mask;     // rolling 128-bit mask for AES
  logic [4:0]   trng_bitcnt;
  logic [31:0]  trng_sreg;
  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      trng_word   <= '0; trng_ok <= 1'b0; trng_mask <= '0;
      trng_bitcnt <= '0; trng_sreg <= '0;
    end else if (rand_valid) begin
      trng_sreg <= {trng_sreg[30:0], rand_bit};
      trng_bitcnt <= trng_bitcnt + 5'd1;
      if (trng_bitcnt == 5'd31) begin
        trng_word <= {trng_sreg[30:0], rand_bit};
        trng_mask <= {trng_mask[95:0], trng_sreg[30:0], rand_bit};
        trng_ok   <= 1'b1;
      end
    end
  end

  // ===================================================================
  // Secure Control FSM
  // ===================================================================
  logic [255:0]                 device_key;
  logic [AXI_DATA_WIDTH-1:0]    key_checksum;
  logic                         key_valid, key_zeroized, self_test_pass;
  logic                         puf_enrolled, alarm, countermeasure_enable;
  logic                         op_done_irq;
  ctrl_state_e                  fsm_state;

  logic aes_active, sca_attack;
  logic cmd_go_crypto, cmd_go_monitor, cmd_go_rotate, cmd_tamper, cmd_clear_alarm;

  secure_fsm #(.PUF_RESP_W(PUF_RESP_W)) u_fsm (
    .clk                   (clk),
    .rst_n                 (rst_n),
    .trng_ok               (trng_ok),
    .trng_word             (trng_word),
    .puf_done              (puf_done),
    .puf_response          (puf_response),
    .aes_active            (aes_active),
    .sca_attack            (sca_attack),
    .cmd_go_crypto         (cmd_go_crypto),
    .cmd_go_monitor        (cmd_go_monitor),
    .cmd_go_rotate         (cmd_go_rotate),
    .cmd_tamper            (cmd_tamper),
    .cmd_clear_alarm       (cmd_clear_alarm),
    .tamper_in             (tamper),
    .puf_start             (puf_start_fsm),
    .device_key            (device_key),
    .key_checksum          (key_checksum),
    .key_valid             (key_valid),
    .key_zeroized          (key_zeroized),
    .self_test_pass        (self_test_pass),
    .puf_enrolled          (puf_enrolled),
    .alarm                 (alarm),
    .countermeasure_enable (countermeasure_enable),
    .state                 (fsm_state),
    .op_done_irq           (op_done_irq)
  );

  // ===================================================================
  // AES-256 (masked).  Key/plaintext arrive over AXI; mask from the TRNG.
  // SECURE_SBOX=0 selects the compact (fast-sim) S-box — functionally
  // identical ciphertext to the table-recompute countermeasure.
  // ===================================================================
  logic [AES_KEY_WIDTH-1:0]   aes_key;
  logic [AES_BLOCK_WIDTH-1:0] aes_pt, aes_ct;
  logic                       aes_start, aes_done;

  // Phase V9 entropy-crypto interlock: a masked AES op may only start once the
  // TRNG mask is valid (a zero mask collapses masking to identity).  Formally
  // proved as property P4.  Transparent in practice — the FSM passes SELF_TEST
  // (needs trng_ok) before crypto, so mask_valid is high by the time AES starts.
  logic mask_valid, aes_start_gated;
  entropy_gate u_entropy_gate (
    .clk        (clk),
    .rst_n      (rst_n),
    .trng_ok    (trng_ok),
    .start_req  (aes_start),
    .mask_valid (mask_valid),
    .start_gated(aes_start_gated)
  );

  aes256_masked #(.SECURE_SBOX(1'b0)) u_aes (
    .clk        (clk),
    .rst_n      (rst_n),
    .start      (aes_start_gated),
    .key        (aes_key),
    .plaintext  (aes_pt),
    .mask_in    (trng_mask),
    .ciphertext (aes_ct),
    .done       (aes_done)
  );

  // crypto-activity tracker: high while an AES op is in flight
  logic aes_done_q;
  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      aes_active <= 1'b0; aes_done_q <= 1'b0;
    end else begin
      aes_done_q <= aes_done;
      if (aes_start_gated) aes_active <= 1'b1;
      else if (aes_done)   aes_active <= 1'b0;
    end
  end
  wire aes_done_rise = aes_done & ~aes_done_q;

  // ===================================================================
  // SHA-256.  Block arrives over AXI; result read back over AXI.
  // ===================================================================
  logic [SHA_BLOCK_WIDTH-1:0] sha_block;
  logic [SHA_HASH_WIDTH-1:0]  sha_hash;
  logic                       sha_start, sha_done;

  sha256_core u_sha (
    .clk   (clk),
    .rst_n (rst_n),
    .start (sha_start),
    .block (sha_block),
    .hash  (sha_hash),
    .done  (sha_done)
  );

  // ===================================================================
  // SCA Monitor (patent core) — power_proxy_sensor + timing_counter +
  // feature_extractor_hw.  Runs continuously; crypto activity raises the
  // switching-activity proxy and provides the op timing markers.  Its AXI
  // port is parked idle (host reads features through axi4lite_slave).
  // ===================================================================
  localparam logic [15:0] ACT_CRYPTO = 16'd600;
  localparam logic [15:0] ACT_IDLE   = 16'd200;
  wire [15:0] sca_activity = aes_active ? ACT_CRYPTO : ACT_IDLE;
  wire        sca_op_start = aes_start_gated;  // op begins (gated on valid entropy)
  wire        sca_op_done  = aes_done_rise;    // op ends (1-cycle pulse)

  logic sca_irq;
  /* verilator lint_off PINCONNECTEMPTY */
  sca_monitor #(
    .SIM_MODE      (SIM_MODE),
    .SENSOR_WINDOW (SENSOR_WINDOW),
    .FEATURE_WINDOW(FEATURE_WINDOW)
  ) u_sca (
    .clk           (clk),
    .rst_n         (rst_n),
    .sim_activity  (sca_activity),
    .op_start      (sca_op_start),
    .op_done       (sca_op_done),
    .features      (features),
    .feature_valid (feature_valid),
    .irq           (sca_irq),
    .s_axi_awaddr  ('0),  .s_axi_awvalid (1'b0), .s_axi_awready (),
    .s_axi_wdata   ('0),  .s_axi_wstrb   ('0),   .s_axi_wvalid  (1'b0),
    .s_axi_wready  (),    .s_axi_bresp   (),     .s_axi_bvalid  (),
    .s_axi_bready  (1'b0),
    .s_axi_araddr  ('0),  .s_axi_arvalid (1'b0), .s_axi_arready (),
    .s_axi_rdata   (),    .s_axi_rresp   (),     .s_axi_rvalid  (),
    .s_axi_rready  (1'b0)
  );
  /* verilator lint_on PINCONNECTEMPTY */

  // feature_ready latches once a vector exists; mirrored to the host status
  logic sca_feature_ready;
  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n)              sca_feature_ready <= 1'b0;
    else if (feature_valid)  sca_feature_ready <= 1'b1;
  end

  // On-chip SCA attack heuristic (the hardware "flag"): a constant-time
  // timing violation, or an abnormally large power-range, in the feature
  // vector.  Steady crypto activity does NOT trip it (range ~0, no violation);
  // the AI engine performs the richer classification off these same features.
  wire [15:0] feat_range = features[FEATURE_VECTOR_WIDTH-1 - 16*4 -: 16]; // power_range
  wire        feat_tviol = features[FEATURE_VECTOR_WIDTH-1 - 16*7];        // timing_violation
  assign sca_attack = feat_tviol | (feat_range > 16'h4000);

  // ===================================================================
  // AXI4-Lite host slave — the single SoC register interface
  // ===================================================================
  axi4lite_slave #(.PUF_RESP_W(PUF_RESP_W)) u_axi (
    .clk                   (clk),
    .rst_n                 (rst_n),
    .s_axi_awaddr          (s_axi_awaddr),
    .s_axi_awvalid         (s_axi_awvalid),
    .s_axi_awready         (s_axi_awready),
    .s_axi_wdata           (s_axi_wdata),
    .s_axi_wstrb           (s_axi_wstrb),
    .s_axi_wvalid          (s_axi_wvalid),
    .s_axi_wready          (s_axi_wready),
    .s_axi_bresp           (s_axi_bresp),
    .s_axi_bvalid          (s_axi_bvalid),
    .s_axi_bready          (s_axi_bready),
    .s_axi_araddr          (s_axi_araddr),
    .s_axi_arvalid         (s_axi_arvalid),
    .s_axi_arready         (s_axi_arready),
    .s_axi_rdata           (s_axi_rdata),
    .s_axi_rresp           (s_axi_rresp),
    .s_axi_rvalid          (s_axi_rvalid),
    .s_axi_rready          (s_axi_rready),
    .irq                   (irq),
    .puf_start_host        (puf_start_host),
    .puf_done              (puf_done),
    .puf_enrolled          (puf_enrolled),
    .puf_response          (puf_response),
    .trng_word             (trng_word),
    .trng_valid            (trng_ok),
    .aes_key               (aes_key),
    .aes_pt                (aes_pt),
    .aes_start             (aes_start),
    .aes_done              (aes_done),
    .aes_ct                (aes_ct),
    .sha_block             (sha_block),
    .sha_start             (sha_start),
    .sha_done              (sha_done),
    .sha_hash              (sha_hash),
    .fsm_state             (fsm_state),
    .key_valid             (key_valid),
    .key_zeroized          (key_zeroized),
    .self_test_pass        (self_test_pass),
    .alarm                 (alarm),
    .countermeasure_enable (countermeasure_enable),
    .sca_attack            (sca_attack),
    .key_checksum          (key_checksum),
    .op_done_irq           (op_done_irq),
    .cmd_go_crypto         (cmd_go_crypto),
    .cmd_go_monitor        (cmd_go_monitor),
    .cmd_go_rotate         (cmd_go_rotate),
    .cmd_tamper            (cmd_tamper),
    .cmd_clear_alarm       (cmd_clear_alarm),
    .sca_features          (features),
    .sca_feature_ready     (sca_feature_ready)
  );

endmodule : security_soc_top
