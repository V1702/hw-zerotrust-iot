// hkdf_r3.sv — on-chip HKDF-SHA256 for R3 (18 SHA-256 compressions, its OWN SHA core).
//
//   IKM  = puf_response (3 B) || SECOND_SECRET_TEST (32 B)      [seam R10: BBRAM key]
//   PRK  = HMAC-SHA256(salt = "ZTIOT-R2-KDF-v1", IKM)            2 compressions (salt midstates
//                                                                 are constants, r3_consts.svh)
//   OKM_l = HMAC-SHA256(PRK, label "/" device_id 0x01)           4 compressions per label
//   labels: ztiot/r3-aes -> k_aes, ztiot/schr-v3-mac -> k_schr, ztiot/r3-ctl -> k_ctl,
//           ztiot/schr-v3-enc -> k_senc  (A-R3-2: SCHR v3 MAC and CTR keys, never one key for both)
//
// One 32-byte output block per label = HKDF-Expand with L = 32 (T(1) only), identical to
// cryptography's HKDF(length=32). This SHA instance and every intermediate (prk, ms, tmp)
// feed ONLY the key outputs; at the end they are cleared, the SHA core is cleared, and the
// response input is no longer needed (the caller clears it). k_* are written once per run.
// zeroize_aes (ALARM/REVOKED) clears k_aes AND, as defense in depth, prk/ms/tmp and the SHA
// core again, so a skipped last-step clear cannot carry a secret into ALARM.
`timescale 1ns/1ps
`include "security_pkg.sv"

module hkdf_r3
  import security_pkg::*;
(
    input  logic         clk,
    input  logic         rst_n,
    input  logic         start,
    input  logic [23:0]  response,
    output logic [255:0] k_aes,
    output logic [255:0] k_schr,
    output logic [255:0] k_ctl,
    output logic [255:0] k_senc,
    output logic         busy,
    output logic         done,              // 1-cycle pulse; k_* valid from this cycle
    input  logic         zeroize_aes        // clears k_aes + intermediates (ALARM); k_schr/k_ctl/k_senc kept
);
`include "r3_consts.svh"

    localparam logic [63:0] LEN_IKM = 64'd792;     // (64 + 35) * 8
    localparam logic [63:0] LEN_96  = 64'd768;     // (64 + 32) * 8

    logic [255:0] prk, ms, tmp;
    logic [4:0]   step;                             // 0..17
    logic         run, wait_sha, sha_start, sha_clear;
    logic [511:0] blk;
    logic [255:0] iv, hash;
    logic         sha_done;

    // Defense in depth: zeroize also clears the SHA core (hash, state, schedule) through its own
    // term, independent of the last-step sha_clear register, so a skipped last-step clear
    // cannot leave key-derived bits in the core during ALARM / REVOKED.
    sha256_r3 u_sha (.clk, .rst_n, .start(sha_start), .block(blk), .iv,
                     .clear(sha_clear || zeroize_aes), .hash, .done(sha_done));

    // label of steps 2..17: (step - 2) / 4 ; phase within the label: (step - 2) % 4
    wire [4:0] s2    = step - 5'd2;
    wire [1:0] lab   = s2[3:2];
    wire [1:0] phase = s2[1:0];

    function automatic logic [511:0] info_blk(input logic [1:0] l);
        case (l)
            2'd0:    return C_INFO_BLK_AES;
            2'd1:    return C_INFO_BLK_SCHR;
            2'd2:    return C_INFO_BLK_CTL;
            default: return C_INFO_BLK_SENC;
        endcase
    endfunction

    always_comb begin
        iv  = C_SHA_H0;
        blk = '0;
        if (step == 5'd0) begin
            iv  = C_MS_SALT_IPAD;
            blk = {response, C_SECOND_SECRET_TEST, 8'h80, 160'h0, LEN_IKM};
        end else if (step == 5'd1) begin
            iv  = C_MS_SALT_OPAD;
            blk = {tmp, 8'h80, 184'h0, LEN_96};
        end else begin
            case (phase)
                2'd0: begin iv = C_SHA_H0; blk = {prk ^ {32{8'h36}}, {32{8'h36}}}; end
                2'd1: begin iv = ms;       blk = info_blk(lab);                     end
                2'd2: begin iv = C_SHA_H0; blk = {prk ^ {32{8'h5c}}, {32{8'h5c}}}; end
                default: begin iv = ms;    blk = {tmp, 8'h80, 184'h0, LEN_96};      end
            endcase
        end
    end

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            prk <= '0; ms <= '0; tmp <= '0; step <= '0; run <= 1'b0; wait_sha <= 1'b0;
            sha_start <= 1'b0; sha_clear <= 1'b0; done <= 1'b0;
            k_aes <= '0; k_schr <= '0; k_ctl <= '0; k_senc <= '0;
        end else begin
            sha_start <= 1'b0;
            sha_clear <= 1'b0;
            done      <= 1'b0;
            if (zeroize_aes) begin
                k_aes <= '0;
                prk <= '0; ms <= '0; tmp <= '0;     // defense in depth (also cleared at the last step, 17)
            end
            if (!run) begin
                if (start) begin
                    run <= 1'b1; step <= '0; wait_sha <= 1'b0;
                    if (!zeroize_aes) k_aes <= '0;      // re-derived below
                    k_schr <= '0; k_ctl <= '0; k_senc <= '0;
                end
            end else if (!wait_sha) begin
                sha_start <= 1'b1;
                wait_sha  <= 1'b1;
            end else if (sha_done) begin
                wait_sha <= 1'b0;
                if (step == 5'd0) tmp <= hash;
                else if (step == 5'd1) prk <= hash;
                else case (phase)
                    2'd0, 2'd2: ms  <= hash;
                    2'd1:       tmp <= hash;
                    default: begin
                        case (lab)
                            2'd0:    if (!zeroize_aes) k_aes <= hash;
                            2'd1:    k_schr <= hash;
                            2'd2:    k_ctl  <= hash;
                            default: k_senc <= hash;
                        endcase
                    end
                endcase
                if (step == 5'd17) begin
                    run <= 1'b0; done <= 1'b1;
                    prk <= '0; ms <= '0; tmp <= '0; sha_clear <= 1'b1;
                end else begin
                    step <= step + 5'd1;
                end
            end
        end
    end

    assign busy = run;
endmodule
