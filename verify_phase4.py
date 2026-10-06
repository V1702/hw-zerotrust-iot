#!/usr/bin/env python3
"""Phase 4 Self-Verification — MANDATORY"""
from core.result_store import require_committed_tree  # R2 item 5
require_committed_tree(__file__)
import sys, json, time, subprocess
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
    "phase":"4","phase_name":"Policy Engine & Micro-Segmentation",
    "timestamp": datetime.utcnow().isoformat()+"Z",
    "checks":{},"metrics":{},"overall_status":"PASS"
}

# CHECK 1: Files exist
required = ["core/zerotrust/policy_engine.py",
            "core/zerotrust/micro_seg.py",
            "config/policies/default_policies.yaml",
            "config/policies/emergency_policies.yaml",
            "tests/unit/test_zerotrust_policy.py"]
missing = [f for f in required if not Path(f).exists()]
results["checks"]["policy_files"] = {
    "status":"PASS" if not missing else "FAIL","missing":missing
}

# CHECK 2: Policy evaluation correctness
try:
    from core.zerotrust.policy_engine import PolicyEngine
    pe = PolicyEngine()
    pe.load_policies("config/policies/default_policies.yaml")

    test_cases = [
        ("sensor_001","publish:sensors/room1/temperature",
         {"trust_level":"hardware"},True),
        ("sensor_001","publish:commands/reboot",
         {"trust_level":"hardware"},False),
        ("unknown_dev","admin:system",
         {"trust_level":"unknown"},False),
    ]
    correct = 0
    for dev, action, ctx, expected in test_cases:
        decision = pe.evaluate(dev, action, ctx)
        if decision["allow"] == expected:
            correct += 1

    acc = (correct / len(test_cases)) * 100
    results["metrics"]["policy_accuracy_pct"] = acc
    results["checks"]["policy_accuracy"] = {
        "status":"PASS" if acc == 100.0 else "FAIL",
        "expected":"100%","actual":f"{acc:.1f}%"
    }

    t0 = time.perf_counter_ns()
    for _ in range(1000):
        pe.evaluate("sensor_001","publish:sensors/t/temp",{"trust_level":"hardware"})
    eval_ms = (time.perf_counter_ns() - t0) / 1e6 / 1000
    results["metrics"]["policy_eval_avg_ms"] = round(eval_ms, 4)
    results["checks"]["policy_eval_speed"] = {
        "status":"PASS" if eval_ms < 5.0 else "FAIL",
        "expected":"< 5ms avg","actual":f"{eval_ms:.4f}ms"
    }
except Exception as e:
    for k in ["policy_accuracy","policy_eval_speed"]:
        results["checks"][k] = {"status":"FAIL","error":str(e)}

# CHECK 3: Micro-segmentation
try:
    from core.zerotrust.micro_seg import MicroSegmentation
    ms = MicroSegmentation()
    seg = ms.create_segment("seg_test","10.99.0.0/24",["dev_001","dev_002"])
    ms.assign_device("dev_001","seg_test")
    found_seg = ms.get_device_segment("dev_001")
    ms.isolate_device("dev_001","test isolation")
    isolated_seg = ms.get_device_segment("dev_001")

    results["checks"]["segmentation"] = {
        "status":"PASS" if found_seg.id == "seg_test" else "FAIL",
        "expected":"Device in seg_test"
    }
    results["checks"]["device_isolation"] = {
        "status":"PASS" if isolated_seg.id == "segment_quarantine" else "FAIL",
        "expected":"Device in quarantine"
    }
except Exception as e:
    for k in ["segmentation","device_isolation"]:
        results["checks"][k] = {"status":"FAIL","error":str(e)}

# CHECK 4: Test coverage
r = subprocess.run("python -m pytest tests/unit/test_zerotrust_policy.py --cov=core/zerotrust --cov-report=json -q",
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
if results["overall_status"] == "FAIL":
    print(f"\n⚠  PHASE 4 FAILED — Fix: {fails}")
    sys.exit(1)
print("\n✅  PHASE 4 COMPLETE — Proceed to Phase 5.")
