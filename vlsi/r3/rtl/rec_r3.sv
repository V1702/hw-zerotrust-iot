// rec_r3.sv — the on-chip record / control engine (R3 steps 5 and 7).
//
// Jobs, one at a time, in priority order:
//   CFG   config_digest = SHA-256("ZTIOT-CFG-v1" || C_RTL_HASH || calibration arg)
//   CTL   verify a control frame: AES-256-CMAC(k_ctl, 0xC1 || type u8 | seq u32 | arg 32 B)
//         against its tag, then EXACTLY-ONCE by sequence number:
//           tag bad                     -> ack BAD_MAC, failed_unlock_count += 1, no effect
//           seq == last_seq (seq_valid) -> the cached ack is re-served (REPLAYED), no effect
//           seq == last_seq + 1         -> execute, ack EXECUTED (or REFUSED, see below)
//           otherwise                   -> ack OUT_OF_ORDER, no effect
//         ack = type u8 | seq u32 | status u8 | dev_state u8 | counter u64 | tag, where
//         tag = AES-256-CMAC(k_ctl, 0xA1 || those 15 bytes)
//   SCHR  build an SCHR v3 frame (A-R3-2, docs/schr.md "Version 3") for the nonce of the
//         last NONCE frame: fdig = SHA-256("ZTIOT-FDIG-v2" || last4); P = last4 || fdig ||
//         det_state || severity (114 B); KS_i = AES-256(k_senc, nonce[0:11] || u32(c) || u8(i)),
//         i = 0..7, c = counter + 1; C = P ^ KS (enc_ct, the ONLY path of P to any output);
//         counter += 1, latch the 204-byte body with C, tag = AES-256-CMAC(k_schr, body) over
//         the WHOLE body (version byte first). k_schr = ztiot/schr-v3-mac, k_senc = ztiot/schr-v3-enc.
//         A NONCE frame is REFUSED (no keystream, no record) unless the counter was floored by a
//         COUNTER_FLOOR since reset, its 11-byte prefix differs from the previous record's, and
//         the counter's low 32 bits would not wrap: no counter block repeats within a boot.
//
// CALIB (C-08 (c)(d)): arg bytes 20..27 must equal this programming's nonce `pnonce` (locked
// `pn_lock`) and arg byte 28 bits 1:0 the core's blk_sel register; otherwise the frame is acked
// REFUSED and nothing loads. A calibration recorded under an earlier programming carries that
// programming's nonce, so it is refused: the output stays closed until a fresh CALIB for THIS
// programming is accepted. The accepted block size goes to the detector as x_cal_blk (from the
// authenticated arg, not the register). cal_arg, hence cfg_digest, covers both fields.
//
// The CMAC is the standard one (NIST SP 800-38B): L = AES_K(0), K1 = dbl(L), K2 = dbl(K1).
// It is a MAC, not a signature. The engine borrows the shared AES core through `aes_*`.
// No key and no CMAC subkey/chain register is connected to any output of this module
// except through the two declassified registers: the frame `tag` and the ack tag.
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
    input  logic [255:0]  k_senc,              // SCHR v3 CTR key (keystream only)
    input  logic          keys_ready,
    // shared AES core
    output logic          aes_req,
    input  logic          aes_gnt,             // the core is ours from this cycle (level)
    output logic          aes_start,
    output logic [255:0]  aes_key,
    output logic [127:0]  aes_pt,
    input  logic [127:0]  aes_ct,
    input  logic          aes_done,
    input  logic          aes_abort,           // ALARM/REVOKED entry zapped the core (no done)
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
    output logic [15:0]   x_cal_se2, x_cal_sr2,       // A-R3-3b: sigma_e^2, sigma_real^2 (Q8.8)
    output logic [31:0]   x_cal_con,                  // A-R3-5: CM-on centre c_on, signed Q.8 (arg 16..19)
    output logic [1:0]    x_cal_blk,                  // C-08: block select of the accepted CALIB (arg 28)
    output logic [63:0]   x_cal_pnonce,               // C-08: its nonce (arg 20..27; formal observation)
    input  logic [63:0]   pnonce,                     // C-08 (d): this programming's nonce
    input  logic          pn_lock,                    //   ... drawn (locked) and usable
    input  logic [1:0]    blk_sel,                    // C-08 (c): the core's block-select register
    output logic          x_diag,              // DIAG frame executed; x_diag_open = arg byte 0 bit 0
    output logic          x_diag_open,
    input  logic          refuse,              // FSM: this verdict/clear is not allowed now
    // declassified outputs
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
                           CTL_FLOOR = 8'd4, CTL_NONCE = 8'd5, CTL_DIAG = 8'd6;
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
        J_CFG0, J_CFG0_W, J_CFG1, J_CFG1_W,
        J_CMAC_L, J_CMAC_L_W, J_CMAC_B, J_CMAC_B_W,
        J_CTL_DECIDE, J_CTL_EXEC, J_CTL_ACK,
        J_FD0, J_FD0_W, J_FD1, J_FD1_W, J_KS, J_KS_W, J_SCHR_LATCH,
        J_DONE_ACK, J_DONE_SCHR
    } job_e;
    job_e j;

    typedef enum logic [1:0] {K_CTL, K_ACK, K_SCHR} kind_e;
    kind_e        kind;
    logic [127:0] cm_x, cm_k1, cm_k2;            // CMAC chain + subkeys: never output
    logic [3:0]   cm_i;
    logic [255:0] cm_key;

    logic         want_cfg, want_ctl, want_schr;
    logic [31:0]  last_seq;
    logic         seq_valid;
    logic [127:0] nonce;
    logic [255:0] cal_arg;
    logic [7:0]   status;
    logic [1:0]   wait2;
    logic [255:0] fdig;
    logic [639:0] l4;          // last4 snapshot: digest and body must cover the same features
    logic [63:0]  wseq;        // window_seq taken with it, so the frame names the window it carries
    logic [1023:0] ks;         // CTR keystream of the record being built (cleared at the latch)
    logic [2:0]   ks_i;
    logic         floored, np_valid;
    logic [87:0]  last_np;     // 11-byte nonce prefix of the previous record
    wire  [63:0]  c_next = counter + 64'd1;
    wire  [911:0] pt     = {l4, fdig, 6'h0, det_state, 6'h0, severity};
    wire  [911:0] enc_ct = pt ^ ks[1023:112];       // the encryptor: P reaches an output only here

    // The control frame is SNAPSHOT at doorbell accept: the CMAC, the seq check and the execute
    // step all read `mb`, never the host-writable mailbox (else the host could rewrite type/arg
    // after the MAC blocks were absorbed). mb holds until the frame's ack body is latched.
    logic [423:0] mb;
    logic         db_pend;
    wire          ctl_hold = (j == J_CTL_DECIDE) || (j == J_CTL_EXEC);
    wire [7:0]   m_type = mb[423:416];
    wire [31:0]  m_seq  = mb[415:384];
    wire [255:0] m_arg  = mb[383:128];
    wire [127:0] m_tag  = mb[127:0];
    wire [303:0] m_ctl  = {8'hC1, mb[423:128]};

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

    wire [743:0] fd_msg  = {D_FDIG, l4};
    wire [607:0] cfg_msg = {D_CFG, C_RTL_HASH, cal_arg};

    assign aes_req = (j == J_CMAC_L) || (j == J_CMAC_L_W)
                  || (j == J_CMAC_B) || (j == J_CMAC_B_W) || (j == J_KS) || (j == J_KS_W);
    assign busy    = (j != J_IDLE);

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            j <= J_IDLE; kind <= K_CTL; cm_x <= '0; cm_k1 <= '0; cm_k2 <= '0; cm_i <= '0;
            cm_key <= '0; want_cfg <= 1'b0; want_ctl <= 1'b0;
            want_schr <= 1'b0; last_seq <= '0; seq_valid <= 1'b0; nonce <= '0;
            cal_arg <= '0; status <= '0; wait2 <= '0; fdig <= '0; l4 <= '0; wseq <= '0;
            aes_start <= 1'b0; aes_key <= '0; aes_pt <= '0;
            sh_start <= 1'b0; sh_blk <= '0; sh_iv <= '0;
            x_verdict <= 1'b0; x_verdict_code <= '0; x_clear <= 1'b0; x_calib <= 1'b0;
            x_cal_median <= '0; x_cal_mad <= '0; x_cal_k1 <= '0; x_cal_w <= '0;
            x_cal_n <= '0; x_cal_q <= '0; x_cal_se2 <= '0; x_cal_sr2 <= '0; x_cal_con <= '0;
            x_cal_blk <= '0; x_cal_pnonce <= '0; x_diag <= 1'b0; x_diag_open <= 1'b0;
            cfg_digest <= '0; frame_body <= '0; frame_tag <= '0;
            frame_ready <= 1'b0; ack_body <= '0; ack_tag <= '0; ack_ready <= 1'b0;
            counter <= '0; failed_unlock_count <= '0; ctl_ignored <= 1'b0;
            mb <= '0; db_pend <= 1'b0;
            ks <= '0; ks_i <= '0; floored <= 1'b0; np_valid <= 1'b0; last_np <= '0;
        end else begin
            aes_start <= 1'b0;
            sh_start  <= 1'b0;
            x_verdict <= 1'b0; x_clear <= 1'b0; x_calib <= 1'b0; x_diag <= 1'b0;
            if (doorbell && !keys_ready) ctl_ignored <= 1'b1;
            else if ((doorbell || db_pend) && keys_ready && !want_ctl) begin
                if (ctl_hold) db_pend <= 1'b1;            // the previous frame still reads mb
                else begin
                    want_ctl <= 1'b1; ack_ready <= 1'b0; mb <= mbox; db_pend <= 1'b0;
                end
            end

            case (j)
            J_IDLE: begin
                if (want_cfg) begin
                    want_cfg <= 1'b0; j <= J_CFG0;
                end else if (want_ctl) begin
                    kind <= K_CTL; cm_key <= k_ctl; j <= J_CMAC_L;
                end else if (want_schr) begin
                    want_schr <= 1'b0; l4 <= last4; wseq <= window_seq; j <= J_FD0;
                end
            end
            // ---------------------------------------------------------- CFG digest
            J_CFG0: begin sh_iv <= C_SHA_H0; sh_blk <= cfg_msg[607:96]; sh_start <= 1'b1;
                          j <= J_CFG0_W; end
            J_CFG0_W: if (sh_done) j <= J_CFG1;
            J_CFG1: begin sh_iv <= sh_hash; sh_blk <= {cfg_msg[95:0], 8'h80, 344'h0, 64'd608};
                          sh_start <= 1'b1; j <= J_CFG1_W; end
            J_CFG1_W: if (sh_done) begin cfg_digest <= sh_hash; j <= J_IDLE; end
            // ---------------------------------------------------------- CMAC (CTL/ACK/SCHR)
            // An aborted op (aes_abort) never signals done: re-issue its block, or the engine
            // would wait forever and no CTL frame (CLEAR included) is served until reset.
            J_CMAC_L: if (aes_gnt && !aes_abort) begin
                aes_key <= cm_key; aes_pt <= '0; aes_start <= 1'b1; j <= J_CMAC_L_W;
            end
            J_CMAC_L_W: if (aes_abort) j <= J_CMAC_L;
            else if (aes_done) begin
                cm_k1 <= dbl(aes_ct); cm_k2 <= dbl(dbl(aes_ct));
                cm_x <= '0; cm_i <= '0; j <= J_CMAC_B;
            end
            J_CMAC_B: if (!aes_abort) begin
                aes_pt <= y; aes_key <= cm_key; aes_start <= 1'b1; j <= J_CMAC_B_W;
            end
            J_CMAC_B_W: if (aes_abort) j <= J_CMAC_B;
            else if (aes_done) begin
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
                        CTL_CALIB:
                          if (!pn_lock || m_arg[95:32] != pnonce || m_arg[25:24] != blk_sel)
                            status <= ST_REFUSED;          // another programming / block size
                          else begin
                            x_calib <= 1'b1; cal_arg <= m_arg; want_cfg <= 1'b1;
                            x_cal_blk <= m_arg[25:24]; x_cal_pnonce <= m_arg[95:32];
                            x_cal_median <= m_arg[255:224]; x_cal_mad <= m_arg[223:192];
                            x_cal_k1 <= m_arg[191:184]; x_cal_w <= m_arg[183:176];
                            x_cal_n <= m_arg[175:168]; x_cal_q <= m_arg[167:160];
                            x_cal_se2 <= m_arg[159:144]; x_cal_sr2 <= m_arg[143:128];
                            x_cal_con <= m_arg[127:96];
                        end
                        // a FLOOR may not race a pending record, change the high word once floored,
                        // or leave the low word at FFFFFFFF: the IV carries counter[31:0] only
                        CTL_FLOOR:
                            if (want_schr || m_arg[223:192] == 32'hFFFF_FFFF
                                || (floored && m_arg[255:224] != counter[63:32]))
                                status <= ST_REFUSED;
                            else begin
                                floored <= 1'b1;
                                if (m_arg[255:192] > counter) counter <= m_arg[255:192];
                            end
                        CTL_NONCE:
                            if (!floored || (np_valid && m_arg[255:168] == last_np)
                                || counter[31:0] == 32'hFFFF_FFFF)
                                status <= ST_REFUSED;      // before any keystream exists
                            else begin
                                nonce <= m_arg[255:128]; frame_ready <= 1'b0;
                                last_np <= m_arg[255:168]; np_valid <= 1'b1;
                            end
                        CTL_DIAG:  begin x_diag <= 1'b1; x_diag_open <= m_arg[248]; end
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
                // refuse is combinational on the x_* pulse, which is high only while wait2 == 2
                if (wait2 == 2'd2 && refuse && status == ST_EXEC) status <= ST_REFUSED;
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
            J_FD1_W: if (sh_done) begin fdig <= sh_hash; ks_i <= '0; j <= J_KS; end
            J_KS: if (aes_gnt && !aes_abort) begin
                aes_key <= k_senc; aes_pt <= {nonce[127:40], c_next[31:0], 5'h0, ks_i};
                aes_start <= 1'b1; j <= J_KS_W;
            end
            J_KS_W: if (aes_abort) j <= J_KS;
            else if (aes_done) begin
                ks[1023 - 128*ks_i -: 128] <= aes_ct;
                if (ks_i == 3'd7) j <= J_SCHR_LATCH;
                else begin ks_i <= ks_i + 3'd1; j <= J_KS; end
            end
            J_SCHR_LATCH: begin
                counter <= c_next;
                frame_body <= {8'd3, 16'(204 + 16), 8'(C_ID_LEN), C_DEVICE_ID,
                               c_next, nonce, cfg_digest, wseq,
                               8'd4, 8'd5, enc_ct,
                               6'h0, controller_state, 7'h0, tamper, failed_unlock_count};
                ks <= '0; aes_key <= '0;
                kind <= K_SCHR; cm_key <= k_schr; j <= J_CMAC_L;
            end
            J_DONE_SCHR: begin frame_ready <= 1'b1; j <= J_IDLE; end
            default: j <= J_IDLE;
            endcase
        end
    end
endmodule
