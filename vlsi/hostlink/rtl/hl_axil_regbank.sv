// hl_axil_regbank.sv — AXI4-Lite slave used as the host-link test target.
//
// Map (byte addresses):
//   0x0000_0000 .. RAM_WORDS*4-1   RW scratch RAM (block RAM, byte strobes honoured)
//   0x0001_0000  ID        RO  0x484C_0100  ("HL", v2.0: 13-byte frames with SEQ)
//   0x0001_0004  CLK_HZ    RO
//   0x0001_0008  BAUD      RO
//   0x0001_000C  CYCLES    RO  free-running clock counter (streaming source)
//   0x0001_0010  CRC_ERR   RO  bridge counters ...
//   0x0001_0014  FRAME_ERR RO
//   0x0001_0018  FIFO_OVF  RO
//   0x0001_001C  CMD_OK    RO
//   0x0001_0020  SCRATCH   RW
//   0x0001_0024  DOORBELL  W: count += 1 per write (data ignored), R: count. A deliberately
//                          NON-idempotent register: the exactly-once test target.
//   0x0001_0028  DUP_HITS  RO  requests answered from the bridge's replay cache
//   0x0001_002C  BUILD     RO  BUILD_ID parameter (0 = quiet build, 1 = EMI build)
//   0x0001_0030  EXT0      RO  board-specific status inputs (EMI build: AES encryptions)
//   0x0001_0034  EXT1      RO  (EMI build: {ct_xor, last RO-sensor sample})
// Anything else -> DECERR; a write to a RO register -> SLVERR.

module hl_axil_regbank #(
    parameter int CLK_HZ    = 100_000_000,
    parameter int BAUD      = 12_000_000,
    parameter int RAM_WORDS = 4096,
    parameter int BUILD_ID  = 0
) (
    input  logic        clk,
    input  logic        rst,
    input  logic [31:0] s_awaddr,
    input  logic        s_awvalid,
    output logic        s_awready,
    input  logic [31:0] s_wdata,
    input  logic [3:0]  s_wstrb,
    input  logic        s_wvalid,
    output logic        s_wready,
    output logic [1:0]  s_bresp,
    output logic        s_bvalid,
    input  logic        s_bready,
    input  logic [31:0] s_araddr,
    input  logic        s_arvalid,
    output logic        s_arready,
    output logic [31:0] s_rdata,
    output logic [1:0]  s_rresp,
    output logic        s_rvalid,
    input  logic        s_rready,
    input  logic [31:0] st_crc_err,
    input  logic [31:0] st_frame_err,
    input  logic [31:0] st_fifo_ovf,
    input  logic [31:0] st_cmd_ok,
    input  logic [31:0] st_dup_hits,
    input  logic [31:0] ext0,
    input  logic [31:0] ext1
);
    localparam int RW = $clog2(RAM_WORDS);
    localparam logic [31:0] ID_VAL = 32'h484C_0200;
    localparam logic [31:0] CSR    = 32'h0001_0000;

    (* ram_style = "block" *) logic [31:0] ram [RAM_WORDS];
    logic [31:0] cycles, scratch, doorbell;

    always_ff @(posedge clk)
        if (rst) cycles <= '0; else cycles <= cycles + 1;

    // Block RAM powers up as 0 on the FPGA; say so, so simulation matches.
    initial for (int i = 0; i < RAM_WORDS; i++) ram[i] = '0;

    function automatic logic is_ram(input logic [31:0] a);
        return a < RAM_WORDS * 4;
    endfunction

    // ---------------------------------------------------------------- write
    wire wr_go = s_awvalid && s_wvalid && !s_bvalid;
    assign s_awready = wr_go;
    assign s_wready  = wr_go;

    always_ff @(posedge clk) begin
        if (rst) begin
            s_bvalid <= 1'b0; s_bresp <= 2'b00; scratch <= '0; doorbell <= '0;
        end else begin
            if (s_bvalid && s_bready) s_bvalid <= 1'b0;
            if (wr_go) begin
                s_bvalid <= 1'b1;
                if (is_ram(s_awaddr)) begin
                    s_bresp <= 2'b00;
                end else if (s_awaddr == CSR + 32'h20) begin
                    scratch <= s_wdata; s_bresp <= 2'b00;
                end else if (s_awaddr == CSR + 32'h24) begin
                    doorbell <= doorbell + 1; s_bresp <= 2'b00;
                end else if (s_awaddr >= CSR && s_awaddr < CSR + 32'h38) begin
                    s_bresp <= 2'b10;
                end else begin
                    s_bresp <= 2'b11;
                end
            end
        end
    end

    // RAM write port kept reset-free so it infers block RAM
    always_ff @(posedge clk)
        if (wr_go && is_ram(s_awaddr))
            for (int b = 0; b < 4; b++)
                if (s_wstrb[b]) ram[s_awaddr[RW+1:2]][8*b +: 8] <= s_wdata[8*b +: 8];

    // ---------------------------------------------------------------- read
    // two-stage so the RAM read is a registered (block-RAM) read
    logic        rd_p;
    logic [31:0] rd_a, ram_q;

    assign s_arready = !rd_p && !s_rvalid;

    always_ff @(posedge clk) ram_q <= ram[s_araddr[RW+1:2]];

    always_ff @(posedge clk) begin
        if (rst) begin
            rd_p <= 1'b0; s_rvalid <= 1'b0; s_rresp <= 2'b00; s_rdata <= '0;
        end else begin
            if (s_rvalid && s_rready) s_rvalid <= 1'b0;
            if (s_arvalid && s_arready) begin
                rd_p <= 1'b1; rd_a <= s_araddr;
            end
            if (rd_p) begin
                rd_p <= 1'b0; s_rvalid <= 1'b1; s_rresp <= 2'b00;
                if (is_ram(rd_a)) s_rdata <= ram_q;
                else case (rd_a)
                    CSR + 32'h00: s_rdata <= ID_VAL;
                    CSR + 32'h04: s_rdata <= CLK_HZ;
                    CSR + 32'h08: s_rdata <= BAUD;
                    CSR + 32'h0C: s_rdata <= cycles;
                    CSR + 32'h10: s_rdata <= st_crc_err;
                    CSR + 32'h14: s_rdata <= st_frame_err;
                    CSR + 32'h18: s_rdata <= st_fifo_ovf;
                    CSR + 32'h1C: s_rdata <= st_cmd_ok;
                    CSR + 32'h20: s_rdata <= scratch;
                    CSR + 32'h24: s_rdata <= doorbell;
                    CSR + 32'h28: s_rdata <= st_dup_hits;
                    CSR + 32'h2C: s_rdata <= BUILD_ID;
                    CSR + 32'h30: s_rdata <= ext0;
                    CSR + 32'h34: s_rdata <= ext1;
                    default: begin s_rdata <= 32'hDEAD_BEEF; s_rresp <= 2'b11; end
                endcase
            end
        end
    end
endmodule
