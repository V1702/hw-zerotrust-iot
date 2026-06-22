// =====================================================================
// power_proxy_sensor.sv — on-chip supply-droop POWER-PROXY sensor.
//
// CONCEPT (patent core): a free-running ring oscillator's frequency drops
// when the supply rail droops, and the rail droops in proportion to the
// SoC's dynamic switching activity.  Counting RO edges over a fixed window
// therefore yields a cheap, fully-digital PROXY for instantaneous power /
// switching activity — no analog ADC required.  This stream feeds the
// hardware feature extractor (feature_extractor_hw.sv).
//
// SIMULATION METHODOLOGY (faithful structure; see ro_puf.sv for the same
// pattern, honestly labelled):
//   * SIM_MODE=1 (default, Verilator): a real inverter-ring is a
//     combinational loop Verilator will not simulate, and analog droop is
//     not expressible in RTL.  So the per-window sensor SAMPLE is MODELLED
//     from an injected switching-activity proxy `sim_activity`:
//        droop      = sim_activity >> DROOP_SHIFT     (rail sag ∝ activity)
//        sample     = droop + small deterministic sensor dither (LFSR)
//     i.e. a higher reading == more switching == more power.  This is a
//     SEEDED MODEL of the measured proxy, not a real oscillator.
//   * SIM_MODE=0 (FPGA): real N_RO inverter rings drive an edge counter over
//     the window; the raw count FALLS with activity, so the reported sample
//     is (RO_NOMINAL - count) to keep the same "higher == more power"
//     polarity.  Validated on-board in a later phase.
//   The windowing + sample register datapath is identical in both modes.
//
// One SAMPLE is emitted every SENSOR_WINDOW clock cycles (sample_valid
// pulses high for one cycle).
// =====================================================================
`timescale 1ns/1ps
`include "security_pkg.sv"

module power_proxy_sensor
  import security_pkg::*;
#(
  parameter bit          SIM_MODE      = 1'b1,
  parameter int unsigned SENSOR_WINDOW = 8,        // clk cycles per sample
  parameter int unsigned N_RO          = 8,        // real ring oscillators (FPGA)
  parameter logic [15:0] RO_NOMINAL    = 16'd1024, // no-load edge count (FPGA model)
  parameter int unsigned DROOP_SHIFT   = 2,        // activity -> droop scale (SIM)
  parameter logic [15:0] LFSR_SEED     = 16'hACE1
) (
  input  logic        clk,
  input  logic        rst_n,
  input  logic        enable,
  input  logic [15:0] sim_activity,         // SIM: switching-activity proxy
  output logic [15:0] power_proxy_sample,   // one per SENSOR_WINDOW cycles
  output logic        sample_valid
);

  localparam int unsigned WCW = (SENSOR_WINDOW <= 1) ? 1 : $clog2(SENSOR_WINDOW);

  logic [WCW-1:0] wctr;
  logic [15:0]    lfsr;                      // deterministic sensor dither
  wire            window_end = (wctr == WCW'(SENSOR_WINDOW - 1));

  // dither: maximal-length 16-bit Fibonacci LFSR (x^16+x^14+x^13+x^11+1)
  wire lfsr_fb = lfsr[15] ^ lfsr[13] ^ lfsr[12] ^ lfsr[10];

  // ---------------------------------------------------------------
  // Window counter + dither advance
  // ---------------------------------------------------------------
  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      wctr <= '0;
      lfsr <= LFSR_SEED;
    end else if (enable) begin
      wctr <= window_end ? '0 : (wctr + WCW'(1));
      lfsr <= {lfsr[14:0], lfsr_fb};
    end
  end

  // ---------------------------------------------------------------
  // Sample generation
  // ---------------------------------------------------------------
  generate
    if (SIM_MODE) begin : g_sim
      // modelled measured proxy: droop (∝ activity) + small sensor dither
      wire [15:0] droop  = sim_activity >> DROOP_SHIFT;
      wire [15:0] dither = {14'b0, lfsr[1:0]};        // 0..3 LSBs of jitter
      always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
          power_proxy_sample <= '0;
          sample_valid       <= 1'b0;
        end else begin
          sample_valid <= 1'b0;
          if (enable && window_end) begin
            power_proxy_sample <= droop + dither;
            sample_valid       <= 1'b1;
          end
        end
      end
    end else begin : g_fpga
`ifndef VERILATOR
      // real ring-oscillator edge counter over the window
      wire [N_RO-1:0] ro_out;
      for (genvar i = 0; i < N_RO; i++) begin : g_ro
        (* keep = "true", ALLOW_COMBINATORIAL_LOOPS = "true" *)
        logic [2:0] ring;
        assign ring[0] = enable & ~ring[2];
        assign ring[1] = ~ring[0];
        assign ring[2] = ~ring[1];
        assign ro_out[i] = ring[2];
      end
      logic [15:0] edge_cnt;
      logic [N_RO-1:0] ro_prev;
      always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
          edge_cnt <= '0; ro_prev <= '0;
          power_proxy_sample <= '0; sample_valid <= 1'b0;
        end else begin
          sample_valid <= 1'b0;
          ro_prev <= ro_out;
          if (enable) begin
            if (window_end) begin
              // count falls with droop -> report (nominal - count)
              power_proxy_sample <= RO_NOMINAL - edge_cnt;
              sample_valid       <= 1'b1;
              edge_cnt           <= '0;
            end else begin
              edge_cnt <= edge_cnt + {15'b0, |(ro_out ^ ro_prev)};
            end
          end
        end
      end
`else
      // unreachable in sim (SIM_MODE forces g_sim); keep tools happy
      always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin power_proxy_sample <= '0; sample_valid <= 1'b0; end
        else        begin power_proxy_sample <= '0; sample_valid <= 1'b0; end
      end
`endif
    end
  endgenerate

endmodule : power_proxy_sensor
