"""PERF suite -- wall-clock bars live here, not in the unit suite (R2 item 0).

``test_single_latency_under_target`` used to sit in ``tests/unit`` and failed
whenever the host was busy (R2 2f36418: 1 failed under a full-suite run, passes
alone). A wall-clock bar measures the host as much as the code, so it does not
belong in a suite whose contract is "0 failed".

Rule (3x200): THREE independent runs of 200 predictions each, a fresh engine
and a reset counter per run; the gate must pass in EVERY run. One bad run is a
failure -- it is not averaged away.

Run alone, on an idle host:   python -m pytest tests/perf -m perf
``pytest.ini`` keeps ``tests/perf`` out of the default (unit) collection.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

TFLITE = "models/trained/zerotrust_ai_v1.tflite"
RUNS, N = 3, 200
P99_BAR_MS, MIN_IPS = 10.0, 100.0          # the spec target the unit test held

pytestmark = [pytest.mark.perf, pytest.mark.wallclock,
              pytest.mark.skipif(not Path(TFLITE).exists(),
                                 reason="trained model missing")]


def _one_run(seed: int) -> dict:
    pytest.importorskip("tensorflow")
    from core.ai_defense.inference_engine import InferenceEngine
    eng = InferenceEngine(TFLITE, use_tflite=True)
    eng.load_model()
    rng = np.random.default_rng(seed)
    eng.predict(rng.standard_normal(80).astype(np.float32))      # warm the interpreter
    eng.reset_stats()
    for _ in range(N):
        eng.predict(rng.standard_normal(80).astype(np.float32))
    stats = eng.get_throughput_stats()
    assert stats["count"] == N
    return stats


@pytest.mark.parametrize("run", range(RUNS))
def test_single_latency_under_target(run):
    stats = _one_run(seed=1000 + run)
    assert stats["p99_latency_ms"] < P99_BAR_MS, f"run {run}: {stats}"
    assert stats["inferences_per_sec"] > MIN_IPS, f"run {run}: {stats}"
