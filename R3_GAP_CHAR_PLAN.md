# R3 B0 vs inter-op spacing: board characterisation (PROPOSAL, not approved, not pre-registered)

Why: the snapshot-bias bench REFUTED the handshake-collision hypothesis
(`results/r3/af2dea5_20261029T064359Z_snapshot_bias.json`, config `config/r3_snapshot_bias.json`).
Every cell had B0 bias within +-0.12 counts/op. In the logic, single-op and back-to-back are the same
regime: the rings stop and restart around every op in both, and `data_go` waits for the done
snapshot to be judged. So no collision is reachable. The check C offset (+8.6..+11.6 counts/op,
continuous CM-on vs c_on) is therefore not a logic effect of the snapshot path. What is left is
analogue: supply, temperature, and ring restart after a ~10-clk stop vs a ms stop. A regime offset
common to both modes would also be invisible to check C's CM-off side, because the CM-off median was
itself calibrated under the continuous workload, while c_on was captured single-op.

## Phase A: no rebuild (prod 6698a72d, existing registers)
- One fresh boot, enrolled keys, UNCAL -> QUARANTINED (output closed), DIAG open.
- Four cells: {CM off, CM on} x {single-op GO, continuous `wl_en`}.
- Interleaved in a fixed order across >= 8 blocks per cell, so slow drift (temperature) cancels.
- Per-op B0:
  - single-op: as `cm_model.capture`;
  - continuous: `cap_arm` (0x0050) samples the next completed op, read through DIAG `cap_vec` (0x0340).
- >= 32,768 ops per cell. Block-bootstrap 95% CI half-width <= 0.15 counts, never widened.
- Measures:
  - D_off = E[B0 | cont, CM off] - E[B0 | single, CM off]
  - D_on = the same with CM on
  - D_on - D_off
- Decision rules (fixed before the run):
  - **Common regime offset:** D_on and D_off both >= 3, and |D_on - D_off| <= 0.5. Fix: calibrate the median and c_on in the regime the device runs in.
  - **CM-specific regime offset:** D_on >= 3 and |D_off| <= 0.5.
  - **Not reproduced:** any other outcome. Report it and stop.
- Positive control: the check C stimulus on, in one cell. B0 must move >= 3 counts, else the run is VOID.

## Phase B: needs RTL + rebuild + user approval
- `WL_GAP` register: a fixed on-chip idle gap, in clks, between workload ops, so the spacing does not depend on the host.
- Cost: one 16-bit counter + compare, about 20 LUT / 20 FF against the 24,450 budget. The rebuild needs re-enrolment and recalibration.
- Characterisation: B0 vs gap in {core minimum, 16, 64, 256, 1024, 4096, 65535} clks x both modes, same CI rule.
- STEP 2's "c_on and median under continuous workload at a fixed on-chip spacing, detection at >= 2 spacings" needs the same register.

Recommendation: Phase A first. It is cheap, and it decides whether Phase B, or any calibration change, is needed.
