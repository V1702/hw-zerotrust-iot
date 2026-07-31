# Serving latency (FUTURE_WORK §2.2) — Handoff

**Status: COMPLETE, awaiting sign-off. Nothing promoted. Nothing serving.**

Date: 2026-07-31 · Branch `main`, local only, never pushed.
Spec: `SERVING_LATENCY_PLAN.md` (commit `3045643`). Commits `e7f46e7`..`92e40c5`.

---

## 1. Headline

The real-silicon demo path went from **90.8 ms/trace to 1.80 ms/trace — 50.6×** —
by selecting the TFLite backend it already had, with **argmax agreement 1.000000**
between the two backends across 4,667 traces. It is now inside the 10 ms p99 SLO
(p99 3.49 ms) instead of 9× outside it.

**The default is unchanged and nothing was promoted.** `backend="tflite"` is opt-in
per call.

## 2. Per-sub-task outcomes

| task | outcome | headline evidence |
|---|---|---|
| **L0** guard | PASS | Five frozen md5s match; `describe()` captured |
| **L1** measure | PASS | ~87 ms reproduces at **90.1 ms mean / 87.9 p50**; plan hypothesis **falsified** |
| **L2** equivalence | **PASS** | argmax 1.000000 on 12 cohorts / 4,667 traces; UNKNOWN routing identical |
| **L3** Keras fast path | **SKIPPED by the plan's own conditional** — see §4 |
| **L4** demo path | PASS | Both backends reproduce the C1 numbers exactly; 90.8 ms → 1.80 ms |
| **L5** regression | PASS | 525/0, 10/10, 12/12, 4/4, `--check` ready |

## 3. Measured numbers

**SYNTHETIC / local-host** unless marked REAL SILICON. No training, no new weights,
no conversion — the `.tflite` used here is the artefact frozen on 2026-07-26.

### L1 — single-trace latency, one process, no TF child processes

| path | mean | p50 | p99 |
|---|---|---|---|
| TFLite `predict()` | **1.98 ms** | 1.77 | **3.30 ms** |
| Keras h5 `predict()` — *the ~87 ms claim* | **90.13 ms** | **87.86 ms** | 136.55 ms |
| Keras h5, eager `model(x, training=False)` | 197.43 ms | 188.46 | 303.41 ms |
| Keras h5, same graph under `tf.function` | 9.09 ms | 8.79 | **13.41 ms** |

`features_from_raw` on REAL SILICON: **0.275 ms per window** (91 windows, 25.0 ms
batch). Feature extraction was never the problem — it is 0.3% of the h5 path's cost.

Batch mode (`predict_batch`, size 32, 64 traces): TFLite **0.578 ms/trace**, Keras
2.92 ms/trace. Note the Keras batch path is ~30× better per-trace than its own
single-trace path, which is the same `Model.predict()` overhead amortised.

### L2 — decision equivalence, v6 h5 vs v6 TFLite (`serving_backend_equivalence_v6.json`)

Every comparison runs through `InferenceEngine.predict()` — the serving path, not
the bare graph — so `_build_prediction`'s UNKNOWN naming and threshold logic are
inside the test.

| cohort | n | argmax agreement | UNKNOWN rate h5 / tflite |
|---|---|---|---|
| **REAL SILICON** held-out run06/08/11 | 91 | **1.000000** | 0.0000 / 0.0000 |
| synthetic benign | 200 | 1.000000 | 0.0050 / 0.0050 |
| B1 fixed eval set (8 classes + AM-CPA) | 3800 | 1.000000 | 0.1274 / 0.1274 |
| AM-CPA depth 1.20 … 0.05 (9 cohorts) | 9×64 | 1.000000 each | identical at every depth |

`is_attack` agreement 1.0 throughout. Max \|prob delta\| 5.5e-3 overall, and exactly
**0.0** at AM-CPA depths 0.50 / 0.30 / 0.22 / 0.18 / 0.14. At depth 0.10 — the band
§2.1 flags as the blind spot — both backends route 0.9531.

`models/export_tflite_v6.py` had already checked argmax equivalence at export time.
What L2 adds is the **real-silicon cohort** and the **AM-CPA depth ladder**, neither
of which that check covered, and the fact that it goes through the engine.

### L4 — the real-silicon demo path (`serving_latency_hil_l4.json`)

| | benign FP | DPA recall | uncal. control FP | calib drift | latency |
|---|---|---|---|---|---|
| C1 reference (2026-07-26) | 0.011 | 1.0 | 1.0 | 0.0 | ~87 ms |
| `backend="keras"` (default) | **0.011** | **1.0** | **1.0** | **0.0** | 90.84 ms |
| `backend="tflite"` | **0.011** | **1.0** | **1.0** | **0.0** | **1.80 ms** |

Benign windows are REAL SILICON; the DPA cohort is SYNTHETIC leakage superimposed on
that real substrate — unchanged from C1, and still not a silicon-validated DPA capture.

## 4. What the plan got wrong, recorded so it is not re-derived

**The L3 hypothesis was falsified.** The plan predicted that `Model.predict()`
overhead was the cost and that calling the model directly would fix it. Calling it
directly **eagerly is 2× worse** (197 ms vs 90 ms). Cell 3b was added to settle it:
the same graph under `tf.function` runs at 9.09 ms, so the overhead *is* per-call
tracing/`tf.data` machinery — but even traced Keras has a **13.41 ms p99 and misses
the 10 ms SLO**, while TFLite makes it with 3.5 ms.

So L3 was **skipped**, by its own stated conditional ("only if L1 cell 3 shows a
material win"), not by re-planning: its mechanism is wrong, its best variant still
fails the bar, and L2 passing means TFLite — which does make the bar — is available.
Adding a flag and a `tf.function` retracing surface to `InferenceEngine` for a
fallback path that still fails the SLO is risk without benefit.

**The backlog entry's premise was narrower than written.** "The wired path runs
~87 ms" is true of exactly one call site — `hw_sim/hil_runner.py:215`, the
real-silicon demo path added in C1, which hardcoded the h5 and passed
`use_tflite=False`. The **gateway** path (`gateway/api/dependencies.py:184`) already
resolved to `zerotrust_ai_v6.tflite`; `describe()` reports `backend: "tflite"`. The
item was real, but it was a demo-path defect, not a serving-stack one.

## 5. What changed

- **`hw_sim/hil_runner.py`** — `hil_attack_detection_real_silicon()` gains
  `backend="keras"|"tflite"`, **defaulting to today's behaviour**. Returns a new
  `backend` key. If the engine loads a backend other than the one requested (the
  `InferenceEngine` TFLite→Keras exception fallback), it now **raises** instead of
  silently serving a different backend — that fallback is invisible in the result
  otherwise, and this path is the one used for evidence.
- **`bench_serving_latency.py`** (new) — `--guard` / `--bench` / `--equiv`.
  Evaluate-only: loads artefacts read-only, trains nothing, converts nothing, and
  never reads or writes `ZT_RAW_FRONTEND`.
- **Three reports** under `models/robustness/reports/`:
  `serving_latency_baseline.json`, `serving_latency_measured.json`,
  `serving_backend_equivalence_v6.json`, `serving_latency_hil_l4.json`.

No env var was added. No `setx` was run. No model artefact was touched.

## 6. One thing found that is not in scope, reported not acted on

`WORKSTREAM_D_HANDOFF.md` §6 and `FUTURE_WORK.md` §2.8 both state that **no hardware
serial is recorded anywhere in the repo**. `vlsi/reports/frontend_calibration.json`
records `board_serial: "Digilent 210292B578F2A (Nexys A7-50T, xc7a50t-1csg324)"` —
a real hardware serial. The §2.8 substance is unaffected (still one board, and
`config/boards.yaml` still keys on a logical name), but the *"nowhere in the repo"*
wording is inaccurate and would not survive a reviewer opening that file. Workstream D
is closed and was not reopened; this is a documentation correction for whoever takes
§2.8.

## 7. Still open

- **The gateway's own end-to-end p99 was not measured** — only the inference and
  feature stages. Policy, persistence and websocket dispatch are not in these numbers.
- **`backend="tflite"` is not the default anywhere** and nothing was promoted. Making
  it the demo default is a one-line change plus your sign-off.
- The Keras path remains the fallback at ~90 ms/trace. It is correct, just slow;
  §4 explains why no fast path was wired.
- All latency figures are this Windows host, 8 CPUs, single process. Per
  `WORKSTREAM_D_HANDOFF.md` §5.2, numbers measured alongside TF child processes will
  be worse and are not comparable.

## 8. Reproducing

```powershell
python bench_serving_latency.py --guard    # L0  frozen md5 + describe()
python bench_serving_latency.py --bench    # L1  five latency cells (~4 min)
python bench_serving_latency.py --equiv    # L2  4667-trace equivalence gate (~25 min)
python -m pytest -q                        # 525 passed / 0 failed
```
