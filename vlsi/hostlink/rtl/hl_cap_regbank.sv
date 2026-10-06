// hl_cap_regbank.sv — hl_axil_regbank (tag hl, unmodified) with the scratch RAM replaced
// by a READ-ONLY window onto hl_cap_top's capture BRAM, plus two capture CSRs:
//   0x0000_0000 .. 0x0000_1FFC  CAP RAM  RO  2048 words = one v84 campaign, one word per
//                               dbg_strobe event (the row the v84 ILA stored):
//                               [31] valid  [25] group  [24] phase  [23:16] ct_xor
//                               [15:0] power_proxy_sample.  Address = {phase, enc_id}.
//   0x0001_0038  CAP_CTRL  W: arm (capture the NEXT whole campaign; data ignored)
//                          R: [31] done [30] armed [29] capturing [15:0] campaigns captured
//   0x0001_003C  CAP_ENC0  RO  EXT0 (encryptions done) when the captured campaign began
// Everything else is hl_axil_regbank verbatim:
//
// Map (byte addresses):
//   0x0000_0000 .. RAM_WORDS*4-1   RW scratch RAM (block RAM, byte strobes honoured)
//   0x0001_0000  ID        RO  0x484C_0300  ("HL", wire v3: SEQ + stream replay)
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

module hl_cap_regbank #(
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
    input  logic [31:0] ext1,
    output logic [10:0] cap_raddr,     // to the capture BRAM read port (clk domain)
    input  logic [31:0] cap_rdata,     // registered BRAM output, valid one cycle later
    output logic        cap_arm,       // one-cycle pulse per CAP_CTRL write
    input  logic [31:0] cap_status,
    input  logic [31:0] cap_enc0
);
    localparam logic [31:0] ID_VAL = 32'h484C_0300;
    localparam logic [31:0] CSR    = 32'h0001_0000;

    logic [31:0] cycles, scratch, doorbell;

    always_ff @(posedge clk)
        if (rst) cycles <= '0; else cycles <= cycles + 1;

    function automatic logic is_ram(input logic [31:0] a);
        return a < 32'h2000;
    endfunction

    // ---------------------------------------------------------------- write
    wire wr_go = s_awvalid && s_wvalid && !s_bvalid;
    assign s_awready = wr_go;
    assign s_wready  = wr_go;

    always_ff @(posedge clk) begin
        if (rst) begin
            s_bvalid <= 1'b0; s_bresp <= 2'b00; scratch <= '0; doorbell <= '0; cap_arm <= 1'b0;
        end else begin
            cap_arm <= 1'b0;
            if (s_bvalid && s_bready) s_bvalid <= 1'b0;
            if (wr_go) begin
                s_bvalid <= 1'b1;
                if (is_ram(s_awaddr)) begin
                    s_bresp <= 2'b10;                      // capture RAM is read-only
                end else if (s_awaddr == CSR + 32'h38) begin
                    cap_arm <= 1'b1; s_bresp <= 2'b00;
                end else if (s_awaddr == CSR + 32'h20) begin
                    scratch <= s_wdata; s_bresp <= 2'b00;
                end else if (s_awaddr == CSR + 32'h24) begin
                    doorbell <= doorbell + 1; s_bresp <= 2'b00;
                end else if (s_awaddr >= CSR && s_awaddr < CSR + 32'h40) begin
                    s_bresp <= 2'b10;
                end else begin
                    s_bresp <= 2'b11;
                end
            end
        end
    end

    // ---------------------------------------------------------------- read
    // two-stage so the RAM read is a registered (block-RAM) read
    logic        rd_p;
    logic [31:0] rd_a;

    assign s_arready = !rd_p && !s_rvalid;

    assign cap_raddr = s_araddr[12:2];         // BRAM registers it: data ready in rd_p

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
                if (is_ram(rd_a)) s_rdata <= cap_rdata;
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
                    CSR + 32'h38: s_rdata <= cap_status;
                    CSR + 32'h3C: s_rdata <= cap_enc0;
                    default: begin s_rdata <= 32'hDEAD_BEEF; s_rresp <= 2'b11; end
                endcase
            end
        end
    end
endmodule
