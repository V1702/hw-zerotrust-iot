#!/usr/bin/env python3
"""VLSI Phase 3 Self-Verification — MANDATORY (Crypto Cores: AES/SHA RTL).

Implements the Phase-V3 verification protocol. Windows+Docker adaptation
(same as V1/V2): Verilator/cocotb/make live only in the ztiot-vlsi:v0
container, so `make sim-crypto` is routed through `docker run`. Checks and
result schema follow the protocol exactly.

Crypto correctness is non-negotiable — NIST vectors MUST be 100%.

Run from project root:  python3 vlsi/verify_vphase3.py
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
    "phase": "V3", "phase_name": "Crypto Cores (AES/SHA) RTL",
    "timestamp": datetime.utcnow().isoformat() + "Z",
    "checks": {}, "metrics": {}, "overall_status": "PASS",
    "note": "sim routed through Docker (ztiot-vlsi:v0); Verilator+cocotb not on Windows host",
}


def docker_make(target, timeout=1200):
    mount = f"{str(PROJ)}:/work"
    cmd = ["docker", "run", "--rm", "-v", mount, "-w", "/work", IMAGE,
           "bash", "-lc", f"cd vlsi && make {target}"]
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


# ── 1. RTL + testbench files present ──────────────────────────────────────
required = [
    "vlsi/rtl/crypto/aes256_core.sv", "vlsi/rtl/crypto/aes256_masked.sv",
    "vlsi/rtl/crypto/sha256_core.sv",
    "vlsi/tb/crypto/test_aes256.py", "vlsi/tb/crypto/test_sha256.py",
]
missing = [f for f in required if not (PROJ / f).exists()]
results["checks"]["rtl_files"] = {
    "status": "PASS" if not missing else "FAIL", "missing": missing}

# ── 2. run the crypto simulation (AES + SHA) ──────────────────────────────
if shutil.which("docker"):
    rc = docker_make("sim-crypto")
    sim_out = (rc.stdout + rc.stderr)
else:
    sim_out = "docker not found on host"

# ── 3. AES known-answer + masked functional equivalence ───────────────────
aes_json = PROJ / "vlsi/reports/sim_aes256.json"
if aes_json.exists():
    d = json.loads(aes_json.read_text())
    m = d.get("metrics", {})
    passed = m.get("vectors_passed", 0)
    total = m.get("vectors_total", 0)
    results["metrics"]["aes_kat"] = f"{passed}/{total}"
    results["checks"]["aes_known_answer"] = {
        "status": "PASS" if (passed == total and total > 0) else "FAIL",
        "expected": "100% NIST vectors pass", "actual": f"{passed}/{total}"}
    masked_ok = bool(m.get("masked_matches_unmasked", False))
    results["checks"]["masked_functional_equiv"] = {
        "status": "PASS" if masked_ok else "FAIL",
        "expected": "masked AES output == unmasked (only power differs)",
        "actual": masked_ok}
else:
    results["checks"]["aes_simulation"] = {"status": "FAIL", "output": sim_out[-400:]}

# ── 4. SHA-256 known-answer ───────────────────────────────────────────────
sha_json = PROJ / "vlsi/reports/sim_sha256.json"
if sha_json.exists():
    d = json.loads(sha_json.read_text())
    m = d.get("metrics", {})
    passed = m.get("vectors_passed", 0)
    total = m.get("vectors_total", 0)
    results["metrics"]["sha_kat"] = f"{passed}/{total}"
    results["checks"]["sha_known_answer"] = {
        "status": "PASS" if (passed == total and total > 0) else "FAIL",
        "expected": "100% SHA-256 vectors pass", "actual": f"{passed}/{total}"}
else:
    results["checks"]["sha_simulation"] = {"status": "FAIL", "output": sim_out[-400:]}

# ── aggregate ─────────────────────────────────────────────────────────────
fails = [k for k, v in results["checks"].items() if v["status"] == "FAIL"]
results["overall_status"] = "FAIL" if fails else "PASS"
results["failed_checks"] = fails

out = PROJ / "vlsi/reports/verify_vphase3_result.json"
out.write_text(json.dumps(results, indent=2), encoding="utf-8")

print(json.dumps(results, indent=2))
if fails:
    print(f"\nVLSI PHASE 3 FAILED — Fix: {fails}")
    print("   Crypto correctness is non-negotiable — vectors MUST be 100%.")
    sys.exit(1)
print("\nVLSI PHASE 3 COMPLETE — crypto cores verified. Proceed to V4.")
