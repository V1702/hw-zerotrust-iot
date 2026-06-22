// =====================================================================
// heartbeat.sv — smoke-test block for the Security SoC build flow.
//
// A saturating counter exposed through a minimal AXI4-Lite slave. Its sole
// purpose is to validate the Verilator + cocotb + Makefile pipeline END-TO-END
// before the real cryptographic RTL is written (Phase V2+).
//
// Counter behaviour: from reset it increments once per clock while CTRL.run
// (bit 0, default 1) is set, and SATURATES at TARGET (default 100). This makes
// the post-reset terminal value deterministic (==TARGET) regardless of when the
// AXI read transaction samples it — exactly what a flow smoke test needs.
//
// Register map (base BASE_HEARTBEAT):
//   0x00 COUNT (RO) : current counter value (saturates at TARGET)
//   0x04 CTRL  (RW) : bit0 = run enable (1 after reset)
//   0x08 ID    (RO) : HEARTBEAT_MAGIC
// =====================================================================
`timescale 1ns/1ps
`include "security_pkg.sv"

module heartbeat
  import security_pkg::*;
#(
  parameter int unsigned TARGET = 100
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
  input  logic                        s_axi_rready
);

  // ---------------------------------------------------------------
  // Saturating heartbeat counter
  // ---------------------------------------------------------------
  logic [AXI_DATA_WIDTH-1:0] count_q;
  logic [AXI_DATA_WIDTH-1:0] ctrl_q;   // bit0 = run
  wire                       run = ctrl_q[0];

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      count_q <= '0;
    end else if (run && (count_q < TARGET[AXI_DATA_WIDTH-1:0])) begin
      count_q <= count_q + 1'b1;
    end
  end

  // ---------------------------------------------------------------
  // AXI4-Lite write channel (Xilinx-style simple slave)
  // ---------------------------------------------------------------
  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      s_axi_awready <= 1'b0;
      s_axi_wready  <= 1'b0;
      s_axi_bvalid  <= 1'b0;
      s_axi_bresp   <= AXI_RESP_OKAY;
      ctrl_q        <= 32'h0000_0001;  // run enabled by default
    end else begin
      // accept address+data when both present and not mid-accept
      s_axi_awready <= (!s_axi_awready && s_axi_awvalid && s_axi_wvalid);
      s_axi_wready  <= (!s_axi_wready  && s_axi_awvalid && s_axi_wvalid);

      // perform the write on the accept cycle
      if (s_axi_awready && s_axi_awvalid && s_axi_wready && s_axi_wvalid) begin
        case (s_axi_awaddr[7:0])
          REG_HEARTBEAT_CTRL: ctrl_q <= s_axi_wdata;
          default: /* RO / unmapped */ ;
        endcase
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
      s_axi_arready <= 1'b0;
      s_axi_rvalid  <= 1'b0;
      s_axi_rresp   <= AXI_RESP_OKAY;
      s_axi_rdata   <= '0;
    end else begin
      s_axi_arready <= (!s_axi_arready && s_axi_arvalid);

      if (s_axi_arready && s_axi_arvalid && !s_axi_rvalid) begin
        s_axi_rvalid <= 1'b1;
        s_axi_rresp  <= AXI_RESP_OKAY;
        case (s_axi_araddr[7:0])
          REG_HEARTBEAT_COUNT: s_axi_rdata <= count_q;
          REG_HEARTBEAT_CTRL:  s_axi_rdata <= ctrl_q;
          REG_HEARTBEAT_ID:    s_axi_rdata <= HEARTBEAT_MAGIC;
          default:             s_axi_rdata <= 32'hDEAD_BEEF;
        endcase
      end else if (s_axi_rvalid && s_axi_rready) begin
        s_axi_rvalid <= 1'b0;
      end
    end
  end

endmodule : heartbeat
