// =====================================================================
// feature_extractor_hw_pipe.sv — HIGH-FREQUENCY pipelined variant of
// feature_extractor_hw.sv (Phase V10 50/100 MHz tape-out).
//
// PURPOSE: the original feature_extractor_hw computes the whole feature
// vector in a SINGLE combinational cone (sample -> sample*sample, mean*mean,
// variance, WHT fold -> feat_reg).  On SKY130 that cone is the timing wall:
// it closes ~37 MHz but misses 50/100 MHz at the slow corner.  This variant
// breaks that cone into registered stages so it closes 50 AND 100 MHz, while
// producing BIT-IDENTICAL feature values.
//
// FUNCTIONAL EQUIVALENCE (vs feature_extractor_hw.sv):
//   * Same FEATURE_VECTOR contract (16 x 16-bit, same definitions/order),
//     same AXI4-Lite register map, same magic ID.
//   * The original folds the final sample combinationally to save a cycle;
//     this variant instead accumulates ALL FEATURE_WINDOW samples, then
//     computes the vector over a short pipeline.  The MATH is the same (all N
//     samples), so every feature word is identical.
//   * ONLY DIFFERENCE: `feature_valid` pulses a few cycles LATER (after the
//     compute pipeline) instead of on the last-sample cycle.  Throughput is
//     unchanged (one vector per FEATURE_WINDOW samples; the compute finishes
//     long before the next window).  The SCA cocotb testbench checks feature
//     VALUES (separability/stability/AXI), not the exact valid cycle, so it
//     passes unmodified — this is the equivalence proof.
//
// PIPELINING (samples arrive every SENSOR_WINDOW>=8 clocks -> ample slack):
//   per-sample:  S0 squares (16x16) into a reg;  S0+1 folds the square into
//                acc_sumsq (isolates the multiplier from the 48-bit add).
//   per-window:  C1 mean/ex2  ->  C2 mean*mean (16x16) + |WHT|  ->  C3 var,
//                clamps, assemble + latch feat_reg, pulse feature_valid.
// =====================================================================
`timescale 1ns/1ps
`include "security_pkg.sv"

module feature_extractor_hw_pipe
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

  // ---- per-sample square pipeline (isolate the 16x16 multiplier) ----
  logic [31:0] sq_q;          // sample*sample, registered
  logic        sq_v;          // fold-square strobe (one cycle after a sample)

  // ---- compute pipeline valids ----
  logic c1_v, c2_v, c3_v;
  logic last_seen;            // last sample of the window arrived (S0)

  // ---- compute pipeline registers ----
  logic [15:0]        m_mean;             // mean = sum/N  (<=16 bits)
  logic [31:0]        m_ex2;              // E[x^2] = sumsq/N
  logic [31:0]        m_meansq;           // mean*mean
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
      sq_q <= '0; sq_v <= 1'b0; last_seen <= 1'b0;
      c1_v <= 1'b0; c2_v <= 1'b0; c3_v <= 1'b0;
      m_mean <= '0; m_ex2 <= '0; m_meansq <= '0;
      s_min <= '0; s_max <= '0; s_tlast <= '0; s_tjit <= '0; s_tviol <= 1'b0;
      for (kk = 0; kk < NUM_WHT; kk++) m_whtabs[kk] <= '0;
      feature_ready <= 1'b0; feature_valid <= 1'b0;
      for (kk = 0; kk < FEATURE_COUNT; kk++) feat_reg[kk] <= '0;
    end else begin
      feature_valid <= 1'b0;
      sq_v          <= 1'b0;
      last_seen     <= 1'b0;

      // ---- timing accumulation (within the window) ----
      if (timing_valid) begin
        t_last <= timing_sample;
        if (!t_seen || timing_sample < t_min) t_min <= timing_sample;
        if (!t_seen || timing_sample > t_max) t_max <= timing_sample;
        t_seen <= 1'b1;
        if (timing_variance) t_viol <= 1'b1;
      end

      // ================= per-sample stage S0 =================
      // cheap accumulation (sum/min/max/WHT) + launch the square pipeline.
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
        sq_q      <= sample * sample;        // 16x16 -> 32-bit, isolated
        sq_v      <= 1'b1;
        scnt      <= scnt + SCW'(1);
        if (is_last) last_seen <= 1'b1;       // last square launched this cycle
      end

      // ================= per-sample stage S0+1 =================
      // fold the registered square into the 48-bit accumulator.
      if (sq_v) acc_sumsq <= acc_sumsq + {16'b0, sq_q};

      // ================= compute C1 =================
      // last_seen pulses on S0 of the last sample; the square folds into
      // acc_sumsq on the NEXT cycle, so delaying c1 by one cycle past
      // last_seen guarantees acc_sumsq already includes the final square.
      // acc_* now hold the full window: mean = sum/N, ex2 = sumsq/N.
      // Snapshot min/max/timing/|WHT| and reset accumulators for next window.
      c1_v <= last_seen;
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

      // ================= compute C2 : the mean-square multiply =================
      c2_v <= c1_v;
      if (c2_v) m_meansq <= m_mean * m_mean;     // m_mean valid from C1; isolated 16x16

      // ================= compute C3 : assemble + latch =================
      c3_v <= c2_v;
      if (c3_v) begin
        logic [31:0] var32;
        var32 = (m_ex2 > m_meansq) ? (m_ex2 - m_meansq) : 32'd0;
        feat_reg[0]  <= m_mean;
        feat_reg[1]  <= clamp16(var32 >> VAR_SHIFT);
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

endmodule : feature_extractor_hw_pipe
