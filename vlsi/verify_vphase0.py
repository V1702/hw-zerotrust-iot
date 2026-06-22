#!/usr/bin/env python3
"""VLSI Phase 0 Self-Verification — MANDATORY
Hybrid architecture:
  - Vivado 2025.2 runs NATIVELY on Windows (already in PATH)
  - Verilator / GTKWave / cocotb run INSIDE Docker (ztiot-vlsi:v0)
Run from project root: python3 vlsi/verify_vphase0.py
"""
import sys, os, json, shutil, subprocess
from datetime import datetime
from pathlib import Path

results = {
    "phase": "V0", "phase_name": "VLSI Environment & Toolchain",
    "timestamp": datetime.utcnow().isoformat() + "Z",
    "checks": {}, "overall_status": "PASS",
    "architecture": "hybrid — Vivado:native-Windows / sim-tools:Docker"
}

# ── TIER 1a: Vivado — check on Windows host ──────────────────────────────
vivado_path = shutil.which("vivado")
results["checks"]["tier1_vivado"] = {
    "status": "PASS" if vivado_path else "FAIL",
    "purpose": "FPGA synthesis/impl (batch mode, native Windows)",
    "actual": vivado_path or "MISSING — ensure F:\\2025.2\\Vivado\\bin is in PATH"
}

# ── TIER 1b-d: Docker tools — verilator, gtkwave, cocotb ─────────────────
docker = shutil.which("docker")
if not docker:
    for k in ["tier1_verilator", "tier1_gtkwave", "tier1_cocotb"]:
        results["checks"][k] = {"status": "FAIL",
                                 "actual": "Docker Desktop not found in PATH"}
else:
    # Build image if not present
    r = subprocess.run([docker, "images", "-q", "ztiot-vlsi:v0"],
                       capture_output=True, text=True)
    if not r.stdout.strip():
        print("Building ztiot-vlsi:v0 (first time, ~5-10 min)...", flush=True)
        build = subprocess.run([
            docker, "build", "-t", "ztiot-vlsi:v0",
            "-f", "vlsi/docker/Dockerfile.vlsi", "."
        ])
        if build.returncode != 0:
            for k in ["tier1_verilator", "tier1_gtkwave", "tier1_cocotb"]:
                results["checks"][k] = {"status": "FAIL",
                                         "actual": "Docker build failed"}
            docker = None  # skip remaining docker checks

    if docker and not results["checks"].get("tier1_verilator"):
        chk = (
            "import shutil, json, sys\n"
            "r = {\n"
            "  'verilator': shutil.which('verilator') is not None,\n"
            "  'gtkwave':   shutil.which('gtkwave')   is not None,\n"
            "  'cocotb': False\n"
            "}\n"
            "try:\n"
            "  import cocotb; r['cocotb'] = True\n"
            "except Exception: pass\n"
            "print(json.dumps(r))\n"
        )
        dr = subprocess.run(
            [docker, "run", "--rm", "ztiot-vlsi:v0", "python3", "-c", chk],
            capture_output=True, text=True
        )
        if dr.returncode == 0:
            try:
                d = json.loads(dr.stdout.strip())
                results["checks"]["tier1_verilator"] = {
                    "status": "PASS" if d.get("verilator") else "FAIL",
                    "purpose": "RTL simulation (cocotb backend)",
                    "actual": "found in Docker" if d.get("verilator") else "MISSING in Docker image"
                }
                results["checks"]["tier1_gtkwave"] = {
                    "status": "PASS" if d.get("gtkwave") else "FAIL",
                    "purpose": "waveform viewer",
                    "actual": "found in Docker" if d.get("gtkwave") else "MISSING in Docker image"
                }
                results["checks"]["tier1_cocotb"] = {
                    "status": "PASS" if d.get("cocotb") else "FAIL",
                    "purpose": "python testbench framework",
                    "actual": "importable in Docker" if d.get("cocotb") else "MISSING — check Docker build"
                }
            except Exception as e:
                for k in ["tier1_verilator", "tier1_gtkwave", "tier1_cocotb"]:
                    results["checks"][k] = {"status": "FAIL",
                                             "actual": f"parse error: {dr.stdout[:200]}"}
        else:
            for k in ["tier1_verilator", "tier1_gtkwave", "tier1_cocotb"]:
                results["checks"][k] = {"status": "FAIL",
                                         "actual": f"docker run error: {dr.stderr[:200]}"}

# ── TIER 2: yosys, sby, verible, iverilog — WARN if missing ─────────────
tier2 = {
    "yosys":                "open synthesis",
    "sby":                  "formal verification (SymbiYosys)",
    "verible-verilog-lint": "RTL linting",
    "iverilog":             "alternative simulator"
}
docker_ok = (docker and
             results["checks"].get("tier1_verilator", {}).get("status") == "PASS")
if docker_ok:
    t2_chk = (
        "import shutil, json\n"
        "tools = ['yosys', 'sby', 'verible-verilog-lint', 'iverilog']\n"
        "print(json.dumps({t: shutil.which(t) is not None for t in tools}))\n"
    )
    t2r = subprocess.run(
        [docker, "run", "--rm", "ztiot-vlsi:v0", "python3", "-c", t2_chk],
        capture_output=True, text=True
    )
    try:
        d2 = json.loads(t2r.stdout.strip()) if t2r.returncode == 0 else {}
    except Exception:
        d2 = {}
    for tool, purpose in tier2.items():
        key = f"tier2_{tool.replace('-', '_')}"
        found = d2.get(tool, False)
        results["checks"][key] = {
            "status": "PASS" if found else "WARN",
            "purpose": purpose,
            "actual": "found in Docker" if found else "not found (optional — patent-grade rigor)"
        }
else:
    for tool, purpose in tier2.items():
        results["checks"][f"tier2_{tool.replace('-', '_')}"] = {
            "status": "WARN", "purpose": purpose,
            "actual": "Docker unavailable — check skipped"
        }

# ── Directory structure ───────────────────────────────────────────────────
required_dirs = [
    "vlsi/rtl/puf", "vlsi/rtl/trng", "vlsi/rtl/crypto",
    "vlsi/rtl/sca_monitor", "vlsi/rtl/control", "vlsi/rtl/bus", "vlsi/rtl/top",
    "vlsi/tb", "vlsi/syn/yosys", "vlsi/syn/vivado", "vlsi/constraints",
    "vlsi/formal", "vlsi/reports"
]
missing_dirs = [d for d in required_dirs if not Path(d).exists()]
results["checks"]["directory_structure"] = {
    "status": "PASS" if not missing_dirs else "FAIL",
    "expected": f"{len(required_dirs)} dirs",
    "missing": missing_dirs
}

# ── Makefile targets ──────────────────────────────────────────────────────
mk = Path("vlsi/Makefile")
if mk.exists():
    content = mk.read_text()
    targets = ["sim-all:", "synth-vivado:", "impl-vivado:", "power-vivado:", "lint:", "formal:"]
    missing_t = [t for t in targets if t not in content]
    results["checks"]["makefile_targets"] = {
        "status": "PASS" if not missing_t else "FAIL",
        "missing_targets": missing_t
    }
else:
    results["checks"]["makefile_targets"] = {"status": "FAIL", "actual": "vlsi/Makefile missing"}

# ── Aggregate ─────────────────────────────────────────────────────────────
fails = [k for k, v in results["checks"].items() if v.get("status") == "FAIL"]
warns = [k for k, v in results["checks"].items() if v.get("status") == "WARN"]
results["overall_status"] = "FAIL" if fails else "PASS"
results["failed_checks"] = fails
results["warnings"] = warns

# ── Save result JSON ──────────────────────────────────────────────────────
out = Path("vlsi/reports/verify_vphase0_result.json")
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(json.dumps(results, indent=2), encoding="utf-8")

print(json.dumps(results, indent=2))

if fails:
    print(f"\nVLSI PHASE 0 FAILED — required items missing: {fails}")
    sys.exit(1)
if warns:
    print(f"\nNote: optional tools missing: {warns} — add for patent-grade rigor.")
print("\nVLSI PHASE V0 COMPLETE — toolchain ready. Proceed to V1 (RTL).")
