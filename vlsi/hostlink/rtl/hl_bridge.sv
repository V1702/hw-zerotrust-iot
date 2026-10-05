// hl_bridge.sv — framed UART -> AXI4-Lite master.
//
// WIRE FORMAT (fixed 12 bytes both ways, multi-byte fields big-endian):
//   [0] SOF 0xA5  [1] OP/STATUS  [2..5] ADDR  [6..9] DATA  [10] CRC-8  [11] EOF 0x5A
//   CRC-8: poly 0x07, init 0x00, no reflection, over bytes [1..9].
//
// Request ops                          Response status
//   0x01 READ   addr                     0x81..0x84  OK (= op | 0x80)
//   0x02 WRITE  addr, data               0xE1 bad CRC         0xE2 bad EOF / framing
//   0x03 BURST  addr, data[15:0]=n  ->   0xE3 unknown op / n==0
//        n responses, addr += 4 each     0xE4 AXI SLVERR      0xE5 AXI DECERR
//   0x04 BURSTF addr, n -> n reads of the SAME addr (FIFO-port streaming)
// Every request gets exactly one response (a burst gets n), so the host can count.
// A READ's DATA field is don't-care but still CRC-covered. A WRITE echoes its data.
//
// Good frames are queued in a FIFO_DEPTH-deep command FIFO so a host can pipeline
// up to FIFO_DEPTH requests without waiting. Bad frames are queued as error tokens,
// so a corrupted request is answered (fast retry) rather than silently dropped.

module hl_bridge #(
    parameter int CLK_HZ     = 100_000_000,
    parameter int BAUD       = 12_000_000,
    parameter int FIFO_DEPTH = 16,
    parameter int IDLE_TO    = 0           // mid-frame resync timeout in clocks; 0 = 64 bit-times
) (
    input  logic        clk,
    input  logic        rst,
    input  logic        rxd,
    output logic        txd,

    // AXI4-Lite master
    output logic [31:0] m_awaddr,
    output logic        m_awvalid,
    input  logic        m_awready,
    output logic [31:0] m_wdata,
    output logic [3:0]  m_wstrb,
    output logic        m_wvalid,
    input  logic        m_wready,
    input  logic [1:0]  m_bresp,
    input  logic        m_bvalid,
    output logic        m_bready,
    output logic [31:0] m_araddr,
    output logic        m_arvalid,
    input  logic        m_arready,
    input  logic [31:0] m_rdata,
    input  logic [1:0]  m_rresp,
    input  logic        m_rvalid,
    output logic        m_rready,

    // diagnostics (saturating counters)
    output logic [31:0] st_crc_err,
    output logic [31:0] st_frame_err,
    output logic [31:0] st_fifo_ovf,
    output logic [31:0] st_cmd_ok,
    output logic        act_rx,
    output logic        act_err
);
    localparam logic [7:0] SOF = 8'hA5, EOF = 8'h5A;
    localparam logic [7:0] OP_RD = 8'h01, OP_WR = 8'h02, OP_BURST = 8'h03, OP_BURSTF = 8'h04;
    localparam logic [7:0] TOK_CRC = 8'hE1, TOK_FRM = 8'hE2;
    localparam logic [7:0] ST_BADOP = 8'hE3, ST_SLVERR = 8'hE4, ST_DECERR = 8'hE5;
    localparam int TO_CLKS = (IDLE_TO > 0) ? IDLE_TO : (64 * (CLK_HZ / BAUD));
    localparam int AW = $clog2(FIFO_DEPTH);

    function automatic logic [7:0] crc8(input logic [7:0] c, input logic [7:0] d);
        logic [7:0] x;
        x = c ^ d;
        for (int i = 0; i < 8; i++) x = x[7] ? ((x << 1) ^ 8'h07) : (x << 1);
        return x;
    endfunction

    // ---------------------------------------------------------------- UART
    logic [7:0] rx_byte;  logic rx_v, rx_ferr;
    logic [7:0] tx_byte;  logic tx_v, tx_rdy;

    hl_uart_rx #(.CLK_HZ(CLK_HZ), .BAUD(BAUD)) u_rx (
        .clk, .rst, .rxd, .data(rx_byte), .valid(rx_v), .frame_err(rx_ferr));
    hl_uart_tx #(.CLK_HZ(CLK_HZ), .BAUD(BAUD)) u_tx (
        .clk, .rst, .data(tx_byte), .valid(tx_v), .ready(tx_rdy), .txd);

    // ---------------------------------------------------------------- deframer
    logic [3:0]  idx;
    logic [7:0]  f_op, f_crc;
    logic [31:0] f_addr, f_data;
    logic [31:0] to_cnt;
    logic        push;  logic [71:0] push_w;

    always_ff @(posedge clk) begin
        push <= 1'b0;
        if (rst) begin
            idx <= '0; f_crc <= '0; to_cnt <= '0;
            st_crc_err <= '0; st_frame_err <= '0;
        end else begin
            if (idx != 0 && !rx_v) begin
                if (to_cnt >= TO_CLKS) begin       // stalled mid-frame: a byte was lost
                    idx <= '0;
                    if (st_frame_err != '1) st_frame_err <= st_frame_err + 1;
                end else to_cnt <= to_cnt + 1;
            end
            if (rx_ferr) begin
                idx <= '0;
                if (st_frame_err != '1) st_frame_err <= st_frame_err + 1;
            end else if (rx_v) begin
                to_cnt <= '0;
                case (idx)
                    4'd0:  if (rx_byte == SOF) begin idx <= 4'd1; f_crc <= 8'h00; end
                    4'd1:  begin f_op <= rx_byte; f_crc <= crc8(f_crc, rx_byte); idx <= idx + 1; end
                    4'd2, 4'd3, 4'd4, 4'd5: begin
                        f_addr <= {f_addr[23:0], rx_byte}; f_crc <= crc8(f_crc, rx_byte); idx <= idx + 1;
                    end
                    4'd6, 4'd7, 4'd8, 4'd9: begin
                        f_data <= {f_data[23:0], rx_byte}; f_crc <= crc8(f_crc, rx_byte); idx <= idx + 1;
                    end
                    4'd10: begin
                        if (rx_byte != f_crc) f_op <= TOK_CRC;
                        idx <= 4'd11;
                    end
                    default: begin             // 11: EOF
                        idx  <= '0;
                        push <= 1'b1;
                        if (rx_byte != EOF) begin
                            push_w <= {TOK_FRM, f_addr, f_data};
                            if (st_frame_err != '1) st_frame_err <= st_frame_err + 1;
                        end else begin
                            push_w <= {f_op, f_addr, f_data};
                            if (f_op == TOK_CRC && st_crc_err != '1) st_crc_err <= st_crc_err + 1;
                        end
                    end
                endcase
            end
        end
    end

    // ---------------------------------------------------------------- command FIFO
    logic [71:0] fifo_mem [FIFO_DEPTH];
    logic [AW:0] wp, rp;
    logic        pop;
    wire         f_empty = (wp == rp);
    wire         f_full  = (wp[AW-1:0] == rp[AW-1:0]) && (wp[AW] != rp[AW]);
    wire  [71:0] f_head  = fifo_mem[rp[AW-1:0]];

    always_ff @(posedge clk) begin
        if (rst) begin
            wp <= '0; rp <= '0; st_fifo_ovf <= '0;
        end else begin
            if (push) begin
                if (!f_full) begin
                    fifo_mem[wp[AW-1:0]] <= push_w;
                    wp <= wp + 1;
                end else if (st_fifo_ovf != '1) st_fifo_ovf <= st_fifo_ovf + 1;
            end
            if (pop) rp <= rp + 1;
        end
    end

    // ---------------------------------------------------------------- executor
    typedef enum logic [2:0] {X_IDLE, X_DECODE, X_WR, X_RD, X_RESP} xstate_t;
    xstate_t     xs;
    logic [7:0]  c_op, r_status;
    logic [31:0] c_addr, c_data, r_data;
    logic [15:0] burst_left;
    logic        aw_done, w_done;
    logic [3:0]  tx_idx;
    logic [7:0]  tx_crc;

    function automatic logic [7:0] resp_status(input logic [7:0] op, input logic [1:0] resp);
        case (resp)
            2'b00, 2'b01: return op | 8'h80;
            2'b10:        return ST_SLVERR;
            default:      return ST_DECERR;
        endcase
    endfunction

    assign pop = (xs == X_IDLE) && !f_empty;

    always_ff @(posedge clk) begin
        if (rst) begin
            xs <= X_IDLE;
            m_awvalid <= 1'b0; m_wvalid <= 1'b0; m_bready <= 1'b0;
            m_arvalid <= 1'b0; m_rready <= 1'b0;
            tx_v <= 1'b0; tx_idx <= '0; st_cmd_ok <= '0;
            burst_left <= '0;
        end else begin
            case (xs)
                X_IDLE: if (!f_empty) begin
                    {c_op, c_addr, c_data} <= f_head;
                    xs <= X_DECODE;
                end

                X_DECODE: begin
                    r_data <= c_data;
                    case (c_op)
                        OP_RD: begin
                            burst_left <= 16'd1;
                            m_araddr <= c_addr; m_arvalid <= 1'b1; m_rready <= 1'b1; xs <= X_RD;
                        end
                        OP_BURST, OP_BURSTF: if (c_data[15:0] != 0) begin
                            burst_left <= c_data[15:0];
                            m_araddr <= c_addr; m_arvalid <= 1'b1; m_rready <= 1'b1; xs <= X_RD;
                        end else begin
                            r_status <= ST_BADOP; xs <= X_RESP;
                        end
                        OP_WR: begin
                            m_awaddr <= c_addr; m_wdata <= c_data; m_wstrb <= 4'hF;
                            m_awvalid <= 1'b1; m_wvalid <= 1'b1; m_bready <= 1'b1;
                            aw_done <= 1'b0; w_done <= 1'b0;
                            xs <= X_WR;
                        end
                        TOK_CRC, TOK_FRM: begin r_status <= c_op; xs <= X_RESP; end
                        default:          begin r_status <= ST_BADOP; xs <= X_RESP; end
                    endcase
                end

                X_WR: begin
                    if (m_awvalid && m_awready) begin m_awvalid <= 1'b0; aw_done <= 1'b1; end
                    if (m_wvalid  && m_wready)  begin m_wvalid  <= 1'b0; w_done  <= 1'b1; end
                    if (m_bvalid && m_bready) begin
                        m_bready <= 1'b0;
                        r_status <= resp_status(c_op, m_bresp);
                        xs <= X_RESP;
                    end
                end

                X_RD: begin
                    if (m_arvalid && m_arready) m_arvalid <= 1'b0;
                    if (m_rvalid && m_rready) begin
                        m_rready <= 1'b0;
                        r_data   <= m_rdata;
                        r_status <= resp_status(c_op, m_rresp);
                        xs <= X_RESP;
                    end
                end

                X_RESP: begin
                    // serialise SOF, status, addr, data, crc, EOF on proper handshakes
                    if (!tx_v) begin
                        tx_v <= 1'b1;
                        case (tx_idx)
                            4'd0:  begin tx_byte <= SOF; tx_crc <= 8'h00; end
                            4'd1:  tx_byte <= r_status;
                            4'd2:  tx_byte <= c_addr[31:24];
                            4'd3:  tx_byte <= c_addr[23:16];
                            4'd4:  tx_byte <= c_addr[15:8];
                            4'd5:  tx_byte <= c_addr[7:0];
                            4'd6:  tx_byte <= r_data[31:24];
                            4'd7:  tx_byte <= r_data[23:16];
                            4'd8:  tx_byte <= r_data[15:8];
                            4'd9:  tx_byte <= r_data[7:0];
                            4'd10: tx_byte <= tx_crc;
                            default: tx_byte <= EOF;
                        endcase
                    end else if (tx_rdy) begin            // byte accepted this clock
                        tx_v <= 1'b0;
                        if (tx_idx >= 4'd1 && tx_idx <= 4'd9) tx_crc <= crc8(tx_crc, tx_byte);
                        if (tx_idx == 4'd11) begin
                            tx_idx <= '0;
                            if (r_status[7:4] == 4'h8 && st_cmd_ok != '1) st_cmd_ok <= st_cmd_ok + 1;
                            if (burst_left > 16'd1) begin
                                burst_left <= burst_left - 16'd1;
                                if (c_op == OP_BURST) c_addr <= c_addr + 32'd4;
                                m_araddr  <= (c_op == OP_BURST) ? c_addr + 32'd4 : c_addr;
                                m_arvalid <= 1'b1; m_rready <= 1'b1;
                                xs <= X_RD;
                            end else begin
                                burst_left <= '0;
                                xs <= X_IDLE;
                            end
                        end else tx_idx <= tx_idx + 4'd1;
                    end
                end

                default: xs <= X_IDLE;
            endcase
        end
    end

    assign act_rx  = (idx != 0);
    assign act_err = (st_crc_err != 0) || (st_frame_err != 0) || (st_fifo_ovf != 0);
endmodule
