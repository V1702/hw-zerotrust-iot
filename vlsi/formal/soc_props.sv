// =====================================================================
// soc_props.sv — SoC-level formal property P4 (Phase V9).
//
// P4 (TRNG gating): the masked AES core may only START an encryption when the
// TRNG mask is valid.  The interlock lives in entropy_gate (instantiated in
// security_soc_top driving u_aes.start), so proving the property on the gate
// module proves it for the SoC by construction.  (P2, no-key-leak, is proved
// structurally by cone-of-influence in run_formal.sh, not as an SVA task.)
//
// Same toolchain constraints as secure_fsm_props.sv: sv2v-normalised DUT +
// immediate $past assertions in a formal wrapper (no bind, no concurrent SVA).
// =====================================================================
`ifdef PROP_ALL
  `define EN_P4
`endif
`ifdef PROP_P4
  `define EN_P4
`endif
`ifdef PROP_COVER4
  `define EN_COVER4
`endif

module entropy_gate_fv (
  input logic clk,
  input logic rst_n,
  input logic trng_ok,
  input logic start_req
);
  logic mask_valid, start_gated;

  entropy_gate dut (
    .clk(clk), .rst_n(rst_n), .trng_ok(trng_ok),
    .start_req(start_req), .mask_valid(mask_valid), .start_gated(start_gated)
  );

  logic f_past_valid = 1'b0;
  always @(posedge clk) f_past_valid <= 1'b1;
  always @(posedge clk) if (!f_past_valid) assume (!rst_n);

`ifdef EN_P4
  // P4: a gated AES-start is asserted only when the mask is valid, and only
  // in response to an actual request — masked crypto never runs on a zero mask.
  always @(posedge clk) if (rst_n && f_past_valid) begin
    if (start_gated) assert (mask_valid);
    if (start_gated) assert (start_req);
  end
  // mask validity is entropy-sourced: it can rise only one cycle after trng_ok,
  // and reset clears it.
  always @(posedge clk) if (f_past_valid && $past(rst_n) && rst_n) begin
    if (mask_valid && !$past(mask_valid)) assert ($past(trng_ok));
  end
  always @(posedge clk) if (f_past_valid && !$past(rst_n))
    assert (!mask_valid);
`endif

`ifdef EN_COVER4
  // VACUITY (2026-10-16): every P4 antecedent is reachable.
  always @(posedge clk) if (rst_n && f_past_valid) cover (start_gated);
  always @(posedge clk) if (f_past_valid && $past(rst_n) && rst_n)
    cover (mask_valid && !$past(mask_valid));
  always @(posedge clk) if (f_past_valid && $past(f_past_valid) && !$past(rst_n))
    cover (1'b1);
`endif

endmodule
