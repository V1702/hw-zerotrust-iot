// xadc_r3.sv — C-08 (a): XADC die temperature, read by the core over the DRP (not only by JTAG).
//
// The XADC runs in single-channel continuous mode on the temperature channel (INIT_40 CH = 0,
// INIT_41 SEQ = 0011, every alarm disabled), ADCCLK = DCLK / 4 (6.25 MHz at the 25 MHz core
// clock, inside the 1..26 MHz range). On each end of conversion the DRP reads status register
// 0x00 (temperature); `temp` = DO[15:4] (12-bit code, T = code * 503.975 / 4096 - 273.15 degC,
// LSB 0.1230 degC) and `t_cnt` counts completed reads (wraps), so a reader can tell a stale value.
// Everything here is in the core clock domain (DCLK = clk): no crossing.
//
// JTAG hw_sysmon and this DRP share the XADC: a measurement must not run with JTAG polling on.
//
// R3_SIM: no XADC primitive. A model returns a fixed code (0x9C4, ~30 degC) and steps t_cnt every
// 64 clks, so the register path is simulated; the primitive's behaviour is NOT (MEASURED-HW, L-07).
`timescale 1ns/1ps

module xadc_r3 (
    input  logic        clk,
    input  logic        rst_n,
    output logic [11:0] temp,
    output logic [15:0] t_cnt
);
`ifdef R3_SIM
    logic [5:0] div;
    always_ff @(posedge clk or negedge rst_n)
        if (!rst_n) begin div <= '0; temp <= '0; t_cnt <= '0; end
        else begin
            div <= div + 6'd1;
            if (&div) begin temp <= 12'h9C4; t_cnt <= t_cnt + 16'd1; end
        end
`else
    logic        eoc, drdy, den;
    /* verilator lint_off UNUSEDSIGNAL */
    logic [15:0] dout;                   // DO[3:0] are below the 12-bit code (UG480)
    /* verilator lint_on UNUSEDSIGNAL */
    /* verilator lint_off PINCONNECTEMPTY */
    logic        rd_pend;
    logic [15:0] wd;                     // clocks the pending read has waited
    XADC #(
        .INIT_40(16'h0000),      // CH = 0 (temperature), continuous, no averaging
        .INIT_41(16'h3F0F),      // SEQ = 0011 single channel; ALM[6:0] / OT disabled
        .INIT_42(16'h0400)       // CD = 4: ADCCLK = DCLK / 4
    ) u_xadc (
        .DCLK(clk), .RESET(!rst_n), .DEN(den), .DWE(1'b0), .DADDR(7'h00), .DI(16'h0),
        .DO(dout), .DRDY(drdy), .EOC(eoc), .EOS(), .BUSY(), .CHANNEL(), .ALM(), .OT(),
        .JTAGBUSY(), .JTAGLOCKED(), .JTAGMODIFIED(), .MUXADDR(),
        .CONVST(1'b0), .CONVSTCLK(1'b0), .VP(1'b0), .VN(1'b0), .VAUXP(16'h0), .VAUXN(16'h0));
    /* verilator lint_on PINCONNECTEMPTY */
    // one DRP read per conversion; DEN is a 1-cycle pulse, the next waits for DRDY. A read issued while JTAGLOCKED is high
    // gets no DRDY at all (UG480), so a read pending for 2^16 clks (2.6 ms) is given up and the next EOC reads again (C-42).
    always_ff @(posedge clk or negedge rst_n)
        if (!rst_n) begin den <= 1'b0; rd_pend <= 1'b0; wd <= '0; temp <= '0; t_cnt <= '0; end
        else begin
            den <= eoc && !rd_pend;
            if (eoc && !rd_pend) rd_pend <= 1'b1;
            wd <= rd_pend ? wd + 16'd1 : 16'd0;
            if (&wd) rd_pend <= 1'b0;
            if (drdy) begin temp <= dout[15:4]; t_cnt <= t_cnt + 16'd1; rd_pend <= 1'b0; end
        end
`endif
endmodule
