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
//   * SIM_MODE=0 (FPGA): a REAL ring-oscillator FREQUENCY counter (V8.4
//     redesign).  Each of N_RO clean 3-stage free-running inverter rings is
//     divided by a short ripple pre-scaler (÷2^PRESCALE) and CLOCKS ITS OWN
//     binary counter, so the RO edges are actually counted (and the counter
//     comfortably meets timing) instead of being aliased away.  Each
//     counter is Gray-coded and brought into the 25 MHz domain through a
//     2-flop synchroniser (≤1-bit CDC ambiguity).
//     GATED INTEGRATION: `enable` is a measurement gate driven high by the
//     top FSM for exactly the AES computation (aes_start..aes_done).  The
//     rings oscillate only during that interval and the per-ring edge count
//     is INTEGRATED over the whole computation, then summed across rings ->
//     one "energy per encryption" sample.  Integrating over the full
//     computation (not an 8-cycle window dominated by idle cycles) is what
//     makes a single small AES core's data-dependent droop detectable; the
//     identical per-encryption ring start-up is a common-mode offset that
//     cancels in fixed-vs-random TVLA.
//     POLARITY NOTE: unlike the SIM model, the FPGA sample is the raw summed
//     edge count (higher count == FASTER rings == LOWER droop == LESS power).
//     TVLA uses |t| and variance, both polarity-independent.
//     WHY THE OLD DESIGN READ A CONSTANT: it sampled the ring outputs at
//     25 MHz and counted "did any ring toggle this cycle" — a Nyquist
//     violation that saturated to a flat ~1017 and measured no frequency.
//   The windowing + sample_valid datapath is identical in both modes.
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
  parameter logic [15:0] RO_NOMINAL    = 16'd1024, // (legacy SIM polarity ref; unused in FPGA freq-counter)
  parameter int unsigned RO_STAGES     = 3,        // inverter stages per ring (FPGA; odd; 3 = clean single-mode)
  parameter int unsigned PRESCALE      = 2,        // ripple pre-divider bits (÷2^PRESCALE) before the sync counter
  parameter int unsigned CW            = 14,       // RO edge-counter width (FPGA; holds one AES interval's count)
  parameter int unsigned DROOP_SHIFT   = 2,        // activity -> droop scale (SIM)
  parameter logic [15:0] LFSR_SEED     = 16'hACE1
) (
  input  logic        clk,
  input  logic        rst_n,
  input  logic        enable,               // FPGA: measurement gate (high during AES compute); SIM: window enable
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
      // ===========================================================
      // REAL RING-OSCILLATOR FREQUENCY COUNTER (V8.4 redesign)
      // Each ring clocks its own counter in the ring's OWN clock
      // domain (counts true RO edges, not 25 MHz-aliased toggles);
      // Gray-code + 2-FF CDC into the clk domain; per-window count
      // delta summed across all rings = droop-sensitive supply proxy.
      // ===========================================================
      localparam int unsigned SUMW = CW + $clog2(N_RO) + 1;

      // per-ring count, captured in the clk domain (filled below)
      logic [CW-1:0] bin_now   [N_RO];
      logic [CW-1:0] bin_start [N_RO];   // counter snapshot at gate-rise

      // Gray -> binary (binary[k] = XOR of gray[CW-1:k])
      function automatic logic [CW-1:0] gray2bin(input logic [CW-1:0] g);
        for (int k = 0; k < CW; k++) gray2bin[k] = ^(g >> k);
      endfunction

      for (genvar i = 0; i < N_RO; i++) begin : g_ring
        // --- free-running inverter ring (RO_STAGES odd -> oscillates) ---
        // 3 stages = the clean single-mode ring proven on silicon; longer
        // rings can oscillate in noisy multi-token modes, so keep it short.
        (* keep = "true", ALLOW_COMBINATORIAL_LOOPS = "true" *)
        logic [RO_STAGES-1:0] ring;
        assign ring[0] = enable & ~ring[RO_STAGES-1];
        for (genvar s = 1; s < RO_STAGES; s++) begin : g_inv
          assign ring[s] = ~ring[s-1];
        end
        wire ro_clk = ring[RO_STAGES-1];

        // --- ripple pre-divider (÷2^PRESCALE) ------------------------------
        // Single toggle-FFs run at full RO speed (no carry chain), dividing
        // the fast ring down so the synchronous counter below comfortably
        // meets its own timing on the unconstrained RO clock -> clean counts.
        logic [PRESCALE:0] ripple;
        always_ff @(posedge ro_clk or negedge rst_n) begin
          if (!rst_n) ripple[0] <= 1'b0; else ripple[0] <= ~ripple[0];
        end
        for (genvar p = 1; p <= PRESCALE; p++) begin : g_pre
          always_ff @(posedge ripple[p-1] or negedge rst_n) begin
            if (!rst_n) ripple[p] <= 1'b0; else ripple[p] <= ~ripple[p];
          end
        end
        wire cnt_clk = ripple[PRESCALE];   // ro_clk / 2^PRESCALE

        // --- free-running counter clocked by the divided ring clock ---
        logic [CW-1:0] bin_cnt;
        always_ff @(posedge cnt_clk or negedge rst_n) begin
          if (!rst_n) bin_cnt <= '0;
          else        bin_cnt <= bin_cnt + 1'b1;
        end
        // Gray code: stable between edges, <=1 bit changes -> safe CDC
        wire [CW-1:0] gray = bin_cnt ^ (bin_cnt >> 1);

        // --- 2-FF synchroniser into the clk (25 MHz) domain ---
        logic [CW-1:0] g_s1, g_s2;
        always_ff @(posedge clk or negedge rst_n) begin
          if (!rst_n) begin g_s1 <= '0; g_s2 <= '0; end
          else        begin g_s1 <= gray; g_s2 <= g_s1; end
        end
        assign bin_now[i] = gray2bin(g_s2);
      end

      // --- GATED INTEGRATED-ENERGY measurement (clk domain) --------------
      // `enable` is the measurement gate: it is held high by the top FSM for
      // exactly the AES computation (aes_start .. aes_done) and low between
      // encryptions.  The rings therefore oscillate ONLY during the AES
      // computation, and we integrate each ring's edge count over the whole
      // gate-high interval -> one "energy per encryption" sample.  Integrating
      // over the full computation (instead of an 8-cycle window that mostly
      // sees idle cycles) is what makes a single small AES core's data-
      // dependent supply droop detectable.  Ring start-up is identical every
      // encryption -> a common-mode offset that cancels in fixed-vs-random.
      logic [SUMW-1:0] total;
      always_comb begin
        total = '0;
        for (int i = 0; i < N_RO; i++)
          total += SUMW'(CW'(bin_now[i] - bin_start[i]));  // edges during gate
      end

      logic       gate_q;
      logic [2:0] settle;   // let the final count cross the CDC after gate fall
      always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
          for (int i = 0; i < N_RO; i++) bin_start[i] <= '0;
          gate_q             <= 1'b0;
          settle             <= 3'd0;
          power_proxy_sample <= '0;
          sample_valid       <= 1'b0;
        end else begin
          sample_valid <= 1'b0;
          gate_q       <= enable;
          if (enable && !gate_q) begin
            // gate rising: rings just (re)started, counters frozen -> snapshot
            for (int i = 0; i < N_RO; i++) bin_start[i] <= bin_now[i];
            settle <= 3'd0;
          end else if (!enable && gate_q) begin
            // gate falling: rings stopping; wait for the final count to settle
            settle <= 3'd4;
          end else if (settle != 3'd0) begin
            settle <= settle - 3'd1;
            if (settle == 3'd1) begin
              // integrated edge count over the AES computation (energy proxy)
              power_proxy_sample <= total[15:0];
              sample_valid       <= 1'b1;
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
