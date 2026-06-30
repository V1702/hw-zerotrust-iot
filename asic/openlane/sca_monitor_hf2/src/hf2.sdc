# =====================================================================
# hf2.sdc — custom timing constraints for sca_monitor_hf2 @ 100 MHz.
#
# TWO multicycle declarations, both SDC-ONLY (RTL is frozen + equivalence
# proven bit-identical to base/hf via test_sca_equiv.py):
#
#   (A) Per-sample SQUARE  sample_h -> sq_q  : 2-clock multicycle.
#       A fresh power-proxy sample arrives only every SENSOR_WINDOW>=8 clk,
#       so the square has an 8:1 throughput margin; the operand is latched
#       into sample_h (held >=8 clk) and the combinational product sq_comb is
#       captured into sq_q only on sq_en (fires 2 cycles after the sample).
#       The +1-edge capture never happens functionally -> tell STA the real
#       launch->capture span is 2 cycles.
#
#   (B) BROAD low-rate DATAPATH  -> {acc_*, m_*, msq_pp*, var32_r, s_*,
#       feat_reg, timing t_*/timing_variance} : 2-clock multicycle (-to only).
#       WHY: with the square multicycled (A), the SS-corner wall is no longer
#       the square — it is a whole FAMILY of ~11-16 ns single-cycle arithmetic
#       cones (acc_wht -5.72, m_whtabs -4.98, timing_variance -3.27, acc_sum,
#       msq_pp, acc_sumsq, var32_r, acc_min, m_meansq ...). EVERY one of these
#       registers captures only every 8 (per-sample) or 256 (per-window) clk,
#       so each has >=8 clocks of real settling time. Granting a uniform 2-clk
#       (20 ns) setup budget is therefore functionally free and closes them all
#       (worst real arc ~15.72 ns < 20 ns). -to-only is safe precisely because
#       the capture register's own enable gates it to the low rate, regardless
#       of which (possibly every-cycle) register launched the path.
#
#   MUST STAY SINGLE-CYCLE (NOT multicycled): clk, scnt, the compute-pipeline
#   valids c1_v c2_v c2b_v c3_v c3b_v, the square enables sq_d1 sq_en sq_v, the
#   last_seen* align flops, enable/irq_enable, feature_valid/feature_ready, and
#   ALL s_axi_* / AXI control logic. These run every clock and must not be relaxed.
#
# CAUTION (post-synth naming): ABC renames FLOP CELL INSTANCES to numeric names
# (_14698_, ...), so `get_cells {*NAME*}` matches NOTHING. Only the NETS keep
# readable names (\u_feat.acc_wht[k][b], \u_feat.sample_h[*], ...). We therefore
# identify each register by the net its Q pin DRIVES:
#   flops = get_cells -of_objects ( get_pins -of_objects <nets *NAME*>
#                                    -filter {direction == output} )
# Each group keeps a `puts [llength ...]` MATCH-COUNT GUARD — it is the only
# signal that a selector silently hit 0 cells (the flow still succeeds, timing
# just doesn't move). Read the counts in logs/synthesis/2-sta.log and the
# signoff multi_corner STA logs. Counts may be < the declared bit-width because
# synthesis constant-propagates unused high bits — that is fine/expected.
#
# Wired in via config.json: "PNR_SDC_FILE" and "SIGNOFF_SDC_FILE" -> dir::src/hf2.sdc.
# =====================================================================

# ---- stock OpenLane constraints (clock, IO delays, uncertainty, fanout) ----
source $::env(SCRIPTS_DIR)/base.sdc

# Helper: return the flop cells whose Q (output) pin drives any net matching the
# given glob.  Quiet so a non-matching group degrades to an empty list (guarded).
proc ztiot_ff_by_net {glob} {
    set pins  [get_pins  -quiet -of_objects [get_nets -quiet $glob] \
                         -filter {direction == output}]
    if {[llength $pins] == 0} { return {} }
    return [get_cells -quiet -of_objects $pins]
}

# =====================================================================
# (A) 2-clock multicycle for the per-sample square: sample_h -> sq_q
# =====================================================================
set sh_cells [ztiot_ff_by_net {*sample_h*}]
set sq_cells [ztiot_ff_by_net {*sq_q*}]

puts "hf2.sdc: (A) square launch (sample_h) flops matched = [llength $sh_cells]"
puts "hf2.sdc: (A) square capture (sq_q)     flops matched = [llength $sq_cells]"

if {[llength $sh_cells] > 0 && [llength $sq_cells] > 0} {
    # setup gets 2 cycles; hold reference moves with it (standard MCP pairing).
    set_multicycle_path 2 -setup -from $sh_cells -to $sq_cells
    set_multicycle_path 1 -hold  -from $sh_cells -to $sq_cells
    puts "hf2.sdc: (A) applied set_multicycle_path 2/1 on sample_h->sq_q"
} else {
    puts "hf2.sdc: (A) WARNING -- multicycle NOT applied (0 flops matched)"
}

# =====================================================================
# (B) 2-clock multicycle (-to only) for the broad low-rate datapath.
#   Every register below captures only every 8 (per-sample) or 256
#   (per-window) clk, so a 2-clk setup budget is functionally free.
#   -to-only: relax the SETUP check at the capture flop irrespective of
#   the launch register.  Standard 2-setup / 1-hold pairing keeps hold
#   checked at the launch edge (no hold relaxation).
# =====================================================================
# net substrings for the low-rate datapath registers.  NOTE: substrings are
# intentionally broad and overlap (acc_sum also matches acc_sumsq; m_mean also
# matches m_meansq; t_last/t_min/t_max/t_viol match both feature_extractor's and
# timing_counter's timing accumulators) — harmless, the MCP is idempotent per cell.
# EXPECTED ZERO: `feat_reg` folds into the combinational `features` output
# packing (always_comb), so no standalone feat_reg flop net survives synthesis ->
# its guard prints "matched 0 flops". That is EXPECTED, not a failure: feat_reg
# is NOT a timing violator (C3b is clamp/subtract/mux of already-registered
# values, ~3-4 ns) so it meets single-cycle and needs no multicycle. It is kept
# in the list to document intent; all 9 real SS violators DO match (verified via
# _verify_selectors.tcl: acc_wht 256, m_whtabs 224, timing_variance 1, acc_sum
# 58, msq_pp 46, acc_sumsq 37, var32_r 20, acc_min 16, m_meansq 31).
set mcp_groups {
    acc_wht acc_sumsq acc_sum acc_min acc_max
    m_whtabs m_meansq m_mean m_ex2 msq_pp var32_r
    s_min s_max s_tlast s_tjit s_tviol feat_reg
    t_last t_min t_max t_viol timing_variance
}

set mcp_total 0
foreach g $mcp_groups {
    set cells [ztiot_ff_by_net "*${g}*"]
    set n [llength $cells]
    puts "hf2.sdc: (B) group $g -> flops matched = $n"
    if {$n > 0} {
        set_multicycle_path 2 -setup -to $cells
        set_multicycle_path 1 -hold  -to $cells
        incr mcp_total $n
    } else {
        puts "hf2.sdc: (B) WARNING -- group $g matched 0 flops (check net name)"
    }
}
puts "hf2.sdc: (B) total datapath flops given 2-clk multicycle = $mcp_total"
