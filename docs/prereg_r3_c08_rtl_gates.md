# C-08 R3 rebuild RTL: registration of the deterministic RTL-SIM, CDC and FORMAL gates

Issue #29, PR #62. Registered 2026-12-07 in a docs-only commit, before the data batch it governs.
Owner approval: PR #62 comment 7482775788 (V1702, 2026-12-07T12:59:20Z).

- Criteria frozen: the gate table below, as written here.
- Analysis code path: `verify_r3.py` (`stage_sim`, `stage_cdc`, `stage_formal`), `vlsi/r3/host/run_sims.py`,
  `scripts/ci/nightly_formal.py` (formal judge), at the code commit ``256af60``.
- Harness: `vlsi/r3/tb/test_core.py`, `test_det.py`, `test_fd.py`, `vlsi/r3/tb/cdc/`, `vlsi/r3/formal/` at ``256af60``.
- OC result: the mutation controls in the same batch (see "Operating characteristic").

## Scope

Every gate here is a deterministic RTL check (RTL-SIM, CDC sim/proof, FORMAL). None is board, routed,
latency, rate or physical evidence. The reference-ring jitter is a MODEL in sim (fixed patterns, no RNG).
Physical nonce freshness across programmings, the XADC die reading and routed LUT/timing are not gated
here: they belong to L-06 / L-07.

## Gates

Each gate must PASS on the unmutated RTL and its control must FAIL on the gate's own message or property.

| Gate (line in `verify_r3`) | PASS rule | Control(s) that must FAIL |
|---|---|---|
| `rtl_sim_rebuild_c08` | XADC reads and advances (model); nonce 0 before KDF, locked and nonzero after; R0 == B0 * ref / sum exactly; CALIB with another programming's nonce, nonce 0 or a wrong blk_sel REFUSED, output closed | ref_drop, nonce_check_drop, nonce_lock_drop, blk_check_drop, blk_lock_drop, blk_busy_drop |
| `rtl_sim_nonce_health_fail_closed` (4 samples) | stuck, dead and glitch rings never lock; nonce reads 0; CALIB with held / reset / 0 nonce REFUSED; 0 data ops | pn_health_drop, pn_var_drop, pn_dead_drop, pn_read_drop, pn_gate_drop |
| `rtl_sim_nonce_health_production_size` (NEW; NSMP/NCHG logic at 256 samples, NCHG 8, run at PUF 16/8; the 18/10 sub-window width is not exercised) | 8 changes (= NSMP/32), none 0: locks, nonce == `r3_ref.pnonce_fold` of the 256 samples the device took; 7 changes (none 0), and >= 8 changes with one 0 sample: never lock, read 0, CALIB REFUSED, 0 data ops; the recorded stimulus is exactly 256/8/0, 256/7/0 and 256/>=8/1 | pn_chg_minus1 (NCHG 7): fails on `prod_seven_changes`; pn_chg_strict (`>`): fails on `healthy 256-sample run did not lock`; pn_dead_set_drop: fails on `prod_zero_sample` |
| `rtl_sim_detector_bit_exact_both_modes` | 11/22/44/88 replays bit-exact vs `r3_ref.DetectorRef` | blk_sel_ignored (fails on `blk1_replay op`) |
| CDC bench + proof | 0 torn reads, 5 rings, reference totals exact, `puf_fv` proved | pre-fix RTL tears; puf_refrun |
| crossing classes | 17 rings x 5 = 85 for this build; pre-C-08 stamped results keep 80 | 80 fails on this build (synthetic report) |
| FORMAL P11 / b11 (`stage_formal`, judged by `nightly_formal.py`) | proved / no cex to depth; lock cover reached | nonce_cmp_drop, nonce_lock_drop, blk_cmp_drop, blk_lock_drop, blk_busy_drop, pn_health_drop, pn_n_drop, pn_dead_drop, pn_var_drop, pn_read_drop, pn_gate_drop |

## Operating characteristic

The gates are deterministic: fixed stimulus, no random seed, no sampling. So:
- P(PASS | RTL implements the rule) = 1: shown by the unmutated run in the batch.
- P(PASS | the rule is removed or weakened) = 0 for the weakening each control encodes: shown by every control
  failing on its own message in the same batch. A control that passes, or fails on another message, fails
  its line, so a gate that cannot fail is caught by the batch itself.
- Limit: a control only shows the gate catches THAT weakening. The production-size gate has controls on both
  sides of the 8-change boundary (threshold 7, strict `>`) and one for the zero-sample term.

## STOP / INCONCLUSIVE

Any FAIL line, or a control whose message is absent, fails the batch. No retry on the same SHA: a fix is a
new code commit, a new standalone suite run, a new batch. A run that does not complete (timeout, Docker
error) is INCONCLUSIVE and is re-run on the same SHA, never counted as PASS.

## Sample sizes and hours

Sim: 1 run per bench per SHA (deterministic). Formal: the 37-run matrix, depth as in `vlsi/r3/formal/`.
Board hours: 0.

## Existing runs before this registration (owner disposition required)

The batch `results/r3/e842682_20261207T093052Z.json` (42/42 PASS) and the hosted formal 54/54 log were
taken before this registration. The owner ruled them development runs, not C-08 gate evidence
(PR #62 comment 7482775788, item 2).
