// xadc_model.sv — behavioural XADC for TB=xadc only (C-42): end-of-conversion pulses and the DRP read handshake.
// The bench sets `drop` (reads that never get a DRDY, as under JTAGLOCKED), `lat` and `code`. Never synthesised.
`timescale 1ns/1ps
module XADC #(
    parameter [15:0] INIT_40 = 16'h0, INIT_41 = 16'h0, INIT_42 = 16'h0
) (
    input  wire        DCLK, RESET, DEN, DWE, CONVST, CONVSTCLK, VP, VN,
    input  wire [6:0]  DADDR,
    input  wire [15:0] DI, VAUXP, VAUXN,
    output reg  [15:0] DO,
    output reg         DRDY, EOC,
    output wire        EOS, BUSY, OT, JTAGBUSY, JTAGLOCKED, JTAGMODIFIED,
    output wire [4:0]  CHANNEL, MUXADDR,
    output wire [7:0]  ALM
);
    assign {EOS, BUSY, OT, JTAGBUSY, JTAGLOCKED, JTAGMODIFIED} = 6'b0;
    assign CHANNEL = 5'b0;
    assign MUXADDR = 5'b0;
    assign ALM = 8'b0;

    integer    drop = 0, lat = 4, dens = 0, overlaps = 0;
    reg [11:0] code = 12'h9C4;
    integer    conv = 0, wait_n = 0;
    reg        busy = 1'b0;                 // a read that will get its DRDY is in flight
    initial begin DO = 16'h0; DRDY = 1'b0; EOC = 1'b0; end

    always @(posedge DCLK) begin
        EOC  <= 1'b0;
        DRDY <= 1'b0;
        if (RESET) begin conv <= 0; busy <= 1'b0; end
        else begin
            if (conv == 103) begin conv <= 0; EOC <= 1'b1; end      // 26 ADCCLK at DCLK / 4
            else conv <= conv + 1;
            if (DEN) begin
                dens = dens + 1;
                if (busy) overlaps = overlaps + 1;                  // UG480: no new access before DRDY
                else if (drop > 0) drop = drop - 1;                 // lost: no DRDY, ever
                else begin busy <= 1'b1; wait_n <= lat; end
            end
            if (busy) begin
                if (wait_n <= 1) begin DRDY <= 1'b1; DO <= {code, 4'h5}; busy <= 1'b0; end
                else wait_n <= wait_n - 1;
            end
        end
    end
endmodule
