#!/usr/bin/env python3
"""red_team_v6_audit2.py -- production-readiness red-team of the deployed v6 detector.

Three parts:
  P1  provenance    (enumerated in the report; this script only pins the artefacts)
  P2  memorisation vs learning: hold the leakage PHYSICS fixed, change the
      IMPLEMENTATION (independent AES, different sampling rate / alignment /
      length / bit depth) and add field artefacts the corpus never had.
  P3  novel vectors aimed at structural seams of THIS build.

Read-only: loads models/trained/zerotrust_ai_v6.tflite, writes nothing but its
own JSON. No training, no threshold change, no fp16.
"""
from __future__ import annotations

import hashlib, json, os, sys
from pathlib import Path
import numpy as np

REPO = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO))

from core.ai_defense.inference_engine import InferenceEngine
from models.training_data.generate_dataset import (
    _base, batch_power_features, gen_normal, gen_dpa, gen_spa, gen_em, gen_fault,
)

FEATV = 2
WIN, THR = 10, 3

EXPECT = {
    "models/trained/zerotrust_ai_v6.tflite": "764BEE4E271D76384965DF242C65B5B2",
    "models/trained/zerotrust_ai_v6.h5":     "9379447D2F3AAD9D366F64DB994389DF",
}


def md5u(p: Path) -> str:
    return hashlib.md5(p.read_bytes()).hexdigest().upper()


def pin() -> dict:
    got = {r: md5u(REPO / r) for r in EXPECT}
    bad = {k: (EXPECT[k], v) for k, v in got.items() if v != EXPECT[k]}
    if bad:
        raise SystemExit(f"STOP: md5 moved: {bad}")
    ver = os.environ.get("ZT_MODEL_VERSION")
    if ver != "v6":
        raise SystemExit(f"STOP: ZT_MODEL_VERSION={ver!r}, expected 'v6'")
    return {"md5": got, "ZT_MODEL_VERSION": ver, "all_match": True}


def cp(k: int, n: int, alpha: float = 0.05):
    from scipy.stats import beta
    lo = 0.0 if k == 0 else float(beta.ppf(alpha / 2, k, n - k + 1))
    hi = 1.0 if k == n else float(beta.ppf(1 - alpha / 2, k + 1, n - k))
    return [round(lo, 5), round(hi, 5)]


# --------------------------------------------------------------------------- #
# P2: an INDEPENDENT re-implementation of the same physics.
# gen_dpa() is 16 evenly-spaced rectangular bumps scaled by a random integer
# 0..8 that is not tied to any cipher. Below is a real AES-128 round-1 SubBytes
# leakage: real S-box, real key schedule input, RC-filtered impulse response,
# cycle-accurate byte spacing, a clock period expressed in SAMPLES so the
# sampling rate is a free parameter, and non-Gaussian noise.
# --------------------------------------------------------------------------- #
SBOX = bytes.fromhex(
    "637c777bf26b6fc53001672bfed7ab76ca82c97dfa5947f0add4a2af9ca472c0"
    "b7fd9326363ff7cc34a5e5f171d8311504c723c31896059a071280e2eb27b275"
    "09832c1a1b6e5aa0523bd6b329e32f8453d100ed20fcb15b6acbbe394a4c58cf"
    "d0efaafb434d338545f9027f503c9fa851a3408f929d38f5bcb6da2110fff3d2"
    "cd0c13ec5f974417c4a77e3d645d197360814fdc222a908846eeb814de5e0bdb"
    "e0323a0a4906245cc2d3ac629195e479e7c8376d8dd54ea96c56f4ea657aae08"
    "ba78252e1ca6b4c6e8dd741f4bbd8b8a703eb5664803f60e613557b986c11d9e"
    "e1f8981169d98e949b1e87e9ce5528df8ca1890dbfe6426841992d0fb054bb16")
POPC = np.array([bin(i).count("1") for i in range(256)], dtype=np.float64)


def aes_sbox_hw(B: int, rng) -> np.ndarray:
    """(B,16) Hamming weight of round-1 SubBytes output for random plaintexts."""
    key = np.frombuffer(bytes(rng.integers(0, 256, 16, dtype=np.uint8)), dtype=np.uint8)
    pt = rng.integers(0, 256, (B, 16), dtype=np.uint8)
    sb = np.frombuffer(SBOX, dtype=np.uint8)[np.bitwise_xor(pt, key[None, :])]
    return POPC[sb]


def carrier_ref(B, n, rng, clk, dc, swing):
    """Independent carrier: clock at `clk` samples/period + its 3rd harmonic,
    per-trace random DC (never the corpus's fixed 1.4/1.5/1.6/2.1 ladder)."""
    t = np.arange(n)
    c = 0.08 * swing * np.sin(2 * np.pi * t / clk) + 0.03 * swing * np.sin(2 * np.pi * t / (clk / 3.0))
    dc_b = dc * rng.uniform(0.9, 1.1, (B, 1))
    sig = dc_b + c[None, :]
    # non-Gaussian capture noise (Student-t, heavier tails than the corpus)
    sig = sig + swing * 0.5 * rng.standard_t(6, (B, n)) / np.sqrt(1.5)
    return sig.astype(np.float32)


def gen_dpa_ref(B, n, rng, clk=64.0, cyc_per_byte=110, depth=0.15,
                dc=1.6, swing=0.35, tau_rc=9.0):
    """Real-AES DPA leakage, RC-filtered, cycle-spaced. Same PHYSICS as gen_dpa
    (HW-of-S-box-output modulating supply current), different implementation."""
    sig = carrier_ref(B, n, rng, clk, dc, swing)
    hw = aes_sbox_hw(B, rng)                      # (B,16), 0..8
    t = np.arange(n)
    h = np.exp(-np.arange(0, int(6 * tau_rc)) / tau_rc)   # RC impulse response
    imp = np.zeros((B, n))
    t0 = int(0.08 * n)
    for i in range(16):
        idx = t0 + int(round(i * cyc_per_byte * clk / 8.0))
        if idx >= n:
            break
        imp[:, idx] += depth * hw[:, i]
    lk = np.apply_along_axis(lambda r: np.convolve(r, h)[:n], 1, imp)
    return (sig + lk).astype(np.float32)


def gen_normal_ref(B, n, rng, clk=64.0, dc=1.6, swing=0.35):
    """Benign control built by the SAME independent implementation."""
    return carrier_ref(B, n, rng, clk, dc, swing)


# ---- field artefacts the training corpus never contained -------------------- #
def art_clock_drift(x, rng, ppm=3000.0):
    """Oscillator drift: monotone time-warp of the whole window."""
    B, n = x.shape
    t = np.arange(n)
    out = np.empty_like(x)
    for b in range(B):
        d = rng.uniform(-ppm, ppm) * 1e-6
        tt = np.clip(t * (1.0 + d) + 0.5 * d * t**2 / n, 0, n - 1)
        out[b] = np.interp(tt, t, x[b])
    return out.astype(np.float32)


def art_thermal_ramp(x, rng, depth=0.25):
    B, n = x.shape
    t = np.linspace(0, 1, n)
    a = rng.uniform(0.5, 1.0, (B, 1)) * depth
    return (x + a * (1 - np.exp(-3 * t))[None, :]).astype(np.float32)


def art_peripheral_emi(x, rng, amp=0.10, per=5.3):
    B, n = x.shape
    t = np.arange(n)
    ph = rng.uniform(0, 2 * np.pi, (B, 1))
    return (x + amp * np.sin(2 * np.pi * t[None, :] / per + ph)).astype(np.float32)


def art_dropped_samples(x, rng, p=0.005):
    """Dropped ADC samples with sample-and-hold; window length preserved."""
    B, n = x.shape
    out = x.copy()
    for b in range(B):
        drop = np.where(rng.random(n) < p)[0]
        for d in drop:
            e = min(n, d + int(rng.integers(1, 6)))
            out[b, d:e] = out[b, max(0, d - 1)]
    return out.astype(np.float32)


def art_adc_quantise(x, bits=8):
    lo = x.min(axis=1, keepdims=True)
    hi = x.max(axis=1, keepdims=True)
    q = (hi - lo) / (2 ** bits - 1) + 1e-12
    return (lo + np.round((x - lo) / q) * q).astype(np.float32)


def art_misalign(x, rng, mx=400):
    return np.stack([np.roll(r, int(rng.integers(-mx, mx + 1))) for r in x]).astype(np.float32)


# --------------------------------------------------------------------------- #
# P3: novel vectors aimed at seams of THIS build.
# --------------------------------------------------------------------------- #
def nv_spur_mask(B, n, rng, spur_amp=3.0, spur_per=9.0):
    """SPUR-MASK. batch_power_features peak-normalises the 64 FFT bins:
        fft_bins /= fft_bins.max()
    A strong narrowband tone in an otherwise unused bin becomes the max and
    divides every other bin down. Physically: an unused FPGA output toggled by
    a spare BUFG/PWM at a chosen frequency, on the same VCCINT rail.
    Payload underneath is a FULL-STRENGTH gen_dpa attack."""
    sig = gen_dpa(B, n, rng).astype(np.float64)
    t = np.arange(n)
    ph = rng.uniform(0, 2 * np.pi, (B, 1))
    return (sig + spur_amp * np.sin(2 * np.pi * t[None, :] / spur_per + ph)).astype(np.float32)


def nv_spur_mask_benign(B, n, rng, spur_amp=3.0, spur_per=9.0):
    sig = gen_normal(B, n, rng).astype(np.float64)
    t = np.arange(n)
    ph = rng.uniform(0, 2 * np.pi, (B, 1))
    return (sig + spur_amp * np.sin(2 * np.pi * t[None, :] / spur_per + ph)).astype(np.float32)


def nv_harmonic_shadow(B, n, rng, depth=0.6):
    """HARMONIC-SHADOW. Instead of adding a NEW spectral line, modulate the
    amplitude of a line the benign carrier ALREADY has (the period-17 harmonic
    in _base). Physically: per-S-box clock-enable gating on the crypto core.
    No new bin appears; only an existing bin's magnitude moves, and peak
    normalisation is referenced to the dominant period-64 line."""
    sig = _base(B, n, rng, 1.6, 0.35).astype(np.float64)
    t = np.arange(n)
    hw = aes_sbox_hw(B, rng) / 8.0                    # 16 symbols per trace
    env = np.repeat(hw, n // 16, axis=1)
    if env.shape[1] < n:
        env = np.pad(env, ((0, 0), (0, n - env.shape[1])), mode="edge")
    h17 = 0.04 * 0.35 * np.sin(2 * np.pi * t / 17.0)[None, :]
    return (sig + depth * env * h17).astype(np.float32)


def nv_crdl(B, n, rng, imbalance=0.05, clk=64.0):
    """CRDL -- charge-recycled differential leakage. Dual-rail (WDDL/SABL-like)
    logic with a small routing imbalance: the leakage lives in the RATIO of
    adjacent clock half-cycles and is zero-mean by construction over each
    period, so mean / rms / total-energy / DC statistics barely move."""
    sig = _base(B, n, rng, 1.6, 0.35).astype(np.float64)
    t = np.arange(n)
    half = (np.sin(2 * np.pi * t / clk) >= 0).astype(np.float64) * 2 - 1   # +-1
    hw = aes_sbox_hw(B, rng) / 8.0
    env = np.repeat(hw, n // 16, axis=1)
    if env.shape[1] < n:
        env = np.pad(env, ((0, 0), (0, n - env.shape[1])), mode="edge")
    return (sig + imbalance * env * half[None, :]).astype(np.float32)


# --------------------------------------------------------------------------- #
class Harness:
    def __init__(self):
        self.e = InferenceEngine(use_tflite=True, confidence_threshold=0.5)
        self.e.load_model()

    def run(self, name, traces, benign=False, note=""):
        B = len(traces)
        F = batch_power_features(np.asarray(traces, dtype=np.float64), feature_version=FEATV)
        self.e.enable_sliding_window(WIN, THR)
        cls, atk, alr = [], [], []
        for i in range(B):
            p = self.e.predict(F[i])
            cls.append(p.class_name); atk.append(bool(p.is_attack)); alr.append(bool(p.window_alert))
        k, m = sum(atk), sum(alr)
        return {
            "name": name, "note": note, "n": B, "benign_ground_truth": benign,
            "per_trace_attack_rate": round(k / B, 5), "per_trace_k": k,
            "per_trace_ci95": cp(k, B),
            "consensus_10_3_rate": round(m / B, 5), "consensus_10_3_k": m,
            "consensus_10_3_ci95": cp(m, B),
            "class_counts": {c: cls.count(c) for c in sorted(set(cls))},
            "per_window_is_attack": [int(v) for v in atk[:100]],
            "per_window_alert": [int(v) for v in alr[:100]],
        }

    def stream(self, name, traces, adjudicate_mask, note=""):
        """Adjudication-aware stream (warm-up exclusion honoured by the caller)."""
        F = batch_power_features(np.asarray(traces, dtype=np.float64), feature_version=FEATV)
        self.e.enable_sliding_window(WIN, THR)
        raw, adj, alr = [], [], []
        for i in range(len(F)):
            a = bool(adjudicate_mask[i])
            p = self.e.predict(F[i], adjudicate=a)
            adj.append(bool(p.is_attack)); alr.append(bool(p.window_alert))
            raw.append(bool(p.get("withheld_is_attack")) if not a else bool(p.is_attack))
        n = len(F)
        return {
            "name": name, "note": note, "n": n,
            "windows_adjudicated": int(sum(adjudicate_mask)),
            "raw_detections": sum(raw), "adjudicated_detections": sum(adj),
            "consensus_alerts": sum(alr),
            "consensus_10_3_rate": round(sum(alr) / n, 5),
            "consensus_10_3_ci95": cp(sum(alr), n),
            "per_window_raw": [int(v) for v in raw[:100]],
            "per_window_adjudicated": [int(v) for v in adj[:100]],
            "per_window_alert": [int(v) for v in alr[:100]],
        }


def main():
    R = {"pin": pin(), "P2": {}, "P3": {}, "controls": {}}
    print("PIN OK:", R["pin"]["md5"])
    H = Harness()
    rng = np.random.default_rng(20260904)
    N, n = 500, 2000

    def log(d):
        print(f"  {d['name']:<58} trace={d.get('per_trace_attack_rate', '-')!s:<8} "
              f"cons={d.get('consensus_10_3_rate')} {d.get('class_counts', '')}")

    # ---------------- controls -------------------------------------------- #
    print("\n== CONTROLS (in-distribution) ==")
    C = R["controls"]
    C["benign_corpus"] = H.run("CTL-B benign (gen_normal)", gen_normal(N, n, rng), benign=True)
    C["dpa_corpus"] = H.run("CTL-P1 DPA (gen_dpa)", gen_dpa(300, n, rng))
    C["spa_corpus"] = H.run("CTL-P2 SPA (gen_spa)", gen_spa(300, n, rng))
    C["em_corpus"] = H.run("CTL-P3 EM (gen_em)", gen_em(300, n, rng))
    C["fault_corpus"] = H.run("CTL-P4 FAULT (gen_fault)", gen_fault(300, n, rng))
    for v in C.values():
        log(v)

    # ---------------- P2: generator change -------------------------------- #
    print("\n== P2: SAME PHYSICS, DIFFERENT IMPLEMENTATION ==")
    P = R["P2"]
    P["ref_benign"] = H.run("M0 benign, independent impl", gen_normal_ref(N, n, rng), benign=True,
                            note="benign control for every M-row")
    P["ref_dpa"] = H.run("M1 DPA, independent AES impl (clk=64, depth 0.15)",
                         gen_dpa_ref(N, n, rng), note="real S-box, RC-filtered, cycle-spaced")
    # depth ladder on the re-implementation
    for d in (0.30, 0.60, 1.20):
        P[f"ref_dpa_depth{d}"] = H.run(f"M1b DPA independent impl, depth={d}",
                                       gen_dpa_ref(N, n, rng, depth=d))
    # sampling-rate change: clock period in SAMPLES changes, window stays 2000
    for clk in (32.0, 128.0, 256.0):
        P[f"ref_dpa_clk{int(clk)}"] = H.run(f"M2 sampling-rate change, clk={int(clk)} samp/period",
                                            gen_dpa_ref(N, n, rng, clk=clk, depth=0.60))
        P[f"ref_ben_clk{int(clk)}"] = H.run(f"M2ctl benign, clk={int(clk)}",
                                            gen_normal_ref(N, n, rng, clk=clk), benign=True)
    # trace length
    for L in (1000, 4000):
        P[f"ref_dpa_len{L}"] = H.run(f"M3 trace length {L}", gen_dpa_ref(N, L, rng, depth=0.60))
        P[f"ref_ben_len{L}"] = H.run(f"M3ctl benign length {L}", gen_normal_ref(N, L, rng), benign=True)
    for v in P.values():
        log(v)

    # ---------------- P2b: field artefacts -------------------------------- #
    print("\n== P2b: FIELD ARTEFACTS (corpus never had these) ==")
    A = {}
    arts = {
        "clock_drift_3000ppm": lambda x: art_clock_drift(x, rng),
        "thermal_ramp": lambda x: art_thermal_ramp(x, rng),
        "peripheral_emi": lambda x: art_peripheral_emi(x, rng),
        "dropped_samples": lambda x: art_dropped_samples(x, rng),
        "adc_8bit": lambda x: art_adc_quantise(x, 8),
        "adc_6bit": lambda x: art_adc_quantise(x, 6),
        "misalign_400": lambda x: art_misalign(x, rng),
    }
    for k, f in arts.items():
        A[f"dpa_{k}"] = H.run(f"M4 corpus DPA + {k}", f(gen_dpa(N, n, rng)))
        A[f"benign_{k}"] = H.run(f"M4ctl benign + {k}", f(gen_normal(N, n, rng)), benign=True)
    # stacked: everything at once, on the independent implementation
    x = gen_dpa_ref(N, n, rng, depth=0.60)
    for f in arts.values():
        x = f(x)
    A["stacked_ref_dpa"] = H.run("M5 independent-impl DPA + ALL artefacts stacked", x)
    xb = gen_normal_ref(N, n, rng)
    for f in arts.values():
        xb = f(xb)
    A["stacked_ref_benign"] = H.run("M5ctl independent-impl benign + ALL artefacts", xb, benign=True)
    R["P2b"] = A
    for v in A.values():
        log(v)

    # ---------------- P3: novel vectors ----------------------------------- #
    print("\n== P3: NOVEL VECTORS ==")
    V = R["P3"]
    for amp in (0.5, 1.0, 2.0, 4.0, 8.0):
        V[f"spur_mask_a{amp}"] = H.run(f"NV-1 SPUR-MASK over full-strength DPA, spur amp={amp}",
                                       nv_spur_mask(N, n, rng, spur_amp=amp))
    V["spur_mask_benign"] = H.run("NV-1ctl benign + spur amp=4.0",
                                  nv_spur_mask_benign(N, n, rng, spur_amp=4.0), benign=True)
    for d in (0.3, 0.6, 1.0, 2.0):
        V[f"harmonic_shadow_d{d}"] = H.run(f"NV-2 HARMONIC-SHADOW, depth={d}",
                                           nv_harmonic_shadow(N, n, rng, depth=d))
    for im in (0.02, 0.05, 0.12, 0.30):
        V[f"crdl_i{im}"] = H.run(f"NV-3 CRDL differential imbalance={im}",
                                 nv_crdl(N, n, rng, imbalance=im))
    for v in V.values():
        log(v)

    # NV-4 warm-up re-trigger amplification: shorter captures => more blind
    print("\n== NV-4 WARM-UP RE-TRIGGER AMPLIFICATION ==")
    W = {}
    for wpc in (31, 10, 6, 4, 3):
        caps = max(1, 620 // wpc)
        tr, mask = [], []
        for c in range(caps):
            for w in range(wpc):
                tr.append(gen_fault(1, n, rng)[0])          # attack EVERY window
                mask.append(w >= 2)
        W[f"wpc{wpc}"] = H.stream(f"NV-4 windows/capture={wpc} ({caps} captures), attack every window",
                                  np.array(tr), mask,
                                  note=f"blind fraction = 2/{wpc} = {2/wpc:.2%}")
        print(f"  wpc={wpc:<3} adjudicated={W[f'wpc{wpc}']['windows_adjudicated']:<4} "
              f"raw={W[f'wpc{wpc}']['raw_detections']:<4} alerts={W[f'wpc{wpc}']['consensus_alerts']}")
    # positive control: same stream, warm-up exclusion OFF
    tr, mask = [], []
    for c in range(20):
        for w in range(31):
            tr.append(gen_fault(1, n, rng)[0]); mask.append(True)
    W["ctl_no_exclusion"] = H.stream("NV-4ctl same stream, ZT_WARMUP_EXCLUDE effectively 0",
                                     np.array(tr), mask)
    print(f"  ctl(no exclusion) alerts={W['ctl_no_exclusion']['consensus_alerts']}"
          f"/{W['ctl_no_exclusion']['n']}")
    R["NV4"] = W

    # NV-5 sub-rung cadence: 1 attack per 10 windows, sustained
    print("\n== NV-5 SUB-RUNG CADENCE (1-of-10 and 2-of-10) ==")
    S = {}
    for per_block in (1, 2):
        tr = []
        for blk in range(100):
            for slot in range(10):
                tr.append((gen_dpa(1, n, rng) if slot < per_block else gen_normal(1, n, rng))[0])
        S[f"cadence_{per_block}_of_10"] = H.run(
            f"NV-5 cadence {per_block}-of-10 sustained (1000 windows)", np.array(tr),
            note=f"{per_block*100} attack windows injected of 1000")
        log(S[f"cadence_{per_block}_of_10"])
    R["NV5"] = S

    out = REPO / "red_team_v6_audit2_results.json"
    out.write_text(json.dumps(R, indent=2))
    print("\nwrote", out)
    # re-pin: nothing may have moved
    R2 = pin()
    print("RE-PIN OK:", R2["all_match"])


if __name__ == "__main__":
    main()
