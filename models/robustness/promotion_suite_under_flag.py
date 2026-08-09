"""Would promoting this flag regress the test suite?

`setx` puts a flag in EVERY new shell, including the one that runs pytest. A
flag that is safe in a process-scoped experiment can still be inadmissible as a
promotion because it changes the environment the suite asserts about. Workstream
C established the precedent when `ZT_WINDOW_ALERT=10:3` was promoted: the full
suite was re-run WITH the flag set before the `setx`.

READ-ONLY: runs pytest in child processes with one candidate flag layered on the
live env. Nothing is `setx`-ed and no artefact is written except the report.

    python models/robustness/promotion_suite_under_flag.py            # targeted
    python models/robustness/promotion_suite_under_flag.py --full     # whole suite

Output: vlsi/reports/promotion_suite_under_flag.json (NEW file).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "vlsi" / "reports" / "promotion_suite_under_flag.json"

FROZEN = {
    "models/trained/zerotrust_ai_v1.h5": "9a2f8f4b8f077e65ad695253a8fc908a",
    "models/trained/zerotrust_ai_v5.h5": "ed267812f9e67ba38bb8923175a4759e",
    "models/trained/zerotrust_ai_v5.tflite": "faf9e42389e55fb69abab881d2ef242a",
    "models/trained/zerotrust_ai_v6.h5": "9379447d2f3aad9d366f64db994389df",
    "models/trained/zerotrust_ai_v6.tflite": "764bee4e271d76384965df242c65b5b2",
}

LIVE = {"ZT_MODEL_VERSION": "v6", "ZT_WINDOW_ALERT": "10:3", "ZT_TRIAGE_UI": "1"}

# The security/identity surface each flag can plausibly touch. Kept narrow on
# purpose: a targeted run that FAILS is decisive on its own; only a targeted run
# that passes needs the full suite behind it.
TARGETED = [
    "tests/security/test_tls_verification.py",
    # §2.7 added these three: the trust-anchor resolver, CRL revocation and
    # what gen_pki.sh issues. They ARE the surface ZT_PKI_STRICT and
    # ZT_PKI_CRL touch, so a targeted run that omitted them would report the
    # flag clean without having exercised the code the flag governs.
    "tests/security/test_trust_anchor.py",
    "tests/security/test_crl_revocation.py",
    "tests/security/test_pki_issuance.py",
    "tests/unit/test_check_pki.py",
    "tests/unit/test_zerotrust.py",
    "tests/unit/test_hsm.py",
    "tests/unit/test_alert_channels.py",
    "tests/unit/test_triage_band.py",
    "tests/unit/test_triage_persist.py",
    "tests/unit/test_quarantine_queue.py",
    "tests/unit/test_feature_extractor.py",
    "tests/unit/test_board_registry.py",
]

CASES: dict[str, dict[str, str]] = {
    "control_live_env":  {},
    "band":              {"ZT_TRIAGE_BAND": "0.0:0.20"},
    "band_persist":      {"ZT_TRIAGE_BAND": "0.0:0.20", "ZT_TRIAGE_PERSIST": "1"},
    "pki_strict":        {"ZT_PKI_STRICT": "1"},
    "hsm_pkcs11":        {"ZT_HSM_BACKEND": "pkcs11"},
    "alerts_websocket":  {"ZT_ALERT_CHANNELS": "websocket"},
    "board_serial":      {"ZT_BOARD_SERIAL": "nexys-a7-50t-dev"},

    # ---- E4 (P1 easy sweep, 2026-08-09): these cases covered seven of the
    # THIRTEEN unset flags. The three added here are the ones a batched
    # promotion would plausibly turn on and that touch behaviour the suite
    # asserts. ZT_PKI_CRL and the GATEWAY_* trio are deliberately NOT given
    # suite cases: promotion_flag_probe.json already shows they hard-fail the
    # TLS context outright, and a suite run cannot say anything that a failed
    # context build has not already said more precisely.
    "alert_policy_consensus": {"ZT_ALERT_POLICY": "consensus"},
    "raw_frontend_calibrated": {
        "ZT_RAW_FRONTEND": str(ROOT / "vlsi" / "reports" / "frontend_calibration.json")},
    "mtls_explicit_dev": {"GATEWAY_CA": str(ROOT / "certs" / "ca.crt"),
                          "GATEWAY_CERT": str(ROOT / "certs" / "gateway.crt"),
                          "GATEWAY_KEY": str(ROOT / "certs" / "gateway.key")},
}

TAIL = re.compile(r"^(=+ .*(passed|failed|error).*)$", re.M | re.I)


def md5s() -> dict:
    out = {}
    for rel, want in FROZEN.items():
        p = ROOT / rel
        h = hashlib.md5(p.read_bytes()).hexdigest() if p.exists() else None
        out[rel] = {"md5": h, "expected": want, "match": h == want}
    return out


def env_for(case: str) -> dict:
    # GATEWAY_* is stripped with ZT_*: three of the thirteen unset flags are
    # GATEWAY_CA/CERT/KEY, so a parent copy would leak into every case.
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("ZT_", "GATEWAY_"))}
    env.update(LIVE)
    env.update(CASES[case])
    return env


def main() -> int:
    full = "--full" in sys.argv
    targets = [] if full else [t for t in TARGETED if (ROOT / t).exists()]

    before = md5s()
    assert all(v["match"] for v in before.values()), "frozen md5 mismatch BEFORE"

    cases = list(CASES)
    if "--cases" in sys.argv:
        cases = sys.argv[sys.argv.index("--cases") + 1].split(",")

    results = {}
    if full and OUT.exists():
        # keep the targeted evidence; the full run is additive
        results = {f"targeted__{k}": v for k, v in
                   json.loads(OUT.read_text(encoding="utf-8"))["cases"].items()
                   if not k.startswith("targeted__")}
    for case in cases:
        cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:randomly", *targets]
        t0 = time.time()
        print(f"[suite] {case} ...", flush=True)
        proc = subprocess.run(cmd, env=env_for(case), capture_output=True,
                              text=True, cwd=str(ROOT))
        tail = TAIL.findall(proc.stdout)
        summary = tail[-1][0] if tail else proc.stdout.strip().splitlines()[-1:]
        failed = [ln for ln in proc.stdout.splitlines()
                  if ln.startswith("FAILED") or ln.startswith("ERROR")]
        results[case] = {
            "env_delta": CASES[case],
            "scope": "FULL SUITE" if full else targets,
            "returncode": proc.returncode,
            "summary": summary if isinstance(summary, str) else " ".join(summary),
            "failed_tests": failed[:40],
            "n_failed_reported": len(failed),
            "elapsed_s": round(time.time() - t0, 1),
        }
        print(f"          rc={proc.returncode}  {results[case]['summary']}", flush=True)

    after = md5s()
    assert all(v["match"] for v in after.values()), "frozen md5 mismatch AFTER"

    payload = {
        "purpose": "admissibility check for the batched promotion decision: does "
                   "the flag regress the suite when it is present in the shell?",
        "note": "setx makes a flag global to every new shell, including pytest's.",
        "live_env": LIVE,
        "frozen_md5_before": before,
        "frozen_md5_after": after,
        "cases": results,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"\nwrote {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
