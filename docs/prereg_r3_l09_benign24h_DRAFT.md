# DRAFT pre-registration: L-09 (#10) benign gate (cluster-aware, staged)

**Status: DRAFT, NOT REGISTERED.** Issue: C-09 (#30). Owner ruling applied: D-11 (independence is not accepted; clustering is measured, registered with a margin, and L-09 is sized against it). The 1% false-ALARM limit of #10 is kept.

## Registration header (filled at registration)

| Field | Value |
|---|---|
| Date registered | PENDING (owner) |
| Criteria frozen at | PENDING |
| Analysis code | `vlsi/r3/host/benign_24h.py`, `prereg_oc_reverify.py` at `91c6e12` (full SHA in the OC result) |
| OC result | `results/r3/91c6e12_20261214T142851Z_reverify_oc.json`, batch_nonce `c3e22a250bb68d7f` (entry `benign_24h`) |
| Config | `config/r3_benign_24h.json` |
| Bitstream | prod `98d7590dd5f4ea264a65ae7c0dd4793da0374de6fc6351977dc7db8dfe09207b` (L-20 batch 5, `results/r3/2ec0141_20261216T073749Z.json`; moved from `90aae4d3` on 2026-12-16, before any data for this draft, see `docs/prereg_r3_l07_amendment_batch5_bitstream.md`) |
| Registered cluster length and margin | PENDING (measured in L-07/L-08, pinned by amendment) |
| Registered hours | PENDING (from the sizing below; 24 h only if the measured length is 1) |

## Staged registration

1. L-07 and L-08 collect benign minutes (no gate on them).
2. `estimate_cluster_len` gives the mean run of consecutive ALARM minutes (needs >= 10 alarm minutes, else the gate cannot be registered); `register_cluster_len(est, margin)` rounds `mean * margin` up. Both are pinned by a docs-only amendment (`docs/prereg_r3_l09_amendment_cluster_len.md`).
3. `size_segments` fixes the L-09 hours at that length.
4. The L-09 gate runs at the pinned size. Checkpoints resume, never restart from zero.

## Rules

**Minute rule (as drafted, kept for cluster length 1).** 24 segments of 60 min; coverage >= 0.9; segment ids must be the ordered, distinct integers 0..23 (24 copies of one segment, a gap, a reorder or a non-integer id is a FAIL); PASS iff the two-sided CP95 upper bound on the false-ALARM minute fraction is <= p_bar = 0.01. At n = 1440, k <= 7 passes and k = 8 fails.

**Finding.** Under clustering the minute rule cannot be repaired by more hours: P(PASS | rate p_bar) tends to Phi(-1.96 / sqrt(L)) whatever n (0.083 at L = 2, 0.161 at L = 3), so it stays above the 0.05 bar. The sizing in the result confirms it: no hour count up to 480 makes the minute rule runnable at L >= 2.

**Event rule (CANDIDATE, needs owner approval).** It also requires the observed alarm-minute rate to stay <= p_bar (cap = p_bar x n, `EVENT_MINUTE_CAP_FACTOR` = 1.0): an event rule alone passes one long alarm as a single event (review round 3), so the rule is event bound AND observed minute rate (neither is a confidence bound on the minute rate, see below); a sustained-ALARM control and a 30-minute event in 36 h (1.39 %) both FAIL. This is an observed-rate limit, not a confidence bound on the minute rate; the owner decides whether that suffices for #10. Alarms within 5 minutes form one event; PASS iff the CP95 upper bound on events per minute is <= p_bar / L, with L the registered cluster length. Neither condition is a 95% confidence bound on the minute rate, which #10 requires: at 21 alarm minutes in 36 h the observed rate is 0.97% but even the independent-minute CP95 upper bound is 1.48%, and clustered minutes need a dependence-aware bound. **The candidate stays staged until it has a validated 95% bound on the minute rate or the owner amends #10's confidence requirement.** This changes the quantity limited (events, not minutes), which is why it is not registered by this draft. Its hours scale with L.

## OC (SW-SYNTHETIC; circular block bootstrap of planted clustered minutes, n_sim 10000 for the minute rule, 2000 for the event rule)

| Cluster length L | Minute rule: P(PASS \| p_ok) / P(PASS \| p_bar) | Minute rule runnable | Event rule: hours to be runnable (<= 480 tried) |
|---|---|---|---|
| 1 | 0.990 / 0.031 | yes (24 h) | 24 h |
| 2 | 0.920 / 0.098 | no, at any hours | 36 h |
| 3 | 0.902 / 0.161 | no, at any hours | 72 h |
| 5 | 0.828 / 0.218 | no, at any hours | 96 h |
| 10 | 0.776 / 0.232 | no, at any hours | 240 h |

(p_ok = 0.002.) Event-rule figures come from the sizing search at 2000 simulations (standard error about 0.007 near a bar); the stamped value at the registered hours is rerun at 10,000 when the length is pinned. The OC entry `benign_24h` is **not runnable until the length is measured**, by design.

## Owner actions

1. Decide whether the event rule is acceptable as the cluster-aware rule, or whether the minute rule with L = 1 is to be registered only if the measured length is 1.
2. State the margin on the measured length.
3. Docs-only registration commit; the amendment pins length and hours.

## NOT done / NOT checked

No board run; real benign clustering is unmeasured; new-bitstream alarm behaviour is unknown; board hours depend on the measured length (24 to 240 h in the table).
