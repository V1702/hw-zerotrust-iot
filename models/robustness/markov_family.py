"""Parameterised `stochastic_markov_glitch` family — the severity axis the
published cohort does not have.

FUTURE_WORK §3.2 item 2. Plan: ``MARKOV_CONFIDENT_MISS_PLAN.md`` task M1.

**`models/robustness/eval_v6_novel_attacks.py` IS NOT MODIFIED BY THIS FILE.**
Invariant 9 (and ledger I2) forbid touching an eval-side generator, metric or
bar. This module is *additive*: it reproduces that generator's construction
exactly and adds a ``scale`` knob on the Markov level vector, so the published
cohort remains one point on a curve rather than being redefined.

The anchor is enforced, not asserted in prose::

    gen_markov(B, n, rng, scale=1.0) == gen_stochastic_markov_glitch(B, n, rng)

**bit-identical** (``np.array_equal``), for the same seed. ``verify_anchor()``
below is that gate, and the study script refuses to run if it fails.

Why bit-identity is achievable despite the extra multiply: the level vector is
``float32`` and ``scale=1.0`` is exact in binary, so ``levels * np.float32(1.0)``
returns the same bit pattern; and the RNG is consumed in exactly the same order
(``_base`` first, then per-trace ``random()`` / ``choice()`` per step).

ALL COHORTS PRODUCED HERE ARE **SYNTHETIC**. The six real Nexys A7-50T captures
contain no Markov glitch, and nothing in this file has ever touched silicon.
"""
from __future__ import annotations

import numpy as np

from models.training_data.generate_dataset import _base

#: The published parameterisation, read off
#: ``eval_v6_novel_attacks.gen_stochastic_markov_glitch``. **Do not edit these
#: to make a result look better** — the anchor gate exists to catch exactly that.
BASE_LEVELS = np.array([-0.6, -0.2, 0.3, 0.8], dtype=np.float32)
N_STATES = 4
P_SWITCH = 0.7          # the generator's ``rng.random() > 0.3``
STEP_DIV = 32           # ``step = max(1, n // 32)``
BASE_MEAN, BASE_STD = 1.6, 0.35

#: Seed the published battery used for this family:
#: ``eval_v6_novel_attacks.evaluate_novel_battery`` draws
#: ``default_rng(EVAL_SEED + 500 + i)`` with ``EVAL_SEED = 20260726`` and
#: ``i = 1`` (markov is the second generator in ``NEW_NOVEL_GENERATORS``).
PUBLISHED_SEED = 20260726 + 500 + 1
PUBLISHED_B = 300
PUBLISHED_N = 2000


def gen_markov(B: int, n: int, rng: np.random.Generator, scale: float = 1.0,
               p_switch: float = P_SWITCH, step_div: int = STEP_DIV) -> np.ndarray:
    """Markov state-machine multi-level power steps, with a severity scale.

    ``scale`` multiplies the level vector, i.e. the depth of the discrete power
    steps the trojan state machine imposes. ``scale=1.0`` is the published
    cohort, bit-identically. Smaller values are a fainter attacker; larger
    values a louder one.
    """
    sig = _base(B, n, rng, BASE_MEAN, BASE_STD)
    levels = (BASE_LEVELS * np.float32(scale)).astype(np.float32)
    step = max(1, n // step_div)
    switch_at = np.float32(1.0) - np.float32(p_switch)   # 0.3 at the default

    for b in range(B):
        state = 0
        for i in range(0, n, step):
            if rng.random() > switch_at:
                state = rng.choice(N_STATES)
            end = min(n, i + step)
            sig[b, i:end] += levels[state]
    return sig


def verify_anchor(B: int = PUBLISHED_B, n: int = PUBLISHED_N,
                  seed: int = PUBLISHED_SEED) -> dict:
    """GATE M1: bit-identity with the published generator at ``scale=1.0``.

    Returns a report dict; ``["pass"]`` is the gate. Uses ``np.array_equal`` —
    never ``allclose``. A tolerance here would defeat the purpose of the gate.
    """
    from models.robustness.eval_v6_novel_attacks import gen_stochastic_markov_glitch

    a = gen_stochastic_markov_glitch(B, n, np.random.default_rng(seed))
    b = gen_markov(B, n, np.random.default_rng(seed), scale=1.0)
    identical = bool(np.array_equal(a, b)) and a.dtype == b.dtype
    return {
        "gate": "M1 bit-identity vs eval_v6_novel_attacks."
                "gen_stochastic_markov_glitch at scale=1.0",
        "B": B, "n": n, "seed": seed,
        "dtype_published": str(a.dtype), "dtype_family": str(b.dtype),
        "array_equal": bool(np.array_equal(a, b)),
        "max_abs_diff": float(np.max(np.abs(a.astype(np.float64)
                                            - b.astype(np.float64)))),
        "pass": identical,
    }


if __name__ == "__main__":
    import json
    r = verify_anchor()
    print(json.dumps(r, indent=2))
    raise SystemExit(0 if r["pass"] else 1)
