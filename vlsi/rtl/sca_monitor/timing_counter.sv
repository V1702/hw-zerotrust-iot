// =====================================================================
// timing_counter.sv — cycle-accurate operation-timing monitor.
//
// Measures the duration (in clock cycles) of each monitored operation,
// delimited by op_start (pulse) .. op_done (pulse).  The first measured
// duration after reset is latched as the constant-time REFERENCE; any
// later operation whose duration deviates from that reference by more than
// TOL cycles raises `timing_variance` — a CONSTANT-TIME VIOLATION, the
// classic signature of a data-dependent (leaky) crypto operation.
//
// Outputs feed the hardware feature extractor:
//   timing_sample[15:0] — duration of the most recently completed op
//   timing_valid        — 1-cycle strobe when timing_sample updates
//   timing_variance     — sticky-per-op flag: |dur - ref| > TOL
// =====================================================================
`timescale 1ns/1ps
`include "security_pkg.sv"

module timing_counter
  import security_pkg::*;
#(
  parameter logic [15:0] TOL = 16'd2          // allowed constant-time slack (cycles)
) (
  input  logic        clk,
  input  logic        rst_n,
  input  logic        enable,
  input  logic        op_start,               // pulse: operation begins
  input  logic        op_done,                // pulse: operation ends
  output logic [15:0] timing_sample,          // last measured duration
  output logic        timing_valid,           // 1-cycle strobe on new sample
  output logic        timing_variance         // constant-time violation
);

  logic        counting;
  logic [15:0] cnt;
  logic [15:0] ref_dur;
  logic        ref_set;

  // unsigned absolute difference vs the reference duration
  function automatic logic [15:0] absdiff(input logic [15:0] a, input logic [15:0] b);
    return (a >= b) ? (a - b) : (b - a);
  endfunction

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      counting        <= 1'b0;
      cnt             <= '0;
      ref_dur         <= '0;
      ref_set         <= 1'b0;
      timing_sample   <= '0;
      timing_valid    <= 1'b0;
      timing_variance <= 1'b0;
    end else begin
      timing_valid <= 1'b0;
      if (enable) begin
        // start a new measurement (ignored if already counting)
        if (op_start && !counting) begin
          counting <= 1'b1;
          cnt      <= 16'd1;          // count the start cycle
        end else if (counting) begin
          if (op_done) begin
            // capture duration
            counting      <= 1'b0;
            timing_sample <= cnt;
            timing_valid  <= 1'b1;
            if (!ref_set) begin
              ref_dur         <= cnt;     // first op defines constant-time ref
              ref_set         <= 1'b1;
              timing_variance <= 1'b0;
            end else begin
              timing_variance <= (absdiff(cnt, ref_dur) > TOL);
            end
          end else begin
            cnt <= cnt + 16'd1;
          end
        end
      end
    end
  end

endmodule : timing_counter
