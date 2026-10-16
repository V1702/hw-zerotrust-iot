// r3_top.sv — Nexys A7-50T top for R3: host link (tag `hl`, 12 Mbaud, 100 MHz) -> AXI4-Lite
// -> axil_cdc_r3 -> r3_core (25 MHz, v84's divided clock through a BUFG).
//
// Address window: the bridge's AXI addresses are decoded by r3_core on their low 16 bits.
// LEDs: LD0 heartbeat | LD1 host rx | LD2 link error | LD3 ALARM/REVOKED (keys zeroized).
`timescale 1ns/1ps

module r3_top #(
    parameter int BAUD  = 12_000_000,
    parameter bit ENROL = 1'b0,
    parameter bit KEY_GUARD = 1'b1        // 0 = key-readback mutation control build ONLY
) (
    input  logic       clk_100m,
    input  logic       btn_rstn,
    input  logic       uart_txd_in,     // C4: host -> FPGA
    output logic       uart_rxd_out,    // D4: FPGA -> host
    output logic [3:0] led
);
    // ------------------------------------------------------------ 100 MHz: host link
    (* ASYNC_REG = "TRUE" *) logic [2:0] rst_sync = '1;
    always_ff @(posedge clk_100m) rst_sync <= {rst_sync[1:0], ~btn_rstn};
    wire rst = rst_sync[2];

    logic [31:0] awaddr, wdata, araddr, rdata;
    logic [3:0]  wstrb;
    logic [1:0]  bresp, rresp;
    logic awvalid, awready, wvalid, wready, bvalid, bready;
    logic arvalid, arready, rvalid, rready;
    logic [31:0] crc_e, frm_e, ovf, ok, dup;
    logic act_rx, act_err;

    hl_bridge #(.CLK_HZ(100_000_000), .BAUD(BAUD), .FIFO_DEPTH(16)) u_bridge (
        .clk(clk_100m), .rst, .rxd(uart_txd_in), .txd(uart_rxd_out),
        .m_awaddr(awaddr), .m_awvalid(awvalid), .m_awready(awready),
        .m_wdata(wdata), .m_wstrb(wstrb), .m_wvalid(wvalid), .m_wready(wready),
        .m_bresp(bresp), .m_bvalid(bvalid), .m_bready(bready),
        .m_araddr(araddr), .m_arvalid(arvalid), .m_arready(arready),
        .m_rdata(rdata), .m_rresp(rresp), .m_rvalid(rvalid), .m_rready(rready),
        .st_crc_err(crc_e), .st_frame_err(frm_e), .st_fifo_ovf(ovf), .st_cmd_ok(ok),
        .st_dup_hits(dup), .act_rx, .act_err);

    // ------------------------------------------------------------ 25 MHz core clock (v84)
    logic [1:0] div_cnt;
    always_ff @(posedge clk_100m or negedge btn_rstn)
        if (!btn_rstn) div_cnt <= 2'd0; else div_cnt <= div_cnt + 2'd1;
    logic clk_25m;
    BUFG u_bufg (.I(div_cnt[1]), .O(clk_25m));
    logic rst_s1, rst_n;
    always_ff @(posedge clk_25m or negedge btn_rstn)
        if (!btn_rstn) {rst_n, rst_s1} <= 2'b00; else {rst_n, rst_s1} <= {rst_s1, 1'b1};

    logic        bus_req, bus_we, bus_err;
    logic [15:0] bus_addr;
    logic [31:0] bus_wdata, bus_rdata;
    axil_cdc_r3 u_cdc (
        .aclk(clk_100m), .arst(rst),
        .s_awaddr(awaddr), .s_awvalid(awvalid), .s_awready(awready),
        .s_wdata(wdata), .s_wvalid(wvalid), .s_wready(wready),
        .s_bresp(bresp), .s_bvalid(bvalid), .s_bready(bready),
        .s_araddr(araddr), .s_arvalid(arvalid), .s_arready(arready),
        .s_rdata(rdata), .s_rresp(rresp), .s_rvalid(rvalid), .s_rready(rready),
        .cclk(clk_25m), .crst_n(rst_n), .bus_req, .bus_we, .bus_addr, .bus_wdata,
        .bus_rdata, .bus_err);

    logic [3:0] core_state;
    logic       core_alarm;
    r3_core #(.ENROL(ENROL), .KEY_GUARD(KEY_GUARD), .BUILD_ID(32'h0000_0003)) u_core (
        .clk(clk_25m), .rst_n, .bus_req, .bus_we, .bus_addr, .bus_wdata, .bus_rdata, .bus_err,
        .state_o(core_state), .alarm_o(core_alarm), .sim_rate('0));

    // ------------------------------------------------------------ LEDs
    logic [25:0] hb;
    logic [19:0] rx_stretch;
    always_ff @(posedge clk_100m) begin
        hb <= hb + 1;
        rx_stretch <= act_rx ? '1 : (rx_stretch != 0 ? rx_stretch - 1 : '0);
    end
    (* ASYNC_REG = "TRUE" *) logic [1:0] alarm_s;
    always_ff @(posedge clk_100m) alarm_s <= {alarm_s[0], core_alarm};
    assign led = {alarm_s[1], act_err, rx_stretch != 0, hb[25]};
endmodule
