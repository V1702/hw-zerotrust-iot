#!/usr/bin/env python3
"""VLSI Phase 7 Self-Verification — MANDATORY"""
import sys, json, subprocess
from datetime import datetime
from pathlib import Path

results = {"phase":"V7","phase_name":"FPGA Implementation + Timing",
    "timestamp": datetime.utcnow().isoformat()+"Z",
    "checks":{}, "metrics":{}, "overall_status":"PASS"}

r = subprocess.run("cd vlsi && make impl-vivado", shell=True,
                   capture_output=True, text=True, timeout=3600)
ij = Path("vlsi/reports/vivado_impl.json")
post_route = Path("vlsi/syn/vivado/post_route.dcp")
if ij.exists():
    d = json.loads(ij.read_text())
    wns = d.get("wns_ns", -999); tns = d.get("tns_ns", -999)
    luts = d.get("luts",0); ffs = d.get("ffs",0); clk = d.get("clock_period_ns",10.0)
    fmax = (1000.0/(clk - wns)) if (clk - wns) > 0 else 0
    results["metrics"]["final_wns_ns"] = wns
    results["metrics"]["final_tns_ns"] = tns
    results["metrics"]["final_luts"] = luts
    results["metrics"]["final_ffs"] = ffs
    results["metrics"]["fmax_mhz"] = round(fmax,1)
    results["checks"]["timing_met"] = {
        "status":"PASS" if wns >= 0 else "FAIL",
        "expected":"WNS >= 0 (timing closed)","actual":f"{wns} ns"}
    results["checks"]["no_setup_violations"] = {
        "status":"PASS" if tns >= 0 else "FAIL",
        "expected":"TNS >= 0 (no total negative slack)","actual":f"{tns} ns"}
    results["checks"]["implementation_complete"] = {
        "status":"PASS" if luts > 0 else "FAIL",
        "expected":"place & route completed"}
else:
    results["checks"]["implementation"] = {"status":"FAIL","output":r.stdout[-400:]}

results["checks"]["route_checkpoint"] = {
    "status":"PASS" if post_route.exists() else "FAIL",
    "expected":"post_route.dcp exists"}

pr = Path("vlsi/reports/vivado_power.rpt")
results["checks"]["power_report"] = {
    "status":"PASS" if pr.exists() else "WARN",
    "expected":"power report generated (needed for SCA evidence)"}

fails = [k for k,v in results["checks"].items() if v["status"]=="FAIL"]
results["overall_status"] = "FAIL" if fails else "PASS"
Path("vlsi/reports").mkdir(parents=True, exist_ok=True)
Path("vlsi/reports/verify_vphase7_result.json").write_text(json.dumps(results, indent=2))
print(json.dumps(results, indent=2))
if fails:
    print(f"\nVLSI PHASE 7 FAILED — Fix: {fails}")
    print("   If timing not met: pipeline critical path or lower clock.")
    sys.exit(1)
print("\nVLSI PHASE 7 COMPLETE — timing closed. Proceed to V8 (power/SCA).")
