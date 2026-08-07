# UNKNOWN-HEAD ROUTING — RESULT

**FUTURE_WORK §3.2 item 3. Executed 2026-08-02.** Plan of record
`UNKNOWN_ROUTING_PLAN.md`. Evidence
`models/robustness/reports/unknown_routing_frontier.json`. Scripts
`models/robustness/{glitch_family,unknown_routing_frontier}.py`.

**READ-ONLY: no training, no weights written, no threshold changed, no eval
generator modified, no bar amended. Five frozen md5s verified identical before
and after. NOTHING PROMOTED.**

**ALL COHORTS SYNTHETIC.** The six real Nexys A7-50T captures contain none of
these vectors.

---

## 1. Verdict

**Closed as a structural + documentation finding. No retrain opened.**

The published number survives — barely, and for the first time in this
section. What does not survive is the *interpretation* built on it. The
project has been describing the 46.67% as a property of **v6's aux gate**
("Out-of-Distribution UNKNOWN Routing Efficiency"). Measured, it is a property
of **one vector out of ten**, and the aux gate is provably inert on the other
nine — every UNKNOWN they produce comes from the frozen v5 base's own open-set
head, not from the v6 gate at all.

Three results, in order of how much they change what the project can claim:

1. **The aux gate fires on exactly ONE of the ten novel vectors.** Attribution
   measured constructively against frozen v5 on identical features.
2. **Routing is NON-MONOTONE in attack severity** — it peaks at a *fainter*
   attack than the published one and collapses on louder ones. The gate covers
   a mid-faint band, it is not an "anomaly strength" detector.
3. **No threshold change can fix this.** Nine of ten vectors are *completely
   invariant* to τ across a sweep that takes benign false-fires from 0.7% to
   37.6%. The one no-training lever available does not reach them.

Per the plan's pre-registered decision table this is the **DEEP** branch: a
head/feature-class limit, not a threshold miscalibration. Moving it would need
a retrained aux head, which is §3.1, **closed NEGATIVE on 2026-08-01**
(`AUX_TAIL_OBJECTIVE_RESULT.md`). Invariant I8 says that is the KILL, and it is
taken as one.

---

## 2. Gates

| gate | result |
|---|---|
| **U0** bit-identity of the severity family vs the published generator | **PASS**, `max\|diff\| = 0.0` |
| **U1** reproduce the published cohorts exactly, n=300, published seeds | **PASS — all ten vectors, to the digit**, recall *and* routing |
| **U5** closed-form routing == deployed argmax | **PASS**, all 11 cohorts, agreement < 1e-9 |
| md5 guard (v1, v5, v5-tflite, v6, v6-tflite) | identical before and after |

U1 passing on all ten is what licenses everything below: the harness reproduces
`0.4667`, `0.8567`, `0.9933` and the seven zeros exactly, so a disagreement at
B=4096 is a sample-size statement about the published number, not a difference
of measurement path.

---

## 3. The number under audit

| | value |
|---|---|
| published (`robustness_v6_ood.json`, n=300, argmax) | **0.4667** |
| re-measured, B=4096, Clopper–Pearson | **0.4788** [0.4634, 0.4942] |
| verdict | **published value is INSIDE the CI — it stands** |

This is the first §3.2 item where the published figure survives re-measurement.
§3.2-1's "blind ≤ 0.18" was wrong by ~4× (it was v5's floor) and §3.2-2's 7.33%
fell outside its own CI. 46.67% is imprecise, not wrong: the honest statement is
**0.479 ± 0.015**, and it should be quoted with its interval rather than to four
digits off 300 traces.

Three of the *other* nine published rates do fall outside their B=4096 intervals,
all tiny and all in the same direction — published zeros that are not quite zero:

| vector | published (n=300) | measured (B=4096) | inside CI |
|---|---|---|---|
| `thermal_trojan_ramp` | 0.0000 | 0.0017 [0.0007, 0.0035] | **no** |
| `fhss_power_burst` | 0.0067 | 0.0027 [0.0013, 0.0048] | **no** |
| `subharmonic_resonance_sag` | 0.0000 | 0.0005 [0.0001, 0.0018] | **no** |

Nothing turns on these; they are recorded so the table in
`RED_TEAM_EVALUATION_V6.md` can be stated with intervals instead of exact zeros.

---

## 4. Who actually does the routing (U4b)

v6 = frozen v5 + aux gate, and **v5 is itself 9-class with its own UNKNOWN
head**. So "v6 routed this to UNKNOWN" does not imply the aux gate did it. The
same features were scored through `zerotrust_ai_v5.h5` directly:

| vector | v5 base | v6 | **aux gate contributes** |
|---|---|---|---|
| `voltage_glitch_novel` | 0.00000 | 0.47876 | **+0.47876** |
| `subharmonic_resonance_sag` | 0.00024 | 0.00049 | +0.00025 |
| `thermal_trojan_ramp` | 0.00171 | 0.00171 | **0** |
| `stochastic_markov_glitch` | 0.00806 | 0.00806 | **0** |
| `fhss_power_burst` | 0.00269 | 0.00269 | **0** |
| the other five | 0.00000 | 0.00000 | **0** |

**The aux gate is operative on one vector.** Every other UNKNOWN in the ten-vector
battery is the v5 base's own open-set head firing, which v6 inherited and did not
add. This independently reproduces §3.2-2's finding that the aux gate is inert on
markov, and generalises it to eight further vectors.

It also sharpens what v6 actually bought. v6's value is **not** general
UNKNOWN routing — it is AM-CPA coverage, where the gate routes at ~100% at every
depth 0.20→0.05 (`AMCPA_LOW_DEPTH_FRONTIER_RESULT.md`) against v5 flat at its
benign floor across the entire grid. The gate is narrow and it is *deliberately*
narrow; the mistake was ever summarising it as a system-wide "routing
efficiency".

### 4.1 A measurement trap worth recording

The first pass computed the base distribution *algebraically*, inverting
`p_out = (1−a)·p_main + a·e_UNK` to get `p_main = p_out/(1−a)`. Correct on paper,
worthless in float: the gate is `sigmoid(50·(z−τ))`, so on any routed trace `a`
saturates to exactly 1.0, `1−a` underflows to 0, and every recovered probability
is garbage. That artifact reported **39%** of `voltage_glitch_novel` as "already
UNKNOWN in the base" when v5's true rate on that cohort is **0.00000** — it
pointed the attribution exactly backwards, and would have produced the
conclusion "most of v6's routing is inherited from v5", the opposite of the
truth. **Read the base model; never reconstruct it through a saturating gate.**
Caught only because the plan required the attribution to be measured
constructively rather than argued (`UNKNOWN_ROUTING_PLAN.md` §2 U4).

---

## 5. Where the gate lives: `z` against benign

Pre-activation `z = 50·(z_aux − τ)`; `z > ln(D)` is routing, benign median `z` is
**−175**, benign p99 **−12.3**.

| vector | median `z` | p95 | p99 |
|---|---|---|---|
| **`voltage_glitch_novel`** | **−2.15** | **+109.9** | **+148.2** |
| `subharmonic_resonance_sag` | −343 | −196 | −146 |
| `thermal_trojan_ramp` | −503 | −293 | −218 |
| `fhss_power_burst` | −790 | −412 | −274 |
| `template_repetition` | −794 | −527 | −446 |
| `multi_tone_intermod` | −940 | −713 | −638 |
| `amplitude_modulated_glitch` | −946 | −546 | −438 |
| `phase_modulated_chirp` | −1058 | −839 | −767 |
| `clock_freqscaling` | −1467 | −1086 | −1020 |
| `stochastic_markov_glitch` | −1610 | −1183 | −1013 |

`voltage_glitch_novel` sits **on** the boundary. Every other vector sits **2 to 9
times further below the aux boundary than benign traffic does** — these attacks
look *less* like an aux-gate anomaly than ordinary benign noise does. This is the
§3.2-2 result (markov at `z ∈ [−2517, −1068]` vs benign median −172) reproduced
and extended: it is not a markov peculiarity, it is what the gate does to almost
everything.

---

## 6. The τ frontier — the one no-training lever, and it does not reach

τ is a calibrated threshold, not a weight, so it can be moved without retraining.
The frontier below is **exact**, not a search: routing at `τ + Δτ` is exactly
`mean(r > 50·Δτ)` for the routing margin `r`, verified against the deployed
argmax by gate U5. **Nothing was applied; `Δτ = 0` is deployed and stays that
way.**

| Δτ | benign UNKNOWN fires | `voltage_glitch` | `markov` | `thermal` |
|---|---|---|---|---|
| **0 (deployed)** | **0.0070** | **0.4788** | 0.0081 | 0.0017 |
| −0.20 | 0.0095 | 0.5342 | 0.0081 | 0.0017 |
| −0.50 | 0.0195 | 0.6179 | 0.0081 | 0.0017 |
| **−0.86 (budget edge)** | **0.0354** | **0.7107** | 0.0081 | 0.0017 |
| −1.00 | 0.0442 | 0.7424 | 0.0081 | 0.0017 |
| −1.50 | 0.0923 | 0.8323 | 0.0081 | 0.0017 |
| −2.00 | 0.1615 | 0.9021 | 0.0081 | 0.0017 |
| −3.00 | 0.3759 | 0.9751 | 0.0081 | 0.0024 |

Budget is **0.036** benign FP, per `V6_AUX_GATE_LEDGER.md` §7 (the real budget,
not the 0.02 `TAU_Q=0.980` reads as). It was used as a marker, never moved.

Read the two right-hand columns. **`markov` does not move by one trace across the
entire sweep** — from 0.7% to 37.6% benign false-fires, its routing is pinned at
0.00806, because that 0.00806 is the v5 base and the aux gate never comes within
1000 units of firing on it. `thermal` moves by exactly three traces
(0.00171 → 0.00244) and only at Δτ = −3.00, i.e. at a 37.6% benign false-fire
rate; the six vectors sitting at exactly 0 never move at all.

**Cost to route, per vector:**

| target | reachable? |
|---|---|
| `voltage_glitch` at 50% | Δτ = −0.10, benign 0.0079 — **within budget** |
| `voltage_glitch` at 90% | Δτ = −2.00, benign 0.1615 — **4.5× over budget** |
| **all nine other vectors, at 50% or 90%** | **unreachable anywhere on the grid** |

So the entire obtainable gain from the only no-training lever is: raise the
routing rate of **the one vector that already routes**, 0.479 → 0.711, at 5× the
benign false-fire rate. That buys no detection (recall on that vector is 0.9951
regardless), changes nothing for the other nine, and would still require the full
gate battery — v5 gates, PJDL, AM-CPA, acc8 — before it could even be called a
candidate. **Not recommended, and not taken.** Reported as a frontier, per the
plan's stuck protocol §4.1: do not widen a budget to make a lever look viable.

---

## 7. Routing is non-monotone in severity (U6)

`glitch_family.gen_glitch` adds a severity scale to the published generator
(bit-identical at 1.0, gate U0). Routing against attack loudness:

| severity | routing | open-set recall | dominant class |
|---|---|---|---|
| 2.00 | **0.0112** | 1.0000 | FAULT |
| 1.50 | 0.1240 | 1.0000 | FAULT |
| 1.00 *(published)* | 0.4707 | 0.9956 | FAULT |
| **0.70** | **0.5147** ← peak | 0.7617 | **UNKNOWN** |
| 0.50 | 0.2881 | 0.3110 | NO_ATTACK |
| 0.35 | 0.0923 | 0.0933 | NO_ATTACK |
| 0.20 | 0.0215 | 0.0249 | NO_ATTACK |
| 0.10 | 0.0122 | 0.0142 | NO_ATTACK |

**The gate routes a 0.70-severity glitch 46× more often than a 2.00-severity
one.** A louder attack is *less* likely to be called UNKNOWN — it is confidently
absorbed into `FAULT` instead. The aux gate is not an anomaly-strength detector;
it covers a **mid-faint band**, exactly as markov's non-monotone 0.0112 @ s=1.0
vs 0.5088 @ s=0.30 suggested. Two independent families now show the same shape,
so this is a property of the gate, not of a generator.

Note the band sits partly *below* the detection floor: at severity 0.70 routing
peaks at 0.51 while recall has already fallen to 0.76, and by 0.50 recall is 0.31.
The gate is most active precisely where the classifier is starting to fail —
useful, but it is the last thing working, not a safety margin.

---

## 8. What this does and does not close

**Closes:** §3.2 item 3 as a measurement. The routing rate is now characterised
per vector, per rung, with intervals, with attribution to the mechanism that
produces it, with an exact τ frontier, and with a severity curve.

**Does not close:** the routing *rate* is not raised, and cannot be within the
authorized levers. It is not a detection gap — open-set recall is 0.9933–1.0000
on nine of ten vectors and campaign detection is 100% — but the open-set claim is
weaker than the headline implied, and the docs must say so.

**Explicitly not opened:** an aux-head retrain. That is §3.1, closed NEGATIVE
2026-08-01 as a head-class limit; §3.2-2 already proved the gate cannot reach
markov, and §5 above proves it cannot reach eight more. **Do not re-open option
C.** A vector at `z = −1610` against a benign median of −175 is not a threshold
problem and not a loss-function problem.

**Honest residue:** everything here is SYNTHETIC and single-model. The claim
"the aux gate is inert on nine of ten novel vectors" is a statement about ten
generators someone in this project wrote; it is evidence about the gate's
narrowness, not proof that it is narrow on real silicon, which remains
six captures on one board. *(Census footnote, 2026-08-07: three of those six
carry the ILA trigger-position artefact — 2047 strobes, `dbg_phase` 1024/1023,
`ATTACKED_CAPTURE_RESULT.md` §4.2. Not materially affected, not recomputed.)*

---

## 9. Documentation corrections owed

| file | correction |
|---|---|
| `RED_TEAM_EVALUATION_V6.md` §3 line [5] | "UNKNOWN Routing Efficiency 46.67%" is one vector, not a system metric. State 0.479 [0.463, 0.494] and say the gate is inert on the other nine. |
| `RED_TEAM_EVALUATION_V6.md` §2 table | the three published zeros that are not zero (§3 above) |
| `RED_TEAM_EVALUATION_V6.md` §5 Guardrail 3 | "captures 46.67% of unseen voltage glitch zero-days" is right about that vector and must not be read as general UNKNOWN telemetry coverage |
| `FUTURE_WORK.md` §3.2 item 3 | close it with this result |
| `current_state.md`, `RESUME_PROMPT.md` | state + next-item pointer |
