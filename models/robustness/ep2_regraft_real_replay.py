"""§7 route C axis 4 — the ep2 re-graft candidate on the 25 REAL captures.

WHY THIS NEEDS A CONTROL, AND WHY THE CONTROL IS NOT THE COMMITTED NUMBER
========================================================================
The committed 5/775 was served through the **tflite** engine. The candidate
exists only as an `.h5`. Comparing candidate-keras against deployed-tflite would
attribute a backend delta to the model, so **both** are scored here through the
identical keras path, with the same registry-rung front-end and the band unset:

* **control** = `models/trained/zerotrust_ai_v6.h5` — the DEPLOYED model, opened
  read-only and md5-guarded before and after;
* **candidate** = the ep2 re-graft.

If the control reproduces the committed 5 FPs, it doubles as a faithfulness gate
and the tflite/keras paths agree. If it does not, that is a **backend-delta
finding to report**, and the candidate is judged against the control — never
against the committed tflite figure.

Engines are constructed explicitly rather than through the `@lru_cache(maxsize=1)`
factory, because two configurations in one interpreter is the trap that cost
§4.8 L3 a whole run.

REAL silicon, benign only, ONE board, n=25 captures / 775 windows. **No FP-rate
reduction is claimable at this n** (CP95 [0.210 %, 1.499 %]) and none is claimed.
NOTHING IS PROMOTED.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

DEPLOYED = "models/trained/zerotrust_ai_v6.h5"
DEPLOYED_MD5 = "9379447d2f3aad9d366f64db994389df"
OUT = REPO / "models" / "robustness" / "reports" / "ep2_regraft_real_replay.json"

COMMITTED_TFLITE = {"n_windows": 775, "fp": 5, "classes": {"NO_ATTACK": 770,
                                                           "FAULT": 4, "DPA": 1}}


def md5(p: str) -> str:
    return hashlib.md5(Path(p).read_bytes()).hexdigest()


def cp95(k: int, n: int) -> list[float]:
    from scipy.stats import beta
    lo = 0.0 if k == 0 else float(beta.ppf(0.025, k, n - k + 1))
    hi = 1.0 if k == n else float(beta.ppf(0.975, k + 1, n - k))
    return [round(lo, 6), round(hi, 6)]


def score_model(model_path: str) -> dict:
    """Serve all 25 captures through one explicitly-built keras engine."""
    from core.ai_defense.inference_engine import InferenceEngine
    from core.sidechannel.feature_extractor import FeatureExtractor
    from models.robustness.live_traffic_run import (arm_front_end,
                                                    windows_from_capture, RUNS)

    front_end = arm_front_end()
    engine = InferenceEngine(model_path, use_tflite=False)
    engine.load_model()
    fe = FeatureExtractor()

    from types import SimpleNamespace
    captures = []
    for path in sorted(RUNS.glob("run*.csv")):
        rows = []
        for row in windows_from_capture(path):
            feats = fe.extract(SimpleNamespace(
                device_id="nexys_a7_50t_real",
                samples=np.asarray(row, dtype=np.float32)), "power")
            p = engine.predict(feats)
            rows.append({"class_name": p["class_name"],
                         "is_attack": bool(p["is_attack"]),
                         "margin": round(float(p["margin"]), 6)})
        captures.append({"capture": path.name, "n_windows": len(rows),
                         "classes": dict(Counter(r["class_name"] for r in rows)),
                         "attacks": sum(1 for r in rows if r["is_attack"]),
                         "fp_windows": [{"w": i, "class_name": r["class_name"],
                                         "margin": r["margin"]}
                                        for i, r in enumerate(rows) if r["is_attack"]],
                         "margin_min": round(min(r["margin"] for r in rows), 6)})
    n = sum(c["n_windows"] for c in captures)
    k = sum(c["attacks"] for c in captures)
    classes = Counter()
    for c in captures:
        classes.update(c["classes"])
    return {"model": model_path, "backend": "keras (h5)", "front_end": front_end,
            "n_windows": n, "fp": k, "fp_rate": round(k / n, 6),
            "fp_rate_cp95": cp95(k, n), "classes": dict(classes),
            "fp_captures": [c["capture"] for c in captures if c["attacks"]],
            "captures": captures}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--candidate", default="models/trained/_v6_ep2_regraft.h5")
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args()

    assert md5(DEPLOYED) == DEPLOYED_MD5, "deployed v6 CHANGED"

    print("[1/2] CONTROL — deployed v6.h5 through the keras path ...", flush=True)
    control = score_model(DEPLOYED)
    print(f"      {control['fp']}/{control['n_windows']} {control['classes']}",
          flush=True)

    print("[2/2] CANDIDATE — the ep2 re-graft ...", flush=True)
    cand = score_model(args.candidate)
    print(f"      {cand['fp']}/{cand['n_windows']} {cand['classes']}", flush=True)

    assert md5(DEPLOYED) == DEPLOYED_MD5, "deployed v6 CHANGED during the run"

    same_backend = (control["fp"] == COMMITTED_TFLITE["fp"]
                    and control["classes"] == COMMITTED_TFLITE["classes"])
    report = {
        "study": "§7 route C axis 4 — REAL-silicon FP, candidate vs deployed",
        "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "provenance": "REAL silicon, benign only, ONE board (210292B578F2A), "
                      "25 captures / 775 windows. ADDITIONAL — no committed "
                      "number is recomputed.",
        "committed_tflite_reference": COMMITTED_TFLITE,
        "backend_agreement": {
            "control_reproduces_the_committed_tflite_result": same_backend,
            "note": "if False this is a BACKEND-DELTA finding; the candidate is "
                    "then judged against the control, never against the "
                    "committed tflite figure",
        },
        "control_deployed_v6_h5": control,
        "candidate_ep2_regraft": cand,
        "delta_fp": cand["fp"] - control["fp"],
        "power_caveat":
            "n = 775 windows on ONE board. The control's CP95 is "
            f"{control['fp_rate_cp95']} and the candidate's is "
            f"{cand['fp_rate_cp95']}. Any difference of a few windows sits "
            "inside both intervals, so NO FP-rate improvement is claimable "
            "here and none is claimed. This axis is a NO-REGRESSION check.",
        "promoted": False,
    }
    Path(args.out).write_text(json.dumps(report, indent=2))
    print(f"\nwrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
