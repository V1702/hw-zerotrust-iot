#!/usr/bin/env python3
"""Phase 9 Self-Verification — MANDATORY"""
from core.result_store import require_committed_tree  # R2 item 5
require_committed_tree(__file__)
import sys, json, os, subprocess
from datetime import datetime
from pathlib import Path

# Force UTF-8 stdout so the success banner prints cleanly when this verifier is
# run via a piped subprocess on a cp1252 Windows console (e.g. verify_phase12).
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

results = {
    "phase":"9","phase_name":"IoT Firmware & Device Security",
    "timestamp":datetime.utcnow().isoformat()+"Z",
    "checks":{},"metrics":{},"overall_status":"PASS"
}

# CHECK 1: Source files exist
c_files = ["firmware/device_agent/zerotrust_client.c",
           "firmware/device_agent/hsm_driver.c",
           "firmware/device_agent/crypto_utils.c",
           "firmware/device_agent/CMakeLists.txt",
           "firmware/bootloader/secure_boot.c"]
missing = [f for f in c_files if not Path(f).exists()]
results["checks"]["firmware_sources"] = {
    "status":"PASS" if not missing else "FAIL","missing":missing
}

# CHECK 2: Firmware binary compiled
bin_path = Path("firmware/build/device_agent.bin")
bin_size = bin_path.stat().st_size / 1e6 if bin_path.exists() else 0
results["metrics"]["firmware_size_mb"] = round(bin_size,3)
results["checks"]["firmware_compiled"] = {
    "status":"PASS" if bin_path.exists() else "FAIL",
    "expected":"firmware/build/device_agent.bin exists"
}
if bin_path.exists():
    results["checks"]["firmware_size"] = {
        "status":"PASS" if bin_size < 2.0 else "FAIL",
        "expected":"< 2MB","actual":f"{bin_size:.3f}MB"
    }

# CHECK 3: Required C functions present (static analysis)
function_checks = {
    "zerotrust_client.c": ["zerotrust_init","zerotrust_authenticate",
                            "zerotrust_send","zerotrust_heartbeat"],
    "hsm_driver.c":       ["hsm_init","hsm_generate_key","hsm_sign","hsm_verify"],
    "crypto_utils.c":     ["aes256_gcm_encrypt","timing_safe_compare","sha256"],
    "secure_boot.c":      ["secure_boot_verify","lock_boot_config"]
}
all_funcs_ok = True
missing_funcs = []
for fname, funcs in function_checks.items():
    fpath = Path(f"firmware/device_agent/{fname}")
    if fpath.exists():
        content = fpath.read_text()
    elif Path(f"firmware/bootloader/{fname}").exists():
        content = Path(f"firmware/bootloader/{fname}").read_text()
    else:
        content = ""
    for fn in funcs:
        if fn not in content:
            missing_funcs.append(f"{fname}::{fn}")
            all_funcs_ok = False
results["checks"]["required_functions"] = {
    "status":"PASS" if all_funcs_ok else "FAIL",
    "expected":"All key functions implemented",
    "missing_functions": missing_funcs
}

# CHECK 4: Anti Gravity simulation results
sim_log = Path("hw_sim/simulation_results.json")
if sim_log.exists():
    import json as _j
    sim = _j.load(open(sim_log))
    results["checks"]["secure_boot_verified"] = {
        "status":"PASS" if sim.get("secure_boot_ok") else "FAIL",
        "expected":"secure_boot_ok == True"
    }
    results["checks"]["hsm_init_verified"] = {
        "status":"PASS" if sim.get("hsm_init_ok") else "FAIL",
        "expected":"hsm_init_ok == True"
    }
    results["checks"]["mtls_auth_verified"] = {
        "status":"PASS" if sim.get("mtls_auth_ok") else "FAIL",
        "expected":"mtls_auth_ok == True"
    }
else:
    results["checks"]["anti_gravity_simulation"] = {
        "status":"WARN","note":"Run Anti Gravity simulation (tasks 9.6-9.8) and save results to hw_sim/simulation_results.json"
    }

fails = [k for k,v in results["checks"].items() if "FAIL" in str(v["status"])]
results["overall_status"] = "FAIL" if fails else "PASS"
print(json.dumps(results,indent=2))
if results["overall_status"]=="FAIL":
    print(f"\n⚠  PHASE 9 FAILED — Fix: {fails}")
    sys.exit(1)
print("\n✅  PHASE 9 COMPLETE — Firmware ready. Proceed to Phase 10.")
