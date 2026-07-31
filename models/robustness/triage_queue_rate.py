"""FUTURE_WORK §4.3 step 0 — measure the quarantine QUEUE RATE before any UI.

READ-ONLY. Trains nothing, writes no model artifact. Routes every cohort through
the canonical eval path (models.robustness.evaluate_ood.Predictor -> the real
InferenceEngine), exactly as the red-team batteries do.

Question §4.3 asks: if we add an `uncertain` band between allow and block, how
many items per board per day land in the queue? That is driven by the BENIGN
confidence/margin distribution, which is a TAIL rate -> ledger P3 applies:
B >= 4096 with a Clopper-Pearson interval, never 400 traces.

Second question, which decides whether the band is worth anything: does it
CATCH the traces the current binary rule silently drops? Measured on the two
documented leaks (stochastic_markov_glitch, thermal_trojan_ramp) and the
AM-CPA low-depth cohort.

All cohorts here are SYNTHETIC.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
if not (REPO / "models" / "training_v2").is_dir():  # pragma: no cover
    raise SystemExit(f"cannot locate repo root from {__file__}")
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from models.training_data.generate_dataset import batch_power_features, _base  # noqa: E402
import models.training_v2.data as D  # noqa: E402
from models.robustness.evaluate_ood import Predictor  # noqa: E402
from models.robustness.amcpa_family import gen_amcpa  # noqa: E402
from models.robustness.unseen_attacks import gen_thermal_trojan_ramp  # noqa: E402
from models.robustness.eval_v6_novel_attacks import gen_stochastic_markov_glitch  # noqa: E402

MODEL = "models/trained/zerotrust_ai_v6.h5"
SEED = 20260731
N = D.TRACE_LEN
FV = 2
B_BENIGN = 8192          # ledger P3: tail rate needs B >= 4096
B_ATTACK = 2048

CONF_THRESHOLD = 0.5     # inference_engine.py:177, the deployed rule


def feats(raw):
    return batch_power_features(raw, feature_version=FV).astype("float32")


def pool(fn, total, bs=512):
    out, done = [], 0
    while done < total:
        b = min(bs, total - done)
        out.append(feats(fn(b)))
        done += b
    return np.concatenate(out)


def clopper_pearson(k, n, alpha=0.05):
    """Exact binomial CI. Returns (lo, hi)."""
    from scipy.stats import beta
    lo = 0.0 if k == 0 else float(beta.ppf(alpha / 2, k, n - k + 1))
    hi = 1.0 if k == n else float(beta.ppf(1 - alpha / 2, k + 1, n - k))
    return lo, hi


def build_cohorts():
    C = {}
    rng = np.random.default_rng(SEED)

    # --- benign: the plain gen_normal substrate deployment_readiness uses ---
    rb = np.random.default_rng(SEED + 1)
    C["benign_plain"] = pool(lambda b: _base(b, N, rb, 1.6, 0.35), B_BENIGN)

    # --- benign: the CALIBRATED training-distribution mixture (class 0 of the
    # real pool builder: families at their proper weights + augmentation), NOT
    # each family generated raw at full strength. ---
    Xc, yc, _ = D.build_feature_pool(1500, SEED + 3, augment=False, families=True,
                                     feature_version=FV,
                                     benign_families=D.BENIGN_FAMILIES_V5)
    C["benign_mixture"] = Xc[yc == 0].astype("float32")
    C["known_attacks"] = Xc[(yc >= 1) & (yc <= 7)].astype("float32")

    # training-time AUGMENTED variant, kept only to show it is NOT deployment-
    # representative (heavy augmentation; known_attacks recall drops to ~0.93).
    Xa, ya, _ = D.build_feature_pool(1500, SEED + 3, augment=True, families=True,
                                     feature_version=FV, color_prob=0.20,
                                     benign_lowpass_prob=0.25,
                                     benign_families=D.BENIGN_FAMILIES_V5)
    C["benign_mixture_augmented"] = Xa[ya == 0].astype("float32")

    # --- benign: the EVAL-ONLY held-out generator the G10 gate uses. This is
    # the honest benign stress cohort (never seen in training). ---
    from models.robustness.vripple_specificity import gen_vripple
    for sev in (0.5, 1.0):
        rv = np.random.default_rng(SEED + 20 + int(sev * 10))
        C[f"benign_vripple_s{sev}"] = feats(gen_vripple(4096, N, rv, severity=sev))

    # --- the documented leaks: what the binary rule drops ---
    rm = np.random.default_rng(SEED + 4)
    C["markov_glitch"] = feats(gen_stochastic_markov_glitch(B_ATTACK, N, rm))
    rt = np.random.default_rng(SEED + 5)
    C["thermal_ramp"] = feats(gen_thermal_trojan_ramp(B_ATTACK, N, rt))
    for d in (0.10, 0.05):
        rd = np.random.default_rng(SEED + 6)
        C[f"amcpa_d{d:.2f}"] = feats(gen_amcpa(B_ATTACK, N, rd, d))
    return C


def score(pred, F):
    dist = pred.distribution(F)
    probs = dist["probs"]
    srt = np.sort(probs, axis=1)
    p1 = srt[:, -1]
    p2 = srt[:, -2]
    return {"cls": dist["class_ids"], "p1": p1, "margin": p1 - p2}


def triage(s, conf_lo, margin_lo):
    """Return boolean masks for the three tiers under a candidate band.

    Deployed rule today: block iff cls != NO_ATTACK and p1 >= 0.5; everything
    else is ALLOWED, including sub-threshold attack predictions.
    Proposed: carve an `uncertain` band out of what is currently allowed.
    """
    is_attack_cls = s["cls"] != 0
    block = is_attack_cls & (s["p1"] >= CONF_THRESHOLD)
    uncertain = (s["p1"] < conf_lo) | (s["margin"] < margin_lo)
    quarantine = (~block) & uncertain
    allow = (~block) & (~quarantine)
    return block, quarantine, allow


def window_rate(mask, size=10, thresh=3):
    """Window-level rate under the deployed ZT_WINDOW_ALERT=10:3 consensus."""
    n = (len(mask) // size) * size
    if n == 0:
        return float("nan")
    w = mask[:n].reshape(-1, size).sum(axis=1)
    return float((w >= thresh).mean())


def main():
    pred = Predictor(MODEL)
    C = build_cohorts()
    S = {}
    for name, F in C.items():
        S[name] = score(pred, F)
        s = S[name]
        print(f"[{name:>16}] n={len(s['p1']):5d}  "
              f"mean p1 {s['p1'].mean():.4f}  "
              f"attack-pred {float((s['cls'] != 0).mean()):.4f}")

    out = {"model": MODEL, "seed": SEED, "synthetic": True,
           "conf_threshold": CONF_THRESHOLD, "cohorts": {}, "bands": []}

    # --- the confidence/margin distribution the band must be picked from ---
    for name, s in S.items():
        qs = [50, 75, 90, 95, 99, 99.5, 99.9]
        out["cohorts"][name] = {
            "n": int(len(s["p1"])),
            "attack_pred_rate": round(float((s["cls"] != 0).mean()), 5),
            "unknown_rate": round(float((s["cls"] == 8).mean()), 5),
            "subthreshold_attack_rate": round(
                float(((s["cls"] != 0) & (s["p1"] < CONF_THRESHOLD)).mean()), 5),
            "p1_pctiles": {f"p{q}": round(float(np.percentile(s["p1"], 100 - q)), 5)
                           for q in qs},
            "margin_pctiles": {f"p{q}": round(float(np.percentile(s["margin"], 100 - q)), 5)
                               for q in qs},
        }

    # --- candidate bands: queue rate on benign vs capture on the leaks ---
    grid = [(0.90, 0.0), (0.95, 0.0), (0.99, 0.0),
            (0.0, 0.10), (0.0, 0.20), (0.0, 0.50),
            (0.90, 0.20), (0.95, 0.30)]
    for conf_lo, margin_lo in grid:
        row = {"conf_lo": conf_lo, "margin_lo": margin_lo, "cohorts": {}}
        for name, s in S.items():
            block, quar, allow = triage(s, conf_lo, margin_lo)
            k = int(quar.sum())
            n = len(quar)
            lo, hi = clopper_pearson(k, n)
            row["cohorts"][name] = {
                "block_rate": round(float(block.mean()), 5),
                "quarantine_rate": round(float(quar.mean()), 5),
                "quarantine_ci95": [round(lo, 5), round(hi, 5)],
                "allow_rate": round(float(allow.mean()), 5),
                "window_quarantine_rate_10_3": round(window_rate(quar), 5),
                # of what the CURRENT rule lets through, how much does the band catch?
                "caught_of_currently_allowed": round(
                    float(quar.sum() / max(1, (~block).sum())), 5),
            }
            # §4.2: the band CANNOT filter confident wrongness. Quantify it.
            # confident miss = predicted NO_ATTACK with >=0.5 mass on it.
            cmiss = (s["cls"] == 0) & (s["p1"] >= CONF_THRESHOLD)
            if cmiss.any():
                row["cohorts"][name]["confident_miss_rate"] = round(float(cmiss.mean()), 5)
                row["cohorts"][name]["confident_miss_caught"] = round(
                    float((cmiss & quar).sum() / cmiss.sum()), 5)
                row["cohorts"][name]["confident_miss_escaping"] = round(
                    float((cmiss & ~quar).mean()), 5)
        out["bands"].append(row)

    dest = REPO / "vlsi" / "reports" / "triage_queue_rate_probe.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(f"\nwrote {dest}")

    # --- console summary ---
    print("\n=== QUEUE RATE (benign) vs CAPTURE (leaks) ===")
    ben = ["benign_plain", "benign_mixture", "benign_vripple_s0.5", "benign_vripple_s1.0"]
    print(f"{'band':>16}" + "".join(f"{b.replace('benign_','b_'):>16}" for b in ben)
          + f"{'WINmix10:3':>12}")
    for row in out["bands"]:
        c = row["cohorts"]
        lbl = f"c<{row['conf_lo']} m<{row['margin_lo']}"
        print(f"{lbl:>16}" + "".join(f"{c[b]['quarantine_rate']:>16.4f}" for b in ben)
              + f"{c['benign_mixture']['window_quarantine_rate_10_3']:>12.4f}")

    print("\n=== CAPTURE on the leaks (quarantine rate / of-currently-allowed) ===")
    leaks = ["markov_glitch", "thermal_ramp", "amcpa_d0.10", "amcpa_d0.05"]
    print(f"{'band':>16}" + "".join(f"{k:>22}" for k in leaks))
    for row in out["bands"]:
        c = row["cohorts"]
        lbl = f"c<{row['conf_lo']} m<{row['margin_lo']}"
        print(f"{lbl:>16}" + "".join(
            f"{c[k]['quarantine_rate']:>11.4f}/{c[k]['caught_of_currently_allowed']:<10.4f}"
            for k in leaks))

    print("\n=== §4.2 CONFIDENT WRONGNESS — what the band CANNOT reach ===")
    print(f"{'band':>16}{'cohort':>18}{'cmiss_rate':>12}{'caught':>9}{'ESCAPING':>10}")
    for row in out["bands"]:
        for k in leaks:
            v = row["cohorts"][k]
            if "confident_miss_rate" in v and v["confident_miss_rate"] > 0:
                print(f"{'c<%s m<%s' % (row['conf_lo'], row['margin_lo']):>16}{k:>18}"
                      f"{v['confident_miss_rate']:>12.4f}{v['confident_miss_caught']:>9.4f}"
                      f"{v['confident_miss_escaping']:>10.4f}")


if __name__ == "__main__":
    main()
