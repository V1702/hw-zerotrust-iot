#!/usr/bin/env python3
"""bench_serving_latency.py — FUTURE_WORK §2.2, SERVING_LATENCY_PLAN.md L0/L1.

EVALUATE-ONLY. Loads model artefacts read-only; trains nothing, writes no model,
converts nothing (never fp16 v6 — plan §4 trap 2), and touches no env var that
changes deployed behaviour. `ZT_RAW_FRONTEND` is never read or set here: the
real-silicon cohort gets its calibration through an explicit argument, which is
the same structural on/off rule `core/ai_defense/raw_ingest.py` documents.

Two modes:

    python bench_serving_latency.py --guard   # L0: md5 + git + describe() baseline
    python bench_serving_latency.py --bench   # L1: the five latency cells

MEASUREMENT HYGIENE (plan §4 trap 1). Workstream D found that on Windows,
spawning TensorFlow-loading CHILD processes makes the OS trim the parent's
working set and evict its own TFLite pages, inflating later wall-clock numbers.
This script therefore runs everything in ONE process, spawns no children, and is
meant to be run standalone rather than under the full pytest suite.

Every number is SYNTHETIC / local-host unless its cell says REAL SILICON
(project honesty rule).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

OUT_DIR = ROOT / "models" / "robustness" / "reports"
GUARD_JSON = OUT_DIR / "serving_latency_baseline.json"
BENCH_JSON = OUT_DIR / "serving_latency_measured.json"

V6_H5 = ROOT / "models" / "trained" / "zerotrust_ai_v6.h5"
V6_TFL = ROOT / "models" / "trained" / "zerotrust_ai_v6.tflite"
CALIB = ROOT / "vlsi" / "reports" / "frontend_calibration.json"

#: The frozen five (SERVING_LATENCY_PLAN.md gate L0 / FUTURE_WORK §6 invariant 3).
FROZEN_MD5 = {
    "models/trained/zerotrust_ai_v1.h5":     "9A2F8F4B8F077E65AD695253A8FC908A",
    "models/trained/zerotrust_ai_v5.h5":     "ED267812F9E67BA38BB8923175A4759E",
    "models/trained/zerotrust_ai_v5.tflite": "FAF9E42389E55FB69ABAB881D2EF242A",
    "models/trained/zerotrust_ai_v6.h5":     "9379447D2F3AAD9D366F64DB994389DF",
    "models/trained/zerotrust_ai_v6.tflite": "764BEE4E271D76384965DF242C65B5B2",
}


# --------------------------------------------------------------------------- #
# L0 — guard
# --------------------------------------------------------------------------- #
def _md5(p: Path) -> str:
    h = hashlib.md5()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True,
                          text=True, check=True).stdout.strip()


def guard() -> dict:
    """Frozen-artefact + repo-state snapshot. 'exit 0' is not evidence."""
    md5s = {rel: _md5(ROOT / rel) for rel in FROZEN_MD5}
    mismatches = {k: {"expected": FROZEN_MD5[k], "actual": v}
                  for k, v in md5s.items() if v != FROZEN_MD5[k]}

    from core.model_registry import describe
    status = _git("status", "--porcelain")

    return {
        "stage": "L0",
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "git_head": _git("rev-parse", "HEAD"),
        "git_status_porcelain": status,
        "git_tree_clean": status == "",
        "frozen_md5": md5s,
        "frozen_md5_mismatches": mismatches,
        "frozen_md5_all_match": not mismatches,
        "zt_env": {k: v for k, v in sorted(os.environ.items())
                   if k.startswith("ZT_")},
        "describe": describe(),
        "host": {"platform": platform.platform(),
                 "python": sys.version.split()[0],
                 "cpu_count": os.cpu_count()},
    }


# --------------------------------------------------------------------------- #
# L1 — measurement helpers
# --------------------------------------------------------------------------- #
def timeit(fn, n: int, warmup: int = 20) -> dict:
    """Per-call wall-clock in ms. Warm-up iterations are discarded, not averaged."""
    for _ in range(warmup):
        fn()
    samples = np.empty(n, dtype=np.float64)
    for i in range(n):
        t0 = time.perf_counter()
        fn()
        samples[i] = (time.perf_counter() - t0) * 1000.0
    return {
        "n": int(n),
        "mean_ms": round(float(samples.mean()), 4),
        "p50_ms": round(float(np.percentile(samples, 50)), 4),
        "p95_ms": round(float(np.percentile(samples, 95)), 4),
        "p99_ms": round(float(np.percentile(samples, 99)), 4),
        "min_ms": round(float(samples.min()), 4),
        "max_ms": round(float(samples.max()), 4),
    }


def _engine(path: Path, use_tflite: bool):
    from core.ai_defense.inference_engine import InferenceEngine
    eng = InferenceEngine(str(path), use_tflite=use_tflite, confidence_threshold=0.5)
    eng.load_model()
    return eng


def _synthetic_benign_features(n_traces: int, fv: int) -> np.ndarray:
    from models.training_data.generate_dataset import batch_power_features, gen_normal
    from models.robustness.real_trace_ood import TRACE_LEN
    rng = np.random.default_rng(20260731)
    return batch_power_features(gen_normal(n_traces, TRACE_LEN, rng), fv)


def _real_windows() -> np.ndarray:
    """REAL SILICON: held-out Nexys A7-50T captures run06/08/11 (91 windows)."""
    from vlsi.sca.calibrate_frontend import EVAL_RUNS, FACTOR3, load_strobed
    from vlsi.sca.v5rs_bridge import window
    return window([load_strobed(FACTOR3 / r) for r in EVAL_RUNS])


def bench(n_fast: int = 300, n_slow: int = 120) -> dict:
    from core.model_registry import active_feature_version

    fv = active_feature_version()
    feats = _synthetic_benign_features(64, fv)
    one = feats[0]

    cells: dict = {}

    # --- cell 1: TFLite single-trace predict() -- the gateway-resolved backend --
    eng_tfl = _engine(V6_TFL, use_tflite=True)
    cells["1_tflite_predict_single"] = {
        "backend": eng_tfl._backend, "artefact": V6_TFL.name,
        "label": "SYNTHETIC / local-host",
        **timeit(lambda: eng_tfl.predict(one), n_fast),
    }

    # --- cell 2: Keras h5 predict() -- the ~87 ms claim under test ------------
    eng_h5 = _engine(V6_H5, use_tflite=False)
    cells["2_keras_predict_single"] = {
        "backend": eng_h5._backend, "artefact": V6_H5.name,
        "label": "SYNTHETIC / local-host",
        "note": "InferenceEngine._forward uses Model.predict(); this is the "
                "call site hw_sim/hil_runner.py:215 uses.",
        **timeit(lambda: eng_h5.predict(one), n_slow),
    }

    # --- cell 3: same Keras graph, called directly. MEASURED ONLY ------------- #
    # Two variants, because the first run showed the eager call is SLOWER than
    # Model.predict() -- which on its own would only say "eager is slow". The
    # tf.function variant is the fair comparison: same graph, traced once, no
    # tf.data pipeline. Both are wired into nothing (plan L1 cell 3).
    seq = eng_h5._to_sequence(one)
    model = eng_h5._model
    cells["3_keras_direct_call"] = {
        "backend": "keras(__call__)", "artefact": V6_H5.name,
        "label": "SYNTHETIC / local-host",
        "note": "model(seq, training=False), eager. Measurement only.",
        **timeit(lambda: np.asarray(model(seq, training=False))[0], n_fast),
    }

    import tensorflow as tf

    @tf.function(reduce_retracing=True)
    def _traced(x):
        return model(x, training=False)

    seq_t = tf.constant(seq)
    cells["3b_keras_tf_function"] = {
        "backend": "keras(tf.function)", "artefact": V6_H5.name,
        "label": "SYNTHETIC / local-host",
        "note": "Same graph traced once via tf.function; the fair comparison "
                "against Model.predict()'s internal traced step. Measurement only.",
        **timeit(lambda: np.asarray(_traced(seq_t))[0], n_fast),
    }

    # --- cell 4: stage breakdown on the REAL-SILICON path ---------------------
    from core.ai_defense.raw_ingest import features_from_raw
    raw = _real_windows()
    real_feats, meta = features_from_raw(raw, frontend=str(CALIB))
    n_win = int(raw.shape[0])

    def _fe_batch():
        features_from_raw(raw, frontend=str(CALIB))

    fe_batch = timeit(_fe_batch, 20, warmup=3)
    rf = real_feats[0]
    cells["4_real_silicon_stage_breakdown"] = {
        "label": "REAL SILICON substrate (Nexys A7-50T held-out run06/08/11); "
                 "latency itself is local-host",
        "windows": n_win,
        "calibration": {k: meta.get(k) for k in
                        ("calibration_path", "board_serial", "board_serial_match",
                         "feature_version", "calib_drift_rate")},
        "features_from_raw_batch_ms": fe_batch,
        "features_from_raw_per_window_ms": round(fe_batch["mean_ms"] / n_win, 4),
        "predict_keras_ms": timeit(lambda: eng_h5.predict(rf), n_slow),
        "predict_tflite_ms": timeit(lambda: eng_tfl.predict(rf), n_fast),
    }

    # --- cell 5: predict_batch per-trace, both backends ----------------------- #
    cells["5_predict_batch_per_trace"] = {
        "label": "SYNTHETIC / local-host",
        "batch_size": 32, "traces": int(feats.shape[0]),
        "note": "TFLite resizes + re-allocates the input tensor twice per batch "
                "(inference_engine.py:156-164); that cost is inside these numbers.",
        "tflite_wall_ms_per_batchcall": timeit(
            lambda: eng_tfl.predict_batch(feats, batch_size=32), 20, warmup=3),
        "keras_wall_ms_per_batchcall": timeit(
            lambda: eng_h5.predict_batch(feats, batch_size=32), 10, warmup=2),
    }
    for k in ("tflite", "keras"):
        w = cells["5_predict_batch_per_trace"][f"{k}_wall_ms_per_batchcall"]["mean_ms"]
        cells["5_predict_batch_per_trace"][f"{k}_per_trace_ms"] = \
            round(w / int(feats.shape[0]), 4)

    return {
        "stage": "L1",
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "git_head": _git("rev-parse", "HEAD"),
        "feature_version": fv,
        "slo_reference": {"single_trace_p99_ms": 10.0,
                          "g7_measured_ms": 2.54,
                          "claim_under_test_ms": 87.0},
        "process_model": "single process, no child processes spawned "
                         "(WORKSTREAM_D_HANDOFF.md §5.2 working-set trap)",
        "cells": cells,
    }


# --------------------------------------------------------------------------- #
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--guard", action="store_true", help="L0 baseline snapshot")
    ap.add_argument("--bench", action="store_true", help="L1 latency cells")
    args = ap.parse_args()
    if not (args.guard or args.bench):
        ap.error("pass --guard or --bench")

    OUT_DIR.mkdir(parents=True, exist_ok=True)

    if args.guard:
        r = guard()
        GUARD_JSON.write_text(json.dumps(r, indent=2), encoding="utf-8")
        print(json.dumps(r, indent=2))
        print(f"\n-> {GUARD_JSON}")
        if not r["frozen_md5_all_match"]:
            print("GATE L0 FAIL: frozen artefact md5 mismatch", file=sys.stderr)
            return 1
        print("GATE L0: frozen md5 5/5 match; tree clean =", r["git_tree_clean"])

    if args.bench:
        r = bench()
        BENCH_JSON.write_text(json.dumps(r, indent=2), encoding="utf-8")
        print(json.dumps(r["cells"], indent=2))
        print(f"\n-> {BENCH_JSON}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
