`default_nettype none
`timescale 1ns / 1ps

// Simple self-checking testbench for tt_um_ztiot_sca_monitor.
// Tests:
//   T1: constant-value window -> mean matches, range=0, WHT bins=0
//   T2: alternating-value window -> mean matches, range>0, bin0>0
//   T3: IRQ latch + clear

module tb;

    // DUT ports
    reg  [7:0] ui_in;
    wire [7:0] uo_out;
    reg  [7:0] uio_in;
    wire [7:0] uio_out;
    wire [7:0] uio_oe;
    reg        ena;
    reg        clk;
    reg        rst_n;

    // DUT
    tt_um_ztiot_sca_monitor dut (
        .ui_in  (ui_in),
        .uo_out (uo_out),
        .uio_in (uio_in),
        .uio_out(uio_out),
        .uio_oe (uio_oe),
        .ena    (ena),
        .clk    (clk),
        .rst_n  (rst_n)
    );

    // 10 ns clock
    initial clk = 0;
    always #5 clk = ~clk;

    // Helpers
    integer pass_count;
    integer fail_count;

    task check;
        input [127:0] name;
        input [7:0]   got;
        input [7:0]   expected;
        begin
            if (got === expected) begin
                $display("PASS  %0s: got=0x%02X", name, got);
                pass_count = pass_count + 1;
            end else begin
                $display("FAIL  %0s: got=0x%02X expected=0x%02X", name, got, expected);
                fail_count = fail_count + 1;
            end
        end
    endtask

    task send_sample;
        input [6:0] s;
        begin
            @(negedge clk);
            ui_in = {1'b1, s};   // sample_valid=1, sample=s
            @(posedge clk);
            #1;
            ui_in = {1'b0, s};   // deassert valid
        end
    endtask

    // Wait for IRQ latch (uio_out[1]) — stays high until cleared, robust to 1-cycle fv pulse.
    // Call clear_irq before this if a previous window left IRQ asserted.
    task wait_irq;
        integer timeout;
        begin
            timeout = 0;
            while (!uio_out[1] && timeout < 100) begin
                @(posedge clk); #1;
                timeout = timeout + 1;
            end
            if (timeout >= 100) begin
                $display("FAIL  IRQ never asserted (timeout)");
                fail_count = fail_count + 1;
            end
        end
    endtask

    task clear_irq;
        begin
            uio_in[7] = 1'b1;
            @(posedge clk); #1;
            uio_in[7] = 1'b0;
            @(posedge clk); #1;
        end
    endtask

    task read_feat;
        input [3:0] sel;
        output [7:0] val;
        begin
            uio_in = {4'b0000, sel};  // set feat_sel, irq_clr=0
            @(negedge clk); #1;
            val = uo_out;
        end
    endtask

    integer i;
    reg [7:0] v;

    initial begin
        pass_count = 0;
        fail_count = 0;

        // Reset
        ui_in  = 8'h00;
        uio_in = 8'h00;
        ena    = 1'b1;
        rst_n  = 1'b0;
        repeat(4) @(posedge clk);
        rst_n = 1'b1;
        @(posedge clk); #1;

        $display("=== T1: constant window (all samples = 0x40) ===");
        clear_irq;  // ensure IRQ is clear before window
        for (i = 0; i < 16; i = i+1) send_sample(7'h40);
        wait_irq;   // IRQ latch is robust: stays asserted until cleared

        read_feat(4'd0, v); check("mean",  v, 8'h40);  // 0x40*16/16 = 0x40
        read_feat(4'd1, v); check("range", v, 8'h00);  // max-min = 0
        read_feat(4'd2, v); check("min",   v, 8'h40);
        read_feat(4'd3, v); check("max",   v, 8'h40);
        read_feat(4'd8, v); check("|WHT0|",v, 8'h00);  // constant -> no AC -> WHT bins = 0
        read_feat(4'd9, v); check("|WHT1|",v, 8'h00);

        $display("=== T2: alternating window (0x20 / 0x60 / 0x20 / ...) ===");
        clear_irq;  // clear T1 IRQ before starting T2
        // 8x 0x20 then 8x 0x60 — square wave with half-period 8
        for (i = 0; i < 8; i = i+1) send_sample(7'h20);
        for (i = 0; i < 8; i = i+1) send_sample(7'h60);
        wait_irq;

        read_feat(4'd0, v); check("mean",  v, 8'h40);  // (8*0x20 + 8*0x60)/16 = 0x40
        read_feat(4'd1, v); check("range>0", v > 8'h00 ? 8'h01 : 8'h00, 8'h01);
        read_feat(4'd8, v);
        $display("INFO  |WHT bin0| = 0x%02X (expect > 0 for square wave)", v);
        check("|WHT0|>0", v > 8'h00 ? 8'h01 : 8'h00, 8'h01);

        $display("=== T3: IRQ latch and clear ===");
        check("irq_latched", uio_out[1], 1'b1);  // IRQ still set from T2
        clear_irq;
        check("irq_cleared", uio_out[1], 1'b0);

        $display("=== RESULT: %0d passed, %0d failed ===", pass_count, fail_count);
        if (fail_count == 0)
            $display("ALL PASS");
        else
            $display("SOME FAILURES");

        $finish;
    end

    // Timeout watchdog
    initial begin
        #100000;
        $display("TIMEOUT");
        $finish;
    end

endmodule
`default_nettype wire
