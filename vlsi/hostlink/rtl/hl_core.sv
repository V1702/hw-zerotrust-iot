// hl_core.sv — bridge + test register bank. This is both the cocotb DUT and the
// body of the board top; a consumer project instantiates hl_bridge alone and hangs
// its own AXI4-Lite slaves off it.

module hl_core #(
    parameter int CLK_HZ     = 100_000_000,
    parameter int BAUD       = 12_000_000,
    parameter int FIFO_DEPTH = 16,
    parameter int RAM_WORDS  = 4096,
    parameter int BUILD_ID   = 0
) (
    input  logic clk,
    input  logic rst,
    input  logic rxd,
    output logic txd,
    output logic act_rx,
    output logic act_err,
    input  logic [31:0] ext0,
    input  logic [31:0] ext1
);
    logic [31:0] awaddr, wdata, araddr, rdata;
    logic [3:0]  wstrb;
    logic [1:0]  bresp, rresp;
    logic awvalid, awready, wvalid, wready, bvalid, bready;
    logic arvalid, arready, rvalid, rready;
    logic [31:0] crc_e, frm_e, ovf, ok, dup;

    hl_bridge #(.CLK_HZ(CLK_HZ), .BAUD(BAUD), .FIFO_DEPTH(FIFO_DEPTH)) u_bridge (
        .clk, .rst, .rxd, .txd,
        .m_awaddr(awaddr), .m_awvalid(awvalid), .m_awready(awready),
        .m_wdata(wdata), .m_wstrb(wstrb), .m_wvalid(wvalid), .m_wready(wready),
        .m_bresp(bresp), .m_bvalid(bvalid), .m_bready(bready),
        .m_araddr(araddr), .m_arvalid(arvalid), .m_arready(arready),
        .m_rdata(rdata), .m_rresp(rresp), .m_rvalid(rvalid), .m_rready(rready),
        .st_crc_err(crc_e), .st_frame_err(frm_e), .st_fifo_ovf(ovf), .st_cmd_ok(ok), .st_dup_hits(dup),
        .act_rx, .act_err);

    hl_axil_regbank #(.CLK_HZ(CLK_HZ), .BAUD(BAUD), .RAM_WORDS(RAM_WORDS), .BUILD_ID(BUILD_ID)) u_regs (
        .clk, .rst,
        .s_awaddr(awaddr), .s_awvalid(awvalid), .s_awready(awready),
        .s_wdata(wdata), .s_wstrb(wstrb), .s_wvalid(wvalid), .s_wready(wready),
        .s_bresp(bresp), .s_bvalid(bvalid), .s_bready(bready),
        .s_araddr(araddr), .s_arvalid(arvalid), .s_arready(arready),
        .s_rdata(rdata), .s_rresp(rresp), .s_rvalid(rvalid), .s_rready(rready),
        .st_crc_err(crc_e), .st_frame_err(frm_e), .st_fifo_ovf(ovf), .st_cmd_ok(ok),
        .st_dup_hits(dup), .ext0, .ext1);
endmodule
