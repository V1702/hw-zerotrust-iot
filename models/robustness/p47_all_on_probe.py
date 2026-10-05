"""What does this system actually DO with every held flag armed at once?

The P4.7 instruction was "turn them all on and see how it behaves when
everything is deployed". This answers that with a MEASUREMENT rather than an
argument from the P4 ledger, and it does so **without a single `setx`**: every
scenario runs in its own fresh child interpreter with the candidate flags in
that child's environment only.

A fresh interpreter per scenario is not caution, it is correctness.
``get_inference_engine`` is ``lru_cache``'d and ``FeatureExtractor`` resolves
``ZT_RAW_FRONTEND`` / ``ZT_BOARD_SERIAL`` at construction, so setting a flag
after a singleton exists silently does nothing -- the §4.8 ``enqueue()`` bug.

Each child answers two questions that together cover the live path:

  1. **Can the gateway come up?**  ``python -m gateway --check`` -> exit code,
     ``ready``, and the P4.6 ``degraded`` list.
  2. **Can it still classify?**  a benign cohort through the committed
     ``batch_power_features`` path, reading ``class_name`` (NOT ``attack_type``,
     which ``predict()`` does not return -- that mistake made a P4.6 control read
     a false 0/24 three times).

    python models/robustness/p47_all_on_probe.py
    python models/robustness/p47_all_on_probe.py --child <scenario>

Output: vlsi/reports/p47_all_on_probe.json (NEW file, nothing overwritten).
The benign cohort is SYNTHETIC. No real silicon, no board, no capture is read.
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

OUT = ROOT / "vlsi" / "reports" / "p47_all_on_probe.json"

FROZEN = {
    "models/trained/zerotrust_ai_v1.h5": "9a2f8f4b8f077e65ad695253a8fc908a",
    "models/trained/zerotrust_ai_v5.h5": "ed267812f9e67ba38bb8923175a4759e",
    "models/trained/zerotrust_ai_v5.tflite": "faf9e42389e55fb69abab881d2ef242a",
    "models/trained/zerotrust_ai_v6.h5": "9379447d2f3aad9d366f64db994389df",
    "models/trained/zerotrust_ai_v6.tflite": "764bee4e271d76384965df242c65b5b2",
}

#: What is serving today. Every scenario inherits it, so each result is the
#: DELTA from the deployed configuration rather than from an empty environment.
LIVE = {
    "ZT_MODEL_VERSION": "v6",
    "ZT_WINDOW_ALERT": "10:3",
    "ZT_TRIAGE_UI": "1",
    "ZT_WARMUP_EXCLUDE": "2",
}

#: The candidate value for each held flag. These are the values "turn it on"
#: means for a flag that is not a boolean: a band is ``<conf_lo>:<margin_lo>``,
#: a CRL is a PATH, the gateway material is a path triple.
BUCKET_A = {
    "ZT_TRIAGE_PERSIST": "1",
    "ZT_TRIAGE_BAND": "0.0:0.2",
    "GATEWAY_CA": "certs/ca-chain.crt",
    "GATEWAY_CERT": "certs/gateway.crt",
    "GATEWAY_KEY": "certs/gateway.key",
}
BUCKET_B = {
    "ZT_ALERT_CHANNELS": "webhook",
    "ZT_ALERT_POLICY": "consensus",
    "ZT_PKI_CRL": "certs/crl.pem",
}
#: ZT_RAW_FRONTEND is a PATH, not a boolean (`resolve_raw_frontend_path`), so
#: "turn it on" has two spellings and they fail differently: `=1` names a file
#: that does not exist (configured-but-broken, a readiness failure by design),
#: while the calibration path is the flag doing its actual job. Both are
#: measured -- reporting only the typo would understate the flag.
RAW_FRONTEND_CALIBRATED = str(
    ROOT / "vlsi" / "reports" / "frontend_calibration.json")

BUCKET_C = {
    "ZT_RAW_FRONTEND": RAW_FRONTEND_CALIBRATED,
    "ZT_BOARD_SERIAL": "210292B578F2A",
    "ZT_BITSTREAM_SHA256": "f0e5d376bc0b0e2c4f207f7f15540b728ad4d3eef99d55907311ad015556e10e",
    "ZT_HSM_BACKEND": "pkcs11",
    "ZT_HSM_PKCS11_LIB": "C:/SoftHSM2/lib/softhsm2-x64.dll",
    "ZT_PKI_STRICT": "1",
    "ZT_READY_STRICT": "1",
    # a VALID url pointing at a port nothing listens on: the honest worst case
    # for a promoted webhook, which is a receiver that is simply not up
    "ZT_ALERT_WEBHOOK_URL": "http://127.0.0.1:9099/hook",
}

ALL_HELD = {**BUCKET_A, **BUCKET_B, **BUCKET_C}

SCENARIOS: dict[str, dict[str, str]] = {
    "baseline": {},
    "ALL_ON": ALL_HELD,
    "bucket_a": BUCKET_A,
    "bucket_ab": {**BUCKET_A, **BUCKET_B},
    # every held flag ALONE, so a breakage is ATTRIBUTED and not merely observed
    **{f"only_{k}": {k: v} for k, v in ALL_HELD.items()},
    # the naive spelling, kept as its own scenario rather than as THE scenario
    "only_ZT_RAW_FRONTEND_typo": {"ZT_RAW_FRONTEND": "1"},
}


def md5(p: Path) -> str | None:
    return hashlib.md5(p.read_bytes()).hexdigest() if p.exists() else None


def frozen_now() -> dict[str, str | None]:
    return {rel: md5(ROOT / rel) for rel in FROZEN}


# --------------------------------------------------------------------------
# child side
# --------------------------------------------------------------------------
def child_gateway_check() -> dict:
    """Can the gateway come up at all under this environment?"""
    proc = subprocess.run(
        [sys.executable, "-m", "gateway", "--check"],
        cwd=str(ROOT), capture_output=True, text=True, timeout=600,
    )
    out: dict = {"exit_code": proc.returncode}
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError:
        out["parsed"] = False
        out["stderr_tail"] = (proc.stderr or proc.stdout)[-600:]
        return out
    out["parsed"] = True
    out["ready"] = payload.get("ready")
    out["degraded"] = [d.get("capability") for d in payload.get("degraded", [])]
    out["failing"] = payload.get("failing_checks", payload.get("failing", []))
    return out


def child_inference() -> dict:
    """Does the classifier still return sane verdicts on a BENIGN cohort?

    Benign in, benign expected. A jump in UNKNOWN here is the front-end
    de-calibrating, which is precisely what ZT_RAW_FRONTEND does on a
    board-less host.
    """
    import numpy as np

    from core.model_registry import active_feature_version
    from models.robustness.amcpa_family import PROBE_SEED, TRACE_LEN, gen_amcpa
    from models.training_data.generate_dataset import batch_power_features
    from gateway.api.dependencies import get_inference_engine

    n = 24
    engine = get_inference_engine()
    fv = active_feature_version()
    rng = np.random.default_rng(PROBE_SEED)
    raw = gen_amcpa(n, TRACE_LEN, rng, 0.0)          # depth 0.0 == benign
    feats = batch_power_features(raw, fv)
    names = [engine.predict(np.asarray(row))["class_name"] for row in feats]

    # THE SECOND COHORT IS THE ONE THAT CAN FAIL.
    # `batch_power_features` is the OFFLINE path and never constructs a
    # FeatureExtractor, so it is structurally blind to ZT_RAW_FRONTEND and
    # ZT_BOARD_SERIAL -- the first pass of this probe reported 24/24 benign
    # under a broken front-end for exactly that reason. The live serving path
    # goes through FeatureExtractor.extract(), which is where the affine
    # calibration is applied, so the flags can only show up here.
    live: dict = {}
    try:
        from gateway.api.dependencies import get_feature_extractor
        ex = get_feature_extractor()
        live_feats = [ex.extract(raw[i]) for i in range(n)]
        live_names = [engine.predict(np.asarray(f))["class_name"]
                      for f in live_feats]
        live = {
            "no_attack": sum(int(x == "NO_ATTACK") for x in live_names),
            "unknown": sum(int(x == "UNKNOWN") for x in live_names),
            "distinct": sorted(set(live_names)),
            "raw_frontend_active": ex.raw_frontend is not None,
            "last_drift": bool(getattr(ex, "last_drift", False)),
        }
    except Exception as exc:                          # noqa: BLE001
        live = {"raised": f"{type(exc).__name__}: {exc}"[:300]}

    return {
        "n": n,
        "offline_path": {
            "no_attack": sum(int(x == "NO_ATTACK") for x in names),
            "unknown": sum(int(x == "UNKNOWN") for x in names),
            "distinct": sorted(set(names)),
        },
        "live_extractor_path": live,
    }


def run_child() -> int:
    result: dict = {}
    try:
        result["gateway_check"] = child_gateway_check()
    except Exception as exc:                          # noqa: BLE001
        result["gateway_check"] = {"raised": f"{type(exc).__name__}: {exc}"}
    try:
        result["inference"] = child_inference()
    except Exception as exc:                          # noqa: BLE001
        result["inference"] = {"raised": f"{type(exc).__name__}: {exc}"}
    print("P47_JSON_BEGIN")
    print(json.dumps(result))
    return 0


# --------------------------------------------------------------------------
# parent side
# --------------------------------------------------------------------------
def run_scenario(name: str, extra: dict[str, str]) -> dict:
    env = dict(os.environ)
    for k in ALL_HELD:                                # never inherit a stray
        env.pop(k, None)
    env.update(LIVE)
    env.update(extra)
    proc = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), "--child", name],
        cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=1800,
    )
    rec: dict = {"scenario": name, "flags": extra, "exit_code": proc.returncode}
    marker = "P47_JSON_BEGIN"
    if marker in proc.stdout:
        rec.update(json.loads(proc.stdout.split(marker, 1)[1].strip()))
    else:
        rec["raised"] = (proc.stderr or proc.stdout)[-800:]
    return rec


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--child" in argv:
        return run_child()

    before = frozen_now()
    results = [run_scenario(n, e) for n, e in SCENARIOS.items()]
    after = frozen_now()

    drifted = [k for k in FROZEN if before[k] != after[k]]
    payload = {
        "live_configuration": LIVE,
        "candidate_values": ALL_HELD,
        "scenarios": results,
        "frozen_md5_drifted": drifted,
        "frozen_md5_match_committed": [
            k for k in FROZEN if after[k] == FROZEN[k]
        ],
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    for r in results:
        gw = r.get("gateway_check", {})
        inf = r.get("inference", {})
        off = inf.get("offline_path", {})
        liv = inf.get("live_extractor_path", {})
        print(f"{r['scenario']:34} gw_exit={gw.get('exit_code')} "
              f"ready={str(gw.get('ready')):5} "
              f"offline_benign={off.get('no_attack')}/{inf.get('n')} "
              f"LIVE_benign={liv.get('no_attack')}/{inf.get('n')} "
              f"frontend={liv.get('raw_frontend_active')} "
              f"{'RAISED' if 'raised' in inf or 'raised' in liv else ''}")
    print(f"\nfrozen md5 drifted: {drifted or 'NONE'}")
    print(f"wrote {OUT}")
    return 1 if drifted else 0


if __name__ == "__main__":
    raise SystemExit(main())
