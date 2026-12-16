# DRAFT pre-registration: L-08 (#9) drift legs v4 (temperature-conditioned slope, full leg verdict)

**Status: DRAFT, NOT REGISTERED.** Issue: C-09 (#30). Owner rulings applied: D-10 (120 min window, 5 h legs), D-14 (joint OC of the full leg verdict).

## Registration header (filled at registration)

| Field | Value |
|---|---|
| Date registered | PENDING (owner) |
| Criteria frozen at | PENDING |
| Analysis code | `vlsi/r3/host/drift_v4.py`, `drift_joint.py`, `prereg_oc_reverify.py` at `91c6e12` (full SHA in the OC result) |
| OC result | `results/r3/91c6e12_20261214T142851Z_reverify_oc.json`, batch_nonce `c3e22a250bb68d7f` (entry `drift_v4`) |
| Config | `config/r3_drift_legs_v4.json` (legs 5 h, window 120 min, settle 0.1; `smoke.b0_range` PENDING-L-07, `harness` PENDING-L-08) |
| Bitstream | prod `98d7590dd5f4ea264a65ae7c0dd4793da0374de6fc6351977dc7db8dfe09207b` (L-20 batch 5, `results/r3/2ec0141_20261216T073749Z.json`; moved from `90aae4d3` on 2026-12-16, before any data for this draft, see `docs/prereg_r3_l07_amendment_batch5_bitstream.md`) |
| Board time | 14 h (12 h in the first draft, +1 h on each of the two legs, D-10) |

## Criterion (the full leg verdict)

Per leg: coverage (distinct acquisition slots at the registered cadence, >= 0.9 of the window's slots, else INCONCLUSIVE; repeated timestamps count once) AND, on leg 1 (CM-on), the hourly-delta spread <= 0.03 counts per unit E[m|T] (`spread_only`, copied from v3) AND the conditioned slope |s| <= 0.1 counts/h over the final 120 min (fit y = a + k*T + s*t). Before leg 1, the smoke (live guard, no bad ops, b0 in the registered range, 300 s, >= 673 readouts, UNCAL cadence <= 0.446 s) must PASS; it is a deterministic gate. FAIL and INCONCLUSIVE both mean STOP, no retry on that bitstream.

## OC (SW-SYNTHETIC, 6698a72d check-D residuals and CM-on windows x sqrt(2), AR(1) die temperature from leg 1)

Joint bar (RC-R3-3): P(leg PASS | flat) >= 0.95 and P(leg PASS | +-0.2/h) <= 0.05, worst over the noise models.

| Leg | P(leg PASS \| flat) | P(leg PASS \| 0.2/h) | Delta stable / 0.06 step caught | Runnable |
|---|---|---|---|---|
| 1 (slope AND delta spread) | **0.9658** (worst: `cm_off_mbb_256`) | **0.0342** | 1.0 / 1.0 | **yes** |
| 2 (slope) | **0.9647** (worst: `cm_off_mbb_256`) | **0.0353** | n/a | **yes** |

The first draft (90 min, 4 h) gave 0.8242 / 0.0901 on the slope alone and was not runnable; the 120 min window and 5 h legs, both from the RC-R3-3 candidate set, meet the bars. The smoke is OC'd on planted fixtures (good PASS; six rules broken one at a time FAIL; a PENDING `b0_range` is refused), not on noise.

**Smoke.** The slope and delta rates are conditional on the smoke passing and are reported as `conditional_runnable`; the entry's own `runnable` (the FULL leg verdict) is false until the smoke range is registered. The smoke is a deterministic gate (fixtures, not noise) whose `b0_range` is PENDING, so the full leg verdict cannot PASS until it is registered. **Owner ruling needed:** accept the smoke as a separate deterministic gate with the rates labelled conditional.

**Limits.** Noise above 27 s (CM-on) / 600 s (CM-off) is not observed. Hourly delta change is modelled as sampling only. The slope and delta parts are drawn independently, as in the v3 joint OC. There is no in-leg re-check (v4 has none). The smoke range is PENDING until the L-07 calibration centre exists.

## Owner actions

1. Accept the 5 h legs and 120 min window (+2 h of board time).
2. Supply the PENDING fields after L-07 (`smoke.b0_range`) and the harness SHA through the pin amendment in `docs/prereg_r3_l07_reverify.md`.
3. Docs-only registration commit.

## NOT done / NOT checked

No board run; noise is from the old bitstream; the v3 harness's other data-quality guards (coverage hours, last-readout time, T anchor) are deterministic and not in this OC.
