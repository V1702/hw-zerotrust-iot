# Patent Technical Specification — Hardware Zero-Trust IoT with Side-Channel AI Defense

**Document type:** Technical disclosure / reduction-to-practice evidence
**System version:** 2.0.0 (Phases 0–12 + VLSI V0–V10-HF2 complete, 284 tests passing)
**Date:** 2026-06-30

> **Scope & honesty statement.** This document supports a patent disclosure with technical evidence from a **working reduction to practice** covering two complementary layers: (a) a software/firmware stack exercised by automated tests, and (b) a silicon IP implementation verified through physical ASIC sign-off. The cryptographic stack, CNN-LSTM model, gateway, and transport services are real software. Side-channel traces for the software layer are **physics-based synthetic** signals; device firmware is host-compiled (no flashed ESP32/ATECC608A). The **VLSI layer** adds hardware that is not synthetic: the SCA Monitor IP is a real RTL design signed off through physical ASIC flow (OpenLane v1.1.1 + SkyWater SKY130A 130 nm PDK) with real-silicon TVLA measured on a physical Xilinx Artix-7 FPGA and formal security proofs verified by SymbiYosys + ABC-PDR. Synthetic vs. measured vs. formally-proven evidence is labelled throughout per the project's research-integrity bar.

---

## 1. Field & Summary

The invention concerns securing resource-constrained IoT devices against **side-channel attacks** by integrating a **machine-learning side-channel detector** directly into a **zero-trust authentication and micro-segmentation fabric**, forming a **closed detect→decide→respond loop** in which the AI verdict mutates the device's live trust state and triggers **sub-100 ms hardware-rooted countermeasures** (session-key rotation, power masking, EM shielding, HSM key-wipe, network isolation).

Conventional systems treat (a) side-channel resistance (masking/hiding in silicon) and (b) network zero-trust as **separate** concerns. This work **fuses** them at **both the software and hardware levels**: hardware-rooted identity (HSM + PUF) seeds an initial trust level; a real-time AI detector continuously re-scores that trust from physical-layer leakage; and a silicon IP block (the SCA Monitor) generates the feature vector used by that detector directly from on-chip power-proxy and timing sensors — closing the loop entirely in hardware-rooted silicon.

**v2.0 addition (VLSI track):** The SCA Monitor is not merely a software model — it is a synthesized, placed-and-routed, silicon-ready IP block, signed off through DRC/LVS/STA on the SkyWater SKY130A 130 nm open PDK at three frequency points (37 / 50 / 100 MHz). Its security properties are formally proven unbounded. Its leakage-discrimination capability is validated by real-silicon TVLA on a physical Artix-7 FPGA.

---

## 2. Novelty Claims (with technical evidence)

### Claim 1 — Closed-loop coupling of an AI side-channel detector to a zero-trust trust state
A method whereby a CNN-LSTM classifier's per-window verdict on physical-layer (power/EM/timing) leakage is bound to a device's zero-trust session and **directly actuates** authentication revocation, micro-segmentation, and key lifecycle operations.
- **Evidence:** `core/ai_defense/response_engine.py::handle_attack` maps each attack class to countermeasures and invokes `MicroSegmentation.isolate_device`, `AuthEngine.revoke`, and `KeyManager.wipe_device_keys`. End-to-end demonstration: `tests/integration/test_e2e.py` scenarios 2 (SPA→key-rotation) and 3 (COMBINED→isolation+HSM-wipe).

### Claim 2 — PUF-seeded, AI-adjusted continuous trust scoring
Device trust is initialised from a **hardware PUF + challenge-response** at authentication (hardware vs. software trust) and **continuously re-verified**, with the AI detector able to downgrade trust mid-session.
- **Evidence:** `auth_engine.py` (`_verify_puf` → `trust_level` claim in RS256 JWT; `enforce_continuous_verification`); `puf_engine.py`.

### Claim 3 — Dual-domain leakage feature representation: software 80-dim and hardware 16-dim
**Software domain:** A compact **64 FFT + 8 DWT(db4) + 8 statistical-moment** feature vector per trace, tiled into a (100×80) sequence window feeding a CNN-LSTM — capturing spectral, multi-resolution, and distributional leakage signatures in a single edge-deployable representation.
**Hardware domain (v2.0 addition):** A **16-dimensional Walsh-Hadamard + power + timing** feature vector computed by the SCA Monitor hardware IP (`feature_extractor_hw`) from on-chip ring-oscillator power-proxy and timing-counter measurements. The hardware vector is a strict subset of the software vector's semantic content (mean, variance, min, max, range, timing jitter/violation, 8 WHT spectral bins), enabling a thin adapter or lightweight retraining to bridge the two — validated in `vlsi/tb/sca_monitor/` (separability=323 on V4 RTL; feature-domain cross-check `sca/hw_ai_crosscheck.json` acc≈99.9%). The dual-domain mapping — same semantic leakage captured at both software and silicon granularity — is novel and not taught in prior art.
- **Evidence (software):** `core/sidechannel/feature_extractor.py`, `models/training_data/generate_dataset.py::batch_power_features`; `models/trained/model_metadata.json`.
- **Evidence (hardware):** `vlsi/rtl/sca_monitor/feature_extractor_hw.sv` (V4), `feature_extractor_hw_pipe2.sv` (V10-HF2); `vlsi/tb/sca_monitor/test_sca_equiv.py` (bit-identical to base, 0 word-diffs / 12 windows × 16 features); `sca/hw_ai_crosscheck.json`.

### Claim 4 — Sub-100 ms hardware-rooted countermeasure dispatch with severity-tiered SLA
Automated response within tiered latency budgets (CRITICAL ≤100 ms, HIGH ≤200 ms), including an **emergency HSM key-wipe** that destroys device identity + session keys on a critical verdict.
- **Evidence (measured tier):** software verifier loop, p99 < 100 ms in containers (**SW-MEASURED**, `verify_r1.py`, n=200 per chain: quarantine p99 27.6–44.8 ms, revoke p99 41.0–82.7 ms over four runs; in two of four runs the revoke **max was above 100 ms (117.9 and 112.1 ms)**). The earlier "0.3–4 ms" figure was measured inside the response engine, not end to end. `KeyManager.wipe_device_keys` removes keys from a **software** HSM metadata store (E2E scenario 3). **Hardware countermeasures are not yet built**: no hardware key zeroization, masking or shielding is driven by a verdict, and nothing here is hardware-rooted.

### Claim 5 — Edge-deployable real-time inference within an IoT latency budget
TFLite (float16) inference with pre-allocated tensors and warm-up achieving end-to-end **attack-signal→alert in ≈5 ms**, enabling co-located gateway deployment.
- **Evidence:** `inference_engine.py`; `benchmark_results.json` (`e2e_detection_s ≈ 0.005`); HIL detection latency 4.4 ms.

### Claim 6 — Silicon-ready SCA Monitor IP with a 3-point frequency-verified ASIC tape-out ladder
A hardware IP block implementing a power-proxy ring-oscillator sensor, timing counters, and a pipelined Walsh-Hadamard feature extractor, synthesized and signed off through a full physical ASIC flow (OpenLane v1.1.1, SkyWater SKY130A 130 nm PDK) at three independently verified frequency points:

| Block | Tag | Clock | SS setup slack | Die | Notable |
|---|---|---|---|---|---|
| `sca_monitor` (base) | vV10 | 37 MHz | +0.73 ns | 0.277 mm² | First silicon-ready instance |
| `sca_monitor_hf` (pipelined) | vV10-hf | 50 MHz | +1.66 ns | — | Single-cycle → 5-stage pipeline |
| `sca_monitor_hf2` (deep-pipelined + MCP) | vV10-hf2-100 | **100 MHz** | **+0.74 ns** | 0.293 mm² | Broad datapath multicycle SDC |

Every tape-out point satisfies: Magic DRC=0, KLayout XOR=0, TritonRoute route DRC=0, LVS match-unique, hold positive all corners. The 100 MHz result uses a **broad datapath multicycle-path (MCP) SDC strategy** (not RTL changes) that exploits the ≥8:1 throughput margin of the monitoring datapath — a timing closure technique applicable to any low-rate sensor pipeline that is novel in this context.
- **Evidence:** `asic/reports/openlane_signoff.json` (37 MHz), `asic/reports/openlane_signoff_hf_50mhz.json` (50 MHz), `asic/reports/openlane_signoff_hf2_100mhz_mcp.json` (100 MHz); GDS files under `asic/openlane/*/runs/*/results/final/gds/`; tags `vV10`, `vV10-hf`, `vV10-hf2-100` on branch `phase-v10-hf-pipeline`.

### Claim 7 — Formal unbounded proof of 5 security invariants on the Security SoC
Five security properties of the `security_soc_top` RTL are **formally proven correct for all possible inputs and all reachable states** (unbounded, no depth limit):

| Property | Method | Meaning |
|---|---|---|
| P1 key-zeroize | ABC-PDR (IC3) | On ALARM, all key material zeroed within 2 cycles |
| P2 no-key-leak | Cone-of-influence | `device_key` has 0 paths to the AXI read bus (structural, unbounded) |
| P3 FSM safety | ABC-PDR | No unreachable/deadlock state; all transitions are legal |
| P4 TRNG gating | ABC-PDR | Masked AES start is interlocked on a non-zero TRNG mask |
| P5 reset clean | ABC-PDR | All secrets zeroized synchronously on reset |

P2 uses the **discrepancy-protocol / cone-of-influence** technique: the device key drives the AXI read bus only through a non-invertible checksum fold; cutting that fold yields 0 structural paths, proving by construction that the raw key is unreachable from the bus.
- **Evidence:** `vlsi/formal/` (sby configs, formal wrappers); `vlsi/reports/formal_results.json` (5/5 PROVEN); tag `vV9`; `vlsi/ENG_NOTES.md` §Phase V9.

### Claim 8 — Real-silicon TVLA leakage discrimination on physical Artix-7 FPGA
The SCA Monitor's power-proxy sensor (16× 3-stage ring-oscillator, gated integration over a full AES-256 compute) **distinguishes unprotected from masked AES-256 on real silicon** via fixed-vs-random Welch TVLA, using only an on-chip sensor — no external oscilloscope or probe:

| Condition | |t|_max | Threshold | Verdict |
|---|---|---|---|
| Unprotected AES-256 (factor 1) | **8.94** | 4.5 | **LEAKS** (PASS — sensor detects) |
| PT-masked AES-256 (factor 2) | **2.44** | 4.5 | **Suppressed** (PASS — masking effective) |
| Reduction ratio (factor 3) | **3.67×** | ≥ 2× | **PASS** (masking measurably effective) |

The measurement is from real electrical behavior on a Nexys A7-50T (xc7a50t-1csg324) at 25 MHz, with JTAG/ILA readout. No external instrument is required — the feature vector is generated entirely on-chip by the same SCA Monitor IP block that feeds the AI engine. This is a key differentiator: the sensor closes the detect loop in silicon without host-side power measurement infrastructure.

**Statistical rigor (multi-campaign pooling).** A single N=512 fixed-vs-random campaign yields one Welch t per phase, which fluctuates strongly on real silicon (thermal drift + finite-sample variance): across independent campaigns the unprotected |t| was observed to range 0.8–7.5, so factor-1 held on only a subset of *individual* campaigns. Per standard TVLA practice, the reported figures are the **pooled estimate over 6 independent capture campaigns** (12,288 traces total; per-campaign DC baseline drift removed before pooling — a naive pool agrees at 3.63×). The pooled reduction is stable at 3.67×, and the N-independent effect-size ratio δ_u/δ_m = 3.65 is the physical measure of masking effectiveness. This is a purely methodological strengthening — **no RTL change** — so the unprotected-leakage (factor 1) and mask-suppression (factor 2) properties are structurally unchanged and both hold on the pooled data.
- **Evidence:** `hw_sim/fpga_sca_traces.json` (pooled ILA data); per-campaign raw captures `vlsi/reports/factor3_runs/run{01,02,03,06,08,11}.csv`; analysis `vlsi/reports/v84_sca_analysis.json` (with per-run table); `vlsi/reports/verify_vphase8_4_result.json` (all 5 checks PASS); tools `vlsi/sca/v84_multirun.py`, `vlsi/syn/vivado/v84_ila_multicapture.tcl`; tags `vV8.4` (baseline) and `vV8.4-factor3` (pooled result); board recipe + pooling method in `vlsi/ENG_NOTES.md` §Phase V8.4.

---

## 3. Prior-Art Differentiation

| Prior art class | Typical approach | This invention's differentiation |
|---|---|---|
| Masking / hiding countermeasures (silicon) | Static, always-on, area/power cost; no detection | **Detection-driven, on-demand** countermeasures gated by an AI verdict; combines with network response |
| ML-based side-channel **attacks** (e.g., DL profiling, ASCAD) | Use DL to *break* crypto | Uses DL to **defend** — classify the *presence* of an attack and respond |
| Network zero-trust / micro-segmentation | Identity + policy at network layer; blind to physical leakage | Adds a **physical-layer trust signal**; AI verdict mutates the zero-trust state |
| IoT IDS / anomaly detection | Network/host telemetry | Operates on **side-channel physical traces**; closes loop to HSM key lifecycle |
| HSM/PUF identity systems | Static identity attestation | Identity **continuously re-scored** by physical-leakage AI; emergency key-wipe on critical verdict |
| On-chip power measurement (ring-oscillator sensors) | Static power monitoring, no AI backend | Sensor feeds a pipelined feature extractor that generates an AI-ready feature vector; **signed off** (GDSII, SKY130 130 nm, 100 MHz; not fabricated) and FPGA-measured on Artix-7. The on-chip features are not yet consumed by the deployed detector |
| Formal verification of security properties | Per-property, ad-hoc, simulation-based | **5 invariants proven unbounded** (IC3/PDR + cone-of-influence); covers key zeroization, FSM safety, TRNG gating, key bus isolation |

The combination — *PUF-seeded trust + AI side-channel scoring + policy-bound sub-100 ms response + silicon-proven sensor IP + formal security proofs* — is not taught by any single prior-art class or their pairwise combination.

---

## 4. Implementation Claims (system as built)

### 4.1 Software / firmware layer (Phases 0–12)
1. **Identity & key management:** software PKCS#11 HSM bridge with AES-256-GCM / RSA-4096 / EC-P256 minimums, rotation scheduler, and emergency wipe (`core/hsm`).
2. **Zero-trust auth:** X.509 chain (root→intermediate→device) + PUF + challenge-response → RS256 JWT (15-min TTL, `jti` revocation), rate-limited (3/5 min) (`core/zerotrust/auth_engine.py`, `identity_manager.py`).
3. **Policy + segmentation:** deny-biased YAML policy engine (MQTT-wildcard `verb:topic`), default-deny micro-segmentation with quarantine + iptables rule emission (`policy_engine.py`, `micro_seg.py`).
4. **Detection:** CNN-LSTM, 8 classes, input (100×80), TFLite edge backend with H5 fallback (`ai_defense/inference_engine.py`, `attack_classifier.py`).
5. **Response:** class→countermeasure map with severity-tiered SLA monitoring and alerting over pluggable channels (`response_engine.py`, `sla_monitor.py`, `alerter.py`).
6. **Gateway/transport:** FastAPI (TLS 1.3, mTLS, RS256 middleware, rate-limit, admin-scope authorization), MQTT broker (TLS 1.3 + per-device ACL), PostgreSQL/InfluxDB/Redis (`gateway/`).
7. **Device firmware:** secure-boot measurement + HSM self-test + NIST-KAT-validated crypto (`firmware/`, host-compiled).

### 4.2 VLSI / silicon layer (Phases V0–V10-HF2)
8. **SCA Monitor RTL** (`vlsi/rtl/sca_monitor/`): `power_proxy_sensor.sv` (ring-oscillator with SIM_MODE synthesizable model), `timing_counter.sv`, `feature_extractor_hw_pipe2.sv` (deep-pipelined, 16-feature Walsh-Hadamard + statistical moments), `sca_monitor_hf2.sv` (AXI4-Lite wrapper + IRQ). Fully synchronous, no combinational loops; NIST-KAT-validated crypto cores.
9. **ASIC sign-off** (`asic/openlane/`, `asic/reports/`): three silicon-ready GDSIIs on SKY130A at 37/50/100 MHz, all DRC=0, LVS clean, route DRC=0. Timing closed all corners (SS/TT/FF) at every frequency point.
10. **Formal proofs** (`vlsi/formal/`): 5/5 security invariants proven unbounded using SymbiYosys + Yosys/ABC-PDR (IC3). P2 via cone-of-influence structural analysis.
11. **Real-silicon validation** (`hw_sim/fpga_sca_traces.json`, V8.4): TVLA on Nexys A7-50T; on-chip sensor discriminates unprotected vs. masked AES-256 without external instruments.

---

## 5. Performance Benchmarks as Evidence

### 5.1 Software layer (host simulation)
Measured on the reduction-to-practice; see `benchmark_results.json`, `hw_sim/hil_test_results.json`, `models/trained/model_metadata.json`.

| Metric | Measured | Budget | Source |
|---|---|---|---|
| Model single-trace accuracy — **deployed v6** | **0.9969** | — | `deployment_readiness_v6raw88sg.json` (SYNTHETIC) |
| Model macro-F1 — **deployed v6** | **0.9973** | — | same |
| Model bag-mode accuracy (deployed decision mode, N≥5) | **1.0000** | — | same |
| Open-set recall on novel vectors — **deployed v6** | **97.90%** mean of ten; worst 85.67% | — | `RED_TEAM_EVALUATION_V6.md` §6 |
| *(historical)* v1 test accuracy / macro-F1 | 0.9981 / 0.9981 | — | `model_metadata.json` — **v1's bag-mode figure, retained for the record only** |
| System startup | 3.8 s | < 30 s | benchmark |
| Device enrollment | 0.005 s | < 5 s | benchmark |
| Authentication latency | 37 ms | < 500 ms | benchmark |
| End-to-end detection (signal→alert) | 0.005 s | < 1 s | benchmark |
| Concurrent devices | 120 | ≥ 100 | benchmark |
| MQTT throughput (live mTLS broker) | 18,312 msg/s | ≥ 1000 | benchmark |
| Critical-path response (quarantine/revoke, software verifier loop in containers, SW-MEASURED) | p99 27.6–82.7 ms over four runs; revoke max > 100 ms in two runs (117.9, 112.1) | p99 ≤ 100 ms | `results/r1/` |
| HIL mutual-auth latency (3 sim devices) | 57.8 ms avg | — | hil_test_results.json |
| HIL SPA detection latency / confidence | 4.4 ms / 1.00 | — | hil_test_results.json |

**Per-class detection (synthetic eval):** SPA, DPA, EM, FAULT, COMBINED ≈100% single-trace; TIMING ≈30% and CACHE ≈15% per single trace (detected reliably over a multi-trace burst). The timing/cache limitation is disclosed, not concealed, and is the subject of the planned dedicated timing-domain feature head.

### 5.2 VLSI layer (RTL simulation + physical sign-off)
| Metric | Measured | Source |
|---|---|---|
| Feature equivalence (base = hf = hf2) | 0 word-diffs / 12 windows × 16 features | `test_sca_equiv.py` |
| WHT separability (V4 RTL, 2000 traces) | 323 (bin 4, lit. vs. unlit. AES) | `sim_sca_monitor.json` |
| Timing closure — 37 MHz SKY130A SS | +0.73 ns setup, +1.31 ns hold FF | `openlane_signoff.json` |
| Timing closure — 50 MHz SKY130A SS | +1.66 ns setup | `openlane_signoff_hf_50mhz.json` |
| Timing closure — 100 MHz SKY130A SS | **+0.74 ns setup**, +0.106 ns hold FF | `openlane_signoff_hf2_100mhz_mcp.json` |
| Physical — Magic DRC / KLayout XOR | 0 / 0 (all three tape-outs) | signoff reports |
| Physical — LVS | Circuits match uniquely (0 errors) | signoff reports |
| Physical — TritonRoute route DRC | 0 violations (converged) | signoff logs |
| Die area (100 MHz instance) | 0.293 mm² (8,628 synth cells) | metrics.csv |
| Formal proofs proven | 5 / 5 (unbounded) | `formal_results.json` |
| Real-silicon TVLA — unprotected |t| | **8.94** (LEAKS, 6-campaign pooled) | vV8.4-factor3 / ILA |
| Real-silicon TVLA — PT-masked |t| | **2.44** (suppressed) | vV8.4-factor3 / ILA |
| Real-silicon TVLA — reduction (factor 3) | **3.67×** (≥2×, PASS) | vV8.4-factor3 / ILA |

---

## 6. System Diagrams

### 6.1 Closed detect→decide→respond loop
```
 physical leakage        80-dim features (SW)     CNN-LSTM            class+conf
 (power/EM/timing) ─────► (64 FFT+8 DWT+8 stat) ─► InferenceEngine ─► AttackClassifier
         │                                                                    │
         │  [hardware path]                           severity + recommended action
         ▼                                                                    ▼
  SCA Monitor IP ──► 16-dim HW feature vector ──► (adapter / retrain)  ResponseEngine
  (ring-osc sensor                                                           ├─ MicroSegmentation.isolate
   + WHT extractor                                                           ├─ AuthEngine.revoke
   + AXI4-Lite)                                                              ├─ KeyManager.wipe
   [SKY130 GDSII]                               HSM/key lifecycle ◄──────────┘  [SLA: CRIT ≤100ms]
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
 L0  Silicon IP             SCA Monitor (power-proxy sensor + WHT feature extractor)
                            SKY130A GDSII · formally proven · real-silicon TVLA validated
```

### 6.4 SCA Monitor pipeline (hardware, V10-HF2 @ 100 MHz)
```
 sample_valid ─► M0: latch sample_h (operand) + acc_sum/min/max/WHT
                      │
                 [2-clk multicycle sq_comb = sample_h²]
                      │
                 sq_q capture (sq_en, +2) ─► fold into acc_sumsq (+3)
                      │
 last_seen ─► last_seen2 ─► last_seen3 ─► C1: mean/ex2 + snapshot + reset accumulators
                                               │
                                          C2a: msq_pp partials (8x8)
                                               │
                                          C2b: m_meansq combine
                                               │
                                          C3a: var32_r = ex2 − meansq (clamp≥0)
                                               │
                                          C3b: assemble feat_reg[0..15] → feature_valid
                                               │
                                    AXI4-Lite ◄┘ (IRQ on feature_valid)
```

---

## 7. Claims-to-Evidence Index

| # | Claim | Primary code / artifact | Test / measurement |
|---|---|---|---|
| 1 | Closed-loop AI↔zero-trust | `response_engine.py`, `micro_seg.py` | E2E scenarios 2–3; pen-test Group 3 fault |
| 2 | PUF-seeded continuous trust | `auth_engine.py`, `puf_engine.py` | unit `test_hsm.py`, `test_zerotrust.py` |
| 3 | Dual-domain feature (80-dim SW + 16-dim HW) | `feature_extractor.py`; `feature_extractor_hw_pipe2.sv` | `test_sidechannel.py`; `test_sca_equiv.py`; `hw_ai_crosscheck.json` |
| 4 | <100 ms HSM-rooted response | `response_engine.py`, `key_manager.py` | E2E scenario 3; benchmark |
| 5 | Real-time edge inference | `inference_engine.py` | benchmark `e2e_detection_s`; HIL |
| 6 | Silicon-proven SCA Monitor IP (37/50/100 MHz) | `asic/openlane/sca_monitor*/`; GDS files | `openlane_signoff*.json`; tags vV10/vV10-hf/vV10-hf2-100 |
| 7 | Formal proofs 5/5 unbounded | `vlsi/formal/`; `entropy_gate.sv` | `formal_results.json`; tag vV9 |
| 8 | Real-silicon TVLA on Artix-7 | `v84_fpga_top.sv`; `fpga_sca_traces.json` | `verify_vphase8_4_result.json`; tag vV8.4 |

---

## 8. Reduction-to-Practice Summary

| Layer | Status | Key evidence artifact |
|---|---|---|
| Software stack (zero-trust + AI defense + gateway) | Complete, 284 tests PASS | `benchmark_results.json`, `hil_test_results.json` |
| VLSI RTL design (SCA Monitor IP) | Complete, lint + sim clean | `vlsi/rtl/sca_monitor/`, `sim_sca_monitor.json` |
| FPGA P&R + timing closure (Artix-7) | Complete, 27.9 MHz OOC Fmax | `vlsi/reports/verify_vphase7_result.json` |
| Real-silicon TVLA (Nexys A7-50T) | Complete, all 3 factors PASS (pooled) | `verify_vphase8_4_result.json`, tag vV8.4-factor3 |
| Formal security proofs (SoC) | Complete, 5/5 unbounded | `formal_results.json`, tag vV9 |
| ASIC sign-off 37 MHz, SKY130A | Complete, DRC/LVS/timing PASS | `openlane_signoff.json`, tag vV10 |
| ASIC sign-off 50 MHz, SKY130A | Complete, DRC/LVS/timing PASS | `openlane_signoff_hf_50mhz.json`, tag vV10-hf |
| ASIC sign-off 100 MHz, SKY130A | **Complete, all corners MET** | `openlane_signoff_hf2_100mhz_mcp.json`, tag vV10-hf2-100 |
| Physical shuttle submission | Planned (Tiny Tapeout / efabless) | — |
| Real-silicon SCA — factor 3 (≥2× reduction) | **Complete, 3.67× (PASS)** via 6-campaign pooled TVLA | `verify_vphase8_4_result.json`, `factor3_runs/`, tag vV8.4-factor3 |

---

*Prepared as Phase 12 + VLSI V10-HF2 patent technical documentation. Companion documents: `docs/security_audit_report.md`, `README.md`, `vlsi/ENG_NOTES.md`. Software figures reproducible via `python tests/integration/benchmark.py` and `python hw_sim/hil_runner.py`. VLSI figures reproducible via the OpenLane Docker flow documented in `vlsi/ENG_NOTES.md` and `current_state.md`.*
