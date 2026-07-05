"""Fast proxy of the §5 acceptance gates for the Phase-B iterate loop.

Cheap approximations of every gate so training iterations get a verdict in
minutes; the AUTHORITATIVE numbers come from the full A.1-A.4 harnesses
(evaluate_robustness / evaluate_ood / deployment_readiness) at EVAL_SEED
20260702, run once proxies pass.

HONESTY / no-peeking: proxies use their own seed (20260801) so iteration never
tunes against the exact final-eval draws. Real ASCAD traces and the scripted
eval zero-day generators are measurement-only here as everywhere: never trained
on. Gate thresholds mirror PHASE_B_TRAINING_BRIEF.md §5.

Usage:
    python -m models.training_v2.quick_gates [--model models/trained/zerotrust_ai_v2.h5]
"""
from __future__ import annotations

import argparse
import json

import numpy as np

PROXY_SEED = 20260801
GATES = {  # §5 thresholds
    "1_macro_f1": 0.90, "1_min_class_recall": 0.80,
    "2_ece_max": 0.05,
    "3_pgd01_evasion_max": 0.10, "3_pgd01_hidden_max": 0.05,
    "4_raw_benign_specificity": 0.95,
    "5_mean_open_set_recall": 0.80,
    "6_noise04_acc": 0.60,
    "7_bag100_acc": 0.99,
}


def _tf():
    try:
        import tensorflow as tf  # noqa: F401
    except ModuleNotFoundError:
        import sys
        sys.path.insert(0, r"C:\ztf")
    import tensorflow as tf
    return tf


def tiled(X):
    """(B,80) -> (B,100,80) exactly like InferenceEngine._to_sequence."""
    return np.repeat(np.asarray(X, np.float32)[:, None, :], 100, axis=1)


def _ece(conf, correct, n_bins=10):
    edges = np.linspace(0, 1, n_bins + 1)
    ece = 0.0
    for i in range(n_bins):
        m = (conf > edges[i]) & (conf <= edges[i + 1])
        if m.any():
            ece += m.mean() * abs(correct[m].mean() - conf[m].mean())
    return float(ece)


def run(model_path: str, seed: int = PROXY_SEED, per_class: int = 150) -> dict:
    tf = _tf()
    from models.robustness.art_wrapper import make_eval_set, feature_clip_values
    from models.robustness.fetch_real_traces import load_named
    from models.robustness.real_trace_ood import (resample_to, build_cohorts)
    from models.robustness.unseen_attacks import NOVEL_GENERATORS, TRACE_LEN
    from models.training_data.generate_dataset import GENERATORS, batch_power_features
    from models.training_v2.trainer import build_feat80_wrapper

    model = tf.keras.models.load_model(model_path)
    rng = np.random.default_rng(seed)
    out = {"model": model_path, "proxy_seed": seed}

    # ---- gate 1 + 2: closed-set single-trace (tiled) ----------------------- #
    X, y = make_eval_set(per_class=per_class, seed=seed)
    probs = model.predict(tiled(X), batch_size=512, verbose=0)
    pred = probs.argmax(1)
    from sklearn.metrics import f1_score, recall_score
    rec = recall_score(y, pred, labels=list(range(8)), average=None,
                       zero_division=0)
    out["g1_macro_f1"] = round(float(f1_score(y, pred, average="macro")), 4)
    out["g1_per_class_recall"] = {c: round(float(r), 4) for c, r in
                                  zip(["NO_ATTACK", "SPA", "DPA", "TIMING", "EM",
                                       "FAULT", "CACHE", "COMBINED"], rec)}
    out["g1_min_class_recall"] = round(float(rec.min()), 4)
    out["g2_ece"] = round(_ece(probs.max(1), pred == y), 4)

    # ---- gate 3: PGD eps=0.1 on the tiled feat-80 wrapper ------------------ #
    wrapper = build_feat80_wrapper(model)
    lo, hi = feature_clip_values(X)
    correct = pred == y
    idx = np.where(correct)[0][:200]
    Xc, yc = X[idx], y[idx]
    n_out = int(model.output_shape[-1])    # 9 for v3+ (UNKNOWN head)
    y1h = np.eye(n_out, dtype=np.float32)[yc]
    loss_fn = tf.keras.losses.CategoricalCrossentropy()
    eps, alpha, steps = 0.1, 0.025, 10
    adv = tf.constant(Xc + rng.uniform(-eps, eps, Xc.shape).astype(np.float32))
    lo_t, hi_t = tf.constant(lo), tf.constant(hi)
    x0 = tf.constant(Xc)
    for _ in range(steps):
        with tf.GradientTape() as tape:
            tape.watch(adv)
            l = loss_fn(y1h, wrapper(adv, training=False))
        adv = adv + alpha * tf.sign(tape.gradient(l, adv))
        adv = tf.clip_by_value(tf.clip_by_value(adv, x0 - eps, x0 + eps), lo_t, hi_t)
    ap = wrapper.predict(adv.numpy(), batch_size=512, verbose=0).argmax(1)
    out["g3_pgd01_evasion"] = round(float(np.mean(ap != yc)), 4)
    atk = yc >= 1
    out["g3_pgd01_hidden_as_no_attack"] = round(
        float(np.mean(ap[atk] == 0)) if atk.any() else 0.0, 4)

    # ---- gate 4: RAW real ASCAD benign specificity (+ matched DPA) --------- #
    g4 = {}
    for name in ("ASCAD_fixed_desync0", "ASCAD_fixed_desync50",
                 "ASCAD_fixed_desync100"):
        raw = load_named(name, max_traces=300)
        if raw is None:
            g4[name] = None
            continue
        cohorts, _ = build_cohorts(raw, seed)
        p_raw = model.predict(tiled(batch_power_features(cohorts["raw"]["NO_ATTACK"])),
                              batch_size=512, verbose=0).argmax(1)
        p_mb = model.predict(
            tiled(batch_power_features(cohorts["domain_matched"]["NO_ATTACK"])),
            batch_size=512, verbose=0).argmax(1)
        p_dpa = model.predict(
            tiled(batch_power_features(cohorts["domain_matched"]["DPA"])),
            batch_size=512, verbose=0).argmax(1)
        g4[name] = {"raw_benign_specificity": round(float(np.mean(p_raw == 0)), 4),
                    "matched_benign_specificity": round(float(np.mean(p_mb == 0)), 4),
                    "matched_dpa_any_attack_recall": round(float(np.mean(p_dpa >= 1)), 4)}
    out["g4_raw_real"] = g4
    specs = [min(v["raw_benign_specificity"], v["matched_benign_specificity"])
             for v in g4.values() if v]
    out["g4_min_raw_specificity"] = round(min(specs), 4) if specs else None

    # ---- gate 5: scripted eval zero-days (measurement-only) ---------------- #
    g5, recalls = {}, []
    for i, (name, gen) in enumerate(NOVEL_GENERATORS.items()):
        r = np.random.default_rng(seed + 100 + i)
        feats = batch_power_features(gen(200, TRACE_LEN, r))
        p = model.predict(tiled(feats), batch_size=512, verbose=0).argmax(1)
        g5[name] = round(float(np.mean(p >= 1)), 4)
        recalls.append(g5[name])
    out["g5_open_set_recall"] = g5
    out["g5_mean_open_set_recall"] = round(float(np.mean(recalls)), 4)

    # ---- gate 6: noise sigma=0.4 -------------------------------------------#
    xs, ys = [], []
    nrng = np.random.default_rng(seed + 7)
    for c, gen in enumerate(GENERATORS):
        raw = gen(60, TRACE_LEN, np.random.default_rng(seed + 1000 + c))
        raw = raw + nrng.normal(0.0, 0.4, raw.shape).astype(np.float32)
        xs.append(batch_power_features(raw)); ys.extend([c] * 60)
    Xn, yn = np.concatenate(xs).astype(np.float32), np.asarray(ys)
    pn = model.predict(tiled(Xn), batch_size=512, verbose=0).argmax(1)
    out["g6_noise04_acc"] = round(float(np.mean(pn == yn)), 4)

    # ---- gate 7 proxy: bag-mode N=100 --------------------------------------#
    brng = np.random.default_rng(seed + 42)
    bags, bl = [], []
    for c in range(8):
        pool = X[y == c]
        for _ in range(40):
            bags.append(pool[brng.integers(0, len(pool), size=100)])
            bl.append(c)
    bp = model.predict(np.stack(bags).astype(np.float32),
                       batch_size=256, verbose=0).argmax(1)
    out["g7_bag100_acc"] = round(float(np.mean(bp == np.asarray(bl))), 4)

    # ---- verdicts ---------------------------------------------------------- #
    v = {
        "1_closed_set": (out["g1_macro_f1"] >= GATES["1_macro_f1"]
                         and out["g1_min_class_recall"] >= GATES["1_min_class_recall"]),
        "2_calibration": out["g2_ece"] <= GATES["2_ece_max"],
        "3_adversarial": (out["g3_pgd01_evasion"] <= GATES["3_pgd01_evasion_max"]
                          and out["g3_pgd01_hidden_as_no_attack"] <= GATES["3_pgd01_hidden_max"]),
        "4_raw_real": (out["g4_min_raw_specificity"] or 0)
        >= GATES["4_raw_benign_specificity"],
        "5_open_set": out["g5_mean_open_set_recall"] >= GATES["5_mean_open_set_recall"],
        "6_noise": out["g6_noise04_acc"] >= GATES["6_noise04_acc"],
        "7_bag100": out["g7_bag100_acc"] >= GATES["7_bag100_acc"],
    }
    out["verdicts"] = {k: ("PASS" if p else "FAIL") for k, p in v.items()}
    out["all_pass"] = bool(all(v.values()))
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="models/trained/zerotrust_ai_v2.h5")
    ap.add_argument("--seed", type=int, default=PROXY_SEED)
    ap.add_argument("--per-class", type=int, default=150)
    args = ap.parse_args()
    res = run(args.model, seed=args.seed, per_class=args.per_class)
    print(json.dumps(res, indent=2))
    print("\nQUICK GATES:", "ALL PASS" if res["all_pass"] else
          "FAIL -> " + ", ".join(k for k, s in res["verdicts"].items() if s == "FAIL"))
