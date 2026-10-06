#!/usr/bin/env python3
"""Phase 0 Self-Verification — MANDATORY"""
from core.result_store import require_committed_tree  # R2 item 5
require_committed_tree(__file__)
import os
import sys
import json
import subprocess
import io
from datetime import datetime

results = {
    "phase": "0",
    "phase_name": "Environment & Hardware Simulation Setup",
    "timestamp": datetime.utcnow().isoformat() + "Z",
    "tool": "Windows 11 + winget + Claude Code",
    "platform": "Windows",
    "checks": {},
    "overall_status": "PASS"
}


def run(cmd):
    # Reload PATH to include newly installed tools
    import os
    env = os.environ.copy()
    user_path = subprocess.run(
        ["powershell", "-Command",
         "[Environment]::GetEnvironmentVariable('Path','Machine') + ';' + "
         "[Environment]::GetEnvironmentVariable('Path','User')"],
        capture_output=True, text=True
    ).stdout.strip()
    if user_path:
        env["PATH"] = user_path
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True, env=env)
    return r.returncode, r.stdout.strip(), r.stderr.strip()


# CHECK 1: SoftHSM2 — Python simulator (Windows: no native softhsm2-util)
try:
    sys.path.insert(0, os.getcwd())
    from hw_sim.hsm_sim import PKCS11Bridge
    bridge = PKCS11Bridge(pin="123456")
    rv = bridge.C_Initialize()
    _, session = bridge.C_OpenSession(0)
    login_rv = bridge.C_Login(session, "123456")
    slots_info = bridge.show_slots()
    bridge.C_Finalize()
    hsm_ok = rv == 0 and login_rv == 0 and "device_attest" in slots_info
    results["checks"]["softhsm2_installed"] = {
        "status": "PASS" if hsm_ok else "FAIL",
        "expected": "ztiot_token present (Python PKCS#11 sim on Windows)",
        "actual": "PKCS11Bridge OK — " + slots_info.split("\n")[0] if hsm_ok else "FAIL"
    }
except Exception as e:
    results["checks"]["softhsm2_installed"] = {
        "status": "FAIL",
        "expected": "ztiot_token present (Python PKCS#11 sim on Windows)",
        "actual": str(e)
    }

# CHECK 2: OpenSSL version
code, out, err = run("openssl version")
actual = out or err
results["checks"]["openssl_available"] = {
    "status": "PASS" if code == 0 and "OpenSSL" in actual else "FAIL",
    "expected": "OpenSSL 1.1.1+ or 3.x or 4.x",
    "actual": actual
}

# CHECK 3: Python 3.11+
code, out, _ = run("python --version")
major_ok = any(v in out for v in ("3.11", "3.12", "3.13", "3.14"))
results["checks"]["python_version"] = {
    "status": "PASS" if major_ok else "FAIL",
    "expected": "Python 3.11+",
    "actual": out
}

# CHECK 4: Docker running
code, out, err = run("docker info --format \"{{.ServerVersion}}\"")
docker_ok = code == 0 and out.strip() not in ("", "<no value>")
results["checks"]["docker_running"] = {
    "status": "PASS" if docker_ok else "WARN — start Docker Desktop",
    "expected": "Docker server running",
    "actual": out if docker_ok else (err[:120] if err else "Docker not responding")
}

# CHECK 5: build-essential (gcc via WinLibs)
code, out, err = run("gcc --version")
actual = out or err
results["checks"]["build_tools"] = {
    "status": "PASS" if code == 0 else "FAIL",
    "expected": "gcc available (WinLibs on Windows)",
    "actual": actual[:100]
}

# CHECK 6: ARM cross-compiler — search known Windows paths
ARM_SEARCH_PATHS = [
    r"C:\Users\rajan\AppData\Local\Arduino15\packages\arduino\tools\arm-none-eabi-gcc\7-2017q4\bin",
    r"C:\Program Files (x86)\GNU Arm Embedded Toolchain\bin",
    r"C:\Program Files\GNU Arm Embedded Toolchain\bin",
    r"C:\Program Files (x86)\Arm GNU Toolchain arm-none-eabi\14.2 rel1\bin",
]
arm_gcc_path = None
for p in ARM_SEARCH_PATHS:
    candidate = os.path.join(p, "arm-none-eabi-gcc.exe")
    if os.path.exists(candidate):
        arm_gcc_path = candidate
        break

if arm_gcc_path:
    r2 = subprocess.run([arm_gcc_path, "--version"], capture_output=True, text=True)
    actual = r2.stdout.strip() or r2.stderr.strip()
    arm_ok = True
else:
    code, out, err = run("arm-none-eabi-gcc --version")
    actual = out or err
    arm_ok = code == 0 and "arm-none-eabi" in actual.lower()

results["checks"]["arm_cross_compiler"] = {
    "status": "PASS" if arm_ok else "WARN -- Install Arm.GnuArmEmbeddedToolchain via winget",
    "expected": "arm-none-eabi-gcc available",
    "actual": (actual[:100] if actual else "Not found") + (f" [{arm_gcc_path}]" if arm_gcc_path else "")
}

# CHECK 7: hw_sim directory + config
hw_sim_ok = os.path.exists("hw_sim/device_config.json")
signal_files = [
    "hw_sim/signals/normal_operation.json",
    "hw_sim/signals/spa_attack.json",
    "hw_sim/signals/dpa_attack.json",
    "hw_sim/signals/timing_attack.json",
    "hw_sim/signals/em_emission.json",
    "hw_sim/signals/fault_injection.json",
    "hw_sim/hil/hil_config.json",
]
signals_ok = all(os.path.exists(f) for f in signal_files)
results["checks"]["hw_sim_configured"] = {
    "status": "PASS" if hw_sim_ok and signals_ok else "FAIL",
    "expected": "hw_sim/device_config.json + 6 signal profiles + HIL config",
    "actual": "All present" if (hw_sim_ok and signals_ok) else (
        "Missing: " + ", ".join(f for f in ["hw_sim/device_config.json"] + signal_files
                                 if not os.path.exists(f)))
}

# CHECK 8: cryptography Python package (for HSM sim)
try:
    import cryptography
    results["checks"]["python_cryptography"] = {
        "status": "PASS",
        "expected": "cryptography package installed",
        "actual": f"cryptography {cryptography.__version__}"
    }
except ImportError:
    results["checks"]["python_cryptography"] = {
        "status": "FAIL",
        "expected": "cryptography package installed",
        "actual": "Not installed — run: pip install cryptography"
    }

# Overall — WARN does not fail
fails = [k for k, v in results["checks"].items() if "FAIL" in v["status"]]
results["overall_status"] = "FAIL" if fails else "PASS"
results["failed_checks"] = fails
results["warn_checks"] = [k for k, v in results["checks"].items() if "WARN" in v["status"]]

print(json.dumps(results, indent=2))

# Save result JSON for state ledger
with open("verify_phase0_result.json", "w") as f:
    json.dump(results, f, indent=2)
print("\nSaved: verify_phase0_result.json")

if results["overall_status"] == "FAIL":
    print("\n[FAIL] PHASE 0 VERIFICATION FAILED")
    print(f"   Fix these checks: {fails}")
    print("   Then re-run: python verify_phase0.py")
    sys.exit(1)
else:
    warns = results.get("warn_checks", [])
    if warns:
        print(f"\n[WARN] Non-blocking warnings: {warns}")
    print("\n[PASS] PHASE 0 COMPLETE -- Environment ready. Proceed to Phase 1.")
