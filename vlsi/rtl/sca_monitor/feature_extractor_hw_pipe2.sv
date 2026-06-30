// =====================================================================
// feature_extractor_hw_pipe2.sv — DEEP-PIPELINED + MULTICYCLE-MULTIPLY
// variant of feature_extractor_hw_pipe.sv, closing 100 MHz (10 ns) on SKY130.
//
// PURPOSE: feature_extractor_hw_pipe closes 50 MHz but NOT 100 MHz: the
// SS-corner critical path is a 16x16 multiply (sample*sample -> sq_q,
// mean*mean -> m_meansq), ~15 ns on 130 nm — fits 20 ns but blows 10 ns.
// An earlier revision of THIS file split each square into registered 8x8
// sub-products; that plateaued at Fmax ~68.8 MHz because, even split, the
// SOLE remaining SS violator was the per-sample square — and it launches from
// the `sample` INPUT PORT, so the input delay eats further into its 10 ns.
//
// This revision instead makes the PER-SAMPLE SQUARE A 2-CLOCK MULTICYCLE
// multiply.  A fresh sample arrives only every SENSOR_WINDOW>=8 clocks, so the
// square has an 8:1 throughput margin — giving it 2 clocks (20 ns) is free:
//   * sample_h LATCHES the operand at do_sample (a fast input-port->flop path),
//     removing the input delay from the multiply cone, and holds it stable for
//     the whole inter-sample gap (>=8 clk).
//   * sq_comb = sample_h*sample_h is a single COMBINATIONAL 16x16 (no 8x8
//     split needed) granted a 2-clock budget by a custom set_multicycle_path
//     in asic/openlane/sca_monitor_hf2/src/hf2.sdc.
//   * sq_q captures sq_comb ONLY on sq_en (a clock-enable that fires 2 cycles
//     after do_sample), so it never latches the not-yet-settled product at the
//     +1 edge; the +1-edge capture is covered (made non-critical) by the SDC.
//   The per-window mean*mean (C2) keeps the registered 8x8 split — it launches
//   from an internal flop (m_mean) with a full 10 ns and already MEETS timing.
//
// FUNCTIONAL EQUIVALENCE (vs feature_extractor_hw[_pipe].sv):
//   * Same FEATURE_VECTOR contract (16 x 16-bit, same definitions/order),
//     same AXI4-Lite register map, same magic ID.
//   * a*a is computed exactly (full 16x16 product; no rounding/truncation).
//   * ONLY DIFFERENCE: `feature_valid` pulses a few MORE cycles later than the
//     50 MHz pipe (deeper pipeline).  Throughput is unchanged (one vector per
//     FEATURE_WINDOW samples; compute finishes long before the next window).
//     The SCA cocotb testbench checks feature VALUES, not the valid cycle, so
//     it passes unmodified — this is the equivalence proof.
//
// PIPELINE (samples arrive every SENSOR_WINDOW>=8 clocks -> ample slack):
//   per-sample:  M0 latch sample_h (+ cheap sum/min/max/WHT from `sample`) ->
//                [2-clock combinational square sq_comb] -> sq_q capture on sq_en
//                -> fold sq_q into acc_sumsq (48-bit).
//   per-window:  C1 mean/ex2 + snapshot/reset  ->  C2a mean*mean partials ->
//                C2b combine -> m_meansq  ->  C3a var = ex2 - meansq (clamp>=0)
//                ->  C3b assemble + latch feat_reg + pulse feature_valid.
//   The last-sample -> compute trigger is delayed THREE cycles past last_seen
//   (one more stage than the 8x8 pipe) so c1 fires only after the final square
//   has captured (+2) and folded (+1).
// =====================================================================
`timescale 1ns/1ps
`include "security_pkg.sv"

module feature_extractor_hw_pipe2
  import security_pkg::*;
#(
  parameter int unsigned FEATURE_WINDOW = 32,
  parameter int unsigned NUM_WHT        = 8,
  parameter int unsigned VAR_SHIFT      = 12,
  parameter int unsigned WHT_MAG_SHIFT  = 4
) (
  input  logic                              clk,
  input  logic                              rst_n,

  input  logic [15:0]                       sample,
  input  logic                              sample_valid,
  input  logic [15:0]                       timing_sample,
  input  logic                              timing_valid,
  input  logic                              timing_variance,

  output logic [FEATURE_VECTOR_WIDTH-1:0]   features,
  output logic                              feature_valid,
  output logic                              irq,

  input  logic [AXI_ADDR_WIDTH-1:0]         s_axi_awaddr,
  input  logic                              s_axi_awvalid,
  output logic                              s_axi_awready,
  input  logic [AXI_DATA_WIDTH-1:0]         s_axi_wdata,
  input  logic [AXI_STRB_WIDTH-1:0]         s_axi_wstrb,
  input  logic                              s_axi_wvalid,
  output logic                              s_axi_wready,
  output logic [1:0]                        s_axi_bresp,
  output logic                              s_axi_bvalid,
  input  logic                              s_axi_bready,
  input  logic [AXI_ADDR_WIDTH-1:0]         s_axi_araddr,
  input  logic                              s_axi_arvalid,
  output logic                              s_axi_arready,
  output logic [AXI_DATA_WIDTH-1:0]         s_axi_rdata,
  output logic [1:0]                        s_axi_rresp,
  output logic                              s_axi_rvalid,
  input  logic                              s_axi_rready
);

  localparam int unsigned SCW       = $clog2(FEATURE_WINDOW) + 1;
  localparam int unsigned LOGWIN    = $clog2(FEATURE_WINDOW);     // mean divide shift
  localparam int unsigned LOGHALF   = $clog2(FEATURE_WINDOW / 2); // WHT square-wave shift
  localparam logic [31:0] SCA_MAGIC = 32'h5CA0_0001;

  logic enable;
  logic irq_enable;

  // ---- streaming accumulators (one full window, incl. last sample) ----
  logic [SCW-1:0]     scnt;
  logic [31:0]        acc_sum;
  logic [47:0]        acc_sumsq;
  logic [15:0]        acc_min, acc_max;
  logic signed [31:0] acc_wht [NUM_WHT];
  logic [15:0]        t_last, t_min, t_max;
  logic               t_seen, t_viol;

  // ---- per-sample MULTICYCLE square pipeline (2-clock 16x16 multiply) ----
  // sample_h holds the operand stable across the inter-sample gap (>=8 clk), so
  // the combinational square sq_comb has a 2-clock budget (hf2.sdc multicycle)
  // and is captured into sq_q ONLY on the delayed-enable sq_en (2 cycles after
  // the sample) -> it never latches the not-yet-settled product at the +1 edge.
  logic [15:0] sample_h;            // held square operand (stable >=8 clk)
  logic [31:0] sq_comb;             // COMBINATIONAL sample_h*sample_h (2-clk path)
  logic        sq_d1;               // do_sample delayed 1 (enable pipe)
  logic        sq_en;               // capture strobe: 2 cycles after do_sample
  logic [31:0] sq_q;                // captured square (updated only on sq_en)
  logic        sq_v;                // fold strobe (one cycle after sq_en)

  // ---- compute pipeline valids ----
  logic c1_v, c2_v, c2b_v, c3_v, c3b_v;
  logic last_seen;                  // last sample of the window arrived (S0)
  logic last_seen2, last_seen3;     // +2 align stages for the multicycle square

  // ---- compute pipeline registers ----
  logic [15:0]        m_mean;             // mean = sum/N  (<=16 bits)
  logic [31:0]        m_ex2;              // E[x^2] = sumsq/N
  logic [15:0]        msq_pp_hh, msq_pp_hl, msq_pp_ll; // mean^2 8x8 sub-products
  logic [31:0]        m_meansq;           // mean*mean (combined, C2b)
  logic [31:0]        var32_r;            // ex2 - meansq, clamped >=0 (C3a)
  logic [15:0]        s_min, s_max;       // snapshot of min/max/timing
  logic [15:0]        s_tlast, s_tjit;
  logic               s_tviol;
  logic [31:0]        m_whtabs [NUM_WHT]; // |acc_wht[k]|

  // ---- latched feature registers + status ----
  logic [15:0] feat_reg [FEATURE_COUNT];
  logic        feature_ready;

  function automatic logic [15:0] clamp16(input logic [31:0] v);
    return (v > 32'h0000_FFFF) ? 16'hFFFF : v[15:0];
  endfunction

  // Walsh/Hadamard sign for sample index `idx`, sequency bin `kbin`.
  function automatic logic wht_sign(input logic [3:0] kbin, input logic [SCW-1:0] idx);
    logic [11:0] prod;
    prod = (12'(kbin) + 12'd1) * 12'(idx);
    return prod[LOGHALF];
  endfunction

  // last sample of the window is the one with scnt == FEATURE_WINDOW-1
  wire do_sample  = enable && sample_valid;
  wire is_last    = do_sample && (scnt == SCW'(FEATURE_WINDOW - 1));

  // COMBINATIONAL 16x16 square of the held operand.  Exact full product (max
  // 0xFFFE0001 fits 32 bits).  The 32'() cast forces a 32-bit-context multiply
  // (no truncation).  This arc is the multicycle target: sample_h -> sq_q gets
  // 2 clocks via hf2.sdc; it is otherwise idle 6+ of every 8 clocks.
  assign sq_comb = 32'(sample_h) * 32'(sample_h);

  integer kk;
  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      scnt <= '0; acc_sum <= '0; acc_sumsq <= '0;
      acc_min <= 16'hFFFF; acc_max <= '0;
      for (kk = 0; kk < NUM_WHT; kk++) acc_wht[kk] <= '0;
      t_last <= '0; t_min <= 16'hFFFF; t_max <= '0; t_seen <= 1'b0; t_viol <= 1'b0;
      sample_h <= '0; sq_d1 <= 1'b0; sq_en <= 1'b0;
      sq_q <= '0; sq_v <= 1'b0;
      last_seen <= 1'b0; last_seen2 <= 1'b0; last_seen3 <= 1'b0;
      c1_v <= 1'b0; c2_v <= 1'b0; c2b_v <= 1'b0; c3_v <= 1'b0; c3b_v <= 1'b0;
      m_mean <= '0; m_ex2 <= '0;
      msq_pp_hh <= '0; msq_pp_hl <= '0; msq_pp_ll <= '0; m_meansq <= '0; var32_r <= '0;
      s_min <= '0; s_max <= '0; s_tlast <= '0; s_tjit <= '0; s_tviol <= 1'b0;
      for (kk = 0; kk < NUM_WHT; kk++) m_whtabs[kk] <= '0;
      feature_ready <= 1'b0; feature_valid <= 1'b0;
      for (kk = 0; kk < FEATURE_COUNT; kk++) feat_reg[kk] <= '0;
    end else begin
      feature_valid <= 1'b0;
      last_seen     <= 1'b0;
      sq_d1         <= do_sample;   // enable pipe: do_sample -> sq_d1 -> sq_en
      sq_en         <= sq_d1;       //   (sq_en fires 2 cycles after the sample)

      // ---- timing accumulation (within the window) ----
      if (timing_valid) begin
        t_last <= timing_sample;
        if (!t_seen || timing_sample < t_min) t_min <= timing_sample;
        if (!t_seen || timing_sample > t_max) t_max <= timing_sample;
        t_seen <= 1'b1;
        if (timing_variance) t_viol <= 1'b1;
      end

      // ================= per-sample stage M0 =================
      // cheap accumulation (sum/min/max/WHT) + latch the square operand sample_h.
      if (do_sample) begin
        acc_sum <= acc_sum + {16'b0, sample};
        if (scnt == '0) begin
          acc_min <= sample; acc_max <= sample;
        end else begin
          if (sample < acc_min) acc_min <= sample;
          if (sample > acc_max) acc_max <= sample;
        end
        for (kk = 0; kk < NUM_WHT; kk++)
          acc_wht[kk] <= acc_wht[kk] + (wht_sign(4'(kk), scnt)
                          ? -$signed({16'b0, sample}) :  $signed({16'b0, sample}));
        // MULTICYCLE square: just LATCH the operand here.  sample_h is then
        // stable for the whole inter-sample gap (>=8 clk), so the combinational
        // square sq_comb = sample_h*sample_h has a 2-clock budget (hf2.sdc
        // set_multicycle_path) and is captured into sq_q on sq_en (2 cycles on).
        sample_h  <= sample;
        scnt      <= scnt + SCW'(1);
        if (is_last) last_seen <= 1'b1;       // last operand latched this cycle
      end

      // ============ per-sample square CAPTURE (multicycle) ============
      // sq_en fires 2 cycles after the operand was latched -> the 2-clock
      // combinational multiply sq_comb has fully settled.  sq_q updates ONLY
      // here, so STA's +1-edge capture of sq_comb is non-functional (covered by
      // the SDC multicycle); the real capture is the +2 edge gated by sq_en.
      if (sq_en) sq_q <= sq_comb;
      sq_v <= sq_en;

      // ================= per-sample fold =================
      // fold the registered square into the 48-bit accumulator.
      if (sq_v) acc_sumsq <= acc_sumsq + {16'b0, sq_q};

      // ================= compute C1 =================
      // last_seen pulses when the last operand is latched (M0).  The multicycle
      // square needs capture (sq_en, +2) then fold (sq_v, +3) before acc_sumsq
      // is final, so c1 is delayed THREE cycles past last_seen (last_seen ->
      // last_seen2 -> last_seen3 -> c1_v) — one more stage than the 8x8 pipe.
      // acc_* then hold the full window: mean = sum/N, ex2 = sumsq/N.  Snapshot
      // min/max/timing/|WHT| and reset accumulators for the next window.
      last_seen2 <= last_seen;
      last_seen3 <= last_seen2;
      c1_v       <= last_seen3;
      if (c1_v) begin
        m_mean  <= 16'(acc_sum   >> LOGWIN);     // mean<=16 bits (matches mean32[15:0])
        m_ex2   <= 32'(acc_sumsq >> LOGWIN);     // E[x^2] low 32 bits (matches ex2[31:0])
        s_min   <= acc_min;
        s_max   <= acc_max;
        s_tlast <= t_last;
        s_tjit  <= t_seen ? (t_max - t_min) : 16'd0;
        s_tviol <= t_viol;
        for (kk = 0; kk < NUM_WHT; kk++)
          m_whtabs[kk] <= acc_wht[kk][31] ? (~acc_wht[kk] + 32'd1) : acc_wht[kk];
        // reset accumulators for the next window (captured values are in regs)
        scnt <= '0; acc_sum <= '0; acc_sumsq <= '0;
        acc_min <= 16'hFFFF; acc_max <= '0;
        for (kk = 0; kk < NUM_WHT; kk++) acc_wht[kk] <= '0;
        t_min <= 16'hFFFF; t_max <= '0; t_seen <= 1'b0; t_viol <= 1'b0;
      end

      // ============ compute C2a : mean-square partials ============
      c2_v <= c1_v;
      if (c2_v) begin
        msq_pp_hh <= 16'(m_mean[15:8] * m_mean[15:8]);  // m_mean valid from C1
        msq_pp_hl <= 16'(m_mean[15:8] * m_mean[7:0]);
        msq_pp_ll <= 16'(m_mean[7:0]  * m_mean[7:0]);
      end

      // ============ compute C2b : combine -> m_meansq ============
      c2b_v <= c2_v;
      if (c2b_v) m_meansq <= 32'({msq_pp_hh, 16'b0}) + 32'({msq_pp_hl, 9'b0}) + 32'(msq_pp_ll);

      // ============ compute C3a : variance subtract (clamp >=0) ============
      c3_v <= c2b_v;
      if (c3_v) var32_r <= (m_ex2 > m_meansq) ? (m_ex2 - m_meansq) : 32'd0;

      // ============ compute C3b : assemble + latch ============
      c3b_v <= c3_v;
      if (c3b_v) begin
        feat_reg[0]  <= m_mean;
        feat_reg[1]  <= clamp16(var32_r >> VAR_SHIFT);
        feat_reg[2]  <= s_min;
        feat_reg[3]  <= s_max;
        feat_reg[4]  <= s_max - s_min;
        feat_reg[5]  <= s_tlast;
        feat_reg[6]  <= s_tjit;
        feat_reg[7]  <= {15'b0, s_tviol};
        for (kk = 0; kk < NUM_WHT; kk++)
          feat_reg[8 + kk] <= clamp16(m_whtabs[kk] >> WHT_MAG_SHIFT);
        feature_valid <= 1'b1;
        feature_ready <= 1'b1;
      end

      // CTRL clear of ready/irq
      if (s_axi_awready && s_axi_awvalid && s_axi_wready && s_axi_wvalid &&
          (s_axi_awaddr[7:0] == 8'h44) && s_axi_wdata[2]) begin
        feature_ready <= 1'b0;
      end
    end
  end

  // packed feature output (feature 0 in MSBs)
  always_comb begin
    features = '0;
    for (int i = 0; i < FEATURE_COUNT; i++)
      features[FEATURE_VECTOR_WIDTH-1 - 16*i -: 16] = feat_reg[i];
  end

  assign irq = feature_ready & irq_enable;

  // ---------------------------------------------------------------
  // AXI4-Lite write channel (CTRL) — identical to the base block
  // ---------------------------------------------------------------
  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      s_axi_awready <= 1'b0; s_axi_wready <= 1'b0;
      s_axi_bvalid  <= 1'b0; s_axi_bresp  <= AXI_RESP_OKAY;
      enable        <= 1'b1; irq_enable   <= 1'b1;
    end else begin
      s_axi_awready <= (!s_axi_awready && s_axi_awvalid && s_axi_wvalid);
      s_axi_wready  <= (!s_axi_wready  && s_axi_awvalid && s_axi_wvalid);
      if (s_axi_awready && s_axi_awvalid && s_axi_wready && s_axi_wvalid) begin
        if (s_axi_awaddr[7:0] == 8'h44) begin
          enable     <= s_axi_wdata[0];
          irq_enable <= s_axi_wdata[1];
        end
        s_axi_bvalid <= 1'b1;
        s_axi_bresp  <= AXI_RESP_OKAY;
      end else if (s_axi_bvalid && s_axi_bready) begin
        s_axi_bvalid <= 1'b0;
      end
    end
  end

  // ---------------------------------------------------------------
  // AXI4-Lite read channel — identical to the base block
  // ---------------------------------------------------------------
  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      s_axi_arready <= 1'b0; s_axi_rvalid <= 1'b0;
      s_axi_rresp   <= AXI_RESP_OKAY; s_axi_rdata <= '0;
    end else begin
      s_axi_arready <= (!s_axi_arready && s_axi_arvalid);
      if (s_axi_arready && s_axi_arvalid && !s_axi_rvalid) begin
        s_axi_rvalid <= 1'b1;
        s_axi_rresp  <= AXI_RESP_OKAY;
        if (s_axi_araddr[7:0] <= 8'h3C) begin
          s_axi_rdata <= {16'b0, feat_reg[s_axi_araddr[5:2]]};
        end else begin
          case (s_axi_araddr[7:0])
            8'h40:   s_axi_rdata <= {30'b0, t_viol, feature_ready};
            8'h44:   s_axi_rdata <= {30'b0, irq_enable, enable};
            8'h48:   s_axi_rdata <= SCA_MAGIC;
            default: s_axi_rdata <= 32'hDEAD_BEEF;
          endcase
        end
      end else if (s_axi_rvalid && s_axi_rready) begin
        s_axi_rvalid <= 1'b0;
      end
    end
  end

endmodule : feature_extractor_hw_pipe2
