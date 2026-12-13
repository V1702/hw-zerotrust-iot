# DRAFT pre-registration: L-08 (#9) drift legs v4 (temperature-conditioned slope)

**Status: DRAFT, NOT REGISTERED.** Issue: C-09 (#30). Needs owner approval of D-10 and a docs-only registration commit.

## Registration header (filled at registration)

| Field | Value |
|---|---|
| Date registered | PENDING (owner) |
| Criteria frozen at | PENDING |
| Analysis code | `vlsi/r3/host/drift_v4.py` at `92fa801fe23b8ff0ef1244c96d7436e01869fe63` |
| OC result | `results/r3/92fa801_20261213T152246Z_reverify_oc.json`, batch_nonce `688d3920cb0d926f` (entry `drift_v4`) |
| Config | `config/r3_drift_legs_v4.json` (from v3; `smoke.b0_range` and `harness` PENDING-L-07 / PENDING-L-08) |
| Bitstream | prod `90aae4d388bdf94a74f020ad53a829c7c29cbd5316b004e05a4c6d5c1fe59c4a` |
| Board time | 12 h |

## Criterion

Per leg, fit y = a + k*T + s*t over the final 90 min window (T = die temperature regressor). The leg passes iff |s| <= 0.1 counts/h and coverage >= 0.9 (otherwise INCONCLUSIVE). v3's delta/spread rule and smoke test stay in the L-08 harness and are **not** re-OC'd here (stated limit). FAIL and INCONCLUSIVE both mean STOP, no retry on that bitstream.

## OC (SW-SYNTHETIC, 6698a72d check-D residuals x sqrt(2), AR(1) die temperature sd 0.103 degC, tau 9.1 min)

Worst case over noise models (`cm_off_mbb_256`): P(PASS | slope 0) = **0.8242**, P(PASS | slope 0.2/h) = **0.0901**. `cm_off_mbb_64`: 0.8757 / 0.0637. CM-on models and short-block CM-off models are runnable (e.g. `cm_on_ar1` 0.9986 / 0.001).

**NOT RUNNABLE at the proposed values (D-10):** worst-case P(PASS | null slope) 0.824 < 0.90 and P(PASS | slope 0.2/h) 0.09 > 0.05. The raw (unconditioned) slope pass rate is about equal (0.80), so the temperature conditioning is not the cause; the slow component of the sqrt(2)-scaled noise is. No threshold was changed. **Owner ruling needed:** longer window, a tighter/looser slope bound, or accept the unscaled-noise OC.

## Owner actions

1. Rule on D-10 (NOT RUNNABLE above).
2. Supply the PENDING fields (`smoke.b0_range` after L-07, harness SHA).
3. Docs-only registration commit.

## NOT done / NOT checked

No board run; the v3 delta/spread rule and smoke are not re-OC'd; noise is from the old bitstream; slow-noise structure of the new bitstream is unmeasured.
