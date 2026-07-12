#!/usr/bin/env python3
"""Generate the labelled side-channel training dataset (Task 5.5).

Synthesises power-domain traces for 8 attack classes, extracts 80-dim power
feature vectors (64 FFT + 8 DWT-db4 + 8 statistical — matching
``core.sidechannel.feature_extractor.FeatureExtractor`` for ``trace_type=power``),
splits 70/15/15 and writes ``models/training_data/processed/dataset.h5``.

Feature extraction is *vectorised over batches* (pywt ``axis=1`` + vectorised
FFT/stats) so 200k+ traces are produced in a couple of minutes instead of ~15.

Usage:
    python models/training_data/generate_dataset.py [--per-class N] [--dur-ms D]
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import h5py
import numpy as np
import pywt
import scipy.stats

_EPS = 1e-12

CLASS_NAMES = [
    "NO_ATTACK",                    # 0
    "SIMPLE_POWER_ANALYSIS",        # 1
    "DIFFERENTIAL_POWER_ANALYSIS",  # 2
    "TIMING_ATTACK",                # 3
    "EM_ATTACK",                    # 4
    "FAULT_INJECTION",              # 5
    "CACHE_TIMING_ATTACK",          # 6
    "COMBINED_ATTACK",              # 7
]
N_CLASSES = len(CLASS_NAMES)
FEATURE_DIM = 80
# feature_version=2 appends 8 energy/colour-preserving spectral descriptors that
# the peak-normalised FFT front-end discards (V4 broadband-hardening, RC-A/RC-B).
FEATURE_DIM_V2 = 88


# --------------------------------------------------------------------------- #
# Vectorised raw-trace simulation  (each returns float32 (B, n))
# --------------------------------------------------------------------------- #
def _base(B: int, n: int, rng: np.random.Generator, base: float, swing: float) -> np.ndarray:
    t = np.arange(n)
    clock = 0.08 * swing * np.sin(2 * np.pi * t / 64.0)
    harmonic = 0.04 * swing * np.sin(2 * np.pi * t / 17.0)
    sig = base + clock + harmonic
    sig = np.broadcast_to(sig, (B, n)).copy()
    sig += rng.normal(0.0, swing * 0.5, (B, n))
    return sig.astype(np.float32)


def gen_normal(B, n, rng):
    return _base(B, n, rng, 1.6, 0.35)


def gen_spa(B, n, rng):
    sig = _base(B, n, rng, 2.1, 0.45)
    bits = rng.integers(0, 2, size=(B, 64))
    step = max(1, n // 65)
    for i in range(64):
        idx = (i + 1) * step
        if idx + step >= n:
            break
        sig[:, idx:idx + step // 2] += 0.6
        mult = bits[:, i].astype(np.float32) * 1.1
        sig[:, idx + step // 2:idx + step] += mult[:, None]
    return sig


def gen_dpa(B, n, rng):
    sig = _base(B, n, rng, 1.6, 0.35)
    width = max(2, n // 200)
    for i in range(16):
        idx = int((i + 0.5) * n / 16)
        end = min(n, idx + width)
        hw = rng.integers(0, 9, size=B).astype(np.float32)        # Hamming weight 0..8
        sig[:, idx:end] += (0.15 * hw)[:, None] * rng.normal(1.0, 0.05, (B, end - idx))
    return sig


def gen_timing(B, n, rng):
    sig = _base(B, n, rng, 1.5, 0.30)
    t = np.arange(n)
    # data-dependent periodic latency jitter (square-wave gated tone)
    gate = np.sign(np.sin(2 * np.pi * t / 250.0))
    jitter = 0.3 * np.sin(2 * np.pi * t / 7.0) * gate
    phase = rng.uniform(0, 2 * np.pi, (B, 1))
    sig += (jitter[None, :] * np.cos(phase)).astype(np.float32)
    return sig


def gen_em(B, n, rng):
    sig = _base(B, n, rng, 1.6, 0.35)
    t = np.arange(n)
    tone = 0.4 * np.sin(2 * np.pi * t / 12.7)        # narrowband EM coupling
    amp = rng.uniform(0.6, 1.0, (B, 1))
    sig += (amp * tone[None, :]).astype(np.float32)
    return sig


def gen_fault(B, n, rng):
    sig = _base(B, n, rng, 1.6, 0.35)
    gw = max(3, n // 500)
    pos = rng.integers(n // 4, max(n // 4 + 1, 3 * n // 4), size=B)
    rows = np.arange(B)
    for k in range(gw):
        sig[rows, np.minimum(pos + k, n - 1)] -= 2.5
        sig[rows, np.minimum(pos + gw + k, n - 1)] += 1.8
    return sig


def gen_cache(B, n, rng):
    sig = _base(B, n, rng, 1.4, 0.25)
    # bimodal plateaus: random "hot" windows raised, mimicking hit/miss bursts
    n_bursts = 8
    bw = max(2, n // 64)
    for _ in range(n_bursts):
        start = rng.integers(0, max(1, n - bw), size=B)
        level = rng.choice([0.0, 1.5], size=B).astype(np.float32)
        rows = np.arange(B)
        for k in range(bw):
            sig[rows, np.minimum(start + k, n - 1)] += level
    return sig


def gen_combined(B, n, rng):
    sig = gen_spa(B, n, rng)
    t = np.arange(n)
    sig += (0.3 * np.sin(2 * np.pi * t / 12.7))[None, :].astype(np.float32)   # EM tone
    gw = max(3, n // 500)
    pos = rng.integers(n // 4, max(n // 4 + 1, 3 * n // 4), size=B)
    rows = np.arange(B)
    for k in range(gw):
        sig[rows, np.minimum(pos + k, n - 1)] -= 2.0
    return sig


GENERATORS = [gen_normal, gen_spa, gen_dpa, gen_timing,
              gen_em, gen_fault, gen_cache, gen_combined]


# --------------------------------------------------------------------------- #
# Vectorised 80-dim power feature extraction over a batch
# --------------------------------------------------------------------------- #
def _spectral_extra_features(mag: np.ndarray) -> np.ndarray:
    """8 energy/colour-preserving descriptors from the rfft magnitude (B, F).

    These are exactly the cues the peak-normalised 64-bin FFT throws away and
    that a spread-spectrum comb under 1/f camouflage needs to be separable
    (V4 hardening RC-A/RC-B). All are scale-robust EXCEPT total_log_energy,
    which is intentionally the one absolute-energy channel (the LayerNorm input
    normaliser is per-step, so relative differences within a trace survive)."""
    B, F = mag.shape
    psd = mag ** 2
    total_energy = psd.sum(axis=1)                       # Σ|FFT|²
    total_log_energy = np.log1p(total_energy)
    psd_n = psd / (total_energy[:, None] + _EPS)         # normalised PSD (sums 1)

    # spectral flatness: geo-mean / arith-mean of PSD (white≈1, tonal/comb≪1)
    log_psd = np.log(psd + _EPS)
    geo = np.exp(log_psd.mean(axis=1))
    arith = psd.mean(axis=1) + _EPS
    flatness = geo / arith

    # spectral slope: log-log PSD regression slope (1/f pink < 0, white ≈ 0)
    k = np.arange(1, F + 1, dtype=np.float64)
    lx = np.log(k)
    ly = np.log(psd + _EPS)
    lx_c = lx - lx.mean()
    ly_c = ly - ly.mean(axis=1, keepdims=True)
    slope = (ly_c * lx_c[None, :]).sum(axis=1) / ((lx_c ** 2).sum() + _EPS)

    # spectral centroid + spread (normalised bin index 0..1)
    idx = np.linspace(0.0, 1.0, F)
    centroid = (psd_n * idx[None, :]).sum(axis=1)
    spread = np.sqrt((psd_n * (idx[None, :] - centroid[:, None]) ** 2).sum(axis=1))

    # low/mid/high band-energy ratios (2 independent dims: low, high)
    e3 = edges3 = np.linspace(0, F, 4).astype(int)
    low = psd_n[:, e3[0]:max(e3[0] + 1, e3[1])].sum(axis=1)
    high = psd_n[:, e3[2]:max(e3[2] + 1, e3[3])].sum(axis=1)

    # spectral comb score: peak of PSD autocorrelation at nonzero lag — an
    # evenly-spaced comb makes the PSD self-similar under a lag shift
    pc = psd_n - psd_n.mean(axis=1, keepdims=True)
    ac = np.empty(B, dtype=np.float64)
    denom = (pc ** 2).sum(axis=1) + _EPS
    lags = np.arange(2, min(F, 40))
    best = np.zeros(B)
    for L in lags:
        c = (pc[:, :-L] * pc[:, L:]).sum(axis=1) / denom
        best = np.maximum(best, c)
    ac = best

    return np.stack([total_log_energy, flatness, slope, centroid, spread,
                     low, high, ac], axis=1)


def batch_power_features(X: np.ndarray, feature_version: int = 1) -> np.ndarray:
    B, n = X.shape
    Xd = X.astype(np.float64)

    # --- 64 FFT bins (mean magnitude per band, peak-normalised) ---
    mag = np.abs(np.fft.rfft(Xd, axis=1))
    edges = np.linspace(0, mag.shape[1], 65).astype(int)
    fft_bins = np.empty((B, 64), dtype=np.float64)
    for i in range(64):
        lo, hi = edges[i], max(edges[i] + 1, edges[i + 1])
        fft_bins[:, i] = mag[:, lo:hi].mean(axis=1)
    fft_bins /= (fft_bins.max(axis=1, keepdims=True) + _EPS)

    # --- 8 DWT db4 (energy + entropy per sub-band) ---
    coeffs = pywt.wavedec(Xd, "db4", level=3, axis=1)   # [cA3, cD3, cD2, cD1]
    dwt_cols = []
    for c in coeffs:
        e = np.sum(c ** 2, axis=1)
        p = (c ** 2) / (e[:, None] + _EPS)
        entropy = -np.sum(p * np.log2(p + _EPS), axis=1)
        dwt_cols.append(np.log1p(e))
        dwt_cols.append(entropy)
    dwt = np.stack(dwt_cols, axis=1)

    # --- 8 statistical moments ---
    mean = Xd.mean(axis=1)
    std = Xd.std(axis=1)
    rms = np.sqrt((Xd ** 2).mean(axis=1))
    peak = np.abs(Xd).max(axis=1)
    abs_mean = np.abs(Xd).mean(axis=1) + _EPS
    crest = peak / (rms + _EPS)
    shape = rms / abs_mean
    skew = scipy.stats.skew(Xd, axis=1)
    kurt = scipy.stats.kurtosis(Xd, axis=1)
    stats = np.stack([mean, std, skew, kurt, rms, peak, crest, shape], axis=1)

    cols = [fft_bins, dwt, stats]
    if feature_version >= 2:
        # append the 8 energy/colour-preserving spectral descriptors (V4)
        cols.append(_spectral_extra_features(mag))
    feats = np.concatenate(cols, axis=1)
    return np.nan_to_num(feats, nan=0.0, posinf=0.0, neginf=0.0).astype(np.float32)


# --------------------------------------------------------------------------- #
# Dataset assembly
# --------------------------------------------------------------------------- #
def generate(per_class: int, dur_ms: float, sampling_rate: int,
             batch: int, seed: int) -> tuple[np.ndarray, np.ndarray]:
    n = max(256, int(round(dur_ms / 1000.0 * sampling_rate)))
    rng = np.random.default_rng(seed)
    total = per_class * N_CLASSES
    X = np.empty((total, FEATURE_DIM), dtype=np.float32)
    y = np.empty(total, dtype=np.int64)
    row = 0
    for cls, gen in enumerate(GENERATORS):
        t0 = time.time()
        done = 0
        while done < per_class:
            b = min(batch, per_class - done)
            raw = gen(b, n, rng)
            X[row:row + b] = batch_power_features(raw)
            y[row:row + b] = cls
            row += b
            done += b
        print(f"  class {cls} {CLASS_NAMES[cls]:<28} {per_class} traces "
              f"({time.time() - t0:.1f}s)")
    return X, y


def stratified_split(X, y, seed):
    rng = np.random.default_rng(seed)
    idx_tr, idx_va, idx_te = [], [], []
    for cls in range(N_CLASSES):
        idx = np.where(y == cls)[0]
        rng.shuffle(idx)
        n = len(idx)
        a, b = int(0.70 * n), int(0.85 * n)
        idx_tr.append(idx[:a]); idx_va.append(idx[a:b]); idx_te.append(idx[b:])
    tr = np.concatenate(idx_tr); va = np.concatenate(idx_va); te = np.concatenate(idx_te)
    rng.shuffle(tr); rng.shuffle(va); rng.shuffle(te)
    return (X[tr], y[tr]), (X[va], y[va]), (X[te], y[te])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-class", type=int, default=25_000,
                    help="traces per class (default 25000 -> 200k total; "
                         "use 50000 for the full 400k spec)")
    ap.add_argument("--dur-ms", type=float, default=2.0)
    ap.add_argument("--sampling-rate", type=int, default=1_000_000)
    ap.add_argument("--batch", type=int, default=5_000)
    ap.add_argument("--seed", type=int, default=1337)
    ap.add_argument("--out", type=str,
                    default="models/training_data/processed/dataset.h5")
    args = ap.parse_args()

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)

    print(f"Generating {args.per_class * N_CLASSES} traces "
          f"({args.per_class}/class, {N_CLASSES} classes)...")
    t0 = time.time()
    X, y = generate(args.per_class, args.dur_ms, args.sampling_rate,
                    args.batch, args.seed)
    (Xtr, ytr), (Xva, yva), (Xte, yte) = stratified_split(X, y, args.seed)

    with h5py.File(out, "w") as f:
        for name, arr in [("X_train", Xtr), ("y_train", ytr),
                          ("X_val", Xva), ("y_val", yva),
                          ("X_test", Xte), ("y_test", yte)]:
            f.create_dataset(name, data=arr, compression="gzip", compression_opts=4)
        f.attrs["class_names"] = json.dumps(CLASS_NAMES)
        f.attrs["feature_dim"] = FEATURE_DIM
        f.attrs["n_classes"] = N_CLASSES
        f.attrs["feature_layout"] = "64 FFT + 8 DWT(db4) + 8 stats"

    # ---- reports ----
    uniq, counts = np.unique(ytr, return_counts=True)
    dist = {CLASS_NAMES[int(c)]: int(n) for c, n in zip(uniq, counts)}
    report = {
        "total_samples": int(len(y)),
        "splits": {"train": int(len(ytr)), "val": int(len(yva)), "test": int(len(yte))},
        "train_label_distribution": dist,
        "min_class_pct": round(float(counts.min() / counts.sum() * 100), 2),
        "feature_stats": {
            "mean": float(np.mean(Xtr)),
            "std": float(np.std(Xtr)),
            "min": float(np.min(Xtr)),
            "max": float(np.max(Xtr)),
            "all_finite": bool(np.all(np.isfinite(X))),
        },
        "elapsed_s": round(time.time() - t0, 1),
    }
    report_path = out.parent / "dataset_report.json"
    report_path.write_text(json.dumps(report, indent=2))

    print(f"\nSaved {out} ({out.stat().st_size / 1e6:.1f} MB) in {report['elapsed_s']}s")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
