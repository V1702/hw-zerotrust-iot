"""Phase A.2/A.3 driver — real-trace OOD + unseen-attack evaluation of ``zerotrust_ai_v1``.

Mirrors ``evaluate_robustness.py`` (A.1): a checkpoint/resume battery driver that
routes every cohort through the DEPLOYED ``InferenceEngine`` (single-trace tiled +
bag-mode + sliding-window) and writes ``reports/robustness_v1_ood.json`` + PNGs.

EVALUATE-ONLY: v1 artifacts, ``core/*`` and every verified-phase artifact are
untouched. Findings MEASURE cross-domain / open-set gaps and motivate Phase B; they
are the deliverable, not a pass/fail on v1. Honesty caveats are baked into the
report ``honesty[]`` block and the per-battery docstrings.
"""
from __future__ import annotations

import json
import platform
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from models.robustness.evaluate_robustness import _ece

# class order == InferenceEngine.ATTACK_CLASSES (index == model output)
ATTACK_CLASSES = ["NO_ATTACK", "SPA", "DPA", "TIMING", "EM", "FAULT",
                  "CACHE", "COMBINED"]


def class_names_for(n_out: int) -> list:
    """Class names for a model with ``n_out`` outputs. Hardened v3+ models
    append an open-set UNKNOWN head; v1/v2 return ATTACK_CLASSES unchanged
    (report JSONs for 8-class models stay byte-identical)."""
    return ATTACK_CLASSES + ["UNKNOWN"] * max(0, n_out - len(ATTACK_CLASSES))


DEFAULT_MODEL = "models/trained/zerotrust_ai_v1.h5"
EVAL_SEED = 20260702
REPORT_DIR = Path("models/robustness/reports")
OUT_PATH = REPORT_DIR / "robustness_v1_ood.json"


# --------------------------------------------------------------------------- #
# Predictor — one place that talks to the deployed engine (shared by A.2 & A.3)
# --------------------------------------------------------------------------- #
class Predictor:
    """Routes feature batches through the real InferenceEngine, exactly as deployed."""

    def __init__(self, model_path: str = DEFAULT_MODEL):
        self.model_path = model_path
        self._eng = None       # window-less engine for full-distribution scoring
        self._sw_eng = None    # dedicated engine for sliding-window bursts
        self._kmodel = None    # keras handle for bag-mode
        self._feature_version = None

    @property
    def feature_version(self) -> int:
        """Feature layout the model expects: 88-dim v4 -> 2, else -> 1. Lets the
        A.2/A.3/A.4 batteries extract the right features for any model version
        (v1/v2/v3 stay at feature_version=1 -> byte-identical reports)."""
        if self._feature_version is None:
            self._feature_version = 2 if self._engine().feature_dim >= 88 else 1
        return self._feature_version

    def _engine(self):
        if self._eng is None:
            from core.ai_defense.inference_engine import InferenceEngine
            e = InferenceEngine(self.model_path, use_tflite=False)
            e.load_model()
            self._eng = e
        return self._eng

    def _sw_engine(self):
        if self._sw_eng is None:
            from core.ai_defense.inference_engine import InferenceEngine
            e = InferenceEngine(self.model_path, use_tflite=False)
            e.load_model()
            self._sw_eng = e
        return self._sw_eng

    def _keras(self):
        if self._kmodel is None:
            import tensorflow as tf
            self._kmodel = tf.keras.models.load_model(self.model_path)
        return self._kmodel

    def distribution(self, feats: np.ndarray) -> dict:
        """Deployed single-trace tiled path over a (B,80) batch -> full 8-class probs."""
        preds = self._engine().predict_batch(np.asarray(feats, np.float32), batch_size=64)
        names = class_names_for(len(preds[0].all_probs))
        probs = np.array([[p.all_probs[c] for c in names] for p in preds],
                         dtype=np.float64)
        class_ids = np.array([p.class_id for p in preds], dtype=np.int64)
        conf = np.array([p.confidence for p in preds], dtype=np.float64)
        return {"class_ids": class_ids, "confidences": conf, "probs": probs}

    def bag_vote(self, feats: np.ndarray, want_class, n_bags: int = 50,
                 bag_size: int = 100, seed: int = 1234) -> dict:
        """Bag-mode: n_bags decisions, each over ``bag_size`` i.i.d. traces (deployed metric)."""
        km = self._keras()
        rng = np.random.default_rng(seed)
        idx = rng.integers(0, len(feats), size=(n_bags, bag_size))
        bags = feats[idx].astype("float32")                 # (n_bags,100,80)
        bprobs = km.predict(bags, verbose=0)
        names = class_names_for(bprobs.shape[1])
        bp = bprobs.argmax(1)
        counts = {names[c]: int((bp == c).sum()) for c in range(len(names))}
        out = {
            "n_bags": n_bags, "bag_size": bag_size,
            "bag_prediction_counts": counts,
            "bag_attack_rate": round(float(np.mean(bp >= 1)), 4),
            "dominant_bag_class": names[int(np.bincount(bp, minlength=len(names)).argmax())],
        }
        if want_class is not None:
            out["bag_recall_want_class"] = round(float(np.mean(bp == want_class)), 4)
        return out

    def bag_accuracy(self, X: np.ndarray, y: np.ndarray, bag_size: int,
                     n_bags_per_class: int = 40, seed: int = 4242) -> float:
        """Labelled bag-mode accuracy from ``bag_size`` distinct i.i.d. same-class traces.

        The model consumes a FIXED 100-step window, so a bag of N distinct traces is
        cycle-filled to 100 steps (``np.resize``). N=1 reproduces the deployed
        single-trace tiling; N=100 is the full i.i.d. bag (the 0.998-headline mode).
        """
        import numpy as _np
        from core.ai_defense.inference_engine import SEQ_LEN
        km = self._keras()
        rng = _np.random.default_rng(seed)
        bags, labels = [], []
        for c in _np.unique(y):
            pool = X[y == c]
            if len(pool) == 0:
                continue
            for _ in range(n_bags_per_class):
                seq = pool[rng.integers(0, len(pool), size=bag_size)]      # (N,80)
                bags.append(_np.resize(seq, (SEQ_LEN, seq.shape[1])))       # cycle -> (100,80)
                labels.append(int(c))
        pred = km.predict(_np.stack(bags).astype("float32"), verbose=0).argmax(1)
        return float(_np.mean(pred == _np.array(labels)))

    def sliding_window_alerts(self, feats: np.ndarray, window: int = 10,
                              threshold: int = 3, burst: int = 120) -> dict:
        """Feed an ordered burst through the deployed sliding-window alerting."""
        e = self._sw_engine()
        e.enable_sliding_window(window, threshold)          # fresh deque -> resets state
        seq = np.asarray(feats[:burst], np.float32)
        alerts = attacks = 0
        for v in seq:
            p = e.predict(v)
            alerts += int(p.window_alert)
            attacks += int(p.is_attack)
        return {
            "burst": int(len(seq)), "window": window, "threshold": threshold,
            "attack_frames": int(attacks), "window_alerts": int(alerts),
            "campaign_detected": bool(alerts > 0),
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

    # 1) A.2 predicted-class fractions per cohort (4 grouped bars)
    try:
        rt = report["real_trace_ood"]["regimes"]
        cohorts = [(f"{reg}/{coh}", rt[reg][coh]["prediction_fractions"])
                   for reg in ("raw", "domain_matched") for coh in ("NO_ATTACK", "DPA")]
        x = np.arange(8)
        fig, ax = plt.subplots(figsize=(9, 4.5))
        w = 0.2
        for j, (lab, frac) in enumerate(cohorts):
            ax.bar(x + (j - 1.5) * w, [frac[c] for c in ATTACK_CLASSES], w, label=lab)
        ax.set_xticks(x); ax.set_xticklabels(ATTACK_CLASSES, rotation=45, ha="right")
        ax.set_ylabel("prediction fraction")
        ax.set_title("A.2 real-trace OOD: v1 predicted-class distribution per cohort")
        ax.legend(fontsize=8); ax.grid(True, axis="y", alpha=0.3)
        p = out_dir / f"{prefix}ood_pred_distributions.png"
        fig.tight_layout(); fig.savefig(p, dpi=120); plt.close(fig); made.append(str(p))
    except Exception:  # noqa: BLE001
        pass

    # 2) A.3 open-set recall per novel attack
    try:
        pa = report["unseen_attacks"]["per_attack"]
        names = list(pa.keys())
        vals = [pa[n]["open_set_recall"] for n in names]
        fig, ax = plt.subplots(figsize=(7, 4))
        ax.bar(names, vals, color="#c1440e")
        ax.axhline(report["unseen_attacks"]["mean_open_set_recall"], ls="--",
                   color="k", label="mean")
        ax.set_ylim(0, 1); ax.set_ylabel("open-set recall  P(argmax != NO_ATTACK)")
        ax.set_title("A.3 unseen-attack (zero-day) detection")
        ax.set_xticklabels(names, rotation=30, ha="right"); ax.legend()
        ax.grid(True, axis="y", alpha=0.3)
        p = out_dir / f"{prefix}unseen_open_set_recall.png"
        fig.tight_layout(); fig.savefig(p, dpi=120); plt.close(fig); made.append(str(p))
    except Exception:  # noqa: BLE001
        pass
    return made


def _save_evidence(report, real_raw, out_dir, fname: str = "ood_evidence.npz"):
    """A SMALL curated derived-feature subset kept as tracked evidence."""
    try:
        from models.robustness.real_trace_ood import build_cohorts
        from models.robustness.unseen_attacks import gen_clock_freqscaling
        from models.training_data.generate_dataset import batch_power_features
        cohorts, _ = build_cohorts(real_raw[:64], EVAL_SEED)
        dm = cohorts["domain_matched"]
        novel = batch_power_features(gen_clock_freqscaling(
            64, 2000, np.random.default_rng(EVAL_SEED + 100)))
        p = out_dir / fname
        np.savez_compressed(
            p,
            benign_domain_matched_feats=batch_power_features(dm["NO_ATTACK"]),
            dpa_domain_matched_feats=batch_power_features(dm["DPA"]),
            novel_clock_freqscaling_feats=novel,
            classes=np.array(ATTACK_CLASSES),
        )
        return str(p)
    except Exception as exc:  # noqa: BLE001
        return f"evidence_skip: {exc}"


# --------------------------------------------------------------------------- #
# driver
# --------------------------------------------------------------------------- #
def run(traces: str | None = None, seed: int = EVAL_SEED,
        max_traces: int = 2000, out_path: str = str(OUT_PATH),
        model: str = DEFAULT_MODEL, plot_prefix: str = "",
        evidence_fname: str = "ood_evidence.npz") -> dict:
    import tensorflow as tf
    from models.robustness.fetch_real_traces import load_real_traces
    from models.robustness import real_trace_ood, unseen_attacks

    np.random.seed(seed)
    tf.random.set_seed(seed)
    t0 = time.time()

    real_raw = load_real_traces(traces, max_traces=max_traces)
    pred = Predictor(model)

    out_dir = Path(out_path).parent
    out_dir.mkdir(parents=True, exist_ok=True)
    ckpt = Path(out_path).with_suffix(".partial.json")

    resumed = None
    if ckpt.exists():
        try:
            prev = json.loads(ckpt.read_text(encoding="utf-8"))
            if prev.get("config", {}).get("eval_seed") == seed:
                resumed = prev
        except Exception:  # noqa: BLE001
            resumed = None

    report = resumed or {
        "phase": "A.2/A.3",
        "phase_name": "Real-trace OOD + unseen-attack evaluation of zerotrust_ai_v1",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "goal": "MEASURE cross-domain + open-set gaps (evaluate-only); v1 untouched.",
        "honesty": [
            "CROSS-DOMAIN: v1 trained on synthetic traces; real ASCAD/ChipWhisperer "
            "traces are a different device/scale/length distribution. Resampling and "
            "domain-matching are DOCUMENTED adaptations, not silicon re-validation.",
            "A.2 is a 2-CLASS subset (NO_ATTACK / DPA), NOT 8-class silicon-validated.",
            "A.2 DPA cohort = real baseline + the TRAINING DPA leakage transform "
            "superimposed (generate_dataset.gen_dpa); it tests signature transfer, not "
            "a natively-captured DPA campaign.",
            "A.3 novel attacks are SIMULATED (labelled synthetic) and measure OPEN-SET "
            "behaviour of a CLOSED-SET softmax classifier — a structural limit that "
            "motivates a Phase-B OOD/open-set detector.",
            "Real and synthetic are never blurred; every regime/cohort is labelled.",
        ],
        "config": {
            "eval_seed": seed, "model": model,
            "trace_source": traces or "auto (data/real_traces cache)",
            "max_traces": max_traces,
        },
        "versions": {
            "tensorflow": tf.__version__, "numpy": np.__version__,
            "python": platform.python_version(),
        },
    }

    if resumed:
        print(f"RESUMED; already have: "
              f"{[k for k in ('real_trace_ood','unseen_attacks') if k in report]}",
              flush=True)

    def step(i, key, name, fn):
        if report.get(key):
            print(f"[{i}/2] {name} ... cached, skip", flush=True)
            return
        ts = time.time()
        print(f"[{i}/2] {name} ...", flush=True)
        report[key] = fn()
        report["elapsed_s"] = round(time.time() - t0, 1)
        ckpt.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"      done in {time.time() - ts:.1f}s (checkpointed)", flush=True)

    step(1, "real_trace_ood", "A.2 real-trace OOD (RAW + DOMAIN-MATCHED)",
         lambda: real_trace_ood.battery(pred, real_raw, seed))
    step(2, "unseen_attacks", "A.3 unseen-attack open-set generalisation",
         lambda: unseen_attacks.battery(pred, seed))

    report["elapsed_s"] = round(time.time() - t0, 1)
    report["plots"] = _plots(report, out_dir, plot_prefix)
    report["evidence_npz"] = _save_evidence(report, real_raw, out_dir, evidence_fname)
    Path(out_path).write_text(json.dumps(report, indent=2), encoding="utf-8")
    ckpt.unlink(missing_ok=True)
    print(f"\nSaved {out_path} ({report['elapsed_s']}s)")
    return report


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--traces", default=None,
                    help="local real-trace file (.h5/.npy/.npz); default auto-download")
    ap.add_argument("--seed", type=int, default=EVAL_SEED)
    ap.add_argument("--max-traces", type=int, default=2000)
    ap.add_argument("--model", default=DEFAULT_MODEL,
                    help="model to evaluate (default: frozen v1)")
    ap.add_argument("--out", default=str(OUT_PATH))
    ap.add_argument("--plot-prefix", default="",
                    help="filename prefix for plots so non-v1 runs don't overwrite v1 PNGs")
    ap.add_argument("--evidence-fname", default="ood_evidence.npz",
                    help="evidence npz filename (use a v2 name for non-v1 runs)")
    args = ap.parse_args()
    run(traces=args.traces, seed=args.seed, max_traces=args.max_traces,
        out_path=args.out, model=args.model, plot_prefix=args.plot_prefix,
        evidence_fname=args.evidence_fname)
