// fsm_r3.sv — the device side of the trust table, with real teeth (Claim 1, Claim 7).
//
//   BOOT --helper written--> PUF_READ --puf done--> KDF --kdf done--> UNCAL (first boot)
//                                                              \--> DEGRADED (after a CLEAR)
//   UNCAL     --calibrated--------------------------------> TRUSTED
//   TRUSTED   --margin_q | verdict DEGRADED---------------> DEGRADED
//   DEGRADED  --verdict TRUSTED, calibrated---------------> TRUSTED
//   TRUSTED, DEGRADED, QUARANTINED, UNCAL --both rungs----> ALARM
//   ALARM     --authenticated CLEAR-----------------------> PUF_READ (re-read, re-derive)
//   any operational state --verdict QUARANTINED----------> QUARANTINED (not from ALARM)
//   QUARANTINED --verdict TRUSTED, calibrated-------------> TRUSTED
//   (a TRUSTED verdict while uncalibrated is acked REFUSED in every operational state: BUGS_FIXED R3)
//   any state --verdict REVOKED---------------------------> REVOKED (terminal until power-off)
//   An alarm (both rungs) outranks every verdict in the same cycle.
//
// TEETH, all registered here and asserted in formal (P1, P6):
//   out_open   = (TRUSTED AND calibrated) OR (DEGRADED AND con_ok): the only states whose
//                ciphertext leaves the chip, never without a loaded calibration (no verdict opens
//                it), and in the CM state DEGRADED never without a loaded CM-on centre c_on (A-R3-5)
//   clear_hist = COMBINATIONAL on the transition into TRUSTED (and ALARM -> PUF_READ), so the
//                detector forgets its history, margin_q included, at the same clock edge the
//                state becomes TRUSTED (A-R3-4 (a): a registered clear let a latched margin_q
//                bounce an executed VERDICT TRUSTED straight back to DEGRADED)
//   run_data   = state in {UNCAL, TRUSTED, DEGRADED, QUARANTINED}: data ops may start
//   zero_aes   = state in {ALARM, REVOKED}: the data key is held at zero
//   aes_zap    = 1-cycle pulse on ALARM / REVOKED entry: aborts the op in flight and clears
//                the in-use round key, the state and the ciphertext register of the core
//   cm_mode    = state in {DEGRADED, ALARM, QUARANTINED, REVOKED}: the dummy-round datapath
//   quiet      = state == PUF_READ: AES data ops and the co-tenant stimulus are forced off
`timescale 1ns/1ps

module fsm_r3 (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       helper_set,          // helper written and valid (level, locked)
    input  logic       puf_done,
    input  logic       kdf_done,
    input  logic       calibrated,
    input  logic       con_ok,              // detector: calibrated AND a CM-on centre is loaded
    input  logic       both,                // detector: both rungs this op (1-cycle)
    input  logic       margin_q,            // detector: margin quarantine (level)
    input  logic       x_verdict,
    input  logic [7:0] x_verdict_code,      // 0 TRUSTED 1 DEGRADED 2 QUARANTINED 3 REVOKED
    input  logic       x_clear,
    output logic [3:0] state,
    output logic       puf_start,
    output logic       kdf_start,
    output logic       clear_hist,
    output logic       out_open,
    output logic       run_data,
    output logic       zero_aes,
    output logic       aes_zap,
    output logic       cm_mode,
    output logic       quiet,
    output logic       alarm_entry,         // 1-cycle (timestamps)
    output logic       refuse               // the verdict/clear in flight does nothing now
);
    localparam logic [3:0] S_BOOT = 4'd0, S_PUF = 4'd1, S_KDF = 4'd2, S_UNCAL = 4'd3,
                           S_TRUSTED = 4'd4, S_DEGRADED = 4'd5, S_ALARM = 4'd6,
                           S_QUAR = 4'd7, S_REVOKED = 4'd8;
    localparam logic [7:0] V_TRUSTED = 8'd0, V_DEGRADED = 8'd1, V_QUAR = 8'd2, V_REVOKED = 8'd3;

    logic       rederive;
    logic [3:0] nstate;

    wire operational = (state == S_UNCAL) || (state == S_TRUSTED) || (state == S_DEGRADED)
                    || (state == S_QUAR);
    wire v_rev = x_verdict && x_verdict_code == V_REVOKED;
    wire v_q   = x_verdict && x_verdict_code == V_QUAR;
    wire v_t   = x_verdict && x_verdict_code == V_TRUSTED;
    wire v_d   = x_verdict && x_verdict_code == V_DEGRADED;

    always_comb begin
        nstate = state;
        refuse = 1'b0;
        case (state)
            S_BOOT:     if (helper_set) nstate = S_PUF;
            S_PUF:      if (puf_done) nstate = S_KDF;
            S_KDF:      if (kdf_done) nstate = rederive ? S_DEGRADED : S_UNCAL;
            S_UNCAL:    if (both) nstate = S_ALARM;
                        else if (v_rev) nstate = S_REVOKED;
                        else if (v_q) nstate = S_QUAR;
                        else if (calibrated) nstate = S_TRUSTED;
            S_TRUSTED:  if (both) nstate = S_ALARM;
                        else if (v_rev) nstate = S_REVOKED;
                        else if (v_q) nstate = S_QUAR;
                        else if (v_d || margin_q) nstate = S_DEGRADED;
            S_DEGRADED: if (both) nstate = S_ALARM;
                        else if (v_rev) nstate = S_REVOKED;
                        else if (v_q) nstate = S_QUAR;
                        else if (v_t && calibrated) nstate = S_TRUSTED;
            S_QUAR:     if (both) nstate = S_ALARM;
                        else if (v_rev) nstate = S_REVOKED;
                        else if (v_t && calibrated) nstate = S_TRUSTED;
            S_ALARM:    if (v_rev) nstate = S_REVOKED;
                        else if (x_clear) nstate = S_PUF;
            S_REVOKED:  nstate = S_REVOKED;
            default:    nstate = S_ALARM;          // an illegal encoding fails closed
        endcase
        // a control frame that cannot act in this state is acked REFUSED
        if (x_verdict && !(operational || state == S_ALARM)) refuse = 1'b1;
        if (x_verdict && state == S_ALARM && !v_rev) refuse = 1'b1;
        if (x_clear && state != S_ALARM) refuse = 1'b1;
        if (v_t && !calibrated && operational) refuse = 1'b1;
        if (state == S_REVOKED && (x_verdict || x_clear)) refuse = 1'b1;
    end

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            state <= S_BOOT; rederive <= 1'b0; puf_start <= 1'b0; kdf_start <= 1'b0;
            aes_zap <= 1'b0; alarm_entry <= 1'b0;
        end else begin
            state       <= nstate;
            puf_start   <= (nstate == S_PUF) && (state != S_PUF);
            kdf_start   <= (nstate == S_KDF) && (state != S_KDF);
            aes_zap     <= ((nstate == S_ALARM) || (nstate == S_REVOKED)) && (nstate != state);
            alarm_entry <= (nstate == S_ALARM) && (state != S_ALARM);
            if (state == S_ALARM && nstate == S_PUF) rederive <= 1'b1;
            else if (state == S_KDF && nstate != S_KDF) rederive <= 1'b0;
        end
    end

    assign clear_hist = ((nstate == S_TRUSTED) && (state != S_TRUSTED))
                     || ((nstate == S_PUF) && (state == S_ALARM));
    assign out_open = ((state == S_TRUSTED) && calibrated) || ((state == S_DEGRADED) && con_ok);
    assign run_data = operational;
    assign zero_aes = (state == S_ALARM) || (state == S_REVOKED);
    assign cm_mode  = (state == S_DEGRADED) || (state == S_ALARM) || (state == S_QUAR)
                   || (state == S_REVOKED);
    assign quiet    = (state == S_PUF);
endmodule
