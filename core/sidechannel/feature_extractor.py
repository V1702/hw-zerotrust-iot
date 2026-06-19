"""FFT + DWT + statistical feature engineering for CNN-LSTM input."""
from __future__ import annotations
import numpy as np
import scipy.stats
from loguru import logger


class FeatureExtractor:
    FEATURE_DIM = 256

    def __init__(self, sampling_hz: int = 1_000_000, window_size: int = 10_000):
        self.sampling_hz = sampling_hz
        self.window_size = window_size

    def extract(self, trace: np.ndarray) -> np.ndarray:
        """Return fixed-dim feature vector combining FFT, statistical, and DWT features."""
        fft_feats = self._fft_features(trace, n=64)
        stat_feats = self._statistical_features(trace)
        dwt_feats = self._dwt_features(trace, n=64)
        # Temporal segments (mean of 4 quarters)
        q = len(trace) // 4
        seg_feats = np.array([trace[i*q:(i+1)*q].mean() for i in range(4)], dtype=np.float32)

        combined = np.concatenate([fft_feats, stat_feats, dwt_feats, seg_feats])
        # Pad or truncate to FEATURE_DIM
        if len(combined) < self.FEATURE_DIM:
            combined = np.pad(combined, (0, self.FEATURE_DIM - len(combined)))
        return combined[:self.FEATURE_DIM].astype(np.float32)

    def _fft_features(self, trace: np.ndarray, n: int = 64) -> np.ndarray:
        fft_mag = np.abs(np.fft.rfft(trace))
        # Take top-n magnitudes
        top_n = np.sort(fft_mag)[-n:][::-1]
        return (top_n / (np.max(top_n) + 1e-9)).astype(np.float32)

    def _statistical_features(self, trace: np.ndarray) -> np.ndarray:
        return np.array([
            trace.mean(), trace.std(), trace.min(), trace.max(),
            np.median(trace), scipy.stats.skew(trace), scipy.stats.kurtosis(trace),
            np.percentile(trace, 25), np.percentile(trace, 75),
            np.sum(np.diff(np.sign(trace - trace.mean())) != 0) / len(trace),
        ], dtype=np.float32)

    def _dwt_features(self, trace: np.ndarray, n: int = 64) -> np.ndarray:
        # Simple Haar wavelet decomposition (no pywavelets dependency)
        coeffs = trace.copy().astype(np.float32)
        result = []
        level = 0
        while len(coeffs) > 1 and level < 5:
            if len(coeffs) % 2:           # Haar needs an even length per level
                coeffs = coeffs[:-1]
            approx = (coeffs[::2] + coeffs[1::2]) / 2
            detail = (coeffs[::2] - coeffs[1::2]) / 2
            result.extend([detail.mean(), detail.std(), np.abs(detail).max()])
            coeffs = approx
            level += 1
        result.extend([coeffs.mean(), coeffs.std()])
        out = np.array(result, dtype=np.float32)
        if len(out) < n:
            out = np.pad(out, (0, n - len(out)))
        return out[:n]

    def batch_extract(self, traces: np.ndarray) -> np.ndarray:
        return np.vstack([self.extract(t) for t in traces])
