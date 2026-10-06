#!/usr/bin/env python3
"""Phase 7 Self-Verification — MANDATORY"""
from core.result_store import require_committed_tree  # R2 item 5
require_committed_tree(__file__)
import sys, json, time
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
    "phase":"7","phase_name":"Real-Time Inference Engine",
    "timestamp":datetime.utcnow().isoformat()+"Z",
    "checks":{},"metrics":{},"overall_status":"PASS"
}

# CHECK 1: Files exist
required = ["core/ai_defense/inference_engine.py",
            "core/ai_defense/monitoring_pipeline.py",
            "core/ai_defense/alerter.py"]
missing = [f for f in required if not Path(f).exists()]
results["checks"]["inference_files"] = {
    "status":"PASS" if not missing else "FAIL","missing":missing
}

# CHECK 2: Single inference latency
try:
    from core.ai_defense.inference_engine import InferenceEngine
    engine = InferenceEngine("models/trained/zerotrust_ai_v1.tflite",use_tflite=True)
    engine.load_model()

    dummy = np.random.randn(80).astype(np.float32)
    latencies = []
    for _ in range(100):
        t0 = time.perf_counter_ns()
        pred = engine.predict(dummy)
        latencies.append((time.perf_counter_ns()-t0)/1e6)

    p50 = np.percentile(latencies,50)
    p95 = np.percentile(latencies,95)
    p99 = np.percentile(latencies,99)

    results["metrics"]["latency_p50_ms"] = round(p50,3)
    results["metrics"]["latency_p95_ms"] = round(p95,3)
    results["metrics"]["latency_p99_ms"] = round(p99,3)

    results["checks"]["p99_latency"] = {
        "status":"PASS" if p99 < 10.0 else "FAIL",
        "expected":"p99 < 10ms","actual":f"{p99:.3f}ms"
    }
except Exception as e:
    results["checks"]["p99_latency"] = {"status":"FAIL","error":str(e)}

# CHECK 3: Throughput test
try:
    from core.ai_defense.inference_engine import InferenceEngine
    engine = InferenceEngine("models/trained/zerotrust_ai_v1.tflite")
    engine.load_model()

    batch = np.random.randn(1000,80).astype(np.float32)
    t0 = time.perf_counter_ns()
    preds = engine.predict_batch(batch,batch_size=32)
    total_ms = (time.perf_counter_ns()-t0)/1e6
    throughput = 1000 / (total_ms/1000)

    results["metrics"]["throughput_inf_per_sec"] = round(throughput,1)
    results["checks"]["throughput"] = {
        "status":"PASS" if throughput > 100 else "FAIL",
        "expected":"> 100 inf/sec","actual":f"{throughput:.1f} inf/sec"
    }
    results["checks"]["prediction_completeness"] = {
        "status":"PASS" if len(preds)==1000 else "FAIL",
        "expected":"1000 predictions","actual":len(preds)
    }
except Exception as e:
    for k in ["throughput","prediction_completeness"]:
        results["checks"][k] = {"status":"FAIL","error":str(e)}

# CHECK 4: Alert creation
try:
    from core.ai_defense.alerter import SecurityAlerter
    from core.ai_defense.inference_engine import InferenceEngine
    engine = InferenceEngine("models/trained/zerotrust_ai_v1.tflite")
    engine.load_model()
    pred = engine.predict(np.random.randn(80).astype(np.float32))
    alerter = SecurityAlerter()
    alert = alerter.create_alert("test_device_007", pred)
    results["checks"]["alert_creation"] = {
        "status":"PASS" if alert.alert_id and alert.level else "FAIL",
        "expected":"Alert with alert_id and level"
    }
except Exception as e:
    results["checks"]["alert_creation"] = {"status":"FAIL","error":str(e)}

fails = [k for k,v in results["checks"].items() if "FAIL" in str(v["status"])]
results["overall_status"] = "FAIL" if fails else "PASS"
print(json.dumps(results,indent=2))
if results["overall_status"]=="FAIL":
    print(f"\n⚠  PHASE 7 FAILED — Fix: {fails}")
    print("   p99 > 10ms: use TFLite quantized model, pre-allocate tensors")
    print("   Throughput < 100: enable batch optimization, check CPU usage")
    sys.exit(1)
print("\n✅  PHASE 7 COMPLETE — Inference engine ready. Proceed to Phase 8.")
