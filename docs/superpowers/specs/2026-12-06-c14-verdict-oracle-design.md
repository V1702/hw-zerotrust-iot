# C-14 design: verdict-budget / adaptive-evader simulation + verdict oracle spec

Issue #35 (backlog C-14, phase R4, Sprint C). Owner delegated every design call for this issue
(2026-12-06: "act as builder ... make the whole development cycle"); each call below is the
builder's, marked **[call]**, for the reviewer and owner to check.

## Intent

`docs/r3_secret_inventory.md` records an open item: the detector's 1-bit verdicts were declassified
as BOUNDED cut points (user ruling 2026-10-28), but nothing bounds how many an attacker may collect.
An adaptive attacker who keeps hits below rung 2 never raises ALARM and can query the verdicts
indefinitely. The candidate fix is a cumulative verdict budget: more than K hits since the last key
derivation -> ALARM -> zeroize. C-14 must (1) simulate the adaptive evader against the current
oracle and the budgeted one (SW-SYNTHETIC, with mutation controls) and (2) turn the oracle spec into
testable RTL requirements. R4's board campaign (L-14) depends on it.

## Goals / non-goals / anti-goals

- Goal: an executable reference model of the budget (the golden model future RTL-SIM compares
  against), a simulation that drives the bit-exact `r3_ref.DetectorRef`, numbered requirements, each
  with its verification method and a per-rule mutation control.
- Non-goal: RTL, formal, synthesis or any board work (cloud lane; re-synthesis, sims and formal need
  an explicit owner go). No pre-registered gate: the results are EXPLORATORY and carry no PASS/FAIL.
- Anti-goal: a number that reads as hardware evidence. Every number is SW-SYNTHETIC; the parameters
  come from the MEASURED-HW calibration `vlsi/reports/r3_rule_v2_calibration_6698a72d47d453be.json`.

## What the code does today (read from `detector_r3.sv`, `fsm_r3.sv`, `r3_core.sv`)

- A data op's ciphertext leaves only if `out_open && !both && !op_hit` (`r3_core.sv` 253), and
  `out_open` holds in TRUSTED (calibrated) and DEGRADED (c_on loaded) only. So in DEGRADED, the
  one open CM state, every judged per-op hit (`op_det`) is visible as a missing ciphertext and in
  `ct_suppressed` (0x2C). This is the per-op oracle. QUARANTINED releases nothing, so its per-op
  hits are not individually visible there.
- CM-mode ALARM needs block rung 1 (sum of 11 ops) in >= n of the last W blocks. Per-op hits feed no
  rung. An op whose deviation lies between the per-op threshold and ~sqrt(11) x it hits per-op but
  not the block, so an evader gets ~1 hit bit per block forever. A +a/-a pair inside one block gives
  2 hit bits with a zero block sum.
- CM-off (TRUSTED): rung-1 hits do not suppress the ciphertext; they reach public outputs only
  through margin quarantine (`margin_cnt` 0xE4, state change to DEGRADED, visible via the public
  dummy total) and ALARM.
- Keys are re-derived from the same PUF response and labels after a CLEAR, so a re-derivation yields
  the SAME keys. "Since the last key derivation" therefore bounds hits per authorised CLEAR (an
  operator action with k_ctl), not per key.

## Approaches considered

1. **Cumulative budget, reset only on power-on and on the authenticated CLEAR edge** (the issue's
   candidate, made precise). Strict per-epoch bound on hit bits; benign hits also accumulate, so the
   operator's CLEAR policy and K together set the benign false-ALARM rate.
2. Leaky bucket (count up per hit, drain one per R ops). Benign-friendly, but the attacker keeps a
   sustained hit rate 1/R forever: it bounds the leakage RATE, not the total. Fails the issue's
   "cumulative" intent.
3. Per-window cap only (extend rung 2). Already the design. It is exactly what the evader defeats.

**[call] Approach 1**, with approach 2 kept in the simulation as a comparator (rate vs total), so the
trade-off is measured rather than argued.

## Calls made (each becomes a requirement in `docs/r4_verdict_oracle_spec.md`)

- **[call] What counts:** every judgement that is a judged per-op hit (`op_det`) or pushes a rung-1
  verdict (`ev_r1`, either mode) adds 1. A hold (CM op unjudged: uncalibrated, no c_on, reload)
  adds 0: its outcome is fixed and carries nothing. Conservative: CM-off rung-1 hits count although
  they are not individually public.
- **[call] Trip:** the (K+1)-th counted hit enters ALARM in the same cycle, through the same edge as
  `both` (outranks verdicts), so the existing teeth (`zero_aes`, `aes_zap`, closed output) apply.
- **[call] Reset:** power-on reset and the ALARM -> PUF_READ edge (authenticated CLEAR) only. Not on
  the TRUSTED entry `clear_hist`, CALIB load, mode switch or any verdict.
- **[call] Width:** saturating, at least bit_length(K+1) bits, never wraps.
- **[call] K:** a synthesis-time public constant (a runtime field would add a writer; the bitstream
  hash records it).
- **[call] Visibility:** the counter is not on the public bus (it would expose CM-off rung-1 bits
  per op); readable only behind the authenticated DIAG gate.
- **[call] Host side:** the verifier counts CLEARs per device per boot; auto-CLEAR after a budget
  ALARM is forbidden. The per-boot bound is K x (CLEARs + 1).
- **[call] Out of model:** an attacker who can power-cycle the board resets the counter. Closing that
  needs a non-volatile counter (R10, BBRAM). Stated, not solved.

## Simulation (SW-SYNTHETIC)

Device = `r3_ref.DetectorRef` (bit-exact to `detector_r3.sv`) + the FSM transitions that matter
(TRUSTED / DEGRADED / ALARM, margin -> DEGRADED, both -> ALARM, host verdicts) + the output gate +
the budget. The attacker sees only public outputs: ciphertext released or not, ALARM, `margin_cnt`,
`ct_suppressed`, the state's CM flag. Benign noise: Gaussian with the measured scales; the CM dummy
total T is sampled from the exact RTL schedule (`cm_model.schedule`).

Attackers: benign; constant amplitude; paced CM-off evader (<= n-1 injections per W); CM one-sided
staircase evader (learns the per-op threshold from suppressions, then holds below the block
threshold); CM sign-cancelling evader; budget-aware evader (stops at K). Host policies: none,
periodic auto-TRUSTED, periodic re-CALIB, auto-CLEAR after ALARM.

Metric: observed hit bits before ALARM (or the horizon), ops to ALARM, cause, plus the strategy-free
transcript bound log2 sum_{j<=K} C(N, j) for N ops per epoch (superseded: see "As built" below). Benign: expected hits per 24 h
(analytic, cross-checked by simulation at an inflated noise scale) and the K needed for a target
CLEAR interval and false-ALARM budget.

Mutation controls, one switch per rule: per-op hits not counted; off-by-one trip; trip without
ALARM; ALARM without zeroize (not built: see "As built" below); reset on TRUSTED entry; reset on CALIB load; reset on mode switch;
narrow wrapping counter; counter on the public bus; holds counted. Each mutant must lose to the
scenario named for it, and the unmutated oracle must hold the bound in that scenario.

## Left to the builder of the RTL (a later issue)

Exact register address behind DIAG, the counter width for the chosen K, the formal property
encoding (the spec gives each one in words plus a sketch), and the LUT cost (a few dozen LUTs; not
estimated here).

## As built (after review)

- The strategy-free bound is log2 sum_{j<=K+1} C(N, j) 3^j, not sum_{j<=K} C(N, j): the tripping
  judgement is visible (ALARM), and a counted judgement is `op_det` only, `ev_r1` only or both, three
  public outcomes.
- The "ALARM without zeroize" mutant was not built: the device double has no key state, and zeroize on
  ALARM is the existing R3 behaviour (P1), which VO-4 reuses unchanged. The trip-without-ALARM mutant
  (VO-4) covers the budget's own path. Nine mutants are built (`MUTANTS`).
