// =====================================================================
// sca_monitor_hf.sv — HIGH-FREQUENCY variant of the SCA Monitor top.
//
// Identical structure and port list to sca_monitor.sv, but instantiates the
// PIPELINED feature extractor (feature_extractor_hw_pipe) so the block closes
// 50 and 100 MHz on SKY130 (the base sca_monitor closes ~37 MHz; the wall is
// the single-cycle feature-compute cone, broken into stages here).  Feature
// VALUES are bit-identical to sca_monitor; only feature_valid is a few cycles
// later.  Used ONLY for the Phase V10 50/100 MHz tape-out; the verified
// sca_monitor and its 37 MHz GDSII are untouched.
// =====================================================================
`timescale 1ns/1ps
`include "security_pkg.sv"

module sca_monitor_hf
  import security_pkg::*;
#(
  parameter bit          SIM_MODE       = 1'b1,
  parameter int unsigned SENSOR_WINDOW  = 8,
  parameter int unsigned FEATURE_WINDOW = 32
) (
  input  logic                            clk,
  input  logic                            rst_n,

  input  logic [15:0]                     sim_activity,
  input  logic                            op_start,
  input  logic                            op_done,

  output logic [FEATURE_VECTOR_WIDTH-1:0] features,
  output logic                            feature_valid,
  output logic                            irq,

  input  logic [AXI_ADDR_WIDTH-1:0]       s_axi_awaddr,
  input  logic                            s_axi_awvalid,
  output logic                            s_axi_awready,
  input  logic [AXI_DATA_WIDTH-1:0]       s_axi_wdata,
  input  logic [AXI_STRB_WIDTH-1:0]       s_axi_wstrb,
  input  logic                            s_axi_wvalid,
  output logic                            s_axi_wready,
  output logic [1:0]                      s_axi_bresp,
  output logic                            s_axi_bvalid,
  input  logic                            s_axi_bready,
  input  logic [AXI_ADDR_WIDTH-1:0]       s_axi_araddr,
  input  logic                            s_axi_arvalid,
  output logic                            s_axi_arready,
  output logic [AXI_DATA_WIDTH-1:0]       s_axi_rdata,
  output logic [1:0]                      s_axi_rresp,
  output logic                            s_axi_rvalid,
  input  logic                            s_axi_rready
);

  logic [15:0] pp_sample;
  logic        pp_valid;
  logic [15:0] t_sample;
  logic        t_valid;
  logic        t_var;

  power_proxy_sensor #(
    .SIM_MODE      (SIM_MODE),
    .SENSOR_WINDOW (SENSOR_WINDOW)
  ) u_power (
    .clk                (clk),
    .rst_n              (rst_n),
    .enable             (1'b1),
    .sim_activity       (sim_activity),
    .power_proxy_sample (pp_sample),
    .sample_valid       (pp_valid)
  );

  timing_counter u_timing (
    .clk             (clk),
    .rst_n           (rst_n),
    .enable          (1'b1),
    .op_start        (op_start),
    .op_done         (op_done),
    .timing_sample   (t_sample),
    .timing_valid    (t_valid),
    .timing_variance (t_var)
  );

  feature_extractor_hw_pipe #(
    .FEATURE_WINDOW (FEATURE_WINDOW)
  ) u_feat (
    .clk             (clk),
    .rst_n           (rst_n),
    .sample          (pp_sample),
    .sample_valid    (pp_valid),
    .timing_sample   (t_sample),
    .timing_valid    (t_valid),
    .timing_variance (t_var),
    .features        (features),
    .feature_valid   (feature_valid),
    .irq             (irq),
    .s_axi_awaddr    (s_axi_awaddr),
    .s_axi_awvalid   (s_axi_awvalid),
    .s_axi_awready   (s_axi_awready),
    .s_axi_wdata     (s_axi_wdata),
    .s_axi_wstrb     (s_axi_wstrb),
    .s_axi_wvalid    (s_axi_wvalid),
    .s_axi_wready    (s_axi_wready),
    .s_axi_bresp     (s_axi_bresp),
    .s_axi_bvalid    (s_axi_bvalid),
    .s_axi_bready    (s_axi_bready),
    .s_axi_araddr    (s_axi_araddr),
    .s_axi_arvalid   (s_axi_arvalid),
    .s_axi_arready   (s_axi_arready),
    .s_axi_rdata     (s_axi_rdata),
    .s_axi_rresp     (s_axi_rresp),
    .s_axi_rvalid    (s_axi_rvalid),
    .s_axi_rready    (s_axi_rready)
  );

endmodule : sca_monitor_hf
