// Lint/sim-only stand-in for the Xilinx BUFG primitive (Vivado uses the real one).
module BUFG (input logic I, output logic O);
    assign O = I;
endmodule
