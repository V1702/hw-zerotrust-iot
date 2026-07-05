"""Score every stage-2 per-epoch checkpoint on the contested proxy gates.

The adversarial fine-tune trades PGD robustness against the augmented-domain
boundaries (matched-real benign, sag/drift families). Rather than shipping the
last epoch blindly, each checkpoint is scored on the proxies that moved during
stage 2 and the jointly-best one is finalized (train_model_v2.py --stage calib).

Uses the proxy seed (20260801), NOT the eval seed — selection never sees the
final eval draws.

Usage:
    python -m models.training_v2.select_adv_ckpt [--pattern models/trained/_v2_adv_ep*.keras]
"""
from __future__ import annotations

import argparse
import glob
import json

import numpy as np

from models.training_v2.quick_gates import PROXY_SEED, tiled, _ece, _tf


def score_ckpt(path: str, seed: int = PROXY_SEED) -> dict:
    tf = _tf()
    from models.robustness.art_wrapper import make_eval_set, feature_clip_values
    from models.robustness.fetch_real_traces import load_named
    from models.robustness.real_trace_ood import build_cohorts
    from models.robustness.unseen_attacks import NOVEL_GENERATORS, TRACE_LEN
    from models.training_data.generate_dataset import batch_power_features
    from models.training_v2.trainer import build_feat80_wrapper

    model = tf.keras.models.load_model(path)
    rng = np.random.default_rng(seed)
    out = {"ckpt": path}

    # closed-set + ECE (smaller than quick_gates for speed)
    X, y = make_eval_set(per_class=100, seed=seed)
    probs = model.predict(tiled(X), batch_size=512, verbose=0)
    pred = probs.argmax(1)
    from sklearn.metrics import recall_score
    rec = recall_score(y, pred, labels=list(range(8)), average=None,
                       zero_division=0)
    out["min_recall"] = round(float(rec.min()), 4)
    out["ece"] = round(_ece(probs.max(1), pred == y), 4)

    # PGD eps=0.1
    wrapper = build_feat80_wrapper(model)
    lo, hi = feature_clip_values(X)
    idx = np.where(pred == y)[0][:200]
    Xc_, yc_ = X[idx], y[idx]
    n_out = int(model.output_shape[-1])    # 9 for v3+ (UNKNOWN head)
    y1h = np.eye(n_out, dtype=np.float32)[yc_]
    loss_fn = tf.keras.losses.CategoricalCrossentropy()
    eps, alpha = 0.1, 0.025
    adv = tf.constant(Xc_ + rng.uniform(-eps, eps, Xc_.shape).astype(np.float32))
    lo_t, hi_t, x0 = tf.constant(lo), tf.constant(hi), tf.constant(Xc_)
    for _ in range(10):
        with tf.GradientTape() as tape:
            tape.watch(adv)
            l = loss_fn(y1h, wrapper(adv, training=False))
        adv = adv + alpha * tf.sign(tape.gradient(l, adv))
        adv = tf.clip_by_value(tf.clip_by_value(adv, x0 - eps, x0 + eps), lo_t, hi_t)
    ap = wrapper.predict(adv.numpy(), batch_size=512, verbose=0).argmax(1)
    out["pgd01_evasion"] = round(float(np.mean(ap != yc_)), 4)
    atk = yc_ >= 1
    out["pgd01_hidden"] = round(float(np.mean(ap[atk] == 0)), 4)

    # real ASCAD (one desync is enough for ranking; 50 was the hardest)
    raw = load_named("ASCAD_fixed_desync50", max_traces=300)
    cohorts, _ = build_cohorts(raw, seed)
    pr = model.predict(tiled(batch_power_features(cohorts["raw"]["NO_ATTACK"])),
                       batch_size=512, verbose=0).argmax(1)
    pm = model.predict(
        tiled(batch_power_features(cohorts["domain_matched"]["NO_ATTACK"])),
        batch_size=512, verbose=0).argmax(1)
    out["raw_spec"] = round(float(np.mean(pr == 0)), 4)
    out["matched_spec"] = round(float(np.mean(pm == 0)), 4)

    # the two previously-blind zero-days
    g5 = {}
    for i, name in enumerate(NOVEL_GENERATORS):
        if name not in ("thermal_trojan_ramp", "voltage_glitch_novel"):
            continue
        r = np.random.default_rng(seed + 100 + i)
        feats = batch_power_features(NOVEL_GENERATORS[name](150, TRACE_LEN, r))
        p = model.predict(tiled(feats), batch_size=512, verbose=0).argmax(1)
        g5[name] = round(float(np.mean(p >= 1)), 4)
    out.update(g5)

    # joint pass indicator + margin score (targets w/ small safety margins)
    checks = [out["min_recall"] >= 0.80, out["ece"] <= 0.05,
              out["pgd01_evasion"] <= 0.10, out["pgd01_hidden"] <= 0.05,
              out["raw_spec"] >= 0.95, out["matched_spec"] >= 0.95,
              out["thermal_trojan_ramp"] >= 0.60,
              out["voltage_glitch_novel"] >= 0.60]
    out["n_pass"] = int(sum(checks))
    out["margin"] = round(
        min(out["min_recall"] - 0.80, 0.05 - out["ece"],
            0.10 - out["pgd01_evasion"], 0.05 - out["pgd01_hidden"],
            out["raw_spec"] - 0.95, out["matched_spec"] - 0.95,
            out["thermal_trojan_ramp"] - 0.60,
            out["voltage_glitch_novel"] - 0.60), 4)
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--pattern", default="models/trained/_v2_adv_ep*.keras")
    args = ap.parse_args()
    rows = []
    for p in sorted(glob.glob(args.pattern)):
        r = score_ckpt(p)
        rows.append(r)
        print(json.dumps(r), flush=True)
    rows.sort(key=lambda r: (-r["n_pass"], -r["margin"]))
    print("\nBEST:", json.dumps(rows[0], indent=2) if rows else "none")
