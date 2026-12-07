// fd_top.sv — RTL-SIM wrapper only: fsm_r3 + detector_r3 wired as in r3_core (A-R3-4 (a)/(e) bench,
// vlsi/r3/tb/test_fd.py). Never built.
`timescale 1ns/1ps

module fd_top (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        helper_set, puf_done, kdf_done,
    input  logic        x_verdict, x_clear,
    input  logic [7:0]  x_verdict_code,
    input  logic        cal_load,
    input  logic [31:0] cal_median, cal_mad, cal_con,
    input  logic [7:0]  cal_k1, cal_w, cal_n, cal_q,
    input  logic [15:0] cal_se2, cal_sr2,
    input  logic        v_valid, v_cm,
    input  logic [31:0] b0,
    input  logic [5:0]  v_t,
    output logic [3:0]  state,
    output logic        margin_q, calibrated, con_ok, out_open, cm_mode, judged, clear_hist,
    output logic [7:0]  dbg_wpos, dbg_mwin,
    output logic [31:0] dbg_hist
);
    logic both, op_hit, op_det, puf_start, kdf_start, run_data, zero_aes, aes_zap, quiet, alarm_entry, refuse;
    logic ev_push, ev_cm, ev_r1, ev_blk, ev_mq;
    logic [5:0] ev_t;
    logic signed [23:0] ev_d;
    logic signed [27:0] ev_s;
    logic [30:0] ev_v;
    logic [1:0] det_state, severity;
    logic [31:0] thr, last_dev;
    detector_r3 u_det (.clk, .rst_n, .cal_load, .cal_median, .cal_mad, .cal_k1, .cal_w, .cal_n, .cal_q,
        .cal_se2, .cal_sr2, .cal_con, .v_valid, .b0, .v_cm, .v_t, .clear_hist, .blk_sel(2'd0), .calibrated, .con_ok,
        .judged, .both, .op_hit, .op_det, .det_state, .severity, .margin_q, .thr, .last_dev,
        .dbg_hist, .dbg_wpos, .dbg_mwin, .ev_push, .ev_cm, .ev_r1, .ev_blk, .ev_mq, .ev_t, .ev_d, .ev_s, .ev_v);
    fsm_r3 u_fsm (.clk, .rst_n, .helper_set, .puf_done, .kdf_done, .calibrated, .con_ok, .both, .margin_q,
        .x_verdict, .x_verdict_code, .x_clear, .state, .puf_start, .kdf_start, .clear_hist, .out_open,
        .run_data, .zero_aes, .aes_zap, .cm_mode, .quiet, .alarm_entry, .refuse);
endmodule
