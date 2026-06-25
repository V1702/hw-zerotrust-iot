// =====================================================================
// uart_loopback_top.sv — transparent UART wire loopback (V8.4 link test).
//
// Passes the host's UART input pin straight through to the output pin:
//     uart_to_host = uart_from_host
// This is a pure wire (baud-independent).  If the PC sends bytes on COM3 and
// receives the SAME bytes back, the C4/D4 pins are correctly wired to the
// FT2232 UART and the physical link works.  If nothing comes back, the
// pins are swapped or the line is broken.
//
// led0 blinks (off clk) so the board is visibly configured; led1 mirrors the
// RX line so you can SEE host traffic (flickers when the PC sends).
//
// Pins assume Nexys A7 mapping: FPGA RX = D4 (uart_txd_in),
//                               FPGA TX = C4 (uart_rxd_out).
// =====================================================================
`timescale 1ns/1ps

module uart_loopback_top (
  input  logic clk_100m,
  input  logic btn_rstn,
  input  logic uart_from_host,   // D4: FTDI TX -> FPGA  (host transmits here)
  output logic uart_to_host,     // C4: FPGA   -> FTDI RX (host receives here)
  output logic led0,             // heartbeat blink (design is loaded)
  output logic led1              // mirrors RX line (flickers on host traffic)
);

  // transparent passthrough — the whole test
  assign uart_to_host = uart_from_host;
  assign led1         = uart_from_host;

  // visible "alive" blink off the 100 MHz clock
  logic [25:0] blink;
  always_ff @(posedge clk_100m or negedge btn_rstn) begin
    if (!btn_rstn) blink <= '0;
    else           blink <= blink + 26'd1;
  end
  assign led0 = blink[25];

endmodule : uart_loopback_top
