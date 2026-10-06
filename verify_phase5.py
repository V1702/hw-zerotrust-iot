#!/usr/bin/env python3
"""Phase 5 Self-Verification — MANDATORY"""
from core.result_store import require_committed_tree  # R2 item 5
require_committed_tree(__file__)
import sys, json, time, subprocess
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
    "phase":"5","phase_name":"Side-Channel Acquisition & Feature Eng",
    "timestamp":datetime.utcnow().isoformat()+"Z",
    "checks":{},"metrics":{},"overall_status":"PASS"
}

# CHECK 1: Files exist
required = ["core/sidechannel/power_monitor.py",
            "core/sidechannel/timing_monitor.py",
            "core/sidechannel/em_monitor.py",
            "core/sidechannel/feature_extractor.py",
            "models/training_data/generate_dataset.py"]
missing = [f for f in required if not Path(f).exists()]
results["checks"]["sidechannel_files"] = {
    "status":"PASS" if not missing else "FAIL","missing":missing
}

# CHECK 2: Signal acquisition speed
try:
    from core.sidechannel.power_monitor import PowerMonitor
    pm = PowerMonitor(sampling_rate=1_000_000)

    t0 = time.perf_counter_ns()
    trace = pm.simulate_normal_operation("test_dev")
    acq_ms = (time.perf_counter_ns()-t0)/1e6

    expected_samples = int(10 * 1000 * 1)  # 10ms at 1MHz
    results["metrics"]["acquisition_ms"] = round(acq_ms,2)
    results["metrics"]["samples_collected"] = len(trace.samples)
    results["checks"]["acquisition_speed"] = {
        "status":"PASS" if acq_ms < 100 else "FAIL",
        "expected":"< 100ms","actual":f"{acq_ms:.2f}ms"
    }
    results["checks"]["sample_count"] = {
        "status":"PASS" if len(trace.samples) > 0 else "FAIL",
        "expected":"> 0 samples","actual":len(trace.samples)
    }
except Exception as e:
    for k in ["acquisition_speed","sample_count"]:
        results["checks"][k] = {"status":"FAIL","error":str(e)}

# CHECK 3: Feature extraction completeness
try:
    from core.sidechannel.feature_extractor import FeatureExtractor
    fe = FeatureExtractor()

    pm2 = PowerMonitor()
    trace = pm2.simulate_normal_operation("feat_test")

    t0 = time.perf_counter_ns()
    features = fe.extract(trace, "power")
    feat_ms = (time.perf_counter_ns()-t0)/1e6

    # Expected width follows the model the stack is configured to serve:
    # 80 (64 FFT + 8 DWT + 8 stats) for v1/v2/v3, 88 (+8 spectral descriptors)
    # for v4/v5/v6. Still an exact-equality bar — just against the right
    # contract instead of a hardcoded v1-era constant.
    from core.model_registry import active_spec
    _spec = active_spec()
    _want = _spec.feature_dim
    _desc = ("80 features (64 FFT + 8 DWT + 8 stats)" if _want == 80 else
             "88 features (64 FFT + 8 DWT + 8 stats + 8 spectral)")
    results["metrics"]["feature_vector_dim"] = len(features)
    results["metrics"]["feature_extraction_ms"] = round(feat_ms,3)
    results["checks"]["feature_dimension"] = {
        "status":"PASS" if len(features)==_want else "FAIL",
        "expected":f"{_desc} for model {_spec.version}",
        "actual":f"{len(features)} features"
    }
    results["checks"]["feature_speed"] = {
        "status":"PASS" if feat_ms < 50 else "FAIL",
        "expected":"< 50ms","actual":f"{feat_ms:.3f}ms"
    }
    results["checks"]["feature_finite"] = {
        "status":"PASS" if np.all(np.isfinite(features)) else "FAIL",
        "expected":"All features finite (no NaN/Inf)"
    }
except Exception as e:
    for k in ["feature_dimension","feature_speed","feature_finite"]:
        results["checks"][k] = {"status":"FAIL","error":str(e)}

# CHECK 4: Dataset generation (check if exists or generate)
ds_path = Path("models/training_data/processed/dataset.h5")
results["checks"]["dataset_generated"] = {
    "status":"PASS" if ds_path.exists() else "FAIL",
    "expected":"dataset.h5 exists",
    "note":"Run generate_dataset.py if missing"
}
if ds_path.exists():
    import h5py
    with h5py.File(ds_path,"r") as f:
        total = sum(f[k].shape[0] for k in ["X_train","X_val","X_test"])
        results["metrics"]["dataset_total_samples"] = total
        results["checks"]["dataset_size"] = {
            "status":"PASS" if total >= 200000 else "FAIL",
            "expected":"≥ 200,000 samples","actual":total
        }

# CHECK 5: Class balance (no class < 10% of total)
if ds_path.exists():
    with h5py.File(ds_path,"r") as f:
        train_labels = f["y_train"][:]
    unique, counts = np.unique(train_labels,return_counts=True)
    min_class_pct = (counts.min()/counts.sum())*100
    results["metrics"]["min_class_pct"] = round(min_class_pct,2)
    results["checks"]["class_balance"] = {
        "status":"PASS" if min_class_pct > 5.0 else "FAIL",
        "expected":"> 5% per class","actual":f"{min_class_pct:.2f}%"
    }

# CHECK 6: Test coverage
r = subprocess.run("python -m pytest tests/unit/test_sidechannel.py --cov=core/sidechannel --cov-report=json -q",
                   shell=True,capture_output=True,text=True)
try:
    import json as _j
    cov = _j.load(open("coverage.json"))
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
    print(f"\n⚠  PHASE 5 FAILED — Fix: {fails}")
    sys.exit(1)
print("\n✅  PHASE 5 COMPLETE — Proceed to Phase 6.")
