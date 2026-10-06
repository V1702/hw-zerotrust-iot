#!/usr/bin/env python3
"""Phase 10 Self-Verification — MANDATORY"""
from core.result_store import require_committed_tree  # R2 item 5
require_committed_tree(__file__)
import sys, json, time, asyncio, subprocess
from datetime import datetime
from pathlib import Path

# Windows consoles default to cp1252 and choke on the status emoji; force UTF-8
# so the final PASS/FAIL banner prints cleanly and the script exits 0 on PASS.
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

results = {
    "phase":"10","phase_name":"Gateway API & Communication",
    "timestamp":datetime.utcnow().isoformat()+"Z",
    "checks":{},"metrics":{},"overall_status":"PASS"
}

# CHECK 1: Files exist
required = ["gateway/api/main.py","gateway/api/routes/auth.py",
            "gateway/api/routes/devices.py",
            "gateway/api/routes/monitoring.py",
            "gateway/mqtt_broker/broker_config.py",
            "gateway/startup.py"]
missing = [f for f in required if not Path(f).exists()]
results["checks"]["gateway_files"] = {
    "status":"PASS" if not missing else "FAIL","missing":missing
}

# CHECK 2: FastAPI routes registered
try:
    from gateway.api.main import app
    routes = [r.path for r in app.routes]
    expected_routes = [
        "/api/v1/auth/device","/api/v1/auth/refresh",
        "/api/v1/devices","/api/v1/devices/{id}",
        "/api/v1/devices/enroll","/api/v1/monitoring/alerts",
        "/api/v1/monitoring/stats","/health","/ready"
    ]
    missing_routes = [r for r in expected_routes if r not in routes]
    results["checks"]["api_routes"] = {
        "status":"PASS" if not missing_routes else "FAIL",
        "expected":f"{len(expected_routes)} routes registered",
        "missing":missing_routes
    }
except Exception as e:
    results["checks"]["api_routes"] = {"status":"FAIL","error":str(e)}

# CHECK 3: API response time (via TestClient)
try:
    from fastapi.testclient import TestClient
    from gateway.api.main import app
    client = TestClient(app)

    times = []
    for _ in range(10):
        t0 = time.perf_counter_ns()
        r = client.get("/health")
        times.append((time.perf_counter_ns()-t0)/1e6)

    avg_ms = sum(times)/len(times)
    results["metrics"]["api_response_avg_ms"] = round(avg_ms,2)
    results["checks"]["api_response_time"] = {
        "status":"PASS" if avg_ms < 200 else "FAIL",
        "expected":"< 200ms avg","actual":f"{avg_ms:.2f}ms"
    }
except Exception as e:
    results["checks"]["api_response_time"] = {"status":"FAIL","error":str(e)}

# CHECK 4: Docker services running
services = ["postgresql","influxdb","mosquitto","redis"]
for svc in services:
    r = subprocess.run(f"docker compose ps {svc} --format json",
                       shell=True,capture_output=True,text=True)
    running = "running" in r.stdout.lower()
    results["checks"][f"docker_{svc}"] = {
        "status":"PASS" if running else "FAIL",
        "expected":f"{svc} container running"
    }

# CHECK 5: Integration tests
r = subprocess.run("python -m pytest tests/integration/ -v -q",
                   shell=True,capture_output=True,text=True)
results["checks"]["integration_tests"] = {
    "status":"PASS" if r.returncode==0 else "FAIL",
    "expected":"All integration tests pass",
    "output":r.stdout[-500:] if r.stdout else r.stderr[-300:]
}

fails = [k for k,v in results["checks"].items() if "FAIL" in str(v["status"])]
results["overall_status"] = "FAIL" if fails else "PASS"
# Persist the canonical, clean result artifact (no console/loguru noise).
Path("verify_phase10_result.json").write_text(json.dumps(results,indent=2),
                                              encoding="utf-8")
print(json.dumps(results,indent=2))
if results["overall_status"]=="FAIL":
    print(f"\n⚠  PHASE 10 FAILED — Fix: {fails}")
    sys.exit(1)
print("\n✅  PHASE 10 COMPLETE — Gateway live. Proceed to Phase 11.")
