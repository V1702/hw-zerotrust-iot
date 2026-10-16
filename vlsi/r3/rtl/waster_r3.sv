// waster_r3.sv — the co-tenant power-waster RO bank: the R3 POSITIVE-CONTROL stimulus.
//
// N free-running 3-stage ring oscillators that load the shared core supply when `enable` is
// high (a real on-die droop source, the "co-tenant power waster" attack class of R4). The
// host turns it on/off through a register; the secure FSM forces it OFF in the PUF quiet
// window. This is a stimulus for the ALARM datapath test, not an attack-efficacy claim.
// Each ring toggles a flop so the switching also loads the clock-tree-free fabric.
`timescale 1ns/1ps

module waster_r3 #(
    parameter int N = 800
) (
    input  logic enable,
    output logic alive                    // XOR of all toggles (keeps the bank from pruning)
);
`ifdef R3_SIM
    assign alive = enable;
`else
    logic [N-1:0] t;
    for (genvar i = 0; i < N; i++) begin : g_w
        (* keep = "true", DONT_TOUCH = "true", ALLOW_COMBINATORIAL_LOOPS = "true" *)
        logic [2:0] r;
        assign r[0] = enable & ~r[2];
        assign r[1] = ~r[0];
        assign r[2] = ~r[1];
        (* DONT_TOUCH = "true" *) logic q = 1'b0;
        always_ff @(posedge r[2]) q <= ~q;
        assign t[i] = q;
    end
    assign alive = ^t;
`endif
endmodule
