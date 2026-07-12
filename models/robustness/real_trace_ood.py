"""Phase A.2 — real-trace out-of-distribution (OOD) evaluation of ``zerotrust_ai_v1``.

Takes a batch of REAL silicon power traces (ASCAD / ChipWhisperer, via
``fetch_real_traces.load_real_traces``) and asks two operational questions of the
DEPLOYED detector, under two clearly-labelled domain regimes:

  Regimes
    * RAW            — real traces only length-normalised (resample -> n=2000).
                       Honest worst case: the model sees the real device's true
                       scale/offset, which differ from its synthetic training base.
    * DOMAIN-MATCHED — additionally z-scored and rescaled to the synthetic benign
                       first two moments (mean~1.6, std~gen_normal). Isolates trace
                       *shape* generalisation from pure scale mismatch.

  Cohorts (2-class subset, per the honesty note — NOT 8-class silicon-validated)
    * NO_ATTACK = benign real traces            -> want NO_ATTACK.
                  Measures SPECIFICITY / real-silicon FALSE-POSITIVE rate.
    * DPA       = benign real + the training DPA Hamming-weight leakage
                  superimposed (mirrors ``generate_dataset.gen_dpa``)
                  -> want DPA / any-attack. Measures whether the learned DPA
                  signature TRANSFERS onto a real substrate (cross-domain recall).

Every cohort is routed through the real ``InferenceEngine`` (single-trace tiled +
bag-mode + sliding-window), and the FULL 8-class prediction distribution is
reported for transparency. This is EVALUATE-ONLY: v1 is untouched.
"""
from __future__ import annotations

import numpy as np

from models.training_data.generate_dataset import gen_normal

TRACE_LEN = 2000  # == art_wrapper.TRACE_LEN / test_penetration._TRACE_LEN


# --------------------------------------------------------------------------- #
# domain adaptation
# --------------------------------------------------------------------------- #
def resample_to(raw: np.ndarray, n: int = TRACE_LEN) -> np.ndarray:
    """Length-normalise each real trace to n samples via linear interpolation."""
    B, m = raw.shape
    if m == n:
        return raw.astype(np.float32)
    xp = np.linspace(0.0, 1.0, m)
    xq = np.linspace(0.0, 1.0, n)
    out = np.empty((B, n), dtype=np.float32)
    for i in range(B):
        out[i] = np.interp(xq, xp, raw[i])
    return out


def synthetic_benign_stats(rng: np.random.Generator, n: int = TRACE_LEN,
                           B: int = 512) -> tuple[float, float]:
    """Pooled (mean, std) of the synthetic NO_ATTACK substrate v1 trained on."""
    ref = gen_normal(B, n, rng)
    return float(ref.mean()), float(ref.std())


def domain_match(raw2000: np.ndarray, ref_mean: float, ref_std: float) -> np.ndarray:
    """Per-trace z-score, then rescale to the synthetic benign first two moments."""
    mu = raw2000.mean(axis=1, keepdims=True)
    sd = raw2000.std(axis=1, keepdims=True) + 1e-9
    z = (raw2000 - mu) / sd
    return (z * ref_std + ref_mean).astype(np.float32)


def superimpose_dpa(base_batch: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Add the training DPA leakage onto a real baseline.

    Mirrors ``generate_dataset.gen_dpa`` EXACTLY (Hamming-weight 0..8 injected at
    16 evenly-spaced points), but onto the supplied real trace instead of a fresh
    ``_base`` — so the DPA cohort is 'this real device, now leaking like training DPA'.
    """
    sig = base_batch.astype(np.float32).copy()
    B, n = sig.shape
    width = max(2, n // 200)
    for i in range(16):
        idx = int((i + 0.5) * n / 16)
        end = min(n, idx + width)
        hw = rng.integers(0, 9, size=B).astype(np.float32)          # Hamming weight 0..8
        sig[:, idx:end] += (0.15 * hw)[:, None] * rng.normal(1.0, 0.05, (B, end - idx))
    return sig


def build_cohorts(real_raw: np.ndarray, seed: int) -> tuple[dict, dict]:
    """Return ({regime: {cohort: (B,n) raw-trace batch}}, meta)."""
    rng = np.random.default_rng(seed)
    ref_mean, ref_std = synthetic_benign_stats(rng)
    r2000 = resample_to(real_raw, TRACE_LEN)

    cohorts: dict[str, dict[str, np.ndarray]] = {}
    for regime in ("raw", "domain_matched"):
        benign = r2000 if regime == "raw" else domain_match(r2000, ref_mean, ref_std)
        # independent stream for the leakage so DPA != NO_ATTACK by construction
        dpa = superimpose_dpa(benign, np.random.default_rng(seed + 1))
        cohorts[regime] = {"NO_ATTACK": benign, "DPA": dpa}

    meta = {
        "n_real_traces": int(real_raw.shape[0]),
        "real_trace_len_native": int(real_raw.shape[1]),
        "resampled_len": TRACE_LEN,
        "synthetic_benign_ref_mean": round(ref_mean, 4),
        "synthetic_benign_ref_std": round(ref_std, 4),
        "real_raw_mean": round(float(real_raw.mean()), 4),
        "real_raw_std": round(float(real_raw.std()), 4),
    }
    return cohorts, meta


# --------------------------------------------------------------------------- #
# battery (routes cohorts through the deployed engine via an injected Predictor)
# --------------------------------------------------------------------------- #
def _cohort_metrics(pred, feats: np.ndarray, want_class: int, cohort: str) -> dict:
    """Full 8-class distribution + specificity / recall for one cohort."""
    from models.robustness.evaluate_ood import class_names_for  # class names
    from models.robustness.evaluate_robustness import _ece     # reuse A.1 calibration

    dist = pred.distribution(feats)
    y = dist["class_ids"]
    conf = dist["confidences"]
    names = class_names_for(dist["probs"].shape[1])
    counts = {names[c]: int((y == c).sum()) for c in range(len(names))}
    frac = {k: round(v / len(y), 4) for k, v in counts.items()}
    ece, _ = _ece(conf, y == want_class)               # real-silicon calibration

    out = {
        "cohort": cohort,
        "n": int(len(y)),
        "want_class": names[want_class],
        "prediction_counts": counts,
        "prediction_fractions": frac,
        "mean_confidence": round(float(conf.mean()), 4),
        "mean_prob_want_class": round(float(dist["probs"][:, want_class].mean()), 4),
        "ece_vs_want_class": round(float(ece), 4),
    }
    if cohort == "NO_ATTACK":
        spec = float(np.mean(y == 0))
        out["specificity"] = round(spec, 4)
        out["false_positive_rate"] = round(1.0 - spec, 4)
    else:  # attack cohort
        out["exact_class_recall"] = round(float(np.mean(y == want_class)), 4)
        out["any_attack_recall"] = round(float(np.mean(y >= 1)), 4)
        out["missed_as_no_attack_rate"] = round(float(np.mean(y == 0)), 4)

    # campaign-level views: bag-mode + sliding-window burst on this cohort
    out["bag_mode_pred"] = pred.bag_vote(feats, want_class)
    out["sliding_window"] = pred.sliding_window_alerts(feats)
    return out


def battery(pred, real_raw: np.ndarray, seed: int) -> dict:
    """A.2 report block: both regimes x both cohorts, all through the engine."""
    from models.robustness.evaluate_ood import ATTACK_CLASSES
    want = {"NO_ATTACK": ATTACK_CLASSES.index("NO_ATTACK"),
            "DPA": ATTACK_CLASSES.index("DPA")}
    cohorts, meta = build_cohorts(real_raw, seed)

    from models.training_data.generate_dataset import batch_power_features
    result = {"meta": meta, "regimes": {}}
    for regime, cohs in cohorts.items():
        block = {}
        for cohort, raw in cohs.items():
            feats = batch_power_features(raw, pred.feature_version)   # (B,n)->(B,D)
            block[cohort] = _cohort_metrics(pred, feats, want[cohort], cohort)
        result["regimes"][regime] = block
    return result
