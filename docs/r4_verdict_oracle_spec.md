# R4 verdict oracle: cumulative verdict budget (spec and testable RTL requirements)

Issue #35 (backlog C-14). Status: **DESIGNED-ONLY** (no RTL, no formal, no board). The simulation
results below are **SW-SYNTHETIC, EXPLORATORY**: no PASS/FAIL, nothing registered, no threshold
touched. Specifies (does not close: nothing is built) the open item "verdict oracle" in
`docs/r3_secret_inventory.md`.

- Reference model and simulation: `vlsi/r4/host/verdict_oracle.py` (`python -m vlsi.r4.host.verdict_oracle`)
- Tests: `tests/unit/test_r4_verdict_oracle.py`
- Result: `results/c14/783aa4a_20261206T220214Z_verdict_oracle.json` (stamped at code commit 783aa4a,
  nonce 5926bbe2dfd8847ae862909e51d32301); process evidence of the same batch:
  `results/c14/783aa4a_20261206T220214Z_evidence.json`. It supersedes the 2514757 batch (kept, retired
  by `results/retired/2514757_20261206T213531Z_*.json`): review found the bound counted one outcome
  per counted judgement instead of three, and the check C note cited tail-selected numbers. The
  evader, K-sweep and mutation numbers are identical in both batches.
- Design record (approaches, calls): `docs/superpowers/specs/2026-12-06-c14-verdict-oracle-design.md`

## 1. The problem

The R3 detector's four 1-bit verdicts (`judged`, `both`, `op_hit`, `margin_q`) are declassified as
BOUNDED cut points (user ruling 2026-10-28). Nothing bounds how many an attacker collects.

- In DEGRADED (CM on, output open) a data op's ciphertext leaves only if `!both && !op_hit`
  (`r3_core.sv` 253). Every judged per-op hit is a missing ciphertext and a `ct_suppressed`
  (0x2C) increment: one thresholded bit per op.
- ALARM in CM mode needs block rung 1 (sum of 11 ops) in >= n of the last W blocks. Per-op hits
  feed no rung. An op whose deviation lies between the per-op threshold and roughly sqrt(11) times
  it hits per op but not the block, and a +a / -a pair inside a block hits twice with a zero sum.
- In TRUSTED (CM off) a rung-1 hit leaves the ciphertext alone; it shows publicly only through the
  margin quarantine (`margin_cnt` 0xE4, the move to DEGRADED) and ALARM. An evader that keeps
  <= n-1 hits in every W ops drives the device to DEGRADED without ALARM, then harvests there.

Simulated against the R3 RTL as built (no budget), the adaptive evader collects one hit bit per
11 ops (staircase) or two (sign-cancelling pairs) for as long as it runs, and never raises ALARM
(section 5).

## 2. Threat model and terms

- Attacker: co-tenant logic that adds a chosen offset to B0 and reads every public output (the
  ciphertext stream, the register map outside the DIAG gate). It cannot forge control frames
  (no `k_ctl`) and cannot reset the board. **Out of model:** any source of `rst_n` low (power
  cycle, the CPU_RESET button `btn_rstn` in `r3_top.sv`, FPGA reconfiguration) starts a new epoch
  and resets any volatile counter; closing that needs a non-volatile counter (R10, BBRAM).
- Judgement: one `judged` pulse of `detector_r3`.
- Counted hit: a judgement with `op_det` (a judged CM per-op hit) or `ev_r1` (a rung-1 push: the
  op in CM off, the block in CM on). A **hold** (a CM op with `op_hit` but not `op_det`:
  uncalibrated, no c_on, reload) is not a hit.
- Epoch: from any `rst_n` reset (power-on, CPU_RESET, reconfiguration), or from the ALARM -> PUF_READ edge (authenticated CLEAR), to the
  next ALARM. Re-derivation yields the **same** keys (same PUF response, same labels), so the
  bound is per authorised reset, not per key.
- K: the budget. Hits 1..K are allowed; hit K+1 trips.

## 3. Requirements

Each requirement is written against existing `vlsi/r3/rtl` signals so it can be checked by
RTL-SIM (against the reference `BudgetCounter`) and by formal. The "mutation control" is the
reference mutant in `verdict_oracle.MUTANTS`; its scenario must expose it, and the unmutated
budget must hold in that scenario (section 5.3). The RTL build that implements these requirements
must carry the same mutants as formal / RTL-SIM controls.

| ID | Requirement | Verification | Mutation control (scenario) |
|---|---|---|---|
| VO-1 | `budget_cnt` increments by exactly 1 in the cycle of `judged && (op_det \|\| ev_r1)`, in either mode; a judgement with both counts once. | RTL-SIM: per-judgement equality with `BudgetCounter.judgement`. Formal: `judged && (op_det \|\| ev_r1) && budget_cnt < MAX \|=> budget_cnt == $past(budget_cnt) + 1` (outside reset; a judgement never coincides with the CLEAR edge, as ALARM judges nothing). | `VO-1_op_det_not_counted` (staircase) |
| VO-2 | A hold (`op_hit && !op_det`) and a judgement with neither bit never change `budget_cnt`. | Formal: `judged && !op_det && !ev_r1 \|=> $stable(budget_cnt)` (outside the reset cases of VO-5). | `VO-2_holds_counted` (hold_benign: benign CM ops without c_on) |
| VO-3 | The trip `budget_trip` is asserted in the judgement that makes `budget_cnt` reach K+1, never earlier and never later. | Formal: `budget_trip == (judged && counted && budget_cnt == K)` with the count registered at K. Cover: `budget_cnt == K && state` operational (K hits without ALARM is reachable). | `VO-3_off_by_one_trip` (staircase) |
| VO-4 | `budget_trip` enters ALARM through the same path as `both`: in `fsm_r3` every operational state's ALARM condition is `both \|\| budget_trip` (it outranks every verdict in the same cycle), and in `r3_core` the release condition is `out_open && !both && !budget_trip && !op_hit` (the tripping op's ciphertext never leaves). The existing ALARM teeth then apply unchanged (`zero_aes`, `aes_zap`, P1 zeroize, P6 no release). | Formal: `budget_trip && operational \|=> state == ALARM`; P1 and P6 re-proved with the new antecedent; cover: ALARM entered by `budget_trip` alone. | `VO-4_trip_without_alarm` (staircase) |
| VO-5 | `budget_cnt` resets to 0 only on `rst_n` low and on the `state == ALARM && nstate == PUF_READ` edge (authenticated CLEAR). It does **not** reset on the TRUSTED-entry `clear_hist`, on a CALIB load, on a window mode switch, or on any verdict. | Formal: `budget_cnt < $past(budget_cnt) \|-> $past(state == ALARM && x_clear)` and `$past(state == ALARM && nstate == PUF_READ) \|-> budget_cnt == 0` (both outside reset: no other decrease, and CLEAR does reset). RTL-SIM: retrust / recal scenarios. | `VO-5_reset_on_trusted`, `VO-5_reset_on_mode_switch` (retrust: periodic VERDICT TRUSTED), `VO-5_reset_on_calib` (recal: periodic CALIB) |
| VO-6 | `budget_cnt` has at least bit_length(K+1) bits and saturates at its maximum; it never wraps. | Formal: `budget_cnt == MAX \|=> budget_cnt == MAX` (outside the reset cases of VO-5). Lint: width parameter derived from K. | `VO-6_narrow_wrapping_counter` (staircase, K = 63 in a 6-bit counter) |
| VO-7 | `budget_cnt` and `budget_trip` are not in the read cone of any public `r3_top` output except through ALARM (`alarm_cnt`, `alarm_ts`, the state). The count is readable only behind the authenticated DIAG gate. A public count would publish every CM-off rung-1 bit per op. | Formal: add `budget_cnt` to the P2F secret list (EXIST gate); P7 lists its DIAG address. | `VO-7_count_on_public_bus` (retrust: more observed bits than the spec) |
| VO-8 | K is a synthesis-time constant (`localparam`), public, recorded in the RTL source hash (and so in the config digest). No control frame writes it. | Review + a unit test that greps the localparam against the registered value (as `test_r3_detector_ref.py` does for `N_BLK`). | none: structural |
| VO-9 | Host side: the verifier never auto-CLEARs a budget ALARM; it logs every CLEAR per device per boot, and every boot (any `rst_n` source) per device. Per boot the verdict channel then carries at most (C+1) budgets, C = authorised CLEARs; per device, (B + C) budgets over B boots. | Unit tests on the verifier policy (R9 / C-22 when built). | autoclear scenario shows K per CLEAR (section 5.1) |
| VO-10 | K is chosen once, before data, so that (a) benign hits trip it within one epoch with probability <= alpha (section 6) and (b) (K+1) x epsilon <= L_max (the tripping judgement is visible too), epsilon = bits about the key per counted judgement (which may carry two verdict bits, `op_det` and `ev_r1`), measured in R4. If no K meets both, the oracle cannot be closed by a budget alone at this threshold (section 6). | R4 pre-registration (C-13) carries epsilon's measurement and the choice. | none: a design rule |

## 4. Reference model

`BudgetRules(k)` with defaults is the spec; each `MUTANTS` entry breaks one rule. `BudgetCounter`
is the register: `judgement(op_det, r1, hold) -> trips`, `event(kind)` for
`por | clear | trusted | calib | mode` (only `por` and `clear` reset; `por` stands for any `rst_n` low:
power-on, CPU_RESET or reconfiguration), `tick()` per op (the
leaky-bucket comparator only). `Device` couples it to `r3_ref.DetectorRef` (bit-exact to
`detector_r3.sv`, checked by `tests/unit/test_r3_detector_ref.py`) and to the subset of `fsm_r3`
and the `r3_core` release gate that matters here: TRUSTED, DEGRADED, ALARM; margin_q -> DEGRADED;
both or trip -> ALARM; VERDICT TRUSTED (clear_hist), CALIB, CLEAR (-> DEGRADED, as `fsm_r3` after a
re-derivation). Benign B0 is Gaussian at the calibration's measured scale; the CM dummy total T
comes from the RTL schedule (`cm_model.schedule`).

## 5. Results (SW-SYNTHETIC, EXPLORATORY)

All numbers in this section: **SW-SYNTHETIC, EXPLORATORY**, from
`results/c14/783aa4a_20261206T220214Z_verdict_oracle.json`: 5 seeds (101-105), 60,000 op slots each, K = 63 unless stated. Calibration: prod 6698a72d (median 4622,
thr 12, W/n/Q 16/4/3, c_on 4618.148). "Observed hit bits" = positive verdicts visible on a public
output before the run ends (a suppressed ciphertext in DEGRADED, a `margin_cnt` rise); the tripping
hit is seen as ALARM and is not counted in it.

### 5.1 Adaptive evader vs oracle (observed hit bits, min-max over 5 seeds; runs ending in ALARM)

| Scenario | R3 RTL as built (no budget) | Spec, cumulative K = 63 | Comparator: leaky bucket K = 63, drain 1 per 10 ops |
|---|---|---|---|
| staircase (DEGRADED; learns the per-op threshold, one injection per 11 ops) | 5444 / 0 of 5 | 63 / 5 of 5 (budget) | 5444 / 0 of 5 |
| sign_cancel (DEGRADED; +45 / -45 pair per 11 ops, zero block sum) | 10849-10855 / 0 of 5 | 63 / 5 of 5 | 137-140 / 5 of 5 |
| retrust (TRUSTED start; paced CM-off injections -> margin -> DEGRADED; host VERDICT TRUSTED every 330 ops) | 4687-4898 / 0 of 5 | 44-45 / 5 of 5 | 1501-4687 / 4 of 5 |
| recal (staircase; host CALIB every 330 ops) | 5443-5444 / 0 of 5 | 63 / 5 of 5 | 5443-5444 / 0 of 5 |
| autoclear (staircase; host CLEARs each ALARM, at most 3) | 5444 / 0 of 5 | 252 = 63 x 4 epochs / 5 of 5 | 5444 / 0 of 5 |
| hold_benign (DEGRADED, no c_on, benign) | 0 / 0 of 5 | 0 / 0 of 5 | 0 / 0 of 5 |

Reading: against the RTL as built the evader collects one bit per 11 ops (two with sign-cancelling
pairs) with no ALARM; the cumulative budget stops every evader at K, whatever the host does
between authorised resets, and gives K per authorised CLEAR (VO-9). A leaky bucket bounds the
rate, not the total: an evader slower than the drain is never stopped. In retrust the spec stops
the evader below K (44-45) because its CM-off rung-1 hits are counted (VO-1) but not public.

### 5.2 K sweep (staircase)

| K | max observed hit bits | ALARM by budget | ops to ALARM |
|---|---|---|---|
| 15 | 15 | 5 of 5 | 242-264 |
| 63 | 63 | 5 of 5 | 792-803 |
| 255 | 255 | 5 of 5 | 2904-2915 |

### 5.3 Mutation controls (one rule broken per mutant; same seeds)

| Mutant | Scenario | Spec (observed bits) | Mutant | Distinguished |
|---|---|---|---|---|
| VO-1 op_det not counted | staircase | 63 | 5444, no ALARM | yes, 5 of 5 |
| VO-2 holds counted | hold_benign | no ALARM | benign ALARM | yes, 5 of 5 |
| VO-3 off-by-one trip | staircase | 63 | 64 | yes, 5 of 5 |
| VO-4 trip without ALARM | staircase | 63 | 5444, no ALARM | yes, 5 of 5 |
| VO-5 reset on TRUSTED entry | retrust | 44-45 | 4687-4898, no ALARM | yes, 5 of 5 |
| VO-5 reset on mode switch | retrust | 44-45 | 4687-4898, no ALARM | yes, 5 of 5 |
| VO-5 reset on CALIB | recal | 63 | 5443-5444, no ALARM | yes, 5 of 5 |
| VO-6 6-bit wrapping counter, K = 63 | staircase | 63 | 5444, no ALARM | yes, 5 of 5 |
| VO-7 count on the public bus | retrust | 44-45 | 66 (CM-off hits now public) | yes, 5 of 5 |

Each control can fail: scoring the spec against itself is not distinguished
(`test_a_row_is_not_distinguished_when_the_mutant_is_the_spec`). In the production code, each rule
was also disabled in turn and the test file re-run: every one turns tests red (1 to 35 failures),
all 78 pass with the rules restored (`..._raw/guard_off_783aa4a.txt`, SW-MEASURED test runs).

Benign cross-check of the device double against the analytic rates (inflated noise so hits are
countable; 200,000 ops, seed 101): CM off sd 3.5: expected 71.0, counted 60 (z -1.31); CM on
scale 1.8: expected 522.2, counted 505 (z -0.75).

## 6. Benign cost and the size of K

Benign hits count too (VO-1 counts every rung-1 and per-op hit). Expected counted benign hits per
24 h at 1.756e10 ops / 24 h (`config/r3_detector_rule.json`), and the smallest K that a benign
epoch of E days trips with probability <= 0.05 (Poisson). "Bits" = the strategy-free bound
log2 sum_(j <= K+1) C(N, j) 3^j for the N ops of that epoch: at most K + 1 counted judgements (the
last trips), each `op_det` only, `ev_r1` only or both, which leave different public traces. No attacker
strategy gets more transcript entropy out of the verdict bits in one epoch. Source `results/c14/783aa4a_20261206T220214Z_verdict_oracle.json` (`benign`); SW-SYNTHETIC analytics on MEASURED-HW
calibration values.

| Per-op benign rate source | p per op | hits / 24 h | K needed, 1 d | 7 d | 30 d | bits at K (1 d) |
|---|---|---|---|---|---|---|
| CM off, Gaussian at the sample SD 2.23 | 2.13e-8 | 373 | 405 | 2698 | 11376 | 11522 |
| CM off, Gaussian at sigma_hat 2.98 | 2.72e-5 | 477,620 | 478757 | 3346347 | 14334823 | 8708729 |
| CM off, registered worst-boot 95% upper bound (0 events in 2.1M ops) | 1.03e-5 | 181,061 | 181761 | 1269279 | 5435664 | 3560259 |
| CM on (DEGRADED all day), Gaussian model, per-op + block | 5.03e-8 | 883 | 933 | 6313 | 26770 | 25391 |

Mean time to a benign budget trip at K = 63 (`time_to_benign_trip`): 4.1 h (CM off, sample-SD
model), 30 s (worst-boot bound), 12 s (sigma_hat model), 1.7 h of continuous DEGRADED (CM-on model).

What this means:

1. **The strategy-free bound cannot size K.** Every K that survives one day of benign operation lets
   the verdict channel carry more than 10,000 transcript bits per epoch, far above a 256-bit key.
   That bound counts transcript entropy, not key information, so it is far from tight; K has to come
   from a per-hit leakage bound epsilon (VO-10): (K+1) x epsilon <= L_max. Example: L_max = 32 bits with
   K = 405 needs epsilon <= 32/406 = 0.079 bits about the key per counted judgement. epsilon is NOT measured; R4
   (C-13 pre-registration, L-14 campaigns) must measure it before K is fixed.
2. **The benign rate is uncertain by four orders of magnitude** (2e-8 to 3e-5 per op), because the
   threshold sits in the unmeasured tail (0 events in 2.1M calibration ops). K cannot be fixed
   until that tail is measured (an R3/R4 board item), and an epoch longer than about a day is
   probably not compatible with any small K if the worst-boot bound is close to the truth.
3. **Owner decision (open): which hits count.** A (specified here): every judged hit, the
   conservative reading; TRUSTED rung-1 hits then dominate the benign count. B: only verdicts that
   reach a public output (a per-op hit in DEGRADED, a margin_q rise); benign TRUSTED operation then
   adds only margin_q rises, and K mainly has to cover time in DEGRADED (row 4). The registered rate
   of full margin quarantines is lambda_m = 0.0077 per 24 h (`fit.threshold_table[0]` of the 6698a72d
   calibration); the rate of single margin_q rises is higher and is not measured, so it has to be
   estimated before option B can be sized. B relies on VO-7 holding (no public count, no other per-op path), which is
   exactly what the P2F cut of the verdict bits states but does not yet prove for a new counter.
4. **Epoch policy is part of the design.** K bounds one epoch; the operator controls how many
   epochs there are (CLEARs, VO-9). A short epoch keeps K small; each CLEAR costs a re-derivation
   (1227 cycles without detector coverage, `docs/r3_secret_inventory.md`).

## 7. Not done / not checked

- No RTL, no formal, no RTL-SIM, no synthesis, no board. The requirements are DESIGNED-ONLY until a
  later issue builds them (LUT cost not estimated; a counter of ~13-24 bits and a compare).
- epsilon (bits about the key per counted judgement) is not measured; VO-10's feasibility depends on it.
- The attacker model is idealised (exact additive offset, knows the op index). Real co-tenant
  coupling is noisier and usually one-signed; the sign-cancelling evader assumes the attacker held a
  load during calibration.
- Benign B0 is i.i.d. Gaussian; the measured lag-1 dependence (~0.27) and boot-to-boot median wander
  are not modelled. The CM-on centre is assumed right; on the board the CM-on workload mean sat above c_on
  (check C 2026-10-28: ~+4.4 counts/op, MODEL-BASED on MEASURED-HW logs; Phase A uncalibrated
  capture +2.37, MEASURED-HW; `current_state.md` 2026-10-31; check C's logged +8.6..+11.6 were tail-selected blocks),
  so a real DEGRADED device may hit far more often than this model, which makes the benign cost of
  any K larger, not smaller.
- QUARANTINED, UNCAL, the KDF window and CALIB timing are not modelled. Channels outside the
  register map (ack timing, power) are out of model.
- Owner decision open (section 6): which hits count (A: all, as specified; B: only publicly visible
  verdicts), the epoch policy (CLEAR interval) and alpha.
