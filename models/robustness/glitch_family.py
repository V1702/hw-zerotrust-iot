"""Parameterised `voltage_glitch_novel` family — the severity axis the published
cohort does not have.

FUTURE_WORK §3.2 item 3. Plan: ``UNKNOWN_ROUTING_PLAN.md`` task U0.

**`models/robustness/unseen_attacks.py` IS NOT MODIFIED BY THIS FILE.**
Invariant I5 forbids touching an eval-side generator, metric or bar. This module
is *additive*: it reproduces that generator's construction exactly and adds a
``scale`` knob on the sag depth, so the published cohort stays one point on a
curve rather than being redefined. Same pattern as ``markov_family.py``.

The anchor is enforced, not asserted in prose::

    gen_glitch(B, n, rng, scale=1.0) == gen_voltage_glitch_novel(B, n, rng)

**bit-identical** (``np.array_equal``), for the same seed. ``verify_anchor()``
below is that gate, and the study script refuses to run if it fails.

Why bit-identity survives the extra multiply: ``depth`` is the float64 array
``rng.uniform(0.7, 1.1, B)``, ``1.0`` is exact in binary, so ``depth * 1.0``
returns the same bit pattern; and the RNG is consumed in exactly the same order
(``_base``, then ``uniform`` for depth, then ``integers`` for position).

``voltage_glitch_novel`` is the vector behind the project's published
"UNKNOWN routing efficiency 46.67%" — the only novel vector that routes to the
UNKNOWN head at a material rate, and the reason this severity axis exists.

ALL COHORTS PRODUCED HERE ARE **SYNTHETIC**. The six real Nexys A7-50T captures
contain no injected brown-out glitch, and nothing in this file has touched
silicon.
"""
from __future__ import annotations

import numpy as np

from models.training_data.generate_dataset import _base

#: The published parameterisation, read off
#: ``unseen_attacks.gen_voltage_glitch_novel``. **Do not edit these to make a
#: result look better** — the anchor gate exists to catch exactly that.
DEPTH_LO, DEPTH_HI = 0.7, 1.1
WIDTH_DIV = 50          # ``width = max(20, n // 50)``
WIDTH_MIN = 20
SIGMA_DIV = 6           # ``2 * (width / 6) ** 2`` in the Gaussian well
BASE_MEAN, BASE_STD = 1.6, 0.35

#: Seed the published battery used for this family:
#: ``evaluate_ood_v6._evaluate_novel_attack_battery`` draws
#: ``default_rng(seed + 100 + i)`` with ``seed = evaluate_ood.EVAL_SEED =
#: 20260702`` and ``i = 3`` (``voltage_glitch_novel`` is the fourth generator in
#: ``{**unseen_attacks.NOVEL_GENERATORS, **EXTENDED_NOVEL_GENERATORS}``).
#: That draw is what produced the published 0.4667.
PUBLISHED_SEED = 20260702 + 100 + 3
PUBLISHED_B = 300
PUBLISHED_N = 2000
PUBLISHED_UNKNOWN_RATE = 0.4667      # robustness_v6_ood.json, n=300, argmax


def gen_glitch(B: int, n: int, rng: np.random.Generator,
               scale: float = 1.0) -> np.ndarray:
    """Novel brown-out: a smooth supply SAG + recovery, with a severity scale.

    ``scale`` multiplies the sag depth, i.e. how far the supply is pulled down.
    ``scale=1.0`` is the published cohort, bit-identically. Smaller values are a
    fainter attacker, larger values a louder one.
    """
    sig = _base(B, n, rng, BASE_MEAN, BASE_STD)
    width = max(WIDTH_MIN, n // WIDTH_DIV)
    tk = np.arange(width)
    sag = np.exp(-((tk - width / 2) ** 2) / (2 * (width / SIGMA_DIV) ** 2))
    depth = rng.uniform(DEPTH_LO, DEPTH_HI, B) * scale
    pos = rng.integers(n // 4, 3 * n // 4, size=B)
    rows = np.arange(B)
    for k in range(width):
        col = np.minimum(pos + k, n - 1)
        sig[rows, col] -= (depth * sag[k]).astype(np.float32)
    return sig


def verify_anchor(B: int = PUBLISHED_B, n: int = PUBLISHED_N,
                  seed: int = PUBLISHED_SEED) -> dict:
    """GATE U0 — ``scale=1.0`` must be BIT-IDENTICAL to the published generator.

    Imported here rather than at module scope so this file has no import-time
    dependency on the eval module it deliberately does not modify.
    """
    from models.robustness.unseen_attacks import gen_voltage_glitch_novel

    mine = gen_glitch(B, n, np.random.default_rng(seed), scale=1.0)
    theirs = gen_voltage_glitch_novel(B, n, np.random.default_rng(seed))
    same = bool(np.array_equal(mine, theirs))
    return {
        "gate": "U0 bit-identity vs unseen_attacks.gen_voltage_glitch_novel",
        "B": B, "n": n, "seed": seed,
        "max_abs_diff": float(np.max(np.abs(mine - theirs))),
        "dtype_match": str(mine.dtype) == str(theirs.dtype),
        "pass": same,
    }


if __name__ == "__main__":       # pragma: no cover - manual check
    import json
    print(json.dumps(verify_anchor(), indent=2))
