"""Evidence for the BATCHED PROMOTION DECISION (close-out item 2).

READ-ONLY. No training, no weights touched, no tracked artefact rewritten.
Every scenario runs in its OWN subprocess with the candidate flag set in that
child's environment only, so nothing here can leak into the parent shell and
nothing is ever `setx`-ed. The five frozen md5s are checked before and after.

Why subprocesses rather than monkeypatching one process: `get_inference_engine`
is `lru_cache`'d and resolves its flags once in `__init__`, and `FeatureExtractor`
resolves `ZT_RAW_FRONTEND`/`ZT_BOARD_SERIAL` at construction. Setting env after a
singleton exists silently does nothing (§4.8 L3 caught exactly that bug). A fresh
interpreter per scenario is the only honest way to ask "what would this flag do".

    python models/robustness/promotion_flag_probe.py            # run everything
    python models/robustness/promotion_flag_probe.py --child <scenario>

Output: vlsi/reports/promotion_flag_probe.json  (NEW file, nothing overwritten)

All cohorts here are SYNTHETIC (the benign substrate is N(1.6, 0.18), the same
draw the 2026-07-26 ZT_RAW_FRONTEND measurement used). No real silicon is read.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

OUT = ROOT / "vlsi" / "reports" / "promotion_flag_probe.json"

FROZEN = {
    "models/trained/zerotrust_ai_v1.h5": "9a2f8f4b8f077e65ad695253a8fc908a",
    "models/trained/zerotrust_ai_v5.h5": "ed267812f9e67ba38bb8923175a4759e",
    "models/trained/zerotrust_ai_v5.tflite": "faf9e42389e55fb69abab881d2ef242a",
    "models/trained/zerotrust_ai_v6.h5": "9379447d2f3aad9d366f64db994389df",
    "models/trained/zerotrust_ai_v6.tflite": "764bee4e271d76384965df242c65b5b2",
}

# The live promoted set. Every scenario inherits it; the scenario's own keys are
# layered on top so we measure the DELTA from what is actually serving today.
LIVE = {"ZT_MODEL_VERSION": "v6", "ZT_WINDOW_ALERT": "10:3", "ZT_TRIAGE_UI": "1"}

# scenario -> extra env for the child
SCENARIOS: dict[str, dict[str, str]] = {
    "baseline":            {},
    "band":                {"ZT_TRIAGE_BAND": "0.0:0.20"},
    "band_persist":        {"ZT_TRIAGE_BAND": "0.0:0.20", "ZT_TRIAGE_PERSIST": "1"},
    "persist_only":        {"ZT_TRIAGE_PERSIST": "1"},
    "board_serial":        {"ZT_BOARD_SERIAL": "nexys-a7-50t-dev"},
    # the only hardware serial recorded anywhere in the repo
    # (vlsi/reports/frontend_calibration.json), which is NOT a registry key
    "board_serial_real":   {"ZT_BOARD_SERIAL": "Digilent 210292B578F2A"},
    "hsm_pkcs11":          {"ZT_HSM_BACKEND": "pkcs11"},
    "hsm_pkcs11_typo":     {"ZT_HSM_BACKEND": "pkcs-11"},
    "pki_strict":          {"ZT_PKI_STRICT": "1"},
    "alerts_websocket":    {"ZT_ALERT_CHANNELS": "websocket"},
    "alerts_unknown":      {"ZT_ALERT_CHANNELS": "slack"},
    # Re-derivation, not a citation (the §3.1 rule): what the front-end ACTUALLY
    # does on this synthetic host, pointed at the real calibration artefact.
    # PROCESS-SCOPED ONLY — this is never `setx`-ed. It is also what
    # ZT_BOARD_SERIAL would do once config/boards.yaml is repaired, since the
    # registry path feeds the same AffineFrontEnd.
    "raw_frontend_calibrated": {
        "ZT_RAW_FRONTEND": str(ROOT / "vlsi" / "reports" / "frontend_calibration.json")},

    # ---- E4 (P1 easy sweep, 2026-08-09): the probe covered eight flags; the
    # unset set is THIRTEEN. These five scenarios close the gap so the batched
    # promotion is decided over everything that is actually unset, not over the
    # subset that happened to have a scenario. Still measurement only.
    # ZT_PKI_CRL is a PATH. "1" is the spelling a batched promotion would
    # naturally guess, and it is FATAL -- no TLS context can be built. There is
    # no CRL artefact in the repo, so the valid-path case is not measurable here.
    "pki_crl_truthy":      {"ZT_PKI_CRL": "1"},
    "alert_policy_any":    {"ZT_ALERT_POLICY": "any"},
    "alert_policy_consensus": {"ZT_ALERT_POLICY": "consensus"},
    "alert_policy_typo":   {"ZT_ALERT_POLICY": "conensus"},
    # mTLS is a THREE-VARIABLE flag: the listener needs all of CA, cert and key,
    # so probing any one alone measures nothing a promotion could act on. This
    # points all three at the DEVELOPMENT bundle by absolute path -- the shape a
    # production migration would take, with the dev material still in place.
    "mtls_explicit_dev":   {"GATEWAY_CA": str(ROOT / "certs" / "ca.crt"),
                            "GATEWAY_CERT": str(ROOT / "certs" / "gateway.crt"),
                            "GATEWAY_KEY": str(ROOT / "certs" / "gateway.key")},
    # The failure a batched promotion would actually hit: a production bundle
    # named but not yet installed on this host.
    "mtls_paths_missing":  {"GATEWAY_CA": str(ROOT / "certs" / "prod-ca.crt"),
                            "GATEWAY_CERT": str(ROOT / "certs" / "prod-gw.crt"),
                            "GATEWAY_KEY": str(ROOT / "certs" / "prod-gw.key")},
}

BENIGN_N = 50          # the 2026-07-26 protocol, unchanged
BENIGN_SEED = 20260726


def md5s() -> dict:
    out = {}
    for rel, want in FROZEN.items():
        p = ROOT / rel
        h = hashlib.md5(p.read_bytes()).hexdigest() if p.exists() else None
        out[rel] = {"md5": h, "expected": want, "match": h == want}
    return out


# --------------------------------------------------------------------------- #
# child probes
# --------------------------------------------------------------------------- #
def probe_describe() -> dict:
    from core.model_registry import describe
    return describe()


def probe_benign_fp() -> dict:
    """50 synthetic benign traces -> FeatureExtractor -> v6 classifier.

    Mirrors the measurement recorded in vlsi/ENG_NOTES.md 'Flag promotion at
    Workstream C sign-off': unset reads mean 1.5989 / benign FP 0.0200.
    """
    import numpy as np
    from core.ai_defense.attack_classifier import AttackClassifier
    from core.ai_defense.inference_engine import InferenceEngine
    from core.sidechannel.feature_extractor import FeatureExtractor

    rng = np.random.default_rng(BENIGN_SEED)
    traces = rng.normal(1.6, 0.18, (BENIGN_N, 2000))

    fe = FeatureExtractor(feature_version=2)
    engine = InferenceEngine(confidence_threshold=0.5)
    engine.load_model()
    clf = AttackClassifier(inference_engine=engine, confidence_threshold=0.5)

    transformed = (fe.raw_frontend.transform(traces)
                   if fe.raw_frontend is not None else traces)
    feats = np.vstack([fe.extract(t, "power") for t in traces])
    names = [clf.classify(f).attack_type.name for f in feats]
    counts: dict[str, int] = {}
    for n in names:
        counts[n] = counts.get(n, 0) + 1
    return {
        "n": BENIGN_N,
        "front_end_active": fe.raw_frontend is not None,
        "trace_mean_into_features": round(float(np.mean(transformed)), 4),
        "class_counts": counts,
        "benign_false_positive_rate": round(
            sum(n != "NO_ATTACK" for n in names) / len(names), 4),
        "cohort": "SYNTHETIC N(1.6,0.18) x 2000 samples",
    }


def probe_hsm() -> dict:
    from core.hsm.hsm_interface import HSMInterface, resolve_backend
    out: dict = {}
    try:
        out["resolved_backend"] = resolve_backend()
    except Exception as exc:                                  # noqa: BLE001
        return {"resolve_error": f"{type(exc).__name__}: {exc}"}
    hsm = HSMInterface(
        pkcs11_lib_path=os.environ.get("ZT_HSM_PKCS11_LIB", ""),
        token_label="ztiot-token", pin="1234")
    try:
        out["connect_ok"] = bool(hsm.connect())
        out["backend"] = hsm.backend
    except Exception as exc:                                  # noqa: BLE001
        out["connect_ok"] = False
        out["connect_error"] = f"{type(exc).__name__}: {exc}"
    return out


def probe_pki() -> dict:
    from core.zerotrust.mtls_config import (MTLSConfig, pki_strict_enabled,
                                            resolve_trust_anchor)
    out = {"strict_enabled": pki_strict_enabled()}
    # E4: GATEWAY_CA / GATEWAY_CERT / GATEWAY_KEY / ZT_PKI_CRL are four of the
    # thirteen unset flags, and all four land here. Report what they resolve to
    # and whether those paths exist -- a promotion that names a missing bundle
    # is the failure mode worth catching before the batch, not after it.
    try:
        res = resolve_trust_anchor()
        out["trust_anchor"] = {
            k: {"value": v,
                "exists": (ROOT / v).exists() if v and not Path(v).is_absolute()
                          else (Path(v).exists() if v else None)}
            for k, v in res.items()}
        # Build from the RESOLVED paths, not the hard-coded dev ones below.
        # Without this the GATEWAY_* scenarios all report "context built" from
        # certs/ca.crt regardless of what they set, which measures nothing.
        try:
            MTLSConfig().generate_ssl_context(
                res["ca"], res["cert"], res["key"], server_side=True)
            out["context_from_resolved"] = "context built"
        except Exception as exc:                              # noqa: BLE001
            out["context_from_resolved"] = f"{type(exc).__name__}: {str(exc)[:180]}"
    except Exception as exc:                                  # noqa: BLE001
        out["trust_anchor"] = {"error": f"{type(exc).__name__}: {exc}"}
    for name, ca in (("ca.crt", "certs/ca.crt"),
                     ("ca-chain.crt", "certs/ca-chain.crt")):
        try:
            MTLSConfig().generate_ssl_context(
                str(ROOT / ca), str(ROOT / "certs/gateway.crt"),
                str(ROOT / "certs/gateway.key"), server_side=True)
            out[name] = "context built"
        except Exception as exc:                              # noqa: BLE001
            out[name] = f"{type(exc).__name__}: {str(exc)[:180]}"
    return out


def probe_alerts() -> dict:
    from core.ai_defense.alerter import default_alert_channels
    out: dict = {}
    try:
        out["resolved"] = default_alert_channels()
    except Exception as exc:                                  # noqa: BLE001
        out["error"] = f"{type(exc).__name__}: {exc}"
    # E4: ZT_ALERT_POLICY is the thirteenth flag (added by §7) and had no
    # scenario. `any` reproduces today's `is_attack or window_alert`;
    # `consensus` makes the sliding-window rung the actual gate.
    try:
        from core.ai_defense.alert_policy import default_alert_policy
        out["policy"] = default_alert_policy()
    except Exception as exc:                                  # noqa: BLE001
        out["policy_error"] = f"{type(exc).__name__}: {exc}"
    return out


def probe_queue() -> dict:
    """Is the queue producer reachable, and does it stay empty?

    Reads the DEPLOYED sqlite row count only (SELECT, never a write) and reports
    what the persist flag resolves to.
    """
    from core.ai_defense.triage_persist import (default_triage_persist,
                                                triage_persist_status)
    out: dict = {}
    try:
        out["persist_enabled"] = bool(default_triage_persist())
        out["persist_status"] = triage_persist_status()
    except Exception as exc:                                  # noqa: BLE001
        out["persist_error"] = f"{type(exc).__name__}: {exc}"
    import sqlite3
    db = ROOT / "gateway" / "db" / "ztiot_dev.sqlite"
    out["deployed_db"] = str(db.relative_to(ROOT))
    out["deployed_db_exists"] = db.exists()
    if db.exists():
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            tables = [r[0] for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")]
            out["tables"] = sorted(tables)
            out["quarantine_queue_present"] = "quarantine_queue" in tables
            if "quarantine_queue" in tables:
                out["quarantine_queue_rows"] = con.execute(
                    "SELECT COUNT(*) FROM quarantine_queue").fetchone()[0]
        finally:
            con.close()
    return out


def run_child(scenario: str) -> dict:
    res: dict = {"scenario": scenario,
                 "env_delta": SCENARIOS[scenario],
                 "python": sys.version.split()[0]}
    for name, fn in (("describe", probe_describe), ("hsm", probe_hsm),
                     ("pki", probe_pki), ("alerts", probe_alerts),
                     ("queue", probe_queue)):
        try:
            res[name] = fn()
        except Exception as exc:                              # noqa: BLE001
            res[name] = {"probe_error": f"{type(exc).__name__}: {str(exc)[:300]}"}
    # the model probe is the expensive one; only where a flag can move it
    if scenario in ("baseline", "board_serial", "band", "raw_frontend_calibrated"):
        try:
            res["benign_fp"] = probe_benign_fp()
        except Exception as exc:                              # noqa: BLE001
            res["benign_fp"] = {"probe_error": f"{type(exc).__name__}: {str(exc)[:300]}"}
    return res


# --------------------------------------------------------------------------- #
# parent
# --------------------------------------------------------------------------- #
def child_env(scenario: str) -> dict:
    # GATEWAY_* is stripped alongside ZT_*: three of the thirteen unset flags
    # are GATEWAY_CA/CERT/KEY, so leaving the parent's copies in place would
    # make every scenario inherit them and the mTLS scenario measure nothing.
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("ZT_", "GATEWAY_"))}
    env.update(LIVE)
    env.update(SCENARIOS[scenario])
    return env


MARKER = "<<<PROBE_JSON>>>"


def main() -> int:
    if "--child" in sys.argv:
        scenario = sys.argv[sys.argv.index("--child") + 1]
        print(MARKER + json.dumps(run_child(scenario)))
        return 0

    before = md5s()
    assert all(v["match"] for v in before.values()), "frozen md5 mismatch BEFORE"

    # --only <name>[,<name>] re-runs a subset and MERGES into the existing
    # report rather than discarding the scenarios already measured.
    wanted = list(SCENARIOS)
    results: dict[str, dict] = {}
    if "--only" in sys.argv:
        wanted = sys.argv[sys.argv.index("--only") + 1].split(",")
        if OUT.exists():
            results = json.loads(OUT.read_text(encoding="utf-8"))["scenarios"]

    for scenario in wanted:
        print(f"[probe] {scenario} ...", flush=True)
        proc = subprocess.run(
            [sys.executable, str(Path(__file__)), "--child", scenario],
            env=child_env(scenario), capture_output=True, text=True, cwd=str(ROOT))
        line = next((ln for ln in proc.stdout.splitlines()
                     if ln.startswith(MARKER)), None)
        if line is None:
            results[scenario] = {"scenario": scenario, "child_failed": True,
                                 "returncode": proc.returncode,
                                 "stdout_tail": proc.stdout[-1500:],
                                 "stderr_tail": proc.stderr[-1500:]}
            continue
        results[scenario] = json.loads(line[len(MARKER):])

        # gateway readiness under the same env, as a separate process
        chk = subprocess.run([sys.executable, "-m", "gateway", "--check"],
                             env=child_env(scenario), capture_output=True,
                             text=True, cwd=str(ROOT))
        try:
            report = json.loads(chk.stdout)
            results[scenario]["gateway_check"] = {
                "returncode": chk.returncode,
                "ready": report.get("ready"),
                "failing": [k for k, v in (report.get("checks") or {}).items()
                            if isinstance(v, dict) and v.get("ok") is False
                            or v is False],
                "report": report,
            }
        except Exception:                                     # noqa: BLE001
            results[scenario]["gateway_check"] = {
                "returncode": chk.returncode,
                "stdout_tail": chk.stdout[-2000:],
                "stderr_tail": chk.stderr[-2000:]}

    after = md5s()
    assert all(v["match"] for v in after.values()), "frozen md5 mismatch AFTER"

    base_desc = (results.get("baseline") or {}).get("describe")
    for name, res in results.items():
        d = res.get("describe")
        if isinstance(d, dict) and isinstance(base_desc, dict):
            res["describe_delta_vs_baseline"] = {
                k: {"baseline": base_desc.get(k), "scenario": v}
                for k, v in d.items() if base_desc.get(k) != v
            } | {
                k: {"baseline": v, "scenario": "<ABSENT>"}
                for k, v in base_desc.items() if k not in d
            }

    payload = {
        "purpose": "evidence for the batched promotion decision (close-out item 2)",
        "labels": "ALL COHORTS SYNTHETIC — no real silicon is read by this probe",
        "read_only": True,
        "live_env_inherited_by_every_scenario": LIVE,
        "frozen_md5_before": before,
        "frozen_md5_after": after,
        "scenarios": results,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    print(f"\nwrote {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
