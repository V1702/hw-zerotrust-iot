# AM-CPA low-depth frontier — RESULT: the floor is measured, and it is NOT where the docs said

> **Executed 2026-08-01** per `AMCPA_LOW_DEPTH_FRONTIER_PLAN.md`. `FUTURE_WORK.md` §3.2 item 1
> (also §2.1). **READ-ONLY: no training, no new weights, nothing promoted.**
> Five frozen artefacts md5-identical before and after — v1 `9a2f8f4b…`, v5 `ed267812…`,
> v5 tflite `faf9e423…`, v6 `9379447d…`, v6 tflite `764bee4e…`. `git status` clean apart from
> the new script and its report. LOCAL ONLY, no push.
>
> Script `models/robustness/amcpa_low_depth_frontier.py` · report
> `models/robustness/reports/amcpa_low_depth_frontier.json` · runtime 190 s.
>
> **ALL COHORTS ARE SYNTHETIC.** Same-generator evaluation against a detector trained on a
> deliberately disjoint parameterisation. Optimistic relative to silicon; the six real Nexys
> A7 captures contain no AM-CPA.

---

## 1. Headline — a documentation error, corrected in v6's favour

**The claim "v6 is blind to AM-CPA below modulation depth 0.18" was wrong.** It is v5's
floor, restated as v6's in `FUTURE_WORK.md` §2.1/§3.2, `RED_TEAM_EVALUATION_V6.md` §6.5 and
`RESUME_PROMPT.md`. `V6_ACCURACY_PARITY_PLAN.md` §81 always had it right (v6 d0.10 = 0.965,
d0.18–0.50 = 1.0) and this sweep confirms that reading independently, including gate F-3
reproducing the published d0.10 (measured 0.9629 vs published 0.9531/0.965) and d0.18 (1.0).

**v6's measured floor, single-trace, is d50 = 0.058.** At the **deployed** `ZT_WINDOW_ALERT=10:3`
consensus it is **d50 = 0.042**. That is roughly a **4× lower depth** than the documented
figure, in the direction of the system being better than advertised.

The correct statement of the limit is now:

> v6 detects AM-CPA at 100% down to depth 0.16 and at 96.3% at depth 0.10 per single trace;
> under the deployed 10-window / 3-alert consensus detection is 100% down to depth 0.08 and
> 79% at depth 0.05. Detection falls to 50% at depth 0.058 per trace and 0.042 under
> consensus. Benign false positives: 1.16% per trace, **0.008%** per window. (SYNTHETIC.)

## 2. The curve (v6, B=2048/depth, benign control B=8192, Clopper–Pearson 95%)

| depth | flag rate | 95% CI | **win 10:3** | UNKNOWN routing | confident miss | dominant |
|---|---|---|---|---|---|---|
| 0.20 | 1.0000 | .9982–1 | 1.0000 | 100% | 0.0000 | UNKNOWN |
| 0.18 | 1.0000 | .9982–1 | 1.0000 | 100% | 0.0000 | UNKNOWN |
| 0.16 | 1.0000 | .9982–1 | 1.0000 | 100% | 0.0000 | UNKNOWN |
| 0.14 | 0.9995 | .9973–1 | 1.0000 | 100% | 0.0005 | UNKNOWN |
| 0.12 | 0.9951 | .9910–.9977 | 1.0000 | 100% | 0.0049 | UNKNOWN |
| 0.10 | 0.9629 | .9538–.9707 | 1.0000 | 100% | 0.0371 | UNKNOWN |
| 0.09 | 0.9228 | .9104–.9340 | 1.0000 | 100% | 0.0771 | UNKNOWN |
| 0.08 | 0.8364 | .8197–.8522 | **1.0000** | 100% | 0.1636 | UNKNOWN |
| 0.07 | 0.6919 | .6714–.7118 | 0.9981 | 100% | 0.3081 | UNKNOWN |
| 0.06 | 0.5352 | .5133–.5569 | 0.9648 | 100% | 0.4648 | UNKNOWN |
| 0.05 | 0.3774 | .3564–.3988 | 0.7933 | 100% | 0.6226 | NO_ATTACK |
| 0.04 | 0.2368 | .2185–.2558 | 0.4412 | 99.8% | 0.7632 | NO_ATTACK |
| 0.03 | 0.1206 | .1068–.1355 | 0.1078 | 99.6% | 0.8789 | NO_ATTACK |
| 0.02 | 0.0576 | .0479–.0686 | 0.0158 | 98.3% | 0.9424 | NO_ATTACK |
| 0.01 | 0.0273 | .0207–.0354 | 0.0021 | 96.7% | 0.9727 | NO_ATTACK |
| **0.00 (benign)** | **0.0116** | .0094–.0142 | **0.00008** | — | — | NO_ATTACK |

Derived: **d50 trace 0.0578 · d50 win 0.0417 · d90 trace 0.0874 · d90 win 0.0562.**

**v5 contrast, same grid:** flat at **0.0005–0.0063** across *every* depth including 0.20 —
statistically indistinguishable from its own 0.0026 benign floor, window rate 0.0000
everywhere. v5 is blind across the entire measured range, exactly as documented. **This is
what v6's aux gate bought, and it is much larger than the ledger's three gate points show.**

## 3. Three findings beyond the curve

**3.1 The window consensus is worth ~0.016 of depth, at essentially zero FP cost.** Detection
at d0.08 goes 0.8364 → **1.0000** and at d0.05 goes 0.3774 → 0.7933, while benign FP goes
0.0116 → **0.00008** (8 in 100,000 windows). Both directions improve because consensus is a
majority vote over i.i.d. draws: it concentrates a >0.3 rate upward and a 0.0116 rate
downward. **Every AM-CPA number previously published in this project is single-trace and
therefore pessimistic about the deployed system.** The window figure must always be quoted
with its window FP, never alone.

**3.2 UNKNOWN routing on AM-CPA is ~100% at every depth** — 100.0% from 0.20 down to 0.05,
still 96.7% at 0.01. This is the open-set claim working exactly as designed, and it is a
sharp contrast with the 46.67% routing on novel *voltage glitches* recorded in §3.2. AM-CPA
is not being absorbed into an adjacent known class; it is being routed to UNKNOWN. Whatever
is wrong with routing elsewhere is **not** a property of the aux gate as such.

**3.3 The confident-miss column is where the residual risk actually sits.** At d0.05, 62.3%
of traces are called NO_ATTACK with ≥0.5 mass on it. This independently reproduces the §4
Step-0 finding that AM-CPA d0.05 — not `stochastic_markov_glitch` — is the population that
proves a confidence band cannot filter confident wrongness, and extends it to a curve. Note
the asymmetry it creates: at d0.05 single-trace triage is hopeless, yet window consensus
still detects 79% of campaigns.

## 4. Q4 — attacker-cost proxy, and its honest limits

Welch t of AM sideband band-power (rfft bins 15 and 47 = the period-64 carrier ± the
16-symbol rate) per depth cohort vs the depth-0 benign control, extrapolated |t| ∝ √n to the
traces needed to reach the project's TVLA convention |t| = 4.5:

| depth | Welch t (n=2048/group) | traces to \|t\|=4.5 | sideband power |
|---|---|---|---|
| 0.20 | 2.787 | ~5,300 | ×1.0512 |
| 0.18 | 2.274 | ~8,000 | ×1.0415 |
| 0.16 | 1.801 | ~12,800 | ×1.0326 |
| 0.14 | 1.369 | ~22,100 | ×1.0247 |
| ≤ 0.12 | ≤ 0.98 | **below proxy resolution** | ×1.0175 → ×0.994 |

**Direction of the bound, stated so it is not misread: this is an UPPER bound on attacker
cost and errs in the defender-friendly direction.** A two-group t-test on band power is a
*weaker* attack than CPA — it uses the carrier and symbol rate but not the per-trace
Hamming-weight hypotheses a real attacker correlates against, and it discards sideband
phase. A real attacker with plaintext knowledge needs strictly fewer traces, by a factor this
experiment does not measure. Below d0.12 the statistic is indistinguishable from noise at
n=2048 (the sign even flips), so no trace count is extrapolated there — that is a limit of
the proxy, **not evidence that the attack is impractical**, and it must never be written up
as such.

What the proxy does support, carefully: at depths where it can resolve anything at all, the
attacker needs **thousands of traces to accumulate a distinguisher**, while the defender
flags a **single** trace at ≥99.5% (d≥0.12) and needs only 3 detections in 10 windows. The
asymmetry favours the defender by orders of magnitude in the resolvable region. Establishing
it in the unresolvable region needs a real CPA harness with plaintext and key — which
`gen_amcpa` does not have, and which would be new work.

## 5. What this does and does not settle

**Settles.** The frontier exists as a measured curve with intervals, at trace and deployed
level, for v6 and v5. §2.1's "unmeasured" status closes. The stale ≤0.18 claim is corrected
in four documents.

**Does not settle.** (a) Real silicon — all synthetic. (b) Whether the frontier can be
*moved*; that is the §3.1 stronger-head retrain. (c) Any other novel vector —
`stochastic_markov_glitch` at 0.8567 is untouched. (d) Real key-recovery cost.

## 6. Recommendation for the §3.1 retrain — a RECOMMENDATION, not an amendment

The ledger's bars (AM-3 d0.05 ≥ 0.20, kill floor d0.10 ≥ 0.90) were set before anyone knew
the curve's shape. Two observations for whoever opens that item — **bars change only on
explicit user acceptance, labelled as an amendment (invariant 9); nothing here changes any
bar**:

1. **d0.10 is a poor place to aim.** v6 already sits at 0.9629 there, on a part of the curve
   that is nearly saturated, and the parity study showed 0.09–0.11 of achievable ROC headroom
   sitting *below* it. The steep region — where a stronger head would show up as a real gain —
   is **d0.05–0.08**, where v6 runs 0.38–0.84 and the tree counterexample cleared 0.32–0.62 at
   d0.05.
2. **The target metric should probably be the window rate, not the trace rate**, since that is
   what the deployed system decides on. A head that moves d0.05 trace detection from 0.38 to
   0.55 moves *window* detection from 0.79 to ~0.97 — a far more meaningful gain than the same
   delta at d0.10.

Both are arguments about where to aim, not about loosening anything.
