// hl_emi_top.sv — the host link UNDER EMI: hl_core plus the v84 aggressor.
//
// The v84 capture bitstream lost ~50 % of its JTAG/ILA readbacks to the 16 fast
// 3-stage ring oscillators of power_proxy_sensor. A link proven only on the quiet
// hl_top build says nothing about that environment, so this build puts the same
// aggressor next to the bridge, exactly as v84 runs it:
//   * 100 MHz -> 25 MHz by counter + BUFG (v84's clocking)
//   * aes256_core (key and fixed PT as v84) encrypting back-to-back FOREVER from reset,
//     alternating fixed and LFSR plaintexts
//   * power_proxy_sensor SIM_MODE=0, N_RO=16, gated by a GATE_LEN=24 pulse opened at
//     every aes_start (v84's measurement gate) — so the rings burst on every encryption
// The v84 sources are read, never modified (vlsi/rtl/{crypto,sca_monitor}).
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

    // ------------------------------------------------------------ aggressor (25 MHz, as v84)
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

    localparam logic [AES_KEY_WIDTH-1:0]   AES_KEY  =
        256'h000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f;
    localparam logic [AES_BLOCK_WIDTH-1:0] PT_FIXED =
        128'h00112233445566778899aabbccddeeff;
    localparam int unsigned GATE_LEN = 24;

    logic [127:0] lfsr_pt;
    logic         lfsr_adv;
    wire          lfsr_fb = lfsr_pt[127] ^ lfsr_pt[125] ^ lfsr_pt[100] ^ lfsr_pt[0];
    always_ff @(posedge clk_25m or negedge rst_n) begin
        if (!rst_n) lfsr_pt <= 128'hDEADBEEFCAFEBABE_0123456789ABCDEF;
        else if (lfsr_adv) lfsr_pt <= {lfsr_pt[126:0], lfsr_fb};
    end

    logic        aes_start, aes_done, group;
    (* keep *) logic [AES_BLOCK_WIDTH-1:0] ct;
    aes256_core u_aes (
        .clk(clk_25m), .rst_n(rst_n), .start(aes_start), .key(AES_KEY),
        .plaintext(group ? lfsr_pt : PT_FIXED), .ciphertext(ct), .done(aes_done));

    logic [15:0] pp_sample;
    logic        pp_valid;
    logic [5:0]  gate_cnt;
    wire         meas_gate = (gate_cnt != 6'd0);
    power_proxy_sensor #(
        .SIM_MODE(1'b0), .SENSOR_WINDOW(8), .N_RO(16), .RO_NOMINAL(16'd1024),
        .DROOP_SHIFT(2), .LFSR_SEED(16'hACE1)
    ) u_proxy (
        .clk(clk_25m), .rst_n(rst_n), .enable(meas_gate), .sim_activity(16'd0),
        .power_proxy_sample(pp_sample), .sample_valid(pp_valid));

    function automatic logic [7:0] xor16b(input logic [127:0] v);
        logic [7:0] r;
        r = '0;
        for (int i = 0; i < 16; i++) r ^= v[8*i +: 8];
        return r;
    endfunction

    typedef enum logic [1:0] {A_START, A_WAIT_DONE, A_WAIT_SAMP} astate_t;
    astate_t     as;
    logic [31:0] enc_count;
    logic [23:0] last_obs;            // {ct_xor, sample}
    always_ff @(posedge clk_25m or negedge rst_n) begin
        if (!rst_n) begin
            as <= A_START; aes_start <= 1'b0; lfsr_adv <= 1'b0; gate_cnt <= '0;
            group <= 1'b0; enc_count <= '0; last_obs <= '0;
        end else begin
            aes_start <= 1'b0;
            lfsr_adv  <= 1'b0;
            if (gate_cnt != 6'd0) gate_cnt <= gate_cnt - 6'd1;
            case (as)
                A_START: begin
                    aes_start <= 1'b1; lfsr_adv <= 1'b1; gate_cnt <= 6'(GATE_LEN);
                    as <= A_WAIT_DONE;
                end
                A_WAIT_DONE: if (aes_done && !aes_start) as <= A_WAIT_SAMP;
                A_WAIT_SAMP: if (pp_valid) begin
                    last_obs  <= {xor16b(ct), pp_sample};
                    enc_count <= enc_count + 1;
                    group     <= ~group;
                    as        <= A_START;
                end
                default: as <= A_START;
            endcase
        end
    end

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

    assign led = {enc_count_100[20], act_err, rx_stretch != 0, hb[25]};
endmodule
