#!/usr/bin/env python3
"""VLSI Phase 5 Self-Verification — MANDATORY"""
import sys, json, subprocess
from datetime import datetime
from pathlib import Path

results = {"phase":"V5","phase_name":"Secure FSM + Top Integration",
    "timestamp": datetime.utcnow().isoformat()+"Z",
    "checks":{}, "metrics":{}, "overall_status":"PASS"}

required = ["vlsi/rtl/control/secure_fsm.sv","vlsi/rtl/bus/axi4lite_slave.sv",
           "vlsi/rtl/top/security_soc_top.sv","vlsi/tb/top/test_soc_top.py"]
missing = [f for f in required if not Path(f).exists()]
results["checks"]["rtl_files"] = {
    "status":"PASS" if not missing else "FAIL","missing":missing}

r = subprocess.run("cd vlsi && make sim-top", shell=True,
                   capture_output=True, text=True, timeout=900)
top_json = Path("vlsi/reports/sim_top.json")
if top_json.exists():
    d = json.loads(top_json.read_text())
    results["metrics"] = d.get("metrics", {})
    integ = d.get("metrics",{}).get("integration_ok",False)
    aes_ok = d.get("metrics",{}).get("aes_via_axi_ok",False)
    alarm_ok = d.get("metrics",{}).get("tamper_zeroize_ok",False)
    feat_ok = d.get("metrics",{}).get("features_during_crypto",False)
    results["checks"]["integration"] = {
        "status":"PASS" if integ else "FAIL",
        "expected":"SoC reaches IDLE after self-test"}
    results["checks"]["aes_via_axi"] = {
        "status":"PASS" if aes_ok else "FAIL",
        "expected":"AES encrypt via AXI matches known vector"}
    results["checks"]["sca_during_crypto"] = {
        "status":"PASS" if feat_ok else "FAIL",
        "expected":"SCA monitor produced features during crypto op"}
    results["checks"]["tamper_zeroize"] = {
        "status":"PASS" if alarm_ok else "FAIL",
        "expected":"tamper -> ALARM -> key registers zeroized"}
else:
    results["checks"]["top_simulation"] = {"status":"FAIL","output":r.stdout[-300:]}

fails = [k for k,v in results["checks"].items() if v["status"]=="FAIL"]
results["overall_status"] = "FAIL" if fails else "PASS"
Path("vlsi/reports").mkdir(parents=True, exist_ok=True)
Path("vlsi/reports/verify_vphase5_result.json").write_text(json.dumps(results, indent=2))
print(json.dumps(results, indent=2))
if fails:
    print(f"\nVLSI PHASE 5 FAILED — Fix: {fails}")
    sys.exit(1)
print("\nVLSI PHASE 5 COMPLETE — SoC integrated. Proceed to V6 (synthesis).")
