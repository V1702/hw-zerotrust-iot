# P2 — FALSE POSITIVES + ACCURACY, at raised n

**Closed 2026-08-10.** Route (A), raise n, executed as planned in `P2_PLAN.md` (commit `3aab6fd`,
written and committed **before the first new capture existed**). Supersedes nothing: §7's
`FP_ACCURACY_RESULT.md` stands, and this document is why its central claim ("the rate did not
move") could not have been resolved at n = 25.

**Nothing is promoted.** No `setx`, no threshold moved, no candidate wired into the serving path.
Deployment is batched at P4. "Done, not promoted" is the intended terminal state.

---

## 1. Headline

| | value |
|---|---|
| new REAL benign captures | **94** (target 100, floor 75) |
| new windows | 2914 (31 per capture, invariant) |
| new false positives | 14 |
| **C1 — warm-up exclusion** | b = 12, a = 0, **p = 0.000488**, bar b ≥ 7 → **SIGNIFICANT** |
| **C2 — ep2 → v6 re-graft** | b = 2, a = 0, **p = 0.5** → **NOT significant, stays killed** |
| suite | **823 passed / 0 failed**, run ALONE (153 s) |
| md5 guard | 5 of 5 unchanged; **0 of 6** deployed artefacts drifted |

**The one-line finding:** at n = 94 the corpus is finally large enough to *test* an intervention,
and the first pre-registered one clears its bar by a wide margin — but it clears it by removing a
**single mechanism** (a window-0 DPA misfire), and the two false positives it cannot touch are
exactly the ones an unattended deployment would still have to absorb.

---

## 2. The corpus — stated plainly, not silently

Target was **100** captures; the floor below which the session was not worth analysing was **75**.
**94 were obtained.** I stopped after six blocks rather than run a seventh: the marginal precision
from six more captures is negligible against an interval already at [6.8 %, 21.2 %] capture-level,
and the host was at 24 % battery after the campaign had already been interrupted once by a DC
standby timeout. This is reported as 94-not-100 rather than rounded to "as planned".

All 94 are **REAL** — Nexys A7-50T, JTAG `210292B578F2A`, one board, BTNU press only, never
CPU-RESET. **BENIGN ONLY**: the design has three inputs and re-synthesis is forbidden, so no
attacked real capture is reachable. These numbers are never pooled with SYNTHETIC or HYBRID
cohorts.

Census (`vlsi/reports/p2_fp_census.json`), against the unrelaxed bar imported from
`attacked_capture_s3_phase_split.admissibility()` — 2048 rows / 2048 strobes / `dbg_phase` exactly
1024 / 1024:

| | |
|---|---|
| arms attempted | 296 |
| outcomes | CAPTURED 65 · RECOVERED 29 · PRE-TRIGGERED 92 · WEDGED 108 · CORRUPTED 2 |
| salvage | 29 of 31 faulted arms recovered; 0 boards reprogrammed |
| presses requested | 96 |
| **admissible** | **94** — yield 0.3176 / arm, 0.9792 / press |

The 31.8 % per-arm yield reproduces the ~31 % ILA estimate almost exactly, so the ~3-arms-per-good-capture
budget in the brief was correct and can be reused for future campaigns.

**Instrument validated before use.** The faithfulness gate (G-E) re-scored the committed 25-capture
corpus and reproduced the served verdicts exactly — 775 windows, `NO_ATTACK` 770 / `FAULT` 4 /
`DPA` 1, allow 770 / block 5, zero per-capture diffs. A mismatch would have stopped the analysis.
It **PASSED**, so the 94 new captures are measured with a validated instrument.

---

## 3. The new false-positive rate (PRIMARY: new captures only)

| granularity | k / n | rate | CP95 |
|---|---|---|---|
| window, clustering-naive | 14 / 2914 | **0.480 %** | [0.263 %, 0.805 %] |
| window, design-effect adjusted (deff 1.142) | 12.3 / 2551 | 0.480 % | [0.251 %, 0.833 %] |
| **capture — the honest one** | **12 / 94** | **12.77 %** | **[6.77 %, 21.24 %]** |

The window interval is quoted **only** with its caveat: 31 windows share one press, one arming and
one thermal state, so they are not 31 independent trials. One press is one independent unit, which
is what the capture row measures. See §6 for the design effect.

**Against the committed reference** (5 / 775 = 0.645 % REAL, from the 25-capture live run): the new
point estimate is lower, 0.480 % vs 0.645 %, and the intervals overlap heavily. **No claim is made
that the rate changed.** That comparison is unpaired across two different corpora, it was not
pre-registered, and the honest reading is that the two are consistent with one underlying rate of
roughly half a percent per window.

Secondary, combined 25 + 94 (reported for completeness, never overriding the primary): 19 / 3689 =
0.515 % [0.310 %, 0.803 %] window-level; 17 / 119 = 14.29 % [8.55 %, 21.88 %] capture-level.

---

## 4. C1 — warm-up exclusion. SIGNIFICANT, and mechanism-specific

**Candidate:** drop windows 0 and 1 of every capture. Pre-registered `P2_PLAN.md` §3.2. `a = 0` by
construction — dropping windows cannot *add* a false positive.

**Primary (new captures only).** This is the primary arm precisely because C1 was *derived* from
the old corpus's window-0/1 clustering; testing it there would be circular.

```
a (added)      = 0
b (removed)    = 12
p_exact        = 0.000488      (two-sided exact McNemar, discordant only)
bar            = b >= 7        (Bonferroni: 2 confirmatory tests, alpha_family 0.05, alpha 0.025)
verdict        = SIGNIFICANT
```

Secondary, combined corpus: b = 15, p = 6.1e-05. Same verdict, does not override the primary.

| | before C1 | after C1 |
|---|---|---|
| window-level | 14 / 2914 = 0.480 % [0.263, 0.805] | **2 / 2726 = 0.073 % [0.009, 0.265]** |
| capture-level | 12 / 94 = 12.77 % [6.77, 21.24] | **2 / 94 = 2.13 % [0.26, 7.48]** |

**What it actually removes — read this before reading the p-value.** All 12 removed windows are at
**w = 0** and all 12 are classed **DPA**. C1 is not a broad reduction in false alarms; it deletes
one mechanism, a warm-up transient at the very first window that the model reads as DPA. Margins on
the removed set run from 0.193 to 0.986, so this is not a marginal-confidence artefact either —
several of those misfires are highly confident.

**What survives — what an unattended deployment still faces:**

| capture | window | class | margin | confidence |
|---|---|---|---|---|
| `run186.csv` | 29 | FAULT | 0.125 | 0.553 |
| `run49.csv` | 16 | FAULT | 0.676 | 0.831 |

Both are **FAULT**, both mid-capture, neither reachable by any warm-up rule.

**The cost, reported whatever the p-value.** 188 windows blinded — 45.9 ms of blind time per
capture. §7 measured that a detection needs k ≥ 3 windows to page under the deployed 10:3
consensus, so blinding windows 0 and 1 costs an attack that begins at window 0 a third of its
evidence. Judged for **unattended** operation there is no human to notice the gap. C1 is
**significant, presented, and NOT adopted** — that call is the user's, and it belongs to P4.

---

## 5. C2 — the ep2 → v6 re-graft. NOT significant. This is a real result

**Candidate:** `models/trained/_v6_ep2_regraft.h5` (md5 `b2bda7fc2cb6970c97cfd948a03ae2c3`),
untracked on disk by the P1/E6 ruling. It was **KILLED in §7** on the pre-registered AM-6@1.20 bar
(0.9014 vs ≥ 0.9062). It is **not** a promotion candidate and this test could not have made it one;
it was pre-registered as the second confirmatory arm to spend the multiplicity budget honestly, not
to revive it.

Both arms scored on the **keras (h5)** backend so that no backend delta is attributed to the model.
The deployed control md5 was verified as `9379447d2f3aad9d366f64db994389df` at score time.

```
control FP     = 14 / 2914     CP95 [0.263 %, 0.805 %]
candidate FP   = 12 / 2914     CP95 [0.213 %, 0.718 %]
a (added)      = 0
b (removed)    = 2             (run186 w29 FAULT, run24 w0 DPA)
p_exact        = 0.5
bar            = b >= 7
verdict        = NOT SIGNIFICANT
```

The re-graft removes two false positives and adds none — a direction, not a result. At b = 2 the
exact test cannot distinguish it from noise, and at n = 94 that is the corpus speaking, not the
candidate. **No second seed was drawn**; reviving the re-graft means exactly one thing, a second
seed, and only if the user asks for it. C2 remains killed on its own AM-CPA bar regardless.

---

## 6. D2 — clustering and composition (descriptive)

Reproducible from the repo: `python models/robustness/p2_d2_clustering.py` →
`models/robustness/reports/p2_d2_clustering.json`.

| | |
|---|---|
| FPs per capture | 0 in **82** captures · 1 in **10** · 2 in **2** |
| ICC (Donner) | 0.00474 |
| **design effect** | **1.142** |
| effective n | 2551 of 2914 windows |

The design effect is small because 82 of 94 captures are entirely clean, so the clustering-naive
window interval is only mildly optimistic — [0.263, 0.805] naive vs [0.251, 0.833] adjusted. That
is a quantitative answer to the brief's second statistical trap, not a dismissal of it: the
capture-level interval remains the one to quote, because a press is the independent unit.

**The composition shifted between corpora, and it matters more than the rate did:**

| | committed 25 | new 94 |
|---|---|---|
| classes | 4 FAULT + 1 DPA | **12 DPA + 2 FAULT** |
| positions | w0 ×2, w1, w15, w30 (3 of 5 at w0/1) | **w0 ×12**, w16, w29 (12 of 14 at w0) |

At n = 25 the window-0 concentration was a 3-of-5 hint that §7 could only present. At n = 94 it is
12 of 14 and it is the dominant mechanism. This is the substantive thing the extra board time
bought: not a tighter interval on an unchanged number, but a **resolved mechanism**. The 25-capture
corpus was also, by chance, FAULT-heavy in a way the 94 are not — a reminder that at 5 events the
*composition* was as unresolved as the rate.

---

## 7. R1 — margin pairing (descriptive, outside the confirmatory family)

G2 previously found that **5 of 5** false-positive windows were their capture's lowest-margin
window (p = 3.5e-8). At n = 94: **12 of 14**. The replication holds directionally and weakens
slightly — two FPs are no longer their capture's minimum.

No p-value is manufactured for this. It tests no intervention, so it neither consumes nor is
corrected by the Bonferroni budget, and it **does not establish a mechanism**: the depressed margin
may be a consequence of the misclassification rather than a cause, and nothing here separates them.

It also does **not** rescue the triage band. §4.8 established the band is inert on real silicon
(0/183 offline, 0/123 live) because `decide()` short-circuits on `is_attack` — a low margin on a
window already classed as an attack never reaches the band. R1 says the signal is *there*; it does
not say the deployed code path can see it.

---

## 8. D1 — accuracy proper, on REAL silicon

**No significance test, deliberately — there is no second arm.**

| | value | CP95 |
|---|---|---|
| benign specificity, REAL, window-level | **0.99520** | [0.99195, 0.99737] |

The brief asked whether anything can be said about accuracy without a base change. The honest
answer, stated as a finding rather than a dodge:

1. `acc8 = 0.9978` is a **structural ceiling of the frozen v5 CNN**. The v6 aux gate is an OR-term
   and can only subtract (v6 = 0.9969). Lifting it needs a new base = the v7 programme, **CLOSED
   NO-GO 2026-08-08**.
2. The v6 aux head is **base-independent** (`mu`/`sd`/`w0`/`w1`/`w2` `array_equal` across bases; its
   input is `raw88`, the model's own input), so **no change of base can move AM-CPA low-depth
   coverage**. Not ep2, not a v7, ever.
3. The board has exactly three inputs and re-synthesis is forbidden, so **no attacked REAL capture
   can exist**. On REAL data "accuracy" therefore collapses to benign **specificity = 1 − FP rate**
   — the same quantity C1 tests, under another name. Recall lives only on SYNTHETIC/HYBRID cohorts,
   and nothing in this session moves it.

So: on real silicon, accuracy and the false-positive rate are one measurement, and this session
measured it at n = 94 instead of n = 25.

---

## 9. What this means for unattended operation

The end goal is autonomous operation, where no human absorbs a false alarm. Judged on that bar:

- **As deployed today** (no C1): 12.77 % of presses [6.8 %, 21.2 %] produce at least one
  false-positive **window**. Under the deployed 10:3 consensus a lone window does not page — §7
  already took false *pages* to 0 — so the deployed system is quiet. **The window rate is the
  headroom, not the alarm rate**, and it is only acceptable because consensus is absorbing it.
- **If C1 were adopted**: window-level 0.073 %, capture-level 2.13 % — a genuine order-of-magnitude
  improvement in headroom, bought with 45.9 ms of blindness per capture at exactly the moment an
  attack timed to power-up would land.

That trade is the whole of C1, and it is the user's to make at P4, not mine to make here.

---

## 10. Done-gate

| gate | result |
|---|---|
| new n stated, target vs obtained | **94 of 100, floor 75** — §2 |
| new interval, both granularities | §3, with the clustering caveat and the deff adjustment |
| paired McNemar per pre-registered candidate | C1 §4 **significant** · C2 §5 **not significant** · R1 §7 · D1 §8 · D2 §6 |
| non-significant candidates reported | **yes** — C2 in full, as a result |
| suite green ALONE | **823 passed / 0 failed**, 153 s, no wall-clock red |
| five md5s | **ALL FIVE UNCHANGED** |
| six deployed artefacts | **0 of 6 drifted** |
| promoted | **nothing** — no `setx`, no bar moved, band and persist left unset |

**Artefacts:** `models/robustness/reports/p2_fp_campaign.json` (per-window arrays for all 2914
windows, both arms — the evidence, not a reduction) · `models/robustness/reports/p2_d2_clustering.json`
· `vlsi/reports/p2_fp_census.json` · the 94 captures in `vlsi/reports/p2_fp_runs/` (untracked, large).

**P2 is closed. P3 (dashboard + alerts) is next, in a fresh session.**
