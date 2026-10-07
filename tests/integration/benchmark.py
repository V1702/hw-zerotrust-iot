#!/usr/bin/env python3
"""Performance benchmark suite — Phase 11 (Task 11.2).

Measures the system against its SLA targets and writes a JSON result consumed by
``verify_phase11.py``:

    startup_s        system bring-up (bootstrap + AI model load)   target < 30 s
    enrollment_s     device enrollment (CA-signed X.509 issue)     target <  5 s
    auth_ms          device authentication latency                 target < 500 ms
    e2e_detection_s  attack signal -> alert generated              target <  1 s
    max_concurrent   concurrent authenticated devices              target >= 100
    mqtt_msgs_sec    MQTT publish throughput                       target >= 1000/s

Every number is measured from the REAL components (real CA, real RS256 auth,
real CNN-LSTM inference, real mosquitto broker over mTLS). MQTT throughput
prefers the live broker and degrades to an in-process pipeline only if the
broker is unreachable (the transport used is recorded in the result).
"""
from __future__ import annotations

import argparse
import json
import ssl
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from hashlib import sha256
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, r"C:\ztf")          # TensorFlow (Windows long-path install)
CERTS = ROOT / "certs"

from core.model_registry import active_feature_version  # noqa: E402
from models.training_data.generate_dataset import gen_spa, batch_power_features  # noqa: E402

_TRACE_LEN = 2000


# --------------------------------------------------------------------------- #
# 1. System startup  (bootstrap singletons + load the AI detector)
# --------------------------------------------------------------------------- #
def bench_startup() -> float:
    from gateway.startup import bootstrap
    from core.ai_defense.inference_engine import InferenceEngine

    t0 = time.perf_counter()
    bootstrap()
    engine = InferenceEngine(confidence_threshold=0.5)
    engine.load_model()
    return round(time.perf_counter() - t0, 3)


# --------------------------------------------------------------------------- #
# 2. Device enrollment  (CA-signed cert issuance)
# --------------------------------------------------------------------------- #
def bench_enrollment(identity, n: int = 10) -> float:
    """PUF enrolment + certificate issuance against an enrolment proof (R2)."""
    from tests.r2_support import gateway_stack
    stack = gateway_stack()
    times = []
    for i in range(n):
        t0 = time.perf_counter()
        stack.provision(f"bench_enroll_{i}")
        times.append(time.perf_counter() - t0)
    return round(float(np.median(times)), 4)


# --------------------------------------------------------------------------- #
# 3. Authentication latency
# --------------------------------------------------------------------------- #
def bench_auth(identity, n: int = 20) -> float:
    from tests.r2_support import gateway_stack
    stack = gateway_stack()
    auth = stack.auth
    samples = []
    for i in range(n):
        rd = stack.provision(f"bench_auth_{i}")
        assert stack.submit(rd).accepted                 # a valid fresh SCHR
        nonce = auth.issue_challenge(rd.device_id)
        proof = rd.device.puf_proof(rd.cert_pem, nonce)
        t0 = time.perf_counter()                         # cert + PUF proof + JWT
        token = auth.authenticate_device(rd.device_id, rd.cert_pem, nonce, proof)
        samples.append((time.perf_counter() - t0) * 1000)
        assert token is not None and token.trust_level == "hardware"
    return round(float(np.median(samples)), 3)


# --------------------------------------------------------------------------- #
# 4. End-to-end attack detection  (signal -> feature -> classify -> alert)
# --------------------------------------------------------------------------- #
def bench_e2e_detection(engine) -> float:
    from core.ai_defense.attack_classifier import AttackClassifier
    from core.ai_defense.alerter import SecurityAlerter
    classifier = AttackClassifier(inference_engine=engine, confidence_threshold=0.5)
    alerter = SecurityAlerter()
    rng = np.random.default_rng(2026)

    # warm-up inference path
    classifier.classify(batch_power_features(gen_spa(1, _TRACE_LEN, rng), active_feature_version())[0])

    best = []
    for _ in range(5):
        t0 = time.perf_counter()
        raw = gen_spa(1, _TRACE_LEN, rng)              # attack signal arrives
        feats = batch_power_features(raw, active_feature_version())[0]   # feature extraction
        result = classifier.classify(feats)            # AI detection
        alert = alerter.create_alert("bench_e2e", {
            "class_name": result.attack_type.name,
            "risk_level": result.risk_level,
            "confidence": result.confidence})
        alerter.send_alert(alert, ["websocket"])       # alert generated + sent
        best.append(time.perf_counter() - t0)
    return round(float(np.median(best)), 4)


# --------------------------------------------------------------------------- #
# 5. Max concurrent devices  (concurrent enroll + authenticate)
# --------------------------------------------------------------------------- #
def bench_concurrent(identity, target: int = 120) -> int:
    from tests.r2_support import gateway_stack
    stack = gateway_stack()
    auth = stack.auth

    def _session(i: int) -> bool:
        try:
            rd = stack.provision(f"bench_conc_{i}")
            nonce = auth.issue_challenge(rd.device_id)
            token = auth.authenticate_device(
                rd.device_id, rd.cert_pem, nonce, rd.device.puf_proof(rd.cert_pem, nonce))
            return token is not None
        except Exception:  # noqa: BLE001
            return False

    ok = 0
    with ThreadPoolExecutor(max_workers=32) as pool:
        futs = [pool.submit(_session, i) for i in range(target)]
        for f in as_completed(futs):
            ok += int(f.result())
    return ok


# --------------------------------------------------------------------------- #
# 6. MQTT throughput  (live broker over mTLS, in-process fallback)
# --------------------------------------------------------------------------- #
def bench_mqtt(n: int = 3000) -> tuple[float, str]:
    """Benchmark the MQTT path, preferring a real verified mTLS connection.

    The fallback NAMES its reason (D4). It previously swallowed the exception
    whole, so a TLS verification failure and "no broker running" were
    indistinguishable in the results -- and a benchmark that silently stops
    measuring the thing it claims to measure is worse than one that fails.
    """
    try:
        return _mqtt_live(n), "mqtt_mtls"
    except Exception as exc:  # noqa: BLE001
        reason = f"{type(exc).__name__}: {exc}"
        print(f"[bench_mqtt] live mTLS unavailable, falling back in-process "
              f"({reason})", file=sys.stderr)
        return _mqtt_in_process(n), f"in_process_fallback[{type(exc).__name__}]"


def _mqtt_live(n: int) -> float:
    import paho.mqtt.client as mqtt
    try:
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="bench-pub")
    except (AttributeError, TypeError):
        c = mqtt.Client(client_id="bench-pub")
    c.tls_set(ca_certs=str(CERTS / "ca-chain.crt"),
              certfile=str(CERTS / "device_001.crt"),
              keyfile=str(CERTS / "device_001.key"),
              tls_version=ssl.PROTOCOL_TLS_CLIENT)
    # NO tls_insecure_set() here. It used to sit on this line and undo the
    # hostname verification the four lines above configure -- which made this
    # "mTLS benchmark" measure an unverified connection. The gateway leaf now
    # carries DNS:localhost in its SAN (deployment/scripts/gen_pki.sh), so
    # verification simply succeeds.
    c.connect("localhost", 8883, keepalive=30)
    c.loop_start()
    topic = "ztiot/bench/throughput"
    payload = json.dumps({"v": 1, "t": "x" * 32})
    t0 = time.perf_counter()
    for _ in range(n):
        c.publish(topic, payload, qos=0)
    c.loop_stop()
    elapsed = time.perf_counter() - t0
    c.disconnect()
    return round(n / elapsed, 1)


def _mqtt_in_process(n: int) -> float:
    """Pipeline throughput stand-in: serialize + enqueue n messages."""
    q: list = []
    payload = {"v": 1, "t": "x" * 32}
    t0 = time.perf_counter()
    for i in range(n):
        q.append(json.dumps({**payload, "i": i}))
    elapsed = time.perf_counter() - t0
    return round(n / elapsed, 1)


# --------------------------------------------------------------------------- #
# Driver
# --------------------------------------------------------------------------- #
def run() -> dict:
    from gateway.api.dependencies import get_identity_manager
    from core.ai_defense.inference_engine import InferenceEngine

    print("[bench] system startup ...")
    startup_s = bench_startup()

    identity = get_identity_manager()
    engine = InferenceEngine(confidence_threshold=0.5)
    engine.load_model()

    print("[bench] enrollment ...")
    enrollment_s = bench_enrollment(identity)
    print("[bench] authentication ...")
    auth_ms = bench_auth(identity)
    print("[bench] e2e detection ...")
    e2e_detection_s = bench_e2e_detection(engine)
    print("[bench] concurrent devices ...")
    max_concurrent = bench_concurrent(identity)
    print("[bench] mqtt throughput ...")
    mqtt_msgs_sec, mqtt_transport = bench_mqtt()

    return {
        "startup_s": startup_s,
        "enrollment_s": enrollment_s,
        "auth_ms": auth_ms,
        "e2e_detection_s": e2e_detection_s,
        "max_concurrent": max_concurrent,
        "mqtt_msgs_sec": mqtt_msgs_sec,
        "mqtt_transport": mqtt_transport,
        "targets": {
            "startup_s": "< 30", "enrollment_s": "< 5", "auth_ms": "< 500",
            "e2e_detection_s": "< 1", "max_concurrent": ">= 100",
            "mqtt_msgs_sec": ">= 1000",
        },
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="ZTIoT performance benchmark suite")
    ap.add_argument("--json-output", default="benchmark_results.json")
    args = ap.parse_args()

    results = run()
    Path(args.json_output).write_text(json.dumps(results, indent=2),
                                      encoding="utf-8")
    print(json.dumps(results, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
