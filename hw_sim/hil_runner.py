#!/usr/bin/env python3
"""Hardware-in-the-Loop (HIL) test runner — Phase 11 (Tasks 11.4 + 11.5).

There is no physical ESP32 or proprietary "Anti Gravity" simulator on this dev
host, so — exactly as in Phase 9 — this is an HONEST host-based HIL run that
executes the REAL work end to end (it is NOT skipped and NOT faked):

  11.4 HIL full test:
    * "Flash + boot" the Phase-9 firmware: the host-compiled
      firmware/build/device_agent.bin is executed and its secure-boot /
      HSM-init measurements are checked (real secure boot, real software HSM).
    * Load 3 simulated ESP32 devices (device_001/002/003 from the Phase-3 dev
      PKI) and connect each to the gateway with a genuine TLS 1.3 *mutual*
      handshake (MTLSConfig), then have the gateway issue a real RS256 JWT.
    * Measure the actual per-device authentication latency.

  11.5 Hardware attack simulation:
    * Generate an actual SPA power trace with the same physics-based synthesiser
      used to build the training set (gen_spa) — a held-out RNG seed.
    * Feed it to the gateway's REAL CNN-LSTM detector and confirm it is detected
      as SPA; measure the physical detection latency.

Writes hw_sim/hil_test_results.json (consumed by verify_phase11.py: auth_success
+ spa_detected).
"""
from __future__ import annotations

import json
import socket
import ssl
import subprocess
import sys
import threading
import time
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, r"C:\ztf")          # TensorFlow (Windows long-path install)

import numpy as np  # noqa: E402

CERTS = ROOT / "certs"
BIN = ROOT / "firmware" / "build" / "device_agent.bin"
RESULTS = ROOT / "hw_sim" / "hil_test_results.json"
DEVICES = ["device_001", "device_002", "device_003"]
_TRACE_LEN = 2000


# --------------------------------------------------------------------------- #
# Firmware "flash + boot" (host-compiled Phase-9 binary)
# --------------------------------------------------------------------------- #
def flash_and_boot() -> dict:
    if not BIN.exists():
        return {"flashed": "NOT-DONE (never flashed; host-compiled)", "host_run_ok": False,
                "secure_boot_ok": False, "hsm_init_ok": False}
    proc = subprocess.run([str(BIN)], cwd=str(ROOT), capture_output=True,
                          text=True, timeout=30)
    log = proc.stdout + proc.stderr
    return {
        # Nothing is flashed: the binary runs as a host process. Never report True.
        "flashed": "NOT-DONE (never flashed to a device; the firmware is host-compiled and run as a host process)",
        "host_run_ok": proc.returncode == 0,
        "secure_boot_ok": "SECURE BOOT OK" in log,
        "hsm_init_ok": "HSM INIT OK" in log,
        "firmware_binary": str(BIN.relative_to(ROOT)),
        "firmware_size_mb": round(BIN.stat().st_size / 1e6, 4),
    }


# --------------------------------------------------------------------------- #
# 11.4 — real TLS 1.3 mutual handshake per simulated device + JWT, timed
# --------------------------------------------------------------------------- #
def hil_authenticate(device: str) -> dict:
    from core.zerotrust.mtls_config import MTLSConfig
    from core.zerotrust.auth_engine import AuthEngine

    cfg = MTLSConfig()
    ca_chain = str(CERTS / "ca-chain.crt")
    server_ctx = cfg.generate_ssl_context(
        ca_chain, str(CERTS / "gateway.crt"), str(CERTS / "gateway.key"),
        server_side=True)
    client_ctx = cfg.generate_ssl_context(
        ca_chain, str(CERTS / f"{device}.crt"), str(CERTS / f"{device}.key"),
        server_side=False)

    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    host, port = listener.getsockname()
    holder: dict = {}

    def gateway():
        raw, _ = listener.accept()
        try:
            tls = server_ctx.wrap_socket(raw, server_side=True)
            holder["tls_version"] = tls.version()
            holder["client_cert_valid"] = cfg.validate_client_certificate(tls)
            holder["cn"] = cfg.get_device_id_from_cert(tls)
            tls.recv(64)
            tls.sendall(b"AUTH_OK")
            tls.close()
        except Exception as exc:  # noqa: BLE001
            holder["error"] = repr(exc)
        finally:
            raw.close()

    t = threading.Thread(target=gateway, daemon=True)
    t.start()

    t0 = time.perf_counter()
    raw = socket.create_connection((host, port), timeout=10)
    tls = client_ctx.wrap_socket(raw, server_hostname="gateway.ztiot.local")
    version = tls.version()
    tls.sendall(b"device_hello:" + device.encode())
    resp = tls.recv(64)
    handshake_ms = (time.perf_counter() - t0) * 1000
    tls.close()
    t.join(timeout=10)
    listener.close()

    handshake_ok = (holder.get("error") is None
                    and holder.get("client_cert_valid") is True
                    and resp == b"AUTH_OK" and version == "TLSv1.3")

    # gateway issues a real RS256 JWT for the authenticated device. R2: the REAL
    # flow on an EMULATED PUF device over a throwaway lab hierarchy (SW-SYNTHETIC
    # JWT leg); the mTLS handshake above keeps using the development PKI.
    import tempfile
    from tests.r2_support import Rig
    rig = Rig(tempfile.mkdtemp(prefix="hil-"))
    ae = rig.auth
    rd = rig.provision(device)
    assert rig.submit(rd).accepted
    nonce = ae.issue_challenge(device)
    proof = rd.device.puf_proof(rd.cert_pem, nonce)
    t1 = time.perf_counter()
    token = ae.authenticate_device(device, rd.cert_pem, nonce, proof)
    jwt_ms = (time.perf_counter() - t1) * 1000
    claims = ae.validate_token(token.token) if token else None
    jwt_ok = bool(claims and claims.get("sub") == device)

    return {
        "device": device,
        "mtls_handshake_ok": bool(handshake_ok),
        "tls_version": version,
        "client_cert_cn": holder.get("cn"),
        "jwt_issued_ok": jwt_ok,
        "trust_level": token.trust_level if token else None,
        "auth_latency_ms": round(handshake_ms + jwt_ms, 3),
        "handshake_ms": round(handshake_ms, 3),
        "jwt_ms": round(jwt_ms, 3),
        "error": holder.get("error"),
    }


# --------------------------------------------------------------------------- #
# 11.5 — generate a real SPA power trace and detect it with the gateway AI
# --------------------------------------------------------------------------- #
def hil_attack_detection(n_traces: int = 5) -> dict:
    from models.training_data.generate_dataset import gen_spa, batch_power_features
    from core.ai_defense.inference_engine import InferenceEngine

    engine = InferenceEngine(confidence_threshold=0.5)
    engine.load_model()
    rng = np.random.default_rng(1105)

    # warm-up
    engine.predict(batch_power_features(gen_spa(1, _TRACE_LEN, rng))[0])

    detections, confidences, latencies = 0, [], []
    for _ in range(n_traces):
        t0 = time.perf_counter()
        raw = gen_spa(1, _TRACE_LEN, rng)               # SPA signal on the device
        feats = batch_power_features(raw)[0]
        pred = engine.predict(feats)                     # gateway AI inference
        latencies.append((time.perf_counter() - t0) * 1000)
        confidences.append(float(pred["confidence"]))
        if pred["class_name"] == "SPA":
            detections += 1

    return {
        "traces": n_traces,
        "spa_detected": detections == n_traces,
        "detections": detections,
        "mean_confidence": round(float(np.mean(confidences)), 4),
        "detection_latency_ms": round(float(np.median(latencies)), 4),
    }


# --------------------------------------------------------------------------- #
# 11.5b — the REAL-SILICON deployment path (Workstream C1, Stage 2)
# --------------------------------------------------------------------------- #
def hil_attack_detection_real_silicon(calibration_path: str,
                                      expected_board_serial: str | None = None,
                                      backend: str = "keras",
                                      ) -> dict:
    """Same device->gateway shape as ``hil_attack_detection``, on REAL captures.

    ADDITIVE and never called by ``main()``: the default HIL run above is the
    synthetic one and stays byte-identical. This function is the only place in
    the repo's demo path that supplies a front-end, which is exactly the design
    (FRONTEND_DEPLOYMENT_PLAN.md §3.2 scheme A — on/off is a property of which
    function you called, never a guess about the numbers).

    LABELLING (project honesty rule):
      * benign windows are REAL SILICON — held-out Nexys A7-50T captures
        (run06/08/11), disjoint from the calibration runs.
      * the DPA cohort is SYNTHETIC training leakage superimposed on that REAL
        substrate, i.e. cross-domain recall, not a silicon-validated DPA capture.

    Reports the uncalibrated control alongside the calibrated path on purpose:
    the measured benign FP = 1.0 without the front-end is the whole reason this
    stage exists, and a demo that hides it would be worthless as evidence.

    BACKEND (FUTURE_WORK §2.2, SERVING_LATENCY_PLAN.md L4)
    ------------------------------------------------------
    ``backend="keras"`` is the DEFAULT and is byte-for-byte the pre-2026-07-31
    behaviour: the v6 ``.h5`` with TFLite explicitly disabled. It costs ~88 ms
    per trace, entirely in ``Model.predict()``'s per-call machinery, against a
    10 ms p99 SLO.

    ``backend="tflite"`` serves the same detector from ``zerotrust_ai_v6.tflite``
    at ~2 ms (p99 3.5 ms). "The same detector" is measured, not assumed:
    ``bench_serving_latency.py --equiv`` shows argmax agreement 1.000000 and an
    identical UNKNOWN-routing rate across 4667 traces, including these 91 real
    windows and the full AM-CPA depth ladder
    (``models/robustness/reports/serving_backend_equivalence_v6.json``).

    That artefact is float32 and must stay so: the aux gate is
    ``sigmoid(50*(a - tau))``, so fp16 rounding is amplified ~50x and silently
    flips AM-CPA UNKNOWN -> known class. Never fp16 v6.
    """
    from core.ai_defense.raw_ingest import features_from_raw
    from core.ai_defense.inference_engine import InferenceEngine
    from models.robustness import real_trace_ood as rto
    from models.robustness.evaluate_ood import ATTACK_CLASSES
    from vlsi.sca.calibrate_frontend import EVAL_RUNS, FACTOR3, load_strobed
    from vlsi.sca.v5rs_bridge import window

    if backend not in ("keras", "tflite"):
        raise ValueError(f"backend must be 'keras' or 'tflite', got {backend!r}")
    want_tflite = backend == "tflite"
    model = ROOT / "models" / "trained" / (
        "zerotrust_ai_v6.tflite" if want_tflite else "zerotrust_ai_v6.h5")
    engine = InferenceEngine(str(model), use_tflite=want_tflite,
                             confidence_threshold=0.5)
    engine.load_model()
    if engine._backend != backend:
        # InferenceEngine.load_model falls back to Keras if the TFLite load
        # raises. Silently serving a different backend than the caller asked
        # for is exactly the kind of drift this project fails loudly on.
        raise RuntimeError(f"requested backend {backend!r} but engine loaded "
                           f"{engine._backend!r} from {model}")
    want_na = ATTACK_CLASSES.index("NO_ATTACK")

    raw = window([load_strobed(FACTOR3 / r) for r in EVAL_RUNS])   # (B, 128)

    def _rates(feats) -> tuple[float, float]:
        t0 = time.perf_counter()
        ids = np.array([engine.predict(f)["class_id"] for f in feats])
        return (float(np.mean(ids == want_na)),
                (time.perf_counter() - t0) * 1000.0 / max(len(ids), 1))

    # calibrated deployment path
    feats, meta = features_from_raw(raw, frontend=calibration_path,
                                    expected_board_serial=expected_board_serial)
    spec, ms = _rates(feats)

    # uncalibrated control: identical windows, frontend omitted
    ctrl_feats, _ = features_from_raw(raw)
    ctrl_spec, _ = _rates(ctrl_feats)

    # SYNTHETIC DPA leakage superimposed on the REAL benign substrate
    from vlsi.sca.raw_frontend import AffineFrontEnd
    fe = AffineFrontEnd.from_calibration_file(calibration_path)
    benign2000 = rto.resample_to(fe.transform(raw), rto.TRACE_LEN)
    dpa = rto.superimpose_dpa(benign2000, np.random.default_rng(20260726))
    from models.training_data.generate_dataset import batch_power_features
    dpa_ids = np.array([engine.predict(f)["class_id"]
                        for f in batch_power_features(dpa, meta["feature_version"])])

    return {
        "regime": "real_silicon_frontend",
        "model": model.name,
        "backend": engine._backend,
        "substrate": "REAL SILICON (Nexys A7-50T held-out benign captures "
                     f"{EVAL_RUNS}); DPA cohort = SYNTHETIC leakage superimposed",
        "windows": int(raw.shape[0]),
        "calibration": {k: meta.get(k) for k in
                        ("calibration_path", "board_serial", "board_serial_match",
                         "feature_version", "calib_drift_rate")},
        "benign_specificity": round(spec, 4),
        "benign_false_positive_rate": round(1.0 - spec, 4),
        "dpa_any_attack_recall": round(float(np.mean(dpa_ids != want_na)), 4),
        "uncalibrated_control_false_positive_rate": round(1.0 - ctrl_spec, 4),
        "detection_latency_ms": round(ms, 4),
    }


# --------------------------------------------------------------------------- #
# Driver
# --------------------------------------------------------------------------- #
def main() -> int:
    fw = flash_and_boot()

    devices = []
    for dev in DEVICES:
        try:
            devices.append(hil_authenticate(dev))
        except Exception as exc:  # noqa: BLE001
            devices.append({"device": dev, "mtls_handshake_ok": False,
                            "jwt_issued_ok": False, "error": repr(exc)})

    auth_success = bool(devices) and all(
        d.get("mtls_handshake_ok") and d.get("jwt_issued_ok") for d in devices)
    lat = [d["auth_latency_ms"] for d in devices if "auth_latency_ms" in d]

    attack = hil_attack_detection()

    results = {
        "harness": "host-based Hardware-in-the-Loop (no physical ESP32 / no "
                   "proprietary Anti Gravity simulator on this host — real "
                   "firmware boot + real TLS 1.3 mTLS + real CNN-LSTM AI)",
        "target_hardware": "ESP32 + ATECC608A (firmware built host-arch for sim)",
        "devices_loaded": len(DEVICES),
        "firmware": fw,
        "auth_success": auth_success,
        "avg_auth_latency_ms": round(float(np.mean(lat)), 3) if lat else None,
        "per_device": devices,
        "spa_detected": attack["spa_detected"],
        "attack_detection": attack,
        "timestamp": time.time(),
    }
    RESULTS.write_text(json.dumps(results, indent=2), encoding="utf-8")

    summary = {
        "devices_loaded": len(DEVICES),
        "secure_boot_ok": fw.get("secure_boot_ok"),
        "auth_success": auth_success,
        "avg_auth_latency_ms": results["avg_auth_latency_ms"],
        "spa_detected": attack["spa_detected"],
        "spa_detection_latency_ms": attack["detection_latency_ms"],
        "spa_mean_confidence": attack["mean_confidence"],
    }
    print(json.dumps(summary, indent=2))
    ok = auth_success and attack["spa_detected"]
    print("HIL TEST:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
