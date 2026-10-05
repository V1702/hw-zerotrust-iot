// hl_top.sv — Nexys A7-50T board top for the host link.
// LD0 heartbeat (~1.5 Hz) | LD1 frame in progress | LD2 sticky: any CRC/frame/FIFO error

module hl_top #(
    parameter int BAUD = 12_000_000
) (
    input  logic clk_100m,
    input  logic btn_rstn,       // CPU_RESETN, active low
    input  logic uart_txd_in,    // C4: host -> FPGA (FTDI TXD)
    output logic uart_rxd_out,   // D4: FPGA -> host (FTDI RXD)
    output logic [2:0] led
);
    (* ASYNC_REG = "TRUE" *) logic [2:0] rst_sync = '1;
    always_ff @(posedge clk_100m) rst_sync <= {rst_sync[1:0], ~btn_rstn};
    wire rst = rst_sync[2];

    logic act_rx, act_err;
    logic [25:0] hb;
    logic [19:0] rx_stretch;

    hl_core #(.CLK_HZ(100_000_000), .BAUD(BAUD)) u_core (
        .clk(clk_100m), .rst, .rxd(uart_txd_in), .txd(uart_rxd_out),
        .act_rx, .act_err, .ext0(32'h0), .ext1(32'h0));

    always_ff @(posedge clk_100m) begin
        hb <= hb + 1;
        rx_stretch <= act_rx ? '1 : (rx_stretch != 0 ? rx_stretch - 1 : '0);
    end
    assign led = {act_err, rx_stretch != 0, hb[25]};
endmodule
