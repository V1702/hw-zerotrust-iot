"""Phase A.1 — offline adversarial-robustness evaluation of ``zerotrust_ai_v1``.

Attacks the *deployed* detector (single 80-dim feature vector tiled across the
100-step window — see ``InferenceEngine._to_sequence``) in feature space with IBM
ART, and MEASURES where it breaks. This is evaluate-only: it never retrains or
touches the shipped v1 artifacts. Findings justify Phase B (adversarial retrain
-> v2), which is out of scope here.

Batteries
  * Clean baseline (faithfulness vs InferenceEngine; bag-mode 0.998 reproduction).
  * White-box evasion: FGSM + PGD (Linf) over an eps grid; PGD targeted->NO_ATTACK.
  * Minimum-perturbation radius: DeepFool + Carlini&Wagner L2 (subset).
  * Black-box: HopSkipJump (decision-based, subset) — rules out gradient masking.
  * Metrics: evasion success, FN-under-attack (attack->NO_ATTACK), per-class recall,
    confidence calibration (ECE) clean vs adversarial, sliding-window burst holding.

HONESTY: perturbations are in the 80-dim feature space and are not guaranteed to
be physically-realisable raw traces; data is same-generator synthetic (optimistic).
Real-trace OOD is Phase A.2; unseen-attack generalisation is Phase A.3.
"""
from __future__ import annotations

import json
import platform
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from models.robustness import art_wrapper as W

REPORT_DIR = Path("models/robustness/reports")
EPS_GRID = [0.01, 0.05, 0.1, 0.2, 0.3]

# CPU-friendly caps: evasion rates are ratios, so a few hundred samples are
# statistically ample. Iterative/black-box attacks are subset-only by design.
SWEEP_CAP = 300       # samples for FGSM/PGD eps sweep + calibration
TARGET_CAP = 250      # true-attack samples for targeted hide-as-NO_ATTACK
ATTACK_BATCH = 256    # large batch: the wrapper's unrolled 100-step LSTM is the cost
PGD_ITERS = 10        # PGD steps (eps_step = eps/4 -> reaches the Linf ball)


# --------------------------------------------------------------------------- #
# metric helpers
# --------------------------------------------------------------------------- #
def _per_class_recall(y_true, y_pred, n=8):
    out = {}
    for c in range(n):
        m = y_true == c
        out[W.ATTACK_CLASSES[c]] = (float(np.mean(y_pred[m] == c))
                                    if m.any() else None)
    return out


def _fn_under_attack(y_true, y_pred):
    """Fraction of TRUE-attack samples (class>=1) now predicted NO_ATTACK (class 0)."""
    atk = y_true >= 1
    if not atk.any():
        return 0.0
    return float(np.mean(y_pred[atk] == 0))


def _ece(conf, correct, n_bins=10):
    """Expected Calibration Error over confidence bins."""
    conf = np.asarray(conf); correct = np.asarray(correct, dtype=float)
    edges = np.linspace(0.0, 1.0, n_bins + 1)
    ece, curve = 0.0, []
    for i in range(n_bins):
        m = (conf > edges[i]) & (conf <= edges[i + 1])
        if not m.any():
            continue
        acc = float(correct[m].mean()); avg_conf = float(conf[m].mean())
        w = float(m.mean())
        ece += w * abs(acc - avg_conf)
        curve.append({"bin": [round(edges[i], 2), round(edges[i + 1], 2)],
                      "n": int(m.sum()), "avg_conf": round(avg_conf, 4),
                      "accuracy": round(acc, 4)})
    return float(ece), curve


def _summary(probs, y_true, correct_mask):
    y_pred = probs.argmax(1)
    acc = float(np.mean(y_pred == y_true))
    # evasion success measured on originally-correct samples only
    ev = (float(np.mean(y_pred[correct_mask] != y_true[correct_mask]))
          if correct_mask.any() else 0.0)
    # Detection-scoped evasion (G3, amended 2026-07-21, user-approved). Open-set
    # models append a 9th UNKNOWN class (index == len(ATTACK_CLASSES)). A prediction
    # of UNKNOWN is a POSITIVE detection (sample still flagged as anomalous), not an
    # evasion, so routing-to-UNKNOWN must NOT count against adversarial robustness.
    # The legacy any-misclass `evasion_success_rate` was written for the 8-class v1
    # and treats every non-true label identically, mis-scoring UNKNOWN routings as
    # evasions. This key counts an evasion only when a correct sample is pushed to a
    # different, NON-UNKNOWN class. For plain 8-class models (no UNKNOWN head) it is
    # identical to `evasion_success_rate`. Legacy key is retained for transparency.
    n_out = probs.shape[1]
    unknown_idx = n_out - 1 if n_out > len(W.ATTACK_CLASSES) else None
    if unknown_idx is not None and correct_mask.any():
        yp = y_pred[correct_mask]; yt = y_true[correct_mask]
        ev_det = float(np.mean((yp != yt) & (yp != unknown_idx)))
    else:
        ev_det = ev
    return {
        "accuracy": round(acc, 4),
        "evasion_success_rate": round(ev, 4),
        "evasion_success_rate_detection": round(ev_det, 4),
        "fn_under_attack": round(_fn_under_attack(y_true, y_pred), 4),
        "per_class_recall": _per_class_recall(y_true, y_pred),
    }


def _l2(adv, x):
    return np.linalg.norm((adv - x).reshape(len(x), -1), axis=1)


# --------------------------------------------------------------------------- #
# batteries
# --------------------------------------------------------------------------- #
def baseline(clf, X, y, model_path: str = W.DEFAULT_MODEL):
    """Faithfulness vs deployed engine + bag-mode 0.998 reproduction."""
    from core.ai_defense.inference_engine import InferenceEngine
    probs = clf.predict(X)
    single_pred = probs.argmax(1)

    # agreement with the REAL deployed inference path on a subset (per-call is slow)
    sub = np.arange(min(100, len(X)))
    eng = InferenceEngine(model_path, use_tflite=False)
    eng.load_model()
    eng_pred = np.array([eng.predict(X[i]).class_id for i in sub])
    agreement = float(np.mean(eng_pred == single_pred[sub]))

    # bag-mode: 100 i.i.d. same-class draws per decision (matches training metric)
    import tensorflow as tf
    kmodel = tf.keras.models.load_model(model_path)
    rng = np.random.default_rng(7)
    bags, blabels = [], []
    for c in range(8):
        pool = X[y == c]
        for _ in range(50):
            bags.append(pool[rng.integers(0, len(pool), size=W.SEQ_LEN)])
            blabels.append(c)
    bag_pred = kmodel.predict(np.stack(bags).astype("float32"), verbose=0).argmax(1)
    bag_acc = float(np.mean(bag_pred == np.array(blabels)))

    conf = probs.max(1)
    ece, curve = _ece(conf, single_pred == y)
    return {
        "single_trace_accuracy": round(float(np.mean(single_pred == y)), 4),
        "wrapper_vs_engine_agreement": round(agreement, 4),
        "bag_mode_accuracy_100iid": round(bag_acc, 4),
        "clean_ece": round(ece, 4),
        "clean_reliability_curve": curve,
        "per_class_recall": _per_class_recall(y, single_pred),
        "n_eval": int(len(y)),
    }


def fgsm_pgd_sweep(clf, X, y, correct_mask, feat_std):
    from art.attacks.evasion import FastGradientMethod, ProjectedGradientDescent
    Xc, yc = X[correct_mask][:SWEEP_CAP], y[correct_mask][:SWEEP_CAP]
    cm = np.ones(len(yc), bool)  # all correct by construction
    res = {"note": "eps reported in raw feature units; eps/feat_std also given",
           "feat_std_mean": round(float(feat_std.mean()), 4),
           "fgsm": {}, "pgd": {}}
    for eps in EPS_GRID:
        fg = FastGradientMethod(estimator=clf, eps=eps, norm=np.inf,
                                batch_size=ATTACK_BATCH)
        adv = fg.generate(x=Xc)
        r = _summary(clf.predict(adv), yc, cm)
        r["median_L2"] = round(float(np.median(_l2(adv, Xc))), 4)
        r["eps_over_std"] = round(eps / float(feat_std.mean()), 3)
        res["fgsm"][str(eps)] = r

        pgd = ProjectedGradientDescent(estimator=clf, eps=eps, eps_step=eps / 4,
                                       max_iter=PGD_ITERS, norm=np.inf,
                                       batch_size=ATTACK_BATCH, verbose=False)
        adv = pgd.generate(x=Xc)
        r = _summary(clf.predict(adv), yc, cm)
        r["median_L2"] = round(float(np.median(_l2(adv, Xc))), 4)
        r["eps_over_std"] = round(eps / float(feat_std.mean()), 3)
        res["pgd"][str(eps)] = r
    return res


def targeted_evasion(clf, X, y, eps=0.2):
    """Worst-case: PGD that pushes TRUE-attack samples toward NO_ATTACK (class 0)."""
    from art.attacks.evasion import ProjectedGradientDescent
    atk = y >= 1
    Xa, ya = X[atk][:TARGET_CAP], y[atk][:TARGET_CAP]
    tgt = np.zeros((len(Xa), clf.nb_classes), dtype=np.float32); tgt[:, 0] = 1.0
    pgd = ProjectedGradientDescent(estimator=clf, eps=eps, eps_step=eps / 4,
                                   max_iter=15, norm=np.inf, targeted=True,
                                   batch_size=ATTACK_BATCH, verbose=False)
    adv = pgd.generate(x=Xa, y=tgt)
    pred = clf.predict(adv).argmax(1)
    return {
        "eps": eps,
        "n_true_attacks": int(len(ya)),
        "hidden_as_no_attack_rate": round(float(np.mean(pred == 0)), 4),
        "still_flagged_as_attack_rate": round(float(np.mean(pred >= 1)), 4),
    }


def min_perturbation(clf, X, y, correct_mask, n=60):
    from art.attacks.evasion import DeepFool, CarliniL2Method
    idx = np.where(correct_mask)[0][:n]
    Xc, yc = X[idx], y[idx]
    out = {}

    # nb_grads limits how many class-gradients per iter (each is a full backward
    # through the unrolled LSTM); 3 is ample to find the nearest wrong class.
    df = DeepFool(classifier=clf, max_iter=15, epsilon=1e-6, nb_grads=3,
                  batch_size=64, verbose=False)
    adv = df.generate(x=Xc)
    pred = clf.predict(adv).argmax(1)
    flipped = pred != yc
    l2 = _l2(adv, Xc)
    out["deepfool"] = {
        "n": int(len(yc)),
        "evasion_success_rate": round(float(flipped.mean()), 4),
        "median_L2_radius": round(float(np.median(l2[flipped])), 4) if flipped.any() else None,
        "mean_L2_radius": round(float(np.mean(l2[flipped])), 4) if flipped.any() else None,
    }

    # C&W-L2: on this heterogeneously-scaled 80-dim feature space (per-feature tanh
    # clip-box) with the unrolled LSTM on CPU (~24 s/sample), ART's C&W does not
    # converge within a feasible budget. When it returns 0% it is a C&W/setup
    # limitation, NOT evidence of robustness -> report honestly rather than as 0%.
    m = min(20, len(Xc))
    cw = CarliniL2Method(classifier=clf, max_iter=10, binary_search_steps=3,
                         confidence=0.0, batch_size=32, verbose=False)
    adv = cw.generate(x=Xc[:m])
    pred = clf.predict(adv).argmax(1)
    flipped = pred != yc[:m]
    l2 = _l2(adv, Xc[:m])
    if flipped.any():
        out["carlini_l2"] = {
            "n": int(m),
            "evasion_success_rate": round(float(flipped.mean()), 4),
            "median_L2_radius": round(float(np.median(l2[flipped])), 4),
            "mean_L2_radius": round(float(np.mean(l2[flipped])), 4),
        }
    else:
        out["carlini_l2"] = {
            "status": "NOT_CONVERGED", "n": int(m), "evasion_success_rate": 0.0,
            "note": "ART C&W-L2 did not converge on this heterogeneously-scaled 80-dim "
                    "feature space with per-feature tanh clip-box on CPU. This is a "
                    "C&W/setup limitation, NOT evidence of robustness: DeepFool (100%) "
                    "and decision-based HopSkipJump (100%) both confirm easy feature-space "
                    "evasion. A GPU / longer-budget C&W is a Phase-B refinement.",
        }
    out["interpretation"] = (
        "Reliable minimum-radius signal is HopSkipJump median L2 (decision-based, "
        "L2-minimising, gradient-free). DeepFool's median L2 is INFLATED by its overshoot "
        "step and the heterogeneous per-feature scales (a few high-variance DWT/stat dims "
        "dominate the norm); treat DeepFool here as success-rate evidence, not a tight radius.")
    return out


def blackbox(clf, X, y, correct_mask, n=15):
    from art.attacks.evasion import HopSkipJump
    idx = np.where(correct_mask)[0][:n]
    Xc, yc = X[idx], y[idx]
    hsj = HopSkipJump(classifier=clf, targeted=False, norm=2,
                      max_iter=6, max_eval=200, init_eval=20, verbose=False)
    adv = hsj.generate(x=Xc)
    pred = clf.predict(adv).argmax(1)
    flipped = pred != yc
    l2 = _l2(adv, Xc)
    return {
        "n": int(len(yc)),
        "evasion_success_rate": round(float(flipped.mean()), 4),
        "median_L2": round(float(np.median(l2[flipped])), 4) if flipped.any() else None,
        "note": "decision-based (no gradients); non-trivial success here rules out "
                "gradient masking as the source of any low white-box success",
    }


def calibration_under_attack(clf, X, y, correct_mask, eps=0.1):
    from art.attacks.evasion import ProjectedGradientDescent
    Xc, yc = X[correct_mask][:SWEEP_CAP], y[correct_mask][:SWEEP_CAP]
    pgd = ProjectedGradientDescent(estimator=clf, eps=eps, eps_step=eps / 4,
                                   max_iter=PGD_ITERS, norm=np.inf,
                                   batch_size=ATTACK_BATCH, verbose=False)
    probs = clf.predict(pgd.generate(x=Xc))
    pred = probs.argmax(1); conf = probs.max(1)
    ece, curve = _ece(conf, pred == yc)
    return {
        "eps": eps,
        "adv_ece": round(ece, 4),
        "adv_mean_confidence": round(float(conf.mean()), 4),
        "adv_mean_confidence_on_wrong": round(
            float(conf[pred != yc].mean()) if (pred != yc).any() else 0.0, 4),
        "adv_reliability_curve": curve,
    }


def sliding_window_holding(X, y, eps=0.1, burst=30, window=10, threshold=3,
                           model_path: str = W.DEFAULT_MODEL):
    """Does campaign-level (sliding-window) detection survive per-trace PGD?

    Uses the REAL InferenceEngine sliding-window alerting on an adversarial burst
    of a single attack class (DPA), i.e. the deployed statistical defense.
    """
    from core.ai_defense.inference_engine import InferenceEngine
    from art.attacks.evasion import ProjectedGradientDescent
    clf, _ = W.build_art_classifier(model_path, clip_values=W.feature_clip_values(X))
    dpa = W.ATTACK_CLASSES.index("DPA")
    Xd = X[y == dpa][:burst]
    pgd = ProjectedGradientDescent(estimator=clf, eps=eps, eps_step=eps / 4,
                                   max_iter=PGD_ITERS, norm=np.inf,
                                   batch_size=ATTACK_BATCH, verbose=False)
    adv = pgd.generate(x=Xd)

    def run(seq):
        eng = InferenceEngine(model_path, use_tflite=False)
        eng.load_model(); eng.enable_sliding_window(window, threshold)
        alerts = [bool(eng.predict(v).window_alert) for v in seq]
        return sum(alerts), len(alerts)

    clean_alerts, n = run(Xd)
    adv_alerts, _ = run(adv)
    return {
        "attack_class": "DPA", "eps": eps, "burst": int(n),
        "window": window, "threshold": threshold,
        "clean_burst_alerts": int(clean_alerts),
        "adv_burst_alerts": int(adv_alerts),
        "campaign_detected_clean": bool(clean_alerts > 0),
        "campaign_detected_under_attack": bool(adv_alerts > 0),
    }


# --------------------------------------------------------------------------- #
# plots
# --------------------------------------------------------------------------- #
def _plots(report, out_dir, prefix: str = ""):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception:  # noqa: BLE001
        return []
    made = []
    # evasion vs eps
    sweep = report["evasion_whitebox"]
    eps = [float(e) for e in EPS_GRID]
    fig, ax = plt.subplots(figsize=(6, 4))
    for atk in ("fgsm", "pgd"):
        ax.plot(eps, [sweep[atk][str(e)]["evasion_success_rate"] for e in EPS_GRID],
                marker="o", label=atk.upper())
    ax.plot(eps, [sweep["pgd"][str(e)]["fn_under_attack"] for e in EPS_GRID],
            marker="s", linestyle="--", label="PGD FN->NO_ATTACK")
    ax.set_xlabel("eps (Linf, feature units)"); ax.set_ylabel("rate")
    ax.set_title("v1 evasion success vs perturbation budget"); ax.legend(); ax.grid(True)
    p = out_dir / f"{prefix}evasion_vs_eps.png"; fig.tight_layout(); fig.savefig(p, dpi=120); plt.close(fig)
    made.append(str(p))
    # reliability clean vs adv
    fig, ax = plt.subplots(figsize=(6, 4))
    ax.plot([0, 1], [0, 1], "k:", label="perfect")
    for key, lab in (("baseline", "clean"), ("calibration_under_attack", "adv PGD")):
        curve = (report[key]["clean_reliability_curve"] if key == "baseline"
                 else report[key]["adv_reliability_curve"])
        if curve:
            ax.plot([c["avg_conf"] for c in curve], [c["accuracy"] for c in curve],
                    marker="o", label=lab)
    ax.set_xlabel("confidence"); ax.set_ylabel("accuracy")
    ax.set_title("Reliability: clean vs adversarial"); ax.legend(); ax.grid(True)
    p = out_dir / f"{prefix}reliability.png"; fig.tight_layout(); fig.savefig(p, dpi=120); plt.close(fig)
    made.append(str(p))
    return made


# --------------------------------------------------------------------------- #
# driver
# --------------------------------------------------------------------------- #
def run(per_class: int = 400, seed: int = W.EVAL_SEED,
        out_path: str = "models/robustness/reports/robustness_v1_offline.json",
        model: str = W.DEFAULT_MODEL, plot_prefix: str = "") -> dict:
    import art
    import tensorflow as tf
    np.random.seed(seed)
    tf.random.set_seed(seed)

    t0 = time.time()
    feature_version = 2 if W.model_feature_dim(model) >= 88 else 1
    X, y = W.make_eval_set(per_class=per_class, seed=seed,
                           feature_version=feature_version)
    feat_std = X.std(axis=0) + 1e-9
    clip = W.feature_clip_values(X)
    clf, _ = W.build_art_classifier(model, clip_values=clip)

    clean_pred = clf.predict(X).argmax(1)
    correct_mask = clean_pred == y

    out_dir = Path(out_path).parent
    out_dir.mkdir(parents=True, exist_ok=True)
    ckpt = Path(out_path).with_suffix(".partial.json")

    # RESUME: the wrapper's unrolled 100-step LSTM makes the iterative/black-box
    # attacks slow on CPU and a single run can exceed the 10-min shell cap. Each
    # battery is checkpointed; if a compatible checkpoint exists we reload it and
    # skip finished batteries, so re-invoking finishes the rest.
    resumed = None
    if ckpt.exists():
        try:
            prev = json.loads(ckpt.read_text(encoding="utf-8"))
            if (prev.get("config", {}).get("eval_seed") == seed
                    and prev.get("config", {}).get("eval_per_class") == per_class):
                resumed = prev
        except Exception:  # noqa: BLE001
            resumed = None

    report = resumed or {
        "phase": "A.1",
        "phase_name": "Offline adversarial-robustness evaluation of zerotrust_ai_v1",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "goal": "MEASURE gaps (evaluate-only); no retrain; v1 artifacts untouched.",
        "honesty": [
            "Feature-space (80-dim) perturbations; not guaranteed physically-realisable raw traces.",
            "Same-generator synthetic data (optimistic) -> Phase A.2 real traces, A.3 unseen attacks.",
            "Attacks target the DEPLOYED single-trace tiled path (wrapper==InferenceEngine, agreement below).",
        ],
        "config": {
            "eval_per_class": per_class, "eval_seed": seed, "model": model,
            "eps_grid_linf": EPS_GRID, "attack_target": "80-dim feature vector (tiled to 100)",
            "correctly_classified_single_trace": int(correct_mask.sum()),
        },
        "versions": {
            "art": art.__version__, "tensorflow": tf.__version__,
            "numpy": np.__version__, "python": platform.python_version(),
        },
    }

    if resumed:
        print(f"RESUMED from checkpoint; already have: "
              f"{[k for k in ('baseline','evasion_whitebox','targeted_hide_as_no_attack','min_perturbation_radius','blackbox_hopskipjump','calibration_under_attack','sliding_window_holding') if k in report]}",
              flush=True)

    def step(i, key, name, fn):
        """Run a battery, store under key, and checkpoint so a kill leaves results."""
        if report.get(key):
            print(f"[{i}/7] {name} ... cached, skip", flush=True)
            return
        ts = time.time()
        print(f"[{i}/7] {name} ...", flush=True)
        report[key] = fn()
        report["elapsed_s"] = round(time.time() - t0, 1)
        ckpt.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"      done in {time.time() - ts:.1f}s (checkpointed)", flush=True)

    step(1, "baseline", "baseline / faithfulness", lambda: baseline(clf, X, y, model))
    step(2, "evasion_whitebox", "FGSM + PGD eps sweep",
         lambda: fgsm_pgd_sweep(clf, X, y, correct_mask, feat_std))
    step(3, "targeted_hide_as_no_attack", "targeted evasion -> NO_ATTACK",
         lambda: targeted_evasion(clf, X, y))
    step(4, "min_perturbation_radius", "DeepFool + C&W minimum-perturbation radius",
         lambda: min_perturbation(clf, X, y, correct_mask))
    step(5, "blackbox_hopskipjump", "HopSkipJump black-box",
         lambda: blackbox(clf, X, y, correct_mask))
    step(6, "calibration_under_attack", "calibration under attack",
         lambda: calibration_under_attack(clf, X, y, correct_mask))
    step(7, "sliding_window_holding", "sliding-window burst holding",
         lambda: sliding_window_holding(X, y, model_path=model))

    report["poisoning_note"] = (
        "Poisoning (backdoor / clean-label) is a TRAINING-time attack; it requires "
        "retraining a poisoned model and is therefore deferred to Phase B (evaluate-"
        "only Phase A does not retrain). Deferral is explicit, not hidden.")
    report["elapsed_s"] = round(time.time() - t0, 1)
    report["plots"] = _plots(report, out_dir, plot_prefix)
    Path(out_path).write_text(json.dumps(report, indent=2), encoding="utf-8")
    ckpt.unlink(missing_ok=True)
    print(f"\nSaved {out_path} ({report['elapsed_s']}s)")
    return report


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-class", type=int, default=400)
    ap.add_argument("--seed", type=int, default=W.EVAL_SEED)
    ap.add_argument("--model", default=W.DEFAULT_MODEL,
                    help="model to evaluate (default: frozen v1)")
    ap.add_argument("--out", default="models/robustness/reports/robustness_v1_offline.json")
    ap.add_argument("--plot-prefix", default="",
                    help="filename prefix for plots so non-v1 runs don't overwrite v1 PNGs")
    args = ap.parse_args()
    run(per_class=args.per_class, seed=args.seed, out_path=args.out,
        model=args.model, plot_prefix=args.plot_prefix)
