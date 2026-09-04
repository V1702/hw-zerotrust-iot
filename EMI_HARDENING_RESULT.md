# EMI HARDENING — CLOSED **NEGATIVE**, 2026-09-05

Plan: `EMI_HARDENING_PLAN.md`. Executed Gate 0 → G1 → G3 → G4 in order.
**Nothing was promoted. No deployed artefact moved.** v5/v6 md5s verified unchanged before and
after every build.

> **The finding in one line:** the fast-band EMI false alarm is produced **entirely by the
> FROZEN v5 base**, not by the v6 aux gate — so the plan's central move (an aux-head-only
> fine-tune on a frozen base) cannot reach it. Measured three independent ways, not argued.

---

## 1. What was asked, and what happened

| gate | outcome |
|---|---|
| **G0.1** reproduce the period table | reproduced, and extended to periods 5 / 16 / 24 / 48 |
| **G0.2** real-silicon control | **HOLDS EXACTLY** — 94 captures, 2914 windows, 14 attack windows, **FP 0.480 %**, identical to the committed P2 baseline |
| **G0.3** amplitude × width envelope | measured, 36 cells |
| **G0.4** positive control | attack recall **0.99 in every single cell** — EMI never costs recall |
| **G1** co-train benign fast bursts, aux head only | **built and run; moved the false-alarm rate by ~0.00** |
| **G2** blockers | not reached — G1 produced no candidate worth gauntletting |
| **G3** front-end notch | **inert on the aggressor, destructive to EM recall** |
| **G4** sign-off | closed negative, nothing promoted |

## 2. Gate 0 — the envelope, and the one piece of good news

Benign consensus FP against burst period (amp 0.35, width 3, n = 300):

| period | 5 | 7 | 9 | 12 | 16 | 24 | 32 | 48 | 64 | 128 | 512 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| consensus FP | 0.993 | 0.993 | 0.880 | 0.927 | 0.930 | 0.917 | 0.653 | 0.080 | 0.000 | 0.000 | 0.000 |

The real axis is **duty × amplitude**, not period alone. At amp 0.05 nothing fires at all; at
amp 0.10 only duty ≥ 0.5 fires. The carrier's noise sigma is 0.35, so **amp 0.60 is 1.7 σ** — a
disturbance larger than the signal, and calling such a trace "benign" is not obviously
defensible. The defensible complaint is the **moderate** region, and it is real.

**The good news, and it is not small: attack recall never moved.** Across all 36 envelope cells
plus the EMI+DPA cohorts, consensus recall stayed at **0.99**. EMI makes v6 noisy, never blind.
An operator gets false pages, not missed attacks.

## 3. G1 — executed, and it did nothing

Built `benign_fastclk` (period 5–32, duty 0.12–0.70, amp 0.04–0.30) as an opt-in benign family,
and retrained the aux head on the frozen v5 base with it oversampled 4× as a hard negative
(2400 negatives). Build clean; **v5 md5 unchanged pre and post**.

Scored candidate vs deployed v6, **both as `.h5` through the same engine**, so the comparison
could not be confounded by tflite quantisation:

| cell | deployed | candidate | delta |
|---|---|---|---|
| p5 a0.35 w3 | 0.993 | 0.993 | +0.000 |
| p12 a0.2 w6 | 0.993 | 0.993 | +0.000 |
| p32 a0.35 w6 | 0.993 | 0.993 | +0.000 |
| p32 a0.2 w6 | 0.993 | 0.983 | −0.010 |
| *(11 further cells)* | | | **+0.000** |

Clean benign FP, clean DPA recall and clean EM recall all unchanged. **The retrain was a no-op
on the target.**

## 4. WHY — and this corrects an error I made at Gate 0

Gate 0 attributed every `UNKNOWN` prediction to the **aux gate**, and split the false alarm
41 % aux / 59 % base on that basis. **That attribution was wrong.**

`UNKNOWN` is the model's own **9th open-set class**, present since v3
(`inference_engine.py:190-193`). The v6 aux gate ORs *into that same output*. A class name of
`UNKNOWN` therefore **cannot** say which head produced it — and I read it as if it could.

The tell was a contradiction the retrain exposed: the aux head scores fast-clock benign at mean
**−2.2**, *below* clean benign (−2.0) and far below `tau = 2.0796` — while those exact cohorts
route to `UNKNOWN` 99 % of the time. Measured head-on:

| cell | `UNKNOWN` % | aux logit > tau % | aux mean | source |
|---|---|---|---|---|
| p12 a0.2 w6 | 99.0 % | **1.0 %** | −2.18 | BASE open-set head |
| p32 a0.35 w6 | 100.0 % | **1.0 %** | −2.12 | BASE open-set head |
| p7 a0.1 w6 | 91.5 % | **5.5 %** | −1.30 | BASE open-set head |
| p5 a0.1 w6 | 99.5 % | **3.5 %** | −1.47 | BASE open-set head |
| p12 a0.15 w6 | 98.5 % | **2.0 %** | −1.62 | BASE open-set head |

**Corrected attribution: ~100 % of the fast-band EMI false alarm is produced by the frozen v5
base** — as `TIMING` / `FAULT` in the narrow-spike cells, and as the base's own open-set
`UNKNOWN` in the high-duty cells. The aux gate is **inert on this vector**, exactly as it was
found inert on markov (§3.2-2) and on nine of ten routing vectors (§3.2-3).

This makes G1 not merely ineffective but **structurally incapable**: it tunes a head that was
never firing. The only head that *is* firing is frozen by standing constraint — moving it means
retraining v5, which is forbidden and would invalidate every v5 and v6 gate.

## 5. G3 — the front-end, measured rather than assumed

The plan wrote G3 down in order to reject it. Gate 0 briefly appeared to *rescue* it: the EMI
comb sits at period 5–32 while the AES leakage comb is cycle-spaced at **880 samples**, two
decades apart, so a notch confined to the fast band looked safe. It is not:

| cohort | bins notched | traces untouched | raw → notched consensus |
|---|---|---|---|
| benign + EMI (**all 10 cells**) | **0.0** | **300 / 300** | 0.993 → 0.993 (**no change**) |
| clean **EM attack** | 3.8 | **0 / 300** | 0.993 → **0.207** |

The notch fired on **every** genuine EM attack and destroyed its recall, while finding
**nothing** on any EMI cohort. Two reasons, both structural:

1. **A dense comb defeats the robust statistic meant to detect it.** The aggressor's harmonics
   raise the very band median they are compared against — *precisely the mechanism that made
   `ZT_DESPECKLE` useless here*, now confirmed a second time in the frequency domain.
2. **The band is occupied.** Genuine EM leakage is narrowband and fast; it lives where the
   aggressor lives. Any fast-band attenuation trades EM recall for EMI immunity.

## 6. Verdict

**CLOSED NEGATIVE**, under the plan's own stuck protocol: *"that is a finding, not a failure …
record it as a negative result with the frontier measured, close the item, and do not
re-open it."*

The frontier is measured and the mechanism is identified. Closing this gap requires changing the
**frozen v5 base**, which is out of scope by standing constraint and would invalidate the gate
suite that makes v5/v6 trustworthy. That is a bad trade for a failure mode that **has never been
observed on the real board** and that **costs false pages, never missed attacks**.

## 7. What was kept, and what must not be re-run

**Kept** (default-off, byte-identical when unused):

* `models/training_v2/data.py` — `ben_fastclk` + `BENIGN_FAMILIES_V6_EMI`. Nothing selects it
  by default.
* `models/robustness/v6_build/build_v6_raw88.py` — `--benign-families {v5,v6emi}`, default
  `v5`.

**DO NOT RE-RUN:**

1. **An aux-head fine-tune against fast-band EMI.** The aux gate does not fire on it — measured
   1–5.5 % against 99–100 % `UNKNOWN`. Tuning it cannot help.
2. **A spectral notch, a despeckle, or any robust-statistic filter aimed at this aggressor.** A
   dense periodic aggressor is invisible to any robust estimator whose support it dominates.
   Two independent attempts (Hampel, time domain; comb notch, frequency domain) failed for the
   same reason.
3. **Widening the benign TONE set.** Untouched here on purpose — it kills PJDL.

**The one lever never tested**, recorded so it is not mistaken for tested: benign EMI produces a
*mixed* class jumble across windows (`NO_ATTACK` / `TIMING` / `UNKNOWN` together) while a real
attack produces a pure one (`DPA` 300/300). A **class-stability** rung at the decision layer
might separate them at zero model cost. It is untestable in this harness — `_to_sequence` tiles
one feature vector into 100 identical rows, so within-trace windows are identical by
construction. It needs real multi-window captures, i.e. **board time**.

## 8. Generalisable lessons

1. **`UNKNOWN` is not an attribution.** Two heads write to that label. Splitting a v6 failure by
   head requires reading the **aux logit against tau**, never the class name. This is the third
   time this project has attributed a limit to the wrong head (§3.1 measured the teacher on the
   students' axis; markov §3.2-2 measured at the wrong rung) — and the first time the error was
   caught by a *contradiction between two of its own measurements* rather than downstream.
2. **A retrain that changes nothing is evidence, not a failed experiment.** The ~0.00 delta is
   what sent me to the separability probe that found the real mechanism.
3. **A robust estimator cannot see an aggressor that dominates its support.** Stated once here
   so a third attempt is not made.

## 9. Evidence

`emi_gate0.py` → `emi_gate0_results.json` · `emi_attribution.py` → `emi_attribution_results.json`
(**superseded by §4 — its aux/base split is wrong, and it is kept only so the correction is
auditable**) · `emi_lowamp_probe.py` · `emi_notch_probe.py` · `emi_g2_screen.py` ·
`emi_separability.py` · `emi_unknown_source.py` → `emi_unknown_source_results.json`
(**the decisive one**).

Candidate artefacts `models/trained/_v6_auxgate_emi.h5` and `_v6_auxhead_emi.npz` are untracked
by the same rule as `_v6_ep2_regraft_auxhead.npz`: an unpromoted binary has no audit value in
git when its measurements are committed.
