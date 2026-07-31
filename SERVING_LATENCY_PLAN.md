# SERVING LATENCY — plan for FUTURE_WORK §2.2

Opened 2026-07-31. One backlog item, one session. Branch `main`, local only, never pushed.
Baseline commit: `3aae281`, working tree clean.

**Status: WRITTEN, AWAITING APPROVAL. Nothing executed.**

---

## 1. The item, restated with what is already known

`FUTURE_WORK.md` §2.2: *"the wired path runs ~87 ms/trace on the Keras h5. The 10 ms p99 SLO
belongs to the TFLite path (G7 = 2.54 ms)."*

That ~87 ms is a single annotation in `FRONTEND_DEPLOYMENT_PLAN.md:678`, mirrored into
`vlsi/ENG_NOTES.md:866` and `current_state.md:257`. It was never a p99, never broken down by
stage, and never re-measured. Before touching anything, this plan measures it.

**What the code says today** (read 2026-07-31, no changes made):

| call site | resolves to | backend |
|---|---|---|
| `gateway/api/dependencies.py:184` — `InferenceEngine(confidence_threshold=0.5)` | `active_model_path(prefer_tflite=True)` → `models/trained/zerotrust_ai_v6.tflite` (exists, 1.81 MB) | **tflite** |
| `hw_sim/hil_runner.py:156` — `InferenceEngine(confidence_threshold=0.5)` | same | **tflite** |
| `hw_sim/hil_runner.py:215` — `InferenceEngine(".../zerotrust_ai_v6.h5", use_tflite=False)` | hardcoded h5, TFLite explicitly disabled | **keras** |

So the gateway path already resolves to TFLite. The h5 is on the **real-silicon demo path**
added in Workstream C1 — `hil_attack_detection_real_silicon()` — which is precisely the path
that would be shown to a company. The item is real; its location is narrower than the
backlog entry implies, and that is worth recording rather than quietly correcting.

**Leading hypothesis for the 87 ms, to be tested in L1, not assumed:**
`InferenceEngine._forward` (`core/ai_defense/inference_engine.py:150`) uses
`self._model.predict(seq, verbose=0)` on the Keras backend. `Model.predict()` builds a
`tf.data` pipeline and a traced function per call; for a single sample it is dominated by
framework overhead, typically 10–100× `model(seq, training=False)`. If that is the cause,
the h5 path is slow for a reason that has nothing to do with the model and everything to do
with the API used to call it.

## 2. Goal and non-goals

**Goal.** Know what the wired paths actually cost per trace, p50 and p99, stage by stage; and
if it is safely fixable, fix it behind a reversible flag without changing a single decision
the detector makes.

**Non-goals, explicitly:**
- No training, no new weights, no retraining, no checkpoint selection.
- No conversion of any model. In particular **no fp16 TFLite of v6, ever** (§6 invariant 8:
  the aux gate is `sigmoid(50·(a−τ))`; fp16 error is amplified ~50× and silently flips
  AM-CPA UNKNOWN → known class).
- No change to any SLO bar, no test deleted / skipped / xfailed / retimed / retried
  (§6 invariant 7).
- No promotion. Every flag this plan adds ships unset, and stays unset at close-out.
- Not §4, not §2.1, not §3. If those get tempting mid-flight, they are the next session.

## 3. Sub-tasks, in order, each with its gate

Each sub-task is committed locally the moment its gate passes. md5-guard runs before AND
after every sub-task (§6 invariant 3), together with `git status`.

### L0 — baseline and guard rails
Record `git rev-parse HEAD`, `git status --porcelain`, the five frozen artefact md5s, the
resolved `ZT_*` environment, and `core.model_registry.describe()` verbatim to
`reports/serving_latency_baseline.json`.

> **GATE L0.** The five md5s match §6 invariant 3 exactly:
> v1 `9A2F8F4B8F077E65AD695253A8FC908A` · v5 `ED267812F9E67BA38BB8923175A4759E` ·
> v5 tflite `FAF9E42389E55FB69ABAB881D2EF242A` · v6 `9379447D2F3AAD9D366F64DB994389DF` ·
> v6 tflite `764BEE4E271D76384965DF242C65B5B2`. Tree clean. If any differ: STOP, report.

### L1 — measure, change nothing
A single-process benchmark script `bench_serving_latency.py` (repo root, new file) that
measures, on this host, with warm-up discarded and n ≥ 200 timed iterations per cell:

1. `InferenceEngine` **tflite** (v6) — `predict()` single-trace p50 / p95 / p99 / mean.
2. `InferenceEngine` **keras** (v6 h5, `use_tflite=False`) — same. *This is the ~87 ms cell.*
3. Keras backend called as `model(seq, training=False)` instead of `model.predict(seq)` —
   same statistics, **measured only, wired into nothing yet.**
4. Stage breakdown on the real-silicon path: `features_from_raw` (per window) vs `predict`
   vs `_build_prediction`, so the split between feature extraction and inference is explicit.
5. `predict_batch` per-trace cost on both backends, for reference against G7's bag mode.

Output: `reports/serving_latency_measured.json`, every number labelled **SYNTHETIC /
local-host** except the real-capture windows, which are labelled **REAL SILICON**
(§6 invariant 11).

> **GATE L1.** The report exists, contains all five cells, and cell 2 reproduces the ~87 ms
> claim within a factor of 2 — *or* refutes it, in which case that refutation is the finding
> and §4/§5 of this plan are re-scoped around it before proceeding. Either outcome passes the
> gate; an unmeasured cell does not.

### L2 — decision-equivalence, h5 vs TFLite, on v6. **The decisive gate.**
Nothing may be switched to TFLite until the two artefacts are shown to make the *same
decisions*. Compare `class_id`, `is_attack`, and max-probability delta between
`zerotrust_ai_v6.h5` and `zerotrust_ai_v6.tflite` over:

- the 91 **REAL SILICON** held-out windows (`run06/08/11`, via `features_from_raw` with the
  board calibration passed explicitly — **not** via `ZT_RAW_FRONTEND`, which stays unset);
- the synthetic benign cohort used by the existing gate scripts;
- an AM-CPA cohort at the depths the v6 aux gate is known to act on, because the aux gate is
  the part of v6 most likely to differ numerically between backends and it is the whole
  reason v6 exists.

Output: `reports/serving_backend_equivalence_v6.json`.

> **GATE L2.** `class_id` agreement = **1.0** on every cohort, and the UNKNOWN-routing rate is
> identical on the AM-CPA cohort. Probability deltas are reported but are not the bar — the
> bar is the decision.
> **If agreement < 1.0 on any cohort: STOP. Do not switch anything, do not tune, do not chase
> the cause.** Write the disagreement up with the failing traces and close the session out
> there. A faster detector that routes AM-CPA differently is a different detector, and
> diagnosing that is its own backlog item, not this one.
> *(Recommendation stated to the user before approval; adopted here as the default. If the
> user prefers to dig in the same session, this clause is the one to amend.)*

### L3 — the Keras fast path, behind a flag
Only if L1 cell 3 shows a material win. Add `ZT_SERVING_FASTPATH` (unset ⇒ current
behaviour exactly). When set, `InferenceEngine._forward` / `_forward_batch` call the Keras
model directly instead of via `Model.predict()`.

> **GATE L3.** With the flag **unset**, `describe()` is byte-identical to L0 and the full
> suite is unchanged. With the flag **set**, single-trace outputs are bit-identical to the
> unset path on ≥ 500 traces (this is the same graph called through a different API — anything
> other than bit-identical means it is not the same computation and the change is reverted).
> Latency improvement recorded with p50/p99.

### L4 — the real-silicon demo path
Give `hil_attack_detection_real_silicon()` a backend selector that defaults to **today's
behaviour** (the h5). Re-run it both ways.

> **GATE L4.** Default invocation reproduces the Workstream C1 numbers exactly —
> `benign_fp 0.011`, `dpa_any_attack_recall 1.0`, `uncalibrated_control_fp 1.0`,
> `calib_drift_rate 0.0`, `board_serial_match true`. The TFLite invocation reproduces the
> same four detection numbers with a lower `detection_latency_ms`. Any drift in the detection
> numbers fails the gate.

### L5 — full regression
```
python -m pytest -q                 # must be 525 passed / 0 failed
python verify_v5_gates.py           # 10/10 PASS
python verify_g10_pjdl_closure.py   # 12/12 PASS
python verify_workstream_d.py       # 4/4 PASS
python -m gateway --check           # ready: true, exit 0
```
Plus the md5 guard and `describe()` byte-identity with every new flag unset.

> **GATE L5.** All of the above, with actual output pasted into the handoff — not summarised
> (§"HOW TO WORK"). 525 is a floor that must not regress; new tests may raise it.

### L6 — close-out
`SERVING_LATENCY_HANDOFF.md`; terse updates to `current_state.md`, `FUTURE_WORK.md` (§2.2
struck or amended with what was actually found), `vlsi/ENG_NOTES.md`, and
`vlsi/BUGS_FIXED.md` if L1/L3 turn up a defect; refresh `RESUME_PROMPT.md`. Then **STOP at
the sign-off gate.** Promote nothing.

## 4. Known traps

1. **Windows working-set trimming skews wall-clock latency.** Per `WORKSTREAM_D_HANDOFF.md`
   §5.2, spawning TF-loading child processes makes the OS trim the parent's working set and
   evict its own TFLite pages, inflating later timings. This plan measures latency, so this
   trap is aimed directly at it: the benchmark runs **in one process**, spawns no children,
   and is run standalone rather than under the full suite. If a number looks wrong, re-run
   standalone before believing it.
2. **Never fp16 v6.** Not as an experiment, not "just to see the number."
3. **`ZT_RAW_FRONTEND` stays unset on this host.** The real-silicon cohort gets its
   calibration through the explicit function argument. Setting the flag here takes benign
   FP from 0.02 to 1.00 on synthetic traces.
4. **`train_model_v5.py --stage calib|adv` is never run** by this plan — it clobbers six
   deployed artefacts (§6 invariant 10). Nothing here trains.
5. **Never pair a trailing `&` with the Bash tool's `run_in_background`** — it kills `trap`
   handlers silently.
6. **PowerShell 5.1**: no `&&` / `||`, and piping between processes injects a UTF-8 BOM that
   breaks `json.load`. Write real `.py` files and run them by path.
7. **`predict_batch` resizes the TFLite input tensor and re-allocates**, twice per batch
   (`inference_engine.py:156-164`). That is a real per-batch cost and must not be mistaken
   for per-trace inference cost when reading L1 cell 5.
8. **The docstring at `inference_engine.py:3` says "float16 TFLite"** — a stale v1-era claim.
   v6's TFLite is float32 and must stay so. Do not let that comment guide a decision.

## 5. Stuck protocol

- A gate that fails **twice** ends the sub-task. Do not re-plan mid-flight (§"HOW TO WORK"):
  stop, write what failed with the actual output, and report.
- **L2 failing ends the whole item**, by design — see its gate.
- If the work turns out to be materially larger than L0–L6 suggest, split it: finish through
  the last passing gate, commit, and close out honestly with what is left. Half an item
  finished beats two half-wired.
- Nothing gets promoted, on any outcome, without an explicit sign-off.

## 6. Rollback

| change | rollback |
|---|---|
| `bench_serving_latency.py`, the two reports | delete; nothing references them |
| `ZT_SERVING_FASTPATH` (L3) | unset it — one line; unset is byte-identical to today |
| `hil_attack_detection_real_silicon` backend selector (L4) | default is today's h5 behaviour; omit the argument |
| everything | `git reset --hard 3aae281` — no commit in this plan touches a model artefact |

## 7. What this item will have proved, either way

Either: *the detector runs at line rate on the path we would demo, here is its p99 with the
front-end in it, and here is the equivalence evidence that the fast backend is the same
detector.* Or: *here is precisely which stage costs the 87 ms, why the demo path declined
TFLite, and what would have to be true to fix it.* Both are shippable. Neither requires a
single new weight.
