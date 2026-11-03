# R3 calibration route, stage 1c (reviewer follow-up F1-F7; zero board hours)

**EXPLORATORY - not a gate, not pre-registered.** This is an offline analysis of the committed MEASURED-HW leg 1 raw
data (loaded dev host). F4 is SW-SYNTHETIC and F6 is MODEL-PROJECTED. Nothing here is a PASS or a FAIL. A-R3-7 stays
STOPPED and leg 1 stays INCONCLUSIVE (b317d73). No board was touched.

- Script: `vlsi/r3/host/calib_route_stage1c.py` at b3e5254.
- Result: `results/r3/b3e5254_20261103T094709Z_calib_route_stage1c.json`, nonce `402877e075e1bd55`, data commit b7a59eb.
  Apart from the stamp, the result is identical to the earlier dry run.

## F1. Stamp process (RC-R3-10, DRAFT pending reviewer approval)

- `--data-commits-ok` now also lets `docs/**/*.md` and `current_state.md` change after a stamp. Any other path still
  fails, including `.py`, RTL, constraints, tests, config, and non-`.md` files under `docs/`.
- Strict mode, phase close (RC-R3-5) and the manifest checks are unchanged.
- Tests (a)-(d) are in `tests/unit/test_r3_validate_stamps.py`. Each negative test fails with its guard disabled: 9
  failed with the path guard off, and 1 failed with strict forced to relaxed.
- Record entry `STAGE1-0938451-WITHDRAWN` is appended to `config/r3_amendments.json`. Stage-1 result 0938451 is
  unvalidatable and is superseded by stage-1b b0766cd. Its drag and replay numbers are withdrawn.

Validator output, verbatim:

```
== strict (HEAD b3e5254)
PASS results\r3\b3e5254_20261103T094709Z_calib_route_stage1c.json b3e5254680 402877e075e1bd55 
VALIDATOR PASS
== planted stale (git_sha -> 9f39004)
FAIL ...\scratchpad\planted_stale_1c.json 9f39004833 402877e075e1bd55 git_sha 9f39004833 != HEAD b3e5254680
VALIDATOR FAIL
== --data-commits-ok (HEAD b7a59eb, after the data commit)
PASS results\r3\b3e5254_20261103T094709Z_calib_route_stage1c.json b3e5254680 402877e075e1bd55 
VALIDATOR PASS
```

## F2 / F3. Stimuli and the effect-size ladder

See `docs/prereg_r3_effect_ladder_DRAFT.md`.

- The only attack-like stimulus on 6698a72d is the binary 800-ring waster (register 0x0030 bit 1). **Nothing can
  produce a graded per-op effect.**
- The ladder draft measures L1 (waster on), host-switched mixtures, and plaintext Hamming weight. It needs about
  6.3 board hours. Not registered.

## F4. Cumulative anchor-drift bound vs repeated sub-bound poisons (SW-SYNTHETIC)

**Bound.** The total anchor movement since c0 must lie within the envelope [min, max] of
{0.273 counts/h × dt, 0.42 × ΔT, 2.24 × ΔT}, ± k·σ_anchor.

- c0 is the mean of the first 10 min, a stand-in for the trusted programming-time calibration.
- The per-recal guard from stage 1b also applies.
- The attacker knows both bounds and adds the largest offset they still accept.
- The leg is 4.0 h long, over 34.7-37.0 °C. Hiding the attack needs 6.84 counts of displacement (per-second detection
  < 0.95) or 9.02 (hidden for 1 h).

| interval / recal | k | cumulative ON: max displacement in leg / hours to hide / benign false reject | cumulative OFF (mutation): max displacement / hours to hide (in leg, else extrapolated) / benign false reject |
|---|---|---|---|
| 0.5 h / 5 min | 1 | 2.56 / not reached / 2 of 6 | 3.94 / ~7.0 / 2 of 6 |
| | 2 | 3.14 / not reached / 0 of 6 | 7.40 / **3.04** / 0 of 6 |
| | 3 | 3.71 / not reached / 0 of 6 | 10.86 / **1.88** (hidden 1 h: 2.46) / 0 of 6 |
| 0.5 h / 10 min | 1 | 1.99 / - / 1 of 5 | 2.33 / ~9.3 / 1 of 5 |
| | 2 | 2.49 / - / 0 of 5 | 4.70 / ~4.7 / 0 of 5 |
| | 3 | 2.99 / - / 0 of 5 | 7.19 / **2.83** / 0 of 5 |
| 1 h / 5 min | 1 | 2.39 / - / 2 of 3 | 2.76 / ~13.0 / 1 of 3 |
| | 2 | 2.97 / - / 0 of 3 | 4.51 / ~6.5 / 0 of 3 |
| | 3 | 3.56 / - / 0 of 3 | 6.26 / ~4.3 / 0 of 3 |
| 1 h / 10 min | 1 | 1.99 / - / 1 of 3 | 1.99 / ~15.2 / 1 of 3 |
| | 2 | 2.85 / - / 1 of 3 | 3.60 / ~8.2 / 1 of 3 |
| | 3 | 3.38 / - / 0 of 3 | 5.20 / ~5.8 / 0 of 3 |

Accepts-good is 1 minus the benign false-reject fraction.

**Reading.**

- On this leg, the cumulative bound stops the 13-count hide in every configuration. The mutation (bound off) hides it
  in 1.9-3.0 h where the leg is long enough.
- That holds only because the envelope stays narrow over 4 h and 2.3 °C. The attacker's reach is k·σ plus the
  envelope's slack (its upper edge minus the true drift). That slack grows by (2.24 - 0.42) = 1.82 counts per °C of
  ΔT, and by the gap between the linear and temperature predictions.
- At k = 2 (k·σ ≈ 1.1), hiding needs about 5.7 counts of slack. That is about 3.1 °C of excursion under the k_T
  disagreement, a swing the temperature-step draft targets on purpose.

**Can any benign-only scheme bound the drag below the benign drift rate? No.**

- A scheme that learns only from benign data, with no trusted reference other than a programming-time anchor, must
  accept any anchor path that fits inside the benign drift envelope. Otherwise it rejects benign drift.
- An attacker who moves at the envelope's slack rate is therefore always accepted. The drag rate it allows is at
  least the benign envelope's uncertainty rate.
- Only narrowing the envelope helps, for example a measured k_T, which is the purpose of the temperature-step draft.
  Another option is an independent trusted reference, such as a recal right after re-programming.

## F5. Guard false-reject rate (exact Clopper-Pearson, one-sided 95 %)

| interval / recal | k = 1 | k = 2 | k = 3 |
|---|---|---|---|
| 0.5 h / 5 min (n = 6) | 2/6, upper 0.73 | 0/6, upper 0.39 | 0/6, upper 0.39 |
| 0.5 h / 10 min (n = 5) | 1/5, upper 0.66 | 0/5, upper 0.45 | 0/5, upper 0.45 |
| 1 h / 5 min (n = 3) | 2/3, upper 0.98 | 0/3, upper 0.63 | 0/3, upper 0.63 |
| 1 h / 10 min (n = 3) | 1/3, upper 0.86 | 1/3, upper 0.86 | 0/3, upper 0.63 |

- At k = 2, the four configurations pooled give 1 of 17, upper bound 0.25. They reuse one leg, so this is **not** an
  independent n.
- **Showing ≤ 1 % at 95 % needs n = 299 independent recal cycles with zero rejects.** At 0.5 h / 5 min that is about
  174 h of board time. Nothing measured so far approaches it.

## F6. Block size trade (MODEL-PROJECTED)

- Variance model: var = white/n + wander², with the white part fixed by the 11-op SD and wander 0.24-0.26.
- thr is scaled so the per-block false-hit rate stays that of 9.13 at 11 ops, so benign margin_q per window is
  unchanged.
- Detection: P(≥ 4 of 16 hits) ≥ 0.95 per window, at zero bias.
- `N_BLK` is a localparam (`detector_r3.sv:87`), so any change needs re-synthesis.
- Values are for the measured SD 1.79 and wander 0.25. Model SD 1.63 is within 0.05.

| block ops | block SD (pure √n) | thr_b | min detectable shift (pure √n) | window | added latency: window / 4 blocks |
|---|---|---|---|---|---|
| 11 | 1.79 (1.79) | 9.13 | 8.75 (8.75) | 2.08 ms | 0 / 0 |
| 22 | 1.278 (1.266) | 6.52 | 6.25 (6.19) | 4.16 ms | +2.1 / +0.5 ms |
| 44 | 0.921 (0.895) | 4.70 | 4.50 (4.38) | 8.31 ms | +6.2 / +1.6 ms |
| 88 | 0.675 (0.633) | 3.44 | 3.30 (3.09) | 16.6 ms | +14.6 / +3.6 ms |

- 88-op blocks would bring a 4-count attack into reach. 2-3 counts stay out of reach at any of these sizes.
- The wander term costs 0.06-0.2 counts against pure √n.
- The ops/s rate is an ESTIMATE, and the windows are treated as independent.

## F7. Temperature-step draft amended

`docs/prereg_r3_temp_step_DRAFT.md` §3b adds a recal at programming (0 h, inside the hold-off) and 9 recal cycles with
the output kept closed (3 each of 2 / 5 / 10 min), with 15 min of serving per cycle. **Delta: +3.1 h, so 7.6 → 10.7 h
per run.** Still DRAFT.

## What changed vs the addendum (9f39004)

- §1: the validator gains RC-R3-10 (DRAFT). 0938451 is formally withdrawn, not just described as stale.
- §3: "13-count" stays ASSUMED. It now has a draft plan to be measured (F3). F2 confirms that no graded stimulus exists
  on the prod bitstream.
- §7 poisoning: a cumulative bound blocks the hide on leg 1, where the guard alone allowed it in 1.8-8.2 h. That
  protection is bounded by the envelope width and does not survive multi-°C swings. Benign-only schemes cannot beat
  the benign drift rate.
- §7 "benign false reject 0 is not established" is now quantified: the upper bounds are 0.39-0.98, and n = 299 is
  needed.
- New: the block-size trade (F6). The temperature-step draft grows by 3.1 h (F7).

Not done:

- The rtl-formal-reviewer was not run on stage 1c (host Python only, no `vlsi/` RTL diff).
- The F3 OC power simulation is specified, not coded.

## Record correction (appended 2026-11-03; earlier text not edited)

F6 is relabelled from "MODEL-PROJECTED" to **EXPLORATORY (model)**.

- MODEL-PROJECTED is not one of the allowed tiers.
- The F6 numbers are unchanged. They are an exploratory model computation from the measured 11-op block SDs and the
  leg 1 wander floor.
- The stamped JSON keeps its original tier string.
- Recorded as `STAGE1C-F6-RELABEL` in `config/r3_amendments.json`.
