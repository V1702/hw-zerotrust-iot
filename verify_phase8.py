#!/usr/bin/env python3
"""Phase 8 Self-Verification — MANDATORY"""
from core.result_store import require_committed_tree  # R2 item 5
require_committed_tree(__file__)
import sys, json, time
from datetime import datetime
from pathlib import Path

# Force UTF-8 stdout so the success banner prints cleanly when this verifier is
# run via a piped subprocess on a cp1252 Windows console (e.g. verify_phase12).
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass
from unittest.mock import MagicMock

sys.path.insert(0,".")
results = {
    "phase":"8","phase_name":"Defense Response & Countermeasures",
    "timestamp":datetime.utcnow().isoformat()+"Z",
    "checks":{},"metrics":{},"overall_status":"PASS"
}

# CHECK 1: Files exist
required = ["core/ai_defense/response_engine.py",
            "core/ai_defense/countermeasures.py",
            "core/ai_defense/sla_monitor.py"]
missing = [f for f in required if not Path(f).exists()]
results["checks"]["response_files"] = {
    "status":"PASS" if not missing else "FAIL","missing":missing
}

# CHECK 2: Response time for CRITICAL attack
try:
    from core.ai_defense.response_engine import ResponseEngine
    from core.ai_defense.attack_classifier import ClassificationResult, AttackType
    engine = ResponseEngine(
        policy_engine=MagicMock(),
        micro_seg=MagicMock(),
        key_manager=MagicMock(),
        mqtt_client=MagicMock(),
        alerter=MagicMock()
    )
    critical_result = ClassificationResult(
        attack_type=AttackType.COMBINED,
        confidence=0.99, risk_level="CRITICAL"
    )
    times = []
    for _ in range(20):
        t0 = time.perf_counter_ns()
        engine.handle_attack("test_dev_888", critical_result, {})
        times.append((time.perf_counter_ns()-t0)/1e6)

    import statistics
    avg_ms = statistics.mean(times)
    max_ms = max(times)
    results["metrics"]["critical_response_avg_ms"] = round(avg_ms,2)
    results["metrics"]["critical_response_max_ms"] = round(max_ms,2)
    results["checks"]["critical_response_time"] = {
        "status":"PASS" if max_ms < 100 else "FAIL",
        "expected":"Max < 100ms for CRITICAL","actual":f"{max_ms:.2f}ms"
    }
except Exception as e:
    results["checks"]["critical_response_time"] = {"status":"FAIL","error":str(e)}

# CHECK 3: Device isolation
try:
    from core.ai_defense.response_engine import ResponseEngine
    engine = ResponseEngine(
        policy_engine=MagicMock(), micro_seg=MagicMock(),
        key_manager=MagicMock(), mqtt_client=MagicMock(), alerter=MagicMock()
    )
    result = engine._isolate_device("dev_isolation_test","test_isolation")
    results["checks"]["device_isolation"] = {
        "status":"PASS" if result is True else "FAIL",
        "expected":"Returns True on isolation"
    }
except Exception as e:
    results["checks"]["device_isolation"] = {"status":"FAIL","error":str(e)}

# CHECK 4: SLA monitor
try:
    from core.ai_defense.sla_monitor import SLAMonitor
    mon = SLAMonitor()
    mon.record_response("alert_001",50.0,"CRITICAL")
    mon.record_response("alert_002",150.0,"CRITICAL")  # SLA violation
    report = mon.check_sla_compliance(last_n=10)
    violations = mon.get_sla_violations()
    results["checks"]["sla_monitor"] = {
        "status":"PASS" if len(violations) >= 1 else "FAIL",
        "expected":"Detects SLA violations (150ms > 100ms SLA)"
    }
except Exception as e:
    results["checks"]["sla_monitor"] = {"status":"FAIL","error":str(e)}

fails = [k for k,v in results["checks"].items() if "FAIL" in str(v["status"])]
results["overall_status"] = "FAIL" if fails else "PASS"
print(json.dumps(results,indent=2))
if results["overall_status"]=="FAIL":
    print(f"\n⚠  PHASE 8 FAILED — Fix: {fails}")
    sys.exit(1)
print("\n✅  PHASE 8 COMPLETE — Defense system ready. Proceed to Phase 9.")
