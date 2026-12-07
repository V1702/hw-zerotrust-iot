// sensor_r3.sv — per-round leakage sensor + RO-PUF counter, over ro_bank_r3.
//
// NO RUNNING READ OF A COUNTER. Sampling a running ring counter in the clk domain tears (several
// skewed bits change per clk; on hw every per-op value was 4621 + k*16384, R3_PUF_LOCK_HANDOFF.md
// section 9). So the two consumers read the counters only when they cannot change:
//
// SENSOR MODE (per-round snapshots, full resolution). The AES core's round_tick (rounds 1..14)
// and its done are window boundaries ("events"). Each event toggles `snap_req`; every ring copies
// its own counter in its own clock domain and acks; when all 16 acks are back the snapshots are
// stable and are read (`srd`), and the 16 deltas (mod 2^CW) against the previous snapshot are
// summed. Event 0 (round 1) is the baseline; events 1..13 (rounds 2..14) close x[0..12]; done
// closes x[13]. So each op yields exactly 14 snapshots x[0..13] (x_valid, x_idx, x), for ops
// flagged `measure` at their start. The rings stay up until the last snapshot is in. FAIL CLOSED:
// an event that finds the previous handshake unfinished (a slow or dead ring) marks the op `bad`
// and every remaining window of it reads 16'hFFFF (saturated; the detector sees an outlier).
//
// PUF MODE (stop-then-read). `puf_start` runs 2^(PUF_LOG2-SUB_LOG2) sub-windows of 2^SUB_LOG2
// clks: before every read the rings are stopped and SETTLE clks elapse, so the static path `cnt`
// is read only while frozen. Each ring's total over 2^PUF_LOG2 running clks lands in `puf_cnt`
// and `puf_done` pulses. One sub-window must advance a ring by < 2^CW counts. A discarded WARM-UP
// sub-window runs first (A-R3-3): it flushes each ring's count-gate synchroniser (ro_bank_r3 `cq`,
// which only moves while its ring runs), so the first counted sub-window does not depend on
// whether the last ring run was a measured op (cq = 0) or a PUF run (cq = 1).
//
// REFERENCE RING (C-08 (b)). Ring N_RO (the 17th) is a differential reference: it is snapshotted
// with the sensing rings (its ack is part of `acked`), but it is NOT in x / B0 and NOT in the PUF
// totals. Its delta over the same windows is summed per op into `ref_tot` (cleared at the op's
// start; held at 0 once the op fails closed, so the reference can never cancel a fail-closed
// 16'hFFFF). r3_core feeds the detector B0 - 16 * ref_tot (one ring against sixteen). In PUF mode
// its count over every counted sub-window is read at the same stop-then-read point as the PUF
// rings and handed out as ref_smp / ref_sub (r3_core's nonce source; jitter, not a PUF response).
`timescale 1ns/1ps

module sensor_r3 #(
    parameter int N_RO     = 16,             // sensing / PUF rings; NR = N_RO + 1 with the reference
    parameter int CW       = 14,
    parameter int PUF_LOG2 = 18,
    parameter int SUB_LOG2 = 10,
    parameter int SETTLE   = 4,
    localparam int NR      = N_RO + 1        // + the reference ring (declared before the ports use it)
) (
    input  logic               clk,
    input  logic               rst_n,
    input  logic [NR*CW-1:0]   cnt,          // static path (read only while stopped + settled)
    output logic               snap_req,
    input  logic [NR*CW-1:0]   snap,
    input  logic [NR-1:0]      snap_ack,     // ring N_RO = the reference ring
    output logic               ring_en,
    // sensor mode
    input  logic               op_start,     // a measured op starts (aes start, measure=1)
    input  logic               round_tick,
    input  logic               op_done,
    input  logic               op_abort,     // zeroize: drop the op's partial vector
    output logic               x_valid,
    output logic [3:0]         x_idx,        // 0..13
    output logic [15:0]        x,
    output logic [17:0]        ref_tot,      // reference-ring count over this op's windows
    output logic               ref_smp,      // PUF mode: one stopped + settled reference-ring read
    output logic [CW-1:0]      ref_sub,      // ... its count over the last sub-window (nonce input)
    // PUF mode
    input  logic               puf_start,
    input  logic               puf_clr,      // zeroize the raw totals (after the KDF)
    output logic               puf_busy,
    output logic               puf_done,
    output logic [N_RO*32-1:0] puf_cnt
);
    localparam int NSUB_LOG2 = PUF_LOG2 - SUB_LOG2;
    localparam int SW        = (SETTLE < 2) ? 2 : $clog2(SETTLE + 1);
    if (SUB_LOG2 > PUF_LOG2 || SETTLE < 3) begin : g_bad_params
        $error("sensor_r3: need SUB_LOG2 <= PUF_LOG2 and SETTLE >= 3 (ring stop + 2-FF sync)");
    end

    // ================================================================= sensor mode
    logic               meas, op_ring, bad;
    logic [3:0]         k;                    // events seen in this op
    logic               pend, pend_close, pend_done, pend_drop;
    logic [3:0]         pend_k;
    logic               got, got_close, got_done;
    logic [3:0]         got_k;
    logic [NR*CW-1:0]   srd, sprev;
    logic [5:0]         age;                  // clks the outstanding request has waited
    wire                acked = (snap_ack == {NR{snap_req}});
    wire                ev_tick = round_tick && meas;
    wire                ev_done = op_done && meas;
    wire                ev = ev_tick || ev_done;
    logic [2:0]         pst;
    logic               pmode;
    wire                op_go = op_start && !pmode && pst == 3'd0;     // a measured op starts
    // an event that finds the previous handshake unfinished emits 16'hFFFF itself (fail closed)
    wire                fail_emit = ev && !op_abort && !op_go && (pend || !acked || bad) && k != 0;

    logic [CW+4:0] dsum;                      // sum of the 16 snapshot deltas
    always_comb begin
        dsum = '0;
        for (int i = 0; i < N_RO; i++)
            dsum = dsum + (CW+5)'(CW'(srd[i*CW +: CW] - sprev[i*CW +: CW]));
    end
    wire [15:0] dsat = (dsum > (CW+5)'(16'hFFFF)) ? 16'hFFFF : dsum[15:0];
    wire [CW-1:0] rdelta = CW'(srd[N_RO*CW +: CW] - sprev[N_RO*CW +: CW]);

    // ================================================================= PUF mode
    localparam logic [2:0] P_IDLE = 3'd0, P_S0 = 3'd1, P_RUN = 3'd2, P_STOP = 3'd3;
    logic                pring, preq;
    logic [SW-1:0]       sc;
    logic [SUB_LOG2-1:0] sw;
    logic [NSUB_LOG2:0]  sub;
    logic [NR*CW-1:0]    pprev;
    logic                pwarm;                    // the running sub-window is the warm-up

    assign ring_en  = op_ring | pring;
    assign puf_busy = pmode;

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            meas <= 1'b0; op_ring <= 1'b0; bad <= 1'b0; k <= '0; snap_req <= 1'b0;
            pend <= 1'b0; pend_close <= 1'b0; pend_done <= 1'b0; pend_drop <= 1'b0; pend_k <= '0;
            got <= 1'b0; got_close <= 1'b0; got_done <= 1'b0; got_k <= '0;
            srd <= '0; sprev <= '0; age <= '0;
            x_valid <= 1'b0; x_idx <= '0; x <= '0; ref_tot <= '0;
            ref_smp <= 1'b0; ref_sub <= '0;
            pst <= P_IDLE; pmode <= 1'b0; pring <= 1'b0; preq <= 1'b0; sc <= '0; sw <= '0;
            sub <= '0; pprev <= '0; puf_done <= 1'b0; puf_cnt <= '0; pwarm <= 1'b0;
        end else begin
            x_valid  <= 1'b0;
            puf_done <= 1'b0;
            ref_smp  <= 1'b0;
            got      <= 1'b0;

            // ---- op bookkeeping
            if (op_abort) begin
                meas <= 1'b0; bad <= 1'b0; k <= '0;
                if (pend) pend_drop <= 1'b1;            // its snapshot is still awaited, then dropped
            end else if (op_go) begin
                meas <= 1'b1; op_ring <= 1'b1; bad <= 1'b0; k <= '0; ref_tot <= '0;
            end else if (ev) begin
                if (ev_done) meas <= 1'b0;
                if (k != 4'd14 || ev_done) k <= k + 4'd1;
                if (pend || !acked || bad) begin
                    // previous handshake unfinished: fail closed for the rest of the op
                    bad <= 1'b1;
                    if (k != 0) begin
                        x_valid <= 1'b1; x <= 16'hFFFF;
                        x_idx   <= ev_done ? 4'd13 : k - 4'd1;
                    end
                end else if (k < 4'd14 || ev_done) begin
                    snap_req   <= ~snap_req;
                    pend       <= 1'b1;
                    pend_close <= (k != 0);
                    pend_done  <= ev_done;
                    pend_k     <= ev_done ? 4'd14 : k;
                    pend_drop  <= 1'b0;
                    age        <= '0;
                end
            end

            // ---- handshake completion: the snapshots are stable now -> read them
            if (pend) begin
                age <= age + 6'd1;
                if (acked) begin
                    pend <= 1'b0; srd <= snap;
                    got <= !pend_drop; got_close <= pend_close; got_done <= pend_done;
                    got_k <= pend_k;
                end else if (&age && !meas) begin
                    pend <= 1'b0;                          // abandoned (ring dead): rings may stop
                end
            end
            if (got && got_close && fail_emit) begin
                got <= 1'b1;                               // same clk as a fail-path x: emit next clk
            end else if (got) begin
                sprev <= srd;
                if (got_close) begin
                    x_valid <= 1'b1; x <= bad ? 16'hFFFF : dsat;
                    ref_tot <= bad ? '0 : ref_tot + 18'(rdelta);
                    x_idx   <= got_done ? 4'd13 : got_k - 4'd1;
                end
            end
            if (bad) ref_tot <= '0;                    // last: wins over a same-clk add
            // rings stay up until the op's last snapshot is in
            if (op_ring && !meas && !pend && !op_go)
                op_ring <= 1'b0;

            // ---- PUF: stop-then-read sub-windows (exclusive with measured ops)
            if (puf_start) preq <= 1'b1;
            case (pst)
                P_IDLE: begin
                    if (puf_clr) begin puf_cnt <= '0; pprev <= '0; end    // raw counts die with the KDF
                    if ((preq || puf_start) && !meas && !op_ring && !op_go) begin
                        preq <= 1'b0; pmode <= 1'b1; pring <= 1'b0; sc <= SW'(SETTLE);
                        pst <= P_S0;
                    end
                end
                P_S0: begin                                // rings off + settled: baseline read
                    if (sc != 0) sc <= sc - 1'b1;
                    else begin
                        pprev <= cnt; puf_cnt <= '0; sub <= '0; sw <= '0; pring <= 1'b1;
                        pwarm <= 1'b1; pst <= P_RUN;
                    end
                end
                P_RUN: begin
                    if (&sw) begin pring <= 1'b0; sc <= SW'(SETTLE); pst <= P_STOP; end
                    else sw <= sw + 1'b1;
                end
                P_STOP: begin                              // static read: rings off >= SETTLE clks
                    if (sc != 0) sc <= sc - 1'b1;
                    else if (pwarm) begin               // warm-up done: re-baseline only
                        pwarm <= 1'b0; pprev <= cnt; sw <= '0; pring <= 1'b1; pst <= P_RUN;
                    end else begin
                        for (int i = 0; i < N_RO; i++)
                            puf_cnt[32*i +: 32] <= puf_cnt[32*i +: 32]
                                + 32'(CW'(cnt[i*CW +: CW] - pprev[i*CW +: CW]));
                        // C-08 (d): the reference ring's sub-window count, read on the same
                        // stopped + settled static path (never a running read)
                        ref_smp <= 1'b1;
                        ref_sub <= CW'(cnt[N_RO*CW +: CW] - pprev[N_RO*CW +: CW]);
                        pprev <= cnt;
                        if (sub == (NSUB_LOG2+1)'((1 << NSUB_LOG2) - 1)) begin
                            pmode <= 1'b0; puf_done <= 1'b1; pst <= P_IDLE;
                        end else begin
                            sub <= sub + 1'b1; sw <= '0; pring <= 1'b1; pst <= P_RUN;
                        end
                    end
                end
                default: pst <= P_IDLE;
            endcase
        end
    end
endmodule
