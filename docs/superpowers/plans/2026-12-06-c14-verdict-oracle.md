# C-14 verdict oracle Implementation Plan

**Goal:** An executable reference model of the cumulative verdict budget, a SW-SYNTHETIC adaptive-evader simulation with per-rule mutation controls, and the oracle spec as numbered testable RTL requirements.

**Architecture:** One module `vlsi/r4/host/verdict_oracle.py` holds the budget reference (`BudgetRules`, `BudgetCounter`), a device double (`Device`: `r3_ref.DetectorRef` + FSM subset + output gate + budget), the attackers and host policies, the benign analytics, and `main()`, which writes one stamped result. Tests in `tests/unit/test_r4_verdict_oracle.py`. Spec in `docs/r4_verdict_oracle_spec.md`.

**Tech Stack:** Python 3.13, numpy, scipy (already in requirements.txt), pytest.

**Spec:** `docs/superpowers/specs/2026-12-06-c14-verdict-oracle-design.md`

## Global Constraints

- Tier of every number: SW-SYNTHETIC; parameters from MEASURED-HW `vlsi/reports/r3_rule_v2_calibration_6698a72d47d453be.json` (`fit.calib`: median 4622, mad 1, k1 12, w 16, n 4, q 3, se2_q 325, sr2_q 584, con_q 1182246; `fit.sample_sd` 2.2316, `fit.sigma_hat` 2.9792, `fit.threshold_table[0].p_worst_ub95` 1.031e-5).
- EXPLORATORY: no PASS/FAIL on the design; mutation controls are recorded as "distinguished" booleans and asserted in tests.
- Ops per 24 h: `config/r3_detector_rule.json` `requirement.ops_per_24h` (1.756e10), read, not copied.
- Result: `results/c14/<sha7>_<UTC>Z_verdict_oracle.json`, top-level `git_sha` == HEAD and `batch_nonce`; refuses an uncommitted `vlsi/r4/` tree unless `--dry DIR`.
- Deterministic: every run is seeded; the same seed gives the same numbers.
- Commit order: code+tests, then data alone, then docs. No AI attribution. No change under `vlsi/r3/rtl`, `vlsi/r3/formal` (no nightly trigger).

## Review Focus

1. K = 0 (no hit allowed) and K = 2^m - 1 (width boundary): the first hit must trip; the counter must never wrap. -> Task 1 tests.
2. A CLEAR while not in ALARM is refused by the FSM and must not reset the budget. -> Task 2 test.
3. Several resets in one op (CALIB + TRUSTED): each non-reset event leaves the count unchanged. -> Task 1 test.
4. An evader whose injection makes the per-op deviation saturate (|d| > 4096 counts) still counts as a hit, not a hold. -> Task 2 test.
5. Benign analytic table with p = 0 (no hits): K_needed = 0, without division by zero (the bound at K = 0 is not 0 bits: the tripping judgement is still visible). -> Task 4 test.

---

> Test and function names below are as planned; "As built" at the end lists where the build differs.

### Task 1: Budget reference (`BudgetRules`, `BudgetCounter`)

**Files:** Create `vlsi/r4/__init__.py`, `vlsi/r4/host/__init__.py`, `vlsi/r4/host/verdict_oracle.py`; Test `tests/unit/test_r4_verdict_oracle.py`.

**Interfaces (produces):**
- `BudgetRules(k: int, count_op_det=True, count_holds=False, trip_extra=0, raises_alarm=True, reset_on=frozenset(), width: int | None = None, public=False, drain_every=0)`: frozen dataclass; `width=None` means `bit_length(k + 1)` saturating; an explicit width wraps (the mutant). `trip_extra=1` is the off-by-one mutant. `drain_every > 0` is the leaky-bucket comparator.
- `MUTANTS: dict[str, dict]` rule-id -> kwargs overriding one rule.
- `BudgetCounter(rules)`: `.count`, `.tripped`, `.judgement(op_det: bool, r1: bool, hold: bool) -> bool` (True when this judgement trips), `.event(kind: str)` for `"por" | "clear" | "trusted" | "calib" | "mode"`, `.tick()` once per op (drain).

- [x] Tests: `test_k_hits_pass_and_the_next_trips` (K=3: 3 judgements no trip, 4th trips; K=0 first trips), `test_hold_is_not_counted_and_the_mutant_counts_it`, `test_op_det_and_r1_in_one_judgement_count_once`, `test_only_por_and_clear_reset` (trusted/calib/mode leave count), `test_wrap_mutant_wraps_and_the_spec_width_saturates` (K=63), `test_off_by_one_mutant_allows_k_plus_1`, `test_leaky_drain`.
- [x] Run, see them fail (ImportError), implement, run, see them pass.

### Task 2: Device double and attackers

**Interfaces (produces):**
- `calib_6698() -> r3_ref.Calib` and `CAL_PATH`.
- `Device(cal, rules: BudgetRules | None, seed: int, sd_off: float, con_loaded=True)` with `.state in {"TRUSTED","DEGRADED","ALARM"}`, `.op(offset: int) -> dict` keys `released, suppressed, alarm, cm, t, margin_rise, budget_public`, and host calls `.verdict_trusted()`, `.recalibrate()`, `.clear() -> bool`.
- Attackers `run(device, attacker, host, horizon) -> dict` with `observed_hits, ops, alarm_op, cause`; attackers `"benign"`, `"constant"`, `"paced_off"`, `"staircase"`, `"sign_cancel"`, `"budget_aware"`; host policies `"none"`, `"retrust"`, `"recal"`, `"autoclear"`.

- [x] Tests: `test_device_cm_off_matches_rule_v2_alarm`, `test_baseline_staircase_is_unbounded_and_never_alarms`, `test_budget_bounds_staircase_to_k`, `test_sign_cancel_keeps_the_block_sum_quiet`, `test_clear_outside_alarm_is_refused_and_keeps_the_count`, `test_saturated_deviation_counts_as_a_hit`, `test_zeroized_device_releases_nothing_after_alarm`.

### Task 3: Mutation matrix

**Interfaces (produces):** `SCENARIO_FOR: dict[str, str]` mutant -> scenario; `mutation_matrix(k, seeds, horizon) -> list[dict]` rows `{mutant, scenario, spec_hits, mutant_hits, distinguished}`.

- [x] Tests: one per mutant, `test_mutant_<id>_is_distinguished` (spec holds <= k in that scenario, mutant exceeds it or alarms benignly), plus `test_every_mutant_has_a_scenario`.

### Task 4: Benign analytics and leakage bound

**Interfaces (produces):** `p_cm_off(sd, thr) -> float`, `p_cm_per_op(cal) -> float`, `k_needed(lam: float, alpha: float) -> int` (smallest K with P(Poisson(lam) > K) <= alpha), `transcript_bits(k: int, n: float) -> float` (log2 sum_{j<=k} C(n, j)).

- [x] Tests: `test_transcript_bits_small_cases` (k=0 -> 0; k=1,n=3 -> log2 4 = 2), `test_k_needed_zero_rate`, `test_k_needed_matches_poisson_tail`, `test_benign_sim_rate_matches_analytic` (inflated sd, z within 4).

### Task 5: `main()` and the result file

- [x] `test_main_dry_writes_a_stamped_reproducible_result` (two `--dry` runs, same numbers apart from nonce/time), `test_main_refuses_uncommitted_code`.
- [x] Full suite alone (`ZT_CI=1`), code commit, run `python -m vlsi.r4.host.verdict_oracle`, data commit alone, validator strict / planted-stale / `--data-commits-ok`.

### Task 6: Spec, docs, state

- [x] `docs/r4_verdict_oracle_spec.md`: VO-n requirements, each with verification method (formal sketch / RTL-SIM against the reference / reference test) and its mutation control; the results table citing the stamped file with tier; the benign tension; NOT done.
- [x] `docs/r3_secret_inventory.md` open item points to the spec; `current_state.md` entry with the exact next step. Docs commit.

## As built (differs from the plan above)

- Names: `mutation_row` (one mutant per call; `build_result` loops) instead of `mutation_matrix`; the CM-off
  evader is attacker `"evader"` (`PACE_OFF`), not `"paced_off"`; the wrap check is
  `test_spec_width_saturates_and_the_wrap_mutant_wraps` (Task 1), the rule-v2 ALARM check is
  `test_four_hits_in_a_window_alarm_and_three_only_degrade`; reproducibility is tested on `build_result`
  (`test_build_result_is_reproducible`), not on two `--dry` runs. The test file is the list of record.
- The bound is `budget_bits(K, N) = log2 sum_{j<=K+1} C(N, j) 3^j` (review fix 783aa4a: three public
  outcomes per counted judgement; the trip is visible).
- Review fix 783aa4a also corrected the check C citation, recorded the toolchain versions in the result,
  and added self-controls for all three mutation criteria.
