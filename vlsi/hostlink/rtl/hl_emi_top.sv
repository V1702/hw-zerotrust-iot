// hl_emi_top.sv — the host link UNDER EMI: hl_core plus the v84 aggressor.
//
// The v84 capture bitstream lost ~50 % of its JTAG/ILA readbacks next to the 16 fast
// 3-stage ring oscillators of power_proxy_sensor. A link proven only on the quiet
// hl_top build says nothing about that environment, so this build carries v84's
// aggressor unchanged: 25 MHz from the counter + BUFG, the same aes256_core, the
// 16-RO sensor gated for GATE_LEN = 24 cycles from every aes_start, and v84's per-
// encryption pacing (7 UART bytes at 115200 = ~15.2k cycles, so the rings run ~0.16 %
// of the time). Only the bridge (hl_core) is on its own clock, clk_100m.
// The v84 sources are read, never modified (vlsi/rtl/{crypto,sca_monitor,misc}).
// "v84" = the committed v84_fpga_top (9f9e142), the netlist of the v84_ila.bit that ran
// every capture (git blob caa5a118). git stash c7977dd holds an abandoned 5-core WIP top
// and its own bitstream; it never ran a committed capture and is NOT the reference.
// syn/compare_v84.tcl synthesizes HEAD's v84_fpga_top and measures both with one query.
// Liveness is readable over the link: EXT0 = encryptions done, EXT1 = {ct_xor, sample}.
// BUILD reads 1, so a host can tell which bitstream it is talking to.

`include "security_pkg.sv"

module hl_emi_top
  import security_pkg::*;
#(
    parameter int BAUD = 12_000_000
) (
    input  logic clk_100m,
    input  logic btn_rstn,       // CPU_RESETN, active low
    input  logic uart_txd_in,    // C4: host -> FPGA (FTDI TXD)
    output logic uart_rxd_out,   // D4: FPGA -> host (FTDI RXD)
    output logic [3:0] led       // LD0 heartbeat | LD1 rx | LD2 link error | LD3 AES alive
);
    // ------------------------------------------------------------ host link (100 MHz)
    (* ASYNC_REG = "TRUE" *) logic [2:0] rst_sync = '1;
    always_ff @(posedge clk_100m) rst_sync <= {rst_sync[1:0], ~btn_rstn};
    wire rst = rst_sync[2];

    logic act_rx, act_err;
    logic [25:0] hb;
    logic [19:0] rx_stretch;
    logic [31:0] enc_count_100, ext1_100;

    hl_core #(.CLK_HZ(100_000_000), .BAUD(BAUD), .BUILD_ID(1)) u_core (
        .clk(clk_100m), .rst, .rxd(uart_txd_in), .txd(uart_rxd_out),
        .act_rx, .act_err, .ext0(enc_count_100), .ext1(ext1_100));

    always_ff @(posedge clk_100m) begin
        hb <= hb + 1;
        rx_stretch <= act_rx ? '1 : (rx_stretch != 0 ? rx_stretch - 1 : '0);
    end

    // ------------------------------------------------------------ aggressor (v84, verbatim)
    // Everything below up to the status crossing is v84_fpga_top's clocking, reset, LFSRs,
    // AES, sensor, UART pacing and FSM, statement for statement. Differences, all forced
    // and all listed in ENG_NOTES.md:
    //   1. the campaign starts by itself after reset and restarts after S_DONE (v84: one
    //      BTNU press -> 2 x 1024 encryptions, then idle), so the aggressor runs for the
    //      whole 100k-round-trip test, not 1.3 s of it;
    //   2. uart_tx keeps v84's 7-byte / 115200-baud pacing (DONT_TOUCH) but its pin is not
    //      bonded out: C4 is now the host->FPGA input;
    //   3. no ILA / debug hub (v84 captured over JTAG).
    logic [1:0] div_cnt;
    always_ff @(posedge clk_100m or negedge btn_rstn) begin
        if (!btn_rstn) div_cnt <= 2'd0;
        else           div_cnt <= div_cnt + 2'd1;
    end
    logic clk_25m;
    BUFG u_bufg (.I(div_cnt[1]), .O(clk_25m));

    logic rst_s1, rst_n;
    always_ff @(posedge clk_25m or negedge btn_rstn) begin
        if (!btn_rstn) {rst_n, rst_s1} <= 2'b00;
        else           {rst_n, rst_s1} <= {rst_s1, 1'b1};
    end

    localparam int unsigned N_FIXED  = 512;
    localparam int unsigned N_RANDOM = 512;
    localparam int unsigned N_ENC    = N_FIXED + N_RANDOM;
    localparam logic [AES_KEY_WIDTH-1:0]   AES_KEY  =
        256'h000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f;
    localparam logic [AES_BLOCK_WIDTH-1:0] PT_FIXED =
        128'h00112233445566778899aabbccddeeff;

    logic [127:0] lfsr_pt;
    logic         lfsr_pt_adv;
    wire          lfsr_pt_fb = lfsr_pt[127] ^ lfsr_pt[125] ^ lfsr_pt[100] ^ lfsr_pt[0];
    always_ff @(posedge clk_25m or negedge rst_n) begin
        if (!rst_n) lfsr_pt <= 128'hDEADBEEFCAFEBABE_0123456789ABCDEF;
        else if (lfsr_pt_adv) lfsr_pt <= {lfsr_pt[126:0], lfsr_pt_fb};
    end
    logic [127:0] lfsr_mask;
    logic         lfsr_mask_adv;
    wire          lfsr_mask_fb = lfsr_mask[127] ^ lfsr_mask[126] ^ lfsr_mask[120] ^ lfsr_mask[0];
    always_ff @(posedge clk_25m or negedge rst_n) begin
        if (!rst_n) lfsr_mask <= 128'hFEEDFACECAFED00D_AABBCCDD11223344;
        else if (lfsr_mask_adv) lfsr_mask <= {lfsr_mask[126:0], lfsr_mask_fb};
    end

    logic        phase_sel;
    logic [9:0]  enc_id;
    wire         group = (enc_id >= 10'(N_FIXED));
    wire [AES_BLOCK_WIDTH-1:0] base_pt   = group ? lfsr_pt : PT_FIXED;
    wire [AES_BLOCK_WIDTH-1:0] actual_pt = phase_sel ? (base_pt ^ lfsr_mask) : base_pt;

    logic         aes_start;
    (* keep *) logic [AES_BLOCK_WIDTH-1:0] ct;
    logic         aes_done;
    aes256_core u_aes (
        .clk(clk_25m), .rst_n(rst_n), .start(aes_start), .key(AES_KEY),
        .plaintext(actual_pt), .ciphertext(ct), .done(aes_done));

    function automatic logic [7:0] xor16b(input logic [127:0] v);
        logic [7:0] r;
        r = '0;
        for (int i = 0; i < 16; i++) r ^= v[8*i +: 8];
        return r;
    endfunction
    wire [7:0] ct_xor = xor16b(ct);

    logic [15:0] pp_sample;
    logic        pp_valid;
    logic        meas_gate;
    power_proxy_sensor #(
        .SIM_MODE(1'b0), .SENSOR_WINDOW(8), .N_RO(16), .RO_NOMINAL(16'd1024),
        .DROOP_SHIFT(2), .LFSR_SEED(16'hACE1)
    ) u_proxy (
        .clk(clk_25m), .rst_n(rst_n), .enable(meas_gate), .sim_activity(16'd0),
        .power_proxy_sample(pp_sample), .sample_valid(pp_valid));

    logic [7:0] tx_data;
    logic       tx_valid, tx_ready;
    logic       v84_uart_txd;                 // v84 drove C4 with this; not bonded out here
    (* DONT_TOUCH = "TRUE" *)
    uart_tx #(.CLK_HZ(25_000_000), .BAUD(115_200)) u_uart (
        .clk(clk_25m), .rst_n(rst_n), .data(tx_data), .valid(tx_valid), .ready(tx_ready),
        .tx(v84_uart_txd));

    logic [7:0] frame [0:6];
    logic [2:0] tx_idx;

    typedef enum logic [3:0] {
        S_IDLE, S_WARMUP, S_START, S_WAIT_DONE,
        S_WAIT_SAMP, S_SEND, S_WAIT_TX, S_NEXT, S_DONE
    } state_e;
    state_e state;
    logic [7:0] warmup_cnt;
    localparam int unsigned GATE_LEN = 24;
    logic [5:0] gate_cnt;
    logic [31:0] enc_count;                   // HL addition: liveness, read as EXT0
    logic [23:0] last_obs;                    // HL addition: {ct_xor, sample}, read as EXT1

    always_ff @(posedge clk_25m or negedge rst_n) begin
        if (!rst_n) begin
            state <= S_IDLE; phase_sel <= 1'b0; enc_id <= '0; aes_start <= 1'b0;
            lfsr_pt_adv <= 1'b0; lfsr_mask_adv <= 1'b0; tx_valid <= 1'b0; tx_data <= 8'h00;
            tx_idx <= 3'd0; warmup_cnt <= 8'd0; gate_cnt <= 6'd0;
            enc_count <= '0; last_obs <= '0;
        end else begin
            aes_start     <= 1'b0;
            lfsr_pt_adv   <= 1'b0;
            lfsr_mask_adv <= 1'b0;
            tx_valid      <= 1'b0;
            if (gate_cnt != 6'd0) gate_cnt <= gate_cnt - 6'd1;
            case (state)
                S_IDLE: begin                          // v84: waits for a BTNU edge here
                    phase_sel <= 1'b0; enc_id <= '0; warmup_cnt <= 8'd0; state <= S_WARMUP;
                end
                S_WARMUP: begin
                    if (warmup_cnt == 8'hFF) state <= S_START;
                    else warmup_cnt <= warmup_cnt + 8'd1;
                end
                S_START: begin
                    aes_start <= 1'b1; lfsr_pt_adv <= 1'b1; lfsr_mask_adv <= 1'b1;
                    gate_cnt <= 6'(GATE_LEN);
                    state <= S_WAIT_DONE;
                end
                S_WAIT_DONE: if (aes_done) state <= S_WAIT_SAMP;
                S_WAIT_SAMP: if (pp_valid) begin
                    frame[0] <= 8'hA5; frame[1] <= {7'b0, phase_sel}; frame[2] <= {7'b0, group};
                    frame[3] <= pp_sample[15:8]; frame[4] <= pp_sample[7:0];
                    frame[5] <= ct_xor; frame[6] <= 8'h5A;
                    tx_idx <= 3'd0;
                    enc_count <= enc_count + 1;
                    last_obs  <= {ct_xor, pp_sample};
                    state <= S_SEND;
                end
                S_SEND: if (tx_ready) begin
                    tx_data <= frame[tx_idx]; tx_valid <= 1'b1;
                    if (tx_idx == 3'd6) state <= S_WAIT_TX;
                    else tx_idx <= tx_idx + 3'd1;
                end
                S_WAIT_TX: if (tx_ready) state <= S_NEXT;
                S_NEXT: begin
                    if (enc_id == 10'(N_ENC - 1)) begin
                        if (!phase_sel) begin
                            phase_sel <= 1'b1; enc_id <= '0; warmup_cnt <= 8'd0;
                            state <= S_WARMUP;
                        end else state <= S_DONE;
                    end else begin
                        enc_id <= enc_id + 10'd1; state <= S_START;
                    end
                end
                S_DONE: state <= S_IDLE;               // v84: stays here until reset
                default: state <= S_IDLE;
            endcase
        end
    end
    assign meas_gate = (gate_cnt != 6'd0);

    // ------------------------------------------------------------ 25 -> 100 MHz status
    // enc_count crosses as Gray code (one bit changes per step); last_obs is a
    // diagnostic and may tear on a read that lands on its update.
    logic [31:0] enc_gray;
    always_ff @(posedge clk_25m) enc_gray <= enc_count ^ (enc_count >> 1);
    (* ASYNC_REG = "TRUE" *) logic [31:0] g1, g2;
    (* ASYNC_REG = "TRUE" *) logic [23:0] o1, o2;
    always_ff @(posedge clk_100m) begin
        g1 <= enc_gray; g2 <= g1;
        o1 <= last_obs; o2 <= o1;
        for (int k = 0; k < 32; k++) enc_count_100[k] <= ^(g2 >> k);
        ext1_100 <= {8'h0, o2};
    end

    // LD3: enc_count bit 10 toggles every 1024 encryptions (~0.6 s at v84 pacing)
    assign led = {enc_count_100[10], act_err, rx_stretch != 0, hb[25]};
endmodule
