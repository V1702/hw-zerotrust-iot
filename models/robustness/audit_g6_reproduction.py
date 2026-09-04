#!/usr/bin/env python3
"""Independent REPRODUCTION of the external adversarial audit against deployed v6.

The audit (2026-09-05) returned DO NOT SHIP on nine findings. Three of the nine
were already refuted by reading the tree -- its crest-factor and kurtosis
descriptors already exist in ``batch_power_features``; its thermal fix was
already tried and rejected with measured evidence; its warm-up finding restates
this project's own NV-4 and was measured on a configuration that lacks the
``ZT_WARMUP_ALERT`` mitigation that is live in the hive. It also misattributes
``batch_power_features`` to ``core/sidechannel/feature_extractor.py``, where no
such function exists, so it did not run against this tree.

That does not dispose of the remaining findings, and asserting a number back at
an audit is no better than the audit asserting one. This module MEASURES them,
on the deployed artefact, through the deployed inference path, with the two
things the audit omitted:

**A BENIGN CONTROL ON EVERY VECTOR.** The audit reports recall with no paired
benign arm, so none of its numbers can distinguish "the detector cannot see
this vector" from "the detector cannot see anything at this amplitude". Every
arm here is scored beside ``benign_plain`` in the same run, same predictor,
same seed discipline.

**AN AMPLITUDE SWEEP.** The audit specifies no amplitudes. This is not a
quibble: the incumbent ``gen_dpa`` deposits ``0.15 * HW`` with ``HW`` in 0..8,
i.e. up to 1.2 on a substrate whose noise sigma is 0.35. A "physical" generator
built at a tenth of that would collapse to near-zero recall on any detector
whatever, and would look exactly like memorisation. Sweeping amplitude is what
separates the two, and it is the single most load-bearing control in this file.

WHAT THIS MODULE IS NOT
-----------------------
It is EVAL-ONLY. It imports from the training package (``_base``,
``batch_power_features``) and is never imported by it -- the import direction
this project has held since V5_SPECIFICITY_PLAN.md 3.2, so that an eval vector
can never leak into a training distribution and quietly become in-distribution.
It trains nothing, touches no weights, arms no flag, and writes exactly one
report.

Report: ``models/robustness/reports/audit_g6_reproduction.json``
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, os.path.abspath("."))

import numpy as np

from models.robustness.evaluate_ood import Predictor
from models.training_data.generate_dataset import _base, batch_power_features

DEFAULT_MODEL = "models/trained/zerotrust_ai_v6.h5"
EVAL_SEED = 20260905
TRACE_LEN = 2000
REPORT_PATH = Path("models/robustness/reports/audit_g6_reproduction.json")

ATTACK_CLASSES = ["NO_ATTACK", "SPA", "DPA", "TIMING", "EM", "FAULT",
                  "CACHE", "COMBINED", "UNKNOWN"]

#: Deployed consensus rung, read from the flag that is live in the hive.
CONSENSUS_WINDOW, CONSENSUS_THRESHOLD = 10, 3

#: The incumbent generator's peak deposit, for scale. ``gen_dpa`` uses
#: ``0.15 * HW``, ``HW`` in 0..8 -> 1.2 peak on a 0.35-sigma substrate. Every
#: amplitude below is quoted as a FRACTION of this, so "1.0" means "the same
#: physical scale the trained generator used" and a collapse there cannot be
#: explained away as a weak signal.
GEN_DPA_PEAK = 1.2

# --------------------------------------------------------------------------- #
# Real Rijndael AES-128, so the leakage model is the cipher and not a stand-in
# --------------------------------------------------------------------------- #
_SBOX = bytes.fromhex(
    "637c777bf26b6fc53001672bfed7ab76"
    "ca82c97dfa5947f0add4a2af9ca472c0"
    "b7fd9326363ff7cc34a5e5f171d83115"
    "04c723c31896059a071280e2eb27b275"
    "09832c1a1b6e5aa0523bd6b329e32f84"
    "53d100ed20fcb15b6acbbe394a4c58cf"
    "d0efaafb434d338545f9027f503c9fa8"
    "51a3408f929d38f5bcb6da2110fff3d2"
    "cd0c13ec5f974417c4a77e3d645d1973"
    "60814fdc222a908846eeb814de5e0bdb"
    "e0323a0a4906245cc2d3ac629195e479"
    "e7c8376d8dd54ea96c56f4ea657aae08"
    "ba78252e1ca6b4c6e8dd741f4bbd8b8a"
    "703eb5664803f60e613557b986c11d9e"
    "e1f8981169d98e949b1e87e9ce5528df"
    "8ca1890dbfe6426841992d0fb054bb16")

_RCON = [0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1b, 0x36]


def _xtime(a: int) -> int:
    a <<= 1
    return (a ^ 0x1b) & 0xff if a & 0x100 else a


def _key_schedule(key: bytes) -> list[list[int]]:
    """Standard AES-128 expansion -> 11 round keys of 16 bytes."""
    w = [list(key[i * 4:i * 4 + 4]) for i in range(4)]
    for i in range(4, 44):
        t = list(w[i - 1])
        if i % 4 == 0:
            t = t[1:] + t[:1]
            t = [_SBOX[b] for b in t]
            t[0] ^= _RCON[i // 4 - 1]
        w.append([w[i - 4][j] ^ t[j] for j in range(4)])
    return [sum(w[r * 4:r * 4 + 4], []) for r in range(11)]


def _aes_round_states(plain: bytes, key: bytes) -> list[list[int]]:
    """Every intermediate STATE of one AES-128 encryption, round 0..10.

    Returned states are what a register actually holds between round clocks,
    which is what makes ``HD(state_r, state_{r-1})`` the physically meaningful
    leakage variable rather than a convenient proxy.
    """
    rk = _key_schedule(key)
    state = [plain[i] ^ rk[0][i] for i in range(16)]
    states = [list(state)]
    for r in range(1, 11):
        state = [_SBOX[b] for b in state]                     # SubBytes
        # ShiftRows (column-major AES state)
        sr = list(state)
        for row in range(1, 4):
            vals = [state[row + 4 * c] for c in range(4)]
            vals = vals[row:] + vals[:row]
            for c in range(4):
                sr[row + 4 * c] = vals[c]
        state = sr
        if r != 10:                                           # MixColumns
            mixed = list(state)
            for c in range(4):
                col = state[4 * c:4 * c + 4]
                t = col[0] ^ col[1] ^ col[2] ^ col[3]
                for j in range(4):
                    mixed[4 * c + j] = col[j] ^ t ^ _xtime(col[j] ^ col[(j + 1) % 4])
            state = mixed
        state = [state[i] ^ rk[r][i] for i in range(16)]      # AddRoundKey
        states.append(list(state))
    return states


def _hamming_distance_profile(rng: np.random.Generator, B: int) -> np.ndarray:
    """(B, 10) per-round Hamming distances from real AES-128 encryptions."""
    out = np.empty((B, 10), dtype=np.float64)
    for b in range(B):
        plain = bytes(rng.integers(0, 256, 16, dtype=np.uint8))
        key = bytes(rng.integers(0, 256, 16, dtype=np.uint8))
        states = _aes_round_states(plain, key)
        for r in range(10):
            prev, cur = states[r], states[r + 1]
            out[b, r] = sum(bin(prev[i] ^ cur[i]).count("1") for i in range(16))
    return out                                                # 0..128, mean ~64


# --------------------------------------------------------------------------- #
# The audit's vectors. Each takes ``amp`` as a FRACTION of GEN_DPA_PEAK.
# --------------------------------------------------------------------------- #
def gen_phys_aes_dpa(B, n, rng, amp: float = 1.0) -> np.ndarray:
    """ISSUE 1. AES-128 S-box HD leakage with RC discharge, clustered by round.

    Departs from ``gen_dpa`` in all three ways the audit names: the leakage
    variable is a real cipher HD rather than a uniform draw, the impulse is
    ``exp(-(t-t0)/tau)`` rather than rectangular, and the ten rounds are
    CLUSTERED at a clock cadence instead of spread as 16 equidistant points
    across the whole window.
    """
    sig = _base(B, n, rng, 1.6, 0.35)
    hd = _hamming_distance_profile(rng, B) / 64.0             # ~1.0 mean
    t = np.arange(n, dtype=np.float64)[None, :]
    # rounds occupy a contiguous burst, not the full window: a real encryption
    # is over long before the capture ends.
    start = rng.integers(int(0.05 * n), int(0.45 * n), (B, 1))
    period = rng.uniform(28.0, 46.0, (B, 1))                  # clock cycles/round
    tau = rng.uniform(3.0, 10.0, (B, 1))                      # RC discharge
    peak = amp * GEN_DPA_PEAK
    for r in range(10):
        t0 = start + r * period
        dt = t - t0
        impulse = np.where(dt >= 0, np.exp(-np.maximum(dt, 0.0) / tau), 0.0)
        sig += (peak * hd[:, r:r + 1] * impulse).astype(np.float32)
    return sig


def gen_peripheral_bus(B, n, rng, amp: float = 1.0) -> np.ndarray:
    """ISSUE 2. BENIGN board traffic: bursty SPI/I2C/UART/PWM switching.

    EXPECTED LABEL IS ``NO_ATTACK``. This arm measures a FALSE-ALARM rate, so
    its control is ``benign_plain``: if both alarm, the substrate is at fault
    and not the bus noise.
    """
    sig = _base(B, n, rng, 1.6, 0.35)
    t = np.arange(n, dtype=np.float64)[None, :]
    level = amp * 0.35                                        # the audit's 0.35 V
    for _ in range(int(rng.integers(2, 6))):                  # 2-5 concurrent buses
        # 1-20 MHz against a 100 MHz device clock (period 64 samples) -> the
        # bus period in samples is 64 * (100/f_MHz) / 100 = 6400/f_MHz/100.
        # The device clock is 100 MHz at 64 samples/period, so the sample rate
        # is 6400 Msample/s and a bus at f MHz has a period of 6400/f samples.
        # At the audit's stated 1-20 MHz that is 320..6400 samples, i.e. SLOWER
        # than the clock by design -- reported so the arm stays interpretable.
        f_mhz = rng.uniform(1.0, 20.0, (B, 1))
        period = np.maximum(4.0, 6400.0 / f_mhz)
        duty = rng.uniform(0.25, 0.75, (B, 1))
        phase = rng.uniform(0.0, 1.0, (B, 1))
        square = ((((t / period) + phase) % 1.0) < duty).astype(np.float64)
        # asynchronous packet bursts, not continuous switching
        b_start = rng.uniform(0.0, 0.8, (B, 1)) * n
        b_len = rng.uniform(0.05, 0.35, (B, 1)) * n
        gate = ((t >= b_start) & (t < b_start + b_len)).astype(np.float64)
        sig += (level * (square - duty) * gate).astype(np.float32)
    return sig


def gen_cdcd_duty(B, n, rng, amp: float = 1.0) -> np.ndarray:
    """ISSUE 3 / NOV-1. Asymmetric clock duty-cycle distortion, T = 64 samples.

    A 50/50 clock has only odd harmonics; skewing the duty cycle injects EVEN
    harmonics. That is the discriminative content, and it is exactly what the
    64-bin block's peak normalisation is claimed to suppress.
    """
    sig = _base(B, n, rng, 1.6, 0.35)
    t = np.arange(n, dtype=np.float64)[None, :]
    period = 64.0
    duty = rng.uniform(0.30, 0.40, (B, 1))                    # the audit's 35/65
    phase = rng.uniform(0.0, 1.0, (B, 1))
    square = ((((t / period) + phase) % 1.0) < duty).astype(np.float64)
    sig += (amp * GEN_DPA_PEAK * (square - duty)).astype(np.float32)
    return sig


def gen_bram_microspike(B, n, rng, amp: float = 1.0) -> np.ndarray:
    """ISSUE 4 / NOV-2. Dual-port BRAM contention: bipolar spikes <= 3 samples.

    Sub-energy by construction -- a 3-sample event in 2000 integrates to
    nothing -- but high crest factor, which ``batch_power_features`` ALREADY
    carries as ``crest = peak/rms`` and ``kurt``. This arm therefore tests the
    audit's root cause, not only its finding: if the deployed model sees these,
    the claim that the descriptor is missing was wrong twice over.
    """
    sig = _base(B, n, rng, 1.6, 0.35)
    peak = amp * GEN_DPA_PEAK * 3.0                           # crest > 6.5 needs height
    for b in range(B):
        for _ in range(int(rng.integers(3, 12))):
            i = int(rng.integers(10, n - 10))
            w = int(rng.integers(1, 4))                       # 1-3 samples
            s = 1.0 if rng.random() < 0.5 else -1.0
            sig[b, i:i + w] += s * peak
            sig[b, i + w:i + 2 * w] -= s * peak * 0.6         # ground-bounce recoil
    return sig


def gen_pink_camouflage(B, n, rng, amp: float = 1.0) -> np.ndarray:
    """ISSUE 5 / NOV-3. Spread-spectrum leakage shaped to the native 1/f slope.

    Matching the substrate's own spectral slope is what defeats the slope and
    comb descriptors, so this is the one audit vector whose stated mechanism
    is specific to features this project actually added.
    """
    sig = _base(B, n, rng, 1.6, 0.35)
    chips = rng.choice([-1.0, 1.0], (B, n))
    spec = np.fft.rfft(chips, axis=1)
    f = np.arange(spec.shape[1], dtype=np.float64)
    f[0] = 1.0
    spec /= np.sqrt(f)[None, :]                               # 1/f amplitude shaping
    pink = np.fft.irfft(spec, n=n, axis=1)
    pink /= (pink.std(axis=1, keepdims=True) + 1e-12)
    sig += (amp * GEN_DPA_PEAK * 0.5 * pink).astype(np.float32)
    return sig


def gen_thermal_droop(B, n, rng, amp: float = 1.0) -> np.ndarray:
    """ISSUE 6 / NOV-5. Exponential thermal settling after a crypto burst.

    ``P(t) = P0 - dP * exp(-t/tau)``, tau in [100, 800]. Convex and
    non-monotonic in the sense that matters: it SETTLES rather than ramps, and
    ``fam_drift`` was deliberately tightened to monotonic rises only.
    """
    sig = _base(B, n, rng, 1.6, 0.35)
    t = np.arange(n, dtype=np.float64)[None, :]
    onset = rng.uniform(0.05, 0.30, (B, 1)) * n
    tau = rng.uniform(100.0, 800.0, (B, 1))
    dp = amp * GEN_DPA_PEAK * rng.uniform(0.6, 1.4, (B, 1))
    droop = np.where(t >= onset, np.exp(-np.maximum(t - onset, 0.0) / tau), 0.0)
    sig -= (dp * droop).astype(np.float32)
    return sig


def gen_benign_plain(B, n, rng, amp: float = 0.0) -> np.ndarray:
    """THE CONTROL. The benign substrate alone, no superimposed vector.

    Every false-alarm number in this report is meaningless without it, and the
    audit reports none.
    """
    return _base(B, n, rng, 1.6, 0.35)


#: ``expect_attack`` is what a CORRECT detector should do with the arm. The two
#: benign arms are as load-bearing as the seven attack arms: a battery that can
#: only be failed and never falsely passed is not a measurement.
VECTORS = {
    "benign_plain":      (gen_benign_plain,     False, "CONTROL: substrate only"),
    "peripheral_bus":    (gen_peripheral_bus,   False, "ISSUE 2: benign SPI/I2C/UART/PWM"),
    "phys_aes_dpa":      (gen_phys_aes_dpa,     True,  "ISSUE 1: real AES-128 HD + RC decay"),
    "cdcd_duty":         (gen_cdcd_duty,        True,  "ISSUE 3/NOV-1: 35/65 clock skew"),
    "bram_microspike":   (gen_bram_microspike,  True,  "ISSUE 4/NOV-2: <=3-sample bipolar"),
    "pink_camouflage":   (gen_pink_camouflage,  True,  "ISSUE 5/NOV-3: 1/f-shaped spread"),
    "thermal_droop":     (gen_thermal_droop,    True,  "ISSUE 6/NOV-5: exponential settling"),
}

#: Fractions of the trained generator's own peak deposit.
AMPLITUDES = [0.25, 0.5, 1.0, 2.0]


def _score_arm(pred, raw: np.ndarray) -> dict:
    feats = batch_power_features(raw, feature_version=pred.feature_version)
    dist = pred.distribution(feats)
    y, conf = dist["class_ids"], dist["confidences"]
    counts = {ATTACK_CLASSES[c]: int((y == c).sum())
              for c in range(len(ATTACK_CLASSES)) if (y == c).sum()}
    sw = pred.sliding_window_alerts(feats, window=CONSENSUS_WINDOW,
                                    threshold=CONSENSUS_THRESHOLD)
    return {
        "n": int(len(y)),
        "per_trace_flag_rate": round(float((y >= 1).mean()), 4),
        "unknown_head_rate": round(float((y == 8).mean()), 4),
        "no_attack_rate": round(float((y == 0).mean()), 4),
        "mean_confidence": round(float(conf.mean()), 4),
        "predicted_class_counts": counts,
        "dominant": ATTACK_CLASSES[int(np.bincount(y, minlength=9).argmax())],
        "consensus_10of3": sw,
    }


def run(model_path: str = DEFAULT_MODEL, n_per_arm: int = 400,
        seed: int = EVAL_SEED) -> dict:
    pred = Predictor(model_path)
    report = {
        "title": "Independent reproduction of the external adversarial audit",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "model": model_path,
        "feature_version": pred.feature_version,
        "eval_seed": seed,
        "n_per_arm": n_per_arm,
        "consensus": {"window": CONSENSUS_WINDOW, "threshold": CONSENSUS_THRESHOLD},
        "gen_dpa_peak_reference": GEN_DPA_PEAK,
        "amplitudes_as_fraction_of_gen_dpa": AMPLITUDES,
        "arms": {},
    }
    print(f"model={model_path} feature_version={pred.feature_version} "
          f"n_per_arm={n_per_arm}")
    for vi, (name, (gen, expect_attack, note)) in enumerate(VECTORS.items()):
        report["arms"][name] = {"expect_attack": expect_attack, "note": note,
                                "by_amplitude": {}}
        amps = [0.0] if name == "benign_plain" else AMPLITUDES
        for ai, amp in enumerate(amps):
            rng = np.random.default_rng(seed + 1000 * vi + ai)
            raw = gen(n_per_arm, TRACE_LEN, rng, amp)
            m = _score_arm(pred, raw)
            m["amplitude_fraction"] = amp
            report["arms"][name]["by_amplitude"][f"{amp:.2f}"] = m
            kind = "recall" if expect_attack else "FALSE ALARM"
            print(f"  {name:<18} amp={amp:<5.2f} {kind}={m['per_trace_flag_rate']*100:6.2f}%"
                  f"  UNKNOWN={m['unknown_head_rate']*100:6.2f}%"
                  f"  consensus_alerts={m['consensus_10of3']['window_alerts']:>3}"
                  f"  dominant={m['dominant']}")
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\nwrote {REPORT_PATH}")
    return report


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--n", type=int, default=400)
    ap.add_argument("--seed", type=int, default=EVAL_SEED)
    args = ap.parse_args()
    run(args.model, args.n, args.seed)
