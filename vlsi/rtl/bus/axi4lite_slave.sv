// =====================================================================
// axi4lite_slave.sv — top-level AXI4-Lite host interface for the Security
// SoC.  A single AXI4-Lite slave port presents a flat register map; the
// upper address bits select a per-block 4 KiB region (BASE_* in
// security_pkg) and the low byte selects a register within it.
//
//   addr[15:12]  region      block
//   ----------- ----------- -------------------------------------------
//     0x1        BASE_PUF    RO identity (response, enrolled status)
//     0x2        BASE_TRNG   RO entropy word
//     0x3        BASE_AES    RW key/plaintext, start; RO ciphertext/status
//     0x4        BASE_SHA    RW block, start; RO digest/status
//     0x5        BASE_CTRLFSM RO FSM status / key checksum; RW command
//     0x6        BASE_SCA    RO feature vector + attack status
//
// Side-channel safety note: the derived device key is NEVER mapped for
// readback — only a folded, non-invertible checksum is exposed so a host
// can confirm key load and (after a tamper) zeroization.
//
// Control writes (AES start, SHA start, FSM commands) are decoded into
// single-cycle pulses on the write-accept cycle.  An interrupt output is
// asserted on an SCA attack or an operation-done event.
// =====================================================================
`timescale 1ns/1ps
`include "security_pkg.sv"

module axi4lite_slave
  import security_pkg::*;
#(
  parameter int unsigned PUF_RESP_W = 64
) (
  input  logic                        clk,
  input  logic                        rst_n,

  // ---- AXI4-Lite slave ----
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
  input  logic                        s_axi_rready,

  // ---- interrupt ----
  output logic                        irq,             // SCA attack | op done

  // ---- PUF ----
  output logic                        puf_start_host,
  input  logic                        puf_done,
  input  logic                        puf_enrolled,
  input  logic [PUF_RESP_W-1:0]       puf_response,

  // ---- TRNG ----
  input  logic [TRNG_WIDTH-1:0]       trng_word,
  input  logic                        trng_valid,

  // ---- AES ----
  output logic [AES_KEY_WIDTH-1:0]    aes_key,
  output logic [AES_BLOCK_WIDTH-1:0]  aes_pt,
  output logic                        aes_start,
  input  logic                        aes_done,
  input  logic [AES_BLOCK_WIDTH-1:0]  aes_ct,

  // ---- SHA ----
  output logic [SHA_BLOCK_WIDTH-1:0]  sha_block,
  output logic                        sha_start,
  input  logic                        sha_done,
  input  logic [SHA_HASH_WIDTH-1:0]   sha_hash,

  // ---- Secure Control FSM ----
  input  logic [3:0]                  fsm_state,
  input  logic                        key_valid,
  input  logic                        key_zeroized,
  input  logic                        self_test_pass,
  input  logic                        alarm,
  input  logic                        countermeasure_enable,
  input  logic                        sca_attack,
  input  logic [AXI_DATA_WIDTH-1:0]   key_checksum,
  input  logic                        op_done_irq,
  output logic                        cmd_go_crypto,
  output logic                        cmd_go_monitor,
  output logic                        cmd_go_rotate,
  output logic                        cmd_tamper,
  output logic                        cmd_clear_alarm,

  // ---- SCA Monitor ----
  input  logic [FEATURE_VECTOR_WIDTH-1:0] sca_features,
  input  logic                            sca_feature_ready
);

  // region selectors (addr[15:12])
  localparam logic [3:0] R_PUF  = BASE_PUF    [15:12];
  localparam logic [3:0] R_TRNG = BASE_TRNG   [15:12];
  localparam logic [3:0] R_AES  = BASE_AES    [15:12];
  localparam logic [3:0] R_SHA  = BASE_SHA    [15:12];
  localparam logic [3:0] R_FSM  = BASE_CTRLFSM[15:12];
  localparam logic [3:0] R_SCA  = BASE_SCA    [15:12];

  // ---- writable register banks ----
  logic [31:0] aes_key_reg [8];
  logic [31:0] aes_pt_reg  [4];
  logic [31:0] sha_blk_reg [16];
  logic        irq_pending;

  // flatten key/plaintext/block (word j -> bits [32*j +: 32], word0 = LSBs)
  always_comb begin
    for (int j = 0; j < 8;  j++) aes_key[32*j +: 32]   = aes_key_reg[j];
    for (int j = 0; j < 4;  j++) aes_pt [32*j +: 32]   = aes_pt_reg[j];
    for (int j = 0; j < 16; j++) sha_block[32*j +: 32] = sha_blk_reg[j];
  end

  // ---- write-accept (single cycle), Xilinx-style dual ready ----
  wire wr_fire = s_axi_awready && s_axi_awvalid && s_axi_wready && s_axi_wvalid;
  wire [3:0] aw_region = s_axi_awaddr[15:12];
  wire [7:0] aw_off    = s_axi_awaddr[7:0];

  // command / start pulses — valid only on the write-accept cycle
  assign aes_start       = wr_fire && (aw_region == R_AES) && (aw_off == REG_AES_CTRL) && s_axi_wdata[0];
  assign sha_start       = wr_fire && (aw_region == R_SHA) && (aw_off == REG_SHA_CTRL) && s_axi_wdata[0];
  assign puf_start_host  = wr_fire && (aw_region == R_PUF) && (aw_off == REG_PUF_CTRL) && s_axi_wdata[0];
  assign cmd_go_crypto   = wr_fire && (aw_region == R_FSM) && (aw_off == REG_FSM_CTRL) && s_axi_wdata[0];
  assign cmd_go_monitor  = wr_fire && (aw_region == R_FSM) && (aw_off == REG_FSM_CTRL) && s_axi_wdata[1];
  assign cmd_go_rotate   = wr_fire && (aw_region == R_FSM) && (aw_off == REG_FSM_CTRL) && s_axi_wdata[2];
  assign cmd_tamper      = wr_fire && (aw_region == R_FSM) && (aw_off == REG_FSM_CTRL) && s_axi_wdata[3];
  assign cmd_clear_alarm = wr_fire && (aw_region == R_FSM) && (aw_off == REG_FSM_CTRL) && s_axi_wdata[4];

  // ---- write channel ----
  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      s_axi_awready <= 1'b0;
      s_axi_wready  <= 1'b0;
      s_axi_bvalid  <= 1'b0;
      s_axi_bresp   <= AXI_RESP_OKAY;
      for (int j = 0; j < 8;  j++) aes_key_reg[j] <= '0;
      for (int j = 0; j < 4;  j++) aes_pt_reg[j]  <= '0;
      for (int j = 0; j < 16; j++) sha_blk_reg[j] <= '0;
    end else begin
      s_axi_awready <= (!s_axi_awready && s_axi_awvalid && s_axi_wvalid);
      s_axi_wready  <= (!s_axi_wready  && s_axi_awvalid && s_axi_wvalid);

      if (wr_fire) begin
        unique case (aw_region)
          R_AES: begin
            if (aw_off <= REG_AES_KEY0 + 8'h1C)
              aes_key_reg[aw_off[4:2]] <= s_axi_wdata;
            else if (aw_off >= REG_AES_PT0 && aw_off <= REG_AES_PT0 + 8'h0C)
              aes_pt_reg[aw_off[3:2]] <= s_axi_wdata;
          end
          R_SHA: begin
            if (aw_off <= REG_SHA_BLOCK0 + 8'h3C)
              sha_blk_reg[aw_off[5:2]] <= s_axi_wdata;
          end
          R_FSM: ;  // command bits are decoded as pulses above (no stored state)
          default: ;
        endcase
        s_axi_bvalid <= 1'b1;
        s_axi_bresp  <= AXI_RESP_OKAY;
      end else if (s_axi_bvalid && s_axi_bready) begin
        s_axi_bvalid <= 1'b0;
      end
    end
  end

  // ---- interrupt latch ----
  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      irq_pending <= 1'b0;
    end else begin
      if (sca_attack || op_done_irq) irq_pending <= 1'b1;
      // cleared by a clear_alarm command pulse
      if (cmd_clear_alarm)           irq_pending <= 1'b0;
    end
  end
  assign irq = irq_pending;

  // ---- read channel ----
  wire [3:0] ar_region = s_axi_araddr[15:12];
  wire [7:0] ar_off    = s_axi_araddr[7:0];

  logic [31:0] rdata_n;
  always_comb begin
    rdata_n = 32'hDEAD_BEEF;
    unique case (ar_region)
      R_PUF: begin
        case (ar_off)
          REG_PUF_CTRL:   rdata_n = 32'd0;
          REG_PUF_STATUS: rdata_n = {30'b0, puf_enrolled, puf_done};
          REG_PUF_RESP0:  rdata_n = puf_response[31:0];
          REG_PUF_RESP1:  rdata_n = puf_response[63:32];
          REG_PUF_ID:     rdata_n = PUF_MAGIC;
          default:        rdata_n = 32'hDEAD_BEEF;
        endcase
      end
      R_TRNG: begin
        case (ar_off)
          REG_TRNG_RANDOM: rdata_n = trng_word;
          REG_TRNG_STATUS: rdata_n = {31'b0, trng_valid};
          REG_TRNG_ID:     rdata_n = TRNG_MAGIC;
          default:         rdata_n = 32'hDEAD_BEEF;
        endcase
      end
      R_AES: begin
        if (ar_off <= REG_AES_KEY0 + 8'h1C)
          rdata_n = aes_key_reg[ar_off[4:2]];
        else if (ar_off >= REG_AES_PT0 && ar_off <= REG_AES_PT0 + 8'h0C)
          rdata_n = aes_pt_reg[ar_off[3:2]];
        else if (ar_off >= REG_AES_CT0 && ar_off <= REG_AES_CT0 + 8'h0C)
          rdata_n = aes_ct[32*ar_off[3:2] +: 32];
        else case (ar_off)
          REG_AES_CTRL:   rdata_n = 32'd0;
          REG_AES_STATUS: rdata_n = {31'b0, aes_done};
          REG_AES_ID:     rdata_n = AES_MAGIC;
          default:        rdata_n = 32'hDEAD_BEEF;
        endcase
      end
      R_SHA: begin
        if (ar_off <= REG_SHA_BLOCK0 + 8'h3C)
          rdata_n = sha_blk_reg[ar_off[5:2]];
        else if (ar_off >= REG_SHA_HASH0 && ar_off <= REG_SHA_HASH0 + 8'h1C)
          rdata_n = sha_hash[32*((ar_off - REG_SHA_HASH0) >> 2) +: 32];
        else case (ar_off)
          REG_SHA_CTRL:   rdata_n = 32'd0;
          REG_SHA_STATUS: rdata_n = {31'b0, sha_done};
          REG_SHA_ID:     rdata_n = SHA_MAGIC;
          default:        rdata_n = 32'hDEAD_BEEF;
        endcase
      end
      R_FSM: begin
        case (ar_off)
          REG_FSM_STATUS: rdata_n = {21'b0, sca_attack, countermeasure_enable,
                                     alarm, puf_enrolled, self_test_pass,
                                     key_zeroized, key_valid, fsm_state};
          REG_FSM_CTRL:   rdata_n = {26'b0, irq_pending, 5'b0};
          REG_FSM_KEYSUM: rdata_n = key_checksum;
          REG_FSM_ID:     rdata_n = CTRLFSM_MAGIC;
          default:        rdata_n = 32'hDEAD_BEEF;
        endcase
      end
      R_SCA: begin
        if (ar_off <= REG_SCA_FEAT0 + 8'h3C)
          rdata_n = {16'b0, sca_features[FEATURE_VECTOR_WIDTH-1 - 16*ar_off[5:2] -: 16]};
        else case (ar_off)
          REG_SCA_STATUS: rdata_n = {30'b0, sca_attack, sca_feature_ready};
          REG_SCA_ID:     rdata_n = SCA_MAGIC;
          default:        rdata_n = 32'hDEAD_BEEF;
        endcase
      end
      default: rdata_n = 32'hDEAD_BEEF;
    endcase
  end

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      s_axi_arready <= 1'b0;
      s_axi_rvalid  <= 1'b0;
      s_axi_rresp   <= AXI_RESP_OKAY;
      s_axi_rdata   <= '0;
    end else begin
      s_axi_arready <= (!s_axi_arready && s_axi_arvalid);
      if (s_axi_arready && s_axi_arvalid && !s_axi_rvalid) begin
        s_axi_rvalid <= 1'b1;
        s_axi_rresp  <= AXI_RESP_OKAY;
        s_axi_rdata  <= rdata_n;
      end else if (s_axi_rvalid && s_axi_rready) begin
        s_axi_rvalid <= 1'b0;
      end
    end
  end

endmodule : axi4lite_slave
