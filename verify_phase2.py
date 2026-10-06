#!/usr/bin/env python3
"""Phase 2 Self-Verification — MANDATORY"""
from core.result_store import require_committed_tree  # R2 item 5
require_committed_tree(__file__)
import sys, json, subprocess, time
import numpy as np
from datetime import datetime
from pathlib import Path

# Force UTF-8 stdout so the success banner prints cleanly when this verifier is
# run via a piped subprocess on a cp1252 Windows console (e.g. verify_phase12).
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

sys.path.insert(0, ".")
results = {
    "phase": "2", "phase_name": "HSM + PUF Core",
    "timestamp": datetime.utcnow().isoformat() + "Z",
    "checks": {}, "metrics": {}, "overall_status": "PASS"
}

# CHECK 1: Required files exist
required = ["core/hsm/hsm_interface.py","core/hsm/key_manager.py",
            "core/hsm/puf_engine.py","core/hsm/secure_storage.py",
            "core/hsm/hw_bridge.py","tests/unit/test_hsm.py"]
missing = [f for f in required if not Path(f).exists()]
results["checks"]["hsm_files_exist"] = {
    "status": "PASS" if not missing else "FAIL",
    "expected": "All 6 files present", "missing": missing
}

# CHECK 2: HSM operations
try:
    from core.hsm.hsm_interface import HSMInterface
    from core.hsm.key_manager import KeyManager
    hsm = HSMInterface(pkcs11_lib_path="/usr/lib/softhsm/libsofthsm2.so",
                       token_label="ztiot_token", pin="123456")
    assert hsm.connect(), "HSM connect failed"

    t0 = time.perf_counter_ns()
    kh = hsm.generate_key("AES-256-GCM", "test_key_phase2")
    keygen_ms = (time.perf_counter_ns() - t0) / 1e6
    results["metrics"]["key_generation_ms"] = round(keygen_ms, 2)
    results["checks"]["key_generation"] = {
        "status": "PASS" if keygen_ms < 500 else "FAIL",
        "expected": "< 500ms", "actual": f"{keygen_ms:.2f}ms"
    }

    data = b"test_data_for_verification_12345"
    ct = hsm.encrypt(kh, data)
    pt = hsm.decrypt(kh, ct)
    results["checks"]["encrypt_decrypt"] = {
        "status": "PASS" if pt == data else "FAIL",
        "expected": "Plaintext matches original",
        "actual": "Match" if pt == data else "Mismatch"
    }
    hsm.destroy_key(kh)
    hsm.disconnect()
except Exception as e:
    for k in ["key_generation","encrypt_decrypt"]:
        results["checks"][k] = {"status": "FAIL", "error": str(e)}

# CHECK 3: PUF quality metrics
try:
    from core.hsm.puf_engine import PUFEngine
    devices = []
    for i in range(10):
        puf = PUFEngine(f"test_device_{i:03d}")
        fp = puf.get_device_fingerprint()
        devices.append(np.frombuffer(fp, dtype=np.uint8))

    bits = np.array([[int(b) for byte in d for b in format(byte,'08b')] for d in devices])
    uniqueness_scores = []
    n = len(devices)
    for i in range(n):
        for j in range(i+1, n):
            hd = np.sum(bits[i] != bits[j]) / bits.shape[1]
            uniqueness_scores.append(hd)
    uniqueness = np.mean(uniqueness_scores) * 100

    puf0 = PUFEngine("reliability_test_000")
    challenge = puf0.enroll()["sample_challenge"]
    responses = [puf0.authenticate(challenge) for _ in range(20)]
    ref = np.frombuffer(responses[0], dtype=np.uint8)
    reliability_scores = []
    for r in responses[1:]:
        arr = np.frombuffer(r, dtype=np.uint8)
        hd = 1 - (np.sum(np.unpackbits(arr) != np.unpackbits(ref)) / (len(ref)*8))
        reliability_scores.append(hd)
    reliability = np.mean(reliability_scores) * 100

    results["metrics"]["puf_uniqueness_pct"] = round(uniqueness, 2)
    results["metrics"]["puf_reliability_pct"] = round(reliability, 2)
    results["checks"]["puf_uniqueness"] = {
        "status": "PASS" if uniqueness > 45.0 else "FAIL",
        "expected": "> 45%", "actual": f"{uniqueness:.2f}%"
    }
    results["checks"]["puf_reliability"] = {
        "status": "PASS" if reliability > 90.0 else "FAIL",
        "expected": "> 90%", "actual": f"{reliability:.2f}%"
    }
except Exception as e:
    for k in ["puf_uniqueness","puf_reliability"]:
        results["checks"][k] = {"status": "FAIL", "error": str(e)}

# CHECK 4: Test coverage
r = subprocess.run("python -m pytest tests/unit/test_hsm.py --cov=core/hsm --cov-report=json -q",
                   shell=True, capture_output=True, text=True)
try:
    import json as _json
    cov = _json.load(open("coverage.json"))
    pct = cov["totals"]["percent_covered"]
    results["metrics"]["test_coverage_pct"] = round(pct, 1)
    results["checks"]["test_coverage"] = {
        "status": "PASS" if pct >= 85 else "FAIL",
        "expected": "≥ 85%", "actual": f"{pct:.1f}%"
    }
except:
    results["checks"]["test_coverage"] = {"status": "FAIL", "error": r.stderr[:200]}

# Overall
fails = [k for k,v in results["checks"].items() if "FAIL" in str(v["status"])]
results["overall_status"] = "FAIL" if fails else "PASS"
results["failed_checks"] = fails

print(json.dumps(results, indent=2))

# Persist result for the state ledger / trimmer cross-validation.
Path("verify_phase2_result.json").write_text(json.dumps(results, indent=2))

if results["overall_status"] == "FAIL":
    print(f"\n⚠  PHASE 2 FAILED — Fix: {fails}")
    sys.exit(1)
print("\n✅  PHASE 2 COMPLETE — HSM + PUF ready. Proceed to Phase 3.")
