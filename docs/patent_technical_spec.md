# Patent Technical Specification — Hardware Zero-Trust IoT with Side-Channel AI Defense

**Document type:** Technical disclosure / reduction-to-practice evidence
**System version:** 1.0.0 (Phases 0–12 complete, 248 tests passing)
**Date:** 2026-06-20

> **Scope & honesty statement.** This document supports a patent disclosure with technical evidence from a **working reduction to practice** (host-based simulation). The cryptographic stack, the trained CNN-LSTM model, the gateway, and the live data/transport services are real and exercised by automated tests. Side-channel traces are **physics-based synthetic** signals and the device is **host-compiled firmware** (no flashed silicon / physical leakage capture). Claims and evidence are scoped accordingly; the planned silicon + real-SCA-dataset validation is listed as future corroboration (see `docs/security_audit_report.md` §7). Synthetic vs. measured data is labelled throughout, per the project's research-integrity bar.

---

## 1. Field & Summary

The invention concerns securing resource-constrained IoT devices against **side-channel attacks** by integrating a **machine-learning side-channel detector** directly into a **zero-trust authentication and micro-segmentation fabric**, forming a **closed detect→decide→respond loop** in which the AI verdict mutates the device's live trust state and triggers **sub-100 ms hardware-rooted countermeasures** (session-key rotation, power masking, EM shielding, HSM key-wipe, network isolation).

Conventional systems treat (a) side-channel resistance (masking/hiding in silicon) and (b) network zero-trust as **separate** concerns. This work **fuses** them: hardware-rooted identity (HSM + PUF) seeds an initial trust level, and a real-time AI detector continuously re-scores that trust from physical-layer leakage, driving automated, policy-bound response.

---

## 2. Novelty Claims (with technical evidence)

### Claim 1 — Closed-loop coupling of an AI side-channel detector to a zero-trust trust state
A method whereby a CNN-LSTM classifier's per-window verdict on physical-layer (power/EM/timing) leakage is bound to a device's zero-trust session and **directly actuates** authentication revocation, micro-segmentation, and key lifecycle operations.
- **Evidence:** `core/ai_defense/response_engine.py::handle_attack` maps each attack class to countermeasures and invokes `MicroSegmentation.isolate_device`, `AuthEngine.revoke`, and `KeyManager.wipe_device_keys`. End-to-end demonstration: `tests/integration/test_e2e.py` scenarios 2 (SPA→key-rotation) and 3 (COMBINED→isolation+HSM-wipe).

### Claim 2 — PUF-seeded, AI-adjusted continuous trust scoring
Device trust is initialised from a **hardware PUF + challenge-response** at authentication (hardware vs. software trust) and **continuously re-verified**, with the AI detector able to downgrade trust mid-session.
- **Evidence:** `auth_engine.py` (`_verify_puf` → `trust_level` claim in RS256 JWT; `enforce_continuous_verification`); `puf_engine.py`.

### Claim 3 — Hybrid 80-dimensional leakage feature front-end for sequence modelling
A compact **64 FFT + 8 DWT(db4) + 8 statistical-moment** feature vector per trace, tiled into a (100×80) sequence window feeding a CNN-LSTM — capturing spectral, multi-resolution, and distributional leakage signatures in a single edge-deployable representation.
- **Evidence:** `core/sidechannel/feature_extractor.py`, `models/training_data/generate_dataset.py::batch_power_features`; layout recorded in `models/trained/model_metadata.json` (`"80-dim power features (64 FFT + 8 DWT + 8 stats)"`).

### Claim 4 — Sub-100 ms hardware-rooted countermeasure dispatch with severity-tiered SLA
Automated response within tiered latency budgets (CRITICAL ≤100 ms, HIGH ≤200 ms), including an **emergency HSM key-wipe** that destroys device identity + session keys on a critical verdict.
- **Evidence:** `response_engine.py` + `sla_monitor.py`; measured response 0.3–4 ms (≪ budget). `KeyManager.wipe_device_keys` verified to remove keys from the HSM metadata store (E2E scenario 3).

### Claim 5 — Edge-deployable real-time inference within an IoT latency budget
TFLite (float16) inference with pre-allocated tensors and warm-up achieving end-to-end **attack-signal→alert in ≈5 ms**, enabling co-located gateway deployment.
- **Evidence:** `inference_engine.py`; `benchmark_results.json` (`e2e_detection_s ≈ 0.005`); HIL detection latency 4.4 ms.

---

## 3. Prior-Art Differentiation

| Prior art class | Typical approach | This invention's differentiation |
|---|---|---|
| Masking / hiding countermeasures (silicon) | Static, always-on, area/power cost; no detection | **Detection-driven, on-demand** countermeasures gated by an AI verdict; combines with network response |
| ML-based side-channel **attacks** (e.g., DL profiling, ASCAD) | Use DL to *break* crypto | Uses DL to **defend** — classify the *presence* of an attack and respond |
| Network zero-trust / micro-segmentation | Identity + policy at network layer; blind to physical leakage | Adds a **physical-layer trust signal**; AI verdict mutates the zero-trust state |
| IoT IDS / anomaly detection | Network/host telemetry | Operates on **side-channel physical traces**; closes loop to HSM key lifecycle |
| HSM/PUF identity systems | Static identity attestation | Identity **continuously re-scored** by physical-leakage AI; emergency key-wipe on critical verdict |

The combination — *PUF-seeded trust + AI side-channel scoring + policy-bound, HSM-rooted sub-100 ms response on one fabric* — is not taught by any single prior-art class.

---

## 4. Implementation Claims (system as built)

1. **Identity & key management:** software PKCS#11 HSM bridge with AES-256-GCM / RSA-4096 / EC-P256 minimums, rotation scheduler, and emergency wipe (`core/hsm`).
2. **Zero-trust auth:** X.509 chain (root→intermediate→device) + PUF + challenge-response → RS256 JWT (15-min TTL, `jti` revocation), rate-limited (3/5 min) (`core/zerotrust/auth_engine.py`, `identity_manager.py`).
3. **Policy + segmentation:** deny-biased YAML policy engine (MQTT-wildcard `verb:topic`), default-deny micro-segmentation with quarantine + iptables rule emission (`policy_engine.py`, `micro_seg.py`).
4. **Detection:** CNN-LSTM, 8 classes, input (100×80), TFLite edge backend with H5 fallback (`ai_defense/inference_engine.py`, `attack_classifier.py`).
5. **Response:** class→countermeasure map with severity-tiered SLA monitoring and alerting over pluggable channels (`response_engine.py`, `sla_monitor.py`, `alerter.py`).
6. **Gateway/transport:** FastAPI (TLS 1.3, mTLS, RS256 middleware, rate-limit, admin-scope authorization), MQTT broker (TLS 1.3 + per-device ACL), PostgreSQL/InfluxDB/Redis (`gateway/`).
7. **Device firmware:** secure-boot measurement + HSM self-test + NIST-KAT-validated crypto (`firmware/`, host-compiled).

---

## 5. Performance Benchmarks as Evidence

Measured on the reduction-to-practice (host simulation); see `benchmark_results.json`, `hw_sim/hil_test_results.json`, `models/trained/model_metadata.json`.

| Metric | Measured | Budget | Source |
|---|---|---|---|
| Model test accuracy | 0.9981 | — | model_metadata.json |
| Model macro-F1 | 0.9981 | — | model_metadata.json |
| System startup | 3.8 s | < 30 s | benchmark |
| Device enrollment | 0.005 s | < 5 s | benchmark |
| Authentication latency | 37 ms | < 500 ms | benchmark |
| End-to-end detection (signal→alert) | 0.005 s | < 1 s | benchmark |
| Concurrent devices | 120 | ≥ 100 | benchmark |
| MQTT throughput (live mTLS broker) | 18,312 msg/s | ≥ 1000 | benchmark |
| Critical-path response (isolate/wipe) | 0.3–4 ms | ≤ 100 ms | E2E scenarios |
| HIL mutual-auth latency (3 sim devices) | 57.8 ms avg | — | hil_test_results.json |
| HIL SPA detection latency / confidence | 4.4 ms / 1.00 | — | hil_test_results.json |

**Per-class detection (synthetic eval):** SPA, DPA, EM, FAULT, COMBINED ≈100% single-trace; TIMING ≈30% and CACHE ≈15% per single trace (detected reliably over a multi-trace burst). The timing/cache limitation is disclosed, not concealed, and is the subject of the planned dedicated timing-domain feature head.

---

## 6. System Diagrams

### 6.1 Closed detect→decide→respond loop
```
 physical leakage        80-dim features         CNN-LSTM            class+conf
 (power/EM/timing) ─────► (64 FFT+8 DWT+8 stat) ─► InferenceEngine ─► AttackClassifier
                                                                          │
                                                       severity + recommended action
                                                                          ▼
   HSM/key lifecycle  ◄───  ResponseEngine  ◄──────────────  zero-trust decision
   (rotate / wipe)          ├─ MicroSegmentation.isolate (quarantine)
   network isolation  ◄─────┤─ AuthEngine.revoke (session)
   masking / shielding ◄────┘─ Alerter (operator)         [SLA: CRIT ≤100ms]
```

### 6.2 Trust-state lifecycle
```
 enroll ─► X.509 cert ─► authenticate (cert + PUF + challenge)
                               │
                    trust = hardware | software | unknown   (PUF decides)
                               │
            ┌──────────────────┼───────────────────────────┐
            ▼                  ▼                            ▼
   continuous re-verify   AI verdict = attack         token expiry/revoke
   (every 5 min)          → downgrade + respond        → session dropped
            │                  │                            │
            └────────► quarantine segment / key-wipe ◄──────┘
```

### 6.3 Layered architecture (defense-in-depth)
```
 L5  Operator / SIEM        alerts, dashboard, audit trail
 L4  Gateway control plane  TLS1.3 mTLS · RS256 · rate-limit · admin authz
 L3  Zero-trust fabric      policy (deny-biased) · micro-segmentation
 L2  AI defense             CNN-LSTM detect → countermeasure dispatch
 L1  Hardware root          HSM (keys) · PUF (identity) · secure boot
```

---

## 7. Claims-to-Evidence Index

| # | Claim | Primary code | Test/measurement |
|---|---|---|---|
| 1 | Closed-loop AI↔zero-trust | `response_engine.py`, `micro_seg.py` | E2E scenarios 2–3; pen-test Group 3 fault |
| 2 | PUF-seeded continuous trust | `auth_engine.py`, `puf_engine.py` | unit `test_hsm.py`, `test_zerotrust.py` |
| 3 | 80-dim hybrid features | `feature_extractor.py`, `generate_dataset.py` | `test_sidechannel.py`; metadata |
| 4 | <100 ms HSM-rooted response | `response_engine.py`, `key_manager.py` | E2E scenario 3; benchmark |
| 5 | Real-time edge inference | `inference_engine.py` | benchmark `e2e_detection_s`; HIL |

---

*Prepared as Phase 12 patent technical documentation. Companion: `docs/security_audit_report.md`, `README.md`. All performance figures are reproducible via `python tests/integration/benchmark.py` and `python hw_sim/hil_runner.py`.*
