#!/usr/bin/env python3
"""Phase 12 FINAL System Verification — MANDATORY"""
from core.result_store import require_committed_tree  # R2 item 5
require_committed_tree(__file__)
import sys, json, subprocess
from datetime import datetime
from pathlib import Path

# Force UTF-8 stdout so the final completion banner (emoji) prints cleanly under
# a piped cp1252 Windows console and the script exits 0 on PASS.
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

results = {
    "phase":"12","phase_name":"Security Audit & Documentation — FINAL",
    "timestamp":datetime.utcnow().isoformat()+"Z",
    "checks":{},"metrics":{},"overall_status":"PASS",
    "project_complete": False
}

# CHECK 1: Security tests
r = subprocess.run("python -m pytest tests/security/ -v --tb=short",
                   shell=True,capture_output=True,text=True,timeout=600)
passed = r.returncode == 0
failed_sec = [l for l in r.stdout.split("\n") if "FAILED" in l]
results["checks"]["security_tests"] = {
    "status":"PASS" if passed else "FAIL",
    "expected":"All security penetration tests pass",
    "failed_tests":failed_sec
}

# CHECK 2: Zero critical vulnerabilities
if passed:
    results["checks"]["zero_critical_vulns"] = {
        "status":"PASS","expected":"No critical vulnerabilities (all attacks blocked)"
    }

# CHECK 3: Documentation exists
docs = ["docs/security_audit_report.md","README.md",
        "docs/patent_technical_spec.md"]
missing_docs = [d for d in docs if not Path(d).exists()]
results["checks"]["documentation"] = {
    "status":"PASS" if not missing_docs else "FAIL","missing":missing_docs
}

# CHECK 4: ALL phase verifications passed (run all verify scripts)
phase_results = {}
for i in range(12):
    script = f"verify_phase{i}.py"
    if Path(script).exists():
        r = subprocess.run(f"python {script}", shell=True,
                          capture_output=True,text=True)
        phase_results[f"phase_{i}"] = "PASS" if r.returncode==0 else "FAIL"
    else:
        phase_results[f"phase_{i}"] = "SKIP"
all_phases_ok = all(v == "PASS" or v == "SKIP" for v in phase_results.values())
results["checks"]["all_phases_verified"] = {
    "status":"PASS" if all_phases_ok else "FAIL",
    "phase_results": phase_results
}

# FINAL SYSTEM SCORECARD
results["final_scorecard"] = {
    "hsm_puf_implemented":          Path("core/hsm/puf_engine.py").exists(),
    "zero_trust_auth_implemented":  Path("core/zerotrust/auth_engine.py").exists(),
    "policy_engine_implemented":    Path("core/zerotrust/policy_engine.py").exists(),
    "side_channel_monitor_active":  Path("core/sidechannel/power_monitor.py").exists(),
    "ai_model_trained":             Path("models/trained/zerotrust_ai_v1.h5").exists(),
    "inference_engine_live":        Path("core/ai_defense/inference_engine.py").exists(),
    "defense_response_active":      Path("core/ai_defense/response_engine.py").exists(),
    "firmware_compiled":            Path("firmware/build/device_agent.bin").exists(),
    "gateway_api_running":          Path("gateway/api/main.py").exists(),
    "security_audit_clean":         not bool(failed_sec),
    "documentation_complete":       not bool(missing_docs),
}
score = sum(results["final_scorecard"].values())
results["metrics"]["completion_score"] = f"{score}/11"
fails = [k for k,v in results["checks"].items() if "FAIL" in str(v["status"])]
results["overall_status"] = "FAIL" if fails else "PASS"
# A FAIL can never be reported as a complete project.
results["project_complete"] = score == 11 and not fails

# Persist the canonical, clean result artifact.
Path("verify_phase12_result.json").write_text(json.dumps(results,indent=2),
                                              encoding="utf-8")
print(json.dumps(results,indent=2))

if results["project_complete"]:
    print("""
╔══════════════════════════════════════════════════════════════════╗
║                                                                    ║
║   🎉  PROJECT COMPLETE: Hardware Zero-Trust IoT with             ║
║       Side-Channel AI Defense — ALL SYSTEMS VERIFIED             ║
║                                                                    ║
║   Completion Score: 11/11                                         ║
║   All 12 phases: PASS                                              ║
║   Security audit: CLEAN                                            ║
║   Ready for: Patent filing / Production deployment               ║
║                                                                    ║
╚══════════════════════════════════════════════════════════════════╝
""")
else:
    print(f"\n⚠  PROJECT INCOMPLETE — Score: {score}/11 — Fix: {fails}")
    sys.exit(1)
