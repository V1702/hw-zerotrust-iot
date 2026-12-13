"""Shared operating-characteristic (OC) primitives for the R3 re-verification pre-regs (C-09, #30).

Pure functions, no I/O. SW-SYNTHETIC: every probability here is a planted-effect or binomial figure, never a board result.
"""
from __future__ import annotations

import numpy as np
from scipy.stats import binom

from vlsi.r3.host.prereg_oc_r3 import cp  # re-exported on purpose: one exact-bound implementation

__all__ = ["cp", "zero_miss_n", "k_max", "all_pass_oc", "binom_pass", "block_bootstrap_counts", "runnable"]


def zero_miss_n(bar: float, upper: bool) -> int:
    """Smallest n at which zero failures (upper=True: CP95 upper <= bar) or n/n successes (upper=False: CP95 lower >= bar)
    reach the bar. Both are one-sided 97.5 % of the two-sided CP95."""
    if not 0.0 < bar < 1.0:
        raise ValueError(f"bar must be in (0, 1): {bar}")
    n = 1
    while (cp(0, n)[1] > bar) if upper else (cp(n, n)[0] < bar):
        n += 1
    return n


def k_max(n: int, p_bar: float) -> int:
    """Largest k with cp(k, n)[1] <= p_bar, or -1 if even k = 0 misses the bar (n too small to ever pass)."""
    k = -1
    while k + 1 <= n and cp(k + 1, n)[1] <= p_bar:
        k += 1
    return k


def all_pass_oc(n: int, p_fail: float) -> float:
    """P(all n independent trials pass) when each fails with p_fail."""
    return float((1.0 - p_fail) ** n)


def binom_pass(n: int, kmax: int, p: float) -> float:
    """P(at most kmax events in n independent minutes) at per-minute event rate p."""
    return float(binom.cdf(kmax, n, p)) if kmax >= 0 else 0.0


def block_bootstrap_counts(flags: np.ndarray, block: int, n_out: int, n_sim: int, rng) -> np.ndarray:
    """Event counts of n_sim resampled n_out-length series, by circular moving-block bootstrap of a 0/1 series.
    Keeps minute-to-minute clustering that the independent-binomial OC ignores."""
    f = np.asarray(flags, float)
    if f.ndim != 1 or f.size < block or block < 1:
        raise ValueError(f"need a 1-D series at least one block long: size {f.size}, block {block}")
    if not np.isfinite(f).all():
        raise ValueError("flags contain NaN or inf")
    n_blk = -(-n_out // block)
    starts = rng.integers(0, f.size, size=(n_sim, n_blk))
    idx = (starts[:, :, None] + np.arange(block)[None, None, :]) % f.size
    return f[idx].reshape(n_sim, -1)[:, :n_out].sum(axis=1)


def runnable(p_min: float, p_null: float, bar_min: float = 0.90, bar_null: float = 0.05) -> bool:
    """RUNNABLE iff the gate can reasonably pass (P(PASS | registered minimum effect) >= bar_min) and can fail
    (P(PASS | null) <= bar_null). A NaN figure is never runnable."""
    return bool(p_min >= bar_min and p_null <= bar_null)
