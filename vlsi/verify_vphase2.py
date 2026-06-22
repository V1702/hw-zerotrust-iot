#!/usr/bin/env python3
"""VLSI Phase 2 Self-Verification — MANDATORY (PUF + TRNG RTL).

Windows+Docker adaptation (same as V1): Verilator/cocotb/make live only in the
ztiot-vlsi:v0 container, so `make sim-puf` / `make sim-trng` are routed through
`docker run`. Checks and result schema are identical to the protocol.

Run from project root:  python3 vlsi/verify_vphase2.py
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
    "phase": "V2", "phase_name": "PUF + TRNG RTL",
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
    "vlsi/rtl/puf/ro_puf.sv", "vlsi/rtl/puf/arbiter_puf.sv",
    "vlsi/rtl/trng/trng_ring_osc.sv",
    "vlsi/tb/puf/test_ro_puf.py", "vlsi/tb/trng/test_trng.py",
]
missing = [f for f in required if not (PROJ / f).exists()]
results["checks"]["rtl_files"] = {
    "status": "PASS" if not missing else "FAIL", "missing": missing}

# ── 2. PUF simulation: uniqueness + reliability ───────────────────────────
if shutil.which("docker"):
    rp = docker_make("sim-puf")
    puf_out = (rp.stdout + rp.stderr)
else:
    puf_out = "docker not found on host"

puf_json = PROJ / "vlsi/reports/sim_puf.json"
if puf_json.exists():
    d = json.loads(puf_json.read_text())
    uniq = d.get("metrics", {}).get("uniqueness_pct", 0)
    rel = d.get("metrics", {}).get("reliability_pct", 0)
    results["metrics"]["puf_uniqueness_pct"] = uniq
    results["metrics"]["puf_reliability_pct"] = rel
    results["checks"]["puf_uniqueness"] = {
        "status": "PASS" if 40 <= uniq <= 60 else "FAIL",
        "expected": "40-60%", "actual": f"{uniq:.1f}%"}
    results["checks"]["puf_reliability"] = {
        "status": "PASS" if rel > 90 else "FAIL",
        "expected": ">90%", "actual": f"{rel:.1f}%"}
else:
    results["checks"]["puf_simulation"] = {"status": "FAIL", "output": puf_out[-300:]}

# ── 3. TRNG simulation: bit balance ───────────────────────────────────────
if shutil.which("docker"):
    rt = docker_make("sim-trng")
    trng_out = (rt.stdout + rt.stderr)
else:
    trng_out = "docker not found on host"

trng_json = PROJ / "vlsi/reports/sim_trng.json"
if trng_json.exists():
    d = json.loads(trng_json.read_text())
    balance = d.get("metrics", {}).get("bit_balance_pct", 0)
    results["metrics"]["trng_bit_balance_pct"] = balance
    results["checks"]["trng_randomness"] = {
        "status": "PASS" if 48 <= balance <= 52 else "FAIL",
        "expected": "bit balance 48-52%", "actual": f"{balance:.1f}%"}
else:
    results["checks"]["trng_simulation"] = {"status": "FAIL", "output": trng_out[-300:]}

# ── aggregate ─────────────────────────────────────────────────────────────
fails = [k for k, v in results["checks"].items() if v["status"] == "FAIL"]
results["overall_status"] = "FAIL" if fails else "PASS"
results["failed_checks"] = fails

out = PROJ / "vlsi/reports/verify_vphase2_result.json"
out.write_text(json.dumps(results, indent=2), encoding="utf-8")

print(json.dumps(results, indent=2))
if fails:
    print(f"\nVLSI PHASE 2 FAILED — Fix: {fails}")
    sys.exit(1)
print("\nVLSI PHASE 2 COMPLETE — PUF+TRNG verified. Proceed to V3.")
