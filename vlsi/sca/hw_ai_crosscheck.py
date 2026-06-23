#!/usr/bin/env python3
"""
hw_ai_crosscheck.py — HW SCA-monitor features -> AI defense cross-check (V8.3).

Closes the hardware<->AI loop: the on-chip feature extractor emits a 16-dim
integer vector (vlsi/rtl/sca_monitor/feature_extractor_hw.sv), but the Phase-6
CNN-LSTM was trained on an 80-dim float power-feature block, so — per the RTL's
documented integration contract (feature_extractor_hw.sv, option (b),
"retraining the model directly on the 16-dim HW feature set (recommended)") —
we RETRAIN the AI defense on the HW feature format and report held-out accuracy.

Pipeline (all from validated models, honestly labelled):
  1. For each of the 8 attack classes, synthesise physically-motivated power
     side-channel ACTIVITY regimes (periodic DPA loops, EM high-freq, timing
     jitter, fault glitches, ...), some seeded by the REAL AES Hamming-distance
     activity from aes_rt_model (the crypto victim), with sensor noise.
  2. Run each window through hw_feature_model (the faithful, RTL-centroid-
     validated feature extractor) -> 16-dim HW feature vectors.
  3. Train an MLP (the retrained AI head) + a RandomForest baseline, with a
     stratified train/test split, and report TEST-set accuracy / macro-F1.

Output: vlsi/reports/hw_ai_crosscheck.json {hw_feature_accuracy, ...}.
NOTE: the activity regimes are SYNTHETIC (labelled); the feature extractor is
RTL-faithful and the AES victim stream is bit-exact with the RTL.
"""
import json
from pathlib import Path
import numpy as np

import aes_rt_model as rt
import hw_feature_model as hw
from sklearn.ensemble import RandomForestClassifier
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import accuracy_score, f1_score

W = hw.FEATURE_WINDOW
REPORTS = Path(__file__).resolve().parents[1] / "reports"
CLASSES = ["NO_ATTACK", "SPA", "DPA", "TIMING", "EM", "FAULT", "CACHE", "COMBINED"]
KEY = 0x000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f


def aes_activity_window(rng, n):
    """Real AES working-register Hamming-distance activity (the crypto victim),
       scaled into the sensor's activity range, tiled/cropped to W samples."""
    pts = [int.from_bytes(rng.bytes(16), "big") for _ in range(n)]
    seq = rt.state_seq_unmasked(KEY, pts)                  # (n,15,16)
    hd = hw_hd(seq)                                         # (n,14) 0..128
    base = 300 + hd * 4                                     # ~300..800 activity
    # stretch 14 round-samples to W sensor samples
    idx = (np.linspace(0, 13, W)).astype(int)
    return base[:, idx]


def hw_hd(seq):
    pop = np.array([bin(i).count("1") for i in range(256)], np.uint8)
    xor = seq[:, 1:, :] ^ seq[:, :-1, :]
    return pop[xor].sum(2).astype(np.float64)


def gen_class(name, n, rng):
    """Return (n,W) activity windows + (t_last,t_jitter,t_viol) per window."""
    idx = np.arange(W)
    act = np.zeros((n, W))
    t_last = np.zeros(n, int); t_jit = np.zeros(n, int); t_viol = np.zeros(n, int)

    if name == "NO_ATTACK":
        base = rng.integers(300, 500, n)[:, None]
        # mostly the real AES victim stream running undisturbed
        a = aes_activity_window(rng, n)
        act = np.where(rng.random((n, 1)) < 0.5, a, base + rng.normal(0, 20, (n, W)))
        t_last = rng.integers(45, 55, n); t_jit[:] = 0; t_viol[:] = 0

    elif name == "SPA":                         # aperiodic large single-trace spikes
        act = rng.integers(80, 160, (n, W)).astype(float)
        for r in range(n):
            for _ in range(rng.integers(2, 5)):
                act[r, rng.integers(0, W)] += rng.integers(400, 900)
        t_last = rng.integers(48, 56, n)

    elif name == "DPA":                         # periodic crypto loop (lit WHT bin)
        for r in range(n):
            p = rng.choice([4, 8, 16]); hi = rng.integers(600, 950); lo = rng.integers(80, 160)
            ph = rng.integers(0, p)
            act[r] = np.where((((idx + ph) // (p // 2)) & 1) == 0, lo, hi)
        t_last = rng.integers(48, 54, n)

    elif name == "TIMING":                      # constant-time violation (jitter)
        base = rng.integers(350, 480, n)[:, None]
        act = base + rng.normal(0, 30, (n, W))
        t_last = rng.integers(30, 110, n)
        t_jit = rng.integers(25, 80, n); t_viol[:] = 1

    elif name == "EM":                          # high-frequency periodic (EM probe)
        for r in range(n):
            p = rng.choice([2, 3]); amp = rng.integers(300, 700)
            act[r] = 200 + np.where((idx % p) == 0, amp, 0) + rng.normal(0, 25, W)
        t_last = rng.integers(46, 56, n)

    elif name == "FAULT":                       # sparse extreme glitches
        act = rng.integers(150, 260, (n, W)).astype(float)
        for r in range(n):
            for _ in range(rng.integers(1, 3)):
                j = rng.integers(0, W)
                act[r, j] = rng.choice([0, 3500])
        t_last = rng.integers(20, 90, n)
        t_jit = rng.integers(0, 60, n); t_viol = (rng.random(n) < 0.5).astype(int)

    elif name == "CACHE":                       # medium-period access pattern
        for r in range(n):
            p = rng.choice([16, 8]); hi = rng.integers(300, 520); lo = rng.integers(150, 260)
            act[r] = np.where(((idx // (p // 2)) & 1) == 0, lo, hi) + rng.normal(0, 25, W)
        t_last = rng.integers(40, 70, n); t_jit = rng.integers(0, 20, n)

    elif name == "COMBINED":                    # periodic + jitter + glitch together
        for r in range(n):
            p = rng.choice([4, 8]); hi = rng.integers(500, 900); lo = rng.integers(100, 200)
            act[r] = np.where((((idx) // (p // 2)) & 1) == 0, lo, hi)
            act[r, rng.integers(0, W)] += rng.integers(300, 800)
        t_last = rng.integers(30, 100, n)
        t_jit = rng.integers(20, 70, n); t_viol[:] = 1

    act = np.clip(act + rng.normal(0, 8, act.shape), 0, 1 << 15)   # sensor noise
    return act, t_last, t_jit, t_viol


def build_dataset(n_per=1600, seed=7):
    rng = np.random.default_rng(seed)
    X, y = [], []
    for ci, name in enumerate(CLASSES):
        act, tl, tj, tv = gen_class(name, n_per, rng)
        samp = hw.proxy_window(act, rng)
        feats = hw.features_from_window(samp)
        feats[:, 5] = tl; feats[:, 6] = tj; feats[:, 7] = tv
        X.append(feats); y.append(np.full(n_per, ci))
    return np.vstack(X).astype(np.float64), np.concatenate(y)


def train_mlp(Xtr, ytr, Xte, yte):
    """Retrained AI defense head on the 16-dim HW features (Keras MLP)."""
    try:
        import os
        os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "3")
        import tensorflow as tf
        tf.random.set_seed(0)
        m = tf.keras.Sequential([
            tf.keras.layers.Input(shape=(16,)),
            tf.keras.layers.Dense(64, activation="relu"),
            tf.keras.layers.Dropout(0.2),
            tf.keras.layers.Dense(32, activation="relu"),
            tf.keras.layers.Dense(len(CLASSES), activation="softmax"),
        ])
        m.compile(optimizer="adam", loss="sparse_categorical_crossentropy",
                  metrics=["accuracy"])
        m.fit(Xtr, ytr, epochs=40, batch_size=128, verbose=0, validation_split=0.1)
        pred = m.predict(Xte, verbose=0).argmax(1)
        return pred, "keras-mlp(16->64->32->8)", m
    except Exception as e:
        print(f"[hw_ai] keras unavailable ({e}); using MLPClassifier")
        from sklearn.neural_network import MLPClassifier
        clf = MLPClassifier(hidden_layer_sizes=(64, 32), max_iter=600, random_state=0)
        clf.fit(Xtr, ytr)
        return clf.predict(Xte), "sklearn-mlp(64,32)", clf


def main():
    X, y = build_dataset()
    Xtr, Xte, ytr, yte = train_test_split(X, y, test_size=0.2, stratify=y, random_state=0)
    scaler = StandardScaler().fit(Xtr)
    Xtr_s, Xte_s = scaler.transform(Xtr), scaler.transform(Xte)

    pred, model_desc, model = train_mlp(Xtr_s, ytr, Xte_s, yte)
    acc = accuracy_score(yte, pred)
    f1 = f1_score(yte, pred, average="macro")

    # RandomForest baseline (sanity / robustness)
    rf = RandomForestClassifier(n_estimators=200, random_state=0).fit(Xtr, ytr)
    rf_acc = accuracy_score(yte, rf.predict(Xte))

    # per-class recall
    per_class = {}
    for ci, name in enumerate(CLASSES):
        mask = yte == ci
        per_class[name] = round(float(accuracy_score(yte[mask], pred[mask])), 3) \
            if mask.any() else None

    # save the retrained head if Keras
    saved = None
    try:
        import tensorflow as tf
        if hasattr(model, "save"):
            out = REPORTS / "hw_feature_head.keras"
            out.parent.mkdir(parents=True, exist_ok=True)
            model.save(out)
            saved = str(out.relative_to(REPORTS.parents[1]))
    except Exception:
        pass

    result = {
        "phase": "V8.3",
        "task": "HW SCA-monitor 16-dim features -> retrained AI defense head",
        "n_samples": int(len(y)), "n_features": 16, "n_classes": len(CLASSES),
        "class_names": CLASSES,
        "model": model_desc,
        "hw_feature_accuracy": round(float(acc), 4),
        "hw_feature_macro_f1": round(float(f1), 4),
        "randomforest_baseline_accuracy": round(float(rf_acc), 4),
        "per_class_recall": per_class,
        "feature_extractor": "hw_feature_model (RTL-faithful; validated vs V4/V5 "
                             "sim_sca centroids)",
        "saved_model": saved,
        "note": "Activity regimes synthetic (labelled); NO_ATTACK includes the "
                "real AES HD victim stream (bit-exact RTL). Retrain per "
                "feature_extractor_hw.sv integration option (b).",
    }
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / "hw_ai_crosscheck.json").write_text(json.dumps(result, indent=2))
    print(json.dumps({k: result[k] for k in
          ("hw_feature_accuracy", "hw_feature_macro_f1",
           "randomforest_baseline_accuracy", "model")}, indent=2))
    print("per-class recall:", per_class)
    print(f"-> {REPORTS / 'hw_ai_crosscheck.json'}")


if __name__ == "__main__":
    main()
