"""B1 — export models/trained/zerotrust_ai_v6.tflite and verify it against the h5.

The live InferenceEngine prefers the TFLite backend (``_load_tflite``, primary;
h5 is only the exception fallback), so a v6 cutover without a v6 ``.tflite``
would silently serve v5-era latency characteristics via the Keras path — or
worse, fall back to a stale file. v6 shipped h5-only, so this exports it.

``StopGradient`` (core/ai_defense/sg_layer.py) is forward-identity
(``tf.stop_gradient``), so the converter folds it away — the aux gate's FORWARD
UNKNOWN route is preserved exactly; only the (training-only) gradient block
disappears, which is a no-op at inference.

PRECISION — v6 departs from the project-standard fp16 (``V2Trainer.convert_to_tflite``)
and converts at **float32**. Measured, not assumed: the fp16 build agreed with the
h5 on only 3795/3800 of the fixed eval set, and all 5 mismatches were AM-CPA traces
where the h5 says UNKNOWN(8) and the fp16 tflite says a known class (max |prob
delta| 0.74). The aux gate is a ``sigmoid(sharpness=50 * (a - tau))`` — a
deliberately steep gate — so fp16 rounding in the aux Dense is amplified ~50x and
flips the gate for samples near tau. That is a silent DETECTION LOSS on precisely
the path v6 was built to cover. float32 costs ~1 MB of model size and stays far
inside the 10 ms SLO. ``--precision fp16`` still exists but must clear the same
acceptance bar. Builtin ops only either way (must load on the STOCK interpreter,
no Flex).

ACCEPTANCE (handoff §B1):
  1. ``tflite argmax == h5 argmax`` on a fixed, seeded eval set covering all 8
     known classes + AM-CPA (the class that routes to UNKNOWN/8).
  2. v5's ``.tflite`` md5 still FAF9E423...; v5/v6 ``.h5`` md5 unchanged.

Read-only w.r.t. every deployed artifact except the new v6 ``.tflite``.

Usage:  python models/export_tflite_v6.py [--dry-run]
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import os
import sys
from pathlib import Path

# repo root on sys.path (same convention as models/train_model_v5.py:40)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np

with contextlib.redirect_stderr(io.StringIO()):
    import tensorflow as tf

from core.ai_defense.sg_layer import StopGradient  # noqa: F401  (registry side effect)

V6_H5 = Path("models/trained/zerotrust_ai_v6.h5")
V6_TFLITE = Path("models/trained/zerotrust_ai_v6.tflite")
EVALSET = Path("models/robustness/reports/b1_tflite_evalset.npz")

# md5 guards (handoff §1.3) — checked before AND after.
GUARDS = {
    "models/trained/zerotrust_ai_v5.h5": "ed267812f9e67ba38bb8923175a4759e",
    "models/trained/zerotrust_ai_v5.tflite": "faf9e42389e55fb69abab881d2ef242a",
    "models/trained/zerotrust_ai_v6.h5": "9379447d2f3aad9d366f64db994389df",
}

SEQ_LEN = 100
FEATURE_VERSION = 2
EVAL_SEED = 20260726


def md5(p) -> str:
    return hashlib.md5(Path(p).read_bytes()).hexdigest()


def guard(when: str) -> None:
    bad = []
    for path, want in GUARDS.items():
        got = md5(path)
        ok = got == want
        print(f"  [{'OK ' if ok else 'BAD'}] {when:<6} {path} {got}")
        if not ok:
            bad.append(f"{path}: {got} != {want}")
    if bad:
        raise SystemExit("MD5 GUARD FAILED (" + when + "): " + "; ".join(bad))


def build_evalset() -> tuple[np.ndarray, np.ndarray]:
    """Fixed, seeded 88-dim eval set: the 8 known classes + AM-CPA (-> UNKNOWN).

    Cached to npz so re-verification is byte-reproducible even if the generator
    stack moves. Generator code is NOT modified (handoff §1.9).
    """
    if EVALSET.exists():
        z = np.load(EVALSET)
        print(f"eval set loaded from {EVALSET}: {z['X'].shape}")
        return z["X"], z["y"]

    import models.training_v2.data as D
    from models.training_data.generate_dataset import batch_power_features

    X, y, _ = D.build_feature_pool(
        400, EVAL_SEED, augment=False, families=True,
        feature_version=FEATURE_VERSION,
        benign_families=D.BENIGN_FAMILIES_V5)
    X = X.astype("float32")

    # AM-CPA across the full depth band — the only family that exercises the v6
    # aux gate / 9th head, so argmax equivalence must be checked there too.
    rga = np.random.default_rng(EVAL_SEED + 5)
    raw = D.randomize_raw(
        D.fam_amcpa(600, D.TRACE_LEN, rga, depth_range=(0.05, 0.30)),
        rga, noise_max=D.AMCPA_NOISE_MAX)
    Xam = batch_power_features(raw, FEATURE_VERSION).astype("float32")

    X = np.concatenate([X, Xam])
    y = np.concatenate([y, np.full(len(Xam), -1)])  # -1 = AM-CPA, no known label
    EVALSET.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(EVALSET, X=X, y=y)
    print(f"eval set built and cached: {EVALSET} {X.shape}")
    return X, y


def to_sequences(X: np.ndarray) -> np.ndarray:
    """Mirror InferenceEngine._to_sequence: tile each feature into (100, dim)."""
    return np.ascontiguousarray(
        np.repeat(X[:, None, :], SEQ_LEN, axis=1), dtype=np.float32)


def tflite_predict(path: Path, seqs: np.ndarray) -> np.ndarray:
    interp = tf.lite.Interpreter(str(path))       # STOCK interpreter, no Flex
    inp = interp.get_input_details()[0]
    out = interp.get_output_details()[0]
    probs = []
    for s in seqs:
        interp.resize_tensor_input(inp["index"], [1, *s.shape])
        interp.allocate_tensors()
        interp.set_tensor(inp["index"], s[None].astype(np.float32))
        interp.invoke()
        probs.append(interp.get_tensor(out["index"])[0].copy())
    return np.asarray(probs)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true",
                    help="convert + verify in memory; do not write the .tflite")
    ap.add_argument("--precision", choices=("float32", "fp16"), default="float32",
                    help="float32 (default; fp16 flips the steep aux gate — see module docstring)")
    args = ap.parse_args()

    print("=== md5 guards (pre) ===")
    guard("pre")

    print("\n=== load v6 h5 ===")
    model = tf.keras.models.load_model(V6_H5, compile=False)
    in_dim = int(model.input_shape[-1])
    n_out = int(model.output_shape[-1])
    print(f"  input={model.input_shape}  output={model.output_shape}")
    assert in_dim == 88, f"expected 88-dim v6 contract, got {in_dim}"
    assert n_out == 9, f"expected 9 open-set heads, got {n_out}"
    sg = [l.name for l in model.layers if isinstance(l, StopGradient)]
    print(f"  StopGradient layers: {sg or 'NONE'}")

    print(f"\n=== convert ({args.precision}, builtin-only) ===")
    conv = tf.lite.TFLiteConverter.from_keras_model(model)
    if args.precision == "fp16":
        conv.optimizations = [tf.lite.Optimize.DEFAULT]
        conv.target_spec.supported_types = [tf.float16]
    blob = conv.convert()
    print(f"  converted: {len(blob) / 1e6:.2f} MB")

    tmp = V6_TFLITE.with_suffix(".tflite.tmp")
    tmp.write_bytes(blob)
    try:
        interp = tf.lite.Interpreter(str(tmp))    # stock-interpreter load check
        interp.allocate_tensors()
        print(f"  stock interpreter OK; in={interp.get_input_details()[0]['shape']} "
              f"out={interp.get_output_details()[0]['shape']}")

        print("\n=== build fixed eval set ===")
        X, y = build_evalset()
        seqs = to_sequences(X)

        print("\n=== forward both backends ===")
        p_h5 = model.predict(seqs, verbose=0)
        p_tfl = tflite_predict(tmp, seqs)

        a_h5 = p_h5.argmax(1)
        a_tfl = p_tfl.argmax(1)
        agree = int((a_h5 == a_tfl).sum())
        n = len(a_h5)
        maxdiff = float(np.abs(p_h5 - p_tfl).max())
        print(f"  n={n}  argmax agreement={agree}/{n} ({agree / n:.6f})")
        print(f"  max |prob delta| ({args.precision}) = {maxdiff:.3e}")
        for name, mask in (("known(0-7)", y >= 0), ("AM-CPA", y < 0)):
            if mask.sum():
                sub = int((a_h5[mask] == a_tfl[mask]).sum())
                unk = int((a_h5[mask] == 8).sum())
                print(f"    {name:<11} agree={sub}/{int(mask.sum())}  h5 UNKNOWN(8)={unk}")

        if agree != n:
            mism = np.flatnonzero(a_h5 != a_tfl)[:10]
            for i in mism:
                print(f"    MISMATCH idx={i} y={y[i]} h5={a_h5[i]} tflite={a_tfl[i]}")
            raise SystemExit("ACCEPTANCE FAILED: argmax not equivalent")

        if args.dry_run:
            tmp.unlink()
            print("\n[dry-run] .tflite NOT written")
        else:
            tmp.replace(V6_TFLITE)
            print(f"\nWROTE {V6_TFLITE}  md5={md5(V6_TFLITE)}  "
                  f"{V6_TFLITE.stat().st_size / 1e6:.2f} MB")
    finally:
        if tmp.exists():
            tmp.unlink()

    print("\n=== md5 guards (post) ===")
    guard("post")
    print("\nB1 ACCEPTANCE: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
