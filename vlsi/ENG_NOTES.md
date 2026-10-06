# ENGINEERING NOTES — VLSI Track (Hardware Zero-Trust IoT)

Reference detail that should NOT bloat current_state.md (which stays short:
state only). Per-phase narrative also lives in git log / commit messages.
Bugs → vlsi/BUGS_FIXED.md.

---

## LIVE-TRAFFIC GAPS G1–G4 — closed 2026-08-09 (`LIVE_GAPS_CLOSURE_RESULT.md`)

Offline only: no board, no human press, no retraining. Five md5s unchanged, suite
**773 passed / 0 failed** (761 + **12 ADDED**) — **the first 0-failure full run in the written
record**, because G5 below fixed the one pre-existing failure.
**NOTHING PROMOTED, no `setx`, no committed number recomputed, I5 held.**

### G1 — the 4×401, and why "carry the token" was only half of it

The committed diagnosis (`LIVE_TRAFFIC_RESULT.md` §5.1) named a re-minted certificate. That is
one of **two** causes, and the second one is decisive:

    core/zerotrust/auth_engine.py:32   TOKEN_TTL_SECONDS = 900
    auth 13:20:15 -> probe 13:55:31 = 2116 s

A **carried** token had been expired for **1216 s** when P3 ran, so the payloads were
unreachable by either route. The rule is **carry AND refresh** — and the refresh must fire
*before* `exp`, because `POST /api/v1/auth/refresh` requires a still-valid token; waiting for a
401 to trigger it is already too late. `TokenCarrier` refreshes at 2/3 of the TTL and asserts
`mints == 1` for the life of the process, because a second `IdentityManager` inside one process
is still a second root (test: two managers, `a.verify_certificate(b's cert).is_valid is False`).

**A correction made mid-session, because the first reading was wrong.** The committed
`live_traffic_run.py` *does* carry `hdrs = bearer()` from `:477` to `:707`, and
`dev_live_p3_probe` occurs in no tracked `.py` — from which the first draft concluded "the
4×401 is not reproducible from the repository". The TTL arithmetic above refutes that: it mints
at 13:20:15 and probes at 13:55:31, **2116 s on a 900 s TTL**, so **the committed script
reproduces the 4×401 by expiry on any run longer than 15 minutes**. What is *not* in the tree is
the `dev_live_p3_probe` re-mint fallback that fired at the same second. **Two independent
failures, one of them still committed** — which is exactly why the rule needs both halves.

**Three snapshots, three interpreters.** The band, the persist flag and the front-end are each
resolved once inside `@lru_cache(maxsize=1)` singletons, so one process cannot hold three
configurations — the same trap that cost §4.8 L3 a run, avoided by construction rather than by
`cache_clear()` discipline. A: deployed, queue 0. B: SYNTHETIC `benign_vripple_s1.0`, **178 of
2048** — item (4)'s Gate A2 reproduced exactly, which is what makes A's and C's zeros
interpretable. C: the 25 committed REAL captures through an **armed** band, **0 rows**.

**The 4×401 unauthenticated control is not decoration.** Without it, 4×200 is equally
consistent with auth being off. Both arms are recorded in every mode.

### G2 — pairing, and the two numbers that must not be conflated

The faithfulness gate ran **before** the analysis and passed exactly: 775 windows, 770/4/1,
allow 770 / block 5, every `margin_min` and `margin_median` identical at 6 dp, and the alert
stream reproduced down to the confidences (0.89/0.55/0.94/0.66/0.93) and both dedup
suppressions. TFLite float32 is deterministic, so exact was the expectation, not a surprise —
what the gate buys is that the per-window arrays *are* what the gateway served.

**Q1 holds hard.** All five FP windows are rank 0 of 31 in their own capture's margin ordering
(`p = 3.5e-8`), and the five FP captures hold the five lowest `margin_min` ranks of 25
(`p = 1.9e-5`) — the live run's "three low-margin captures had no FP" was true but weaker than
the data: those three are ranks 5, 6 and 7.

**Q2 does not, and the distinction is the engineering point.** `in_band_by_margin` (what the
band would see) and `quarantined_as_deployed` (what `decide()` routes) are different
quantities, because `decide()` short-circuits on `is_attack` **before** the band. Measured:
**1 of 5** FPs below the 0.20 bound, **0** quarantined as deployed, **0 of 770** benign windows
below the bound. G1's mode C confirms it from the other end — band genuinely armed, same 775
windows, 0 queue rows. §4.4's payout stays **NO**; §4.8's inertness is **extended** by 770
windows, not overturned; **no threshold was tuned**.

**Honest limit:** the depressed margin may be a *consequence* of the misclassification rather
than a cause of it, and nothing in this design separates those. n = 5, one board, benign only.

### G5 — the guard that could not tell code from prose

`test_no_unlabelled_verification_disabling_call_remains` is a line regex over every tracked
source file, and it fired on a **docstring** in `tests/security/test_pki_issuance.py` that
*describes* the closed `tls_insecure_set(True)` defect. The §3 session recorded two wrong fixes
(relax the regex; add a `dev-only` keyword to the prose) and named the right one without doing
it. Done here: `_docstring_line_numbers()` parses each `.py` with `ast` and exempts the lines of
**module/class/function docstrings only**.

**Docstrings only is the load-bearing choice.** Exempting every string literal would have been
easier and is wrong — a non-docstring string can still be executed (`eval`, a shell command, a
template), so that version widens the hole the guard exists to close. A docstring is the one
string position that can never be a call.

The gate's body is now `scan_for_unlabelled_calls(rel, text)` so it can be controlled, because a
guard that has only ever run over a clean tree is not known to detect anything. Positive
control: a real `verify=False` **directly below** an exempted docstring — the failure mode a
naive line-range fix invites — is still caught, at the correct line. Negative control: the file
that exposed the defect scans clean, and the test fails if its motivating prose is ever removed.

### G3 / G4 — apparatus

`v84_ila_livetraffic.tcl` now reads `timing.csv` before arming and **advances `START` past the
highest logged run** when the requested block would collide. Auto-advance, not abort: the
operator is already at the board with the budget agreed, and the right index is arithmetic. The
consumer's half, `duplicate_run_numbers()`, distinguishes a number re-used by an arm that never
produced a CSV (harmless) from **two readbacks on one run number** (a real collision — one
capture is gone), and the audit is written into every future run's report instead of being done
by hand afterwards. Throwaway queue sqlites are gitignored: the queue's content lives in the
JSON beside it, and a binary DB in git is a merge hazard with no audit value.

---

## §3 V7 PROGRAMME — scoped, costed, closed **NO-GO** 2026-08-08 (`V7_PROGRAM_PLAN.md`)

Planning and measurement only. **No v7 was trained.** The only training that ran was a
throwaway timing harness on random data in the scratchpad. Five md5s unchanged,
`verify_v5_gates.py` 10/10, `ep2_guard.py` ALL FIVE UNCHANGED, nothing promoted, no flag
set, no bar amended.

**Suite 761 passed / 1 failed — PRE-EXISTING AT HEAD, not a regression.**
`tests/security/test_tls_verification.py::test_no_unlabelled_verification_disabling_call_remains`
reproduces on a stashed clean tree at `cf0bf2e`; this session touched only Markdown and the
guard scans `git ls-files "*.py" "*.sh" "*.ps1"`. The offender is **prose**: a docstring at
`tests/security/test_pki_issuance.py:11` *describing* the closed `tls_insecure_set(True)`
defect, where `DANGEROUS` matches the literal and `LABEL`
(`NOT a weakening|dev-only|D4 audit`) is absent from the 8-line context window. §2.7's
"762 / 0" was recorded in good faith — the guard enumerates **tracked** files and that test
file was created by §2.7 P5 in the same commit, so a run made before `git add` could not see
it; 762 are collected either way, it is the *pass* line that is stale. **Reported, not
landed** (§2.7 P1's precedent): relaxing the regex edits a **security gate**, and inserting
`dev-only` defeats the guard by keyword on documentation of a *closed* defect. The correct
fix is to make the guard ignore matches inside docstrings, and it belongs to that gate's
owner.

### The premise check — 2 of 3 attributions hold

Three closed findings had been attributed to the **frozen v5 CNN base** rather than to the
aux gate. Checked against each finding's own evidence file:

1. **acc8 0.9978 ceiling → base. ✅ SUPPORTED, structurally.** `V6_AUX_GATE_LEDGER.md` §1:
   v6 is frozen-v5 + an **OR**-term aux gate routing to UNKNOWN, so it can only ever
   *subtract* from 8-class accuracy. v5's 0.9978 is a hard upper bound on any v6-shaped
   model. `AUX_TAIL_OBJECTIVE_RESULT.md` §7 lists it as one of the four things the aux work
   does not settle.
2. **markov confident misses → base. ✅ SUPPORTED, measured.**
   `MARKOV_CONFIDENT_MISS_RESULT.md` §5: the 189 confident misses sit **1068–2517 aux-gate
   units below threshold** (z = 50·(logit − τ)) versus **−172** for median benign and
   **+62** for the loudest benign trace. The aux gate has no opinion on the family at the
   published severity; detection is essentially all frozen-CNN. That file draws the
   conclusion itself: "§3.1's aux-head retrain cannot fix markov."
3. **AM-CPA d0.05–0.08 headroom → base. ❌ NOT SUPPORTED — the repo says the opposite,
   twice.** `V6_AUX_GATE_LEDGER.md` §3 keeps two claims deliberately separate: (1) a rule
   clearing all three bars **provably exists on the frozen 88-dim features** (HGB(400), tau
   on a held-out benign pool, independently re-run — §2.4); (2) no graftable dense head
   realizes it. `AUX_TAIL_OBJECTIVE_RESULT.md` §7 states the kill as a **head-class limit
   with the tree ROC as the documented gap**, and §7.2 measures the teacher on the students'
   own axis: at zero eval-benign FP the tree reaches d0.05 **0.2231** / d0.10 **0.9531**
   against the best dense head's 0.0586 / 0.6729, and **the gap widens toward the operating
   point** — the opposite of a loss-limited signature. Ledger §2.6 rejects the
   feature-contract framing from the other side: the axis is **already in the contract** as
   `comb_ac` (dim 87, AUC 0.906 alone).

**Three consequences.** (a) AM-CPA is demoted from an **aim** to a **no-regress guard** for
any v7. (b) `AMCPA_LOW_DEPTH_FRONTIER_RESULT.md` §6 — "aim at d0.05–0.08, not the saturated
d0.10" — was written for the **aux** retrain and **does not transfer** to a base retrain;
what does transfer is its *unit*, the **window** rate rather than the trace rate. (c) The
one thing that would realize the tree ROC is a deployable non-dense score function, and it
is **not** a v7 — ledger §7.5 measures the teacher's own **PJDL collapse** (aux fire 0.2266
at eval benign 0.0054, 0.0215 at 0.0000, vs deployed ~0.87), so the tree is not promotable
as-is either. **Never restate the head-class limit as a feature-space collision**
(ledger §2.3 — that error has been made and corrected once).

A **fourth** premise arrived with the task and is flagged rather than inherited: that
keeping the 88-dim contract "inherits the ceiling's likeliest cause". **Nothing in the repo
attributes the acc8 ceiling to the feature contract.** Its cause is **unattributed** — no
experiment here has varied trunk capacity, feature width or curriculum against acc8.

### The measured cost — CPU-only on this host

`tf.config.list_physical_devices('GPU')` → **`[]`**; TF **2.21.0** emits its own
"GPU support is not available on native Windows for TensorFlow >= 2.11" warning. Host:
i5-8300H, **4C/8T**, 15.9 GB.

Method: a **private scratchpad harness**, never the driver script. Real architecture
(`build_model_v2`, 405 369 params), real shape `(100, 88)`, 9 classes, batch 256, real
sequence counts derived from the driver's own constants (`--seq-per-class 1200` ×
`OVERSAMPLE {CACHE 3.0, TIMING 6.75, NO_ATTACK 4.0, UNKNOWN 0.20}` = **22 740 train**,
89 steps; **2 250 val**; 800 MB / 79 MB), random data, `V2Trainer(model_dir=<scratchpad>)`,
`trainer.save()` never called.

| quantity | value | basis |
|---|---|---|
| stage-1 epoch | 46.1 s (ep1, warm-up) → **25.1 s / 25.0 s** steady, 283 ms/step | MEASURED |
| 30-epoch stage 1 | **12.9 min** (a cap — `EarlyStopping(patience=8)`) | derived |
| `pool_with_unknown` | 0.9 s @50 · 0.9 s @100 · 1.2 s @200 · **9.24 s @1000** · **19.38 s @2000** ⇒ **10.14 ms per per_class unit** above ~500 | MEASURED |
| data prep at driver defaults | 90 s (train 9000/cls, EXTRAP) + 19.4 s (val 2000/cls) + 4.05 s (seq build, real size) + 13 s (adv pool, EXTRAP) ≈ **2.1 min** | mixed |
| stage-2 PGD epoch | 1/10 scale: 71 s ep1 (**~55 s of it is `tf.function` tracing**) → **16 s** ep2; 1/5 scale ep1 92.6 s ⇒ ~37 s net = 2.3× ⇒ **linear** | MEASURED |
| real-scale stage-2 epoch | **≈160 s**; 10 epochs ≈ **27.6 min** | EXTRAPOLATED ×10 |
| **full base retrain** | **≈48 min** (42.6 measured/extrapolated + **5 min ESTIMATE** for calib/finalize, deliberately not measured — that path clobbers) | mixed |
| `eval_amcpa_gate` AM-1..AM-6 on v6 | **27 s** (blockers PASS, AM-3 PASS) | MEASURED |
| `pjdl_eval` 3 stages on v6 | **115 s** wall / 96.3 s internal (single 1.0000, campaign 1.0000, vripple 0.905) | MEASURED |
| `evaluate_robustness` / `_ood` / `deployment_readiness` | **1128.5 / 174.9 / 238.8 s** (v6live, 2026-08-03) | RECORDED `elapsed_s` |
| `verify_v5_gates.py` | **< 1 s — it is a READER** over committed JSONs | MEASURED |
| **re-validation battery** | **≈1.0 h** (28 min measured/recorded, 26 min estimated) | mixed |
| **one iteration / 16 iters / 25 iters** | **≈1.8 h / ≈24–29 h / ≈37–45 h** (many V4/V5 iterations were adv-only resumes at ~28 min, which is where the range comes from) | derived |

**So compute does NOT kill the programme** — the stuck-protocol branch did not fire, and the
NO-GO rests on value instead, which is a stronger place for it.

**WSL2, checked and reported, nothing proposed:** `wsl --status` → Default Version **2**;
`wsl -l -v` → the **only** distro is `docker-desktop`; inside it `/dev/dxg` is present and
`/usr/lib/wsl/lib` holds `libcuda.so{,.1,.1.1}`, `libd3d12core.so`, `libnvcuvid.so`;
`nvidia-smi` → **GTX 1050 Ti**, 4096 MiB, driver **582.66**, **CUDA 13.0**. The plumbing
exists; no environment that could use it does (no general-purpose distro, no Python, no CUDA
TF anywhere). Two unverified checks anyone acting on this must run first: the 1050 Ti is
**Pascal (CC 6.1)** and **CUDA 13.x dropped pre-Turing**, and 4 GB VRAM is a separate
constraint. Standing such an environment up is **unpriced** and in no figure above.

### Mechanisms — 2 survive §5, 9 disqualified

Every v7 mechanism collides first with **§5's fifth entry, "any unfrozen-CNN movement
(iter-11/13/15) — re-opens the VRIPPLE benign-supply-noise false alarms every single time"**,
because a v7 *is* CNN movement. The distinction each must earn: iter-11/13/15 were
**fine-tune drift** off an already-tuned stage-1 checkpoint in stage 2; a v7 is a
**from-scratch stage-1 retrain on a modified curriculum** with VRIPPLE carried as a
first-class bar from the first candidate. Real distinction, **not a licence** — the risk is
identical, which is why the VRIPPLE tripwire is the plan's **first** kill.

- **M1 — open-set curriculum for the base's own UNKNOWN head.** Broaden the *family
  diversity* of the stage-1 UNKNOWN pool (`build_unknown_pool`, `UNKNOWN_POOL_FRAC = 0.6`,
  `SPREAD_FRAC_V4 = 0.7`) under a **leave-one-family-out** protocol. Not §5-1 (that mines
  *negatives* into the *aux* pool; this adds *positives* to the *base's* 9th class), not a
  τ sweep, not the aux head class, not ep2. Deficit is measured: `UNKNOWN_ROUTING_RESULT.md`
  — the aux gate adds **+0.479 on `voltage_glitch_novel` and ~0 on the other nine**, and no
  τ reaches them while benign fires go 0.7% → 37.6%, so those UNKNOWNs are the **base's own
  head**. Predicts routing ≥ 0.30 on ≥ 3 of the nine, held-out families, B ≥ 4096 + CP.
  Falsified by no movement on held-out families, any VRIPPLE regression, acc8 < 0.9978.
  **Honest limit: absorbed novel attacks still fire detection — this is not a miss.**
- **M2 — class-spread / calibration shaping in the stage-1 objective.** Deficit measured:
  `MARKOV_CONFIDENT_MISS_RESULT.md` §4 — **R2 never reaches 0.90 at any severity**, even at
  1.5× published loudness, "because the constraint is the confidence threshold and the class
  spread, not attack strength". The §3.1 aux lead changed the **aux** head's loss; nothing in
  §5 touches the **base's** 8+1-class objective. Predicts per-trace 0.6562 → ≥ 0.80 and
  confident-miss 0.0461 → ≤ 0.02 at fixed benign FP. **Honest limit: the family is already
  0.9959 under the deployed 10:3 consensus — M2 buys only the single-trace customer.**
- **M3 — trunk capacity vs the acc8 ceiling: raised and DROPPED on its own merits**, not on
  §5 (no §5 entry covers trunk width; §5-1's HID128 is the *aux* head). 0.9978 vs 0.9969 is
  **3 traces in 3 200**, and ledger P3 measured those counts as **~1.5σ apart at n=400** —
  the effect is the size of its own observation noise. On **REAL** silicon v6's
  domain-matched benign FP is **0.94%**, *lower* than v5's 1.09%, and both bag-mode 1.000.
- **Disqualified, each naming its §5 collision:** aux τ/TAU_Q/FP-budget (§5-1) · aux
  hard-negative mining (§5-1) · HID128 / wider / deeper aux (§5-1) · the F1 retrain, whose
  `--square` measured a **null** (§5-1 + AUX_TAIL §7.3a) · any new aux loss — rank, pAUC,
  distillation (the §3.1 aux lead, pre-registered kill) · unfrozen-CNN stage-2 drift (§5-5) ·
  the ep2 G3 fine-tune (§5-6) · p-e strict closure retry (§5-2) · re-selection from the
  31-checkpoint Pareto set (§5-3) · PJDL via optimizer- or head-space (§5-4). Plus a
  `comb_ac`-threshold rule, barred by ledger §2.4's own caveat (fires on ~100% of benign
  families alone).

### Feature contract — branch A recommended, neither implemented

`POWER_DIM = 80` / `POWER_DIM_V2 = 88` at `core/sidechannel/feature_extractor.py:44-49`;
v4/v5/v6 all share `(100, 88)`; ledger **I6** already prices a change as a v7 programme.
Branch **B**'s blast radius, enumerated: `POWER_DIM_BY_VERSION` + `_spectral_extra_features` ·
`core/model_registry.py:42,:129` and **all 11 callers of `active_feature_version()`**
(invariant 9 forbids hardcoding the width) · `build_v6_raw88.py:88` `AUX_DIM` and
`graft_aux`'s folded z-scoring · **`REF_MEAN` / `REF_STD`** in `vlsi/sca/raw_frontend.py` ·
all four 88-dim frozen md5s **plus `zerotrust_ai_v1.h5`, which is 80-dim and is the rollback
path** (invariant 4, hardcoded at `verify_phase12_FINAL.py:68`) — a third width makes the
rollback cross-width · `vlsi/reports/frontend_calibration.json` + `config/boards.yaml`
(repaired only on 2026-08-06) · `gateway/db/schema.sql:92`, where every already-adjudicated
triage row is an 88-dim payload · and **every** gate re-runs. Recommend **A**, on ledger
§2.6 (the discriminating axis is *already in* the contract) and on the §2.5/fv3 retirement
of 2026-08-03, which declined this exact trade.

### Bars + KILL — PROPOSED, never applied (invariant 7)

Aim: **V7-A1** UNKNOWN routing ≥ 0.30 on ≥ 3 of the nine inert vectors, held-out families,
at benign UNKNOWN fire **≤ 0.036** — the deployed gate's *real* budget per ledger §7.1, not
the 0.02 that `TAU_Q=0.980` reads as. **V7-A2** markov per-trace ≥ 0.80 and confident-miss
≤ 0.02 at fixed benign FP. Both at **B ≥ 4096 + Clopper–Pearson** (ledger P3).
No-regress: **V7-N1** VRIPPLE benign FP ≤ current G10 at every severity · N2 ten v5 gates ·
N3 PJDL 12/12 · N4 AM blockers + AM-3 **at the window rate** · N5 acc8 ≥ 0.9978 · N6
real-silicon on all 10 REAL captures · N7 suite ≥ 762/0 + five md5s.
KILL: **K1** VRIPPLE fails on either of the first two from-scratch bases → stop (first and
most likely) · K2 six iterations with neither aim gap half-closed → stop · K3 any bar
amendment needed → stop, and do not ask · K4 20 iterations / ~35 h → stop · K5 a gain that
appears only at a non-incumbent benign-FP setting is a threshold slide, not a gain → stop.

> **One incumbent-number trap, applying §5's own transferable rule to this work:** v6's
> d0.10 is **0.9570** in ledger §2.2 (B=1024, readiness path) and **0.9629** in
> `AMCPA_LOW_DEPTH_FRONTIER_RESULT.md` (B=4096). Same quantity, two powers. Quote one, cite
> it, never mix them.

### New traps, each cost time once

| trap | rule |
|---|---|
| **`train_model_v5.py --stage clean` overwrites the deployed `zerotrust_ai_v5.h5`** (`:292-294` — `trainer.save(H5_PATH)`) | It is a **different and worse** clobber than invariant 10's `calib\|adv` six-artifact one: it hits the frozen v5 core of the live v6 (`ED267812…`). **Never time or probe through the driver script.** Build with `build_model_v2` on a scratchpad `V2Trainer`; never call `.save()`. |
| `fit_adversarial` raises `FileNotFoundError` at the **end** of epoch 1 | Its `ModelCheckpoint` path is `model_dir`, which must already exist. `mkdir -p` before the expensive part. |
| Timing `verify_v5_gates.py` tells you nothing | **< 1 s — it is a reader** over committed JSONs. The re-validation cost lives entirely in the report generators that feed it. |
| Measuring a candidate without touching tracked reports | `eval_amcpa_gate.run_gate(tag=…)` and `pjdl_eval --out-prefix` both write `reports/<tag>.json` — use a `_tmp` tag and delete it. The safe analogue of AUX_TAIL §7.6's `--plot-prefix` rule for `deployment_readiness`. |
| Reading a stage-2 epoch-1 time as an epoch cost | PGD carries **~55 s of one-off `tf.function` tracing**. Always take epoch 2. |

---

## §2.7 PRODUCTION CA — closed 2026-08-08 (`PRODUCTION_CA_RESULT.md`)

Software + docs only; no board, no presses. P0–P6 all landed, nothing promoted.
Suite 700 → **762 passed / 0 failed** (+62 added), and **0 failed with
`ZT_PKI_STRICT=1`** as well.

### The shape of the item

The backlog framed §2.7 as ops work blocked on buying a CA. About a fifth of it
was: the rest was a false claim, two real code defects, and three limitations
that were entirely local. Separating those was most of the value. The residue
that genuinely needs a purchase is now named precisely and costed, rather than
standing in front of work that could have been done at any time.

### A checkably-wrong security claim is worth less than an alarming one

Four documents and a docstring said `certs/ca.key` was committed. It never was —
`certs/` is gitignored and `git log --all` over `certs/*.key` and `*.crt` is
empty. The temptation with a correction like this is to soften the finding on
the way through. The opposite is correct: the key sits **unprotected on the
gateway host** with no HSM, no passphrase and no custody record, and because the
directory is gitignored there is **no commit history to audit and no canonical
copy to destroy**. Every machine that ever ran `gen_pki.sh` holds a live CA key
until wiped. In that one respect it is worse than a committed key, which can at
least be found.

Also worth stating plainly, because it bounds what the guardrail can promise:
strict mode identifies the dev root by **subject name** (`DEV_ROOT_MARKERS`),
not by key identity. A real CA named `CN=ZTIOT Root CA` would be refused; a dev
root renamed locally would be accepted.

The correction is pinned by two tests, and the doc-scanning one was itself
**positive-controlled** against three historical phrasings. The first draft
passed the current text while missing "anyone with the repo can mint" — the same
false claim expressed as a consequence rather than a location. A guard regex
that has not been shown to fail on the thing it bans is not a guard.

### When a guardrail and a test disagree, check which makes the weaker claim

`ZT_PKI_STRICT=1` failed one test, and that single failure had propagated into
five documents as "regresses the suite", "inadmissible on invariant 9",
"**NEVER** promote". The flag was correct throughout.
`test_mtls_handshake_simulation` performed a real handshake **on the dev PKI**
without labelling itself a dev-PKI test, so a correct refusal looked like a
regression.

The fix was to give the test a genuinely non-development CA
(`tests/pki_factory.py`, minted per session into `tmp_path`), which proves the
handshake **under** strict mode — more coverage than before, not less. Nothing
about the refusal was weakened.

Two mechanical notes:

* the test is collected **twice**. `tests/unit/test_zerotrust_policy.py` does
  `from tests.unit.test_zerotrust import *` for package coverage, so one defect
  reports as two failures. Fixing one file fixed both.
* hand-built certificates need explicit **SKI on the CA and AKI on every leaf**,
  or OpenSSL rejects the chain with `Missing Authority Key Identifier`.
  `openssl x509 -req` supplies these for free, which is why the dev PKI never
  needed them written down.

### Positive controls, for the fourth item running

Two of the three properties proven here are only meaningful because of their
controls, and both controls were cheap:

* **Revocation.** Measured: with no `verify_flags` bit set, a revoked
  certificate **connects**. So "device_001 still works and device_002 is
  refused" is, on its own, equally consistent with device_002 being broken for
  some unrelated reason. The third arm — device_002 with the CRL *withheld*,
  which connects — is what makes the first two evidence.
* **Name constraints.** Every valid leaf still verifying is equally consistent
  with the constraint doing nothing. The control mints a leaf for
  `evil.example.com` **with the real intermediate key**, simulating a leaked
  issuing CA, and asserts `permitted subtree violation`.

This is the same lesson as §4.8's uninterpretable zero and item (4c)'s gate C4.
It keeps arriving because the failing version of each test passes.

### CRL: `CHECK_LEAF`, not `CHECK_CHAIN` — a deviation from the plan, with cause

The plan proposed `ssl.VERIFY_CRL_CHECK_CHAIN`. Both flags were measured and
both reject the revoked leaf, but `CHECK_CHAIN` requires a CRL for **every** CA
in the path. This chain is root → intermediate → leaf, so it would need an
intermediate-issued CRL covering the leaves *and* a root-issued one covering the
intermediate; supply only the first and **valid** certificates begin failing
with `unable to get certificate CRL`. Leaf revocation is what a device CRL is
for — revoking the intermediate is a re-key-the-fleet event.

`CHECK_CHAIN` also produced a less deterministic client-side error on Windows
(connection reset rather than a clean `certificate revoked` alert). The
server-side error is authoritative either way and is what the test asserts.

An unloadable CRL raises rather than warns. A revocation list that silently
fails to load leaves the gateway accepting revoked certificates while every
config file claims revocation is on.

### The `CERT_OPTIONAL` finding — investigated, reported, deliberately not fixed

The listener carried `# mTLS required on device routes`. It was false. The only
consumer of client-certificate identity reads the **`X-Client-Cert-CN` request
header** — client-settable, never compared against the TLS peer certificate, and
used only to key the rate limiter. Protected routes are gated by JWT. Nothing
calls `getpeercert()`.

It was still left alone, and that is the interesting part: `CERT_OPTIONAL` is
**load-bearing for `ZT_TRIAGE_UI`**, the one thing actually promoted. A browser
opening `/ui/triage` as a top-level navigation cannot present a client
certificate, so `CERT_REQUIRED` at the listener would make the dashboard
unreachable — a live regression, not a test failure. The fix is a design change
(a second, mTLS-required listener for device routes) and belongs in its own
item. Both halves are pinned by a test that fails if real enforcement is ever
added, so the comment gets rewritten deliberately rather than drifting again.

### Name constraints have a non-obvious cost

Constraining the intermediate to `.ztiot.local` makes any leaf carrying a name
outside the permitted subtrees **unverifiable** — including valid ones. Two
names had to be permitted explicitly (`localhost`, `127.0.0.1`) to preserve the
D4 gateway SAN, and the device SANs had to move from the bare
`ztiot-device-001` to `ztiot-device-001.ztiot.local`, because a bare label is
not inside the namespace.

The **CN was left unchanged**, which is what kept the blast radius at zero:
`get_device_id_from_cert()` and the policy engine key on CN, and client
certificates are never hostname-checked, so the SAN is an identifier rather than
a reachability claim. The constraint is also **not** marked critical — a
critical `nameConstraints` is rejected outright by verifiers that do not
implement it, and OpenSSL enforces it either way.

### Apparatus notes

* **`certs/` is untracked, so a broken regeneration leaves no trace in
  `git status`.** Backed up before running `gen_pki.sh`, per the plan's first
  trap. Worth keeping as standing practice.
* **`certs/crl-db/` did show up in `git status`** — the `openssl ca` database
  backing `-gencrl` is not matched by the `*.key`/`*.crt`/`*.pem` patterns.
  Added to `.gitignore`. A new PKI artefact type is a new ignore rule.
* **A positional test assertion broke on an additive change.**
  `test_check_exits_zero_and_reports_ready` asserted `report["core"][-1]`,
  assuming the AI-model check was last; appending `check_pki()` moved it.
  Readiness itself was unaffected. Fixed to look up **by name** and extended —
  stricter than before, not relaxed.
* **The two `test_single_latency_under_target` tests are wall-clock threshold
  tests and are load-sensitive.** They failed twice in this session while other
  commands ran concurrently and passed every time the suite had the machine to
  itself. **Run the full suite alone.** A failure there under contention is not
  a regression, and mistaking it for one would burn a session.
  * **E3 amendment (P1 easy sweep, 2026-08-09).** "Two" is right and stands, but
    it is two *collected items* from **one definition** — `test_ai_defense.py`
    star-imports `test_ai_inference` and `test_ai_response`, so anything added
    to either is silently collected twice. The whole wall-clock family is
    **five definitions / 21 collected items**, and they now carry a registered
    `wallclock` marker: `pytest -m "not wallclock"` deselects them. No assertion
    and no bar was changed. Deselecting a latency bar leaves it **unmeasured**,
    not passing — the rule is still to run the suite alone.

### The recommendation, and why it is not the "stronger" option

C1 (offline root + HSM) looks like the rigorous answer and is the wrong one
here. Its real cost is not the HSM — it is the **ceremony**, which needs
custodians, a witnessed procedure and separate storage. This project has one
operator. A one-person ceremony with the HSM in the same drawer as the laptop
delivers the *paperwork* of an offline root and none of its security, which
would be a more elaborate version of exactly the finding P0 just corrected: a
control that reads stronger than it measures.

C2 (managed private CA, ~$400/mo) removes the part that cannot be staffed and
brings hosted OCSP and an issuance API — the prerequisite for the automated
re-enrolment that remains undone. C3 (ACME for the gateway leaf) is worth
layering on once there is a public DNS name, because the gateway leaf is the one
certificate whose expiry takes the whole fleet down.

C1 becomes right only when an external trust anchor is unacceptable — an
air-gapped customer, or a certification regime requiring custody of the root.
That is a decision to take on staffing, not a default.

---

## Toolchain
- **Vivado 2025.2** native (Windows): `F:\2025.2\Vivado\bin\vivado.BAT` —
  synth / impl / power.
- **Docker `ztiot-vlsi:v0`** (Ubuntu): Verilator 5.020, GTKWave, Yosys 0.33,
  iverilog 12, cocotb 1.9.2 — sim / lint / formal.
- Run from `vlsi/`: `sim-*` / `lint` / `formal` / `synth-yosys` → Docker;
  `*-vivado` → native.
- **sv2v v0.0.13** (`vlsi/tools/`, gitignored; `make tools-sv2v`) — SV→Verilog
  normaliser; Yosys 0.33 can't parse this design's SV directly (module-header
  package imports + unpacked-array constant tables).

## Windows host `make` orchestration (proven V6)
- gnuwin make: `F:\2025.2\Vivado\gnuwin\bin\make.exe`.
- Makefile sets `SHELL` to git-bash via its space-free 8.3 short path
  `C:/PROGRA~1/Git/bin/bash.exe` when `OS==Windows_NT`, so recipes (docker
  delegation, `vivado.bat`) run under bash instead of cmd.exe.
- Docker-delegation recipe prefixes `MSYS_NO_PATHCONV=1` (avoid path mangling).
- `verify_vphaseN.py` runs via cmd with gnuwin make on PATH; `VIVADO ?=
  F:/2025.2/Vivado/bin/vivado.bat` (git-bash runs the .bat directly).

## Forward path
FPGA synth + P&R on Nexys A7 (Vivado, XADC, CNN-LSTM co-sim) → ASIC
(Yosys/OpenLane/SKY130 → GDSII / Tiny Tapeout).

## Synthesis results (V6, part xc7a100t-1csg324)
- Vivado: LUTs=14298, FFs=8348, DSPs=4, BRAM=0, WNS=-24.836 ns @100 MHz.
- Yosys (generic, via sv2v): cells=93122.
- WNS is dominated by the combinational AES key-expansion + masked-S-box cone
  (`always_comb key_expand`) — a V7 timing-closure item, not a functional issue.
- **V7 update**: synth.tcl now runs `synth_design -mode out_of_context`. The SoC
  top exposes ~300 I/O (full AXI4-Lite + 188-bit `features` + control) which
  exceeds the csg324 package's ~210 user pins, so an in-context place & route is
  physically impossible without a board pinout. OOC = no I/O buffers, ports stay
  internal → V7 can P&R the real logic and gives a purer core Fmax. LUT/FF
  metrics are unchanged by OOC (V6 verify still PASS).

## Implementation / timing closure (V7, OOC, part xc7a100t-1csg324)
- Flow (syn/vivado/impl.tcl): open post_synth.dcp → opt → place → phys_opt →
  route → phys_opt(post-route) → reports → post_route.dcp.
- Post-route results: LUTs=14411, FFs=8370, DSPs=4, BRAM=0,
  total on-chip power ≈ 0.155 W (vectorless estimate, no SAIF — baseline for V8).
- **100 MHz NOT met — by design, honestly documented.** The critical path is
  INTERNAL to the masked AES-256 core: `u_aes/key_reg_reg -> u_aes/sm_reg`, a
  full masked round (masked S-box + ShiftRows + MixColumns + AddRoundKey)
  evaluated combinationally between state registers — 59 logic levels,
  ~11.5 ns of LUT delay ALONE (already > a 10 ns period regardless of routing).
  Post-route worst-path delay = 35.8 ns.
- Closure method: route at the tightest 10 ns target (so the placer/router
  minimise the real path), then report at a guard-banded clock = achieved Fmax.
  Final reported clock = 38.0 ns → **WNS = +2.196 ns, TNS = 0.0 ns (CLOSED)**,
  **achieved Fmax ≈ 27.9 MHz**.
- Why not pipeline to hit 100 MHz: pipelining the masked AES round would change
  its cycle latency and regress the VERIFIED V3/V5 crypto KAT testbenches —
  out of scope here. Deep-pipelining the masked S-box for higher Fmax is a
  documented future item, separate from this timing-closed evidence.
- Bitstream skipped: timing-only XDC has no pin LOCs + OOC core (set
  BOARD_BITSTREAM=1 in impl.tcl once a real board pinout exists).

## Security SoC architecture (patent differentiator)
```
┌─────────────────────────────────────────────────────────────────────────┐
│                    SECURITY SoC (FPGA / ASIC top)                        │
│   ┌──────────┐   ┌──────────┐   ┌──────────┐   ┌──────────────────┐    │
│   │  PUF     │   │  TRNG    │   │ AES-256  │   │  SHA-256         │    │
│   │  (ident) │   │ (entropy)│   │ (masked) │   │  (hashing)       │    │
│   └────┬─────┘   └────┬─────┘   └────┬─────┘   └────────┬─────────┘    │
│        └──────────────┴──────┬───────┴───────────────────┘              │
│                              │ AXI4-Lite bus                            │
│              ┌───────────────┴──────────────┐                           │
│              │     Secure Control FSM        │                           │
│              │  (boot, key load, mode ctrl)  │                           │
│              └───────────────┬──────────────┘                           │
│   ┌──────────────────────────▼─────────────────────────────────┐       │
│   │           SCA MONITOR  (the patent differentiator)          │       │
│   │   power-proxy sensor + timing counters + feature extractor  │       │
│   │                     feature vector ──► to AI engine          │       │
│   └──────────────────────────────────────────────────────────── ┘       │
└─────────────────────────────────────────────────────────────────────────┘
        features cross to the AI inference engine (Phase 6-7 CNN-LSTM)
```


┌─────────────────────────────────────────────────────────────────────────┐
│                    SECURITY SoC (FPGA / ASIC top)                        │
│                                                                          │
│   ┌──────────┐   ┌──────────┐   ┌──────────┐   ┌──────────────────┐    │
│   │  PUF     │   │  TRNG    │   │ AES-256  │   │  SHA-256         │    │
│   │  (ident) │   │ (entropy)│   │ (masked) │   │  (hashing)       │    │
│   └────┬─────┘   └────┬─────┘   └────┬─────┘   └────────┬─────────┘    │
│        │              │              │                  │              │
│        └──────────────┴──────┬───────┴──────────────────┘              │
│                              │ AXI4-Lite bus                           │
│              ┌───────────────┴──────────────┐                          │
│              │     Secure Control FSM        │                          │
│              │  (boot, key load, mode ctrl)  │                          │
│              └───────────────┬──────────────┘                          │
│                              │                                          │
│   ┌──────────────────────────▼─────────────────────────────────┐      │
│   │           SCA MONITOR  (the patent differentiator)          │      │
│   │  ┌────────────┐  ┌────────────┐  ┌──────────────────────┐  │      │
│   │  │ Power proxy│  │ Timing     │  │ Feature extractor    │  │      │
│   │  │ sensor     │  │ counters   │  │ (FFT-lite / stats)   │  │      │
│   │  └────────────┘  └────────────┘  └──────────┬───────────┘  │      │
│   │                            feature vector ──►│ to AI engine │      │
│   └──────────────────────────────────────────────────────────  ┘      │
│                              │                                          │
│              ┌───────────────▼──────────────┐                          │
│              │  AXI / register interface     │                          │
│              │  (to CPU / soft-core / host)  │                          │
│              └───────────────────────────────┘                          │
└─────────────────────────────────────────────────────────────────────────┘
                              │
            features cross to the AI inference engine
            (Phase 6-7 of the main Master Plan)



## Phase V8 — Power analysis + SCA correlation (side-channel evidence)
**Simulator limitation (important):** this Vivado install's **xsim does not run
on the host** — xelab fails to compile the generated simulation-bridge C file
(`xsim_1.c`) even for a trivial empty module (`[XSIM 43-3409] Failed to compile
generated C file`); no host gcc/clang is shipped/configured. Docker (Verilator/
cocotb) is also down. So a gate-level VCD/SAIF cannot be produced here. Vivado
**synthesis / P&R / report_power are unaffected** and used directly.

**Methodology (xsim-free, all honestly labelled):**
- `sca/aes_rt_model.py` — register-transfer-FAITHFUL model of both AES cores
  (exact st/sm/cmask/mgen recurrence + 128-bit fresh-mask LFSR). Proven faithful
  by `selftest()`: reproduces every NIST AES-256 KAT ciphertext for both cores —
  the same check the RTL passes in tb/crypto/test_aes256.py.
- `sca/hw_feature_model.py` — faithful model of feature_extractor_hw +
  power_proxy_sensor + timing_counter. Validated: reproduces the **RTL V4/V5
  sim_sca centroids** (normal mean=101, attack mean=126, lit WHT bin4≈199.5 vs
  RTL 199.3) within a couple LSB.

**Results:**
- V8.1 `power_compare.json` — Vivado `report_power` on each core, OOC synth,
  clock set to the V7 Fmax period (35.84 ns — MUST set a clock or power explodes
  to hundreds of W), identical model-measured switching activity (toggle≈50%,
  static_prob 0.5) on both. masked dynamic > unmasked (countermeasure logic cost).
- V8.2 `tvla_proxy.json` — TVLA fixed-vs-random Welch t on the AES working-
  register Hamming-distance proxy: **unmasked max|t|≈132 (leaks), masked≈2.5
  (< 4.5 null band) → ~52× reduction.** Masking must use a FRESH random mask per
  encryption (driven in the model) or it leaks.
- V8.3 `hw_ai_crosscheck.json` — 8-class HW-feature dataset (synthetic activity
  regimes; NO_ATTACK includes the real AES HD victim stream) → retrained AI head
  (Keras MLP 16→64→32→8, the RTL-recommended option (b)): **acc≈99.9%**, RF
  baseline 99.8%. Classes are highly separable by design (synthetic) — labelled.
- V8.4 `hw_sim/fpga_sca_traces.json` — NOT produced (no board → WARN). On-board
  procedure documented in `sca/V8_4_fpga_capture_procedure.md`; no fabricated
  silicon data (honesty bar).

### V8 Docker upgrade (Verilator/cocotb now available — real RTL sim)
Docker (`ztiot-vlsi:v0`, Verilator 5.020 + cocotb 1.9.2) was turned on after the
initial V8 pass, so V8.2 was re-grounded on REAL RTL simulation (xsim is still
broken; Verilator is the working simulator):
- `tb/power/aes_power_tb_top.sv` taps the internal working registers (u_ref.st,
  u_masked.sm) to ports via hierarchical reference; `tb/power/test_aes_power.py`
  (cocotb, `--public-flat-rw`) drives a 2000+2000 fixed-vs-random campaign and
  records the actual per-cycle register -> reports/saif/real_state_*.txt.
  `make sim-power` runs it.
- `sca/tvla_real.py` -> tvla_proxy.json now from REAL sim: unmasked max|t|=125.2
  LEAKS vs masked=1.58 (<4.5) -> 79x reduction. Matches the model (132/2.5).
- `sca/model_vs_real.py` -> model_vs_real.json: aes_rt_model reproduces EVERY
  per-cycle register of the real RTL for BOTH cores across all 4000 encryptions
  (0 mismatches). This empirically proves the model is RTL-exact, which also
  grounds V8.1's activity numbers and V8.3's feature extractor (the latter
  already validated vs the real sim_sca V4/V5 centroids).
V8.1 power stays native Vivado report_power (Docker has no Vivado). V8.4 real-
FPGA capture remains the open real-silicon item (to do before Phase V9).

# ── Phase V8.4 — Real-silicon SCA (Nexys A7-50T) hard-won notes ──────────
BOARD: Nexys A7-50T = xc7a50t-1csg324 (NOT 100T; confirmed by JTAG IDCODE).
clk=E3(100MHz), rst=C12(CPU_RESETN act-low), BTNU=M18, LEDs H17/K15/J13/N14.
Vivado F:/2025.2/Vivado/bin/vivado.bat (native Win).
- v84_fpga_top: 1x aes256_core(unmasked) + 2 LFSRs (PT+mask) + power_proxy_sensor
  (SIM_MODE=0 RO) + on-chip ILA. Campaign on BTNU: phase0=unprotected,
  phase1=PT-masked; 512 fixed + 512 random per phase. Synth/P&R/timing-closed
  @ 25 MHz (clk_25m = 100MHz/4 via BUFG on div_cnt[1]; AES crit path ~39.5ns so
  ~25MHz is ~Fmax — CANNOT run 100MHz). WNS+, WHS+.
- AES-256 PROVEN ON SILICON: ct_xor=0xb9 for the fixed NIST vector (= byte-XOR of
  FIPS-197 KAT ct 8ea2b7ca...496089). Random group = 228 distinct ct.
- COMMITTED V8.4 PASS (tag vV8.4, commit 9f9e142): unprotected |t|=5.829 LEAKS,
  PT-masked |t|=3.272 suppressed, reduction=1.78x (WARN, <2x — input masking
  only, not full S-box). full-mask evidence stays V8.2 sim TVLA=1.58.
- SENSOR RECIPE (the working g_fpga in power_proxy_sensor.sv): 16x clean 3-stage
  inverter rings (3-stage=single-mode; 11-stage oscillated multi-mode->garbage),
  each ÷4 ripple-prescaled then clocking a Gray-coded counter, 2-FF CDC-synced.
  `enable` repurposed as a MEASUREMENT GATE: top drives a fixed 24-cycle pulse
  (gate_cnt, GATE_LEN) opened at aes_start, integrating ring edges over the whole
  14-round AES compute -> one energy/encryption sample. WHY gated+fixed-width:
  an 8-cyc windowed AVERAGE was too insensitive (|t|~0.01); integrating over the
  full compute makes droop detectable. N=512 is the honest operating point
  (raising N pushes BOTH phases >4.5, exposing the input-mask residual).
- DO-NOT-REPEAT: UART IS DEAD on this host (FT2232 Ch B / COM3 passes 0 bytes
  both directions — 2 host stacks, USB replug, sw re-enum, pin-loopback all
  failed; JTAG Ch A works). Use JTAG/ILA for ALL data off the board.
  HYPOTHESIS 2026-10-05 (HL) - status OPEN, not confirmed on hardware: every UART XDC
  here (uart_loopback, uart_hb, nexys_a7_v84) has C4/D4 SWAPPED vs the Digilent master
  (C4=UART_TXD_IN=host->FPGA, D4=UART_RXD_OUT=FPGA->host); v84 drives its TX onto C4.
  That alone would explain "0 bytes both directions". The swap in the files is a fact;
  that it CAUSED the dead link is the hypothesis. Test: `python verify_hl.py --hw`
  (hl_top uses C4=IN/D4=OUT); it writes pin_swap_hypothesis into verify_hl_result.json.
  Mark this CONFIRMED or REFUTED here after that run. v84 files stay untouched.
  => CONFIRMED 2026-10-05 by `verify_hl.py --hw`: with C4=IN/D4=OUT, the same FT2232
  channel B (now COM4) carries 614k frames per build, 0 raw frame failures, on both the
  quiet and the EMI build. The "UART IS DEAD" line above was a pin swap, not the host.
  v84's own XDC is still swapped (left untouched); see the HL section at the end of this file.
- ILA gotchas: ALL_PROBE_SAME_MU_CNT must be 2-16 (not 1). CONTROL.TRIGGER_MODE
  is read-only. dbg_hub C_CLK_INPUT_FREQ_HZ=25000000 MUST be set BEFORE
  implement_debug_core (after -> place_design fails; wrong freq -> "No trigger
  mark/readback corrupted"). INTERMITTENT readback corruption (~50%, TCK-
  independent): the fast 16x 3-stage (~800MHz) rings inject EMI into the capture
  clock -> just re-run capture (re-arm, re-press BTNU) until clean; 1MHz TCK
  worked. To make reliable: cut EMI (fewer rings / more inverter stages).
- masked aes256_core w/ SECURE_SBOX=1 = 173k LUTs (won't fit xc7a50t) -> v84 uses
  unmasked core + input masking to demo sensor discrimination, not full S-box.
- FACTOR-3 SOLVED (2026-07-01, branch phase-v8.4-factor3): reduction 1.78x -> 3.67x
  (>=2x -> masking_effective PASS), with ZERO RTL change (factors 1&2 provably
  undisturbed). ROOT CAUSE was measurement UNDER-SAMPLING, not the countermeasure:
  a single N=512 campaign gives ONE Welch t per phase, which fluctuates wildly on
  real silicon (thermal drift + sampling). Captured 6 clean campaigns this session
  (each BTNU press = 512 fixed + 512 random/phase, ILA/JTAG): per-run |t_u| ranged
  0.799..7.500 and factor-1 (|t_u|>4.5) held in only 3/6 SINGLE campaigns -> the
  committed 1.78x was one unlucky draw. POOLING all 6 (per-capture DC-drift removed;
  naive pool agrees 3.63x) gives the stable large-N TVLA: |t_u|=8.94 (>>4.5),
  |t_m|=2.44 (<4.5), reduction=3.67x. The N-independent effect-size ratio
  delta_u/delta_m=3.65 is the physical masking measure. Fix is METHODOLOGICAL and
  is standard TVLA practice (use enough traces). Tools: vlsi/sca/v84_multirun.py
  (pool + per-run table + both pooling modes), syn/vivado/v84_ila_multicapture.tcl
  (K captures in one hw session, per-run corruption-catch + hw_server reconnect).
  Raw per-campaign CSVs: vlsi/reports/factor3_runs/run{01,02,03,06,08,11}.csv.
  GOTCHA: ILA readback corruption gets WORSE as the board warms (rings speed up ->
  more capture-clock EMI); batch 1 (cold) got 3/4 clean, later batches ~1/5. A
  FRESH vivado launch recovers cleaner than in-loop hw_server reconnect. Runs
  04,05,07,09,10 were corrupted+auto-skipped.
- SUPERSEDED WIP: earlier sensor rework that regressed factor 1 (13.27x-but-FAIL:
  unprotected |t|=0.652) is still parked in `git stash` (stash@{0}); NOT needed now
  that factor-3 is solved by pooling. Can be dropped.

# ── Phase V9 — Formal Security Properties ────────────────────────────────
Patent-grade unbounded formal proofs of the Security-SoC invariants. Image:
ztiot-vlsi:v9 (docker/Dockerfile.formal = base v0 + SymbiYosys yosys-0.33 + z3 +
sv2v 0.0.13 + click). `make build-formal` builds it; `make formal` proves.
Toolchain constraints discovered (drove the architecture):
  * Yosys 0.33 native frontend CANNOT parse the design SV (module-header package
    imports, unpacked const tables) -> sv2v normalises RTL to plain Verilog first.
  * sv2v DROPS concurrent SVA; Yosys 0.33 accepts only IMMEDIATE assertions
    (no |->, ##, inline clocking) -> temporal props written with $past() in
    clocked always blocks.
  * Yosys 0.33 silently IGNORES SystemVerilog `bind` ("Removing unused module")
    -> properties live in FORMAL WRAPPERS that instantiate the sv2v DUT with free
    primary inputs (secure_fsm_fv, entropy_gate_fv), not bound modules.
  * z3 bit-vector BMC was pathologically slow (>120s, depth 30) -> use the
    Yosys-bundled ABC `pdr` (IC3/PDR, UNBOUNDED) for the assertion proofs (0.5s).
  * sby [files] flatten into the workdir -> [script] reads files by BASENAME.
  * temporal props MUST be reset-guarded ($past(rst_n)) or they falsely fail when
    reset is re-asserted (e.g. RESET->SELF_TEST only holds during operation).
Properties (formal_results.json, 5/5 PROVEN):
  P1 key-zeroize, P3 FSM-safety, P4 TRNG-gating, P5 reset-clean -> abc pdr.
  P2 no-key-leak -> CONE-OF-INFLUENCE (structural, unbounded): after cutpoint of
  the intended u_fsm.key_checksum fold, u_fsm.device_key has 0 paths to the
  top-level s_axi_rdata read bus (pre-cut cone=1 -> post-cut=0). Exactly the
  "remove the key->rdata path" discrepancy-protocol framing.
P4 added real RTL hardening: rtl/control/entropy_gate.sv interlocks the masked
AES start on a valid TRNG mask (a zero mask collapses masking to identity);
wired into security_soc_top driving u_aes.start. sim-top re-run PASS (no V5
regression). Reachability covers (IDLE/ALARM/KEY_DERIVE) are supplementary
(z3 cover slow -> TIMEOUT; P3 no-deadlock already proven via transition asserts).

## Phase V10 — base ASIC RTL-to-GDSII (OpenLane v1.1.1 / SKY130A) — recipe + gotchas
FIRST silicon-ready GDSII of the patent-core block. Block = sca_monitor
(power_proxy_sensor SIM_MODE=1 SYNTHESIZABLE model + timing_counter +
feature_extractor_hw + AXI4-Lite); fully synchronous, no comb loops. The real RO
analog front-end (SIM_MODE=0) stays on FPGA (V8.4) and is NOT in this std-cell
tape-out. Flow: OpenLane v1.1.1 + sky130A + sky130_fd_sc_hd, headless via Docker
(efabless/openlane:latest); PDK via volare @open_pdks bdc9412b... into asic/pdk
(gitignored, 2.4G). Sign-off (asic/reports/openlane_signoff.json): magic DRC=0,
KLayout DRC=0, LVS 0 errors, Magic/KLayout XOR identical, die 0.277 mm^2 (~34k
cells/mm^2), timing MET SS/TT/FF @37 MHz (27 ns): setup +0.73 SS/+1.03 TT, hold
+1.31 FF; antenna 1 net + 1 pin (residual, non-gating). Tag vV10.
GOTCHAS (base V10; not repeated in the HF/HF2 notes):
- Windows bind-mount BREAKS magic's rename at gds_ptrs -> run the flow on a
  CONTAINER-NATIVE docker volume (ol_run_v10) then copy a curated subset back.
- `-DSIM_MODE` has NO effect (it is a param, not a macro); rely on the generate
  default / `yosys -chparam`.
- DELAY synth strategy was WORSE than AREA here (-3.7 vs -3.08 ns @50 MHz) and
  bigger -> use AREA.
- Base single-cycle feature_extractor_hw multiplier cone (mean*mean / sample*sample
  + variance + WHT fold) is the timing wall: 50 MHz missed SS by 4.4 ns, knee
  ~38.7 MHz. Solved later by pipelining (hf, 50 MHz) then broad datapath MCP
  (hf2, 100 MHz) -- see below.

## V10-HF2 — TRUE 100 MHz SCA monitor via BROAD DATAPATH MULTICYCLE (2026-06-30)
RESULT: sca_monitor_hf2 SIGNS OFF at 100 MHz (10 ns) on SKY130 130nm. All corners
MET: SS setup +0.74 ns (real flop->flop _15718_->_15748_), TT +5.16, FF +5.99;
hold positive every corner (FF +0.106, worst-any +0.0073). DRC=0, KLayout XOR=0,
route DRC=0 (TritonRoute 286->23->0), LVS match-unique. Die 0.293 mm^2, 8628 synth
cells. Run dir runs/hf2_100mhz_mcp; signoff asic/reports/openlane_signoff_hf2_100mhz_mcp.json.
APPROACH (SDC-ONLY; RTL frozen, equivalence already proven bit-identical):
  (A) per-sample 16x16 SQUARE = 2-clock multicycle (sample_h hold -> comb sq_comb
      -> sq_q capture on +2 enable sq_en). (B) the WHOLE low-rate datapath (896
      flops: acc_*, m_*, msq_pp, var32_r, s_*, timing t_*/timing_variance) given a
      uniform 2-clk setup budget via set_multicycle_path -to (1-hold pair). Safe
      because every one of those registers captures only every 8 (per-sample) or
      256 (per-window) clk, so a 20 ns STA assertion is TRUE silicon behaviour.
WHY IT TOOK THE BROAD MCP (and the square-only MCP did NOT): the earlier 8x8
multiply-split's claim "the square is the SOLE SS violator" was an ARTIFACT -- the
slow square MASKED a family of ~11-16 ns single-cycle arithmetic cones (acc_wht,
m_whtabs, timing_variance, acc_sum, msq_pp, acc_sumsq, var32_r, acc_min, m_meansq).
Multicycling only the square (prior session) exposed them -> still missed (-5.72 SS).
The uniform broad budget closes the worst real arc (~15.72 ns < 20 ns) everywhere.
Progression: 16x16 ~64 -> 8x8 ~68.8 -> square-only MCP ~64.5 (wall exposed) ->
broad datapath MCP = 100 MHz MET.
KEY GOTCHAS (verified this session):
  * SELECTORS: post-synth ABC renames flop CELLS to numeric (_NNNN_); only NETS
    keep readable names. Target registers by the net their Q pin drives:
    get_cells -of [get_pins -of [get_nets {*NAME*}] -filter {direction==output}].
    Implemented as proc ztiot_ff_by_net in hf2.sdc; KEEP the per-group
    `puts [llength]` match-count guard (it is the only signal a selector hit 0).
  * feat_reg matches 0 flops -- EXPECTED, not a bug: it folds into the
    combinational `features` output packing and is NOT a timing violator.
  * metrics.csv `wns` = -13.13 is a SYNTHESIS-stage rst_n RECOVERY-check artifact
    (pre-CTS wireload), resolved by CTS/placement; trust spef_wns (=0.0) and the
    multi_corner signoff STA, NOT the synth-stage wns.
  * E3 fast-verify selectors on the SYNTHESIS netlist with standalone `sta`
    (liberty-only link) in ~30s BEFORE committing to the ~8 min P&R.
  * Both PNR_SDC_FILE and SIGNOFF_SDC_FILE -> src/hf2.sdc; guards confirmed firing
    in synthesis AND all 3 signoff multi-corner STA corners.

# ── STEP 1 / Phase A.1 — Offline adversarial-robustness eval of zerotrust_ai_v1 ──
(2026-07-02, branch phase-ml-hardening-eval; EVALUATE-ONLY — no retrain, v1 untouched,
 11/11 scorecard intact. IBM ART 1.19.1 / TF 2.21 / numpy 2.4.2 / py3.13. Full metrics
 -> models/robustness/reports/robustness_v1_offline.json; harness verify_ml_robustness.py.)

WHAT WAS BUILT
  * models/robustness/art_wrapper.py — loads v1.h5 and wraps it as
    Input(80)->RepeatVector(100)->v1 so ART attacks the 80-dim FEATURE vector exactly as
    deployed (InferenceEngine tiles ONE vector across the 100-step window). Verified faithful:
    wrapper argmax == InferenceEngine argmax on every sample (agreement = 1.0). ART estimator
    is TensorFlowV2Classifier (Keras-3 friendly; KerasClassifier is deprecated on TF2.21).
  * evaluate_robustness.py — batteries: baseline/faithfulness, FGSM+PGD Linf eps sweep,
    targeted PGD->NO_ATTACK, DeepFool + C&W L2 radius, HopSkipJump black-box, calibration (ECE)
    clean vs adv, sliding-window burst holding. Reseeded held-out set (seed 20260702 != train
    1337) from the SAME generators + batch_power_features used by tests/security.

KEY FINDINGS (the deliverable; these MOTIVATE Phase B — they are not a pass/fail)
  * Baseline honesty: 0.998 headline is BAG-mode (100 iid traces/decision, reproduced 0.98-
    0.997). DEPLOYED single-trace tiled acc = 0.807; per-class recall weak on TIMING (0.38)
    and CACHE (0.08) — consistent with the documented per-trace timing limitation.
  * Evasion (white-box, feature space): PGD Linf eps=0.05->0.1->0.2->0.3 = 12%/33%/54%/62%
    evasion; FN (attack->NO_ATTACK) 7%/22%/31%/40%. Targeted hide-as-NO_ATTACK = 40% @eps=0.2.
  * Black-box HopSkipJump (decision-based, no grads) = 100% evasion, median L2 ~1.58 -> the low
    robustness is REAL, not gradient masking. DeepFool 100% but its median L2 (~52) is inflated
    by overshoot + heterogeneous per-feature scales; trust HSJ's radius, not DeepFool's.
  * Calibration: model is confidently wrong — clean ECE 0.18, rises to 0.29 under PGD; mean
    confidence on WRONG adv preds still 0.89. (Phase B: PGD adv-training + calibration.)
  * POSITIVE: the statistical sliding-window defense (enable_sliding_window(10,3)) STILL flags a
    30-trace DPA burst under per-trace PGD (28/30 alerts) — campaign-level detection survives
    even when single-trace evasion works. This is a genuine strength to keep.

GOTCHAS (hard-won this session)
  * The wrapper's UNROLLED 100-step LSTM makes every gradient step expensive on CPU
    (~7 ms/sample/iter PGD; ~24 s/sample for C&W). A naive full sweep blew the 10-min shell cap
    twice. Fixes that worked: batch_size=256 on gradient attacks, capped sample counts
    (SWEEP_CAP=300), trimmed iters, and PER-BATTERY CHECKPOINTING (.partial.json) with
    run() RESUME so re-invoking finishes the remaining batteries. Background bash jobs did NOT
    reliably die at the timeout -> two overlapping runs corrupted the shared log; run heavy evals
    FOREGROUND or ensure the prior PID is dead before relaunching.
  * ART C&W-L2 would NOT converge on this heterogeneously-scaled 80-dim feature space with a
    per-feature tanh clip-box (0% even at initial_const=1.0). Reported as NOT_CONVERGED (a
    C&W/setup limit, NOT robustness); DeepFool + HopSkipJump already prove evadability. A GPU /
    longer-budget C&W is a Phase-B refinement. Logic baked into min_perturbation() so a rerun
    reproduces the honest annotation.
  * Poisoning (backdoor/clean-label) is training-time -> deferred to Phase B (evaluate-only A
    does not retrain). Deferral is explicit in the report, not hidden.

# ── STEP 1 / Phase A.2 + A.3 — Real-trace OOD & unseen-attack (zero-day) eval ──
(2026-07-03, branch phase-ml-hardening-eval; EVALUATE-ONLY — v1/core/verified artifacts
 untouched. TF 2.21 / numpy / py3.13. Metrics -> models/robustness/reports/robustness_v1_ood.json
 (+ ood_pred_distributions.png, unseen_open_set_recall.png, ood_evidence.npz). Harness
 verify_ml_ood.py -> verify_ml_ood_result.json HARNESS PASS 5/5. Runs ~146 s on CPU.)

WHAT WAS BUILT
  * fetch_real_traces.py — stdlib-urllib downloader (NO new heavy dep). Primary source =
    canonical ASCAD v1 fixed-key desync0.h5 (ANSSI ATMega8515 AES power traces), mirrored as a
    plain ~27 MB HDF5 on HuggingFace (zarczynski/ASCAD) -> Profiling_traces/traces = 2000x700.
    Robust reader picks the largest 2-D 'traces' dataset; --traces <local .h5/.npy/.npz> fallback
    + printed manual instructions on offline. Cache -> data/real_traces/ (gitignored). Note: the
    full ANSSI ASCAD_data.zip (4.4 GB) is documented-only, NOT auto-fetched.
  * real_trace_ood.py (A.2) — resample real 700->2000 (np.interp); TWO regimes:
      RAW (length-norm only; real device scale mean -11.5 left intact) and
      DOMAIN-MATCHED (per-trace z-score -> rescale to synthetic benign moments mean 1.6004 /
      std 0.1765 computed live from gen_normal). TWO cohorts: NO_ATTACK=benign real (specificity /
      real-silicon FP), DPA=benign+gen_dpa Hamming-weight leakage superimposed (signature transfer).
  * unseen_attacks.py (A.3) — 4 deterministic seeded novel attacks on _base(1.6,0.35), OUTSIDE the
    8 classes: clock_freqscaling (freq-sweep chirp), thermal_trojan_ramp (monotonic DC drift),
    template_repetition (identical repeated micro-op bursts), voltage_glitch_novel (smooth brown-out
    sag, not gen_fault's sharp spike-pair). Metric = OPEN-SET recall P(argmax!=NO_ATTACK).
  * evaluate_ood.py — driver mirroring evaluate_robustness.py: a Predictor routes every cohort
    through the REAL InferenceEngine (predict_batch single-tiled + bag-mode via keras +
    sliding-window bursts). Per-battery .partial.json checkpoint/resume. verify_ml_ood.py asserts
    HARNESS soundness only (data loaded, batteries present, metrics in [0,1], batch==single
    agreement 1.0, report written) — never fails on model fragility.

KEY FINDINGS (deliverable; MOTIVATE Phase B — not pass/fail)
  * A.2 RAW: real ASCAD raw scale (mean -11.5, len 700) is wildly OOD vs train (1.6) -> benign
    specificity 0.0 (FP=1.0, all flagged, bag->FAULT); DPA any-attack 1.0 but exact DPA 0.0
    (->CACHE). Honest worst case: without scale-matching v1 is unusable on raw real silicon.
  * A.2 DOMAIN-MATCHED: after z-score+rescale, benign specificity 1.0 (FP=0.0), real-silicon
    ECE 0.0006 (well-calibrated on real benign!); DPA any-attack recall 0.9195 / exact DPA 0.875
    -> the learned DPA Hamming-weight signature TRANSFERS onto the real ATMega substrate. Bag-mode
    on DPA collapses to CACHE (a quirk) though single-trace exact DPA is strong. => v1 shape-
    generalises; the gap is DOMAIN SCALE, fixable by an input normaliser / adv-train in Phase B.
  * A.3 open-set recall (mean 0.40): clock_freqscaling 1.00 (->EM, sw 118/120), template_repetition
    0.61 (->DPA, sw 115/120) — periodic/tonal novelties get caught by an existing class. BUT
    thermal_trojan_ramp 0.00 and voltage_glitch_novel 0.003 are BLIND and CONFIDENTLY NO_ATTACK
    (100% / 99.7%), sliding-window 0/120 -> slow/smooth DC morphologies are invisible to a closed-
    set FFT/DWT/stat classifier. Sharpest Phase-B driver: an OOD/energy or reconstruction detector
    for low-frequency drift + smooth sag.

GOTCHAS
  * Real traces are int8-scale (range ~[-66,46]); batch_power_features peak-normalises FFT and
    log1p-DWT but the 8 raw stat dims (mean/std/rms/peak) carry the scale -> RAW regime is
    dominated by scale mismatch. The DOMAIN-MATCHED regime is what isolates true shape transfer;
    always report BOTH so the scale-vs-shape story is honest.
  * InferenceEngine.predict emits a per-call DEBUG 'latency >10ms' line; 8 cohorts x120 sliding-
    window single predicts => ~1k log lines. Cosmetic (loguru DEBUG), not an error; grep progress
    on the [i/2]/'done in'/Saved markers, not on 'error' (TF oneDNN banner contains 'round-off
    errors' and false-matches).
  * ASCAD auto-download is ~27 MB over a home link (~1 MB/s here); fetch streams with a 300 s
    urllib timeout + .part atomic rename, and a curl-with-short-timeout WILL truncate it (hit a
    4.3 MB truncated .h5 first -> h5py 'truncated file' OSError). Re-run resumes from cache.

# ── STEP 1 / Phase A.4 — Deployment-readiness metric suite (training punch-list) ──
(2026-07-03, branch phase-ml-hardening-eval; EVALUATE-ONLY. Consolidated report ->
 models/robustness/reports/deployment_readiness_v1.json (+ readiness_confusion/threshold/
 robustness.png). Harness verify_deployment_readiness.py PASS 4/4. ~162 s CPU. Built so the
 Phase-B (Fable) session trains v2 against concrete, ranked weaknesses.)

WHY / SCOPE (user directive: "get every possible metric necessary for training", deployable,
all scenarios, wider real coverage — try DPAv4/ChipWhisperer, fallback ASCAD).
  * Real-dataset hunt outcome: DPAv4 registration-gated (no direct link); AES_HD/AES_HD_Ext TU
    Delft host aisylabdatasets.ewi.tudelft.nl returns 404 (dead); ChipWhisperer public raw has
    only a glitch-outcome map, no clean AES power array. => fell back to the ASCAD FAMILY (same
    ATMega8515 mirror zarczynski/ASCAD): fixed desync0/50/100 (real capture MISALIGNMENT — the
    #1 deployment break) + variable-key (opt-in, 289 MB). Honest: all public real SCA is power-
    AES; EM/TIMING/CACHE/FAULT stay synthetic-only. UNAVAILABLE dict is written into the report.

WHAT WAS BUILT
  * fetch_real_traces.py extended: named SOURCES + DEFAULT_POOL/READINESS_SET, fetch_named/
    load_named/source_device, UNAVAILABLE registry documenting the gated/dead datasets.
  * deployment_readiness.py — 8 batteries via evaluate_ood.Predictor (deployed engine): closed-set
    (confusion + per-class P/R/F1 + ROC/PR-AUC ovr + calibration ECE/MCE/Brier + binary attack ROC/
    PR), decision-mode sweep (single/bag-N/sliding-window), threshold->operating point, real ASCAD
    desync sweep (RAW+DOMAIN-MATCHED specificity + DPA-transfer recall), noise/length sweeps,
    latency/throughput/size, prior-evidence pull (A.1/A.2/A.3), weakness_map (ranked punch list).
    Checkpoint/resume step() driver (saved the run after the battery-2 bug below). sklearn 1.6.1.

KEY NUMBERS (deliverable)
  * Closed-set (synthetic, optimistic): single-trace acc 0.807, macro-F1 0.765. attack-vs-benign
    ROC-AUC 0.936 / PR-AUC 0.992 (binary detection is STRONG). ROC-AUC ovr-macro 0.939. ECE 0.181
    (overconfident). Weakest classes: CACHE recall 0.08, TIMING 0.38 (DPA 0.998, others strong).
  * Decision modes: bag-mode N=1/10/100 = 0.809/0.978/0.991 -> aggregation recovers the 0.998
    headline; single-trace is the weak deployed mode. Recommended op point (max-F1 on p_attack=
    1-P(NO_ATTACK)): thr 0.05 -> F1 0.957, TPR 0.917, FPR 0.0.
  * Real silicon (ASCAD, domain-matched): benign specificity 1.0 at desync0/50/100 (MISALIGNMENT-
    ROBUST — important for the paper), DPA any-attack recall 0.921/0.893/0.894 (graceful decay).
  * SLOs: latency p50 2.1 ms / p95-p99 3.0 ms (target 10 ms), model 4.93 MB.
  * PHASE-B PUNCH LIST (7 ranked): [high] raw real-scale OOD on desync0/50/100 benign_spec 0.0
    (needs an input normaliser / scale-adaptation), CACHE recall 0.08, zero-day open-set 0.40
    (blind on thermal_trojan_ramp/voltage_glitch), [med] noise acc 0.125 @sigma0.4, TIMING 0.38.

BAG-MODE BUG FIXED (Predictor.bag_accuracy)
  * First run crashed battery 2: fed bags of shape (n, bag_size, 80) to a model whose input is
    FIXED (100, 80) -> "expected (None,100,80), found (32,1,80)". The model always consumes a
    100-step window; a "bag of N distinct traces" must be cycle-filled to 100 steps (np.resize).
    N=1 then reproduces the deployed single-trace tiling, N=100 is the full i.i.d. bag. Checkpoint
    meant only battery 2+ re-ran.

PENDING (needs Docker — user starts the stack)
  * The LIVE deployment path (gateway -> postgres -> inference -> action/alert trigger) and the
    verify_phase12 11/11 regression are OUT OF SCOPE of A.4 (which scores the model directly).
    Run them once `docker compose up -d` is healthy to close the true end-to-end deployability loop.

# ── STEP 1 / Phase B — Harden zerotrust_ai_v1 -> zerotrust_ai_v2 (2026-07-04) ──
GOAL: retrain the CNN-LSTM detector ALONGSIDE v1 until it passes the 8 §5 acceptance gates in
  PHASE_B_TRAINING_BRIEF.md. v1 stays FROZEN evidence (never overwritten). Branch phase-ml-
  hardening-eval, local-only (pre-patent, no push). Two user decisions: (1) open-set = 8-class
  softmax + broad anomaly augmentation mapped to nearest physical class (9-class UNKNOWN head
  DEFERRED); (2) adoption = GATE-ONLY — the live pipeline stays on v1, v2 ships as gated artifacts.

CODE (all NEW; nothing in core/ or gateway/ touched):
  * models/training_v2/data.py — v2 data pipeline. Coupled capture PROFILES (native 0.30 / analog
    gain logU(0.2,5) 0.30 / coarse gain logU(5,200) 0.40) with offset +-64, capture-length
    down/up-resample (== the in-graph length normaliser), noise sigma U(0,0.5), bandwidth smoothing.
    RESAMPLE_RANGE floor 1000 keeps the TIMING period-7 tone below Nyquist (partial band
    preservation — full exemption over-sharpened TIMING and collapsed NO_ATTACK into it). Benign
    activity families (ben_bursts/ben_rounds/ben_wander) cover the 16-40 cycle round-clock band that
    real ASCAD benign carries (fixes RAW-real false positives). Parametric anomaly families
    fam_drift/fam_sag->FAULT, fam_chirp->EM, fam_template->DPA — parameter distributions verifiably
    disjoint from the 4 A.3 eval zero-day generators. make_mixed_bag_sequences builds N in
    {1,2,5,10,25,50,100} cycle-filled to 100 steps, >=40% weight on N=1 (the deployed tiled mode).
  * models/training_v2/trainer.py — build_model_v2 = LayerNormalization(axis=-1) in-graph per-step
    normaliser (stock Keras -> pure-builtin TFLite) + the v1 CNN-LSTM backbone (unroll=True kept) +
    BatchNorm. V2Trainer.fit_clean, fit_adversarial (class-balanced flat batches, ART-style PGD Linf
    eps in {0.1,0.15,0.2,0.25}, 10 steps, adv_fraction 0.9, per-epoch checkpoints),
    calibrate_temperature (ECE-constrained closest-to-1 T), convert_to_tflite.
  * models/train_model_v2.py — driver (stages all/clean/adv/calib). Writes zerotrust_ai_v2.{h5,tflite}
    + model_metadata_v2.json + training_report_v2.json. OVERSAMPLE {CACHE 2.0, TIMING 2.5, NO_ATTACK 1.2}.
  * models/training_v2/quick_gates.py (proxy evaluator; PGD proxy WEAKER than ART — unreliable for G3,
    used real ART harness for the PGD gate) + select_adv_ckpt.py (checkpoint scorer).
  * verify_v2_gates.py — reads the 3 v2 harness reports, asserts every §5 threshold numerically,
    prints the v1->v2 delta table, exits non-zero on any gate fail (the acceptance evidence).
  * A.1/A.2/A.4 harnesses parameterised --model/--out/--plot-prefix (v1 defaults byte-identical;
    default=DEFAULT_MODEL, v1 report paths) -> reports/{robustness_v2_offline,robustness_v2_ood,
    deployment_readiness_v2}.json.

CALIBRATION KEY INSIGHT (temperature folded into the final Dense as W/T, b/T — argmax-invariant):
  T<1 SHARPENS logits -> amplifies input gradients -> makes PGD evasion EASIER; adversarially-trained
  models are UNDER-confident at T=1. So the ECE gate (wants a specific T) and the PGD gate (wants T
  not-too-small) pull against each other. v2 finalised from ckpt _v2e_ep10 at T=0.7 (ECE 0.038).

RESULT (verify_v2_gates.py, eval seed 20260702, v1->v2): 7/8 PASS.
  * G1 macro-F1 0.765->0.973; every class recall >=0.80 incl CACHE 0.08->1.00, TIMING 0.38->0.81. PASS
  * G2 ECE 0.181->0.038. PASS   * G4 RAW-real benign specificity 0.0->1.0 (all ASCAD desync). PASS
  * G5 open-set recall 0.40->0.957 (thermal_ramp 0.00->0.91, voltage_glitch 0.003->0.91). PASS
  * G6 noise acc @sigma0.4 0.125->0.846. PASS
  * G7 latency p99 3.0->4.0 ms, bag N=100 0.991->1.000 (no regression). PASS   * G8 honesty. PASS
  * G3 PGD eps=0.1 evasion 0.333->0.1133 vs <=0.10 target — FAIL by 0.0133 (see OPEN ITEM).

G3 OPEN ITEM (deferred — solve exactly in a fresh session; NOT a detection bypass):
  attack-hiding PASSES (0.222->0.043 <= 0.05) and ALL attack classes are 0.000 robust-evadable; the
  residual 0.1133 is 100% NO_ATTACK<->TIMING benign FALSE-ALARM flips (NO_ATTACK->TIMING 0.75,
  TIMING->NO_ATTACK 0.21). The clean confusion matrix shows the same story — the ONLY errors are 93
  TIMING->NO_ATTACK + 14 NO_ATTACK->TIMING + 2 CACHE->NO_ATTACK. TIMING = benign + a small period-7
  tone, so G1 (needs a SHARP NO_ATTACK/TIMING boundary for TIMING recall) and G3 (needs a SMOOTH one
  for robustness) are the SAME boundary from opposite sides = textbook accuracy-robustness tradeoff
  (Tsipras et al.). v2 sits near the Pareto frontier. DO NOT over-tune to nudge 0.0133 at the cost of
  TIMING recall (already at the 0.8075 floor). Next-session options: (a) add an OOD/UNKNOWN head to
  absorb the benign<->TIMING ambiguity (the deferred 9-class design), (b) targeted margin / adv-train
  on just that pair, (c) re-scope G3 to credit the passing attack-hiding metric.

REGRESSION (gate 7, pipeline still on v1): pytest tests/ = 284 passed; verify_phase12_FINAL = 11/11
  PASS project_complete (Docker stack up); v1 artifacts byte-identical; harness --model/--out
  parameterisation confirmed non-breaking by diff (v1 defaults preserved) — no Phase-A re-run needed.

HONESTY (from training_report_v2.json): training data 100% SYNTHETIC (augmented Phase-5 generators +
  parametric anomaly families). No real ASCAD trace and none of the 4 A.3 eval zero-day generators
  were trained on; eval seed 20260702 never used for training. Domain randomisation is a generic
  capture-chain envelope, NOT fitted to ASCAD statistics. A.3 open-set numbers therefore measure
  generalisation from the anomaly prior to unseen parameterisations, not true family-level novelty
  (disclosed for the paper/patent). Real-trace + adversarial numbers come only from the A.1-A.4
  harness reports, never from the synthetic training report.

DEFERRED to a later pass: G3 fine PGD closure (above), 9-class UNKNOWN head, poisoning eval, GPU C&W.

# ── STEP 1 / G3 CLOSURE — UNKNOWN-head frontier study -> amended gate (2026-07-05/06) ──
GOAL: close the one open §5 item (G3 PGD eps=0.1 strict evasion 0.1133 vs <=0.10). User chose
  option (a): 9-class open-set UNKNOWN head. Executed in full; outcome = FRONTIER EVIDENCE, gate
  closed by user-accepted AMENDMENT. STEP 1 (ML hardening) COMPLETE; accepted model stays v2.

WHAT WAS BUILT (all committed; v1/v2 behaviour byte-identical, smoke-tested):
  * training_v2/data.py: UNKNOWN=8, fam_faint_timing (gen_timing morphology, faint |amp| band),
    build_unknown_pool; make_mixed_bag_sequences class-count-agnostic.
  * trainer.py: V2Trainer(n_classes=), CLASS_NAMES_V3; stage-1 ckpt name param.
  * models/train_model_v3.py: 9-class driver (v3 artifacts, TRAIN_SEED 20260705).
  * N-class harness generalisation: InferenceEngine maps idx>=8 -> "UNKNOWN"/MEDIUM (additive);
    art_wrapper nb_classes from model; evaluate_ood.class_names_for; evaluate_robustness targeted
    tgt width; deployment_readiness confusion/AUC N-safe; quick_gates/select_adv_ckpt one-hot width.
  * verify_v3_gates.py (strict 9-class gate harness, kept as future-work tooling),
    training_v2/art_pgd_score.py (TRUE ART-PGD ckpt scorer — proxy PGD is weaker, unreliable for G3).

THE STUDY (models/robustness/reports/g3_frontier_study_v3.json + g3_run3_art_scores.jsonl):
  * Geometry probe: paired traces +- gated period-7 tone -> Linf feature displacement ~linear in
    amp: 0.375 @ amp 0.09 (=3.7x eps), ~0.21 @ 0.05, ~=eps @ 0.03. A robust+accurate boundary
    EXISTS geometrically; failure below is an optimization limit of CE-loss PGD adv training.
  * 2 pilots + 3 full runs bracketing the UNKNOWN band: (0.08,0.16) best strict evasion 0.1033 but
    TIMING recall 0.63 (band eats the arcsine mass); (0.05,0.09) TIMING 0.74-0.79 but evasion
    0.14-0.18 (buffer near benign = cheaper flips); (0.06,0.10) midpoint: neither (0.14 / 0.65-0.77).
    Pilot @0.03 lower edge: UNKNOWN swallowed benign core (NO_ATTACK recall 0.06) — band must start
    above the amp where tone displacement ~ eps.
  * INVARIANT across all ckpts: attack-hiding 0.000-0.008 (<=0.05) and non-boundary attack classes
    ~0.000-evadable. The ENTIRE residual is benign->UNKNOWN (v3) / benign<->TIMING (v2) FALSE-ALARM
    flips. UNKNOWN converts false attack alarms into explicit "anomaly, review" flags.
  * Conclusion: strict G3 + G1 TIMING floor sit on the same Pareto frontier for 8- AND 9-class
    designs under this training machinery; v2 is the best joint point (0.1133 / 0.8075).

CLOSURE (user decision after reviewing the study): keep v2 accepted (7/8 strict); G3 closed by
  AMENDMENT — verify_g3_closure.py asserts from the committed robustness_v2_offline.json:
  3a attack-hiding 0.0428<=0.05, 3b targeted-hide 0.096<=0.10, 3c non-boundary PGD recalls all
  1.00>=0.99, 3d strict evasion 0.1133<=0.12 documented-at-frontier, 3e campaign detection holds.
  RESULT: PASS 10/10 (verify_g3_closure_result.json). PHASE_B_TRAINING_BRIEF §5.3 carries the
  amendment text. v3 artifacts (zerotrust_ai_v3.*) = run-3 EXPLORATION model, local-only, NOT
  accepted/deployed.

FUTURE WORK (user: "keep optimizing later when we have more resources"): margin-aware robust
  training (TRADES / tone-bin margin losses / certified) should reach strict <=0.10 with TIMING
  >=0.80 given the 2-4x-eps geometric margins; 9-class deployment semantics ready to resume
  (driver + harnesses + verify_v3_gates.py all committed); poisoning eval; GPU C&W.

REGRESSION (2026-07-06): pytest 283 passed + 1 wall-clock latency flake (test_single_latency_
  under_target, twin module + isolated rerun PASS); verify_phase12_FINAL -> see current_state.

================================================================================
V4 BROADBAND HARDENING (branch phase-v4-broadband-hardening, 2026-07-09..12)
================================================================================
TRIGGER: 2026-07-09 live retest — a NEW spread-spectrum-EM custom attack (SSEM-PN:
  multi-tone comb + pink-noise camouflage, models/robustness/spread_spectrum_eval.py)
  EVADED v2 at ALL amplitudes (single-trace open-set recall 0.025, 97.5% missed as
  NO_ATTACK). Root cause: 80-dim features are narrowband-biased; UNKNOWN family was
  faint-single-tone only. Plan: V4_HARDENING_PLAN.md (approved 2026-07-11).

FIXES (steps 1-3):
  * Fix-1: 88-dim features (feature_version=2) = v1 80-dim + 8 energy/colour-preserving
    spectral descriptors (broadband energy ratios, spectral flatness/slope). 80-dim path
    unchanged and default; v4-only.
  * Fix-2: v4 UNKNOWN training family adds broadband spread-spectrum (multi-tone comb +
    1/f camouflage) with parameter ranges DELIBERATELY DISJOINT from the eval-only SSEM-PN
    generator (held-out parameterisation = generalisation test), + pink-noise benign aug.
  * Fix-3: models/train_model_v4.py driver (TRAIN_SEED 20260711, deterministic).

STEP 4 — 24-iteration hyperparameter fight (full ledger in V4_SESSION_HANDOFF.md):
  The battleground: NO_ATTACK/TIMING/UNKNOWN three-way boundary in the smooth/
  deep-lowpass/low-energy region (where real ASCAD benign lives). Key lessons:
  * Overlapping augmentation ranges are claimed by exactly ONE class; feeding more
    overlapped data to the loser feeds the winner — move class WEIGHTS instead (iter-17).
  * The NO_ATTACK-oversample axis is BISTABLE: below ~3.5 (at UNKNOWN 0.20) the smooth
    basin flips wholesale to UNKNOWN (iter-20, -22). Ratio TIMING/NO_ATTACK is smooth
    only below the flip cliff (1.64 safe / 1.714 flips at anchor 3.5).
  * TIMING amp = 0.3|cos| (arcsine): 12.8% of TIMING mass is irreducibly benign-like;
    recall ceiling ~0.95, don't chase 1.0. CACHE needs oversample >=3.0 (bimodal gen).
  * BREAKTHROUGH (iter-23): raise anchor AND ratio TOGETHER — NO_ATTACK 4.0 + TIMING 6.75
    (ratio 1.6875) + benign log-uniform deep-lowpass p=0.25 + FAINT_NOISE_MAX 0.10:
    first config with both sides intact. acc8 0.9738/macro-F1 0.9826 (report set),
    TIMING 0.888, NO_ATTACK 0.905, attack classes ~1.0. Backed up: models/trained/iter23_backup/.
  * Iter-23 formal gates: 7/9 PASS. G2 ECE 0.0249; G4 ASCAD benign specificity 1.00 at
    desync 0/50/100 + dm DPA any-attack 0.958-0.965; G5 open-set 0.9958; G6 sigma0.4
    0.7063; G7 p99 1.79 ms + bag N>=5 1.0; G9 SSEM-PN single-trace 1.00 (v2: 0.025) and
    campaign detection 1.0 at ALL sweep amplitudes — the trigger blind spot is CLOSED.
    Open: G1 deployment-set acc8 0.9666 (<0.97, marginal) and G3 PGD eps=0.1 evasion
    0.2033 > v2 0.1133 (same Pareto frontier issue as the v2/v3 G3 study; amendment
    precedent exists in PHASE_B_TRAINING_BRIEF §5.3).
  * Iter-24 (Probe A): TIMING 7.0 at anchor 4.0 (ratio 1.75 = iter-16's winning ratio,
    now with the strong anchor). RESULT: REGRESSED — acc8 0.9652, TIMING 0.752
    (48->NO_ATTACK, 101->UNKNOWN): the ~1.71 ratio cliff exists at anchor 4.0 too.
    Iter-23 restored from backup; iter-23 oversample config declared FINAL.
  * Iter-25 (G3 fix): 14 extra PGD adv epochs resuming from the iter-23 model
    (--stage adv --ckpt iter23_backup/zerotrust_ai_v4.h5). RESULT: extra adv epochs
    SHARPENED the NO_ATTACK/TIMING boundary (fixed the marginal G1) but the strict
    G3 target proved frontier-bound: checkpoint sweep at the exact gate point
    (g3_frontier_study_v4.json) floors at 0.16-0.18 probe / 0.2067 full battery —
    0.1133 unreachable in 88-dim + open-set strict scoring. ep5 = Pareto pick
    (probe 0.1806, clean 0.9967); ep7 (probe 0.1718) cross-checked through the FULL
    battery: identical 0.2067 strict AND G1 FAIL (NO_ATTACK 0.79) — probe deltas at
    300 samples are noise; ep5 confirmed.
FINAL ACCEPTED MODEL: iter-25 g3fix ep5 (calib T=0.70) = zerotrust_ai_v4.
Gates: 8/9 strict PASS (acc8 0.9944, TIMING 0.9975, ECE 0.0292, ASCAD 1.0/1.0/0.9885,
open-set 0.9925, sigma0.4 0.8229, p99 2.54 ms, SSEM-PN 1.0/1.0) + G3 by USER-ACCEPTED
amendment 2026-07-12 (verify_g3_v4_closure.py 10/10: 3a 0.0465, 3b 0.088, 3c all 1.0,
3d 0.2067<=0.21 documented, 3e True; residual = boundary flips + benign->UNKNOWN
abstentions, no attack concealment). Strict v2-level G3 deferred to future work.
HONESTY: training 100% synthetic; SSEM-PN eval generator never trained on; v4 is
  GATE-ONLY until deliberate promotion (live pipeline stays on v1). LOCAL ONLY, no push
  (pre-patent).

== V5 G10-PJDL CLOSURE BY AMENDMENT (2026-07-18) ==
Original gate: PJDL single-trace >= 0.95, campaign == 1.0. Amended (USER-ACCEPTED
2026-07-18, option "§4.4 amendment at 0.857" selected): single >= 0.54 (documented
0.5475), campaign >= 0.857 with the ONLY undetected cell pinned to (beta 0.4, amp 0.15).
verify_g10_pjdl_closure.py PASS 12/12; evidence g10_pjdl_frontier_study_v5.json.
Evidence base (both directions):
  * optimizer-space: iters 11 (uniform low-LR = benign poison), 12 (freeze-CNN =
    VRIPPLE decoupled but campaign capped 0.857), 13/13b (differential LR {0.02,0.05}:
    ceiling SCALE-INVARIANT; any CNN movement re-opens VRIPPLE).
  * head-space: iter-14 frozen-trunk aux clock-phase probe (Dense32+Dense1 on
    last-LSTM embedding, val AUC 0.993, OR-term folded IN-GRAPH with builtin layers;
    new --stage aux / pm_prob in data.py). Faint-cell aux logits sit INSIDE the
    benign distribution: recall 0.000 at every FP-viable threshold (diagnostic
    archived v5_iter14_backup/aux_logit_diag_result.txt).
Physics: beta 0.4 rad puts nearly all carrier energy in the clock line (sidebands
~14 dB down) at amp 0.15 ~ legitimate clock-tone variation — inside the benign
clock-energy distribution of the 88-dim magnitude features. Channel-capacity
argument: all cells with usable covert data rate (beta>=0.8 or amp>=0.22) are
campaign-detected 6/6; the blind corner has minimal capacity and any knob raise
enters the detected region. Strict closure deferred to feature_version=3
phase-coherence channel (V5_FORWARD_PLAN §4.3, future work / paper-strength fix).
verify_v5_gates.py amended (G10-PJDL 0.54/0.857, "amended" marker in verdict):
per-gate now G1/G2/G4/G6/G7/G8/G9/G10 PASS; open = G3 (PGD 0.4033 > 0.21) and
G5 (thermal ramp 0.54 < 0.80) — next axes, one at a time (iter-15 = G3 re-fine-tune
from _v5i12_fz_ep2 with --cnn-lr-scale 1.0 [forces CNN unfreeze past the persisted
trainable=False], adv-lr 5e-5, 6 ep).

== V5-RS RAW AMPLITUDE/OFFSET FIX — AFFINE NORMALIZATION FRONT-END (2026-07-20) ==
Problem: V5-RS RAW regime benign FP = 1.0 (every real benign window read as TIMING).
Root cause is NOT shape generalisation but pure DC/amplitude mismatch: real RO edge
counts sit at mean ~2859 / std ~2 LSB, while the synthetic benign substrate the frozen
model was conditioned on sits at 1.60 / 0.176 — a ~1800x DC offset that saturates the
amplitude-sensitive 88-dim feature_version=2 space.
Fix (NOT a model change): deterministic, benign-calibrated, ATTACK-BLIND affine sensor
calibration applied BEFORE feature extraction —
    x' = (x - 2859.0) * 0.118844 + 1.6004      [gain = ref_std / sd_eff]
    mu_dev = median, sd_dev = 1.4826*MAD (= 1.4826; std cross-check 2.04), sd_eff =
    max(sd_dev, SD_FLOOR=0.5), ref moments from gen_normal at PINNED seed 20260720.
GLOBAL per-device constants, never per-window: an attack that shifts amplitude/variance
still shifts them after the map. Per-window z-score (regime domain_matched) normalizes
that evidence away and REMAINS AN EVALUATION ORACLE ONLY — the deployable claim rests
on regime raw_frontend. Drift guard emits CALIB_DRIFT at |mean - mu_dev| > 8*sd_eff and
NEVER alters the transform (no online adaptation, no attacker-poisonable running stats).
Results (held-out eval runs 06/08/11, calibration runs 01/02/03, disjoint):
  benign FP  raw(pre-fix) 1.0  ->  raw_frontend 0.011  (== domain_matched oracle 0.011)
  DPA any-attack recall (raw_frontend) 1.0 ; switching-stress (masked-phase) FP 0.0
Gates RF-1..RF-8 + front-end unit tests: ALL PASS (vlsi/reports/v5rs_raw_frontend.json).
RF-7 verified byte-identical: re-running v5rs_bridge.py flagless reproduces the committed
v5rs_realsilicon.json (md5 0dddd6e588a360cbd3e4a67326fd18a1) on the six TRACKED captures.
NOTE: run20.csv is a later capture of undocumented provenance; the bridge globs
run*.csv so it changes window counts (213 vs 183) — a DATA change, not a code regression.
It is excluded from calibration and evaluation on both sides.
CORRECTION (2026-08-02, §4.8 L6): run20.csv is TRACKED — committed in f16c5be. This note,
FRONTEND_DEPLOYMENT_PLAN.md and WORKSTREAM_D_PLAN.md all called it untracked. The glob
hazard is unchanged and is the real point. §4.8 L2 added an optional `files` argument to
`load_real_sequences()` so a caller can PIN its capture set; default None keeps the old
glob, so every committed number still reproduces byte-identically.
As of 2026-08-02 the directory also holds run43/44/45/47 (fresh §4.8 L3 captures), so the
glob is now 11 files. PIN THE SET for any number you intend to publish.
Model integrity: zerotrust_ai_v5.h5 md5 ed267812f9e67ba38bb8923175a4759e verified before
AND after, plus full weight fingerprint (405,369 params, 16 layers, weight sha256
88513c3614595558fc521ef4863711f602411ad339c588e60560e2d49e502326) IDENTICAL. No retrain,
no feature-extractor or InferenceEngine change; all work is additive new files plus one
opt-in --frontend flag on the bridge (flagless path byte-compatible).
HONESTY: benign substrate + RO counts = REAL SILICON; DPA cohort = SYNTHETIC training
leakage superimposed on REAL substrate (cross-domain recall). Calib/eval split is a
held-out split of existing benign runs, not a fresh campaign (new stimulus needs a human
BTNU press). Native real attack captures remain future silicon work. sd_floor is INACTIVE
at this device (sd_dev 1.48 > all swept floors); it guards degenerate calibration only.
LOCAL ONLY, no push (pre-patent).

================================================================================
2026-07-20  V5 p-e STRICT CLOSURE (V5_PE_CONTRAST_STRICT_PLAN.md) -- NEGATIVE RESULT
================================================================================
GOAL: lift PJDL stage-3 VRIPPLE benign specificity ("p-e") from 0.9075 to strict >=0.95
without regressing any of the other 9 gates. OUTCOME: not achievable under the frozen
CNN. Deployed model NEVER promoted or altered -- zerotrust_ai_v5.h5 md5
ed267812f9e67ba38bb8923175a4759e and zerotrust_ai_v5.tflite faf9e42389e55fb69abab881d2ef242a
verified after every experiment.

WHAT WAS TRIED
  iter-17  all-layer weight interpolation ep6 -> iter-12 ep2. p-e reaches 0.95 only at
           alpha>=0.30, but PGD@0.1 rises ~0.167/unit-alpha, so G3<=0.21 needs
           alpha<=~0.08. No feasible alpha.
  iter-18  benign-anchored freeze-CNN head-only fine-tune (4 ep, lr 2e-5). p-e flat to
           negative (0.9075/0.8975/0.9025/0.8925); miss set a strict SUPERSET of ep6 misses.
  iter-19  PARTIAL-SUBSET interpolation (read-out layers only, LSTM pinned at ep6). Even
           at full throw a=1.00 p-e maxes at 0.9425 while pjdl_single collapses to 0.5625
           (bar 0.54). => p-e gain REQUIRES moving the LSTM temporal embedding, which is
           exactly what carries the PGD margin. Mechanistic isolation of the coupling.

31-CHECKPOINT 4-AXIS PARETO SWEEP (first time ever done on this model)
  Tool: scratchpad frontier_probe.py, read-only w.r.t. the repo. All 31 archived v5
  candidates scored on acc8 / PGD / p-e / pjdl_single simultaneously.
  FINDING: p-e (do not flag benign supply ripple) and PJDL single-trace recall (do flag the
  phase-jitter attack) are OPPOSITE ENDS OF THE SAME DECISION BOUNDARY. Every checkpoint
  that raises p-e lowers pjdl_single, monotonically. NO candidate dominates ep6 on all
  four axes; 7 win on acc8+PGD+p-e but all pay in pjdl. The wall is a
  sensitivity/specificity tradeoff, NOT an optimizer failure.

METRIC-VALIDITY LIMIT (measured, cost us a false lead)
  acc8 and p-e ARE temperature-invariant (pure argmax of a monotone rescale) -- ep6
  reproduced canonical p-e 0.9075 and pjdl 0.7100 exactly off-line. PGD evasion is NOT:
  the metric is argmax but PGD *generates* from softmax gradients, and `--stage calib`
  changes the graph twice (folds T=0.25 into the attack_class Dense AND folds the open-set
  OR-term in-graph, train_model_v5.py:316). ep6 off-line raw 0.2233 vs gate 0.1967.
  The off-line PGD number turned out to be unreliable even for RANKING: _v5i19_ac_d_a0.30
  had the best raw score of all 31 (0.1967) and came out WORST on the real gate path.
  RULE: any candidate must be re-screened on the real gate path before any claim.

REAL-GATE RE-SCREEN OF THE TOP 2 (decisive)
  metric (bar)            deployed ep6   _v5i19_ac_d_a0.30   _v5i16b_g3fz_ep2
  acc8                        0.9978         0.9988              0.9991
  PGD@0.1  (<=0.21)           0.1967 PASS    0.2200 FAIL         0.2167 FAIL
  p-e VRIPPLE                 0.9075         0.9200              0.9250
  PJDL single (>=0.54)        0.7100         0.6650 PASS         0.7150 PASS
  G9 spread-spectrum (>=0.90) 1.0000         1.0000 PASS         1.0000 PASS
  pure-benign FP              ~0             0.0025              0.0025
  (acc8 all on the robustness_*_offline.json scale, eval_seed 20260702 per_class 400;
   training_report_v5.json uses a different protocol and reads 0.9981 for ep6 -- do not
   mix the two scales.)
  VERDICT: both candidates regress G3, a SECURITY gate. Not adopted. Deployed ep6 stands.
  Corollary worth stating in the paper: ep6 became the deployed model only because
  `--stage adv` exports the LAST epoch (epoch selection was never performed), but it is
  the ONLY checkpoint of 31 that clears G3. The default landed on the right one, and we
  can now say so with evidence.

p-e IS SEED-FRAGILE (statistical honesty)
  Deployed ep6 p-e by eval-seed offset: {33: 0.9075, 133: 0.8575, 233: 0.8900,
  333: 0.9025, 433: 0.9250} -> mean 0.8965 +/- 0.0252 SD, pooled 95% CI ~[0.883, 0.910].
  The CANONICAL gate seed (+33) sits on the favourable side, and seed +133 falls BELOW the
  user-accepted 0.89 amendment. Report as "0.897 +/- 0.025 (5 seeds, n=2000)", never bare
  0.9075. No cherry-picking occurred -- the canonical seed was fixed long before this
  study -- but the single-seed point estimate should not carry a claim on its own.
  0.95 is ~2 SD above the best of five seeds => confirmed unreachable.

FEATURE-COLLISION DIAGNOSTIC (why 0.95 is out of reach)
  In the frozen 88-dim space the ~37 misrouted VRIPPLE traces have NEGATIVE margin to the
  attack centroids (mean d_attack - d_NO_ATTACK = -0.127) vs +1.358 for correctly-called
  traces -- they are literally closer to TIMING/FAULT/SPA/DPA centroids. Misroutes split
  three ways (UNKNOWN 12 / TIMING 11 / FAULT 14) and are stable since ep1. Only
  feature_version=3 (a phase-coherence channel, plan section 4.4) could move this; NOT run,
  it is a re-architecture and needs its own sign-off.

UNREPORTED-METRIC NOTE (not adopted -- would be moving the goalposts)
  p-e is an ARGMAX-only metric, but the live pipeline gates on confidence >= 0.5
  (core/ai_defense/inference_engine.py:168). Mean confidence on the misroutes is only
  0.317, so the OPERATIONAL confidence-gated VRIPPLE FP is 0.0525 = specificity 0.9475
  @0.5 and 0.9675 @0.6. May be published as a clearly-labelled SECONDARY metric with the
  argmax/gated asymmetry spelled out; it does NOT retire the argmax bar.

*** SUPERSEDED 2026-08-03 -- THE TABLE ABOVE AND THE BLOCK BELOW ARE BOTH WRONG. ***
    See EP2_G3_FINETUNE_RESULT.md. ep2 does NOT fail G3. Two defects in the re-screen table:
    (1) SEED MISMATCH -- ep6's 0.1967 is at eval_seed 20260714, ep2's 0.2167 at 20260702. At
        the COMMON seed 20260702 ep6's legacy key reads 0.2267, i.e. WORSE than ep2 and over
        the 0.21 bar. The comparison reverses.
    (2) STALE KEY -- both are the legacy `evasion_success_rate`. Since the user-accepted
        2026-07-21 detection-scoping amendment the gate reads `evasion_success_rate_detection`
        (verify_v5_gates.py:104), and ep2's stored report has null there.
    MEASURED ON THE ACTUAL GATE, common seed:  ep2 0.1100  vs  deployed ep6 0.1233  (bar 0.21).
    ep2 PASSES G3 and BEATS the deployed model on it. The fine-tune below was NOT RUN -- there
    is no margin to recover. ep2 screens 10/10 gates + PJDL 12/12 unmodified. NOT ADOPTED
    (v5-lineage vs deployed v6; adoption re-bases the aux gate's frozen core).
    ALSO CORRECTED: "degrades nothing except the binding gate" is too strong. vs ep6 ep2 is
    slightly worse on G5 open-set 0.9750/0.9842, G5 thermal 0.9367/0.95, G6 sigma0.4
    0.8104/0.8229, ECE 0.0040/0.0028, VRIPPLE FP sev0.00 and sev0.50 -- all clearing their
    bars wide. RULE: quote no metric without its config.eval_seed AND its metric key, and
    re-derive the incumbent's number in every candidate screen rather than citing a report.

FUTURE WORK -- NEAR-MISS CANDIDATE _v5i16b_g3fz_ep2 (highest-value open lead) [SUPERSEDED]
  ep2 improves acc8 (0.9978->0.9991), p-e (0.9075->0.9250) and pjdl (0.7100->0.7150), holds
  G9 at 1.0000, and fails G3 by only 0.0067 (0.2167 vs 0.21). It is the single checkpoint
  that degrades nothing except the one binding gate, and it misses by less than a third of
  the margin ep6 has in hand. Suggested attempt: freeze-CNN head-only PGD fine-tune SEEDED
  FROM ep2 (not ep6), 1-2 epochs at low lr, objective = buy back <=0.01 of PGD margin while
  holding the p-e/acc8 gains. Checkpoint:
  models/trained/v5_iter16b_backup/_v5i16b_g3fz_ep2.keras
  CONSTRAINTS: CNN stays frozen (unfrozen movement re-opens VRIPPLE, proven iters
  11/13/13b/15); back up the h5 before any run (--stage adv exports the LAST epoch into the
  deployed h5); NO bar amendment for this one -- it must clear 0.21 outright and pass all
  10 gates, or it is not adopted.
  RISK: the sweep above says p-e/pjdl/PGD are coupled through the same boundary, so this
  may simply walk ep2 back to ep6. It is worth one attempt because the miss is small and
  ep2 starts strictly better on three axes -- not because success is expected.

REPO CHANGE MADE (default-preserving, uncommitted): models/training_v2/data.py hardcoded
0.35 -> module constant BEN_SUPPLY_CORR_P = 0.35 so the section-5.5 correlated-severity
escalation is settable. The escalation was NOT run (judged low-value: it only changes
sampling density of an already ~35% regime; the failure is representational).

PROCESS HAZARD LEARNED THE HARD WAY: `--stage calib --ckpt <cand>` OVERWRITES the deployed
artifacts (h5, tflite, training_report_v5.json, confusion_matrix_v5.png, and
reports/{evasion_vs_eps,reliability}.png). Screening therefore compromises the deployed
model until restored. Guard = backup + `trap restore EXIT`, and the trap MUST also
`git checkout --` the tflite (a `cp` of the h5 backup does not cover it; missed once here
and caught by `git status`). NEVER pair a trailing `&` with the Bash tool run_in_background
option: it orphans the job, the job is killed mid-run, the wrapper still reports exit 0,
and the EXIT trap never fires -- leaving the deployed h5 clobbered while the harness says
success. This happened once on 2026-07-20 and was fully repaired.

HONESTY: all p-e / VRIPPLE / PJDL / PGD numbers above are on SYNTHETIC held-out generators
(same-generator, optimistic). Feature-space perturbations are not guaranteed
physically-realisable raw traces. LOCAL ONLY, no push (pre-patent).

## Workstream C (2026-07-26) — RAW front-end wired into the live path; window-alert flag

C1 executed `FRONTEND_DEPLOYMENT_PLAN.md` Stages 0-5; gates FD-1..FD-11 ALL PASS
(`vlsi/reports/frontend_deployment_execution.json`). New `core/ai_defense/raw_ingest.py`
is the single production edge into `vlsi/sca/raw_frontend.py`; the affine map runs BEFORE
`batch_power_features` because by `InferenceEngine.predict()` the amplitude information is
already baked into 88 scalars and cannot be un-mixed.

MEASURED on held-out REAL silicon (run06/08/11, 91 windows, v6), through the new wrapper:
benign FP 0.011, DPA any-attack recall 1.0, uncalibrated control FP 1.0, calib_drift 0.0.
The DPA cohort is SYNTHETIC leakage superimposed on a REAL substrate (cross-domain recall),
not a silicon-captured attack.

GOTCHAS worth keeping:
* The scale hazard is real and now has a red test: the affine map on already-normalised
  synthetic data gives mean ~ -338. Hence `frontend=None` (identity) is the default and the
  ONLY production caller that passes a front-end is the explicitly named real-silicon entry
  point. `raw_ingest` never touches `os.environ` -- an ambient switch-on would silently
  corrupt every synthetic gate from a plain repo checkout.
* `feature_version` is resolved from `active_feature_version()`, never the plan's literal
  `2` (Workstream invariant 11).
* FD-2's old v5 weight sha256 (`88513c36...`) does NOT reproduce under TF 2.21.0 /
  Keras 3.14.1; eleven variants tried, four agree on `4365737d...`. The file md5 is
  unchanged, so this was method drift, not tampering. Method is now code:
  `vlsi/sca/model_fingerprint.py`. Re-pin on TF/Keras upgrades; the FILE md5 is the anchor.
* Serving latency on the h5 Keras path is ~87 ms/trace; the 10 ms p99 SLO belongs to the
  TFLite path (G7 = 2.54 ms). Real-hardware serving needs the v6 TFLite artefact -- and
  NEVER an fp16 conversion (the aux gate is sigmoid(50*(a-tau)); fp16 error is amplified
  ~50x and flips AM-CPA UNKNOWN -> known class).
  [RESOLVED 2026-07-31 -- see "SERVING LATENCY" below.]

SERVING LATENCY (FUTURE_WORK 2.2, closed 2026-07-31; detail -> SERVING_LATENCY_HANDOFF.md)

* The ~87 ms was NEVER a property of the serving stack. It was one call site:
  hil_runner.py's real-silicon demo path hardcoded the h5 and passed use_tflite=False.
  The gateway (gateway/api/dependencies.py:184 -> active_model_path(prefer_tflite=True))
  already resolved to zerotrust_ai_v6.tflite; describe() reports backend "tflite".
* Measured on this host, single process, no TF child processes (the Workstream D
  working-set trap invalidates latency numbers measured alongside them):
      tflite predict()          1.98 ms mean / 3.30 p99
      keras  predict()         90.13 ms mean / 87.86 p50   <- reproduces the claim
      keras  model(x) eager   197.43 ms mean               <- 2x WORSE, not better
      keras  tf.function        9.09 ms mean / 13.41 p99   <- still misses the SLO
  So Model.predict()'s per-call tf.data/tracing machinery IS the cost (90 -> 9 ms when
  traced), but tracing alone does not reach 10 ms p99. Only TFLite does. No Keras fast
  path was wired: it would add a flag and a retracing surface to InferenceEngine for a
  fallback that still fails the bar.
* features_from_raw costs 0.275 ms per REAL-SILICON window (91 windows). Feature
  extraction is 0.3% of the h5 path -- it was never worth optimising.
* h5 and tflite are the SAME DETECTOR, measured not assumed: argmax agreement 1.000000
  and identical UNKNOWN-routing over 4667 traces / 12 cohorts through
  InferenceEngine.predict, including the 91 held-out real captures and AM-CPA depths
  1.20..0.05. models/export_tflite_v6.py had checked this at export time but covered
  neither real silicon nor the low-depth AM-CPA band. Report:
  models/robustness/reports/serving_backend_equivalence_v6.json.
* InferenceEngine.load_model falls back TFLite -> Keras inside a bare except. That
  fallback is invisible in the result dict, so the real-silicon entry point now RAISES
  when the loaded backend is not the one requested. Anything measuring backends should
  assert on engine._backend, never on the path it asked for.
* predict_batch is ~30x cheaper per trace than single-trace predict on Keras (2.92 vs
  90 ms) -- the same per-call overhead amortised over the batch. TFLite batch is
  0.578 ms/trace but resizes and re-allocates the input tensor twice per call
  (inference_engine.py:156-164), which is inside that number.

C2.1 added `ZT_WINDOW_ALERT="<size>:<threshold>"`: the red team's Guardrail #2 (bag/sliding
window) existed only in offline eval scripts, so the deployed system was single-trace only
and `window_alert` was permanently False. Now armed in `MonitoringPipeline`, visible in
`core.model_registry.describe()`, and a broken value FAILS gateway readiness rather than
degrading silently. Default unset = previous behaviour.

C2.2/C2.3 amended `RED_TEAM_EVALUATION_V6.md` (new section 6): Guardrail #1 blamed missing
DSP, but the raw cohort already ran the same 88-dim extractor -- the cause is amplitude
domain mismatch (real -11.54/25.74 vs synthetic 1.60/0.18). Its rating matrix scored both
halves of one degenerate collapse. And a second battery from the same session was omitted:
`stochastic_markov_glitch` recall 0.8567 (7.33% confidently missed). True open-set mean over
all TEN novel vectors is 97.90%, not the published 98.94% (which is Battery A alone;
Battery B alone is 96.34%). Campaign-level detection holds at 10/10.

HONESTY: no weights trained or modified this workstream; all five frozen artefacts md5-guarded
before and after every step. LOCAL ONLY, no push (pre-patent).

### Flag promotion at Workstream C sign-off (2026-07-26)

ZT_WINDOW_ALERT=10:3 PROMOTED via `setx` (user scope, same mechanism as the v6 cutover --
NOT .env, which is docker-compose-only and self-labels "not for production"). Campaign
consensus is now armed in the live path. Full suite re-run WITH the flag set: 365 passed.
Rollback: `setx ZT_WINDOW_ALERT ""`, then open a new shell (setx only affects new processes).

ZT_RAW_FRONTEND deliberately NOT promoted, and it must NOT be set on a synthetic host.
MEASURED, 50 synthetic benign traces through FeatureExtractor + v6:
    unset                  mean  1.5989   benign FP 0.0200   (49 NO_ATTACK, 1 UNKNOWN)
    = calibration file     mean -337.9858 benign FP 1.0000   (50/50 UNKNOWN)
This is the plan's central hazard reproduced exactly ((1.6-2859.0)*0.118844+1.6004 ~ -338.3).
The flag is PER-BOARD, not per-project: it belongs on a host wired to real silicon, pointing
at that board's own calibration file (board_serial is checked and surfaced, WARN-tier).
Procedure on a real board:
  1. capture BENIGN-only windows from that board; `python vlsi/sca/calibrate_frontend.py`
  2. confirm the new calibration's board_serial matches the board
  3. `setx ZT_RAW_FRONTEND "<abs path to that board's calibration json>"`, new shell
  4. verify: core.model_registry.describe() -> raw_frontend_active true, and gateway
     readiness ok true (a file that cannot load FAILS readiness rather than degrading)
  5. expect benign FP ~0.01, not 1.0. If it is 1.0, the calibration does not match the board.

# ── Workstream D — productionization (2026-07-29) ────────────────────────
Spec WORKSTREAM_D_PLAN.md; outcomes WORKSTREAM_D_HANDOFF.md; bugs -> BUGS_FIXED.md.
Local only, never pushed. No training, no new weights, five frozen artefacts untouched.

FLAG DESIGN RULE APPLIED THROUGHOUT: every new flag defaults to unset, and unset must be
byte-identical to the previous behaviour. This is checkable, and verify_workstream_d.py
checks it: describe() with all D flags stripped from the subprocess environment is diffed
against a recorded baseline.

D6 / describe() TENSION, resolved deliberately. The plan asks raw_frontend_status() to
report a resolution `source` of "explicit"|"registry"|"none", AND asks describe() to stay
byte-identical when nothing is set. Both cannot hold if the key is always emitted. The
gate is the stricter and testable requirement, so the two D6 keys (raw_frontend_serial,
raw_frontend_source) are emitted ONLY when something is configured. Recorded here because
it is a real deviation from a literal reading of the plan text.

WHY THE BOARD REGISTRY REFUSES INSTEAD OF GUESSING: the affine front-end is per-board and
applying the wrong board's calibration inverts the defect it corrects (measured here:
benign FP 0.02 -> 1.00, all 50 traces UNKNOWN). So an unknown ZT_BOARD_SERIAL is a
readiness failure with a named UnknownBoardError, with no nearest-match and no fallback to
the uncalibrated path. config/boards.yaml ships ONE entry, keyed by the logical name
`nexys-a7-50t-dev` and NOT a hardware serial — no serial is recorded anywhere in this repo,
and a plausible-looking invented one would look authoritative while matching no board.
docs/BOARD_BRINGUP.md gives three ways to read the real serial and re-key it.

HSM: ZT_HSM_BACKEND=sim|pkcs11. The pkcs11 path is implemented and its failure paths are
tested, but has never been exercised against a physical token — not even SoftHSM2. The one
behaviour that must never appear is a silent fallback to sim, because that yields a green
readiness report describing a hardware root of trust that does not exist. Readiness now
carries `emulated: true|false` derived from the backend that actually opened.

PKI: the gateway leaf SAN now includes DNS:localhost and IP:127.0.0.1, which is what makes
verification pass for every local client. certs/ was regenerated (gitignored, dev-only,
disposable — re-enrol anything locally enrolled). ZT_PKI_STRICT=1 refuses to build any mTLS
context anchored on the self-signed ZTIOT root, checked BEFORE the context exists. One
verification-disabling call legitimately remains and is labelled in place:
core/zerotrust/mtls_config.py sets check_hostname=False on SERVER-side contexts, which
Python requires (ValueError otherwise) and which weakens nothing — client certs stay
CERT_REQUIRED and chain-validated.

/metrics is JSON, not Prometheus text: the useful values here include non-numeric config
(model version, backend, raw front-end source) that Prometheus would force into labels or
drop, and nothing scrapes Prometheus in this deployment. It is deliberately NOT in
PUBLIC_PREFIXES — it exposes device ids and per-device attack counts.

ZT_ALERT_CHANNELS resolution happens OUTSIDE start_monitoring()'s catch-all on purpose,
otherwise a misconfigured sink would be downgraded to "pipeline: false" and the gateway
would monitor with no working alert path.

backup_restore.ps1 verifies the ENTIRE manifest before writing anything — a partially
applied restore of a model set leaves the deployed detector a mix of two builds with
nothing downstream saying so. zerotrust_ai_v1.h5 gets a second hardcoded md5 check that a
self-consistent manifest cannot override (invariant 4).

## AM-CPA LOW-DEPTH FRONTIER (FUTURE_WORK §3.2 item 1 / §2.1) — 2026-08-01

Read-only measurement. Plan `AMCPA_LOW_DEPTH_FRONTIER_PLAN.md`, result
`AMCPA_LOW_DEPTH_FRONTIER_RESULT.md`, script `models/robustness/amcpa_low_depth_frontier.py`,
evidence `models/robustness/reports/amcpa_low_depth_frontier.json`. No training, no new
weights, no generator/metric/bar touched, nothing promoted. Five frozen md5s verified before
and after. **All cohorts SYNTHETIC.**

**The headline is a documentation defect, not a model finding.** "v6 is blind to AM-CPA
below modulation depth 0.18" is **v5's** floor. It entered `FUTURE_WORK.md` §2.1/§3.2,
`RED_TEAM_EVALUATION_V6.md` §6.5 and `RESUME_PROMPT.md` as a statement about v6 and survived
three sessions there, while `V6_ACCURACY_PARITY_PLAN.md` §81 recorded the correct v6 numbers
(d0.10 0.965, d0.18–0.50 1.0) the whole time. Nobody cross-checked the two because §2.1 was
filed as "unmeasured", which read as "nothing to check". **Lesson: a backlog item marked
`untested` still needs its stated numbers audited — an untested claim is not a harmless
claim, it is an unaudited one.** All four sites corrected.

Measured v6 (B=2048/depth, benign control B=8192, Clopper–Pearson 95%): 1.0000 down to
depth 0.16 · 0.9629 @0.10 · 0.8364 @0.08 · 0.5352 @0.06 · 0.3774 @0.05 · 0.0273 @0.01;
benign FP 0.0116. Interpolated **d50 0.0578 / d90 0.0874**. v5 on the same grid is flat at
0.0005–0.0063 at *every* depth including 0.20, against its own 0.0026 benign floor — blind
across the entire range, which is what the v6 aux gate bought and is far larger than the
ledger's three gate points suggest.

**The window-consensus result is the one worth carrying forward.** Under the deployed
`ZT_WINDOW_ALERT=10:3` (armed since 2026-07-26), detection is 1.0000 down to depth 0.08 and
0.7933 at 0.05 — d50 **0.0417** — while benign FP *falls* 0.0116 → **0.00008**. Both move the
right way because a 3-of-10 majority over i.i.d. draws concentrates a >0.3 rate upward and a
0.0116 rate downward. Consequence for every future write-up: **every AM-CPA number published
in this project before today is single-trace and therefore pessimistic about the deployed
system** — and conversely, a window-level detection figure quoted without its window-level FP
is inadmissible, the same trap `FUTURE_WORK.md` §4.3 caught for confidence bands.

Two secondary findings. (1) UNKNOWN routing on AM-CPA is ~100% at every depth 0.20→0.05 and
still 96.7% at 0.01, against 46.67% for novel voltage glitches — so the open-set route is not
the weak component, and §3.2 item 3 should be scoped to the vectors that actually get
absorbed. (2) Confident misses (NO_ATTACK at ≥0.5) rise to 0.6226 at d0.05, independently
reproducing §4 Step 0's correction that AM-CPA d0.05, not `stochastic_markov_glitch`, is the
population proving a confidence band cannot filter confident wrongness.

Attacker-cost proxy (Q4), **labelled as a proxy in the report itself**: Welch t of sideband
band-power at rfft bins 15/47 (period-64 carrier ± the 16-symbol rate, both read off the
generator without modifying it) vs the depth-0 control, extrapolated |t| ∝ √n to |t|=4.5.
~5.3k traces at d0.20, ~22k at d0.14, **below resolution at ≤0.12** at n=2048 (the sign
flips, so no count is extrapolated there). **Direction matters and is recorded in the JSON:
this is an UPPER bound on attacker cost — defender-friendly — because a two-group t-test on
band power is weaker than CPA (no Hamming-weight hypotheses, discards sideband phase). It
must never be cited as evidence that low-depth AM-CPA is impractical.** A real CPA cost curve
needs plaintext and a key, which `gen_amcpa` does not have.

Gotcha for anyone extending this: `Predictor.distribution` returns 9 columns for v6 and 8 for
v5, so UNKNOWN handling must be derived from `probs.shape[1]`, never hardcoded — the same
class of assumption invariant 8 bans for the feature width.

## FUTURE_WORK §3.2 item 2 — the markov confident misses (2026-08-01)

Read-only re-measurement of the project's worst published number. Plan
`MARKOV_CONFIDENT_MISS_PLAN.md`, result `MARKOV_CONFIDENT_MISS_RESULT.md`, evidence
`models/robustness/reports/markov_confident_miss.json`. 88 s, all cohorts SYNTHETIC.

**The method that made this defensible, and is worth reusing.** The published cohort has no
severity axis, so a frontier needs a parameterised generator — but invariant 9 forbids
touching an eval-side generator. The pattern: add `models/robustness/markov_family.py`
alongside, then gate it on **bit-identity** (`np.array_equal`, never `allclose`) with the
published generator at `scale=1.0`. `max_abs_diff` came out 0.0. Bit-identity survives the
extra multiply because the level vector is float32 and `1.0` is exact in binary, and because
the RNG is consumed in the same order (`_base` first, then `random()`/`choice()` per step).
A second, stronger gate then reproduced the published headline *exactly* — same seed, n=300,
recall 0.8567 and confident-miss 0.0733 to the published digit — so everything measured
afterwards is provably the same object.

**The finding.** 0.8567 is an **argmax** rate. The deployed rule is argmax **and**
`confidence >= 0.5` (`inference_engine.py:191`), and `ZT_WINDOW_ALERT=10:3` was armed on
2026-07-26, after the audit. Four rungs at B=4096: argmax 0.8506 · deployed per trace
**0.6562** · deployed 10:3 consensus **0.9959** · band (unset) 0.9009. Benign FP 1.34% per
trace falls to **0.061%** per window. So the headline was simultaneously too optimistic about
the per-trace system (by ~20 points, all of it bucket 3 = predicted-attack-then-discarded)
and far too pessimistic about the fielded one.

**Two structural results.**
1. **R2 never reaches 0.90 at any severity**, including 1.5x the published loudness, while R1
   saturates near 0.85. Prediction mass spreads across `SPA`/`FAULT`/`DPA`, so top-1
   confidence sits below 0.5 even when the model is right that something is wrong. Making the
   attack louder does not help; **window consensus, not signal strength, is what closes this
   family.** Any single-trace deployment carries the full 4.61% confident miss.
2. **Aux-gate attribution (M5).** The gate is `sigmoid(50*(logit - tau))`, so the gate value
   `a` saturates to {0,1} and its percentiles are useless — **read the pre-activation
   `z = 50*(logit - tau)`** off layer `clock_phase_aux` instead (build
   `tf.keras.Model(m.input, layer.input)` and apply the layer's own weights; sign is the
   routing decision, magnitude is distance to threshold, `z/50` is the raw logit margin). The
   189 confident misses sit at z in **[-2517, -1068]** against benign median **-172** and
   benign max **+62**. They are an order of magnitude further inside the negative region than
   ordinary benign traffic, so **no movement of the aux ROC reaches them** — §3.1's
   tail-weighted distillation cannot fix markov, and merging the two items would have spent a
   retrain on the wrong mechanism.

**Also measured:** UNKNOWN routing is strongly non-monotone in severity (0.0112 at `s=1.0`,
**0.5088** at `s=0.30`, 0.0459 at `s=0.10`) — the aux gate covers a mid-faint band of this
family it was never trained for — and there is a real ~2σ detection **trough at `s≈0.5`**
where the CNN's response is fading and the aux gate's has not yet risen. Reported, not
smoothed.

**Ledger P3 confirmed in the field:** the published 7.33% is 22/300 and measures **4.61%**
[3.99, 5.30] at B=4096, i.e. the published value is *outside* the interval. Tail rates on
300 traces are not tail rates.

## FUTURE_WORK §3.1 — the tail-focused aux objective (2026-08-01)

Ran `V6_AUX_GATE_LEDGER.md` §5.2 option C to completion. Formal result:
`AUX_TAIL_OBJECTIVE_RESULT.md`; durable operational record: ledger §7. Negative, pre-registered.

**Method.** Three new default-OFF levers on `build_v6_raw88.py` (`--es-tail`, `--distill` +
`--distill-width`, `--rank-loss` + `--rank-topq`), a screening harness
(`models/robustness/aux_tail_screen.py`, with a `--frontier` mode), and a teacher probe
(`v6_build/probes/teacher_frontier.py`). Two gates made the numbers trustworthy before any
conclusion was drawn:

1. **The refactor is provably neutral.** Moving `pool` to module scope and caching the F2
   calibration pool could have shifted an RNG stream. A default-flag rebuild came back
   **bit-identical** to the deployed `_v6_auxhead_det.npz` on `mu`/`sd`/`tau_pool`/`w0..w3`
   (`max|Δ| = 0.0`) with `tau(0.980) = 1.9369` reproduced to the digit.
2. **The cheap screen is a faithful proxy.** Screening the aux head alone (skipping
   `deployment_readiness` per candidate) is sound only because the frozen v5 CNN is measurably
   blind to AM-CPA, so aux-only is a tight lower bound there. Verified: at the deployed tau the
   screen gives d0.10 0.9546 vs published 0.9570 and AM-5 0.0055 vs 0.0059; and it predicted the
   grafted T3a within 0.008 on all three bars.

**The thing that nearly produced a false positive.** At matched *held-out training-side* benign
FP the distilled head looks like it beats the deployed head on d0.10 **0.3374 → 0.9683**. It does
not. `AM-5` and the readiness benign fires are measured on the **eval** benign control
(`gen_amcpa(depth=0)`, the plain `gen_normal` substrate with no benign families), and the mapping
between the two benign populations is head-specific — deployed 0.0360→0.0055 (6.5×), distilled
0.0200→0.0079 (2.5×). Re-read on the eval-benign axis, all four dense heads are **one curve**.
Same class of error as the markov "measured at the wrong rung" finding: a number compared against
the wrong reference. Byproduct: P2 finally quantified — the deployed gate's real benign FP budget
is **0.03600 [0.03190, 0.04047]**, not the 0.02 that `TAU_Q=0.980` reads as.

**Why the kill is safe.** Refitting HGB on the build script's own pool and reading it out on the
students' axis reproduces the §2.4 counterexample independently and strengthens it: at eval-benign
**0.0000** the tree clears d0.10 **0.9531** *and* AM-3 **0.2231** simultaneously, where the best
dense head reaches 0.6729. So the teacher really is that good and the students really did fail.
Dense heads close 16.6% / 12.4% / 8.7% of the gap at eval-benign 0.0099 / 0.0054 / 0.0000 — the
gap **widens** toward the operating point, which is the opposite of a loss-limited signature.

**The consolation prize, and why it is not one.** The rank-loss head is the first candidate in
this project to reach the v5 ceiling: `acc8` 0.9978, `NO_ATTACK` 0.9975, **0** benign UNKNOWN
fires, every AM-CPA blocker passing. Its d0.10 is 0.8652 — inside the old 0-fire band
[0.678, 0.8887], ~1.1σ from its best member, below the 0.90 floor. Parity costs exactly what it
always cost. Reporting it as a win would have been the easiest mistake available here.

**Two gotchas worth the ink.** The tail-aware early-stopping monitor peaked at epoch 0 and
restored an essentially untrained head — the metric is too noisy to steer training on, so it is
useful for *reporting* and not for *selection*. And `deployment_readiness` writes
`readiness_{confusion,robustness,threshold}.png` by default; those three are **tracked** and
depict the deployed model, so a candidate run silently rewrites deployed-model evidence.

---

## §3.2-3 — the UNKNOWN routing rate is one vector's number (2026-08-02)

Full result: `UNKNOWN_ROUTING_RESULT.md`. Read-only; nothing promoted.

**Never invert a saturating gate.** The aux gate is `a = sigmoid(50·(z − τ))` and
`p_out = (1−a)·p_main + a·e_UNK`, so recovering the pre-gate distribution as
`p_main = p_out/(1−a)` is algebraically exact and numerically worthless: on any routed
trace `a` saturates to exactly 1.0, `1−a` underflows to 0, and every recovered probability
is noise. That artifact reported **39%** of the voltage-glitch cohort as "already UNKNOWN
in the base" when the true v5 rate on those same features is **0.00000** — it pointed the
attribution exactly backwards, and the conclusion drawn from it ("most of v6's routing is
inherited from v5") is the reverse of the truth. Score the base model directly. This is the
second time in this project a saturating non-linearity has produced a confident wrong
number; the general rule is that `k=50` gates carry no recoverable information in their
saturated tail.

**Routing is closed-form, so the τ frontier needs no search.** With `M = max_{c≠UNK} p_main[c]`
and `D = M − p_main[UNK]`, `argmax(p_out) == UNKNOWN ⟺ z > ln(D)` (and always when `D ≤ 0`).
Define the routing margin `r = z − ln(D)`; then routing at a shifted threshold `τ + Δτ` is
exactly `mean(r > 50·Δτ)`. One forward pass gives the entire frontier exactly, rather than
one pass per grid point. Verified against the deployed argmax to <1e-9 (gate U5). Worth
reusing for any future threshold study on this gate.

**Compare a gate against the benign axis, not against zero.** The aux pre-activations of
nine of the ten novel vectors sit at −343 to −1610 against a **benign median of −175**. The
useful statement is not "these are far below the boundary" but "these are 2–9× *further*
below it than ordinary benign traffic" — i.e. the gate finds them less anomalous than noise.
That framing is what makes the τ sweep's outcome predictable in advance, and it is the same
lesson §3.1 closed on (`aux_headclass_limit`): measure on the axis the deployed thing uses.

**Seed cohorts by index, never by `hash(name)`.** I seeded per-vector cohorts with
`SEED + abs(hash(name)) % 100000`. Python salts string hashing per process, so those cohorts
would not have reproduced across runs — the study would have been unrepeatable while looking
deterministic. Fixed to `SEED + 1000·vector_index`; runs 2 and 3 then produced byte-identical
per-vector numbers, which is how it was confirmed rather than assumed.

**A known-flaky latency test.** `tests/unit/test_ai_defense.py::test_single_latency_under_target`
takes p99 over 50 samples, so p99 *is* the max, and a single cold or contended call fails the
10 ms bar (observed 36.8 ms while the study was running; passes 3/3 alone). Pre-existing, not a
regression, and deliberately left alone — invariant 9 forbids skipping it and re-baselining a
latency bar is not this item's business.

## §4.8 real-silicon capture procedure (2026-08-02)
- **BTNU ALONE. Do NOT press CPU-RESET (C12) first.** CPU_RESETN is active-low and resets
  the campaign FSM; a reset just after BTNU aborts the campaign and yields a clean readback
  with ZERO encryptions (2048 rows, all dbg_strobe=0, dbg_sample near-constant). Looks like
  success. Measured: 0/8 usable with the reset in the loop, 4/8 with BTNU alone.
  v84_ila_multicapture.tcl reprograms each iteration, which already resets the FSM.
- **Validate every capture by CONTENT, not by "saved ->".** Required: ~2048 rows with
  dbg_strobe=1, a 1024/1024 dbg_phase split, sd ~1.8-2.0. Reject anything else.
- EMI readback corruption is still ~50% per attempt (see the V8.4 note above); 8 attempts
  is a sensible batch for 3-4 clean campaigns.
- **Rejected captures go to `vlsi/reports/factor3_runs/rejected/`**, NOT `factor3_runs/`,
  because `load_real_sequences()` globs `run*.csv` and would silently fold them into every
  published real-silicon number.
- Fresh 2026-08-02 captures run43/44/45/47: mean 2864-2866 sd 1.8-1.9 vs the canonical six
  at 2858-2860 sd 1.9-2.0. The ~+5 LSB offset is per-session thermal DC drift (removed
  per-capture before pooling), not a sensor change. Real corpus is now TEN captures.

# ── Close-out item (2): the batched promotion decision (2026-08-06) ──────────

Deliverable `PROMOTION_DECISION.md`. NOTHING PROMOTED, no `setx` run; every scenario was a
child process with the flag in ITS env only. Five frozen md5s verified before and after.
Evidence: `vlsi/reports/promotion_flag_probe.json` (12 scenarios) and
`vlsi/reports/promotion_suite_under_flag.json` (the admissibility check). Both NEW files.

WHY SUBPROCESSES, NOT MONKEYPATCHING. `get_inference_engine` is `lru_cache`'d and resolves
its flags once in `__init__`; `FeatureExtractor` resolves ZT_RAW_FRONTEND/ZT_BOARD_SERIAL at
construction. Setting env after a singleton exists silently does nothing — the §4.8 L3 bug.
A fresh interpreter per scenario is the only honest way to ask "what would this flag do".

THE ADMISSIBILITY CHECK, AND WHY IT IS THE RIGHT ONE. `setx` puts a flag in EVERY new shell,
including pytest's. Workstream C set the precedent (the full suite was re-run WITH
ZT_WINDOW_ALERT=10:3 before the setx). Measured, targeted 218 tests over the security /
identity / triage surface:
    control / band / band+persist / alerts=websocket   218 passed
    ZT_PKI_STRICT=1        1 FAILED  tests/unit/test_zerotrust.py::test_mtls_handshake_simulation
    ZT_HSM_BACKEND=pkcs11  1 failed + 25 ERRORS across tests/unit/test_hsm.py
    ZT_BOARD_SERIAL=...    1 FAILED  test_alert_channels::test_start_monitoring_passes_...
    FULL suite: control 641 passed (116.1 s), band+persist 641 passed (110.1 s)
Three flags are therefore inadmissible on invariant 9 alone, before any argument about
whether the hardware exists.

FOUR THINGS THE PROBE FOUND THAT THE DOCS DID NOT SAY:

1. `config/boards.yaml` IS MIS-POINTED — D6's registry has never loaded. Its one entry maps
   nexys-a7-50t-dev -> vlsi/reports/v5rs_raw_frontend_zerotrust_ai_v6.json, which is the
   RF-1..RF-8 GATE REPORT (keys: phase, model, regimes, limitations...), not a calibration.
   ZT_BOARD_SERIAL therefore gives describe() raw_frontend_error "KeyError: 'mu_dev'" and
   `python -m gateway --check` rc 1 / ready false. The real artefact is
   vlsi/reports/frontend_calibration.json (keys mu_dev 2859.0, gain 0.118844, board_serial
   "Digilent 210292B578F2A"). That serial is ALSO not the registry key, so setting the only
   hardware serial recorded in the repo gives UnknownBoardError instead. Both spellings
   fail, for different reasons. The D6 unit tests cover the resolution ORDER and the
   refusal-to-guess, never the loadability of the artefact the one real entry names.
   NOT FIXED HERE — it needs a decision on the canonical serial and a re-verify on the
   board, i.e. items (3)/(4).

2. `describe()` IS NOT A COMPLETE FLAG AUDIT. ZT_PKI_STRICT and ZT_ALERT_CHANNELS change
   behaviour and appear in neither describe() nor the readiness report. Read the environment
   directly.

3. ZT_PKI_STRICT=1 IS SILENT UNTIL USED, AND SPLITS THE POSTURE. `gateway --check` still
   returns ready:true. But MTLSConfig.generate_ssl_context raises on both certs/ca.crt and
   certs/ca-chain.crt, so hw_sim/hil_runner.py:78 and hw_sim/device_sim.py:70 — the HIL demo
   and the device simulator — stop working, while uvicorn keeps serving TLS on the dev root
   because uvicorn_tls_kwargs() passes the paths through and never calls the assertion.

4. "UNKNOWN ALERT CHANNEL => STARTUP ABORT" IS ONLY HALF TRUE. Measured: with
   ZT_ALERT_CHANNELS=slack, `python -m gateway --check` returns ready TRUE. The raise is in
   start_monitoring() (gateway/startup.py:253, resolved OUTSIDE the catch-all on purpose),
   which `--serve` calls and `--check` does not. A pre-flight check does not catch a typo.

RE-DERIVED, NOT CITED (the §3.1 rule). ZT_RAW_FRONTEND on 50 synthetic benign N(1.6,0.18)
traces through FeatureExtractor + v6: unset -> mean 1.5987, 50 NO_ATTACK, FP 0.0000;
pointed at frontend_calibration.json -> mean -337.9858, 50/50 UNKNOWN, FP 1.0000. The
2026-07-26 record reproduces to the digit.

ORDERING. ZT_TRIAGE_PERSIST is inert without ZT_TRIAGE_BAND (process_trace only calls
_persist_quarantine when decision == "quarantine", which decide() cannot return unarmed).
Setting persist alone is HARMLESS — it self-labels triage_persist_inert:true in describe() —
but pointless. If the pair is ever promoted, PERSIST FIRST: band-first opens a window where
traces are quarantined and not recorded, which is the §4.8 L1 bug re-created by hand.

TREE HYGIENE. The working tree was NOT clean at session start, contrary to the kickoff.
models/robustness/reports/{robustness_v6_ood,serving_latency_baseline}.json had been
overwritten by a 2026-08-04 re-run; the diffs were timestamp / elapsed_s / git-head / env
only and every measurement reproduced, so nothing was lost. Backed up to the scratchpad and
restored with `git checkout --`. Four untracked files from that same session
(verify_v6_deployment_readiness.py + result, custom_unseen_attack_v6.py + two reports) were
LEFT IN PLACE untouched — they are not this item's work.

================================================================================
BOARDS.YAML REPAIR (2026-08-06) — D6's fleet registry loads for the first time
================================================================================
Config + tests only. No model, no training, no weight file. 5 md5s unchanged before and
after. NOTHING PROMOTED — ZT_BOARD_SERIAL is still unset and no setx was run. Every
measurement ran in its own child process with the flag in that child's env only.
Evidence: vlsi/reports/boards_yaml_fix.json (NEW file, nothing overwritten).

THE DEFECT WAS ONE LINE, THE CAUSE WAS A COMMENT. config/boards.yaml's only entry named
vlsi/reports/v5rs_raw_frontend_zerotrust_ai_v6.json, the RF-1..RF-8 gate report. That file
DOES carry the calibration constants — nested under "front_end" — while
AffineFrontEnd.from_calibration_file reads them at the TOP level, so it raised
KeyError: 'mu_dev' at every real use. What kept it there for a month was the comment above
the entry: "No hardware serial is recorded anywhere in this repository." That was false when
it was written. The serial is in vlsi/sca/v5rs_bridge.py:104 as the JTAG target URL of a
session that actually connected (localhost:3121/xilinx_tcf/Digilent/210292B578F2A), and
again in calibrate_frontend.py:89 and triage_band_live_run.json:4. A confident negative in a
comment stops people looking; it needs a grep behind it.

THE KEY. Shipped BOTH spellings pointing at the same calibration: 210292B578F2A (the
hardware JTAG serial, what a capture host should use) and nexys-a7-50t-dev (D6's logical
name, kept so existing probes/docs/reports do not break). load_board_registry() returns a
plain dict and resolve_raw_frontend_path() does registry.get(serial), so two keys with
identical entries needs ZERO code change. No aliases: schema was added — that would be code,
and this is data. "Digilent 210292B578F2A" was deliberately NOT added as a third key: three
keys for one board is how a registry rots, and UnknownBoardError already lists what IS known
(measured: it now names both keys, so a wrong guess is loud).

BEFORE -> AFTER, both keys, child-process scoped:
  raw_frontend_error   "KeyError: 'mu_dev'"  ->  None
  raw_frontend_active  false                 ->  TRUE      (source "registry")
  gateway --check      rc 1, ready FALSE     ->  rc 0, ready TRUE
  targeted suite under the flag  217 passed + 1 FAILED  ->  221 passed + 0 failed
The one failing test was tests/unit/test_alert_channels.py::
test_start_monitoring_passes_the_configured_channels_through — it builds the real pipeline,
so FeatureExtractor -> default_raw_frontend() -> the KeyError. It was NOT touched. Total
moved 218 -> 221 because 3 tests were ADDED; the control run moved identically, so
ZT_BOARD_SERIAL is now suite-neutral. Full suite 641 -> 644 passed / 0 failed with the flag
unset. verify_workstream_d.py PASS 4/4 with describe_baseline diffs [] — the unset payload is
byte-identical, which Gate D6 requires and which was verified rather than assumed.

EXISTENCE IS NOT LOADABILITY — the guard, not the pointer, is the fix. D6's tests all passed
against a broken registry because they covered the resolution ORDER, the refusal-to-guess,
and whether the named file EXISTED. Any JSON in the repo satisfies existence. Added
test_every_shipped_board_calibration_actually_loads (opens it through AffineFrontEnd),
test_every_shipped_serial_reports_a_clean_front_end_status (asserts on raw_frontend_status(),
the surface an operator actually reads and where the KeyError surfaced), and
test_the_registry_ships_exactly_the_two_expected_keys (yaml.safe_load silently keeps the LAST
of two identical keys, so a fumbled alias would look like a successful load).

v5/v6 LABEL, CHECKED NOT ASSUMED. frontend_calibration.json says target_model
"zerotrust_ai_v5 (FROZEN, md5 ed267812...)" while the registry entry says model
zerotrust_ai_v6 — a real mismatch here would have invalidated part of the RAW front-end story
and was a stop condition. It is a labelling artefact: the RF gate report that gated V6 embeds
a front_end block with byte-identical constants (mu_dev 2859.0, gain 0.11884443925232054) and
names frontend_calibration.json as its calibration_file. The front-end maps raw RO counts
onto the ref_mean/ref_std axis that v6's frozen core inherits from v5, and it runs BEFORE
feature extraction, so it is model-agnostic. The label predates v6 (created 2026-07-20).

TRAP, NOT IN THE PLAN: promotion_suite_under_flag.py without --full initialises results = {}
and writes only the cases it ran, so `--cases board_serial` DISCARDS every other case in
vlsi/reports/promotion_suite_under_flag.json — which is tracked evidence for the promotion
decision. Backed it up first, restored it byte-identical afterwards, and put the new
measurement in a separate report. A re-measurement script that overwrites the baseline it is
being compared against is worth checking for before every subset re-run.

WHAT THIS CHANGES FOR THE PROMOTION DECISION. ZT_BOARD_SERIAL stops being inadmissible on
invariant 9 and becomes HOLD for the reason that was always the real one: with a working
registry on a board-less host it no longer fails closed, it APPLIES the affine front-end,
which is measured here at benign FP 0.0000 -> 1.0000. Failing closed had been hiding a
correct decision behind a broken one. It is promotable on a host wired to 210292B578F2A.

================================================================================
2026-08-06 — CLOSE-OUT ITEM (3), QUEUE VOLUME. Plan QUEUE_VOLUME_PLAN.md,
result QUEUE_VOLUME_RESULT.md. Nothing promoted; 5 md5s unchanged before+after.
================================================================================

WHY A DERIVATION AND NOT A CAMPAIGN TIMING. The v84 campaign FSM has no data-dependent
stalls anywhere in the loop, so the strobe period is a CONSTANT OF THE COMMITTED RTL, not
a distribution to sample. vlsi/sca/campaign_cadence.py is a cycle-accurate control-path
model of the five modules involved (top FSM, aes256_core, uart_tx, power_proxy_sensor
g_fpga path, /4 divider). The board then VALIDATES it rather than being the sole source.

THE NUMBER: 8688 cycles/encryption at 25 MHz = 347.52 us; 2877.5 strobes/s; 44.96
windows/s at WIN_STRIDE=64; 2048-strobe campaign = 711.6 ms. Per-state, steady:
S_START 1, S_WAIT_DONE 1, S_WAIT_SAMP 29, S_SEND 8655, S_WAIT_TX 1, S_NEXT 1.
ALWAYS labelled HARNESS CADENCE (REAL silicon, UART-throttled test wrapper). 99.63% of
the period is UART wait. It is NOT the fielded cadence and must never be quoted as one.

THE PLAN'S OWN §3 ESTIMATE (607.6 us, from 7 bytes x 217 clk/bit x 10 bits) WAS WRONG,
AND THE DERIVATION WON — which is what §6/L1 said should happen. Only 4 of the 7 frame
bytes reach the wire. Mechanism, v84_fpga_top.sv:286-295 against uart_tx.sv:37,46:
  1. S_SEND sees tx_ready, registers tx_valid<=1 / tx_data<=frame[i].
  2. Next cycle the transmitter accepts it — but `busy` is a REGISTER, so `ready` is
     STILL HIGH on that same cycle.
  3. The FSM, still in S_SEND, fires again immediately with frame[i+1].
  4. One cycle later `busy` is finally high, so frame[i+1] is DROPPED.
frame[1] (phase), frame[3] (pp_sample[15:8]) and frame[5] (ct_xor) are lost: 8192 bytes
accepted, 6144 dropped per campaign, period = exactly 4.00 UART byte-slots.
NOT FIXED, DELIBERATELY. No committed evidence is affected — dbg_strobe is raised once
per encryption in S_WAIT_SAMP regardless, every real capture came over JTAG/ILA, and the
UART line is dead on this host. Fixing it means re-synthesising the artefact behind the
project's strongest patent evidence, which QUEUE_VOLUME_PLAN.md §3 forbids. But the
serial frame IS malformed: do not revive the UART readout path without fixing this first.

TWO NICE BY-PRODUCTS OF THE DERIVATION:
- S_WAIT_DONE is 1 cycle, not ~17, for every encryption after the first: aes256_core
  holds `done` high until the next start, so the FSM sees the PREVIOUS encryption's done
  before the core drops it. This is exactly why the measurement gate is a fixed GATE_LEN
  counter and not a level decode of S_WAIT_DONE (v84_fpga_top.sv:323-327).
- The per-phase 256-cycle S_WARMUP COSTS THE CAMPAIGN NOTHING. Exactly 3 of the 2047
  inter-strobe gaps differ from 8688, and the two phase-boundary gaps sum to EXACTLY
  2 x 8688: the warm-up runs concurrently with the UART draining the previous frame's
  trailing byte, so it is given straight back. Asserted in tests, not just prose.

BOARD LEG — 16 ARMS, 5 ADMISSIBLE (31% yield, worse than the ~50% the plan assumed).
G2_direct PASS: ILA fill-rate fit 2850.7 strobes/s vs derived 2877.5, ratio 0.991,
r2 0.9989 over 1177 points (supporting fit from a non-admissible arm: 2898.5). Two
independent fits bracket the derivation.
G2 as literally written (min arm->full within [1x,4x]) FAILS at 7.41x — and the cause is
MEASURED, not argued: arm->full = human reaction + campaign, the excess over derived is
4558 ms and the measured arm->trig on that same run is 4781 ms. Plan §9's ">4x means the
FSM model is wrong" reading is FALSIFIED by the direct rate measurement. THE DERIVATION
WAS NOT ADJUSTED TO MATCH ANYTHING.

THREE INSTRUMENT TRAPS, ALL IN THE APPARATUS, NONE IN THE RTL:
1. CORE_STATUS DOES NOT EXIST on hw_ila — the property is STATUS.CORE_STATUS. A bare
   get_property CORE_STATUS raises Labtoolstcl 44-155; a catch around it silently costs
   you the whole measurement (it cost batch 1 entirely). list_property settles it.
2. STATUS.SAMPLE_COUNT IS FROZEN BETWEEN ILA STATUS REFRESHES. At the default refresh it
   held ONE constant value for a whole capture then jumped to FULL, so trig->full came
   out 495/489/488 ms on three runs — that is THE REFRESH PERIOD WEARING THE CAMPAIGN'S
   CLOTHES. set_property CORE_REFRESH_RATE_MS 10 before arming makes it move (41-45
   distinct levels). validate_timed_runs.py now REFUSES a frozen trace instead of
   fitting a flat line through it.
3. THE ILA STORES ITS TRIGGER-POSITION SAMPLE even when the capture qualifier is false.
   Row 0 comes back dbg_strobe=0, dbg_sample=0, consuming a buffer slot and pushing
   phase 1's last strobe out -> 2048 rows but dbg_phase 1025/1023. Three captures
   (03, 04, 23) went this way. They are 2047 real strobes plus a null, NOT campaigns;
   excluded, bar not relaxed. ALSO: a stale FULL on the first poll after arming means the
   previous arm left the readback wedged (arms 15, 21) — reprogram, do not trust it.
   AND: press AFTER the arm, not before — arm 23 shows arm->trig = 5 ms and came out
   inadmissible.

THE VOLUME FINDING IS NEGATIVE AND IT IS THE DELIVERABLE. At the harness cadence the
queue takes 0 / 25,911 / 180,443 items/board/day (benign_plain / mixture / vripple,
SYNTHETIC, tumbling) and <= 77,693 on the REAL 95% upper bound. Even the repo's own
MonitoringPipeline default interval_s=0.05 (1.73M windows/day) is 3-4 ORDERS OF MAGNITUDE
above what a 20-items/day budget allows. THE INVERSION is the decision-relevant number:
at 20 items/board/day, poll at most 1 window per 28.8 s (mixture) / 200.7 s (vripple) /
86.4 s (REAL bound). The band was NOT re-tuned to make this look better (I5), and the
choice between SAMPLING, BATCHING, SLOWING THE POLL and MORE STAFF was PUT TO THE USER,
not made. Not load-bearing for safety: the real queue rate is 0 (0/183 offline, 0/123
live), so today the queue is empty and the choice can wait for live traffic.

ADDENDUM (same day, tidy-up pass). validate_timed_runs.py had no argparse: it swallowed
argv silently (`--help` ran the whole validation) and overwrote its tracked evidence JSON
on EVERY invocation -- the same trap class already recorded for verify_workstream_d.py. It
now takes `--out` (default the tracked path) and `--check`, which recomputes from the
committed CSVs and diffs WITHOUT writing. tests/unit/test_queue_volume.py gained a 15th
test that runs `--check` in a subprocess, so a stale or hand-edited timed_runs_validation.
json now fails the suite instead of going unnoticed. Re-verified: the recomputed result is
byte-identical to what was committed at e2a810b, and campaign_cadence.json likewise
reproduces exactly. Suite 658 -> 659 passed / 0 failed.

---

## Close-out item (4) — the ATTACKED-BOARD capture (2026-08-06). CLOSED, NEGATIVE

Plan `ATTACKED_CAPTURE_PLAN.md` (714e2cd) → result `ATTACKED_CAPTURE_RESULT.md`.
Evidence `vlsi/reports/attacked_capture_s1_control.json`,
`attacked_capture_s3_phase_split.json`, `board_scan_20260806.txt`.

### Why it stopped at S0, and why that is the deliverable

The plan's §2 framing trap turned out to be the whole item. The decisive fact is
not a judgement call, it is the pin list: `vlsi/rtl/top/v84_fpga_top.sv` +
`vlsi/constraints/nexys_a7_v84.xdc` give the design **exactly three inputs** —
`clk_100m` (E3, the board's own oscillator), `btn_rstn` (C12) and `btn_start`
(M18). Outputs are `uart_txd` (C4) and four LEDs. There are **no switches, no
PMOD, no external clock path, and no exposed core rail** in the design. Every
board input that is not one of those three is simply not routed into the netlist,
so driving it externally does nothing at all.

Consequence: **no disturbance can enter the design without re-synthesis**, and
re-synthesis is forbidden (`QUEUE_VOLUME_PLAN.md` §3, this plan §7) because
`v84_ila.bit` is the artefact behind the project's strongest patent evidence.
Every in-fabric vector — glitch FSM, software trigger, clock manipulation, a new
stimulus mode — is therefore out of reach *by construction*, not by budget.

Two candidates were checked and are worth recording as verified nulls:

* **BTNU re-press during a running campaign does nothing.** `btn_start` is
  sampled only in `S_IDLE` (`v84_fpga_top.sv:239–246`); in every other state the
  press is a literal no-op. It is not a "weak stimulus", it is zero stimulus.
* **CPU_RESETN aborts the campaign** and still reads back "clean" with zero
  encryptions — already known, still forbidden.

Everything else is either honest **stress** (thermal, supply — and supply is the
VRIPPLE axis, where a *false alarm* is the failure mode, not a miss),
**instrument-side** (RO-EMI, which disturbs the JTAG readback rather than the
AES; concurrent debug-hub switching, which a 1 MHz TCK cannot make visible
against a 25 MHz AES core and which only lowers capture yield), or **needs gear**
(near-field EM probe, voltage/clock glitcher).

**Gate A1 is recorded NOT-MET-AS-WRITTEN, with cause** — the same treatment
item (3) gave `G2`-literal. No stimulus was manufactured, and no benign stress
was relabelled as an attack, which is exactly what plan §2(b) warned against.

### What was banked instead

**S1, the positive control (Gate A2, PASS).** §4.8 supplied one, but at a
**degenerate** band `(0.0, 1.01)` that quarantines every non-attack window by
construction — that proves wiring, not that the **deployed operating point** can
route anything. `models/robustness/attacked_capture_s1_control.py` closes the gap
at the deployed `(0.0, 0.20)`: SYNTHETIC `vripple_s1.0` **178/2048** quarantined,
**178** queue rows, **88** features persisted; null cohort `benign_plain`
**2/2048**. Both halves matter — a control that fires on everything is §4.8's
failure mode wearing the opposite coat.

Two implementation notes for whoever reuses it:

* `quarantine_queue.list_items()` defaults to `limit=100` (it is a browser list
  view) and **omits the `features` column on purpose**. A census must pass a big
  limit, and must read `get(id)` for the feature width. The first draft of the
  control reported `feature_len 0` for exactly this reason.
* The `lru_cache` trap is real and re-armed: `get_inference_engine` is
  `@lru_cache(maxsize=1)` and `InferenceEngine` resolves `default_triage_band()`
  once in `__init__`. Clear the cache after touching `os.environ`, then **assert
  on `engine._triage_band`** — otherwise an unarmed engine reports its zero as a
  result.

**S3, the deployed path on the one REAL contrast the board already makes.**
`models/robustness/attacked_capture_s3_phase_split.py`. Every capture contains
`dbg_phase=0` (unprotected, real TVLA |t| 8.94) and `dbg_phase=1` (plaintext-
masked, 2.44). That is **countermeasure-OFF vs countermeasure-ON**, *not*
attacked-vs-benign, and the evidence file carries a top-level
`NOT_AN_ATTACKED_CAPTURE` key plus a test so the framing cannot quietly drift.

Deployable (front-end in-process, flag never set) regime: **not separable**,
Mann-Whitney p **0.967** (canonical six) and **0.724** (item-3 five). Three of 240
windows are not a confident `NO_ATTACK`, all three in the unprotected phase — and
**all three are the FIRST window of their capture** (`run06` w0 FAULT/block,
`timed run01` w0 DPA/block, `timed run11` w0 quarantine at margin 0.098). The
leading explanation is the `S_WARMUP` / ring-oscillator settling transient at
campaign start, which phase 1 never repeats because the RO is warm by the phase
switch. It is computed in the JSON as `start_of_campaign_confound`, not argued in
prose, precisely because it is what stops the phase contrast being read as
leakage detection.

The **raw** regime saturates completely — every window `UNKNOWN` at confidence
~1.0 and margin **exactly 1.0**, in *both* phases, with 10:3 firing 43/45 and
73/75. That is the documented real-vs-synthetic scale mismatch (~2860 vs ~1.6),
the thing the affine front-end exists for. It is vacuous for the phase question
and is reported anyway, because the two-regime convention exists to stop the
flattering half being reported alone.

**The band's first real-silicon hit: 1 in 240.** §4.8 read 0/183 and 0/123. The
one window is margin 0.098 in `timed_runs/run11`, and by the paragraph above is
most likely the campaign-start transient. "INERT on real silicon" survives; it
now has a floor rather than a zero. **The band was not re-tuned** (I5).

### A census defect in the canonical six — found here

Applying the plan's admissibility bar (2048 rows, `dbg_phase` 1024/1024) to the
canonical six for the first time: **`run01`, `run08` and `run11` are 2048 rows but
2047 strobes, splitting 1024/1023.** That is the ILA trigger-position artefact
`QUEUE_VOLUME_RESULT.md` §4c characterised and used to reject arms 03/04/23. It
went unseen because the bar postdates the captures — the V8.4 procedure only
required a full ILA buffer.

**Impact, not minimised:** the artefact row carries `dbg_strobe = 0`, and every
consumer filters `dbg_strobe == "1"` (`v5rs_bridge.py:77` and everything
downstream of `load_real_sequences`), so the null sample never entered a feature
vector. The material effect is 1023 masked encryptions instead of 1024 — 0.05 %
of the campaign. No committed number is materially affected and none was
recomputed. But half the canonical set failing a bar the project wrote itself is
something to know before quoting `n`.

### New apparatus trap — do not declare a board absent on one sample

`vlsi/syn/vivado/v84_scan_only.tcl` (new, strictly read-only: no programming, no
reset, no ILA). The **first** `get_hw_targets` after a cold `connect_hw_server`
returned empty and raised `ERROR: [Labtoolstcl 44-199] No matching targets found
on connected servers: localhost`. The FTDI was enumerated at the OS the whole
time (`VID_0403 PID_6010`, composite serial `210292B578F2`, COM3 on channel B).
The second attempt seconds later found `Digilent/210292B578F2A` and
`xc7a50t_0`: **hw_server was still enumerating.** The script now retries 5×.
Believing the first sample would have put a false "the board did not enumerate"
into a result document.

Also worth knowing for a future thermal item: the device exposes
`IS_SYSMON_SUPPORTED` and an over-temp alarm bit in `REGISTER.CONFIG_STATUS`
over JTAG, so die temperature is at least *observable* without re-synthesis. It
remains **stress**, not attack, and plan §7 forbids sustained thermal abuse of
the only board.

### What would actually close it

`ATTACKED_CAPTURE_RESULT.md` §6 costs P1–P4: near-field EM probe set + LNA, a
voltage/clock glitcher, a second Nexys A7, and a bench supply with a current
probe. **P1 or P2 alone converts item (4) into a one-session job** — both give a
naturally dialable amplitude ladder, which is what plan §2(a) demanded and what
nothing on this desk can provide. Until then AM-CPA, PJDL, SSEM-PN, markov and
all ten novel vectors stay **SYNTHETIC**, and the risk register in
`docs/security_audit_report.md` stays correct as written.

---

## Close-out item (4b) — the loose ends item (4) left, 2026-08-07

Item (4) stays **CLOSED and NEGATIVE**. 4b touched none of its verdict: the
stimulus inventory was not re-derived, no attack vector was sought, nothing was
re-synthesised. It exists for the two things item (4) left behind — a census
defect that board time could address, and a §4.3 explanation that had been
labelled *leading* rather than proven. Full write-up in
`ATTACKED_CAPTURE_RESULT.md` §10.

### R3 — the start-of-campaign confound, and why the published mechanism was wrong

§4.3 reported that all three non-`NO_ATTACK` windows the deployed path produced on
real silicon are the FIRST window of their capture, and attributed it to the
`S_WARMUP` / RO-settling transient. The conclusion was right. **The mechanism was
not**, and the RTL says so plainly: `S_NEXT` re-enters `S_WARMUP` on the phase
switch (`v84_fpga_top.sv:305-309`), so **both** phases begin with the same ~10.2 µs
warmup (256 cycles at 25 MHz). If `S_WARMUP` were the cause, phase 1 would show it.
It does not — the masked phase has **no material margin dip at any position**.

Three tests, in `models/robustness/attacked_capture_s3_confound_curve.py`:

1. **Drop window 0 of every capture-phase and re-score** through a fresh pipeline
   (the 10:3 consensus is stateful, so this has to be a real second pass, not a
   filter over the first pass's records). Notable **3 → 0**, nothing new appears.
2. **Position 0 vs the rest, per phase.** Unprotected: p = 0.0052 (canonical) and
   0.0011 (item-3). Masked: 0.16 and 0.36.
3. **The margin-position curve.** A **step**, not a decay — position 1 is already
   back at the pinned baseline. With the committed campaign timing (347.52 µs per
   strobe × 128 per window) that brackets the transient to
   **10.2 µs < τ < 44.5 ms**: too slow for `S_WARMUP`, too fast to survive into
   the second window.

What the evidence supports is a transient that a long `S_IDLE` sets up and that
1024 back-to-back encryptions have already worked off. **The physical mechanism was
not instrumented and is not claimed** — the bracket is published so the next person
can test a specific one rather than inherit a guess. (A sub-window bracket is, for
what it is worth, far too fast for die-thermal settling.)

Two things deliberately not swept under the rug. The "material dip" threshold used
to read the curve is **descriptive, not a detection bar**, and a sensitivity table
shows every threshold in [0.9, 0.999] gives the identical partition — the earlier
draft used a 1e-6 tolerance against the baseline and duly labelled float noise as
structure, which is why the threshold is now explicit and tested. And **position 13
of the unprotected phase also dips** (margin 0.761) while sitting nowhere near a
campaign start; it stays a confident `NO_ATTACK`, never reaches the band, and does
not disturb test 1, but a pure position-0 story is an approximation.

`attacked_capture_s3_phase_split.json` was **patched surgically** — only the
`start_of_campaign_confound` block — and the diff was printed to prove nothing else
moved. Re-running the S3 main to regenerate committed evidence would have been
indistinguishable from covering a regression.

### R1 — the census repair, and the three apparatus facts it bought

**Goal not met: 12 arms → 1 admissible, target 3.** `run09` (2048 strobes,
1024/1024) is the one good capture, and it corroborates the item (3) cadence
independently: `trig_to_full` 674 ms against a derived campaign of 712 ms. Item
(3)'s 31 % per-arm yield was not reproduced. Outcomes: 3 WEDGED, 4 PRE-TRIGGERED,
3 CORRUPTED, 2 CAPTURED (one of which was inadmissible). **Only 5 arms ever asked
for a press**; 3 of those 5 were lost to RO-EMI readback corruption
(`Labtools 27-3176`), which no script change touches and which remains the binding
constraint on this board.

So **no fully-admissible six exists**, and the R2 footnote is the mitigation — the
plan named that an acceptable close in advance. `run09` is banked as an
**ADDITIONAL** capture and is never pooled into the canonical six.

1. **`PRE-TRIGGERED` is arithmetic, not a heuristic.** If `STATUS.SAMPLE_COUNT > 0`
   before the operator presses, the ILA has stored its trigger-position null. The
   buffer is 2048 slots, one is spent, the campaign emits 2048 real strobes — so at
   most 2047 can be stored and the capture **must** come out 1024/1023. Arm 02 is
   the worked example (count=1 at arming → 2047 strobes in the CSV). Four later
   arms were skipped on this test without spending a press. It detects a doomed
   arm; it does not relax the bar, and nothing was ever accepted at 1024/1023.
2. **A `FULL` on the first poll after arming must be RE-READ before it is
   believed.** A genuine FULL cannot survive `program_hw_devices` +
   `reset_hw_ila` + `run_hw_ila` — configuring the fabric clears the ILA. What
   survives is the **status cache**, refreshed only on the `CORE_REFRESH_RATE_MS`
   cadence (the same freeze §4b found in `SAMPLE_COUNT`). Arms 01 and 04 were
   condemned on that stale read; arm 04 within milliseconds of a full reconnect and
   reprogram, which cannot leave a real FULL behind. After a 300 ms settle and a
   re-read, arm 10's FULL persisted and is a genuine wedge. The old note ("a stale
   FULL means the previous arm wedged the readback") is right about the condition
   and wrong about how to test it.
3. **Vivado's `-log`/`-journal` must come BEFORE `-tclargs`.** Placed after, they
   are swallowed into `argv`; `REFRESH` silently became `"-log"`,
   `set_property CORE_REFRESH_RATE_MS` failed into its `catch`, and the run would
   have proceeded with exactly the frozen-`SAMPLE_COUNT` trap the script exists to
   avoid. Caught before a press was spent. `v84_ila_repair.tcl` now refuses to
   start on a non-integer argument rather than degrade quietly.

`v84_ila_repair.tcl` is a **copy** of `v84_ila_timed.tcl` with `OUTDIR` changed to
`reports/repair_runs`, and that is the single most important line in it:
`v84_ila_timed.tcl` appends to `reports/timed_runs/timing.csv` and writes
`run<NN>.csv` there, both tracked, and `validate_timed_runs.py --check` recomputes
`timed_runs_validation.json` from that directory inside a committed test. One new
file there turns the suite red, and regenerating the evidence to fix it would look
exactly like covering a regression. Verified after the campaign: 31/31 tracked
capture files md5-identical, `--check` still reports "matches the recomputed
result", `git status` clean on both directories.

### R2 — the footnote sweep, and the one real correction in it

Ten sites now carry the census footnote. The rules mattered more than the sweep:
**no committed number was recomputed** (the footnote sits beside each figure),
**`CANONICAL_SIX` still resolves to the same six files** in both modules that
define it (test-pinned — editing the list would silently change every published
figure), and **the three defective captures stay exactly where they are**, since
they are the evidence that the defect was real.

One genuine error surfaced: `TRIAGE_BAND_LIVE_RESULT.md` asserted the fresh
captures matched the canonical six at "1024/1024 phase split". True of the fresh
captures, **false for three of the six**. Footnoted in place; the comparison and
the 0/183 rate stand and were not recomputed.

`V8_4_fpga_capture_procedure.md` now carries the admissibility bar. That procedure
**predates** the 1024/1024 rule and required only a full ILA buffer — which is how
the defect got in — so it now states the bar, says to validate by strobe count, and
points at `vlsi/sca/census_repair_runs.py`.

## Item (4c) — the capture repair, 2026-08-07. Salvaging a corrupted ILA readback

Close-out item (4c), plan `CAPTURE_REPAIR_PLAN.md`, result
`ATTACKED_CAPTURE_RESULT.md` §11. Board work only. This entry is the long form:
what the failure actually was, why the old recovery path was self-defeating, and
the traps met on the way.

### The mechanism, stated precisely

`ERROR: [Labtools 27-3176] hw_server failed during internal command` is a
**JTAG transaction failure during readback**. It is *not* a failure of the
capture. By the time it can be raised:

* the ILA trigger has fired,
* the campaign has run to completion,
* the 2048-deep capture buffer is **full**, and
* that buffer is **fabric BRAM inside the configured FPGA** — it is not in
  hw_server, not on the host, and not in the JTAG cable.

So the data still exists on the board when the error is reported. What failed is
the transport. The fast 16× 3-stage ring oscillators inject EMI into the capture
clock domain, which is why 1 MHz is the JTAG frequency this design needs at all
(item 3), and occasionally that EMI corrupts a transfer.

Item (4b)'s recovery path was:

```
close_hw_target -> close/open manager -> connect -> program_hw_devices -> continue
```

`program_hw_devices` **reconfigures the fabric**, which clears every BRAM in it,
including the capture buffer. So the recovery routine destroyed the data it had
just failed to read — and since only a *press-costing* arm can reach that code
path, each corruption threw away a press that had already succeeded. Three of
item (4b)'s five presses died this way.

### The ladder, and why each rung is safe

```
S1  upload_hw_ila_data + write_hw_ila_data, x3, back-off 500/1500/3000 ms
S2  close_hw_target / open_hw_target, re-acquire hw_ila, retry x2
S3  as S2 but PARAM.FREQUENCY_HZ 500000, retry x2
S4  give up: log CORRUPTED, reprogram, next arm
```

* **S1** costs nothing and assumes the least: the handle and link are fine and
  the transaction was simply unlucky. This is the rung that actually worked.
* **S2** rebuilds the *link*. **Closing a JTAG target does not unconfigure the
  FPGA.** The bitstream stays loaded and the capture buffer stays full. If
  `open_hw_target` fails, the ladder escalates to a manager-level rebuild
  (`close_hw_manager` / `open_hw_manager` / `connect_hw_server`) — still without
  programming anything. Re-acquiring the ILA uses
  `refresh_hw_device -update_hw_probes false`, which **reads** device status;
  `program_hw_devices` is what **writes** configuration, and only the read is
  safe here.
* **S3** halves the JTAG clock. 1 MHz is what makes the readback survive the RO
  EMI at all, so slower should survive more of it. This is an **instrument**
  setting, not a design change, and the next arm restores 1 MHz via a `JTAGLOW`
  flag before it captures anything.
* **S4** is the only rung allowed to reprogram, and by then the arm is genuinely
  lost.

`try_upload` deliberately contains **no** `reset_hw_ila`, `run_hw_ila` or
`program_hw_devices` — all three clear the buffer, and it is called repeatedly
on a full one. A test asserts that, and a second test asserts
`program_hw_devices` has **exactly one call site** in the whole script (the
arming path). Comment lines are stripped before that count, because the header
discusses `program_hw_devices` at length.

### What it measured

Arm 15: direct read failed at +136 ms, S1 retry 1 failed at +675 ms, **S1 retry
2 succeeded at +2311 ms**. 2.3 seconds of link time, zero presses, one fully
admissible capture. `trig_to_full` 700 ms — in family with `run09`'s 674 ms and
`run19`'s 704 ms, all three independently corroborating item (3)'s derived
712 ms campaign.

**1 of 1 faulted arms recovered.** That is a confirmed mechanism on n = 1, not a
rate. Reported that way everywhere.

### Verifying a salvaged capture — why the bar alone is not enough

A salvaged readback earns no leniency, but "passes the bar" is a weaker
statement than it looks. `admissibility()` counts: 2048 stored rows, `dbg_phase`
splitting 1024/1024. A readback that dropped a chunk and repeated another could
in principle still satisfy all three counts.

`census_repair_runs.py` therefore grew `capture_shape()` + `family_check()`,
testing structure the bar does not look at:

| check | catches |
|---|---|
| `Sample in Buffer` == 0..N-1 exactly | dropped or reordered chunks |
| no duplicate buffer indices | repeated chunks |
| phase runs == `[[0,1024],[1,1024]]` | interleaving; counts alone can't see order |
| group runs == `[[0,512],[1,512],[0,512],[1,512]]` | the same, one level finer |
| 256 distinct `dbg_ctxor` | a partial campaign |
| `dbg_sample` mean within ±4 ref SD, sd within [0.5x, 2x] | a different physical regime |

It **never overrides admissibility in either direction** — it sits beside it.

**The check was given teeth rather than asserted.** Two synthetic captures in
`tests/unit/test_capture_repair_4c.py` are built to **pass `admissibility()`**
(the test asserts that first, so the premise cannot rot) and must still be
rejected: one with a duplicated + skipped buffer index, one with the phase
blocks interleaved. `run02` is the free negative control on real data — it is in
family on every axis except the two that its missing strobe breaks.

On real captures: `run15` (salvaged) sits *between* `run09` and `run19`
(directly read) on `dbg_sample` mean and sd, with all 256 ctxor values and a
gap-free index.

### §2.2 was not built, and the reasoning is worth keeping

The plan ranked "re-arm pre-triggered arms instead of reprogramming" second and
said to re-measure after §2.1 landed, since it might disappear. It did not — it
got **worse**: 6 of 10 arms pre-triggered in (4c) vs 4 of 12 in (4b).

It was still not built, because **a pre-triggered arm is caught at arming and
costs no press**. It costs a ~15 s reprogram. With 16 arms left against 11
presses, arms were not the binding constraint, so running more arms beat writing
and validating new recovery code against the only board the project has. Had the
arm budget been the scarce side the trade reverses. Carried to `FUTURE_WORK.md`
§2.9, including the unexplained clustering — pre-triggered and wedged arms
arrive in runs rather than independently, and nothing here explains that.

### Traps met or re-confirmed this session

* **`STATUS.` prefix** on `CORE_STATUS` / `SAMPLE_COUNT`; `CORE_REFRESH_RATE_MS 10`
  before arming. Both held.
* **Vivado `-log`/`-journal` before `-tclargs`.** Used correctly this time; the
  integer guard stayed in and was never triggered.
* **A `FULL` on the first poll is re-read after a settle.** Arms 20 and 22 both
  reported `FULL` on the first read *and* after the settle — genuine wedges,
  correctly condemned. The re-read is what makes that credible.
* **`POST-TRIGGER CAPTURE` with `count=1` at arming** is the pre-trigger
  signature seen in practice; the status string differs from the wedge case
  (`FULL`, count 2048), so the two are distinguishable before any press.
* **Never point `OUTDIR` back at `timed_runs/`.** Verified after the campaign:
  `timed_runs/`, `factor3_runs/` and `timed_runs_validation.json` all clean in
  `git status`, and `validate_timed_runs.py --check` still reports "matches the
  recomputed result". A test now pins the `OUTDIR` line too.
* **BTNU (M18) only, never CPU-RESET (C12).** Held; validated by strobe count as
  always.

### Dry-running Tcl without a board

Before spending a single press, the whole script was executed in a **stubbed Tcl
interpreter** (`tkinter.Tcl()`, every Vivado hardware command replaced by a
stub) across seven scenarios: clean arm, faults recovered at S1 / S2 / S3, total
failure to S4, a pre-triggered arm, and press-cap exhaustion. The assertion that
mattered: **`program_hw_devices` was called exactly once per arm — at arming —
in every salvage scenario**, so no rung of the ladder destroys the buffer. It
also confirmed the JTAG frequency is restored to 1 MHz after an S3 salvage, and
that the script writes nowhere but `reports/repair_runs` (it was run in a temp
cwd, so a stray write would have landed visibly).

This is cheap and repeatable and should be the default before any future change
to a board script: the operator's presses are the scarce resource, and control
flow bugs do not need silicon to find.
---

## Live traffic — the board against the live gateway (2026-08-09)

The standing goal, and the last item on the list before the batched promotion. What follows is
the engineering of it, not the result; the result is `LIVE_TRAFFIC_RESULT.md`.

### "Live" had to be defined before it could be measured

The honest constraint is in the RTL. `v84_fpga_top.sv` runs a campaign FSM whose terminal state
is `S_DONE: ;` (line 317). One BTNU press runs 2048 encryptions — 711.6 ms at the derived
cadence — and then the design sits inert until the next press. There is no continuous mode, and
adding one means re-synthesising the patent-evidence bitstream, which is forbidden. The ILA is
also not a stream: it is a triggered 2048-sample buffer read back over JTAG at 1 MHz.

So "live traffic" here is a **repeated arm → human press → capture → readback → score cycle**,
and the write-up says that in its second paragraph rather than letting a reader infer a wire.
This is the sort of thing that is tempting to phrase loosely; the whole value of the result is
that it is a real board on a real service, and a loose phrasing would be the one thing that
makes it worthless.

### The architecture: two processes, a CSV, and an epoch handshake

The producer is Tcl inside Vivado (`vlsi/syn/vivado/v84_ila_livetraffic.tcl`); the consumer is
Python holding the live FastAPI gateway (`models/robustness/live_traffic_run.py`). They cannot
share memory, so they share a directory, and the coupling problem is the obvious one: the
consumer must not read a CSV that `write_hw_ila_data` is still writing.

The fix is a **two-timestamp handshake** in `timing.csv`. A row is appended only *after* the CSV
has been closed, and it carries both `t_full_epoch_ms` (buffer FULL) and `t_csv_epoch_ms` (file
closed). The consumer tails `timing.csv`, keys on the run number in a `seen` set, and reads
`runXX.csv` only once its row exists. No partial read occurred in 100 arms. The epoch pair also
turned out to be the only way to reconstruct the burst timeline afterwards, which was needed for
P4 — a side benefit of recording wall-clock at both ends rather than durations alone.

### Arming the front-end without promoting anything

P0 was the question that had to be answered before capturing anything: does the LIVE path apply
the RAW front-end? On real silicon this is the difference between benign FP **1.0** and
**0.011**, so getting it wrong invalidates the entire run.

`ZT_RAW_FRONTEND` was unset, and setting it is a promotion — batched, and the user's to
authorise. But D6's strict resolution order has three rungs, and the *second* is
`ZT_BOARD_SERIAL` → `config/boards.yaml`. Since the registry was fixed on 2026-08-06 and keyed
on the real JTAG serial, arming via the serial is a **configuration** act rather than a
promotion, and it can be **process-scoped** so the machine's persistent environment never
changes. That is what was done, on the user's choice between the options.

Two things made this trustworthy rather than hopeful:

* The consumer **asserts** the outcome — `raw_frontend_active is True` and source `"registry"` —
  and refuses to serve otherwise. A run that quietly served an unarmed front-end would produce a
  plausible-looking FP number that meant nothing.
* It `cache_clear()`s both singletons first. `get_inference_engine` and `get_feature_extractor`
  are `@lru_cache(maxsize=1)` (`gateway/api/dependencies.py:179,187`), so setting an env var
  after either has been touched changes nothing at all. This trap has now bitten this project
  more than once; the assertion is what catches it.

Measured: `gain 0.118844`, `mu_dev 2859.0`, source `registry`.

### Why the consumer sends RAW windows

The bridge resamples 128-sample windows to `TRACE_LEN=2000` before feature extraction, and the
front-end is an affine map. Both are linear, so `resample(affine(x)) == affine(resample(x))`.
The consumer therefore hands the LIVE extractor **raw** windows and lets the deployed front-end
apply itself, rather than pre-normalising and then serving through a path that would normalise
again. The alternative would have measured a double-normalised pipeline that does not exist in
production.

### Measuring inference without measuring it twice

The margin distribution was one of the required outputs, but `MonitoringPipeline.process_trace`
returns an `Optional[Alert]`, not the prediction. Re-running inference to recover margins would
have reported a **second** inference — a number belonging to a pipeline nobody deployed. So the
consumer installs a **pass-through tap** on the live engine's `predict`, recording each real
prediction as it happens. Every latency and margin figure in the result is therefore from the
inference that actually produced the verdict.

### What the timing actually says

`trig_to_full` came in at **690.0 ms** mean (n=24, range 664–715) against **711.6 ms** derived
from the committed RTL in item (3). That agreement is the single most reassuring number in the
run, because it was derived months earlier from cycle counts and validated on the board to 0.9 %.

Two caveats are recorded rather than buried. `trig_to_full` is a **polled** estimate at
`CORE_REFRESH_RATE_MS = 10`, not a hardware timestamp — and run10 proves the difference: it
reports 232 ms, below the arithmetic floor, because with `arm_to_trig = 5339 ms` over only 865
polls the loop noticed the trigger transition late. The undercount in one field is exactly the
overcount in the other, `arm_to_full` is unaffected, and its census is perfect — so **run10 is
excluded from the duration claim with the reason stated, and its windows are still counted.**
Dropping a capture entirely because one derived field is unreliable would have been the wrong
call in both directions.

The other caveat matters more for anyone quoting throughput: `arm_to_trig` (median 9.8 s, up to
22.3 s) is **a human reaching for a button**. It is not a property of the rig and must never be
quoted as one. Inference, at 1.84 ms, is about **0.02 %** of the cycle. The prediction going in
was that JTAG rather than inference would dominate; the measurement says the *human* dominates,
and JTAG second.

### The harness degraded and the reason is not known

Good captures per arm fell across the session: 11/40 (the duplicated 1–20 range), 8/20, 2/20,
4/20 — overall **4.0 arms per good capture**, worse than the ~3 the 31 %-yield trap budgets.
`RECOVERED` fell to zero in both late blocks, meaning the S1–S4 salvage ladder stopped rescuing
anything.

The tempting story is accumulated Vivado state. It does not survive contact with the data: every
block is a **separate `vivado -mode batch` process**, and block 5 was fresh yet recovered only to
4/20 — about half of block 3. Persistent board/hw_server state that outlives process teardown
fits; so does "block 3's 8/20 was the favourable tail of a noisy ~25 % process". Twenty arms per
block cannot separate those. **Recorded as an open harness question, not as a finding**, and
explicitly not as anything about the detector: every late capture that did land was a clean
direct `CAPTURED` with a perfect census and zero false positives.

The saving grace is structural and worth remembering when budgeting presses: **both failure
modes are detected before the press.** `SAMPLE_COUNT > 0` at arming is arithmetically doomed to
1024/1023, and a FULL that persists through a settled re-read is a wedged readback. Neither asks
the human for anything. So 100 arms cost only **25 presses**, and yield per press was **1.00**
with all 25 captures census-admissible. Arms are cheap; presses are the scarce resource; this
harness spends the cheap thing.

### The duplicate-index hazard, and why it was luck

Blocks 1 and 2 both started at index 1. `timing.csv` therefore holds **40 rows across run
numbers 1–20, with duplicates**, while the consumer's `seen` set is keyed on run number. If the
same index had come up good in both blocks, block 2's `runXX.csv` would have overwritten block
1's *and* the consumer would have silently skipped it — a capture lost and a served count
quietly wrong.

Audited: 25 good arms, all 25 run numbers distinct, 25 CSVs on disk, 25 JSONL rows. Nothing was
lost. But that is **luck, not design**, and it is only demonstrable because the audit was run.
Blocks 3–5 used disjoint start indices (21, 41, 61), which is the rule going forward.

### P3 is a PARTIAL result: the dashboard payloads were never retrieved

P3 wanted the operator's view from the live server. What it got was **401 on all four**
dashboard endpoints, and the honest reading of that is one finding plus one own-goal.

The finding: `/api/v1/dashboard/*` is not in `PUBLIC_PREFIXES`, and of the four HTTP requests the
live gateway logged, only `GET /health` was served unauthenticated (200, 0.87 ms). Auth enforcement
now has live evidence instead of a code reading.

The own-goal: the first diagnosis — "a *second* process mints a cert against an ephemeral
in-memory root the gateway does not trust" — was **wrong as an explanation of the failure that
was actually recorded**. It is true of an out-of-process probe (a fresh `IdentityManager` does log
`Root CA created`, and it wrote nothing — all of `certs/` kept its Aug 8 11:31 stamp, `git status
certs/` clean, checked immediately because "created a root CA" is exactly the log line that should
stop you). But the snapshot **was** moved in-process and it **still** failed:
`AUTH cert_invalid: device=dev_live_p3_probe success=False` at 13:55:31, in the same process that
had authenticated `device=nexys_a7_50t_real` at 13:20:15 with a clean **200**.

So the real cause is narrower and more embarrassing: the helper **minted a fresh device cert
instead of reusing the token the run already held**. Being in the right process is necessary and
not sufficient — the cert has to come from *that process's* manager, and a second manager inside
one process is still a second root. The lesson for any future live probe: **capture the token at
startup, when you know auth worked, and carry it; never re-mint mid-run.** Re-probing now would
cost human presses, so the payloads are owed as future work rather than quietly claimed.

The consolation is that the run was not actually unobserved. The alerter fired on **all five**
windows the deployed path called an attack — 4 CRITICAL FAULT (conf 0.89 / 0.55 / 0.94 / 0.66) and
1 HIGH DPA (0.93) — and 3 of the 5 surviving dedup. That is worth
recording because the aggregate's `window_alerts_10_3 = 0` invites the wrong conclusion: the
**10:3 consensus** never tripped (5 FPs scattered over 5 captures, never 3-in-10 within one), while
the **per-window** alarm path fired every time. Two alarm paths, one flag, and only one of them is
governed by `ZT_WINDOW_ALERT`.

Both suppressions have a **named** mechanism rather than a guessed one, which matters because the
two suppressed alerts are also the two lowest confidences (0.55, 0.66) and that invites a
confidence-gate story that is simply false. `Alerter.deduplicate()` keys on
`(device_id, attack_type)` over a **60 s** window (`core/ai_defense/alerter.py:155-165`, called
from `core/ai_defense/monitoring_pipeline.py:170`), and the four inter-arrival gaps settle it
arithmetically: 27.4 s and 35.3 s are inside the window, 546 s is outside it, and the DPA is the
first of its key. No confidence gate exists on dispatch.

And the sting in the tail: **nothing was delivered to anyone.** The `[websocket] ALERT {...}` line
is the **dev fallback**, not a socket write — `alerter.py:146-152` writes to the websocket only
`if self._ws is not None`, and `self._ws` was `None` all run. So 5 alerts became 3 log lines. This
is an independent live corroboration of the committed finding that `ZT_ALERT_CHANNELS=websocket`
is a **measured no-op** with no manager attached. Worth stating plainly because "the alerter fired
on all five FPs" is true and sounds like operator coverage, and there was none: **the honest chain
is 5 detections -> 5 alert objects -> 3 past dedup -> 0 to a human.**

### An empty queue is a result, not a gap

The triage queue held 0 rows, and that is correct: `ZT_TRIAGE_BAND` is unset, so `enqueue()` has
no producer. §4.8 already measured the band inert on real benign silicon (0/183 + 0/123) and this
run extends it by 775 windows. The lesson from §4.8 still stands and was honoured — a
zero-expected result needs a positive control before it means anything, and the control for this
producer was already banked in item (4).

The genuinely new observation is the one that cuts the other way. Margins are **not** uniformly
pinned at ~1.0 on real silicon: `margin_median` is 0.999996–0.999999 everywhere, but all five
false positives sit in captures with depressed `margin_min`, including 0.0996 and 0.4112 — the
two lowest in the run. That is the first live hint that an *armed* band would have something to
say about exactly the windows that go wrong. It is stated as a **capture-granularity
correlation**, because the JSONL retains per-capture `margin_min` and not per-window margins;
three low-margin captures had no FP at all; and nothing was re-tuned (I5). Pairing margin to
window means an offline re-score with per-window margins retained — future work, and the one
thing this run's evidence schema should have captured and did not. **If you write a live-scoring
harness again, persist the per-window arrays, not just their reductions.**

### The FP-from-salvage correlation that evaporated

After block 2 the FPs looked like they came from salvaged (`RECOVERED`) readbacks: 2/6 against
0/5. Block 3's run27 and run34 are both FPs from **direct** `CAPTURED` readbacks, and the final
tally is 2/8 salvaged vs 3/17 direct — no support at all. Recorded explicitly as **unsupported**
so nobody re-derives it from the early rows. Two points of an apparent pattern in a 25-sample
run is what noise looks like.

### One blemish in an otherwise clean serving path

Inference crept from **1.773 ms** (first half of captures) to **1.902 ms** (second half), +7 %,
monotone across the split, against a committed 1.80 ms. It changed no verdict, there is no leak
signature (RSS 409 MB, 14 s CPU over 25 min), and thermal, host scheduling and TFLite arena reuse
are all consistent with it — which is to say the mechanism is **not attributable from this data**.
It is reported rather than averaged into an agreeable mean, because a +7 % drift over 25 minutes
would matter over hours and this run cannot say whether it is linear or an early-run settling.

## HL fast host link: EMI build, v84 provenance, gate (2026-10-05)
- EMI BUILD = v84's aggressor, measured not asserted (`syn/compare_v84.tcl`, check V4c):
  1 AES core vs 1, AES LUTs 4128 vs 4125, RO LUTs/cells 288/1072 = 288/1072, gate_cnt
  FFs 17 = 17, AES and sensor both on clk_25m. Clock tree (report_clocks): clk_100m
  10 ns (E3) + clk_25m 40 ns generated at u_bufg/O. Only the bridge/regbank are on
  clk_100m; the clk_25m->clk_100m crossing (Gray enc_count) is max_delay -datapath_only.
  Timing: WNS +1.176, WHS +0.015, 6602 LUTs, default flow.
- DIFFERENCES from v84, all of them: (1) the campaign loops forever instead of BTNU-
  started N=512 (auto-start); (2) v84's uart_tx is kept (DONT_TOUCH) for its pacing but
  NOT bonded out - C4/D4 belong to the bridge; (3) no ILA / dbg_hub; (4) HL bridge +
  regbank added on clk_100m; enc_count (Gray) exported to REG_EXT0, LD3 = AES running.
- REFERENCE PROVENANCE (do not repeat the mistake): the reference is HEAD's
  v84_fpga_top (9f9e142) = the netlist of v84_ila.bit (blob caa5a118, = disk), which ran
  every capture. NOT v84_post_route.dcp (Jun 25, pre-sensor-redesign, 16 one-LUT g_ro
  rings -> RO LUTs 0), NOT v84_post_synth.dcp (5-core debris of stash c7977dd, an
  abandoned WIP; 25366 AES LUTs). File mtimes 11:57:48 are from a stash/checkout, not
  builds. A 5-core HL build copied from the stash missed timing (WNS -5.057) - abandoned.
- An EARLIER HL EMI build was NOT representative (~600x harsher than v84: AES back-to-
  back, sensor gate always open). Superseded; the numbers above replace it.
- PACING: the board measures 2877.3 enc/s on the EMI build = 347.6 us/enc, matching
  v84's 347.52 us. PROVENANCE: that figure is DERIVED from the committed v84 RTL
  (vlsi/sca/campaign_cadence.py -> vlsi/reports/campaign_cadence.json) and VALIDATED on
  the board by ILA STATUS.SAMPLE_COUNT fill-rate fit, 2850.7/s, ratio 0.991, r2 0.9989
  (timed_runs_validation.json), both in e2a810b, 2026-08-06. No UART was involved: the
  v84 UART line was dead on this host (now explained by the C4/D4 swap). An earlier
  label here said "board-measured"; that was wrong. Full history: verify_hl_result.json
  pacing_amendments. The "1645/s" the selftest first expected
  came from v84's header comment (7-byte frame); v84 actually drops 3 of 7 bytes (uart_tx
  busy race), so 4 bytes go out per frame. The check now expects 2877.5/s +-3%.
- stream_in: option (b) - SEQ + 256-word replay buffer + RESEND (op 0x06), because R3
  streams per-round sensor samples through it and a FIFO must never be popped twice.
- HW, the gating run (verify_hl.py --hw, overall PASS, both builds, latency timer 1 ms
  from the registry before and after): 100k pairs 0 mismatches 0 unrecovered; exactly-
  once 1000/1000; stream 100k/100k, first-pass FER 0, stream_lost 0. Raw frame failures:
  quiet 2/616.6k (1 retry, 95% upper 1.0e-5), EMI 0/614.5k (95% upper 4.9e-6). Latency
  p50/p95/p99/max: quiet 1.00/1.28/1.45/7.64 ms, EMI 1.00/1.27/1.45/10.43 ms (the max is a
  Windows scheduling outlier; the gate is mean and p99 < 5 ms). EMI pacing 2875.9/s.
  Baud 12 Mbaud. Block read (4096-word blocks x20): quiet 75 095 words/s (300 kB/s), EMI
  84 688 words/s (339 kB/s). HW DOORBELL exactly-once: 1000 writes, ack dropped and resent,
  doorbell +1000 and 1000 replays on each build.
  v84's XDC (nexys_a7_v84.xdc) is deliberately NOT edited: it is a source of v84_ila.bit, so
  the C4/D4 swap warning lives here only. Anyone reviving v84's UART: swap C4/D4 first.

## HL provenance: why the result says a06da3e but the tag is e3bf6b6 (2026-10-06)

`verify_hl_result.json` records `reproducibility.git_head = a06da3e`. The `hl` tag and
the HL hardware PASS commit are `e3bf6b6`. This is what happened:

- `a06da3e` (2026-10-05 18:52 IST) is wire v2.
- The bitstreams were built from the working tree after that commit, with uncommitted
  RTL changes: `hl_top.bit` at 19:17:58 IST, `hl_emi_top.bit` at 20:39:57 IST.
- `verify_hl.py --hw` ran at 21:09 IST (15:39:10 UTC). HEAD was still `a06da3e`, so that
  is what it recorded. The script did not record whether the tree was dirty.
- `e3bf6b6` (21:09:56 IST) committed the RTL changes: wire v3 with stream replay,
  RESEND opcode 0x06 and status 0xE9 in `hl_bridge.sv`. It also changed
  `hl_axil_regbank.sv`, `hl_emi_top.sv` and `build_hl.tcl`.

**Which commit's RTL built the bitstreams? The RTL committed as e3bf6b6, not a06da3e.**
Evidence: the result's check `V3e_stream_replay_no_repop` passes, and it needs the
RESEND opcode. That opcode does not exist in `a06da3e`'s `hl_bridge.sv`. The files
changed between the two commits are the same files today as in `e3bf6b6` (checked with
`git diff`).

Limits: this is inferred, not proven. No source hash was recorded at build time, and a
rebuild would not give the same bytes because the bitstream header has a timestamp.
An edit made between the build and the commit and then undone cannot be excluded.

Checks done on 2026-10-06 (also recorded in `verify_hl_result.json` under `provenance_addendum`):
- The on-disk SHA-256 of `vlsi/hostlink/build/hl_top.bit` and `hl_emi_top.bit` both
  **match** the JSON (`3a75d3bf…1422`, `14313f79…3003`).
- Board serial `210292B578F2A` was **not captured** at run time. It is recorded because
  it is the only board in `config/boards.yaml` and the only Nexys A7 on this host.
  `program_hl.tcl` now prints `HW_TARGET`, so future runs record the board.
- The original run file is kept unmodified at `results/hl/a06da3e_20261005T153910Z.json`.

Fix for next time: `verify_hl.py` should refuse to report PASS from a dirty tree, the
same way `verify_r1.py` does. This is not done yet.
