// =====================================================================
// sca_monitor_hf2.sv — DEEP-PIPELINED variant of the SCA Monitor top
// (100 MHz target on SKY130).
//
// Identical structure and port list to sca_monitor.sv / sca_monitor_hf.sv,
// but instantiates the DEEP-pipelined feature extractor
// (feature_extractor_hw_pipe2), which splits each single-cycle 16x16 multiply
// (sample*sample and mean*mean) into registered 16x8-partial sub-stages so the
// block targets 100 MHz (the 50 MHz sca_monitor_hf has the 16x16 multiplies in
// one cycle).  Feature VALUES are bit-identical to sca_monitor / sca_monitor_hf;
// only feature_valid is a few more cycles later.  Used ONLY for the Phase V10
// 100 MHz tape-out attempt; the verified 50 MHz sca_monitor_hf GDSII and the
// 37 MHz base sca_monitor are untouched.
// =====================================================================
`timescale 1ns/1ps
`include "security_pkg.sv"

module sca_monitor_hf2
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

  feature_extractor_hw_pipe2 #(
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

endmodule : sca_monitor_hf2
