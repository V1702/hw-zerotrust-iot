"""Phase A.3 — unseen-attack (zero-day / open-set) generalisation of ``zerotrust_ai_v1``.

v1 is a CLOSED-SET softmax over 8 known classes (NO_ATTACK, SPA, DPA, TIMING, EM,
FAULT, CACHE, COMBINED). It structurally cannot *name* an attack type it never
saw. The operational question is weaker but crucial: when a NOVEL side-channel
attack appears, does the detector at least fire (argmax != NO_ATTACK), or does it
confidently wave it through as benign?

We synthesise four deterministic, seeded novel attacks built on the SAME benign
substrate v1 trained on (``generate_dataset._base`` at base=1.6, swing=0.35), each
with a morphology deliberately OUTSIDE the eight trained signatures:

  * gen_clock_freqscaling  — a DVFS chirp whose frequency sweeps over the trace
                             (the trained EM/clock tones are fixed-frequency).
  * gen_thermal_trojan_ramp— a slow monotonic DC power drift (no trained class has
                             a monotonic ramp).
  * gen_template_repetition— an IDENTICAL micro-op waveform repeated at fixed
                             spacing (collision/template; SPA's bursts are
                             bit-dependent and varying, not identical).
  * gen_voltage_glitch_novel — a smooth brown-out SAG + recovery (gen_fault is a
                             sharp bipolar spike-pair, a different morphology).

Metric = OPEN-SET recall  P(argmax != NO_ATTACK)  + the collapse-to-class map +
confidence on OOD inputs (confidently-NO_ATTACK is the worst case) + sliding-window
burst detection. This is framed as MOTIVATING a Phase-B open-set/OOD detector, NOT
as a pass/fail on v1. All traces are SIMULATED and labelled synthetic.
"""
from __future__ import annotations

import numpy as np

from models.training_data.generate_dataset import _base

TRACE_LEN = 2000


# --------------------------------------------------------------------------- #
# novel-attack generators (all OUTSIDE the 8 trained classes)
# --------------------------------------------------------------------------- #
def gen_clock_freqscaling(B, n, rng):
    """DVFS / clock-frequency-scaling: a chirp sweeping period ~40 -> ~8 samples."""
    sig = _base(B, n, rng, 1.6, 0.35)
    t = np.arange(n)
    f0, f1 = 1.0 / 40.0, 1.0 / 8.0                     # sweep low->high frequency
    inst_f = f0 + (f1 - f0) * (t / n)
    phase = 2 * np.pi * np.cumsum(inst_f)              # integrate freq -> phase
    amp = rng.uniform(0.25, 0.45, (B, 1))
    ph0 = rng.uniform(0, 2 * np.pi, (B, 1))
    sig += (amp * np.sin(phase[None, :] + ph0)).astype(np.float32)
    return sig


def gen_thermal_trojan_ramp(B, n, rng):
    """Thermal-Trojan: slow monotonic power drift (linear + mild quadratic)."""
    sig = _base(B, n, rng, 1.6, 0.35)
    t = np.linspace(0.0, 1.0, n)
    slope = rng.uniform(0.6, 1.0, (B, 1))
    curve = rng.uniform(0.0, 0.4, (B, 1))
    ramp = slope * t[None, :] + curve * (t[None, :] ** 2)
    sig += ramp.astype(np.float32)
    return sig


def gen_template_repetition(B, n, rng):
    """Template/collision: one FIXED micro-op waveform repeated at fixed spacing."""
    sig = _base(B, n, rng, 1.6, 0.35)
    w = 12                                             # template width (samples)
    tk = np.arange(w)
    template = 0.9 * np.exp(-((tk - w / 2) ** 2) / (2 * (w / 5) ** 2))  # fixed bump
    period = 50                                        # identical, evenly spaced
    amp = rng.uniform(0.8, 1.2, (B, 1))
    for start in range(period, n - w, period):
        sig[:, start:start + w] += (amp * template[None, :]).astype(np.float32)
    return sig


def gen_voltage_glitch_novel(B, n, rng):
    """Novel brown-out: a smooth supply SAG + recovery (not a sharp spike-pair)."""
    sig = _base(B, n, rng, 1.6, 0.35)
    width = max(20, n // 50)                           # wide, smooth (vs gen_fault)
    tk = np.arange(width)
    sag = np.exp(-((tk - width / 2) ** 2) / (2 * (width / 6) ** 2))     # smooth well
    depth = rng.uniform(0.7, 1.1, B)
    pos = rng.integers(n // 4, 3 * n // 4, size=B)
    rows = np.arange(B)
    for k in range(width):
        col = np.minimum(pos + k, n - 1)
        sig[rows, col] -= (depth * sag[k]).astype(np.float32)
    return sig


NOVEL_GENERATORS = {
    "clock_freqscaling": gen_clock_freqscaling,
    "thermal_trojan_ramp": gen_thermal_trojan_ramp,
    "template_repetition": gen_template_repetition,
    "voltage_glitch_novel": gen_voltage_glitch_novel,
}


# --------------------------------------------------------------------------- #
# battery
# --------------------------------------------------------------------------- #
def _open_set_metrics(pred, feats: np.ndarray, name: str) -> dict:
    from models.robustness.evaluate_ood import class_names_for
    dist = pred.distribution(feats)
    y = dist["class_ids"]
    conf = dist["confidences"]
    names = class_names_for(dist["probs"].shape[1])
    counts = {names[c]: int((y == c).sum()) for c in range(len(names))}
    detected = y >= 1
    conf_blind = (y == 0) & (conf >= 0.5)              # blind AND confident = worst
    return {
        "attack": name,
        "n": int(len(y)),
        "open_set_recall": round(float(detected.mean()), 4),      # P(argmax != NO_ATTACK)
        "missed_as_no_attack_rate": round(float(np.mean(y == 0)), 4),
        "confidently_no_attack_rate": round(float(conf_blind.mean()), 4),
        "collapse_to_class_counts": counts,
        "dominant_prediction": names[int(np.bincount(y, minlength=len(names)).argmax())],
        "mean_confidence": round(float(conf.mean()), 4),
        "mean_no_attack_prob": round(float(dist["probs"][:, 0].mean()), 4),
        "bag_mode_pred": pred.bag_vote(feats, want_class=None),
        "sliding_window": pred.sliding_window_alerts(feats),
    }


def battery(pred, seed: int, per_attack: int = 300, n: int = TRACE_LEN) -> dict:
    """A.3 report block: open-set behaviour on each novel attack + aggregate."""
    from models.training_data.generate_dataset import batch_power_features
    result = {"per_attack": {}, "note": "SIMULATED novel attacks; open-set behaviour "
              "of a closed-set classifier — motivates a Phase-B OOD detector."}
    recalls = []
    for i, (name, gen) in enumerate(NOVEL_GENERATORS.items()):
        rng = np.random.default_rng(seed + 100 + i)    # deterministic per attack
        raw = gen(per_attack, n, rng)
        feats = batch_power_features(raw, pred.feature_version)
        m = _open_set_metrics(pred, feats, name)
        result["per_attack"][name] = m
        recalls.append(m["open_set_recall"])
    result["mean_open_set_recall"] = round(float(np.mean(recalls)), 4)
    result["worst_attack"] = min(result["per_attack"].items(),
                                 key=lambda kv: kv[1]["open_set_recall"])[0]
    return result
