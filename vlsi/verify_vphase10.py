#!/usr/bin/env python3
"""VLSI Phase 10 Self-Verification — ASIC (optional)"""
import sys, json, shutil
from datetime import datetime
from pathlib import Path

results = {"phase":"V10","phase_name":"ASIC GDSII (OpenLane/SKY130)",
    "timestamp": datetime.utcnow().isoformat()+"Z",
    "checks":{}, "metrics":{}, "overall_status":"PASS"}

if not shutil.which("flow.tcl") and not Path("asic/openlane").exists():
    results["checks"]["openlane_available"] = {
        "status":"SKIP","note":"OpenLane not set up — ASIC path optional"}
    print(json.dumps(results, indent=2))
    print("\nV10 skipped (ASIC path not active). FPGA flow (V0-V9) is your deliverable.")
    sys.exit(0)

sj = Path("asic/reports/openlane_signoff.json")
if sj.exists():
    d = json.loads(sj.read_text())
    drc = d.get("drc_violations",-1)
    lvs = d.get("lvs_clean",False)
    timing = d.get("timing_met",False)
    gds = Path(d.get("gds_path","")).exists() if d.get("gds_path") else False
    results["metrics"]["drc_violations"] = drc
    results["checks"]["drc_clean"] = {
        "status":"PASS" if drc==0 else "FAIL","expected":"0 DRC violations","actual":drc}
    results["checks"]["lvs_clean"] = {
        "status":"PASS" if lvs else "FAIL","expected":"LVS clean"}
    results["checks"]["timing_met"] = {
        "status":"PASS" if timing else "FAIL","expected":"timing closed"}
    results["checks"]["gdsii_generated"] = {
        "status":"PASS" if gds else "FAIL","expected":"GDSII file exists"}
else:
    results["checks"]["openlane_run"] = {"status":"FAIL","note":"signoff JSON missing"}

fails = [k for k,v in results["checks"].items() if v["status"]=="FAIL"]
results["overall_status"] = "FAIL" if fails else "PASS"
print(json.dumps(results, indent=2))
if fails:
    print(f"\nVLSI PHASE 10 FAILED — Fix: {fails}")
    sys.exit(1)
print("\nVLSI PHASE 10 COMPLETE — GDSII ready for tape-out!")
