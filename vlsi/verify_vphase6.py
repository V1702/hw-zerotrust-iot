#!/usr/bin/env python3
"""VLSI Phase 6 Self-Verification — MANDATORY"""
import sys, json, subprocess
from datetime import datetime
from pathlib import Path

results = {"phase":"V6","phase_name":"Synthesis (Yosys + Vivado batch)",
    "timestamp": datetime.utcnow().isoformat()+"Z",
    "checks":{}, "metrics":{}, "overall_status":"PASS"}

r = subprocess.run("cd vlsi && make synth-yosys", shell=True,
                   capture_output=True, text=True, timeout=900)
yj = Path("vlsi/reports/yosys_synth.json")
if yj.exists():
    cells = json.loads(yj.read_text()).get("cell_count",0)
    results["metrics"]["yosys_cell_count"] = cells
    results["checks"]["yosys_synthesis"] = {
        "status":"PASS" if cells > 0 else "FAIL",
        "expected":"synthesis completes, cells > 0","actual":cells}
else:
    results["checks"]["yosys_synthesis"] = {"status":"FAIL","output":r.stdout[-300:]}

r = subprocess.run("cd vlsi && make synth-vivado", shell=True,
                   capture_output=True, text=True, timeout=2400)
vj = Path("vlsi/reports/vivado_synth.json")
post_synth = Path("vlsi/syn/vivado/post_synth.dcp")
if vj.exists():
    d = json.loads(vj.read_text())
    luts = d.get("luts",0); ffs = d.get("ffs",0); wns = d.get("wns_ns", None)
    results["metrics"]["vivado_luts"] = luts
    results["metrics"]["vivado_ffs"] = ffs
    results["metrics"]["vivado_wns_ns"] = wns
    results["checks"]["vivado_synthesis"] = {
        "status":"PASS" if luts > 0 else "FAIL",
        "expected":"utilization reported, LUTs > 0","actual":f"{luts} LUTs"}
    results["checks"]["synth_timing_estimate"] = {
        "status":"PASS" if (wns is None or wns > -2.0) else "WARN",
        "note":"final timing judged after implementation (V7)","wns_ns":wns}
else:
    results["checks"]["vivado_synthesis"] = {"status":"FAIL","output":r.stdout[-400:]}

results["checks"]["checkpoint_written"] = {
    "status":"PASS" if post_synth.exists() else "FAIL",
    "expected":"post_synth.dcp exists for impl stage"}

fails = [k for k,v in results["checks"].items() if v["status"]=="FAIL"]
results["overall_status"] = "FAIL" if fails else "PASS"
Path("vlsi/reports").mkdir(parents=True, exist_ok=True)
Path("vlsi/reports/verify_vphase6_result.json").write_text(json.dumps(results, indent=2))
print(json.dumps(results, indent=2))
if fails:
    print(f"\nVLSI PHASE 6 FAILED — Fix: {fails}")
    sys.exit(1)
print("\nVLSI PHASE 6 COMPLETE — synthesis done. Proceed to V7 (implementation).")
