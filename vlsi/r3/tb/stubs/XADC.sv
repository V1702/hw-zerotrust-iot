// XADC.sv — port-compatible stub of the Xilinx 7-series XADC primitive for lint and the P2
// structural cone (run_r3_formal.sh). Outputs are tied off: it models no conversion. Never synthesised.
/* verilator lint_off UNUSEDSIGNAL */
/* verilator lint_off UNUSEDPARAM */
module XADC #(
    parameter logic [15:0] INIT_40 = 16'h0, INIT_41 = 16'h0, INIT_42 = 16'h0
) (
    input  logic        DCLK, RESET, DEN, DWE, CONVST, CONVSTCLK, VP, VN,
    input  logic [6:0]  DADDR,
    input  logic [15:0] DI, VAUXP, VAUXN,
    output logic [15:0] DO,
    output logic        DRDY, EOC, EOS, BUSY, OT, JTAGBUSY, JTAGLOCKED, JTAGMODIFIED,
    output logic [4:0]  CHANNEL, MUXADDR,
    output logic [7:0]  ALM
);
    assign DO = '0;
    assign {DRDY, EOC, EOS, BUSY, OT, JTAGBUSY, JTAGLOCKED, JTAGMODIFIED} = '0;
    assign CHANNEL = '0;
    assign MUXADDR = '0;
    assign ALM = '0;
endmodule
/* verilator lint_on UNUSEDPARAM */
/* verilator lint_on UNUSEDSIGNAL */
