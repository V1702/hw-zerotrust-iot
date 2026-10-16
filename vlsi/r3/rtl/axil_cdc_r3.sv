// axil_cdc_r3.sv — AXI4-Lite slave in the host-link (100 MHz) domain -> a one-access-at-a-time
// register bus in the core (25 MHz) domain, by toggle handshake (one access in flight).
//
//   100 MHz: accept AW+W or AR, freeze {we, addr, wdata}, flip req_t.
//   25 MHz : req_t synchronised (3 FF); on its edge perform the access (bus_req pulse),
//            the register file answers in the same cycle (bus_rdata, bus_err), freeze
//            {rdata, err}, flip ack_t.
//   100 MHz: ack_t synchronised (3 FF); on its edge raise BVALID or RVALID.
// The frozen payload is stable for >= 3 destination cycles before its toggle is seen.
`timescale 1ns/1ps

module axil_cdc_r3 (
    input  logic        aclk,
    input  logic        arst,              // active-high, aclk domain
    input  logic [31:0] s_awaddr,
    input  logic        s_awvalid,
    output logic        s_awready,
    input  logic [31:0] s_wdata,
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
    // core side
    input  logic        cclk,
    input  logic        crst_n,
    output logic        bus_req,           // 1-cycle
    output logic        bus_we,
    output logic [15:0] bus_addr,          // byte address within the R3 window
    output logic [31:0] bus_wdata,
    input  logic [31:0] bus_rdata,
    input  logic        bus_err
);
    // ------------------------------------------------ aclk side
    logic        busy_a, we_a, req_t;
    logic [15:0] addr_a;
    logic [31:0] wdata_a;
    logic [31:0] rdata_c;
    logic        err_c, ack_t;
    (* ASYNC_REG = "TRUE" *) logic [2:0] ack_sync;

    wire wr_go = !busy_a && s_awvalid && s_wvalid && !s_bvalid && !s_rvalid;
    wire rd_go = !busy_a && !wr_go && s_arvalid && !s_bvalid && !s_rvalid;
    assign s_awready = wr_go;
    assign s_wready  = wr_go;
    assign s_arready = rd_go;

    always_ff @(posedge aclk) begin
        if (arst) begin
            busy_a <= 1'b0; we_a <= 1'b0; req_t <= 1'b0; addr_a <= '0; wdata_a <= '0;
            ack_sync <= '0; s_bvalid <= 1'b0; s_rvalid <= 1'b0;
            s_bresp <= 2'b00; s_rresp <= 2'b00; s_rdata <= '0;
        end else begin
            ack_sync <= {ack_sync[1:0], ack_t};
            if (s_bvalid && s_bready) s_bvalid <= 1'b0;
            if (s_rvalid && s_rready) s_rvalid <= 1'b0;
            if (wr_go) begin
                busy_a <= 1'b1; we_a <= 1'b1; addr_a <= s_awaddr[15:0]; wdata_a <= s_wdata;
                req_t <= ~req_t;
            end else if (rd_go) begin
                busy_a <= 1'b1; we_a <= 1'b0; addr_a <= s_araddr[15:0];
                req_t <= ~req_t;
            end else if (busy_a && (ack_sync[2] ^ ack_sync[1])) begin
                busy_a <= 1'b0;
                if (we_a) begin s_bvalid <= 1'b1; s_bresp <= err_c ? 2'b10 : 2'b00; end
                else begin
                    s_rvalid <= 1'b1; s_rresp <= err_c ? 2'b10 : 2'b00; s_rdata <= rdata_c;
                end
            end
        end
    end

    // ------------------------------------------------ cclk side
    (* ASYNC_REG = "TRUE" *) logic [2:0] req_s;
    always_ff @(posedge cclk or negedge crst_n) begin
        if (!crst_n) begin
            req_s <= '0; ack_t <= 1'b0; bus_req <= 1'b0; bus_we <= 1'b0;
            bus_addr <= '0; bus_wdata <= '0; rdata_c <= '0; err_c <= 1'b0;
        end else begin
            req_s   <= {req_s[1:0], req_t};
            bus_req <= 1'b0;
            if (req_s[2] ^ req_s[1]) begin
                bus_req <= 1'b1; bus_we <= we_a; bus_addr <= addr_a; bus_wdata <= wdata_a;
            end
            if (bus_req) begin
                rdata_c <= bus_rdata; err_c <= bus_err; ack_t <= ~ack_t;
            end
        end
    end
endmodule
