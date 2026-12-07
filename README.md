# Hardware Zero-Trust IoT with Side-Channel AI Defense

A full-stack hardware-security platform that combines **zero-trust architecture** for IoT devices (ESP32 + ATECC608A class) with a **CNN-LSTM AI detector** that identifies side-channel attacks (power/timing/EM/fault) and drives a **software verifier loop** (trust-state change, JWT blacklist, nftables isolation, key rotation, CRL revocation; p99 < 100 ms in containers, **SW-MEASURED**, `verify_r1.py`). **Hardware countermeasures are not yet built**: no masking, shielding or key zeroization is driven by a verdict on any device.

> **Status:** Software phases 0–12 complete and self-verified (full suite **525 passing / 0 failed**). The deployed detector is **`zerotrust_ai_v6`** — a 9-class open-set model (8 attack classes + `UNKNOWN`) on an 88-dim feature contract — selected at runtime by `ZT_MODEL_VERSION=v6`, with campaign consensus armed via `ZT_WINDOW_ALERT=10:3`. Synthetic single-trace accuracy **0.9969**, macro-F1 **0.9973**, p99 latency **1.32 ms** (`models/robustness/reports/deployment_readiness_v6raw88sg.json`). Rollback is one line: `ZT_MODEL_VERSION=v1`. VLSI/silicon track V0–V10 complete: the SCA Monitor IP is signed off through a full ASIC flow (OpenLane v1.1.1 + SkyWater SKY130A 130 nm) at **37 / 50 / 100 MHz**, formally proven (5/5 invariants), and validated by **real-silicon TVLA on a physical Xilinx Artix-7 FPGA**. See §7 and `docs/patent_technical_spec.md`.
>
> **Honesty note:** the software layer is a host-based simulation. The cryptography (AES-256-GCM, RSA, EC-P256, RS256 JWT, TLS 1.3 mTLS, X.509 CA), the trained AI model, the FastAPI gateway, and the Dockerised PostgreSQL/InfluxDB/Mosquitto/Redis services are **real**. Software-layer side-channel traces are **physics-based synthetic** signals; the device firmware is **host-compiled and has never been flashed** (no physical ESP32/ATECC608A). The response path is a **software verifier loop, p99 < 100 ms in containers (SW-MEASURED)**. In two of four R1 runs the revoked-path max was above 100 ms (117.9 ms on 66a4bcd, 112.1 ms on b24cf69). **Hardware countermeasures are not yet built.** The **VLSI layer is not synthetic** — it is real RTL signed off through a physical ASIC flow, with TVLA leakage measured on a real Artix-7 FPGA. Synthetic vs. measured vs. formally-proven evidence is labelled throughout. See `docs/security_audit_report.md` §7 for residual risks.

---

## CI rule for every branch (read before pushing)

Every GitHub Actions run follows **`docs/CI.md` "MANDATORY"** (rule 7: Git LFS, fetch only the paths you need with `git lfs pull -I "<path>" -X ""`, never a full pull): run `python scripts/ci/precheck.py` before each push, and every workflow reuses identical green results through the proof steps (tests enforce it). Do not use the old re-run-everything way; it costs about 100 billed minutes per push on a free plan. The agent or contributor also decides, per change, the smallest set of checks it needs and pushes once when the work is ready; long checks (formal, Docker) run only when their inputs change or for a major feature or architecture change (`docs/CI.md` "Run fewer checks").

## 1. Overview & Architecture

```
                         ┌─────────────────────────────────────────────┐
   IoT device SIMULATED  │                 GATEWAY                      │
  (host-built ESP32 fw)   │  FastAPI :8443 (TLS1.3)   MQTT :8883 (mTLS)  │
   ┌──────────────┐      │   │                          │              │
   │ secure boot  │      │   ▼  middleware              ▼              │
   │ HSM/PUF id   │ mTLS │  request-id→ratelimit→JWT→audit             │
   │ device agent │◄────►│   │                                         │
   └──────────────┘      │   ├── auth      (X.509+PUF+challenge→RS256)  │
        │  power/EM      │   ├── devices   (enroll/isolate/restore)     │
        │  traces        │   ├── monitoring(alerts/stats/sla/ws)        │
        ▼                │   ├── dashboard (system_health)              │
   ┌──────────────┐      │   └── admin     (scope-gated 403)            │
   │ side-channel │      │                                             │
   │ acquisition  │──────┼──►  AI DEFENSE                               │
   │ 88-dim feats │      │   InferenceEngine (CNN-LSTM, TFLite)         │
   └──────────────┘      │     → AttackClassifier → ResponseEngine      │
                         │       → {rotate, revoke, isolate, alert}     │
                         │         (software only; mask/shield/wipe     │
                         │          in hardware: NOT BUILT)             │
                         │   Stores: PostgreSQL · InfluxDB · Redis      │
                         └─────────────────────────────────────────────┘
```

**Module map**

| Package | Responsibility |
|---|---|
| `core/hsm` | PKCS#11 HSM abstraction, key lifecycle, PUF engine, secure storage |
| `core/zerotrust` | Device auth (RS256 JWT), policy engine, X.509 identity/CA, micro-segmentation, mTLS config |
| `core/sidechannel` | Power/timing/EM trace acquisition + feature extraction. **88-dim under the deployed v6/v5 contract** (`feature_version=2`: 64 FFT + 8 DWT-db4 + 8 stats + 8 spectral extras); 80-dim for v1/v2. Width is resolved by `core/model_registry.active_feature_version()`, never hardcoded |
| `core/ai_defense` | CNN-LSTM training, real-time inference, attack classification, countermeasures, SLA monitor, alerter |
| `gateway` | FastAPI gateway, MQTT broker config, DB schema/migrations, WebSocket feed, startup/bootstrap |
| `firmware` | ESP32 device agent + secure bootloader (C/CMake), host build for simulation |
| `models` | Dataset generator, training, robustness batteries, trained artifacts `zerotrust_ai_v1..v6.{h5,tflite}` — **v6 is the deployed detector; v1 is the permanent rollback and is never deleted** |
| `hw_sim` | Host device simulation + Hardware-in-the-Loop runner |

### Attack classes detected

Per-class **single-trace recall of the deployed `zerotrust_ai_v6`**, n=400/class, SYNTHETIC
eval (`deployment_readiness_v6raw88sg.json`). Earlier revisions of this table quoted v1's
numbers — TIMING ~30% and CACHE ~15% — which have not been current since v2:

| Class | Description | Recall (v6, single trace, synthetic) |
|---|---|---|
| NO_ATTACK | Benign baseline | 0.9900 |
| SPA | Simple Power Analysis (single-trace) | 1.0000 |
| DPA | Differential Power Analysis (statistical) | 1.0000 |
| TIMING | Timing / nonce-bias | 0.9925 |
| EM | Electromagnetic emanation | 1.0000 |
| FAULT | Voltage/clock/laser glitch injection | 1.0000 (→ isolation) |
| CACHE | Cache-timing | 0.9925 |
| COMBINED | Multi-vector | 1.0000 (→ isolation) |
| **UNKNOWN** | **9th open-set head — novel/zero-day vectors outside the 8 classes** | **97.90% mean open-set recall over ten novel vectors** (`RED_TEAM_EVALUATION_V6.md` §6) |

Bag-mode accuracy (the deployed decision mode, N≥5 traces) is **1.0000**. These are
same-generator synthetic figures and are optimistic relative to silicon; real-silicon
measurements are reported separately in §7 and `vlsi/ENG_NOTES.md`.

---

## 2. Prerequisites & Installation

**Prerequisites**
- Python 3.13 (Windows Store build supported)
- Docker Desktop (virtualization/VT-x enabled) — for PostgreSQL, InfluxDB, Mosquitto, Redis
- OpenSSL (CLI), a C toolchain (GCC/WinLibs) for the firmware host build
- TensorFlow 2.x (installed to `C:\ztf` on Windows to avoid the 260-char path limit; a `.pth` adds it to `sys.path`)

**Install**
```bash
# 1. Python deps
pip install -r requirements.txt

# 2. Local services
cp .env.template .env            # then fill in passwords/tokens (dev defaults provided)
bash config/mosquitto/prepare_certs.sh   # stage broker TLS certs from certs/
# The CRL MUST be staged first: mosquitto.conf sets crlfile, and the broker will NOT start without config/mosquitto/certs/crl.pem (fail closed, by design).
docker compose up -d             # postgres, influxdb, mosquitto, redis

# 3. (optional) apply DB schema to live PostgreSQL
python gateway/db/migrate.py     # psycopg2 runner (SQLite fallback if no PG)

# 4. Sanity check
python -m pytest tests/unit/ -q
```

**Run the gateway**
```bash
# TLS 1.3 is configured by gateway.startup.uvicorn_tls_kwargs()
uvicorn gateway.api.main:app --host 0.0.0.0 --port 8443
# liveness:  curl -k https://localhost:8443/health
```

### 2.1 Bootstrap: what a fresh checkout does NOT have

A clone of this repository **cannot run the live path as-is**, and that is
deliberate — no private key, certificate or capture is ever committed. What the
repo carries instead is the *list*:

```bash
python tools/preflight.py          # names every missing artefact + how to get it
python tools/preflight.py --json   # machine-readable
```

`deployment/live_path_manifest.yaml` is the single source of truth the preflight
reads, so the documentation and the check cannot drift apart. Each entry is
classed **REGENERABLE** (a command in the manifest recreates it) or
**IRREPLACEABLE** (nothing does).

| what a fresh checkout lacks | class | fix |
|---|---|---|
| all PKI material — `certs/` holds only `.gitkeep` | REGENERABLE | `bash deployment/scripts/gen_pki.sh` |
| the triage queue SQLite | REGENERABLE | `python -m gateway.db.migrate` |
| the four deployment values (host registry, not repo state) | REGENERABLE | four `setx` calls **+ a new logon** — `setx` does not reach a running shell |
| the 94 REAL board captures | **IRREPLACEABLE** | nothing. They cost a board campaign; a new one produces *different* captures |
| the Nexys A7-50T on JTAG `210292B578F2A` | **IRREPLACEABLE** | hardware; needed only for live traffic |

To rotate an expiring leaf, use `deployment/scripts/reissue_leaf.sh gateway` —
**not** `gen_pki.sh`, which rebuilds the whole PKI from a new root and
invalidates every enrolled device.

---

## 3. Configuration Reference

| File / var | Purpose |
|---|---|
| `.env` | `DB_PASSWORD`, `INFLUX_TOKEN/PASSWORD`, `REDIS_PASSWORD`, `HSM_PIN`, `JWT_*`, `GATEWAY_HOST/PORT`, `MODEL_CONFIDENCE_THRESHOLD` |
| `docker-compose.yml` | Service topology (postgres:15, influxdb:2.7, eclipse-mosquitto:2.0, redis:7.2) |
| `config/policies/default_policies.yaml` | Zero-trust access policies (`verb:topic` + MQTT wildcards, trust levels, denied actions, rate limits) |
| `config/mosquitto/mosquitto.conf` | Broker (default profile): TLS 1.3 :8883, `require_certificate`, `crlfile /mosquitto/certs/crl.pem` (revocation enforced; no CRL = broker does not start). Per-device ACL is the R1 broker only (`deployment/r1/mosquitto.r1.conf`) |
| `models/trained/model_metadata*.json` | Per-version model architecture, class names, feature layout, metrics. **`model_metadata.json` (no suffix) is v1's**; the deployed model's is `model_metadata_v6.json` |
| `gateway/db/schema.sql` | 5 tables: devices, certificates, auth_events, attack_incidents, policy_violations |
| `config/boards.yaml` | Fleet calibration registry; an unknown `ZT_BOARD_SERIAL` is a readiness failure, never a silent fallback |

**Deployment flags** — the live configuration is resolved by `core/model_registry.py` and
reported in full by `describe()` and by gateway readiness, so a half-applied cutover cannot
look healthy:

| Var | State on this host | Meaning / rollback |
|---|---|---|
| `ZT_MODEL_VERSION` | **`v6` (promoted)** | Which detector serves. **Rollback: `=v1`**, which is also the default when unset |
| `ZT_WINDOW_ALERT` | **`10:3` (promoted)** | Campaign consensus: alert on ≥3 detections in a 10-inference window. Rollback: unset |
| `ZT_RAW_FRONTEND` | **unset, and must stay unset here** | Per-board affine calibration for real silicon. On this synthetic dev box it *inverts* the failure it fixes (benign FP 0.02 → 1.00, measured). Only correct on a host wired to a board, pointing at that board's calibration file |
| `ZT_HSM_BACKEND` / `ZT_PKI_STRICT` / `ZT_ALERT_CHANNELS` / `ZT_BOARD_SERIAL` | unset (default OFF) | Workstream D; queued for a batched deployment, not yet promoted. `ZT_PKI_STRICT` is **suite-clean** as of §2.7 (it used to fail one test) — no longer inadmissible, still unset because there is no real CA to point it at |
| `GATEWAY_CA` / `GATEWAY_CERT` / `GATEWAY_KEY` | unset → `certs/ca-chain.crt`, `certs/gateway.crt`, `certs/gateway.key` | The single trust anchor, honoured by the HTTPS listener, the MQTT broker and `MTLSConfig` alike (§2.7). Pointing at a production bundle is a configuration change, not a code change. `docs/PKI_PRODUCTION.md` |
| `ZT_PKI_CRL` | unset (no revocation checking) | Path to a CRL; arms `ssl.VERIFY_CRL_CHECK_LEAF`. A **path**, not a boolean, so unset is unambiguous. An unloadable CRL raises rather than warns — fail closed |
| `ZT_MODEL_PATH` / `ZT_FEATURE_VERSION` | unset | Test-only escape hatches to pin one axis without the other |

Key crypto/SLA constants: JWT TTL 15 min, RS256; auth rate-limit 3/5 min; API rate-limit 1000/min; response SLA — CRITICAL ≤100 ms, HIGH ≤200 ms, LOW/MEDIUM ≤500 ms.

---

## 4. API Documentation

Base: `https://<host>:8443` — interactive docs at `/docs`. All non-public routes require `Authorization: Bearer <RS256 JWT>`.

| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/health` | public | Liveness (dependency-free) |
| GET | `/ready` | public | Readiness (DB/MQTT/Influx/Redis/HSM/AI) |
| POST | `/api/v1/auth/device` | public | Authenticate (cert + PUF + challenge) → JWT |
| POST | `/api/v1/auth/refresh` | public | Refresh a valid token |
| DELETE | `/api/v1/auth/revoke` | bearer | Revoke current token |
| GET | `/api/v1/auth/verify` | bearer | Validate token, return device id |
| GET | `/api/v1/devices` | bearer | List enrolled devices |
| POST | `/api/v1/devices/enroll` | bearer | Enroll (issues X.509 cert) |
| GET | `/api/v1/devices/{id}` | bearer | Device info + status + segment |
| PUT | `/api/v1/devices/{id}/isolate` | bearer | Quarantine + revoke |
| PUT | `/api/v1/devices/{id}/restore` | bearer | Restore from isolation |
| GET | `/api/v1/devices/{id}/history` | bearer | Attack/lifecycle incidents |
| GET | `/api/v1/monitoring/alerts\|stats\|sla` | bearer | Security telemetry |
| WS | `/api/v1/monitoring/live/{id}?token=` | bearer | Live event stream |
| GET | `/api/v1/dashboard/system_health` | bearer | Operational summary |
| ANY | `/api/v1/admin/audit` | **admin scope** | Audit trail (device tokens → 403) |

**Auth example**
```bash
curl -k -X POST https://localhost:8443/api/v1/auth/device \
  -H 'Content-Type: application/json' \
  -d '{"device_id":"dev_001","cert_pem":"<PEM>","puf_response":"01...01"}'
# → { "access_token": "<JWT>", "trust_level": "hardware", "expires_in": 900 }
```

---

## 5. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `npipe dockerDesktopLinuxEngine not found` | Virtualization/VT-x disabled | Enable VT-x in BIOS, restart Docker Desktop |
| `docker compose` services down at test time | Stack not started | `docker compose up -d`; wait for `postgres` healthcheck |
| `401` on protected route | Missing/invalid/expired bearer | Re-authenticate via `/api/v1/auth/device` |
| `403` on `/api/v1/admin/*` | Device token (no admin scope) | Expected — admin surface is segregated from device tokens |
| Gateway cert validation fails | Cert issued by a different hierarchy, or without a PUF enrolment proof | Enrol the device (`/api/v1/devices/enroll`, admin) and obtain its certificate through the gateway; the gateway never creates a CA (`docs/PKI_PRODUCTION.md`, R2) |
| `TypingOnly`/SQLAlchemy import error | Known Py3.13 Windows-Store bug | Use `gateway/db/migrate.py` (psycopg2 + SQLite fallback) |
| TensorFlow import fails | TF installed at `C:\ztf` | Ensure the `.pth` is present or `sys.path.insert(0, r"C:\ztf")` |
| MQTT TLS handshake `unexpected eof` | Client presented no cert | Broker requires a client cert; supply device cert/key |

---

## 6. Patent Claim Support

This implementation provides reduction-to-practice evidence for the claims detailed in `docs/patent_technical_spec.md`. Summary of supporting artifacts:

| Claim theme | Evidence in this repo |
|---|---|
| Closed-loop side-channel detect→respond on a zero-trust fabric | `core/ai_defense/*` + `core/zerotrust/*`; E2E scenarios 2–3 (`tests/integration/test_e2e.py`) |
| Hardware-rooted identity fused with AI trust scoring | `core/hsm/puf_engine.py` + `auth_engine.py` (PUF → trust level in JWT) |
| Sub-100 ms automated countermeasure incl. HSM key-wipe | `ResponseEngine.handle_attack` + `KeyManager.wipe_device_keys`; measured ~0.3–4 ms |
| Hybrid feature front-end (FFT+DWT+stats) for CNN-LSTM — 80-dim at v1, **88-dim under the deployed v6** | `core/sidechannel/feature_extractor.py`, `models/training_data/generate_dataset.py` |
| **Open-set UNKNOWN routing (v4→v6)** — novel vectors routed to a 9th head instead of forced into a known class | `core/ai_defense/sg_layer.py`, `models/training_v2/trainer.py::graft_aux`; evidence `RED_TEAM_EVALUATION_V6.md`, `AMCPA_LOW_DEPTH_FRONTIER_RESULT.md` |
| Real-time edge inference (TFLite) within latency budget | `core/ai_defense/inference_engine.py`; benchmark `e2e_detection_s ≈ 0.005` |
| **Silicon-ready SCA Monitor IP (Claim 6)** — 3-point frequency-verified ASIC tape-out ladder | SKY130A GDSII at 37/50/100 MHz; `asic/reports/openlane_signoff*.json`; tags `vV10`, `vV10-hf`, `vV10-hf2-100` |
| **Formal security proofs (Claim 7)** — 5 unbounded invariants on the Security SoC | SymbiYosys + ABC-PDR; `vlsi/reports/verify_vphase9_result.json`; tag `vV9` |
| **Real-silicon TVLA (Claim 8)** — on-chip leakage detection + masking suppression | Artix-7 measurement (6-campaign pooled): unprotected \|t\|=8.94 LEAKS, PT-masked \|t\|=2.44 suppressed, reduction **3.67× (≥2×, PASS)**; tags `vV8.4`, `vV8.4-factor3` |

**Software performance evidence (measured, `benchmark_results.json`):** startup 3.8 s · enrollment 0.005 s · auth 37 ms · end-to-end detection 0.005 s · 120 concurrent devices · 18,312 MQTT msg/s (over live mTLS broker). HIL: 3 simulated devices, real TLS 1.3 mutual auth (avg 57.8 ms), SPA detected at conf 1.0 in 4.4 ms.

**Silicon evidence (real, not synthetic):** SCA Monitor IP signed off on SKY130A 130 nm — every tape-out point (37/50/100 MHz) passes Magic DRC=0, KLayout XOR=0, route DRC=0, LVS match-unique, hold positive all corners; 100 MHz closed via broad datapath multicycle-path SDC (die 0.293 mm²). Real-silicon TVLA measured on a physical Artix-7 (ILA-over-JTAG). Full recipe/gotchas in `vlsi/ENG_NOTES.md`.

---

## 7. Verification & Phase Status

Each phase ships a `verify_phaseN.py` self-check; the final aggregate is `verify_phase12_FINAL.py`.

| Phase | Title | Status |
|---|---|---|
| 0 | Environment & HW simulation setup | ✅ v0 |
| 1 | Project foundation | ✅ v1 |
| 2 | HSM + PUF core | ✅ v2 |
| 3 | Zero-trust auth (X.509, RS256, mTLS) | ✅ v3 |
| 4 | Policy engine + micro-segmentation | ✅ v4 |
| 5 | Side-channel acquisition + features | ✅ v5 |
| 6 | AI defense model (CNN-LSTM) | ✅ v6 |
| 7 | Real-time inference engine | ✅ v7 |
| 8 | Defense response + countermeasures | ✅ v8 |
| 9 | IoT firmware + device security | ✅ v9 |
| 10 | Gateway API + communication | ✅ v10 |
| 11 | Full system integration + E2E | ✅ v11 |
| 12 | Security audit + documentation | ✅ v12 |

```bash
python verify_phase12_FINAL.py   # aggregate: re-runs all verifiers + security suite
```

### VLSI / silicon track (V0–V10)

RTL → FPGA → real-silicon SCA → formal proofs → ASIC GDSII. Each phase has a `vlsi/reports/verify_vphaseN_result.json` self-check.

| Phase | Title | Status |
|---|---|---|
| V0–V3 | Toolchain, RTL flow, PUF+TRNG, masked AES-256 + SHA-256 cores | ✅ vV0–vV3 |
| V4 | **SCA Monitor (patent core)** — power-proxy sensor + timing counters + WHT feature extractor + AXI4-Lite | ✅ vV4 |
| V5–V7 | Secure-control FSM / Security SoC, FPGA P&R + timing closure | ✅ vV5–vV7 |
| V8 | Power + SCA TVLA from Verilator RTL sim | ✅ vV8 |
| V8.4 | **Real-silicon SCA** (Artix-7, 6-campaign pooled): unprotected \|t\|=8.94 LEAKS, PT-masked \|t\|=2.44 suppressed, reduction 3.67× | ✅ vV8.4 / vV8.4-factor3¹ |
| V9 | **Formal verification** — 5/5 SoC invariants proven unbounded (SymbiYosys + ABC-PDR) | ✅ vV9 |
| V10 | **ASIC RTL-to-GDSII** (OpenLane/SKY130A) — signed off 37 / 50 / 100 MHz | ✅ vV10 · vV10-hf · vV10-hf2-100 |
| V10-TT | Tiny Tapeout submission package (lint clean, sim 11/11) | ✅ vV10-TT |

¹ V8.4 factor-3 (masking-reduction ≥2×) **CLOSED 2026-07-01** at **3.67×** via 6-campaign pooled real-silicon TVLA (12,288 traces; naive pool agrees 3.63×). A single N=512 campaign is under-powered on real silicon (per-campaign \|t_u\| ranged 0.8–7.5); pooling is standard TVLA practice and required no RTL change, so factors 1 & 2 are structurally undisturbed. Tag `vV8.4-factor3`; raw captures `vlsi/reports/factor3_runs/`.

---

## License & Attribution

Research project (VLSI / hardware security). Dev credentials and the dev PKI under `certs/` are **non-production**. See `docs/security_audit_report.md` and `docs/patent_technical_spec.md`.
