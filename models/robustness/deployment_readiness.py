"""STEP 1 / Phase A.4 — DEPLOYMENT-READINESS metric suite for ``zerotrust_ai_v1``.

Consolidates every metric a Phase-B training run needs to target, across every
operational scenario, so the next session can aggressively harden v1 -> v2 against
concrete, ranked weaknesses. EVALUATE-ONLY: v1 / core / verified artifacts untouched.

Batteries (all routed through the DEPLOYED InferenceEngine via ``evaluate_ood.Predictor``)
  1. closed_set_classification — full 8-class metrics on a reseeded synthetic held-out
     set: confusion matrix, per-class precision/recall/F1/support, macro/weighted avg,
     one-vs-rest ROC-AUC + PR-AUC, calibration (ECE/MCE/Brier + reliability), and the
     binary attack-vs-benign ROC/PR (the deployment decision).
  2. decision_mode_sweep — single-trace vs bag-N (N sweep) vs sliding-window; how the
     deployed aggregation modes trade accuracy for latency.
  3. threshold_sweep — attack-probability threshold vs TPR/FPR/precision/F1; emits a
     RECOMMENDED operating point (max-F1 and FPR<=1% points).
  4. real_world_misalignment — real ASCAD traces across desync0/50/100 (capture jitter),
     RAW + DOMAIN-MATCHED, benign specificity + DPA-transfer recall. The real-silicon
     deployment story + the misalignment robustness curve.
  5. operating_conditions — SNR/noise sweep + trace-length sweep on synthetic (robustness
     envelope).
  6. latency_throughput — p50/p95/p99 latency, throughput, model size (deployment SLOs).
  7. prior_evidence — pulls A.1 (adversarial) + A.2/A.3 (OOD/open-set) headline numbers
     from their reports if present, so the readiness view is complete in one file.
  8. weakness_map — ranked, actionable Phase-B punch list derived from the above.

HONESTY: synthetic batteries use the same generators v1 trained on (optimistic upper
bound); real batteries are cross-domain ASCAD (2-class NO_ATTACK/DPA subset). Real vs
synthetic is never blurred. Public real datasets are all power-SCA on AES — the EM/
timing/cache/fault classes are validated on synthetic only (documented, not hidden).
"""
from __future__ import annotations

import json
import platform
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from models.robustness.evaluate_ood import ATTACK_CLASSES, DEFAULT_MODEL, EVAL_SEED, Predictor
from models.robustness.evaluate_robustness import _ece

REPORT_DIR = Path("models/robustness/reports")
OUT_PATH = REPORT_DIR / "deployment_readiness_v1.json"


# --------------------------------------------------------------------------- #
# metric helpers
# --------------------------------------------------------------------------- #
def _calibration(probs: np.ndarray, y: np.ndarray) -> dict:
    """ECE / MCE / multiclass-Brier + reliability curve for a softmax head."""
    conf = probs.max(1)
    pred = probs.argmax(1)
    ece, curve = _ece(conf, pred == y)
    mce = max((abs(c["avg_conf"] - c["accuracy"]) for c in curve), default=0.0)
    onehot = np.eye(probs.shape[1])[y]
    brier = float(np.mean(np.sum((probs - onehot) ** 2, axis=1)))
    return {"ece": round(float(ece), 4), "mce": round(float(mce), 4),
            "brier": round(brier, 4), "reliability_curve": curve}


def _auc_block(y: np.ndarray, probs: np.ndarray) -> dict:
    """One-vs-rest ROC-AUC + PR-AUC (macro/weighted) + per-class, robust to edge cases."""
    from sklearn.metrics import roc_auc_score, average_precision_score
    out = {}
    try:
        # per-class one-vs-rest (== sklearn multi_class="ovr"), computed
        # manually so models with an extra UNKNOWN output (no true samples in
        # the closed-set eval) still yield the 8-class OvR averages
        present = [c for c in range(probs.shape[1]) if (y == c).any()]
        aucs = np.array([roc_auc_score((y == c).astype(int), probs[:, c])
                         for c in present])
        sup = np.array([(y == c).sum() for c in present], dtype=float)
        out["roc_auc_ovr_macro"] = round(float(aucs.mean()), 4)
        out["roc_auc_ovr_weighted"] = round(float(
            np.average(aucs, weights=sup)), 4)
    except ValueError as exc:
        out["roc_auc_note"] = f"skipped: {exc}"
    onehot = np.eye(probs.shape[1])[y]
    from models.robustness.evaluate_ood import class_names_for
    names = class_names_for(probs.shape[1])
    per_class = {}
    for c in range(probs.shape[1]):
        if onehot[:, c].sum() == 0:
            continue
        per_class[names[c]] = round(float(
            average_precision_score(onehot[:, c], probs[:, c])), 4)
    out["pr_auc_per_class"] = per_class
    out["pr_auc_macro"] = round(float(np.mean(list(per_class.values()))), 4)
    return out


def _binary_attack_curves(y: np.ndarray, probs: np.ndarray) -> dict:
    """Attack-vs-benign (class0 = benign) ROC/PR on p_attack = 1 - P(NO_ATTACK)."""
    from sklearn.metrics import roc_auc_score, average_precision_score
    y_attack = (y >= 1).astype(int)
    p_attack = 1.0 - probs[:, 0]
    return {
        "attack_roc_auc": round(float(roc_auc_score(y_attack, p_attack)), 4),
        "attack_pr_auc": round(float(average_precision_score(y_attack, p_attack)), 4),
        "prevalence_attack": round(float(y_attack.mean()), 4),
    }


# --------------------------------------------------------------------------- #
# 1. closed-set classification
# --------------------------------------------------------------------------- #
def closed_set_classification(pred, X, y) -> dict:
    from sklearn.metrics import confusion_matrix, precision_recall_fscore_support
    dist = pred.distribution(X)
    yp, probs = dist["class_ids"], dist["probs"]
    p, r, f1, sup = precision_recall_fscore_support(
        y, yp, labels=list(range(8)), zero_division=0)
    per_class = {ATTACK_CLASSES[c]: {"precision": round(float(p[c]), 4),
                                     "recall": round(float(r[c]), 4),
                                     "f1": round(float(f1[c]), 4),
                                     "support": int(sup[c])} for c in range(8)}
    from models.robustness.evaluate_ood import class_names_for
    n_out = probs.shape[1]                 # 9 for v3+ (UNKNOWN head), 8 for v1/v2
    cm = confusion_matrix(y, yp, labels=list(range(n_out)))
    macro_f1 = round(float(np.mean(f1)), 4)
    weighted_f1 = round(float(np.average(f1, weights=sup)), 4)
    return {
        "single_trace_accuracy": round(float(np.mean(yp == y)), 4),
        "macro_f1": macro_f1, "weighted_f1": weighted_f1,
        "per_class": per_class,
        "confusion_matrix": cm.tolist(),
        "confusion_labels": class_names_for(n_out),
        "auc": _auc_block(y, probs),
        "binary_attack_detection": _binary_attack_curves(y, probs),
        "calibration": _calibration(probs, y),
        "n_eval": int(len(y)),
    }


# --------------------------------------------------------------------------- #
# 2. decision-mode sweep
# --------------------------------------------------------------------------- #
def decision_mode_sweep(pred, X, y) -> dict:
    single = float(np.mean(pred.distribution(X)["class_ids"] == y))
    bag = {}
    for n in (1, 5, 10, 25, 50, 100):
        bag[str(n)] = round(pred.bag_accuracy(X, y, bag_size=n), 4)
    # sliding-window: detection on an attack burst vs false alarms on benign, small grid
    dpa = ATTACK_CLASSES.index("DPA")
    Xatk = X[y == dpa][:120]
    Xben = X[y == 0][:120]
    sw = {}
    for window, thr in ((10, 3), (10, 5), (20, 5), (20, 8)):
        det = pred.sliding_window_alerts(Xatk, window, thr)["window_alerts"]
        fa = pred.sliding_window_alerts(Xben, window, thr)["window_alerts"]
        sw[f"w{window}_t{thr}"] = {"attack_alerts": int(det), "benign_false_alerts": int(fa),
                                   "burst": 120}
    return {"single_trace_accuracy": round(single, 4),
            "bag_accuracy_by_N": bag,
            "sliding_window_grid": sw,
            "note": "bag-N trades N traces/decision for accuracy; sliding-window trades "
                    "detection latency for fewer false alarms."}


# --------------------------------------------------------------------------- #
# 3. threshold sweep -> operating point
# --------------------------------------------------------------------------- #
def threshold_sweep(pred, X, y) -> dict:
    dist = pred.distribution(X)
    probs = dist["probs"]
    y_attack = (y >= 1).astype(int)
    p_attack = 1.0 - probs[:, 0]
    grid = np.round(np.linspace(0.05, 0.95, 19), 2)
    rows, best_f1, best = [], -1.0, None
    fpr_target = None
    for t in grid:
        pos = p_attack >= t
        tp = int(np.sum(pos & (y_attack == 1)))
        fp = int(np.sum(pos & (y_attack == 0)))
        fn = int(np.sum(~pos & (y_attack == 1)))
        tn = int(np.sum(~pos & (y_attack == 0)))
        tpr = tp / max(1, tp + fn)
        fpr = fp / max(1, fp + tn)
        prec = tp / max(1, tp + fp)
        f1 = 2 * prec * tpr / max(1e-9, prec + tpr)
        row = {"threshold": float(t), "tpr": round(tpr, 4), "fpr": round(fpr, 4),
               "precision": round(prec, 4), "f1": round(f1, 4)}
        rows.append(row)
        if f1 > best_f1:
            best_f1, best = f1, row
        if fpr <= 0.01 and fpr_target is None:
            fpr_target = row
    return {"curve": rows,
            "recommended_max_f1": best,
            "recommended_fpr_le_1pct": fpr_target or "no threshold achieves FPR<=1%",
            "note": "operating point on p_attack = 1 - P(NO_ATTACK); pick per deployment "
                    "risk appetite (max-F1 vs FPR-capped)."}


# --------------------------------------------------------------------------- #
# 4. real-world misalignment (ASCAD desync sweep)
# --------------------------------------------------------------------------- #
def real_world_misalignment(pred, seed) -> dict:
    from models.robustness.fetch_real_traces import load_named, source_device, READINESS_SET
    from models.robustness.real_trace_ood import build_cohorts
    from models.training_data.generate_dataset import batch_power_features
    out = {"datasets": {}, "note": "real ASCAD ATMega power traces; 2-class NO_ATTACK/DPA "
           "cross-domain subset. desync = capture misalignment (real deployment stressor)."}
    for name in READINESS_SET:
        raw = load_named(name, max_traces=1000)
        if raw is None:
            out["datasets"][name] = {"status": "unavailable_offline"}
            continue
        cohorts, meta = build_cohorts(raw, seed)
        block = {"device": source_device(name), "meta": meta, "regimes": {}}
        for regime, cohs in cohorts.items():
            fv = pred.feature_version
            b = pred.distribution(batch_power_features(cohs["NO_ATTACK"], fv))["class_ids"]
            d = pred.distribution(batch_power_features(cohs["DPA"], fv))["class_ids"]
            block["regimes"][regime] = {
                "benign_specificity": round(float(np.mean(b == 0)), 4),
                "benign_false_positive_rate": round(float(np.mean(b >= 1)), 4),
                "dpa_any_attack_recall": round(float(np.mean(d >= 1)), 4),
                "dpa_exact_recall": round(float(np.mean(d == ATTACK_CLASSES.index("DPA"))), 4),
            }
        out["datasets"][name] = block
    return out


# --------------------------------------------------------------------------- #
# 5. operating conditions (noise + trace length)
# --------------------------------------------------------------------------- #
def operating_conditions(pred, seed) -> dict:
    from models.robustness.art_wrapper import make_eval_set
    from models.training_data.generate_dataset import GENERATORS, batch_power_features
    rng = np.random.default_rng(seed + 7)

    # noise/SNR: add gaussian noise to the RAW synthetic trace before feature extraction
    noise = {}
    for sigma in (0.0, 0.05, 0.1, 0.2, 0.4):
        xs, ys = [], []
        for c, gen in enumerate(GENERATORS):
            raw = gen(60, 2000, np.random.default_rng(seed + 1000 + c))
            raw = raw + rng.normal(0.0, sigma, raw.shape).astype(np.float32)
            xs.append(batch_power_features(raw, pred.feature_version)); ys.extend([c] * 60)
        X = np.concatenate(xs).astype(np.float32); Y = np.asarray(ys)
        acc = float(np.mean(pred.distribution(X)["class_ids"] == Y))
        noise[str(sigma)] = round(acc, 4)

    # trace-length: v1 features are length-invariant (FFT-binned/DWT) -> test robustness
    length = {}
    for n in (1000, 2000, 4000):
        xs, ys = [], []
        for c, gen in enumerate(GENERATORS):
            raw = gen(60, n, np.random.default_rng(seed + 2000 + c))
            xs.append(batch_power_features(raw, pred.feature_version)); ys.extend([c] * 60)
        X = np.concatenate(xs).astype(np.float32); Y = np.asarray(ys)
        length[str(n)] = round(float(np.mean(pred.distribution(X)["class_ids"] == Y)), 4)

    return {"accuracy_vs_noise_sigma": noise,
            "accuracy_vs_trace_length": length,
            "note": "noise added in raw-trace units before the 80-dim feature bridge; "
                    "trace-length varies the sample count fed to batch_power_features."}


# --------------------------------------------------------------------------- #
# 6. latency / throughput / size
# --------------------------------------------------------------------------- #
def latency_throughput(pred, X, model: str = DEFAULT_MODEL) -> dict:
    eng = pred._engine()
    eng.reset_stats()
    _ = eng.predict_batch(X[:512], batch_size=64)
    stats = eng.get_throughput_stats()
    size_mb = round(Path(model).stat().st_size / 1e6, 3) if Path(model).exists() else None
    return {"throughput": stats, "model_size_mb": size_mb,
            "latency_target_ms": eng.LATENCY_TARGET_MS,
            "note": "batched deployed InferenceEngine path on CPU; per-sample latency."}


# --------------------------------------------------------------------------- #
# 7. prior evidence (A.1 / A.2 / A.3)
# --------------------------------------------------------------------------- #
def prior_evidence(offline_report: str = "robustness_v1_offline.json",
                   ood_report: str = "robustness_v1_ood.json") -> dict:
    out = {}
    off = REPORT_DIR / offline_report
    ood = REPORT_DIR / ood_report
    if off.exists():
        j = json.loads(off.read_text(encoding="utf-8"))
        pgd = j.get("evasion_whitebox", {}).get("pgd", {})
        out["A1_adversarial"] = {
            "pgd_eps0.1_evasion": pgd.get("0.1", {}).get("evasion_success_rate"),
            "hopskipjump_evasion": j.get("blackbox_hopskipjump", {}).get("evasion_success_rate"),
            "clean_ece": j.get("baseline", {}).get("clean_ece"),
        }
    if ood.exists():
        j = json.loads(ood.read_text(encoding="utf-8"))
        ua = j.get("unseen_attacks", {})
        out["A3_open_set"] = {"mean_open_set_recall": ua.get("mean_open_set_recall"),
                              "worst_attack": ua.get("worst_attack")}
        dm = j.get("real_trace_ood", {}).get("regimes", {}).get("domain_matched", {})
        if dm:
            out["A2_real_domain_matched"] = {
                "benign_specificity": dm.get("NO_ATTACK", {}).get("specificity"),
                "dpa_any_attack_recall": dm.get("DPA", {}).get("any_attack_recall")}
    return out or {"note": "prior A.1/A.2/A.3 reports not found in reports/."}


# --------------------------------------------------------------------------- #
# 8. weakness map (Phase-B punch list)
# --------------------------------------------------------------------------- #
def weakness_map(report) -> dict:
    items = []
    cs = report.get("closed_set_classification", {})
    for cls, m in cs.get("per_class", {}).items():
        if m["recall"] < 0.6:
            items.append({"area": f"class:{cls}", "metric": "recall",
                          "value": m["recall"], "severity": "high" if m["recall"] < 0.3 else "med"})
    oc = report.get("operating_conditions", {})
    nz = oc.get("accuracy_vs_noise_sigma", {})
    if nz and min(nz.values()) < 0.6:
        worst = min(nz.items(), key=lambda kv: kv[1])
        items.append({"area": "noise_robustness", "metric": f"acc@sigma={worst[0]}",
                      "value": worst[1], "severity": "med"})
    pe = report.get("prior_evidence", {})
    if pe.get("A3_open_set", {}).get("mean_open_set_recall") is not None:
        v = pe["A3_open_set"]["mean_open_set_recall"]
        if v < 0.6:
            items.append({"area": "open_set/zero_day", "metric": "mean_open_set_recall",
                          "value": v, "severity": "high",
                          "note": f"blind on {pe['A3_open_set'].get('worst_attack')}"})
    rw = report.get("real_world_misalignment", {}).get("datasets", {})
    for name, blk in rw.items():
        raw = blk.get("regimes", {}).get("raw", {})
        if raw and raw.get("benign_specificity", 1.0) < 0.5:
            items.append({"area": f"real_raw:{name}", "metric": "benign_specificity",
                          "value": raw["benign_specificity"], "severity": "high",
                          "note": "raw real scale OOD -> needs input normaliser / adv-train"})
    items.sort(key=lambda d: (d["severity"] != "high", d["value"]))
    return {"phase_b_punch_list": items,
            "summary": f"{len(items)} ranked weaknesses; feed to Phase-B v2 training."}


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

    # confusion matrix heatmap
    try:
        cm = np.array(report["closed_set_classification"]["confusion_matrix"], float)
        labels = report["closed_set_classification"].get("confusion_labels",
                                                         ATTACK_CLASSES)
        k = len(labels)
        cmn = cm / cm.sum(1, keepdims=True).clip(min=1)
        fig, ax = plt.subplots(figsize=(6.5, 5.5))
        im = ax.imshow(cmn, cmap="magma", vmin=0, vmax=1)
        ax.set_xticks(range(k)); ax.set_yticks(range(k))
        ax.set_xticklabels(labels, rotation=45, ha="right", fontsize=8)
        ax.set_yticklabels(labels, fontsize=8)
        ax.set_xlabel("predicted"); ax.set_ylabel("true")
        ax.set_title("v1 single-trace confusion (row-normalised)")
        for i in range(k):
            for j in range(k):
                ax.text(j, i, f"{cmn[i,j]:.2f}", ha="center", va="center",
                        color="w" if cmn[i, j] < 0.6 else "k", fontsize=6)
        fig.colorbar(im, fraction=0.046); p = out_dir / f"{prefix}readiness_confusion.png"
        fig.tight_layout(); fig.savefig(p, dpi=120); plt.close(fig); made.append(str(p))
    except Exception:  # noqa: BLE001
        pass

    # threshold curve
    try:
        cur = report["threshold_sweep"]["curve"]
        t = [r["threshold"] for r in cur]
        fig, ax = plt.subplots(figsize=(6.5, 4))
        for k, lab in (("tpr", "TPR"), ("fpr", "FPR"), ("f1", "F1"), ("precision", "precision")):
            ax.plot(t, [r[k] for r in cur], marker=".", label=lab)
        ax.set_xlabel("attack-probability threshold"); ax.set_ylabel("rate")
        ax.set_title("Attack-vs-benign operating curve"); ax.legend(); ax.grid(True, alpha=0.3)
        p = out_dir / f"{prefix}readiness_threshold.png"
        fig.tight_layout(); fig.savefig(p, dpi=120); plt.close(fig); made.append(str(p))
    except Exception:  # noqa: BLE001
        pass

    # robustness: noise + misalignment
    try:
        fig, (a1, a2) = plt.subplots(1, 2, figsize=(11, 4))
        nz = report["operating_conditions"]["accuracy_vs_noise_sigma"]
        a1.plot([float(s) for s in nz], list(nz.values()), marker="o")
        a1.set_xlabel("added noise sigma"); a1.set_ylabel("8-class accuracy")
        a1.set_title("Noise robustness (synthetic)"); a1.grid(True, alpha=0.3); a1.set_ylim(0, 1)
        rw = report["real_world_misalignment"]["datasets"]
        desyncs, spec, rec = [], [], []
        for name, blk in rw.items():
            dm = blk.get("regimes", {}).get("domain_matched")
            if not dm:
                continue
            lvl = 0 if "desync0" in name else (50 if "desync50" in name else 100)
            desyncs.append(lvl); spec.append(dm["benign_specificity"]); rec.append(dm["dpa_any_attack_recall"])
        if desyncs:
            order = np.argsort(desyncs)
            d = np.array(desyncs)[order]
            a2.plot(d, np.array(spec)[order], marker="o", label="benign specificity")
            a2.plot(d, np.array(rec)[order], marker="s", label="DPA recall")
            a2.set_xlabel("ASCAD desync (misalignment)"); a2.set_ylabel("rate")
            a2.set_title("Real-silicon misalignment (domain-matched)")
            a2.legend(); a2.grid(True, alpha=0.3); a2.set_ylim(0, 1.05)
        p = out_dir / f"{prefix}readiness_robustness.png"
        fig.tight_layout(); fig.savefig(p, dpi=120); plt.close(fig); made.append(str(p))
    except Exception:  # noqa: BLE001
        pass
    return made


# --------------------------------------------------------------------------- #
# driver
# --------------------------------------------------------------------------- #
def run(per_class: int = 400, seed: int = EVAL_SEED,
        out_path: str = str(OUT_PATH), model: str = DEFAULT_MODEL,
        plot_prefix: str = "",
        prior_offline: str = "robustness_v1_offline.json",
        prior_ood: str = "robustness_v1_ood.json") -> dict:
    import tensorflow as tf
    from models.robustness.art_wrapper import make_eval_set
    from models.robustness.fetch_real_traces import UNAVAILABLE

    np.random.seed(seed); tf.random.set_seed(seed)
    t0 = time.time()
    pred = Predictor(model)
    # feature layout is model-driven (88-dim v4 -> version 2; else 1), so this
    # suite scores any model version without changing v1/v2/v3 report bytes.
    X, y = make_eval_set(per_class=per_class, seed=seed,
                         feature_version=pred.feature_version)

    out_dir = Path(out_path).parent
    out_dir.mkdir(parents=True, exist_ok=True)
    ckpt = Path(out_path).with_suffix(".partial.json")

    resumed = None
    if ckpt.exists():
        try:
            prev = json.loads(ckpt.read_text(encoding="utf-8"))
            if prev.get("config", {}).get("eval_seed") == seed \
                    and prev.get("config", {}).get("eval_per_class") == per_class:
                resumed = prev
        except Exception:  # noqa: BLE001
            resumed = None

    report = resumed or {
        "phase": "A.4",
        "phase_name": "Deployment-readiness metric suite for zerotrust_ai_v1",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "goal": "MEASURE every deployment/training-relevant metric (evaluate-only); v1 untouched.",
        "honesty": [
            "Synthetic batteries use the generators v1 trained on -> optimistic upper bound.",
            "Real batteries = cross-domain ASCAD (ATMega power), 2-class NO_ATTACK/DPA subset.",
            "All PUBLIC real SCA datasets are power-AES; EM/TIMING/CACHE/FAULT are synthetic-only "
            "here (real captured traces for those are not publicly available).",
            "Real vs synthetic never blurred; every battery labels its data source.",
        ],
        "unavailable_real_datasets": UNAVAILABLE,
        "config": {"eval_per_class": per_class, "eval_seed": seed, "model": model},
        "versions": {"tensorflow": tf.__version__, "numpy": np.__version__,
                     "python": platform.python_version()},
    }
    if resumed:
        print(f"RESUMED; have: {[k for k in report if k not in ('phase','phase_name','timestamp','goal','honesty','config','versions','unavailable_real_datasets')]}",
              flush=True)

    BATTERIES = [
        ("closed_set_classification", "8-class metrics + AUC + calibration",
         lambda: closed_set_classification(pred, X, y)),
        ("decision_mode_sweep", "single / bag-N / sliding-window",
         lambda: decision_mode_sweep(pred, X, y)),
        ("threshold_sweep", "attack-threshold operating curve",
         lambda: threshold_sweep(pred, X, y)),
        ("real_world_misalignment", "ASCAD desync0/50/100 real-silicon",
         lambda: real_world_misalignment(pred, seed)),
        ("operating_conditions", "noise + trace-length sweeps",
         lambda: operating_conditions(pred, seed)),
        ("latency_throughput", "deployment SLOs",
         lambda: latency_throughput(pred, X, model)),
        ("prior_evidence", "A.1/A.2/A.3 headline pull",
         lambda: prior_evidence(prior_offline, prior_ood)),
    ]

    def step(i, key, name, fn):
        if report.get(key):
            print(f"[{i}/{len(BATTERIES)}] {name} ... cached, skip", flush=True); return
        ts = time.time(); print(f"[{i}/{len(BATTERIES)}] {name} ...", flush=True)
        report[key] = fn()
        report["elapsed_s"] = round(time.time() - t0, 1)
        ckpt.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"      done in {time.time() - ts:.1f}s (checkpointed)", flush=True)

    for i, (key, name, fn) in enumerate(BATTERIES, 1):
        step(i, key, name, fn)

    report["weakness_map"] = weakness_map(report)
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
    ap.add_argument("--seed", type=int, default=EVAL_SEED)
    ap.add_argument("--model", default=DEFAULT_MODEL,
                    help="model to evaluate (default: frozen v1)")
    ap.add_argument("--out", default=str(OUT_PATH))
    ap.add_argument("--plot-prefix", default="",
                    help="filename prefix for plots so non-v1 runs don't overwrite v1 PNGs")
    ap.add_argument("--prior-offline", default="robustness_v1_offline.json",
                    help="A.1 report filename (in reports/) to pull prior evidence from")
    ap.add_argument("--prior-ood", default="robustness_v1_ood.json",
                    help="A.2/A.3 report filename (in reports/) to pull prior evidence from")
    args = ap.parse_args()
    run(per_class=args.per_class, seed=args.seed, out_path=args.out,
        model=args.model, plot_prefix=args.plot_prefix,
        prior_offline=args.prior_offline, prior_ood=args.prior_ood)
