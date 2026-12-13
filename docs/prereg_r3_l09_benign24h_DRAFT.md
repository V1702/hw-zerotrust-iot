# DRAFT pre-registration: L-09 (#10) 24 h benign gate

**Status: DRAFT, NOT REGISTERED.** Issue: C-09 (#30). Needs owner approval of D-11 and a docs-only registration commit.

## Registration header (filled at registration)

| Field | Value |
|---|---|
| Date registered | PENDING (owner) |
| Criteria frozen at | PENDING |
| Analysis code | `vlsi/r3/host/benign_24h.py` at `31758bc` (full SHA in the OC result) |
| OC result | `results/r3/31758bc_20261213T164053Z_reverify_oc.json`, batch_nonce `3d373e744d032d94` (entry `benign_24h`) |
| Config | `config/r3_benign_24h.json` |
| Bitstream | prod `90aae4d388bdf94a74f020ad53a829c7c29cbd5316b004e05a4c6d5c1fe59c4a` |
| Board time | 24 h plus checkpoints (resume, never restart from zero) |

## Criterion

24 segments of 60 min; coverage >= 0.9 of minutes else INCONCLUSIVE. A false-ALARM minute is any on-die ALARM in the minute. PASS iff the two-sided CP95 upper bound on the false-ALARM minute fraction is <= p_bar = 0.01 on the observed number of minutes. At n = 1440, k <= 7 passes and k = 8 fails; the minimum n for a zero-miss pass is 368. FAIL and INCONCLUSIVE both mean STOP, no retry on that bitstream. The segments must be the ordered, distinct ids 0..23 (24 copies of one segment, a gap or a reorder is a FAIL). Incomplete, restarted or malformed runs are refused by the guards.

## OC (SW-SYNTHETIC; decided on the worse of binomial and circular block bootstrap)

At the registered assumption of independent minutes (cluster length 1): P(PASS | true false-ALARM rate p_ok = 0.002) = **0.990**, P(PASS | true rate p_bar = 0.01) = **0.0309** -> runnable. Binomial alone: 0.9906 / 0.0248.

| Cluster length (min) | P(PASS \| p_ok) | P(PASS \| p_bar) | Runnable |
|---|---|---|---|
| 1 | 0.990 | 0.031 | yes |
| 2 | 0.920 | 0.098 | **no** |
| 3 | 0.902 | 0.161 | **no** |
| 5 | 0.828 | 0.218 | **no** |
| 10 | 0.776 | 0.232 | **no** |

`fragile_to_clustering` is true: the gate is runnable **only if benign false-ALARM minutes are independent (D-11)**. Real clustering is unmeasured. **Owner ruling needed:** accept the independence assumption, or register a cluster-aware rule (more minutes or a larger p_bar).

## Owner actions

1. Rule on D-11 (independent minutes).
2. Docs-only registration commit.

## NOT done / NOT checked

No board run; real benign clustering unmeasured; new-bitstream alarm behaviour unknown.
