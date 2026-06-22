// =====================================================================
// ro_puf.sv — Ring-Oscillator Physically Unclonable Function (primary,
// FPGA-friendly identity primitive for the Security SoC).
//
// STRUCTURE (faithful to silicon):
//   M_RO ring oscillators -> per-RO frequency counters over a WINDOW ->
//   disjoint pairwise comparison (count[2k] > count[2k+1]) -> RESP_W bits.
//
// SIMULATION METHODOLOGY (patent-defensible, see NOTE):
//   A real RO's frequency comes from analog manufacturing variation, which
//   pure RTL/Verilator cannot reproduce (and a real inverter-ring is a
//   combinational loop Verilator will not simulate). So:
//     * SIM_MODE=1 (default, Verilator): the per-RO frequency is supplied as
//       a seeded "variation profile" on `sim_freq` and ACCUMULATED by the
//       real counter datapath over WINDOW cycles. Two seeds == two "chips".
//     * SIM_MODE=0 (FPGA synthesis): real inverter-ring oscillators drive the
//       same counters; silicon variation provides the entropy. (Not simulated
//       here — validated on-board in a later phase.)
//   The post-processing datapath (counters + comparators + response latch) is
//   identical in both modes, so simulation exercises the real PUF logic.
// =====================================================================
`timescale 1ns/1ps
`include "security_pkg.sv"

module ro_puf
  import security_pkg::*;
#(
  parameter bit          SIM_MODE  = 1'b1,   // 1=sim model, 0=real ROs (FPGA)
  parameter int unsigned M_RO      = 128,    // number of ring oscillators
  parameter int unsigned RESP_W    = M_RO/2, // disjoint-pair response bits (64)
  parameter int unsigned CTR_W     = 32,     // RO frequency counter width
  parameter int unsigned WINDOW    = 256,    // measurement window (clk cycles)
  parameter int unsigned FREQ_W    = 16,     // sim freq-proxy width per RO
  parameter int unsigned RO_STAGES = 3       // inverter stages per RO (FPGA)
) (
  input  logic                         clk,
  input  logic                         rst_n,
  input  logic                         start,        // pulse to begin a measurement
  output logic                         done,         // measurement complete (held)
  output logic [RESP_W-1:0]            response,      // PUF response bits

  // SIM-only: injected per-RO frequency proxy (the seeded variation profile).
  // Ignored when SIM_MODE=0. Flattened: RO i occupies bits [i*FREQ_W +: FREQ_W].
  input  logic [M_RO*FREQ_W-1:0]       sim_freq
);

  typedef enum logic [1:0] {S_IDLE, S_MEASURE, S_COMPARE, S_DONE} state_e;
  state_e state;

  logic [CTR_W-1:0]          count [M_RO];   // per-RO frequency counters
  logic [$clog2(WINDOW)-1:0] wctr;           // window cycle counter
  logic [FREQ_W-1:0]         inc [M_RO];     // per-RO increment this cycle

  wire start_clear = (state == S_IDLE) && start;
  wire in_measure  = (state == S_MEASURE);
  wire do_compare  = (state == S_COMPARE);

  // ---------------------------------------------------------------
  // Entropy source: seeded model (sim) vs real ring oscillators (FPGA)
  // ---------------------------------------------------------------
  generate
    if (SIM_MODE) begin : g_sim
      // Latch the injected variation profile at start so the bench may change
      // sim_freq afterwards. Per-element always_ff (Verilator-friendly).
      logic [FREQ_W-1:0] freq_lat [M_RO];
      for (genvar i = 0; i < M_RO; i++) begin : g_lat
        always_ff @(posedge clk or negedge rst_n) begin
          if (!rst_n)            freq_lat[i] <= '0;
          else if (start_clear)  freq_lat[i] <= sim_freq[i*FREQ_W +: FREQ_W];
        end
        assign inc[i] = freq_lat[i];
      end
    end else begin : g_fpga
`ifndef VERILATOR
      // Real inverter-ring oscillators (synthesis only). Each ring is a
      // combinational loop gated by `in_measure`; toggles are synchronized
      // into the clk domain and counted as +1 increments.
      for (genvar i = 0; i < M_RO; i++) begin : g_ro
        (* keep = "true", ALLOW_COMBINATORIAL_LOOPS = "true" *)
        logic [RO_STAGES-1:0] ring;
        for (genvar s = 0; s < RO_STAGES; s++) begin : g_stage
          if (s == 0) assign ring[0] = in_measure & ~ring[RO_STAGES-1];
          else        assign ring[s] = ~ring[s-1];
        end
        logic ro_meta, ro_sync, ro_prev;
        always_ff @(posedge clk or negedge rst_n) begin
          if (!rst_n) begin ro_meta <= 1'b0; ro_sync <= 1'b0; ro_prev <= 1'b0; end
          else begin
            ro_meta <= ring[RO_STAGES-1];
            ro_sync <= ro_meta;
            ro_prev <= ro_sync;
          end
        end
        assign inc[i] = (ro_sync & ~ro_prev) ? {{(FREQ_W-1){1'b0}}, 1'b1} : '0;
      end
`else
      for (genvar i = 0; i < M_RO; i++) begin : g_inc0
        assign inc[i] = '0;  // unreachable in sim (SIM_MODE forces g_sim)
      end
`endif
    end
  endgenerate

  // ---------------------------------------------------------------
  // Per-RO window counters (per-element always_ff)
  // ---------------------------------------------------------------
  generate
    for (genvar i = 0; i < M_RO; i++) begin : g_cnt
      always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n)           count[i] <= '0;
        else if (start_clear) count[i] <= '0;
        else if (in_measure)  count[i] <= count[i] + {{(CTR_W-FREQ_W){1'b0}}, inc[i]};
      end
    end
  endgenerate

  // ---------------------------------------------------------------
  // Per-bit response (disjoint pairwise comparison)
  // ---------------------------------------------------------------
  generate
    for (genvar k = 0; k < RESP_W; k++) begin : g_resp
      always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n)          response[k] <= 1'b0;
        else if (do_compare) response[k] <= (count[2*k] > count[2*k + 1]);
      end
    end
  endgenerate

  // ---------------------------------------------------------------
  // Scalar control FSM
  // ---------------------------------------------------------------
  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      state <= S_IDLE;
      done  <= 1'b0;
      wctr  <= '0;
    end else begin
      case (state)
        S_IDLE: begin
          if (start) begin done <= 1'b0; wctr <= '0; state <= S_MEASURE; end
        end
        S_MEASURE: begin
          if (wctr == ($clog2(WINDOW))'(WINDOW - 1)) state <= S_COMPARE;
          else wctr <= wctr + 1'b1;
        end
        S_COMPARE: state <= S_DONE;
        S_DONE: begin done <= 1'b1; state <= S_IDLE; end
        default: state <= S_IDLE;
      endcase
    end
  end

endmodule : ro_puf
