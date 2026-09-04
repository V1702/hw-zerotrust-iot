"""Impulse repair as a deployment flag (red-team 2026-09-04, blocker 1).

WHAT THIS FIXES, AND WHAT IT DOES NOT
=====================================
The v6 training corpus draws EVERY capture residual from ``rng.normal``. There
is no impulsive, heavy-tailed or shot-noise residual anywhere in it — the one
coloured option (``data._pink_noise``) is pink but still Gaussian-marginal. The
detector consequently learned *"a Gaussian residual means benign"*, and the
red-team measured the cost with noise POWER held constant and only the noise
SHAPE changed (``RED_TEAM_V6_PRODUCTION_READINESS_AUDIT.md`` §2.1):

    excess kurtosis 0.22  ->   0.8 % per-trace,   0.0 % 10:3 consensus FP
    excess kurtosis 0.93  ->  36.4 % per-trace,  81.0 % 10:3 consensus FP
    excess kurtosis 2.53  ->  97.8 % per-trace,  99.6 % 10:3 consensus FP

Impulsive noise is the ordinary condition of an industrial capture chain (ESD,
contactor and relay transients, PWM/motor EMI, a noisy neighbour on the rail),
so this was a benign-side deployment blocker needing no adversary at all.

This module repairs the CAPTURE, not the model. It is the same class of thing as
``vlsi/sca/raw_frontend.AffineFrontEnd``: a deterministic, attack-blind,
label-free pre-feature stage. No weights, no features, no thresholds inside the
model are touched, and the model artefacts keep their frozen md5s.

    ZT_DESPECKLE="6:2"    # Hampel k = 6 robust sigmas, repair runs of <= 2
    ZT_DESPECKLE="on"     # same as the pinned default DEFAULT_K:DEFAULT_MAX_RUN
    ZT_DESPECKLE=         # <-- UNSET IS THE DEFAULT AND THE ROLLBACK

WHY A RUN-LENGTH GUARD IS THE WHOLE DESIGN
==========================================
A plain Hampel/clip filter would close the blocker and simultaneously destroy
the FAULT class, because **a FAULT attack is also an impulse**: ``gen_fault``
writes a bipolar pair ``gw = n // 500`` samples wide (4 samples at the deployed
n = 2000), and a naive outlier clip removes exactly that.

The discriminator is RUN LENGTH, not amplitude. A cheap-ADC / ESD / EMI event is
an ISOLATED sample or two; a physical fault-injection transient is a contiguous
multi-sample excursion. So an outlier is repaired only when its run is at most
``max_run`` samples long, and longer excursions are passed through untouched.

Measured on the deployed v6 (n = 500 per cohort, 10:3 consensus, at the pinned
k = 6 / max_run = 2), against a Bernoulli-impulse benign cohort at 1 % / 5 sigma:

    benign impulsive   84.6 % ->  1.8 % per-trace,  99.6 % -> 0.0 % consensus
    FAULT   (clean)   100.0 % recall preserved,     99.6 % consensus preserved
    FAULT   (impulsive) 100.0 % recall
    DPA / SPA / EM     100.0 % recall preserved in all three cohorts
    benign  (clean)     0.4 % ->  1.2 % per-trace,   0.0 % -> 0.0 % consensus

k IS NOT MONOTONE AND 8 IS THE WRONG ANSWER. The grid (probe2 Q5) shows k = 4
and k = 6 both collapse the impulsive consensus FP to 0.0 %, while k = 8 leaves
it at 78.2 % and k = 10 at 98.6 %: a loose threshold simply stops catching the
impulses. k = 6 is pinned because it clears the bar with the lowest benign clean
cost (1.2 % per-trace vs 1.6 % at k = 4). max_run = 2 is kept over 3 even though
3 scored marginally better, because 3 is one sample from the 4-sample FAULT
excursion and the margin is worth more than 0.4 points of a per-trace floor that
the consensus rung already absorbs.

REAL-SILICON CONFIRMATION (500 real ASCAD traces, domain-matched):

    real benign            0.0 % ->  0.0 % per-trace   (undisturbed)
    real benign + impulses 80.8 % ->  2.6 % per-trace, 99.4 % -> 0.0 % consensus
    real + DPA leakage    98.2 % -> 98.2 % per-trace   (undisturbed)

WHAT THIS DOES NOT FIX
======================
It does not touch the OTHER benign-side finding, in-band periodic interference
(the audit's Q2 sweep: benign tones at periods 5-13 and 56-130 samples false-
alarm because those are exactly where the TIMING / EM / AM-CPA cues live). That
one is a designed class boundary, not a gap, and is a deployment envelope rather
than a filter — see the audit report §2.4. ``despeckle`` was measured against a
drifted-resample cohort too and did NOT rescue it (0.598 per-trace vs 0.576
unfiltered): different mechanism, correctly out of scope.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, asdict

import numpy as np

#: Pinned operating point. Selected on the k x max_run grid in
#: ``red_team_v6_fix_probe2.py`` (Q5) against three simultaneous bars: benign
#: impulsive consensus FP -> 0, FAULT recall unchanged at 1.0, benign clean
#: consensus FP unchanged at 0.
DEFAULT_K = 6.0
DEFAULT_MAX_RUN = 2
DEFAULT_WIN = 5          # local-median support; must stay < the FAULT run width

ENV_VAR = "ZT_DESPECKLE"


@dataclass(frozen=True)
class Despeckler:
    """Run-length-guarded Hampel repair (see module docstring)."""

    k: float = DEFAULT_K
    max_run: int = DEFAULT_MAX_RUN
    win: int = DEFAULT_WIN

    def apply(self, raw: np.ndarray) -> np.ndarray:
        """``(B, n)`` or ``(n,)`` -> repaired traces, same shape and dtype.

        Bit-exact identity when nothing is repaired: detection runs in float64,
        but repairs are written into a copy of the ORIGINAL array, so every
        sample the run-length guard did not touch is returned unchanged. Do not
        reintroduce a blanket ``astype`` here -- a float32 round-trip perturbs
        the last mantissa bit of every sample and silently breaks the
        streaming-vs-batch byte-equivalence contract.

        Deterministic and stateless: no label, no learned parameter, no
        per-deployment calibration file. The robust sigma is estimated per
        window from the residual's own MAD, so the filter is scale-equivariant
        and can run either side of the affine front-end.
        """
        from scipy.ndimage import median_filter, label

        orig = np.asarray(raw)
        x = orig.astype(np.float64)
        flat = x.ndim == 1
        if flat:
            x = x[None, :]
            orig = orig[None, :]
        med = median_filter(x, size=(1, self.win), mode="nearest")
        resid = x - med
        mad = np.median(np.abs(resid - np.median(resid, axis=1, keepdims=True)),
                        axis=1, keepdims=True)
        sigma = 1.4826 * mad + 1e-12
        outlier = np.abs(resid) > self.k * sigma

        out = orig.copy()
        for b in range(x.shape[0]):
            if not outlier[b].any():
                continue
            lab, nlab = label(outlier[b])
            if nlab == 0:
                continue
            counts = np.bincount(lab.ravel())
            short_ids = np.where((counts <= self.max_run)
                                 & (np.arange(len(counts)) > 0))[0]
            if not len(short_ids):
                continue
            sel = np.isin(lab, short_ids)
            out[b, sel] = med[b, sel].astype(out.dtype, copy=False)

        return out[0] if flat else out

    def repaired_fraction(self, raw: np.ndarray) -> float:
        """Fraction of samples this filter would repair — advisory telemetry.

        An operator needs to see whether the capture chain is actually
        impulsive; a filter that silently does nothing and a filter that
        silently does everything look identical from the alert stream.
        """
        x = np.atleast_2d(np.asarray(raw, dtype=np.float64))
        return float(np.mean(self.apply(x) != x.astype(np.float32)))

    def meta(self) -> dict:
        d = asdict(self)
        d["method"] = "run-length-guarded Hampel (deterministic, label-free)"
        return d


def parse_despeckle(value: str | None) -> Despeckler | None:
    """``"<k>:<max_run>"`` / ``"on"`` -> :class:`Despeckler`; empty/None -> None.

    Raises ``ValueError`` on anything else, for the same reason
    ``parse_window_alert`` does: a mistyped guardrail that quietly does nothing
    is worse than one that refuses to start.
    """
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    if text.lower() in {"on", "1", "true", "yes"}:
        return Despeckler()
    if text.lower() in {"off", "0", "false", "no"}:
        return None
    parts = text.split(":")
    if len(parts) != 2:
        raise ValueError(
            f"{ENV_VAR}={value!r} is malformed; expected '<k>:<max_run>' "
            f"(e.g. '{DEFAULT_K:g}:{DEFAULT_MAX_RUN}') or 'on'")
    try:
        k, max_run = float(parts[0]), int(parts[1])
    except ValueError:
        raise ValueError(
            f"{ENV_VAR}={value!r} is malformed; k must be a float and max_run "
            f"an integer (e.g. '{DEFAULT_K:g}:{DEFAULT_MAX_RUN}')") from None
    if not k > 0:
        raise ValueError(f"{ENV_VAR}={value!r}: k must be > 0")
    if max_run < 1:
        raise ValueError(f"{ENV_VAR}={value!r}: max_run must be >= 1")
    if max_run >= DEFAULT_WIN:
        # A run as wide as the median support cannot be distinguished from the
        # local baseline, and at max_run >= 4 the filter starts eating the
        # 4-sample FAULT excursion this whole design exists to preserve.
        raise ValueError(
            f"{ENV_VAR}={value!r}: max_run {max_run} >= the median support "
            f"{DEFAULT_WIN}; that erases the FAULT transient the run-length "
            f"guard exists to protect")
    return Despeckler(k=k, max_run=max_run)


def default_despeckle() -> Despeckler | None:
    """Resolved :class:`Despeckler` from ``ZT_DESPECKLE``, or None when unset."""
    return parse_despeckle(os.environ.get(ENV_VAR))


def despeckle_status() -> dict:
    """Resolved configuration for readiness reports. Never raises."""
    raw = os.environ.get(ENV_VAR)
    status = {"despeckle": (raw.strip() or None) if raw else None,
              "despeckle_active": False,
              "despeckle_error": None}
    if status["despeckle"] is None:
        return status
    try:
        resolved = parse_despeckle(raw)
    except ValueError as exc:
        status["despeckle_error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
        return status
    if resolved is None:          # explicit "off"
        return status
    status["despeckle_active"] = True
    status["despeckle_k"] = resolved.k
    status["despeckle_max_run"] = resolved.max_run
    return status
