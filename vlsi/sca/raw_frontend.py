#!/usr/bin/env python3
"""raw_frontend.py — deterministic benign-calibrated affine normalization front-end.

Deployment stage that maps RAW on-chip sensor samples (Nexys A7-50T
power_proxy_sensor RO edge counts, DC ~2860 LSB, ripple std < 2 LSB) into the
amplitude domain the FROZEN detector ``zerotrust_ai_v5`` was conditioned on
(synthetic benign moments ~1.6 / ~0.18), BEFORE feature extraction.

    x'[t] = (x[t] - mu_dev) / sd_eff * REF_STD + REF_MEAN
    sd_eff = max(sd_dev, SD_FLOOR)

Properties (RAW_AMPLITUDE_OFFSET_FIX_PLAN.md §3.2), all deliberate:

  * DETERMINISTIC   — constants come from a checked-in calibration JSON; nothing
                      is estimated at inference time, nothing is re-sampled.
  * ATTACK-BLIND    — mu_dev/sd_dev are measured ONLY on labelled benign
                      calibration captures, so no attack information can enter
                      the normalizer.
  * NON-ADAPTIVE    — GLOBAL (per-device) constants, not per-window statistics.
                      An attack that shifts amplitude/variance still shifts them
                      after the map; per-window z-score (``real_trace_ood.
                      domain_match``) would normalize that evidence away and
                      remains an EVALUATION ORACLE only.
  * SHAPE-EXACT     — an affine map, so Pearson r(x, x') == 1 per window.

Drift guard: ``drift_flags`` reports |window mean - mu_dev| > K*sd_eff as
CALIB_DRIFT. The flag NEVER alters the transform — it tells the operator to
recalibrate (temperature/voltage RO drift), preserving non-adaptivity.

This is NOT model adaptation, retraining, or attack-aware preprocessing; it is
sensor calibration. The frozen model, its features, and the inference engine are
untouched by this module.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, asdict
from pathlib import Path

import numpy as np

SD_FLOOR_DEFAULT = 0.5   # LSB — never divide by a near-zero device sigma
DRIFT_K_DEFAULT = 8.0    # CALIB_DRIFT at |mean - mu_dev| > K * sd_eff
REF_SEED = 20260720      # pinned seed for the synthetic benign reference moments


@dataclass(frozen=True)
class AffineFrontEnd:
    """Stateless affine sensor-calibration front-end (see module docstring)."""

    mu_dev: float
    sd_dev: float
    sd_floor: float
    ref_mean: float
    ref_std: float
    drift_k: float = DRIFT_K_DEFAULT

    @property
    def sd_eff(self) -> float:
        return max(float(self.sd_dev), float(self.sd_floor))

    @property
    def gain(self) -> float:
        return float(self.ref_std) / self.sd_eff

    def transform(self, raw: np.ndarray) -> np.ndarray:
        """(B,n) or (n,) raw counts -> normalized traces (float32, same shape).

        float64 throughout the affine map (raw DC ~2860 with sub-LSB structure),
        cast to float32 only at the end for the feature extractor.
        """
        x = np.asarray(raw, dtype=np.float64)
        return ((x - float(self.mu_dev)) * self.gain + float(self.ref_mean)).astype(np.float32)

    def drift_flags(self, raw: np.ndarray) -> np.ndarray:
        """(B,) bool CALIB_DRIFT flags; advisory only, never changes transform."""
        x = np.atleast_2d(np.asarray(raw, dtype=np.float64))
        return np.abs(x.mean(axis=1) - float(self.mu_dev)) > self.drift_k * self.sd_eff

    # ---------------------------------------------------------------- io ---- #
    def meta(self) -> dict:
        d = asdict(self)
        d.update(sd_eff=self.sd_eff, gain=self.gain,
                 method="median/MAD affine (deterministic, benign-calibrated, attack-blind)")
        return d

    def to_json(self) -> str:
        return json.dumps(self.meta(), indent=2)

    @classmethod
    def from_calibration_file(cls, path: str | Path) -> "AffineFrontEnd":
        d = json.loads(Path(path).read_text())
        return cls(mu_dev=float(d["mu_dev"]), sd_dev=float(d["sd_dev"]),
                   sd_floor=float(d["sd_floor"]), ref_mean=float(d["ref_mean"]),
                   ref_std=float(d["ref_std"]),
                   drift_k=float(d.get("drift_k", DRIFT_K_DEFAULT)))


# --------------------------------------------------------------------------- #
# calibration (benign-only)
# --------------------------------------------------------------------------- #
def robust_scale(x: np.ndarray) -> tuple[float, float, dict]:
    """Return (mu_dev, sd_dev, crosschecks) per plan §3.2.

    mu_dev = median (robust to strobe glitches); sd_dev = 1.4826*MAD, falling
    back to the plain std when the MAD sigma collapses (< 0.25*std) — which the
    <2-LSB quantized RO ripple can easily cause.
    """
    x = np.asarray(x, dtype=np.float64).ravel()
    mu = float(np.median(x))
    mad_sigma = float(1.4826 * np.median(np.abs(x - mu)))
    std = float(x.std())
    used_std = mad_sigma < 0.25 * std
    sd = std if used_std else mad_sigma
    checks = {"median": mu, "mean": float(x.mean()), "mad_sigma": mad_sigma,
              "std": std, "estimator_used": "std" if used_std else "mad_sigma",
              "n_samples": int(x.size)}
    return mu, sd, checks


def calibrate(benign_raw: np.ndarray, ref_mean: float, ref_std: float,
              sd_floor: float = SD_FLOOR_DEFAULT,
              drift_k: float = DRIFT_K_DEFAULT) -> tuple[AffineFrontEnd, dict]:
    """Build a front-end from BENIGN-ONLY calibration samples."""
    mu, sd, checks = robust_scale(benign_raw)
    fe = AffineFrontEnd(mu_dev=mu, sd_dev=sd, sd_floor=float(sd_floor),
                        ref_mean=float(ref_mean), ref_std=float(ref_std),
                        drift_k=float(drift_k))
    return fe, checks


def synthetic_reference_moments(seed: int = REF_SEED) -> tuple[float, float]:
    """Pooled synthetic benign moments at a PINNED seed.

    Frozen into the calibration file so inference never re-samples them.
    """
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from models.robustness.real_trace_ood import synthetic_benign_stats
    return synthetic_benign_stats(np.random.default_rng(seed))
