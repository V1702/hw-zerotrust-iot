// =====================================================================
// secure_fsm.sv — Secure Control FSM for the Zero-Trust IoT Security SoC.
//
// LIFECYCLE (no deadlocks, no unreachable states):
//
//   RESET ─► SELF_TEST ─► PUF_ENROLL ─► KEY_DERIVE ─► IDLE
//                                                       │
//             ┌───────────────┬──────────────┬─────────┘
//             ▼               ▼              ▼
//         CRYPTO_OP        MONITOR       KEY_ROTATE
//             │               │              │
//             └───────────────┴──────────────┴──► IDLE
//
//   ANY operational state ──(tamper | fault | SCA attack)──► ALARM
//   ALARM zeroizes the key registers and asserts countermeasure_enable;
//   it is left only by an explicit host clear_alarm ──► RESET (re-enrol).
//
// SELF_TEST verifies the TRNG (entropy word seen) and the PUF (a measurement
// completes); it has a watchdog timeout so a missing valid can never deadlock
// the FSM — on timeout it escalates to ALARM rather than hanging.
//
// PUF_ENROLL latches the PUF response as the device identity; KEY_DERIVE
// folds that identity with fresh TRNG entropy into a 256-bit device key.
// The raw key never leaves the SoC; only a non-invertible checksum (XOR of
// its eight words) is exposed so a host can confirm load / zeroization.
// =====================================================================
`timescale 1ns/1ps
`include "security_pkg.sv"

module secure_fsm
  import security_pkg::*;
#(
  parameter logic [15:0] ST_TIMEOUT  = 16'd60000, // self-test watchdog (cycles)
  parameter int unsigned PUF_RESP_W  = 64         // ro_puf RESP_W default
) (
  input  logic                         clk,
  input  logic                         rst_n,

  // ---- liveness / block status (self-test + enrol) ----
  input  logic                         trng_ok,        // a TRNG word has been assembled
  input  logic [TRNG_WIDTH-1:0]        trng_word,       // fresh entropy for key derive
  input  logic                         puf_done,        // PUF measurement complete
  input  logic [PUF_RESP_W-1:0]        puf_response,    // PUF identity bits

  // ---- crypto / monitor events ----
  input  logic                         aes_active,      // AES op in flight
  input  logic                         sca_attack,      // SCA monitor attack flag

  // ---- host commands (1-cycle pulses) ----
  input  logic                         cmd_go_crypto,
  input  logic                         cmd_go_monitor,
  input  logic                         cmd_go_rotate,
  input  logic                         cmd_tamper,      // tamper inject (host)
  input  logic                         cmd_clear_alarm,
  input  logic                         tamper_in,       // hard tamper pin (board)

  // ---- control outputs ----
  output logic                         puf_start,        // pulse: begin a PUF measurement
  output logic [255:0]                 device_key,       // derived device key
  output logic [AXI_DATA_WIDTH-1:0]    key_checksum,     // XOR of key words (0 when zeroized)
  output logic                         key_valid,
  output logic                         key_zeroized,
  output logic                         self_test_pass,
  output logic                         puf_enrolled,
  output logic                         alarm,
  output logic                         countermeasure_enable,
  output ctrl_state_e                  state,            // current state (for AXI status)
  output logic                         op_done_irq       // pulse when a CRYPTO_OP finishes
);

  ctrl_state_e         nstate;
  logic [15:0]         watchdog;     // self-test timeout counter
  logic [15:0]         mon_cnt;      // MONITOR dwell counter
  logic [PUF_RESP_W-1:0] resp_reg;   // latched enrolment response
  logic                aes_active_q; // edge-detect AES completion
  logic                puf_done_q;   // for fresh-completion edge detect

  localparam logic [15:0] MON_WINDOW = 16'd512; // MONITOR dwell (>= one feature window)

  // `done` is held high between PUF runs, so the second (enrolment)
  // measurement must be detected by its 0->1 EDGE, not the level — otherwise
  // the stale self-test `done` would be mistaken for enrolment completion.
  wire puf_rise = puf_done & ~puf_done_q;

  // any-state fault sources
  wire fault = cmd_tamper | tamper_in | sca_attack;

  // device-key checksum (additive fold) for host confirmation only — lets a
  // host see "key loaded" (non-zero) vs "key zeroized" (zero) without ever
  // exposing the key words themselves.  Addition (not XOR) so the replicated
  // identity/entropy words do not cancel to a constant.
  function automatic logic [31:0] keysum(input logic [255:0] k);
    logic [31:0] x;
    x = '0;
    for (int w = 0; w < 8; w++) x = x + k[32*w +: 32];
    return x;
  endfunction

  // -------------------------------------------------------------------
  // Next-state logic
  // -------------------------------------------------------------------
  always_comb begin
    nstate = state;
    unique case (state)
      CTRL_RESET:      nstate = CTRL_SELF_TEST;
      CTRL_SELF_TEST:  nstate = (trng_ok && puf_done) ? CTRL_PUF_ENROLL
                              : (watchdog >= ST_TIMEOUT) ? CTRL_ALARM
                              :                            CTRL_SELF_TEST;
      CTRL_PUF_ENROLL: nstate = puf_rise ? CTRL_KEY_DERIVE : CTRL_PUF_ENROLL;
      CTRL_KEY_DERIVE: nstate = CTRL_IDLE;
      CTRL_IDLE:       nstate = fault                     ? CTRL_ALARM
                              : (cmd_go_crypto|aes_active) ? CTRL_CRYPTO_OP
                              : cmd_go_monitor             ? CTRL_MONITOR
                              : cmd_go_rotate              ? CTRL_KEY_ROTATE
                              :                              CTRL_IDLE;
      CTRL_CRYPTO_OP:  nstate = fault ? CTRL_ALARM
                              : (!aes_active && !aes_active_q) ? CTRL_IDLE
                              :                                  CTRL_CRYPTO_OP;
      CTRL_MONITOR:    nstate = fault ? CTRL_ALARM
                              : (mon_cnt >= MON_WINDOW) ? CTRL_IDLE
                              :                           CTRL_MONITOR;
      CTRL_KEY_ROTATE: nstate = fault ? CTRL_ALARM : CTRL_IDLE;
      CTRL_ALARM:      nstate = cmd_clear_alarm ? CTRL_RESET : CTRL_ALARM;
      default:         nstate = CTRL_RESET;
    endcase
  end

  // -------------------------------------------------------------------
  // State + datapath registers
  // -------------------------------------------------------------------
  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      state                 <= CTRL_RESET;
      watchdog              <= '0;
      mon_cnt               <= '0;
      resp_reg              <= '0;
      device_key            <= '0;
      key_valid             <= 1'b0;
      key_zeroized          <= 1'b0;
      self_test_pass        <= 1'b0;
      puf_enrolled          <= 1'b0;
      alarm                 <= 1'b0;
      countermeasure_enable <= 1'b0;
      puf_start             <= 1'b0;
      op_done_irq           <= 1'b0;
      aes_active_q          <= 1'b0;
      puf_done_q            <= 1'b0;
    end else begin
      state        <= nstate;
      puf_start    <= 1'b0;     // default: single-cycle pulse
      op_done_irq  <= 1'b0;
      aes_active_q <= aes_active;
      puf_done_q   <= puf_done;

      // an SCA attack always arms the countermeasure, in any state
      if (sca_attack) countermeasure_enable <= 1'b1;

      unique case (state)
        CTRL_RESET: begin
          watchdog       <= '0;
          self_test_pass <= 1'b0;
          puf_enrolled   <= 1'b0;
          key_valid      <= 1'b0;
          key_zeroized   <= 1'b0;
          alarm          <= 1'b0;
          puf_start      <= 1'b1;          // kick off the self-test PUF measurement
        end

        CTRL_SELF_TEST: begin
          watchdog <= watchdog + 16'd1;
          if (trng_ok && puf_done) begin
            self_test_pass <= 1'b1;
            puf_start      <= 1'b1;         // start the enrolment measurement
          end
        end

        CTRL_PUF_ENROLL: begin
          if (puf_rise) begin
            resp_reg     <= puf_response;
            puf_enrolled <= 1'b1;
          end
        end

        CTRL_KEY_DERIVE: begin
          // device key = identity (PUF response, replicated) folded with entropy
          device_key   <= {4{resp_reg}} ^ {8{trng_word}};
          key_valid    <= 1'b1;
          key_zeroized <= 1'b0;
        end

        CTRL_CRYPTO_OP: begin
          // detect the falling edge of aes_active => operation finished
          if (aes_active_q && !aes_active) op_done_irq <= 1'b1;
        end

        CTRL_MONITOR: begin
          mon_cnt <= mon_cnt + 16'd1;
        end

        CTRL_KEY_ROTATE: begin
          device_key <= device_key ^ {8{trng_word}};  // re-key from fresh entropy
          key_valid  <= 1'b1;
        end

        CTRL_ALARM: begin
          // tamper / fault response: ZEROIZE all key material, latch alarm
          device_key            <= '0;
          resp_reg              <= '0;
          key_valid             <= 1'b0;
          key_zeroized          <= 1'b1;
          alarm                 <= 1'b1;
          countermeasure_enable <= 1'b1;
        end

        default: ;
      endcase

      // leaving MONITOR resets its dwell counter
      if (state != CTRL_MONITOR) mon_cnt <= '0;
    end
  end

  // Registered key checksum so AXI reads are glitch-free; recomputed every
  // cycle from the current device-key register (becomes 0 after zeroization).
  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) key_checksum <= '0;
    else        key_checksum <= keysum(device_key);
  end

endmodule : secure_fsm
