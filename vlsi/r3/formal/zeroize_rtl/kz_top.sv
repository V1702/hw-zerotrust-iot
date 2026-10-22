// kz_top.sv — real-RTL zeroize harness, NO key-source cut: the real fsm_r3 + the r3_core KDF
// glue (kdf_pending) + the real hkdf_r3 / sha256_r3. The secret-clear assertion lives in the
// generated hkdf_r3 variant (gen_variants.py); this top adds the glue check and the ALARM cover.
module kz_top (input logic clk, rst_n, helper_set, puf_done, calibrated, both, margin_q,
               x_verdict, x_clear, input logic [7:0] x_verdict_code, input logic [23:0] response);
    logic [3:0] state; logic puf_start, kdf_start, clear_hist, out_open, run_data, zero_aes,
                aes_zap, cm_mode, quiet, alarm_entry, refuse;
    logic [255:0] k_aes, k_schr, k_ctl, k_senc; logic kdf_busy, kdf_done, kdf_pending;
    wire kdf_go = kdf_pending && !kdf_busy;
    hkdf_r3 u_kdf (.clk, .rst_n, .start(kdf_go), .response, .k_aes, .k_schr, .k_ctl, .k_senc,
                   .busy(kdf_busy), .done(kdf_done), .zeroize_aes(zero_aes));
    always_ff @(posedge clk or negedge rst_n)
        if (!rst_n) kdf_pending <= 1'b0;
        else begin if (kdf_start) kdf_pending <= 1'b1; if (kdf_go) kdf_pending <= 1'b0; end
    fsm_r3 u_fsm (.clk, .rst_n, .helper_set, .puf_done, .kdf_done, .calibrated, .both, .margin_q,
        .x_verdict, .x_verdict_code, .x_clear, .state, .puf_start, .kdf_start, .clear_hist,
        .out_open, .run_data, .zero_aes, .aes_zap, .cm_mode, .quiet, .alarm_entry, .refuse);
    initial assume (!rst_n);                                    // the ONLY assume of this model
    always_comb if (rst_n && zero_aes) assert (!kdf_pending);
    // reachability: the real KDF completes and the FSM then enters ALARM
    always_comb if (rst_n) cover (state == 4'd6);
endmodule
