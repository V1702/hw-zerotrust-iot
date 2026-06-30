/* verilator lint_off WIDTHTRUNC */
/* verilator lint_off WIDTHEXPAND */
`default_nettype none
`timescale 1ns / 1ps

// =============================================================================
// tt_um_ztiot_sca_monitor — Tiny Tapeout wrapper for the ZTIoT SCA Monitor.
//
// WHAT THIS IS:
//   Patent-core demonstration of on-chip power-proxy sensing + Walsh-Hadamard
//   feature extraction for AI-based side-channel attack detection (Zero-Trust
//   IoT project). The full silicon-grade version (sca_monitor_hf2) is
//   signed off at 100 MHz on SkyWater SKY130A 130 nm (tag vV10-hf2-100,
//   DRC=0 / LVS clean / all-corner timing met). This TT instance uses
//   7-bit samples and a 16-sample window — same algorithm, demo geometry.
//
// INTERFACE:
//   ui_in[7]     sample_valid  — pulse HIGH for exactly one clock with sample
//   ui_in[6:0]   sample[6:0]  — 7-bit power-proxy measurement
//   uo_out[7:0]  feat_out      — 8-bit selected feature (latched)
//   uio_in[3:0]  feat_sel      — select which of 16 features to read
//   uio_in[7]    irq_clr       — pulse HIGH to clear the IRQ latch
//   uio_out[0]   feature_valid — 1-clock pulse when a new vector is ready
//   uio_out[1]   irq           — latched; cleared by irq_clr
//   uio_out[7:2] 0             — driven low
//   uio_oe       8'h03         — bits[1:0] are outputs, bits[7:2] are inputs
//
// FEATURE VECTOR (16 x 8-bit):
//   [0]  mean      = sum / 16
//   [1]  range     = max - min  (variance proxy)
//   [2]  min
//   [3]  max
//   [4]  range     = max - min  (duplicate)
//   [5-7] 0 (reserved)
//   [8]  |WHT bin 0| >> 4   (low-freq power envelope, sequency=1)
//   [9]  |WHT bin 1| >> 4   (sequency=2)
//   [10] |WHT bin 2| >> 4   (sequency=3)
//   [11] |WHT bin 3| >> 4   (high-freq component, sequency=4)
//   [12-15] 0 (reserved)
//
// WHT SIGN RULE: sign_k(i) = ((k+1)*i)[bit 3]
//   k=0: i[3]        — groups of 8
//   k=1: i[2]        — groups of 4
//   k=2: (3*i)[3]    — sequency-3
//   k=3: i[1]        — groups of 2
//
// KEY DESIGN DECISION — "final" combinational wires:
//   Feature latching uses *_f wires (acc + current sample) rather than
//   the accumulator regs, because those registers update only on the NEXT
//   edge (non-blocking). This ensures all 16 samples are included in every
//   feature vector.
// =============================================================================

module tt_um_ztiot_sca_monitor (
    input  wire [7:0] ui_in,
    output wire [7:0] uo_out,
    input  wire [7:0] uio_in,
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe,
    input  wire       ena,
    input  wire       clk,
    input  wire       rst_n
);

    // ------------------------------------------------------------------
    // Geometry
    // ------------------------------------------------------------------
    localparam SW   = 7;   // sample bit-width
    localparam SCW  = 4;   // counter width (log2 FW = log2 16 = 4)
    localparam ACCW = 11;  // sum accumulator width (SW + SCW = 7+4)
    localparam WHTW = 12;  // WHT accumulator width (ACCW + 1 sign bit)

    // ------------------------------------------------------------------
    // Input decode
    // ------------------------------------------------------------------
    wire              sv   = ui_in[7] & ena;  // sample_valid
    wire [SW-1:0]     samp = ui_in[SW-1:0];   // 7-bit sample
    wire [3:0]        fsel = uio_in[3:0];     // feature select
    wire              iclr = uio_in[7];       // IRQ clear

    wire signed [WHTW-1:0] samp_s = {{(WHTW-SW){1'b0}}, samp};  // zero-extend to signed

    // ------------------------------------------------------------------
    // Streaming accumulators
    // ------------------------------------------------------------------
    reg [SCW-1:0]          scnt;
    reg [ACCW-1:0]         acc_sum;
    reg [SW-1:0]           acc_min;
    reg [SW-1:0]           acc_max;
    reg signed [WHTW-1:0]  acc_w0;
    reg signed [WHTW-1:0]  acc_w1;
    reg signed [WHTW-1:0]  acc_w2;
    reg signed [WHTW-1:0]  acc_w3;

    // ------------------------------------------------------------------
    // WHT sign (combinational from current scnt)
    // ------------------------------------------------------------------
    wire       s0 = scnt[3];
    wire       s1 = scnt[2];
    wire [5:0] p2 = 6'd3 * {2'b00, scnt};  // max 3*15=45, fits 6 bits
    wire       s2 = p2[3];
    wire       s3 = scnt[1];

    // ------------------------------------------------------------------
    // Combinational "final" values (accumulator + current sample).
    // Used for feature latching on the last sample (scnt=15).
    // ------------------------------------------------------------------
    wire [ACCW-1:0]        sum_f = acc_sum + {{(ACCW-SW){1'b0}}, samp};
    wire [SW-1:0]          min_f = (samp < acc_min) ? samp : acc_min;
    wire [SW-1:0]          max_f = (samp > acc_max) ? samp : acc_max;
    wire signed [WHTW-1:0] w0_f  = acc_w0 + (s0 ? -samp_s : samp_s);
    wire signed [WHTW-1:0] w1_f  = acc_w1 + (s1 ? -samp_s : samp_s);
    wire signed [WHTW-1:0] w2_f  = acc_w2 + (s2 ? -samp_s : samp_s);
    wire signed [WHTW-1:0] w3_f  = acc_w3 + (s3 ? -samp_s : samp_s);

    // |wX_f| right-shifted by SCW=4 (divide by FW=16) → 7-bit, padded to 8
    // max |wX_f| = 127*16 = 2032; 2032 >> 4 = 127, always fits 7 bits
    wire [ACCW-1:0] fmag0 = w0_f[WHTW-1] ? (~w0_f[ACCW-1:0] + 1'b1) : w0_f[ACCW-1:0];
    wire [ACCW-1:0] fmag1 = w1_f[WHTW-1] ? (~w1_f[ACCW-1:0] + 1'b1) : w1_f[ACCW-1:0];
    wire [ACCW-1:0] fmag2 = w2_f[WHTW-1] ? (~w2_f[ACCW-1:0] + 1'b1) : w2_f[ACCW-1:0];
    wire [ACCW-1:0] fmag3 = w3_f[WHTW-1] ? (~w3_f[ACCW-1:0] + 1'b1) : w3_f[ACCW-1:0];
    wire [7:0] fwabs0 = {1'b0, fmag0[ACCW-1:SCW]};  // fmag0[10:4]
    wire [7:0] fwabs1 = {1'b0, fmag1[ACCW-1:SCW]};
    wire [7:0] fwabs2 = {1'b0, fmag2[ACCW-1:SCW]};
    wire [7:0] fwabs3 = {1'b0, fmag3[ACCW-1:SCW]};

    // ------------------------------------------------------------------
    // Latched feature registers
    // ------------------------------------------------------------------
    reg [7:0] feat [0:15];
    reg       fv_r;
    reg       irq_r;

    integer ki;

    // ------------------------------------------------------------------
    // Main datapath
    // ------------------------------------------------------------------
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            scnt    <= {SCW{1'b0}};
            acc_sum <= {ACCW{1'b0}};
            acc_min <= {SW{1'b1}};   // init to max (0x7F)
            acc_max <= {SW{1'b0}};
            acc_w0  <= {WHTW{1'b0}};
            acc_w1  <= {WHTW{1'b0}};
            acc_w2  <= {WHTW{1'b0}};
            acc_w3  <= {WHTW{1'b0}};
            fv_r    <= 1'b0;
            irq_r   <= 1'b0;
            for (ki = 0; ki < 16; ki = ki + 1) feat[ki] <= 8'h00;
        end else begin
            fv_r <= 1'b0;
            if (iclr) irq_r <= 1'b0;

            if (sv) begin
                // Update accumulators with current sample (via *_f wires)
                acc_sum <= sum_f;
                acc_w0  <= w0_f;
                acc_w1  <= w1_f;
                acc_w2  <= w2_f;
                acc_w3  <= w3_f;
                if (scnt == {SCW{1'b0}}) begin
                    acc_min <= samp;
                    acc_max <= samp;
                end else begin
                    acc_min <= min_f;
                    acc_max <= max_f;
                end

                scnt <= scnt + 1'b1;

                if (scnt == 4'd15) begin
                    // Latch complete 16-sample feature vector
                    feat[0]  <= {1'b0, sum_f[ACCW-1:SCW]};  // mean
                    feat[1]  <= {1'b0, max_f - min_f};       // range
                    feat[2]  <= {1'b0, min_f};
                    feat[3]  <= {1'b0, max_f};
                    feat[4]  <= {1'b0, max_f - min_f};       // range (duplicate)
                    feat[5]  <= 8'h00;
                    feat[6]  <= 8'h00;
                    feat[7]  <= 8'h00;
                    feat[8]  <= fwabs0;
                    feat[9]  <= fwabs1;
                    feat[10] <= fwabs2;
                    feat[11] <= fwabs3;
                    feat[12] <= 8'h00;
                    feat[13] <= 8'h00;
                    feat[14] <= 8'h00;
                    feat[15] <= 8'h00;

                    // Reset for next window (scnt <= 0 overrides scnt <= scnt+1 above)
                    scnt    <= {SCW{1'b0}};
                    acc_sum <= {ACCW{1'b0}};
                    acc_min <= {SW{1'b1}};
                    acc_max <= {SW{1'b0}};
                    acc_w0  <= {WHTW{1'b0}};
                    acc_w1  <= {WHTW{1'b0}};
                    acc_w2  <= {WHTW{1'b0}};
                    acc_w3  <= {WHTW{1'b0}};

                    fv_r  <= 1'b1;
                    irq_r <= 1'b1;
                end
            end
        end
    end

    // ------------------------------------------------------------------
    // Outputs
    // ------------------------------------------------------------------
    assign uo_out  = feat[fsel];
    assign uio_out = {6'b000000, irq_r, fv_r};
    assign uio_oe  = 8'h03;

endmodule

`default_nettype wire
