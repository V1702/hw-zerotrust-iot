// aes256_r3.sv — AES-256 encrypt core for R3: on-the-fly key schedule, per-round tick,
// round hold, one-cycle zeroize, and the countermeasure (CM) datapath.
//
// KEY SCHEDULE ON THE FLY. `kreg` holds the 8-word window {w[4r] .. w[4r+7]}; round key r
// is its upper 128 bits (the IN-USE ROUND KEY). After each real round the window advances
// 4 words: w[i] = w[i-8] ^ T(w[i-1]) with T = SubWord(RotWord(.)) ^ Rcon(i/8) when i%8 == 0
// and SubWord(.) when i%8 == 4. There is no other copy of the key inside the core.
//
// TIMING. Round 0 (AddRoundKey) on `start`; rounds 1..14 follow, each committed on the
// first cycle of a HOLD-cycle window. `round_tick` pulses on that commit cycle for rounds
// 1..14 (14 ticks per op) — the sensor snapshots between consecutive ticks and after the
// last one (see sensor_r3). `done` pulses one cycle after round 14's window ends.
//
// CM DATAPATH (cm_mode = 1). Before every real round 1..14 the core runs D dummy rounds,
// D = lfsr[1:0] (0..3), on a DECOY state register `dst` with a DECOY round key `dk`
// (both reloaded from `lfsr_seed` at start). A dummy round drives the SAME round-function
// logic (the input muxes select dst/dk) and has the same HOLD; `st` and `kreg` do not move
// during it, and no round_tick is emitted. `dummies` counts the dummy rounds of the last op.
//
// REAL-ROUND STROBE (A-R3-3). `real_rnd` is high exactly during the HOLD cycles of a REAL
// round's window (round 1..14, never a dummy). It gates the RO counters (r3_core -> ro_bank_r3
// count_en), so each sensor window sums the same HOLD cycles of one real round in both modes.
// It is a P2 secret: it must reach no read path (it would mark the dummy rounds).
//
// ZEROIZE. `zeroize` (level) clears kreg, st, dst, dk and ct in the cycle it is seen and
// aborts any op (no `done`). While it is high `start` is ignored.
`timescale 1ns/1ps
`include "crypto/aes_pkg.sv"

module aes256_r3
  import aes_pkg::*;
#(
    parameter int HOLD = 8                     // cycles per round window (>= 1)
) (
    input  logic         clk,
    input  logic         rst_n,
    input  logic         start,
    input  logic [255:0] key,
    input  logic [127:0] pt,
    input  logic         cm_mode,              // sampled at start
    input  logic [127:0] lfsr_seed,            // decoy state/key and dummy-count source
    input  logic         zeroize,
    output logic [127:0] ct,
    output logic         done,                 // 1-cycle pulse
    output logic         busy,
    output logic         round_tick,           // 1-cycle pulse per real round 1..14
    output logic [3:0]   round_idx,            // the round just committed (valid with tick)
    output logic [5:0]   dummies,              // dummy rounds in the last/current op
    output logic         real_rnd,             // a REAL round's window is running (A-R3-3; secret)
    output logic         rk_loaded             // |kreg: a round key is in the core (1 bit, no key bits)
`ifdef R3_FORMAL
    , output logic [127:0] f_st, f_dst, f_dk    // formal observation only (never built)
`endif
);
    localparam int HW = (HOLD <= 1) ? 1 : $clog2(HOLD);

    logic [255:0] kreg;
    logic [127:0] st, dst, dk;
    logic [3:0]   rnd;                         // next real round to run (1..14)
    logic [HW-1:0] hold;
    logic [1:0]   dleft;                       // dummy rounds still to run before `rnd`
    logic         cm, active, in_dummy, fin;
    logic [15:0]  lf;                          // dummy-count LFSR

    wire [127:0] rk_now   = kreg[255:128];
    wire [127:0] rf_state = in_dummy ? dst : st;
    wire [127:0] rf_key   = in_dummy ? dk  : rk_now;
    wire         last     = (rnd == 4'd14);
    wire [127:0] sr_sb    = shift_rows(sub_bytes(rf_state));
    wire [127:0] rf_out   = ((last && !in_dummy) ? sr_sb : mix_columns(sr_sb)) ^ rf_key;

    // key-window advance after real round `rnd` (round r used words 4r..4r+3)
    function automatic logic [255:0] advance(input logic [255:0] k, input logic [3:0] r);
        logic [31:0] w [8];
        logic [31:0] t, n0, n1, n2, n3;
        for (int i = 0; i < 8; i++) w[i] = k[255 - 32*i -: 32];
        // the first new word index is 4r+8: i%8 == 0 when r is even
        // rcon(r/2 + 1) = x^(r/2) = 1 << r[3:1] (no GF reduction below n = 9); a constant shift,
        // because yosys rejects aes_pkg::rcon's loop with a variable bound
        if (r[0] == 1'b0) t = sub_word(rot_word(w[7])) ^ {8'h01 << r[3:1], 24'h0};
        else              t = sub_word(w[7]);
        n0 = w[0] ^ t; n1 = w[1] ^ n0; n2 = w[2] ^ n1; n3 = w[3] ^ n2;
        return {w[4], w[5], w[6], w[7], n0, n1, n2, n3};
    endfunction

    wire lf_fb = lf[15] ^ lf[13] ^ lf[12] ^ lf[10];

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            kreg <= '0; st <= '0; dst <= '0; dk <= '0; ct <= '0;
            rnd <= '0; hold <= '0; dleft <= '0; cm <= 1'b0; active <= 1'b0;
            in_dummy <= 1'b0; fin <= 1'b0; done <= 1'b0; round_tick <= 1'b0;
            round_idx <= '0; dummies <= '0; lf <= 16'hACE1;
        end else if (zeroize) begin
            kreg <= '0; st <= '0; dst <= '0; dk <= '0; ct <= '0;
            active <= 1'b0; in_dummy <= 1'b0; fin <= 1'b0; done <= 1'b0;
            round_tick <= 1'b0; hold <= '0; dleft <= '0;
        end else begin
            done       <= 1'b0;
            round_tick <= 1'b0;
            if (!active && !fin) begin
                if (start) begin
                    // round 0: AddRoundKey with w[0..3], then advance the window
                    st       <= pt ^ key[255:128];
                    kreg     <= advance(key, 4'd0);
                    rnd      <= 4'd1;
                    cm       <= cm_mode;
                    dst      <= lfsr_seed;
                    dk       <= {lfsr_seed[63:0], lfsr_seed[127:64]};
                    lf       <= (lfsr_seed[15:0] == 16'h0) ? 16'hACE1 : lfsr_seed[15:0];
                    dleft    <= cm_mode ? lfsr_seed[17:16] : 2'd0;
                    in_dummy <= cm_mode && (lfsr_seed[17:16] != 2'd0);
                    dummies  <= '0;
                    hold     <= '0;
                    active   <= 1'b1;
                end
            end else if (active) begin
                if (hold == HW'(0)) begin
                    // commit one round (dummy or real) at the start of its window
                    if (in_dummy) begin
                        dst     <= rf_out;
                        dummies <= dummies + 6'd1;
                    end else begin
                        st         <= rf_out;
                        round_tick <= 1'b1;
                        round_idx  <= rnd;
                        if (!last) kreg <= advance(kreg, rnd);
                    end
                end
                if (hold == HW'(HOLD - 1)) begin
                    hold <= '0;
                    // window over: choose what runs next
                    if (in_dummy) begin
                        dleft    <= dleft - 2'd1;
                        in_dummy <= (dleft != 2'd1);
                    end else if (last) begin
                        active <= 1'b0;
                        fin    <= 1'b1;
                    end else begin
                        rnd      <= rnd + 4'd1;
                        lf       <= {lf[14:0], lf_fb};
                        dleft    <= cm ? lf[1:0] : 2'd0;
                        in_dummy <= cm && (lf[1:0] != 2'd0);
                    end
                end else begin
                    hold <= hold + HW'(1);
                end
            end else if (fin) begin
                fin  <= 1'b0;
                ct   <= st;
                done <= 1'b1;
                kreg <= '0;                    // the round key leaves the core with the op
            end
        end
    end

    assign busy = active | fin;
    assign real_rnd = active && !in_dummy;

    assign rk_loaded = |kreg;
`ifdef R3_FORMAL
    assign f_st = st; assign f_dst = dst; assign f_dk = dk;
`endif
endmodule
