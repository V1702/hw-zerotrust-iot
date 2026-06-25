// =====================================================================
// uart_tx.sv — minimal 8-N-1 UART transmitter (one byte at a time).
//
// Interface:
//   data[7:0]  — byte to send
//   valid       — pulse high for one cycle to start transmission
//   ready       — high when idle; new byte accepted only when ready=1
//   tx          — UART line (idle-high, start=0, stop=1)
//
// Parameters:
//   CLK_HZ  — system clock frequency in Hz
//   BAUD    — desired baud rate
// =====================================================================
`timescale 1ns/1ps

module uart_tx #(
  parameter int unsigned CLK_HZ = 25_000_000,
  parameter int unsigned BAUD   = 115_200
) (
  input  logic       clk,
  input  logic       rst_n,
  input  logic [7:0] data,
  input  logic       valid,
  output logic       ready,
  output logic       tx
);

  localparam int unsigned DIV   = CLK_HZ / BAUD;    // clocks per bit
  localparam int unsigned DCNT  = $clog2(DIV + 1);
  localparam int unsigned BCNT  = 4;                 // 0..9 (10 bits per frame)

  logic [DCNT-1:0] baud_cnt;
  logic [BCNT-1:0] bit_cnt;
  logic [9:0]      shift;    // {stop, data[7:0], start} — shift right
  logic            busy;

  assign ready = ~busy;
  assign tx    = busy ? shift[0] : 1'b1;   // idle-high

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      busy     <= 1'b0;
      baud_cnt <= '0;
      bit_cnt  <= '0;
      shift    <= 10'h3FF;   // all ones (line idle)
    end else if (!busy && valid) begin
      // accept byte; {stop=1, data MSB..LSB, start=0} shifts right
      shift    <= {1'b1, data, 1'b0};
      baud_cnt <= '0;
      bit_cnt  <= '0;
      busy     <= 1'b1;
    end else if (busy) begin
      if (baud_cnt == DCNT'(DIV - 1)) begin
        baud_cnt <= '0;
        shift    <= {1'b1, shift[9:1]};    // fill high bit with 1 (stop/idle)
        if (bit_cnt == BCNT'(9)) begin
          busy <= 1'b0;                    // all 10 bits sent
        end else begin
          bit_cnt <= bit_cnt + BCNT'(1);
        end
      end else begin
        baud_cnt <= baud_cnt + DCNT'(1);
      end
    end
  end

endmodule : uart_tx
