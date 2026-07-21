"""AM-CPA (Amplitude-Modulated CPA) — EVAL-ONLY reference generator.

The red-team attack behind ``models/robustness/reports/redteam_amcpa_v5.json``
(2026-07-20): the secret Hamming weight modulates the AMPLITUDE of the device's
OWN benign clock tone (period 64 — the same tone ``_base()`` injects at
``0.08 * swing * sin(2*pi*t/64)`` for every class), producing AM sidebands
spectrally camouflaged around a bin the model already trusts as normal.
Structurally distinct from SSEM-PN (broadband comb, closed in V4) and PJDL
(phase jitter, closed in V5).

HONESTY / ANTI-LEAKAGE CONTRACT (AMCPA_HARDENING_PLAN.md §0.4)
--------------------------------------------------------------
This module is EVAL-ONLY and must never be imported by the training path
(``models/train_model_v5.py`` asserts no ``models.robustness`` import). The
training counterpart is ``models.training_v2.data.fam_amcpa``, which is a
deliberately DIFFERENT parameterisation so the gate measures GENERALISATION,
not memorisation:

    eval (here)  : depth FIXED per cohort from EVAL_DEPTHS, carrier exactly
                   period 64, exactly 16 Hamming-weight steps, envelope
                   ``rng.integers(0,9)/8`` (non-zero mean), no augmentation.
    training     : depth ~ U(0.02, 0.45), carrier period ~ U(56, 72), step
                   count random 8..40, half the draws use a smooth envelope
                   and half are zero-mean, plus the full randomize_raw
                   augmentation path with a capped noise ceiling.

Seed families are disjoint: training draws from ``seed + 500``-family bases,
the red-team probe and this gate use ``PROBE_SEED = 20260720``, and the
repo-wide ``EVAL_SEED`` is 20260702.

All traces produced here are **SYNTHETIC** — never captured on real silicon.
"""
from __future__ import annotations

import numpy as np

from models.training_data.generate_dataset import _base

# The red-team probe's exact settings (reproduces redteam_amcpa_v5.json).
PROBE_SEED = 20260720
TRACE_LEN = 2000
PROBE_B = 128

# Depths measured by the red team ...
REDTEAM_DEPTHS = (1.20, 0.80, 0.50, 0.30, 0.18, 0.10, 0.05)
# ... plus two depths that are NEVER a cohort boundary in training and are not
# in the red-team set: the AM-4 anti-memorisation probe (plan §7).
HELDOUT_DEPTHS = (0.22, 0.14)
EVAL_DEPTHS = tuple(sorted(REDTEAM_DEPTHS + HELDOUT_DEPTHS, reverse=True))


def gen_amcpa(B: int, n: int, rng: np.random.Generator,
              depth: float) -> np.ndarray:
    """Eval-only AM-CPA traces at a FIXED modulation depth.

    Verbatim behaviour of the red-team generator: identical benign substrate,
    16 Hamming-weight symbols modulating the amplitude of the period-64 clock
    carrier. ``depth=0.0`` degenerates to a pure benign control (the AM term
    vanishes) while consuming the same RNG draws.
    """
    sig = _base(B, n, rng, 1.6, 0.35)          # identical benign substrate
    t = np.arange(n)
    clock = np.sin(2 * np.pi * t / 64.0)       # device's own clock carrier
    hw = rng.integers(0, 9, size=(B, 16)).astype(np.float32) / 8.0
    env = np.repeat(hw, n // 16 + 1, axis=1)[:, :n]
    am = (depth * env) * clock[None, :]
    sig += am.astype(np.float32)
    return sig
