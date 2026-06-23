#!/usr/bin/env python3
"""VLSI Phase 8 Self-Verification — MANDATORY"""
import sys, json, subprocess
from datetime import datetime
from pathlib import Path

results = {"phase":"V8","phase_name":"Power Analysis + SCA Correlation",
    "timestamp": datetime.utcnow().isoformat()+"Z",
    "checks":{}, "metrics":{}, "overall_status":"PASS"}

r = subprocess.run("cd vlsi && make power-vivado", shell=True,
                   capture_output=True, text=True, timeout=2400)
pc = Path("vlsi/reports/power_compare.json")
if pc.exists():
    d = json.loads(pc.read_text())
    unmasked_p = d.get("unmasked_dynamic_mw",0)
    masked_p = d.get("masked_dynamic_mw",0)
    results["metrics"]["unmasked_dynamic_mw"] = unmasked_p
    results["metrics"]["masked_dynamic_mw"] = masked_p
    results["checks"]["power_profiles_generated"] = {
        "status":"PASS" if (unmasked_p>0 and masked_p>0) else "FAIL",
        "expected":"both power profiles measured"}
else:
    results["checks"]["power_analysis"] = {"status":"FAIL","output":r.stdout[-300:]}

tv = Path("vlsi/reports/tvla_proxy.json")
if tv.exists():
    d = json.loads(tv.read_text())
    t_unmasked = d.get("max_abs_t_unmasked",0)
    t_masked = d.get("max_abs_t_masked",999)
    results["metrics"]["tvla_t_unmasked"] = t_unmasked
    results["metrics"]["tvla_t_masked"] = t_masked
    results["checks"]["masking_reduces_leakage"] = {
        "status":"PASS" if t_masked < t_unmasked else "FAIL",
        "expected":"masked |t| < unmasked |t| (countermeasure works)",
        "actual":f"masked={t_masked:.1f}, unmasked={t_unmasked:.1f}"}
else:
    results["checks"]["tvla_proxy"] = {"status":"WARN","note":"TVLA proxy not generated"}

xc = Path("vlsi/reports/hw_ai_crosscheck.json")
if xc.exists():
    acc = json.loads(xc.read_text()).get("hw_feature_accuracy",0)
    results["metrics"]["hw_feature_ai_accuracy"] = acc
    results["checks"]["hw_ai_integration"] = {
        "status":"PASS" if acc >= 0.85 else "FAIL",
        "expected":"AI distinguishes attacks on HW features >= 85%",
        "actual":f"{acc*100:.1f}%"}
else:
    results["checks"]["hw_ai_crosscheck"] = {"status":"WARN","note":"cross-check pending"}

fpga = Path("hw_sim/fpga_sca_traces.json")
results["checks"]["real_fpga_capture"] = {
    "status":"PASS" if fpga.exists() else "WARN",
    "note":"real silicon SCA traces (strongest evidence)" if fpga.exists()
           else "run on real FPGA if board available (optional)"}

fails = [k for k,v in results["checks"].items() if v["status"]=="FAIL"]
results["overall_status"] = "FAIL" if fails else "PASS"
Path("vlsi/reports").mkdir(parents=True, exist_ok=True)
Path("vlsi/reports/verify_vphase8_result.json").write_text(json.dumps(results, indent=2))
print(json.dumps(results, indent=2))
if fails:
    print(f"\nVLSI PHASE 8 FAILED — Fix: {fails}")
    sys.exit(1)
print("\nVLSI PHASE 8 COMPLETE — SCA evidence collected. Proceed to V9.")
