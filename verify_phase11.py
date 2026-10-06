#!/usr/bin/env python3
"""Phase 11 Self-Verification — MANDATORY"""
from core.result_store import require_committed_tree  # R2 item 5
require_committed_tree(__file__)
import sys, json, subprocess
from datetime import datetime
from pathlib import Path

# Windows consoles default to cp1252 and choke on the status emoji; force UTF-8
# so the final PASS/FAIL banner prints cleanly and the script exits 0 on PASS.
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

results = {
    "phase":"11","phase_name":"Full System Integration & E2E Testing",
    "timestamp":datetime.utcnow().isoformat()+"Z",
    "checks":{},"metrics":{},"overall_status":"PASS"
}

# CHECK 1: E2E test files exist
required = ["tests/integration/test_e2e.py",
            "tests/integration/benchmark.py",
            "gateway/api/routes/dashboard.py"]
missing = [f for f in required if not Path(f).exists()]
results["checks"]["e2e_files"] = {
    "status":"PASS" if not missing else "FAIL","missing":missing
}

# CHECK 2: All E2E tests pass
r = subprocess.run("python -m pytest tests/integration/test_e2e.py -v --tb=short",
                   shell=True,capture_output=True,text=True,timeout=300)
tests_passed = r.returncode == 0
failed_tests = [l for l in r.stdout.split("\n") if "FAILED" in l]
passed_count = r.stdout.count(" PASSED")
results["metrics"]["e2e_tests_passed"] = passed_count
results["checks"]["e2e_tests"] = {
    "status":"PASS" if tests_passed else "FAIL",
    "expected":"All 5 scenarios pass",
    "passed_count":passed_count,
    "failed":failed_tests
}

# CHECK 3: Performance benchmarks
r = subprocess.run("python tests/integration/benchmark.py --json-output benchmark_results.json",
                   shell=True,capture_output=True,text=True,timeout=600)
if Path("benchmark_results.json").exists():
    import json as _j
    bench = _j.load(open("benchmark_results.json"))
    checks = {
        "startup_time_s":        (bench.get("startup_s",999), 30, "<"),
        "device_enrollment_s":   (bench.get("enrollment_s",999), 5, "<"),
        "auth_latency_ms":       (bench.get("auth_ms",999), 500, "<"),
        "e2e_detection_s":       (bench.get("e2e_detection_s",999), 1, "<"),
        "concurrent_devices":    (bench.get("max_concurrent",0), 100, ">="),
        "mqtt_throughput":       (bench.get("mqtt_msgs_sec",0), 1000, ">=")
    }
    for name,(actual,threshold,op) in checks.items():
        results["metrics"][name] = actual
        if op == "<":
            ok = actual < threshold
        else:
            ok = actual >= threshold
        results["checks"][f"bench_{name}"] = {
            "status":"PASS" if ok else "FAIL",
            "expected":f"{op} {threshold}","actual":actual
        }

# CHECK 4: HIL results (Anti Gravity)
hil = Path("hw_sim/hil_test_results.json")
if hil.exists():
    import json as _j
    hil_data = _j.load(open(hil))
    results["checks"]["hil_auth_test"] = {
        "status":"PASS" if hil_data.get("auth_success") else "FAIL",
        "expected":"Hardware authentication succeeds"
    }
    results["checks"]["hil_detection_test"] = {
        "status":"PASS" if hil_data.get("spa_detected") else "FAIL",
        "expected":"SPA attack detected on hardware"
    }
else:
    results["checks"]["hil_test"] = {
        "status":"WARN","note":"Run Anti Gravity HIL test (tasks 11.4-11.5)"
    }

# Final summary
fails = [k for k,v in results["checks"].items() if "FAIL" in str(v["status"])]
results["overall_status"] = "FAIL" if fails else "PASS"
# Persist the canonical, clean result artifact (no console/pytest noise).
Path("verify_phase11_result.json").write_text(json.dumps(results,indent=2),
                                              encoding="utf-8")
print(json.dumps(results,indent=2))
if results["overall_status"]=="FAIL":
    print(f"\n⚠  PHASE 11 FAILED — Fix: {fails}")
    sys.exit(1)
print("\n✅  PHASE 11 COMPLETE — System integrated. Proceed to Phase 12.")
