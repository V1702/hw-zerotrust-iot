#!/usr/bin/env python3
"""Phase 3 Self-Verification — MANDATORY"""
from core.result_store import require_committed_tree  # R2 item 5
require_committed_tree(__file__)
import sys, json, time, subprocess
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
    "phase": "3", "phase_name": "Zero-Trust Authentication",
    "timestamp": datetime.utcnow().isoformat() + "Z",
    "checks": {}, "metrics": {}, "overall_status": "PASS"
}

# CHECK 1: Files exist
required = ["core/zerotrust/identity_manager.py",
            "core/zerotrust/auth_engine.py",
            "core/zerotrust/mtls_config.py",
            "tests/unit/test_zerotrust.py",
            "deployment/scripts/gen_pki.sh"]
missing = [f for f in required if not Path(f).exists()]
results["checks"]["zerotrust_files"] = {
    "status": "PASS" if not missing else "FAIL",
    "missing": missing
}

# CHECK 2: Certificate operations
try:
    # R2: the CA is the project hierarchy (never created by the gateway) and
    # issuance needs a PUF enrolment proof: measured on a lab hierarchy + an
    # emulated device (the proof is computed before the clock starts).
    import tempfile
    from tests.r2_support import Rig
    rig = Rig(tempfile.mkdtemp(prefix="vp3-"))
    idm = rig.identity
    rd = rig.provision("test_device_verify_001", issue_cert=False)
    nonce = rig.registry.challenge("test_device_verify_001", "enrol")
    proof = rd.device.enrolment_proof(nonce)
    t0 = time.perf_counter_ns()
    cert = idm.issue_device_certificate("test_device_verify_001",
                                         rd.device.public_key_pem(), proof, 365)
    cert_ms = (time.perf_counter_ns() - t0) / 1e6
    verified = idm.verify_certificate(cert.to_pem())
    results["metrics"]["cert_issuance_ms"] = round(cert_ms, 2)
    results["checks"]["cert_issuance"] = {
        "status": "PASS" if cert_ms < 2000 else "FAIL",
        "expected": "< 2000ms", "actual": f"{cert_ms:.2f}ms"
    }
    results["checks"]["cert_verification"] = {
        "status": "PASS" if verified.is_valid else "FAIL",
        "expected": "Certificate valid", "actual": str(verified)
    }
except Exception as e:
    for k in ["cert_issuance","cert_verification"]:
        results["checks"][k] = {"status":"FAIL","error":str(e)}

# CHECK 3: JWT operations
try:
    from core.zerotrust.auth_engine import AuthEngine
    ae = AuthEngine()
    device_id = "dev_verify_003"
    token = ae._generate_jwt(device_id, {"trust_level": "hardware"})
    t0 = time.perf_counter_ns()
    claims = ae.validate_token(token)
    validate_ms = (time.perf_counter_ns() - t0) / 1e6
    results["metrics"]["jwt_validate_ms"] = round(validate_ms, 3)
    results["checks"]["jwt_generation"] = {
        "status": "PASS" if token and len(token) > 50 else "FAIL",
        "expected": "Valid JWT string > 50 chars"
    }
    results["checks"]["jwt_validation"] = {
        "status": "PASS" if claims and claims.get("sub") == device_id else "FAIL",
        "expected": f"sub == {device_id}"
    }
    results["checks"]["jwt_validate_speed"] = {
        "status": "PASS" if validate_ms < 50 else "FAIL",
        "expected": "< 50ms", "actual": f"{validate_ms:.3f}ms"
    }
except Exception as e:
    for k in ["jwt_generation","jwt_validation","jwt_validate_speed"]:
        results["checks"][k] = {"status":"FAIL","error":str(e)}

# CHECK 4: PKI certs generated
pki_files = ["certs/ca.crt","certs/ca.key","certs/gateway.crt","certs/gateway.key"]
pki_missing = [f for f in pki_files if not Path(f).exists()]
results["checks"]["pki_generated"] = {
    "status": "PASS" if not pki_missing else "FAIL",
    "expected": "All PKI files present",
    "missing": pki_missing
}

# CHECK 5: Test coverage
r = subprocess.run("python -m pytest tests/unit/test_zerotrust.py --cov=core/zerotrust --cov-report=json -q",
                   shell=True, capture_output=True, text=True)
try:
    import json as _j
    cov = _j.load(open("coverage.json"))
    pct = cov["totals"]["percent_covered"]
    results["metrics"]["test_coverage_pct"] = round(pct, 1)
    results["checks"]["test_coverage"] = {
        "status": "PASS" if pct >= 85 else "FAIL",
        "expected": "≥ 85%", "actual": f"{pct:.1f}%"
    }
except: results["checks"]["test_coverage"] = {"status":"FAIL"}

fails = [k for k,v in results["checks"].items() if "FAIL" in str(v["status"])]
results["overall_status"] = "FAIL" if fails else "PASS"
print(json.dumps(results, indent=2))
if results["overall_status"] == "FAIL":
    print(f"\n⚠  PHASE 3 FAILED — Fix: {fails}")
    sys.exit(1)
print("\n✅  PHASE 3 COMPLETE — Proceed to Phase 4.")
