// =====================================================================
// uart_hb_top.sv — free-running UART heartbeat (V8.4 link bring-up test).
//
// Continuously transmits 0x55 ('U') on uart_txd (C4) at 115200-8N1, with
// NO button press required, and blinks led[0] at ~1.5 Hz so the board is
// visibly alive.  0x55 is the classic baud-calibration byte (alternating
// bits).  Used to prove the FPGA→PC UART link + baud before debugging the
// full V8.4 capture path.
//
// Pins (Nexys A7, xc7a50t-1csg324): clk_100m E3, btn_rstn C12 (CPU_RESETN),
// uart_txd C4, led[0] H17.
// =====================================================================
`timescale 1ns/1ps

module uart_hb_top (
  input  logic clk_100m,
  input  logic btn_rstn,
  output logic uart_txd,
  output logic led0
);

  // 100 MHz -> 25 MHz
  logic [1:0] div_cnt;
  always_ff @(posedge clk_100m or negedge btn_rstn) begin
    if (!btn_rstn) div_cnt <= 2'd0;
    else           div_cnt <= div_cnt + 2'd1;
  end
  logic clk_25m;
  BUFG u_bufg (.I(div_cnt[1]), .O(clk_25m));

  // reset sync
  logic rst_s1, rst_n;
  always_ff @(posedge clk_25m or negedge btn_rstn) begin
    if (!btn_rstn) {rst_n, rst_s1} <= 2'b00;
    else           {rst_n, rst_s1} <= {rst_s1, 1'b1};
  end

  // UART
  logic [7:0] tx_data;
  logic       tx_valid, tx_ready;
  uart_tx #(.CLK_HZ(25_000_000), .BAUD(115_200)) u_uart (
    .clk   (clk_25m),
    .rst_n (rst_n),
    .data  (tx_data),
    .valid (tx_valid),
    .ready (tx_ready),
    .tx    (uart_txd)
  );

  // free-running: fire a byte every ~25000 cycles (~1 ms -> ~1000 bytes/s)
  logic [14:0] gap;
  always_ff @(posedge clk_25m or negedge rst_n) begin
    if (!rst_n) begin
      gap <= '0; tx_valid <= 1'b0; tx_data <= 8'h55;
    end else begin
      tx_valid <= 1'b0;
      tx_data  <= 8'h55;
      if (gap == 15'd24999) begin
        gap <= '0;
        if (tx_ready) tx_valid <= 1'b1;
      end else begin
        gap <= gap + 15'd1;
      end
    end
  end

  // ~1.5 Hz blink so the board is visibly alive
  logic [23:0] blink;
  always_ff @(posedge clk_25m or negedge rst_n) begin
    if (!rst_n) blink <= '0;
    else        blink <= blink + 24'd1;
  end
  assign led0 = blink[23];

endmodule : uart_hb_top
