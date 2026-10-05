// hl_bridge.sv — framed UART -> AXI4-Lite master with exactly-once execution.
//
// WIRE FORMAT v3 (fixed 13 bytes both ways, multi-byte fields big-endian):
//   [0] SOF 0xA5  [1] SEQ  [2] OP/STATUS  [3..6] ADDR  [7..10] DATA  [11] CRC-8  [12] EOF 0x5A
//   CRC-8: poly 0x07, init 0x00, no reflection, over bytes [1..10]. A response echoes SEQ.
//
// Request ops                          Response status
//   0x01 READ   addr                     0x81..0x84  OK (= op | 0x80)
//   0x02 WRITE  addr, data               0xE1 bad CRC         0xE2 bad EOF / framing
//   0x03 BURST  addr, data[15:0]=n  ->   0xE3 unknown op / n==0
//        n responses, addr += 4 each     0xE4 AXI SLVERR      0xE5 AXI DECERR
//   0x04 BURSTF addr, n -> n reads of    0xE6 command FIFO overflow: NOT executed, resend
//        the SAME addr (FIFO streaming)  0xE7 duplicate SEQ of a burst: NOT re-executed
//   0x05 SYNC   (seq) -> 0x85            0xE8 SEQ out of order: NOT executed, resend
//   0x06 RESEND addr={bseq,0,i}, n ->     0xE9 RESEND: buffer does not hold that burst/range
//        words i..i+n-1 of BURSTF bseq
// STREAM REPLAY (v3): a BURSTF (n <= SB_DEPTH, else 0xE3) pops its source n times; each
// response carries the WORD INDEX 0..n-1 in ADDR, and the popped words are also kept in
// a SB_DEPTH-word buffer tagged with the burst's SEQ. A host that lost some of those
// responses asks for them again with RESEND, which reads the buffer and never touches
// the source, so a FIFO pop is not repeated and no word is lost. RESEND is an ordinary
// in-order request (cached as 0xE7 like a burst); its responses also carry the index.
// The buffer is overwritten by the next BURSTF.
// Every request gets exactly one response (a burst gets n), so the host can count.
// A READ's DATA field is don't-care but still CRC-covered. A WRITE echoes its data.
//
// EXACTLY-ONCE: the last response of each SEQ is kept in a REPLAY_DEPTH-entry cache
// indexed by SEQ[3:0]. A request whose SEQ is already in the cache is NOT executed;
// the cached response is re-sent instead (st_dup_hits counts these). So a host that
// lost an acknowledgement can resend the same frame without a side-effect register
// (doorbell, FIFO push, AES start, zeroize) firing twice. Contract for the host: keep
// at most REPLAY_DEPTH requests outstanding, and give every NEW request the next SEQ;
// reuse a SEQ only to retry that same request. A burst is cached as 0xE7 (n responses
// cannot be replayed), so a block reader resumes with a fresh SEQ instead of retrying.
// CRC/framing/overflow/out-of-order answers are never cached: those did not execute.
//
// IN-ORDER: a new request executes only if its SEQ is the next expected one (last
// executed + 1); otherwise it is answered 0xE8 and dropped. Without this, a pipelined
// READ queued behind a WRITE whose frame was corrupted would execute first and return
// stale data (go-back-N: the host resends from the first unanswered SEQ). SYNC is always
// accepted: it clears the replay cache and makes SEQ+1 the next expected value. After
// reset any SEQ is accepted. A host sends SYNC when it opens the link and after it
// abandons a transaction.
//
// Good frames are queued in a FIFO_DEPTH-deep command FIFO so a host can pipeline
// up to FIFO_DEPTH requests without waiting. Bad frames are queued as error tokens,
// so a corrupted request is answered (fast retry) rather than silently dropped. A
// frame arriving with the FIFO full goes to a side queue and is answered 0xE6.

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
    output logic [31:0] st_dup_hits,
    output logic        act_rx,
    output logic        act_err
);
    localparam logic [7:0] SOF = 8'hA5, EOF = 8'h5A;
    localparam logic [7:0] OP_RD = 8'h01, OP_WR = 8'h02, OP_BURST = 8'h03, OP_BURSTF = 8'h04;
    localparam logic [7:0] OP_SYNC = 8'h05, OP_RESEND = 8'h06;
    localparam logic [7:0] TOK_CRC = 8'hE1, TOK_FRM = 8'hE2;
    localparam logic [7:0] ST_BADOP = 8'hE3, ST_SLVERR = 8'hE4, ST_DECERR = 8'hE5;
    localparam logic [7:0] ST_OVF = 8'hE6, ST_DUP = 8'hE7, ST_SEQ = 8'hE8, ST_GONE = 8'hE9;
    localparam int SB_DEPTH = 256;         // stream replay buffer (words of the last BURSTF)
    localparam int TO_CLKS = (IDLE_TO > 0) ? IDLE_TO : (64 * (CLK_HZ / BAUD));
    localparam int AW = $clog2(FIFO_DEPTH);
    localparam int REPLAY_DEPTH = 16;      // indexed by SEQ[3:0]
    localparam int FW = 80;                // {seq, op, addr, data}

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
    logic [7:0]  f_seq, f_op, f_crc;
    logic [31:0] f_addr, f_data;
    logic [31:0] to_cnt;
    logic        push;  logic [FW-1:0] push_w;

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
                    4'd1:  begin f_seq <= rx_byte; f_crc <= crc8(f_crc, rx_byte); idx <= idx + 1; end
                    4'd2:  begin f_op  <= rx_byte; f_crc <= crc8(f_crc, rx_byte); idx <= idx + 1; end
                    4'd3, 4'd4, 4'd5, 4'd6: begin
                        f_addr <= {f_addr[23:0], rx_byte}; f_crc <= crc8(f_crc, rx_byte); idx <= idx + 1;
                    end
                    4'd7, 4'd8, 4'd9, 4'd10: begin
                        f_data <= {f_data[23:0], rx_byte}; f_crc <= crc8(f_crc, rx_byte); idx <= idx + 1;
                    end
                    4'd11: begin
                        if (rx_byte != f_crc) f_op <= TOK_CRC;
                        idx <= 4'd12;
                    end
                    default: begin             // 12: EOF
                        idx  <= '0;
                        push <= 1'b1;
                        if (rx_byte != EOF) begin
                            push_w <= {f_seq, TOK_FRM, f_addr, f_data};
                            if (st_frame_err != '1) st_frame_err <= st_frame_err + 1;
                        end else begin
                            push_w <= {f_seq, f_op, f_addr, f_data};
                            if (f_op == TOK_CRC && st_crc_err != '1) st_crc_err <= st_crc_err + 1;
                        end
                    end
                endcase
            end
        end
    end

    // ---------------------------------------------------------------- command FIFO
    // plus a side queue of the same depth for frames that arrived while it was full
    logic [FW-1:0] fifo_mem [FIFO_DEPTH];
    logic [FW-1:0] ovf_mem  [FIFO_DEPTH];
    logic [AW:0]   wp, rp, owp, orp;
    logic          pop, opop;
    wire           f_empty = (wp == rp);
    wire           f_full  = (wp[AW-1:0] == rp[AW-1:0]) && (wp[AW] != rp[AW]);
    wire  [FW-1:0] f_head  = fifo_mem[rp[AW-1:0]];
    wire           o_empty = (owp == orp);
    wire           o_full  = (owp[AW-1:0] == orp[AW-1:0]) && (owp[AW] != orp[AW]);
    wire  [FW-1:0] o_head  = ovf_mem[orp[AW-1:0]];

    always_ff @(posedge clk) begin
        if (rst) begin
            wp <= '0; rp <= '0; owp <= '0; orp <= '0; st_fifo_ovf <= '0;
        end else begin
            if (push) begin
                if (!f_full) begin
                    fifo_mem[wp[AW-1:0]] <= push_w;
                    wp <= wp + 1;
                end else begin
                    if (st_fifo_ovf != '1) st_fifo_ovf <= st_fifo_ovf + 1;
                    if (!o_full) begin            // answered 0xE6; a full side queue = timeout
                        ovf_mem[owp[AW-1:0]] <= push_w;
                        owp <= owp + 1;
                    end
                end
            end
            if (pop)  rp  <= rp + 1;
            if (opop) orp <= orp + 1;
        end
    end

    // ---------------------------------------------------------------- replay cache
    logic [7:0]  rc_seq  [REPLAY_DEPTH];
    logic [7:0]  rc_st   [REPLAY_DEPTH];
    logic [31:0] rc_addr [REPLAY_DEPTH];
    logic [31:0] rc_data [REPLAY_DEPTH];
    logic [REPLAY_DEPTH-1:0] rc_v;
    logic [7:0]  exp_seq;                  // next SEQ that may execute
    logic        exp_v;                    // 0 after reset: accept any

    // ---------------------------------------------------------------- executor
    typedef enum logic [2:0] {X_IDLE, X_DECODE, X_WR, X_RD, X_RESP, X_SB} xstate_t;
    xstate_t     xs;
    logic [7:0]  c_seq, c_op, r_status;
    logic [31:0] c_addr, c_data, r_data;
    logic [15:0] burst_left;
    logic [3:0]  tx_idx;
    logic [7:0]  tx_crc;
    logic [31:0] sb_mem [SB_DEPTH];        // stream replay buffer
    logic [7:0]  sb_seq;                   // SEQ of the BURSTF it holds
    logic [16:0] sb_n;                     // words held (0 = none)
    logic [15:0] b_idx;                    // word index within a BURSTF / RESEND
    logic        idx_mode;                 // response ADDR = word index
    wire  [16:0] rs_end = {1'b0, c_addr[15:0]} + {1'b0, c_data[15:0]};
    wire  [31:0] resp_addr = idx_mode ? {16'h0, b_idx} : c_addr;

    wire  [3:0]  slot     = c_seq[3:0];
    wire         uncached = (c_op == TOK_CRC) || (c_op == TOK_FRM) || (c_op == ST_OVF);
    wire         is_sync  = (c_op == OP_SYNC);
    wire         dup      = !uncached && !is_sync && rc_v[slot] && (rc_seq[slot] == c_seq);
    wire         ooo      = !uncached && !is_sync && exp_v && (c_seq != exp_seq);

    function automatic logic [7:0] resp_status(input logic [7:0] op, input logic [1:0] resp);
        case (resp)
            2'b00, 2'b01: return op | 8'h80;
            2'b10:        return ST_SLVERR;
            default:      return ST_DECERR;
        endcase
    endfunction

    assign opop = (xs == X_IDLE) && !o_empty;                 // overflow answers first
    assign pop  = (xs == X_IDLE) && o_empty && !f_empty;

    always_ff @(posedge clk) begin
        if (rst) begin
            xs <= X_IDLE;
            m_awvalid <= 1'b0; m_wvalid <= 1'b0; m_bready <= 1'b0;
            m_arvalid <= 1'b0; m_rready <= 1'b0;
            tx_v <= 1'b0; tx_idx <= '0; st_cmd_ok <= '0; st_dup_hits <= '0;
            burst_left <= '0; rc_v <= '0; exp_v <= 1'b0; exp_seq <= '0;
            sb_n <= '0; b_idx <= '0; idx_mode <= 1'b0;
        end else begin
            case (xs)
                X_IDLE: if (!o_empty) begin
                    {c_seq, c_op, c_addr, c_data} <= {o_head[79:72], ST_OVF, o_head[63:32], 32'h0};
                    xs <= X_DECODE;
                end else if (!f_empty) begin
                    {c_seq, c_op, c_addr, c_data} <= f_head;
                    xs <= X_DECODE;
                end

                X_DECODE: begin
                    r_data <= c_data;
                    burst_left <= '0;
                    idx_mode <= 1'b0;
                    b_idx <= '0;
                    if (dup) begin                            // already executed: replay only
                        r_status <= rc_st[slot];
                        c_addr   <= rc_addr[slot];
                        r_data   <= rc_data[slot];
                        if (st_dup_hits != '1) st_dup_hits <= st_dup_hits + 1;
                        xs <= X_RESP;
                    end else if (is_sync) begin                // resynchronise the SEQ space
                        rc_v <= '0; exp_v <= 1'b1; exp_seq <= c_seq + 8'd1;
                        r_status <= OP_SYNC | 8'h80; xs <= X_RESP;
                    end else if (ooo) begin                    // gap before this SEQ: drop it
                        r_status <= ST_SEQ; xs <= X_RESP;
                    end else begin
                      if (!uncached) begin exp_v <= 1'b1; exp_seq <= c_seq + 8'd1; end
                      case (c_op)
                        OP_RD: begin
                            burst_left <= 16'd1;
                            m_araddr <= c_addr; m_arvalid <= 1'b1; m_rready <= 1'b1; xs <= X_RD;
                        end
                        OP_BURST, OP_BURSTF: if (c_data[15:0] != 0 &&
                                (c_op == OP_BURST || c_data[15:0] <= 16'(SB_DEPTH))) begin
                            burst_left <= c_data[15:0];
                            if (c_op == OP_BURSTF) begin
                                idx_mode <= 1'b1; sb_seq <= c_seq; sb_n <= '0;
                            end
                            m_araddr <= c_addr; m_arvalid <= 1'b1; m_rready <= 1'b1; xs <= X_RD;
                            rc_v[slot] <= 1'b1; rc_seq[slot] <= c_seq; rc_st[slot] <= ST_DUP;
                            rc_addr[slot] <= c_addr; rc_data[slot] <= c_data;
                        end else begin
                            r_status <= ST_BADOP; xs <= X_RESP;
                            rc_v[slot] <= 1'b1; rc_seq[slot] <= c_seq; rc_st[slot] <= ST_BADOP;
                            rc_addr[slot] <= c_addr; rc_data[slot] <= c_data;
                        end
                        OP_RESEND: begin
                            rc_v[slot] <= 1'b1; rc_seq[slot] <= c_seq;
                            rc_addr[slot] <= c_addr; rc_data[slot] <= c_data;
                            if (sb_n != 0 && c_addr[31:24] == sb_seq && c_addr[23:16] == 8'h00
                                && c_data[15:0] != 0 && rs_end <= sb_n) begin
                                burst_left <= c_data[15:0]; b_idx <= c_addr[15:0];
                                idx_mode <= 1'b1; rc_st[slot] <= ST_DUP; xs <= X_SB;
                            end else begin
                                r_status <= ST_GONE; rc_st[slot] <= ST_GONE; xs <= X_RESP;
                            end
                        end
                        OP_WR: begin
                            m_awaddr <= c_addr; m_wdata <= c_data; m_wstrb <= 4'hF;
                            m_awvalid <= 1'b1; m_wvalid <= 1'b1; m_bready <= 1'b1;
                            xs <= X_WR;
                        end
                        TOK_CRC, TOK_FRM, ST_OVF: begin r_status <= c_op; xs <= X_RESP; end
                        default: begin
                            r_status <= ST_BADOP; xs <= X_RESP;
                            rc_v[slot] <= 1'b1; rc_seq[slot] <= c_seq; rc_st[slot] <= ST_BADOP;
                            rc_addr[slot] <= c_addr; rc_data[slot] <= c_data;
                        end
                      endcase
                    end
                end

                X_WR: begin
                    if (m_awvalid && m_awready) m_awvalid <= 1'b0;
                    if (m_wvalid  && m_wready)  m_wvalid  <= 1'b0;
                    if (m_bvalid && m_bready) begin
                        m_bready <= 1'b0;
                        r_status <= resp_status(c_op, m_bresp);
                        rc_v[slot] <= 1'b1; rc_seq[slot] <= c_seq; rc_st[slot] <= resp_status(c_op, m_bresp);
                        rc_addr[slot] <= c_addr; rc_data[slot] <= c_data;
                        xs <= X_RESP;
                    end
                end

                X_RD: begin
                    if (m_arvalid && m_arready) m_arvalid <= 1'b0;
                    if (m_rvalid && m_rready) begin
                        m_rready <= 1'b0;
                        r_data   <= m_rdata;
                        r_status <= resp_status(c_op, m_rresp);
                        if (c_op == OP_BURSTF) begin
                            sb_mem[b_idx[7:0]] <= m_rdata;
                            sb_n <= {1'b0, b_idx} + 17'd1;
                        end
                        if (c_op == OP_RD) begin
                            rc_v[slot] <= 1'b1; rc_seq[slot] <= c_seq; rc_st[slot] <= resp_status(c_op, m_rresp);
                            rc_addr[slot] <= c_addr; rc_data[slot] <= m_rdata;
                        end
                        xs <= X_RESP;
                    end
                end

                X_SB: begin                                   // RESEND: one buffered word
                    r_data   <= sb_mem[b_idx[7:0]];
                    r_status <= OP_RESEND | 8'h80;
                    xs       <= X_RESP;
                end

                X_RESP: begin
                    // serialise SOF, seq, status, addr, data, crc, EOF on proper handshakes
                    if (!tx_v) begin
                        tx_v <= 1'b1;
                        case (tx_idx)
                            4'd0:  begin tx_byte <= SOF; tx_crc <= 8'h00; end
                            4'd1:  tx_byte <= c_seq;
                            4'd2:  tx_byte <= r_status;
                            4'd3:  tx_byte <= resp_addr[31:24];
                            4'd4:  tx_byte <= resp_addr[23:16];
                            4'd5:  tx_byte <= resp_addr[15:8];
                            4'd6:  tx_byte <= resp_addr[7:0];
                            4'd7:  tx_byte <= r_data[31:24];
                            4'd8:  tx_byte <= r_data[23:16];
                            4'd9:  tx_byte <= r_data[15:8];
                            4'd10: tx_byte <= r_data[7:0];
                            4'd11: tx_byte <= tx_crc;
                            default: tx_byte <= EOF;
                        endcase
                    end else if (tx_rdy) begin            // byte accepted this clock
                        tx_v <= 1'b0;
                        if (tx_idx >= 4'd1 && tx_idx <= 4'd10) tx_crc <= crc8(tx_crc, tx_byte);
                        if (tx_idx == 4'd12) begin
                            tx_idx <= '0;
                            if (r_status[7:4] == 4'h8 && st_cmd_ok != '1) st_cmd_ok <= st_cmd_ok + 1;
                            if (burst_left > 16'd1) begin
                                burst_left <= burst_left - 16'd1;
                                b_idx <= b_idx + 16'd1;
                                if (c_op == OP_RESEND) xs <= X_SB;
                                else begin
                                    if (c_op == OP_BURST) c_addr <= c_addr + 32'd4;
                                    m_araddr  <= (c_op == OP_BURST) ? c_addr + 32'd4 : c_addr;
                                    m_arvalid <= 1'b1; m_rready <= 1'b1;
                                    xs <= X_RD;
                                end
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
