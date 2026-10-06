#!/usr/bin/env python3
"""Phase 6 Self-Verification — MANDATORY"""
from core.result_store import require_committed_tree  # R2 item 5
require_committed_tree(__file__)
import sys, json, subprocess
import numpy as np
from datetime import datetime
from pathlib import Path

# Force UTF-8 stdout so the success banner prints cleanly when this verifier is
# run via a piped subprocess on a cp1252 Windows console (e.g. verify_phase12).
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

sys.path.insert(0,".")
results = {
    "phase":"6","phase_name":"AI Defense Model Training",
    "timestamp":datetime.utcnow().isoformat()+"Z",
    "checks":{},"metrics":{},"overall_status":"PASS"
}

# CHECK 1: Model files exist
required = ["models/trained/zerotrust_ai_v1.h5",
            "models/trained/zerotrust_ai_v1.tflite",
            "models/trained/model_metadata.json",
            "models/trained/training_report.json"]
missing = [f for f in required if not Path(f).exists()]
results["checks"]["model_files"] = {
    "status":"PASS" if not missing else "FAIL","missing":missing
}

# CHECK 2: Model accuracy from training report
if Path("models/trained/training_report.json").exists():
    import json as _j
    report = _j.load(open("models/trained/training_report.json"))
    acc = report.get("test_accuracy",0)
    f1 = report.get("test_f1_macro",0)
    fp_rate = report.get("false_positive_rate",1)
    fn_rate = report.get("false_negative_rate",1)

    results["metrics"]["test_accuracy"] = acc
    results["metrics"]["f1_macro"] = f1
    results["metrics"]["false_positive_rate"] = fp_rate
    results["metrics"]["false_negative_rate"] = fn_rate

    results["checks"]["model_accuracy"] = {
        "status":"PASS" if acc >= 0.97 else "FAIL",
        "expected":"≥ 97.0%","actual":f"{acc*100:.2f}%"
    }
    results["checks"]["false_positive_rate"] = {
        "status":"PASS" if fp_rate <= 0.02 else "FAIL",
        "expected":"≤ 2%","actual":f"{fp_rate*100:.2f}%"
    }
    results["checks"]["false_negative_rate"] = {
        "status":"PASS" if fn_rate <= 0.01 else "FAIL",
        "expected":"≤ 1%","actual":f"{fn_rate*100:.2f}%"
    }
    results["checks"]["f1_score"] = {
        "status":"PASS" if f1 >= 0.96 else "FAIL",
        "expected":"≥ 96.0%","actual":f"{f1*100:.2f}%"
    }

# CHECK 3: TFLite model valid + size
tflite_path = Path("models/trained/zerotrust_ai_v1.tflite")
if tflite_path.exists():
    size_mb = tflite_path.stat().st_size / 1e6
    results["metrics"]["tflite_size_mb"] = round(size_mb,2)
    results["checks"]["tflite_size"] = {
        "status":"PASS" if size_mb < 50 else "FAIL",
        "expected":"< 50MB","actual":f"{size_mb:.2f}MB"
    }
    try:
        import tensorflow as tf
        interpreter = tf.lite.Interpreter(str(tflite_path))
        interpreter.allocate_tensors()
        results["checks"]["tflite_valid"] = {
            "status":"PASS","expected":"TFLite model loads"
        }
    except Exception as e:
        results["checks"]["tflite_valid"] = {"status":"FAIL","error":str(e)}

# CHECK 4: Classifier smoke test
try:
    from core.ai_defense.attack_classifier import AttackClassifier
    clf = AttackClassifier()
    # feature width follows the configured model (80 for v1/v2/v3, 88 for v4+)
    from core.model_registry import active_spec
    dummy = np.random.randn(active_spec().feature_dim).astype(np.float32)
    result = clf.classify(dummy)
    results["checks"]["classifier_smoke_test"] = {
        "status":"PASS" if "attack_type" in result and "confidence" in result else "FAIL",
        "expected":"result has attack_type + confidence fields"
    }
except Exception as e:
    results["checks"]["classifier_smoke_test"] = {"status":"FAIL","error":str(e)}

# CHECK 5: Test coverage
r = subprocess.run("python -m pytest tests/unit/test_ai_defense.py --cov=core/ai_defense --cov-report=json -q",
                   shell=True,capture_output=True,text=True)
try:
    import json as _j2
    cov = _j2.load(open("coverage.json"))
    pct = cov["totals"]["percent_covered"]
    results["metrics"]["test_coverage_pct"] = round(pct,1)
    results["checks"]["test_coverage"] = {
        "status":"PASS" if pct>=85 else "FAIL",
        "expected":"≥ 85%","actual":f"{pct:.1f}%"
    }
except: results["checks"]["test_coverage"] = {"status":"FAIL"}

fails = [k for k,v in results["checks"].items() if "FAIL" in str(v["status"])]
results["overall_status"] = "FAIL" if fails else "PASS"
print(json.dumps(results,indent=2))
if results["overall_status"]=="FAIL":
    print(f"\n⚠  PHASE 6 FAILED — Fix: {fails}")
    print("   If accuracy < 97%: increase epochs, tune learning rate, check data balance")
    sys.exit(1)
print("\n✅  PHASE 6 COMPLETE — Model trained. Proceed to Phase 7.")
