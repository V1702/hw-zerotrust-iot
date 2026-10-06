"""Workstream D verification harness (D5).

Local only. Mirrors the shape of the other root ``verify_*.py`` scripts:
a checks dict, PASS/FAIL per check, a JSON result file, and a non-zero exit
only on a real failure.

Runs:
  1. the full pytest suite            (>= 365 passed, 0 failed)
  2. the md5 guard over the five frozen artefacts (invariant 3)
  3. ``python -m gateway --check``    (readiness, exit 0)
  4. ``describe()`` with every D flag unset, against the recorded baseline
     (invariant 14)

Usage:
    python verify_workstream_d.py [--fast]

``--fast`` skips the pytest run (checks 2-4 only) for a quick re-verify; the
result JSON records that it was skipped, and the harness still exits non-zero
if anything else fails.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent
RESULT = REPO / "verify_workstream_d_result.json"

#: Invariant 3. These five must never change.
FROZEN_ARTEFACTS = {
    "models/trained/zerotrust_ai_v1.h5":     "9A2F8F4B8F077E65AD695253A8FC908A",
    "models/trained/zerotrust_ai_v5.h5":     "ED267812F9E67BA38BB8923175A4759E",
    "models/trained/zerotrust_ai_v5.tflite": "FAF9E42389E55FB69ABAB881D2EF242A",
    "models/trained/zerotrust_ai_v6.h5":     "9379447D2F3AAD9D366F64DB994389DF",
    "models/trained/zerotrust_ai_v6.tflite": "764BEE4E271D76384965DF242C65B5B2",
}

#: Invariant 14. describe() with every D-introduced flag unset.
DESCRIBE_BASELINE = {
    "artefact_exists": True,
    "backend": "tflite",
    "feature_dim": 88,
    "feature_version": 2,
    "model_path": "models/trained/zerotrust_ai_v6.tflite",
    "model_version": "v6",
    "n_classes": 9,
    "open_set": True,
    "raw_frontend": None,
    "raw_frontend_active": False,
    "raw_frontend_error": None,
    "rollback": "ZT_MODEL_VERSION=v1",
    "window_alert": "10:3",
    "window_alert_active": True,
    "window_alert_error": None,
    "window_alert_size": 10,
    "window_alert_threshold": 3,
    # Added 2026-08-01 by FUTURE_WORK §4 T1 (ZT_TRIAGE_BAND), exactly as C2.1
    # added the window_alert_* keys: a deployment flag an operator cannot SEE is
    # a flag that can be half-applied. Every value below is the INERT state —
    # the flag is unset and nothing is quarantined — and no pre-existing key
    # changed. The behavioural invariant (unset ⇒ today's behaviour) is pinned
    # separately by tests/unit/test_triage_band.py.
    "triage_band": None,
    "triage_band_active": False,
    "triage_band_error": None,
    # Added 2026-08-09 by §7 route A (ZT_ALERT_POLICY), on the same precedent as
    # every row above. This flag governs whether a detection is PAGED, so an
    # operator who cannot see it cannot tell a quiet system from a gagged one —
    # which is the one thing an unattended deployment must never confuse. Values
    # below are the INERT state (unset ⇒ dispatch on `is_attack or win`, exactly
    # as before the flag existed); no pre-existing key changed.
    "alert_policy": None,
    "alert_policy_active": False,
    "alert_policy_error": None,
    # Added 2026-08-02 by FUTURE_WORK §4.8 L1 (ZT_TRIAGE_PERSIST), exactly as
    # T1 added the triage_band_* keys and C2.1 the window_alert_* keys. This
    # flag governs whether real device traffic — the 88-dim feature vector and
    # the full probability distribution — is WRITTEN TO DISK, which is a
    # retention decision an operator must be able to see. Every value below is
    # the INERT state (unset, nothing persisted) and no pre-existing key
    # changed. The behavioural invariant (unset ⇒ no producer, exactly as
    # before the flag existed) is pinned by tests/unit/test_triage_persist.py.
    "triage_persist": None,
    "triage_persist_active": False,
    "triage_persist_inert": False,
    "triage_persist_error": None,
}

#: Flags introduced by Workstream D. All must be unset for check 4 to be valid.
D_FLAGS = ("ZT_HSM_BACKEND", "ZT_HSM_PKCS11_LIB", "ZT_PKI_STRICT",
           "ZT_ALERT_CHANNELS", "ZT_BOARD_SERIAL", "ZT_TRIAGE_BAND",
           "ZT_TRIAGE_PERSIST")

MIN_PASSED = 365


def _md5(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def check_test_suite() -> dict:
    proc = subprocess.run([sys.executable, "-m", "pytest", "-q", "--no-header",
                           "-p", "no:cacheprovider"],
                          cwd=REPO, capture_output=True, text=True)
    tail = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ""
    passed = failed = 0
    m = re.search(r"(\d+) passed", tail)
    if m:
        passed = int(m.group(1))
    m = re.search(r"(\d+) failed", tail)
    if m:
        failed = int(m.group(1))
    ok = failed == 0 and passed >= MIN_PASSED and proc.returncode == 0
    return {"status": "PASS" if ok else "FAIL", "passed": passed,
            "failed": failed, "min_required": MIN_PASSED, "summary": tail}


def check_frozen_artefacts() -> dict:
    problems, seen = [], {}
    for rel, expected in FROZEN_ARTEFACTS.items():
        path = REPO / rel
        if not path.exists():
            problems.append(f"MISSING {rel}")
            continue
        actual = _md5(path)
        seen[rel] = actual
        if actual != expected:
            problems.append(f"CHANGED {rel}: expected {expected}, got {actual}")
    return {"status": "PASS" if not problems else "FAIL",
            "md5": seen, "problems": problems}


def check_gateway_ready() -> dict:
    proc = subprocess.run([sys.executable, "-m", "gateway", "--check"],
                          cwd=REPO, capture_output=True, text=True)
    ready, detail = False, ""
    try:
        report = json.loads(proc.stdout)
        ready = bool(report.get("ready"))
        failing = [c["name"] for c in report.get("core", []) if not c.get("ok")]
        detail = f"failing core checks: {failing}" if failing else "all core checks ok"
    except (json.JSONDecodeError, ValueError) as exc:
        detail = f"unparseable --check output: {exc}"
    ok = proc.returncode == 0 and ready
    return {"status": "PASS" if ok else "FAIL", "exit_code": proc.returncode,
            "ready": ready, "detail": detail}


def check_describe_baseline() -> dict:
    set_flags = {f: os.environ[f] for f in D_FLAGS if os.environ.get(f)}
    env = dict(os.environ)
    for flag in D_FLAGS:
        env.pop(flag, None)
    proc = subprocess.run(
        [sys.executable, "-c",
         "import json;from core.model_registry import describe;"
         "print(json.dumps(describe(),sort_keys=True))"],
        cwd=REPO, capture_output=True, text=True, env=env)
    try:
        actual = json.loads(proc.stdout.strip().splitlines()[-1])
    except (json.JSONDecodeError, IndexError, ValueError) as exc:
        return {"status": "FAIL", "detail": f"could not read describe(): {exc}",
                "stderr": proc.stderr[-500:]}

    diffs = []
    for key in sorted(set(DESCRIBE_BASELINE) | set(actual)):
        want, got = DESCRIBE_BASELINE.get(key, "<absent>"), actual.get(key, "<absent>")
        if want != got:
            diffs.append(f"{key}: baseline {want!r} -> {got!r}")
    return {"status": "PASS" if not diffs else "FAIL", "diffs": diffs,
            "d_flags_set_in_this_shell": set_flags,
            "note": "D flags are stripped from the subprocess env before "
                    "calling describe(); invariant 14 is about the unset state"}


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify Workstream D")
    parser.add_argument("--fast", action="store_true",
                        help="skip the pytest run (checks 2-4 only)")
    args = parser.parse_args()

    checks: dict = {}
    if args.fast:
        checks["test_suite"] = {"status": "SKIPPED",
                                "detail": "--fast; run without it before sign-off"}
    else:
        print("[1/4] full pytest suite (this takes ~100s) ...", flush=True)
        checks["test_suite"] = check_test_suite()

    print("[2/4] frozen artefact md5 guard ...", flush=True)
    checks["frozen_artefacts"] = check_frozen_artefacts()
    print("[3/4] gateway readiness ...", flush=True)
    checks["gateway_check"] = check_gateway_ready()
    print("[4/4] describe() vs the pre-D baseline ...", flush=True)
    checks["describe_baseline"] = check_describe_baseline()

    failed = [name for name, c in checks.items() if c["status"] == "FAIL"]
    verdict = {"harness_status": "PASS" if not failed else "FAIL",
               "failed_checks": failed, "checks": checks}
    RESULT.write_text(json.dumps(verdict, indent=2), encoding="utf-8")

    print("\n" + json.dumps(verdict, indent=2))
    print("\nWORKSTREAM D " + ("PASS — all checks green."
                               if not failed else f"FAIL — {failed}"))
    print(f"result written to {RESULT}")
    return 0 if not failed else 1


if __name__ == "__main__":
    from core.result_store import require_committed_tree  # R2 item 5
    require_committed_tree(__file__)
    sys.exit(main())
