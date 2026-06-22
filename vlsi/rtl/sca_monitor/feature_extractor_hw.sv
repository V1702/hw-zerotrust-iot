// =====================================================================
// feature_extractor_hw.sv — real-time, on-chip ML FEATURE EXTRACTOR.
//
// Consumes the power-proxy sample stream (and the timing monitor's output)
// and, once per FEATURE_WINDOW samples, emits a fixed FEATURE_COUNT x
// FEATURE_WIDTH (16 x 16-bit) feature vector for the AI inference engine.
// All arithmetic is integer / shift-and-add (no multiplier on the critical
// spectral path) so it is cheap enough to run continuously on-chip.
//
// =====================================================================
// FEATURE VECTOR FORMAT  (FEATURE_COUNT=16, FEATURE_WIDTH=16, unsigned Q16.0)
// =====================================================================
//   idx  name                 definition (over one window of N samples)
//   ---  -------------------  --------------------------------------------
//    0   power_mean           sum(x)/N
//    1   power_var            (sum(x^2)/N - mean^2) >> VAR_SHIFT      (clamped >=0)
//    2   power_min            min(x)
//    3   power_max            max(x)
//    4   power_range          max(x) - min(x)
//    5   timing_last          duration of last op in window (cycles)
//    6   timing_jitter        max_dur - min_dur over the window
//    7   timing_violation     {15'b0, constant-time-violation seen}
//    8   wht_bin1  ┐          |Walsh-Hadamard correlation of x with square
//    9   wht_bin2  │          wave of sequency k| >> WHT_MAG_SHIFT, for
//   10   wht_bin3  │          k = 1..8 (a multiplier-free spectral proxy;
//   11   wht_bin4  ├─ 8 bins  periodic switching — e.g. a DPA loop — lights
//   12   wht_bin5  │          up the matching sequency bin).
//   13   wht_bin6  │
//   14   wht_bin7  │
//   15   wht_bin8  ┘
//
// Packed output `features`: feature i occupies features[255 - 16*i -: 16]
// (feature 0 in the most-significant bits), matching the project byte-order
// convention.  Also exposed word-by-word over AXI4-Lite (base BASE_SCA):
//   0x00..0x3C : FEATURE[0..15]  (RO)
//   0x40       : STATUS  bit0=feature_ready, bit1=timing_violation
//   0x44       : CTRL    bit0=enable(def 1), bit1=irq_enable(def 1),
//                        write bit2=1 clears ready/irq
//   0x48       : ID      magic 0x5CA0_0001
// IRQ: `irq` = feature_ready & irq_enable, held until cleared via CTRL.
//
// AI-ENGINE CONSUMPTION (documented contract): the SW CNN-LSTM (main-plan
// Phase 6-7) was trained on 80/20/72-dim float feature blocks.  This HW
// vector is a compact 16-dim integer superset of the same SEMANTICS
// (statistical moments + spectral bins + timing stats).  Integration takes
// ONE of: (a) a thin SW adapter that scales these 16 Q16.0 features into the
// model's normalised input slots, or (b) retraining the model directly on
// the 16-dim HW feature set (recommended — removes the FFT/DWT SW cost).
// The ordering above is the canonical contract for either path.
// =====================================================================
`timescale 1ns/1ps
`include "security_pkg.sv"

module feature_extractor_hw
  import security_pkg::*;
#(
  parameter int unsigned FEATURE_WINDOW = 32,   // samples per feature vector (pow2)
  parameter int unsigned NUM_WHT        = 8,    // spectral-proxy bins
  parameter int unsigned VAR_SHIFT      = 12,   // variance quantisation shift
  parameter int unsigned WHT_MAG_SHIFT  = 4     // WHT magnitude quantisation shift
) (
  input  logic                              clk,
  input  logic                              rst_n,

  // ---- sample inputs ----
  input  logic [15:0]                       sample,          // power-proxy sample
  input  logic                              sample_valid,
  input  logic [15:0]                       timing_sample,
  input  logic                              timing_valid,
  input  logic                              timing_variance,

  // ---- feature outputs ----
  output logic [FEATURE_VECTOR_WIDTH-1:0]   features,        // 16 x 16-bit, packed
  output logic                              feature_valid,   // 1-cycle strobe
  output logic                              irq,             // ready & irq_enable

  // ---- AXI4-Lite slave ----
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

  localparam int unsigned SCW       = $clog2(FEATURE_WINDOW) + 1; // sample-index width
  localparam int unsigned LOGHALF   = $clog2(FEATURE_WINDOW / 2); // WHT square-wave shift
  localparam int unsigned LOGWIN    = $clog2(FEATURE_WINDOW);     // mean divide shift
  localparam logic [31:0] SCA_MAGIC = 32'h5CA0_0001;

  logic enable;
  logic irq_enable;

  // ---- streaming accumulators (one window) ----
  logic [SCW-1:0]  scnt;                 // sample index 0..FEATURE_WINDOW
  logic [31:0]     acc_sum;
  logic [47:0]     acc_sumsq;
  logic [15:0]     acc_min, acc_max;
  logic signed [31:0] acc_wht [NUM_WHT];
  // timing accumulators
  logic [15:0]     t_last, t_min, t_max;
  logic            t_seen, t_viol;

  // ---- latched feature registers + status ----
  logic [15:0] feat_reg [FEATURE_COUNT];
  logic        feature_ready;

  // saturate a 32-bit quantity to an unsigned 16-bit feature word
  function automatic logic [15:0] clamp16(input logic [31:0] v);
    return (v > 32'h0000_FFFF) ? 16'hFFFF : v[15:0];
  endfunction

  // Walsh/Hadamard sign for sample index `idx`, sequency bin `kbin` (0-based):
  // correlate with a square wave of (kbin+1) cycles over the window.
  function automatic logic wht_sign(input logic [3:0] kbin, input logic [SCW-1:0] idx);
    logic [11:0] prod;
    prod = (12'(kbin) + 12'd1) * 12'(idx);
    return prod[LOGHALF];                 // square wave: toggles every half-period
  endfunction

  // window completes the cycle we accept sample number FEATURE_WINDOW-1
  wire last_sample = sample_valid && enable && (scnt == SCW'(FEATURE_WINDOW - 1));

  // ---------------------------------------------------------------
  // Combinational feature computation from the SETTLED accumulators
  // (valid on the cycle `last_sample` is asserted — accumulators already
  //  include the final sample via the parallel update below is NOT used;
  //  instead we fold the final sample in here to avoid an extra cycle).
  // ---------------------------------------------------------------
  logic [31:0]        nsum;
  logic [47:0]        nsumsq;
  logic [15:0]        nmin, nmax;
  logic signed [31:0] nwht [NUM_WHT];
  logic [15:0]        nxt_feat [FEATURE_COUNT];

  always_comb begin
    // fold the final (current) sample into the running accumulators
    nsum   = acc_sum + {16'b0, sample};
    nsumsq = acc_sumsq + (48'(sample) * 48'(sample));
    nmin   = (sample < acc_min) ? sample : acc_min;
    nmax   = (sample > acc_max) ? sample : acc_max;
    for (int k = 0; k < NUM_WHT; k++)
      nwht[k] = acc_wht[k] + (wht_sign(4'(k), scnt) ? -$signed({16'b0, sample})
                                                    :  $signed({16'b0, sample}));

    // statistical features
    begin
      logic [31:0] mean32;
      logic [47:0] ex2;
      logic [31:0] meansq, var32;
      mean32 = nsum >> LOGWIN;                       // sum / N
      ex2    = nsumsq >> LOGWIN;                     // E[x^2]
      meansq = mean32 * mean32;
      var32  = (ex2[31:0] > meansq) ? (ex2[31:0] - meansq) : 32'd0;
      nxt_feat[0] = mean32[15:0];
      nxt_feat[1] = clamp16(var32 >> VAR_SHIFT);
      nxt_feat[2] = nmin;
      nxt_feat[3] = nmax;
      nxt_feat[4] = nmax - nmin;
    end

    // timing features
    nxt_feat[5] = t_last;
    nxt_feat[6] = t_seen ? (t_max - t_min) : 16'd0;
    nxt_feat[7] = {15'b0, t_viol | timing_variance};

    // spectral-proxy (Walsh-Hadamard) magnitude bins
    for (int k = 0; k < NUM_WHT; k++) begin
      logic [31:0] mag;
      mag = nwht[k][31] ? (~nwht[k] + 32'd1) : nwht[k];
      nxt_feat[8 + k] = clamp16(mag >> WHT_MAG_SHIFT);
    end
  end

  // ---------------------------------------------------------------
  // Accumulation + emit FSM
  // ---------------------------------------------------------------
  integer kk;
  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      scnt <= '0; acc_sum <= '0; acc_sumsq <= '0;
      acc_min <= 16'hFFFF; acc_max <= '0;
      for (kk = 0; kk < NUM_WHT; kk++) acc_wht[kk] <= '0;
      t_last <= '0; t_min <= 16'hFFFF; t_max <= '0; t_seen <= 1'b0; t_viol <= 1'b0;
      feature_ready <= 1'b0; feature_valid <= 1'b0;
      for (kk = 0; kk < FEATURE_COUNT; kk++) feat_reg[kk] <= '0;
    end else begin
      feature_valid <= 1'b0;

      // capture timing info as it arrives within the window
      if (timing_valid) begin
        t_last <= timing_sample;
        if (!t_seen || timing_sample < t_min) t_min <= timing_sample;
        if (!t_seen || timing_sample > t_max) t_max <= timing_sample;
        t_seen <= 1'b1;
        if (timing_variance) t_viol <= 1'b1;
      end

      if (enable && sample_valid) begin
        if (last_sample) begin
          // latch the freshly computed feature vector, pulse valid, raise irq
          for (kk = 0; kk < FEATURE_COUNT; kk++) feat_reg[kk] <= nxt_feat[kk];
          feature_valid <= 1'b1;
          feature_ready <= 1'b1;
          // clear accumulators for the next window
          scnt <= '0; acc_sum <= '0; acc_sumsq <= '0;
          acc_min <= 16'hFFFF; acc_max <= '0;
          for (kk = 0; kk < NUM_WHT; kk++) acc_wht[kk] <= '0;
          t_min <= 16'hFFFF; t_max <= '0; t_seen <= 1'b0; t_viol <= 1'b0;
        end else begin
          // accumulate this sample
          acc_sum   <= acc_sum + {16'b0, sample};
          acc_sumsq <= acc_sumsq + (48'(sample) * 48'(sample));
          if (scnt == '0) begin
            acc_min <= sample; acc_max <= sample;
          end else begin
            if (sample < acc_min) acc_min <= sample;
            if (sample > acc_max) acc_max <= sample;
          end
          for (kk = 0; kk < NUM_WHT; kk++)
            acc_wht[kk] <= acc_wht[kk] + (wht_sign(4'(kk), scnt) ? -$signed({16'b0, sample})
                                                                 :  $signed({16'b0, sample}));
          scnt <= scnt + SCW'(1);
        end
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
  // AXI4-Lite write channel (CTRL)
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
  // AXI4-Lite read channel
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

endmodule : feature_extractor_hw
