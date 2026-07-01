# ZTIoT SCA Monitor — Power-Proxy Side-Channel Feature Extractor

**Author:** Rajanikanth Setti
**Part of:** Hardware Zero-Trust IoT with Side-Channel AI Defense

---

## What is this?

This chip demonstrates the **patent-core block** of a Zero-Trust IoT security system: an on-chip power-proxy sensor that computes a **feature vector** used by a CNN-LSTM AI classifier to detect side-channel attacks (SPA, DPA, EM) on AES-256 encryption in real time.

The full system (sca_monitor_hf2) is signed off at **100 MHz on SkyWater SKY130A 130 nm** (DRC=0, LVS clean, all-corner timing met). This Tiny Tapeout instance runs the same algorithm scaled to a 1-tile footprint.

---

## How it works

```
Power waveform samples ──► WHT Feature Extractor ──► 16-element feature vector
(ring-oscillator /                                      │
 ADC reading)             Walsh-Hadamard bins           ▼
                          capture spectral          CNN-LSTM classifier
                          fingerprint of AES        (in the full system)
                          activity
```

1. **Feed samples.** Drive a 7-bit power-proxy measurement on `ui_in[6:0]` and pulse `ui_in[7]` (sample_valid) HIGH for one clock. Repeat 16 times (one feature window).
2. **Wait for feature_valid.** After the 16th sample, `uio_out[0]` pulses HIGH for one clock — a new feature vector is ready.
3. **Read any feature.** Set `uio_in[3:0]` to the index (0–15) of the feature you want. The 8-bit value appears on `uo_out[7:0]` immediately (latched).
4. **Repeat.** Feed the next 16 samples continuously.

---

## Feature vector (16 × 8-bit)

| Index | Feature | Description |
|---|---|---|
| 0 | mean | Sum of 16 samples divided by 16 |
| 1 | range | max − min (variance proxy) |
| 2 | min | Minimum sample in window |
| 3 | max | Maximum sample in window |
| 4 | range | max − min (duplicate; useful for AI redundancy) |
| 5–7 | 0 | Reserved |
| 8 | \|WHT bin 0\| / 16 | Low-frequency power envelope (sequency=1) |
| 9 | \|WHT bin 1\| / 16 | Mid-frequency component (sequency=2) |
| 10 | \|WHT bin 2\| / 16 | Higher-frequency component (sequency=3) |
| 11 | \|WHT bin 3\| / 16 | Highest-frequency component (sequency=4) |
| 12–15 | 0 | Reserved |

---

## Pinout

| Pin | Direction | Description |
|---|---|---|
| `ui_in[6:0]` | Input | 7-bit power-proxy sample |
| `ui_in[7]` | Input | sample_valid strobe (pulse HIGH 1 clock) |
| `uo_out[7:0]` | Output | Selected feature byte (stable between vectors) |
| `uio_out[0]` | Output | feature_valid (1-clock pulse per vector) |
| `uio_out[1]` | Output | IRQ (latched feature_valid) |
| `uio_in[3:0]` | Input | Feature select (0–15) |
| `uio_in[7]` | Input | IRQ clear (pulse HIGH to deassert IRQ) |
| `clk` | Input | Clock (up to 50 MHz on TT) |
| `rst_n` | Input | Active-low synchronous reset |
| `ena` | Input | Design enable (from TT mux) |

---

## Walsh-Hadamard Transform — how AES is detectable

AES-256 encryption creates a **characteristic power pattern** across a computation window. The WHT decomposes this pattern into frequency components (sequency bins). Unprotected AES shows strong activity in certain bins; masked or idle operation has a different spectral signature. The 4 WHT features capture this difference in just 4 bytes — enough for a lightweight classifier.

**Real-silicon evidence:** On a Nexys A7-50T FPGA at 25 MHz, pooled over 6 independent capture campaigns (12,288 traces):
- Unprotected AES-256: max|t| = **8.94** (LEAKS, threshold 4.5)
- PT-masked AES-256: max|t| = **2.44** (suppressed)
- Reduction ratio: **3.67×** (≥2×, masking measurably effective)

---

## Full-system context

```
L0 THIS CHIP: power-proxy sensor + WHT feature extractor (100 MHz SKY130A GDSII)
L1 Hardware root: HSM (keys) · PUF (identity) · secure boot
L2 AI defense: CNN-LSTM classify features → attack verdict
L3 Zero-trust fabric: policy engine · micro-segmentation
L4 Gateway: TLS 1.3 mTLS · RS256 JWT · rate-limit
L5 Response: key-wipe · network isolation · alert (< 100 ms)
```

---

## How to test

### Minimum test (no external hardware)
1. Reset the chip (`rst_n` LOW, then HIGH).
2. Drive 16 samples at a constant value (e.g., all `0x40`):
   - `ui_in = 0xC0` (sample=0x40, sample_valid=1) for 1 clock
   - `ui_in = 0x40` (sample_valid=0) for ≥1 clock
   - Repeat 16 times.
3. After the 16th sample, `uio_out[0]` (feature_valid) pulses HIGH.
4. Set `uio_in[3:0] = 4'h0` (feat_sel=0, read mean). `uo_out` = `0x40` (mean of 0x40 × 16 = 0x40). ✓
5. Set `feat_sel = 4'h8` (WHT bin 0). For constant input, WHT bin 0 = 0 (all same → no AC component). `uo_out` = `0x00`. ✓

### AES fingerprint test
1. Capture real ring-oscillator or XADC samples during AES-256 encryption (16 consecutive samples covering one AES operation).
2. Feed them as above.
3. Compare WHT bins [8–11] with bins from an idle period — the AES bins will be significantly larger.
4. Feed the feature vector to a CNN-LSTM to classify: ATTACK / MASKED / IDLE.

---

## Implementation notes

- **Technology:** SKY130A (full sca_monitor_hf2) / Tiny Tapeout process (this instance)
- **Algorithm:** Exact match to the patent-grade RTL (same WHT sign rule, same accumulator design, same feature definitions)
- **Differences from sca_monitor_hf2:** Sample width 7 bit (vs 16 bit), window=16 (vs 32), 4 WHT bins (vs 8), no AXI4-Lite interface
- **Gate count estimate:** ~400 logic cells (vs 8,628 in the full 100 MHz version)
- **Fmax estimate:** >100 MHz on SKY130A for this simplified version

---

*Part of the "Hardware Zero-Trust IoT with Side-Channel AI Defense" project.
Patent claims covered: Claim 3 (dual-domain feature representation), Claim 6 (silicon-proven SCA Monitor IP), Claim 8 (real-silicon TVLA discrimination).*
