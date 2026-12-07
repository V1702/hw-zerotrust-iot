# C-09 (#30) R3 rebuild: pre-registrations for every re-verification check: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Status:** PLAN, ready but NOT started. No code, config, result or pre-registration exists yet. Execution starts
only when the entry gate (section 0) holds.

**Goal:** Every check that L-07 (#8), L-08 (#9) and L-09 (#10) will run on the rebuilt R3 bitstream gets three
things before any board time: a DRAFT pre-registration, a pure judge function that turns raw records into
PASS / FAIL / INCONCLUSIVE, and a coded operating-characteristic (OC) check. Every refusal in a judge or OC check
has a unit test that can fail.

**Architecture:** There is one shared OC primitives module, and one judge+OC module per downstream issue (L-07,
L-08, L-09). Each module reads its registered constants from one config JSON, so the board harness (built in
L-07..L-09, not here) and the OC check read the same numbers. A single runner writes one stamped OC result. Three
DRAFT pre-reg docs cite that result. The existing pattern is reused throughout: `vlsi/r3/host/prereg_oc_r3.py`
(exact CP bounds, mutation-tested guards), `vlsi/r3/host/drift_oc.py` (AR/MBB noise OC), and
`vlsi/r3/host/validate_stamps.py` (stamps).

**Tech Stack:** Python 3.13, numpy, scipy.stats (beta, binom), pytest. Docker is not needed: there is no RTL, sim
or formal in this issue.

**Spec:** issue #30 (C-09); `docs/r3_rebuild_scope_DRAFT.md` section 2 (re-verification table, items 7-13);
`docs/r3_rebuild_rtl_C08.md` "Laptop hand-off"; issues #8, #9, #10; WORKFLOW.md section 4; PR_ACCEPTANCE.md C, D, E.

---

## 0. Entry gate (check before Task 1; if any line fails, stop and comment on #30)

| # | Condition | How to check | Why |
|---|---|---|---|
| G1 | L-06 (#7) merged into `phase-r3-fixes`: the new prod bitstream exists, with SHA-256, routed utilisation and ring-lock reports | `gh api repos/v1702/hw-zerotrust-iot/issues/7 --jq .state` == `closed`; `vlsi/r3/build/*.provenance.json` for the new build on the phase tip | the configs pin `bitstream_sha256`, and the ring-lock check needs the routed lock table (17 rings incl. `u_ref`) |
| G2 | L-04 / L-05 (Session A/B on 6698a72d) merged, or the owner states they will not run before C-09 | #5 (L-04) and #6 (L-05) closed, results under `results/r3/` | they measure sigma_anchor, k and the waster effect. The OC noise models (Tasks 4, 6, 7) use them; without them the OC falls back to check D / leg 1 noise and says so |
| G3 | No open waiver closing check or post-merge nightly check (WORKFLOW 7.1, 7.5) | read the last merged PRs' comments | a claim is blocked otherwise |
| G4 | Branch `C-09-r3-reverify-preregs` is merged-forward onto the phase tip | `git fetch origin phase-r3-fixes && git merge --no-edit origin/phase-r3-fixes` | it was cut at ae4f17e on 2026-12-07 |

If G1 still fails but the owner wants to proceed, every `bitstream_sha256` stays `"PENDING-L-06"`. The config
loaders (Task 2) then refuse to judge, so nothing can produce a verdict until it is filled in by an amendment
before data.

## Global Constraints

- Cloud lane only: no board, Vivado or deployed host. Never simulate the board and call it a board result.
- Tiers on every number: OC figures are `SW-SYNTHETIC` (planted effects) on noise models taken from `MEASURED-HW`
  6698a72d data. The label says which source: leg 1 (`b317d73` raw), check D, or L-04/L-05.
- Registered constants live in `config/r3_reverify_l07.json`, `config/r3_drift_legs_v4.json` and
  `config/r3_benign_24h.json`. No constant is duplicated in code. Code reads the config.
- An OC gate is RUNNABLE iff P(PASS | registered minimum effect) >= 0.90 (0.95 where stated) and
  P(PASS | null) <= 0.05, with >= 10,000 simulations for simulated OCs (RC-R3-1 form). A deterministic check has
  no OC probability: its OC is a planted-bad fixture that must FAIL plus a good fixture that must PASS.
- Every judge returns `{"verdict": "PASS"|"FAIL"|"INCONCLUSIVE"|"NOT-EVALUABLE", ...}`. FAIL and INCONCLUSIVE
  both mean STOP, with no retry on that bitstream.
- Mutation controls are per rule: each guard is an injectable argument or module constant, and each has its own
  test (PR_ACCEPTANCE D2).
- Commit order: (1) code + config, (2) the OC result file alone, (3) docs. The later registration commit, after
  owner approval, contains docs only.
- No AI attribution anywhere. Conventional Commits. Push only `C-09-r3-reverify-preregs`. Run
  `python scripts/ci/precheck.py` before every push.
- Git LFS: fetch only the raw files the OC reads, with `git lfs pull -I "<path>" -X ""`. Never a bare pull.
- Full suite run alone before every code commit:
  `ZT_CI=1 env -u ZT_ALERT_WEBHOOK_URL python -m pytest -q -p no:cacheprovider`.

## Owner decisions (proposed by the builder; each goes in the DRAFT docs as PROPOSED until approved)

| ID | Decision | Proposed value | OC basis (computed 2026-12-07, binomial, independent trials) |
|---|---|---|---|
| D-1 | PUF reliability | 20/20 production boots reconstruct keys | P(PASS \| per-boot fail 0.001) = 0.980; P(PASS \| 0.14) = 0.049. The gate only detects a fail rate >= 14 %. That is stated as its limit, not as a reliability figure |
| D-2 | Block sizes calibrated | `blk_sel` 0 (11 ops) and 3 (88 ops) | scope doc section 3 budgets 2 sizes |
| D-3 | Calibration direct estimation per size | as check D: >= 32,768 fresh ops, \|mean - c\| <= 0.5, CI half-width <= 0.15, max(\|lo\|,\|hi\|) <= 0.6 | OC Task 4: P(PASS \| offset 0) >= 0.95, P(PASS \| offset 1.0) <= 0.05 |
| D-4 | Recal at programming | N = 24 programmings (shared with check D boots): before CALIB the output is closed and `pn_lock` = 1; a CALIB carrying the previous programming's nonce is refused; 24/24 | P(PASS \| per-programming leak 0.002) = 0.953; P(PASS \| 0.12) = 0.047 |
| D-5 | Nonce distinctness | same 24 programmings: all `pnonce` nonzero, all distinct, all locked | it catches a stuck or replayed nonce (deterministic). Birthday OC: P(all distinct \| 8-bit entropy) = 0.329, 12-bit 0.935. **Limit: 24 reads cannot show more than about 7 bits of entropy**, so no entropy figure is claimed |
| D-6 | XADC vs JTAG hw_sysmon | paired reads in a separate window (never during a measurement): CI95 of the mean difference inside +-1.0 degC; the sample counter advances on every read | OC Task 4: P(PASS \| bias 0) >= 0.95, P(PASS \| bias 1.5 degC) <= 0.05, with LSB 0.1230 degC quantisation |
| D-7 | Reference-ring cancellation | the temp-step C1 rule (RC-R3-12) applied to `b0_diff`: k_diff CI95 half-width <= 0.10 counts/degC AND \|k_diff\| CI95 upper <= 0.21 (half of Phase A k = 0.42) | reuses `prereg_oc_r3.temp_oc` with k grid (0, 0.21, 0.42) |
| D-8 | Check E (on-die verdict path, new) | calibrated board, waster on at the effect-ladder setting, chosen `blk_sel`: on-die ALARM per waster-on minute, CP95 lower >= 0.95 over 72 minutes (the D2 rule, read from the chip, not replayed); plus on-die vs offline replay agree on 72/72 minutes; NOT-EVALUABLE if \|primary mean\| < MDS(blk_sel) (8.75 at 11 ops, 3.30 at 88) | 72/72 -> 0.95005; 71/72 fails |
| D-9 | Checks C and D | acceptance text copied verbatim from `config/r3_cm_check_c.json` / `_d.json`; only bitstream, calibration and harness fields change | OC recomputed on the new config (Task 5) |
| D-10 | Drift v4 (L-08) | v3 legs and rule (\|final-window slope\| <= 0.1 counts/h, 90 min window, 4 h legs) on `b0_diff`, with XADC T logged per readout. Temperature-conditioned: slope of the residual after regressing on T (one k fitted per leg) is the gated statistic; raw slope reported | RC-R3-1: P(PASS \| 0) >= 0.90, P(PASS \| 0.2/h) <= 0.05 |
| D-11 | 24 h benign (L-09) | 24 x 1 h segments = 1,440 off-minutes; false-ALARM minute = any on-die ALARM in the minute; PASS iff CP95 upper (two-sided) <= 0.01 on the observed n. At n = 1,440 that is k <= 7. Coverage < 0.9 in any segment -> INCONCLUSIVE; every event listed | binomial: P(PASS \| 0.002) = 0.991, P(PASS \| 0.01) = 0.025; Task 7 repeats the OC with minute dependence (block bootstrap) |

## File structure

| File | Create/Modify | Responsibility |
|---|---|---|
| `vlsi/r3/host/oc_common.py` | Create | exact bounds, zero-miss n, k_max for an upper bound, binomial/all-pass OC, minute block bootstrap, `runnable()` |
| `config/r3_reverify_l07.json` | Create | L-07 registered constants (D-1..D-9), bitstream, checks list |
| `vlsi/r3/host/reverify_l07.py` | Create | config loader + pure judges for each L-07 check + their OC functions |
| `config/r3_cm_check_c_v2.json`, `config/r3_cm_check_d_v2.json` | Create | checks C/D re-registered for the new bitstream (old files untouched, append-only) |
| `config/r3_drift_legs_v4.json` | Create | L-08 legs (D-10) |
| `vlsi/r3/host/drift_v4.py` | Create | temperature-conditioned slope judge + OC (wraps `drift_oc`) |
| `config/r3_benign_24h.json` | Create | L-09 (D-11) |
| `vlsi/r3/host/benign_24h.py` | Create | segment/minute judge + OC |
| `vlsi/r3/host/prereg_oc_reverify.py` | Create | runner: every OC -> one stamped `results/r3/<sha7>_<ts>_reverify_oc.json` |
| `tests/unit/test_oc_common.py`, `test_reverify_l07.py`, `test_drift_v4.py`, `test_benign_24h.py`, `test_prereg_oc_reverify.py` | Create | tests listed per task |
| `scripts/ci/check_inputs.json` | Modify | not needed unless a workflow reads the new files (the unit suite already covers `tests/unit`); verify with `test_ci_inputs_hash.py` |
| `docs/prereg_r3_l07_reverify_DRAFT.md`, `docs/prereg_r3_l08_drift_v4_DRAFT.md`, `docs/prereg_r3_l09_benign24h_DRAFT.md` | Create | DRAFT pre-regs (WORKFLOW 4.1 fields) |
| `current_state.md` | Modify | one dated line at the top with the exact next step |

Non-goals: the board harnesses (L-07..L-09 build them; they call these judges); any RTL or bitstream change; any
amendment to a registered criterion. Anti-goal: a gate whose OC we did not run, or one that passes on a planted
null.

## Review Focus

1. **A short or gappy run judged as if complete.** Fewer minutes, boots or ops than registered must give
   INCONCLUSIVE (coverage) or FAIL (count). It must never PASS on fewer samples. Test owner: Tasks 4, 6, 7
   (`*_short_run_*`).
2. **Config still `PENDING-L-06`, or a record from another bitstream.** The judge must refuse (raise
   `ReverifyConfigError`) instead of judging. Test owner: Task 2 (`test_pending_bitstream_refuses`,
   `test_record_bitstream_mismatch_refuses`).
3. **NaN / missing fields in a record** (a dropped XADC read, a nonce read as None). These count as a failed
   sample, never as skipped. Test owner: Task 3 (`test_nonce_none_is_fail`), Task 4 (`test_xadc_nan_counts_as_fail`).
4. **Minute dependence** making the independent-binomial OC optimistic for L-09 and check E. The bootstrap OC
   must be reported next to the binomial one, and RUNNABLE is decided on the worse of the two. Test owner: Task 7
   (`test_runnable_uses_worse_of_binomial_and_bootstrap`).
5. **Both sides of each bound.** k = 7 at n = 1,440 must PASS and k = 8 must FAIL; 72/72 PASS and 71/72 FAIL;
   0.50 PASS and 0.5001 FAIL. Test owner: every judge task (`*_boundary`).

---

### Task 1: Shared OC primitives

**Files:** Create `vlsi/r3/host/oc_common.py`; Test `tests/unit/test_oc_common.py`

**Interfaces:**
- Consumes: `prereg_oc_r3.cp(x, n) -> (lo, hi)` (re-exported, not copied).
- Produces:
  - `cp(x: int, n: int) -> tuple[float, float]`
  - `zero_miss_n(bar: float, upper: bool) -> int`: the smallest n at which 0 failures (upper=False: n/n successes) reach the bar
  - `k_max(n: int, p_bar: float) -> int`: the largest k with `cp(k, n)[1] <= p_bar`, or -1 if none
  - `all_pass_oc(n: int, p_fail: float) -> float`: `(1 - p_fail) ** n`
  - `binom_pass(n: int, kmax: int, p: float) -> float`: `binom.cdf(kmax, n, p)`
  - `block_bootstrap_counts(flags: np.ndarray, block: int, n_out: int, n_sim: int, rng) -> np.ndarray`: event counts of n_out-length resampled series (circular MBB)
  - `runnable(p_min: float, p_null: float, bar_min: float = 0.90, bar_null: float = 0.05) -> bool`

- [ ] **Step 1: Write the failing tests** in `tests/unit/test_oc_common.py`:
  - `test_cp_matches_prereg_oc_r3`: `oc_common.cp is prereg_oc_r3.cp`
  - `test_zero_miss_n`: `zero_miss_n(0.95, upper=False) == 72`; `zero_miss_n(0.01, upper=True) == 368`
  - `test_k_max_boundary`: `k_max(1440, 0.01) == 7`; `k_max(720, 0.01) == 2`; `k_max(368, 0.01) == 0`; `k_max(100, 0.01) == -1`
  - `test_all_pass_oc_values`: `round(all_pass_oc(20, 0.001), 4) == 0.9802`; `round(all_pass_oc(20, 0.14), 4) == 0.0490`; `round(all_pass_oc(24, 0.12), 4) == 0.0465`
  - `test_binom_pass_values`: `round(binom_pass(1440, 7, 0.002), 4) == 0.9906`; `round(binom_pass(1440, 7, 0.01), 4) == 0.0248`
  - `test_block_bootstrap_preserves_rate`: iid flags at p = 0.01, n 10,000, block 30 -> mean count / n_out within 0.002 of 0.01 (seed 20261207)
  - `test_block_bootstrap_inflates_variance_for_clustered`: flags in runs of 10 -> count variance at block 30 > 3 x the variance at block 1
  - `test_runnable_both_sides`: `runnable(0.95, 0.05)` True; `runnable(0.89, 0.01)` False; `runnable(0.99, 0.051)` False

- [ ] **Step 2:** `python -m pytest -q tests/unit/test_oc_common.py`. Expected: FAIL (`ModuleNotFoundError: vlsi.r3.host.oc_common`).
- [ ] **Step 3:** Implement the functions above. `k_max` scans k upward from 0 and stops at the first k whose upper bound exceeds the bar.
- [ ] **Step 4:** Re-run. Expected: 8 passed.
- [ ] **Step 5:** No commit yet. Tasks 1-8 go into one code+config commit (Task 9), so the stamp SHA covers all the analysis code.

### Task 2: L-07 config and loader

**Files:** Create `config/r3_reverify_l07.json`, `vlsi/r3/host/reverify_l07.py` (loader part); Test `tests/unit/test_reverify_l07.py`

**Interfaces:**
- Produces: `class ReverifyConfigError(Exception)`;
  `load_config(path: Path | None = None) -> dict` (default `config/r3_reverify_l07.json`; raises if `bitstream_sha256` is not 64 hex chars, which covers `"PENDING-L-06"`, or if any check in `CHECKS` is missing);
  `require_bitstream(cfg: dict, record_sha: str) -> None` (raises on mismatch);
  `CHECKS = ("ring_lock", "puf_enrol", "puf_reliability", "calibration", "phase_a", "fail_closed", "recal_programming", "nonce_distinct", "xadc_vs_sysmon", "ref_cancellation", "check_c", "check_d", "check_e")`.
- Config keys: `check`, `status: "DRAFT"`, `bitstream_sha256`, `board_serial: "210292B578F2A"`, and one object per check holding D-1..D-9 values (`n_boots: 20`, `blk_sel: [0, 3]`, `ops_min: 32768`, `mean_tol: 0.5`, `hw_max: 0.15`, `abs_bound: 0.6`, `n_programmings: 24`, `xadc_tol_c: 1.0`, `xadc_lsb_c: 0.1230`, `k_hw_max: 0.10`, `k_upper_max: 0.21`, `e_minutes: 72`, `e_lo_bar: 0.95`, `mds: {"0": 8.75, "3": 3.30}`).

- [ ] **Step 1: Write the failing tests:**
  - `test_pending_bitstream_refuses`: a tmp config with `"PENDING-L-06"` -> `pytest.raises(ReverifyConfigError)`
  - `test_good_config_loads`: a tmp config with `"a"*64` loads and `set(CHECKS) <= cfg.keys()`
  - `test_missing_check_refuses`: drop `check_e` -> raises
  - `test_record_bitstream_mismatch_refuses`: `require_bitstream(cfg, "b"*64)` raises; `"a"*64` passes
  - `test_committed_config_is_draft`: the committed file has `status == "DRAFT"`, and its bitstream field is either 64 hex or `"PENDING-L-06"`
- [ ] **Step 2:** Run. Expected: FAIL (import error).
- [ ] **Step 3:** Write the config (bitstream from G1, else `"PENDING-L-06"`) and the loader.
- [ ] **Step 4:** Run. Expected: 5 passed.

### Task 3: L-07 deterministic judges (ring lock, fail-closed, recal at programming, nonce)

**Files:** Modify `vlsi/r3/host/reverify_l07.py`; Test `tests/unit/test_reverify_l07.py`

**Interfaces (all pure; records are lists of dicts the L-07 harness will write):**
- `judge_ring_lock(lock: dict, routed: dict) -> dict`: PASS iff, for every ring in `lock` (16 PUF/sensor rings + `u_ref`), the routed LUT sites, pins and route strings equal the locked ones; `missing`/`moved` listed.
- `judge_fail_closed(recs: list[dict]) -> dict`: rules `uncal_refused` (TRUSTED verdict acked REFUSED, QUARANTINED, out_open 0, ct_released constant), `no_con` (copied from check C `fail_closed_no_con`), `unlocked_calib_refused` (CALIB while `pn_lock` == 0 refused). One boolean per rule; PASS iff all.
- `judge_recal(progs: list[dict], n: int) -> dict`: per programming `out_open_before_calib == 0`, `pn_lock == 1`, `stale_calib_refused` (CALIB with the previous programming's nonce is refused), `fresh_calib_trusted`; PASS iff `len(progs) >= n` and all hold.
- `judge_nonce(progs: list[dict], n: int) -> dict`: PASS iff `len >= n`, every `pnonce` is an int != 0 (None counts as a failure), and all are distinct; reports duplicates.

- [ ] **Step 1: Write the failing tests** (each refusal shown with its guard off, plus its accepts-good pair):
  - `test_ring_lock_pass_and_moved_lut_fails`: identical dicts PASS; move one `u_ref` LUT site -> FAIL with `moved == ["u_ref"]`
  - `test_ring_lock_missing_ref_ring_fails`: routed dict without `u_ref` -> FAIL (the 17th ring is required)
  - `test_fail_closed_each_rule_fails_alone`: parametrised over the 3 rules. The good record PASSes; flipping only that rule's field FAILs, and the other rules stay True
  - `test_recal_24_of_24_pass_boundary`: 24 good -> PASS; 23 good -> FAIL (short); 24 with one `stale_calib_refused` False -> FAIL
  - `test_recal_open_before_calib_fails`: one `out_open_before_calib == 1` -> FAIL
  - `test_nonce_distinct_pass`: 24 distinct nonzero -> PASS
  - `test_nonce_duplicate_fails`: two equal -> FAIL, `duplicates` lists them
  - `test_nonce_zero_fails` and `test_nonce_none_is_fail` (Review Focus 3)
  - `test_nonce_guard_off_mutation`: monkeypatch the distinctness guard (`_distinct=lambda xs: True`) -> the duplicate case PASSes, which shows the guard does the work
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement. Guards are module-level helpers (`_distinct`, `_nonzero`) so the tests can patch each one.
- [ ] **Step 4:** Run. Expected: all pass.

### Task 4: L-07 statistical judges + OC (PUF, calibration, XADC, reference ring, Phase A, check E)

**Files:** Modify `vlsi/r3/host/reverify_l07.py`; Test `tests/unit/test_reverify_l07.py`

**Interfaces:**
- Consumes: Task 1 (`all_pass_oc`, `cp`, `runnable`); `prereg_oc_r3.minute_check`, `temp_step_check`, `temp_oc`; check D noise via `vlsi/r3/host/cm_check_d.py` loaders. With G2: also L-04/L-05 results.
- Produces:
  - `judge_puf(boots: list[dict], n: int) -> dict`: PASS iff `len >= n` and every boot has `key_is_zero == 0 and ack_mac_ok`. `puf_oc(n) -> {"p_pass_at_0.001", "p_pass_at_0.14", "detects_fail_rate_ge"}`
  - `judge_calibration(ops: np.ndarray, centre: float, cfg: dict) -> dict`: the D-3 rule, per `blk_sel`. `calibration_oc(noise, cfg, rng, n_sim=10000) -> {"p_pass_offset0", "p_pass_offset1", "runnable"}`, with noise from the check D block bootstrap
  - `judge_xadc(pairs: list[tuple[float|None, float|None, int]], cfg) -> dict` (xadc_c, sysmon_c, sample_counter): a None or NaN pair, or a counter that does not advance -> FAIL. `xadc_oc(cfg, rng, n_sim=10000)` at bias 0 and 1.5 degC
  - `judge_ref_cancellation(s: dict, cfg, rng) -> dict`: calls `temp_step_check` on `b0_diff`, then applies D-7. `ref_oc(resid, cfg)` uses k grid (0, 0.21, 0.42)
  - `judge_phase_a(rec: dict, cfg) -> dict`: the decision rule copied verbatim from `config/r3_regime_char.json["decision"]`, re-pointed at the new bitstream (read it first; do not invent a rule)
  - `judge_check_e(on_die: list[bool], replay: list[bool], primary_mean: float, blk_sel: int, cfg) -> dict`: `minute_check` on `on_die` with the MDS taken from `cfg["mds"][str(blk_sel)]`; FAIL if `on_die != replay` on any minute

- [ ] **Step 1: Write the failing tests:**
  - `test_puf_20_of_20_boundary`: 20 good PASS; 19 good + 1 `ack_mac_ok False` FAIL; 19 boots FAIL
  - `test_puf_oc_values`: `0.98 <= puf_oc(20)["p_pass_at_0.001"]` and `puf_oc(20)["p_pass_at_0.14"] <= 0.05`
  - `test_calibration_boundary`: mean offset 0.50 with half-width 0.10 PASS; 0.5001 FAIL; half-width 0.151 FAIL; `abs_bound` 0.61 FAIL; 32,767 ops FAIL (short run, Review Focus 1)
  - `test_calibration_oc_runnable`: on synthetic AR(1) noise (phi 0.5, sd 1.64, seed 20261207), `p_pass_offset0 >= 0.95` and `p_pass_offset1 <= 0.05`
  - `test_calibration_guard_off_mutation`: hw_max patched to inf -> the 0.151 case PASSes
  - `test_xadc_pass_and_bias_fails`: 200 pairs at bias 0 (sd 0.3) PASS; bias 1.5 FAIL
  - `test_xadc_nan_counts_as_fail` and `test_xadc_stale_counter_fails` (counter repeats once -> FAIL)
  - `test_xadc_oc_runnable`
  - `test_ref_cancellation_k0_pass_k042_fail`: `temp_step` schedule from `prereg_oc_r3.schedule` with k 0 -> PASS; k 0.42 -> FAIL
  - `test_ref_oc_runnable`: P(PASS | k 0) >= 0.95, P(PASS | k 0.42) <= 0.05
  - `test_check_e_72_of_72_boundary`: 72 True PASS at blk 0 with mean -12; 71 + 1 False FAIL
  - `test_check_e_mds_per_block_size`: mean -5.0 is NOT-EVALUABLE at blk 0 (MDS 8.75) and evaluable at blk 3 (MDS 3.30)
  - `test_check_e_replay_disagreement_fails`: on_die == all True, replay differs on one minute -> FAIL
  - `test_phase_a_rule_matches_registered_text`: the judge's rule string equals the `decision` text in `config/r3_regime_char.json` (a copy, not an invented rule)
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement. The OC functions take `rng` and `n_sim`; the tests use n_sim 2,000 to keep them under 10 s, and the runner uses 10,000.
- [ ] **Step 4:** Run. Expected: all pass. Total time for this test file < 30 s.

### Task 5: Checks C and D re-registered for the new bitstream

**Files:** Create `config/r3_cm_check_c_v2.json`, `config/r3_cm_check_d_v2.json`; Modify `vlsi/r3/host/reverify_l07.py` (`load_cm_v2`, `cm_oc`); Test `tests/unit/test_reverify_l07.py`

**Interfaces:**
- `load_cm_v2(which: str) -> dict`: which is "c" or "d"; refuses PENDING the same way as Task 2.
- `cm_oc(which: str, noise, rng, n_sim) -> dict`: check C margin Poisson P(PASS | model rate) and P(PASS | 10x rate); check D direct estimation `p_correct` (the reference figure is 0.997 at 24 boots on 6698a72d, from current_state). Both are recomputed here.

- [ ] **Step 1: Write the failing tests:**
  - `test_cm_v2_acceptance_verbatim`: `v2["acceptance"] == v1["acceptance"]` for C and for D (D-9: criteria not changed)
  - `test_cm_v2_points_at_new_bitstream`: `v2["bitstream_sha256"] != v1["bitstream_sha256"]` and `v2["supersedes"]` names the v1 file
  - `test_cm_v1_files_unchanged`: the sha256 of `config/r3_cm_check_c.json` and `_d.json` equal their values at ae4f17e (append-only)
  - `test_cm_oc_runnable`: both OCs give `runnable` True on the committed noise models
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Copy the v1 JSONs, then change only `bitstream*`, `calibration`, `harness`, `status: "DRAFT"`, and add `supersedes`, `version: 2`. Implement the two functions.
- [ ] **Step 4:** Run. Expected: all pass.

### Task 6: L-08 drift v4 (temperature-conditioned)

**Files:** Create `config/r3_drift_legs_v4.json`, `vlsi/r3/host/drift_v4.py`; Test `tests/unit/test_drift_v4.py`

**Interfaces:**
- Consumes: `drift_oc.slope_stat`, `drift_oc.noise_models`, `drift_oc.oc`, `drift_oc.ar1_series`.
- Produces:
  - `conditioned_slope(t_h: np.ndarray, y: np.ndarray, temp_c: np.ndarray, window_min: int) -> dict`: fits y = a + k*T + s*t over the final window; returns `{"slope", "ci95", "k", "raw_slope"}`
  - `judge_leg(rec: dict, cfg: dict, leg: str) -> dict`: coverage < `coverage_min` -> INCONCLUSIVE; `|slope| <= 0.1` -> PASS, else FAIL; NaN T counts toward missing coverage
  - `drift_v4_oc(segs, temp_model, cfg, rng, n_sim=10000) -> dict`: P(PASS | slope 0, T wander from the L-04/L-05 or leg 1 log) and P(PASS | slope 0.2/h)
- Config: v3 keys copied with `version: 4`, `supersedes: "config/r3_drift_legs_v3.json"`, `signal: "b0_diff"`, `temperature: "xadc"`, `gated_stat: "t_conditioned_slope"`, `bitstream_sha256`.

- [ ] **Step 1: Write the failing tests:**
  - `test_conditioned_slope_removes_temperature`: y = 0.42*T + noise with T ramping 2 degC over 90 min -> |raw_slope| > 0.3/h but |slope| < 0.05/h
  - `test_conditioned_slope_keeps_real_drift`: y = 0.2*t_h + 0.42*T -> slope within 0.03 of 0.2
  - `test_leg_boundary`: slope 0.10 PASS, 0.1001 FAIL
  - `test_leg_low_coverage_inconclusive`: coverage 0.89 -> INCONCLUSIVE, even with slope 0 (Review Focus 1)
  - `test_leg_nan_temperature_reduces_coverage`
  - `test_temperature_guard_off_mutation`: T regressor removed (patched) -> the first test's case FAILs
  - `test_v4_config_copies_v3_rule`: `legs`, `settle`, `coverage_min` equal v3's; only the new keys differ
  - `test_drift_v4_oc_runnable`: on AR(1) noise -> `>= 0.90` / `<= 0.05`
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement (np.linalg.lstsq; the CI comes from residual-based block bootstrap, the same as `drift_oc`).
- [ ] **Step 4:** Run. Expected: all pass.

### Task 7: L-09 24 h benign gate

**Files:** Create `config/r3_benign_24h.json`, `vlsi/r3/host/benign_24h.py`; Test `tests/unit/test_benign_24h.py`

**Interfaces:**
- Config: `segments: 24`, `segment_min: 60`, `coverage_min: 0.9`, `p_bar: 0.01`, `p_ok: 0.002`, `bootstrap_block_min: 30`, `checkpoint: "resume, never restart from zero"`, `bitstream_sha256`.
- Produces:
  - `minutes_from_segments(segs: list[dict]) -> tuple[np.ndarray, list[dict]]`: per-minute alarm flags plus the event list (minute, segment, t, state). A segment with coverage < 0.9 makes the run INCONCLUSIVE. A segment restarted from zero (`resumed_from_checkpoint` False after segment 0) -> FAIL (protocol)
  - `judge_benign(segs, cfg) -> dict`: `k = flags.sum()`, `n = flags.size`, PASS iff `cp(k, n)[1] <= p_bar`; it carries `events` (every one) and `k_max(n)`
  - `benign_oc(cfg, cluster_len: int, rng, n_sim=10000) -> {"binomial": {...}, "bootstrap": {...}, "runnable": bool}`: runnable uses the worse of the two (Review Focus 4)

- [ ] **Step 1: Write the failing tests:**
  - `test_k7_pass_k8_fail_at_1440` (Review Focus 5)
  - `test_n_below_368_cannot_pass`: 300 clean minutes -> FAIL (`k_max == -1`), never PASS
  - `test_low_coverage_segment_inconclusive`
  - `test_restart_from_zero_fails`
  - `test_every_event_listed`: 3 planted alarms -> `len(events) == 3`, each with minute and segment
  - `test_bound_guard_off_mutation`: `cp` patched to return the raw fraction -> k 14 at 1440 (0.0097) PASSes, which shows the exact bound matters
  - `test_runnable_uses_worse_of_binomial_and_bootstrap`: with clustered alarms (runs of 10), bootstrap P(PASS | 0.01) > binomial; `runnable` follows the bootstrap figure
  - `test_benign_oc_values`: binomial P(PASS | 0.002) >= 0.99 and P(PASS | 0.01) <= 0.05 at n 1,440
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run. Expected: all pass.

### Task 8: OC runner and the "no gate that cannot fail" meta-test

**Files:** Create `vlsi/r3/host/prereg_oc_reverify.py`; Test `tests/unit/test_prereg_oc_reverify.py`

**Interfaces:**
- `run_all(rng_seed: int = 20261207, n_sim: int = 10000) -> dict`: one entry per check in `CHECKS` + `drift_v4` + `benign_24h`. Each entry has `kind` ("statistical" | "deterministic"), `p_pass_min`, `p_pass_null` (statistical) or `bad_fixture_fails`, `good_fixture_passes` (deterministic), `runnable`, `noise_source`, `tier`.
- `main(argv) -> int`: same shape as `prereg_oc_r3.main`. It refuses on uncommitted `vlsi/r3/host/` or `config/r3_*` changes; writes `results/r3/<sha7>_<UTC>_reverify_oc.json` with `git_sha`, `batch_nonce`, label `"OC of DRAFT pre-regs; not a gate"`; supports `--dry DIR`.

- [ ] **Step 1: Write the failing tests:**
  - `test_every_check_has_an_oc_entry`: `set(run_all(n_sim=500)) == set(CHECKS) | {"drift_v4", "benign_24h"}`
  - `test_no_gate_cannot_fail`: every statistical entry has `p_pass_null <= 0.05`; every deterministic one has `bad_fixture_fails` True
  - `test_no_gate_cannot_pass`: every statistical entry has `p_pass_min >= 0.90`; every deterministic one has `good_fixture_passes` True
  - `test_meta_test_catches_a_toothless_gate`: monkeypatch the `judge_nonce` distinctness guard off -> `run_all` reports `nonce_distinct.bad_fixture_fails` False, and the two tests above fail on it (shown by calling their assertion helper)
  - `test_main_refuses_dirty_tree` and `test_main_dry_writes_stamped_json` (tmp dir: has `git_sha`, a 16-hex `batch_nonce`, and is opened with "x")
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run. Expected: all pass.

### Task 9: Code + config commit, OC data commit

- [ ] **Step 1:** Full suite, run alone: `ZT_CI=1 env -u ZT_ALERT_WEBHOOK_URL python -m pytest -q -p no:cacheprovider > "$TMPDIR/c09_suite.txt"`. Record the passed/skipped/failed counts. Any failure must also fail on the untouched base (re-run that failure at the base) and be listed, not hidden.
- [ ] **Step 2:** `graphify update .`
- [ ] **Step 3:** Commit 1 (code + config):
  ```bash
  git add vlsi/r3/host/oc_common.py vlsi/r3/host/reverify_l07.py vlsi/r3/host/drift_v4.py vlsi/r3/host/benign_24h.py vlsi/r3/host/prereg_oc_reverify.py config/r3_reverify_l07.json config/r3_cm_check_c_v2.json config/r3_cm_check_d_v2.json config/r3_drift_legs_v4.json config/r3_benign_24h.json tests/unit/test_oc_common.py tests/unit/test_reverify_l07.py tests/unit/test_drift_v4.py tests/unit/test_benign_24h.py tests/unit/test_prereg_oc_reverify.py
  git commit -m "feat(r3): judges and OC checks for the L-07/L-08/L-09 re-verification pre-regs (C-09)"
  ```
- [ ] **Step 4:** Fetch only the raw files the OC reads (`git lfs pull -I "<leg1 raw path>" -X ""`, and the check D raw). Then `python -m vlsi.r3.host.prereg_oc_reverify`. Expected: one new `results/r3/*_reverify_oc.json`, every entry `runnable: true`. If any entry is false: STOP, do not change a threshold, and report it to the owner as a gate that cannot reasonably pass (WORKFLOW 4.2).
- [ ] **Step 5:** Validator: strict at the code commit, then a planted-stale copy (must FAIL), then `--data-commits-ok` after Commit 2. Paste all three outputs verbatim in the PR.
- [ ] **Step 6:** Commit 2 (data alone): `git add results/r3/<file>` -> `git commit -m "data(r3): reverify OC result for the C-09 DRAFT pre-regs"`.

### Task 10: DRAFT pre-registration docs, state, PR

- [ ] **Step 1:** Write the three DRAFT docs. Each holds, per check: criterion, P(PASS \| min effect) and P(PASS \| null) cited from the Task 9 result file with its nonce, STOP/INCONCLUSIVE rules, sample sizes, run counts, board hours (from scope doc section 3: L-07 about 28 h, L-08 12 h, L-09 24 h + checkpoints), and tier. The "Owner decisions" table goes in as PROPOSED. Header fields to fill at registration: date, criteria frozen, analysis code path + SHA, OC result path + nonce, harness SHA.
- [ ] **Step 2:** Add one dated line at the top of `current_state.md` with the exact next step ("reviewer reviews PR #n; owner rules on D-1..D-11; then the docs-only registration commit").
- [ ] **Step 3:** Commit 3 (docs): `git commit -m "docs(r3): DRAFT pre-regs for L-07/L-08/L-09 re-verification (C-09)"`.
- [ ] **Step 4:** `python scripts/ci/precheck.py`. Expected: OK. Then `git push -u origin C-09-r3-reverify-preregs`.
- [ ] **Step 5:** Open the PR into `phase-r3-fixes`. Title `[C-09] R3 rebuild: pre-registrations for every re-verification check`. The body follows WORKFLOW section 6 verbatim: `Closes #30`; a check table (target -> actual -> met? -> tier -> note); suite counts; the 3 validator outputs; every guard-off test with its accepts-good pair; a `CI plan:` line (unit + lint only, no formal/Docker, since no RTL changed); and "NOT done / NOT checked" (board harnesses, any MEASURED-HW figure, nonce entropy beyond about 7 bits, OC noise from 6698a72d not from the new bitstream).
- [ ] **Step 6:** Run `superpowers:requesting-code-review`. The reviewer is another agent or model, never the author. After APPROVE and the owner ruling on D-1..D-11: flip DRAFT -> REGISTERED in a **docs-only** registration commit (renaming `_DRAFT.md`), then re-run `--data-commits-ok`.

## Self-review notes

- Coverage: issue "Done when" 1 -> Tasks 3-8; 2 -> Task 8 meta-tests + Review Focus 5; 3 -> Task 10 Step 6. L-07's list (ring lock, PUF, calibration, Phase A, fail-closed, C, D, E, recal) and the C-08 hand-off items (nonce, XADC, ref-ring) -> Tasks 3-5. L-08 -> Task 6. L-09 -> Task 7.
- Open risk: Phase A's rule is copied, not designed. If `config/r3_regime_char.json["decision"]` cannot be judged from records alone, Task 4 stops and asks the owner.
- Open risk: without G2 every OC runs on 6698a72d noise. The reference ring is meant to lower that noise, so the OC is conservative on detection but says nothing about new noise sources.
