// =====================================================================
// trng_ring_osc.sv — Ring-Oscillator True Random Number Generator.
//
// PIPELINE:
//   raw entropy bit -> von Neumann debiaser -> 32-bit shift assembler ->
//   AXI4-Lite-readable RANDOM word (+ a streaming debiased-bit output for
//   verification).
//
// ENTROPY SOURCE (structure faithful; see ro_puf header for methodology):
//   * SIM_MODE=1 (default, Verilator): the raw bit is the XOR of three
//     maximal-length LFSRs of coprime length (31/29/23). This MODELS the
//     XOR-combined jitter of several free-running ring oscillators and yields
//     a balanced, well-distributed bit stream that the debiaser/assembler can
//     be verified against. It is a SEEDED MODEL, not a cryptographic RNG.
//   * SIM_MODE=0 (FPGA synthesis): the raw bit is the sampled XOR of N real
//     ring oscillators; metastability/jitter provides true entropy.
//   Von Neumann debiasing (01->0, 10->1, 00/11->discard) removes first-order
//   bias in both modes.
// =====================================================================
`timescale 1ns/1ps
`include "security_pkg.sv"

module trng_ring_osc
  import security_pkg::*;
#(
  parameter bit          SIM_MODE = 1'b1,
  parameter int unsigned N_RO     = 8,             // real ring oscillators (FPGA)
  parameter logic [30:0] SEED0    = 31'h7A5_3C1F,
  parameter logic [28:0] SEED1    = 29'h1F2_E3D4,
  parameter logic [22:0] SEED2    = 23'h4B_27A9,
  parameter logic [17:0] SEED3    = 18'h2_5C7B
) (
  input  logic                        clk,
  input  logic                        rst_n,

  // streaming debiased entropy (for verification / internal use)
  output logic                        rand_bit,
  output logic                        rand_valid,

  // ---- AXI4-Lite slave: RANDOM word readout ----
  input  logic [AXI_ADDR_WIDTH-1:0]   s_axi_awaddr,
  input  logic                        s_axi_awvalid,
  output logic                        s_axi_awready,
  input  logic [AXI_DATA_WIDTH-1:0]   s_axi_wdata,
  input  logic [AXI_STRB_WIDTH-1:0]   s_axi_wstrb,
  input  logic                        s_axi_wvalid,
  output logic                        s_axi_wready,
  output logic [1:0]                  s_axi_bresp,
  output logic                        s_axi_bvalid,
  input  logic                        s_axi_bready,
  input  logic [AXI_ADDR_WIDTH-1:0]   s_axi_araddr,
  input  logic                        s_axi_arvalid,
  output logic                        s_axi_arready,
  output logic [AXI_DATA_WIDTH-1:0]   s_axi_rdata,
  output logic [1:0]                  s_axi_rresp,
  output logic                        s_axi_rvalid,
  input  logic                        s_axi_rready
);

  // Register map (base BASE_TRNG)
  localparam logic [7:0] REG_RANDOM = 8'h00;  // RO: latest 32-bit random word
  localparam logic [7:0] REG_STATUS = 8'h04;  // RO: bit0=word_valid
  localparam logic [7:0] REG_CTRL   = 8'h08;  // RW: bit0=enable (default 1)

  logic enable;
  logic raw_a, raw_b;   // two INDEPENDENT raw entropy streams

  // ---------------------------------------------------------------
  // Raw entropy source — two disjoint streams so the von Neumann pair is
  // independent (the precondition for unbiased VN output).
  // ---------------------------------------------------------------
  generate
    if (SIM_MODE) begin : g_sim_entropy
      // Four maximal-length Fibonacci LFSRs of coprime length (never reach 0
      // from a non-zero seed). Primitive polynomials:
      //   31: x^31+x^28+1  29: x^29+x^27+1  23: x^23+x^18+1  18: x^18+x^11+1
      logic [30:0] lfsr0; logic [28:0] lfsr1; logic [22:0] lfsr2; logic [17:0] lfsr3;
      always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
          lfsr0 <= SEED0; lfsr1 <= SEED1; lfsr2 <= SEED2; lfsr3 <= SEED3;
        end else if (enable) begin
          lfsr0 <= {lfsr0[29:0], lfsr0[30] ^ lfsr0[27]};
          lfsr1 <= {lfsr1[27:0], lfsr1[28] ^ lfsr1[26]};
          lfsr2 <= {lfsr2[21:0], lfsr2[22] ^ lfsr2[17]};
          lfsr3 <= {lfsr3[16:0], lfsr3[17] ^ lfsr3[10]};
        end
      end
      assign raw_a = lfsr0[0] ^ lfsr1[0];   // stream A (LFSRs 0,1)
      assign raw_b = lfsr2[0] ^ lfsr3[0];   // stream B (LFSRs 2,3) — disjoint
    end else begin : g_fpga_entropy
`ifndef VERILATOR
      // Two independent ring-oscillator banks feed the two streams.
      wire [N_RO-1:0] ro_out;
      for (genvar i = 0; i < N_RO; i++) begin : g_ro
        (* keep = "true", ALLOW_COMBINATORIAL_LOOPS = "true" *)
        logic [2:0] ring;
        assign ring[0] = enable & ~ring[2];
        assign ring[1] = ~ring[0];
        assign ring[2] = ~ring[1];
        assign ro_out[i] = ring[2];
      end
      logic a_meta, a_sync, b_meta, b_sync;
      always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin a_meta<=1'b0; a_sync<=1'b0; b_meta<=1'b0; b_sync<=1'b0; end
        else begin
          a_meta <= ^ro_out[N_RO/2-1:0];     a_sync <= a_meta;
          b_meta <= ^ro_out[N_RO-1:N_RO/2];  b_sync <= b_meta;
        end
      end
      assign raw_a = a_sync;
      assign raw_b = b_sync;
`else
      assign raw_a = 1'b0;  // unreachable in sim (SIM_MODE forces g_sim_entropy)
      assign raw_b = 1'b0;
`endif
    end
  endgenerate

  // ---------------------------------------------------------------
  // Parallel von Neumann debiaser: each cycle compare the two independent
  // streams; emit a bit only when they differ (01->0, 10->1).
  // ---------------------------------------------------------------
  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      rand_bit <= 1'b0; rand_valid <= 1'b0;
    end else begin
      rand_valid <= 1'b0;
      if (enable && (raw_a != raw_b)) begin
        rand_bit   <= raw_a;
        rand_valid <= 1'b1;
      end
    end
  end

  // ---------------------------------------------------------------
  // 32-bit assembler
  // ---------------------------------------------------------------
  logic [AXI_DATA_WIDTH-1:0] sreg, random_word;
  logic [5:0]                bitcnt;
  logic                      word_valid;
  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      sreg <= '0; bitcnt <= '0; random_word <= '0; word_valid <= 1'b0;
    end else begin
      if (rand_valid) begin
        sreg <= {sreg[AXI_DATA_WIDTH-2:0], rand_bit};
        if (bitcnt == 6'd31) begin
          random_word <= {sreg[AXI_DATA_WIDTH-2:0], rand_bit};
          word_valid  <= 1'b1;
          bitcnt      <= '0;
        end else begin
          bitcnt <= bitcnt + 1'b1;
        end
      end
      // reading RANDOM consumes the freshness flag
      if (s_axi_arready && s_axi_arvalid && (s_axi_araddr[7:0] == REG_RANDOM))
        word_valid <= 1'b0;
    end
  end

  // ---------------------------------------------------------------
  // AXI4-Lite write channel (CTRL.enable)
  // ---------------------------------------------------------------
  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      s_axi_awready <= 1'b0; s_axi_wready <= 1'b0;
      s_axi_bvalid  <= 1'b0; s_axi_bresp  <= AXI_RESP_OKAY;
      enable        <= 1'b1;             // running by default
    end else begin
      s_axi_awready <= (!s_axi_awready && s_axi_awvalid && s_axi_wvalid);
      s_axi_wready  <= (!s_axi_wready  && s_axi_awvalid && s_axi_wvalid);
      if (s_axi_awready && s_axi_awvalid && s_axi_wready && s_axi_wvalid) begin
        if (s_axi_awaddr[7:0] == REG_CTRL) enable <= s_axi_wdata[0];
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
        case (s_axi_araddr[7:0])
          REG_RANDOM: s_axi_rdata <= random_word;
          REG_STATUS: s_axi_rdata <= {31'b0, word_valid};
          REG_CTRL:   s_axi_rdata <= {31'b0, enable};
          default:    s_axi_rdata <= 32'hDEAD_BEEF;
        endcase
      end else if (s_axi_rvalid && s_axi_rready) begin
        s_axi_rvalid <= 1'b0;
      end
    end
  end

endmodule : trng_ring_osc
