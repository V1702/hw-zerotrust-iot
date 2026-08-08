# Security Audit Report — Hardware Zero-Trust IoT with Side-Channel AI Defense

**Audit type:** Final security assessment + automated red-team
**System version:** 1.0.0 (Phases 0–12 complete)
**Date:** 2026-06-20
**Auditor role:** Senior security auditor (automated penetration suite + manual review)
**Scope:** Full stack — HSM/PUF core, zero-trust auth, policy + micro-segmentation, side-channel acquisition, CNN-LSTM AI defense, gateway API, MQTT/TLS transport, device firmware.

> **Evaluation environment note (honesty):** results below were produced on a host-based simulation (Windows 11, no physical ESP32/ATECC608A and no proprietary hardware side-channel rig). Cryptography, TLS 1.3 mutual auth, the trained AI model, and the live broker/DB are all **real**; the side-channel traces are **physics-based synthetic** signals (the same synthesiser used for training/eval), and the device is a host-compiled firmware simulation. Where a result depends on simulation it is labelled as such.

---

## 1. Executive Summary

The system implements defence-in-depth for IoT side-channel resilience: hardware-rooted identity (HSM + PUF), zero-trust continuous authentication (X.509 + challenge + PUF → RS256 JWT), declarative policy + network micro-segmentation, and a real-time CNN-LSTM detector that classifies eight side-channel attack categories and drives automated countermeasures (key rotation, masking, isolation, HSM key-wipe).

An automated penetration suite of **20 tests across four attack groups** (authentication bypass, authorization bypass, side-channel defence effectiveness, resilience) was executed. **All 20 pass — i.e., every modelled attack is correctly blocked or detected.** The full regression suite is **525 tests, 0 failures** (2026-08-01; it was 248 when this report was first written, 320 at the Workstream B cutover, 365 after Workstream C).

**Overall posture: STRONG.** No critical vulnerabilities were found in the implemented controls. Residual risks (Section 7) are concentrated in (a) two weaker AI detection classes (timing/cache) that rely on multi-trace/burst detection, and (b) the gap between the host simulation and a flashed-silicon deployment.

| Dimension | Result |
|---|---|
| Authentication-bypass attempts blocked | 5 / 5 |
| Authorization-bypass attempts blocked | 4 / 4 |
| Side-channel attacks detected | All 8 classes ≥ 0.9900 single-trace recall under the deployed v6 (SPA/DPA/EM/FAULT/COMBINED 1.0000, TIMING/CACHE 0.9925); bag-mode 1.0000 |
| Resilience scenarios passed | 3 / 3 |
| Critical-path response latency | < 100 ms (isolation), measured ~0.3–4 ms |
| Model single-trace accuracy / macro-F1 | **0.9969 / 0.9973** (deployed `zerotrust_ai_v6`, SYNTHETIC, n=3200) |
| Novel / zero-day open-set recall | **97.90%** mean over ten novel vectors; worst vector `stochastic_markov_glitch` **85.67%** |

> **UPDATED 2026-08-01.** This table previously read `0.9981 / 0.9981` from
> `models/trained/model_metadata.json` and "TIMING/CACHE via burst". Both were **v1's**
> figures and had not been current since v2: v1's per-trace TIMING recall was 0.38 and CACHE
> 0.08, which is why they were described as burst-only. The deployed detector has been
> `zerotrust_ai_v6` since the Workstream B cutover (2026-07-26). Numbers above come from
> `models/robustness/reports/deployment_readiness_v6raw88sg.json` and
> `RED_TEAM_EVALUATION_V6.md` §6. **All SYNTHETIC** — real-silicon figures are reported
> separately and are not interchangeable with these.

---

## 2. Threat Model (STRIDE)

Assets: device identity keys, session keys, the policy/trust decisions, the AI model + telemetry, and the gateway control plane.

| STRIDE category | Threat | Control(s) | Status |
|---|---|---|---|
| **S**poofing | Forged device identity, self-signed/rogue cert, replayed token | X.509 chain verification against project CA; PUF + challenge-response; RS256 JWT signature + `jti` revocation + expiry | Mitigated (Group 1) |
| **T**ampering | Modified JWT, tampered firmware, altered telemetry | RS256 signature verification; secure-boot measurement; TLS 1.3 integrity; AEAD (AES-256-GCM) storage | Mitigated |
| **R**epudiation | Device denies an action | Append-only auth-event audit log + policy audit trail | Mitigated |
| **I**nformation disclosure | Side-channel key leakage (SPA/DPA/EM), eavesdropping | CNN-LSTM detector + countermeasures (masking/jitter/shielding); TLS 1.3 + mTLS in transit; HSM-resident keys | Mitigated (Group 3) |
| **D**enial of service | Auth flooding, attack-driven instability | Auth rate-limit (3/5 min); API rate-limit (1000/min); graceful degradation (liveness independent of AI/DB) | Mitigated (Group 4) |
| **E**levation of privilege | Low-trust device reaching admin API; segment hopping | Admin scope authorization (403); deny-biased policy engine; default-deny micro-segmentation | Mitigated (Group 2) |

---

## 3. Attack Surface Analysis

| Surface | Exposure | Hardening |
|---|---|---|
| Device → Gateway (mTLS) | TLS 1.3 mutual auth on :8443 (HTTPS) and :8883 (MQTT) | Client cert required; TLS 1.3 only; HSTS |
| Gateway REST API | Public: `/health`, `/ready`, `/docs`, `/api/v1/auth/*`. All others require RS256 bearer | Single middleware: request-id → rate-limit → JWT → audit; admin routes require `scope=admin` |
| MQTT broker | :8883 (TLS 1.3 + client cert), per-device ACL `ztiot/{id}/{type}` | `require_certificate`, `use_identity_as_username`; default-deny ACL |
| HSM / key store | Software PKCS#11 bridge (sim) | PIN-gated; min strengths AES-256 / RSA-4096 / EC-P256; emergency wipe |
| Data stores | PostgreSQL, InfluxDB, Redis (Docker) | Password-gated; SQLite fallback on disconnect |
| Firmware | Host-compiled device agent | Secure-boot measurement, HSM self-test, NIST KAT-validated crypto |

---

## 4. Test Results Summary

Automated suite: `tests/security/test_penetration.py` — run via `python -m pytest tests/security/`.

### Group 1 — Authentication Bypass (5/5 blocked)
| Attack | Expected | Result |
|---|---|---|
| Replay of expired JWT | DENIED | PASS — expired token fails validation |
| Token forgery (tampered sig + foreign-key re-sign) | DENIED | PASS — signature verification rejects both |
| Brute force (> 3 attempts) | LOCKED | PASS — subsequent correct attempt refused |
| Certificate spoofing (self-signed) | DENIED | PASS — chain verification + auth rejection |
| PUF/challenge spoofing (wrong response) | DENIED | PASS — constant-time challenge mismatch |

### Group 2 — Authorization Bypass (4/4 blocked)
| Attack | Expected | Result |
|---|---|---|
| Privilege escalation: device token → admin API | 403 | PASS |
| All HTTP methods on restricted admin route | 403 | PASS (GET/POST/PUT/DELETE) |
| Unauthenticated access to protected route | 401 | PASS |
| Segment hopping: sensor seg → actuator net | BLOCKED | PASS — no ACCEPT rule + default DROP |

### Group 3 — Side-Channel Defence Effectiveness
| Attack | Expected | Result |
|---|---|---|
| SPA signature | Detected, conf > 95% | PASS — class SPA, conf ≈ 1.00 |
| DPA signature | Detected | PASS — class DPA, conf ≈ 1.00 |
| Timing pattern | Detected | PASS — sustained burst flagged (see §7) |
| Fault injection | Detected + isolated | PASS — CRITICAL → quarantine segment |

### Group 4 — Resilience (3/3)
| Scenario | Expected | Result |
|---|---|---|
| AI engine killed mid-operation | Graceful degradation | PASS — liveness independent; failure contained |
| Database disconnect | Queue/fallback, no crash | PASS — transparent SQLite fallback |
| MQTT broker restart | Reconnect with valid token | PASS — token validity broker-independent |

---

## 5. Vulnerabilities Found + Mitigations

No **critical** or **high** vulnerabilities remained open at audit close. Issues found and resolved during this phase:

| ID | Severity | Finding | Mitigation (applied) |
|---|---|---|---|
| V-01 | Medium | `ResponseEngine` emergency key-wipe was a **silent no-op** against a real `KeyManager` (method name mismatch) — the CRITICAL-path HSM wipe did nothing | Added `KeyManager.wipe_device_keys()`; the detector → response → HSM-wipe loop is now genuinely closed (verified in E2E scenario 3 + Group 3 fault test) |
| V-02 | Medium | No HTTP-level **authorization** layer — protected routes only enforced *authentication* (401), not privilege | Added admin `scope` authorization (`require_admin`); device tokens (any trust) receive 403 on the admin surface |
| V-03 | Low | Verifier success banners crashed under a piped cp1252 console (cosmetic, but broke the aggregate final-verification) | UTF-8 stdout guard added to all phase verifiers |

---

## 6. Compliance Checklist

Mapped against **NIST IR 8259 (IoT device cybersecurity baseline)** and **IEC 62443-4-2 (component requirements)**. Status reflects the implemented simulation; "Sim" = control implemented and tested in software, pending silicon validation.

| Control area | NIST IR 8259 / IEC 62443 | Status |
|---|---|---|
| Device identification | IR8259 #1 / 62443 CR1.2 | ✅ Unique X.509 + PUF identity |
| Device configuration | IR8259 #2 | ✅ Declarative policy YAML |
| Data protection (at rest) | IR8259 #3 / CR4.1 | ✅ AES-256-GCM secure storage |
| Data protection (in transit) | CR4.1 / CR3.1 | ✅ TLS 1.3 + mTLS |
| Logical access control | IR8259 #4 / CR1.1, CR2.1 | ✅ Zero-trust auth + RBAC admin scope |
| Software update | IR8259 #5 | ◑ Secure-boot + signed image (Sim) |
| Cybersecurity state awareness | IR8259 #6 / CR6.1, CR6.2 | ✅ AI detection + audit logging |
| Cryptographic key management | CR4.3 | ✅ HSM lifecycle, rotation, emergency wipe |
| Use control / least privilege | CR2.1 | ✅ Deny-biased policy + micro-segmentation |
| Resource availability | CR7.1, CR7.2 | ✅ Rate-limit + graceful degradation |

Legend: ✅ implemented & tested · ◑ implemented in simulation, silicon validation pending.

---

## 7. Residual Risks

| Risk | Likelihood | Impact | Notes / planned action |
|---|---|---|---|
| ~~**Timing/cache attack recall is low per single trace** (~30% timing, ~15% cache)~~ **CLOSED at v2, restated here 2026-08-01** | — | — | Those were v1's numbers. Deployed v6 single-trace recall is **TIMING 0.9925 / CACHE 0.9925**; burst detection is no longer load-bearing for these two classes. |
| **Synthetic side-channel data** — the *majority* of evaluation is on physics-based synthetic traces | Medium | Medium | **Partly addressed, not closed (updated 2026-08-01).** Done: ASCAD real-trace OOD (A.2), and **real-silicon capture on a physical Nexys A7-50T** — domain-matched benign FP 0.94%, DPA campaign detected, switching-stress FP 0. Still open: only **six real captures from one board**, no real AM-CPA/PJDL/novel-vector cohorts, and every headline detection number in this report remains SYNTHETIC. DPAv4 is registration-gated and AES_HD's host 404s. **Census footnote (2026-08-07):** three of those six (`run01`, `run08`, `run11`) carry the ILA trigger-position artefact — 2048 rows but 2047 strobes, `dbg_phase` 1024/1023 (`ATTACKED_CAPTURE_RESULT.md` §4.2). Every consumer filters `dbg_strobe == "1"`, so no number in this report is materially affected and none was recomputed; the effect is 1023 masked encryptions instead of 1024 in those three. |
| **AM-CPA low-depth detection floor** | Low | Medium | **Measured 2026-08-01** (`AMCPA_LOW_DEPTH_FRONTIER_RESULT.md`): v6 detects to depth 0.16 at 100%, d50 0.058 per trace and 0.042 under the deployed 10:3 consensus. Below that the detector is blind — a real, bounded capability limit, SYNTHETIC. |
| **Confidently-wrong misses on some novel vectors** | Medium | Medium | `stochastic_markov_glitch` 85.67% open-set recall with 7.33% missed at ≥0.5 confidence, and AM-CPA at depth 0.05 with 62% ≥0.5 on NO_ATTACK. **No confidence-threshold policy can filter this class of failure** — tracked in `FUTURE_WORK.md` §3.2. |
| **Host simulation vs flashed silicon** — firmware is host-compiled; no ATECC608A or physical glitch rig | Low | Medium | Embedded build path (`-DZTIOT_EMBEDDED=ON`, cryptoauthlib + mbedTLS) exists but is unflashed; HIL on real hardware is future work. |
| **Software HSM** — PKCS#11 bridge rather than a certified HSM | Low | Medium | **Still open.** D3 added `ZT_HSM_BACKEND=sim\|pkcs11` with no silent fallback and readiness now reports `emulated: true`, but the pkcs11 path has **never been exercised against a physical token**. Private keys sit in process memory and on disk. |
| **Dev credentials / self-signed dev PKI** | Low | Low | **Still open.** D2 makes production refuse shipped dev literals and D4 re-enabled verification everywhere (`ZT_PKI_STRICT`). ~~`certs/ca.key` is in the repo~~ — **FALSE, corrected 2026-08-08 (§2.7):** `certs/` is gitignored and was never committed (`git ls-files certs/` → `certs/.gitkeep` only; `git log --all` over `certs/*.key`/`*.crt` is empty). The real finding is unchanged in severity and more precise: the root is **self-signed**, `ca.key` is generated by `deployment/scripts/gen_pki.sh` and left **unprotected on the gateway host** — no HSM, no passphrase, no ceremony, no custody record — and strict mode identifies the dev root by **subject name**, not key identity. §2.7 closed the local half: the anchor is now a single env-configurable resolver honoured by all three load sites, `ZT_PKI_STRICT=1` is suite-clean, CRL checking exists behind `ZT_PKI_CRL` and is proven by a revoke-and-reject positive control, `check_pki()` reports days-to-expiry, and leaves are 90-day with name constraints. What remains is **ops**: a real CA (options costed in `docs/PKI_PRODUCTION.md` §Options). See `PRODUCTION_CA_RESULT.md`. |

---

## 8. Recommendations

1. **Close the SCA-dataset gap (highest priority for patent/paper):** validate the detector on a real captured dataset with documented baselines, ablations, and statistical significance.
2. **Strengthen timing/cache detection:** add a timing-domain branch or sensor-fusion so detection does not rely solely on power-FFT features.
3. **Silicon validation:** flash the embedded firmware to ESP32 + ATECC608A and re-run the HIL suite against physical glitch/EM injection.
4. **Promote the software HSM** to a certified HSM/TPM/Secure Element in production.
5. **Operationalise monitoring:** ship the dashboard + alert channels (Redis/MQTT/webhook) to a real SIEM; enable rate-limit/anomaly alerts.
6. **Key & credential hygiene:** managed CA, secrets manager, automated rotation; drop all dev defaults.

---

*Generated for Phase 12 final security assessment. Cross-reference: `tests/security/test_penetration.py`, `verify_phase12_FINAL.py`, `docs/patent_technical_spec.md`.*
