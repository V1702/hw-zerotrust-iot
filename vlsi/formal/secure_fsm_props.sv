// =====================================================================
// secure_fsm_props.sv — formal security properties for secure_fsm (Phase V9).
//
// Implemented as a FORMAL WRAPPER (`secure_fsm_fv`) that instantiates the
// sv2v-normalised secure_fsm with all DUT inputs left as free primary inputs
// (so the model checker explores every stimulus) and contains the assertions
// directly.  Rationale:
//   * the DUT RTL uses module-header package imports + unpacked const tables
//     the open Yosys 0.33 frontend cannot parse -> sv2v normalises it first;
//   * sv2v drops concurrent SVA, and Yosys 0.33's native frontend accepts only
//     *immediate* assertions (no |->, ##, inline clocking) -> temporal
//     properties are written with $past() in clocked always blocks;
//   * Yosys 0.33 silently ignores SystemVerilog `bind`, so a wrapper (read
//     directly, un-converted) is used instead of binding onto the DUT.
//
// Each property family is wrapped in `ifdef EN_Px so the .sby proves one
// property per task (crisp per-property PASS/FAIL).  PROP_ALL enables all.
//
//   P1  key zeroize : ALARM forces device_key (+ checksum) to 0 within K cycles
//   P3  FSM safety  : state always legal (no illegal/unreachable encodings);
//                     deterministic forward transitions (no deadlock); tamper
//                     escalation; ALARM lockout; reachability covers
//   P5  reset clean : under/after reset, all key/secret registers are 0
// (P2 no-key-leak and P4 trng-gating are proven at SoC level — soc_props.sv)
// =====================================================================

// ---- property-selection expansion (avoids ifdef OR-logic below) ----
`ifdef PROP_ALL
  `define EN_P1
  `define EN_P3
  `define EN_P5
`endif
`ifdef PROP_P1
  `define EN_P1
`endif
`ifdef PROP_P3
  `define EN_P3
`endif
`ifdef PROP_P5
  `define EN_P5
`endif
`ifdef PROP_COVER
  `define EN_COVER
`endif

module secure_fsm_fv (
  // all DUT inputs are free primary inputs of the formal model
  input logic         clk,
  input logic         rst_n,
  input logic         trng_ok,
  input logic [31:0]  trng_word,
  input logic         puf_done,
  input logic [63:0]  puf_response,
  input logic         aes_active,
  input logic         sca_attack,
  input logic         cmd_go_crypto,
  input logic         cmd_go_monitor,
  input logic         cmd_go_rotate,
  input logic         cmd_tamper,
  input logic         cmd_clear_alarm,
  input logic         tamper_in
);

  // ---- DUT outputs ----
  logic         puf_start;
  logic [255:0] device_key;
  logic [31:0]  key_checksum;
  logic         key_valid, key_zeroized, self_test_pass, puf_enrolled;
  logic         alarm, countermeasure_enable, op_done_irq;
  logic [3:0]   state;

  secure_fsm #(.PUF_RESP_W(64)) dut (
    .clk(clk), .rst_n(rst_n),
    .trng_ok(trng_ok), .trng_word(trng_word),
    .puf_done(puf_done), .puf_response(puf_response),
    .aes_active(aes_active), .sca_attack(sca_attack),
    .cmd_go_crypto(cmd_go_crypto), .cmd_go_monitor(cmd_go_monitor),
    .cmd_go_rotate(cmd_go_rotate), .cmd_tamper(cmd_tamper),
    .cmd_clear_alarm(cmd_clear_alarm), .tamper_in(tamper_in),
    .puf_start(puf_start), .device_key(device_key), .key_checksum(key_checksum),
    .key_valid(key_valid), .key_zeroized(key_zeroized),
    .self_test_pass(self_test_pass), .puf_enrolled(puf_enrolled),
    .alarm(alarm), .countermeasure_enable(countermeasure_enable),
    .state(state), .op_done_irq(op_done_irq)
  );

  // ---- FSM state encodings (mirror security_pkg::ctrl_state_e) ----
  localparam logic [3:0] S_RESET     = 4'd0;
  localparam logic [3:0] S_SELF_TEST = 4'd1;
  localparam logic [3:0] S_PUF_ENROLL= 4'd2;
  localparam logic [3:0] S_KEY_DERIVE= 4'd3;
  localparam logic [3:0] S_IDLE      = 4'd4;
  localparam logic [3:0] S_CRYPTO_OP = 4'd5;
  localparam logic [3:0] S_MONITOR   = 4'd6;
  localparam logic [3:0] S_KEY_ROTATE= 4'd7;
  localparam logic [3:0] S_ALARM     = 4'd8;

  wire fault    = cmd_tamper | tamper_in | sca_attack;
  wire op_state = (state == S_IDLE)    || (state == S_CRYPTO_OP) ||
                  (state == S_MONITOR) || (state == S_KEY_ROTATE);

  // ---- reset bootstrap: cycle 0 (init-valued flag) assumes reset applied ----
  logic f_past_valid = 1'b0;
  always @(posedge clk) f_past_valid <= 1'b1;
  always @(posedge clk) if (!f_past_valid) assume (!rst_n);

  // ===================================================================
  // P1 — KEY ZEROIZE
  // ===================================================================
`ifdef EN_P1
  always @(posedge clk) if (rst_n && f_past_valid && $past(rst_n)) begin
    if ($past(state) == S_ALARM) begin
      assert (device_key == 256'd0);
      assert (key_zeroized && !key_valid);
    end
    if (($past(state) == S_ALARM) && ($past(state,2) == S_ALARM))
      assert (key_checksum == 32'd0);
  end
`endif

  // ===================================================================
  // P3 — FSM SAFETY
  // ===================================================================
`ifdef EN_P3
  // pure invariant: state encoding is always legal (no unreachable/illegal code)
  always @(posedge clk) if (rst_n && f_past_valid)
    assert (state <= S_ALARM);
  // deterministic transitions — only meaningful during continuous operation
  always @(posedge clk) if (rst_n && f_past_valid && $past(rst_n)) begin
    if ($past(state) == S_RESET)      assert (state == S_SELF_TEST); // RESET -> SELF_TEST
    if ($past(state) == S_KEY_DERIVE) assert (state == S_IDLE);      // KEY_DERIVE -> IDLE
    if ($past(op_state) && $past(fault)) assert (state == S_ALARM);  // tamper/fault -> ALARM
    if (($past(state) == S_ALARM) && !$past(cmd_clear_alarm))
      assert (state == S_ALARM);                                     // ALARM locked until clear
  end
`endif

  // ===================================================================
  // COVER — VACUITY (2026-10-16). Every state an assertion ASSUMES in its
  // antecedent must be reachable, or that assertion holds vacuously. One cover
  // per state (all nine, ALARM included) and one per antecedent:
  //   P1: $past(state)==ALARM;  ALARM on two consecutive cycles (checksum)
  //   P3: $past(state)==RESET / KEY_DERIVE;  op_state & fault in EACH of the
  //       four op states;  ALARM with no clear (lockout)
  //   P5: reset sampled after the bootstrap cycle
  // (Previously only IDLE/ALARM/KEY_DERIVE, smtbmc z3 depth 14, timed out.)
  // ===================================================================
`ifdef EN_COVER
  always @(posedge clk) if (rst_n && f_past_valid) begin
    cover (state == S_RESET);
    cover (state == S_SELF_TEST);
    cover (state == S_PUF_ENROLL);
    cover (state == S_KEY_DERIVE);
    cover (state == S_IDLE);
    cover (state == S_CRYPTO_OP);
    cover (state == S_MONITOR);
    cover (state == S_KEY_ROTATE);
    cover (state == S_ALARM);
  end
  always @(posedge clk) if (rst_n && f_past_valid && $past(rst_n)) begin
    cover ($past(state) == S_RESET);
    cover ($past(state) == S_KEY_DERIVE);
    cover ($past(state) == S_ALARM);
    cover (($past(state) == S_ALARM) && ($past(state,2) == S_ALARM) && $past(rst_n,2));
    cover (($past(state) == S_IDLE)       && $past(fault));
    cover (($past(state) == S_CRYPTO_OP)  && $past(fault));
    cover (($past(state) == S_MONITOR)    && $past(fault));
    cover (($past(state) == S_KEY_ROTATE) && $past(fault));
    cover (($past(state) == S_ALARM) && !$past(cmd_clear_alarm));
  end
  always @(posedge clk) if (f_past_valid && $past(f_past_valid) && !$past(rst_n))
    cover (1'b1);
`endif

  // ===================================================================
  // P5 — RESET CLEAN
  // ===================================================================
`ifdef EN_P5
  // one cycle after reset is sampled, every key/secret register reads zero
  always @(posedge clk) if (f_past_valid && !$past(rst_n)) begin
    assert (device_key == 256'd0);
    assert (key_checksum == 32'd0);
    assert (!key_valid && !key_zeroized && !alarm);
  end
`endif

endmodule
