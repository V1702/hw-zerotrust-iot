#!/usr/bin/env python3
"""VLSI Phase 4 Self-Verification — MANDATORY (SCA Monitor RTL — patent core).

Implements the Phase-V4 verification protocol. Windows+Docker adaptation
(same as V1/V2/V3): Verilator/cocotb/make live only in the ztiot-vlsi:v0
container, so `make sim-sca` is routed through `docker run`. Checks and
result schema follow the protocol exactly.

Run from project root:  python3 vlsi/verify_vphase4.py
"""
import io
import sys
import json
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

try:
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
except Exception:
    pass

PROJ = Path(__file__).resolve().parents[1]
IMAGE = "ztiot-vlsi:v0"

results = {
    "phase": "V4", "phase_name": "SCA Monitor RTL (patent core)",
    "timestamp": datetime.utcnow().isoformat() + "Z",
    "checks": {}, "metrics": {}, "overall_status": "PASS",
    "note": "sim routed through Docker (ztiot-vlsi:v0); Verilator+cocotb not on Windows host",
}


def docker_make(target, timeout=900):
    mount = f"{str(PROJ)}:/work"
    cmd = ["docker", "run", "--rm", "-v", mount, "-w", "/work", IMAGE,
           "bash", "-lc", f"cd vlsi && make {target}"]
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


# ── 1. RTL + testbench files present ──────────────────────────────────────
required = [
    "vlsi/rtl/sca_monitor/power_proxy_sensor.sv",
    "vlsi/rtl/sca_monitor/timing_counter.sv",
    "vlsi/rtl/sca_monitor/feature_extractor_hw.sv",
    "vlsi/tb/sca_monitor/test_sca_monitor.py",
]
missing = [f for f in required if not (PROJ / f).exists()]
results["checks"]["rtl_files"] = {
    "status": "PASS" if not missing else "FAIL", "missing": missing}

# ── 2. run the SCA monitor simulation ─────────────────────────────────────
if shutil.which("docker"):
    rc = docker_make("sim-sca")
    sim_out = (rc.stdout + rc.stderr)
else:
    sim_out = "docker not found on host"

sca_json = PROJ / "vlsi/reports/sim_sca.json"
if sca_json.exists():
    d = json.loads(sca_json.read_text())
    m = d.get("metrics", {})
    fcount = m.get("feature_count", 0)
    sep = m.get("separability_metric", 0)
    stable = bool(m.get("steady_features_stable", False))
    results["metrics"]["feature_count"] = fcount
    results["metrics"]["separability_metric"] = sep
    results["checks"]["feature_count"] = {
        "status": "PASS" if fcount >= 8 else "FAIL",
        "expected": ">= 8 features", "actual": fcount}
    results["checks"]["feature_stability"] = {
        "status": "PASS" if stable else "FAIL",
        "expected": "steady input -> stable features"}
    results["checks"]["attack_separability"] = {
        "status": "PASS" if sep > 0 else "FAIL",
        "expected": "normal vs attack features separable (>0 margin)",
        "actual": sep}
else:
    results["checks"]["sca_simulation"] = {"status": "FAIL", "output": sim_out[-400:]}

# ── aggregate ─────────────────────────────────────────────────────────────
fails = [k for k, v in results["checks"].items() if v["status"] == "FAIL"]
results["overall_status"] = "FAIL" if fails else "PASS"
results["failed_checks"] = fails

out = PROJ / "vlsi/reports/verify_vphase4_result.json"
out.write_text(json.dumps(results, indent=2), encoding="utf-8")

print(json.dumps(results, indent=2))
if fails:
    print(f"\nVLSI PHASE 4 FAILED — Fix: {fails}")
    sys.exit(1)
print("\nVLSI PHASE 4 COMPLETE — SCA monitor verified (patent core). Proceed to V5.")
