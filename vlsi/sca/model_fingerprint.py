#!/usr/bin/env python3
"""model_fingerprint.py — the CANONICAL weight fingerprint (Workstream C2.2).

Gate FD-2 pins a per-model weight sha256. That gate is only meaningful if the
digest is reproducible, and prose is not reproducible: the v5 value pinned in
`FRONTEND_DEPLOYMENT_PLAN.md` on 2026-07-20 (`88513c36...`) could not be
reproduced by ANY of eleven hashing variants on 2026-07-26 under TF 2.21.0 /
Keras 3.14.1, while four independent variants agreed on `4365737d...`. The file
md5 was bit-for-bit unchanged throughout, so the WEIGHTS were never in question
— only the method was. This module makes the method executable so the next
session cannot inherit the same ambiguity.

    python vlsi/sca/model_fingerprint.py models/trained/zerotrust_ai_v6.h5

IMPORTANT — what this digest is and is not:
  * It is a check that the LOADED weights are what they were, under a FIXED
    TF/Keras. A version upgrade that reorders ``get_weights()`` changes this
    digest while the file md5 stays identical. That is method drift: re-pin it,
    and say so — do not report it as tampering.
  * The FILE md5 remains the authoritative integrity anchor (Workstream §1
    invariant 3). This is the corroborating, load-path fingerprint.

EVALUATE-ONLY: opens models read-only, writes nothing.
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def fingerprint(path: str | Path) -> dict:
    """Canonical fingerprint of a frozen detector artefact."""
    # Registers the V6 aux-gate StopGradient layer so a bare load_model() can
    # deserialize v6. Never a Lambda (Workstream §1 invariant 6).
    from core.ai_defense import sg_layer  # noqa: F401
    import tensorflow as tf

    p = Path(path)
    if not p.is_absolute():
        p = ROOT / p
    md5 = hashlib.md5(p.read_bytes()).hexdigest()
    model = tf.keras.models.load_model(p, compile=False)

    h = hashlib.sha256()
    for w in model.get_weights():
        h.update(w.tobytes())

    return {
        "artefact": p.name,
        "file_md5": md5,
        "weight_sha256": h.hexdigest(),
        "params": int(model.count_params()),
        "layers": len(model.layers),
        "input_shape": list(model.input_shape),
        "output_shape": list(model.output_shape),
        "tf_version": tf.__version__,
        "keras_version": tf.keras.__version__,
        "method": "sha256 over get_weights() tobytes(), load_model(compile=False)",
    }


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    for a in argv:
        fp = fingerprint(a)
        print(f"{fp['artefact']}")
        print(f"  file_md5      {fp['file_md5']}")
        print(f"  weight_sha256 {fp['weight_sha256']}")
        print(f"  params {fp['params']}  layers {fp['layers']}  "
              f"in {fp['input_shape']} out {fp['output_shape']}")
        print(f"  under TF {fp['tf_version']} / Keras {fp['keras_version']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
