"""Side-channel feature engineering for the AI attack detector (Task 5.4).

Converts raw power / timing / EM traces into fixed-length feature vectors:

  * power  : 64 FFT bins + 8 DWT (db4) features + 8 statistical moments = 80
  * timing : 12 statistical features + 8 histogram bins                = 20
  * em     : 64 FFT bins + 8 spectral descriptors                      = 72

This module feeds directly into the CNN/LSTM classifier, so every feature is
guaranteed finite (NaN/Inf are scrubbed) and reproducible.
"""
from __future__ import annotations

import numpy as np
import pywt
import scipy.stats
from sklearn.preprocessing import StandardScaler

_EPS = 1e-12

POWER_DIM = 80
TIMING_DIM = 20
EM_DIM = 72


class FeatureExtractor:
    def __init__(self, sampling_rate: int = 1_000_000):
        self.sampling_rate = sampling_rate

    # ------------------------------ public --------------------------------- #
    def extract(self, trace, trace_type: str = "power") -> np.ndarray:
        """Extract a fixed-length feature vector from a trace object/array."""
        signal = self._as_signal(trace)
        if trace_type == "power":
            feats = np.concatenate([
                self._fft_features(signal, 64),
                self._dwt_features(signal),
                self._statistical_features(signal)[:8],
            ])
        elif trace_type == "timing":
            feats = np.concatenate([
                self._statistical_features(signal),       # 12
                self._histogram_features(signal, 8),      # 8
            ])
        elif trace_type == "em":
            feats = np.concatenate([
                self._fft_features(signal, 64),
                self._spectral_features(signal),          # 8
            ])
        else:
            raise ValueError(f"unknown trace_type: {trace_type!r}")
        feats = np.nan_to_num(feats, nan=0.0, posinf=0.0, neginf=0.0)
        return feats.astype(np.float32)

    # --------------------------- feature blocks ---------------------------- #
    def _fft_features(self, signal: np.ndarray, n_bins: int = 64) -> np.ndarray:
        """Magnitude spectrum binned into ``n_bins`` (normalised)."""
        mag = np.abs(np.fft.rfft(signal))
        if len(mag) == 0:
            return np.zeros(n_bins, dtype=np.float32)
        # aggregate the spectrum into n_bins equal bands (mean per band)
        idx = np.linspace(0, len(mag), n_bins + 1).astype(int)
        bins = np.array([mag[idx[i]:max(idx[i] + 1, idx[i + 1])].mean()
                         for i in range(n_bins)], dtype=np.float64)
        peak = bins.max()
        return (bins / (peak + _EPS)).astype(np.float32)

    def _dwt_features(self, signal: np.ndarray) -> np.ndarray:
        """db4 wavelet, 3 levels -> energy + Shannon entropy per sub-band (8)."""
        if len(signal) < 8:
            signal = np.pad(signal, (0, 8 - len(signal)))
        coeffs = pywt.wavedec(signal, "db4", level=3)  # [cA3, cD3, cD2, cD1]
        feats: list[float] = []
        for c in coeffs:
            c = np.asarray(c, dtype=np.float64)
            energy = float(np.sum(c ** 2))
            p = (c ** 2) / (np.sum(c ** 2) + _EPS)
            entropy = float(-np.sum(p * np.log2(p + _EPS)))
            feats.extend([np.log1p(energy), entropy])
        return np.array(feats[:8], dtype=np.float32)

    def _statistical_features(self, signal: np.ndarray) -> np.ndarray:
        """12 statistical / shape features used for power & timing traces."""
        x = np.asarray(signal, dtype=np.float64)
        mean = float(np.mean(x))
        std = float(np.std(x))
        rms = float(np.sqrt(np.mean(x ** 2)))
        peak = float(np.max(np.abs(x)))
        abs_mean = float(np.mean(np.abs(x))) + _EPS
        crest = peak / (rms + _EPS)
        shape = rms / abs_mean
        impulse = peak / abs_mean
        margin = peak / (float(np.mean(np.sqrt(np.abs(x)))) ** 2 + _EPS)
        snr = self._compute_snr(x)
        thd = self._compute_thd(x)
        return np.array([
            mean, std,
            float(scipy.stats.skew(x)) if std > 0 else 0.0,
            float(scipy.stats.kurtosis(x)) if std > 0 else 0.0,
            rms, peak, crest, shape, impulse, margin, snr, thd,
        ], dtype=np.float32)

    def _histogram_features(self, signal: np.ndarray, n_bins: int = 8) -> np.ndarray:
        """Normalised histogram of the signal (probability per bin)."""
        x = np.asarray(signal, dtype=np.float64)
        hist, _ = np.histogram(x, bins=n_bins)
        total = hist.sum()
        return (hist / (total + _EPS)).astype(np.float32)

    def _spectral_features(self, signal: np.ndarray) -> np.ndarray:
        """8 spectral descriptors for EM traces."""
        x = np.asarray(signal, dtype=np.float64)
        mag = np.abs(np.fft.rfft(x))
        freqs = np.fft.rfftfreq(len(x), 1.0 / self.sampling_rate)
        msum = mag.sum() + _EPS
        prob = mag / msum
        centroid = float(np.sum(freqs * prob))
        spread = float(np.sqrt(np.sum(((freqs - centroid) ** 2) * prob)))
        # spectral roll-off (85% energy)
        cum = np.cumsum(mag)
        rolloff_idx = int(np.searchsorted(cum, 0.85 * cum[-1])) if cum[-1] > 0 else 0
        rolloff = float(freqs[min(rolloff_idx, len(freqs) - 1)])
        flatness = float(np.exp(np.mean(np.log(mag + _EPS))) / (np.mean(mag) + _EPS))
        entropy = float(-np.sum(prob * np.log2(prob + _EPS)))
        peak_idx = int(np.argmax(mag))
        peak_freq = float(freqs[peak_idx])
        peak_amp = float(mag[peak_idx] / msum)
        bandwidth = spread * 2.0
        return np.array([centroid, spread, rolloff, flatness, entropy,
                         peak_freq, peak_amp, bandwidth], dtype=np.float32)

    # ------------------------------ helpers -------------------------------- #
    def _compute_snr(self, signal: np.ndarray) -> float:
        """Signal-to-noise ratio (dB): power of mean vs power of residual."""
        x = np.asarray(signal, dtype=np.float64)
        sig_power = float(np.mean(x) ** 2)
        noise_power = float(np.var(x))
        if noise_power < _EPS:
            return 0.0
        return float(10.0 * np.log10((sig_power + _EPS) / noise_power))

    def _compute_thd(self, signal: np.ndarray) -> float:
        """Total harmonic distortion proxy from the magnitude spectrum."""
        mag = np.abs(np.fft.rfft(np.asarray(signal, dtype=np.float64)))
        if len(mag) < 3:
            return 0.0
        fundamental = float(np.max(mag[1:])) + _EPS
        harmonics = float(np.sqrt(np.sum(mag[2:] ** 2)))
        return float(harmonics / fundamental)

    def normalize(self, features: np.ndarray) -> np.ndarray:
        """StandardScaler normalisation of a feature vector (per-feature axis)."""
        feats = np.asarray(features, dtype=np.float64).reshape(-1, 1)
        scaled = StandardScaler().fit_transform(feats).ravel()
        return np.nan_to_num(scaled, nan=0.0, posinf=0.0, neginf=0.0).astype(np.float32)

    # --------------------------- batch helper ------------------------------ #
    def batch_extract(self, traces, trace_type: str = "power") -> np.ndarray:
        return np.vstack([self.extract(t, trace_type) for t in traces])

    # ----------------------------- internals ------------------------------- #
    @staticmethod
    def _as_signal(trace) -> np.ndarray:
        if hasattr(trace, "samples"):
            return np.asarray(trace.samples, dtype=np.float64)
        return np.asarray(trace, dtype=np.float64)
