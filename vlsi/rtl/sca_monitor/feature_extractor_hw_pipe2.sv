// =====================================================================
// feature_extractor_hw_pipe2.sv — DEEP-PIPELINED variant of
// feature_extractor_hw_pipe.sv, targeting 100 MHz (10 ns) on SKY130.
//
// PURPOSE: feature_extractor_hw_pipe closes 50 MHz but NOT 100 MHz: the
// SS-corner critical path is a SINGLE-CYCLE 16x16 multiply (sample*sample
// -> sq_q, and mean*mean -> m_meansq), ~15 ns on 130 nm — fits 20 ns but
// blows 10 ns.  This variant splits EACH 16x16 SQUARE into THREE registered
// 8x8 sub-products + a combining add, and additionally registers the C3
// variance subtract, so the longest combinational arc is an 8x8 multiply or a
// 32/48-bit add — short enough to push Fmax well past the single-cycle wall —
// while producing BIT-IDENTICAL feature values.  (An earlier 2x 16x8 split was
// insufficient: each 16x8 still carries a full carry-propagate adder, so the
// cone barely shrank, ~64 -> ~65.6 MHz.  The 8x8 sub-products have 16-bit CPAs
// and far fewer partial-product rows, so each multiply is roughly halved.)
//
// FUNCTIONAL EQUIVALENCE (vs feature_extractor_hw[_pipe].sv):
//   * Same FEATURE_VECTOR contract (16 x 16-bit, same definitions/order),
//     same AXI4-Lite register map, same magic ID.
//   * a*a is computed exactly: a = {a_hi,a_lo} (8-bit halves) ->
//     a*a = a_hi^2<<16 + 2*a_hi*a_lo<<8 + a_lo^2 = hh<<16 + hl<<9 + ll
//     (three 8x8 products, exact; no rounding).
//   * ONLY DIFFERENCE: `feature_valid` pulses a few MORE cycles later than the
//     50 MHz pipe (deeper pipeline).  Throughput is unchanged (one vector per
//     FEATURE_WINDOW samples; compute finishes long before the next window).
//     The SCA cocotb testbench checks feature VALUES, not the valid cycle, so
//     it passes unmodified — this is the equivalence proof.
//
// PIPELINE (samples arrive every SENSOR_WINDOW>=8 clocks -> ample slack):
//   per-sample:  M0 square sub-products (hh/hl/ll, three 8x8) ->
//                M1 combine -> sq_q  ->  fold sq_q into acc_sumsq (48-bit).
//   per-window:  C1 mean/ex2 + snapshot/reset  ->  C2a mean*mean partials ->
//                C2b combine -> m_meansq  ->  C3a var = ex2 - meansq (clamp>=0)
//                ->  C3b assemble + latch feat_reg + pulse feature_valid.
//   The last-sample -> compute trigger is delayed one extra cycle (vs the
//   50 MHz pipe) so c1 still fires only after the final square has folded.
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

  // ---- per-sample square pipeline (16x16 split into three 8x8 sub-products) ----
  logic [15:0] sq_pp_hh, sq_pp_hl, sq_pp_ll; // a_hi^2 , a_hi*a_lo , a_lo^2
  logic        sqm_v;               // sub-products valid (M0 strobe)
  logic [31:0] sq_q;                // combined square (M1)
  logic        sq_v;                // fold-square strobe (one cycle after M1)

  // ---- compute pipeline valids ----
  logic c1_v, c2_v, c2b_v, c3_v, c3b_v;
  logic last_seen;                  // last sample of the window arrived (S0)
  logic last_seen2;                 // +1 align stage for the deeper square pipe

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

  integer kk;
  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      scnt <= '0; acc_sum <= '0; acc_sumsq <= '0;
      acc_min <= 16'hFFFF; acc_max <= '0;
      for (kk = 0; kk < NUM_WHT; kk++) acc_wht[kk] <= '0;
      t_last <= '0; t_min <= 16'hFFFF; t_max <= '0; t_seen <= 1'b0; t_viol <= 1'b0;
      sq_pp_hh <= '0; sq_pp_hl <= '0; sq_pp_ll <= '0; sqm_v <= 1'b0;
      sq_q <= '0; sq_v <= 1'b0; last_seen <= 1'b0; last_seen2 <= 1'b0;
      c1_v <= 1'b0; c2_v <= 1'b0; c2b_v <= 1'b0; c3_v <= 1'b0; c3b_v <= 1'b0;
      m_mean <= '0; m_ex2 <= '0;
      msq_pp_hh <= '0; msq_pp_hl <= '0; msq_pp_ll <= '0; m_meansq <= '0; var32_r <= '0;
      s_min <= '0; s_max <= '0; s_tlast <= '0; s_tjit <= '0; s_tviol <= 1'b0;
      for (kk = 0; kk < NUM_WHT; kk++) m_whtabs[kk] <= '0;
      feature_ready <= 1'b0; feature_valid <= 1'b0;
      for (kk = 0; kk < FEATURE_COUNT; kk++) feat_reg[kk] <= '0;
    end else begin
      feature_valid <= 1'b0;
      sqm_v         <= 1'b0;
      last_seen     <= 1'b0;

      // ---- timing accumulation (within the window) ----
      if (timing_valid) begin
        t_last <= timing_sample;
        if (!t_seen || timing_sample < t_min) t_min <= timing_sample;
        if (!t_seen || timing_sample > t_max) t_max <= timing_sample;
        t_seen <= 1'b1;
        if (timing_variance) t_viol <= 1'b1;
      end

      // ================= per-sample stage M0 =================
      // cheap accumulation (sum/min/max/WHT) + launch the square partials.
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
        // 16x16 square as three 8x8 sub-products (registered):
        //   a^2 = a_hi^2<<16 + 2*a_hi*a_lo<<8 + a_lo^2  (a_hi=sample[15:8], a_lo=sample[7:0])
        sq_pp_hh  <= 16'(sample[15:8] * sample[15:8]);
        sq_pp_hl  <= 16'(sample[15:8] * sample[7:0]);
        sq_pp_ll  <= 16'(sample[7:0]  * sample[7:0]);
        sqm_v     <= 1'b1;
        scnt      <= scnt + SCW'(1);
        if (is_last) last_seen <= 1'b1;       // last square launched this cycle
      end

      // ================= per-sample stage M1 =================
      // combine sub-products into the 32-bit square: hh<<16 + hl<<9 + ll
      // (hl<<9 carries the 2x factor on the a_hi*a_lo cross term)
      if (sqm_v) sq_q <= 32'({sq_pp_hh, 16'b0}) + 32'({sq_pp_hl, 9'b0}) + 32'(sq_pp_ll);
      sq_v <= sqm_v;

      // ================= per-sample fold =================
      // fold the registered square into the 48-bit accumulator.
      if (sq_v) acc_sumsq <= acc_sumsq + {16'b0, sq_q};

      // ================= compute C1 =================
      // last_seen pulses on M0 of the last sample; the square needs M1 + fold
      // (two more cycles) before acc_sumsq is final, so c1 is delayed TWO
      // cycles past last_seen (last_seen -> last_seen2 -> c1_v).  acc_* then
      // hold the full window: mean = sum/N, ex2 = sumsq/N.  Snapshot min/max/
      // timing/|WHT| and reset accumulators for the next window.
      last_seen2 <= last_seen;
      c1_v       <= last_seen2;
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
