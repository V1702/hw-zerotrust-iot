# R3 PUF build-lock: handoff (written 2026-10-21, branch phase-r3)

Kickoff prompt for the fresh session:
> Read R3_PUF_LOCK_HANDOFF.md and memory r3_in_progress.md. Resume R3 close-out at "Next step". Rules in section 1 are binding.

## 1. Standing rules (binding)
- Commit as V1702, **no Co-Authored-By / no AI attribution**. No tag, no push.
- Never print or commit the PIN or the ntfy topic.
- Re-synthesis, sims, formal, Vivado runs need an explicit user go (ask once per new plan).
- One docker job at a time; full suite (`python -m pytest -q`) run ALONE.
- Board: BTNU only, never CPU-RESET. When asking for the board connection, WAIT for the user, do not poll.
- Keep Docker running. Never remove/comment out asserts.
- Results labelled "measured on a loaded dev host".
- Non-trivial `vlsi/` diffs: run `rtl-formal-reviewer` before committing.

## 2. Goal (R3 close-out)
Vivado x4 (prod_free, prod, enrol, keyleak) -> verify_r3 -> calibrate_r3 on the new r3_prod.bit -> register calibration in config/boards.yaml + commit -> `verify_r3 --stages hw` PASS -> suite alone -> update current_state.md, BUGS_FIXED.md, memory, phase summary.
Calibration is bound to the r3_prod.bit sha: any new bitstream invalidates commit 3d7ab7e's registration.

## 3. Already fixed and committed (do not redo)
| Commit | Fix |
|---|---|
| 867eb1f | rec_r3 SCHR race: last4/window_seq snapshotted when the job leaves IDLE |
| 3672ba1 | r3_core bus_err judged writes by the read map; now uses a write map |
| 3d7ab7e | calibration registration (now STALE once prod.bit changes) |
| 59630ec | host r3_hw.ctl_raw sent OP_READ instead of OP_WRITE; unit test tests/unit/test_r3_hw_ctl_opcode.py |

## 4. The open problem: PUF response differs between builds
hw run 59630ec_20261021T142727Z: OVERALL FAIL. puf_key_reconstruction_every_boot was 0/20: the key was nonzero, but prod answered ACK_BAD_MAC (2) where enrol answered EXECUTED (0). hw_calibrate_load timed out in UNCAL (a consequence).

The PUF has 16 ROs in 4 groups of 4. The response is 6 bits per group (in-group ordering), 24 bits total. Keys come from r3_ref.derive(response, DEVICE_ID).

Diagnosis, measured on the board:
- **Zero-response hypothesis:** ruled out. The FSM does wait for the helper.
- **Offline brute force** of the ack CMAC (scratchpad search.py): exactly 1 hit, which differs from the enrol response in groups 1, 2 and 3 (8 bits). So prod's ring ordering differs from enrol's: placement and route dependence.

**Root cause, confirmed in the routed prod DCP:**
- Each ring loop is 2 LUTs: `u_core/u_ro/g_ring[i].ring_inferred_i_2` and `u_core/u_sens/g_ring[i].ring_inferred_i_3`. The second lands in u_sens because synthesis merged the enable gate there.
- The loop nets are `u_core/u_ro/g_ring[i].ring[j]`.
- The old r3_ro_loc.xdc only matched `u_core/u_ro/g_ring*` cells, so the u_sens loop LUT floated between builds.

## 5. Attempts (do not repeat the failures)
1. **LOC lock of u_ro/g_ring* only** (original): builds pass, but the PUF still differs on hardware. The u_sens loop LUT is not locked.
2. **Route lock v1** (FIXED_ROUTE on all ring nets): Tcl bug. A flat list was iterated as pairs, giving "set_property expects at least one object". Fixed with `foreach {n r}`.
3. **Route lock v2**, with 974 nets fixed (counters and synchronisers):
   - Router deadlock: about 180 overlaps after 66 min.
   - Killed.
   - Note that TaskStop alone left vivado.exe and run.sh alive; kill them with PowerShell Stop-Process.
4. **Loop lock v3** (current uncommitted build_r3.tcl):
   - What it locks: every cell on loop nets (including the u_sens LUT) plus every u_ro cell is LOC/BEL-locked, and FIXED_ROUTE is set on the 48 loop nets only.
   - prod_free passed in 654 s and generated the lock files: r3_ro_loc.xdc (2179 lines) and r3_ro_route.tcl (48 lappend).
   - prod FAILED after 55 min: "Unresolvable localized congestion on 8 nodes".
     - Unrouted nets: g_ring[5].ring[1], g_ring[11].ring[1], u_sens/pmode_reg_1 and u_sens/op_ring_reg_n_0.
     - Cause: the fixed loop routes block resources that differently-placed u_sens logic needs.
   - enrol and keyleak were killed.
   - **Lesson: FIXED_ROUTE on any net set, without also locking the neighbours, is fragile. Don't retry route locks without a pblock.**
6. **Option A, placement-only lock (2026-10-22, user go):** route block removed from build_r3.tcl; verify_r3 now checks `ro_loop_cells_loc_fixed == ro_loop_cells`. These are Vivado reports, not board measurements.
   - prod (928 s): WNS 1.965, WHS 0.007, loop cells 48/48 fixed, bit sha 6231618e...
   - enrol (820 s): WNS 1.653, WHS 0.006, loop cells 48/48 fixed, bit sha e705f1b3...
   - keyleak (852 s): WNS 1.990, WHS 0.050, loop cells **32/48** fixed, with 100 CRITICAL "expects at least one object" warnings.
   - Read-only DCP dump (scratchpad dump_loops.tcl), prod vs enrol: loop CELL LOC/BEL is **identical**. 14 of 48 loop nets route differently. Most differences are only the counter-clock branch, but in **rings 5 and 11 the loop feedback itself differs** (e.g. ring 11 returns on L_B1 via IMUX_L14 in prod and on L_B4 via SR1BEG_S0/IMUX_L26 in enrol). That is a different LUT pin and a different wire, so the delay differs. Those rings are in groups 1 and 2.
   - keyleak: in that netlist the second loop LUT is named `u_core/u_ro/g_ring[i].ring_inferred_i_3`, not `u_sens/...`, so the name-keyed loc line misses it. The LUT floats and all 16 loops differ from prod. The 100 warnings are counter CARRY4 names (`bin_cnt_reg[4|8|12|13]_i_1`), which are not loop cells.
   - Implication: keyleak's key will not match prod's, so the `no_key_readback_mutation_control` stage (it scans for prod's key words) would find 0 hits on the mutant and FAIL. The control would be broken by the PUF, not by the guard.
7. **A2: net-keyed lock + LOCK_PINS** (2026-10-22, user go with conditions; NOT committed).
   - New files and changes:
     - `vlsi/r3/syn/ro_loop_lock.tcl` holds the procs.
     - `constraints/r3_ro_loop.tcl` is the data, generated from the prod DCP.
     - The loc xdc no longer names the loop LUTs.
   - First try: LOCK_PINS on loop-fed inputs only, applied before opt_design.
     - It failed: LUT0 never got its lock, because a ring[2] buffer sat in front of it before opt.
     - On fractured 5LUT/6LUT pairs, the unlocked op_ring_reg/pmode_reg inputs permuted the pins: enrol matched 30/32, keyleak 25/32.
   - **A3 (current tree):** every input is locked, keyed by source, and the lock is applied AFTER opt_design.
     - Builds (Vivado reports): prod WNS 2.031 / WHS 0.007, pins 64/64; enrol 1.658 / 0.006, pins 64/64; keyleak 1.805 / 0.001, pins **48/64** with `ro_loop_cells` 64 (prod has 48), and 100 CRITICAL warnings (the CARRY4 names).
     - DCP compare, prod vs enrol: LUT LOC/BEL/pins and FF are identical on all 16 rings, and the loop trunk is identical on all 16 rings.
     - Only the ring[1] **branch to ripple_reg[0]** (the counter clock) differs, on rings 1, 2, 4 and 11.
   - The keyleak dump never ran: the run was stopped by Claude Code for low system memory after the enrol dump. Do not auto-restart it.
   - Next:
     - Find why keyleak has 16 extra loop-net cells and 16 unmatched pins. Likely the sources of op_ring/pmode are named or replicated differently. Run scratchpad `dump_inputs.tcl` on the keyleak DCP.
     - Then FIXED_ROUTE on the ring[1]/ring[2] nets of the differing rings only, per the user's condition.
8. **A4-A6: step-2 acceptance PASS (2026-10-22; POST-ROUTE DCP evidence, not hardware).**
   - A3 keyleak dump: keyleak's ring was STRUCTURALLY different. Its LUT0 feedback came from an extra cell, `u_ro/g_ring[i].ring_inferred_i_1`, a 3-cell loop against prod/enrol's 2. Flattened synthesis collapses the 3-stage ring per variant, and no lock fixes that.
   - Fix (constraint only; RTL, RTL_HASH, sims and formal untouched): `set_property KEEP_HIERARCHY TRUE [get_cells u_core/u_ro]` in r3.xdc. All three variants now have the same 3-LUT loop, 64 loop cells each.
   - A4: a free-placement prod build regenerated r3_ro_loc.xdc and r3_ro_loop.tcl, then prod, enrol and keyleak were built with the locks.
     - Ring 0 keyleak used a different pin on the third-stage LUT, so the lock was extended to j = 0, 1, 2: 48 LUTs, 64 pins.
     - Rings 0/1/9/10/12/15 had route differences. Rings 1/9/10/15 differed only on the counter-clock branch; rings 0 and 12 differed in the loop trunk.
   - A5: FIXED_ROUTE on those 6 nets. 15/16 rings identical; ring 8 ring[2] differed on its branch only.
   - A6: FIXED_ROUTE on 7 nets. **16/16 rings identical in prod, enrol and keyleak**: LUT LOC/BEL/fixed, all pins, the FF, and the exact ROUTE of ring[0..2].
     - Timing (WNS/WHS, ns): prod 1.925/0.005, enrol 2.271/0.050, keyleak 1.979/0.050. 0 CRITICAL warnings.
     - Bitstream shas: prod 9cf4e1c4, enrol d7a31d37, keyleak dc231dd9.
     - Evidence: results/r3/59630ec_*_puf_loop_identity/.
   - Two runs were stopped by Claude Code's low-memory guard. An orphaned Vivado keeps running, so wait for the PID to exit; do not restart.
   - rtl-formal-reviewer on a643113..HEAD plus the tree: **no blockers**. Fixed: verify now requires routes_fixed > 0 (was vacuous at 0), and r3_loop_write errors on a repeated or empty source or pin key. Accepted, not fixed:
     - Verify only re-checks the 7 fixed nets; the DCP identity compare is the real evidence.
     - Build-json evidence is not bound to the bit sha.
     - The ring-0 enable source `u_sens/u_ro_i_1` is name-keyed. It fails closed: an unmatched pin fails verify.
   - The calibration loader is keyed on (serial, bitstream sha), so the 3d7ab7e entry is refused rather than misapplied.
   - **Next:** user board go, then calibrate_r3, register it in boards.yaml, run `verify_r3 --stages hw`, run the suite alone, and commit.
9. Process mistake: `git rm --cached r3_ro_loc.xdc` was undone with `git reset`. Old constraints are backed up in the session scratchpad `old_constraints/` (that folder is session-specific and may be gone).

## 6. Working-tree state (uncommitted)
- vlsi/r3/syn/build_r3.tcl:
  - procs loop_nets and loop_cells;
  - LOC generation includes the loop cells;
  - route-lock logic;
  - the build json gains ro_route_locked/nets/match and ro_loop_cells/ro_loop_cells_loc_fixed.
- verify_r3.py: resources line `puf_ring_routes_identical_prod_enrol`. It requires both route-lock fields and all loop cells LOC-fixed in prod and enrol, and must be adjusted if the route lock is dropped.
- vlsi/r3/constraints/r3_ro_loc.xdc: regenerated with loop cells. KEEP it; it is valid for placement.
- vlsi/r3/constraints/r3_ro_route.tcl: 48 fixed routes. DELETE it, or stop sourcing it, for option A.
- results/r3/ and vlsi/reports/r3_calib_raw/: untracked run outputs.

## 7. Next step (needs user go for Vivado)
**Option A (recommended): placement-only lock.**
- Changes:
  - Remove the FIXED_ROUTE apply/write block from build_r3.tcl, or gate it off.
  - Keep r3_ro_loc.xdc, which already contains the u_sens loop LUTs.
  - In verify_r3, change the check to `ro_loop_cells_loc_fixed == ro_loop_cells > 0` for both builds, and drop the route fields.
- Rebuild prod, enrol and keyleak with the existing loc file. No prod_free is needed.
- Then check:
  - IS_LOC_FIXED counts.
  - WNS ≥ 0 and WHS ≥ 0.
  - Optionally, `report_route_status` and the ROUTE of each loop net, compared prod vs enrol from the DCPs (read-only Tcl). With 2-LUT loops on fixed sites the routes will likely be identical. Compare them as evidence before going to the board.

**Option B (if A's loop routes differ, or the hardware still mismatches):**
- Put a pblock around the ring sites with EXCLUDE_PLACEMENT so no other logic can take that region.
- Re-apply FIXED_ROUTE on the 48 loop nets only.

**After the builds:**
1. Run `rtl-formal-reviewer` on all changes since a643113: 867eb1f, 3672ba1, 3d7ab7e, 59630ec, plus the uncommitted tcl/verify/constraints. Give it this file's history.
2. Get the user's board go.
3. Run calibrate_r3, register the calibration in boards.yaml, and commit.
4. Run `verify_r3 --stages hw`.
5. Run the suite alone; the secret greps must show 0 hits.
6. Commit as V1702 with no attribution.
7. Update the docs and memory.

**Acceptance:** puf_key_reconstruction_every_boot is 20/20 and hw_calibrate_load passes.

**If the hardware still mismatches with identical placement and routes:** the cause is not the lock. Re-run diag_key.py and search.py (session scratchpad, re-create them if gone) and compare against the enrol response.

## 8. Evaluation (report only, not built): enrolment from the PRODUCTION bitstream
The user asked for this on 2026-10-22. The idea: prod measures the ROs at boot, computes the helper on chip, and outputs only the helper. The raw totals never leave the chip, and the separate enrol build goes away.

**What the hardware needs** (estimates, NOT synthesized):
- `choose_helper` is a rank sort: rank_i = #{j : (cnt_j, j) < (cnt_i, i)}, and group g = {i : rank_i mod 4 = g}, ascending.
- The rank sort can reuse puf_r3's one 32-bit comparator and its two 16:1 total muxes, with the index source muxed to an FSM counter: 256 sequential steps, about 2.6 µs at 100 MHz.
- New logic:
  - 16x4-bit rank counters;
  - an i/j step counter and a small FSM;
  - a builder that places index i into group rank_i mod 4 (4 write pointers into a 64-bit result);
  - a mux onto the existing helper register;
  - one enrol command/doorbell bit and the read path for the result.
- Estimate: about **200-400 LUTs and 120 FFs**. puf_r3 is 84 LUTs today. The Option-A prod build used 16,605 of 24,450 LUTs, so the change fits with about 7,500 LUTs to spare.

**Three problems the idea does not solve by itself:**
1. **The verifier still needs the keys.** The server checks the ack CMAC under k_ctl, and k_ctl is HKDF(response || second_secret). Today the host gets the response from the enrol build's raw totals. Without them the server never learns k_ctl. On-chip enrolment must therefore also export something key-equivalent once:
   - (a) k_ctl wrapped under a transport key compiled into the bitstream. That key is readable from an unencrypted bitstream, so this is equivalent to exporting it.
   - (b) An asymmetric scheme: the chip derives a key pair from the response and outputs only the public key. This changes the R2/R3 protocol, and an ECC core costs roughly 2-5k LUTs. It probably fits the remaining ~7.5k LUTs, but that is unmeasured.
   - The helper alone is not enough for enrolment.
2. **There is no persistent "enrolment locked" state.** Artix-7 has no fabric-writable NVM; the user eFUSE is programmed over JTAG only. Any gate is per-boot, i.e. "before the helper is written this boot", so the enrol command stays reachable at every boot. Output limited to the helper is safe under the existing leak argument (`helper_leak_check`). Output that includes key material (point 1) is not safe unless an external lock is added, e.g. eFUSE-programmed at manufacture and read by the bitstream.
3. **Reliability.** Today the helper comes from the mean of 3 enrol boots. On chip it would come from one boot, unless the chip accumulates N quiet windows (+N x 16 x 32-bit adders, or reuse of the sensor totals). The groups' minimum margin, and with it the flip risk, would need re-measuring.

**What it would buy:**
- One bitstream, so the cross-build PUF identity problem (sections 4-7) disappears by construction.
- The raw-total read path (ENROL=1) is removed from the device family.
- Neither benefit holds unless problem 1 is solved, and the keyleak mutation control still needs a second build.
