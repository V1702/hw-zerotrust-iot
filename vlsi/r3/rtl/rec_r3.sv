// rec_r3.sv — the on-chip record / control engine (R3 steps 5 and 7).
//
// Jobs, one at a time, in priority order:
//   KCV   key-check value of the data key: kcv = AES(k_aes, 0^128)[127:96]   (after a KDF)
//   CFG   config_digest = SHA-256("ZTIOT-CFG-v1" || C_RTL_HASH || calibration arg)
//   CTL   verify a control frame: AES-256-CMAC(k_ctl, 0xC1 || type u8 | seq u32 | arg 32 B)
//         against its tag, then EXACTLY-ONCE by sequence number:
//           tag bad                     -> ack BAD_MAC, failed_unlock_count += 1, no effect
//           seq == last_seq (seq_valid) -> the cached ack is re-served (REPLAYED), no effect
//           seq == last_seq + 1         -> execute, ack EXECUTED (or REFUSED, see below)
//           otherwise                   -> ack OUT_OF_ORDER, no effect
//         ack = type u8 | seq u32 | status u8 | dev_state u8 | counter u64 | tag, where
//         tag = AES-256-CMAC(k_ctl, 0xA1 || those 15 bytes)
//   SCHR  build an SCHR v2 frame for the nonce of the last NONCE frame:
//         fdig = SHA-256("ZTIOT-FDIG-v2" || last4), counter += 1, latch the 204-byte body,
//         tag = AES-256-CMAC(k_schr, body)  (version byte first, no domain prefix)
//
// The CMAC is the standard one (NIST SP 800-38B): L = AES_K(0), K1 = dbl(L), K2 = dbl(K1).
// It is a MAC, not a signature. The engine borrows the shared AES core through `aes_*`.
// No key and no CMAC subkey/chain register is connected to any output of this module
// except through the three declassified registers: `kcv`, the frame `tag`, the ack tag.
`timescale 1ns/1ps
`include "security_pkg.sv"

module rec_r3
  import security_pkg::*;
(
    input  logic          clk,
    input  logic          rst_n,
    // keys (from hkdf_r3)
    input  logic [255:0]  k_aes,
    input  logic [255:0]  k_schr,
    input  logic [255:0]  k_ctl,
    input  logic          keys_ready,
    input  logic          kcv_req,             // 1-cycle: (re)compute the KCV
    input  logic          kcv_clear,           // ALARM: KCV reads 0 with the key zeroized
    // shared AES core
    output logic          aes_req,
    input  logic          aes_gnt,             // the core is ours from this cycle (level)
    output logic          aes_start,
    output logic [255:0]  aes_key,
    output logic [127:0]  aes_pt,
    input  logic [127:0]  aes_ct,
    input  logic          aes_done,
    // control mailbox (written by the host, read by this engine only)
    input  logic [423:0]  mbox,                // type u8 | seq u32 | arg 32 B | tag 16 B
    input  logic          doorbell,            // 1-cycle
    input  logic [3:0]    dev_state,
    // record content
    input  logic [639:0]  last4,
    input  logic [63:0]   window_seq,
    input  logic [1:0]    det_state,
    input  logic [1:0]    severity,
    input  logic [1:0]    controller_state,
    input  logic          tamper,
    // execution outputs (1-cycle pulses)
    output logic          x_verdict,
    output logic [7:0]    x_verdict_code,
    output logic          x_clear,
    output logic          x_calib,
    output logic [31:0]   x_cal_median,
    output logic [31:0]   x_cal_mad,
    output logic [7:0]    x_cal_k1, x_cal_w, x_cal_n, x_cal_q,
    input  logic          refuse,              // FSM: this verdict/clear is not allowed now
    // declassified outputs
    output logic [31:0]   kcv,
    output logic [255:0]  cfg_digest,
    output logic [1631:0] frame_body,
    output logic [127:0]  frame_tag,
    output logic          frame_ready,         // level until the next NONCE
    output logic [119:0]  ack_body,
    output logic [127:0]  ack_tag,
    output logic          ack_ready,           // level until the next doorbell
    output logic [63:0]   counter,
    output logic [15:0]   failed_unlock_count,
    output logic          busy,
    output logic          ctl_ignored          // sticky: a doorbell arrived before the keys
);
`include "r3_consts.svh"

    localparam logic [7:0] CTL_VERDICT = 8'd1, CTL_CLEAR = 8'd2, CTL_CALIB = 8'd3,
                           CTL_FLOOR = 8'd4, CTL_NONCE = 8'd5;
    localparam logic [7:0] ST_EXEC = 8'd0, ST_REPLAY = 8'd1, ST_BADMAC = 8'd2,
                           ST_OOO = 8'd3, ST_REFUSED = 8'd4;
    localparam logic [103:0] D_FDIG = "ZTIOT-FDIG-v2";
    localparam logic [95:0]  D_CFG  = "ZTIOT-CFG-v1";

    // ------------------------------------------------------------------ public SHA
    logic         sh_start, sh_done;
    logic [511:0] sh_blk;
    logic [255:0] sh_iv, sh_hash;
    sha256_r3 u_psha (.clk, .rst_n, .start(sh_start), .block(sh_blk), .iv(sh_iv),
                      .clear(1'b0), .hash(sh_hash), .done(sh_done));

    // ------------------------------------------------------------------ state
    typedef enum logic [4:0] {
        J_IDLE,
        J_KCV, J_KCV_W,
        J_CFG0, J_CFG0_W, J_CFG1, J_CFG1_W,
        J_CMAC_L, J_CMAC_L_W, J_CMAC_B, J_CMAC_B_W,
        J_CTL_DECIDE, J_CTL_EXEC, J_CTL_ACK,
        J_FD0, J_FD0_W, J_FD1, J_FD1_W, J_SCHR_LATCH,
        J_DONE_ACK, J_DONE_SCHR
    } job_e;
    job_e j;

    typedef enum logic [1:0] {K_CTL, K_ACK, K_SCHR} kind_e;
    kind_e        kind;
    logic [127:0] cm_x, cm_k1, cm_k2;            // CMAC chain + subkeys: never output
    logic [3:0]   cm_i;
    logic [255:0] cm_key;

    logic         want_kcv, want_cfg, want_ctl, want_schr;
    logic [31:0]  last_seq;
    logic         seq_valid;
    logic [127:0] nonce;
    logic [255:0] cal_arg;
    logic [7:0]   status;
    logic [1:0]   wait2;
    logic [255:0] fdig;

    wire [7:0]   m_type = mbox[423:416];
    wire [31:0]  m_seq  = mbox[415:384];
    wire [255:0] m_arg  = mbox[383:128];
    wire [127:0] m_tag  = mbox[127:0];
    wire [303:0] m_ctl  = {8'hC1, mbox[423:128]};

    function automatic logic [127:0] dbl(input logic [127:0] v);
        return {v[126:0], 1'b0} ^ (v[127] ? 128'h87 : 128'h0);
    endfunction

    // message blocks of the CMAC in progress (cm_i = block index)
    logic [3:0]   nblk;
    logic         last_full;
    logic [127:0] blk;
    always_comb begin
        nblk = 4'd1; last_full = 1'b1; blk = '0;
        case (kind)
            K_CTL: begin
                nblk = 4'd3; last_full = 1'b0;
                case (cm_i)
                    4'd0: blk = m_ctl[303:176];
                    4'd1: blk = m_ctl[175:48];
                    default: blk = {m_ctl[47:0], 8'h80, 72'h0};
                endcase
            end
            K_ACK: begin nblk = 4'd1; last_full = 1'b1; blk = {8'hA1, ack_body}; end
            default: begin
                nblk = 4'd13; last_full = 1'b0;
                if (cm_i == 4'd12) blk = {frame_body[95:0], 8'h80, 24'h0};
                else               blk = frame_body[1631 - 128*cm_i -: 128];
            end
        endcase
    end
    wire          is_last = (cm_i == nblk - 4'd1);
    wire [127:0]  y = cm_x ^ blk ^ (is_last ? (last_full ? cm_k1 : cm_k2) : 128'h0);

    wire [743:0] fd_msg  = {D_FDIG, last4};
    wire [607:0] cfg_msg = {D_CFG, C_RTL_HASH, cal_arg};

    assign aes_req = (j == J_KCV) || (j == J_KCV_W) || (j == J_CMAC_L) || (j == J_CMAC_L_W)
                  || (j == J_CMAC_B) || (j == J_CMAC_B_W);
    assign busy    = (j != J_IDLE);

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            j <= J_IDLE; kind <= K_CTL; cm_x <= '0; cm_k1 <= '0; cm_k2 <= '0; cm_i <= '0;
            cm_key <= '0; want_kcv <= 1'b0; want_cfg <= 1'b0; want_ctl <= 1'b0;
            want_schr <= 1'b0; last_seq <= '0; seq_valid <= 1'b0; nonce <= '0;
            cal_arg <= '0; status <= '0; wait2 <= '0; fdig <= '0;
            aes_start <= 1'b0; aes_key <= '0; aes_pt <= '0;
            sh_start <= 1'b0; sh_blk <= '0; sh_iv <= '0;
            x_verdict <= 1'b0; x_verdict_code <= '0; x_clear <= 1'b0; x_calib <= 1'b0;
            x_cal_median <= '0; x_cal_mad <= '0; x_cal_k1 <= '0; x_cal_w <= '0;
            x_cal_n <= '0; x_cal_q <= '0;
            kcv <= '0; cfg_digest <= '0; frame_body <= '0; frame_tag <= '0;
            frame_ready <= 1'b0; ack_body <= '0; ack_tag <= '0; ack_ready <= 1'b0;
            counter <= '0; failed_unlock_count <= '0; ctl_ignored <= 1'b0;
        end else begin
            aes_start <= 1'b0;
            sh_start  <= 1'b0;
            x_verdict <= 1'b0; x_clear <= 1'b0; x_calib <= 1'b0;
            if (kcv_req) want_kcv <= 1'b1;
            if (kcv_clear) begin kcv <= '0; want_kcv <= 1'b0; end
            if (doorbell) begin
                if (keys_ready && !want_ctl) begin want_ctl <= 1'b1; ack_ready <= 1'b0; end
                else if (!keys_ready) ctl_ignored <= 1'b1;
            end

            case (j)
            J_IDLE: begin
                if (want_kcv && keys_ready && !kcv_clear) begin
                    want_kcv <= 1'b0; j <= J_KCV;
                end else if (want_cfg) begin
                    want_cfg <= 1'b0; j <= J_CFG0;
                end else if (want_ctl) begin
                    kind <= K_CTL; cm_key <= k_ctl; j <= J_CMAC_L;
                end else if (want_schr) begin
                    want_schr <= 1'b0; j <= J_FD0;
                end
            end
            // ---------------------------------------------------------- KCV
            J_KCV: if (aes_gnt) begin
                aes_key <= k_aes; aes_pt <= '0; aes_start <= 1'b1; j <= J_KCV_W;
            end
            J_KCV_W: if (aes_done) begin
                kcv <= kcv_clear ? 32'h0 : aes_ct[127:96]; aes_key <= '0; j <= J_IDLE;
            end
            // ---------------------------------------------------------- CFG digest
            J_CFG0: begin sh_iv <= C_SHA_H0; sh_blk <= cfg_msg[607:96]; sh_start <= 1'b1;
                          j <= J_CFG0_W; end
            J_CFG0_W: if (sh_done) j <= J_CFG1;
            J_CFG1: begin sh_iv <= sh_hash; sh_blk <= {cfg_msg[95:0], 8'h80, 344'h0, 64'd608};
                          sh_start <= 1'b1; j <= J_CFG1_W; end
            J_CFG1_W: if (sh_done) begin cfg_digest <= sh_hash; j <= J_IDLE; end
            // ---------------------------------------------------------- CMAC (CTL/ACK/SCHR)
            J_CMAC_L: if (aes_gnt) begin
                aes_key <= cm_key; aes_pt <= '0; aes_start <= 1'b1; j <= J_CMAC_L_W;
            end
            J_CMAC_L_W: if (aes_done) begin
                cm_k1 <= dbl(aes_ct); cm_k2 <= dbl(dbl(aes_ct));
                cm_x <= '0; cm_i <= '0; j <= J_CMAC_B;
            end
            J_CMAC_B: begin
                aes_pt <= y; aes_key <= cm_key; aes_start <= 1'b1; j <= J_CMAC_B_W;
            end
            J_CMAC_B_W: if (aes_done) begin
                if (is_last) begin
                    aes_key <= '0;
                    cm_k1 <= '0; cm_k2 <= '0; cm_x <= '0; cm_key <= '0;
                    case (kind)
                        K_CTL:   begin
                            status <= (aes_ct != m_tag) ? ST_BADMAC
                                    : (seq_valid && m_seq == last_seq) ? ST_REPLAY
                                    : (m_seq == last_seq + 32'd1) ? ST_EXEC : ST_OOO;
                            j <= J_CTL_DECIDE;
                        end
                        K_ACK:   begin ack_tag <= aes_ct; j <= J_DONE_ACK; end
                        default: begin frame_tag <= aes_ct; j <= J_DONE_SCHR; end
                    endcase
                end else begin
                    cm_x <= aes_ct; cm_i <= cm_i + 4'd1; j <= J_CMAC_B;
                end
            end
            // ---------------------------------------------------------- CTL decide/execute
            J_CTL_DECIDE: begin
                want_ctl <= 1'b0;
                if (status == ST_REPLAY) begin
                    ack_ready <= 1'b1; j <= J_IDLE;          // cached ack, not rebuilt
                end else if (status == ST_EXEC) begin
                    last_seq <= m_seq; seq_valid <= 1'b1;
                    case (m_type)
                        CTL_VERDICT: begin x_verdict <= 1'b1; x_verdict_code <= m_arg[255:248]; end
                        CTL_CLEAR:   x_clear <= 1'b1;
                        CTL_CALIB: begin
                            x_calib <= 1'b1; cal_arg <= m_arg; want_cfg <= 1'b1;
                            x_cal_median <= m_arg[255:224]; x_cal_mad <= m_arg[223:192];
                            x_cal_k1 <= m_arg[191:184]; x_cal_w <= m_arg[183:176];
                            x_cal_n <= m_arg[175:168]; x_cal_q <= m_arg[167:160];
                        end
                        CTL_FLOOR: if (m_arg[255:192] > counter) counter <= m_arg[255:192];
                        CTL_NONCE: begin nonce <= m_arg[255:128]; frame_ready <= 1'b0; end
                        default:   status <= ST_REFUSED;
                    endcase
                    wait2 <= 2'd2; j <= J_CTL_EXEC;
                end else begin
                    if (status == ST_BADMAC && failed_unlock_count != 16'hFFFF)
                        failed_unlock_count <= failed_unlock_count + 16'd1;
                    wait2 <= 2'd2; j <= J_CTL_EXEC;
                end
            end
            J_CTL_EXEC: begin                         // let the FSM take the new state
                if (wait2 == 2'd1 && refuse && status == ST_EXEC) status <= ST_REFUSED;
                if (wait2 != 0) wait2 <= wait2 - 2'd1;
                else begin
                    ack_body <= {m_type, m_seq, status, 4'h0, dev_state, counter};
                    if (status == ST_EXEC && m_type == CTL_NONCE) want_schr <= 1'b1;
                    kind <= K_ACK; cm_key <= k_ctl; j <= J_CMAC_L;
                end
            end
            J_DONE_ACK: begin ack_ready <= 1'b1; j <= J_IDLE; end
            // ---------------------------------------------------------- SCHR
            J_FD0: begin sh_iv <= C_SHA_H0; sh_blk <= fd_msg[743:232]; sh_start <= 1'b1;
                         j <= J_FD0_W; end
            J_FD0_W: if (sh_done) j <= J_FD1;
            J_FD1: begin sh_iv <= sh_hash; sh_blk <= {fd_msg[231:0], 8'h80, 208'h0, 64'd744};
                         sh_start <= 1'b1; j <= J_FD1_W; end
            J_FD1_W: if (sh_done) begin fdig <= sh_hash; j <= J_SCHR_LATCH; end
            J_SCHR_LATCH: begin
                counter <= counter + 64'd1;
                frame_body <= {8'd2, 16'(204 + 16), 8'(C_ID_LEN), C_DEVICE_ID,
                               counter + 64'd1, nonce, cfg_digest, window_seq,
                               8'd4, 8'd5, last4, fdig,
                               6'h0, det_state, 6'h0, severity, 6'h0, controller_state,
                               7'h0, tamper, failed_unlock_count};
                kind <= K_SCHR; cm_key <= k_schr; j <= J_CMAC_L;
            end
            J_DONE_SCHR: begin frame_ready <= 1'b1; j <= J_IDLE; end
            default: j <= J_IDLE;
            endcase
        end
    end
endmodule
