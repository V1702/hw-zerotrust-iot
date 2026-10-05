// hl_uart.sv — 8N1 UART TX/RX with a FRACTIONAL baud generator.
//
// 100 MHz / 12 Mbaud = 8.333 clocks per bit, which no integer divisor hits
// (8 -> 12.5 Mbaud, +4.2 % error; 9 -> 11.1 Mbaud, -7.4 %). Both sides here use a
// phase accumulator instead: acc += BAUD each clock and a bit boundary fires when
// acc crosses CLK_HZ. Bit cells are 8 or 9 clocks, the AVERAGE rate is exact, and the
// per-bit jitter (<= 1 clock) never accumulates across a frame. CLK_HZ and BAUD are the
// only knobs: any BAUD < CLK_HZ/6 works without other changes.

module hl_uart_tx #(
    parameter int CLK_HZ = 100_000_000,
    parameter int BAUD   = 12_000_000
) (
    input  logic       clk,
    input  logic       rst,
    input  logic [7:0] data,
    input  logic       valid,
    output logic       ready,   // accept happens on valid && ready; ready drops next clock
    output logic       txd
);
    localparam logic [31:0] C = CLK_HZ;
    localparam logic [31:0] B = BAUD;

    logic [31:0] acc;
    logic [9:0]  sh;            // {stop, data[7:0], start}
    logic [3:0]  n;             // index of the bit currently on the wire
    logic        busy;

    assign ready = !busy;

    always_ff @(posedge clk) begin
        if (rst) begin
            busy <= 1'b0; txd <= 1'b1; acc <= '0; n <= '0; sh <= '1;
        end else if (!busy) begin
            txd <= 1'b1;
            if (valid) begin
                sh   <= {1'b1, data, 1'b0};
                busy <= 1'b1;
                n    <= '0;
                acc  <= '0;
                txd  <= 1'b0;   // start bit goes out on the accept edge
            end
        end else if (acc + B >= C) begin
            acc <= acc + B - C;
            if (n == 4'd9) begin
                busy <= 1'b0;   // full stop bit has elapsed
                txd  <= 1'b1;
            end else begin
                n   <= n + 4'd1;
                txd <= sh[n + 4'd1];
            end
        end else begin
            acc <= acc + B;
        end
    end
endmodule


module hl_uart_rx #(
    parameter int CLK_HZ = 100_000_000,
    parameter int BAUD   = 12_000_000
) (
    input  logic       clk,
    input  logic       rst,
    input  logic       rxd,
    output logic [7:0] data,
    output logic       valid,      // 1-clock pulse, good stop bit
    output logic       frame_err   // 1-clock pulse, stop bit sampled low
);
    localparam logic [31:0] C = CLK_HZ;
    localparam logic [31:0] B = BAUD;
    // First sample point: half a bit after the start edge is DETECTED. No latency
    // compensation: the 2-FF synchroniser delays the edge and every later sample by
    // the same amount, so it cancels (compensating for it put the sample 0.3 bit early
    // and broke a host 2.5 % slow in sim). Starting at C/2 + B/2 makes the first tick
    // land at round(C / 2B) clocks, the nearest clock to mid-bit.
    localparam logic [31:0] START_ACC = C / 2 + B / 2;

    (* ASYNC_REG = "TRUE" *) logic r1, r2;
    logic [31:0] acc;
    logic [7:0]  sh;
    logic [3:0]  n;
    logic        busy;

    always_ff @(posedge clk) begin
        r1 <= rxd;
        r2 <= r1;
        valid     <= 1'b0;
        frame_err <= 1'b0;
        if (rst) begin
            r1 <= 1'b1; r2 <= 1'b1;
            busy <= 1'b0; acc <= '0; n <= '0; sh <= '0; data <= '0;
        end else if (!busy) begin
            if (!r2) begin
                busy <= 1'b1;
                acc  <= START_ACC;
                n    <= '0;
            end
        end else if (acc + B >= C) begin
            acc <= acc + B - C;
            if (n == 4'd0) begin
                if (r2) busy <= 1'b0;          // glitch, not a start bit
                else    n    <= 4'd1;
            end else if (n != 4'd9) begin
                sh <= {r2, sh[7:1]};           // LSB first
                n  <= n + 4'd1;
            end else begin
                busy <= 1'b0;                  // mid stop bit: free to see the next start
                if (r2) begin data <= sh; valid <= 1'b1; end
                else    frame_err <= 1'b1;
            end
        end else begin
            acc <= acc + B;
        end
    end
endmodule
